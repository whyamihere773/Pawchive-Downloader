"""
Gofile account sign-in hooks for AuthManager (see `auth_hooks` in core/auth_direct_providers.py).

Gofile accounts have no password: an account is its 32-character API token. Ways in:

1. Email → Gofile mails a login link (https://gofile.io/login/<token>) → paste the link here.
2. Paste the API token from gofile.io/myprofile (or the login link) as the credential.
3. 1-Click Import of the `accountToken` cookie from a browser signed in to gofile.io.

Only the token (plus tier / email for display) is stored, inside the encrypted vault.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Tuple

from core.logger import logger
from services.cloud_providers.gofile_api import (
    GofileError,
    account_from_token,
    extract_token,
    mask_token,
    send_login_link,
)

PROVIDER_ID = "gofile"
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def normalize_credentials(creds: Dict[str, Any]) -> Dict[str, Any]:
    """Turn a pasted token, login link or browser cookie into {'token': <32-char token>}."""
    for key in ("token", "cookie", "api_key"):
        raw = creds.get(key)
        if not raw:
            continue
        token = extract_token(raw)
        if token:
            out = dict(creds)
            out["token"] = token
            out["cookie"] = ""          # never keep other gofile.io cookies around
            out.pop("api_key", None)
            out["tier_checked_at"] = 0  # look the tier up again on next use
            return out
    return creds


def _store(manager, account, how: str) -> None:
    manager.set_credential(PROVIDER_ID, {
        "token": account.token,
        "username": account.email or account.display_name,
        "tier": account.tier,
        "account_type": account.tier_label,
        "account_id": account.account_id,
        "domain": "gofile.io",
        "last_login": int(time.time()),
        "last_verified": int(time.time()),
        "tier_checked_at": int(time.time()),
    })
    logger.success(f"[GoFile] Signed in ({how}) as {account.display_name} · {account.tier_label} "
                   f"(token {mask_token(account.token)}, DPAPI secured).", category="auth")


def _account_message(account) -> str:
    tail = ""
    if account.tier == "premium":
        tail = " Premium listings and folder ZIPs are on."
    elif account.tier == "guest":
        tail = " This is a guest account: save its token somewhere safe."
    return f"Logged into Gofile as {account.display_name} ({account.tier_label}).{tail}"


def _error_text(e: GofileError) -> str:
    if e.kind == "invalid":
        return "Gofile rejected that token — it may have been reset. Request a new login link."
    if e.kind == "rateLimit":
        return "Too many attempts — wait a minute, then try again."
    if e.kind == "transient":
        return "Gofile could not be reached. Check your connection (or proxy) and try again."
    return f"Gofile said: {e}"


def login(manager, username: str, password: str, mfa_code: str = "") -> Tuple[bool, str, Dict[str, Any]]:
    """`username` = account email, `password` = the login link or API token from Gofile's email."""
    email = (username or "").strip()
    secret = (password or "").strip()
    token = extract_token(secret) or extract_token(email)
    if token:
        try:
            account = account_from_token(token)
        except GofileError as e:
            return False, _error_text(e), {"error": e.kind}
        _store(manager, account, "login link / token")
        return True, _account_message(account), {"username": account.email, "tier": account.tier}
    if secret:
        return False, ("That isn't a Gofile login link or API token. Paste the whole link from Gofile's email "
                       "(gofile.io/login/…) or the 32-character token from gofile.io/myprofile."), {}
    if not _EMAIL_RE.match(email):
        return False, "Enter your Gofile account email to get a login link, or paste your API token.", {}
    try:
        send_login_link(email.lower())
    except GofileError as e:
        return False, _error_text(e), {"error": e.kind}
    manager.set_credential(PROVIDER_ID, {"username": email.lower()})
    logger.info("[GoFile] Login link requested by email.", category="auth")
    return True, (f"Login link sent to {email.lower()}. Open Gofile's email, copy the login link, paste it in the "
                  "second box and click Log In."), {"link_sent": True}


def validate(manager) -> Tuple[bool, str, Dict[str, Any]]:
    """Check the stored token live and refresh tier / email."""
    token = extract_token(manager.get_credential(PROVIDER_ID, "token"))
    if not token:
        return False, "No Gofile token saved. Log in or paste your API token first.", {}
    try:
        account = account_from_token(token)
    except GofileError as e:
        return False, _error_text(e), {"error": e.kind}
    manager.set_credential(PROVIDER_ID, {
        "username": account.email or account.display_name,
        "tier": account.tier,
        "account_type": account.tier_label,
        "account_id": account.account_id,
        "last_verified": int(time.time()),
        "tier_checked_at": int(time.time()),
    })
    note = " — Premium listings & folder ZIPs available" if account.tier == "premium" else \
        " — free listing (the folder structure is rebuilt file by file)"
    return True, f"Gofile active ({account.display_name} · {account.tier_label}){note}", {
        "username": account.email, "tier": account.tier, "account_type": account.tier_label}
