"""Dropbox provider — shared files and shared folders (every sub-folder, rebuilt on disk), no account.

* Folders are listed through Dropbox's own shared-link listing, so the folder tree is rebuilt file
  by file: files already downloaded are skipped, interrupted files resume, filters apply per file.
* If Dropbox ever refuses the listing, the whole folder is fetched as one ZIP (?dl=1) and unpacked
  in place instead (safe names, nothing written outside the folder, existing files kept).
* A shared link that used up its daily traffic ("temporarily disabled") waits in the quota list
  and resumes later by itself.
"""

from __future__ import annotations

import os
from collections import deque
from threading import Event
from typing import Any, Callable, Deque, Optional, Sequence, Tuple

from core.logger import logger
from services.cloud_providers.base import CloudProvider, _safe_name
from services.cloud_providers.common.errors import (
    CANCELLED,
    PASSWORD,
    NOT_FOUND,
    CloudError,
    CloudQuotaExceeded,
)
from services.cloud_providers.common.http import filename_from_disposition, stream_to_file
from services.cloud_providers.common.link_runner import check_parked, download_listed_link, record_quota
from services.cloud_providers.common.password_prompt import report_password_needed, report_password_worked
from services.cloud_providers.common.selection import preview_failed
from services.cloud_providers.common.selection import stream_listing
from services.cloud_providers.common.tree import CloudFile, CloudTree, FileJob, NameBook
from services.cloud_providers.dropbox_api import (
    LABEL,
    PROVIDER,
    DropboxClient,
    DropboxLink,
    classify_dropbox_page,
    is_dropbox_url,
    pacer,
    parse_dropbox_url,
    subfolder_token,
    with_dl,
)

_WORKERS = 4
_MAX_DEPTH = 64
_MAX_PAGES = 2000


def _list_folder(client: DropboxClient, link: DropboxLink, cancel_event: Optional[Event]) -> CloudTree:
    names = NameBook()
    first = client.list_page(link, page_url=link.url, cancel_event=cancel_event)
    folder = first.get("folder") or {}
    tree = CloudTree(root_id=link.link_key, root_name=str(folder.get("filename") or f"dropbox_{link.link_key}"))
    if first.get("takedown_request_type"):
        tree.error = "Dropbox removed this shared folder after a takedown request."
        return tree
    queue: Deque[Tuple[DropboxLink, Tuple[str, ...], int, dict]] = deque([(link, (), 0, first)])
    pages = 0
    while queue:
        token, rel, depth, data = queue.popleft()
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise CloudError("cancelled", kind=CANCELLED)
            pages += 1
            for idx, e in enumerate(data.get("entries") or []):
                name = str(e.get("filename") or "")
                if e.get("is_dir"):
                    sub_tok = subfolder_token(token, data, idx, name)
                    if sub_tok is None or depth + 1 > _MAX_DEPTH:
                        tree.skipped_folders += 1
                        continue
                    sub_rel = rel + (names.claim(rel, name or "folder", "folder"),)
                    tree.folders.append(sub_rel)
                    try:
                        sub_data = client.list_page(sub_tok, cancel_event=cancel_event)
                    except CloudError as err:
                        if err.kind == CANCELLED:
                            raise
                        logger.warning(f"[Dropbox] couldn't open folder '{'/'.join(sub_rel)}': {err}", category="cloud")
                        tree.skipped_folders += 1
                        continue
                    queue.append((sub_tok, sub_rel, depth + 1, sub_data))
                    continue
                href = str(e.get("href") or "")
                if not href:
                    tree.unavailable += 1
                    continue
                tmpl = str(e.get("thumbnail_url_tmpl") or "")
                thumb = tmpl.replace("{size}", "w480h360").replace("{size_mode}", "2") if tmpl.startswith("http") else ""
                tree.files.append(CloudFile(id=str(e.get("file_id") or href), name=names.claim(rel, name, "file"),
                                            rel_parts=rel, size=int(e.get("bytes") or 0), url=with_dl(href),
                                            mtime=float(e["ts"]) if e.get("ts") else None, meta={"thumb": thumb}))
            voucher = data.get("next_request_voucher") if data.get("has_more_entries") else ""
            if not voucher or pages > _MAX_PAGES:
                break
            data = client.list_page(token, str(voucher), cancel_event=cancel_event)
        stream_listing(tree.root_name, tree.files)                     # Select Posts shows them now
    return tree


def _single_file(link: DropboxLink) -> CloudTree:
    f = CloudFile(id=link.link_key, name=f"dropbox_{link.link_key}", url=with_dl(link.url),
                  meta={"name_from_response": True})
    return CloudTree(root_id=link.link_key, root_name=f.name, is_file=True, files=[f])


def _download_folder_zip(client: DropboxClient, link: DropboxLink, target_folder: str, *, log_func, progress_callback,
                         cancel_event, pause_event) -> bool:
    """Fallback: the whole folder as Dropbox's ZIP, unpacked in place (existing files are kept)."""
    from services.cloud_providers.gofile_provider import extract_zip_safely
    zip_path = os.path.join(target_folder, f".dropbox_{link.link_key}.zip")
    log_func(f"   [{LABEL}] Downloading the whole folder as one ZIP…")
    root_name = {"name": ""}

    def _dest(resp) -> str:
        root_name["name"] = os.path.splitext(filename_from_disposition(resp.headers.get("Content-Disposition")))[0]
        return zip_path

    def _classify(r) -> None:
        if r.status_code in (404, 429, 509) or (r.status_code >= 400 and "html" in (r.headers.get("Content-Type") or "")):
            raise classify_dropbox_page(r.raw.read(65536, decode_content=True).decode("utf-8", "replace"),
                                        r.status_code, link.link_key)

    def _prog(d: int, t: int) -> None:
        if progress_callback:
            progress_callback("folder.zip", d, t, 1, 1)

    status = stream_to_file(client.session, with_dl(link.url), _dest, label=LABEL, pacer=pacer, classify=_classify,
                            cancel_event=cancel_event, pause_event=pause_event, on_progress=_prog, max_attempts=3)
    if status != "done":
        return False
    save_root = os.path.join(target_folder, _safe_name(root_name["name"], f"dropbox_{link.link_key}"))
    try:
        written = extract_zip_safely(zip_path, save_root, root_name["name"], cancel_event)
    finally:
        try:
            os.remove(zip_path)
        except OSError:
            pass
    log_func(f"   [{LABEL}] ✅ Unpacked {written} file(s) into '{os.path.basename(save_root)}'.")
    return True


def download_dropbox_link(
    url: str,
    target_folder: str,
    log_func: Callable[[str], None] = print,
    progress_callback: Optional[Callable[..., None]] = None,
    cancel_event: Optional[Event] = None,
    pause_event: Optional[Event] = None,
    skip_words: Any = None,
    options: Any = None,
    max_workers: int = _WORKERS,
    passwords: Optional[Sequence[str]] = None,
) -> bool:
    """Download a Dropbox shared file or folder. True when everything is on disk; raises
    CloudQuotaExceeded when the link is temporarily disabled for traffic (it waits and resumes)."""
    link = parse_dropbox_url(url)
    if link is None:
        log_func(f"   [{LABEL}] ❌ Not a Dropbox shared file or folder link: {url}")
        return False
    client = DropboxClient()
    scope = f"link:{link.link_key}"
    check_parked(PROVIDER, scope)
    log_func(f"   [{LABEL}] Reading shared {link.kind} '{link.link_key}'…")
    # Open the link in this session first: a password-protected one is signed into here
    try:
        used_pw = client.open_link(link, list(passwords or []), cancel_event)
    except CloudError as e:
        if e.kind == CANCELLED:
            return False
        from services.cloud_providers.common.link_runner import describe_error
        log_func(f"   [{LABEL}] ❌ {describe_error(e)}")
        preview_failed(str(e))
        if e.kind == PASSWORD:
            report_password_needed(PROVIDER, "This Dropbox link is password-protected.",
                                   wrong=any(p for p in (passwords or [])))
        return False
    if used_pw:
        log_func(f"   [{LABEL}] 🔓 Unlocked a password-protected link.")
        report_password_worked(used_pw)

    if link.kind == "folder":
        try:
            tree = _list_folder(client, link, cancel_event)
        except CloudQuotaExceeded as q:
            record_quota(q)
            raise
        except CloudError as e:
            if e.kind == CANCELLED:
                return False
            # The listing refused (or changed): the folder ZIP still rebuilds the whole tree
            logger.warning(f"[Dropbox] folder listing failed ({e}); using the folder ZIP instead", category="cloud")
            try:
                return _download_folder_zip(client, link, target_folder, log_func=log_func,
                                            progress_callback=progress_callback, cancel_event=cancel_event,
                                            pause_event=pause_event)
            except CloudQuotaExceeded as q:
                record_quota(q)
                log_func(f"   [{LABEL}] ⏳ {q.reason} — the link will resume in about {q.describe_wait()}.")
                raise
            except CloudError as e2:
                from services.cloud_providers.common.link_runner import describe_error
                log_func(f"   [{LABEL}] ❌ {describe_error(e2)}")
                return False

        def _list() -> CloudTree:
            return tree
    else:
        def _list() -> CloudTree:
            return _single_file(link)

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
            if r.status_code in (404, 429, 509) or (r.status_code >= 400 and "html" in (r.headers.get("Content-Type") or "")):
                raise classify_dropbox_page(r.raw.read(65536, decode_content=True).decode("utf-8", "replace"),
                                            r.status_code, link.link_key)

        def _classify_html(text: str, r) -> None:
            raise classify_dropbox_page(text, r.status_code, link.link_key)

        return stream_to_file(client.session, f.url, _dest if f.meta.get("name_from_response") else job.dest,
                              label=LABEL, size=f.size, pacer=pacer, classify=_classify, classify_html=_classify_html,
                              cancel_event=cancel_event, pause_event=pause_event, on_progress=on_progress,
                              mtime=f.mtime)

    return download_listed_link(
        provider=PROVIDER, label=LABEL, url=url, target_folder=target_folder, list_tree=_list, worker=_worker,
        fallback_name=f"dropbox_{link.link_key}", log_func=log_func, progress_callback=progress_callback,
        cancel_event=cancel_event, max_workers=min(max(1, int(max_workers or 1)), _WORKERS), skip_words=skip_words,
        options=options, precheck_scope=scope, scope_of=lambda job: scope)


class DropboxCloudProvider(CloudProvider):
    """Plug-and-play provider for Dropbox shared links."""

    name = PROVIDER
    platform = "dropbox"
    display_name = "Dropbox"

    def can_handle(self, url: str) -> bool:
        return is_dropbox_url(url) and parse_dropbox_url(url) is not None

    def download(self, url: str, target_folder: str, log_func: Callable[[str], None] = print,
                 progress_callback: Optional[Callable[..., None]] = None, cancel_event: Optional[Event] = None,
                 pause_event: Optional[Event] = None, **kwargs: Any) -> bool:
        return bool(download_dropbox_link(
            url, target_folder, log_func=log_func, progress_callback=progress_callback, cancel_event=cancel_event,
            pause_event=pause_event, skip_words=kwargs.get("skip_words"), options=kwargs.get("options"),
            max_workers=kwargs.get("max_workers", _WORKERS), passwords=kwargs.get("passwords")))

    def probe(self, url: str) -> str:
        link = parse_dropbox_url(url)
        if link is None:
            return "unknown"
        client = DropboxClient()
        try:
            if link.kind == "folder":
                client.list_page(link, page_url=link.url)
                return "alive"
            with client.session.get(with_dl(link.url), stream=True, timeout=(15, 30)) as r:
                return "dead" if r.status_code == 404 else ("alive" if r.status_code < 400 else "unknown")
        except CloudQuotaExceeded:
            return "alive"
        except CloudError as e:
            return "dead" if e.kind == NOT_FOUND else "unknown"
        except Exception:
            return "unknown"
