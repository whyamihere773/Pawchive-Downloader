"""One folder-tree model and one job runner for every cloud host.

A provider lists a link into a CloudTree (files with their folder path); `plan_jobs` turns it into
download jobs (filters, unsafe names, files already on disk), and `run_jobs` downloads them in
parallel. When a quota runs out mid-run, files waiting for the same quota aren't started: they are
reported as `parked`, so the link can be resumed later instead of failing.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from threading import Event, Lock
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from services.cloud_providers.base import _inside, _safe_name, should_skip_cloud_file
from services.cloud_providers.common.errors import (
    CANCELLED,
    CloudError,
    CloudQuotaExceeded,
)

ProgressCb = Callable[[str, int, int, int, int], None]
LogFn = Callable[[str], None]


@dataclass
class CloudFile:
    id: str
    name: str                                   # already made unique & safe by NameBook
    rel_parts: Tuple[str, ...] = ()
    size: int = 0
    hash_alg: str = ""                           # "md5" / "sha1" / "sha256" / ""
    hash_value: str = ""
    url: str = ""
    mtime: Optional[float] = None
    meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def rel_path(self) -> str:
        return "/".join(self.rel_parts + (self.name,))


@dataclass
class CloudTree:
    root_id: str
    root_name: str = ""
    is_file: bool = False
    files: List[CloudFile] = field(default_factory=list)
    folders: List[Tuple[str, ...]] = field(default_factory=list)
    skipped_folders: int = 0
    unavailable: int = 0
    notes: List[str] = field(default_factory=list)
    error: str = ""


class NameBook:
    """Unique, Windows-safe names per directory (hosts allow duplicates; Windows ignores case)."""

    def __init__(self) -> None:
        self._used: Dict[Tuple[str, ...], Set[str]] = {}
        self._lock = Lock()

    def claim(self, parent: Tuple[str, ...], raw: str, fallback: str) -> str:
        name = _safe_name(raw, fallback)
        stem, ext = os.path.splitext(name)
        with self._lock:
            used = self._used.setdefault(tuple(parent), set())
            candidate, n = name, 2
            while candidate.lower() in used:
                candidate = f"{stem} ({n}){ext}"
                n += 1
            used.add(candidate.lower())
        return candidate


@dataclass
class FileJob:
    file: CloudFile
    dest: str


@dataclass
class PlanStats:
    present: int = 0
    filtered: int = 0
    unsafe: int = 0


def save_root_for(tree: CloudTree, target_folder: str, fallback_name: str) -> str:
    return target_folder if tree.is_file else os.path.join(target_folder, _safe_name(tree.root_name, fallback_name))


def plan_jobs(
    tree: CloudTree,
    target_folder: str,
    save_root: str,
    *,
    label: str,
    log_func: LogFn,
    skip_words: Optional[Union[str, List[str]]] = None,
    options: Optional[Any] = None,
) -> Tuple[List[FileJob], PlanStats]:
    """Download jobs for a listed tree; creates the folder tree (empty folders included)."""
    stats = PlanStats()
    jobs: List[FileJob] = []
    for f in tree.files:
        dest = os.path.join(save_root, *f.rel_parts, f.name)
        if not _inside(target_folder, dest):
            log_func(f"   [{label}] ⚠️ Skipping '{f.rel_path}': unsafe file name")
            stats.unsafe += 1
            continue
        if skip_words or options:
            skip, reason = should_skip_cloud_file(f.rel_path, skip_words=skip_words, file_size=f.size or None, options=options)
            if skip:
                log_func(f"   [{label}] ⏭️ Skipping '{f.rel_path}': {reason}")
                stats.filtered += 1
                continue
        if os.path.isfile(dest) and (not f.size or os.path.getsize(dest) == f.size):
            stats.present += 1
            continue
        jobs.append(FileJob(f, dest))
    if not tree.is_file:
        os.makedirs(save_root, exist_ok=True)
        for rel in tree.folders:
            d = os.path.join(save_root, *rel)
            if _inside(target_folder, d):
                os.makedirs(d, exist_ok=True)
    return jobs, stats


@dataclass
class RunOutcome:
    done: int = 0
    failed: int = 0
    cancelled: bool = False
    parked: List[CloudQuotaExceeded] = field(default_factory=list)   # one per exhausted scope
    parked_jobs: int = 0
    errors: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.cancelled and self.failed == 0 and self.parked_jobs == 0

    def earliest_park(self) -> Optional[CloudQuotaExceeded]:
        return min(self.parked, key=lambda q: q.until_ts) if self.parked else None


Worker = Callable[[FileJob, Callable[[int, int], None]], str]


def run_jobs(
    jobs: List[FileJob],
    worker: Worker,
    *,
    label: str,
    max_workers: int,
    log_func: LogFn,
    progress_callback: Optional[ProgressCb] = None,
    cancel_event: Optional[Event] = None,
    scope_of: Optional[Callable[[FileJob], str]] = None,
) -> RunOutcome:
    """Download jobs in parallel. A whole-host quota (scope "ip"/"account:…"/"link:…") stops new
    files for that scope; a per-file quota ("file:…") only parks that file."""
    out = RunOutcome()
    if not jobs:
        return out
    total = len(jobs)
    lock = Lock()
    blocked: Dict[str, CloudQuotaExceeded] = {}

    def _scope(job: FileJob) -> str:
        return scope_of(job) if scope_of else "ip"

    def _park(q: CloudQuotaExceeded) -> None:
        if not any(p.scope == q.scope for p in out.parked):
            out.parked.append(q)
        out.parked_jobs += 1

    def _one(job: FileJob) -> None:
        if cancel_event is not None and cancel_event.is_set():
            return
        with lock:
            hit = blocked.get(_scope(job))
            if hit is not None:
                _park(hit)
                return
        rel = job.file.rel_path

        def _prog(d: int, t: int) -> None:
            if progress_callback:
                with lock:
                    idx = out.done + out.failed + out.parked_jobs + 1
                progress_callback(rel, d, t, min(idx, total), total)

        try:
            status = worker(job, _prog)
            if status == "done":
                with lock:
                    out.done += 1
                log_func(f"   [{label}] ✅ '{job.file.rel_path}'")      # (the name may come from the response)
        except CloudQuotaExceeded as q:
            with lock:
                if not q.scope.startswith("file:"):
                    blocked[q.scope] = q
                    blocked[_scope(job)] = q
                _park(q)
            log_func(f"   [{label}] ⏳ '{rel}': {q.reason} — waiting about {q.describe_wait()}.")
        except CloudError as e:
            if e.kind == CANCELLED:
                return
            with lock:
                out.failed += 1
                out.errors.append(f"{rel}: {e}")
            log_func(f"   [{label}] ❌ '{rel}': {e}")
        except Exception as e:                                   # never lose the rest of the run
            with lock:
                out.failed += 1
                out.errors.append(f"{rel}: {e}")
            log_func(f"   [{label}] ❌ '{rel}': {e}")

    workers = max(1, min(int(max_workers or 1), total))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix=f"{label}DL") as pool:
        futures = [pool.submit(_one, j) for j in jobs]
        for fut in futures:
            if cancel_event is not None and cancel_event.is_set():
                for f in futures:
                    f.cancel()
                break
            try:
                fut.result()
            except Exception:
                pass
    out.cancelled = bool(cancel_event is not None and cancel_event.is_set())
    return out
