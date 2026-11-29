"""
Pawchive Temporary File Resolution, Signed-URL Refresh & Preview Upgrade Mixin
Decomposed from core/downloader_url_postprocess.py to keep modules cohesive and under 1,000 lines.
"""

import re
import threading
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import requests

from core.downloader_http_negotiator import _pawchive_user_agent
from core.downloader_models import DownloadTask
from core.logger import logger


class PawchiveTempResolverMixin:
    """Resolves, caches, refreshes, and upgrades Pawchive t1-t4 temporary URLs and preview tasks."""

    @staticmethod
    def _extract_pawchive_temp_token(url: str) -> str:
        """Extract the immutable /f/<token>/ or /d/<token>/ identifier from a t1-t4.pawchive.pw URL."""
        if not url:
            return ""
        m = re.search(r"\bt\d+\.pawchive\.pw/(?:f|d)/([^/?#]+)/", str(url), re.IGNORECASE)
        return m.group(1).lower() if m else ""

    @staticmethod
    def _canonical_pawchive_media_keys(path_or_url: str) -> List[str]:
        """Return canonical lookup keys (relative data path + 64-hex SHA256 if present) for matching
        Pawchive thumbnail/data paths across /data/, /thumbnail/data/, and 2- vs 3-char shard prefixes."""
        if not path_or_url:
            return []
        raw = str(path_or_url).split("?")[0].split("#")[0].strip()
        if not raw:
            return []
        keys: List[str] = []
        if "://" in raw:
            raw = "/" + raw.split("://", 1)[1].partition("/")[2]
        raw_low = raw.lower()
        for prefix in ("/thumbnail/data/", "/data/"):
            if raw_low.startswith(prefix):
                raw_low = "/" + raw_low[len(prefix):]
                break
        if not raw_low.startswith("/"):
            raw_low = "/" + raw_low
        keys.append(raw_low)
        m_hash = re.search(r"/([0-9a-f]{64})(?:\.[a-z0-9]+)?$", raw_low)
        if m_hash:
            sha = m_hash.group(1)
            if sha not in keys:
                keys.append(sha)
        return keys

    @staticmethod
    def _is_pawchive_temp_url_expired(url: str, grace_seconds: float = 15.0) -> bool:
        """Return True if a signed t1-t4.pawchive.pw URL's ?e=<unix_ts> has expired (or expires within grace)."""
        if not url or not re.search(r"\bt\d+\.pawchive\.pw\b", str(url), re.IGNORECASE):
            return False
        m = re.search(r"[?&]e=(\d+)", str(url))
        if not m:
            return False
        try:
            return (time.time() + max(0.0, grace_seconds)) >= float(m.group(1))
        except Exception:
            return False

    @staticmethod
    def _is_pawchive_temp_expired(fobj: Dict[str, Any]) -> bool:
        """Returns True if the temporary Pawchive URL or temp_expires has expired.
        When a signed URL contains ?e=<unix_ts>, that cryptographic expiry is authoritative over
        potentially stale temp_expires metadata."""
        if not isinstance(fobj, dict):
            return False
        raw_p = fobj.get("path") if isinstance(fobj.get("path"), str) else ""
        temp_u = (
            fobj.get("temp_download_url")
            or fobj.get("temp_url")
            or (raw_p if re.search(r"\bt\d+\.pawchive\.pw\b", raw_p) else "")
        )
        if temp_u:
            m = re.search(r"[?&]e=(\d+)", temp_u)
            if m:
                try:
                    return time.time() > float(m.group(1))
                except Exception:
                    pass
        temp_expires = fobj.get("temp_expires")
        if temp_expires:
            try:
                from datetime import datetime, timezone
                exp_dt = datetime.fromisoformat(str(temp_expires).replace("Z", "+00:00"))
                if datetime.now(timezone.utc) > exp_dt:
                    return True
            except Exception:
                pass
        return False

    def _resolve_pawchive_deferred_attachments(self, post: Dict[str, Any], domain: str = "pawchive.pw") -> int:
        """
        Resolves signed t1-t4.pawchive.pw temporary download URLs for Pawchive attachments
        (either via direct 'temp_url' in API JSON or scraping post HTML for legacy 'deferred: True' items).
        """
        if not isinstance(post, dict):
            return 0
        attachments = post.get("attachments", [])
        if not isinstance(attachments, list):
            attachments = []

        resolved_count = 0
        targets = []
        main_f = post.get("file")
        if isinstance(main_f, dict):
            targets.append(main_f)
        for a in attachments:
            if isinstance(a, dict):
                targets.append(a)

        # 1. Resolve direct temp_download_url / temp_url fields provided in the API JSON for file and attachments
        for target in targets:
            temp_u = target.get("temp_download_url") or target.get("temp_url")
            if temp_u and not str(temp_u).split("?")[0].lower().endswith(".m3u8") and not self._is_pawchive_temp_expired(target):
                orig_p = target.get("path")
                if orig_p and not str(orig_p).startswith(("http://", "https://")) and not target.get("_orig_path"):
                    target["_orig_path"] = orig_p
                target["path"] = temp_u
                target["is_temporary"] = True
                target["preview_only"] = False
                resolved_count += 1

        # 2. Only scrape post HTML for legacy 'deferred: True' attachments that lack a direct temp_url.
        #    Never scrape HTML for unimported (has_full=False) or bare preview_only posts, which
        #    have no temporary links in HTML and would otherwise trigger hundreds of wasted page fetches.
        if post.get("has_full") is False:
            return resolved_count

        deferred_items = [
            a for a in attachments
            if isinstance(a, dict) and a.get("deferred") and not a.get("is_temporary") and (not a.get("path") or not str(a.get("path", "")).startswith("http"))
        ]
        if not deferred_items:
            return resolved_count

        post_id = str(post.get("id") or "")
        service = post.get("service") or ""
        user_id = str(post.get("user") or "")
        if not post_id or not service or not user_id:
            return resolved_count

        eff_domain = domain if "pawchive" in (domain or "") else "pawchive.pw"
        page_url = f"https://{eff_domain}/{service}/user/{user_id}/post/{post_id}"
        logger.debug(f"Fetching post HTML to resolve {len(deferred_items)} temporary oversized file(s): {page_url}", category="downloader")

        session = self._new_cookieless_session()
        session_headers = {
            "User-Agent": _pawchive_user_agent(),
            "Referer": f"https://{eff_domain}/",
            "X-Contact": "https://github.com/whyamihere773/Pawchive-Downloader",
            "X-Client-Notice": (
                "Pawchive Downloader user here! Love your site. If my client is ever causing server strain, "
                "please open an issue on GitHub instead of a hard ban and I'll fix my request pacing immediately."
            ),
        }
        session.headers.update(session_headers)
        try:
            resp = session.get(page_url, timeout=20)
            if resp.status_code != 200 or not resp.text:
                logger.warning(f"Could not fetch HTML for post {post_id} (HTTP {resp.status_code}) to resolve temporary files", category="downloader")
                return resolved_count

            matches = re.findall(r'(?:href|src)=["\'](https://t\d+\.pawchive\.pw/(?:f|d)/[^"\']+)["\']', resp.text)
            temp_map: Dict[str, str] = {}
            for raw_u in matches:
                u = raw_u.replace("&amp;", "&")
                path_part = u.split("?")[0].split("/")[-1]
                name = urllib.parse.unquote(path_part)
                if name and name not in temp_map:
                    temp_map[name] = u

            if not temp_map:
                logger.info(f"Post {post_id} has {len(deferred_items)} deferred attachment(s), but temporary links are expired or unavailable", category="downloader")
                return resolved_count

            html_resolved = 0
            lower_map = {k.lower(): v for k, v in temp_map.items()}
            for att in deferred_items:
                att_name = att.get("name") or ""
                matched_url = temp_map.get(att_name) or lower_map.get(att_name.lower())
                if matched_url:
                    orig_p = att.get("path")
                    if orig_p and not str(orig_p).startswith(("http://", "https://")) and not att.get("_orig_path"):
                        att["_orig_path"] = orig_p
                    att["path"] = matched_url
                    att["is_temporary"] = True
                    att["preview_only"] = False
                    html_resolved += 1

            if isinstance(main_f, dict) and (main_f.get("deferred") or main_f.get("preview_only")) and not main_f.get("is_temporary"):
                mf_name = main_f.get("name") or ""
                matched_mf_url = temp_map.get(mf_name) or lower_map.get(mf_name.lower())
                if matched_mf_url:
                    orig_p = main_f.get("path")
                    if orig_p and not str(orig_p).startswith(("http://", "https://")) and not main_f.get("_orig_path"):
                        main_f["_orig_path"] = orig_p
                    main_f["path"] = matched_mf_url
                    main_f["is_temporary"] = True
                    main_f["preview_only"] = False
                    html_resolved += 1

            resolved_count += html_resolved
            if html_resolved > 0:
                logger.info(f"✨ Resolved {html_resolved}/{len(deferred_items)} temporary oversized file(s) from t1.pawchive.pw for post {post_id}", category="downloader")
            return resolved_count
        except Exception as e:
            logger.warning(f"Failed resolving temporary attachments for post {post_id}: {e}", category="downloader")
            return resolved_count
        finally:
            try:
                session.close()
            except Exception:
                pass

    def _get_pawchive_post_refresh_state(self):
        lock = getattr(self, "_pawchive_post_refresh_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._pawchive_post_refresh_lock = lock
        cache = getattr(self, "_pawchive_post_refresh_cache", None)
        if cache is None:
            cache = {}
            self._pawchive_post_refresh_cache = cache
        inflight = getattr(self, "_pawchive_post_inflight", None)
        if inflight is None:
            inflight = {}
            self._pawchive_post_inflight = inflight
        return lock, cache, inflight

    def _fetch_pawchive_post_fresh_media(
        self,
        service: str,
        user_id: str,
        post_id: str,
        force_refresh: bool = False,
    ) -> Tuple[Dict[str, Dict[str, str]], float]:
        """Single-flight, short-TTL cached lookup of fresh Pawchive post media URLs.
        Queries the JSON post API with the identifiable PawchiveDownloader UA (falling back to HTML
        only if JSON lacks temp URLs and the post is not unimported). Returns (index_dict, fetched_at)."""
        empty_idx: Dict[str, Dict[str, str]] = {
            "by_token": {},
            "by_rel_key": {},
            "by_name": {},
            "by_name_lower": {},
        }
        cache_key = (str(service).lower(), str(user_id), str(post_id))
        lock, cache, inflight = self._get_pawchive_post_refresh_state()

        while True:
            now = time.monotonic()
            with lock:
                cached = cache.get(cache_key)
                if cached is not None and not force_refresh:
                    exp_mono, fetched_mono, idx = cached
                    if now < exp_mono:
                        return idx, fetched_mono
                wait_evt = inflight.get(cache_key)
                if wait_evt is None:
                    my_evt = threading.Event()
                    inflight[cache_key] = my_evt
                    break
            wait_evt.wait(timeout=25.0)
            force_refresh = False

        result_idx: Dict[str, Dict[str, str]] = {
            "by_token": {},
            "by_rel_key": {},
            "by_name": {},
            "by_name_lower": {},
        }
        fetched_mono = time.monotonic()
        has_any = False

        def _index_url(u: str, item_name: str = "", item_path: str = "", prefer: bool = False) -> None:
            nonlocal has_any
            if not u or str(u).split("?")[0].lower().endswith(".m3u8"):
                return
            if self._is_pawchive_temp_url_expired(u, grace_seconds=5.0):
                return
            has_any = True
            tok = self._extract_pawchive_temp_token(u)
            if tok and (prefer or tok not in result_idx["by_token"]):
                result_idx["by_token"][tok] = u
            for rk in self._canonical_pawchive_media_keys(item_path):
                if prefer or rk not in result_idx["by_rel_key"]:
                    result_idx["by_rel_key"][rk] = u
            url_basename = urllib.parse.unquote(u.split("?")[0].split("/")[-1])
            for nm in (item_name, url_basename):
                if nm:
                    if prefer or nm not in result_idx["by_name"]:
                        result_idx["by_name"][nm] = u
                    nm_low = nm.lower()
                    if prefer or nm_low not in result_idx["by_name_lower"]:
                        result_idx["by_name_lower"][nm_low] = u

        try:
            cancel_evt = getattr(self, "_cancel_event", None)
            if cancel_evt is not None and cancel_evt.is_set():
                return empty_idx, fetched_mono

            sess = self._get_worker_session() if hasattr(self, "_get_worker_session") else requests.Session()
            api_url = f"https://pawchive.pw/api/v1/{service}/user/{user_id}/post/{post_id}"
            api_headers = {
                "User-Agent": _pawchive_user_agent(),
                "Referer": "https://pawchive.pw/",
                "Accept": "application/json, text/css, */*",
                "X-Contact": "https://github.com/whyamihere773/Pawchive-Downloader",
            }
            gov = getattr(self, "pawchive_governor", None)
            if gov is not None:
                gov.record_request_sent("pawchive.pw")

            post_obj: Optional[Dict[str, Any]] = None
            try:
                r = sess.get(api_url, headers=api_headers, timeout=15)
                if r.status_code == 200:
                    payload = r.json()
                    if isinstance(payload, dict):
                        post_obj = payload.get("post") if isinstance(payload.get("post"), dict) else payload
            except Exception as ex:
                logger.debug(f"Pawchive JSON refresh failed for post {post_id}: {ex}", category="downloader")

            if isinstance(post_obj, dict):
                items: List[Dict[str, Any]] = []
                mf = post_obj.get("file")
                if isinstance(mf, dict):
                    items.append(mf)
                atts = post_obj.get("attachments")
                if isinstance(atts, list):
                    items.extend(a for a in atts if isinstance(a, dict))
                post_has_full = post_obj.get("has_full")
                for item in items:
                    item_name = str(item.get("name") or "")
                    item_path = str(item.get("_orig_path") or item.get("path") or "")
                    temp_u = str(item.get("temp_download_url") or item.get("temp_url") or "")
                    if temp_u and not self._is_pawchive_temp_expired(item):
                        _index_url(temp_u, item_name=item_name, item_path=item_path, prefer=True)
                    elif (
                        item_path
                        and not item.get("preview_only")
                        and not item.get("deferred")
                        and (post_has_full is not False or bool(str(item.get("server") or "").strip() or item.get("node") is not None))
                    ):
                        srv = str(item.get("server") or post_obj.get("server") or "").strip().rstrip("/")
                        if not srv and item.get("node") is not None:
                            srv = f"https://n{item.get('node')}.pawchive.pw"
                        if srv and not srv.startswith(("http://", "https://")):
                            srv = f"https://{srv}"
                        if item_path.startswith(("http://", "https://")) and "img.pawchive.pw" not in item_path.lower() and "/thumbnail/" not in item_path.lower():
                            _index_url(item_path, item_name=item_name, item_path=item_path, prefer=False)
                        elif srv or post_has_full is True:
                            clean_rel = "/" + item_path.lstrip("/")
                            if clean_rel.startswith("/data/"):
                                clean_rel = clean_rel[5:]
                            full_u = f"{srv or 'https://file.pawchive.pw'}/data{clean_rel}"
                            _index_url(full_u, item_name=item_name, item_path=item_path, prefer=False)

            # Fallback to HTML only if JSON yielded no temp tokens and the post is not marked unimported
            need_html = (not result_idx["by_token"]) and (not isinstance(post_obj, dict) or post_obj.get("has_full") is not False)
            if need_html and not (cancel_evt is not None and cancel_evt.is_set()):
                page_url = f"https://pawchive.pw/{service}/user/{user_id}/post/{post_id}"
                html_headers = {
                    "User-Agent": _pawchive_user_agent(),
                    "Referer": "https://pawchive.pw/",
                    "X-Contact": "https://github.com/whyamihere773/Pawchive-Downloader",
                }
                try:
                    if gov is not None:
                        gov.record_request_sent("pawchive.pw")
                    hr = sess.get(page_url, headers=html_headers, timeout=15)
                    if hr.status_code == 200 and hr.text:
                        matches = re.findall(r'(?:href|src)=["\'](https://t\d+\.pawchive\.pw/(?:f|d)/[^"\']+)["\']', hr.text)
                        for raw_u in matches:
                            u = raw_u.replace("&amp;", "&")
                            _index_url(u, prefer=True)
                except Exception as ex:
                    logger.debug(f"Pawchive HTML refresh fallback failed for post {post_id}: {ex}", category="downloader")
        finally:
            ttl = 120.0 if has_any else 45.0
            fetched_mono = time.monotonic()
            with lock:
                if len(cache) >= 256:
                    expired_keys = [k for k, v in cache.items() if fetched_mono >= v[0]]
                    for ek in expired_keys:
                        cache.pop(ek, None)
                    if len(cache) >= 256:
                        oldest_k = min(cache.items(), key=lambda kv: kv[1][1])[0]
                        cache.pop(oldest_k, None)
                cache[cache_key] = (fetched_mono + ttl, fetched_mono, result_idx)
                done_evt = inflight.pop(cache_key, None)
            if done_evt is not None:
                done_evt.set()

        return result_idx, fetched_mono

    def _refresh_pawchive_temp_url(self, task: DownloadTask, expired_url: Optional[str] = None) -> Optional[str]:
        """Re-fetches a Pawchive post (via cached JSON API with HTML fallback) to obtain a fresh
        signed t1-t4.pawchive.pw URL for an expired link. Matches by immutable /f/<token>/ first,
        then old URL basename, then task filename (with or without leading index prefix)."""
        service = getattr(task, "service", "")
        user_id = str(getattr(task, "user_id", "") or "")
        post_id = str(getattr(task, "post_id", "") or "")
        filename = getattr(task, "filename", "") or ""
        old_url = str(expired_url or getattr(task, "url", "") or "")
        if not service or not user_id or not post_id:
            return None

        old_tok = self._extract_pawchive_temp_token(old_url)
        old_url_base = urllib.parse.unquote(old_url.split("?")[0].split("/")[-1]) if old_url else ""
        stripped_fn = re.sub(r"^\d{1,4}_", "", filename) if filename else ""

        def _match(idx: Dict[str, Dict[str, str]]) -> Optional[str]:
            if old_tok:
                hit = idx["by_token"].get(old_tok)
                if hit:
                    return hit
            for candidate in (old_url_base, filename, stripped_fn):
                if not candidate:
                    continue
                hit = idx["by_name"].get(candidate) or idx["by_name_lower"].get(candidate.lower())
                if hit:
                    return hit
            return None

        try:
            idx, fetched_mono = self._fetch_pawchive_post_fresh_media(service, user_id, post_id, force_refresh=False)
            matched = _match(idx)
            # If the cached URL is identical to the just-rejected expired URL and cache isn't brand-new,
            # force one live re-fetch in case the signature rotated after the cache entry was populated.
            if matched and old_url and matched == old_url and (time.monotonic() - fetched_mono) >= 5.0:
                idx, _ = self._fetch_pawchive_post_fresh_media(service, user_id, post_id, force_refresh=True)
                matched = _match(idx)
            if matched and not self._is_pawchive_temp_url_expired(matched, grace_seconds=5.0):
                return matched
        except Exception as ex:
            logger.debug(f"Failed re-resolving temporary URL for {filename or old_url}: {ex}", category="downloader")
        return None

    def _upgrade_pawchive_preview_url(
        self,
        task: DownloadTask,
        preview_url: str,
        allow_temp: bool = True,
    ) -> Optional[str]:
        """Checks cached Pawchive post media to see if a stale/resumed img.pawchive.pw thumbnail
        task now has a live full-size temp_url (or permanent storage node URL) available."""
        service = getattr(task, "service", "")
        user_id = str(getattr(task, "user_id", "") or "")
        post_id = str(getattr(task, "post_id", "") or "")
        if not service or not user_id or not post_id or not preview_url:
            return None
        if "img.pawchive.pw" not in str(preview_url).lower():
            return None

        try:
            idx, _ = self._fetch_pawchive_post_fresh_media(service, user_id, post_id, force_refresh=False)
            matched: Optional[str] = None
            for rk in self._canonical_pawchive_media_keys(preview_url):
                hit = idx["by_rel_key"].get(rk)
                if hit:
                    matched = hit
                    break
            if not matched:
                filename = getattr(task, "filename", "") or ""
                stripped_fn = re.sub(r"^\d{1,4}_", "", filename) if filename else ""
                for candidate in (filename, stripped_fn):
                    if not candidate:
                        continue
                    hit = idx["by_name"].get(candidate) or idx["by_name_lower"].get(candidate.lower())
                    if hit:
                        matched = hit
                        break
            if not matched:
                return None
            if not allow_temp and re.search(r"\bt\d+\.pawchive\.pw\b", matched, re.IGNORECASE):
                return None
            if "img.pawchive.pw" in matched.lower() or "/thumbnail/" in matched.lower():
                return None
            if self._is_pawchive_temp_url_expired(matched, grace_seconds=5.0):
                return None
            return matched
        except Exception as ex:
            logger.debug(f"Failed checking Pawchive preview upgrade for {getattr(task, 'filename', '')}: {ex}", category="downloader")
            return None
