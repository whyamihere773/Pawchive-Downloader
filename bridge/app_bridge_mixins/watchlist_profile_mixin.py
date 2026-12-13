"""Watchlist Creator Profiles, Secondary Sources, Actor Directory & Legacy Adopter Mixin (Issue #58)."""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, List

from PySide6.QtCore import Slot

from bridge.app_bridge_mixins.signals_mixin import AppBridgeSignalsMixin
from core.actor_registry import (
    ActorRegistry,
    normalize_actor_list,
    normalize_secondary_source,
    normalize_social_link,
)
from core.filter_engine import FilterOptions
from core.logger import logger


def _app_bridge_mod():
    import bridge.app_bridge as _ab
    return _ab


class WatchlistProfileMixin(AppBridgeSignalsMixin):
    """Exposes creator profile enrichment, multi-source fallbacks, actors directory, and legacy adoption."""

    def _get_actor_registry(self) -> ActorRegistry:
        reg = getattr(self, "_actor_registry", None)
        if reg is None:
            cfg_dir = getattr(getattr(self, "session_manager", None), "config_dir", "") or "config"
            reg = ActorRegistry(cfg_dir)
            self._actor_registry = reg
        return reg

    @Slot(str, str, result="QVariantMap")
    def getWatchlistEntryProfile(self, userId: str, service: str) -> dict:
        entry = self._watchlist_manager._find(userId, service)
        if not entry:
            return {"ok": False}
        return {
            "ok": True,
            "userId": entry.user_id,
            "service": entry.service,
            "creatorName": entry.creator_name or entry.user_id,
            "username": str(getattr(entry, "username", "") or ""),
            "avatarPath": str(getattr(entry, "avatar_path", "") or ""),
            "socialLinks": list(getattr(entry, "social_links", None) or []),
            "actors": list(getattr(entry, "actors", None) or []),
            "secondarySources": list(getattr(entry, "secondary_sources", None) or []),
            "profileNotes": str(getattr(entry, "profile_notes", "") or ""),
        }

    @Slot(str, str, "QVariantMap", result="QVariantMap")
    def saveWatchlistEntryProfile(self, userId: str, service: str, payload: dict) -> dict:
        data = dict(payload or {})
        ok = self._watchlist_manager.update_profile(
            userId,
            service,
            username=data.get("username") if "username" in data else None,
            avatar_path=data.get("avatarPath") if "avatarPath" in data else None,
            social_links=data.get("socialLinks") if "socialLinks" in data else None,
            actors=data.get("actors") if "actors" in data else None,
            secondary_sources=data.get("secondarySources") if "secondarySources" in data else None,
            profile_notes=data.get("profileNotes") if "profileNotes" in data else None,
        )
        if not ok:
            return {"ok": False, "error": "Creator not found in Watchlist."}

        # Ensure any newly named actors exist in the local ActorRegistry
        reg = self._get_actor_registry()
        for actor_name in normalize_actor_list(data.get("actors") or []):
            if reg.get_actor(actor_name) is None:
                reg.upsert_actor(actor_name)

        self._watchlist_model.refresh()
        self.watchlistChanged.emit()
        self.actorsChanged.emit()
        return {"ok": True}

    @Slot(str, result="QVariantMap")
    def validateWatchlistSecondarySource(self, rawUrl: str) -> dict:
        res = normalize_secondary_source(rawUrl)
        if not res:
            return {
                "ok": False,
                "error": "Enter a valid creator URL (e.g. cum.st, coomerfans.com, or pawchive.pw).",
            }
        return {"ok": True, **res}

    @Slot(str, result="QVariantMap")
    def validateSocialLink(self, rawUrl: str) -> dict:
        res = normalize_social_link(rawUrl)
        if not res:
            return {"ok": False, "error": "Enter a valid URL (e.g. https://x.com/handle or instagram.com/handle)."}
        return {"ok": True, **res}

    @Slot(result=str)
    def browseProfileImageFile(self) -> str:
        """Open native image file picker for creator/actor profile portrait."""
        chosen, _ = _app_bridge_mod().QFileDialog.getOpenFileName(
            None,
            "Select Portrait Image",
            self._download_dir or os.path.expanduser("~"),
            "Images (*.png *.jpg *.jpeg *.webp *.avif *.bmp)",
        )
        return os.path.normpath(chosen) if chosen else ""

    @Slot(result=str)
    def browseLegacyDownloadsFolder(self) -> str:
        """Open native folder picker for pre-existing downloads to adopt."""
        chosen = _app_bridge_mod().QFileDialog.getExistingDirectory(
            None,
            "Select Folder of Pre-Existing Downloads to Adopt",
            self._download_dir or os.path.expanduser("~"),
        )
        return os.path.normpath(chosen) if chosen else ""

    @Slot(result="QVariantList")
    def getActorsDirectory(self) -> List[Dict[str, Any]]:
        """Return cross-creator actor directory aggregated from Watchlist + actors.json."""
        reg = self._get_actor_registry()
        return reg.build_actor_directory(self._watchlist_manager.get_all())

    @Slot(str, str, str, result=bool)
    def saveActorProfile(self, name: str, photoPath: str, notes: str = "") -> bool:
        reg = self._get_actor_registry()
        rec = reg.upsert_actor(name, photo_path=photoPath, notes=notes)
        if rec is None:
            return False
        self.actorsChanged.emit()
        return True

    @Slot(str, result=bool)
    def removeActorProfile(self, name: str) -> bool:
        reg = self._get_actor_registry()
        ok = reg.remove_actor(name)
        if ok:
            self.actorsChanged.emit()
        return ok

    @Slot(str, str, str, bool, bool)
    def runAdoptLegacyDownloads(
        self,
        userId: str,
        service: str,
        sourceDir: str,
        moveFiles: bool = False,
        dryRun: bool = True,
    ) -> None:
        """Scan or execute legacy download adoption for a Watchlist creator off the GUI thread."""
        entry = self._watchlist_manager._find(userId, service)
        if not entry:
            self.legacyAdoptFinished.emit({"ok": False, "error": "Creator not found in Watchlist."})
            return

        src_clean = os.path.normpath(
            (sourceDir or "").replace("file:///", "").replace("file://", "").strip()
        ) if (sourceDir or "").strip() else ""
        if not src_clean or not os.path.isdir(src_clean):
            self.legacyAdoptFinished.emit({"ok": False, "error": "Please select a valid existing source folder."})
            return

        target_dir = self.resolve_artist_download_dir(entry)
        base_opts = self._get_effective_watchlist_options(entry)
        options = FilterOptions.from_dict(base_opts.to_dict())

        cancel_ev = getattr(self, "_legacy_adopt_cancel", None)
        if cancel_ev is None:
            cancel_ev = threading.Event()
            self._legacy_adopt_cancel = cancel_ev
        cancel_ev.clear()

        def _worker():
            try:
                from core.legacy_library_adopter import adopt_legacy_folder_for_creator
                res = adopt_legacy_folder_for_creator(
                    entry,
                    source_dir=src_clean,
                    target_dir=target_dir,
                    api_client=self.api_client,
                    archive_manager=self.archive_manager,
                    options=options,
                    move_files=bool(moveFiles),
                    dry_run=bool(dryRun),
                    cancel_event=cancel_ev,
                    progress_callback=lambda msg: self._callOnGui.emit(
                        lambda m=msg: self.legacyAdoptProgress.emit(m)
                    ),
                )
            except Exception as ex:
                logger.error(f"[LegacyAdopt] Worker failed: {ex}", category="watchlist")
                res = {"ok": False, "dry_run": bool(dryRun), "error": str(ex)}

            def _done():
                if res.get("ok") and not dryRun and int(res.get("adopted_files") or 0) > 0:
                    self._watchlist_model.refresh()
                    self.watchlistChanged.emit()
                self.legacyAdoptFinished.emit(res)

            self._callOnGui.emit(_done)

        threading.Thread(target=_worker, name=f"LegacyAdopt_{userId}", daemon=True).start()

    @Slot()
    def cancelAdoptLegacyDownloads(self) -> None:
        ev = getattr(self, "_legacy_adopt_cancel", None)
        if ev is not None:
            ev.set()
