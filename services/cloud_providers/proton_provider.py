"""Proton Drive provider — public share links (files and whole folder trees), decrypted on this PC.

Everything on Proton Drive is end-to-end encrypted: the link's password (after the # in the URL,
plus a custom password if the owner set one — the post's passwords are tried) opens the share, and
every file name and block is decrypted locally. Each block is checked against Proton's SHA-256
before it is decrypted.
"""

from __future__ import annotations

import base64
import hashlib
import os
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import time

from threading import Event
from typing import Any, Callable, List, Optional, Sequence, Tuple

import requests

from core.bandwidth_limiter import bandwidth_limiter
from core.logger import logger
from services.cloud_providers.base import CloudProvider, _active_cloud_lock, _active_cloud_resps
from services.cloud_providers.common.errors import (
    CANCELLED,
    NOT_FOUND,
    PASSWORD,
    CloudError,
)
from services.cloud_providers.common.link_runner import download_listed_link
from services.cloud_providers.common.tree import CloudFile, CloudTree, FileJob, NameBook
from services.cloud_providers.common.password_prompt import report_password_worked
from services.cloud_providers.common.selection import stream_listing
from services.cloud_providers.proton_api import (
    GENERATED_PASSWORD_LEN,
    LABEL,
    PROVIDER,
    Node,
    ProtonPublicClient,
    file_size_of,
    parse_proton_url,
    password_candidates,
)
from services.cloud_providers.proton_pgp import PGPError, decrypt_message, session_key_from_packet

_WORKERS = 3
_LIST_WORKERS = 4
_MAX_DEPTH = 64


def _open_link(token: str, fragment: str, passwords: Sequence[str], cancel_event: Optional[Event]) -> ProtonPublicClient:
    probe = ProtonPublicClient(token)
    info = probe.info(cancel_event)
    flags = int(info.get("Flags") or 0)
    candidates = password_candidates(fragment, flags, passwords)
    if not candidates:
        raise CloudError("This Proton Drive link needs its custom password, and none was found next to the link.",
                         kind=PASSWORD)
    last: Optional[CloudError] = None
    for i, pw in enumerate(candidates):
        client = ProtonPublicClient(token)
        try:
            client.open(pw, info if i == 0 else client.info(cancel_event), cancel_event)
            # Which of the given (custom) passwords did it — the app saves it for next time
            report_password_worked(next((p for p in passwords if p and pw in (p, fragment[:GENERATED_PASSWORD_LEN] + p)), ""))
            return client
        except CloudError as e:
            if e.kind != PASSWORD:
                raise
            last = e
    raise last or CloudError("Proton Drive refused the link password.", kind=PASSWORD)


def _file_from(node: Node, rel: Tuple[str, ...], names: NameBook) -> Optional[CloudFile]:
    f = node.raw.get("File") or {}
    rev = f.get("ActiveRevision") or {}
    if not rev.get("RevisionID") or not f.get("ContentKeyPacket"):
        return None
    return CloudFile(id=node.link_id, name=names.claim(rel, node.name or node.link_id, "file"), rel_parts=rel,
                     size=file_size_of(node),
                     mtime=float(rev.get("CreateTime")) if rev.get("CreateTime") else None,
                     meta={"volume": node.volume_id, "revision": str(rev["RevisionID"]),
                           "content_key": f["ContentKeyPacket"], "keys": node.keys})


def list_proton(client: ProtonPublicClient, cancel_event: Optional[Event] = None) -> CloudTree:
    vol, root_id = str(client.share.get("VolumeID") or ""), str(client.share.get("LinkID") or "")
    roots = client.nodes(vol, [root_id], client.share_keys, cancel_event)
    if not roots:
        raise CloudError("Proton Drive's shared item couldn't be opened.", kind=NOT_FOUND)
    root = roots[0]
    names = NameBook()
    if not root.is_folder:
        f = _file_from(root, (), names)
        tree = CloudTree(root_id=root.link_id, root_name=root.name, is_file=True, files=[f] if f else [])
        tree.unavailable = 0 if f else 1
        return tree
    tree = CloudTree(root_id=root.link_id, root_name=root.name or "Proton Drive share")

    def _read(folder: Node) -> Tuple[int, List[Node]]:
        ids = list(client.children_ids(vol, folder.link_id, cancel_event))
        return len(ids), client.nodes(vol, ids, folder.keys, cancel_event)

    # A few folders are read at once, and each one is handled as soon as it arrives (its subfolders
    # are queued right away), so files deep in the share show up early in Select Posts. A folder's
    # own children are named in one go, so the paths don't depend on which answer came first.
    with ThreadPoolExecutor(max_workers=_LIST_WORKERS, thread_name_prefix="ProtonList") as pool:
        running = {pool.submit(_read, root): (root, (), 0)}
        while running:
            if cancel_event is not None and cancel_event.is_set():
                for fut in running:
                    fut.cancel()
                raise CloudError("cancelled", kind=CANCELLED)
            done, _ = wait(list(running), timeout=0.5, return_when=FIRST_COMPLETED)
            for fut in done:
                folder, rel, depth = running.pop(fut)
                n_ids, children = fut.result()
                tree.unavailable += max(0, n_ids - len(children))       # items that couldn't be decrypted
                for node in children:
                    if node.is_folder:
                        if depth + 1 > _MAX_DEPTH:
                            tree.skipped_folders += 1
                            continue
                        sub_rel = rel + (names.claim(rel, node.name or "folder", "folder"),)
                        tree.folders.append(sub_rel)
                        running[pool.submit(_read, node)] = (node, sub_rel, depth + 1)
                        continue
                    f = _file_from(node, rel, names)
                    if f is None:
                        tree.unavailable += 1
                    else:
                        tree.files.append(f)
                stream_listing(tree.root_name, tree.files)                # Select Posts shows them now
    return tree


def _download_blocks(client: ProtonPublicClient, f: CloudFile, dest: str, on_progress, cancel_event, pause_event) -> str:
    try:
        session_key = session_key_from_packet(f.meta["content_key"], f.meta["keys"])
    except PGPError as e:
        raise CloudError(f"couldn't decrypt the file key ({e})")
    part = dest + ".part"
    done = 0
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    with open(part, "wb") as out:
        for block in client.blocks(f.meta["volume"], f.id, f.meta["revision"], cancel_event):
            if cancel_event is not None and cancel_event.is_set():
                return "cancelled"
            while pause_event is not None and pause_event.is_set():
                if cancel_event is not None and cancel_event.is_set():
                    return "cancelled"
                time.sleep(0.3)
            url = str(block.get("BareURL") or block.get("URL") or "")
            data = b""
            for attempt in range(1, 5):
                try:
                    with client.session.get(url, headers={"pm-storage-token": str(block.get("Token") or "")},
                                            stream=True, timeout=(20, 120)) as r:
                        with _active_cloud_lock:
                            _active_cloud_resps.add(r)
                        try:
                            if r.status_code >= 400:
                                raise CloudError(f"block {block.get('Index')} refused (HTTP {r.status_code})")
                            chunks = []
                            for chunk in r.iter_content(256 * 1024):
                                if cancel_event is not None and cancel_event.is_set():
                                    return "cancelled"
                                if not bandwidth_limiter.wait_for(len(chunk), cancel_event, pause_event):
                                    return "cancelled"
                                chunks.append(chunk)
                            data = b"".join(chunks)
                        finally:
                            with _active_cloud_lock:
                                _active_cloud_resps.discard(r)
                    want = str(block.get("Hash") or "")
                    if want and base64.b64encode(hashlib.sha256(data).digest()).decode() != want:
                        raise CloudError(f"block {block.get('Index')} failed its checksum")
                    break
                except (requests.RequestException, CloudError) as e:
                    if attempt == 4:
                        raise CloudError(f"couldn't download block {block.get('Index')}: {e}")
                    time.sleep(2.0 * attempt)
            try:
                plain = decrypt_message(data, session_key=session_key)
            except PGPError as e:
                raise CloudError(f"block {block.get('Index')} couldn't be decrypted ({e})")
            out.write(plain)
            done += len(plain)
            if on_progress:
                on_progress(done, f.size or done)
    os.replace(part, dest)
    if f.mtime:
        try:
            os.utime(dest, (f.mtime, f.mtime))
        except OSError:
            pass
    return "done"


def download_proton_link(
    url: str,
    target_folder: str,
    log_func: Callable[[str], None] = print,
    progress_callback: Optional[Callable[..., None]] = None,
    cancel_event: Optional[Event] = None,
    pause_event: Optional[Event] = None,
    skip_words: Any = None,
    options: Any = None,
    passwords: Optional[Sequence[str]] = None,
    max_workers: int = _WORKERS,
) -> bool:
    token, fragment = parse_proton_url(url)
    if not token:
        log_func(f"   [{LABEL}] ❌ Not a Proton Drive share link: {url}")
        return False
    log_func(f"   [{LABEL}] Opening encrypted share '{token}'…")
    holder: dict = {}

    def _list() -> CloudTree:
        client = _open_link(token, fragment, list(passwords or []), cancel_event)
        holder["client"] = client
        return list_proton(client, cancel_event)

    def _worker(job: FileJob, on_progress) -> str:
        return _download_blocks(holder["client"], job.file, job.dest, on_progress, cancel_event, pause_event)

    return download_listed_link(
        provider=PROVIDER, label=LABEL, url=url, target_folder=target_folder, list_tree=_list, worker=_worker,
        fallback_name=f"proton_{token}", log_func=log_func, progress_callback=progress_callback,
        cancel_event=cancel_event, max_workers=min(max(1, int(max_workers or 1)), _WORKERS),
        skip_words=skip_words, options=options, precheck_scope="ip")


class ProtonDriveCloudProvider(CloudProvider):
    name = PROVIDER
    platform = "proton"
    display_name = "Proton Drive"
    url_patterns = (r'https?://drive\.proton\.me/urls/[A-Za-z0-9]+(?:#[^\s"\'<>]+)?',)

    def can_handle(self, url: str) -> bool:
        return bool(parse_proton_url(url)[0])

    def download(self, url: str, target_folder: str, log_func: Callable[[str], None] = print,
                 progress_callback: Optional[Callable[..., None]] = None, cancel_event: Optional[Event] = None,
                 pause_event: Optional[Event] = None, **kwargs: Any) -> bool:
        return bool(download_proton_link(
            url, target_folder, log_func=log_func, progress_callback=progress_callback, cancel_event=cancel_event,
            pause_event=pause_event, skip_words=kwargs.get("skip_words"), options=kwargs.get("options"),
            passwords=kwargs.get("passwords"), max_workers=kwargs.get("max_workers", _WORKERS)))

    def probe(self, url: str) -> str:
        token, _ = parse_proton_url(url)
        if not token:
            return "unknown"
        try:
            ProtonPublicClient(token).info()
            return "alive"
        except CloudError as e:
            return "dead" if e.kind == NOT_FOUND else "unknown"
        except Exception:
            return "unknown"
