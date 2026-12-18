"""Pixeldrain API client (https://pixeldrain.com/api — documented, JSON).

Links: /u/{id} (file), /l/{id} (list), /d/{bucket}/{path} (shared filesystem folder or file),
and their /api/... forms. Signed in = API key (HTTP Basic, empty user name).

Free downloads are limited per IP (daily transfer and download counts, simultaneous connections),
and popular files can be "hotlink protected" (a captcha on the site). The app never solves
captchas: those limits become CloudQuotaExceeded (the link waits and resumes) or a clear error.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from threading import Event
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

import requests

from core.logger import logger
from services.cloud_providers.common.errors import (
    AUTH_REQUIRED,
    CANCELLED,
    FORBIDDEN,
    NOT_FOUND,
    TRANSIENT,
    CloudError,
    CloudQuotaExceeded,
    CloudRateLimited,
)
from services.cloud_providers.common.http import new_session
from services.cloud_providers.common.pacing import pacer_for, parse_retry_after

SITE = "https://pixeldrain.com"
API = SITE + "/api"
PROVIDER = "pixeldrain"
LABEL = "Pixeldrain"
pacer = pacer_for(LABEL, min_interval=0.35)

_HOST_RE = re.compile(r"(?:^|[/.@])pixeldrain\.(?:com|net)(?:[/:?#]|$)", re.I)
_PATTERNS = (
    ("list", re.compile(r"pixeldrain\.(?:com|net)/(?:api/)?l(?:ist)?/([A-Za-z0-9_-]+)", re.I)),
    ("fs", re.compile(r"pixeldrain\.(?:com|net)/(?:d|api/filesystem)/([A-Za-z0-9_-]+(?:/[^?#\s]*)?)", re.I)),
    ("file", re.compile(r"pixeldrain\.(?:com|net)/(?:u|api/file)/([A-Za-z0-9_-]+)", re.I)),
)

FREE_WORKERS = 2          # free accounts get "max_concurrent_downloads" errors beyond a couple of streams
PREMIUM_WORKERS = 6
_LIMIT_RECHECK_S = 3600   # free limits are a rolling window: look again hourly (one tiny request)


def is_pixeldrain_url(url: str) -> bool:
    return bool(_HOST_RE.search(url or ""))


def parse_pixeldrain_url(url: str) -> Tuple[str, str]:
    """(kind, id) — kind 'file' / 'list' / 'fs' ('fs' id = bucket + path) — or ('', '')."""
    for kind, pat in _PATTERNS:
        m = pat.search(url or "")
        if m:
            ident = m.group(1).rstrip("/")
            if kind == "fs":
                ident = "/".join(p for p in ident.split("/") if p)
            return kind, ident
    return "", ""


def file_download_url(file_id: str) -> str:
    return f"{API}/file/{quote(file_id)}?download"


def fs_download_url(bucket_path: str) -> str:
    return f"{API}/filesystem/{quote(bucket_path, safe='/')}?attach"


def error_for(value: str, http_status: int, message: str = "", subject: str = "") -> CloudError:
    """Pixeldrain's machine-readable error code → the app's error vocabulary."""
    v = (value or "").strip()
    msg = message or v or f"HTTP {http_status}"
    if v in ("not_found", "path_not_found"):
        return CloudError("Pixeldrain says this file or folder doesn't exist (deleted or expired).", kind=NOT_FOUND,
                          http_status=http_status)
    if v in ("authentication_failed",):
        return CloudError("Pixeldrain rejected the saved API key (revoked or expired) — update it in Settings → Accounts.",
                          kind=AUTH_REQUIRED, http_status=http_status)
    if v in ("authentication_required",):
        return CloudError("Pixeldrain needs a signed-in account for this.", kind=AUTH_REQUIRED, http_status=http_status)
    if v in ("ip_rate_limit_reached",):
        return CloudRateLimited("Pixeldrain is rate-limiting this connection", None, http_status or 429)
    if v in ("max_concurrent_downloads",):
        return CloudRateLimited("Pixeldrain allows only a few downloads at once for free users", 20.0, http_status or 403)
    if v in ("transfer_limit_exceeded", "download_limit_exceeded"):
        what = "daily transfer limit" if v == "transfer_limit_exceeded" else "daily download limit"
        return CloudQuotaExceeded.after(PROVIDER, "ip", _LIMIT_RECHECK_S,
                                        f"Pixeldrain's free {what} is used up", http_status)
    if v == "ip_download_limited_captcha_required":
        return CloudQuotaExceeded.after(PROVIDER, "ip", _LIMIT_RECHECK_S,
                                        "Pixeldrain's free download limit for this connection is reached (24 h window)",
                                        http_status)
    if v == "server_overload_captcha_required":
        return CloudQuotaExceeded.after(PROVIDER, "ip", 1800,
                                        "Pixeldrain's servers are overloaded and pausing free downloads", http_status)
    if v == "file_rate_limited_captcha_required":
        return CloudQuotaExceeded.after(PROVIDER, f"file:{subject}" if subject else "ip", 12 * 3600,
                                        "Pixeldrain's hotlink protection is on for this file (free downloads need the "
                                        "captcha on its page, or a Premium API key)", http_status)
    if v == "hotlink_detected":
        return CloudError("Pixeldrain only allows this download with a Premium account (hotlink protection) — add a "
                          "Premium API key in Settings → Accounts, or open the link in a browser.",
                          kind=FORBIDDEN, http_status=http_status)
    if v == "virus_detected_captcha_required":
        return CloudError("Pixeldrain flagged this file as malware; it can only be fetched from its page in a browser.",
                          kind=FORBIDDEN, http_status=http_status)
    if v == "unavailable_for_legal_reasons" or http_status == 451:
        return CloudError("Pixeldrain removed this file after a takedown report.", kind=FORBIDDEN, http_status=http_status)
    if v in ("permission_denied", "forbidden"):
        return CloudError("This Pixeldrain folder isn't shared for reading.", kind=FORBIDDEN, http_status=http_status)
    if v in ("ip_banned", "account_banned"):
        return CloudError(f"Pixeldrain: {msg}", kind=FORBIDDEN, http_status=http_status)
    if http_status in (429,):
        return CloudRateLimited(f"Pixeldrain: {msg}", None, http_status)
    return CloudError(f"Pixeldrain: {msg}", kind=TRANSIENT, http_status=http_status)


def error_from_response(r: requests.Response, subject: str = "") -> CloudError:
    try:
        body = r.json()
    except ValueError:
        body = {}
    if isinstance(body, dict) and body.get("value"):
        err = error_for(str(body.get("value")), r.status_code, str(body.get("message") or ""), subject)
    else:
        err = error_for("", r.status_code, f"HTTP {r.status_code}", subject)
    if isinstance(err, CloudRateLimited) and err.retry_after_s is None:
        err.retry_after_s = parse_retry_after(r.headers.get("Retry-After"))
    return err


@dataclass
class PixeldrainAccount:
    api_key: str = ""
    username: str = ""
    plan: str = ""             # subscription name ("Free", "Pro", "Prepaid"…)
    plan_type: str = ""        # subscription type
    is_premium: bool = False

    @property
    def signed_in(self) -> bool:
        return bool(self.api_key)


def account_from_vault() -> PixeldrainAccount:
    try:
        from core.auth_manager import auth_manager
        key = str(auth_manager.get_credential(PROVIDER, "token") or "").strip()
        if not key:
            return PixeldrainAccount()
        tier = str(auth_manager.get_credential(PROVIDER, "tier") or "")
        return PixeldrainAccount(api_key=key, username=str(auth_manager.get_credential(PROVIDER, "username") or ""),
                                 plan=str(auth_manager.get_credential(PROVIDER, "account_type") or ""),
                                 plan_type=tier, is_premium=tier not in ("", "free"))
    except Exception as e:
        logger.debug(f"[Pixeldrain] couldn't read the saved account: {e}", category="cloud")
        return PixeldrainAccount()


class PixeldrainClient:
    def __init__(self, account: Optional[PixeldrainAccount] = None, session: Optional[requests.Session] = None):
        self.account = account or PixeldrainAccount()
        self.session = session or new_session({"Referer": SITE + "/", "Origin": SITE})
        if self.account.api_key:
            self.session.auth = ("", self.account.api_key)

    def get_json(self, path: str, *, params: Optional[Dict[str, Any]] = None, subject: str = "",
                 cancel_event: Optional[Event] = None, attempts: int = 4) -> Dict[str, Any]:
        url = path if path.startswith("http") else API + path
        last: Optional[CloudError] = None
        for attempt in range(1, attempts + 1):
            if not pacer.wait(cancel_event=cancel_event):
                raise CloudError("cancelled", kind=CANCELLED)
            try:
                r = self.session.get(url, params=params, timeout=(15, 45))
            except requests.RequestException as e:
                last = CloudError(f"Pixeldrain couldn't be reached ({type(e).__name__})")
                time.sleep(min(2.0 * attempt, 8.0))
                continue
            logger.debug(f"[Pixeldrain] GET {path} -> {r.status_code}", category="cloud")
            if r.status_code < 400:
                pacer.ok()
                try:
                    data = r.json()
                except ValueError:
                    raise CloudError("Pixeldrain sent an unreadable answer")
                return data if isinstance(data, dict) else {"value": data}
            err = error_from_response(r, subject)
            if isinstance(err, CloudRateLimited):
                pacer.penalize(err.retry_after_s)
                last = err
                continue
            if err.kind == TRANSIENT and r.status_code >= 500 and attempt < attempts:
                last = err
                time.sleep(min(3.0 * attempt, 10.0))
                continue
            raise err
        raise last or CloudError("Pixeldrain didn't answer")

    # ── endpoints ──────────────────────────────────────────────────────────
    def file_info(self, file_id: str, **kw) -> Dict[str, Any]:
        return self.get_json(f"/file/{quote(file_id)}/info", subject=file_id, **kw)

    def list_info(self, list_id: str, **kw) -> Dict[str, Any]:
        return self.get_json(f"/list/{quote(list_id)}", **kw)

    def fs_stat(self, bucket_path: str, **kw) -> Dict[str, Any]:
        return self.get_json(f"/filesystem/{quote(bucket_path, safe='/')}", params={"stat": ""}, **kw)

    def rate_limits(self, **kw) -> Dict[str, Any]:
        return self.get_json("/misc/rate_limits", **kw)

    def user(self, **kw) -> Dict[str, Any]:
        return self.get_json("/user", **kw)


def free_limits_left(limits: Dict[str, Any]) -> Tuple[int, int]:
    """(bytes, downloads) still allowed today for free downloads from this IP (huge when unlimited)."""
    big = 1 << 62
    t_lim = int(limits.get("transfer_limit") or 0)
    d_lim = int(limits.get("download_limit") or 0)
    t_left = t_lim - int(limits.get("transfer_limit_used") or 0) if t_lim > 0 else big
    d_left = d_lim - int(limits.get("download_limit_used") or 0) if d_lim > 0 else big
    return t_left, d_left


def account_from_key(api_key: str) -> PixeldrainAccount:
    """Validate an API key live and read the plan."""
    acc = PixeldrainAccount(api_key=api_key.strip())
    data = PixeldrainClient(acc).user()
    sub = data.get("subscription") or {}
    acc.username = str(data.get("username") or "")
    acc.plan = str(sub.get("name") or "Free")
    acc.plan_type = str(sub.get("type") or sub.get("id") or "free").lower()
    acc.is_premium = acc.plan_type not in ("", "free")
    return acc
