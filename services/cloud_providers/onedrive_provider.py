"""OneDrive / SharePoint provider — shared files and folders (every sub-folder, rebuilt on disk).

No account needed for links shared with "anyone": personal links use OneDrive's anonymous guest
access, business links the cookies SharePoint sets when the link is opened. Files are checked by
size and SHA-1/SHA-256 when OneDrive provides them, resume after interruptions, and expired
download links are refreshed automatically. Throttling (429/503 + Retry-After) is honoured.
"""

from __future__ import annotations

import datetime as _dt
from collections import deque
from threading import Event
from typing import Any, Callable, Deque, Dict, Optional, Sequence, Tuple

from core.logger import logger
from services.cloud_providers.base import CloudProvider
from services.cloud_providers.common.errors import (
    AUTH_REQUIRED,
    CANCELLED,
    FORBIDDEN,
    NOT_FOUND,
    CloudError,
)
from services.cloud_providers.common.http import stream_to_file
from services.cloud_providers.common.link_runner import download_listed_link
from services.cloud_providers.common.password_prompt import report_password_worked
from services.cloud_providers.common.selection import stream_listing
from services.cloud_providers.common.tree import CloudFile, CloudTree, FileJob, NameBook
from services.cloud_providers.onedrive_api import (
    LABEL,
    PROVIDER,
    OneDriveClient,
    download_url_of,
    hash_of,
    is_onedrive_url,
    link_kind,
    pacer,
)

_WORKERS = 4
_MAX_DEPTH = 64


def _iso(value: Any) -> Optional[float]:
    s = str(value or "").strip()
    if not s:
        return None
    try:
        return _dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _file_from(item: Dict[str, Any], rel: Tuple[str, ...], names: NameBook) -> CloudFile:
    alg, value = hash_of(item)
    return CloudFile(id=str(item.get("id") or ""), name=names.claim(rel, str(item.get("name") or "file"), "file"),
                     rel_parts=rel, size=int(item.get("size") or 0), hash_alg=alg, hash_value=value,
                     url=download_url_of(item), mtime=_iso(item.get("lastModifiedDateTime")),
                     meta={"item": {"id": item.get("id"), "name": item.get("name"),
                                    "parentReference": item.get("parentReference") or {}}})


def list_onedrive(client: OneDriveClient, cancel_event: Optional[Event] = None) -> CloudTree:
    root = client.root_item(cancel_event)
    names = NameBook()
    if "folder" not in root:
        f = _file_from(root, (), names)
        return CloudTree(root_id=f.id, root_name=f.name, is_file=True, files=[f])
    tree = CloudTree(root_id=str(root.get("id") or ""), root_name=str(root.get("name") or "OneDrive folder"))
    queue: Deque[Tuple[Dict[str, Any], Tuple[str, ...], int]] = deque([(root, (), 0)])
    while queue:
        if cancel_event is not None and cancel_event.is_set():
            raise CloudError("cancelled", kind=CANCELLED)
        folder, rel, depth = queue.popleft()
        for child in client.children(folder, cancel_event):
            name = str(child.get("name") or "")
            if "folder" in child:
                if depth + 1 > _MAX_DEPTH:
                    tree.skipped_folders += 1
                    continue
                sub_rel = rel + (names.claim(rel, name or "folder", "folder"),)
                tree.folders.append(sub_rel)
                try:
                    queue.append((client.item_children_container(child, cancel_event), sub_rel, depth + 1))
                except CloudError as e:
                    if e.kind == CANCELLED:
                        raise
                    logger.warning(f"[OneDrive] couldn't open folder '{'/'.join(sub_rel)}': {e}", category="cloud")
                    tree.skipped_folders += 1
                continue
            if "file" not in child:              # OneNote notebooks, packages…: nothing to download
                tree.unavailable += 1
                logger.info(f"[OneDrive] '{name}' isn't a downloadable file (skipped)", category="cloud")
                continue
            tree.files.append(_file_from(child, rel, names))
        stream_listing(tree.root_name, tree.files)                     # Select Posts shows them now
    return tree


def _listed(client: OneDriveClient, cancel_event: Optional[Event], log_func: Callable[[str], None]) -> CloudTree:
    tree = list_onedrive(client, cancel_event)
    if client.used_password:
        log_func(f"   [{LABEL}] 🔓 Unlocked a password-protected link.")
        report_password_worked(client.used_password)
    return tree


def download_onedrive_link(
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
    """Download a OneDrive / SharePoint shared file or folder. True when everything is on disk."""
    kind, tenant = link_kind(url)
    if not kind:
        log_func(f"   [{LABEL}] ❌ Not a OneDrive or SharePoint sharing link: {url}")
        return False
    client = OneDriveClient(url, passwords=list(passwords or []))
    log_func(f"   [{LABEL}] Reading {'SharePoint (' + tenant + ')' if kind == 'business' else 'OneDrive'} shared link…")

    def _worker(job: FileJob, on_progress) -> str:
        f = job.file
        src = f.url
        for attempt in range(2):
            if not src:
                fresh = client.refresh_item(f.meta.get("item") or {}, cancel_event)
                src = download_url_of(fresh)
                if not src:
                    raise CloudError(f"OneDrive won't hand out a download for '{f.name}'", kind=FORBIDDEN)
            try:
                return stream_to_file(client.session, src, job.dest, label=LABEL, size=f.size, hash_alg=f.hash_alg,
                                      hash_value=f.hash_value, pacer=pacer, cancel_event=cancel_event,
                                      pause_event=pause_event, on_progress=on_progress, mtime=f.mtime)
            except CloudError as e:
                # pre-authorised download links expire after about an hour: get a fresh one once
                if attempt == 0 and e.kind in (AUTH_REQUIRED, FORBIDDEN, NOT_FOUND) and f.meta.get("item"):
                    logger.debug(f"[OneDrive] download link for '{f.name}' expired — refreshing", category="cloud")
                    src = ""
                    continue
                raise
        raise CloudError(f"OneDrive refused '{f.name}'")

    return download_listed_link(
        provider=PROVIDER, label=LABEL, url=url, target_folder=target_folder,
        list_tree=lambda: _listed(client, cancel_event, log_func), worker=_worker, fallback_name="onedrive_share",
        log_func=log_func, progress_callback=progress_callback, cancel_event=cancel_event,
        max_workers=min(max(1, int(max_workers or 1)), _WORKERS), skip_words=skip_words, options=options,
        precheck_scope="ip")


class OneDriveCloudProvider(CloudProvider):
    name = PROVIDER
    platform = "onedrive"
    display_name = "OneDrive"
    url_patterns = (
        r'https?://(?:www\.)?1drv\.ms/[a-zA-Z]/[^\s"\'<>]+',
        r'https?://(?:www\.)?onedrive\.live\.com/[^\s"\'<>]*(?:resid|cid|id|redir)[^\s"\'<>]*',
        r'https?://[a-z0-9-]+(?:-my)?\.sharepoint\.com/:[a-z]:/[^\s"\'<>]+',
    )

    def can_handle(self, url: str) -> bool:
        return is_onedrive_url(url)

    def download(self, url: str, target_folder: str, log_func: Callable[[str], None] = print,
                 progress_callback: Optional[Callable[..., None]] = None, cancel_event: Optional[Event] = None,
                 pause_event: Optional[Event] = None, **kwargs: Any) -> bool:
        return bool(download_onedrive_link(
            url, target_folder, log_func=log_func, progress_callback=progress_callback, cancel_event=cancel_event,
            pause_event=pause_event, skip_words=kwargs.get("skip_words"), options=kwargs.get("options"),
            max_workers=kwargs.get("max_workers", _WORKERS), passwords=kwargs.get("passwords")))

    def probe(self, url: str) -> str:
        try:
            OneDriveClient(url).root_item()
            return "alive"
        except CloudError as e:
            return "dead" if e.kind == NOT_FOUND else "unknown"
        except Exception:
            return "unknown"
