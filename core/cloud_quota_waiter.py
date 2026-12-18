"""Resumes cloud links that are waiting for a quota to reset — after app restarts too.

One daemon thread sleeps until the earliest waiting link is due (re-armed whenever the list
changes; no busy polling). When links are due it asks each host whether its quota is really back
(`CloudProvider.check_quota`, e.g. Pixeldrain's free-limit counters) and hands the ready links to
the app's cloud runner — the same code path as starting them by hand, into the same folders.

A resumed link either finishes (removed from the list), runs into the quota again (re-parked with
the new reset time) or fails for another reason (retried later with a growing delay, never in a
tight loop).
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, List, Optional

from core.logger import logger
from services.cloud_providers.common.errors import describe_duration
from services.cloud_providers.common.waiting_jobs import WaitingJobs

_MAX_SLEEP_S = 300.0          # re-check at least every 5 min (sleep/hibernate, clock changes, settings)
_BUSY_RETRY_S = 60.0          # the app is busy downloading: look again in a minute
_FAIL_BACKOFF_S = (30 * 60, 60 * 60, 3 * 3600, 6 * 3600, 12 * 3600)


class CloudQuotaWaiter:
    def __init__(
        self,
        jobs: WaitingJobs,
        *,
        resolve_provider: Callable[[str], Any],
        run_batch: Callable[[List[Dict[str, Any]]], bool],
        is_busy: Callable[[], bool],
        enabled: Callable[[], bool] = lambda: True,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.jobs = jobs
        self._resolve = resolve_provider
        self._run_batch = run_batch
        self._is_busy = is_busy
        self._enabled = enabled
        self._clock = clock
        self._cond = threading.Condition()
        self._stop = False
        self._kick = False
        self._thread: Optional[threading.Thread] = None
        self.next_wake: Optional[float] = None
        jobs.add_listener(self.wake)

    # ── lifecycle ──────────────────────────────────────────────────────────
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = False
        self._thread = threading.Thread(target=self._loop, name="CloudQuotaWaiter", daemon=True)
        self._thread.start()
        n = len(self.jobs)
        if n:
            nxt = self.jobs.next_time() or self._clock()
            logger.info(f"☁️ {n} cloud download(s) waiting for a quota to reset — next try "
                        f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(nxt))}.", category="cloud")

    def stop(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify_all()
        self.jobs.remove_listener(self.wake)

    def wake(self) -> None:
        with self._cond:
            self._kick = True
            self._cond.notify_all()

    # ── main loop ──────────────────────────────────────────────────────────
    def _loop(self) -> None:
        while True:
            with self._cond:
                if self._stop:
                    return
                if not self._kick:
                    nxt = self.jobs.next_time()
                    delay = _MAX_SLEEP_S if nxt is None else min(_MAX_SLEEP_S, max(0.0, nxt - self._clock()))
                    self.next_wake = nxt
                    if delay > 0:
                        self._cond.wait(delay)
                if self._stop:
                    return
                self._kick = False
            try:
                self.tick()
            except Exception as e:                                # the waiter must never die
                logger.exception(f"[CloudWaiter] check failed: {e}", category="cloud")
                time.sleep(5.0)

    def tick(self) -> int:
        """Resume due links now. Returns how many were handed to the runner (also used by tests)."""
        if not self._enabled():
            return 0
        now = self._clock()
        due = self.jobs.due(now)
        if not due:
            return 0
        if self._is_busy():
            logger.debug(f"[CloudWaiter] {len(due)} link(s) due, but downloads are running — retrying in "
                         f"{int(_BUSY_RETRY_S)}s", category="cloud")
            for j in due:
                self.jobs.set_not_before(j["id"], now + _BUSY_RETRY_S)
            return 0
        ready: List[Dict[str, Any]] = []
        for job in due:
            provider = self._resolve(job.get("provider") or "") or self._resolve(job.get("url") or "")
            wait_s = None
            if provider is not None:
                try:
                    wait_s = provider.check_quota(job.get("scope") or "ip")
                except Exception as e:
                    logger.debug(f"[CloudWaiter] quota check failed for {job.get('provider')}: {e}", category="cloud")
            if wait_s is not None and wait_s > 0:
                self.jobs.set_not_before(job["id"], now + wait_s)
                logger.info(f"[CloudWaiter] {job.get('provider')} quota not back yet — next check in "
                            f"{describe_duration(wait_s)}.", category="cloud")
                continue
            ready.append(job)
        if not ready:
            return 0
        # Until the run reports back, push the jobs into the future: a run that fails for another
        # reason is retried with a growing delay instead of immediately
        for job in ready:
            tries = int(job.get("attempts") or 0)
            self.jobs.set_not_before(job["id"], now + _FAIL_BACKOFF_S[min(tries, len(_FAIL_BACKOFF_S) - 1)],
                                     count_attempt=True)
        logger.info(f"☁️ Resuming {len(ready)} waiting cloud download(s).", category="cloud")
        if not self._run_batch(ready):
            for job in ready:
                self.jobs.set_not_before(job["id"], now + _BUSY_RETRY_S)
            return 0
        return len(ready)
