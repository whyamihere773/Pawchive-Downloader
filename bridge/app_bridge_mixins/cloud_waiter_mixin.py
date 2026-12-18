"""Cloud links waiting for a quota to reset: the list QML shows, and the waiter that resumes them.

The list lives in config/cloud_waiting_jobs.json, so links parked before the app closed are
resumed after the next launch. The waiter starts a few seconds after launch (never slowing start-up)
and runs on its own thread; resuming hands the links to the same cloud runner as the download modal,
on the window thread.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any, Dict, List, Tuple

from PySide6.QtCore import Property, QTimer, Slot

from bridge.app_bridge_mixins.signals_mixin import AppBridgeSignalsMixin
from core.cloud_quota_waiter import CloudQuotaWaiter
from core.logger import logger
from core.parser import KemonoURLParser
from services.cloud_providers import cloud_provider_registry
from services.cloud_providers.common.errors import describe_duration
from services.cloud_providers.common.waiting_jobs import waiting_jobs

_START_DELAY_MS = 5000


class CloudWaiterMixin(AppBridgeSignalsMixin):
    def _init_cloud_waiter(self) -> None:
        self._cloud_waiting_cache: List[Dict[str, Any]] = []
        self._cloud_waiting_dirty = True
        jobs = waiting_jobs()
        jobs.add_listener(self._on_cloud_waiting_changed)
        self._cloud_waiter = CloudQuotaWaiter(
            jobs,
            resolve_provider=self._cloud_provider_for,
            run_batch=self._resume_cloud_jobs,
            is_busy=lambda: bool(getattr(self, "_is_cloud_downloading", False) or getattr(self, "_is_downloading", False)),
        )
        QTimer.singleShot(_START_DELAY_MS, self._cloud_waiter.start)

    def _stop_cloud_waiter(self) -> None:
        waiter = getattr(self, "_cloud_waiter", None)
        if waiter is not None:
            waiter.stop()
        try:
            waiting_jobs().remove_listener(self._on_cloud_waiting_changed)
        except Exception:
            pass

    @staticmethod
    def _cloud_provider_for(name_or_url: str):
        return cloud_provider_registry.get(name_or_url) or cloud_provider_registry.resolve(name_or_url)

    def _on_cloud_waiting_changed(self) -> None:          # any thread
        self._cloud_waiting_dirty = True
        try:
            self.cloudWaitingChanged.emit()
        except RuntimeError:
            pass                                           # the bridge is being destroyed

    def _on_cloud_batch_finished(self) -> None:
        waiter = getattr(self, "_cloud_waiter", None)
        if waiter is not None:
            waiter.wake()

    def _resume_cloud_jobs(self, jobs: List[Dict[str, Any]]) -> bool:
        """Called by the waiter thread: start the due links on the window thread, into their folders."""
        if getattr(self, "_is_cloud_downloading", False) or getattr(self, "_is_downloading", False):
            return False
        items = []
        for job in jobs:
            item = dict(job.get("item") or {})
            item["url"] = job["url"]
            item["_target_dir"] = job.get("target_dir") or ""
            items.append(item)
        base = jobs[0].get("target_dir") or getattr(self, "_download_dir", "")

        def _go() -> None:
            # A download may have started in the meantime: look again in a minute, not in 30
            if getattr(self, "_is_cloud_downloading", False) or getattr(self, "_is_downloading", False):
                retry_at = time.time() + 60.0
                for job in jobs:
                    waiting_jobs().set_not_before(job["id"], retry_at)
                return
            self.startCloudDownloads(items, base)

        self._callOnGui.emit(_go)
        return True

    # ── Cloud links typed or pasted into the main URL bar ─────────────────
    @staticmethod
    def _cloud_url_or_empty(token: str) -> str:
        """The link with https:// added when it's a cloud host link (Gofile, Drive, MEGA…), else ""."""
        url = str(token or "").strip().strip("<>\"'")
        if not url:
            return ""
        if "://" not in url:
            url = "https://" + url
        return url if cloud_provider_registry.resolve(url) is not None else ""

    @staticmethod
    def _sign_in_link_message(text: str) -> str:
        """A message when the text holds a host's e-mailed sign-in link (not something to download)."""
        if re.search(r"gofile\.io/login/", str(text or ""), re.I):
            return ("That's a Gofile sign-in link, not a download link. To sign in, paste it in "
                    "Settings → Accounts → Gofile.")
        return ""

    def _split_cloud_urls(self, text: str) -> Tuple[List[str], List[str]]:
        """Split URL-bar text into (cloud host links, everything else), keeping the order."""
        cloud: List[str] = []
        rest: List[str] = []
        for token in re.split(r"[\s,]+", str(text or "")):
            if not token:
                continue
            url = self._cloud_url_or_empty(token)
            if url and KemonoURLParser.parse(token).is_valid:
                url = ""                       # a site the main downloader already handles wins
            if url:
                if url not in cloud:
                    cloud.append(url)
            else:
                rest.append(token)
        return cloud, rest

    def _start_or_park_cloud_urls(self, urls: List[str], *, start_now: bool = True) -> None:
        """Download cloud links from the URL bar into the download folder.

        When something is already downloading (or start_now is False) they go on the waiting list
        and start as soon as the app is free; the list survives restarts.
        """
        if not urls:
            return
        base = getattr(self, "_download_dir", "") or ""
        items = [{"url": u, "platform": cloud_provider_registry.platform_for(u), "_target_dir": base} for u in urls]
        self._start_or_park_cloud_items(items, start_now=start_now)

    def _start_or_park_cloud_items(self, items: List[Dict[str, Any]], *, start_now: bool = True) -> None:
        """Start cloud items now when the app is free, else put them on the waiting list."""
        if not items:
            return
        base = items[0].get("_target_dir") or getattr(self, "_download_dir", "") or ""
        busy = bool(getattr(self, "_is_cloud_downloading", False) or getattr(self, "_is_downloading", False))
        if start_now and not busy:
            logger.info(f"☁️ Downloading {len(items)} cloud link(s) into {base}", category="downloader")
            self._callOnGui.emit(lambda: self.startCloudDownloads(items, base))
            return
        jobs = waiting_jobs()
        now = time.time()
        for item in items:
            jobs.park(provider=item.get("platform") or "cloud", url=item["url"],
                      target_dir=item.get("_target_dir") or base, item=item,
                      not_before=now, reason="Starts when the current download finishes", scope="queued")
        logger.info(f"☁️ {len(items)} cloud link(s) added to the waiting list — they start as soon as no "
                    f"other download is running.", category="queue")

    # ── QML ────────────────────────────────────────────────────────────────
    def _cloud_waiting_rows(self) -> List[Dict[str, Any]]:
        if not self._cloud_waiting_dirty:
            return self._cloud_waiting_cache
        now = time.time()
        rows = []
        for j in waiting_jobs().all():
            item = j.get("item") or {}
            nb = float(j.get("not_before") or 0)
            rows.append({
                "id": j.get("id", ""),
                "provider": j.get("provider", ""),
                "platform": item.get("platform") or j.get("provider", ""),
                "title": item.get("title") or os.path.basename(str(j.get("url", "")).split("?")[0]) or j.get("url", ""),
                "url": j.get("url", ""),
                "reason": j.get("reason", ""),
                "targetDir": j.get("target_dir", ""),
                "notBefore": nb,
                "waitText": "due now" if nb <= now else f"in {describe_duration(nb - now)}",
                "attempts": int(j.get("attempts") or 0),
            })
        self._cloud_waiting_cache = rows
        self._cloud_waiting_dirty = False
        return rows

    @Property("QVariantList", notify=AppBridgeSignalsMixin.cloudWaitingChanged)
    def cloudWaitingJobs(self):
        return self._cloud_waiting_rows()

    @Property(int, notify=AppBridgeSignalsMixin.cloudWaitingChanged)
    def cloudWaitingCount(self):
        return len(waiting_jobs())

    @Slot()
    def refreshCloudWaiting(self) -> None:
        """Recomputes the "in 2 h 05 min" texts (QML calls this on a slow timer while the list is open)."""
        self._cloud_waiting_dirty = True
        self.cloudWaitingChanged.emit()

    @Slot(str)
    def retryCloudJobNow(self, job_id: str) -> None:
        logger.info(f"[CloudWaiter] 'Try now' for waiting link {job_id}", category="cloud")
        waiting_jobs().set_not_before(job_id, time.time())
        waiter = getattr(self, "_cloud_waiter", None)
        if waiter is not None:
            waiter.start()
            waiter.wake()

    @Slot(str)
    def removeCloudJob(self, job_id: str) -> None:
        logger.info(f"[CloudWaiter] Removed waiting link {job_id}", category="cloud")
        waiting_jobs().remove(job_id)

    @Slot()
    def clearCloudWaitingJobs(self) -> None:
        logger.info("[CloudWaiter] Cleared the cloud waiting list", category="cloud")
        waiting_jobs().clear()
