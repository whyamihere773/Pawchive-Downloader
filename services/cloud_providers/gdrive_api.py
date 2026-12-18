"""Google Drive without an API key: link parsing, recursive folder listing, file/Docs download URLs,
and recognising the pages Google sends instead of a file (quota, virus-scan warning, sign-in).

Listing uses Drive's embeddable folder view (drive.google.com/embeddedfolderview?id=…), which lists a
folder's whole content (verified with 51/75/88/100-item folders — no 50-item cap like the folder
page). Sub-folders are walked recursively. Files download from drive.usercontent.google.com with
resume; Google Docs/Sheets/Slides/Drawings are exported to Office/PNG files.
"""

from __future__ import annotations

import datetime as _dt
import html
import re
from collections import deque
from dataclasses import dataclass
from threading import Event
from typing import Deque, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from core.logger import logger
from services.cloud_providers.common.errors import (
    AUTH_REQUIRED,
    CANCELLED,
    FORBIDDEN,
    NOT_FOUND,
    CloudError,
    CloudQuotaExceeded,
    CloudRateLimited,
)
from services.cloud_providers.common.http import new_session
from services.cloud_providers.common.pacing import pacer_for, parse_retry_after
from services.cloud_providers.common.selection import stream_listing
from services.cloud_providers.common.tree import CloudFile, CloudTree, NameBook

PROVIDER = "gdrive"
LABEL = "Google Drive"
pacer = pacer_for(LABEL, min_interval=0.4)

EMBED_URL = "https://drive.google.com/embeddedfolderview"
DOWNLOAD_URL = "https://drive.usercontent.google.com/download"
FILE_QUOTA_WAIT_S = 6 * 3600         # Google: "try again later" (per-file window, up to 24 h) — re-checked
_MAX_DEPTH = 64

_ID = r"([A-Za-z0-9_-]{10,})"
_FOLDER_PATTERNS = (
    re.compile(r"drive\.google\.com/(?:a/[^/]+/)?drive/(?:u/\d+/)?(?:mobile/)?folders/" + _ID, re.I),
    re.compile(r"drive\.google\.com/(?:embedded)?folderview\?(?:[^#]*&)?id=" + _ID, re.I),
)
_FILE_PATTERNS = (
    re.compile(r"drive\.google\.com/(?:a/[^/]+/)?file/(?:u/\d+/)?d/" + _ID, re.I),
    re.compile(r"drive\.google\.com/(?:uc|open)\?(?:[^#]*&)?id=" + _ID, re.I),
    re.compile(r"drive\.usercontent\.google\.com/(?:u/\d+/)?(?:download|uc)\?(?:[^#]*&)?id=" + _ID, re.I),
    re.compile(r"drive\.google\.com/thumbnail\?(?:[^#]*&)?id=" + _ID, re.I),
)
_DOC_RE = re.compile(r"docs\.google\.com/(document|spreadsheets|presentation|drawings)/(?:u/\d+/)?d/" + _ID, re.I)
DOC_EXPORT = {"document": "docx", "spreadsheets": "xlsx", "presentation": "pptx", "drawings": "png"}
_HOST_RE = re.compile(r"(?:^|[/.@])(?:drive|docs|drive\.usercontent)\.google\.com(?:[/:?#]|$)", re.I)

_ENTRY_RE = re.compile(
    r'<div class="flip-entry" id="entry-([^"]+)".*?<a href="([^"]+)".*?<div class="flip-entry-title">(.*?)</div>'
    r'(?:.*?<div class="flip-entry-last-modified"><div>(.*?)</div>)?', re.S)


@dataclass
class DriveLink:
    kind: str                 # "folder" / "file" / "doc" / "ambiguous" (open?id= can be either)
    id: str
    resource_key: str = ""
    doc_kind: str = ""        # for kind == "doc"


def is_gdrive_url(url: str) -> bool:
    return bool(_HOST_RE.search(url or ""))


def parse_gdrive_url(url: str) -> Optional[DriveLink]:
    u = url or ""
    rk = (parse_qs(urlparse(u).query).get("resourcekey") or [""])[0]
    m = _DOC_RE.search(u)
    if m:
        return DriveLink("doc", m.group(2), rk, m.group(1).lower())
    for pat in _FOLDER_PATTERNS:
        m = pat.search(u)
        if m:
            return DriveLink("folder", m.group(1), rk)
    for pat in _FILE_PATTERNS:
        m = pat.search(u)
        if m:
            kind = "ambiguous" if re.search(r"drive\.google\.com/open\?", u, re.I) else "file"
            return DriveLink(kind, m.group(1), rk)
    return None


def file_download_url(file_id: str, resource_key: str = "", authuser: Optional[int] = None) -> str:
    q = {"id": file_id, "export": "download", "confirm": "t"}
    if resource_key:
        q["resourcekey"] = resource_key
    if authuser is not None:
        q["authuser"] = str(authuser)
    return DOWNLOAD_URL + "?" + urlencode(q)


def doc_export_url(doc_kind: str, doc_id: str) -> str:
    fmt = DOC_EXPORT.get(doc_kind, "pdf")
    if doc_kind == "drawings":
        return f"https://docs.google.com/drawings/d/{doc_id}/export/{fmt}"
    return f"https://docs.google.com/{doc_kind}/d/{doc_id}/export?format={fmt}"


def _parse_modified(text: str) -> Optional[float]:
    s = html.unescape(str(text or "")).strip()
    for fmt in ("%m/%d/%y", "%m/%d/%Y", "%b %d, %Y", "%d %b %Y"):
        try:
            return _dt.datetime.strptime(s, fmt).timestamp()
        except ValueError:
            continue
    return None                     # "Apr 11" / "3:04 PM": no year — leave the date alone


class NeedConfirm(CloudError):
    """Google showed its "can't scan this file for viruses" page: continue with the form's URL."""

    def __init__(self, url: str):
        super().__init__("Google Drive asked to confirm a large-file download")
        self.url = url


def classify_drive_page(text: str, file_id: str, base_url: str = DOWNLOAD_URL) -> CloudError:
    """The error that a Google page shown instead of a file stands for."""
    low = text.lower()
    if "too many users have viewed or downloaded this file" in low or "quota exceeded" in low \
            or "download quota" in low or "sorry, you can't view or download this file at this time" in low:
        return CloudQuotaExceeded.after(PROVIDER, f"file:{file_id}", FILE_QUOTA_WAIT_S,
                                        "Google Drive's download quota for this file is used up (too many downloads "
                                        "recently)")
    form = re.search(r'<form[^>]+id="download-form"[^>]*action="([^"]+)"(.*?)</form>', text, re.S | re.I)
    if form:
        params = {html.unescape(n): html.unescape(v) for n, v in
                  re.findall(r'<input[^>]+name="([^"]+)"[^>]+value="([^"]*)"', form.group(2))}
        action = html.unescape(form.group(1))
        if params:
            return NeedConfirm(action + ("&" if "?" in action else "?") + urlencode(params))
    if "accounts.google.com" in low or "you need access" in low or "request access" in low or "sign in" in low:
        return CloudError("This Google Drive file isn't shared publicly — sign in to an account that can open it "
                          "(Settings → Accounts) or ask for a public link.", kind=AUTH_REQUIRED)
    if "virus" in low and "download" in low:
        return CloudError("Google Drive flagged this file and won't let it be downloaded.", kind=FORBIDDEN)
    if ("<title>google drive - " in low and "not found" in low) or "404." in low:
        return CloudError("Google Drive says this file doesn't exist (deleted or not shared).", kind=NOT_FOUND)
    return CloudError("Google Drive sent a web page instead of the file")


def drive_cookies() -> str:
    """Cookies of a signed-in Google account (Settings → Accounts → Google Drive), or ''."""
    try:
        from core.auth_manager import auth_manager
        return str(auth_manager.get_credential(PROVIDER, "cookie") or "").strip()
    except Exception:
        return ""


def new_drive_session(cookie_header: Optional[str] = None) -> requests.Session:
    sess = new_session({"Referer": "https://drive.google.com/"})
    cookies = drive_cookies() if cookie_header is None else cookie_header
    for part in (cookies or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            sess.cookies.set(k.strip(), v.strip(), domain=".google.com", path="/")
    return sess


def _fetch_folder_page(sess: requests.Session, folder_id: str, resource_key: str,
                       cancel_event: Optional[Event]) -> str:
    params = {"id": folder_id}
    if resource_key:
        params["resourcekey"] = resource_key
    for attempt in range(1, 5):
        if not pacer.wait(cancel_event=cancel_event):
            raise CloudError("cancelled", kind=CANCELLED)
        try:
            r = sess.get(EMBED_URL, params=params, timeout=(15, 45), allow_redirects=True)
        except requests.RequestException as e:
            if attempt == 4:
                raise CloudError(f"Google Drive couldn't be reached ({type(e).__name__})")
            continue
        logger.debug(f"[Google Drive] folder {folder_id} -> HTTP {r.status_code} ({len(r.content)} bytes)", category="cloud")
        if r.status_code in (429, 503):
            pacer.penalize(parse_retry_after(r.headers.get("Retry-After")))
            continue
        if "accounts.google.com" in r.url:
            raise CloudError("This Google Drive folder isn't shared publicly — sign in to an account that can open "
                             "it (Settings → Accounts) or ask for a public link.", kind=AUTH_REQUIRED)
        if r.status_code == 404:
            raise CloudError("Google Drive says this folder doesn't exist (deleted or not shared).", kind=NOT_FOUND)
        if r.status_code == 403:
            raise CloudError("Google Drive refused to show this folder (not shared with you).", kind=AUTH_REQUIRED)
        if r.status_code >= 500:
            continue
        pacer.ok()
        return r.text
    raise CloudRateLimited("Google Drive keeps asking to slow down", None)


def parse_folder_page(text: str) -> Tuple[str, List[Dict[str, str]]]:
    """(folder title, entries[{id, href, name, modified}]) from an embedded folder view page."""
    m = re.search(r"<title>(.*?)</title>", text, re.S)
    title = html.unescape(m.group(1)).strip() if m else ""
    entries = []
    for e in _ENTRY_RE.finditer(text):
        entries.append({"id": e.group(1), "href": html.unescape(e.group(2)),
                        "name": html.unescape(re.sub(r"<[^>]+>", "", e.group(3))).strip(),
                        "modified": e.group(4) or ""})
    return title, entries


def list_folder_tree(sess: requests.Session, link: DriveLink, cancel_event: Optional[Event] = None,
                     authuser: Optional[int] = None) -> CloudTree:
    """Every file under a folder, with its sub-folder path."""
    text = _fetch_folder_page(sess, link.id, link.resource_key, cancel_event)
    title, entries = parse_folder_page(text)
    tree = CloudTree(root_id=link.id, root_name=title or f"gdrive_{link.id}")
    names = NameBook()
    queue: Deque[Tuple[List[Dict[str, str]], Tuple[str, ...], int]] = deque([(entries, (), 0)])
    seen = {link.id}
    while queue:
        if cancel_event is not None and cancel_event.is_set():
            raise CloudError("cancelled", kind=CANCELLED)
        items, rel, depth = queue.popleft()
        for it in items:
            href = it["href"]
            rk = (parse_qs(urlparse(href).query).get("resourcekey") or [""])[0]
            sub = parse_gdrive_url(href) or DriveLink("file", it["id"], rk)
            if sub.kind == "folder":
                if sub.id in seen or depth + 1 > _MAX_DEPTH:
                    tree.skipped_folders += 0 if sub.id in seen else 1
                    continue
                seen.add(sub.id)
                sub_rel = rel + (names.claim(rel, it["name"] or "folder", "folder"),)
                tree.folders.append(sub_rel)
                try:
                    _t, sub_entries = parse_folder_page(_fetch_folder_page(sess, sub.id, sub.resource_key or rk,
                                                                           cancel_event))
                except CloudError as e:
                    if e.kind == CANCELLED:
                        raise
                    logger.warning(f"[Google Drive] couldn't open folder '{'/'.join(sub_rel)}': {e}", category="cloud")
                    tree.skipped_folders += 1
                    continue
                queue.append((sub_entries, sub_rel, depth + 1))
                continue
            tree.files.append(_file_from_entry(it, sub, rel, names, authuser))
        stream_listing(tree.root_name, tree.files)                     # Select Posts shows them now
    return tree


def _file_from_entry(it: Dict[str, str], link: DriveLink, rel: Tuple[str, ...], names: NameBook,
                     authuser: Optional[int]) -> CloudFile:
    name = it["name"] or link.id
    if link.kind == "doc":
        ext = "." + DOC_EXPORT.get(link.doc_kind, "pdf")
        if not name.lower().endswith(ext):
            name += ext
        url = doc_export_url(link.doc_kind, link.id)
    else:
        url = file_download_url(link.id, link.resource_key, authuser)
    return CloudFile(id=link.id, name=names.claim(rel, name, f"gdrive_{link.id}"), rel_parts=rel, url=url,
                     mtime=_parse_modified(it.get("modified", "")),
                     meta={"doc_kind": link.doc_kind, "resource_key": link.resource_key,
                           "thumb": f"https://drive.google.com/thumbnail?id={link.id}&sz=w480"})
