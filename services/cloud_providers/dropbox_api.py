"""Dropbox shared links without an account: link parsing and the web app's folder listing.

Verified live against public shared folders:
* `POST https://www.dropbox.com/list_shared_link_folder_entries` (form: is_xhr, t = the
  `__Host-js_csrf` cookie, link_key, link_type, secure_hash, sub_path, rlkey, voucher) → JSON with
  `entries` (filename, is_dir, bytes, href, ts), `share_tokens` (one per entry, same order),
  `folder`, `has_more_entries`, `next_request_voucher`, `takedown_request_type`.
* The root token comes from the link: /scl/fo/{key}/{hash}?rlkey=… → ("c", key, hash, rlkey),
  legacy /sh/{key}/{hash} → ("s", key, hash). A sub-folder is listed with ITS share token and
  its sub_path without the leading "/".
* File hrefs with dl=1 redirect to dl.dropboxusercontent.com, which supports Range (resume).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, replace
from threading import Event
from typing import Any, Dict, Optional, Sequence
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import requests

from core.logger import logger
from services.cloud_providers.common.errors import (
    CANCELLED,
    NOT_FOUND,
    PASSWORD,
    CloudError,
    CloudQuotaExceeded,
    CloudRateLimited,
)
from services.cloud_providers.common.http import new_session
from services.cloud_providers.common.pacing import pacer_for, parse_retry_after

PROVIDER = "dropbox"
LABEL = "Dropbox"
SITE = "https://www.dropbox.com"
LIST_URL = SITE + "/list_shared_link_folder_entries"
AUTH_URL = SITE + "/sm/auth"                  # where a locked link's password is sent
AUTH_SETTLE_S = 5.0
_CONTENT_ID_RE = re.compile(r"/sm/password[^\s\"'<>]*?[?&]content_id=([\w.+=/%-]+)")


def password_content_id(final_url: str, page_text: str = "") -> str:
    """The content id of Dropbox's password prompt when the link led there (redirect or embedded), else ''."""
    from urllib.parse import unquote
    parts = urlparse(final_url or "")
    if "/sm/password" in parts.path:
        return unquote((parse_qs(parts.query).get("content_id") or [""])[0])
    if not page_text:
        return ""
    # The page can also carry the prompt's address in its script, plainly or inside its base64 "prefetch" parts
    texts = [page_text]
    import base64
    for enc in re.findall(r'registerStreamedPrefetch\s*\(\s*"[\w/+=]+"\s*,\s*"([\w/+=]+)"', page_text):
        try:
            texts.append(base64.b64decode(enc).decode("utf-8", "ignore"))
        except ValueError:
            pass
    for text in texts:
        if "sm" not in text or "password" not in text:
            continue
        clean = text.replace("\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")
        m = _CONTENT_ID_RE.search(clean)
        if m:
            return unquote(m.group(1))
    return ""
pacer = pacer_for(LABEL, min_interval=0.5)
LINK_QUOTA_WAIT_S = 6 * 3600       # a shared link over its daily bandwidth is "temporarily disabled"

_HOST_RE = re.compile(r"(?:^|[/.@])(?:www\.)?dropbox\.com(?:[/:?#]|$)", re.I)


@dataclass
class DropboxLink:
    kind: str                  # "folder" / "file"
    url: str                   # the link, normalised to https://www.dropbox.com/...
    link_key: str = ""
    link_type: str = ""        # "c" (scl) / "s" (legacy /sh/)
    secure_hash: str = ""
    sub_path: str = ""
    rlkey: str = ""


def is_dropbox_url(url: str) -> bool:
    return bool(_HOST_RE.search(url or ""))


def parse_dropbox_url(url: str) -> Optional[DropboxLink]:
    u = (url or "").strip()
    if not is_dropbox_url(u):
        return None
    p = urlparse(u if "://" in u else "https://" + u)
    q = parse_qs(p.query)
    rlkey = (q.get("rlkey") or [""])[0]
    parts = [s for s in p.path.split("/") if s]
    norm = urlunparse(("https", "www.dropbox.com", p.path, "", p.query, ""))
    if len(parts) >= 3 and parts[0] == "scl" and parts[1] == "fi":
        return DropboxLink("file", norm, parts[2], rlkey=rlkey)
    if len(parts) >= 2 and parts[0] == "s":
        return DropboxLink("file", norm, parts[1])
    if len(parts) >= 3 and parts[0] == "scl" and parts[1] == "fo":
        key = parts[2]
        if len(parts) >= 5:                       # /scl/fo/{key}/{hash}/{file name}: one file of a shared folder
            return DropboxLink("file", norm, key, "c", parts[3], rlkey=rlkey)
        return DropboxLink("folder", norm, key, "c", parts[3] if len(parts) >= 4 else "", rlkey=rlkey)
    if len(parts) >= 3 and parts[0] == "sh":
        return DropboxLink("folder", norm, parts[1], "s", parts[2], "/".join(parts[3:]))
    return None


def with_dl(url: str, dl: str = "1") -> str:
    """The same link with dl=1 (download) — rlkey and other parameters kept."""
    p = urlparse(url)
    q = {k: v[0] for k, v in parse_qs(p.query, keep_blank_values=True).items()}
    q["dl"] = dl
    q.pop("preview", None)
    return urlunparse((p.scheme or "https", p.netloc or "www.dropbox.com", p.path, "", urlencode(q), ""))


def token_from(raw: Dict[str, Any]) -> DropboxLink:
    """A sub-folder's share token from a listing response."""
    return DropboxLink("folder", "", str(raw.get("linkKey") or ""), str(raw.get("linkType") or "c"),
                       str(raw.get("secureHash") or ""), str(raw.get("subPath") or "").lstrip("/"),
                       str(raw.get("rlkey") or ""))


def classify_dropbox_page(text: str, status: int, link_key: str) -> CloudError:
    low = text.lower()
    if any(k in low for k in ("temporarily disabled", "too much traffic", "generating too much traffic",
                              "banned", "too many requests", "bandwidth")):
        return CloudQuotaExceeded.after(PROVIDER, f"link:{link_key}", LINK_QUOTA_WAIT_S,
                                        "Dropbox disabled this shared link for now (it used up its daily traffic)",
                                        status)
    if status == 404 or "can't find the page" in low or "this item was deleted" in low or "doesn't exist" in low:
        return CloudError("Dropbox says this link doesn't exist any more (deleted or unshared).", kind=NOT_FOUND,
                          http_status=status)
    if status == 429:
        return CloudRateLimited("Dropbox asked to slow down", None, status)
    return CloudError("Dropbox sent a web page instead of the file", http_status=status)


class DropboxClient:
    def __init__(self, session: Optional[requests.Session] = None):
        self.session = session or new_session({"Origin": SITE, "Referer": SITE + "/"})
        self._csrf = ""

    def _ensure_csrf(self, page_url: str, cancel_event: Optional[Event]) -> None:
        if self._csrf:
            return
        if not pacer.wait(cancel_event=cancel_event):
            raise CloudError("cancelled", kind=CANCELLED)
        try:
            r = self.session.get(page_url or SITE, timeout=(15, 40), allow_redirects=True)
        except requests.RequestException as e:
            raise CloudError(f"Dropbox couldn't be reached ({type(e).__name__})")
        logger.debug(f"[Dropbox] opened share page -> HTTP {r.status_code}", category="cloud")
        if r.status_code == 404:
            raise CloudError("Dropbox says this link doesn't exist any more (deleted or unshared).", kind=NOT_FOUND)
        self._csrf = self.session.cookies.get("__Host-js_csrf") or self.session.cookies.get("t") or ""

    # ── password-protected links ─────────────────────────────────────────
    def open_link(self, link: "DropboxLink", passwords: Sequence[str] = (),
                  cancel_event: Optional[Event] = None) -> str:
        """Open the shared page in this session; a locked link is signed into with the first password that
        works (POST /sm/auth, as Dropbox's page does). Returns that password ('' when none was needed);
        raises CloudError(kind=PASSWORD) when the link is locked and no password opens it."""
        if not pacer.wait(cancel_event=cancel_event):
            raise CloudError("cancelled", kind=CANCELLED)
        try:
            r = self.session.get(link.url, timeout=(15, 40), allow_redirects=True)
        except requests.RequestException as e:
            raise CloudError(f"Dropbox couldn't be reached ({type(e).__name__})")
        logger.debug(f"[Dropbox] opened share page -> HTTP {r.status_code}", category="cloud")
        if r.status_code == 404:
            raise CloudError("Dropbox says this link doesn't exist any more (deleted or unshared).", kind=NOT_FOUND)
        content_id = password_content_id(r.url, r.text if "html" in (r.headers.get("Content-Type") or "") else "")
        if not content_id:
            self._csrf = self.session.cookies.get("__Host-js_csrf") or self.session.cookies.get("t") or ""
            return ""
        tried = [p for p in passwords if p]
        for pw in tried:
            if self._sign_in(link, content_id, pw, cancel_event):
                self._csrf = self.session.cookies.get("__Host-js_csrf") or self.session.cookies.get("t") or ""
                return pw
        raise CloudError("This Dropbox link is password-protected" + (" and none of the known passwords worked."
                         if tried else "."), kind=PASSWORD)

    def _sign_in(self, link: "DropboxLink", content_id: str, password: str, cancel_event: Optional[Event]) -> bool:
        parts = urlparse(link.url)
        form = {"is_xhr": "true", "t": self.session.cookies.get("t") or self.session.cookies.get("__Host-js_csrf") or "",
                "content_id": content_id, "password": password,
                "url": parts.path + (f"?{parts.query}" if parts.query else "")}
        if not pacer.wait(cancel_event=cancel_event):
            raise CloudError("cancelled", kind=CANCELLED)
        try:
            r = self.session.post(AUTH_URL, data=form, timeout=(15, 40),
                                  headers={"X-Requested-With": "XMLHttpRequest",
                                           "Accept": "application/json, text/javascript, */*; q=0.01"})
        except requests.RequestException as e:
            raise CloudError(f"Dropbox couldn't be reached ({type(e).__name__})")
        try:
            status = str((r.json() or {}).get("status") or "")
        except ValueError:
            status = ""
        logger.debug(f"[Dropbox] link password -> HTTP {r.status_code} ({status or 'no answer'})", category="cloud")
        if r.status_code != 200 or status != "authed":
            return False
        # Dropbox needs a moment before the session it just opened is accepted everywhere
        if cancel_event is not None:
            if cancel_event.wait(AUTH_SETTLE_S):
                raise CloudError("cancelled", kind=CANCELLED)
        else:
            time.sleep(AUTH_SETTLE_S)
        return True

    def list_page(self, token: DropboxLink, voucher: str = "", *, page_url: str = "",
                  cancel_event: Optional[Event] = None) -> Dict[str, Any]:
        self._ensure_csrf(page_url, cancel_event)
        form = {"is_xhr": "true", "t": self._csrf, "link_key": token.link_key, "link_type": token.link_type,
                "secure_hash": token.secure_hash, "sub_path": token.sub_path}
        if token.rlkey:
            form["rlkey"] = token.rlkey
        if voucher:
            form["voucher"] = voucher
        for attempt in range(1, 5):
            if not pacer.wait(cancel_event=cancel_event):
                raise CloudError("cancelled", kind=CANCELLED)
            try:
                r = self.session.post(LIST_URL, data=form, timeout=(15, 45))
            except requests.RequestException as e:
                if attempt == 4:
                    raise CloudError(f"Dropbox couldn't be reached ({type(e).__name__})")
                time.sleep(2.0 * attempt)
                continue
            logger.debug(f"[Dropbox] list {token.link_key}/{token.sub_path or '.'} -> HTTP {r.status_code}",
                         category="cloud")
            if r.status_code == 429:
                pacer.penalize(parse_retry_after(r.headers.get("Retry-After")))
                continue
            if r.status_code >= 500:
                time.sleep(3.0 * attempt)
                continue
            if r.status_code != 200:
                raise CloudError(f"Dropbox wouldn't list this folder (HTTP {r.status_code})",
                                 kind=NOT_FOUND if r.status_code == 404 else "transient", http_status=r.status_code)
            try:
                data = r.json()
            except ValueError:
                raise CloudError("Dropbox sent an unreadable folder listing")
            pacer.ok()
            return data
        raise CloudRateLimited("Dropbox keeps asking to slow down", None)


def subfolder_token(parent: DropboxLink, data: Dict[str, Any], index: int, name: str) -> Optional[DropboxLink]:
    tokens = data.get("share_tokens") or []
    cand = tokens[index] if index < len(tokens) else None
    if not cand or str(cand.get("subPath") or "").rstrip("/").split("/")[-1] != name:
        cand = next((t for t in tokens if str(t.get("subPath") or "").rstrip("/").split("/")[-1] == name), None)
    if cand:
        return token_from(cand)
    if parent.link_type == "s":                    # legacy links: same token, deeper sub_path
        return replace(parent, sub_path="/".join(p for p in (parent.sub_path, name) if p))
    return None
