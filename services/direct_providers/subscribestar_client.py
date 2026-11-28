"""
SubscribeStar (`subscribestar.com`) & SubscribeStar Adult (`subscribestar.adult`) Direct Providers.

Supports:
- Separate, strictly isolated vault sessions for `subscribestar` (`.com`) and `subscribestar_adult` (`.adult`)
- Creator URLs: `https://subscribestar.com/<slug>`, `https://subscribestar.adult/<slug>`
- Single Post URLs: `https://subscribestar.com/posts/<id>`, `https://subscribestar.adult/posts/<id>`
- Active subscriptions (`/subscriptions`), public creator discovery/search (`/stars`), paginated posts
- Gallery (`data-gallery` JSON), direct attachments, `<video><source>` extraction, and inline images
- Monochrome access/tier gating (`free` / `unlocked` / `locked_login` / `locked_not_subscribed` / `locked_higher_tier`)
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlparse

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

from core.filter_options import normalize_post_date_ymd
from core.logger import logger
from core.parser import URLParseResult
from core.providers import SUBSCRIBESTAR, SUBSCRIBESTAR_ADULT
from services.direct_providers.base import (
    BaseDirectProvider,
    DirectAccessInfo,
    DirectBrowsePage,
    DirectHttpClient,
    make_access_info,
)
from services.direct_providers.registry import register_direct_provider

_SS_RESERVED = {
    "login", "signup", "feed", "subscriptions", "profile", "settings", "stars",
    "posts", "messages", "notifications", "billing", "about", "tos", "privacy",
    "search", "categories", "features", "pricing", "developers", "help", "support",
}
_TIER_PRICE_RE = re.compile(r"\$\s*(\d+(?:\.\d{1,2})?)")


class SubscribeStarBaseProvider(BaseDirectProvider):
    """Shared HTML/JSON scraper base for subscribestar.com and subscribestar.adult."""

    service_name = "subscribestar"
    required_cookie_names = ("_subscribestar_session",)
    request_host: str = ""

    def _origin_host(self) -> str:
        return self.request_host or self.base_domain

    def __init__(self):
        self._http = DirectHttpClient(
            provider_id=self.provider_id,
            display_name=self.display_name,
            base_domain=self.base_domain,
            use_curl_cffi=True,
            default_headers={
                "Referer": f"https://{self._origin_host()}/",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )
        self._cache_lock = threading.RLock()
        self._subs_cache: Dict[str, Dict[str, Any]] = {}
        self._subs_ts: float = 0.0
        self._subs_cookie: str = ""
        self._profile_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._page_url_cache: Dict[str, Tuple[float, Dict[int, str]]] = {}

    def invalidate_caches(self) -> None:
        with self._cache_lock:
            self._subs_cache.clear()
            self._profile_cache.clear()
            self._page_url_cache.clear()
            self._subs_ts = 0.0
            self._subs_cookie = ""

    def parse_url(self, url: str) -> Optional[URLParseResult]:
        clean = (url or "").strip()
        if not clean:
            return None
        pu = urlparse(clean)
        host = (pu.netloc or "").lower().split(":")[0]
        if not (host == self.base_domain or host.endswith("." + self.base_domain)):
            return None

        path = (pu.path or "").strip("/")
        m_post = re.match(r"^posts/(\d+)$", path, re.IGNORECASE)
        if m_post:
            return URLParseResult(
                domain=self.base_domain,
                service="subscribestar",
                user_id="",
                post_id=m_post.group(1),
                raw_url=clean,
                is_valid=True,
                provider=self.provider_id,
                extra_data={"direct_provider": self.provider_id},
            )

        first_seg = path.split("/", 1)[0].strip() if path else ""
        if first_seg and first_seg.lower() not in _SS_RESERVED and re.match(r"^[a-zA-Z0-9_.-]+$", first_seg):
            return URLParseResult(
                domain=self.base_domain,
                service="subscribestar",
                user_id=first_seg,
                post_id=None,
                raw_url=clean,
                is_valid=True,
                provider=self.provider_id,
                extra_data={"slug": first_seg, "direct_provider": self.provider_id},
            )

        return None

    def build_creator_url(self, creator_id: str, slug: str = "") -> str:
        return f"https://{self._origin_host()}/{slug or creator_id}"

    def build_post_url(self, creator_id: str, post_id: str, slug: str = "") -> str:
        return f"https://{self._origin_host()}/posts/{post_id}"

    # ── Session Validation ────────────────────────────────────────────────────

    def validate_session(self, cookie: str = "", user_agent: str = "") -> Tuple[bool, str, Dict[str, Any]]:
        c_str = (cookie or "").strip()
        if not c_str:
            c_str, _ = self._http.get_auth_context()
        if not c_str:
            return False, f"No {self.display_name} session cookie configured.", {}
        if "=" not in c_str:
            c_str = f"_subscribestar_session={c_str}"

        host = self._origin_host()
        headers = {
            "Referer": f"https://{host}/",
            "Cookie": c_str,
        }
        # Keep curl_cffi's matched Chrome TLS/UA fingerprint intact; only override UA on plain requests fallback
        if user_agent and not getattr(self._http, "_use_curl", False):
            headers["User-Agent"] = user_agent

        resp = None
        for check_path in ("/profile/settings", "/feed"):
            resp = self._http.get(
                f"https://{host}{check_path}",
                extra_headers=headers,
                timeout=15,
                pace=False,
                allow_redirects=True,
            )
            if resp is None:
                continue
            final_url = str(getattr(resp, "url", "") or "").lower()
            final_path = urlparse(final_url).path.lower() if final_url else ""
            if resp.status_code in (401, 403) or "/login" in final_path or "/signin" in final_path:
                if check_path == "/profile/settings" and resp.status_code == 403:
                    continue
                return False, f"{self.display_name} session expired or not signed in. Please sign in again.", {}
            if resp.status_code == 200:
                body_html = resp.text or ""
                uname = ""
                m_u = re.search(r'class=["\'][^"\']*top_bar-user_name[^"\']*["\'][^>]*>\s*([^<]+)', body_html)
                if m_u:
                    uname = m_u.group(1).strip()
                has_auth_markers = bool(
                    uname
                    or "/logout" in body_html
                    or "sign_out" in body_html
                    or "top_bar-user_menu" in body_html
                    or "profile_settings" in body_html
                    or "top_bar-notifications" in body_html
                )
                if not has_auth_markers and ('name="password"' in body_html or 'action="/login' in body_html):
                    return False, f"{self.display_name} session expired or not signed in. Please sign in again.", {}
                msg = f"{self.display_name} session active ({uname})" if uname else f"{self.display_name} session active."
                return True, msg, {"username": uname}

        if resp is None:
            return False, f"Could not reach {host}.", {}
        return False, f"{self.display_name} returned HTTP {resp.status_code}.", {}

    # ── Subscriptions & Discovery ─────────────────────────────────────────────

    def _ensure_subscriptions(
        self,
        *,
        force: bool = False,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Dict[str, Any]]:
        cookie, _ = self._http.get_auth_context()
        if not cookie:
            self.invalidate_caches()
            return {}
        with self._cache_lock:
            if not force and self._subs_cookie == cookie and (time.monotonic() - self._subs_ts) < 90.0:
                return dict(self._subs_cache)

        subs: Dict[str, Dict[str, Any]] = {}
        host = self._origin_host()
        resp = self._http.get(f"https://{host}/subscriptions", cancel_event=cancel_event)
        if resp is not None and resp.status_code == 200 and BeautifulSoup is not None:
            try:
                soup = BeautifulSoup(resp.text or "", "html.parser")
                # 1. Modern SubscribeStar `/subscriptions` table (`table.for-active_subscriptions tbody tr`)
                for row in soup.select("table.for-active_subscriptions tbody tr"):
                    link = row.select_one("td.for-name a[href]")
                    if not link:
                        continue
                    raw_href = str(link.get("href") or "").strip()
                    path_part = urlparse(raw_href).path.strip("/") if raw_href.startswith("http") else raw_href.strip("/")
                    slug = path_part.split("/", 1)[0].strip()
                    if not slug or slug.lower() in _SS_RESERVED:
                        continue
                    name = link.get_text(strip=True) or slug
                    img = row.select_one("td.for-name img[src]")
                    avatar = urljoin(f"https://{host}/", str(img.get("src") or "")) if img else ""
                    price_el = row.select_one("td.for-subscription_price, .subscription_cost")
                    price_txt = price_el.get_text(" ", strip=True) if price_el else ""
                    m_amt = _TIER_PRICE_RE.search(price_txt)
                    amt_val = float(m_amt.group(1)) if m_amt else 0.0
                    is_free_follow = (amt_val <= 0.0) or bool(row.select_one(".for-updates-unsubscribe")) and amt_val <= 0.0
                    rel = "following" if is_free_follow else "subscribed"
                    tier_lbl = "Following (Free)" if is_free_follow else (f"${m_amt.group(1)}/mo" if m_amt else price_txt)
                    subs[slug.lower()] = {
                        "creator_id": slug,
                        "slug": slug,
                        "name": name,
                        "avatar_url": avatar,
                        "banner_url": "",
                        "url": self.build_creator_url(slug),
                        "viewer_relationship": rel,
                        "viewer_tier_label": tier_lbl,
                        "is_favorited": (rel == "subscribed"),
                    }

                # 2. Legacy card fallback (if SubscribeStar ever renders cards on /subscriptions)
                if not subs:
                    for card in soup.select(".subscription, .subscription_item, .star_item, .star_card, .profile_main_info"):
                        link = card.select_one(".star-name a[href^='/'], a.star_item-avatar[href^='/'], a[href^='/']")
                        if not link:
                            continue
                        href = str(link.get("href") or "").strip("/")
                        slug = href.split("/", 1)[0].strip()
                        if not slug or slug.lower() in _SS_RESERVED:
                            continue
                        name_el = card.select_one(".star-name a, .star-name, .star_name, .subscription-name, .profile_main_info-name") or link
                        name = (name_el.get_text(strip=True) if name_el else slug) or slug
                        img = card.select_one("img[src]")
                        avatar = urljoin(f"https://{host}/", str(img.get("src") or "")) if img else ""
                        tier_el = card.select_one(".subscription-tier, .tier-title, .subscription-price")
                        tier_lbl = tier_el.get_text(" ", strip=True) if tier_el else ""
                        subs[slug.lower()] = {
                            "creator_id": slug,
                            "slug": slug,
                            "name": name,
                            "avatar_url": avatar,
                            "banner_url": "",
                            "url": self.build_creator_url(slug),
                            "viewer_relationship": "subscribed",
                            "viewer_tier_label": tier_lbl,
                            "is_favorited": True,
                        }
            except Exception as e:
                logger.debug(f"[{self.display_name}] Failed parsing subscriptions: {e}", category="api")

        # 3. Enrich avatars (and any followed stars) strictly from the "My stars" sidebar block on `/feed`
        #    (explicitly ignoring "Featured stars" so Discover creators never leak into My Creators)
        if BeautifulSoup is not None and (not subs or any(not v.get("avatar_url") for v in subs.values())):
            r_feed = self._http.get(f"https://{host}/feed", cancel_event=cancel_event)
            if r_feed is not None and r_feed.status_code == 200:
                try:
                    fsoup = BeautifulSoup(r_feed.text or "", "html.parser")
                    for block in fsoup.select(".star_links"):
                        hdr_el = block.find_previous(["h1", "h2", "h3", "div"], class_=lambda c: c and ("title" in str(c) or "header" in str(c)))
                        hdr_txt = (hdr_el.get_text(" ", strip=True) if hdr_el else "").lower()
                        if "my star" not in hdr_txt:
                            continue
                        for a_star in block.select("a.star_link[href]"):
                            raw_href = str(a_star.get("href") or "").strip()
                            path_part = urlparse(raw_href).path.strip("/") if raw_href.startswith("http") else raw_href.strip("/")
                            slug = path_part.split("/", 1)[0].strip()
                            if not slug or slug.lower() in _SS_RESERVED:
                                continue
                            img = a_star.select_one("img[src]")
                            av = urljoin(f"https://{host}/", str(img.get("src") or "")) if img else ""
                            nm_el = a_star.select_one(".star_link-name")
                            nm = (nm_el.get_text(strip=True) if nm_el else slug) or slug
                            if slug.lower() in subs:
                                if av and not subs[slug.lower()].get("avatar_url"):
                                    subs[slug.lower()]["avatar_url"] = av
                            else:
                                subs[slug.lower()] = {
                                    "creator_id": slug,
                                    "slug": slug,
                                    "name": nm,
                                    "avatar_url": av,
                                    "banner_url": "",
                                    "url": self.build_creator_url(slug),
                                    "viewer_relationship": "following",
                                    "viewer_tier_label": "Following (Free)",
                                    "is_favorited": False,
                                }
                except Exception as e:
                    logger.debug(f"[{self.display_name}] Failed enriching My stars from /feed: {e}", category="api")

        with self._cache_lock:
            self._subs_cache = subs
            self._subs_ts = time.monotonic()
            self._subs_cookie = cookie
        return dict(subs)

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
                error=f"Sign in to {self.display_name} to view your active subscriptions.",
            )
        subs = self._ensure_subscriptions(cancel_event=cancel_event)
        if include_following:
            items = list(subs.values())
        else:
            items = [v for v in subs.values() if v.get("viewer_relationship") == "subscribed"]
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
        subs = self._ensure_subscriptions(cancel_event=cancel_event) if self.is_logged_in() else {}
        host = self._origin_host()
        url = f"https://{host}/search?q={quote(q)}" if q else f"https://{host}/stars"
        resp = self._http.get(url, cancel_event=cancel_event)
        items: List[Dict[str, Any]] = []
        if resp is not None and resp.status_code == 200 and BeautifulSoup is not None:
            try:
                soup = BeautifulSoup(resp.text or "", "html.parser")
                seen = set()
                for card in soup.select(".star_item, .star_card, .stars_list-item, .user_card"):
                    link = card.select_one(".star-name a[href^='/'], a.star_item-avatar[href^='/'], a[href^='/']")
                    if not link:
                        continue
                    raw_href = str(link.get("href") or "").strip("/")
                    slug = raw_href.split("/", 1)[0].strip()
                    if not slug or slug.lower() in _SS_RESERVED or slug.lower() in seen:
                        continue
                    seen.add(slug.lower())
                    name_el = card.select_one(".star-name a, .star-name, .star_name, .user_card-name") or link
                    name = (name_el.get_text(strip=True) if name_el else slug) or slug
                    img = card.select_one("img[src]")
                    avatar = urljoin(f"https://{host}/", str(img.get("src") or "")) if img else ""
                    pc_el = card.select_one(".posts_count")
                    pc_val = 0
                    if pc_el:
                        m_pc = re.search(r"(\d+)", pc_el.get_text(" ", strip=True).replace(",", ""))
                        if m_pc:
                            pc_val = int(m_pc.group(1))
                    sub = subs.get(slug.lower())
                    items.append({
                        "creator_id": slug,
                        "slug": slug,
                        "name": name,
                        "avatar_url": avatar,
                        "banner_url": "",
                        "post_count": pc_val,
                        "url": self.build_creator_url(slug),
                        "viewer_relationship": "subscribed" if sub else ("none" if self.is_logged_in() else "logged_out"),
                        "viewer_tier_label": sub.get("viewer_tier_label", "") if sub else "",
                        "is_favorited": bool(sub),
                    })
            except Exception as e:
                logger.debug(f"[{self.display_name}] Search parse error: {e}", category="api")

        sliced = items[offset : offset + limit] if offset < len(items) else []
        return DirectBrowsePage(items=sliced, total=len(items), has_more=(offset + len(sliced)) < len(items))

    # ── Profile & Posts Parsing ───────────────────────────────────────────────

    def fetch_creator_profile(
        self,
        parsed: URLParseResult,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        slug = str((parsed.extra_data or {}).get("slug") or parsed.user_id or "").strip()
        if not slug:
            return {"id": "", "name": self.display_name, "service": "subscribestar"}
        subs = self._ensure_subscriptions(cancel_event=cancel_event) if self.is_logged_in() else {}
        sub = subs.get(slug.lower())
        resp = self._http.get(self.build_creator_url(slug), cancel_event=cancel_event)
        name = sub["name"] if sub else slug
        avatar = sub.get("avatar_url", "") if sub else ""
        banner = ""
        if resp is not None and resp.status_code == 200 and BeautifulSoup is not None:
            try:
                soup = BeautifulSoup(resp.text or "", "html.parser")
                n_el = soup.select_one(".profile_main_info-name, h1")
                if n_el and n_el.get_text(strip=True):
                    name = n_el.get_text(strip=True)
                av_el = soup.select_one(".profile_main_info-userpic img, .userpic img")
                if av_el and av_el.get("src"):
                    avatar = urljoin(f"https://{self.base_domain}/", str(av_el["src"]))
                cov_el = soup.select_one(".profile_main_info-cover img")
                if cov_el and cov_el.get("src"):
                    banner = urljoin(f"https://{self.base_domain}/", str(cov_el["src"]))
            except Exception:
                pass
        return {
            "id": slug,
            "name": name,
            "service": "subscribestar",
            "slug": slug,
            "avatar": avatar,
            "banner": banner,
            "url": self.build_creator_url(slug),
            "viewer_relationship": "subscribed" if sub else ("none" if self.is_logged_in() else "logged_out"),
            "viewer_tier_label": sub.get("viewer_tier_label", "") if sub else "",
            "is_direct_provider": True,
        }

    def _parse_post_element(
        self,
        post_el,
        *,
        creator_slug: str,
        creator_name: str,
        viewer_rel: str,
        viewer_tier_label: str,
    ) -> Optional[Dict[str, Any]]:
        pid = str(post_el.get("data-id") or "").strip()
        if not pid:
            a_post = post_el.select_one("a[href*='/posts/']")
            if a_post:
                m = re.search(r"/posts/(\d+)", str(a_post.get("href") or ""))
                if m:
                    pid = m.group(1)
        if not pid:
            return None

        # Detect lock / tier upgrade status (SubscribeStar uses `.post-body.is-locked`, `.tier-locked_icon`, `.preview-lock_icon`)
        classes = " ".join(post_el.get("class") or []).lower()
        lock_el = post_el.select_one(
            ".post-body.is-locked, .is-locked, .tier-locked_icon, .preview-lock_icon, "
            ".post-content_overlay, .post-locked, .post_content-locked, .uploads-locked, .post-unlock_info"
        )
        text_all = post_el.get_text(" ", strip=True)
        is_locked = ("locked" in classes) or (lock_el is not None)

        req_price = ""
        tier_el = post_el.select_one(".post-tier, .post_tier, .tier-badge")
        req_tier_name = tier_el.get_text(" ", strip=True) if tier_el else ""
        lock_txt = lock_el.get_text(" ", strip=True) if lock_el else req_tier_name
        m_price = _TIER_PRICE_RE.search(lock_txt or "")
        if m_price:
            req_price = f"${m_price.group(1)}/mo"

        is_free = (not is_locked) and (not req_tier_name and "free" in (classes + " " + text_all[:120].lower()) or viewer_rel in ("none", "logged_out"))
        access = make_access_info(
            is_free=is_free,
            can_view=(not is_locked),
            is_logged_in=self.is_logged_in(),
            platform_name=self.display_name,
            viewer_relationship=viewer_rel,
            required_tier_name=req_tier_name,
            required_tier_price=req_price,
            viewer_tier_label=viewer_tier_label,
        )

        title_el = post_el.select_one(
            ".post-title, .post-body h1, .post-body h2, .post-body h3, .post-content h1, .post-content h2, .post-content h3"
        )
        body_el = post_el.select_one(".post-body, .post_content, .fr-view")
        content_html = str(body_el) if body_el else ""
        body_plain = body_el.get_text(" ", strip=True) if body_el else ""
        title = (title_el.get_text(strip=True) if title_el else "") or (body_plain[:80] if body_plain else f"Post {pid}")

        date_el = post_el.select_one(".post-date, time")
        raw_date = (date_el.get("datetime") or date_el.get_text(strip=True)) if date_el else ""
        published = normalize_post_date_ymd(raw_date, fallback="")

        attachments: List[Dict[str, Any]] = []
        seen_urls = set()

        def _add_media(name: str, u: str, thumb_u: str = ""):
            import html as _html
            base_orig = f"https://{self._origin_host()}/"
            full_u = urljoin(base_orig, _html.unescape((u or "").strip()))
            url_key = full_u.split("?")[0]
            if not full_u or full_u in seen_urls or url_key in seen_urls or full_u.startswith("data:"):
                return
            seen_urls.add(full_u)
            seen_urls.add(url_key)
            attachments.append({
                "name": name or os.path.basename(urlparse(full_u).path) or "file",
                "path": full_u,
                "url": full_u,
                "thumbnail": urljoin(base_orig, _html.unescape(thumb_u.strip())) if thumb_u else "",
            })

        thumb = ""
        if access.is_downloadable:
            # 1. Gallery JSON attribute (`data-gallery="[...]"`)
            for gal in post_el.select("[data-gallery]"):
                try:
                    items_j = json.loads(gal.get("data-gallery") or "[]")
                    for idx, item in enumerate(items_j if isinstance(items_j, list) else []):
                        if isinstance(item, dict) and item.get("url"):
                            _add_media(
                                str(item.get("original_filename") or f"gallery_{idx + 1}.jpg"),
                                str(item["url"]),
                                str(item.get("pinned_url") or item.get("preview_url") or ""),
                            )
                except Exception:
                    pass
            # 2. Direct upload download links
            for a_dl in post_el.select("a.doc_preview, a[href*='/post_uploads/'], a[download]"):
                href = str(a_dl.get("href") or "")
                if href:
                    _add_media(a_dl.get_text(strip=True) or os.path.basename(urlparse(href).path), href)
            # 3. Video sources
            for v_src in post_el.select("video source[src], video[src]"):
                src = str(v_src.get("src") or "")
                if src:
                    _add_media(os.path.basename(urlparse(src).path) or f"video_{pid}.mp4", src)
            # 4. Inline images inside post body
            if body_el:
                for img in body_el.select("img[src]"):
                    src = str(img.get("src") or "")
                    if src:
                        _add_media(os.path.basename(urlparse(src).path) or "image.jpg", src, src)
        else:
            prev_img = post_el.select_one(".post-body img[src], .post-content img[src], .post-uploads img[src]")
            if prev_img:
                import html as _html
                thumb = urljoin(f"https://{self._origin_host()}/", _html.unescape(str(prev_img.get("src") or "").strip()))

        if not thumb and attachments:
            thumb = attachments[0].get("thumbnail") or attachments[0].get("url") or ""

        main_file = attachments[0] if attachments else {}
        rest_atts = attachments[1:] if len(attachments) > 1 else []

        post_dict: Dict[str, Any] = {
            "id": pid,
            "user": creator_slug,
            "service": "subscribestar",
            "domain": self.base_domain,
            "provider": self.provider_id,
            "creator_name": creator_name or creator_slug,
            "creator_slug": creator_slug,
            "title": title,
            "content": content_html,
            "published": published,
            "added": published,
            "tags": [],
            "thumbnail": thumb,
            "file": main_file,
            "attachments": rest_atts,
            "url": self.build_post_url(creator_slug, pid),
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
        if not pid or BeautifulSoup is None:
            return None
        resp = self._http.get(self.build_post_url("", pid), cancel_event=cancel_event)
        if resp is None or resp.status_code != 200:
            return None
        soup = BeautifulSoup(resp.text or "", "html.parser")
        post_el = soup.select_one(".post, .section-body .post_card") or soup
        author_link = soup.select_one("a.star_link[href^='/'], .post-author a[href^='/'], .profile_main_info-name")
        slug = str((parsed.extra_data or {}).get("slug") or parsed.user_id or "")
        if not slug and author_link and author_link.get("href"):
            slug = str(author_link["href"]).strip("/").split("/", 1)[0]
        star_name_el = author_link.select_one(".star_link-name") if author_link else None
        cname = (
            (star_name_el.get_text(strip=True) if star_name_el else "")
            or (author_link.get_text(strip=True) if (author_link and "star_link" not in (author_link.get("class") or [])) else "")
            or slug
        )
        subs = self._ensure_subscriptions(cancel_event=cancel_event) if self.is_logged_in() else {}
        sub = subs.get(slug.lower())
        v_rel = "subscribed" if sub else ("none" if self.is_logged_in() else "logged_out")
        v_lbl = sub.get("viewer_tier_label", "") if sub else ""
        return self._parse_post_element(
            post_el,
            creator_slug=slug,
            creator_name=cname,
            viewer_rel=v_rel,
            viewer_tier_label=v_lbl,
        )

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
    ) -> List[Dict[str, Any]]:
        if BeautifulSoup is None:
            return []
        slug = str((parsed.extra_data or {}).get("slug") or parsed.user_id or "").strip()
        if not slug:
            return []
        slug_l = slug.lower()
        subs = self._ensure_subscriptions(cancel_event=cancel_event) if self.is_logged_in() else {}
        sub = subs.get(slug_l)
        cname = sub["name"] if sub else slug
        v_rel = (
            str(sub.get("viewer_relationship") or "subscribed")
            if sub
            else ("none" if self.is_logged_in() else "logged_out")
        )
        v_lbl = str(sub.get("viewer_tier_label") or "") if sub else ""

        start_p = max(1, int(page_start or 1))
        end_p = max(start_p, int(page_end or 999999))
        base_url = self.build_creator_url(slug)

        with self._cache_lock:
            p_entry = self._page_url_cache.get(slug_l)
            if p_entry and (time.monotonic() - p_entry[0]) < 180.0:
                url_map = dict(p_entry[1])
            else:
                url_map = {1: base_url}
            prof_entry = self._profile_cache.get(slug_l)
            reported_total: Optional[int] = (
                int(prof_entry[1].get("post_count") or 0) or None
                if (prof_entry and (time.monotonic() - prof_entry[0]) < 180.0)
                else None
            )
            if prof_entry and (time.monotonic() - prof_entry[0]) < 180.0:
                cname = str(prof_entry[1].get("name") or cname)

        page_num = 0
        next_url: Optional[str] = base_url
        if start_p > 1:
            if start_p in url_map:
                page_num = start_p - 1
                next_url = url_map[start_p]
            else:
                # SubscribeStar supports direct `/posts?hide_actions=true&page=N&place_in_collections=false&slug=<slug>&sort_by=newest`
                page_num = start_p - 1
                next_url = (
                    f"https://{self._origin_host()}/posts"
                    f"?hide_actions=true&page={start_p}&place_in_collections=false&slug={quote(slug)}&sort_by=newest"
                )

        posts_out: List[Dict[str, Any]] = []
        seen_ids = set()

        while next_url and page_num < end_p:
            if cancel_event and cancel_event.is_set():
                break
            page_num += 1
            extra_h = (
                {"X-Requested-With": "XMLHttpRequest", "Accept": "application/json, text/javascript, */*; q=0.01"}
                if "/posts?" in next_url
                else None
            )
            resp = self._http.get(next_url, extra_headers=extra_h, cancel_event=cancel_event)
            if resp is None or resp.status_code != 200:
                break
            raw_html = resp.text or ""
            if raw_html.lstrip().startswith("{"):
                try:
                    raw_html = str((resp.json() or {}).get("html") or "")
                except Exception:
                    pass
            if not raw_html:
                break
            soup = BeautifulSoup(raw_html, "html.parser")

            if page_num == 1:
                n_el = soup.select_one(".profile_main_info-name, h1")
                if n_el and n_el.get_text(strip=True):
                    cname = n_el.get_text(strip=True)
                pc_el = soup.select_one(".posts_count")
                if pc_el:
                    m_pc = re.search(r"(\d+)", pc_el.get_text(" ", strip=True).replace(",", ""))
                    if m_pc:
                        reported_total = int(m_pc.group(1))
                with self._cache_lock:
                    self._profile_cache[slug_l] = (time.monotonic(), {"name": cname, "post_count": reported_total or 0})

            post_els = soup.select(".post[data-id], .posts-list .post")
            if not post_els:
                break

            if page_num >= start_p:
                for pel in post_els:
                    if cancel_event and cancel_event.is_set():
                        break
                    rec = self._parse_post_element(
                        pel,
                        creator_slug=slug,
                        creator_name=cname,
                        viewer_rel=v_rel,
                        viewer_tier_label=v_lbl,
                    )
                    if not rec or rec["id"] in seen_ids:
                        continue
                    seen_ids.add(rec["id"])
                    pub = str(rec.get("published") or "")
                    if date_before and pub and pub > date_before:
                        continue
                    if date_after and pub and pub < date_after:
                        next_url = None
                        break
                    if not include_locked and rec.get("is_locked"):
                        continue
                    posts_out.append(rec)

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
            # SubscribeStar renders pagination as `<div class="posts-more" data-role="infinite_scroll-next_page" href="...">`
            next_link = soup.select_one(
                ".posts-more[href], [data-role='infinite_scroll-next_page'][href], a[rel='next'][href]"
            )
            next_url = urljoin(f"https://{self._origin_host()}/", str(next_link["href"])) if next_link else None
            if next_url:
                url_map[page_num + 1] = next_url
                with self._cache_lock:
                    self._page_url_cache[slug_l] = (time.monotonic(), dict(url_map))

        return posts_out

    def refresh_expiring_media_url(self, task: Any) -> Optional[str]:
        """Lazily re-fetch a SubscribeStar post when a signed CloudFront CDN URL returns HTTP 403."""
        pid = str(getattr(task, "post_id", "") or "").strip()
        if not pid:
            return None
        parsed = URLParseResult(
            domain=self.base_domain,
            service="subscribestar",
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
        orig_path = (str(getattr(task, "url", "") or "").split("?")[0]).lower()
        cands = []
        if isinstance(fresh.get("file"), dict):
            cands.append(fresh["file"])
        cands.extend(fresh.get("attachments") or [])
        for c in cands:
            if not isinstance(c, dict) or not c.get("url"):
                continue
            cu = str(c["url"])
            if orig_path and cu.split("?")[0].lower() == orig_path:
                return cu
            cname = str(c.get("name") or "").lower()
            if target_name and (cname == target_name or target_name.endswith(cname)):
                return cu
        return str(cands[0]["url"]) if cands and isinstance(cands[0], dict) and cands[0].get("url") else None


@register_direct_provider
class SubscribeStarProvider(SubscribeStarBaseProvider):
    """Direct provider for SubscribeStar (`subscribestar.com`)."""

    provider_id = SUBSCRIBESTAR
    display_name = "SubscribeStar"
    base_domain = "subscribestar.com"
    request_host = "www.subscribestar.com"
    login_url = "https://www.subscribestar.com/login"
    capture_domains = ("subscribestar.com",)
    accent_color = "#38BDF8"
    badge_icon = "⭐"
    browser_order = 220


@register_direct_provider
class SubscribeStarAdultProvider(SubscribeStarBaseProvider):
    """Direct provider for SubscribeStar Adult (`subscribestar.adult`)."""

    provider_id = SUBSCRIBESTAR_ADULT
    display_name = "SubscribeStar Adult"
    base_domain = "subscribestar.adult"
    login_url = "https://subscribestar.adult/login"
    capture_domains = ("subscribestar.adult",)
    accent_color = "#A855F7"
    badge_icon = "🌟"
    browser_order = 230
