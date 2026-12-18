"""
Google Drive provider — public files, folders (every sub-folder, rebuilt on disk) and Google Docs.

* No API key and no 50-file limit: folders are read from Drive's embeddable folder view.
* Files resume after interruptions; the large-file "can't scan for viruses" page is confirmed.
* Google's per-file download quota ("too many users have downloaded this file") parks only that
  file: the rest of the folder keeps going and the link resumes later by itself.
* Google Docs / Sheets / Slides / Drawings are saved as .docx / .xlsx / .pptx / .png.
* A signed-in Google account (Settings → Accounts) is used for files shared only with that account.
"""

from __future__ import annotations

import os
from threading import Event
from typing import Any, Callable, Optional

from core.logger import logger
from services.cloud_providers.base import CloudProvider, _safe_name
from services.cloud_providers.common.errors import (
    CANCELLED,
    NOT_FOUND,
    CloudError,
)
from services.cloud_providers.common.http import filename_from_disposition, stream_to_file
from services.cloud_providers.common.link_runner import download_listed_link
from services.cloud_providers.common.tree import CloudFile, CloudTree, FileJob
from services.cloud_providers.gdrive_api import (
    LABEL,
    PROVIDER,
    DriveLink,
    NeedConfirm,
    classify_drive_page,
    doc_export_url,
    drive_cookies,
    file_download_url,
    is_gdrive_url,
    list_folder_tree,
    new_drive_session,
    pacer,
    parse_gdrive_url,
)

try:                                    # kept importable for older code; no longer used for downloads
    import gdown  # noqa: F401
except ImportError:                     # pragma: no cover
    gdown = None
GDRIVE_AVAILABLE = True
_WORKERS = 3


class _DevNull:
    """Kept for older imports."""

    def write(self, *args, **kwargs):
        pass

    def flush(self, *args, **kwargs):
        pass

    def isatty(self):
        return False


class _suppress_gdown_output:
    """Kept for older imports (gdown is no longer used)."""

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def _is_quota_error_file(path: str) -> bool:
    """True when a saved file is actually Google's HTML quota page (older downloads)."""
    try:
        if os.path.getsize(path) > 200_000:
            return False
        with open(path, "rb") as fh:
            head = fh.read(8192)
        return b"<html" in head.lower() and (b"Quota exceeded" in head or b"Too many users" in head)
    except OSError:
        return False


def _gdrive_resolve_filename(file_id: str, fallback: str = "gdrive_file") -> str:
    """Kept for older imports: the file name Google reports, without downloading the body."""
    try:
        sess = new_drive_session()
        with sess.get(file_download_url(file_id), stream=True, timeout=(15, 30)) as r:
            return filename_from_disposition(r.headers.get("Content-Disposition")) or fallback
    except Exception:
        return fallback


def _single_tree(link: DriveLink) -> CloudTree:
    url = doc_export_url(link.doc_kind, link.id) if link.kind == "doc" else file_download_url(link.id, link.resource_key)
    f = CloudFile(id=link.id, name=f"gdrive_{link.id}", url=url, meta={"name_from_response": True})
    return CloudTree(root_id=link.id, root_name=f.name, is_file=True, files=[f])


def download_gdrive_link(
    url: str,
    target_folder: str,
    log_func: Callable[[str], None] = print,
    progress_callback: Optional[Callable[..., None]] = None,
    cancel_event: Optional[Event] = None,
    pause_event: Optional[Event] = None,
    skip_words: Any = None,
    options: Any = None,
    max_workers: int = _WORKERS,
    cookie_header: Optional[str] = None,
) -> bool:
    """Download a Google Drive file, folder (recursively) or Google Doc. True when everything is
    on disk; raises CloudQuotaExceeded when files wait for Google's download quota."""
    link = parse_gdrive_url(url)
    if link is None:
        log_func(f"   [{LABEL}] ❌ Not a Google Drive file, folder or document link: {url}")
        return False
    sess = new_drive_session(cookie_header)
    signed_in = bool(drive_cookies() if cookie_header is None else cookie_header)
    log_func(f"   [{LABEL}] Reading {link.kind} '{link.id}'{' (signed in)' if signed_in else ''}…")

    def _list() -> CloudTree:
        if link.kind == "folder":
            return list_folder_tree(sess, link, cancel_event)
        if link.kind == "ambiguous":
            try:
                return list_folder_tree(sess, DriveLink("folder", link.id, link.resource_key), cancel_event)
            except CloudError as e:
                if e.kind not in (NOT_FOUND,):
                    raise
        return _single_tree(link)

    def _worker(job: FileJob, on_progress) -> str:
        f = job.file
        target = os.path.dirname(job.dest)

        def _dest(resp) -> str:
            raw = filename_from_disposition(resp.headers.get("Content-Disposition")) or f.name
            path = os.path.join(target, _safe_name(raw, f.name))
            size = int(resp.headers.get("Content-Length") or 0)
            if os.path.isfile(path) and size and os.path.getsize(path) == size and resp.status_code == 200:
                log_func(f"   [{LABEL}] '{os.path.basename(path)}' is already downloaded.")
                return ""
            f.name = os.path.basename(path)
            return path

        def _classify(r) -> None:
            if r.status_code in (403, 404) and "text/html" in (r.headers.get("Content-Type") or "").lower():
                raise classify_drive_page(r.raw.read(65536, decode_content=True).decode("utf-8", "replace"), f.id)

        def _classify_html(text: str, r) -> None:
            raise classify_drive_page(text, f.id)

        src = f.url
        for _ in range(3):
            try:
                return stream_to_file(sess, src, _dest if f.meta.get("name_from_response") else job.dest, label=LABEL,
                                      pacer=pacer, classify=_classify, classify_html=_classify_html,
                                      cancel_event=cancel_event, pause_event=pause_event, on_progress=on_progress,
                                      mtime=f.mtime)
            except NeedConfirm as nc:
                logger.debug(f"[Google Drive] confirming large-file download of {f.id}", category="cloud")
                src = nc.url
        raise CloudError("Google Drive kept asking to confirm the download")

    return download_listed_link(
        provider=PROVIDER, label=LABEL, url=url, target_folder=target_folder, list_tree=_list, worker=_worker,
        fallback_name=f"gdrive_{link.id}", log_func=log_func, progress_callback=progress_callback,
        cancel_event=cancel_event, max_workers=min(max(1, int(max_workers or 1)), _WORKERS),
        skip_words=skip_words, options=options, precheck_scope=f"file:{link.id}",
        scope_of=lambda job: f"file:{job.file.id}",
    )


def probe_gdrive_link(url: str) -> str:
    """Link health for the Link Vault: 'alive', 'dead' or 'unknown'."""
    link = parse_gdrive_url(url)
    if link is None:
        return "unknown"
    sess = new_drive_session()
    try:
        if link.kind in ("folder", "ambiguous"):
            from services.cloud_providers.gdrive_api import _fetch_folder_page
            try:
                _fetch_folder_page(sess, link.id, link.resource_key, None)
                return "alive"
            except CloudError as e:
                if link.kind == "folder":
                    return "dead" if e.kind == NOT_FOUND else "unknown"
        page = f"https://drive.google.com/file/d/{link.id}/view" if link.kind != "doc" else doc_export_url(link.doc_kind, link.id)
        with sess.get(page, stream=True, timeout=(15, 30)) as r:
            if r.status_code == 404:
                return "dead"
            return "alive" if r.status_code < 400 else "unknown"
    except CloudError as e:
        return "unknown" if e.kind != CANCELLED else "unknown"
    except Exception:
        return "unknown"


class GDriveCloudProvider(CloudProvider):
    """Plug-and-play provider for Google Drive links."""

    name = PROVIDER
    platform = "gdrive"
    display_name = "Google Drive"

    def can_handle(self, url: str) -> bool:
        return is_gdrive_url(url) and parse_gdrive_url(url) is not None

    def download(self, url: str, target_folder: str, log_func: Callable[[str], None] = print,
                 progress_callback: Optional[Callable[..., None]] = None, cancel_event: Optional[Event] = None,
                 pause_event: Optional[Event] = None, **kwargs: Any) -> bool:
        return bool(download_gdrive_link(
            url, target_folder, log_func=log_func, progress_callback=progress_callback, cancel_event=cancel_event,
            pause_event=pause_event, skip_words=kwargs.get("skip_words"), options=kwargs.get("options"),
            max_workers=kwargs.get("max_workers", _WORKERS)))

    def probe(self, url: str) -> str:
        return probe_gdrive_link(url)
