"""
Modular local post-processing helpers for Watchlist Local Layout Rebuilder.

Each helper operates 100% offline on existing files/folders and keeps
Watchlist and Archive DB paths synchronized without overwriting distinct files.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from core.audio_tagger import AudioTagger
from core.downloader_models import PART_SUFFIX
from core.file_timestamp import apply_post_timestamp_to_file
from core.filter_engine import FilterEngine, WEBP_QUALITY_LEVELS
from core.logger import logger
from core.atomic_io import atomic_write_text, replace_file
from core.statistics_manager import statistics_manager

try:
    from PIL import Image
    _PIL_AVAILABLE = True
except ImportError:
    _PIL_AVAILABLE = False

_SERVICE_SUFFIX_RE = re.compile(r"\s+\[([a-z0-9_-]+)\]$", re.IGNORECASE)
_DEDUP_IGNORED_EXTS = {
    ".part", ".tmp", ".crdownload", ".aria2", ".download",
    ".bak", ".swp", ".swo", ".temp", ".ds_store", ".url", ".lnk",
}
_DEDUP_SKIP_NAMES = {
    "thumbs.db", "desktop.ini", ".ds_store",
    "post_info.txt", "info.txt", "post_links.txt", "post_metadata.json", "post_metadata.txt",
}


def norm_path_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def apply_remove_words_text(text: str, remove_words: str) -> str:
    """Strip comma-separated words/phrases from a folder or file stem."""
    raw = str(text or "")
    words_raw = str(remove_words or "").strip()
    if not raw or not words_raw:
        return raw
    out = raw
    for token in words_raw.split(","):
        w = token.strip()
        if w:
            out = re.sub(re.escape(w), "", out, flags=re.IGNORECASE)
    out = re.sub(r"\s{2,}", " ", out).strip(" -_.")
    return out or raw


def apply_remove_words_filename(filename: str, remove_words: str) -> str:
    """Strip comma-separated words from a filename while preserving its extension."""
    words_raw = str(remove_words or "").strip()
    if not filename or not words_raw:
        return filename
    stem, ext = os.path.splitext(filename)
    cleaned_stem = apply_remove_words_text(stem, words_raw)
    cleaned_stem = FilterEngine.clean_filesystem_text(cleaned_stem, max_len=200, fallback=stem)
    return f"{cleaned_stem}{ext}"


def resolve_known_subpath(
    *,
    post_title: str,
    tags: Optional[List[str]],
    filenames: List[str],
    content: str,
    known_manager: Any,
    archive_manager: Any = None,
    service: str = "",
    creator_name: str = "",
    base_dir: str = "",
) -> List[str]:
    """Resolve `[Franchise, Character]` or `['Other']` matching Downloader's Known folder logic."""
    if known_manager is None:
        return ["Other"]
    try:
        creator_prof = None
        if archive_manager is not None and getattr(archive_manager, "is_enabled", False):
            creator_prof = archive_manager.get_creator_character_profile(
                service=service,
                creator_id=creator_name,
                creator_name=creator_name,
                base_dirs=[base_dir] if base_dir else [],
            )
        matched = known_manager.find_matching_hierarchy(
            post_title or "",
            tags=tags or [],
            filenames=filenames,
            content=content or "",
            creator_profile=creator_prof,
        )
        if matched:
            franchise, char_name = matched
            parts: List[str] = []
            if franchise and franchise.strip() and franchise not in ("Other", "General"):
                parts.append(FilterEngine.clean_filesystem_text(franchise, max_len=60, fallback="Franchise"))
            if char_name and char_name.strip() and char_name.lower() != (franchise or "").lower():
                parts.append(FilterEngine.clean_filesystem_text(char_name, max_len=60, fallback="Character"))
            if parts:
                return parts
    except Exception as e:
        logger.debug(f"[WatchlistLayout] Known match failed for {post_title!r}: {e}", category="watchlist")
    return ["Other"]


def rename_creator_root_for_service_tag(
    artist_root: str,
    *,
    service: str,
    include_service: bool,
    entry: Any = None,
    watchlist_manager: Any = None,
    archive_manager: Any = None,
) -> Tuple[str, bool]:
    """Add or remove the ` [service]` suffix on a creator's root folder safely."""
    norm_root = os.path.normpath(artist_root)
    svc = str(service or "").strip().lower()
    if not svc or not os.path.isdir(norm_root):
        return norm_root, False

    parent = os.path.dirname(norm_root)
    base = os.path.basename(norm_root)
    m = _SERVICE_SUFFIX_RE.search(base)
    has_this_service = bool(m and m.group(1).lower() == svc)

    if include_service and not has_this_service:
        stripped = _SERVICE_SUFFIX_RE.sub("", base).strip() if m else base
        new_base = f"{stripped} [{svc}]"
    elif (not include_service) and has_this_service:
        new_base = _SERVICE_SUFFIX_RE.sub("", base).strip()
    else:
        return norm_root, False

    if not new_base or new_base == base:
        return norm_root, False

    new_root = os.path.normpath(os.path.join(parent, new_base))
    if norm_path_key(new_root) == norm_path_key(norm_root):
        return norm_root, False
    if os.path.exists(new_root):
        logger.info(
            f"[WatchlistLayout] Skipping root rename '{base}' -> '{new_base}': destination already exists.",
            category="watchlist",
        )
        return norm_root, False

    try:
        os.rename(norm_root, new_root)
    except OSError as e:
        logger.warning(f"[WatchlistLayout] Could not rename root folder '{norm_root}': {e}", category="watchlist")
        return norm_root, False

    # Update WatchlistEntry paths
    if entry is not None:
        old_k = norm_path_key(norm_root)
        if entry.download_dir and norm_path_key(entry.download_dir) == old_k:
            entry.download_dir = new_root
        new_dirs = []
        for d in (entry.download_dirs or []):
            if d and norm_path_key(d) == old_k:
                new_dirs.append(new_root)
            elif d:
                new_dirs.append(d)
        if new_root not in new_dirs:
            new_dirs.insert(0, new_root)
        entry.download_dirs = new_dirs
        if watchlist_manager is not None and hasattr(watchlist_manager, "save"):
            try:
                watchlist_manager.save()
            except Exception:
                pass

    # Update Archive DB file_path prefixes
    if archive_manager is not None and archive_manager._ensure_db():
        try:
            old_prefix = norm_root.rstrip("\\/")
            new_prefix = new_root.rstrip("\\/")
            with archive_manager._lock:
                rows = archive_manager._conn.execute(
                    "SELECT id, file_path FROM downloaded_files WHERE file_path LIKE ?;",
                    (old_prefix + "%",),
                ).fetchall()
                updates = []
                for rid, fp in rows:
                    if not fp:
                        continue
                    fp_norm = os.path.normpath(fp)
                    if norm_path_key(fp_norm).startswith(norm_path_key(old_prefix) + os.sep) or norm_path_key(fp_norm) == norm_path_key(old_prefix):
                        suffix = fp_norm[len(old_prefix):]
                        updates.append((new_prefix + suffix, int(rid)))
                if updates:
                    archive_manager._conn.executemany(
                        "UPDATE downloaded_files SET file_path = ? WHERE id = ?;",
                        updates,
                    )
                    archive_manager._conn.commit()
        except Exception as e:
            logger.debug(f"[WatchlistLayout] Archive prefix update failed after root rename: {e}", category="watchlist")

    return new_root, True


def convert_local_file_to_webp(file_path: str, quality_level: str = "balanced") -> Optional[str]:
    """Convert a local JPG/PNG/BMP image to WebP when smaller; returns new path or None."""
    if not _PIL_AVAILABLE or not file_path or not os.path.isfile(file_path):
        return None
    _, ext = os.path.splitext(file_path.lower())
    if ext not in (".jpg", ".jpeg", ".png", ".bmp"):
        return None

    webp_path = os.path.splitext(file_path)[0] + ".webp"
    if os.path.exists(webp_path):
        return None
    tmp_path = webp_path + PART_SUFFIX
    quality = WEBP_QUALITY_LEVELS.get(str(quality_level or "").lower(), 85)
    try:
        with Image.open(file_path) as img:
            if quality is None:
                img.save(tmp_path, "WEBP", lossless=True, exact=True, quality=100, method=6)
            else:
                img.save(tmp_path, "WEBP", quality=quality, method=4)
        orig_size = os.path.getsize(file_path)
        new_size = os.path.getsize(tmp_path)
        if new_size >= orig_size:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            return None
        replace_file(tmp_path, webp_path)
        os.remove(file_path)
        try:
            statistics_manager.record_compression(orig_size, new_size)
        except Exception:
            pass
        return webp_path
    except Exception as e:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        logger.debug(f"[WatchlistLayout] WebP conversion skipped for {file_path}: {e}", category="watchlist")
        return None


def tag_local_audio_file(
    file_path: str,
    *,
    artist: str,
    title: str,
    album: str,
    date: str,
    comment: str = "",
) -> bool:
    if not file_path or not AudioTagger.is_supported(file_path):
        return False
    try:
        return bool(
            AudioTagger.tag_audio_file(
                file_path=file_path,
                artist=artist,
                title=title or os.path.splitext(os.path.basename(file_path))[0],
                album=album or title or artist,
                date=date or "",
                comment=comment or "",
            )
        )
    except Exception as e:
        logger.debug(f"[WatchlistLayout] Audio tagging skipped for {file_path}: {e}", category="watchlist")
        return False


def write_local_sidecar(
    file_path: str,
    *,
    sidecar_format: str = "json",
    sidecar_scope: str = "per_file",
    post_id: str = "",
    post_title: str = "",
    creator_name: str = "",
    service: str = "",
    user_id: str = "",
    pub_date: str = "",
    tags: Optional[List[str]] = None,
    orig_name: str = "",
) -> int:
    """Write `.json` and/or `.txt` sidecar files next to `file_path`. Returns files written."""
    if not file_path or not os.path.isfile(file_path):
        return 0
    fmt_mode = str(sidecar_format or "json").lower()
    scope = str(sidecar_scope or "per_file").lower()
    dest_dir = os.path.dirname(file_path)
    base_name = os.path.splitext(file_path)[0]

    targets: List[Tuple[str, str]] = []
    if scope == "per_post":
        if fmt_mode in ("json", "both"):
            targets.append((os.path.join(dest_dir, "post_metadata.json"), "json"))
        if fmt_mode in ("txt", "both"):
            targets.append((os.path.join(dest_dir, "post_metadata.txt"), "txt"))
    else:
        if fmt_mode in ("json", "both"):
            targets.append((f"{base_name}.json", "json"))
        if fmt_mode in ("txt", "both"):
            targets.append((f"{base_name}.txt", "txt"))

    tags_list = FilterEngine.normalize_tags(tags or [])
    if creator_name and f"creator:{creator_name}" not in tags_list:
        tags_list.insert(0, f"creator:{creator_name}")
    if service and f"service:{service}" not in tags_list:
        tags_list.insert(1, f"service:{service}")

    written = 0
    try:
        fsize = os.path.getsize(file_path)
    except OSError:
        fsize = 0

    for out_path, fmt in targets:
        try:
            if fmt == "json":
                meta = {
                    "title": post_title or "",
                    "creator": creator_name or "",
                    "service": service or "",
                    "user_id": user_id or "",
                    "post_id": post_id or "",
                    "filename": orig_name or os.path.basename(file_path),
                    "file_size": fsize,
                    "published_at": pub_date or "",
                    "tags": tags_list,
                }
                atomic_write_text(out_path, json.dumps(meta, ensure_ascii=False, indent=2))
                written += 1
            elif fmt == "txt":
                lines = list(tags_list)
                if pub_date:
                    lines.append(f"date:{pub_date}")
                if post_title:
                    lines.append(f"title:{post_title}")
                atomic_write_text(out_path, "\n".join(lines) + "\n")
                written += 1
        except Exception as e:
            logger.debug(f"[WatchlistLayout] Sidecar write failed for {out_path}: {e}", category="watchlist")
    return written


def apply_local_file_timestamp(file_path: str, pub_date: str) -> bool:
    if not file_path or not pub_date or not os.path.isfile(file_path):
        return False
    try:
        return bool(apply_post_timestamp_to_file(file_path, "", pub_date))
    except Exception:
        return False


def deduplicate_folder_by_hash(
    artist_root: str,
    *,
    archive_by_path: Optional[Dict[str, Dict[str, Any]]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> Tuple[int, List[Tuple[int, str]]]:
    """Remove byte-identical duplicate media files inside `artist_root` (size-bucketed SHA-256).

    Returns `(removed_count, archive_path_updates)`.
    """
    if not os.path.isdir(artist_root):
        return 0, []

    by_size: Dict[int, List[str]] = defaultdict(list)
    for cur, dirnames, files in os.walk(artist_root):
        if cancel_event and cancel_event.is_set():
            return 0, []
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fname in sorted(files):
            low = fname.lower()
            if low in _DEDUP_SKIP_NAMES:
                continue
            _, ext = os.path.splitext(low)
            if ext in _DEDUP_IGNORED_EXTS or ext in (".json", ".txt"):
                continue
            full_p = os.path.normpath(os.path.join(cur, fname))
            try:
                sz = os.path.getsize(full_p)
            except OSError:
                continue
            if sz > 0:
                by_size[sz].append(full_p)

    removed = 0
    updates: List[Tuple[int, str]] = []
    arch_map = archive_by_path or {}

    for _sz, paths in by_size.items():
        if len(paths) < 2:
            continue
        if cancel_event and cancel_event.is_set():
            break
        seen_hashes: Dict[str, str] = {}
        for p in sorted(paths):
            if cancel_event and cancel_event.is_set():
                break
            try:
                digest = sha256_file(p)
            except OSError:
                continue
            if digest in seen_hashes:
                canonical = seen_hashes[digest]
                try:
                    os.remove(p)
                    removed += 1
                    arch = arch_map.get(norm_path_key(p))
                    if arch and arch.get("id") is not None:
                        updates.append((int(arch["id"]), canonical))
                except OSError:
                    pass
            else:
                seen_hashes[digest] = p

    return removed, updates
