"""
CoomerFans Client
Parses creator profiles, paginated post feeds, and individual post media from coomerfans.com.
Supports direct image and video extraction with signed expiration tokens.
"""

import html
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Union
from urllib.parse import unquote

import requests

try:
    from curl_cffi import requests as _curl_requests
    _HAS_CURL_CFFI = True
except Exception:
    _curl_requests = None
    _HAS_CURL_CFFI = False

from core.logger import logger
from core.text_utils import clean_text

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://coomerfans.com/",
}


def _create_http_session():
    """Return a Chrome-impersonating curl_cffi session when available, falling back to requests."""
    if _HAS_CURL_CFFI and _curl_requests is not None:
        try:
            sess = _curl_requests.Session(impersonate="chrome")
            sess.headers.update(DEFAULT_HEADERS)
            return sess
        except Exception:
            pass
    sess = requests.Session()
    sess.headers.update(DEFAULT_HEADERS)
    return sess


class CoomerFansClient:
    """Client for querying coomerfans.com creator profiles and posts."""

    def __init__(self, timeout: int = 12, cookie: str = ""):
        self.timeout = timeout
        self._explicit_cookie = (cookie or "").strip()
        self.last_challenge_blocked = False
        self._session = _create_http_session()
        self._thread_local = threading.local()
        if self._explicit_cookie:
            self._apply_explicit_cookie(self._session)

    def _apply_explicit_cookie(self, sess: Any) -> None:
        if not self._explicit_cookie:
            return
        for item in self._explicit_cookie.split(";"):
            if "=" in item:
                k, v = item.strip().split("=", 1)
                if k.strip():
                    sess.cookies.set(k.strip(), v.strip(), domain="coomerfans.com")

    def _get_worker_session(self):
        """Return a thread-local HTTP session so parallel resolution never shares a curl_cffi handle."""
        if threading.current_thread() is threading.main_thread():
            return self._session
        sess = getattr(self._thread_local, "session", None)
        if sess is None:
            sess = _create_http_session()
            self._apply_explicit_cookie(sess)
            self._thread_local.session = sess
        return sess

    @staticmethod
    def _is_challenge_response(resp: requests.Response) -> bool:
        if resp is None:
            return False
        if str(resp.headers.get("X-Bg-Decision", "")).strip().lower() == "challenge":
            return True
        if resp.status_code in (403, 503):
            return True
        body_low = (resp.text or "")[:2048].lower()
        return "checking your browser" in body_low or "verifying you are human" in body_low

    def _sync_matched_user_agent(self, url: str, session: Any = None) -> None:
        sess = session if session is not None else self._session
        try:
            from core.providers import user_agent_for_url
            matched_ua = user_agent_for_url(url)
            if matched_ua:
                sess.headers["User-Agent"] = matched_ua
        except Exception:
            pass

    @staticmethod
    def _normalize_media_url(raw_url: str) -> str:
        u = html.unescape(raw_url or "").strip()
        if not u or u.startswith("data:"):
            return ""
        if u.startswith("//"):
            return f"https:{u}"
        if u.startswith("/"):
            return f"https://coomerfans.com{u}"
        return u

    def _sync_cookies_from_runtime(self, eff_cookie: str = "", session: Any = None) -> None:
        sess = session if session is not None else self._session
        try:
            from core.providers import COOMERFANS, get_runtime_cookies
            merged: Dict[str, str] = {}
            cookies_obj = sess.cookies
            if hasattr(cookies_obj, "items"):
                for k, v in cookies_obj.items():
                    if k and v:
                        merged[str(k)] = str(v)
            else:
                for c in cookies_obj:
                    if getattr(c, "name", None) and getattr(c, "value", None):
                        merged[str(c.name)] = str(c.value)

            changed = False
            for k, v in get_runtime_cookies(COOMERFANS).items():
                if k and v and merged.get(k) != v:
                    merged[k] = v
                    changed = True

            if eff_cookie:
                for item in eff_cookie.split(";"):
                    if "=" in item:
                        k, v = item.strip().split("=", 1)
                        ks, vs = k.strip(), v.strip()
                        if ks and vs and merged.get(ks) != vs:
                            merged[ks] = vs
                            changed = True

            if changed:
                try:
                    sess.cookies.clear()
                except Exception:
                    pass
                for k, v in merged.items():
                    sess.cookies.set(k, v, domain="coomerfans.com")
        except Exception:
            pass

    def _publish_cookies_to_runtime(self, session: Any = None) -> None:
        sess = session if session is not None else self._session
        try:
            from core.providers import COOMERFANS, set_runtime_cookies
            jar_dict: Dict[str, str] = {}
            cookies_obj = sess.cookies
            if hasattr(cookies_obj, "items"):
                for k, v in cookies_obj.items():
                    if k and v:
                        jar_dict[str(k)] = str(v)
            else:
                for c in cookies_obj:
                    if getattr(c, "name", None) and getattr(c, "value", None):
                        jar_dict[str(c.name)] = str(c.value)
            if jar_dict:
                set_runtime_cookies(COOMERFANS, jar_dict)
        except Exception:
            pass

    def _effective_cookie(self, url: str) -> str:
        if self._explicit_cookie:
            return self._explicit_cookie
        try:
            from core.providers import cookie_for_url
            return cookie_for_url(url)
        except Exception:
            return ""

    def _fetch_html(
        self,
        url: str,
        timeout: Optional[int] = None,
        cancel_event: Optional[threading.Event] = None,
        session: Any = None,
    ) -> str:
        t = timeout or self.timeout
        sess = session if session is not None else self._session
        self.last_challenge_blocked = False
        eff_cookie = self._effective_cookie(url)
        self._sync_cookies_from_runtime(eff_cookie=eff_cookie, session=sess)
        self._sync_matched_user_agent(url, session=sess)

        for attempt in range(3):
            if cancel_event and cancel_event.is_set():
                return ""
            try:
                resp = sess.get(url, timeout=t)
                if self._is_challenge_response(resp):
                    self.last_challenge_blocked = True
                    logger.warning(
                        f"CoomerFans verification challenge required (HTTP {resp.status_code}). "
                        "Click 'Verify CoomerFans' in the Browser tab to complete verification manually.",
                        category="api",
                    )
                    return ""
                if resp.status_code == 429:
                    if attempt < 2 and not (cancel_event and cancel_event.is_set()):
                        wait_s = 1.5 * (attempt + 1)
                        logger.debug(
                            f"CoomerFans HTTP 429 on {url} — backing off {wait_s:.1f}s (attempt {attempt + 1}/3)",
                            category="api",
                        )
                        time.sleep(wait_s)
                        continue
                    return ""
                if resp.status_code == 404:
                    return ""
                resp.raise_for_status()
                self._publish_cookies_to_runtime(session=sess)
                return resp.text
            except Exception as e:
                if attempt >= 2 or (cancel_event and cancel_event.is_set()):
                    logger.debug(f"Failed to fetch {url}: {e}", category="api")
                    return ""
                time.sleep(0.8 * (attempt + 1))
        return ""

    def fetch_creator_profile(self, parsed: Any) -> Dict[str, Any]:
        """
        Fetches creator profile metadata (name, service, id, avatar).
        Supports creator profile URLs, single post URLs, and discovers creator slugs.
        """
        service = str(getattr(parsed, "service", "") or "onlyfans").lower()
        user_id = str(getattr(parsed, "user_id", "") or "")
        post_id = str(getattr(parsed, "post_id", "") or "")
        slug = ""
        if hasattr(parsed, "extra_data") and isinstance(parsed.extra_data, dict):
            slug = parsed.extra_data.get("username", "")

        content = ""
        # 1. If username slug is known, fetch creator profile directly
        if slug:
            url = f"https://coomerfans.com/u/{service}/{user_id}/{slug}".rstrip("/")
            content = self._fetch_html(url)

        # 2. If it's a single post URL (or slug was missing/failed), fetch the post page to discover creator info
        if not content and post_id:
            post_url = f"https://coomerfans.com/p/{post_id}/{user_id}/{service}"
            post_content = self._fetch_html(post_url)
            if post_content:
                content = post_content
                # Discover slug from author link e.g. /u/onlyfans/322768/alienspxxxres
                slug_m = re.search(rf'/u/{service}/{user_id}/([^"/\s>]+)', post_content, re.IGNORECASE)
                if not slug_m:
                    slug_m = re.search(r'/u/[^/]+/[^/]+/([^"/\s>]+)', post_content, re.IGNORECASE)
                if slug_m:
                    slug = clean_text(slug_m.group(1).strip())
                    if hasattr(parsed, "extra_data") and isinstance(parsed.extra_data, dict):
                        parsed.extra_data["username"] = slug

        # 3. Fallback: try bare user URL if still no content
        if not content:
            url = f"https://coomerfans.com/u/{service}/{user_id}".rstrip("/")
            content = self._fetch_html(url)

        name = slug
        if content:
            name_m = re.search(r'<span class="model-name">([^<]+)</span>', content)
            alt_m = re.search(
                r'<img[^>]+src="[^"]*istorage/' + re.escape(user_id) + r'\.jpg"[^>]+alt="([^"]+)"',
                content
            )
            title_profile_m = re.search(r'<title>([^<]+)\s+posts</title>', content, re.IGNORECASE)
            title_post_m = re.search(r'<title>([^<]+?)\s*[/|-]', content)

            if name_m:
                name = clean_text(name_m.group(1).strip())
            elif alt_m:
                name = clean_text(alt_m.group(1).strip())
            elif title_profile_m:
                name = clean_text(title_profile_m.group(1).strip())
            elif title_post_m:
                name = clean_text(title_post_m.group(1).strip())

        if not name:
            name = f"{service}_{user_id}"
        elif slug:
            from core.text_utils import format_creator_display_name
            name = format_creator_display_name(name, slug) or name

        profile_url = f"https://coomerfans.com/u/{service}/{user_id}/{slug}".rstrip("/") if slug else f"https://coomerfans.com/u/{service}/{user_id}"
        avatar_url = f"https://coomerfans.com/istorage/{user_id}.jpg"
        return {
            "id": user_id,
            "name": name,
            "username": slug or "",
            "service": service,
            "avatar": avatar_url,
            "url": profile_url,
        }

    def fetch_single_post(self, parsed: Any, cancel_event: Optional[threading.Event] = None) -> Optional[Dict[str, Any]]:
        """
        Fetches a single post page and extracts all images, videos, title, and date.
        """
        service = str(getattr(parsed, "service", "") or "onlyfans").lower()
        user_id = str(getattr(parsed, "user_id", "") or "")
        post_id = str(getattr(parsed, "post_id", "") or "")
        if not post_id or not user_id:
            return None

        url = f"https://coomerfans.com/p/{post_id}/{user_id}/{service}"
        content = self._fetch_html(url, cancel_event=cancel_event)
        if not content:
            return None

        return self.parse_post_html(content, post_id=post_id, user_id=user_id, service=service)

    @staticmethod
    def _extract_balanced_div(content: str, class_token: str) -> str:
        """Extract the full inner HTML of the first `<div class="... <class_token> ...">`
        by counting nested `<div>`/`</div>` tags so nested wrappers like video players
        (`<div class="player-wrap"><div class="player">...</div></div>`) never truncate
        subsequent photos or videos in the post."""
        start_m = re.search(
            rf'<div\b[^>]*\bclass=["\'][^"\']*\b{re.escape(class_token)}\b[^"\']*["\'][^>]*>',
            content,
            re.IGNORECASE,
        )
        if not start_m:
            return ""
        pos = start_m.end()
        depth = 1
        for div_m in re.finditer(r'<(/?)div\b[^>]*>', content[pos:], re.IGNORECASE):
            if div_m.group(1) == "/":
                depth -= 1
                if depth == 0:
                    return content[pos : pos + div_m.start()]
            else:
                depth += 1
        # Unclosed fallback: stop before page-level pagination or "More Creators" sidebar
        tail = content[pos:]
        stop_m = re.search(
            r'<div\b[^>]*\bclass=["\'][^"\']*\b(?:pagination|thumbs-list)\b',
            tail,
            re.IGNORECASE,
        )
        return tail[: stop_m.start()] if stop_m else tail

    @staticmethod
    def _extract_post_blocks(content: str) -> List[str]:
        """Extract every `<div class="... post ...">` block from a creator listing page
        using balanced `<div>` depth counting (immune to interstitial ad banners)."""
        blocks: List[str] = []
        pattern = re.compile(
            r'<div\b[^>]*\bclass=["\'][^"\']*\bpost\b[^"\']*["\'][^>]*>',
            re.IGNORECASE,
        )
        idx = 0
        n = len(content)
        while idx < n:
            m = pattern.search(content, idx)
            if not m:
                break
            pos = m.end()
            depth = 1
            end_pos = n
            for div_m in re.finditer(r'<(/?)div\b[^>]*>', content[pos:], re.IGNORECASE):
                if div_m.group(1) == "/":
                    depth -= 1
                    if depth == 0:
                        end_pos = pos + div_m.start()
                        idx = pos + div_m.end()
                        break
                else:
                    depth += 1
            else:
                idx = n
            blocks.append(content[pos:end_pos])
        return blocks

    @staticmethod
    def _infer_media_entry(clean_u: str, default_kind: str = "image") -> Dict[str, Any]:
        path_part = clean_u.split("?")[0].split("#")[0].rstrip("/").rsplit("/", 1)[-1]
        fn = unquote(path_part)
        ext = os.path.splitext(fn)[1].lstrip(".").lower()
        video_exts = {"mp4", "m4v", "mov", "webm", "mkv", "avi", "flv", "wmv"}
        img_exts = {"jpg", "jpeg", "png", "webp", "gif", "avif", "bmp", "jfif"}
        is_vid = (ext in video_exts) or (default_kind == "video" and ext not in img_exts)
        if is_vid:
            v_ext = ext or "mp4"
            return {
                "name": fn or f"video.{v_ext}",
                "path": clean_u,
                "mimeType": f"video/{v_ext}",
                "is_temporary": True,  # Preserves signed query parameters on download
            }
        i_ext = ext or "jpg"
        mime_map = {
            "jpg": "image/jpeg",
            "jpeg": "image/jpeg",
            "png": "image/png",
            "webp": "image/webp",
            "gif": "image/gif",
            "avif": "image/avif",
        }
        return {
            "name": fn or f"image.{i_ext}",
            "path": clean_u,
            "mimeType": mime_map.get(i_ext, "image/jpeg"),
            "is_temporary": False,
        }

    def parse_post_html(
        self, content: str, post_id: str, user_id: str, service: str
    ) -> Dict[str, Any]:
        """Parses the HTML of an individual post page into a normalized post dictionary."""
        title_m = re.search(r'<div\b[^>]*\bclass=["\'][^"\']*\bpost-wrap\b[^"\']*["\'][^>]*>\s*<h1>(.*?)</h1>', content, re.DOTALL | re.IGNORECASE)
        title = html.unescape(title_m.group(1).strip()) if title_m else f"Post {post_id}"

        date_m = re.search(r'<span class="post-date">(?:Added\s+)?(.*?)</span>', content)
        raw_date = html.unescape(date_m.group(1).strip()) if date_m else ""
        date_match = re.search(r'(\d{4}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}:\d{2}))?', raw_date)
        if date_match:
            iso_date = f"{date_match.group(1)}T{date_match.group(2)}" if date_match.group(2) else date_match.group(1)
        else:
            iso_date = raw_date[:10] if raw_date else ""

        body = self._extract_balanced_div(content, "post-body")
        media_items: List[Dict[str, Any]] = []
        seen_keys = set()

        def _append_media(raw_url: str, default_kind: str = "image") -> None:
            clean_u = self._normalize_media_url(raw_url)
            if not clean_u:
                return
            dedupe_key = clean_u.split("#")[0]
            if dedupe_key in seen_keys:
                return
            seen_keys.add(dedupe_key)
            media_items.append(self._infer_media_entry(clean_u, default_kind=default_kind))

        if body:
            # Walk all media tags in original document order so mixed photo+video posts
            # keep exact order and never drop items after nested video player wrappers.
            tag_pat = re.compile(
                r'<(?P<tag>img|source|video|a)\b(?P<attrs>[^>]*)>',
                re.IGNORECASE,
            )
            media_ext_pat = re.compile(
                r'\.(?:jpe?g|png|webp|gif|avif|mp4|m4v|mov|webm|mkv|avi)(?:[?#]|$)',
                re.IGNORECASE,
            )
            for m in tag_pat.finditer(body):
                tag_name = m.group("tag").lower()
                attrs = m.group("attrs") or ""
                if tag_name == "img":
                    src_m = (
                        re.search(r'\bdata-original=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
                        or re.search(r'\bdata-full=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
                        or re.search(r'\bdata-lazy-src=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
                        or re.search(r'\bdata-src=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
                        or re.search(r'\bsrc=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
                    )
                    if src_m:
                        _append_media(src_m.group(1), default_kind="image")
                elif tag_name in ("source", "video"):
                    src_m = (
                        re.search(r'\bsrc=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
                        or re.search(r'\bdata-src=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
                    )
                    if src_m:
                        _append_media(src_m.group(1), default_kind="video")
                elif tag_name == "a":
                    href_m = re.search(r'\bhref=["\']([^"\']+)["\']', attrs, re.IGNORECASE)
                    if href_m:
                        href_val = html.unescape(href_m.group(1)).strip()
                        if (
                            "/storage/" in href_val.lower()
                            or "/istorage/" in href_val.lower()
                            or media_ext_pat.search(href_val)
                        ) and not href_val.lower().startswith(("/u/", "/p/")):
                            _append_media(href_val, default_kind="image")

        content_m = re.search(r'<div class="post-wrap">.*?<p>(.*?)</p>', content, re.DOTALL)
        post_content = html.unescape(content_m.group(1).strip()) if content_m else ""

        name_m = re.search(r'<span class="model-name">([^<]+)</span>', content)
        slug_m = re.search(rf'/u/{service}/{user_id}/([^"/\s>]+)', content, re.IGNORECASE)
        if not slug_m:
            slug_m = re.search(r'/u/[^/]+/[^/]+/([^"/\s>]+)', content, re.IGNORECASE)
        alt_m = re.search(
            r'<img[^>]+src="[^"]*istorage/' + re.escape(user_id) + r'\.jpg"[^>]+alt="([^"]+)"',
            content
        )
        title_post_m = re.search(r'<title>([^<]+?)\s*[/|-]', content)

        c_name = ""
        if name_m:
            c_name = clean_text(name_m.group(1).strip())
        elif alt_m:
            c_name = clean_text(alt_m.group(1).strip())
        elif title_post_m:
            c_name = clean_text(title_post_m.group(1).strip())

        slug = clean_text(slug_m.group(1).strip()) if slug_m else (c_name or "")

        primary_file = media_items[0] if media_items else None
        attachments = media_items[1:] if len(media_items) > 1 else []

        return {
            "id": str(post_id),
            "user": str(user_id),
            "username": slug or c_name,
            "creator_name": c_name or slug,
            "artist_name": c_name or slug,
            "service": str(service),
            "title": title,
            "content": post_content,
            "published": iso_date,
            "file": primary_file,
            "attachments": attachments,
            "tags": [],
            "_needs_coomerfans_media": False,
        }

    def fetch_user_posts(
        self,
        parsed: Any,
        page_start: int = 1,
        page_end: int = 999999,
        cancel_event: Optional[threading.Event] = None,
        progress_callback: Optional[Callable] = None,
        date_after: str = "",
        date_before: str = "",
    ) -> List[Dict[str, Any]]:
        """
        Paginates through a creator's posts, extracting title, post ID, thumbnail, and date.
        Post media can then be resolved either in batch or on-demand before downloading.
        """
        service = str(getattr(parsed, "service", "") or "onlyfans").lower()
        user_id = str(getattr(parsed, "user_id", "") or "")
        slug = ""
        if hasattr(parsed, "extra_data") and isinstance(parsed.extra_data, dict):
            slug = parsed.extra_data.get("username", "")

        all_posts: List[Dict[str, Any]] = []
        page = max(1, page_start)

        while page <= page_end:
            if cancel_event and cancel_event.is_set():
                logger.info("CoomerFans post scanning cancelled.", category="api")
                break

            url = f"https://coomerfans.com/u/{service}/{user_id}/{slug}".rstrip("/")
            if page > 1:
                url += f"?page={page}"

            if progress_callback:
                progress_callback(page, len(all_posts), None)

            content = self._fetch_html(url, cancel_event=cancel_event)
            if not content:
                break

            raw_blocks = self._extract_post_blocks(content)
            if not raw_blocks:
                break

            early_stop_date = False
            seen_page_pids = set()
            for block_html in raw_blocks:
                if cancel_event and cancel_event.is_set():
                    break

                link_m = re.search(
                    r'<h[1-6][^>]*>\s*<a\b[^>]*href=["\'](?:https?://(?:www\.)?coomerfans\.com)?/p/(\d+)/([^/"\'?#]+)/([^/"\'?#]+)["\'][^>]*>(.*?)</a>\s*</h[1-6]>',
                    block_html,
                    re.DOTALL | re.IGNORECASE,
                )
                if not link_m:
                    link_m = re.search(
                        r'href=["\'](?:https?://(?:www\.)?coomerfans\.com)?/p/(\d+)/([^/"\'?#]+)/([^/"\'?#]+)["\'][^>]*>(.*?)</a>',
                        block_html,
                        re.DOTALL | re.IGNORECASE,
                    )
                if not link_m:
                    continue

                pid, uid, svc, raw_title = link_m.group(1), link_m.group(2), link_m.group(3), link_m.group(4)
                if pid in seen_page_pids:
                    continue
                seen_page_pids.add(pid)
                rest = block_html[link_m.end() :]

                title = html.unescape(re.sub(r'<[^>]+>', '', raw_title or '').strip())
                date_m = re.search(r'<span class="post-date">(.*?)</span>', rest)
                pub_date = html.unescape(date_m.group(1).strip()) if date_m else ""
                date_match = re.search(r'(\d{4}-\d{2}-\d{2})(?:\s+(\d{2}:\d{2}:\d{2}))?', pub_date)
                if date_match:
                    iso_date = f"{date_match.group(1)}T{date_match.group(2)}" if date_match.group(2) else date_match.group(1)
                    short_date = date_match.group(1)
                else:
                    iso_date = pub_date[:10] if pub_date else ""
                    short_date = iso_date

                # Date Filtering
                if date_after and short_date and short_date < date_after:
                    early_stop_date = True
                    break
                if date_before and short_date and short_date > date_before:
                    continue

                preview_imgs: List[Dict[str, Any]] = []
                thumbs_div = self._extract_balanced_div(rest, "post-thumbs")
                if thumbs_div:
                    for img_m in re.finditer(r'<img\b[^>]*>', thumbs_div, re.IGNORECASE):
                        ttag = img_m.group(0)
                        tsrc_m = re.search(r'\bdata-src=["\']([^"\']+)["\']', ttag, re.IGNORECASE) or re.search(
                            r'\bsrc=["\']([^"\']+)["\']', ttag, re.IGNORECASE
                        )
                        if tsrc_m:
                            u = self._normalize_media_url(tsrc_m.group(1))
                            if u:
                                preview_imgs.append(self._infer_media_entry(u, default_kind="image"))

                thumb_url = preview_imgs[0]["path"] if preview_imgs else ""
                f_obj = preview_imgs[0] if preview_imgs else None
                preview_atts = preview_imgs[1:] if len(preview_imgs) > 1 else []

                content_m = re.search(r'<p>(.*?)</p>', rest, re.DOTALL)
                post_text = html.unescape(content_m.group(1).strip()) if content_m else ""

                all_posts.append(
                    {
                        "id": str(pid),
                        "user": str(uid),
                        "username": slug,
                        "creator_name": slug,
                        "artist_name": slug,
                        "service": str(svc).lower(),
                        "title": title or f"Post {pid}",
                        "content": post_text,
                        "published": iso_date,
                        "thumbnail": thumb_url,
                        "file": f_obj,
                        "attachments": preview_atts,
                        "tags": [],
                        "_needs_coomerfans_media": True,
                    }
                )

            if early_stop_date:
                logger.info(
                    f"CoomerFans: Passed cutoff date ({date_after}) on page {page} — stopping crawl.",
                    category="api",
                )
                break

            has_next = bool(re.search(r'<a class="next"\s+href="[^"]+">Next</a>', content, re.IGNORECASE))
            if not has_next:
                break

            page += 1

        if progress_callback:
            progress_callback(page, len(all_posts), len(all_posts))

        logger.info(
            f"CoomerFans: Discovered {len(all_posts)} posts for {service}/{user_id} across {page - page_start + 1} page(s).",
            category="api",
        )
        return all_posts

    def resolve_posts_media(
        self,
        posts: List[Dict[str, Any]],
        cancel_event: Optional[threading.Event] = None,
        max_workers: int = 4,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> None:
        """
        Resolves full media (images and videos) for posts that still have `_needs_coomerfans_media`.
        Uses thread-local HTTP sessions and polite concurrency to avoid curl_cffi thread races
        and CoomerFans rate-limit/BotGuard drops.
        """
        unresolved = [p for p in posts if p.get("_needs_coomerfans_media")]
        if not unresolved:
            return

        total = len(unresolved)
        logger.info(
            f"Resolving full media for {total} CoomerFans post(s)...",
            category="api",
        )

        challenge_stop = threading.Event()
        stats_lock = threading.Lock()
        done_count = [0]
        failed_count = [0]

        def _resolve_one(post: Dict[str, Any]) -> None:
            if (cancel_event and cancel_event.is_set()) or challenge_stop.is_set():
                return
            pid = post.get("id")
            uid = post.get("user")
            svc = post.get("service")
            if not pid or not uid or not svc:
                return

            url = f"https://coomerfans.com/p/{pid}/{uid}/{svc}"
            worker_sess = self._get_worker_session()
            content = self._fetch_html(url, cancel_event=cancel_event, session=worker_sess)
            if not content:
                if self.last_challenge_blocked:
                    challenge_stop.set()
                with stats_lock:
                    failed_count[0] += 1
                    done_count[0] += 1
                    cur = done_count[0]
                if progress_callback:
                    try:
                        progress_callback(cur, total)
                    except Exception:
                        pass
                return

            full_data = self.parse_post_html(content, post_id=pid, user_id=uid, service=svc)
            if full_data:
                if full_data.get("file"):
                    post["file"] = full_data["file"]
                if full_data.get("attachments") is not None:
                    post["attachments"] = full_data["attachments"]
                if full_data.get("title") and full_data["title"] != f"Post {pid}":
                    post["title"] = full_data["title"]
                if full_data.get("content"):
                    post["content"] = full_data["content"]
            post["_needs_coomerfans_media"] = False
            with stats_lock:
                done_count[0] += 1
                cur = done_count[0]
            if progress_callback:
                try:
                    progress_callback(cur, total)
                except Exception:
                    pass

        workers = max(1, min(max_workers, total))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(_resolve_one, p) for p in unresolved]
            for fut in as_completed(futures):
                if cancel_event and cancel_event.is_set():
                    break
                try:
                    fut.result()
                except Exception as ex:
                    logger.debug(f"Error resolving post media: {ex}", category="api")

        if challenge_stop.is_set():
            logger.warning(
                f"CoomerFans media resolution paused due to verification challenge ({done_count[0] - failed_count[0]}/{total} resolved). "
                "Verify CoomerFans in the Browser tab and retry.",
                category="api",
            )
        elif failed_count[0] > 0:
            logger.warning(
                f"CoomerFans media resolution failed for {failed_count[0]}/{total} post(s); "
                "those posts may be missing videos or extra images.",
                category="api",
            )


# Singleton instance and module-level helpers
_coomerfans_client = CoomerFansClient()


def fetch_creator_profile(parsed: Any) -> Dict[str, Any]:
    return _coomerfans_client.fetch_creator_profile(parsed)


def fetch_single_post(parsed: Any) -> Optional[Dict[str, Any]]:
    return _coomerfans_client.fetch_single_post(parsed)


def fetch_user_posts(
    parsed: Any,
    page_start: int = 1,
    page_end: int = 999999,
    cancel_event: Optional[threading.Event] = None,
    progress_callback: Optional[Callable] = None,
    date_after: str = "",
    date_before: str = "",
) -> List[Dict[str, Any]]:
    return _coomerfans_client.fetch_user_posts(
        parsed=parsed,
        page_start=page_start,
        page_end=page_end,
        cancel_event=cancel_event,
        progress_callback=progress_callback,
        date_after=date_after,
        date_before=date_before,
    )


def resolve_posts_media(
    posts: List[Dict[str, Any]],
    cancel_event: Optional[threading.Event] = None,
    max_workers: int = 4,
    progress_callback: Optional[Callable[[int, int], None]] = None,
) -> None:
    return _coomerfans_client.resolve_posts_media(
        posts=posts,
        cancel_event=cancel_event,
        max_workers=max_workers,
        progress_callback=progress_callback,
    )
