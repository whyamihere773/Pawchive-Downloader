"""Pixeldrain account sign-in hooks for AuthManager (see `auth_hooks` in core/auth_direct_providers.py).

Ways in (only the API key, plan and user name are kept, inside the encrypted vault):
1. User name / e-mail + password (+ 2FA code) → POST /user/login returns an API key for this app.
2. User name / e-mail only → Pixeldrain e-mails a login link; paste that link as the password.
3. Paste an API key from pixeldrain.com/user/api_keys (or import the pd_auth_key browser cookie).
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Tuple
from urllib.parse import parse_qs, urlparse

import requests

from core.logger import logger
from services.cloud_providers.common.errors import AUTH_REQUIRED, CloudError
from services.cloud_providers.common.http import new_session
from services.cloud_providers.pixeldrain_api import API, PROVIDER, account_from_key

_KEY_RE = re.compile(r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b", re.I)
_APP_NAME = "Pawchive Downloader"


def extract_key(raw: Any) -> str:
    m = _KEY_RE.search(str(raw or ""))
    return m.group(1).lower() if m else ""


def mask_key(key: str) -> str:
    return f"{key[:4]}…{key[-4:]}" if len(key) > 10 else "…"


def normalize_credentials(creds: Dict[str, Any]) -> Dict[str, Any]:
    """A pasted API key or a pd_auth_key cookie → {'token': key}."""
    for field in ("token", "api_key", "cookie"):
        key = extract_key(creds.get(field))
        if key:
            out = dict(creds)
            out["token"] = key
            out["cookie"] = ""
            out.pop("api_key", None)
            return out
    return creds


def _store(manager, acc, how: str) -> None:
    manager.set_credential(PROVIDER, {
        "token": acc.api_key,
        "username": acc.username or "Pixeldrain user",
        "tier": acc.plan_type or "free",
        "account_type": acc.plan or "Free",
        "domain": "pixeldrain.com",
        "last_login": int(time.time()),
        "last_verified": int(time.time()),
    })
    logger.success(f"[Pixeldrain] Signed in ({how}) as {acc.username or 'user'} · {acc.plan or 'Free'} "
                   f"(key {mask_key(acc.api_key)}, DPAPI secured).", category="auth")


def _plan_note(acc) -> str:
    if acc.is_premium:
        return " Premium: no free daily limits, faster parallel downloads."
    return " Free plan: the free daily limits still apply."


def _error_text(e: CloudError) -> str:
    if e.kind == AUTH_REQUIRED:
        return "Pixeldrain rejected that API key (revoked or expired). Create a new one at pixeldrain.com/user/api_keys."
    return f"Pixeldrain couldn't be reached or refused the request: {e}"


_LOGIN_ERRORS = {
    "user_not_found": "No Pixeldrain account has that user name or e-mail address.",
    "password_incorrect": "That password isn't right for this Pixeldrain account.",
    "otp_required": "This account uses two-factor authentication: enter the 6-digit code too.",
    "otp_incorrect": "That two-factor code isn't right (or has expired).",
    "email_address_not_verified": "Verify your e-mail address with Pixeldrain first (enter the password to get a new link).",
    "login_link_already_sent": "A login link was already sent — check your e-mail, or wait for it to expire.",
    "invalid_login_link": "That login link isn't valid any more. Request a new one.",
    "ip_rate_limit_reached": "Too many sign-in attempts from this connection — wait a few minutes.",
    "no_login_method_available": "This account has no e-mail address for a login link: enter the password.",
}


def login(manager, username: str, password: str, mfa_code: str = "") -> Tuple[bool, str, Dict[str, Any]]:
    user = (username or "").strip()
    secret = (password or "").strip()
    key = extract_key(secret) if "link_login" not in secret else ""
    if key:
        return _login_with_key(manager, key, "API key")
    if not user:
        return False, "Enter your Pixeldrain user name or e-mail address (or paste an API key).", {}
    form: Dict[str, str] = {"username": user, "app_name": _APP_NAME}
    if "link_login" in secret:
        q = parse_qs(urlparse(secret).query)
        form["link_login_user_id"] = (q.get("link_login_user_id") or [""])[0]
        form["link_login_id"] = (q.get("link_login_id") or [""])[0]
    elif secret:
        form["password"] = secret
    if (mfa_code or "").strip():
        form["totp"] = mfa_code.strip()
    try:
        r = new_session().post(API + "/user/login", data=form, timeout=(15, 30))
    except requests.RequestException as e:
        return False, f"Pixeldrain couldn't be reached ({type(e).__name__}). Check your connection or proxy.", {}
    try:
        body = r.json()
    except ValueError:
        body = {}
    value = str(body.get("value") or "")
    if r.status_code == 202 or value == "login_link_sent":
        manager.set_credential(PROVIDER, {"username": user})
        logger.info("[Pixeldrain] Login link requested by e-mail.", category="auth")
        return True, ("Pixeldrain e-mailed you a login link. Copy the link from that e-mail, paste it in the "
                      "password box and click Log In."), {"link_sent": True}
    if r.status_code >= 400 or not body.get("auth_key"):
        return False, _LOGIN_ERRORS.get(value, f"Pixeldrain said: {body.get('message') or f'HTTP {r.status_code}'}"), \
            {"error": value}
    return _login_with_key(manager, str(body["auth_key"]), "password")


def _login_with_key(manager, key: str, how: str) -> Tuple[bool, str, Dict[str, Any]]:
    try:
        acc = account_from_key(key)
    except CloudError as e:
        return False, _error_text(e), {"error": e.kind}
    _store(manager, acc, how)
    return True, f"Logged into Pixeldrain as {acc.username or 'user'} ({acc.plan or 'Free'}).{_plan_note(acc)}", \
        {"username": acc.username, "tier": acc.plan_type}


def validate(manager) -> Tuple[bool, str, Dict[str, Any]]:
    key = extract_key(manager.get_credential(PROVIDER, "token"))
    if not key:
        return False, "No Pixeldrain API key saved. Log in or paste an API key first.", {}
    try:
        acc = account_from_key(key)
    except CloudError as e:
        return False, _error_text(e), {"error": e.kind}
    manager.set_credential(PROVIDER, {"username": acc.username or "Pixeldrain user", "tier": acc.plan_type or "free",
                                      "account_type": acc.plan or "Free", "last_verified": int(time.time())})
    return True, f"Pixeldrain active ({acc.username or 'user'} · {acc.plan or 'Free'}).{_plan_note(acc)}", \
        {"username": acc.username, "tier": acc.plan_type, "account_type": acc.plan}
