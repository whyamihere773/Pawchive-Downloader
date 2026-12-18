"""Google Drive account hooks for AuthManager (see `auth_hooks` in core/auth_direct_providers.py).

Public Drive links need no account. A signed-in Google account (browser cookies, imported with
1-Click Import or pasted) is only used for files and folders shared with that account. Only the
cookie string is stored, inside the encrypted vault.
"""

from __future__ import annotations

import time
from typing import Any, Dict, Tuple

import requests

from core.logger import logger
from services.cloud_providers.gdrive_api import PROVIDER, new_drive_session

_CHECK_URL = "https://drive.google.com/drive/my-drive"


def normalize_credentials(creds: Dict[str, Any]) -> Dict[str, Any]:
    cookie = str(creds.get("cookie") or creds.get("token") or "").strip()
    if cookie.lower().startswith("cookie:"):
        cookie = cookie[7:].strip()
    if cookie:
        out = dict(creds)
        out["cookie"] = cookie
        out.pop("token", None)
        return out
    return creds


def login(manager, username: str, password: str, mfa_code: str = "") -> Tuple[bool, str, Dict[str, Any]]:
    return False, ("Google accounts can't be signed into with a password here. Sign in to Google in your browser, "
                   "then use 1-Click Import (or paste the cookies)."), {}


def validate(manager) -> Tuple[bool, str, Dict[str, Any]]:
    cookie = str(manager.get_credential(PROVIDER, "cookie") or "").strip()
    if not cookie:
        return False, "No Google cookies saved. Use 1-Click Import while signed in to Google in your browser.", {}
    try:
        r = new_drive_session(cookie).get(_CHECK_URL, timeout=(15, 30), allow_redirects=True)
    except requests.RequestException as e:
        return False, f"Google Drive couldn't be reached ({type(e).__name__}). Check your connection or proxy.", {}
    if "accounts.google.com" in r.url or r.status_code in (401, 403):
        return False, "Google didn't accept these cookies (signed out or expired). Import them again.", {}
    manager.set_credential(PROVIDER, {"last_verified": int(time.time()), "account_type": "Google account"})
    logger.info("[Google Drive] Signed-in cookies verified.", category="auth")
    return True, "Google Drive active — files shared with your Google account can be downloaded too.", \
        {"account_type": "Google account"}
