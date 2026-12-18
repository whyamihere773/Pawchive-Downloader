"""Shared HTTP for cloud hosts: sessions and one resumable, verified file download.

`stream_to_file` is what every provider uses to save a file:
* `.part` file + Range resume (416 / ignored Range handled), size check, MD5/SHA-1/SHA-256 check
  (an interrupted file is re-hashed before resuming),
* a web page where a file was expected (quota page, sign-in page, virus-scan warning…) goes to the
  provider's `classify_html` hook, which turns it into the right error,
* 429/503 → the host's pacer backs off for everyone (Retry-After honoured), 5xx/timeouts → bounded
  retries, CloudQuotaExceeded / permanent errors stop at once,
* bandwidth limit, pause/resume, instant cancel (responses registered in `_active_cloud_resps`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from threading import Event
from typing import Any, Callable, Dict, Optional, Union
from urllib.parse import unquote

import requests

from core.bandwidth_limiter import bandwidth_limiter
from core.logger import logger
from services.cloud_providers.base import _active_cloud_lock, _active_cloud_resps
from services.cloud_providers.common.errors import (
    AUTH_REQUIRED,
    FORBIDDEN,
    NOT_FOUND,
    CloudError,
    CloudQuotaExceeded,
    CloudRateLimited,
)
from services.cloud_providers.common.pacing import HostPacer, parse_retry_after

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/134.0.0.0 Safari/537.36")
CHUNK = 256 * 1024

ProgressFn = Callable[[int, int], None]
DestFn = Callable[[requests.Response], str]


def get_proxy_url() -> str:
    """The proxy set in Settings → Network (same one the downloader uses), or ''."""
    try:
        from core.path_utils import get_config_dir
        cfg = os.path.join(get_config_dir(), "settings.json")
        if os.path.isfile(cfg):
            with open(cfg, "r", encoding="utf-8") as fh:
                return str((json.load(fh) or {}).get("proxy_url") or "").strip()
    except Exception:
        pass
    return ""


def new_session(headers: Optional[Dict[str, str]] = None, proxy_url: Optional[str] = None,
                pool: int = 16) -> requests.Session:
    sess = requests.Session()
    sess.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
    })
    if headers:
        sess.headers.update(headers)
    adapter = requests.adapters.HTTPAdapter(pool_connections=pool, pool_maxsize=pool)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    proxy = get_proxy_url() if proxy_url is None else proxy_url
    if proxy:
        sess.proxies = {"http": proxy, "https": proxy}
    return sess


def filename_from_disposition(value: Optional[str]) -> str:
    """The file name in a Content-Disposition header (RFC 5987 `filename*` preferred), or ''."""
    v = str(value or "")
    m = re.search(r"filename\*\s*=\s*([^']*)'[^']*'([^;]+)", v, re.I)
    if m:
        enc = (m.group(1) or "utf-8").strip() or "utf-8"
        try:
            return unquote(m.group(2).strip().strip('"'), encoding=enc, errors="replace")
        except LookupError:
            return unquote(m.group(2).strip().strip('"'))
    m = re.search(r'filename\s*=\s*"((?:[^"\\]|\\.)*)"', v, re.I) or re.search(r"filename\s*=\s*([^;]+)", v, re.I)
    if m:
        raw = m.group(1).strip().replace('\\"', '"')
        try:                                      # servers often send UTF-8 bytes as Latin-1
            return raw.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return raw
    return ""


def _wait(seconds: float, cancel_event: Optional[Event]) -> bool:
    end = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < end:
        if cancel_event is not None and cancel_event.is_set():
            return False
        time.sleep(min(0.2, max(0.0, end - time.monotonic())))
    return True


def _new_hash(alg: str):
    return hashlib.new(alg) if alg else None


def _hash_file(path: str, h) -> None:
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)


class _Retry(Exception):
    def __init__(self, message: str, wait_s: float = 3.0):
        super().__init__(message)
        self.wait_s = wait_s


def _default_status_error(code: int, label: str) -> Optional[CloudError]:
    if code in (404, 410):
        return CloudError(f"{label} says the file doesn't exist any more (HTTP {code})", kind=NOT_FOUND, http_status=code)
    if code == 401:
        return CloudError(f"{label} wants a signed-in account for this file (HTTP 401)", kind=AUTH_REQUIRED, http_status=code)
    if code == 403:
        return CloudError(f"{label} refused the file (HTTP 403)", kind=FORBIDDEN, http_status=code)
    return None


def stream_to_file(
    session: requests.Session,
    url: str,
    dest: Union[str, DestFn],
    *,
    label: str = "Cloud",
    size: int = 0,
    hash_alg: str = "",
    hash_value: str = "",
    headers: Optional[Dict[str, str]] = None,
    pacer: Optional[HostPacer] = None,
    classify: Optional[Callable[[requests.Response], None]] = None,
    classify_html: Optional[Callable[[str, requests.Response], None]] = None,
    cancel_event: Optional[Event] = None,
    pause_event: Optional[Event] = None,
    on_progress: Optional[ProgressFn] = None,
    on_dest: Optional[Callable[[str], None]] = None,
    max_attempts: int = 5,
    mtime: Optional[float] = None,
    timeout: Any = (20, 120),
) -> str:
    """Download `url` into `dest` (a path, or a function choosing the path from the first response,
    e.g. from Content-Disposition, returning '' when that file is already complete on disk).
    Returns 'done', 'present' or 'cancelled'; raises CloudError on failure.
    """
    want_hash = (hash_value or "").strip().lower()
    alg = hash_alg if want_hash else ""
    path = dest if isinstance(dest, str) else ""
    last_err = "download failed"
    attempt = 0
    rate_limited = 0
    while attempt < max_attempts:
        attempt += 1
        part = path + ".part" if path else ""
        have = os.path.getsize(part) if part and os.path.exists(part) else 0
        if size and have > size:
            os.remove(part)
            have = 0
        req_headers = dict(headers or {})
        if have:
            req_headers["Range"] = f"bytes={have}-"
        if pacer is not None and not pacer.wait(0.0, cancel_event):
            return "cancelled"
        try:
            with session.get(url, stream=True, timeout=timeout, headers=req_headers, allow_redirects=True) as r:
                with _active_cloud_lock:
                    _active_cloud_resps.add(r)
                try:
                    code = r.status_code
                    if classify is not None:
                        classify(r)                            # first: a "429" may really be a quota page
                    if code in (429, 503):
                        raise CloudRateLimited(f"{label} is busy (HTTP {code})",
                                               parse_retry_after(r.headers.get("Retry-After")), code)
                    if code == 416:
                        if size and have == size:
                            os.replace(part, path)
                            _finish(path, mtime, size, on_progress)
                            return "done"
                        if part and os.path.exists(part):
                            os.remove(part)
                        raise _Retry("the partial file didn't match — starting it over", 1.0)
                    if code >= 500:
                        raise _Retry(f"{label} server error (HTTP {code})", 5.0 * attempt)
                    err = _default_status_error(code, label)
                    if err is not None:
                        raise err
                    r.raise_for_status()

                    if not path:
                        path = dest(r)                         # type: ignore[operator]
                        if not path:
                            return "present"                   # the chooser saw the file is already there
                        part = path + ".part"
                        if on_dest:
                            on_dest(path)
                        if os.path.exists(part):
                            os.remove(part)                    # resume needs the name before asking
                        have = 0
                    ctype = (r.headers.get("Content-Type") or "").lower()
                    if "text/html" in ctype and not path.lower().endswith((".htm", ".html")):
                        text = r.raw.read(65536, decode_content=True).decode("utf-8", "replace")
                        if classify_html is not None:
                            classify_html(text, r)             # raises the right error
                        raise _Retry(f"{label} answered with a web page instead of the file", 10.0 * attempt)

                    resume = code == 206 and have > 0
                    if have and not resume and os.path.exists(part):
                        os.remove(part)                        # the server ignored Range: start over
                    h = _new_hash(alg)
                    if resume and h is not None:
                        _hash_file(part, h)
                    done = have if resume else 0
                    clen = int(r.headers.get("Content-Length") or 0)
                    total = size or (done + clen)
                    last_t = 0.0
                    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
                    with open(part, "ab" if resume else "wb") as fh:
                        for chunk in r.iter_content(chunk_size=CHUNK):
                            if cancel_event is not None and cancel_event.is_set():
                                return "cancelled"
                            while pause_event is not None and pause_event.is_set():
                                if cancel_event is not None and cancel_event.is_set():
                                    return "cancelled"
                                time.sleep(0.3)
                            if not chunk:
                                continue
                            if not bandwidth_limiter.wait_for(len(chunk), cancel_event, pause_event):
                                return "cancelled"
                            fh.write(chunk)
                            if h is not None:
                                h.update(chunk)
                            done += len(chunk)
                            now = time.monotonic()
                            if on_progress and now - last_t >= 0.5:
                                last_t = now
                                on_progress(done, total)
                    expected = size or ((have if resume else 0) + clen if clen else 0)
                    if expected and done != expected:
                        raise _Retry(f"connection ended early ({done} of {expected} bytes)", 2.0)
                    if h is not None and h.hexdigest() != want_hash:
                        os.remove(part)
                        raise _Retry("checksum mismatch — downloading it again", 1.0)
                finally:
                    with _active_cloud_lock:
                        _active_cloud_resps.discard(r)
            os.replace(part, path)
            _finish(path, mtime, size, on_progress)
            if pacer is not None:
                pacer.ok()
            return "done"
        except CloudRateLimited as e:
            rate_limited += 1
            if rate_limited > 6:
                raise
            attempt -= 1                                       # waiting isn't the file's fault
            delay = pacer.penalize(e.retry_after_s) if pacer is not None else (e.retry_after_s or 10.0 * rate_limited)
            last_err = str(e)
            if pacer is None and not _wait(min(delay, 600.0), cancel_event):
                return "cancelled"
        except (CloudQuotaExceeded, CloudError):
            raise
        except _Retry as e:
            last_err = str(e)
            logger.debug(f"[{label}] {e} (attempt {attempt}/{max_attempts})", category="cloud")
            if attempt < max_attempts and not _wait(min(e.wait_s, 60.0), cancel_event):
                return "cancelled"
        except requests.RequestException as e:
            if cancel_event is not None and cancel_event.is_set():
                return "cancelled"
            last_err = f"connection problem ({type(e).__name__})"
            logger.debug(f"[{label}] {last_err} (attempt {attempt}/{max_attempts})", category="cloud")
            if attempt < max_attempts and not _wait(3.0 * attempt, cancel_event):
                return "cancelled"
    raise CloudError(last_err)


def _finish(path: str, mtime: Optional[float], size: int, on_progress: Optional[ProgressFn]) -> None:
    if mtime:
        try:
            os.utime(path, (mtime, mtime))
        except OSError:
            pass
    if on_progress:
        n = size or os.path.getsize(path)
        on_progress(n, n)
