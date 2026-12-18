"""Pixeldrain provider: single files, lists (albums) and shared filesystem folders.

* Lists become a folder named after the list, files in list order.
* Shared folders (/d/…) are walked recursively and rebuilt on disk.
* Every file is SHA-256 checked when Pixeldrain gives the hash, and resumes after interruptions.
* Free downloads: the daily IP limits are read before starting; when they're used up (now or
  mid-run) the link waits in the quota waiting list and resumes on its own later.
"""

from __future__ import annotations

from collections import deque
from threading import Event
from typing import Any, Callable, Deque, List, Optional, Tuple

from core.logger import logger
from services.cloud_providers.base import CloudProvider
from services.cloud_providers.common.errors import (
    NOT_FOUND,
    CloudError,
    CloudQuotaExceeded,
    describe_duration,
)
from services.cloud_providers.common.http import stream_to_file
from services.cloud_providers.common.link_runner import download_listed_link
from services.cloud_providers.common.selection import stream_listing
from services.cloud_providers.common.tree import CloudFile, CloudTree, FileJob, NameBook
from services.cloud_providers.pixeldrain_api import (
    FREE_WORKERS,
    LABEL,
    PREMIUM_WORKERS,
    PROVIDER,
    PixeldrainAccount,
    PixeldrainClient,
    account_from_vault,
    error_for,
    error_from_response,
    file_download_url,
    free_limits_left,
    fs_download_url,
    is_pixeldrain_url,
    pacer,
    parse_pixeldrain_url,
)

_MAX_DEPTH = 64
_LIMIT_RECHECK_S = 3600


def _iso_ts(value: Any) -> Optional[float]:
    import datetime as _dt
    s = str(value or "").strip()
    if not s:
        return None
    try:
        return _dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _fmt_bytes(n: int) -> str:
    gb = n / 1e9
    return f"{gb:.2f} GB" if gb >= 1 else f"{n / 1e6:.0f} MB"


class _Listing:
    """Lists one Pixeldrain link into a CloudTree."""

    def __init__(self, client: PixeldrainClient, cancel_event: Optional[Event]):
        self.client = client
        self.cancel_event = cancel_event
        self.premium_transfer = False      # shared folders whose owner pays for downloads

    def _cancelled(self) -> bool:
        return self.cancel_event is not None and self.cancel_event.is_set()

    def file(self, file_id: str) -> CloudTree:
        info = self.client.file_info(file_id, cancel_event=self.cancel_event)
        avail = str(info.get("availability") or "").strip()
        if avail and not self.client.account.is_premium:
            raise error_for(avail, 403, str(info.get("availability_message") or ""), file_id)
        names = NameBook()
        f = CloudFile(id=file_id, name=names.claim((), str(info.get("name") or file_id), f"pixeldrain_{file_id}"),
                      size=int(info.get("size") or 0), hash_alg="sha256" if info.get("hash_sha256") else "",
                      hash_value=str(info.get("hash_sha256") or ""), url=file_download_url(file_id),
                      mtime=_iso_ts(info.get("date_upload")))
        return CloudTree(root_id=file_id, root_name=f.name, is_file=True, files=[f])

    def list(self, list_id: str) -> CloudTree:
        data = self.client.list_info(list_id, cancel_event=self.cancel_event)
        tree = CloudTree(root_id=list_id, root_name=str(data.get("title") or f"pixeldrain_list_{list_id}"))
        names = NameBook()
        for entry in data.get("files") or []:
            fid = str(entry.get("id") or "")
            if not fid:
                continue
            tree.files.append(CloudFile(
                id=fid, name=names.claim((), str(entry.get("name") or fid), f"pixeldrain_{fid}"),
                size=int(entry.get("size") or 0), url=file_download_url(fid), mtime=_iso_ts(entry.get("date_upload")),
                hash_alg="sha256" if entry.get("hash_sha256") else "", hash_value=str(entry.get("hash_sha256") or ""),
                meta={"thumb": f"https://pixeldrain.com/api/file/{fid}/thumbnail"}))
        return tree

    def filesystem(self, bucket_path: str) -> CloudTree:
        bucket = bucket_path.split("/", 1)[0]
        data = self.client.fs_stat(bucket_path, cancel_event=self.cancel_event)
        self.premium_transfer = bool((data.get("context") or {}).get("premium_transfer"))
        path = data.get("path") or []
        base = path[int(data.get("base_index") or 0)] if path else {}
        names = NameBook()
        if base.get("type") == "file":
            f = self._fs_file(bucket, base, (), names)
            tree = CloudTree(root_id=bucket_path, root_name=f.name if f else bucket, is_file=True,
                             files=[f] if f else [])
            tree.unavailable = 0 if f else 1
            return tree
        tree = CloudTree(root_id=bucket_path, root_name=str(base.get("name") or bucket))
        queue: Deque[Tuple[dict, Tuple[str, ...], int]] = deque([(data, (), 0)])
        while queue:
            if self._cancelled():
                raise CloudError("cancelled", kind="cancelled")
            stat, rel, depth = queue.popleft()
            for child in stat.get("children") or []:
                kind = child.get("type")
                if kind == "dir":
                    if depth + 1 > _MAX_DEPTH:
                        tree.skipped_folders += 1
                        continue
                    sub_rel = rel + (names.claim(rel, str(child.get("name") or "folder"), "folder"),)
                    tree.folders.append(sub_rel)
                    try:
                        sub = self.client.fs_stat(bucket + str(child.get("path") or ""), cancel_event=self.cancel_event)
                    except CloudError as e:
                        if e.kind == "cancelled":
                            raise
                        logger.warning(f"[Pixeldrain] couldn't open folder '{'/'.join(sub_rel)}': {e}", category="cloud")
                        tree.skipped_folders += 1
                        continue
                    queue.append((sub, sub_rel, depth + 1))
                elif kind == "file":
                    f = self._fs_file(bucket, child, rel, names)
                    if f is None:
                        tree.unavailable += 1
                    else:
                        tree.files.append(f)
            stream_listing(tree.root_name, tree.files)                 # Select Posts shows them now
        return tree

    def _fs_file(self, bucket: str, node: dict, rel: Tuple[str, ...], names: NameBook) -> Optional[CloudFile]:
        name = str(node.get("name") or "file")
        if node.get("abuse_type"):
            logger.warning(f"[Pixeldrain] '{name}' was removed after an abuse report ({node.get('abuse_type')}).",
                           category="cloud")
            return None
        node_path = str(node.get("path") or "/" + name)
        sha = str(node.get("sha256_sum") or "")
        return CloudFile(id=bucket + node_path, name=names.claim(rel, name, "file"), rel_parts=rel,
                         size=int(node.get("file_size") or 0), hash_alg="sha256" if sha else "", hash_value=sha,
                         url=fs_download_url(bucket + node_path), mtime=_iso_ts(node.get("modified")))


def download_pixeldrain_link(
    url: str,
    target_folder: str,
    log_func: Callable[[str], None] = print,
    progress_callback: Optional[Callable[..., None]] = None,
    cancel_event: Optional[Event] = None,
    pause_event: Optional[Event] = None,
    max_workers: int = 4,
    skip_words: Any = None,
    options: Any = None,
    account: Optional[PixeldrainAccount] = None,
) -> bool:
    """Download a Pixeldrain file, list or shared folder. True when everything is on disk;
    raises CloudQuotaExceeded when the free limits ran out (the queue parks the link)."""
    kind, ident = parse_pixeldrain_url(url)
    if not kind:
        log_func(f"   [{LABEL}] ❌ Not a Pixeldrain file, list or folder link: {url}")
        return False
    acc = account if account is not None else account_from_vault()
    client = PixeldrainClient(acc)
    listing = _Listing(client, cancel_event)
    who = f"your {acc.plan or 'Pixeldrain'} account" if acc.signed_in else "a guest connection"
    log_func(f"   [{LABEL}] Reading {kind} '{ident}' with {who}…")

    def _list() -> CloudTree:
        if kind == "file":
            return listing.file(ident)
        if kind == "list":
            return listing.list(ident)
        return listing.filesystem(ident)

    unlimited = acc.is_premium

    def _before_run(jobs: List[FileJob]) -> None:
        if unlimited or listing.premium_transfer:
            return
        try:
            limits = client.rate_limits(cancel_event=cancel_event)
        except CloudError as e:
            logger.debug(f"[Pixeldrain] couldn't read the free limits: {e}", category="cloud")
            return
        t_left, d_left = free_limits_left(limits)
        need = sum(j.file.size for j in jobs)
        if t_left <= 0 or d_left <= 0:
            raise CloudQuotaExceeded.after(PROVIDER, "ip", _LIMIT_RECHECK_S,
                                           "Pixeldrain's free daily limit for this connection is used up")
        if need > t_left or len(jobs) > d_left:
            log_func(f"   [{LABEL}] ⚠️ Only about {_fmt_bytes(max(0, t_left))} of free transfer is left today "
                     f"({_fmt_bytes(need)} needed): files past the limit will wait for it to reset.")
        if int(limits.get("speed_limit") or 0) > 0:
            log_func(f"   [{LABEL}] ⚠️ Pixeldrain is limiting free download speed right now.")
        if limits.get("server_overload"):
            log_func(f"   [{LABEL}] ⚠️ Pixeldrain reports heavy load; downloads may be slow.")

    def _worker(job: FileJob, on_progress) -> str:
        f = job.file
        referer = f"https://pixeldrain.com/u/{f.id}" if kind != "fs" else f"https://pixeldrain.com/d/{ident}"

        def _classify(r) -> None:
            if r.status_code >= 400 and "json" in (r.headers.get("Content-Type") or "").lower():
                raise error_from_response(r, f.id)

        return stream_to_file(client.session, f.url, job.dest, label=LABEL, size=f.size, hash_alg=f.hash_alg,
                              hash_value=f.hash_value, headers={"Referer": referer}, pacer=pacer, classify=_classify,
                              cancel_event=cancel_event, pause_event=pause_event, on_progress=on_progress,
                              mtime=f.mtime)

    workers = PREMIUM_WORKERS if unlimited else FREE_WORKERS
    return download_listed_link(
        provider=PROVIDER, label=LABEL, url=url, target_folder=target_folder, list_tree=_list, worker=_worker,
        fallback_name=f"pixeldrain_{ident.replace('/', '_')}", log_func=log_func, progress_callback=progress_callback,
        cancel_event=cancel_event, max_workers=min(max(1, int(max_workers or 1)), workers), skip_words=skip_words,
        options=options, precheck_scope="ip", before_run=_before_run,
        scope_of=lambda job: "ip",
    )


def check_pixeldrain_quota(scope: str = "ip") -> Optional[float]:
    """Seconds until free downloads should work again (0 = now); None when unknown."""
    if scope.startswith("file:"):
        return None
    acc = account_from_vault()
    if acc.is_premium:
        return 0.0
    try:
        limits = PixeldrainClient(acc).rate_limits(attempts=2)
    except CloudError:
        return None
    t_left, d_left = free_limits_left(limits)
    if t_left <= 0 or d_left <= 0:
        logger.info(f"[Pixeldrain] free limit still used up — checking again in "
                    f"{describe_duration(_LIMIT_RECHECK_S)}", category="cloud")
        return float(_LIMIT_RECHECK_S)
    return 0.0


def probe_pixeldrain_link(url: str) -> str:
    kind, ident = parse_pixeldrain_url(url)
    if not kind:
        return "unknown"
    client = PixeldrainClient(account_from_vault())
    try:
        if kind == "file":
            client.file_info(ident, attempts=2)
        elif kind == "list":
            client.list_info(ident, attempts=2)
        else:
            client.fs_stat(ident, attempts=2)
        return "alive"
    except CloudQuotaExceeded:
        return "alive"
    except CloudError as e:
        return "dead" if e.kind == NOT_FOUND else "unknown"
    except Exception:
        return "unknown"


class PixeldrainCloudProvider(CloudProvider):
    name = PROVIDER
    platform = "pixeldrain"
    display_name = "Pixeldrain"
    url_patterns = (r'https?://(?:www\.)?pixeldrain\.(?:com|net)/(?:u/|l/|d/|api/file/|api/list/|api/filesystem/)[^\s"\'<>]+',)

    def can_handle(self, url: str) -> bool:
        return is_pixeldrain_url(url) and bool(parse_pixeldrain_url(url)[0])

    def download(self, url: str, target_folder: str, log_func: Callable[[str], None] = print,
                 progress_callback: Optional[Callable[..., None]] = None, cancel_event: Optional[Event] = None,
                 pause_event: Optional[Event] = None, **kwargs: Any) -> bool:
        return bool(download_pixeldrain_link(
            url, target_folder, log_func=log_func, progress_callback=progress_callback, cancel_event=cancel_event,
            pause_event=pause_event, max_workers=kwargs.get("max_workers", 4), skip_words=kwargs.get("skip_words"),
            options=kwargs.get("options")))

    def probe(self, url: str) -> str:
        return probe_pixeldrain_link(url)

    def check_quota(self, scope: str = "ip") -> Optional[float]:
        return check_pixeldrain_quota(scope)
