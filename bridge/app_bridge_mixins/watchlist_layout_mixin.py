"""Watchlist Local Layout & Online Rebuild Mixin for AppBridge.

Handles:
- Returning effective local & online options for `WatchlistLayoutModal`
- Offline local reorganization (folder structure, naming, Known/Tag/Manga folders,
  remove-words, `[service]` root rename, WebP compression, audio tags, sidecars,
  file timestamps, SHA-256 deduplication)
- Optional online follow-up (`missing_only` to download only files not on disk, or
  `full_redownload` to wipe and re-download the whole creator with the chosen settings).
"""

from __future__ import annotations

import copy
import os
import re
import threading
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Slot

from core.filter_engine import FilterOptions
from core.logger import logger
from core.parser import KemonoURLParser

_SERVICE_TAG_RE = re.compile(r"\s+\[([a-z0-9_-]+)\]$", re.IGNORECASE)

_BOOL_OPTION_KEYS = (
    "subfolder_per_post",
    "date_prefix",
    "file_index_prefix",
    "separate_by_known",
    "tag_folder_mode",
    "manga_mode",
    "set_file_mtime_to_post_date",
    "compress_to_webp",
    "write_sidecars",
    "write_audio_metadata",
    "skip_archives",
    "download_thumbnails_only",
    "download_dms",
    "download_embeds",
    "scan_content_images",
    "download_revisions",
    "save_post_metadata",
    "save_post_links",
    "skip_post_covers",
)

_STR_OPTION_KEYS = (
    "date_folder_mode",
    "group_file_type",
    "filename_template",
    "remove_words",
    "webp_quality",
    "sidecar_format",
    "sidecar_scope",
    "file_type",
    "exact_extensions",
    "characters",
    "character_scope",
    "skip_words",
    "date_after",
    "date_before",
    "min_file_size",
    "max_file_size",
    "pawchive_temp_files_mode",
)


def _format_local_summary(creator_name: str, res: Dict[str, Any]) -> str:
    if res.get("skipped_no_folder"):
        return f"No local download folder found on disk for {creator_name}."
    if not res.get("ok"):
        return f"Layout rebuild failed for {creator_name}: {res.get('error') or 'Unknown error'}"
    parts: List[str] = []
    moved = int(res.get("moved_files") or 0)
    renamed_root = int(res.get("renamed_root_dirs") or 0)
    webp = int(res.get("webp_converted") or 0)
    audio = int(res.get("audio_tagged") or 0)
    sidecars = int(res.get("sidecars_written") or 0)
    mtimes = int(res.get("timestamps_updated") or 0)
    dedup = int(res.get("deduplicated_files") or 0)
    cleaned = int(res.get("removed_empty_dirs") or 0)
    if renamed_root:
        parts.append("creator folder renamed")
    if moved:
        parts.append(f"{moved:,} file(s) moved")
    if webp:
        parts.append(f"{webp:,} converted to WebP")
    if audio:
        parts.append(f"{audio:,} audio tagged")
    if sidecars:
        parts.append(f"{sidecars:,} sidecar(s) written")
    if mtimes:
        parts.append(f"{mtimes:,} timestamp(s) updated")
    if dedup:
        parts.append(f"{dedup:,} duplicate(s) removed")
    if cleaned:
        parts.append(f"{cleaned:,} empty folder(s) removed")
    if not parts:
        return f"{creator_name} already matches your chosen settings."
    return f"Rebuilt layout for {creator_name}: " + ", ".join(parts)


class WatchlistLayoutMixin:
    """Domain mixin for Watchlist local layout reorganization + optional online sync/re-download."""

    @staticmethod
    def _apply_layout_overrides(
        base_opts: FilterOptions, overrides: Optional[Dict[str, Any]]
    ) -> FilterOptions:
        """Apply user-picked settings from WatchlistLayoutModal onto a FilterOptions copy."""
        d = base_opts.to_dict()
        if isinstance(overrides, dict):
            for k in _BOOL_OPTION_KEYS:
                if k in overrides:
                    d[k] = bool(overrides[k])
            for k in _STR_OPTION_KEYS:
                if k in overrides:
                    d[k] = str(overrides[k] if overrides[k] is not None else "")
        opts = FilterOptions.from_dict(d)
        if isinstance(overrides, dict) and "filename_style" in overrides:
            raw_fs = str(overrides["filename_style"] or "").strip()
            if raw_fs:
                opts.filename_style = raw_fs
        return opts

    @Slot(str, str, result="QVariantMap")
    def getWatchlistLayoutOptions(self, userId: str, service: str) -> dict:
        """Return current effective local + online options for a Watchlist creator (or global defaults)."""
        entry = self._watchlist_manager._find(userId, service) if (userId and service) else None
        eff = self._get_effective_watchlist_options(entry) if entry else self._get_filter_options()
        eff_dict = eff.to_dict()

        site_in_name = bool(getattr(self, "_site_in_folder_name", True))
        if entry is not None and entry.download_dir:
            base = os.path.basename(os.path.normpath(entry.download_dir))
            m = _SERVICE_TAG_RE.search(base)
            if m and m.group(1).lower() == str(entry.service or "").lower():
                site_in_name = True
            elif base:
                site_in_name = False

        out: Dict[str, Any] = {
            "creatorName": (entry.creator_name or entry.user_id) if entry else "",
            "service": entry.service if entry else "",
            "filename_style": "keep_current",
            "current_filename_style": str(eff_dict.get("filename_style", "post_title") or "post_title"),
            "site_in_folder_name": site_in_name,
            "deduplicate_by_hash": False,
            "online_action": "none",
        }
        for k in _BOOL_OPTION_KEYS:
            out[k] = bool(eff_dict.get(k, False))
        for k in _STR_OPTION_KEYS:
            out[k] = str(eff_dict.get(k, "") or "")
        if not out.get("date_folder_mode"):
            out["date_folder_mode"] = "none"
        if not out.get("group_file_type"):
            out["group_file_type"] = "none"
        if not out.get("filename_template"):
            out["filename_template"] = "{title} - {orig_name}"
        if not out.get("webp_quality"):
            out["webp_quality"] = "balanced"
        if not out.get("sidecar_format"):
            out["sidecar_format"] = "json"
        if not out.get("sidecar_scope"):
            out["sidecar_scope"] = "per_file"
        if not out.get("file_type"):
            out["file_type"] = "all"
        if not out.get("character_scope"):
            out["character_scope"] = "title"
        if not out.get("pawchive_temp_files_mode"):
            out["pawchive_temp_files_mode"] = "all"
        return out

    def _persist_layout_overrides(
        self,
        entry,
        overrides: Optional[Dict[str, Any]],
        *,
        save_to_global: bool = False,
    ) -> None:
        if not isinstance(overrides, dict):
            return
        if save_to_global:
            attr_map = {
                "subfolder_per_post": ("_subfolder_per_post", "subfolderPerPostChanged", bool),
                "date_prefix": ("_date_prefix", "datePrefixChanged", bool),
                "date_folder_mode": ("_date_folder_mode", "dateFolderModeChanged", str),
                "group_file_type": ("_group_file_type", "groupFileTypeChanged", str),
                "filename_template": ("_filename_template", "filenameTemplateChanged", str),
                "file_index_prefix": ("_file_index_prefix", "fileIndexPrefixChanged", bool),
                "separate_by_known": ("_separate_by_known", "separateByKnownChanged", bool),
                "tag_folder_mode": ("_tag_folder_mode", "tagFolderModeChanged", bool),
                "manga_mode": ("_manga_mode", "mangaModeChanged", bool),
                "remove_words": ("_remove_words", "removeWordsChanged", str),
                "site_in_folder_name": ("_site_in_folder_name", "siteInFolderNameChanged", bool),
                "set_file_mtime_to_post_date": ("_set_file_mtime_to_post_date", "setFileMtimeToPostDateChanged", bool),
                "compress_to_webp": ("_compress_to_webp", "compressToWebpChanged", bool),
                "webp_quality": ("_webp_quality", "webpQualityChanged", str),
                "write_sidecars": ("_write_sidecars", "writeSidecarsChanged", bool),
                "sidecar_format": ("_sidecar_format", "sidecarFormatChanged", str),
                "sidecar_scope": ("_sidecar_scope", "sidecarScopeChanged", str),
                "write_audio_metadata": ("_write_audio_metadata", "writeAudioMetadataChanged", bool),
                "file_type": ("_file_type", "fileTypeChanged", str),
                "exact_extensions": ("_exact_extensions", "exactExtensionsChanged", str),
                "characters": ("_characters", "charactersChanged", str),
                "character_scope": ("_character_scope", "characterScopeChanged", str),
                "skip_words": ("_skip_words", "skipWordsChanged", str),
                "skip_archives": ("_skip_archives", "skipArchivesChanged", bool),
                "download_thumbnails_only": ("_download_thumbnails_only", "downloadThumbnailsOnlyChanged", bool),
                "download_dms": ("_download_dms", "downloadDmsChanged", bool),
                "download_embeds": ("_download_embeds", "downloadEmbedsChanged", bool),
                "scan_content_images": ("_scan_content_images", "scanContentImagesChanged", bool),
                "download_revisions": ("_download_revisions", "downloadRevisionsChanged", bool),
                "save_post_metadata": ("_save_post_metadata", "savePostMetadataChanged", bool),
                "save_post_links": ("_save_post_links", "savePostLinksChanged", bool),
                "skip_post_covers": ("_skip_post_covers", "skipPostCoversChanged", bool),
                "date_after": ("_date_after", "dateAfterChanged", str),
                "date_before": ("_date_before", "dateBeforeChanged", str),
                "min_file_size": ("_min_file_size", "minFileSizeChanged", str),
                "max_file_size": ("_max_file_size", "maxFileSizeChanged", str),
                "pawchive_temp_files_mode": ("_pawchive_temp_files_mode", "pawchiveTempFilesModeChanged", str),
            }
            emitted = set()
            for key, (attr, sig_name, caster) in attr_map.items():
                if key in overrides and hasattr(self, attr):
                    val = caster(overrides[key] if overrides[key] is not None else ("" if caster is str else False))
                    setattr(self, attr, val)
                    emitted.add(sig_name)
            if "filename_style" in overrides and str(overrides["filename_style"] or "") not in ("", "keep_current"):
                self._filename_style = str(overrides["filename_style"])
                emitted.add("filenameStyleChanged")
            if "pawchive_temp_files_mode" in overrides:
                from core.filter_engine import normalize_pawchive_temp_files_mode
                norm_mode = normalize_pawchive_temp_files_mode(overrides["pawchive_temp_files_mode"])
                self._pawchive_temp_files_mode = norm_mode
                self._download_pawchive_temporary_files = norm_mode != "permanent_only"
                emitted.add("downloadPawchiveTemporaryFilesChanged")
            if hasattr(self, "saveSettings"):
                try:
                    self.saveSettings()
                except Exception:
                    pass
            elif hasattr(self, "save_settings"):
                try:
                    self.save_settings()
                except Exception:
                    pass
            for sig_name in emitted:
                sig = getattr(self, sig_name, None)
                if sig is not None:
                    sig.emit()
        elif entry is not None:
            eff = self._get_effective_watchlist_options(entry)
            merged = self._apply_layout_overrides(eff, overrides).to_dict()
            if str(merged.get("filename_style") or "") in ("", "keep_current"):
                merged["filename_style"] = str(eff.filename_style or "post_title")
            sanitized = FilterOptions.from_dict(merged).to_dict()
            sanitized["use_custom_settings"] = True
            self._watchlist_manager.update_entry_settings(
                entry.user_id, entry.service, options=sanitized
            )

    def _entry_with_temp_options(self, entry, overrides: Optional[Dict[str, Any]]):
        """Return a shallow copy of `entry` carrying `overrides` without mutating saved Watchlist settings."""
        if not overrides:
            return entry
        eff = self._get_effective_watchlist_options(entry)
        merged = self._apply_layout_overrides(eff, overrides).to_dict()
        if str(merged.get("filename_style") or "") in ("", "keep_current"):
            merged["filename_style"] = str(eff.filename_style or "post_title")
        sanitized = FilterOptions.from_dict(merged).to_dict()
        sanitized["use_custom_settings"] = True
        cloned = copy.copy(entry)
        cloned.options = sanitized
        return cloned

    def _queue_online_rebuild_entries(
        self,
        entries: List[Any],
        *,
        overrides: Optional[Dict[str, Any]],
        save_settings: bool,
        online_action: str,
    ) -> int:
        """Queue online downloads for Watchlist entries (`missing_only` or `full_redownload`)."""
        is_full = (online_action == "full_redownload")
        disk_sync = "all" if is_full else "missing_only"
        queued = 0

        for ent in entries:
            parsed = KemonoURLParser.parse(ent.url or "")
            if not parsed.is_valid:
                continue
            if hasattr(self, "_refuse_if_disabled") and self._refuse_if_disabled(ent.url):
                continue

            run_entry = ent if save_settings else self._entry_with_temp_options(ent, overrides)
            self._drop_creator_from_queue(parsed.service, parsed.user_id)
            _, identity_key, _, display_name = self._get_link_identity(parsed)
            self._queued_links.add(identity_key)
            queued += 1

            if not self._is_downloading:
                self._has_error = False
                self.hasErrorChanged.emit()
                self._is_downloading = True
                self.isDownloadingChanged.emit()
                self.isPausedChanged.emit()
                self._status_text = (
                    f"Re-downloading {ent.creator_name or display_name}..."
                    if is_full
                    else f"Checking missing files for {ent.creator_name or display_name}..."
                )
                self.statusTextChanged.emit()

            active_bids = set(self.downloader.active_batch_ids_for(parsed.user_id, parsed.service))

            def _launch(p=parsed, e_real=ent, e_run=run_entry, bids=active_bids, wipe=is_full, mode=disk_sync):
                if bids:
                    self.downloader.quiesce_batches(bids, mode="cancel", timeout=15.0)
                    if self._queue_model:
                        self._callOnGui.emit(lambda b_list=bids: [self._queue_model.removeBatch(b) for b in b_list])
                if wipe:
                    self._wipe_creator_before_redownload(e_real)
                self._async_fetch_and_start(
                    p,
                    True,
                    force_redownload=wipe,
                    from_watchlist=True,
                    watchlist_entry=e_run,
                    disk_sync_mode=mode,
                )

            threading.Thread(
                target=_launch,
                daemon=True,
                name=f"WatchlistOnlineRebuild_{parsed.user_id}",
            ).start()

        return queued

    @Slot(str, str)
    def reorganizeWatchlistArtist(self, userId: str, service: str):
        """Reorganize a single Watchlist creator's local files on disk to match current folder/naming settings."""
        self._start_reorganize_watchlist_artist(userId, service, overrides=None, save_settings=False)

    @Slot(str, str, "QVariantMap", bool)
    def reorganizeWatchlistArtistWithOptions(
        self,
        userId: str,
        service: str,
        layoutOptions: dict,
        saveSettings: bool = False,
    ):
        """Reorganize a single Watchlist creator using settings chosen in WatchlistLayoutModal."""
        self._start_reorganize_watchlist_artist(
            userId, service, overrides=dict(layoutOptions or {}), save_settings=bool(saveSettings)
        )

    def _start_reorganize_watchlist_artist(
        self,
        userId: str,
        service: str,
        *,
        overrides: Optional[Dict[str, Any]],
        save_settings: bool,
    ):
        entry = self._watchlist_manager._find(userId, service)
        if not entry:
            self.watchlistArtistRebuilt.emit(userId, service, "Creator not found in watchlist.")
            return
        active = getattr(self, "_watchlist_rebuilding_keys", None)
        if active is None:
            active = set()
            self._watchlist_rebuilding_keys = active
        key = (str(userId), str(service).lower())
        if key in active:
            return

        ov = dict(overrides or {}) if overrides is not None else None
        online_action = str((ov or {}).get("online_action") or "none").strip().lower()
        if online_action not in ("none", "missing_only", "full_redownload"):
            online_action = "none"

        if save_settings and ov:
            self._persist_layout_overrides(entry, ov, save_to_global=False)

        # Full re-download wipes disk anyway — no need to reorganize old files first
        if online_action == "full_redownload":
            if ov and "site_in_folder_name" in ov:
                self._site_in_folder_name = bool(ov["site_in_folder_name"])
            queued = self._queue_online_rebuild_entries(
                [entry], overrides=ov, save_settings=save_settings, online_action="full_redownload"
            )
            msg = (
                f"Wiping & re-downloading {entry.creator_name} with your chosen settings."
                if queued
                else f"Could not start re-download for {entry.creator_name}."
            )
            self.watchlistArtistRebuilt.emit(userId, service, msg)
            return

        active.add(key)
        self.watchlistArtistRebuilding.emit(userId, service, True)

        site_in_opt = bool(ov["site_in_folder_name"]) if (ov and "site_in_folder_name" in ov) else None
        dedup_opt = bool(ov.get("deduplicate_by_hash", False)) if ov else False

        def _worker():
            from core.watchlist_layout_rebuilder import reorganize_watchlist_entry_layout
            try:
                base_opts = self._get_effective_watchlist_options(entry)
                opts = self._apply_layout_overrides(base_opts, ov)
                res = reorganize_watchlist_entry_layout(
                    entry=entry,
                    options=opts,
                    archive_manager=self.archive_manager,
                    known_manager=getattr(self, "known_manager", None),
                    watchlist_manager=self._watchlist_manager,
                    site_in_folder_name=site_in_opt,
                    deduplicate_by_hash=dedup_opt,
                )
            except Exception as ex:
                res = {"ok": False, "creator_name": entry.creator_name, "error": str(ex)}

            def _finish():
                active.discard(key)
                self.watchlistArtistRebuilding.emit(userId, service, False)
                msg = _format_local_summary(entry.creator_name, res)
                if online_action == "missing_only":
                    queued = self._queue_online_rebuild_entries(
                        [entry], overrides=ov, save_settings=save_settings, online_action="missing_only"
                    )
                    if queued:
                        msg += " — Downloading missing/new files not on disk…"
                self.archiveRecordCountChanged.emit()
                self.archiveUpdated.emit()
                self._watchlist_model.refresh()
                self.watchlistArtistRebuilt.emit(userId, service, msg)

            self._callOnGui.emit(_finish)

        threading.Thread(target=_worker, name=f"WatchlistLayout_{userId}", daemon=True).start()

    @Slot()
    @Slot(bool)
    def reorganizeAllWatchlist(self, filtered_only: bool = True):
        """Reorganize local folders for all (or filtered) Watchlist creators to match current settings."""
        self._start_reorganize_all_watchlist(filtered_only=filtered_only, overrides=None, save_settings=False)

    @Slot(bool, "QVariantMap", bool)
    def reorganizeAllWatchlistWithOptions(
        self,
        filtered_only: bool,
        layoutOptions: dict,
        saveSettings: bool = False,
    ):
        """Reorganize local folders for all (or filtered) Watchlist creators using settings chosen in modal."""
        self._start_reorganize_all_watchlist(
            filtered_only=bool(filtered_only),
            overrides=dict(layoutOptions or {}),
            save_settings=bool(saveSettings),
        )

    def _start_reorganize_all_watchlist(
        self,
        *,
        filtered_only: bool,
        overrides: Optional[Dict[str, Any]],
        save_settings: bool,
    ):
        cancel_ev = getattr(self, "_watchlist_rebuild_cancel", None)
        if cancel_ev is not None:
            cancel_ev.set()
            logger.info("Watchlist layout rebuild stop requested.", category="watchlist")
            return

        if filtered_only and getattr(self, "_watchlist_model", None):
            model = self._watchlist_model
            if model._service_filter != "all" or model._search_text:
                entries = list(model._display_entries)
            else:
                entries = list(self._watchlist_manager.entries)
        else:
            entries = list(self._watchlist_manager.entries)

        ov = dict(overrides or {}) if overrides is not None else None
        online_action = str((ov or {}).get("online_action") or "none").strip().lower()
        if online_action not in ("none", "missing_only", "full_redownload"):
            online_action = "none"

        if save_settings and ov:
            self._persist_layout_overrides(None, ov, save_to_global=True)

        if online_action == "full_redownload":
            if not entries:
                self.watchlistRebuildFinished.emit("No Watchlist creators selected to re-download.")
                return
            queued = self._queue_online_rebuild_entries(
                entries, overrides=ov, save_settings=save_settings, online_action="full_redownload"
            )
            self.watchlistRebuildFinished.emit(
                f"Queued full re-download for {queued:,} creator(s) with your chosen settings."
            )
            return

        targets = [
            e for e in entries
            if any(d and os.path.isdir(d) for d in [e.download_dir, *(e.download_dirs or [])])
        ]
        if not targets and online_action == "none":
            self.watchlistRebuildFinished.emit("No Watchlist creators have an existing download folder on disk.")
            return

        ev = threading.Event()
        self._watchlist_rebuild_cancel = ev
        self.watchlistRebuildStarted.emit()
        self.watchlistRebuildProgress.emit(0, len(targets), "")

        site_in_opt = bool(ov["site_in_folder_name"]) if (ov and "site_in_folder_name" in ov) else None
        dedup_opt = bool(ov.get("deduplicate_by_hash", False)) if ov else False

        def _worker():
            from core.watchlist_layout_rebuilder import reorganize_watchlist_entry_layout
            total = len(targets)
            totals = {
                "moved": 0, "webp": 0, "audio": 0, "sidecars": 0,
                "mtimes": 0, "dedup": 0, "cleaned": 0, "renamed_root": 0,
            }
            done = 0
            try:
                for idx, ent in enumerate(targets, 1):
                    if ev.is_set():
                        break
                    uid_e, svc_e, name_e = str(ent.user_id), str(ent.service), str(ent.creator_name or ent.user_id)
                    self._callOnGui.emit(lambda u=uid_e, s=svc_e, i=idx - 1, t=total, n=name_e: (
                        self.watchlistArtistRebuilding.emit(u, s, True),
                        self.watchlistRebuildProgress.emit(i, t, n),
                    ))
                    try:
                        base_opts = self._get_effective_watchlist_options(ent)
                        opts = self._apply_layout_overrides(base_opts, ov)
                        res = reorganize_watchlist_entry_layout(
                            entry=ent,
                            options=opts,
                            archive_manager=self.archive_manager,
                            known_manager=getattr(self, "known_manager", None),
                            watchlist_manager=self._watchlist_manager,
                            site_in_folder_name=site_in_opt,
                            deduplicate_by_hash=dedup_opt,
                            cancel_event=ev,
                        )
                    except Exception as ex:
                        logger.warning(f"[WatchlistLayout] Error reorganizing {name_e}: {ex}", category="watchlist")
                        res = {}
                    done = idx
                    totals["moved"] += int(res.get("moved_files") or 0)
                    totals["webp"] += int(res.get("webp_converted") or 0)
                    totals["audio"] += int(res.get("audio_tagged") or 0)
                    totals["sidecars"] += int(res.get("sidecars_written") or 0)
                    totals["mtimes"] += int(res.get("timestamps_updated") or 0)
                    totals["dedup"] += int(res.get("deduplicated_files") or 0)
                    totals["cleaned"] += int(res.get("removed_empty_dirs") or 0)
                    totals["renamed_root"] += int(res.get("renamed_root_dirs") or 0)

                    self._callOnGui.emit(lambda u=uid_e, s=svc_e, d=done, t=total, n=name_e: (
                        self.watchlistArtistRebuilding.emit(u, s, False),
                        self.watchlistRebuildProgress.emit(d, t, n),
                    ))
            finally:
                stopped = ev.is_set()

                def _finish_all():
                    self._watchlist_rebuild_cancel = None
                    self.archiveRecordCountChanged.emit()
                    self.archiveUpdated.emit()
                    self._watchlist_model.refresh()
                    prefix = "Stopped layout rebuild" if stopped else "Layout rebuild complete"
                    details = [f"{totals['moved']:,} file(s) moved"]
                    if totals["webp"]:
                        details.append(f"{totals['webp']:,} WebP")
                    if totals["audio"]:
                        details.append(f"{totals['audio']:,} audio tagged")
                    if totals["sidecars"]:
                        details.append(f"{totals['sidecars']:,} sidecar(s)")
                    if totals["mtimes"]:
                        details.append(f"{totals['mtimes']:,} timestamp(s)")
                    if totals["dedup"]:
                        details.append(f"{totals['dedup']:,} duplicate(s) removed")
                    details.append(f"{totals['cleaned']:,} empty folder(s) removed")
                    summary_msg = f"{prefix}: {done}/{total} creator(s) — " + ", ".join(details)
                    if not stopped and online_action == "missing_only":
                        queued = self._queue_online_rebuild_entries(
                            entries, overrides=ov, save_settings=save_settings, online_action="missing_only"
                        )
                        if queued:
                            summary_msg += f" — Downloading missing/new files for {queued:,} creator(s)…"
                    self.watchlistRebuildFinished.emit(summary_msg)

                self._callOnGui.emit(_finish_all)

        threading.Thread(target=_worker, name="WatchlistLayoutAll", daemon=True).start()
