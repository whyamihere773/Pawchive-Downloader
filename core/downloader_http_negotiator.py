"""
Downloader HTTP Mirror Negotiation & Request Headers Mixin
Decomposed from core/downloader_transfer_http.py for proactive modularity.
"""

from datetime import datetime, timezone
import email.utils
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from core.downloader_models import DownloadTask, _CONTACT_HEADERS
from core.downloader_retries_pacing import extract_url_host
from core.filter_engine import FilterOptions
from core.logger import logger
from core.providers import cookie_for_url, provider_for_host

_CACHED_PAWCHIVE_UA: Optional[str] = None
_PAWCHIVE_DIRECT_NODE_404_RE = re.compile(r"\b(?:n\d+|img)\.pawchive\.pw\b", re.IGNORECASE)


def _parse_retry_after_seconds(raw_header: Any, default_s: float = 15.0) -> Tuple[float, str]:
    """Parse Retry-After header as integer/float seconds or RFC 7231 HTTP-date, clamped to [1, 120]s."""
    text = str(raw_header or "").strip()
    if text:
        try:
            secs = float(text)
            clamped = min(max(secs, 1.0), 120.0)
            label = str(int(round(clamped))) if text.isdigit() else f"{clamped:g}"
            return clamped, label
        except ValueError:
            pass
        try:
            dt = email.utils.parsedate_to_datetime(text)
            if dt is not None:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                delta = (dt - datetime.now(timezone.utc)).total_seconds()
                clamped = min(max(delta, 1.0), 120.0)
                return clamped, str(int(round(clamped)))
        except Exception:
            pass
    clamped_def = min(max(float(default_s), 1.0), 120.0)
    return clamped_def, str(int(round(clamped_def)))


def _pawchive_user_agent() -> str:
    global _CACHED_PAWCHIVE_UA
    if _CACHED_PAWCHIVE_UA is None:
        ver = "1.4.7"
        try:
            from services.update_service import get_local_version_info
            v = str((get_local_version_info() or {}).get("version") or "").strip().lstrip("v")
            if v:
                ver = v
        except Exception:
            pass
        _CACHED_PAWCHIVE_UA = f"PawchiveDownloader/{ver} (https://github.com/whyamihere773/Pawchive-Downloader)"
    return _CACHED_PAWCHIVE_UA


class DownloaderHttpNegotiatorMixin:
    """Builds host-specific headers and negotiates HTTP responses across mirrors."""

    def _new_cookieless_session(self) -> requests.Session:
        """Create a fresh cookieless session that still honors self._proxy_url."""
        sess = requests.Session()
        proxy_url = getattr(self, "_proxy_url", "") or ""
        if proxy_url:
            sess.proxies = {"http": proxy_url, "https": proxy_url}
        return sess

    def _build_request_headers(
        self,
        task: DownloadTask,
        attempt_url: str,
        range_headers: Dict[str, str],
    ) -> Dict[str, str]:
        """Construct provider-specific request headers and per-site cookies for an HTTP GET."""
        req_headers = dict(range_headers)
        u_low = attempt_url.lower()
        if "bunkr" in u_low or "cdn.cr" in u_low or "scdn.st" in u_low or (hasattr(task, "service") and task.service == "bunkr"):
            req_headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://bunkr.cr/"
            req_headers["Origin"] = "https://bunkr.cr"
            req_headers["Accept"] = "*/*"
        elif "erome" in u_low:
            req_headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://www.erome.com/"
            req_headers["Accept"] = "*/*"
        elif "nhentai" in u_low:
            req_headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://nhentai.net/"
            req_headers["Accept"] = "*/*"
        elif "coomerfans" in u_low:
            req_headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://coomerfans.com/"
            req_headers["Accept"] = "*/*"
        elif "coomer" in u_low:
            req_headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://coomer.st/"
            req_headers["Accept"] = "*/*"
        elif "pawchive" in u_low:
            req_headers["User-Agent"] = _pawchive_user_agent()
            req_headers["Referer"] = "https://pawchive.pw/"
            req_headers["Accept"] = "*/*"
        elif "cum.st" in u_low:
            req_headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://cum.st/"
            req_headers["Accept"] = "*/*"
        elif "patreon.com" in u_low or "patreonusercontent.com" in u_low or ("patreon.com" in str(getattr(task, "post_url", "") or "").lower()):
            from core.providers import user_agent_for_url
            req_headers["User-Agent"] = user_agent_for_url("https://www.patreon.com/") or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://www.patreon.com/"
            req_headers["Origin"] = "https://www.patreon.com"
            req_headers["Accept"] = "*/*"
        elif "fanbox.cc" in u_low or "pximg.net" in u_low or ("fanbox.cc" in str(getattr(task, "post_url", "") or "").lower()):
            from core.providers import user_agent_for_url
            req_headers["User-Agent"] = user_agent_for_url("https://www.fanbox.cc/") or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://www.fanbox.cc/"
            req_headers["Origin"] = "https://www.fanbox.cc"
            req_headers["Accept"] = "*/*"
        elif (
            "subscribestar.adult" in u_low
            or "subscribestar.adult" in str(getattr(task, "post_url", "") or "").lower()
        ):
            from core.providers import user_agent_for_url
            req_headers["User-Agent"] = user_agent_for_url("https://subscribestar.adult/") or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://subscribestar.adult/"
            req_headers["Accept"] = "*/*"
        elif "subscribestar.com" in u_low or "subscribestar.com" in str(getattr(task, "post_url", "") or "").lower():
            from core.providers import user_agent_for_url
            req_headers["User-Agent"] = user_agent_for_url("https://www.subscribestar.com/") or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://www.subscribestar.com/"
            req_headers["Accept"] = "*/*"
        elif "coomerfans.com" in u_low or "coomerfans.com" in str(getattr(task, "post_url", "") or "").lower():
            from core.providers import user_agent_for_url
            req_headers["User-Agent"] = user_agent_for_url("https://coomerfans.com/") or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://coomerfans.com/"
            req_headers["Accept"] = "*/*"
        else:
            req_headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            req_headers["Referer"] = "https://kemono.cr/"
            req_headers["Accept"] = "*/*"

        # The login cookie only goes to the site it belongs to
        _mod = sys.modules.get("core.downloader")
        _pfh = getattr(_mod, "provider_for_host", provider_for_host) if _mod is not None else provider_for_host
        matched_prov = _pfh(attempt_url)
        if matched_prov:
            site_cookie = cookie_for_url(attempt_url, self._clean_cookie)
            if site_cookie:
                req_headers["Cookie"] = site_cookie
            else:
                from core.providers import is_direct_provider
                if not is_direct_provider(matched_prov):
                    req_headers.update(_CONTACT_HEADERS)

        return req_headers

    def _acquire_http_response(
        self,
        *,
        task: DownloadTask,
        session: requests.Session,
        options: Optional[FilterOptions],
        full_urls: List[str],
        preview_urls: List[str],
        allow_thumb_fallback: bool,
        range_headers: Dict[str, str],
        mode: str,
        existing_size: int,
    ) -> Tuple[Any, str, int, Dict[str, str], Optional[Tuple[bool, str]]]:
        """Negotiate an open HTTP response across full-size mirrors and optional thumbnail fallback.

        Returns (resp, mode, existing_size, winning_req_headers, early_return_or_none).
        """
        resp = None
        req_headers: Dict[str, str] = dict(range_headers)
        # Two passes across full-size mirrors; small preview copy ONLY if fallback_to_thumbnails is enabled
        # and ONLY when full-size mirrors were missing/unavailable (never on temporary 429 rate-limits).
        is_pawchive_task = any("pawchive" in u.lower() for u in full_urls)
        pass1_urls = full_urls[:1] if (is_pawchive_task and len(full_urls) > 1) else full_urls
        pass_lists = [full_urls, pass1_urls] + ([preview_urls] if (preview_urls and allow_thumb_fallback) else [])
        pawchive_404_urls: set = set()
        saw_429 = False
        saw_404 = False
        saw_403 = False
        saw_expired_pawchive_temp = False
        last_error_status = 0
        last_retry_after = ""

        for pass_idx, raw_urls in enumerate(pass_lists):
            # Never downgrade a temporarily rate-limited full-size file to a thumbnail preview
            if pass_idx == 2 and saw_429:
                break
            urls_to_try = [u for u in raw_urls if u not in pawchive_404_urls] if pass_idx > 0 else list(raw_urls)
            if not urls_to_try:
                continue
            if pass_idx == 1:
                early_pause = self._sleep_interruptible(task, 1.5)
                if early_pause is not None:
                    return None, mode, existing_size, req_headers, early_pause

            for url_idx, attempt_url in enumerate(urls_to_try):
                early_pause = self._wait_if_globally_paused(task)
                if early_pause is not None:
                    return None, mode, existing_size, req_headers, early_pause

                # Proactively refresh expired Pawchive signed temporary URLs (?e=<ts> in the past)
                # before sending a doomed HTTP GET (common on resumed/long-running queues).
                if (
                    re.search(r"\bt\d+\.pawchive\.pw\b", attempt_url, re.IGNORECASE)
                    and hasattr(self, "_is_pawchive_temp_url_expired")
                    and self._is_pawchive_temp_url_expired(attempt_url)
                ):
                    proactive_url = self._refresh_pawchive_temp_url(task, expired_url=attempt_url)
                    if proactive_url and proactive_url != attempt_url:
                        logger.info(
                            f"✨ Proactively refreshed expired temporary download URL for {task.filename}",
                            category="downloader",
                        )
                        attempt_url = proactive_url
                        task.url = proactive_url

                if attempt_url not in task._tried_urls:
                    task._tried_urls.append(attempt_url)

                req_headers = self._build_request_headers(task, attempt_url, range_headers)
                u_low = attempt_url.lower()
                attempt_host = extract_url_host(attempt_url)

                stream_timeout = (25, 60)
                rate_guard_active = self._is_rate_guard_active(options)
                if rate_guard_active and not self._wait_pawchive_pace_slot(task, attempt_url, respect_cooldown=not (pass_idx > 0 and saw_429)):
                    if self._cancel_event.is_set() or self.is_batch_cancelled(task):
                        return None, mode, existing_size, req_headers, (False, "Cancelled")
                    return None, mode, existing_size, req_headers, (False, "Batch paused by user")

                # Universal per-site governor pacing (all non-Pawchive HTTP sites + direct platforms)
                site_gov = None
                direct_prov_id = ""
                if rate_guard_active and attempt_host and "pawchive.pw" not in attempt_host:
                    try:
                        from core.providers import is_direct_provider, provider_for_host as _pfh_dir
                        from core.rate_governor_registry import rate_governor_registry
                        task_purl = str(getattr(task, "post_url", "") or "").lower()
                        if is_direct_provider(attempt_host):
                            site_gov = rate_governor_registry.get_for_host(attempt_host)
                            direct_prov_id = getattr(site_gov, "provider_id", "") or ""
                        elif task_purl and is_direct_provider(task_purl):
                            direct_prov_id = _pfh_dir(task_purl)
                            site_gov = rate_governor_registry.get_for_provider(direct_prov_id) if direct_prov_id else None
                        else:
                            site_gov = rate_governor_registry.get_or_create_for_host(attempt_host)
                        if site_gov is not None:
                            if hasattr(site_gov, "is_auth_expired"):
                                is_exp, exp_reason = site_gov.is_auth_expired()
                                if is_exp:
                                    return None, mode, existing_size, req_headers, (False, exp_reason)
                            wait_d = site_gov.reserve_pace_slot(attempt_host, respect_cooldown=True)
                            if wait_d > 0.0:
                                early_d = self._sleep_interruptible(task, wait_d)
                                if early_d is not None:
                                    return None, mode, existing_size, req_headers, early_d
                    except Exception:
                        site_gov = None

                early_pause = self._wait_if_globally_paused(task)
                if early_pause is not None:
                    return None, mode, existing_size, req_headers, early_pause
                try:
                    if rate_guard_active and "pawchive.pw" in attempt_host and getattr(self, "pawchive_governor", None) is not None:
                        self.pawchive_governor.record_request_sent(attempt_host)
                    elif site_gov is not None:
                        site_gov.record_request_sent(attempt_host)
                    t_req_start = time.monotonic()
                    resp = session.get(attempt_url, stream=True, timeout=stream_timeout, headers=req_headers)
                    ttfb_s = max(0.0, time.monotonic() - t_req_start)
                    if resp.status_code in (200, 206, 416):
                        task.url = attempt_url
                        if rate_guard_active and "pawchive" in u_low:
                            self._note_pawchive_ttfb(attempt_host, ttfb_s)
                            self._on_pawchive_request_succeeded(attempt_host)
                        elif site_gov is not None:
                            site_gov.on_request_succeeded(attempt_host)
                        break
                    elif resp.status_code == 401 and site_gov is not None and direct_prov_id and hasattr(site_gov, "trip_auth_expired"):
                        reason_401 = f"{getattr(site_gov, 'display_name', 'Platform')} session expired (HTTP 401) — please sign in again."
                        site_gov.trip_auth_expired(reason_401)
                        resp.close()
                        resp = None
                        return None, mode, existing_size, req_headers, (False, reason_401)
                    elif resp.status_code == 429 and site_gov is not None:
                        ra_s, _ = _parse_retry_after_seconds(resp.headers.get("Retry-After"), default_s=20.0)
                        site_gov.on_429(attempt_host, retry_after_s=ra_s)
                    elif resp.status_code == 403 and (
                        "patreonusercontent.com" in u_low
                        or ("cloudfront.net" in u_low and direct_prov_id in ("subscribestar", "subscribestar_adult"))
                    ):
                        # Refresh expired signed direct-platform CDN URL lazily on 403
                        refresh_pid = "patreon" if "patreonusercontent.com" in u_low else direct_prov_id
                        try:
                            from services.direct_providers import direct_provider_registry
                            p_prov = direct_provider_registry.get(refresh_pid)
                            fresh_p = p_prov.refresh_expiring_media_url(task) if (p_prov and hasattr(p_prov, "refresh_expiring_media_url")) else None
                            if fresh_p and fresh_p != attempt_url:
                                resp.close()
                                logger.info(f"✨ Refreshed expired {p_prov.display_name} media URL for {task.filename}", category="downloader")
                                task.url = fresh_p
                                retry_h = self._build_request_headers(task, fresh_p, range_headers)
                                r_p = session.get(fresh_p, stream=True, timeout=stream_timeout, headers=retry_h)
                                if r_p.status_code in (200, 206, 416):
                                    resp = r_p
                                    req_headers = retry_h
                                    if site_gov is not None:
                                        site_gov.on_request_succeeded(extract_url_host(fresh_p))
                                    break
                                r_p.close()
                        except Exception:
                            pass
                    elif resp.status_code in (403, 404) and re.search(r"\bt\d+\.pawchive\.pw\b", attempt_url, re.IGNORECASE):
                        # Pawchive temporary oversized download URLs are signed (?e=...&s=...) and expire over time.
                        # Re-resolve via cached post API to get a fresh signed URL if available.
                        last_error_status = resp.status_code
                        if resp.status_code == 404:
                            saw_404 = True
                        else:
                            saw_403 = True
                            saw_expired_pawchive_temp = True
                        pawchive_404_urls.add(attempt_url)
                        fresh_url = self._refresh_pawchive_temp_url(task, expired_url=attempt_url)
                        if fresh_url and fresh_url != attempt_url:
                            logger.info(f"✨ Refreshed expired temporary download URL for {task.filename}", category="downloader")
                            task.url = fresh_url
                            attempt_url = fresh_url
                            retry_headers = self._build_request_headers(task, fresh_url, range_headers)
                            retry_host = extract_url_host(fresh_url)
                            resp.close()
                            try:
                                if "pawchive.pw" in retry_host and getattr(self, "pawchive_governor", None) is not None:
                                    self.pawchive_governor.record_request_sent(retry_host)
                                retry_resp = session.get(fresh_url, stream=True, timeout=stream_timeout, headers=retry_headers)
                                if retry_resp.status_code in (200, 206, 416):
                                    resp = retry_resp
                                    req_headers = retry_headers
                                    if "pawchive" in fresh_url.lower():
                                        self._on_pawchive_request_succeeded(retry_host)
                                    break
                                else:
                                    retry_resp.close()
                            except Exception:
                                pass
                        if resp and resp.status_code not in (200, 206, 416):
                            resp.close()
                            resp = None
                            continue
                    elif resp.status_code == 404:
                        saw_404 = True
                        last_error_status = 404
                        if _PAWCHIVE_DIRECT_NODE_404_RE.search(u_low):
                            # Direct storage shard (n1-n4) / thumbnail CDN (img) 404 is authoritative;
                            # never re-hit the exact same dead shard URL twice, while still allowing
                            # redirect routers (file.pawchive.pw) or preview fallbacks to run.
                            pawchive_404_urls.add(attempt_url)
                        has_more_in_pass = url_idx < (len(urls_to_try) - 1)
                        has_later_unseen = any(
                            u not in pawchive_404_urls
                            for later_list in pass_lists[pass_idx + 1:]
                            for u in later_list
                        )
                        if has_more_in_pass:
                            logger.debug(f"  ↪ Mirror 404 on {attempt_url} — trying next mirror...", category="file")
                            resp.close()
                            resp = None
                            continue
                        elif has_later_unseen:
                            logger.debug(f"  ↪ Mirror 404 on {attempt_url} (pass {pass_idx + 1}/{len(pass_lists)}) — will try fallback/next pass...", category="file")
                            resp.close()
                            resp = None
                            continue
                        else:
                            # Definitive 404 (Pawchive storage/CDN 404s are authoritative and not re-requested twice)
                            task.http_status = 404
                            if "pawchive" in u_low:
                                msg = (
                                    "Not available on Pawchive (HTTP 404) — this file isn't physically hosted "
                                    "on Pawchive's servers (the post may not have been imported yet, or the file was removed)"
                                )
                            else:
                                msg = "404 Not Found — file does not exist on server"
                            logger.warning(f"  ✖ {task.filename}: {msg}", category="file", details=self._task_context(task))
                            resp.close()
                            resp = None
                            return None, mode, existing_size, req_headers, (False, msg)
                    elif resp.status_code == 403:
                        saw_403 = True
                        last_error_status = 403
                        # If we sent a Range header, the CDN might be rejecting range requests with 403.
                        # Retry from byte 0 without Range and without cookies.
                        if "Range" in req_headers:
                            no_range_headers = {k: v for k, v in req_headers.items() if k.lower() != "range"}
                            try:
                                fresh_resp = session.get(attempt_url, stream=True, timeout=stream_timeout, headers=no_range_headers)
                                if fresh_resp.status_code in (200, 206):
                                    resp.close()
                                    resp = fresh_resp
                                    task.url = attempt_url
                                    mode = "wb"
                                    existing_size = 0
                                    break
                                else:
                                    fresh_resp.close()
                            except Exception:
                                pass

                        # Try without cookie and with full headers (identifiable UA for Pawchive, browser headers for others)
                        try:
                            if "pawchive" in attempt_url.lower():
                                clean_headers = {
                                    "User-Agent": _pawchive_user_agent(),
                                    "Referer": "https://pawchive.pw/",
                                    "Accept": "*/*",
                                    "X-Contact": "https://github.com/whyamihere773/Pawchive-Downloader",
                                }
                            else:
                                clean_headers = {
                                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
                                    "Sec-Fetch-Dest": "document",
                                    "Sec-Fetch-Mode": "navigate",
                                    "Sec-Fetch-Site": "none",
                                    "Sec-Fetch-User": "?1",
                                    "Upgrade-Insecure-Requests": "1",
                                }
                            clean_sess = self._new_cookieless_session()
                            try:
                                clean_resp = clean_sess.get(attempt_url, stream=True, timeout=stream_timeout, headers=clean_headers)
                                if clean_resp.status_code in (200, 206):
                                    resp.close()
                                    resp = clean_resp
                                    task.url = attempt_url
                                    mode = "wb"
                                    existing_size = 0
                                    break
                                elif clean_resp.status_code == 403 and len(urls_to_try) == 1:
                                    # Single-mirror CDN transient burst 403 — progressive pause-aware retry
                                    clean_resp.close()
                                    early_403_abort = None
                                    for delay in (1.5, 3.0):
                                        early_403_abort = self._sleep_interruptible(task, delay)
                                        if early_403_abort is not None:
                                            break
                                        retry_resp = clean_sess.get(attempt_url, stream=True, timeout=stream_timeout, headers=clean_headers)
                                        if retry_resp.status_code in (200, 206):
                                            resp.close()
                                            resp = retry_resp
                                            task.url = attempt_url
                                            mode = "wb"
                                            existing_size = 0
                                            break
                                        else:
                                            retry_resp.close()
                                    if early_403_abort is not None:
                                        if resp:
                                            resp.close()
                                            resp = None
                                        return None, mode, existing_size, req_headers, early_403_abort
                                else:
                                    clean_resp.close()
                            finally:
                                if resp is None or resp.status_code not in (200, 206):
                                    clean_sess.close()
                            if resp and resp.status_code in (200, 206):
                                break
                        except Exception:
                            pass

                        # Still 403 — rotate to next mirror or pass
                        logger.debug(f"  ↪ Mirror 403 on {attempt_url} — trying next mirror...", category="file")
                        if resp:
                            resp.close()
                            resp = None
                        continue
                    elif resp.status_code == 429:
                        saw_429 = True
                        last_error_status = 429
                        task.http_status = 429
                        raw_ra = resp.headers.get("Retry-After")
                        default_ra = 10.0 if "pawchive" in u_low else 15.0
                        delay, last_retry_after = _parse_retry_after_seconds(raw_ra, default_s=default_ra)
                        logger.warning(
                            f"  ⚠ {task.filename}: HTTP 429 Too Many Requests on {attempt_url} (Retry-After: {last_retry_after}s)",
                            category="file"
                        )
                        resp.close()
                        resp = None
                        # Immediately step down Adaptive Threading & engage per-host escalating cooldown even on
                        # pass 0 so sibling workers never slam the rate-limited host.
                        is_locked_now = bool(getattr(self.current_options or options, "threads_locked", False))
                        paw_host = attempt_host if "pawchive" in u_low else ""
                        self._trigger_rate_limit_backoff(threads_locked=is_locked_now, retry_after=delay, host=paw_host)
                        host_cd_until = self.get_host_cooldown_until(paw_host)
                        with self._pawchive_pace_lock:
                            next_allowed = max(host_cd_until, time.time() + delay)
                            if paw_host:
                                self._host_next_req_time[paw_host] = max(self._host_next_req_time.get(paw_host, 0.0), next_allowed)
                            self._pawchive_next_req_time = max(self._pawchive_next_req_time, next_allowed)
                        if pass_idx == 0 and ("pawchive" in u_low or len(urls_to_try) == 1):
                            # Only ONE worker per host cooldown window runs the Pass-1 verification probe,
                            # waiting the full active host cooldown (pausing cleanly if user clicks Pause).
                            if not self._claim_429_probe_slot(paw_host):
                                return None, mode, existing_size, req_headers, (False, f"429_RATE_LIMIT (Retry-After: {last_retry_after}s)")
                            probe_wait = max(delay, self.get_host_cooldown_until(paw_host) - time.time())
                            early_pause = self._sleep_interruptible(task, probe_wait)
                            if early_pause is not None:
                                return None, mode, existing_size, req_headers, early_pause
                            break
                        if "pawchive" in u_low or len(urls_to_try) == 1:
                            # Persistent 429 after full cooldown probe: escalate cooldown and return to queue.
                            return None, mode, existing_size, req_headers, (False, f"429_RATE_LIMIT (Retry-After: {last_retry_after}s)")
                        continue
                    else:
                        last_error_status = int(resp.status_code or 0)
                        resp.close()
                        resp = None
                except Exception as ex:
                    if resp:
                        try:
                            resp.close()
                        except Exception:
                            pass
                        resp = None
                    logger.debug(f"  ↪ Mirror connect error on {attempt_url}: {ex}", category="file")
                    continue

            if resp and resp.status_code in (200, 206, 416):
                break

        if resp is None:
            if saw_429:
                task.http_status = 429
                return None, mode, existing_size, req_headers, (False, f"429_RATE_LIMIT (Retry-After: {last_retry_after or '15'}s)")
            if saw_403 and not saw_404:
                task.http_status = 403
                if saw_expired_pawchive_temp:
                    msg = (
                        "Temporary Pawchive download link expired (HTTP 403) — "
                        "the temporary file is no longer hosted on Pawchive's temp storage"
                    )
                    logger.warning(f"  ✖ {task.filename}: {msg}", category="file", details=self._task_context(task))
                else:
                    msg = "403 Forbidden — content locked (membership tier access required)"
                    logger.error(f"  ✖ {task.filename}: {msg}", category="file", details=self._task_context(task))
                return None, mode, existing_size, req_headers, (False, msg)
            if saw_404:
                task.http_status = 404
                if is_pawchive_task or "pawchive" in (task.url or "").lower():
                    msg = (
                        "Not available on Pawchive (HTTP 404) — this file isn't physically hosted "
                        "on Pawchive's servers (the post may not have been imported yet, or the file was removed)"
                    )
                else:
                    msg = "404 Not Found — file does not exist on any server mirror"
                logger.warning(f"  ✖ {task.filename}: {msg}", category="file", details=self._task_context(task))
                return None, mode, existing_size, req_headers, (False, msg)
            if last_error_status:
                task.http_status = last_error_status
                msg = f"HTTP {last_error_status}"
                logger.warning(f"  ✖ {task.filename}: {msg}", category="file", details=self._task_context(task))
                return None, mode, existing_size, req_headers, (False, msg)
            return None, mode, existing_size, req_headers, (False, "Failed to connect to any file server")

        return resp, mode, existing_size, req_headers, None
