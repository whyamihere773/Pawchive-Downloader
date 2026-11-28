"""
Patreon Direct Authenticated Provider (`patreon`).

Supports:
- Creator URLs: `https://www.patreon.com/<vanity>`, `https://www.patreon.com/c/<vanity>`,
  `https://www.patreon.com/user?u=<numeric_id>`
- Single Post URLs: `https://www.patreon.com/posts/<slug>-<id>`, `https://www.patreon.com/posts/<id>`
- `curl_cffi` Chrome TLS impersonation + vault cookie (`session_id`, `cf_clearance`) + matched `User-Agent`
- Canonical numeric creator `user_id` resolution (matching Kemono/Pawchive `patreon/user/<id>` so
  existing Archive DB hashes and creator folders deduplicate automatically!)
- Exact tier name & price comparison (`free` / `unlocked` / `locked_login` / `locked_not_subscribed` / `locked_higher_tier`)
- Full media extraction: `post_file`, `attachments`, `images`, `audio`, inline HTML body images,
  plus Patreon native HLS videos (`.m3u8`) and private Vimeo embeds flagged for `yt-dlp` with cookies/Referer
- Lazy refresh hook (`refresh_expiring_media_url`) for expired signed `patreonusercontent.com` URLs
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, urlparse

from core.filter_options import normalize_post_date_ymd
from core.logger import logger
from core.parser import URLParseResult
from core.providers import PATREON
from services.direct_providers.base import (
    BaseDirectProvider,
    DirectAccessInfo,
    DirectBrowsePage,
    DirectHttpClient,
    make_access_info,
)
from services.direct_providers.registry import register_direct_provider

_PATREON_POST_RE = re.compile(
    r"^https?://(?:www\.)?patreon\.com/(?:(?:c|cw)/[^/?#]+/|[^/?#]+/)?posts/(?:[^/?#]*-)?(?P<post_id>\d+)(?:/|\?|$)",
    re.IGNORECASE,
)
_PATREON_CAMPAIGN_VANITY_RE = re.compile(
    r"^https?://(?:www\.)?patreon\.com/(?:c/|cw/)?(?P<vanity>[a-zA-Z0-9_.-]+)(?:/(?:posts|home|collections|about|membership))?(?:/|\?.*)?$",
    re.IGNORECASE,
)
_RESERVED_PATHS = {
    "login", "signup", "home", "posts", "user", "api", "search", "explore",
    "settings", "memberships", "notifications", "messages", "creators", "about", "policy",
}


def _format_cents(cents: int, currency: str = "USD") -> str:
    try:
        val = int(cents or 0)
        if val <= 0:
            return "Free"
        dollars = val / 100.0
        sym = "$" if (currency or "USD").upper() == "USD" else f"{currency.upper()} "
        return f"{sym}{dollars:.0f}/mo" if dollars.is_integer() else f"{sym}{dollars:.2f}/mo"
    except Exception:
        return ""


def _index_included(payload: Dict[str, Any]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    idx: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for inc in (payload or {}).get("included") or []:
        if isinstance(inc, dict) and inc.get("type") and inc.get("id") is not None:
            idx[(str(inc["type"]), str(inc["id"]))] = inc
    return idx


@register_direct_provider
class PatreonDirectProvider(BaseDirectProvider):
    """Direct authenticated provider for Patreon (`patreon.com`)."""

    provider_id = PATREON
    display_name = "Patreon"
    service_name = "patreon"
    base_domain = "www.patreon.com"
    login_url = "https://www.patreon.com/login"
    required_cookie_names = ("session_id",)
    capture_domains = ("patreon.com",)
    accent_color = "#F97316"
    badge_icon = "🎨"
    browser_order = 200

    def __init__(self):
        self._http = DirectHttpClient(
            provider_id=self.provider_id,
            display_name=self.display_name,
            base_domain=self.base_domain,
            use_curl_cffi=True,
            default_headers={
                "Referer": "https://www.patreon.com/",
                "Origin": "https://www.patreon.com",
                "Accept": "application/json, text/plain, */*",
            },
        )
        self._cache_lock = threading.RLock()
        self._memberships_by_cid: Dict[str, Dict[str, Any]] = {}
        self._memberships_by_uid: Dict[str, Dict[str, Any]] = {}
        self._campaign_cache: Dict[str, Dict[str, Any]] = {}
        self._cursor_cache: Dict[Tuple[str, int], Tuple[float, Dict[int, str]]] = {}
        self._mem_cache_ts: float = 0.0
        self._mem_cache_cookie: str = ""

    def invalidate_caches(self) -> None:
        with self._cache_lock:
            self._memberships_by_cid.clear()
            self._memberships_by_uid.clear()
            self._cursor_cache.clear()
            self._mem_cache_ts = 0.0
            self._mem_cache_cookie = ""

    def parse_url(self, url: str) -> Optional[URLParseResult]:
        clean = (url or "").strip()
        if not clean or "patreon.com" not in clean.lower():
            return None

        # 1. Single post URL
        m_post = _PATREON_POST_RE.match(clean)
        if m_post:
            pid = m_post.group("post_id")
            return URLParseResult(
                domain="www.patreon.com",
                service="patreon",
                user_id="",
                post_id=pid,
                raw_url=clean,
                is_valid=True,
                provider=self.provider_id,
                extra_data={"direct_provider": self.provider_id},
            )

        # 2. User ID URL (`patreon.com/user?u=12345` or `patreon.com/user/creators?u=12345`)
        parsed_u = urlparse(clean)
        qs = parse_qs(parsed_u.query)
        if qs.get("u") and qs["u"][0].isdigit():
            uid = qs["u"][0]
            return URLParseResult(
                domain="www.patreon.com",
                service="patreon",
                user_id=uid,
                post_id=None,
                raw_url=clean,
                is_valid=True,
                provider=self.provider_id,
                extra_data={"creator_user_id": uid, "direct_provider": self.provider_id},
            )

        # 3. Vanity / campaign URL (`patreon.com/c/example_creator` or `patreon.com/example_creator`)
        m_van = _PATREON_CAMPAIGN_VANITY_RE.match(clean)
        if m_van:
            vanity = m_van.group("vanity").strip()
            if vanity.lower() not in _RESERVED_PATHS:
                return URLParseResult(
                    domain="www.patreon.com",
                    service="patreon",
                    user_id=vanity,
                    post_id=None,
                    raw_url=clean,
                    is_valid=True,
                    provider=self.provider_id,
                    extra_data={"vanity": vanity, "slug": vanity, "direct_provider": self.provider_id},
                )

        return None

    def build_creator_url(self, creator_id: str, slug: str = "") -> str:
        if slug and not slug.isdigit():
            return f"https://www.patreon.com/{slug}"
        if str(creator_id).isdigit():
            return f"https://www.patreon.com/user?u={creator_id}"
        return f"https://www.patreon.com/{creator_id}"

    def build_post_url(self, creator_id: str, post_id: str, slug: str = "") -> str:
        return f"https://www.patreon.com/posts/{post_id}"

    # ── Session Validation ────────────────────────────────────────────────────

    def validate_session(self, cookie: str = "", user_agent: str = "") -> Tuple[bool, str, Dict[str, Any]]:
        c_str = (cookie or "").strip()
        if not c_str:
            c_str, _ = self._http.get_auth_context()
        if not c_str:
            return False, "No Patreon session cookie configured.", {}
        if "=" not in c_str:
            c_str = f"session_id={c_str}"

        headers = {
            "Referer": "https://www.patreon.com/",
            "Accept": "application/json, text/plain, */*",
            "Cookie": c_str,
        }
        if user_agent:
            headers["User-Agent"] = user_agent

        resp = self._http.get(
            "https://www.patreon.com/api/current_user",
            extra_headers=headers,
            timeout=15,
            pace=False,
        )
        if resp is None:
            return False, "Could not reach patreon.com.", {}
        if resp.status_code == 200:
            try:
                data = (resp.json() or {}).get("data") or {}
                attrs = data.get("attributes") or {}
                uname = str(attrs.get("full_name") or attrs.get("vanity") or attrs.get("email") or "").strip()
                if data.get("id"):
                    msg = f"Patreon session active ({uname})" if uname else "Patreon session active."
                    return True, msg, {"username": uname, "user_id": str(data["id"])}
            except Exception:
                pass
            return False, "Patreon session is not signed in. Please sign in again.", {}
        if resp.status_code == 401:
            return False, "Patreon session expired (HTTP 401). Please sign in again.", {}
        if resp.status_code == 403:
            return False, "Cloudflare verification blocked the check (HTTP 403). Use the in-app Sign In window to refresh clearance.", {}
        return False, f"Patreon returned HTTP {resp.status_code}.", {}

    # ── Viewer Memberships & Following ────────────────────────────────────────

    def _ensure_memberships(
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
                and self._mem_cache_cookie == cookie
                and (time.monotonic() - self._mem_cache_ts) < 90.0
            ):
                return dict(self._memberships_by_cid), dict(self._memberships_by_uid)

        url = (
            "https://www.patreon.com/api/current_user"
            "?include=active_memberships.campaign,active_memberships.campaign.creator,"
            "active_memberships.currently_entitled_tiers,pledges.creator,follows.followed"
            "&json-api-version=1.0"
        )
        resp = self._http.get(url, cancel_event=cancel_event)
        by_cid: Dict[str, Dict[str, Any]] = {}
        by_uid: Dict[str, Dict[str, Any]] = {}

        if resp is not None and resp.status_code == 200:
            try:
                payload = resp.json() or {}
                inc = _index_included(payload)
                for (otype, oid), obj in inc.items():
                    if otype != "member":
                        continue
                    attrs = obj.get("attributes") or {}
                    rels = obj.get("relationships") or {}
                    camp_ref = ((rels.get("campaign") or {}).get("data") or {})
                    cid = re.sub(r"^campaign_", "", str(camp_ref.get("id") or "").strip())
                    if not cid:
                        continue
                    camp = inc.get(("campaign", cid)) or {}
                    cattrs = camp.get("attributes") or {}
                    crel = ((camp.get("relationships") or {}).get("creator") or {}).get("data") or {}
                    uid = str(crel.get("id") or cid).strip()

                    status = str(attrs.get("patron_status") or "").lower()
                    entitled_cents = int(
                        attrs.get("currently_entitled_amount_cents")
                        or attrs.get("campaign_pledge_amount_cents")
                        or attrs.get("pledge_amount_cents")
                        or 0
                    )
                    tier_refs = (rels.get("currently_entitled_tiers") or {}).get("data") or []
                    tier_names: List[str] = []
                    max_tier_cents = entitled_cents
                    for tr in tier_refs:
                        t_obj = inc.get(("tier", str(tr.get("id") or ""))) or inc.get(("reward", str(tr.get("id") or ""))) or {}
                        t_attrs = t_obj.get("attributes") or {}
                        if t_attrs.get("title"):
                            tier_names.append(str(t_attrs["title"]).strip())
                        max_tier_cents = max(max_tier_cents, int(t_attrs.get("amount_cents") or 0))

                    currency = str(cattrs.get("currency") or attrs.get("campaign_currency") or "USD")
                    is_sub = status == "active_patron" or max_tier_cents > 0
                    is_fol = (
                        bool(attrs.get("is_follower"))
                        or bool(attrs.get("is_free_member"))
                        or bool(attrs.get("is_free_trial"))
                        or status == "former_patron"
                    )
                    rel_kind = "subscribed" if is_sub else ("following" if is_fol else "none")
                    tier_lbl = ""
                    if is_sub:
                        tname = tier_names[0] if tier_names else ""
                        pstr = _format_cents(max_tier_cents, currency)
                        tier_lbl = f"{tname} ({pstr})" if (tname and pstr) else (tname or pstr)
                    elif is_fol:
                        tier_lbl = "Following (Free)"

                    vanity = str(cattrs.get("vanity") or "").strip()
                    if not vanity and cattrs.get("url"):
                        m_v = _PATREON_CAMPAIGN_VANITY_RE.match(str(cattrs["url"]))
                        if m_v and m_v.group("vanity").lower() not in _RESERVED_PATHS:
                            vanity = m_v.group("vanity").strip()
                    name = str(cattrs.get("name") or cattrs.get("creation_name") or vanity or uid).strip()
                    rec = {
                        "campaign_id": cid,
                        "creator_id": uid,
                        "slug": vanity or uid,
                        "name": name,
                        "avatar_url": str(cattrs.get("avatar_photo_url") or cattrs.get("image_small_url") or ""),
                        "banner_url": str(cattrs.get("cover_photo_url") or ""),
                        "url": str(cattrs.get("url") or self.build_creator_url(uid, vanity)),
                        "post_count": int(cattrs.get("creation_count") or 0),
                        "viewer_relationship": rel_kind,
                        "viewer_tier_label": tier_lbl,
                        "viewer_tier_cents": max_tier_cents,
                        "currency": currency,
                        "is_favorited": is_sub,
                    }
                    by_cid[cid] = rec
                    by_uid[uid] = rec
                    if vanity:
                        by_uid[vanity.lower()] = rec
                    self._campaign_cache[cid] = dict(rec)
                    self._campaign_cache[uid] = dict(rec)
                    if vanity:
                        self._campaign_cache[vanity.lower()] = dict(rec)
            except Exception as e:
                logger.debug(f"[Patreon] Failed parsing memberships: {e}", category="api")

        with self._cache_lock:
            self._memberships_by_cid = by_cid
            self._memberships_by_uid = by_uid
            self._mem_cache_ts = time.monotonic()
            self._mem_cache_cookie = cookie
        return dict(by_cid), dict(by_uid)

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
                error="Sign in to Patreon to view your memberships and followed creators.",
            )
        by_cid, _ = self._ensure_memberships(cancel_event=cancel_event)
        items: List[Dict[str, Any]] = []
        for rec in by_cid.values():
            rel = rec.get("viewer_relationship")
            if rel == "subscribed" or (include_following and rel == "following"):
                items.append(dict(rec))
        items.sort(key=lambda x: (0 if x.get("viewer_relationship") == "subscribed" else 1, x.get("name", "").lower()))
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
        by_cid, _ = self._ensure_memberships(cancel_event=cancel_event) if self.is_logged_in() else ({}, {})
        if not q:
            return DirectBrowsePage(
                items=[],
                total=0,
                has_more=False,
                error="Enter a Patreon creator name or vanity URL in the search bar to browse.",
            )

        resp = self._http.get(
            "https://www.patreon.com/api/search",
            params={"q": q, "json-api-version": "1.0"},
            cancel_event=cancel_event,
        )
        items: List[Dict[str, Any]] = []
        if resp is not None and resp.status_code == 200:
            try:
                payload = resp.json() or {}
                for obj in payload.get("data") or []:
                    if not isinstance(obj, dict):
                        continue
                    attrs = obj.get("attributes") or {}
                    raw_id = str(obj.get("id") or "").strip()
                    m_num = re.search(r"(\d+)$", raw_id)
                    cid = m_num.group(1) if m_num else raw_id
                    url = str(attrs.get("url") or self.build_creator_url(cid, ""))
                    vanity = str(attrs.get("vanity") or "").strip()
                    if not vanity and url:
                        m_v = _PATREON_CAMPAIGN_VANITY_RE.match(url)
                        if m_v and m_v.group("vanity").lower() not in _RESERVED_PATHS:
                            vanity = m_v.group("vanity").strip()
                    mem = by_cid.get(cid)
                    uid = mem["creator_id"] if mem else cid
                    rec = {
                        "campaign_id": cid,
                        "creator_id": uid,
                        "slug": vanity or cid,
                        "name": str(attrs.get("creator_name") or attrs.get("name") or attrs.get("creation_name") or vanity or cid).strip(),
                        "avatar_url": str(attrs.get("avatar_photo_url") or attrs.get("thumb") or ""),
                        "banner_url": str(attrs.get("cover_photo_url") or ""),
                        "url": url,
                        "viewer_relationship": mem["viewer_relationship"] if mem else ("none" if self.is_logged_in() else "logged_out"),
                        "viewer_tier_label": mem["viewer_tier_label"] if mem else "",
                        "is_favorited": bool(mem and mem.get("viewer_relationship") == "subscribed"),
                    }
                    items.append(rec)
                    if cid.isdigit():
                        with self._cache_lock:
                            self._campaign_cache[cid] = dict(rec)
                            self._campaign_cache[uid] = dict(rec)
                            if vanity:
                                self._campaign_cache[vanity.lower()] = dict(rec)
            except Exception as e:
                logger.debug(f"[Patreon] Search parse error: {e}", category="api")

        sliced = items[offset : offset + limit] if offset < len(items) else []
        return DirectBrowsePage(items=sliced, total=len(items), has_more=(offset + len(sliced)) < len(items))

    # ── Campaign & Canonical Creator User ID Resolution ───────────────────────

    def _resolve_campaign(
        self,
        parsed: URLParseResult,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        extra = parsed.extra_data or {}
        explicit_cid = re.sub(r"^campaign_", "", str(extra.get("campaign_id") or "").strip())
        vanity = str(extra.get("vanity") or extra.get("slug") or "").strip()
        uid_hint = re.sub(r"^campaign_", "", str(extra.get("creator_user_id") or parsed.user_id or "").strip())
        cache_keys = [k for k in (explicit_cid, uid_hint, vanity.lower()) if k]

        with self._cache_lock:
            for ck in cache_keys:
                if ck in self._campaign_cache and str(self._campaign_cache[ck].get("campaign_id") or "").isdigit():
                    return dict(self._campaign_cache[ck])

        by_cid, by_uid = self._ensure_memberships(cancel_event=cancel_event) if self.is_logged_in() else ({}, {})
        mem = by_cid.get(explicit_cid) or by_cid.get(uid_hint) or by_uid.get(uid_hint) or by_uid.get(vanity.lower())
        if mem:
            with self._cache_lock:
                for ck in cache_keys:
                    self._campaign_cache[ck] = dict(mem)
            return dict(mem)

        # If we already know the numeric campaign_id (e.g. from search), query /api/campaigns/<id> directly
        if explicit_cid.isdigit():
            r_camp = self._http.get(
                f"https://www.patreon.com/api/campaigns/{explicit_cid}?include=creator,rewards&json-api-version=1.0",
                cancel_event=cancel_event,
            )
            if r_camp is not None and r_camp.status_code == 200:
                try:
                    cdata = (r_camp.json() or {}).get("data") or {}
                    cattrs = cdata.get("attributes") or {}
                    crel = ((cdata.get("relationships") or {}).get("creator") or {}).get("data") or {}
                    c_uid = str(crel.get("id") or explicit_cid)
                    c_van = str(cattrs.get("vanity") or vanity)
                    res_direct = {
                        "campaign_id": explicit_cid,
                        "creator_id": c_uid,
                        "slug": c_van or c_uid,
                        "name": str(cattrs.get("name") or cattrs.get("creation_name") or c_van or c_uid).strip(),
                        "avatar_url": str(cattrs.get("avatar_photo_url") or ""),
                        "banner_url": str(cattrs.get("cover_photo_url") or ""),
                        "url": str(cattrs.get("url") or self.build_creator_url(c_uid, c_van)),
                        "viewer_relationship": "none" if self.is_logged_in() else "logged_out",
                        "viewer_tier_label": "",
                        "viewer_tier_cents": 0,
                        "currency": str(cattrs.get("currency") or "USD"),
                    }
                    with self._cache_lock:
                        self._campaign_cache[explicit_cid] = dict(res_direct)
                        self._campaign_cache[c_uid] = dict(res_direct)
                    return res_direct
                except Exception:
                    pass

        cache_key = (vanity or uid_hint).lower()

        # Scrape campaign_id and canonical creator_id from the creator page bootstrap JSON
        page_url = self.build_creator_url(uid_hint, vanity)
        resp = self._http.get(
            page_url,
            extra_headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
            cancel_event=cancel_event,
        )
        campaign_id = ""
        creator_uid = uid_hint if uid_hint.isdigit() else ""
        cname = vanity or uid_hint
        avatar = ""
        banner = ""
        if resp is not None and resp.status_code == 200:
            html_txt = resp.text or ""
            m_cid = re.search(r'"campaign"\s*:\s*\{\s*"data"\s*:\s*\{\s*"id"\s*:\s*"(\d+)"', html_txt) or re.search(
                r'https://www\.patreon\.com/api/campaigns/(\d+)', html_txt
            )
            if m_cid:
                campaign_id = m_cid.group(1)
            m_uid = re.search(r'"creator"\s*:\s*\{\s*"data"\s*:\s*\{\s*"id"\s*:\s*"(\d+)"', html_txt)
            if m_uid:
                creator_uid = m_uid.group(1)
            m_name = re.search(r'<meta\s+property=["\']og:title["\']\s+content=["\']([^"\']+)["\']', html_txt, re.I)
            if m_name:
                cname = re.sub(r"\s*\|\s*Patreon.*$", "", m_name.group(1), flags=re.I).strip() or cname
            m_av = re.search(r'<meta\s+property=["\']og:image["\']\s+content=["\']([^"\']+)["\']', html_txt, re.I)
            if m_av:
                avatar = m_av.group(1)

        if campaign_id:
            r_camp = self._http.get(
                f"https://www.patreon.com/api/campaigns/{campaign_id}?include=creator,rewards",
                cancel_event=cancel_event,
            )
            if r_camp is not None and r_camp.status_code == 200:
                try:
                    cjson = r_camp.json() or {}
                    cdata = cjson.get("data") or {}
                    cattrs = cdata.get("attributes") or {}
                    crel = ((cdata.get("relationships") or {}).get("creator") or {}).get("data") or {}
                    if crel.get("id"):
                        creator_uid = str(crel["id"])
                    cname = str(cattrs.get("name") or cattrs.get("creation_name") or cname).strip()
                    avatar = str(cattrs.get("avatar_photo_url") or avatar)
                    banner = str(cattrs.get("cover_photo_url") or banner)
                    vanity = str(cattrs.get("vanity") or vanity)
                except Exception:
                    pass

        mem2 = by_cid.get(campaign_id) or by_uid.get(creator_uid)
        result = {
            "campaign_id": campaign_id,
            "creator_id": creator_uid or campaign_id or vanity,
            "slug": vanity or creator_uid or campaign_id,
            "name": cname,
            "avatar_url": avatar,
            "banner_url": banner,
            "url": self.build_creator_url(creator_uid or campaign_id, vanity),
            "viewer_relationship": mem2["viewer_relationship"] if mem2 else ("none" if self.is_logged_in() else "logged_out"),
            "viewer_tier_label": mem2["viewer_tier_label"] if mem2 else "",
            "viewer_tier_cents": mem2["viewer_tier_cents"] if mem2 else 0,
            "currency": mem2.get("currency", "USD") if mem2 else "USD",
        }
        if cache_key and campaign_id:
            with self._cache_lock:
                self._campaign_cache[cache_key] = dict(result)
        return result

    def fetch_creator_profile(
        self,
        parsed: URLParseResult,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        camp = self._resolve_campaign(parsed, cancel_event=cancel_event)
        return {
            "id": camp["creator_id"],
            "campaign_id": camp["campaign_id"],
            "name": camp["name"],
            "service": "patreon",
            "slug": camp["slug"],
            "avatar": camp["avatar_url"],
            "banner": camp["banner_url"],
            "url": camp["url"],
            "viewer_relationship": camp["viewer_relationship"],
            "viewer_tier_label": camp["viewer_tier_label"],
            "is_direct_provider": True,
        }

    # ── Post Normalization, Tier Comparison & Media Extraction ────────────────

    def _compute_post_access(
        self,
        post_obj: Dict[str, Any],
        inc: Dict[Tuple[str, str], Dict[str, Any]],
        viewer_rel: str,
        viewer_tier_label: str,
        currency: str = "USD",
    ) -> DirectAccessInfo:
        attrs = post_obj.get("attributes") or {}
        is_paid = bool(attrs.get("is_paid", False))
        min_cents = int(attrs.get("min_cents_pledged_to_view") or 0)
        can_view = bool(attrs.get("current_user_can_view", not is_paid))

        # Resolve required tier title from JSON:API relationships
        tier_name = ""
        tier_refs = ((post_obj.get("relationships") or {}).get("access_rules") or {}).get("data") or []
        tier_objs = ((post_obj.get("relationships") or {}).get("tiers") or {}).get("data") or []
        for tr in tier_objs:
            to = inc.get(("tier", str(tr.get("id") or ""))) or inc.get(("reward", str(tr.get("id") or ""))) or {}
            ta = to.get("attributes") or {}
            if ta.get("title"):
                tier_name = str(ta["title"]).strip()
                if not min_cents and ta.get("amount_cents"):
                    min_cents = int(ta["amount_cents"])
                break
        if not tier_name:
            for ar in tier_refs:
                ao = inc.get(("access-rule", str(ar.get("id") or ""))) or {}
                aa = ao.get("attributes") or {}
                if not min_cents and aa.get("amount_cents"):
                    min_cents = int(aa["amount_cents"])

        is_free = (not is_paid and min_cents == 0 and can_view)
        return make_access_info(
            is_free=is_free,
            can_view=can_view,
            is_logged_in=self.is_logged_in(),
            platform_name=self.display_name,
            viewer_relationship=viewer_rel,
            required_tier_name=tier_name,
            required_tier_price=_format_cents(min_cents, currency) if min_cents > 0 else "",
            viewer_tier_label=viewer_tier_label,
        )

    def _normalize_post(
        self,
        post_obj: Dict[str, Any],
        inc: Dict[Tuple[str, str], Dict[str, Any]],
        *,
        creator_uid: str,
        creator_slug: str,
        creator_name: str,
        access: DirectAccessInfo,
    ) -> Dict[str, Any]:
        pid = str(post_obj.get("id") or "").strip()
        attrs = post_obj.get("attributes") or {}
        rels = post_obj.get("relationships") or {}
        title = str(attrs.get("title") or f"Post {pid}").strip()
        published = normalize_post_date_ymd(attrs.get("published_at"), fallback="")
        content_html = str(attrs.get("content") or attrs.get("teaser_text") or "")
        raw_post_url = str(attrs.get("url") or "").strip()
        if raw_post_url.startswith("/"):
            raw_post_url = f"https://www.patreon.com{raw_post_url}"
        post_url = raw_post_url or self.build_post_url(creator_uid, pid)

        thumb = ""
        img_obj = attrs.get("image")
        if isinstance(img_obj, dict):
            thumb = str(img_obj.get("thumb_url") or img_obj.get("url") or "")

        tags: List[str] = []
        for tag_ref in (rels.get("user_defined_tags") or {}).get("data") or []:
            to = inc.get(("post_tag", str(tag_ref.get("id") or ""))) or {}
            val = (to.get("attributes") or {}).get("value")
            if val:
                tags.append(str(val))

        attachments: List[Dict[str, Any]] = []
        seen_urls = set()

        def _add_att(name: str, url: str, *, thumb_u: str = "", size_b: int = 0, is_ytdlp: bool = False):
            u = (url or "").strip()
            if not u or u in seen_urls:
                return
            seen_urls.add(u)
            item: Dict[str, Any] = {
                "name": name or os.path.basename(urlparse(u).path) or "file",
                "path": u,
                "url": u,
                "bytes": int(size_b or 0),
            }
            if thumb_u:
                item["thumbnail"] = thumb_u
            if is_ytdlp:
                item["is_ytdlp"] = True
            attachments.append(item)

        if access.is_downloadable:
            # 1. Primary post_file (audio/video/image/HLS stream)
            pf = attrs.get("post_file")
            if isinstance(pf, dict) and pf.get("url"):
                pf_url = str(pf["url"])
                is_hls = ".m3u8" in pf_url.lower()
                pf_name = str(pf.get("name") or (f"{title}.mp4" if is_hls else os.path.basename(urlparse(pf_url).path)))
                _add_att(pf_name, pf_url, thumb_u=thumb, is_ytdlp=is_hls)

            # 2. Included media & images relationships
            for rel_key in ("images", "media", "attachments_media", "audio"):
                for ref in (rels.get(rel_key) or {}).get("data") or []:
                    mo = inc.get((str(ref.get("type") or "media"), str(ref.get("id") or ""))) or {}
                    ma = mo.get("attributes") or {}
                    dl_url = str(ma.get("download_url") or "")
                    if not dl_url and isinstance(ma.get("image_urls"), dict):
                        dl_url = str(ma["image_urls"].get("original") or ma["image_urls"].get("default") or "")
                    if dl_url:
                        mname = str(ma.get("file_name") or f"media_{ref.get('id')}.jpg")
                        mthumb = ""
                        if isinstance(ma.get("image_urls"), dict):
                            mthumb = str(ma["image_urls"].get("thumbnail") or ma["image_urls"].get("default") or "")
                        _add_att(mname, dl_url, thumb_u=mthumb, size_b=int(ma.get("size_bytes") or 0))

            # 3. Direct file attachments relationship
            for ref in (rels.get("attachments") or {}).get("data") or []:
                ao = inc.get((str(ref.get("type") or "attachment"), str(ref.get("id") or ""))) or {}
                aa = ao.get("attributes") or {}
                if aa.get("url"):
                    _add_att(str(aa.get("name") or f"attachment_{ref.get('id')}"), str(aa["url"]))

            # 4. Private Vimeo / external video embed
            embed = attrs.get("embed")
            if isinstance(embed, dict) and embed.get("url"):
                eurl = str(embed["url"])
                if any(h in eurl.lower() for h in ("vimeo.com", "youtu.be", "youtube.com")):
                    _add_att(f"{title}.mp4", eurl, thumb_u=thumb, is_ytdlp=True)

        main_file = attachments[0] if attachments else {}
        rest_atts = attachments[1:] if len(attachments) > 1 else []

        post_dict: Dict[str, Any] = {
            "id": pid,
            "user": creator_uid or creator_slug,
            "service": "patreon",
            "domain": self.base_domain,
            "provider": self.provider_id,
            "creator_name": creator_name or creator_slug,
            "creator_slug": creator_slug,
            "title": title,
            "content": content_html,
            "published": published,
            "added": published,
            "tags": tags,
            "thumbnail": thumb or (attachments[0].get("thumbnail", "") if attachments else ""),
            "file": main_file,
            "attachments": rest_atts,
            "url": post_url,
            "is_direct_provider": True,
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
        url = (
            f"https://www.patreon.com/api/posts/{quote(pid)}"
            "?include=attachments,attachments_media,images,media,audio,campaign,campaign.creator,tiers,access_rules,user_defined_tags"
            "&json-api-version=1.0"
        )
        resp = self._http.get(url, cancel_event=cancel_event)
        if resp is None or resp.status_code != 200:
            return None
        try:
            payload = resp.json() or {}
            post_obj = payload.get("data")
        except Exception:
            return None
        if not isinstance(post_obj, dict):
            return None

        inc = _index_included(payload)
        camp_ref = ((post_obj.get("relationships") or {}).get("campaign") or {}).get("data") or {}
        cid = str(camp_ref.get("id") or "")
        camp = inc.get(("campaign", cid)) or {}
        cattrs = camp.get("attributes") or {}
        crel = ((camp.get("relationships") or {}).get("creator") or {}).get("data") or {}
        uid = str(crel.get("id") or cid or parsed.user_id or "")
        vanity = str(cattrs.get("vanity") or "")
        cname = str(cattrs.get("name") or cattrs.get("creation_name") or vanity or uid)
        currency = str(cattrs.get("currency") or "USD")

        by_cid, by_uid = self._ensure_memberships(cancel_event=cancel_event) if self.is_logged_in() else ({}, {})
        mem = by_cid.get(cid) or by_uid.get(uid)
        v_rel = mem["viewer_relationship"] if mem else ("none" if self.is_logged_in() else "logged_out")
        v_lbl = mem["viewer_tier_label"] if mem else ""

        access = self._compute_post_access(post_obj, inc, v_rel, v_lbl, currency=currency)
        return self._normalize_post(post_obj, inc, creator_uid=uid, creator_slug=vanity or uid, creator_name=cname, access=access)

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
        lightweight: bool = False,
    ) -> List[Dict[str, Any]]:
        camp = self._resolve_campaign(parsed, cancel_event=cancel_event)
        campaign_id = str(camp.get("campaign_id") or "")
        creator_uid = str(camp.get("creator_id") or parsed.user_id or "")
        slug = str(camp.get("slug") or creator_uid)
        cname = str(camp.get("name") or slug)
        v_rel = str(camp.get("viewer_relationship") or ("none" if self.is_logged_in() else "logged_out"))
        v_lbl = str(camp.get("viewer_tier_label") or "")
        currency = str(camp.get("currency") or "USD")

        if not campaign_id:
            return []

        start_p = max(1, int(page_start or 1))
        end_p = max(start_p, int(page_end or 999999))
        # Single-page Browser loads use 25 items + lightweight fields (~40KB, ~0.6s); bulk discovery uses 100/page
        page_count = 25 if start_p == end_p else 100
        if lightweight:
            sparse_qs = (
                "include=tiers,access_rules"
                "&fields[post]=title,content,published_at,is_paid,min_cents_pledged_to_view,current_user_can_view,image,url"
                "&fields[tier]=title,amount_cents"
                "&fields[access_rule]=access_rule_type,amount_cents"
            )
        else:
            sparse_qs = (
                "include=attachments,attachments_media,images,media,audio,tiers,access_rules,user_defined_tags"
                "&fields[post]=title,content,published_at,is_paid,min_cents_pledged_to_view,current_user_can_view,image,post_file,embed,url"
                "&fields[media]=file_name,download_url,image_urls,size_bytes"
                "&fields[attachment]=name,url"
                "&fields[tier]=title,amount_cents"
                "&fields[access_rule]=access_rule_type,amount_cents"
                "&fields[post_tag]=value"
            )
        base_url = (
            f"https://www.patreon.com/api/posts?{sparse_qs}"
            f"&filter[campaign_id]={quote(campaign_id)}"
            f"&filter[contains_exclusive_posts]=true"
            f"&sort=-published_at"
            f"&page[count]={page_count}"
            f"&json-api-version=1.0"
        )

        # Resume directly from cached cursor URL when paging forward in Browser (avoids re-fetching pages 1..N-1)
        cursor_key = (campaign_id, page_count, bool(lightweight))
        with self._cache_lock:
            c_entry = self._cursor_cache.get(cursor_key)
            if c_entry and (time.monotonic() - c_entry[0]) < 180.0:
                cursor_map = dict(c_entry[1])
            else:
                cursor_map = {1: base_url}

        page_num = 0
        next_url: Optional[str] = base_url
        if start_p > 1:
            best_p = max((p for p in cursor_map if p <= start_p), default=1)
            page_num = best_p - 1
            next_url = cursor_map.get(best_p, base_url)

        posts_out: List[Dict[str, Any]] = []
        reported_total: Optional[int] = None

        while next_url and page_num < end_p:
            if cancel_event and cancel_event.is_set():
                break
            page_num += 1
            resp = self._http.get(next_url, cancel_event=cancel_event)
            if resp is None or resp.status_code != 200:
                break
            try:
                payload = resp.json() or {}
            except Exception:
                break

            if reported_total is None:
                tot_raw = ((payload.get("meta") or {}).get("pagination") or {}).get("total")
                if isinstance(tot_raw, int) and tot_raw > 0:
                    reported_total = tot_raw

            inc = _index_included(payload)
            rows = payload.get("data") or []
            if not rows:
                break

            if page_num >= start_p:
                for p_obj in rows:
                    if cancel_event and cancel_event.is_set():
                        break
                    if not isinstance(p_obj, dict):
                        continue
                    pub = normalize_post_date_ymd((p_obj.get("attributes") or {}).get("published_at"), fallback="")
                    if date_before and pub and pub > date_before:
                        continue
                    if date_after and pub and pub < date_after:
                        next_url = None
                        break
                    access = self._compute_post_access(p_obj, inc, v_rel, v_lbl, currency=currency)
                    if not include_locked and access.is_locked:
                        continue
                    posts_out.append(
                        self._normalize_post(
                            p_obj,
                            inc,
                            creator_uid=creator_uid,
                            creator_slug=slug,
                            creator_name=cname,
                            access=access,
                        )
                    )

            if progress_callback:
                try:
                    progress_callback(page_num, len(posts_out), reported_total)
                except TypeError:
                    try:
                        progress_callback(page_num, len(posts_out))
                    except Exception:
                        pass
                except Exception:
                    pass

            if next_url is None:
                break
            next_url = ((payload.get("links") or {}).get("next")) or None
            if next_url:
                cursor_map[page_num + 1] = next_url
                with self._cache_lock:
                    self._cursor_cache[cursor_key] = (time.monotonic(), dict(cursor_map))

        return posts_out

    def refresh_expiring_media_url(self, task: Any) -> Optional[str]:
        """Lazily re-fetch a Patreon post when a signed patreonusercontent.com URL returns HTTP 403."""
        pid = str(getattr(task, "post_id", "") or "").strip()
        if not pid:
            return None
        parsed = URLParseResult(
            domain=self.base_domain,
            service="patreon",
            user_id=str(getattr(task, "user_id", "") or ""),
            post_id=pid,
            raw_url=self.build_post_url("", pid),
            is_valid=True,
            provider=self.provider_id,
        )
        fresh = self.fetch_single_post(parsed)
        if not fresh or fresh.get("is_locked"):
            return None
        target_name = os.path.basename(str(getattr(task, "filename", "") or "")).lower()
        cands = []
        if isinstance(fresh.get("file"), dict):
            cands.append(fresh["file"])
        cands.extend(fresh.get("attachments") or [])
        for c in cands:
            if not isinstance(c, dict) or not c.get("url"):
                continue
            cname = str(c.get("name") or "").lower()
            if target_name and (cname == target_name or target_name.endswith(cname)):
                return str(c["url"])
        return str(cands[0]["url"]) if cands and isinstance(cands[0], dict) and cands[0].get("url") else None
