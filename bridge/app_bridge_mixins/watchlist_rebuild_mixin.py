"""Watchlist Disk-to-Posts Rebuild & Gap-Repair Mixin for AppBridge."""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, List, Optional, Tuple

from PySide6.QtCore import Slot

from bridge.app_bridge_mixins.signals_mixin import AppBridgeSignalsMixin
from core import folder_naming
from core.downloader import BatchBuildContext
from core.filter_engine import FilterOptions
from core.logger import logger
from core.parser import KemonoURLParser, URLParseResult


def _build_rebuild_summary_payload(cache_rec: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Build a lightweight QML-safe summary dictionary for a creator's rebuild gaps."""
    if not cache_rec:
        return {
            "hasGaps": False,
            "missingPosts": 0,
            "partialPosts": 0,
            "missingOnlyFiles": 0,
            "partialMissingFiles": 0,
            "totalMissingFiles": 0,
            "completePosts": 0,
            "onlinePosts": 0,
            "matchedFiles": 0,
        }
    missing_posts = int(cache_rec.get("missing_posts_count") or 0)
    partial_posts = int(cache_rec.get("partial_posts_count") or 0)
    missing_only_files = int(cache_rec.get("missing_only_files") or 0)
    partial_missing_files = int(cache_rec.get("partial_missing_files") or 0)
    total_missing_files = missing_only_files + partial_missing_files
    return {
        "hasGaps": (missing_posts + partial_posts) > 0,
        "missingPosts": missing_posts,
        "partialPosts": partial_posts,
        "missingOnlyFiles": missing_only_files,
        "partialMissingFiles": partial_missing_files,
        "totalMissingFiles": total_missing_files,
        "completePosts": int(cache_rec.get("complete_posts") or 0),
        "onlinePosts": int(cache_rec.get("online_posts") or 0),
        "matchedFiles": int(cache_rec.get("matched_files") or 0),
    }


class WatchlistRebuildMixin(AppBridgeSignalsMixin):
    """Handles Watchlist disk rebuilds and targeted queueing of missing / mismatched posts."""

    def _rebuild_gaps_store(self) -> Dict[Tuple[str, str], Dict[str, Any]]:
        store = getattr(self, "_watchlist_rebuild_gaps", None)
        if store is None:
            store = {}
            self._watchlist_rebuild_gaps = store
        return store

    def _store_rebuild_gaps(self, userId: str, service: str, res: Dict[str, Any]) -> Dict[str, Any]:
        key = (str(userId), str(service).lower())
        store = self._rebuild_gaps_store()
        if not res or not res.get("ok") or res.get("skipped_no_folder"):
            store.pop(key, None)
            return _build_rebuild_summary_payload(None)

        missing_objs = list(res.get("missing_post_objects") or [])
        partial_objs = list(res.get("partial_post_objects") or [])
        missing_cnt = len(missing_objs)
        partial_cnt = len(partial_objs)

        if missing_cnt == 0 and partial_cnt == 0:
            store.pop(key, None)
            return _build_rebuild_summary_payload({
                "missing_posts_count": 0,
                "partial_posts_count": 0,
                "missing_only_files": 0,
                "partial_missing_files": 0,
                "complete_posts": int(res.get("complete_posts") or 0),
                "online_posts": int(res.get("online_posts") or 0),
                "matched_files": int(res.get("matched_files") or 0),
            })

        rec = {
            "missing_posts": missing_objs,
            "partial_posts": partial_objs,
            "missing_posts_count": missing_cnt,
            "partial_posts_count": partial_cnt,
            "missing_only_files": int(res.get("missing_only_files") or 0),
            "partial_missing_files": int(res.get("partial_missing_files") or 0),
            "complete_posts": int(res.get("complete_posts") or 0),
            "online_posts": int(res.get("online_posts") or 0),
            "matched_files": int(res.get("matched_files") or 0),
        }
        store[key] = rec
        return _build_rebuild_summary_payload(rec)

    @Slot(str, str)
    def dismissWatchlistRebuildGaps(self, userId: str, service: str):
        """Clear the rebuild missing/partial summary badge for a creator."""
        key = (str(userId), str(service).lower())
        self._rebuild_gaps_store().pop(key, None)
        self.watchlistArtistRebuildSummary.emit(userId, service, _build_rebuild_summary_payload(None))

    @Slot(str, str)
    def rebuildWatchlistArtist(self, userId: str, service: str):
        """Scan a single Watchlist creator's folder(s) on disk and match files against online posts."""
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
        active.add(key)
        self.watchlistArtistRebuilding.emit(userId, service, True)

        def _worker():
            from core.watchlist_rebuilder import rebuild_watchlist_entry
            try:
                res = rebuild_watchlist_entry(
                    entry=entry,
                    api_client=self.api_client,
                    archive_manager=self.archive_manager,
                )
            except Exception as ex:
                res = {"ok": False, "creator_name": entry.creator_name, "error": str(ex)}

            def _finish():
                active.discard(key)
                self.watchlistArtistRebuilding.emit(userId, service, False)
                payload = self._store_rebuild_gaps(userId, service, res)
                if res.get("skipped_no_folder"):
                    msg = f"No local download folder found on disk for {entry.creator_name}."
                elif not res.get("ok"):
                    msg = f"Rebuild failed for {entry.creator_name}: {res.get('error') or 'Unknown error'}"
                else:
                    msg = (
                        f"Rebuilt {entry.creator_name}: {res.get('matched_files', 0):,} file(s) matched "
                        f"across {res.get('matched_posts', 0):,}/{res.get('online_posts', 0):,} posts "
                        f"({res.get('complete_posts', 0):,} complete, {res.get('partial_posts', 0):,} partial, "
                        f"{res.get('missing_posts', 0):,} missing)"
                    )
                self.archiveRecordCountChanged.emit()
                self.archiveUpdated.emit()
                self.watchlistArtistRebuildSummary.emit(userId, service, payload)
                self.watchlistArtistRebuilt.emit(userId, service, msg)

            self._callOnGui.emit(_finish)

        threading.Thread(target=_worker, name=f"WatchlistRebuild_{userId}", daemon=True).start()

    @Slot()
    @Slot(bool)
    def rebuildAllWatchlist(self, filtered_only: bool = True):
        """Scan on-disk folders for all (or filtered) Watchlist creators and match them with online posts.
        Clicking again while running cancels cleanly after the current creator."""
        cancel_ev = getattr(self, "_watchlist_rebuild_cancel", None)
        if cancel_ev is not None:
            cancel_ev.set()
            logger.info("Watchlist disk rebuild stop requested.", category="watchlist")
            return

        if filtered_only and getattr(self, "_watchlist_model", None):
            model = self._watchlist_model
            if model._service_filter != "all" or model._search_text:
                entries = list(model._display_entries)
            else:
                entries = list(self._watchlist_manager.entries)
        else:
            entries = list(self._watchlist_manager.entries)

        from core.providers import is_disabled
        targets = [
            e for e in entries
            if not is_disabled(e.url or e.domain)
            and any(d and os.path.isdir(d) for d in [e.download_dir, *(e.download_dirs or [])])
        ]
        if not targets:
            self.watchlistRebuildFinished.emit("No Watchlist creators have an existing download folder on disk.")
            return

        ev = threading.Event()
        self._watchlist_rebuild_cancel = ev
        self.watchlistRebuildStarted.emit()
        self.watchlistRebuildProgress.emit(0, len(targets), "")

        def _worker():
            from core.watchlist_rebuilder import rebuild_watchlist_entry
            total = len(targets)
            tot_files = 0
            tot_posts = 0
            tot_complete = 0
            tot_partial = 0
            tot_missing = 0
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
                        res = rebuild_watchlist_entry(
                            entry=ent,
                            api_client=self.api_client,
                            archive_manager=self.archive_manager,
                            cancel_event=ev,
                        )
                    except Exception as ex:
                        logger.warning(f"[WatchlistRebuild] Error rebuilding {name_e}: {ex}", category="watchlist")
                        res = {}
                    done = idx
                    tot_files += int(res.get("matched_files") or 0)
                    tot_posts += int(res.get("matched_posts") or 0)
                    tot_complete += int(res.get("complete_posts") or 0)
                    tot_partial += int(res.get("partial_posts") or 0)
                    tot_missing += int(res.get("missing_posts") or 0)

                    def _emit_artist_done(u=uid_e, s=svc_e, d=done, t=total, n=name_e, r=res):
                        payload = self._store_rebuild_gaps(u, s, r)
                        self.watchlistArtistRebuilding.emit(u, s, False)
                        self.watchlistArtistRebuildSummary.emit(u, s, payload)
                        self.watchlistRebuildProgress.emit(d, t, n)

                    self._callOnGui.emit(_emit_artist_done)
            finally:
                stopped = ev.is_set()

                def _finish_all():
                    self._watchlist_rebuild_cancel = None
                    self.archiveRecordCountChanged.emit()
                    self.archiveUpdated.emit()
                    prefix = "Stopped rebuild" if stopped else "Rebuild complete"
                    summary_msg = (
                        f"{prefix}: {done}/{total} creator(s) — {tot_files:,} file(s) matched "
                        f"across {tot_posts:,} posts ({tot_complete:,} complete, {tot_partial:,} partial, "
                        f"{tot_missing:,} missing)"
                    )
                    self.watchlistRebuildFinished.emit(summary_msg)

                self._callOnGui.emit(_finish_all)

        threading.Thread(target=_worker, name="WatchlistRebuildAll", daemon=True).start()

    @Slot(str, str, str)
    def downloadWatchlistRebuildGaps(self, userId: str, service: str, mode: str = "both"):
        """Queue missing and/or incomplete (mismatched) posts discovered by Watchlist Rebuild.

        `mode` must be `"both"`, `"partial"`, or `"missing"`.
        """
        norm_mode = (mode or "both").strip().lower()
        if norm_mode not in ("both", "partial", "missing"):
            norm_mode = "both"

        entry = self._watchlist_manager._find(userId, service)
        if not entry:
            self.watchlistArtistRebuilt.emit(userId, service, "Creator not found in watchlist.")
            return
        if self._refuse_if_disabled(entry.url or entry.domain, context="watchlist"):
            return

        key = (str(userId), str(service).lower())
        rec = self._rebuild_gaps_store().get(key)
        if not rec:
            self.watchlistArtistRebuilt.emit(
                userId, service, f"No rebuild gaps cached for {entry.creator_name}. Run Rebuild first."
            )
            return

        partial_posts = list(rec.get("partial_posts") or [])
        missing_posts = list(rec.get("missing_posts") or [])

        if norm_mode == "partial":
            selected_posts = partial_posts
            mode_label = "incomplete/mismatched"
        elif norm_mode == "missing":
            selected_posts = missing_posts
            mode_label = "missing"
        else:
            selected_posts = partial_posts + missing_posts
            mode_label = "missing & incomplete"

        if not selected_posts:
            self.watchlistArtistRebuilt.emit(
                userId, service, f"No {mode_label} posts left to download for {entry.creator_name}."
            )
            return

        logger.info(
            f"[WatchlistRebuild] Queueing {len(selected_posts)} {mode_label} post(s) for {entry.creator_name!r}...",
            category="watchlist",
        )

        def _worker():
            try:
                base_opts = self._get_effective_watchlist_options(entry)
                options = FilterOptions.from_dict(base_opts.to_dict())
                options.disk_sync_mode = "missing_or_mismatched"

                artist_folder = self.resolve_artist_download_dir(entry)
                base_download_dir = (
                    os.path.dirname(artist_folder)
                    if os.path.isabs(artist_folder)
                    else self._download_dir
                )
                batch_id = f"wl_rebuild_{norm_mode}_{entry.service}_{entry.user_id}"
                wl_parsed = KemonoURLParser.parse(getattr(entry, "url", "") or "")
                if not wl_parsed.is_valid:
                    wl_parsed = URLParseResult(
                        is_valid=True,
                        raw_url=getattr(entry, "url", "") or "",
                        domain=entry.domain,
                        service=entry.service,
                        user_id=entry.user_id,
                    )

                wl_prog = lambda cur, tot, txt: self._update_scan_progress(txt, cur, tot)  # noqa: E731
                # Group gap posts by their source domain (supports master + secondary fallback sources)
                from collections import defaultdict
                posts_by_src = defaultdict(list)
                for p in selected_posts:
                    src_dom = str(p.get("_source_domain") or entry.domain or "").strip()
                    src_svc = str(p.get("_source_service") or entry.service or "").strip()
                    src_uid = str(p.get("_source_user_id") or entry.user_id or "").strip()
                    posts_by_src[(src_dom, src_svc, src_uid)].append(p)

                tasks = []
                unimp_info = {"files": 0, "posts": 0}
                unimp_tasks = []
                for (src_dom, src_svc, src_uid), src_posts in posts_by_src.items():
                    t_chunk = self.downloader.build_tasks_from_posts(
                        posts=src_posts,
                        creator_name=entry.creator_name,
                        service=src_svc or entry.service,
                        domain=src_dom or entry.domain,
                        base_dir=base_download_dir,
                        options=options,
                        batch_id=batch_id,
                        artist_dir=artist_folder,
                        user_id=src_uid or entry.user_id,
                        progress_callback=wl_prog,
                    )
                    tasks.extend(t_chunk or [])
                    chunk_unimp = dict(getattr(self.downloader, "last_build_unimported", {}) or {})
                    unimp_info["files"] += int(chunk_unimp.get("files", 0) or 0)
                    unimp_info["posts"] += int(chunk_unimp.get("posts", 0) or 0)
                    unimp_tasks.extend(list(getattr(self.downloader, "last_build_unimported_tasks", []) or []))

                if tasks:
                    self.downloader.register_batch_context(
                        BatchBuildContext(
                            batch_id=batch_id,
                            parsed=wl_parsed,
                            creator_name=entry.creator_name or entry.user_id,
                            service=entry.service,
                            user_id=entry.user_id,
                            domain=entry.domain,
                            base_dir=base_download_dir,
                            artist_dir=artist_folder,
                            from_watchlist=True,
                            custom_folder=bool(getattr(entry, "custom_folder", False)),
                            posts=list(selected_posts),
                            fetched_dms=False,
                            scan_page_start=1,
                            scan_page_end=999999,
                            applied_options=options,
                            applied_download_dir=str(self._download_dir or ""),
                            applied_site_in_folder_name=bool(folder_naming.include_service),
                        )
                    )
                    queued_tasks = list(tasks) + unimp_tasks
                    self._appendTasksSignal.emit(queued_tasks)
                    self.downloader.append_tasks(
                        queued_tasks,
                        options=options,
                        cookie_str=self._cookie_string,
                        progress_callback=wl_prog,
                    )
                    logger.success(
                        f"[WatchlistRebuild] Queued {len(tasks):,} {mode_label} file(s) across "
                        f"{len(selected_posts):,} post(s) for {entry.creator_name!r}.",
                        category="watchlist",
                    )

                def _finish_queue():
                    if tasks and not self._is_downloading and self.downloader._is_running:
                        self._is_downloading = True
                        self.isDownloadingChanged.emit()
                        self._status_text = f"Downloading {mode_label} files for {entry.creator_name}..."
                        self.statusTextChanged.emit()

                    # Clear only the bucket(s) that were just queued so remaining bucket stays actionable
                    cur_rec = self._rebuild_gaps_store().get(key)
                    if cur_rec:
                        if norm_mode in ("both", "partial"):
                            cur_rec["partial_posts"] = []
                            cur_rec["partial_posts_count"] = 0
                            cur_rec["partial_missing_files"] = 0
                        if norm_mode in ("both", "missing"):
                            cur_rec["missing_posts"] = []
                            cur_rec["missing_posts_count"] = 0
                            cur_rec["missing_only_files"] = 0
                        if cur_rec["partial_posts_count"] == 0 and cur_rec["missing_posts_count"] == 0:
                            self._rebuild_gaps_store().pop(key, None)
                            cur_rec = None
                    self.watchlistArtistRebuildSummary.emit(
                        userId, service, _build_rebuild_summary_payload(cur_rec)
                    )

                    if tasks:
                        msg = (
                            f"Queued {len(tasks):,} {mode_label} file(s) "
                            f"({len(selected_posts):,} post(s)) for {entry.creator_name}"
                        )
                    elif int(unimp_info.get("files", 0) or 0) > 0:
                        msg = (
                            f"No downloadable files queued for {entry.creator_name} "
                            "(remaining files are not imported on Pawchive yet)"
                        )
                    else:
                        msg = (
                            f"No downloadable {mode_label} files matched current filters for {entry.creator_name}"
                        )
                    self.watchlistArtistRebuilt.emit(userId, service, msg)

                self._callOnGui.emit(_finish_queue)
            except Exception as ex:
                logger.error(
                    f"[WatchlistRebuild] Failed queueing {mode_label} posts for {entry.creator_name!r}: {ex}",
                    category="watchlist",
                )
                self._callOnGui.emit(
                    lambda e=str(ex): self.watchlistArtistRebuilt.emit(
                        userId, service, f"Queue failed for {entry.creator_name}: {e}"
                    )
                )

        threading.Thread(
            target=_worker,
            name=f"WatchlistRebuildRepair_{userId}",
            daemon=True,
        ).start()
