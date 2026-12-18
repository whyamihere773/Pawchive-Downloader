"""Cloud links waiting for a quota to reset — kept across app restarts.

`config/cloud_waiting_jobs.json`: {"version": 1, "jobs": [...]}. Each job remembers the link, where
it was being saved, the post details the queue needs to rebuild the same folder, and when it may
run again. The quota waiter (core/cloud_quota_waiter.py) resumes due jobs; files that already
finished are skipped and half-done files continue from their .part file.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

from core.atomic_io import atomic_write_json
from core.logger import logger

_FILE = "cloud_waiting_jobs.json"
_VERSION = 1
_ITEM_KEYS = ("url", "title", "platform", "creator", "service", "tags", "post_id", "content",
              "passwords", "published", "date", "_only_files")


def _config_dir() -> str:
    from core.path_utils import get_config_dir
    return get_config_dir()


def slim_item(item: Any, url: str) -> Dict[str, Any]:
    """What a queued link needs to be rebuilt later (bounded, JSON-safe)."""
    src = item if isinstance(item, dict) else {}
    out: Dict[str, Any] = {"url": url}
    for k in _ITEM_KEYS:
        v = src.get(k)
        if v in (None, "", [], {}):
            continue
        if k == "content":
            v = str(v)[:2000]
        elif k == "_only_files":              # files picked in Select Posts (kept whole)
            v = [str(x) for x in v] if isinstance(v, (list, tuple, set)) else [str(v)]
        elif k in ("tags", "passwords"):
            v = [str(x) for x in list(v)[:50]] if isinstance(v, (list, tuple, set)) else [str(v)]
        elif not isinstance(v, (str, int, float, bool)):
            v = str(v)
        out[k] = v
    return out


class WaitingJobs:
    def __init__(self, path: Optional[str] = None) -> None:
        self._path = path or os.path.join(_config_dir(), _FILE)
        self._lock = threading.RLock()
        self._jobs: List[Dict[str, Any]] = []
        self._listeners: List[Callable[[], None]] = []
        self._load()

    @property
    def path(self) -> str:
        return self._path

    def _load(self) -> None:
        try:
            if os.path.isfile(self._path):
                with open(self._path, "r", encoding="utf-8") as fh:
                    raw = json.load(fh) or {}
                jobs = raw.get("jobs") if isinstance(raw, dict) else None
                self._jobs = [j for j in (jobs or []) if isinstance(j, dict) and j.get("url") and j.get("id")]
        except Exception as e:
            logger.warning(f"[CloudWaiter] Couldn't read the waiting list ({e}); starting with an empty one.",
                           category="cloud")
            self._jobs = []

    def _save_unlocked(self) -> None:
        try:
            atomic_write_json(self._path, {"version": _VERSION, "jobs": self._jobs}, indent=1)
        except Exception as e:
            logger.warning(f"[CloudWaiter] Couldn't save the waiting list: {e}", category="cloud")

    def _changed(self) -> None:
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:
                pass

    def add_listener(self, cb: Callable[[], None]) -> None:
        if cb not in self._listeners:
            self._listeners.append(cb)

    def remove_listener(self, cb: Callable[[], None]) -> None:
        if cb in self._listeners:
            self._listeners.remove(cb)

    def park(self, *, provider: str, url: str, target_dir: str, item: Any, not_before: float,
             reason: str, scope: str) -> Dict[str, Any]:
        """Add a link (or refresh it if it's already waiting for the same folder)."""
        with self._lock:
            job = next((j for j in self._jobs if j["url"] == url and j.get("target_dir") == target_dir), None)
            now = time.time()
            if job is None:
                job = {"id": uuid.uuid4().hex[:12], "provider": provider, "url": url, "target_dir": target_dir,
                       "item": slim_item(item, url), "created_at": round(now, 1), "attempts": 0}
                self._jobs.append(job)
            else:
                job["attempts"] = int(job.get("attempts") or 0) + 1
            job.update({"not_before": round(float(not_before), 1), "reason": reason, "scope": scope,
                        "parked_at": round(now, 1)})
            self._save_unlocked()
            snapshot = dict(job)
        logger.info(f"[CloudWaiter] Parked {provider} link until "
                    f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(not_before))}: {reason} ({url})", category="cloud")
        self._changed()
        return snapshot

    def remove(self, job_id: str) -> bool:
        with self._lock:
            n = len(self._jobs)
            self._jobs = [j for j in self._jobs if j.get("id") != job_id]
            hit = len(self._jobs) != n
            if hit:
                self._save_unlocked()
        if hit:
            self._changed()
        return hit

    def remove_url(self, url: str, target_dir: Optional[str] = None) -> bool:
        with self._lock:
            n = len(self._jobs)
            self._jobs = [j for j in self._jobs
                          if not (j["url"] == url and (target_dir is None or j.get("target_dir") == target_dir))]
            hit = len(self._jobs) != n
            if hit:
                self._save_unlocked()
        if hit:
            self._changed()
        return hit

    def clear(self) -> None:
        with self._lock:
            self._jobs = []
            self._save_unlocked()
        self._changed()

    def set_not_before(self, job_id: str, not_before: float, count_attempt: bool = False) -> None:
        with self._lock:
            for j in self._jobs:
                if j.get("id") == job_id:
                    j["not_before"] = round(float(not_before), 1)
                    if count_attempt:
                        j["attempts"] = int(j.get("attempts") or 0) + 1
                    self._save_unlocked()
                    break
        self._changed()

    def all(self) -> List[Dict[str, Any]]:
        with self._lock:
            return sorted((dict(j) for j in self._jobs), key=lambda j: float(j.get("not_before") or 0))

    def due(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        t = time.time() if now is None else now
        return [j for j in self.all() if float(j.get("not_before") or 0) <= t]

    def next_time(self) -> Optional[float]:
        with self._lock:
            times = [float(j.get("not_before") or 0) for j in self._jobs]
        return min(times) if times else None

    def __len__(self) -> int:
        with self._lock:
            return len(self._jobs)


_JOBS: Optional[WaitingJobs] = None
_JOBS_LOCK = threading.Lock()


def waiting_jobs() -> WaitingJobs:
    global _JOBS
    with _JOBS_LOCK:
        if _JOBS is None:
            _JOBS = WaitingJobs()
        return _JOBS


def reset_waiting_jobs_for_tests(path: Optional[str] = None) -> WaitingJobs:
    global _JOBS
    with _JOBS_LOCK:
        _JOBS = WaitingJobs(path)
        return _JOBS
