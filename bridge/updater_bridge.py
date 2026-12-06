"""
QML bridge for app updates: checks GitHub in the background, marshals all state updates safely
onto the Qt GUI main thread, and hands over to the standalone updater without polluting
process-wide proxy environment variables.
"""

import json
import os
import tempfile
import threading
import time
from typing import Any, Dict, Optional

from PySide6.QtCore import Property, QCoreApplication, QObject, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from core.logger import logger
from services import update_service as us

_CACHE_TTL_SECONDS = 7200  # 2 hours


def _read_update_cache(local_ver: str, local_commit: str = "") -> Optional[Dict[str, Any]]:
    path = os.path.join(tempfile.gettempdir(), ".pawchive_update_cache.json")
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if time.time() - data.get("timestamp", 0) < _CACHE_TTL_SECONDS:
                res = data.get("result")
                if (
                    isinstance(res, dict)
                    and not res.get("error")
                    and res.get("local_version") == local_ver
                    and str(res.get("local_commit") or "") == str(local_commit or "")
                ):
                    return res
    except Exception:
        pass
    return None


def _write_update_cache(res: Dict[str, Any], local_commit: str = "") -> None:
    if not isinstance(res, dict) or res.get("error"):
        return
    path = os.path.join(tempfile.gettempdir(), ".pawchive_update_cache.json")
    try:
        cached_copy = dict(res)
        cached_copy["local_commit"] = str(local_commit or "")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"timestamp": time.time(), "result": cached_copy}, f)
    except Exception:
        pass


class UpdaterBridge(QObject):
    isCheckingChanged = Signal()
    updateAvailableChanged = Signal()
    statusChanged = Signal()
    infoChanged = Signal()
    launchingChanged = Signal()
    proxyChanged = Signal()

    # Internal worker-to-GUI queued marshalling signals
    _localInfoReady = Signal(dict)
    _checkResultReady = Signal(dict, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._is_checking = False
        self._update_available = False
        self._launching = False
        self._checked_once = False
        self._startup_check_scheduled = False
        self._status_message = ""
        self._info: Dict[str, Any] = {}

        saved_raw = us.get_saved_updater_proxy_raw()
        if saved_raw == us.DIRECT_PROXY_SENTINEL:
            self._proxy_url = us.DIRECT_PROXY_SENTINEL
            self._proxy_source = "direct"
            us.set_active_proxy(us.DIRECT_PROXY_SENTINEL, source="direct")
        else:
            p_url, p_src = us.resolve_proxy_with_source()
            self._proxy_url = p_url
            self._proxy_source = p_src
            us.set_active_proxy(p_url, source=p_src)

        self._localInfoReady.connect(self._on_local_info_ready)
        self._checkResultReady.connect(self._apply_update_result)

        # Quick version from version.json now; git commit is filled in off the UI thread
        data = us._read_version_file(us.get_app_dir())
        pkg_mgr = us.detect_package_manager() if us.is_compiled() else ""
        self._local_version = str(data.get("version") or "0.0.0")
        self._local_commit = ""
        self._current_version = us.version_display(self._local_version)
        self._edition = us.edition_label(not us.is_compiled(), package_manager=pkg_mgr)
        self._can_self_update = not bool(pkg_mgr)
        self._update_hint = us.managed_update_hint(pkg_mgr)

        threading.Thread(target=self._load_local_info, daemon=True, name="UpdaterLocalInfo").start()
        threading.Thread(target=us.cleanup_update_leftovers, daemon=True, name="UpdaterCleanup").start()

    def _load_local_info(self):
        try:
            info = us.get_local_version_info()
            self._localInfoReady.emit(info)
        except Exception as e:
            logger.debug(f"Couldn't read the local version: {e}", category="system")
            self._localInfoReady.emit({})

    @Slot(dict)
    def _on_local_info_ready(self, info: Dict[str, Any]):
        if info:
            self._local_version = str(info.get("version") or self._local_version)
            self._local_commit = str(info.get("commit") or "")
            self._current_version = str(info.get("display") or self._current_version)
            self._edition = str(info.get("edition_label") or self._edition)
            self._can_self_update = bool(info.get("can_self_update", True))
            self._update_hint = us.managed_update_hint(info.get("package_manager", ""))
            self.infoChanged.emit()
        if not self._startup_check_scheduled:
            self._startup_check_scheduled = True
            QTimer.singleShot(2500, lambda: self.checkForUpdates(True))

    def set_proxy(self, proxy_url: str):
        saved_raw = us.get_saved_updater_proxy_raw()
        if saved_raw == us.DIRECT_PROXY_SENTINEL:
            self._proxy_url = us.DIRECT_PROXY_SENTINEL
            self._proxy_source = "direct"
            us.set_active_proxy(us.DIRECT_PROXY_SENTINEL, source="direct")
        elif saved_raw:
            self._proxy_url = saved_raw
            self._proxy_source = "updater_setting"
            us.set_active_proxy(saved_raw, source="updater_setting")
        else:
            norm = us.normalize_proxy_url(proxy_url)
            self._proxy_url = norm
            self._proxy_source = "app_setting" if norm else ""
            us.set_active_proxy(norm, source=self._proxy_source)
        self.proxyChanged.emit()

    @Property(str, notify=proxyChanged)
    def updaterProxy(self) -> str:
        return self._proxy_url

    @Slot(str, bool)
    def setUpdaterProxy(self, proxy_url: str, recheck: bool = False):
        """Normalize, save, and apply an isolated updater proxy (port, URL, `'direct'`, or `''` for auto)."""
        raw_norm = us.normalize_proxy_url(proxy_url)
        us.save_updater_proxy(proxy_url)
        if raw_norm == us.DIRECT_PROXY_SENTINEL:
            self._proxy_url = us.DIRECT_PROXY_SENTINEL
            self._proxy_source = "direct"
            us.set_active_proxy(us.DIRECT_PROXY_SENTINEL, source="direct")
        elif raw_norm:
            self._proxy_url = raw_norm
            self._proxy_source = "updater_setting"
            us.set_active_proxy(raw_norm, source="updater_setting")
        else:
            p_url, p_src = us.resolve_proxy_with_source()
            self._proxy_url = p_url
            self._proxy_source = p_src
            us.set_active_proxy(p_url, source=p_src)
        self.proxyChanged.emit()
        logger.info(
            f"[Updater] Proxy updated: {self._proxy_url or 'auto/none'} (source={self._proxy_source or 'none'})",
            category="system",
        )
        if recheck:
            self.checkForUpdates(False)

    # ── Properties ────────────────────────────────────────────────────────────
    @Property(bool, notify=isCheckingChanged)
    def isChecking(self) -> bool:
        return self._is_checking

    @Property(bool, notify=updateAvailableChanged)
    def updateAvailable(self) -> bool:
        return self._update_available

    @Property(bool, notify=launchingChanged)
    def isLaunching(self) -> bool:
        return self._launching

    @Property(bool, notify=statusChanged)
    def checkedOnce(self) -> bool:
        return self._checked_once

    @Property(str, notify=statusChanged)
    def statusMessage(self) -> str:
        return self._status_message

    @Property(str, notify=infoChanged)
    def currentVersion(self) -> str:
        return self._current_version

    @Property(str, notify=infoChanged)
    def edition(self) -> str:
        return self._edition

    @Property(str, notify=infoChanged)
    def latestVersion(self) -> str:
        return self._info.get("remote_display", "") or self._info.get("remote_version", "")

    @Property(str, notify=infoChanged)
    def releaseNotes(self) -> str:
        return self._info.get("notes", "")

    @Property(str, notify=infoChanged)
    def releaseDate(self) -> str:
        return (self._info.get("published_at", "") or "")[:10]

    @Property(str, notify=infoChanged)
    def releaseUrl(self) -> str:
        return self._info.get("release_url", "")

    @Property(int, notify=infoChanged)
    def commitsBehind(self) -> int:
        return int(self._info.get("commits_behind") or 0)

    @Property(bool, constant=True)
    def isCompiled(self) -> bool:
        return us.is_compiled()

    @Property(bool, notify=infoChanged)
    def isSourceUpdate(self) -> bool:
        return self._info.get("kind", "") in ("source-git", "source-archive")

    @Property(bool, notify=infoChanged)
    def canSelfUpdate(self) -> bool:
        return self._can_self_update

    @Property(str, notify=infoChanged)
    def updateHint(self) -> str:
        return self._update_hint

    # ── Slots ─────────────────────────────────────────────────────────────────
    @Slot(bool)
    def checkForUpdates(self, silent: bool = False):
        """Check GitHub in the background and deliver results on the GUI thread."""
        if self._is_checking or self._launching:
            return

        if silent:
            cached = _read_update_cache(self._local_version, self._local_commit)
            if cached:
                self._apply_update_result(cached, True)
                return

        self._is_checking = True
        self.isCheckingChanged.emit()
        if not silent:
            self._status_message = "Checking for updates…"
            self.statusChanged.emit()

        proxy_snap = self._proxy_url
        commit_snap = self._local_commit

        def _worker():
            if proxy_snap == us.DIRECT_PROXY_SENTINEL:
                eff_p = us.DIRECT_PROXY_SENTINEL
                has_proxy = False
            elif proxy_snap:
                eff_p = proxy_snap
                has_proxy = True
            else:
                eff_p, _ = us.resolve_proxy_with_source()
                has_proxy = bool(eff_p)

            res = us.check_for_updates(
                timeout=15 if has_proxy else 12,
                proxy_url=eff_p,
                on_log=lambda m: logger.info(f"[Updater] {m}", category="system"),
            )
            if not res.get("error"):
                _write_update_cache(res, commit_snap)
            self._checkResultReady.emit(res, silent)

        threading.Thread(target=_worker, daemon=True, name="UpdateCheck").start()

    @Slot(dict, bool)
    def _apply_update_result(self, res: Dict[str, Any], silent: bool = False):
        self._info = res
        self._update_available = bool(res.get("update_available"))
        self._can_self_update = bool(res.get("can_self_update", self._can_self_update))
        if res.get("update_hint"):
            self._update_hint = str(res["update_hint"])
        self._checked_once = True
        if self._update_available:
            if self._can_self_update:
                self._status_message = f"Version {self.latestVersion} is ready to install."
            else:
                self._status_message = f"Version {self.latestVersion} is available."
            logger.info(f"Update available: {res.get('local_display')} -> {self.latestVersion}", category="system")
        elif res.get("error"):
            self._status_message = "Couldn't check for updates: " + str(res["error"])
            if silent:
                logger.info(f"[Startup Update Check] {self._status_message}", category="system")
            else:
                logger.warning(self._status_message, category="system")
        else:
            self._status_message = res.get("message") or "You're running the latest version."
        self._is_checking = False
        self.isCheckingChanged.emit()
        self.updateAvailableChanged.emit()
        self.infoChanged.emit()
        self.statusChanged.emit()

    @Slot()
    def startUpdate(self):
        """Start the updater, then close the app normally (the session is saved on the way out)."""
        if self._launching or not self._update_available:
            return
        try:
            if self._proxy_url == us.DIRECT_PROXY_SENTINEL:
                self._info["proxy_url"] = us.DIRECT_PROXY_SENTINEL
                self._info["proxy_source"] = "direct"
            else:
                self._info["proxy_url"] = self._proxy_url or us.resolve_proxy()
            plan_path = us.launch_updater(self._info)
        except Exception as e:
            self._status_message = f"The updater couldn't start: {e}"
            self.statusChanged.emit()
            logger.error(self._status_message, category="system")
            return
        self._launching = True
        self.launchingChanged.emit()
        logger.info(f"Updater started ({os.path.basename(os.path.dirname(plan_path))}); closing the app…", category="system")
        QTimer.singleShot(250, QCoreApplication.quit)

    @Slot()
    def openReleasePage(self):
        url = self._info.get("release_url") or f"https://github.com/{us.GITHUB_OWNER}/{us.GITHUB_REPO}/releases"
        QDesktopServices.openUrl(QUrl(url))

    @Slot()
    def dismissUpdate(self):
        """Hide the update badge for this session."""
        self._update_available = False
        self.updateAvailableChanged.emit()
