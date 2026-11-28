"""
Pixiv Fanbox Direct Authenticated Provider (`fanbox`).

Supports:
- Creator URLs: `https://<slug>.fanbox.cc/`, `https://www.fanbox.cc/@<slug>`
- Single Post URLs: `https://<slug>.fanbox.cc/posts/<id>`, `https://www.fanbox.cc/@<slug>/posts/<id>`
- Authenticated endpoints (`api.fanbox.cc` with `FANBOXSESSID` cookie + `Origin: https://www.fanbox.cc`)
- Canonical numeric `user.userId` resolution so Archive DB & creator folders deduplicate with Pawchive
- Full media extraction: `image`, `file`, `article` (`body.blocks`, `imageMap`, `fileMap`, `urlEmbedMap`), `video`, `text`
- Exact JPY plan tier comparison (`free` / `unlocked` / `locked_login` / `locked_not_subscribed` / `locked_higher_tier`)
"""

from __future__ import annotations

import html as html_lib
import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

from core.filter_options import normalize_post_date_ymd
from core.logger import logger
from core.parser import URLParseResult
from core.providers import FANBOX
from services.direct_providers.base import (
    BaseDirectProvider,
    DirectAccessInfo,
    DirectBrowsePage,
    DirectHttpClient,
    make_access_info,
)
from services.direct_providers.registry import register_direct_provider

_FANBOX_SUBDOMAIN_RE = re.compile(
    r"^https?://(?P<slug>[a-zA-Z0-9_-]+)\.fanbox\.cc(?:/posts/(?P<post_id>\d+))?(?:/.*)?$",
    re.IGNORECASE,
)
_FANBOX_AT_RE = re.compile(
    r"^https?://(?:www\.)?fanbox\.cc/@(?P<slug>[a-zA-Z0-9_-]+)(?:/posts/(?P<post_id>\d+))?(?:/.*)?$",
    re.IGNORECASE,
)
_FANBOX_POST_ONLY_RE = re.compile(
    r"^https?://(?:www\.)?fanbox\.cc/posts/(?P<post_id>\d+)(?:/.*)?$",
    re.IGNORECASE,
)
_RESERVED_SUBDOMAINS = {"www", "api", "downloads", "pixiv", "accounts", "static"}


def _format_jpy(fee: int) -> str:
    try:
        val = int(fee or 0)
        return f"¥{val:,}/mo" if val > 0 else "Free"
    except Exception:
        return ""


def _extract_list(body: Any, *keys: str) -> List[Any]:
    """Unwrap Fanbox API responses whether `body` is a bare list or a modern dict wrapper."""
    if isinstance(body, list):
        return body
    if isinstance(body, dict):
        for k in keys:
            val = body.get(k)
            if isinstance(val, list):
                return val
        for val in body.values():
            if isinstance(val, list):
                return val
    return []


@register_direct_provider
class FanboxDirectProvider(BaseDirectProvider):
    """Direct authenticated provider for Pixiv Fanbox (`fanbox.cc`)."""

    provider_id = FANBOX
    display_name = "Pixiv Fanbox"
    service_name = "fanbox"
    base_domain = "www.fanbox.cc"
    login_url = "https://www.fanbox.cc/login"
    required_cookie_names = ("FANBOXSESSID",)
    capture_domains = ("fanbox.cc",)
    accent_color = "#FACC15"
    badge_icon = "📦"
    browser_order = 210

    def __init__(self):
        self._http = DirectHttpClient(
            provider_id=self.provider_id,
            display_name=self.display_name,
            base_domain=self.base_domain,
            use_curl_cffi=True,
            default_headers={
                "Origin": "https://www.fanbox.cc",
                "Referer": "https://www.fanbox.cc/",
                "Accept": "application/json, text/plain, */*",
            },
        )
        self._cache_lock = threading.RLock()
        self._supporting_cache: Dict[str, Dict[str, Any]] = {}  # slug -> {fee, plan_title, user_id, name, avatar}
        self._following_cache: Dict[str, Dict[str, Any]] = {}
        self._rel_cache_ts: float = 0.0
        self._rel_cache_cookie: str = ""
        self._slug_to_uid: Dict[str, str] = {}
        self._uid_to_slug: Dict[str, str] = {}

    def invalidate_caches(self) -> None:
        with self._cache_lock:
            self._supporting_cache.clear()
            self._following_cache.clear()
            self._rel_cache_ts = 0.0
            self._rel_cache_cookie = ""

    def parse_url(self, url: str) -> Optional[URLParseResult]:
        clean = (url or "").strip()
        if not clean or "fanbox.cc" not in clean.lower():
            return None

        slug = ""
        post_id: Optional[str] = None

        m_at = _FANBOX_AT_RE.match(clean)
        if m_at:
            slug = m_at.group("slug")
            post_id = m_at.group("post_id")
        else:
            m_sub = _FANBOX_SUBDOMAIN_RE.match(clean)
            if m_sub and m_sub.group("slug").lower() not in _RESERVED_SUBDOMAINS:
                slug = m_sub.group("slug")
                post_id = m_sub.group("post_id")
            else:
                m_post = _FANBOX_POST_ONLY_RE.match(clean)
                if m_post:
                    post_id = m_post.group("post_id")

        if not slug and not post_id:
            return None

        res = URLParseResult(
            domain="www.fanbox.cc",
            service="fanbox",
            user_id=slug or "fanbox",
            post_id=post_id,
            raw_url=clean,
            is_valid=True,
            provider=self.provider_id,
            extra_data={"slug": slug, "direct_provider": self.provider_id},
        )
        return res

    def build_creator_url(self, creator_id: str, slug: str = "") -> str:
        s = (slug or self._uid_to_slug.get(str(creator_id), "") or creator_id).strip()
        return f"https://www.fanbox.cc/@{s}"

    def build_post_url(self, creator_id: str, post_id: str, slug: str = "") -> str:
        s = (slug or self._uid_to_slug.get(str(creator_id), "") or "").strip()
        if s:
            return f"https://www.fanbox.cc/@{s}/posts/{post_id}"
        return f"https://www.fanbox.cc/posts/{post_id}"

    # ── Session Validation ────────────────────────────────────────────────────

    def is_logged_in(self) -> bool:
        cookie, _ = self._http.get_auth_context()
        if not cookie:
            return False
        low = cookie.lower()
        # Require an actual FANBOXSESSID cookie (not just cf_clearance)
        return ("fanboxsessid=" in low) or ("=" not in cookie)

    def validate_session(self, cookie: str = "", user_agent: str = "") -> Tuple[bool, str, Dict[str, Any]]:
        c_str = (cookie or "").strip()
        if not c_str:
            c_str, _ = self._http.get_auth_context()
        if not c_str:
            return False, "No Pixiv Fanbox session cookie configured.", {}
        if "=" not in c_str:
            c_str = f"FANBOXSESSID={c_str}"
        elif "fanboxsessid=" not in c_str.lower():
            return (
                False,
                "Missing FANBOXSESSID cookie — sign in to fanbox.cc in your browser first, then import or paste FANBOXSESSID.",
                {},
            )

        headers = {
            "Origin": "https://www.fanbox.cc",
            "Referer": "https://www.fanbox.cc/",
            "Accept": "application/json, text/plain, */*",
            "Cookie": c_str,
        }
        if user_agent and not getattr(self._http, "_use_curl", False):
            headers["User-Agent"] = user_agent

        resp = self._http.get(
            "https://api.fanbox.cc/plan.listSupporting",
            extra_headers=headers,
            timeout=15,
            pace=False,
        )
        if resp is None:
            return False, "Could not reach api.fanbox.cc.", {}
        if resp.status_code == 200:
            try:
                body = (resp.json() or {}).get("body")
                plans_list = _extract_list(body, "plans", "supporting", "items")
                if isinstance(body, (list, dict)):
                    cnt = len(plans_list)
                    return True, f"Pixiv Fanbox session active ({cnt} active plan(s)).", {"supporting_count": cnt}
            except Exception:
                pass
            return True, "Pixiv Fanbox session active.", {}
        if resp.status_code in (400, 401, 403):
            return False, f"Pixiv Fanbox session expired or invalid (HTTP {resp.status_code}). Please sign in again.", {}
        return False, f"Pixiv Fanbox returned HTTP {resp.status_code}.", {}

    # ── Viewer Relationships (Supporting Plans & Following) ──────────────────

    def _ensure_relationships(
        self,
        *,
        force: bool = False,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        cookie, _ = self._http.get_auth_context()
        if not cookie:
            self.invalidate_caches()
            return {}, {}
        with self._cache_lock:
            if (
                not force
                and self._rel_cache_cookie == cookie
                and (time.monotonic() - self._rel_cache_ts) < 90.0
            ):
                return dict(self._supporting_cache), dict(self._following_cache)

        supporting: Dict[str, Dict[str, Any]] = {}
        following: Dict[str, Dict[str, Any]] = {}

        # 1. Active paid plans
        r_sup = self._http.get("https://api.fanbox.cc/plan.listSupporting", cancel_event=cancel_event)
        if r_sup is not None and r_sup.status_code == 200:
            try:
                for item in _extract_list((r_sup.json() or {}).get("body"), "plans", "supporting", "items"):
                    if not isinstance(item, dict):
                        continue
                    slug = str(item.get("creatorId") or "").strip()
                    user_obj = item.get("user") if isinstance(item.get("user"), dict) else {}
                    uid = str(user_obj.get("userId") or slug).strip()
                    if not slug:
                        continue
                    fee = int(item.get("fee") or 0)
                    title = str(item.get("title") or "").strip()
                    supporting[slug.lower()] = {
                        "slug": slug,
                        "creator_id": uid,
                        "name": str(user_obj.get("name") or slug).strip(),
                        "avatar": str(user_obj.get("iconUrl") or ""),
                        "cover": str(item.get("coverImageUrl") or ""),
                        "fee": fee,
                        "plan_title": title,
                        "tier_label": f"{title} ({_format_jpy(fee)})" if title and fee else _format_jpy(fee),
                    }
                    self._slug_to_uid[slug.lower()] = uid
                    self._uid_to_slug[uid] = slug
            except Exception as e:
                logger.debug(f"[Fanbox] Failed parsing plan.listSupporting: {e}", category="api")

        # 2. Followed creators
        r_fol = self._http.get("https://api.fanbox.cc/creator.listFollowing", cancel_event=cancel_event)
        if r_fol is not None and r_fol.status_code == 200:
            try:
                for item in _extract_list((r_fol.json() or {}).get("body"), "creators", "items"):
                    if not isinstance(item, dict):
                        continue
                    slug = str(item.get("creatorId") or "").strip()
                    user_obj = item.get("user") if isinstance(item.get("user"), dict) else {}
                    uid = str(user_obj.get("userId") or slug).strip()
                    if not slug:
                        continue
                    following[slug.lower()] = {
                        "slug": slug,
                        "creator_id": uid,
                        "name": str(user_obj.get("name") or slug).strip(),
                        "avatar": str(user_obj.get("iconUrl") or ""),
                        "cover": str(item.get("coverImageUrl") or ""),
                    }
                    self._slug_to_uid[slug.lower()] = uid
                    self._uid_to_slug[uid] = slug
            except Exception as e:
                logger.debug(f"[Fanbox] Failed parsing creator.listFollowing: {e}", category="api")

        with self._cache_lock:
            self._supporting_cache = supporting
            self._following_cache = following
            self._rel_cache_ts = time.monotonic()
            self._rel_cache_cookie = cookie
        return dict(supporting), dict(following)

    def get_subscribed_creators(
        self,
        *,
        include_following: bool = True,
        cancel_event: Optional[threading.Event] = None,
    ) -> DirectBrowsePage:
        if not self.is_logged_in():
            return DirectBrowsePage(
                items=[],
                total=0,
                has_more=False,
                auth_required=True,
                error="Sign in to Pixiv Fanbox to view your subscriptions and followed creators.",
            )
        supporting, following = self._ensure_relationships(cancel_event=cancel_event)
        items: List[Dict[str, Any]] = []
        seen = set()

        for slug_l, rec in supporting.items():
            seen.add(slug_l)
            items.append({
                "creator_id": rec["creator_id"],
                "slug": rec["slug"],
                "name": rec["name"],
                "avatar_url": rec["avatar"],
                "banner_url": rec["cover"],
                "url": self.build_creator_url(rec["creator_id"], rec["slug"]),
                "viewer_relationship": "subscribed",
                "viewer_tier_label": rec.get("tier_label") or _format_jpy(rec.get("fee", 0)),
                "viewer_tier_fee": rec.get("fee", 0),
                "is_favorited": True,
            })

        if include_following:
            for slug_l, rec in following.items():
                if slug_l in seen:
                    continue
                items.append({
                    "creator_id": rec["creator_id"],
                    "slug": rec["slug"],
                    "name": rec["name"],
                    "avatar_url": rec["avatar"],
                    "banner_url": rec["cover"],
                    "url": self.build_creator_url(rec["creator_id"], rec["slug"]),
                    "viewer_relationship": "following",
                    "viewer_tier_label": "Following (Free)",
                    "viewer_tier_fee": 0,
                    "is_favorited": False,
                })

        return DirectBrowsePage(items=items, total=len(items), has_more=False)

    def search_creators(
        self,
        query: str = "",
        *,
        offset: int = 0,
        limit: int = 30,
        cancel_event: Optional[threading.Event] = None,
    ) -> DirectBrowsePage:
        q = (query or "").strip()
        supporting, following = self._ensure_relationships(cancel_event=cancel_event) if self.is_logged_in() else ({}, {})
        items: List[Dict[str, Any]] = []

        # Direct slug lookup when user enters a creator handle/ID or URL
        if q:
            slug_cand = q.lstrip("@").strip()
            if "fanbox.cc" in slug_cand.lower():
                parsed = self.parse_url(slug_cand)
                if parsed and parsed.extra_data.get("slug"):
                    slug_cand = parsed.extra_data["slug"]
            if re.match(r"^[a-zA-Z0-9_-]{1,64}$", slug_cand):
                r_exact = self._http.get(
                    f"https://api.fanbox.cc/creator.get?creatorId={quote(slug_cand)}",
                    cancel_event=cancel_event,
                )
                if r_exact is not None and r_exact.status_code == 200:
                    body = (r_exact.json() or {}).get("body")
                    if isinstance(body, dict) and body.get("creatorId"):
                        items.append(self._format_creator_item(body, supporting, following))

            # Also search recommended creators by name/slug substring as fallback
            r_rec = self._http.get(
                "https://api.fanbox.cc/creator.listRecommended",
                params={"limit": 30},
                cancel_event=cancel_event,
            )
            if r_rec is not None and r_rec.status_code == 200:
                q_low = q.lower()
                seen_slugs = {it["slug"].lower() for it in items}
                for c in _extract_list((r_rec.json() or {}).get("body"), "creators", "items"):
                    if not isinstance(c, dict) or not c.get("creatorId"):
                        continue
                    sl = str(c["creatorId"]).lower()
                    uname = str(((c.get("user") or {}).get("name") or "")).lower()
                    if sl not in seen_slugs and (q_low in sl or q_low in uname):
                        seen_slugs.add(sl)
                        items.append(self._format_creator_item(c, supporting, following))
        else:
            # Default browse: recommended creators on Fanbox (works logged out and logged in)
            r_rec = self._http.get(
                "https://api.fanbox.cc/creator.listRecommended",
                params={"limit": min(limit, 30)},
                cancel_event=cancel_event,
            )
            if r_rec is not None and r_rec.status_code == 200:
                for c in _extract_list((r_rec.json() or {}).get("body"), "creators", "items"):
                    if isinstance(c, dict) and c.get("creatorId"):
                        items.append(self._format_creator_item(c, supporting, following))

        sliced = items[offset : offset + limit] if offset < len(items) else []
        return DirectBrowsePage(
            items=sliced,
            total=len(items),
            has_more=(offset + len(sliced)) < len(items),
        )

    def _format_creator_item(
        self,
        raw: Dict[str, Any],
        supporting: Dict[str, Dict[str, Any]],
        following: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        slug = str(raw.get("creatorId") or "").strip()
        user_obj = raw.get("user") if isinstance(raw.get("user"), dict) else {}
        uid = str(user_obj.get("userId") or slug).strip()
        if slug and uid:
            self._slug_to_uid[slug.lower()] = uid
            self._uid_to_slug[uid] = slug

        sup = supporting.get(slug.lower())
        fol = following.get(slug.lower())
        if sup:
            rel, tier_lbl, fee = "subscribed", sup.get("tier_label") or _format_jpy(sup.get("fee", 0)), sup.get("fee", 0)
        elif fol:
            rel, tier_lbl, fee = "following", "Following (Free)", 0
        elif self.is_logged_in():
            rel, tier_lbl, fee = "none", "", 0
        else:
            rel, tier_lbl, fee = "logged_out", "", 0

        return {
            "creator_id": uid,
            "slug": slug,
            "name": str(user_obj.get("name") or slug).strip(),
            "avatar_url": str(user_obj.get("iconUrl") or ""),
            "banner_url": str(raw.get("coverImageUrl") or ""),
            "url": self.build_creator_url(uid, slug),
            "viewer_relationship": rel,
            "viewer_tier_label": tier_lbl,
            "viewer_tier_fee": fee,
            "is_favorited": bool(sup),
        }

    # ── Profile, Plans & Posts ────────────────────────────────────────────────

    def _resolve_slug(self, parsed: URLParseResult) -> str:
        slug = str((parsed.extra_data or {}).get("slug") or "").strip()
        if slug:
            return slug
        uid = str(parsed.user_id or "").strip()
        if uid in self._uid_to_slug:
            return self._uid_to_slug[uid]
        return uid

    def _fetch_creator_plans(self, slug: str, cancel_event: Optional[threading.Event] = None) -> List[Dict[str, Any]]:
        if not slug:
            return []
        r = self._http.get(
            f"https://api.fanbox.cc/plan.listCreator?creatorId={quote(slug)}",
            cancel_event=cancel_event,
        )
        if r is not None and r.status_code == 200:
            try:
                plans = _extract_list((r.json() or {}).get("body"), "plans", "items")
                return [p for p in plans if isinstance(p, dict)]
            except Exception:
                pass
        return []

    def fetch_creator_profile(
        self,
        parsed: URLParseResult,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        slug = self._resolve_slug(parsed)
        if not slug and parsed.post_id:
            post = self.fetch_single_post(parsed, cancel_event=cancel_event)
            if post:
                slug = str(post.get("creator_slug") or "")
        if not slug:
            return {"id": parsed.user_id, "name": parsed.user_id, "service": "fanbox"}

        supporting, following = self._ensure_relationships(cancel_event=cancel_event) if self.is_logged_in() else ({}, {})
        resp = self._http.get(
            f"https://api.fanbox.cc/creator.get?creatorId={quote(slug)}",
            cancel_event=cancel_event,
        )
        if resp is None or resp.status_code != 200:
            return {"id": slug, "name": slug, "service": "fanbox", "slug": slug}

        try:
            body = (resp.json() or {}).get("body") or {}
        except Exception:
            body = {}
        item = self._format_creator_item(body, supporting, following)
        return {
            "id": item["creator_id"],
            "name": item["name"],
            "service": "fanbox",
            "slug": item["slug"],
            "avatar": item["avatar_url"],
            "banner": item["banner_url"],
            "url": item["url"],
            "viewer_relationship": item["viewer_relationship"],
            "viewer_tier_label": item["viewer_tier_label"],
            "viewer_tier_fee": item["viewer_tier_fee"],
            "is_direct_provider": True,
        }

    def _compute_post_access(
        self,
        raw_post: Dict[str, Any],
        plans: List[Dict[str, Any]],
        viewer_rel: str,
        viewer_tier_label: str,
    ) -> DirectAccessInfo:
        fee = int(raw_post.get("feeRequired") or 0)
        is_restricted = bool(raw_post.get("isRestricted", False))
        # Match plan title for the required JPY fee if available
        req_name = ""
        for pl in sorted(plans, key=lambda x: int(x.get("fee") or 0)):
            if int(pl.get("fee") or 0) >= fee and fee > 0:
                req_name = str(pl.get("title") or "").strip()
                break
        return make_access_info(
            is_free=(fee == 0 and not is_restricted),
            can_view=(not is_restricted),
            is_logged_in=self.is_logged_in(),
            platform_name=self.display_name,
            viewer_relationship=viewer_rel,
            required_tier_name=req_name,
            required_tier_price=_format_jpy(fee) if fee > 0 else "",
            viewer_tier_label=viewer_tier_label,
        )

    def _normalize_post(
        self,
        raw_post: Dict[str, Any],
        *,
        creator_uid: str,
        creator_slug: str,
        creator_name: str,
        access: DirectAccessInfo,
    ) -> Dict[str, Any]:
        pid = str(raw_post.get("id") or "").strip()
        title = str(raw_post.get("title") or f"Post {pid}").strip()
        published = normalize_post_date_ymd(raw_post.get("publishedDatetime") or raw_post.get("updatedDatetime"), fallback="")
        cover_url = str(raw_post.get("coverImageUrl") or "").strip()
        excerpt = str(raw_post.get("excerpt") or "").strip()
        tags = [str(t) for t in (raw_post.get("tags") or []) if t]

        attachments: List[Dict[str, Any]] = []
        body_text_parts: List[str] = []
        body = raw_post.get("body") if isinstance(raw_post.get("body"), dict) else None

        if access.is_downloadable and body:
            post_type = str(raw_post.get("type") or "").lower()
            if post_type == "image":
                if body.get("text"):
                    body_text_parts.append(str(body["text"]))
                for idx, img in enumerate(body.get("images") or []):
                    if isinstance(img, dict) and img.get("originalUrl"):
                        ext = str(img.get("extension") or "jpg").lstrip(".")
                        attachments.append({
                            "name": f"{img.get('id', f'image_{idx + 1}')}.{ext}",
                            "path": img["originalUrl"],
                            "url": img["originalUrl"],
                            "thumbnail": img.get("thumbnailUrl") or img["originalUrl"],
                        })
            elif post_type == "file":
                if body.get("text"):
                    body_text_parts.append(str(body["text"]))
                for fobj in body.get("files") or []:
                    if isinstance(fobj, dict) and fobj.get("url"):
                        fname = str(fobj.get("name") or fobj.get("id") or "file")
                        ext = str(fobj.get("extension") or "").lstrip(".")
                        if ext and not fname.lower().endswith("." + ext.lower()):
                            fname = f"{fname}.{ext}"
                        attachments.append({
                            "name": fname,
                            "path": fobj["url"],
                            "url": fobj["url"],
                            "bytes": int(fobj.get("size") or 0),
                        })
            elif post_type == "article":
                img_map = body.get("imageMap") if isinstance(body.get("imageMap"), dict) else {}
                file_map = body.get("fileMap") if isinstance(body.get("fileMap"), dict) else {}
                seen_ids = set()
                for blk in body.get("blocks") or []:
                    if not isinstance(blk, dict):
                        continue
                    btype = blk.get("type")
                    if btype in ("p", "header") and blk.get("text"):
                        body_text_parts.append(str(blk["text"]))
                    elif btype == "image" and blk.get("imageId"):
                        iid = str(blk["imageId"])
                        img = img_map.get(iid)
                        if isinstance(img, dict) and img.get("originalUrl") and iid not in seen_ids:
                            seen_ids.add(iid)
                            ext = str(img.get("extension") or "jpg").lstrip(".")
                            attachments.append({
                                "name": f"{iid}.{ext}",
                                "path": img["originalUrl"],
                                "url": img["originalUrl"],
                                "thumbnail": img.get("thumbnailUrl") or img["originalUrl"],
                            })
                    elif btype == "file" and blk.get("fileId"):
                        fid = str(blk["fileId"])
                        fobj = file_map.get(fid)
                        if isinstance(fobj, dict) and fobj.get("url") and fid not in seen_ids:
                            seen_ids.add(fid)
                            fname = str(fobj.get("name") or fid)
                            ext = str(fobj.get("extension") or "").lstrip(".")
                            if ext and not fname.lower().endswith("." + ext.lower()):
                                fname = f"{fname}.{ext}"
                            attachments.append({
                                "name": fname,
                                "path": fobj["url"],
                                "url": fobj["url"],
                                "bytes": int(fobj.get("size") or 0),
                            })
            elif post_type == "text":
                if body.get("text"):
                    body_text_parts.append(str(body["text"]))
            elif post_type == "video":
                if body.get("text"):
                    body_text_parts.append(str(body["text"]))
                vid = body.get("video") if isinstance(body.get("video"), dict) else {}
                if vid.get("videoId") and vid.get("serviceProvider") == "vimeo":
                    v_url = f"https://vimeo.com/{vid['videoId']}"
                    body_text_parts.append(v_url)
                elif vid.get("videoId") and vid.get("serviceProvider") == "youtube":
                    v_url = f"https://www.youtube.com/watch?v={vid['videoId']}"
                    body_text_parts.append(v_url)

        content_text = "\n\n".join(body_text_parts).strip() or excerpt
        main_file = attachments[0] if attachments else (
            {"name": os.path.basename(urlparse(cover_url).path) or "cover.jpg", "path": cover_url, "url": cover_url}
            if (cover_url and access.is_downloadable)
            else {}
        )
        rest_attachments = attachments[1:] if len(attachments) > 1 else []

        post_dict: Dict[str, Any] = {
            "id": pid,
            "user": creator_uid or creator_slug,
            "service": "fanbox",
            "domain": self.base_domain,
            "provider": self.provider_id,
            "creator_name": creator_name or creator_slug,
            "creator_slug": creator_slug,
            "title": title,
            "content": html_lib.escape(content_text).replace("\n", "<br>") if content_text else "",
            "published": published,
            "added": published,
            "tags": tags,
            "thumbnail": cover_url or (attachments[0].get("thumbnail", "") if attachments else ""),
            "file": main_file,
            "attachments": rest_attachments,
            "url": self.build_post_url(creator_uid, pid, creator_slug),
            "is_direct_provider": True,
            "fee_required": int(raw_post.get("feeRequired") or 0),
        }
        post_dict.update(access.to_dict())
        return post_dict

    def fetch_single_post(
        self,
        parsed: URLParseResult,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> Optional[Dict[str, Any]]:
        pid = str(parsed.post_id or "").strip()
        if not pid:
            return None
        resp = self._http.get(f"https://api.fanbox.cc/post.info?postId={quote(pid)}", cancel_event=cancel_event)
        if resp is None or resp.status_code != 200:
            return None
        try:
            body = (resp.json() or {}).get("body")
            if isinstance(body, dict) and isinstance(body.get("post"), dict):
                body = body["post"]
        except Exception:
            return None
        if not isinstance(body, dict) or not body.get("id"):
            return None

        slug = str(body.get("creatorId") or self._resolve_slug(parsed) or "").strip()
        user_obj = body.get("user") if isinstance(body.get("user"), dict) else {}
        uid = str(user_obj.get("userId") or self._slug_to_uid.get(slug.lower(), "") or slug).strip()
        cname = str(user_obj.get("name") or slug).strip()

        supporting, following = self._ensure_relationships(cancel_event=cancel_event) if self.is_logged_in() else ({}, {})
        sup = supporting.get(slug.lower())
        if sup:
            v_rel, v_lbl = "subscribed", sup.get("tier_label") or _format_jpy(sup.get("fee", 0))
        elif slug.lower() in following:
            v_rel, v_lbl = "following", "Following (Free)"
        else:
            v_rel, v_lbl = ("none" if self.is_logged_in() else "logged_out"), ""

        plans = self._fetch_creator_plans(slug, cancel_event=cancel_event) if body.get("isRestricted") else []
        access = self._compute_post_access(body, plans, v_rel, v_lbl)
        return self._normalize_post(body, creator_uid=uid, creator_slug=slug, creator_name=cname, access=access)

    def fetch_creator_posts(
        self,
        parsed: URLParseResult,
        *,
        page_start: int = 1,
        page_end: int = 999999,
        progress_callback: Optional[Callable] = None,
        cancel_event: Optional[threading.Event] = None,
        date_after: str = "",
        date_before: str = "",
        include_locked: bool = True,
        hydrate_bodies: bool = True,
    ) -> List[Dict[str, Any]]:
        profile = self.fetch_creator_profile(parsed, cancel_event=cancel_event)
        slug = str(profile.get("slug") or self._resolve_slug(parsed) or "").strip()
        uid = str(profile.get("id") or slug).strip()
        cname = str(profile.get("name") or slug).strip()
        viewer_rel = str(profile.get("viewer_relationship") or ("none" if self.is_logged_in() else "logged_out"))
        viewer_tier = str(profile.get("viewer_tier_label") or "")

        if not slug:
            return []

        plans = self._fetch_creator_plans(slug, cancel_event=cancel_event)
        r_pages = self._http.get(
            f"https://api.fanbox.cc/post.paginateCreator?creatorId={quote(slug)}",
            cancel_event=cancel_event,
        )
        page_urls: List[str] = []
        if r_pages is not None and r_pages.status_code == 200:
            try:
                raw_pages = _extract_list((r_pages.json() or {}).get("body"), "pageUrls", "pages", "items")
                page_urls = [str(u) for u in raw_pages if isinstance(u, str) and u]
            except Exception:
                pass
        if not page_urls:
            page_urls = [f"https://api.fanbox.cc/post.listCreator?creatorId={quote(slug)}&limit=10"]

        start_idx = max(0, int(page_start or 1) - 1)
        end_idx = min(len(page_urls), int(page_end or len(page_urls)))
        selected_pages = page_urls[start_idx:end_idx]

        posts_out: List[Dict[str, Any]] = []
        for page_num, purl in enumerate(selected_pages, start=start_idx + 1):
            if cancel_event and cancel_event.is_set():
                break
            r = self._http.get(purl, cancel_event=cancel_event)
            if r is None or r.status_code != 200:
                break
            try:
                raw_items = _extract_list((r.json() or {}).get("body"), "posts", "items")
            except Exception:
                raw_items = []

            for raw_p in raw_items:
                if cancel_event and cancel_event.is_set():
                    break
                if not isinstance(raw_p, dict):
                    continue
                pub = normalize_post_date_ymd(raw_p.get("publishedDatetime"), fallback="")
                if date_before and pub and pub > date_before:
                    continue
                if date_after and pub and pub < date_after:
                    continue

                access = self._compute_post_access(raw_p, plans, viewer_rel, viewer_tier)
                if not include_locked and access.is_locked:
                    continue

                # Hydrate full post body via post.info only when needed (skipped during fast Browser grid paging)
                full_raw = raw_p
                if hydrate_bodies and access.is_downloadable and not raw_p.get("body") and raw_p.get("id"):
                    r_info = self._http.get(
                        f"https://api.fanbox.cc/post.info?postId={quote(str(raw_p['id']))}",
                        cancel_event=cancel_event,
                    )
                    if r_info is not None and r_info.status_code == 200:
                        try:
                            info_body = (r_info.json() or {}).get("body")
                            if isinstance(info_body, dict) and isinstance(info_body.get("post"), dict):
                                info_body = info_body["post"]
                            if isinstance(info_body, dict) and info_body.get("id"):
                                full_raw = info_body
                        except Exception:
                            pass

                posts_out.append(
                    self._normalize_post(
                        full_raw,
                        creator_uid=uid,
                        creator_slug=slug,
                        creator_name=cname,
                        access=access,
                    )
                )

            if progress_callback:
                try:
                    progress_callback(page_num, len(posts_out))
                except Exception:
                    pass

        return posts_out
