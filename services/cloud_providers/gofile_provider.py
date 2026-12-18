"""
Gofile Cloud Storage Provider — folders, nested subfolders, single files and password-protected links.

* Any account (guest, free, Premium): the whole folder tree is listed and rebuilt on disk file by
  file, with resumable downloads, size / MD5 checks, filters and skipping of files already there.
* Premium: listings use the official API and, when a whole folder is wanted, it can be fetched as
  one ZIP that Gofile builds on the fly (Settings → Accounts → Gofile), then unpacked in place.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import time
import zipfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from threading import Event, Lock
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple, Union

import requests

from core.bandwidth_limiter import bandwidth_limiter
from core.logger import logger
from services.cloud_providers.base import (
    CloudProvider,
    _active_cloud_lock,
    _active_cloud_resps,
    _inside,
    _safe_name,
    should_skip_cloud_file,
)
from services.cloud_providers.common.password_prompt import report_password_needed, report_password_worked
from services.cloud_providers.common.selection import (
    keep_selected,
    offer_preview,
    preview_failed,
    remember_listing,
    remembered_listing,
    selected_paths,
    stream_listing,
)
from services.cloud_providers.common.tree import NameBook
from services.cloud_providers.gofile_api import (
    SITE,
    GofileAccount,
    GofileClient,
    GofileError,
    hash_password,
    new_session,
    renew_guest_account,
    resolve_account,
)

_URL_PATTERNS = (
    re.compile(r"(?<![\w-])gofile\.(?:io|net)/d/([A-Za-z0-9_-]+)", re.I),
    re.compile(r"(?<![\w-])gofile\.(?:io|net)/?\?(?:[^#]*&)?c=([A-Za-z0-9_-]+)", re.I),
    re.compile(r"(?<![\w-])gofile\.(?:io|net)/#/?(?:d/)?([A-Za-z0-9_-]+)", re.I),
)
_HOST_RE = re.compile(r"(?:^|[/.@])gofile\.(?:io|net)(?:[/:?#]|$)", re.I)
_CHUNK = 256 * 1024
_MAX_PASSWORD_TRIES = 12
_MAX_DEPTH = 64

ProgressCb = Callable[[str, int, int, int, int], None]


def parse_gofile_url(url: str) -> str:
    """The content id (share code or UUID) in a Gofile link, or ''."""
    for pat in _URL_PATTERNS:
        m = pat.search(url or "")
        if m:
            return m.group(1)
    return ""


@dataclass
class GofileItem:
    id: str
    name: str
    rel_parts: Tuple[str, ...]
    size: int = 0
    md5: str = ""
    link: str = ""
    frozen: bool = False
    overloaded: bool = False
    thumb: str = ""                   # Gofile's own preview image for pictures and videos

    @property
    def rel_path(self) -> str:
        return "/".join(self.rel_parts + (self.name,))


@dataclass
class GofileTree:
    root_id: str
    root_name: str = ""
    is_file: bool = False
    files: List[GofileItem] = field(default_factory=list)
    folders: List[Tuple[str, ...]] = field(default_factory=list)
    password_hash: str = ""
    skipped_folders: int = 0
    error: str = ""


_NameBook = NameBook            # shared with the other cloud hosts


def _password_candidates(passwords: Optional[Sequence[str]]) -> List[str]:
    """Passwords found next to the link first, then the saved password bank (bounded)."""
    seen: List[str] = []
    for p in list(passwords or []):
        p = str(p or "").strip()
        if p and p not in seen:
            seen.append(p)
    try:
        from core.archive_password_manager import archive_password_manager
        for p in archive_password_manager.get_passwords():
            p = str(p or "").strip()
            if p and p not in seen:
                seen.append(p)
            if len(seen) >= _MAX_PASSWORD_TRIES:
                break
    except Exception:
        pass
    return seen[:_MAX_PASSWORD_TRIES]


def _gate_reason(data: Dict[str, Any]) -> str:
    if data.get("password"):
        return "password"
    if data.get("public") is False:
        return "private"
    if data.get("expire"):
        return "expired"
    return "private"


def _unlock(client: GofileClient, content_id: str, passwords: List[str],
            cancel_event: Optional[Event]) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any], str]:
    """Try passwords on a protected folder → (page data, metadata, password hash) or (None, {}, '')."""
    for pw in passwords:
        if cancel_event is not None and cancel_event.is_set():
            break
        h = hash_password(pw)
        page = client.get_content(content_id, password_hash=h, cancel_event=cancel_event)
        if page.data.get("canAccess") is not False:
            return page.data, page.metadata, h
    return None, {}, ""


def walk_tree(
    client: GofileClient,
    content_id: str,
    *,
    passwords: Optional[Sequence[str]] = None,
    log_func: Callable[[str], None] = print,
    cancel_event: Optional[Event] = None,
) -> GofileTree:
    """List a whole Gofile folder (all pages, all subfolders) and lay out the paths to rebuild it."""
    tree = GofileTree(root_id=content_id)
    names = _NameBook()
    queue: deque = deque([(content_id, (), "", 0)])
    seen: Set[str] = set()
    candidates: Optional[List[str]] = None
    scanned = 0
    last_note = time.monotonic()

    while queue:
        if cancel_event is not None and cancel_event.is_set():
            tree.error = "cancelled"
            return tree
        folder_id, rel, pw_hash, depth = queue.popleft()
        if folder_id in seen or depth > _MAX_DEPTH:
            continue
        seen.add(folder_id)
        is_root = folder_id == content_id and not rel
        page_no = 1
        while True:
            lp = client.get_content(folder_id, password_hash=pw_hash, page=page_no, cancel_event=cancel_event)
            data, meta = lp.data, lp.metadata
            if data.get("canAccess") is False:
                reason = _gate_reason(data)
                gate = {k: data.get(k) for k in ("id", "type", "public", "password", "passwordStatus", "expire",
                                                  "isOwner", "canAccess") if k in data}
                logger.debug(f"[GoFile] '{folder_id}' is gated ({reason}): {gate}", category="cloud")
                if reason == "password" and page_no == 1:
                    if candidates is None:
                        candidates = _password_candidates(passwords)
                    tries = [p for p in candidates if hash_password(p) != pw_hash]
                    unlocked, meta2, new_hash = _unlock(client, folder_id, tries, cancel_event)
                    if unlocked is not None:
                        log_func("   [GoFile] 🔓 Unlocked a password-protected folder.")
                        report_password_worked(next((p for p in tries if hash_password(p) == new_hash), ""))
                        data, meta, pw_hash = unlocked, meta2, new_hash
                        if is_root:
                            tree.password_hash = new_hash
                    else:
                        msg = ("This Gofile folder is password-protected and none of the known passwords worked. "
                               "Add the password to Settings → Archive Passwords (or the post's link) and try again.")
                        if is_root:
                            tree.error = msg
                            report_password_needed("gofile", "This Gofile folder is password-protected.",
                                                   wrong=bool(tries) or data.get("passwordStatus") == "passwordWrong")
                            return tree
                        log_func(f"   [GoFile] ⚠️ Skipped subfolder '{'/'.join(rel)}': password-protected.")
                        tree.skipped_folders += 1
                        break
                else:
                    msg = {"private": "is private (only its owner can open it)",
                           "expired": "has expired",
                           "password": "is password-protected"}[reason]
                    if is_root:
                        tree.error = f"This Gofile link {msg}."
                        return tree
                    log_func(f"   [GoFile] ⚠️ Skipped subfolder '{'/'.join(rel)}': it {msg}.")
                    tree.skipped_folders += 1
                    break
            if is_root and page_no == 1:
                if data.get("type") == "file":
                    tree.is_file = True
                    tree.root_name = str(data.get("name") or "")
                    tree.files.append(_item_from(data, (), names))
                    return tree
                tree.root_name = str(data.get("name") or "")
            if page_no == 1 and rel:
                tree.folders.append(rel)
            children = data.get("children") or {}
            for child in (children.values() if isinstance(children, dict) else children):
                if not isinstance(child, dict):
                    continue
                ctype = child.get("type")
                if ctype == "folder":
                    sub = names.claim(rel, child.get("name"), f"folder_{child.get('id', '')}")
                    queue.append((str(child.get("id") or ""), rel + (sub,), pw_hash, depth + 1))
                elif ctype == "file":
                    tree.files.append(_item_from(child, rel, names))
            scanned += 1
            has_next = meta.get("hasNextPage")
            if has_next is None:
                size = int(meta.get("pageSize") or 0)
                has_next = bool(size) and len(children) >= size
            if not has_next or page_no >= 100000:
                break
            page_no += 1
        stream_listing(tree.root_name, tree.files,                     # Select Posts shows them now
                       available_of=lambda i: bool(i.link) and not i.frozen)
        if time.monotonic() - last_note > 5:
            log_func(f"   [GoFile] Scanning… {len(tree.files)} file(s) in {len(seen)} folder(s) so far.")
            last_note = time.monotonic()
    return tree


def _item_from(child: Dict[str, Any], rel: Tuple[str, ...], names: _NameBook) -> GofileItem:
    return GofileItem(
        id=str(child.get("id") or ""),
        name=names.claim(rel, child.get("name"), f"gofile_file_{child.get('id', '')}"),
        rel_parts=rel,
        size=int(child.get("size") or 0),
        md5=str(child.get("md5") or "").lower(),
        link=str(child.get("link") or ""),
        frozen=bool(child.get("isFrozen")),
        overloaded=bool(child.get("overloaded")),
        thumb=str(child.get("thumbnail") or ""),
    )


# ── File transfer ─────────────────────────────────────────────────────────────

class _Retry(Exception):
    def __init__(self, message: str, wait_s: float = 3.0):
        super().__init__(message)
        self.wait_s = wait_s


def _wait(seconds: float, cancel_event: Optional[Event]) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cancel_event is not None and cancel_event.is_set():
            return False
        time.sleep(0.2)
    return True


def _stream_to(resp, path: str, mode: str, md5, cancel_event, pause_event, on_bytes) -> bool:
    """Write a response body to `path`; False when cancelled."""
    with open(path, mode) as fh:
        for chunk in resp.iter_content(chunk_size=_CHUNK):
            if cancel_event is not None and cancel_event.is_set():
                return False
            while pause_event is not None and pause_event.is_set():
                if cancel_event is not None and cancel_event.is_set():
                    return False
                time.sleep(0.3)
            if not chunk:
                continue
            if not bandwidth_limiter.wait_for(len(chunk), cancel_event, pause_event):
                return False
            fh.write(chunk)
            if md5 is not None:
                md5.update(chunk)
            on_bytes(len(chunk))
    return True


def _hash_existing(path: str, md5) -> None:
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            md5.update(block)


def download_file(
    session: requests.Session,
    item: GofileItem,
    dest: str,
    *,
    cancel_event: Optional[Event] = None,
    pause_event: Optional[Event] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
    max_attempts: int = 5,
) -> str:
    """Download one file with resume and size/MD5 checks → 'done' or 'cancelled' (raises on failure)."""
    part = dest + ".part"
    last_err = "download failed"
    for attempt in range(1, max_attempts + 1):
        have = os.path.getsize(part) if os.path.exists(part) else 0
        if item.size and have > item.size:
            os.remove(part)
            have = 0
        headers = {"Referer": SITE + "/", "Accept": "*/*"}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            with session.get(item.link, stream=True, timeout=(20, 120), headers=headers, allow_redirects=True) as r:
                with _active_cloud_lock:
                    _active_cloud_resps.add(r)
                try:
                    code = r.status_code
                    if code == 416 and item.size and have == item.size:
                        pass                                  # the part file is already complete
                    elif code == 416:
                        os.remove(part)
                        raise _Retry("the partial file didn't match — starting it over", 1.0)
                    elif code in (429, 500, 502, 503, 504):
                        ra = r.headers.get("Retry-After") or ""
                        raise _Retry(f"server busy (HTTP {code})", float(ra) if ra.isdigit() else 5.0 * attempt)
                    elif code in (401, 403, 404, 410):
                        raise RuntimeError(f"Gofile refused the file (HTTP {code}) — the link may have expired")
                    else:
                        r.raise_for_status()
                        ctype = (r.headers.get("Content-Type") or "").lower()
                        if "text/html" in ctype and not item.name.lower().endswith((".htm", ".html")):
                            raise _Retry("Gofile answered with a web page instead of the file (server busy)", 10.0 * attempt)
                        resume = code == 206 and have > 0
                        md5 = hashlib.md5() if item.md5 else None
                        if resume and md5 is not None:
                            _hash_existing(part, md5)
                        done = have if resume else 0
                        total = item.size or (done + int(r.headers.get("Content-Length") or 0))
                        last_t = 0.0

                        def _bytes(n: int) -> None:
                            nonlocal done, last_t
                            done += n
                            now = time.monotonic()
                            if on_progress and now - last_t >= 0.5:
                                last_t = now
                                on_progress(done, total)

                        if not _stream_to(r, part, "ab" if resume else "wb", md5, cancel_event, pause_event, _bytes):
                            return "cancelled"
                        if item.size and done != item.size:
                            raise _Retry(f"connection ended early ({done} of {item.size} bytes)", 2.0)
                        if md5 is not None and md5.hexdigest() != item.md5:
                            os.remove(part)
                            raise _Retry("checksum mismatch — downloading it again", 1.0)
                finally:
                    with _active_cloud_lock:
                        _active_cloud_resps.discard(r)
            os.replace(part, dest)
            if on_progress:
                on_progress(item.size or os.path.getsize(dest), item.size or os.path.getsize(dest))
            return "done"
        except _Retry as e:
            last_err = str(e)
            if attempt < max_attempts and not _wait(min(e.wait_s, 60.0), cancel_event):
                return "cancelled"
        except requests.RequestException as e:
            if cancel_event is not None and cancel_event.is_set():
                return "cancelled"
            last_err = f"connection problem ({type(e).__name__})"
            if attempt < max_attempts and not _wait(3.0 * attempt, cancel_event):
                return "cancelled"
    raise RuntimeError(last_err)


# ── Premium ZIP ───────────────────────────────────────────────────────────────

def _zip_root_prefix(entries: List[List[str]], root_name: str) -> int:
    """1 when every entry sits inside one top folder named like the Gofile folder (strip it)."""
    if not entries or any(len(p) < 2 for p in entries):
        return 0
    first = {p[0] for p in entries}
    if len(first) == 1:
        top = next(iter(first))
        if top in (root_name, _safe_name(root_name, top)):
            return 1
    return 0


def extract_zip_safely(zip_path: str, save_root: str, root_name: str, cancel_event: Optional[Event] = None) -> int:
    """Unpack a Gofile ZIP into save_root with safe names (never outside it) → files written."""
    written = 0
    with zipfile.ZipFile(zip_path) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        split = [[p for p in re.split(r"[\\/]+", i.filename) if p not in ("", ".", "..")] for i in infos]
        strip = _zip_root_prefix(split, root_name)
        for info, parts in zip(infos, split):
            if cancel_event is not None and cancel_event.is_set():
                break
            parts = parts[strip:]
            if not parts:
                continue
            safe = [_safe_name(p, "item") for p in parts]
            dest = os.path.join(save_root, *safe)
            if not _inside(save_root, dest):
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".part"
            with zf.open(info) as src, open(tmp, "wb") as out:
                for block in iter(lambda: src.read(1024 * 1024), b""):
                    out.write(block)
            os.replace(tmp, dest)
            written += 1
    return written


def _download_zip(client: GofileClient, tree: GofileTree, target_folder: str, save_root: str, *,
                  expected_bytes: int, log_func, progress_callback, cancel_event, pause_event) -> bool:
    zip_path = os.path.join(target_folder, f".gofile_{_safe_name(tree.root_id)}.zip")
    item = GofileItem(id=tree.root_id, name=os.path.basename(zip_path), rel_parts=())
    label = f"{tree.root_name or tree.root_id}.zip"
    for attempt in range(1, 3):
        try:
            item.link = client.create_zip_link(tree.root_id, password_hash=tree.password_hash)
            log_func(f"   [GoFile] 📦 Downloading the whole folder as one ZIP (Premium){' — retry' if attempt > 1 else ''}…")
            if os.path.exists(zip_path + ".part"):
                os.remove(zip_path + ".part")      # a new on-the-fly ZIP can't continue an old one
            status = download_file(
                client.session, item, zip_path, cancel_event=cancel_event, pause_event=pause_event,
                on_progress=(lambda d, t: progress_callback(label, d, max(t, expected_bytes), 1, 1)) if progress_callback else None,
                max_attempts=2)
            if status != "done":
                return False
            log_func("   [GoFile] 📂 Unpacking the ZIP…")
            n = extract_zip_safely(zip_path, save_root, tree.root_name, cancel_event)
            os.remove(zip_path)
            if cancel_event is not None and cancel_event.is_set():
                return False
            if n < len(tree.files):
                log_func(f"   [GoFile] ⚠️ The ZIP held {n} of {len(tree.files)} file(s); fetching the rest one by one.")
                return False
            log_func(f"   [GoFile] ✅ Unpacked {n} file(s) into '{save_root}'")
            return True
        except Exception as e:
            log_func(f"   [GoFile] ⚠️ ZIP download didn't work ({e}).")
            for p in (zip_path, zip_path + ".part"):
                try:
                    if os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass
    return False


# ── Orchestration ─────────────────────────────────────────────────────────────

def _prefer_zip_setting() -> bool:
    try:
        from core.auth_manager import auth_manager
        return bool(auth_manager.get_provider_option("gofile", "premium_zip", True))
    except Exception:
        return True


def _list_with_account(account: GofileAccount, content_id: str, passwords, log_func, cancel_event):
    client = GofileClient(account, new_session(account.token))
    try:
        return client, walk_tree(client, content_id, passwords=passwords, log_func=log_func, cancel_event=cancel_event)
    except GofileError as e:
        if e.kind == "invalid" and account.is_guest_fallback:
            fresh = renew_guest_account()
            client = GofileClient(fresh, new_session(fresh.token))
            return client, walk_tree(client, content_id, passwords=passwords, log_func=log_func, cancel_event=cancel_event)
        raise


def download_gofile_link(
    url: str,
    target_folder: str,
    log_func: Callable[[str], None] = print,
    progress_callback: Optional[ProgressCb] = None,
    cancel_event: Optional[Event] = None,
    pause_event: Optional[Event] = None,
    max_workers: int = 6,
    skip_words: Optional[Union[str, List[str]]] = None,
    options: Optional[Any] = None,
    passwords: Optional[Sequence[str]] = None,
    prefer_zip: Optional[bool] = None,
) -> bool:
    """Download a Gofile folder (with all subfolders) or file into target_folder. True when nothing failed."""
    content_id = parse_gofile_url(url)
    if not content_id:
        log_func(f"   [GoFile] ❌ Not a Gofile link: {url}")
        return False
    cached = remembered_listing("gofile", url)          # a file preview right after Select Posts listed it
    try:
        if cached is not None:
            client, tree = cached[0], dataclasses.replace(cached[1], files=list(cached[1].files),
                                                          folders=list(cached[1].folders))
        else:
            account = resolve_account(log_func)
            who = f"{account.tier_label} account" if not account.is_guest_fallback else "guest account"
            log_func(f"   [GoFile] Listing '{content_id}' with your {who}…")
            client, tree = _list_with_account(account, content_id, passwords, log_func, cancel_event)
    except GofileError as e:
        if e.kind == "cancelled":
            return False
        msg = {"notFound": "This Gofile link no longer exists (deleted or expired).",
               "rateLimit": "Gofile is rate-limiting this connection — try again in a few minutes."}.get(e.kind, str(e))
        log_func(f"   [GoFile] ❌ {msg}")
        preview_failed(msg)
        return False
    except Exception as e:
        log_func(f"   [GoFile] ❌ Gofile error: {e}")
        preview_failed(f"Gofile error: {e}")
        return False

    if tree.error:
        if tree.error != "cancelled":
            log_func(f"   [GoFile] ❌ {tree.error}")
            preview_failed(tree.error)
        return False
    if offer_preview("gofile", tree.root_name, tree.is_file, tree.files, tree.folders,
                     available_of=lambda i: bool(i.link) and not i.frozen):
        remember_listing("gofile", url, (client, tree))
        return False                          # Select Posts only wanted to see the files
    picked_some = selected_paths() is not None
    tree.files, tree.folders = keep_selected(tree.files, tree.folders)

    save_root = target_folder if tree.is_file else os.path.join(target_folder, _safe_name(tree.root_name, f"gofile_{content_id}"))
    jobs: List[Tuple[GofileItem, str]] = []
    present = filtered = unavailable = 0
    for item in tree.files:
        dest = os.path.join(save_root, *item.rel_parts, item.name)
        if not _inside(target_folder, dest):
            log_func(f"   [GoFile] ⚠️ Skipping '{item.rel_path}': unsafe file name")
            unavailable += 1
            continue
        if skip_words or options:
            skip, reason = should_skip_cloud_file(item.rel_path, skip_words=skip_words, file_size=item.size, options=options)
            if skip:
                log_func(f"   [GoFile] ⏭️ Skipping '{item.rel_path}': {reason}")
                filtered += 1
                continue
        if item.frozen or not item.link:
            log_func(f"   [GoFile] ⚠️ '{item.rel_path}' is in Gofile's cold storage and can't be downloaded.")
            unavailable += 1
            continue
        if os.path.isfile(dest) and (not item.size or os.path.getsize(dest) == item.size):
            present += 1
            continue
        jobs.append((item, dest))

    for rel in tree.folders:
        os.makedirs(os.path.join(save_root, *rel), exist_ok=True)
    if not tree.is_file:
        os.makedirs(save_root, exist_ok=True)
    log_func(f"   [GoFile] Found {len(tree.files)} file(s) in {len(tree.folders) + (0 if tree.is_file else 1)} folder(s): "
             f"{len(jobs)} to download, {present} already here, {filtered} filtered out.")
    if not jobs:
        if tree.files and not unavailable:
            log_func("   [GoFile] ✅ Everything is already downloaded.")
        return unavailable == 0 and tree.skipped_folders == 0

    want_zip = _prefer_zip_setting() if prefer_zip is None else bool(prefer_zip)
    if (want_zip and not picked_some and client.account.is_premium and not tree.is_file and len(jobs) > 1
            and present == 0 and filtered == 0 and unavailable == 0 and tree.skipped_folders == 0
            and not any(i.overloaded for i, _ in jobs)):
        total_bytes = sum(i.size for i, _ in jobs)
        if _download_zip(client, tree, target_folder, save_root, expected_bytes=total_bytes, log_func=log_func,
                         progress_callback=progress_callback, cancel_event=cancel_event, pause_event=pause_event):
            return True
        if cancel_event is not None and cancel_event.is_set():
            return False
        jobs = [(i, d) for i, d in jobs if not (os.path.isfile(d) and (not i.size or os.path.getsize(d) == i.size))]

    workers = max(1, min(int(max_workers or 1), 8 if client.account.is_premium else 4, len(jobs)))
    log_func(f"   [GoFile] Downloading {len(jobs)} file(s) ({workers} at a time)…")
    lock = Lock()
    counts = {"done": 0, "failed": 0}
    total = len(jobs)

    def _one(item: GofileItem, dest: str) -> None:
        if cancel_event is not None and cancel_event.is_set():
            return
        if item.overloaded and not client.account.is_premium:
            log_func(f"   [GoFile] ⚠️ '{item.rel_path}': its server is overloaded for free downloads — trying anyway.")
        os.makedirs(os.path.dirname(dest), exist_ok=True)

        def _prog(d: int, t: int) -> None:
            if progress_callback:
                with lock:
                    idx = counts["done"] + counts["failed"] + 1
                progress_callback(item.rel_path, d, t, min(idx, total), total)

        try:
            status = download_file(client.session, item, dest, cancel_event=cancel_event,
                                   pause_event=pause_event, on_progress=_prog)
            if status == "done":
                with lock:
                    counts["done"] += 1
                log_func(f"   [GoFile] ✅ '{item.rel_path}'")
        except Exception as e:
            with lock:
                counts["failed"] += 1
            log_func(f"   [GoFile] ❌ '{item.rel_path}': {e}")

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="GofileDL") as pool:
        futures = [pool.submit(_one, i, d) for i, d in jobs]
        for fut in as_completed(futures):
            if cancel_event is not None and cancel_event.is_set():
                for f in futures:
                    f.cancel()
                break
            try:
                fut.result()
            except Exception:
                pass

    if cancel_event is not None and cancel_event.is_set():
        log_func("   [GoFile] Download cancelled.")
        return False
    log_func(f"   [GoFile] Finished: {counts['done']} downloaded, {present} already here, "
             f"{counts['failed']} failed, {filtered} filtered out.")
    return counts["failed"] == 0 and unavailable == 0 and tree.skipped_folders == 0


def probe_gofile_link(url: str) -> str:
    """Link health for the Link Vault: 'alive', 'dead' or 'unknown'."""
    content_id = parse_gofile_url(url)
    if not content_id:
        return "unknown"
    try:
        account = resolve_account()
        page = GofileClient(account).get_content(content_id, page_size=1)
        if page.data.get("canAccess") is False and _gate_reason(page.data) == "expired":
            return "dead"
        return "alive"
    except GofileError as e:
        return "dead" if e.kind == "notFound" else "unknown"
    except Exception:
        return "unknown"


class GoFileCloudProvider(CloudProvider):
    """Plug-and-play provider for Gofile folder and file links."""

    name = "gofile"

    def can_handle(self, url: str) -> bool:
        return bool(_HOST_RE.search(url or ""))

    def download(
        self,
        url: str,
        target_folder: str,
        log_func: Callable[[str], None] = print,
        progress_callback: Optional[Callable[..., None]] = None,
        cancel_event: Optional[Event] = None,
        pause_event: Optional[Event] = None,
        **kwargs: Any,
    ) -> bool:
        return bool(download_gofile_link(
            url,
            target_folder,
            log_func=log_func,
            progress_callback=progress_callback,
            cancel_event=cancel_event,
            pause_event=pause_event,
            max_workers=kwargs.get("max_workers", 6),
            skip_words=kwargs.get("skip_words"),
            options=kwargs.get("options"),
            passwords=kwargs.get("passwords"),
            prefer_zip=kwargs.get("prefer_zip"),
        ))
