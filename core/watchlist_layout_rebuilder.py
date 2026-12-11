"""
Watchlist Local Layout Rebuilder (`reorganize_watchlist_entry_layout`).

Reorganizes a Watchlist creator's existing downloaded files on disk to match their current
effective folder & naming settings (`subfolder_per_post`, `date_prefix`, `date_folder_mode`,
`group_file_type`, `filename_style`, `filename_template`, `file_index_prefix`) — 100% locally
with zero network requests.

Safety guarantees:
- Never overwrites a different file: identical content is cleanly deduplicated; name clashes
  are disambiguated with `[post_id]` or `(2)`.
- Atomically updates `download_archive.db` paths so Archive & Browser badges stay accurate.
- Removes only empty leftover subdirectories strictly inside each creator folder.
"""

from __future__ import annotations

import datetime
import hashlib
import os
import re
import shutil
import threading
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from core.downloader_post_layout import resolve_date_folder_parts
from core.filter_engine import (
    FilenameStyles,
    FilterEngine,
    FilterOptions,
    fit_path_for_windows,
)
from core.filter_options import normalize_post_date_ymd
from core.local_library_helpers import _TYPE_SUBFOLDERS, parse_post_folder_name
from core.logger import logger
from core.path_utils import post_info_name
from core.post_metadata_index import GLOBAL_POST_META_INDEX
from core.watchlist_layout_processors import (
    apply_local_file_timestamp,
    apply_remove_words_filename,
    apply_remove_words_text,
    convert_local_file_to_webp,
    deduplicate_folder_by_hash,
    rename_creator_root_for_service_tag,
    resolve_known_subpath,
    tag_local_audio_file,
    write_local_sidecar,
)

_IGNORED_EXTS = {
    ".part", ".tmp", ".crdownload", ".aria2", ".download",
    ".bak", ".swp", ".swo", ".temp", ".ds_store", ".url", ".lnk",
}
_SYSTEM_NAMES = {"thumbs.db", "desktop.ini", ".ds_store", "post_links.txt"}
_INFO_NAMES = {"post_info.txt", "info.txt"}
_DATE_DIR_RE = re.compile(r"^(?:\d{4}(?:-\d{2})?|\d{2}\s*-\s*[A-Za-z]+|Unknown Date)$", re.IGNORECASE)


def _norm_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.abspath(path)))


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _files_identical(path_a: str, path_b: str) -> bool:
    try:
        if os.path.getsize(path_a) != os.path.getsize(path_b):
            return False
        return _sha256_file(path_a) == _sha256_file(path_b)
    except OSError:
        return False


def _move_file_safe(src: str, dst: str) -> None:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        os.replace(src, dst)
    except OSError:
        shutil.copy2(src, dst)
        os.remove(src)


def _query_archive_metadata(archive_manager: Any, folders: List[str]) -> Dict[str, Dict[str, Any]]:
    """Fetch `{norm_path_key: {id, post_id, post_title, filename, downloaded_at}}` for files under `folders`."""
    if archive_manager is None or not folders:
        return {}
    if not archive_manager._ensure_db():
        return {}

    def _like(prefix: str) -> str:
        return prefix.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"

    out: Dict[str, Dict[str, Any]] = {}
    with archive_manager._rlock:
        conn = archive_manager._reader()
        if conn is None:
            return {}
        try:
            for d in folders:
                base = os.path.normpath(d)
                for prefix in {base, base.replace("\\", "/")}:
                    for rid, pid, ptitle, fname, fp, dl_at in conn.execute(
                        "SELECT id, post_id, post_title, filename, file_path, downloaded_at "
                        "FROM downloaded_files WHERE file_path LIKE ? ESCAPE '!';",
                        (_like(prefix),),
                    ):
                        if fp:
                            out[_norm_key(fp)] = {
                                "id": int(rid),
                                "post_id": str(pid or "").strip(),
                                "post_title": str(ptitle or "").strip(),
                                "filename": str(fname or "").strip(),
                                "downloaded_at": str(dl_at or "").strip(),
                            }
        except Exception as e:
            logger.debug(f"[WatchlistLayout] Archive lookup failed: {e}", category="watchlist")
    return out


def _resolve_post_dir(cur_dir: str, artist_root: str) -> Tuple[str, bool]:
    """Walk up past file-type subfolders (`Images/`, `Video/`, etc.) to identify the post folder."""
    norm_cur = os.path.normpath(cur_dir)
    norm_root = os.path.normpath(artist_root)
    if _norm_key(norm_cur) == _norm_key(norm_root):
        return norm_root, True

    base = os.path.basename(norm_cur)
    parent = os.path.dirname(norm_cur)
    if base.lower() in _TYPE_SUBFOLDERS:
        if _norm_key(parent) == _norm_key(norm_root):
            return norm_root, True
        # Could be `<root>/<date>/<Images>` or `<root>/<post>/<Images>`
        parent_base = os.path.basename(parent)
        if _DATE_DIR_RE.match(parent_base):
            return norm_root, True
        return parent, False

    if _DATE_DIR_RE.match(base):
        return norm_root, True

    return norm_cur, False


def _remove_empty_subdirs(root_dir: str) -> int:
    """Remove empty subdirectories strictly underneath `root_dir` (never `root_dir` itself)."""
    removed = 0
    root_k = _norm_key(root_dir)
    for cur, _dirs, _files in os.walk(root_dir, topdown=False):
        if _norm_key(cur) == root_k:
            continue
        try:
            if not os.listdir(cur):
                os.rmdir(cur)
                removed += 1
        except OSError:
            pass
    return removed


def _disambiguate_dest(dest_path: str, post_id: str, reserved: Set[str]) -> str:
    """Return a non-colliding destination path using `[post_id]` or `(2)` suffixes."""
    parent = os.path.dirname(dest_path)
    stem, ext = os.path.splitext(os.path.basename(dest_path))
    if post_id:
        cand = fit_path_for_windows(os.path.join(parent, f"{stem} [{post_id}]{ext}"))
        if _norm_key(cand) not in reserved and not os.path.exists(cand):
            return cand
    idx = 2
    while True:
        cand = fit_path_for_windows(os.path.join(parent, f"{stem} ({idx}){ext}"))
        if _norm_key(cand) not in reserved and not os.path.exists(cand):
            return cand
        idx += 1


def _compute_target_dir(
    artist_root: str,
    *,
    post_id: str,
    post_title: str,
    pub_date: str,
    filename: str,
    options: FilterOptions,
    post_folder_registry: Dict[str, str],
    post_index: int = 0,
    tags: Optional[List[str]] = None,
    known_parts: Optional[List[str]] = None,
) -> Tuple[str, str]:
    """Compute `(target_dir, post_folder)` matching `DownloaderPostLayoutMixin`."""
    parts = [artist_root]

    if getattr(options, "separate_by_known", False):
        parts.extend(known_parts or ["Other"])

    if getattr(options, "tag_folder_mode", False):
        norm_tags = FilterEngine.normalize_tags(tags or [])
        if norm_tags:
            first_tag = FilterEngine.clean_filesystem_text(norm_tags[0], max_len=60, fallback="tag")
            parts.append(first_tag)
        else:
            parts.append("Untagged")

    date_folder_mode = getattr(options, "date_folder_mode", "none")
    if date_folder_mode and date_folder_mode != "none":
        parts.extend(resolve_date_folder_parts(pub_date, date_folder_mode))

    creator_base_parts = list(parts)
    post_subfolder_name = ""

    if getattr(options, "subfolder_per_post", True):
        raw_title = apply_remove_words_text(post_title, getattr(options, "remove_words", ""))
        clean_title = FilterEngine.clean_filesystem_text(raw_title, max_len=100, fallback="Untitled")
        if getattr(options, "manga_mode", False) and post_index > 0:
            clean_title = f"{post_index:03d} - {clean_title}"
        if getattr(options, "date_prefix", True) and pub_date:
            folder_name = f"[{pub_date}] {clean_title}"
        else:
            folder_name = clean_title

        cand_key = _norm_key(os.path.join(*parts, folder_name))
        owner = post_folder_registry.get(cand_key)
        if owner is not None and post_id and owner != post_id:
            folder_name = f"{folder_name} [{post_id}]"
            cand_key = _norm_key(os.path.join(*parts, folder_name))
        if post_id:
            post_folder_registry[cand_key] = post_id
        parts.append(folder_name)
        post_subfolder_name = folder_name

    post_folder = os.path.join(*parts)
    grp = getattr(options, "group_file_type", "none")
    if grp in ("post", "creator"):
        cat = FilterEngine.get_file_type_category(filename)
        if grp == "creator":
            if getattr(options, "subfolder_per_post", True) and post_subfolder_name:
                return os.path.join(*creator_base_parts, cat, post_subfolder_name), post_folder
            return os.path.join(*creator_base_parts, cat), post_folder
        return os.path.join(post_folder, cat), post_folder
    return post_folder, post_folder


def reorganize_watchlist_entry_layout(
    entry: Any,
    options: FilterOptions,
    archive_manager: Any = None,
    *,
    known_manager: Any = None,
    watchlist_manager: Any = None,
    site_in_folder_name: Optional[bool] = None,
    deduplicate_by_hash: bool = False,
    cancel_event: Optional[threading.Event] = None,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Reorganize a Watchlist creator's local folder(s) on disk to match `options`."""
    cname = str(getattr(entry, "creator_name", "") or getattr(entry, "user_id", "") or "Creator").strip()
    svc = str(getattr(entry, "service", "") or "").strip().lower()
    uid = str(getattr(entry, "user_id", "") or "").strip()

    dirs: List[str] = []
    seen_dir_keys: Set[str] = set()
    for d in [getattr(entry, "download_dir", ""), *(getattr(entry, "download_dirs", []) or [])]:
        if d and os.path.isdir(d):
            nd = os.path.normpath(d)
            dk = _norm_key(nd)
            if dk not in seen_dir_keys:
                seen_dir_keys.add(dk)
                dirs.append(nd)

    summary: Dict[str, Any] = {
        "ok": False,
        "creator_name": cname,
        "service": svc,
        "user_id": uid,
        "skipped_no_folder": False,
        "scanned_files": 0,
        "moved_files": 0,
        "unchanged_files": 0,
        "deduplicated_files": 0,
        "removed_empty_dirs": 0,
        "renamed_root_dirs": 0,
        "webp_converted": 0,
        "audio_tagged": 0,
        "sidecars_written": 0,
        "timestamps_updated": 0,
        "errors": 0,
        "error": "",
    }

    if not dirs:
        summary["ok"] = True
        summary["skipped_no_folder"] = True
        return summary

    if progress_callback:
        progress_callback(f"Scanning local layout for {cname}…")

    # Optional creator root `[service]` tag rename before scanning files
    if site_in_folder_name is not None:
        updated_dirs: List[str] = []
        for d in dirs:
            new_d, renamed = rename_creator_root_for_service_tag(
                d,
                service=svc,
                include_service=bool(site_in_folder_name),
                entry=entry,
                watchlist_manager=watchlist_manager,
                archive_manager=archive_manager,
            )
            if renamed:
                summary["renamed_root_dirs"] += 1
            updated_dirs.append(new_d)
        dirs = updated_dirs

    archive_by_path = _query_archive_metadata(archive_manager, dirs)
    archive_path_updates: List[Tuple[int, str]] = []
    errors_list: List[str] = []

    for artist_root in dirs:
        if cancel_event and cancel_event.is_set():
            summary["error"] = "Cancelled"
            return summary

        items: List[Dict[str, Any]] = []
        info_files: List[Tuple[str, str, str, str]] = []  # (path, post_id, post_title, pub_date)

        for cur_dir, dirnames, files in os.walk(artist_root):
            if cancel_event and cancel_event.is_set():
                summary["error"] = "Cancelled"
                return summary
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            post_dir, is_flat_root = _resolve_post_dir(cur_dir, artist_root)

            recs = GLOBAL_POST_META_INDEX.get_folder_records(post_dir) if not is_flat_root else []
            att_to_rec: Dict[str, Any] = {}
            if len(recs) > 1:
                for r in recs:
                    for att_name in (getattr(r, "attached_files", None) or []):
                        att_to_rec[str(att_name).strip().lower()] = r
            default_rec = recs[0] if len(recs) == 1 else None
            parsed_pub, parsed_pid, parsed_title = (
                parse_post_folder_name(os.path.basename(post_dir)) if not is_flat_root else ("", "", "")
            )

            for fname in sorted(files):
                fn_low = fname.lower()
                if fn_low in _SYSTEM_NAMES:
                    continue
                _, ext_low = os.path.splitext(fn_low)
                if ext_low in _IGNORED_EXTS:
                    continue

                full_p = os.path.normpath(os.path.join(cur_dir, fname))
                if fn_low in _INFO_NAMES:
                    rec0 = default_rec or (recs[0] if recs else None)
                    ip_pid = str(getattr(rec0, "post_id", "") or parsed_pid or "").strip()
                    ip_title = str(getattr(rec0, "title", "") or parsed_title or "").strip()
                    ip_pub = normalize_post_date_ymd(getattr(rec0, "published", "") or parsed_pub, fallback="")
                    info_files.append((full_p, ip_pid, ip_title, ip_pub))
                    continue

                rec = att_to_rec.get(fn_low) or default_rec
                arch = archive_by_path.get(_norm_key(full_p))
                pid = (
                    (arch["post_id"] if arch and arch.get("post_id") else "")
                    or (str(getattr(rec, "post_id", "") or "").strip() if rec is not None else "")
                    or parsed_pid
                )
                ptitle = (
                    (arch["post_title"] if arch and arch.get("post_title") else "")
                    or (str(getattr(rec, "title", "") or "").strip() if rec is not None else "")
                    or parsed_title
                )
                raw_pub = (
                    (str(getattr(rec, "published", "") or "") if rec is not None else "")
                    or parsed_pub
                    or (arch["downloaded_at"] if arch and arch.get("downloaded_at") else "")
                )
                pub_ymd = normalize_post_date_ymd(raw_pub, fallback="")
                if not pub_ymd:
                    try:
                        pub_ymd = datetime.datetime.fromtimestamp(os.path.getmtime(full_p)).strftime("%Y-%m-%d")
                    except OSError:
                        pub_ymd = ""

                orig_name = (arch["filename"] if arch and arch.get("filename") else "") or fname
                rec_tags = list(getattr(rec, "tags", None) or []) if rec is not None else []
                rec_content = str(getattr(rec, "content", "") or "") if rec is not None else ""
                items.append({
                    "src": full_p,
                    "cur_name": fname,
                    "orig_name": orig_name,
                    "post_id": pid,
                    "post_title": ptitle,
                    "pub_date": pub_ymd,
                    "tags": rec_tags,
                    "content": rec_content,
                    "record_id": arch["id"] if arch else None,
                })

        summary["scanned_files"] += len(items)
        if not items and not info_files:
            continue

        # Stable chronological ordering (especially important for manga_mode & numbering)
        items.sort(key=lambda it: (it["pub_date"] or "9999-99-99", it["post_id"] or "", it["post_title"] or "", it["cur_name"]))

        post_keys_seen: Dict[Tuple[str, str, str], int] = {}
        file_index_by_post: Dict[Tuple[str, str, str], int] = defaultdict(int)
        folder_counts: Dict[str, int] = defaultdict(int)
        post_folder_registry: Dict[str, str] = {}
        reserved_dests: Set[str] = set()
        known_cache: Dict[Tuple[str, str, str], List[str]] = {}
        post_filenames: Dict[Tuple[str, str, str], List[str]] = defaultdict(list)
        for it in items:
            post_filenames[(it["pub_date"], it["post_id"], it["post_title"])].append(it["orig_name"])

        raw_style = str(getattr(options, "filename_style", "") or "").strip().lower()
        keep_current_names = (raw_style == "keep_current")
        style = raw_style or FilenameStyles.POST_TITLE
        remove_words_str = str(getattr(options, "remove_words", "") or "").strip()
        manga_mode = bool(getattr(options, "manga_mode", False))
        do_webp = bool(getattr(options, "compress_to_webp", False))
        webp_quality = str(getattr(options, "webp_quality", "balanced") or "balanced")
        do_audio_meta = bool(getattr(options, "write_audio_metadata", False))
        do_sidecars = bool(getattr(options, "write_sidecars", False))
        sidecar_fmt = str(getattr(options, "sidecar_format", "json") or "json")
        sidecar_scope = str(getattr(options, "sidecar_scope", "per_file") or "per_file")
        do_mtime = bool(getattr(options, "set_file_mtime_to_post_date", False))
        should_reformat_name = (not keep_current_names) and (
            style in (
                FilenameStyles.DATE_POST_TITLE,
                FilenameStyles.DATE_BASED,
                FilenameStyles.POST_TITLE_GLOBAL_NUMBERING,
                FilenameStyles.CUSTOM,
                "original",
            )
            or manga_mode
            or bool(getattr(options, "file_index_prefix", False))
        )

        for it in items:
            if cancel_event and cancel_event.is_set():
                summary["error"] = "Cancelled"
                return summary

            src = it["src"]
            if not os.path.isfile(src):
                continue

            pid = it["post_id"]
            ptitle = it["post_title"]
            pub_ymd = it["pub_date"]
            pkey = (pub_ymd, pid, ptitle)
            if pkey not in post_keys_seen:
                post_keys_seen[pkey] = len(post_keys_seen) + 1
            p_idx = post_keys_seen[pkey]
            file_index_by_post[pkey] += 1
            fl_idx = file_index_by_post[pkey]

            known_parts: Optional[List[str]] = None
            if getattr(options, "separate_by_known", False):
                if pkey not in known_cache:
                    known_cache[pkey] = resolve_known_subpath(
                        post_title=ptitle,
                        tags=it["tags"],
                        filenames=post_filenames[pkey],
                        content=it["content"],
                        known_manager=known_manager,
                        archive_manager=archive_manager,
                        service=svc,
                        creator_name=cname,
                        base_dir=os.path.dirname(artist_root),
                    )
                known_parts = known_cache[pkey]

            # Only move into a post subfolder when we actually have a post title or post_id
            effective_opts = options
            if getattr(options, "subfolder_per_post", True) and not (ptitle or pid):
                effective_opts = FilterOptions.from_dict(options.to_dict())
                effective_opts.subfolder_per_post = False

            target_dir, _ = _compute_target_dir(
                artist_root,
                post_id=pid,
                post_title=ptitle or (f"Post {pid}" if pid else "Untitled"),
                pub_date=pub_ymd,
                filename=it["cur_name"],
                options=effective_opts,
                post_folder_registry=post_folder_registry,
                post_index=p_idx,
                tags=it["tags"],
                known_parts=known_parts,
            )

            folder_counts[target_dir] += 1
            seq_idx = folder_counts[target_dir]

            if manga_mode and not keep_current_names and style in (FilenameStyles.POST_TITLE, "original"):
                _, orig_ext = os.path.splitext(it["orig_name"] or it["cur_name"])
                dest_name = f"{fl_idx:03d}{orig_ext}"
            elif should_reformat_name and (
                ptitle
                or pid
                or style in (FilenameStyles.DATE_BASED, "original")
                or bool(getattr(options, "file_index_prefix", False))
            ):
                dest_name = FilterEngine.format_custom_filename(
                    original_filename=it["orig_name"],
                    post_title=ptitle or f"Post {pid}",
                    post_date=pub_ymd,
                    post_index=p_idx,
                    file_index=fl_idx,
                    options=options,
                    folder_index=seq_idx,
                    post_id=pid,
                    artist=cname,
                    service=svc,
                    user_id=uid,
                )
            else:
                dest_name = it["cur_name"]

            if remove_words_str:
                dest_name = apply_remove_words_filename(dest_name, remove_words_str)

            dest_path = fit_path_for_windows(os.path.join(target_dir, dest_name))
            src_k = _norm_key(src)
            dst_k = _norm_key(dest_path)
            final_path = src
            deduped_away = False

            if src_k == dst_k:
                reserved_dests.add(dst_k)
                summary["unchanged_files"] += 1
            else:
                try:
                    if dst_k in reserved_dests or os.path.exists(dest_path):
                        if os.path.isfile(dest_path) and _files_identical(src, dest_path):
                            os.remove(src)
                            reserved_dests.add(dst_k)
                            summary["deduplicated_files"] += 1
                            if it["record_id"] is not None:
                                archive_path_updates.append((it["record_id"], dest_path))
                            final_path = dest_path
                            deduped_away = True
                        else:
                            dest_path = _disambiguate_dest(dest_path, pid, reserved_dests)
                            dst_k = _norm_key(dest_path)

                    if not deduped_away:
                        _move_file_safe(src, dest_path)
                        reserved_dests.add(dst_k)
                        summary["moved_files"] += 1
                        final_path = dest_path
                        if it["record_id"] is not None:
                            archive_path_updates.append((it["record_id"], dest_path))
                except OSError as ex:
                    summary["errors"] += 1
                    errors_list.append(f"{os.path.basename(src)}: {ex}")
                    continue

            # Local post-processing on `final_path`
            if not deduped_away and os.path.isfile(final_path):
                if do_webp:
                    converted = convert_local_file_to_webp(final_path, webp_quality)
                    if converted:
                        final_path = converted
                        reserved_dests.add(_norm_key(converted))
                        summary["webp_converted"] += 1
                        if it["record_id"] is not None:
                            archive_path_updates.append((it["record_id"], converted))

                if do_audio_meta and tag_local_audio_file(
                    final_path,
                    artist=cname,
                    title=ptitle or os.path.splitext(os.path.basename(final_path))[0],
                    album=ptitle or cname,
                    date=pub_ymd,
                ):
                    summary["audio_tagged"] += 1

                if do_sidecars:
                    summary["sidecars_written"] += write_local_sidecar(
                        final_path,
                        sidecar_format=sidecar_fmt,
                        sidecar_scope=sidecar_scope,
                        post_id=pid,
                        post_title=ptitle,
                        creator_name=cname,
                        service=svc,
                        user_id=uid,
                        pub_date=pub_ymd,
                        tags=it["tags"],
                        orig_name=it["orig_name"],
                    )

                if do_mtime and apply_local_file_timestamp(final_path, pub_ymd):
                    summary["timestamps_updated"] += 1

        # Relocate post_info.txt sidecars into the updated layout:
        # - subfolder_per_post=True: move alongside each post folder
        # - subfolder_per_post=False: merge into a single creator-root post_info.txt so old post folders can be cleaned up
        if getattr(options, "subfolder_per_post", True):
            for info_src, ip_pid, ip_title, ip_pub in info_files:
                if not os.path.isfile(info_src) or not (ip_title or ip_pid):
                    continue
                ip_key = (ip_pub, ip_pid, ip_title)
                target_dir, post_folder = _compute_target_dir(
                    artist_root,
                    post_id=ip_pid,
                    post_title=ip_title or f"Post {ip_pid}",
                    pub_date=ip_pub,
                    filename=post_info_name(),
                    options=options,
                    post_folder_registry=post_folder_registry,
                    post_index=post_keys_seen.get(ip_key, 0),
                    known_parts=known_cache.get(ip_key),
                )
                info_dest_dir = target_dir if getattr(options, "group_file_type", "none") == "creator" else post_folder
                info_dest = fit_path_for_windows(os.path.join(info_dest_dir, os.path.basename(info_src)))
                if _norm_key(info_src) != _norm_key(info_dest) and not os.path.exists(info_dest):
                    try:
                        _move_file_safe(info_src, info_dest)
                    except OSError:
                        pass
        elif info_files:
            root_info = os.path.join(artist_root, post_info_name())
            root_info_k = _norm_key(root_info)
            try:
                existing_root_txt = ""
                if os.path.isfile(root_info):
                    with open(root_info, "r", encoding="utf-8", errors="replace") as rf:
                        existing_root_txt = rf.read()
                appended_chunks: List[str] = []
                to_remove: List[str] = []
                for info_src, ip_pid, _ip_title, _ip_pub in info_files:
                    if not os.path.isfile(info_src) or _norm_key(info_src) == root_info_k:
                        continue
                    try:
                        with open(info_src, "r", encoding="utf-8", errors="replace") as sf:
                            body = sf.read().strip()
                        marker = f"Post ID: {ip_pid}" if ip_pid else body[:120]
                        if body and (not marker or (marker not in existing_root_txt and all(marker not in c for c in appended_chunks))):
                            appended_chunks.append(body)
                        to_remove.append(info_src)
                    except OSError:
                        pass
                if appended_chunks:
                    sep = "\n\n" + ("=" * 60) + "\n\n"
                    merged = (existing_root_txt.rstrip() + sep if existing_root_txt.strip() else "") + sep.join(appended_chunks) + "\n"
                    with open(root_info, "w", encoding="utf-8") as wf:
                        wf.write(merged)
                for old_info in to_remove:
                    try:
                        os.remove(old_info)
                    except OSError:
                        pass
            except OSError:
                pass

        if deduplicate_by_hash:
            dedup_cnt, dedup_updates = deduplicate_folder_by_hash(
                artist_root,
                archive_by_path=archive_by_path,
                cancel_event=cancel_event,
            )
            summary["deduplicated_files"] += dedup_cnt
            archive_path_updates.extend(dedup_updates)

        summary["removed_empty_dirs"] += _remove_empty_subdirs(artist_root)

    if archive_path_updates and archive_manager is not None:
        archive_manager.set_file_paths(archive_path_updates)

    summary["ok"] = True
    if errors_list:
        summary["error"] = "; ".join(errors_list[:3])
    logger.info(
        f"🗂️ [WatchlistLayout] {cname}: scanned {summary['scanned_files']:,} file(s) — "
        f"moved {summary['moved_files']:,}, unchanged {summary['unchanged_files']:,}, "
        f"deduplicated {summary['deduplicated_files']:,}, cleaned {summary['removed_empty_dirs']:,} empty folder(s).",
        category="watchlist",
    )
    return summary
