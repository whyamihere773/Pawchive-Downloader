"""
Gofile API client (api.gofile.io).

Two ways to list a folder, picked by the account's tier:

* Premium tokens use the official API directly (big pages, no website signing).
* Free, standard and guest tokens are refused there (`error-notPremium`), so they list folders the
  way gofile.io's own website does: the same request plus a website token (`X-Website-Token`, see
  `gofile_wt.py`) and the browser language (`X-BL`), at most 100 items per page.

Downloads from the storage servers are authorised by the `accountToken` cookie on `.gofile.io`.
API calls are paced process-wide and back off on rate limits: Gofile bans IPs that keep
exceeding them.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import requests

from services.cloud_providers.common.http import get_proxy_url  # noqa: F401 (re-exported)
from services.cloud_providers.common.pacing import HostPacer, pacer_for

from core.logger import logger
from services.cloud_providers import gofile_wt

API_BASE = "https://api.gofile.io"
SITE = "https://gofile.io"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)
LANGUAGE = "en-US"
FREE_PAGE_SIZE = 100
PREMIUM_PAGE_SIZE = 1000
TOKEN_RE = re.compile(r"^[A-Za-z0-9]{32}$")
GUEST_VAULT_ID = "gofile_guest"
TIER_LABELS = {"premium": "Premium", "standard": "Standard", "guest": "Guest"}
_TIER_RECHECK_S = 60 * 60


class GofileError(Exception):
    """A Gofile API failure. `kind`: invalid, notPremium, notFound, rateLimit, input, wt or transient."""

    def __init__(self, message: str, *, kind: str = "transient", status: str = "", http_status: int = 0):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.http_status = http_status


def _classify(http_status: int, api_status: str) -> str:
    if api_status == "error-notPremium":
        return "notPremium"
    if api_status == "error-notFound" or http_status == 404:
        return "notFound"
    if api_status == "error-rateLimit" or http_status == 429:
        return "rateLimit"
    if api_status in ("error-token", "error-wrongToken", "error-accountId") or http_status in (401, 403):
        return "invalid"
    if http_status >= 500 or http_status == 0:
        return "transient"
    return "input"


def hash_password(password: str) -> str:
    """Gofile expects folder passwords as their SHA-256 hex digest."""
    return hashlib.sha256(str(password).encode("utf-8")).hexdigest()


def extract_token(value: Any) -> str:
    """The 32-character account token inside a pasted token, login link, cookie or header ('' if none)."""
    text = str(value or "").strip()
    if not text:
        return ""
    if TOKEN_RE.match(text):
        return text
    for pattern in (
        r"gofile\.(?:io|net)/login/([A-Za-z0-9]{32})\b",
        r"\baccountToken=([A-Za-z0-9]{32})\b",
        r"\bBearer\s+([A-Za-z0-9]{32})\b",
        r"[?&]token=([A-Za-z0-9]{32})\b",
    ):
        m = re.search(pattern, text)
        if m:
            return m.group(1)
    return ""


def mask_token(token: str) -> str:
    return f"{token[:4]}…{token[-4:]}" if len(token or "") >= 12 else "••••"


# Shared with the other cloud hosts (services/cloud_providers/common/pacing.py)
_ApiPacer = HostPacer
api_pacer = pacer_for("Gofile", min_interval=0.25)


@dataclass
class GofileAccount:
    token: str
    tier: str = ""
    email: str = ""
    account_id: str = ""
    is_guest_fallback: bool = False

    @property
    def is_premium(self) -> bool:
        return self.tier == "premium"

    @property
    def tier_label(self) -> str:
        return TIER_LABELS.get(self.tier, "Account")

    @property
    def display_name(self) -> str:
        m = re.match(r"^guest(\d+)@gofile\.io$", self.email or "")
        if m:
            return f"Guest {m.group(1)}"
        return self.email or "Gofile account"


@dataclass
class ListingPage:
    data: Dict[str, Any]
    metadata: Dict[str, Any] = field(default_factory=dict)


def new_session(token: str = "", proxy_url: Optional[str] = None) -> requests.Session:
    sess = requests.Session()
    sess.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Accept-Language": f"{LANGUAGE},en;q=0.9",
        "Accept-Encoding": "gzip, deflate",
        "Origin": SITE,
        "Referer": SITE + "/",
    })
    proxy = get_proxy_url() if proxy_url is None else proxy_url
    if proxy:
        sess.proxies = {"http": proxy, "https": proxy}
    if token:
        sess.cookies.set("accountToken", token, domain=".gofile.io", path="/")
    return sess


class GofileClient:
    """One account's view of the Gofile API. Thread-safe for concurrent calls."""

    def __init__(self, account: GofileAccount, session: Optional[requests.Session] = None):
        self.account = account
        self.session = session or new_session(account.token)

    @property
    def token(self) -> str:
        return self.account.token

    # ── Transport ──────────────────────────────────────────────────────────
    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        auth: bool = True,
        timeout: float = 25.0,
        envelope: bool = False,
        cancel_event: Optional[threading.Event] = None,
        max_attempts: int = 4,
    ) -> Any:
        hdrs = dict(headers or {})
        if auth and self.token:
            hdrs["Authorization"] = f"Bearer {self.token}"
        interval = 0.25 if self.account.is_premium else 0.6
        last: Optional[GofileError] = None
        for attempt in range(1, max_attempts + 1):
            if not api_pacer.wait(interval, cancel_event):
                raise GofileError("Cancelled.", kind="cancelled")
            started = time.monotonic()
            try:
                # Connecting gets its own short limit: an unreachable server fails in seconds, not minutes
                resp = self.session.request(method, API_BASE + path, params=params, json=json_body,
                                            headers=hdrs, timeout=(min(10.0, timeout), timeout))
            except requests.RequestException as e:
                why = ("the connection timed out" if isinstance(e, (requests.ConnectTimeout, requests.ReadTimeout))
                       else "the connection failed")
                last = GofileError(f"Gofile's servers couldn't be reached ({why}). Check your internet connection, "
                                   "or try again in a minute.", kind="transient")
                logger.debug(f"[GoFile] {method} {path} failed: {e}", category="cloud")
                time.sleep(min(2.0 * attempt, 8.0))
                continue
            took = int((time.monotonic() - started) * 1000)
            try:
                payload = resp.json()
            except ValueError:
                payload = None
            api_status = str((payload or {}).get("status") or "") if isinstance(payload, dict) else ""
            logger.debug(f"[GoFile] {method} {path} → HTTP {resp.status_code} {api_status or '-'} ({took} ms)", category="cloud")
            if resp.ok and api_status == "ok":
                api_pacer.ok()
                return payload if envelope else payload.get("data")
            kind = _classify(resp.status_code, api_status)
            message = ""
            if isinstance(payload, dict):
                data = payload.get("data")
                message = str((data or {}).get("message") or "") if isinstance(data, dict) else ""
                message = message or str(payload.get("message") or "")
            last = GofileError(message or api_status or f"HTTP {resp.status_code}", kind=kind,
                               status=api_status, http_status=resp.status_code)
            if kind == "rateLimit":
                ra = None
                try:
                    ra = float(resp.headers.get("Retry-After") or 0) or None
                except ValueError:
                    pass
                delay = api_pacer.penalize(ra)
                logger.warning(f"[GoFile] Rate limited by Gofile — waiting {delay:.0f}s before retrying.", category="cloud")
                continue
            if kind == "transient" and attempt < max_attempts:
                time.sleep(min(2.0 * attempt, 8.0))
                continue
            raise last
        raise last or GofileError("Gofile request failed.")

    def fetch_text(self, url: str) -> Optional[str]:
        resp = self.session.get(url, timeout=25, headers={"Accept": "*/*"})
        logger.debug(f"[GoFile] GET {url} → HTTP {resp.status_code}", category="cloud")
        return resp.text if resp.ok else None

    # ── Accounts ───────────────────────────────────────────────────────────
    def fetch_account(self) -> GofileAccount:
        """Refresh tier / email / id for the current token (raises GofileError kind 'invalid' if rejected)."""
        data = self.request("GET", "/accounts/getid") or {}
        self.account.tier = str(data.get("tier") or self.account.tier or "")
        self.account.email = str(data.get("email") or self.account.email or "")
        self.account.account_id = str(data.get("id") or self.account.account_id or "")
        return self.account

    # ── Contents ───────────────────────────────────────────────────────────
    def _website_headers(self, force_recipe: bool = False) -> Dict[str, str]:
        recipe = gofile_wt.get_recipe(self.fetch_text, force=force_recipe)
        return {"X-Website-Token": recipe.token_for(self.token, USER_AGENT, LANGUAGE), "X-BL": LANGUAGE}

    def get_content(
        self,
        content_id: str,
        *,
        password_hash: str = "",
        page: int = 1,
        page_size: Optional[int] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> ListingPage:
        """One page of a folder (or a single file's payload). Access gates come back as data, not errors."""
        size = page_size or (PREMIUM_PAGE_SIZE if self.account.is_premium else FREE_PAGE_SIZE)
        params: Dict[str, Any] = {"page": page, "pageSize": size, "sortField": "name", "sortDirection": 1}
        if password_hash:
            params["password"] = password_hash
        path = f"/contents/{content_id}"
        if self.account.is_premium:
            try:
                env = self.request("GET", path, params=params, envelope=True, cancel_event=cancel_event)
                return ListingPage(env.get("data") or {}, env.get("metadata") or {})
            except GofileError as e:
                if e.kind != "notPremium":
                    raise
                logger.warning("[GoFile] Premium is no longer active on this account — using the free method.", category="cloud")
                self.account.tier = "standard"
                params["pageSize"] = min(size, FREE_PAGE_SIZE)
        try:
            headers = self._website_headers()
        except gofile_wt.GofileWtError as e:
            raise GofileError(str(e), kind="wt") from e
        try:
            env = self.request("GET", path, params=params, headers=headers, envelope=True, cancel_event=cancel_event)
        except GofileError as e:
            if e.kind != "notPremium":
                raise
            # The signing secret may have just rotated: read the script again, retry once
            try:
                headers = self._website_headers(force_recipe=True)
            except gofile_wt.GofileWtError as e2:
                raise GofileError(str(e2), kind="wt") from e2
            env = self.request("GET", path, params=params, headers=headers, envelope=True, cancel_event=cancel_event)
        return ListingPage(env.get("data") or {}, env.get("metadata") or {})

    def create_zip_link(self, content_id: str, *, password_hash: str = "", children_ids: Optional[List[str]] = None,
                        ttl_s: int = 300) -> str:
        """Premium: a short-lived link that streams the folder as a ZIP built on the fly."""
        body: Dict[str, Any] = {"expireTime": int(time.time()) + int(ttl_s), "isReqLink": True}
        if children_ids:
            body["contentIdsToZip"] = ",".join(children_ids)
        if password_hash:
            body["password"] = password_hash
        data = self.request("POST", f"/contents/{content_id}/directlinks", json_body=body) or {}
        link = str(data.get("directLink") or "")
        if not link:
            raise GofileError("Gofile did not return a ZIP link.", kind="input")
        return link


# ── Account resolution ────────────────────────────────────────────────────────

_guest_lock = threading.Lock()


def _vault():
    from core.auth_manager import auth_manager
    return auth_manager


def send_login_link(email: str) -> None:
    """Ask Gofile to email a sign-in link (creates a standard account for a new address)."""
    client = GofileClient(GofileAccount(token=""))
    client.request("POST", "/accounts", json_body={"email": email}, auth=False, max_attempts=2)


def account_from_token(token: str) -> GofileAccount:
    """Look up the account behind a token (raises GofileError kind 'invalid' when rejected)."""
    client = GofileClient(GofileAccount(token=token))
    return client.fetch_account()


def _guest_account(force_new: bool = False) -> GofileAccount:
    """The app's one reusable guest account (Gofile asks integrations not to mint one per request)."""
    with _guest_lock:
        vault = _vault()
        token = "" if force_new else vault.get_credential(GUEST_VAULT_ID, "token")
        if token:
            return GofileAccount(token=token, tier="guest", is_guest_fallback=True)
        data = GofileClient(GofileAccount(token="")).request("POST", "/accounts", auth=False, max_attempts=2) or {}
        token = str(data.get("token") or "")
        if not TOKEN_RE.match(token):
            raise GofileError("Gofile did not hand out a guest account.", kind="transient")
        vault.set_credential(GUEST_VAULT_ID, {"token": token, "created_at": int(time.time())})
        logger.info("[GoFile] Created a guest account for downloading (reused from now on).", category="cloud")
        return GofileAccount(token=token, tier=str(data.get("tier") or "guest"),
                             account_id=str(data.get("id") or ""), is_guest_fallback=True)


def resolve_account(log_func=None) -> GofileAccount:
    """The account to download with: the logged-in one (tier re-checked hourly), else the guest account."""
    vault = _vault()
    token = extract_token(vault.get_credential("gofile", "token"))
    if token:
        data = vault.get_provider_data("gofile")
        tier = str(data.get("tier") or "")
        acct = GofileAccount(token=token, tier=tier, email=str(data.get("username") or ""),
                             account_id=str(data.get("account_id") or ""))
        if not tier or time.time() - float(data.get("tier_checked_at") or 0) > _TIER_RECHECK_S:
            try:
                GofileClient(acct).fetch_account()
                vault.set_credential("gofile", {"tier": acct.tier, "account_type": acct.tier_label,
                                                "account_id": acct.account_id, "username": acct.email or acct.display_name,
                                                "tier_checked_at": int(time.time())})
            except GofileError as e:
                if e.kind == "invalid":
                    if log_func:
                        log_func("   [GoFile] ⚠️ Your Gofile login was rejected (token reset or expired) — downloading as a guest. Log in again in Settings → Accounts.")
                    return _guest_account()
                if not acct.tier:
                    acct.tier = "standard"
        return acct
    return _guest_account()


def renew_guest_account() -> GofileAccount:
    """Replace a guest token Gofile no longer accepts."""
    return _guest_account(force_new=True)
