"""
Watchlist Qt Model
Exposes the WatchlistManager's entries as a QAbstractListModel so QML
ListView and Repeater can bind to them reactively.

Built for big watchlists (100k creators): the counts are worked out once per rebuild, each cell read
returns only the field asked for, big lists are filtered and sorted in the background, a rebuild that
keeps the order updates the rows in place (no reset: the list keeps its scroll position), and one
creator's check result updates just its row.
"""

from __future__ import annotations

import os
import threading
from operator import itemgetter
from typing import Dict, List, Optional, Set, Tuple

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt, Signal, Slot, Property, QThread, QTimer

from core.filter_options import normalize_post_date_ymd, safe_int


def _file_count(p: dict) -> int:
    f = p.get("file")
    atts = [a for a in (p.get("attachments") or p.get("media") or []) if isinstance(a, dict) and (a.get("path") or a.get("storageKey"))]
    f_path = (f.get("path") or f.get("storageKey") or "").strip().lower() if isinstance(f, dict) else ""
    att_paths = {(a.get("path") or a.get("storageKey") or "").strip().lower() for a in atts}
    unique = len(att_paths)
    if f_path and f_path not in att_paths:
        unique += 1
    return unique or (1 if f else len(atts))


def _posts_for_qml(e) -> list:
    return [
        {
            "id": str(p.get("id", "")),
            "title": str(p.get("title") or p.get("captionText") or p.get("caption") or "Untitled").strip(),
            "published": normalize_post_date_ymd(p.get("published") or p.get("added") or p.get("createdAt"), fallback=""),
            "fileCount": _file_count(p),
        }
        for p in getattr(e, "cached_new_posts", None) or []
    ]


def _download_dirs(e) -> list:
    d_dirs = list(getattr(e, "download_dirs", []) or [])
    if e.download_dir and e.download_dir not in d_dirs:
        d_dirs.insert(0, e.download_dir)
    return d_dirs


def _provider(e) -> str:
    dom = (getattr(e, "domain", "") or "").lower()
    if "cum.st" in dom or "cumst" in dom:
        return "cumst"
    if "coomerfans" in dom:
        return "coomerfans"
    if "coomer" in dom:
        return "coomer"
    if "kemono" in dom:
        return "kemono"
    return "pawchive"


class WatchlistModel(QAbstractListModel):
    # Custom roles
    UrlRole          = Qt.UserRole + 1
    CreatorNameRole  = Qt.UserRole + 2
    ServiceRole      = Qt.UserRole + 3
    DomainRole       = Qt.UserRole + 4
    UserIdRole       = Qt.UserRole + 5
    LastPostDateRole = Qt.UserRole + 6
    LastPostIdRole   = Qt.UserRole + 7
    AddedAtRole      = Qt.UserRole + 8
    AutoCheckRole    = Qt.UserRole + 9
    NewPostCountRole = Qt.UserRole + 10
    DownloadDirRole  = Qt.UserRole + 11
    IgnoredCountRole = Qt.UserRole + 12
    CachedPostsRole  = Qt.UserRole + 13
    DownloadDirsRole = Qt.UserRole + 14
    IsFavoriteRole   = Qt.UserRole + 15
    ProviderRole     = Qt.UserRole + 16
    IsOnDiskRole     = Qt.UserRole + 17
    UsernameRole         = Qt.UserRole + 18
    AvatarPathRole       = Qt.UserRole + 19
    SocialLinksRole      = Qt.UserRole + 20
    ActorsRole           = Qt.UserRole + 21
    SecondarySourcesRole = Qt.UserRole + 22
    ProfileNotesRole     = Qt.UserRole + 23

    # Above this many creators the list is filtered and sorted in the background
    BACKGROUND_REBUILD_AT = 20000

    _ROLE_GETTERS = {
        UrlRole:              lambda e: e.url,
        CreatorNameRole:      lambda e: e.creator_name,
        ServiceRole:          lambda e: e.service,
        DomainRole:           lambda e: e.domain,
        UserIdRole:           lambda e: e.user_id,
        LastPostDateRole:     lambda e: e.last_post_date,
        LastPostIdRole:       lambda e: e.last_post_id,
        AddedAtRole:          lambda e: e.added_at,
        AutoCheckRole:        lambda e: e.auto_check,
        NewPostCountRole:     lambda e: e.new_post_count,
        DownloadDirRole:      lambda e: e.download_dir,
        DownloadDirsRole:     _download_dirs,
        IgnoredCountRole:     lambda e: len(getattr(e, "ignored_post_ids", None) or []),
        CachedPostsRole:      _posts_for_qml,
        IsFavoriteRole:       lambda e: bool(getattr(e, "is_favorite", False)),
        ProviderRole:         _provider,
        UsernameRole:         lambda e: str(getattr(e, "username", "") or ""),
        AvatarPathRole:       lambda e: str(getattr(e, "avatar_path", "") or ""),
        SocialLinksRole:      lambda e: list(getattr(e, "social_links", None) or []),
        ActorsRole:           lambda e: list(getattr(e, "actors", None) or []),
        SecondarySourcesRole: lambda e: list(getattr(e, "secondary_sources", None) or []),
        ProfileNotesRole:     lambda e: str(getattr(e, "profile_notes", "") or ""),
        Qt.DisplayRole:       lambda e: e.creator_name,
    }

    countChanged = Signal()
    actorFilterChanged = Signal()
    _refreshRequested = Signal()
    _flushRequested = Signal()
    _rebuilt = Signal(int, object)

    FLUSH_BATCH = 500        # changed creators applied per event-loop turn

    def __init__(self, watchlist_manager, parent=None):
        super().__init__(parent)
        self._refreshRequested.connect(self.refresh, Qt.QueuedConnection)
        self._flushRequested.connect(self._flush_changes, Qt.QueuedConnection)
        self._pending_changes = {}           # id(entry) -> entry, waiting for _flush_changes
        self._pending_lock = threading.Lock()
        self._flush_scheduled = False
        self._rebuilt.connect(self._apply_rebuild, Qt.QueuedConnection)
        self._manager = watchlist_manager
        self._search_text: str = ""
        self._service_filter: str = "all"
        self._actor_filter: str = ""
        self._display_entries = []
        self._row_of = {}                    # id(entry) -> row
        self._n_of = {}                      # id(entry) -> new post count when last counted
        self._on_disk_of = {}                # id(entry) -> bool
        self._total = 0
        self._updated = 0
        self._new_posts = 0
        self._on_disk_total = 0
        self._gen = 0
        self._rebuilding = False
        self._again = False
        self._count_timer = QTimer(self)
        self._count_timer.setSingleShot(True)
        self._count_timer.setInterval(200)
        self._count_timer.timeout.connect(self.countChanged.emit)
        self._apply(self._compute(self._snapshot()), reset=False)

    # ── Building the list ──────────────────────────────────────────────────────

    def _get_base_dir(self) -> str:
        parent = self.parent()
        return getattr(parent, "_download_dir", "") if parent else ""

    def _snapshot(self):
        lock = getattr(self._manager, "_lock", None)
        base_dir = self._get_base_dir()
        if lock is not None:
            with lock:
                return list(self._manager.entries), self._search_text, self._service_filter, base_dir, self._actor_filter
        return list(self._manager.entries), self._search_text, self._service_filter, base_dir, self._actor_filter

    @staticmethod
    def _is_entry_on_disk(e, base_dir: str = "", existing_subdirs: Optional[set] = None, dir_cache: Optional[dict] = None) -> bool:
        if dir_cache is None:
            dir_cache = {}

        # 1. Any explicitly assigned download directory exists on disk
        dirs = []
        dl_dir = getattr(e, "download_dir", "")
        if dl_dir:
            dirs.append(dl_dir)
        for d in (getattr(e, "download_dirs", []) or []):
            if d and d not in dirs:
                dirs.append(d)

        for d in dirs:
            if d not in dir_cache:
                try:
                    dir_cache[d] = os.path.isdir(d)
                except Exception:
                    dir_cache[d] = False
            if dir_cache[d]:
                return True

        # 2. In base_dir, check if standard creator folder exists
        if base_dir:
            from core.folder_naming import creator_folder_names
            creator_name = getattr(e, "creator_name", "") or getattr(e, "user_id", "")
            service = getattr(e, "service", "")
            if existing_subdirs is not None:
                for name in creator_folder_names(creator_name, service):
                    if name.lower() in existing_subdirs:
                        return True
            else:
                for name in creator_folder_names(creator_name, service):
                    key = (base_dir, name)
                    if key not in dir_cache:
                        try:
                            dir_cache[key] = os.path.isdir(os.path.join(base_dir, name))
                        except Exception:
                            dir_cache[key] = False
                    if dir_cache[key]:
                        return True
        return False

    @staticmethod
    def _compute(snapshot):
        """
        Filters and sorts entries:
        1. Filters by search_text (creator_name or user_id)
        2. Filters by service_filter ("all", "updates", "favorites", "synced"/"on_disk", or specific service)
        3. Creators with new_post_count > 0 at the top, sorted alphabetically by creator name.
        4. Remaining creators below, sorted alphabetically by creator name.
        """
        if len(snapshot) >= 5:
            entries, search_text, service_filter, base_dir, actor_filter = snapshot
        else:
            entries, search_text, service_filter, base_dir = snapshot
            actor_filter = ""
        st = (search_text or "").strip().lower()
        sf = (service_filter or "all").strip().lower()
        af = (actor_filter or "").strip().lower()
        filter_disk = sf in ("synced", "on_disk", "ondisk")
        updated = new_posts = on_disk_total = 0
        n_of = {}
        on_disk_of = {}
        dir_cache = {}
        keyed = []

        existing_subdirs = None
        if filter_disk and base_dir and os.path.isdir(base_dir):
            try:
                existing_subdirs = {entry.name.lower() for entry in os.scandir(base_dir) if entry.is_dir()}
            except Exception:
                existing_subdirs = set()

        for e in entries:
            raw_n = getattr(e, "new_post_count", 0)
            try:
                n = int(raw_n)
            except (TypeError, ValueError):
                n = 0
            n_of[id(e)] = n
            if n > 0:
                updated += 1
                new_posts += n

            if filter_disk:
                is_disk = WatchlistModel._is_entry_on_disk(e, base_dir, existing_subdirs, dir_cache)
                on_disk_of[id(e)] = is_disk
                if is_disk:
                    on_disk_total += 1

            raw_name = getattr(e, "creator_name", "")
            name = str(raw_name) if (raw_name is not None and not hasattr(raw_name, "_mock_return_value")) else ("" if hasattr(raw_name, "_mock_return_value") else str(raw_name))
            raw_uid = getattr(e, "user_id", "")
            uid = str(raw_uid) if (raw_uid is not None and not hasattr(raw_uid, "_mock_return_value")) else ("" if hasattr(raw_uid, "_mock_return_value") else str(raw_uid))
            name_lower = name.lower()
            uid_lower = uid.lower()
            raw_u = getattr(e, "username", "")
            user_lower = str(raw_u).lower() if (raw_u and not hasattr(raw_u, "_mock_return_value")) else ""
            raw_actors = getattr(e, "actors", None)
            actors_list = [str(a).strip().lower() for a in raw_actors if a] if isinstance(raw_actors, list) else []
            if af and af not in actors_list:
                continue
            if st and st not in name_lower and st not in uid_lower and st not in user_lower and not any(st in a for a in actors_list):
                continue
            if sf == "updates":
                if n <= 0:
                    continue
            elif sf in ("favorites", "favorite"):
                if not getattr(e, "is_favorite", False):
                    continue
            elif filter_disk:
                if not is_disk:
                    continue
            elif sf and sf != "all" and str(getattr(e, "service", "") or "").lower() != sf:
                continue
            keyed.append((0 if n > 0 else 1, (name_lower or uid_lower), e))
        keyed.sort(key=lambda k: (k[0], str(k[1])))
        display = [k[2] for k in keyed]
        return display, n_of, on_disk_of, (len(entries), updated, new_posts, on_disk_total)

    def _apply(self, built, reset=True):
        display, n_of, on_disk_of, (total, updated, new_posts, on_disk_total) = built
        old = self._display_entries
        same_rows = len(old) == len(display) and all(a is b for a, b in zip(old, display))
        if reset and not same_rows:
            self.beginResetModel()
        self._display_entries = display
        self._row_of = {id(e): i for i, e in enumerate(display)}
        self._n_of = n_of
        self._on_disk_of = on_disk_of
        self._total, self._updated, self._new_posts, self._on_disk_total = total, updated, new_posts, on_disk_total
        if reset:
            if same_rows:
                if display:      # same creators in the same order: refresh the rows in place
                    self.dataChanged.emit(self.index(0, 0), self.index(len(display) - 1, 0))
            else:
                self.endResetModel()
            self.countChanged.emit()

    @Slot(int, object)
    def _apply_rebuild(self, gen, built):
        self._rebuilding = False
        if gen == self._gen:
            self._apply(built)
        if self._again:
            self._again = False
            self.refresh()

    @Slot(str, str)
    def setFilter(self, search_text: str, service_filter: str):
        """Live search & category filter update from QML."""
        self._search_text = search_text or ""
        self._service_filter = (service_filter or "all").lower()
        self.refresh()

    @Property(str, notify=actorFilterChanged)
    def actorFilter(self) -> str:
        return self._actor_filter

    @Slot(str)
    def setActorFilter(self, actor_name: str):
        """Filter watchlist to creators featuring `actor_name` (empty string clears filter)."""
        clean = (actor_name or "").strip()
        if clean != self._actor_filter:
            self._actor_filter = clean
            self.actorFilterChanged.emit()
            self.refresh()

    @Property(int, notify=countChanged)
    def count(self) -> int:
        return len(self._display_entries)

    @Property(int, notify=countChanged)
    def totalCount(self) -> int:
        """Total unfiltered count of tracked artists."""
        return self._total

    @Property(int, notify=countChanged)
    def updatedCount(self) -> int:
        """Number of tracked artists that have new posts found since last download."""
        return self._updated

    @Property(int, notify=countChanged)
    def totalNewPosts(self) -> int:
        """Total count of new posts across all tracked artists."""
        return self._new_posts

    @Property(int, notify=countChanged)
    def autoCheckCount(self) -> int:
        """Total count of artists with auto-check enabled on startup."""
        return sum(1 for e in getattr(self._manager, "entries", []) if getattr(e, "auto_check", False))

    @Property(int, notify=countChanged)
    def favoriteCount(self) -> int:
        """Total count of favorited artists in the watchlist."""
        return sum(1 for e in getattr(self._manager, "entries", []) if getattr(e, "is_favorite", False))

    @Property(int, notify=countChanged)
    def onDiskCount(self) -> int:
        """Total count of artists in the watchlist that currently exist on disk."""
        cached = getattr(self, "_cached_on_disk_total", None)
        if cached is not None:
            return cached
        base_dir = self._get_base_dir()
        existing_subdirs = None
        if base_dir and os.path.isdir(base_dir):
            try:
                existing_subdirs = {entry.name.lower() for entry in os.scandir(base_dir) if entry.is_dir()}
            except Exception:
                existing_subdirs = set()
        dir_cache = {}
        count = sum(1 for e in getattr(self._manager, "entries", []) if self._is_entry_on_disk(e, base_dir, existing_subdirs, dir_cache))
        self._cached_on_disk_total = count
        return count

    @Slot(int, result="QVariantMap")
    def get(self, index: int) -> dict:
        if 0 <= index < len(self._display_entries):
            e = self._display_entries[index]
            return {
                "url": e.url,
                "creatorName": e.creator_name,
                "service": e.service,
                "domain": e.domain,
                "userId": e.user_id,
                "lastPostDate": e.last_post_date,
                "lastPostId": e.last_post_id,
                "addedAt": e.added_at,
                "autoCheck": e.auto_check,
                "newPostCount": e.new_post_count,
                "downloadDir": e.download_dir,
                "downloadDirs": _download_dirs(e),
                "ignoredCount": len(getattr(e, "ignored_post_ids", None) or []),
                "cachedNewPosts": _posts_for_qml(e),
                "isFavorite": bool(getattr(e, "is_favorite", False)),
                "provider": _provider(e),
                "isOnDisk": bool(self._on_disk_of.get(id(e), False) if id(e) in self._on_disk_of else self._is_entry_on_disk(e, self._get_base_dir())),
                "username": str(getattr(e, "username", "") or ""),
                "avatarPath": str(getattr(e, "avatar_path", "") or ""),
                "socialLinks": list(getattr(e, "social_links", None) or []),
                "actors": list(getattr(e, "actors", None) or []),
                "secondarySources": list(getattr(e, "secondary_sources", None) or []),
                "profileNotes": str(getattr(e, "profile_notes", "") or ""),
            }
        return {}

    @Slot(str, str, bool)
    def toggleFavorite(self, user_id: str, service: str, is_fav: bool):
        """Toggle favorite status of a creator."""
        if hasattr(self._manager, "set_favorite") and self._manager.set_favorite(user_id, service, is_fav):
            uid_norm = (user_id or "").strip().lower()
            svc_norm = (service or "").strip().lower()
            for i, e in enumerate(self._display_entries):
                if (getattr(e, "user_id", "") or "").strip().lower() == uid_norm and (getattr(e, "service", "") or "").strip().lower() == svc_norm:
                    idx = self.index(i, 0)
                    self.dataChanged.emit(idx, idx, [self.IsFavoriteRole])
                    break
            if self._service_filter in ("favorites", "favorite"):
                self.refresh()
            self.countChanged.emit()

    # ── QAbstractListModel interface ───────────────────────────────────────────

    def rowCount(self, parent=QModelIndex()) -> int:
        return len(self._display_entries)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self._display_entries):
            return None
        if role == self.IsOnDiskRole:
            e = self._display_entries[index.row()]
            eid = id(e)
            if eid not in self._on_disk_of:
                self._on_disk_of[eid] = self._is_entry_on_disk(e, self._get_base_dir())
            return bool(self._on_disk_of[eid])
        getter = self._ROLE_GETTERS.get(role)
        return getter(self._display_entries[index.row()]) if getter else None

    def roleNames(self):
        return {
            self.UrlRole:          b"url",
            self.CreatorNameRole:  b"creatorName",
            self.ServiceRole:      b"service",
            self.DomainRole:       b"domain",
            self.UserIdRole:       b"userId",
            self.LastPostDateRole: b"lastPostDate",
            self.LastPostIdRole:   b"lastPostId",
            self.AddedAtRole:      b"addedAt",
            self.AutoCheckRole:    b"autoCheck",
            self.NewPostCountRole: b"newPostCount",
            self.DownloadDirRole:  b"downloadDir",
            self.DownloadDirsRole: b"downloadDirs",
            self.IgnoredCountRole: b"ignoredCount",
            self.CachedPostsRole:  b"cachedNewPosts",
            self.IsFavoriteRole:   b"isFavorite",
            self.ProviderRole:         b"provider",
            self.IsOnDiskRole:         b"isOnDisk",
            self.UsernameRole:         b"username",
            self.AvatarPathRole:       b"avatarPath",
            self.SocialLinksRole:      b"socialLinks",
            self.ActorsRole:           b"actors",
            self.SecondarySourcesRole: b"secondarySources",
            self.ProfileNotesRole:     b"profileNotes",
            Qt.DisplayRole:            b"display",
        }

    # ── Refresh helpers ────────────────────────────────────────────────────────

    @Slot()
    def refresh(self):
        """Rebuilds the filtered, sorted list (in the background for big watchlists).

        Watchlist checks and downloads call this from background threads; changing a model outside
        the GUI thread can crash the app, so those calls are passed to the GUI thread.
        """
        if QThread.currentThread() is not self.thread():
            self._refreshRequested.emit()
            return
        if self._rebuilding:
            self._again = True            # once the running rebuild is in
            return
        snapshot = self._snapshot()
        self._gen += 1
        if len(snapshot[0]) < self.BACKGROUND_REBUILD_AT:
            self._apply(self._compute(snapshot))
            return
        self._rebuilding = True
        gen = self._gen

        def _work():
            try:
                built = self._compute(snapshot)
            except Exception:
                built = None
            if built is None:
                built = (list(self._display_entries), dict(self._n_of), dict(getattr(self, "_on_disk_of", {})), (self._total, self._updated, self._new_posts, getattr(self, "_on_disk_total", 0)))
            self._rebuilt.emit(gen, built)
        threading.Thread(target=_work, name="WatchlistRebuild", daemon=True).start()

    def update_new_counts(self):
        """Re-sort and refresh when new counts are updated."""
        self.refresh()

    def entry_changed(self, entry):
        """One creator changed (e.g. its check finished): its row and the counts are updated without
        rebuilding the list; its place in the order is updated by the next refresh(). Can be called
        from any thread. Changes are collected and applied in batches: a check of a big watchlist
        reports thousands of creators a second, and one queued call per creator piled up into
        long pauses of the window."""
        with self._pending_lock:
            self._pending_changes[id(entry)] = entry
            if self._flush_scheduled:
                return
            self._flush_scheduled = True
        self._flushRequested.emit()

    @Slot()
    def _flush_changes(self):
        with self._pending_lock:
            keys = list(self._pending_changes)[:self.FLUSH_BATCH]
            batch = [self._pending_changes.pop(k) for k in keys]
            more = bool(self._pending_changes)
            if not more:
                self._flush_scheduled = False
        lo = hi = None
        counts_changed = False
        n_display = len(self._display_entries)
        for entry in batch:
            key = id(entry)
            if key in self._n_of:
                old = safe_int(self._n_of[key], 0)
                new = safe_int(getattr(entry, "new_post_count", 0), 0)
                if old != new:
                    self._n_of[key] = new
                    self._updated += (new > 0) - (old > 0)
                    self._new_posts += max(new, 0) - max(old, 0)
                    counts_changed = True
            row = self._row_of.get(key)
            if row is not None and row < n_display and self._display_entries[row] is entry:
                lo = row if lo is None else min(lo, row)
                hi = row if hi is None else max(hi, row)
        if lo is not None:
            self.dataChanged.emit(self.index(lo, 0), self.index(hi, 0))
        if counts_changed and not self._count_timer.isActive():
            self._count_timer.start()
        if more:
            self._flushRequested.emit()     # the rest on the next turn: other events go first
