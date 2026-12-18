"""Preview a cloud file from the Select Posts window before downloading the link.

Clicking an image, video or audio file listed from a cloud link fetches just that one file (the same
provider download, limited to that file) into a preview cache, then hands its local address to the
window's viewer. Works for every host, also the ones whose files are encrypted (Proton Drive, MEGA).
The cache keeps the most recently used previews up to a size limit; older ones are removed.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
from typing import Any, Dict, Optional, Set

from PySide6.QtCore import QUrl, Slot

from bridge.app_bridge_mixins.signals_mixin import AppBridgeSignalsMixin
from core.logger import logger
from services.cloud_providers import cloud_provider_registry
from services.cloud_providers.common.errors import CloudQuotaExceeded
from services.cloud_providers.common.password_prompt import watch_password
from services.cloud_providers.common.selection import only_files, reuse_listing

MAX_PREVIEW_BYTES = 2 * 1024 ** 3          # bigger files aren't fetched just to look at them
CACHE_LIMIT_BYTES = 3 * 1024 ** 3          # previews kept on disk (oldest removed first)


def preview_cache_dir() -> str:
    from core.path_utils import get_data_dir
    return os.path.join(get_data_dir(), "cache", "cloud_previews")


def _dir_size(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def prune_preview_cache(root: str, limit: int = CACHE_LIMIT_BYTES, keep: str = "") -> None:
    """Remove the least recently used previews until the cache fits the limit."""
    try:
        entries = [os.path.join(root, d) for d in os.listdir(root)]
    except OSError:
        return
    dirs = [(os.path.getmtime(d), d, _dir_size(d)) for d in entries if os.path.isdir(d)]
    total = sum(size for _, _, size in dirs)
    for _mtime, d, size in sorted(dirs):
        if total <= limit:
            break
        if os.path.normcase(d) == os.path.normcase(keep):
            continue
        shutil.rmtree(d, ignore_errors=True)
        total -= size


def find_fetched(folder: str, rel_path: str) -> str:
    """The fetched file for `rel_path` inside a preview folder (hosts add the link's own folder name)."""
    want = rel_path.replace("\\", "/").lower()
    name = os.path.basename(want)
    best = ""
    for root, _dirs, files in os.walk(folder):
        for f in files:
            if f.lower() != name or f.endswith(".part"):
                continue
            full = os.path.join(root, f)
            if full.replace("\\", "/").lower().endswith(want):
                return full
            best = best or full
    return best


class CloudPreviewMixin(AppBridgeSignalsMixin):
    @Slot(str, str)
    def fetchCloudPreview(self, card_id: str, path: str) -> None:
        """Fetch one listed cloud file for viewing; answers with cloudPreviewReady (any thread)."""
        entry: Optional[Dict[str, Any]] = (getattr(self, "_cloud_selection_index", None) or {}).get(card_id)
        if not entry:
            self.cloudPreviewReady.emit(card_id, path, "", "This file's link isn't open any more.")
            return
        size = int((entry.get("sizes") or {}).get(path) or 0)
        if size > MAX_PREVIEW_BYTES:
            self.cloudPreviewReady.emit(card_id, path, "", "This file is too big to preview — download it instead.")
            return
        url = entry["url"]
        root = preview_cache_dir()
        folder = os.path.join(root, hashlib.sha1(f"{url}\n{path}".encode("utf-8")).hexdigest()[:20])
        done = find_fetched(folder, path) if os.path.isdir(folder) else ""
        if done:
            os.utime(folder, None)                                   # recently used: kept longest
            self.cloudPreviewReady.emit(card_id, path, QUrl.fromLocalFile(done).toString(), "")
            return
        busy: Set[str] = getattr(self, "_cloud_previews_busy", None) or set()
        self._cloud_previews_busy = busy
        if folder in busy:
            return                                                    # already on its way
        busy.add(folder)

        def _worker() -> None:
            error = ""
            local = ""
            try:
                provider = cloud_provider_registry.resolve(url)
                if provider is None:
                    raise RuntimeError("This kind of link isn't supported.")
                os.makedirs(folder, exist_ok=True)
                prune_preview_cache(root, keep=folder)
                logger.info(f"☁️ Fetching a preview of '{path}'", category="cloud")
                with only_files([path]), watch_password(), reuse_listing():
                    provider.download(url, folder, log_func=lambda m: logger.debug(f"[Preview] {m}", category="cloud"),
                                      max_workers=1, passwords=self._cloud_passwords_for(url))
                found = find_fetched(folder, path)
                if found:
                    local = QUrl.fromLocalFile(found).toString()
                else:
                    error = "The file couldn't be fetched for a preview."
            except CloudQuotaExceeded as q:
                error = f"{q.reason} — try again in about {q.describe_wait()}."
            except Exception as e:
                logger.warning(f"☁️ Preview of '{path}' failed: {e}", category="cloud")
                error = f"The preview couldn't be fetched: {e}"
            finally:
                busy.discard(folder)
            if error:
                shutil.rmtree(folder, ignore_errors=True)
            self.cloudPreviewReady.emit(card_id, path, local, error)

        threading.Thread(target=_worker, name="CloudPreview", daemon=True).start()
