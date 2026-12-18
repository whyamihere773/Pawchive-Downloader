"""OneDrive / SharePoint shared links without an account (Microsoft Graph-style "shares" API).

Personal links (1drv.ms, onedrive.live.com): an anonymous "badger" token from
api-badgerp.svc.ms (the token OneDrive's own web viewer uses for shared links) opens
my.microsoftpersonalcontent.com/_api/v2.0/shares/u!<base64url(link)>/driveItem (verified live:
token issued; unknown links answer 403 accessDenied in Graph's error format).

Business links ({tenant}.sharepoint.com/:f:/…, {tenant}-my.sharepoint.com/…): opening the link sets
the anonymous-access cookies (FedAuth/rtFa) for "anyone with the link" shares; the same shares API
on the tenant (/_api/v2.0/…) then lists and downloads.

Password-protected links (both kinds) lead to an ASP.NET password page (guestaccess.aspx: form
"inputForm" with txtPassword / __VIEWSTATE / __EVENTVALIDATION). Posting the password sets a FedAuth
cookie that opens the share on that site's /_api/v2.0. Personal links report it through the shares API
(innerError "sharingPasswordRequired" with "@error.fixItUrl" pointing at that page).

Files come with a short-lived pre-authorised `@content.downloadUrl` (refreshed if it expires).
"""

from __future__ import annotations

import base64
import re
import threading
import time
from threading import Event
from typing import Any, Dict, Optional, Sequence, Tuple
from urllib.parse import quote, urlparse

import requests

from core.logger import logger
from services.cloud_providers.common.errors import (
    AUTH_REQUIRED,
    CANCELLED,
    NOT_FOUND,
    PASSWORD,
    TRANSIENT,
    CloudError,
    CloudRateLimited,
)
from services.cloud_providers.common.http import new_session
from services.cloud_providers.common.pacing import pacer_for, parse_retry_after

PROVIDER = "onedrive"
LABEL = "OneDrive"
pacer = pacer_for(LABEL, min_interval=0.3)

BADGER_URL = "https://api-badgerp.svc.ms/v1.0/token"
BADGER_APP_ID = "5cbed6ac-a083-4e14-b191-b4ba07653de2"      # OneDrive web viewer (public, used for shared links)
PERSONAL_API = "https://my.microsoftpersonalcontent.com/_api/v2.0"
LEGACY_API = "https://api.onedrive.com/v1.0"
_PAGE = 200

_PERSONAL_RE = re.compile(r"(?:^|[/.@])(?:1drv\.ms|onedrive\.live\.com|onedrive\.com|"
                          r"my\.microsoftpersonalcontent\.com)(?:[/:?#]|$)", re.I)
_BUSINESS_RE = re.compile(r"^https?://([a-z0-9-]+(?:-my)?\.sharepoint\.com)/", re.I)


def is_onedrive_url(url: str) -> bool:
    u = url or ""
    return bool(_PERSONAL_RE.search(u) or _BUSINESS_RE.search(u))


def link_kind(url: str) -> Tuple[str, str]:
    """('personal', '') / ('business', tenant host) / ('', '')."""
    u = (url or "").strip()
    m = _BUSINESS_RE.search(u)
    if m:
        return "business", m.group(1).lower()
    if _PERSONAL_RE.search(u):
        return "personal", ""
    return "", ""


def encode_share_url(url: str) -> str:
    """Graph's share id: 'u!' + unpadded base64url of the sharing link."""
    return "u!" + base64.urlsafe_b64encode(url.strip().encode("utf-8")).decode("ascii").rstrip("=")


class SharingPasswordRequired(CloudError):
    """The share is locked with a password; `fix_url` is the page where it's entered."""

    def __init__(self, fix_url: str, wrong: bool = False):
        super().__init__("This OneDrive link is password-protected" + (" and the password was refused." if wrong else "."),
                         kind=PASSWORD)
        self.fix_url, self.wrong = fix_url, wrong


def _error_from(r: requests.Response, what: str = "this link") -> CloudError:
    try:
        err = (r.json() or {}).get("error") or {}
    except ValueError:
        err = {}
    code = str(err.get("code") or "")
    inner = str((err.get("innerError") or err.get("innererror") or {}).get("code") or "")
    if inner in ("sharingPasswordRequired", "sharingPasswordIncorrect"):
        return SharingPasswordRequired(str(err.get("@error.fixItUrl") or ""), wrong=inner == "sharingPasswordIncorrect")
    msg = str(err.get("message") or f"HTTP {r.status_code}")
    if r.status_code in (429, 503) or code in ("activityLimitReached", "throttledRequest", "serviceNotAvailable"):
        return CloudRateLimited(f"OneDrive is throttling requests ({code or r.status_code})",
                                parse_retry_after(r.headers.get("Retry-After")), r.status_code)
    if r.status_code == 404 or code == "itemNotFound":
        return CloudError(f"OneDrive says {what} doesn't exist any more (deleted or unshared).", kind=NOT_FOUND,
                          http_status=r.status_code)
    if r.status_code in (401, 403) or code in ("accessDenied", "unauthenticated"):
        if "no longer exists" in msg.lower():
            return CloudError(f"OneDrive says {what} no longer exists or isn't shared with everyone.", kind=NOT_FOUND,
                              http_status=r.status_code)
        return CloudError(f"OneDrive needs a signed-in account for {what} (shared only with specific people or an "
                          "organisation).", kind=AUTH_REQUIRED, http_status=r.status_code)
    return CloudError(f"OneDrive: {msg}", kind=TRANSIENT, http_status=r.status_code)


class _BadgerToken:
    """One anonymous token for the whole app, renewed before it expires."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token = ""
        self._expires = 0.0

    def get(self, session: requests.Session, force: bool = False) -> str:
        with self._lock:
            if self._token and not force and time.time() < self._expires - 300:
                return self._token
            r = session.post(BADGER_URL, json={"appId": BADGER_APP_ID}, timeout=(15, 30))
            if r.status_code >= 400:
                raise CloudError(f"OneDrive's guest access couldn't be started (HTTP {r.status_code})")
            data = r.json()
            self._token = str(data.get("token") or "")
            self._expires = time.time() + 3600 * 6
            if not self._token:
                raise CloudError("OneDrive didn't hand out guest access")
            logger.debug("[OneDrive] guest access token issued", category="cloud")
            return self._token


badger = _BadgerToken()


_INPUT_RE = r'<input[^>]*(?:id|name)="{0}"[^>]*value="([^"]*)"|<input[^>]*value="([^"]*)"[^>]*(?:id|name)="{0}"'
_FORM_RE = re.compile(r'<form[^>]*id="inputForm"[^>]*action="([^"]*)"|<form[^>]*action="([^"]*)"[^>]*id="inputForm"', re.I)


def is_password_page(html: str) -> bool:
    return 'txtPassword' in (html or "")


def _field(html: str, name: str) -> str:
    import html as _html
    m = re.search(_INPUT_RE.format(re.escape(name)), html or "", re.I)
    return _html.unescape((m.group(1) or m.group(2) or "")) if m else ""


class OneDriveClient:
    def __init__(self, share_url: str, session: Optional[requests.Session] = None,
                 passwords: Sequence[str] = ()):
        self.share_url = share_url.strip()
        self.kind, self.tenant = link_kind(self.share_url)
        self.session = session or new_session()
        self.api = f"https://{self.tenant}/_api/v2.0" if self.kind == "business" else PERSONAL_API
        self._business_ready = False
        self.passwords = [p for p in passwords if p]
        self.used_password = ""
        self._cookie_auth = False             # a password page's FedAuth cookie opens the share

    # ── password page ────────────────────────────────────────────────────
    def _submit_password(self, page_html: str, page_url: str, password: str,
                         cancel_event: Optional[Event]) -> bool:
        """Fill in the share's password page; True when OneDrive accepted it (FedAuth cookie set)."""
        import html as _html
        from urllib.parse import urljoin
        m = _FORM_RE.search(page_html or "")
        action = _html.unescape((m.group(1) or m.group(2))) if m else ""
        target = urljoin(page_url, action) if action else page_url
        form = {"txtPassword": password, "__VIEWSTATE": _field(page_html, "__VIEWSTATE"),
                "__VIEWSTATEGENERATOR": _field(page_html, "__VIEWSTATEGENERATOR"),
                "__EVENTVALIDATION": _field(page_html, "__EVENTVALIDATION"), "__VIEWSTATEENCRYPTED": "",
                "__EVENTTARGET": "btnSubmitPassword", "__EVENTARGUMENT": ""}
        side = _field(page_html, "SideBySideToken")
        if side:
            form["SideBySideToken"] = side
        if not pacer.wait(cancel_event=cancel_event):
            raise CloudError("cancelled", kind=CANCELLED)
        try:
            r = self.session.post(target, data=form, timeout=(15, 45), allow_redirects=False,
                                  headers={"Referer": page_url, "Origin": f"{urlparse(page_url).scheme}://{urlparse(page_url).netloc}"})
        except requests.RequestException as e:
            raise CloudError(f"OneDrive couldn't be reached ({type(e).__name__})")
        ok = "FedAuth" in r.cookies or any(c.name == "FedAuth" for c in self.session.cookies)
        logger.debug(f"[OneDrive] link password -> HTTP {r.status_code} ({'accepted' if ok else 'refused'})", category="cloud")
        return ok

    def _unlock(self, page_html: str, page_url: str, cancel_event: Optional[Event], wrong: bool = False) -> None:
        """Try the known passwords on a password page; switch to the cookie-opened site on success."""
        for pw in self.passwords:
            if self._submit_password(page_html, page_url, pw, cancel_event):
                self.used_password = pw
                self._cookie_auth = True
                parts = urlparse(page_url)
                self.api = f"{parts.scheme or 'https'}://{parts.netloc}/_api/v2.0"
                return
        raise SharingPasswordRequired(page_url, wrong=wrong or bool(self.passwords))

    def _headers(self, force_token: bool = False) -> Dict[str, str]:
        if self.kind == "business" or self._cookie_auth:
            return {"Accept": "application/json"}
        return {"Authorization": f"Badger {badger.get(self.session, force_token)}", "Prefer": "autoredeem",
                "Accept": "application/json"}

    def _open_business_link(self, cancel_event: Optional[Event]) -> None:
        if self._business_ready:
            return
        if not pacer.wait(cancel_event=cancel_event):
            raise CloudError("cancelled", kind=CANCELLED)
        r = self.session.get(self.share_url, timeout=(15, 45), allow_redirects=True)
        logger.debug(f"[OneDrive] opened business link -> HTTP {r.status_code} ({urlparse(r.url).netloc})", category="cloud")
        if "login.microsoftonline.com" in r.url or "login.live.com" in r.url:
            raise CloudError("This SharePoint / OneDrive for Business link needs an organisation sign-in "
                             "(it isn't shared with everyone).", kind=AUTH_REQUIRED)
        if r.status_code == 404:
            raise CloudError("OneDrive says this link doesn't exist any more.", kind=NOT_FOUND)
        if is_password_page(r.text):
            self._unlock(r.text, r.url, cancel_event)
        self._business_ready = True

    def get(self, path_or_url: str, *, what: str = "this link", cancel_event: Optional[Event] = None) -> Dict[str, Any]:
        if self.kind == "business":
            self._open_business_link(cancel_event)
        url = path_or_url if path_or_url.startswith("http") else self.api + path_or_url
        force = False
        for attempt in range(1, 6):
            if not pacer.wait(cancel_event=cancel_event):
                raise CloudError("cancelled", kind=CANCELLED)
            try:
                r = self.session.get(url, headers=self._headers(force), timeout=(15, 45))
            except requests.RequestException as e:
                if attempt == 5:
                    raise CloudError(f"OneDrive couldn't be reached ({type(e).__name__})")
                time.sleep(2.0 * attempt)
                continue
            logger.debug(f"[OneDrive] GET {urlparse(url).path[:120]} -> HTTP {r.status_code}", category="cloud")
            if r.status_code < 400:
                pacer.ok()
                return r.json()
            if r.status_code == 401 and self.kind == "personal" and not force:
                force = True                       # guest token expired: get a new one once
                continue
            err = _error_from(r, what)
            if isinstance(err, SharingPasswordRequired) and not self._cookie_auth and err.fix_url:
                # Open the password page it points to, unlock, then ask the unlocked site the same question
                page = self.session.get(err.fix_url, timeout=(15, 45), allow_redirects=True)
                if not is_password_page(page.text):
                    raise err
                old_api = self.api
                self._unlock(page.text, page.url, cancel_event, wrong=err.wrong)
                if url.startswith(old_api):
                    url = self.api + url[len(old_api):]
                continue
            if isinstance(err, CloudRateLimited):
                pacer.penalize(err.retry_after_s)
                continue
            if r.status_code >= 500 and attempt < 5:
                time.sleep(3.0 * attempt)
                continue
            raise err
        raise CloudRateLimited("OneDrive keeps throttling requests", None)

    # ── endpoints ──────────────────────────────────────────────────────────
    def root_item(self, cancel_event: Optional[Event] = None) -> Dict[str, Any]:
        enc = encode_share_url(self.share_url)
        try:
            return self.get(f"/shares/{enc}/driveItem?$expand=children", cancel_event=cancel_event)
        except CloudError as e:
            if self.kind != "personal" or e.kind not in (NOT_FOUND, AUTH_REQUIRED):
                raise
            # older personal links still answer on the legacy endpoint
            try:
                r = self.session.get(f"{LEGACY_API}/shares/{enc}/root?expand=children", timeout=(15, 45))
                if r.status_code < 400:
                    return r.json()
            except requests.RequestException:
                pass
            raise

    def children(self, item: Dict[str, Any], cancel_event: Optional[Event] = None):
        """Every child of a folder item, following @odata.nextLink pages."""
        first = item.get("children")
        next_link = item.get("children@odata.nextLink") or item.get("children@nextLink")
        if first is None:
            drive_id = (item.get("parentReference") or {}).get("driveId") or item.get("driveId") or ""
            data = self.get(f"/drives/{quote(drive_id)}/items/{quote(str(item.get('id')))}/children?$top={_PAGE}",
                            what=f"folder '{item.get('name')}'", cancel_event=cancel_event)
            first = data.get("value") or []
            next_link = data.get("@odata.nextLink")
        for c in first:
            yield c
        while next_link:
            data = self.get(next_link, what=f"folder '{item.get('name')}'", cancel_event=cancel_event)
            for c in data.get("value") or []:
                yield c
            next_link = data.get("@odata.nextLink")

    def item_children_container(self, item: Dict[str, Any], cancel_event: Optional[Event] = None) -> Dict[str, Any]:
        """A sub-folder item with its first page of children expanded."""
        drive_id = (item.get("parentReference") or {}).get("driveId") or ""
        return self.get(f"/drives/{quote(drive_id)}/items/{quote(str(item.get('id')))}?$expand=children",
                        what=f"folder '{item.get('name')}'", cancel_event=cancel_event)

    def refresh_item(self, item: Dict[str, Any], cancel_event: Optional[Event] = None) -> Dict[str, Any]:
        drive_id = (item.get("parentReference") or {}).get("driveId") or ""
        return self.get(f"/drives/{quote(drive_id)}/items/{quote(str(item.get('id')))}",
                        what=f"'{item.get('name')}'", cancel_event=cancel_event)


def download_url_of(item: Dict[str, Any]) -> str:
    return str(item.get("@content.downloadUrl") or item.get("@microsoft.graph.downloadUrl") or "")


def hash_of(item: Dict[str, Any]) -> Tuple[str, str]:
    hashes = (item.get("file") or {}).get("hashes") or {}
    if hashes.get("sha256Hash"):
        return "sha256", str(hashes["sha256Hash"]).lower()
    if hashes.get("sha1Hash"):
        return "sha1", str(hashes["sha1Hash"]).lower()
    return "", ""
