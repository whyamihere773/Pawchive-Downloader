"""Select Posts for cloud links: see a Gofile / Drive / Dropbox / OneDrive / MEGA / Pixeldrain / Proton
link's files before downloading, and download only the ones picked.

Each link is listed on a background thread with the provider's normal listing (nothing is
downloaded), and every folder becomes one card in the Select Posts window, with its files inside —
so picking works exactly like posts and their attachments. Very big folders are split into several
cards to keep the window light. Confirming hands the picked files to the cloud downloader.
"""

from __future__ import annotations

import itertools
import json
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from PySide6.QtCore import Property, Slot

from bridge.app_bridge_mixins.signals_mixin import AppBridgeSignalsMixin
from core.browser_providers.dto import build_media_attachment_dto
from core.logger import logger
from services.cloud_providers import cloud_provider_registry
from services.cloud_providers.common.errors import CloudQuotaExceeded
from services.cloud_providers.common.link_passwords import link_passwords
from services.cloud_providers.common.password_prompt import PasswordNeed, watch_password
from services.cloud_providers.common.selection import Listing, ListedFile, preview_listing

CLOUD_CARD_PREFIX = "cloud:"
_FILES_PER_CARD = 400          # a folder with more files is shown as several cards


def _human_size(n: int) -> str:
    size = float(max(0, int(n or 0)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def _to_py(value: Any) -> Any:
    if hasattr(value, "toVariant"):
        return value.toVariant()
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return value
    return value


class CloudSelectionMixin(AppBridgeSignalsMixin):
    # ── Listing (Select Posts button) ──────────────────────────────────────
    def _open_cloud_selection(self, urls: List[str]) -> None:
        """Open the Select Posts window right away and fill it folder by folder as the links are read."""
        self._scan_cancel_event.clear()
        cancel = self._scan_cancel_event
        gen = getattr(self, "_cloud_selection_gen", 0) + 1
        self._cloud_selection_gen = gen
        index: Dict[str, Dict[str, Any]] = {}
        self._cloud_selection_index = index
        self._is_post_selection_loading = True
        self.postSelectionLoadingChanged.emit()
        title = "Cloud link" if len(urls) == 1 else f"{len(urls)} cloud links"
        self.cloudSelectionStarted.emit(title)
        logger.info(f"☁️ Select Posts: listing {len(urls)} cloud link(s)", category="cloud")
        counter = itertools.count()
        found = {"files": 0, "cards": 0}

        def _current() -> bool:
            return not cancel.is_set() and getattr(self, "_cloud_selection_gen", 0) == gen

        def _finish(message: str, ok: bool) -> None:
            if getattr(self, "_cloud_selection_gen", 0) != gen:
                return
            self._is_post_selection_loading = False
            self.postSelectionLoadingChanged.emit()
            self.cloudSelectionFinished.emit(message, ok)
            if not ok and message:
                self.postSelectionError.emit(message)

        def _worker() -> None:
            problems: List[str] = []
            for li, url in enumerate(urls):
                if not _current():
                    return

                def _on_batch(files: List[ListedFile], root_name: str, li: int = li, url: str = url) -> None:
                    if not _current() or not files:
                        return
                    pairs = self._cloud_cards_for(li, url, Listing(root_name=root_name, files=list(files)), counter)
                    for card, entry in pairs:
                        index[card["id"]] = entry
                    found["files"] += len(files)
                    found["cards"] += len(pairs)
                    self.postSelectionAppend.emit([c for c, _ in pairs])
                    self.cloudSelectionStatus.emit(f"Reading… {found['files']} file(s) in {found['cards']} folder(s) so far")

                listing, need = self._list_cloud_link(url, cancel, self._cloud_passwords_for(url), _on_batch)
                if not _current():
                    return
                if need.needed and not listing.files:
                    # Ask for the password; confirming it lists all the links again
                    _finish("", found["cards"] > 0)
                    self._ask_cloud_password(url, need, {"purpose": "select", "urls": list(urls)})
                    return
                if listing.files:
                    self._cloud_password_succeeded(url, need)
                else:
                    problems.append(listing.error or "No files were found behind this link.")
            for msg in problems:
                logger.warning(f"☁️ Select Posts: a link couldn't be listed: {msg}", category="cloud")
            if not found["cards"]:
                _finish(problems[0] if len(problems) == 1 else
                        "None of the links could be read: " + " · ".join(problems[:3]), False)
                return
            logger.info(f"☁️ Select Posts: {found['files']} file(s) in {found['cards']} folder card(s) ready to pick from",
                        category="cloud")
            _finish(f"{found['files']} file(s) in {found['cards']} folder(s)"
                    + (f" · {len(problems)} link(s) couldn't be read" if problems else ""), True)

        threading.Thread(target=_worker, name="CloudSelectionList", daemon=True).start()

    @staticmethod
    def _list_cloud_link(url: str, cancel: threading.Event, passwords: Optional[List[str]] = None,
                         on_batch: Optional[Callable[[List[ListedFile], str], None]] = None
                         ) -> Tuple[Listing, PasswordNeed]:
        provider = cloud_provider_registry.resolve(url)
        if provider is None:
            out = Listing()
            out.error = "This kind of link isn't supported."
            return out, PasswordNeed()

        def _log(msg: Any) -> None:
            logger.debug(f"[Select Posts] {msg}", category="cloud")

        with preview_listing(on_batch) as box, watch_password() as need:
            try:
                provider.download(url, "", log_func=_log, cancel_event=cancel, max_workers=1,
                                  passwords=list(passwords or []))
            except CloudQuotaExceeded as q:
                box.error = box.error or f"{q.reason} — try again in about {q.describe_wait()}."
            except Exception as e:                                   # never let a listing kill the worker
                logger.exception(f"☁️ Select Posts: listing {url} failed: {e}", category="cloud")
                box.error = box.error or f"Couldn't read the link: {e}"
        if not box.provider:
            box.provider = provider.platform_id()
        return box, need

    def _cloud_cards_for(self, li: int, url: str, listing: Listing, counter: Optional[Iterator[int]] = None
                         ) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        """One card per folder (big folders split), each with its files; plus what confirming needs."""
        counter = counter if counter is not None else itertools.count()
        platform = listing.provider or cloud_provider_registry.platform_for(url) or "cloud"
        root = listing.root_name or "Cloud link"
        groups: Dict[str, List[ListedFile]] = {}
        for f in listing.files:
            groups.setdefault(f.folder, []).append(f)
        out: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        for folder in sorted(groups, key=lambda k: (k.count("/") if k else -1, k.lower())):
            files = sorted(groups[folder], key=lambda f: f.name.lower())
            chunks = [files[i:i + _FILES_PER_CARD] for i in range(0, len(files), _FILES_PER_CARD)]
            for ci, chunk in enumerate(chunks):
                cid = f"{CLOUD_CARD_PREFIX}{li}:{next(counter)}"
                if listing.is_file:
                    title = chunk[0].name
                else:
                    title = root if not folder else f"{root} / {folder.replace('/', ' / ')}"
                if len(chunks) > 1:
                    title += f" (part {ci + 1} of {len(chunks)})"
                items = [self._cloud_file_item(f, platform, url, cid, i == 0) for i, f in enumerate(chunk)]
                total = sum(f.size for f in chunk)
                missing = sum(1 for f in chunk if not f.available)
                info = f"{len(chunk)} file(s) · {_human_size(total)}"
                if missing:
                    info += f" · {missing} can't be downloaded right now"
                card = {
                    "id": cid, "title": title, "content": f"{info}\n{url}", "published": "",
                    "thumbnail": next((it["thumbnail"] for it in items if it["thumbnail"]), ""),
                    "fileCount": len(items), "files": items, "selected": True,
                    "provider_id": platform, "service": platform, "creator_id": "", "url": url,
                    "is_dm": False, "is_unimported": False,
                    "hasVideo": any(i["media_type"] == "video" for i in items),
                    "hasGif": any(i["is_loop"] for i in items),
                    "is_locked": False, "is_downloadable": True,
                    "access_state": "free", "access_label": "", "access_tooltip": "",
                }
                out.append((card, {"url": url, "platform": platform, "paths": [f.path for f in chunk if f.available],
                                   "sizes": {f.path: f.size for f in chunk}}))
        return out

    @staticmethod
    def _cloud_file_item(f: ListedFile, platform: str, url: str, cid: str, is_main: bool) -> Dict[str, Any]:
        dto = build_media_attachment_dto(name=f.name, url="", file_size=f.size)
        return {
            "name": f.name, "path": f.path, "url": "", "thumbnail": f.thumb, "previewUrl": f.thumb,
            "thumbnail_url": f.thumb, "cloud_preview": dto["media_type"] in ("image", "video", "audio"),
            "ext": dto["ext"], "media_type": dto["media_type"], "is_loop": bool(dto["is_loop"]),
            "file_size": f.size, "size": f.size, "provider_id": platform, "postUrl": url, "postId": cid,
            "is_main": is_main, "selected": f.available,
        }

    # ── Confirming (Download / Queue Selected) ─────────────────────────────
    def _maybe_start_cloud_selection(self, selected_ids: Any, auto_start: bool, files_map: Any) -> bool:
        """True when the confirmed selection came from cloud cards (and was handled here)."""
        ids = _to_py(selected_ids)
        if not isinstance(ids, (list, tuple, set)):
            ids = [ids] if ids else []
        ids = [str(i) for i in ids]
        if not ids or not all(i.startswith(CLOUD_CARD_PREFIX) for i in ids):
            return False
        index: Dict[str, Dict[str, Any]] = getattr(self, "_cloud_selection_index", {}) or {}
        fmap = _to_py(files_map)
        fmap = {str(k): v for k, v in fmap.items()} if isinstance(fmap, dict) else {}

        picked: Dict[str, List[str]] = {}            # url -> picked paths (in card order)
        everything: Dict[str, bool] = {}             # url -> every listed file of the link was picked
        for entry in index.values():
            everything.setdefault(entry["url"], True)
        chosen = set(ids)
        for cid, entry in index.items():
            url = entry["url"]
            if cid not in chosen:
                everything[url] = False
                continue
            allowed: Optional[List[str]] = None
            if cid in fmap and isinstance(fmap[cid], (list, tuple)):
                allowed = [str(p) for p in fmap[cid]]
            paths = entry["paths"] if allowed is None else [p for p in entry["paths"] if p in set(allowed)]
            if allowed is not None and len(paths) < len(entry["paths"]):
                everything[url] = False
            picked.setdefault(url, []).extend(paths)

        items = []
        for url, paths in picked.items():
            if not paths:
                continue
            item: Dict[str, Any] = {"url": url, "platform": cloud_provider_registry.platform_for(url),
                                    "_target_dir": getattr(self, "_download_dir", "") or ""}
            if not everything.get(url):
                item["_only_files"] = paths
            items.append(item)
        if not items:
            logger.warning("☁️ Select Posts: no files were picked.", category="cloud")
            return True
        n = sum(len(v) for v in picked.values())
        logger.info(f"☁️ Select Posts: {n} picked file(s) from {len(items)} cloud link(s)", category="downloader")
        self._start_or_park_cloud_items(items, start_now=bool(auto_start))
        return True

    # ── Passwords for locked links (asked in a window, saved per link) ────
    def _cloud_passwords_for(self, url: str, extra: Optional[List[str]] = None) -> List[str]:
        """What to try on a link: its saved password, ones typed this session, `extra` (e.g. from the
        post), then every password that opened a link before (creators reuse them)."""
        typed = list((getattr(self, "_cloud_link_passwords", None) or {}).get(url, []))
        return link_passwords().candidates(url, first=typed + [str(p) for p in (extra or []) if p])

    def _cloud_password_succeeded(self, url: str, need: PasswordNeed) -> None:
        """A password opened the link: save it for the link (unless unticked) and in the used list."""
        if not need.worked:
            return
        for_link = url not in (getattr(self, "_cloud_no_link_save", None) or set())
        link_passwords().record_success(url, need.worked, need.provider or cloud_provider_registry.platform_for(url),
                                        for_link=for_link)
        self.cloudPasswordsChanged.emit()

    def _ask_cloud_password(self, url: str, need: PasswordNeed, retry: Dict[str, Any]) -> None:
        """Remember what to do once a password is typed, and open the password window (any thread)."""
        pending = getattr(self, "_cloud_password_pending", None)
        if pending is None:
            pending = self._cloud_password_pending = {}
        pending[url] = retry
        provider = cloud_provider_registry.resolve(url)
        host = getattr(provider, "display_name", "") or (need.provider or "cloud").capitalize()
        typed = (getattr(self, "_cloud_link_passwords", None) or {}).get(url)
        logger.info(f"☁️ {host} link needs a password — asking ({url})", category="cloud")
        self.cloudPasswordRequested.emit(url, host, need.message or "This link is password-protected.",
                                         bool(need.wrong and typed))

    @Property(list, notify=AppBridgeSignalsMixin.cloudPasswordsChanged)
    def cloudUsedPasswords(self) -> List[Dict[str, Any]]:
        """Passwords that opened cloud links before, newest first (for the password window)."""
        now = time.time()
        rows = []
        for u in link_passwords().used():
            age = now - float(u.get("last_used") or now)
            rows.append({"password": u["password"], "hosts": ", ".join(u.get("providers") or []),
                         "uses": int(u.get("uses") or 0),
                         "when": "today" if age < 86400 else f"{int(age // 86400)} day(s) ago"})
        return rows

    @Slot(str, str, bool, bool)
    def submitCloudPassword(self, url: str, password: str, remember_for_link: bool = True,
                            add_to_bank: bool = False) -> None:
        """The password window was confirmed: try the link again with this password first."""
        pw = str(password or "")
        retry = (getattr(self, "_cloud_password_pending", None) or {}).pop(url, None)
        if not pw or retry is None:
            return
        store = getattr(self, "_cloud_link_passwords", None)
        if store is None:
            store = self._cloud_link_passwords = {}
        store[url] = [pw] + [p for p in store.get(url, []) if p != pw][:9]
        no_save = getattr(self, "_cloud_no_link_save", None)
        if no_save is None:
            no_save = self._cloud_no_link_save = set()
        (no_save.discard if remember_for_link else no_save.add)(url)
        if add_to_bank:
            try:
                from core.archive_password_manager import archive_password_manager
                archive_password_manager.add_password(pw)
            except Exception as e:
                logger.warning(f"☁️ Couldn't save the password to the Password Bank: {e}", category="cloud")
        logger.info(f"☁️ Trying the typed password for {url}", category="cloud")
        if retry.get("purpose") == "select":
            self._open_cloud_selection(list(retry.get("urls") or [url]))
            return
        self._start_or_park_cloud_items([dict(retry.get("item") or {"url": url})], start_now=True)

    @Slot(str)
    def cancelCloudPassword(self, url: str) -> None:
        if (getattr(self, "_cloud_password_pending", None) or {}).pop(url, None) is not None:
            logger.info(f"☁️ Password not entered — skipped {url}", category="cloud")

    @Slot(str)
    def forgetCloudPassword(self, password: str) -> None:
        """Remove a saved password (from the list and from every link it was saved for)."""
        if link_passwords().forget_used(password):
            logger.info("☁️ Removed a saved cloud link password.", category="cloud")
            self.cloudPasswordsChanged.emit()
