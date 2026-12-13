"""
Watchlist Disk-to-Posts Rebuilder (`WatchlistDiskRebuilder`).

Scans a tracked Watchlist creator's local download folder(s) on disk, fetches their online
post catalog, matches physical files/folders to real online posts and attachment IDs, and
bulk-indexes them into `download_archive.db` so Browser color coding (green/yellow/missing),
Archive tracking, and duplicate skipping accurately reflect what is physically on disk.
"""

from __future__ import annotations

import datetime
import os
import re
import threading
import time
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from core.filter_options import normalize_post_date_ymd
from core.legacy_library_adopter import (
    extract_embedded_post_id,
    extract_uuid_token,
    normalize_legacy_stem,
)
from core.local_library_helpers import (
    _TYPE_SUBFOLDERS,
    _normalize_post_title,
    parse_post_folder_name,
)
from core.logger import logger
from core.parser import KemonoURLParser, canonical_site_url
from core.post_metadata_index import GLOBAL_POST_META_INDEX

_IGNORED_EXTS = {
    ".part", ".tmp", ".crdownload", ".aria2", ".download",
    ".bak", ".swp", ".swo", ".temp", ".ds_store", ".url", ".lnk",
}
_IGNORED_NAMES = {
    "thumbs.db", "desktop.ini", ".ds_store", "post_info.txt", "info.txt", "post_links.txt",
}
_INDEX_PREFIX_RE = re.compile(r"^(?:\d{4}-\d{2}-\d{2}[_\-\s]+)?(?:\d{1,5}[_\-\s]+)?(.+)$")


def _strip_filename_prefixes(filename: str) -> str:
    """Strip common leading date (`2026-11-08_`) and sequence index (`001_`) prefixes."""
    raw = os.path.basename(filename or "").strip()
    m = _INDEX_PREFIX_RE.match(raw)
    return (m.group(1) if m else raw).strip().lower()


def _clean_rel_for_file(fobj: Dict[str, Any]) -> str:
    """Produce the same canonical `clean_rel` key used by `KemonoDownloader` for `file_id`."""
    raw = str(fobj.get("_orig_path") or fobj.get("path") or fobj.get("storageKey") or fobj.get("url") or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        raw = "/" + raw.split("://", 1)[1].split("?", 1)[0].partition("/")[2]
    else:
        raw = raw.split("?", 1)[0]
    if not raw.startswith("/"):
        raw = "/" + raw
    if raw.startswith("/data/"):
        raw = raw[5:]
    if not raw.startswith("/"):
        raw = "/" + raw
    return raw


def _collect_online_post_attachments(post: Dict[str, Any]) -> List[Dict[str, str]]:
    """Extract deduplicated online attachment descriptors for a post."""
    out: List[Dict[str, str]] = []
    seen_rel: Set[str] = set()
    raw_items: List[Dict[str, Any]] = []
    mf = post.get("file")
    if isinstance(mf, dict) and (mf.get("path") or mf.get("storageKey") or mf.get("url")):
        raw_items.append(mf)
    for a in (post.get("attachments") or post.get("media") or []):
        if isinstance(a, dict) and (a.get("path") or a.get("storageKey") or a.get("url")):
            raw_items.append(a)

    for idx, item in enumerate(raw_items, 1):
        clean_rel = _clean_rel_for_file(item)
        if not clean_rel:
            continue
        rel_low = clean_rel.lower()
        if rel_low in seen_rel:
            continue
        seen_rel.add(rel_low)
        from core.path_utils import ensure_filename_extension
        name = str(item.get("name") or item.get("originalFilename") or os.path.basename(clean_rel) or f"file_{idx}").strip()
        name = ensure_filename_extension(name, source_path=clean_rel)
        stem, ext = os.path.splitext(name.lower())
        raw_sz = item.get("size") or item.get("file_size") or item.get("bytes") or 0
        try:
            att_size = max(0, int(raw_sz or 0))
        except (TypeError, ValueError):
            att_size = 0
        out.append({
            "clean_rel": clean_rel,
            "name": name,
            "name_lower": name.lower(),
            "stripped_lower": _strip_filename_prefixes(name),
            "legacy_stem": normalize_legacy_stem(name),
            "uuid": extract_uuid_token(name) or extract_uuid_token(clean_rel),
            "stem_lower": stem,
            "ext_lower": ext,
            "size": att_size,
        })
    return out


def _trim_post_to_missing_attachments(post: Dict[str, Any], missing_rels_lower: Set[str]) -> Dict[str, Any]:
    """Return a shallow copy of `post` containing only attachments in `missing_rels_lower`."""
    trimmed = dict(post)
    mf = post.get("file")
    if isinstance(mf, dict) and (mf.get("path") or mf.get("storageKey") or mf.get("url")):
        rel_low = _clean_rel_for_file(mf).lower()
        if rel_low not in missing_rels_lower:
            trimmed["file"] = {}
    if isinstance(post.get("attachments"), list):
        trimmed["attachments"] = [
            a for a in post["attachments"]
            if isinstance(a, dict) and _clean_rel_for_file(a).lower() in missing_rels_lower
        ]
    if isinstance(post.get("media"), list):
        trimmed["media"] = [
            m for m in post["media"]
            if isinstance(m, dict) and _clean_rel_for_file(m).lower() in missing_rels_lower
        ]
    return trimmed


def _scan_creator_disk_files(dirs: List[str], cancel_event: Optional[threading.Event] = None) -> List[Dict[str, Any]]:
    """Walk all existing directories for a creator and build normalized disk file records."""
    records: List[Dict[str, Any]] = []
    seen_paths: Set[str] = set()
    valid_dirs = [os.path.normpath(d) for d in dirs if d and os.path.isdir(d)]

    for artist_dir in valid_dirs:
        for root, dirnames, files in os.walk(artist_dir):
            if cancel_event and cancel_event.is_set():
                return records
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            folder_base = os.path.basename(root)
            if root != artist_dir and folder_base.lower() in _TYPE_SUBFOLDERS:
                post_dir = os.path.dirname(root)
            else:
                post_dir = root

            is_flat_root = (os.path.normcase(post_dir) == os.path.normcase(artist_dir))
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

            # Collect media stems in this folder so metadata sidecars (.json/.txt matching a media stem) are ignored
            media_stems = {
                os.path.splitext(f)[0].lower()
                for f in files
                if os.path.splitext(f)[1].lower() not in (".json", ".txt", *_IGNORED_EXTS)
            }

            for fname in files:
                fn_low = fname.lower()
                if fn_low in _IGNORED_NAMES:
                    continue
                stem_low, ext_low = os.path.splitext(fn_low)
                if ext_low in _IGNORED_EXTS:
                    continue
                if ext_low in (".json", ".txt") and stem_low in media_stems:
                    continue

                full_p = os.path.normpath(os.path.join(root, fname))
                norm_k = os.path.normcase(full_p)
                if norm_k in seen_paths:
                    continue
                seen_paths.add(norm_k)

                try:
                    st = os.stat(full_p)
                    if st.st_size <= 0:
                        continue
                    fsize = int(st.st_size)
                    fmtime = float(st.st_mtime)
                except OSError:
                    continue

                rec = att_to_rec.get(fn_low) or default_rec
                pid = str(getattr(rec, "post_id", "") or "").strip() if rec is not None else parsed_pid
                if not pid:
                    pid = extract_embedded_post_id(fname, os.path.basename(post_dir))
                ptitle = str(getattr(rec, "title", "") or "").strip() if rec is not None else parsed_title
                pub = str(getattr(rec, "published", "") or "")[:10] if rec is not None else parsed_pub

                records.append({
                    "path": full_p,
                    "filename": fname,
                    "filename_lower": fn_low,
                    "stripped_lower": _strip_filename_prefixes(fname),
                    "legacy_stem": normalize_legacy_stem(fname),
                    "uuid": extract_uuid_token(fname),
                    "stem_lower": os.path.splitext(_strip_filename_prefixes(fname))[0],
                    "ext_lower": ext_low,
                    "size": fsize,
                    "mtime": fmtime,
                    "post_id": pid,
                    "pub_date": pub,
                    "norm_title": _normalize_post_title(ptitle),
                    "is_flat": is_flat_root or not (pid or ptitle),
                })

    return records


def _commit_matched_records(archive_manager, rows: List[Tuple]) -> int:
    """Bulk-upsert matched disk file records into `download_archive.db` in a single WAL transaction."""
    if not rows or archive_manager is None:
        return 0
    with archive_manager._lock:
        if archive_manager._conn is None:
            archive_manager._init_db_unlocked()
        if archive_manager._conn is None:
            return 0
        try:
            archive_manager._conn.executemany(
                """
                INSERT INTO downloaded_files
                (service, creator_id, creator_name, post_id, post_title, file_id, file_hash, filename,
                 file_size, file_ext, downloaded_at, file_path, is_missing, last_verified_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(service, post_id, file_id) DO UPDATE SET
                    creator_id = CASE WHEN excluded.creator_id != '' THEN excluded.creator_id ELSE downloaded_files.creator_id END,
                    creator_name = CASE WHEN excluded.creator_name != '' THEN excluded.creator_name ELSE downloaded_files.creator_name END,
                    post_title = CASE WHEN excluded.post_title != '' THEN excluded.post_title ELSE downloaded_files.post_title END,
                    filename = CASE WHEN excluded.filename != '' THEN excluded.filename ELSE downloaded_files.filename END,
                    file_size = CASE WHEN excluded.file_size > 0 THEN excluded.file_size ELSE downloaded_files.file_size END,
                    file_ext = CASE WHEN excluded.file_ext != '' THEN excluded.file_ext ELSE downloaded_files.file_ext END,
                    file_path = excluded.file_path,
                    is_missing = 0,
                    last_verified_at = excluded.last_verified_at;
                """,
                rows,
            )
            archive_manager._conn.commit()
            archive_manager._invalidate_stats_cache()
            return len(rows)
        except Exception as e:
            logger.error(f"[WatchlistRebuild] Failed committing matched records: {e}", category="archive")
            return 0


def rebuild_watchlist_entry(
    entry: Any,
    api_client: Any,
    archive_manager: Any,
    *,
    cancel_event: Optional[threading.Event] = None,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Scan a single Watchlist creator's local folder(s) on disk, fetch their online posts,
    match physical files to posts/attachments, and persist matches into `download_archive.db`.
    """
    cname = str(getattr(entry, "creator_name", "") or getattr(entry, "user_id", "") or "Creator").strip()
    svc = str(getattr(entry, "service", "") or "").strip().lower()
    uid = str(getattr(entry, "user_id", "") or "").strip()
    dom = str(getattr(entry, "domain", "") or "pawchive.pw").strip().lower()
    url = str(getattr(entry, "url", "") or "").strip() or canonical_site_url(dom, svc, uid)

    dirs: List[str] = []
    for d in [getattr(entry, "download_dir", ""), *(getattr(entry, "download_dirs", []) or [])]:
        if d and os.path.isdir(d):
            nd = os.path.normpath(d)
            if nd not in dirs:
                dirs.append(nd)

    summary: Dict[str, Any] = {
        "ok": False,
        "creator_name": cname,
        "service": svc,
        "user_id": uid,
        "skipped_no_folder": False,
        "disk_files": 0,
        "online_posts": 0,
        "matched_posts": 0,
        "complete_posts": 0,
        "partial_posts": 0,
        "missing_posts": 0,
        "matched_files": 0,
        "missing_files": 0,
        "missing_only_files": 0,
        "partial_missing_files": 0,
        "unmatched_disk_files": 0,
        "missing_post_objects": [],
        "partial_post_objects": [],
        "error": "",
    }

    if not dirs:
        summary["ok"] = True
        summary["skipped_no_folder"] = True
        return summary

    if progress_callback:
        progress_callback(f"Scanning disk files for {cname}…")
    disk_files = _scan_creator_disk_files(dirs, cancel_event=cancel_event)
    summary["disk_files"] = len(disk_files)
    if cancel_event and cancel_event.is_set():
        summary["error"] = "Cancelled"
        return summary
    if not disk_files:
        summary["ok"] = True
        return summary

    # Build O(1) lookup indexes over physical disk files (including UUID & legacy *source stems)
    by_post_id: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_date_title: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    by_title: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_uuid: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_legacy_stem: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    flat_by_name: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    flat_by_stem: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for df in disk_files:
        if df["post_id"]:
            by_post_id[df["post_id"]].append(df)
        if df["pub_date"] and df["norm_title"]:
            by_date_title[(df["pub_date"], df["norm_title"])].append(df)
        if len(df["norm_title"]) >= 4:
            by_title[df["norm_title"]].append(df)
        if df.get("uuid"):
            by_uuid[df["uuid"]].append(df)
        if df.get("legacy_stem") and len(df["legacy_stem"]) >= 4:
            by_legacy_stem[df["legacy_stem"]].append(df)
        if df["is_flat"]:
            flat_by_name[df["stripped_lower"]].append(df)
            flat_by_name[df["filename_lower"]].append(df)
            if df["stem_lower"]:
                flat_by_stem[df["stem_lower"]].append(df)

    if progress_callback:
        progress_callback(f"Fetching online posts for {cname}…")
    parsed = KemonoURLParser.parse(url)
    if not parsed.is_valid:
        summary["error"] = f"Invalid creator URL: {url}"
        return summary

    try:
        from core.watchlist_multisource import fetch_merged_creator_posts
        online_posts, multi_stats = fetch_merged_creator_posts(
            entry,
            api_client,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )
        summary["secondary_sources_checked"] = multi_stats.get("secondary_sources_checked", 0)
        summary["secondary_added_posts"] = multi_stats.get("secondary_added_posts", 0)
        summary["secondary_supplemented_files"] = multi_stats.get("secondary_supplemented_files", 0)
    except Exception as ex:
        summary["error"] = str(ex)
        return summary

    if cancel_event and cancel_event.is_set():
        summary["error"] = "Cancelled"
        return summary

    summary["online_posts"] = len(online_posts)
    if not online_posts:
        summary["ok"] = True
        summary["unmatched_disk_files"] = len(disk_files)
        return summary

    used_paths: Set[str] = set()
    db_rows: List[Tuple] = []
    now_iso = datetime.datetime.now().isoformat()

    for post in online_posts:
        if not isinstance(post, dict):
            continue
        pid = str(post.get("id") or "").strip()
        if not pid:
            continue
        ptitle = str(post.get("title") or f"Post {pid}").strip()
        raw_pub = post.get("published") or post.get("added") or post.get("createdAt") or ""
        pub_ymd = normalize_post_date_ymd(raw_pub, fallback="")
        ntitle = _normalize_post_title(ptitle)
        atts = _collect_online_post_attachments(post)

        # Locate matching disk files for this post
        matched_disk: List[Dict[str, Any]] = []
        if pid in by_post_id:
            matched_disk = [d for d in by_post_id[pid] if d["path"] not in used_paths]
        if not matched_disk and pub_ymd and ntitle and (pub_ymd, ntitle) in by_date_title:
            matched_disk = [d for d in by_date_title[(pub_ymd, ntitle)] if d["path"] not in used_paths]
        if not matched_disk and len(ntitle) >= 4 and ntitle in by_title:
            matched_disk = [d for d in by_title[ntitle] if d["path"] not in used_paths]
        if not matched_disk and len(ntitle) >= 16:
            # Handle Windows 80-char truncated post folder names
            for (d_pub, d_title), cands in by_date_title.items():
                if pub_ymd and d_pub and d_pub != pub_ymd:
                    continue
                if len(d_title) >= 16 and (ntitle.startswith(d_title) or d_title.startswith(ntitle)):
                    avail = [d for d in cands if d["path"] not in used_paths]
                    if avail:
                        matched_disk = avail
                        break
            if not matched_disk:
                for d_title, cands in by_title.items():
                    if len(d_title) >= 16 and (ntitle.startswith(d_title) or d_title.startswith(ntitle)):
                        avail = [d for d in cands if d["path"] not in used_paths]
                        if avail:
                            matched_disk = avail
                            break

        # Flat-folder, UUID, and legacy `*source` filename fallback
        if not matched_disk and atts:
            for att in atts:
                cands = []
                if att.get("uuid") and att["uuid"] in by_uuid:
                    cands.extend(by_uuid[att["uuid"]])
                if flat_by_name:
                    cands.extend(flat_by_name.get(att["name_lower"]) or [])
                    cands.extend(flat_by_name.get(att["stripped_lower"]) or [])
                if att.get("legacy_stem") and att["legacy_stem"] in by_legacy_stem:
                    cands.extend(by_legacy_stem[att["legacy_stem"]])
                for cand in cands:
                    if cand["path"] not in used_paths and cand not in matched_disk:
                        matched_disk.append(cand)
                        break

        if not matched_disk:
            if atts:
                summary["missing_posts"] += 1
                summary["missing_only_files"] += len(atts)
                summary["missing_files"] += len(atts)
                summary["missing_post_objects"].append(post)
            continue

        # Pair each matched disk file to the best online attachment so `file_id` matches Downloader's exact format
        remaining_atts = list(atts)
        paired_count = 0
        for df in matched_disk:
            used_paths.add(df["path"])
            chosen_idx = -1
            for idx_a, att in enumerate(remaining_atts):
                if (
                    (df.get("uuid") and att.get("uuid") and df["uuid"] == att["uuid"])
                    or df["filename_lower"] == att["name_lower"]
                    or df["stripped_lower"] == att["name_lower"]
                    or df["stripped_lower"] == att["stripped_lower"]
                    or (df.get("legacy_stem") and att.get("legacy_stem") and len(df["legacy_stem"]) >= 4 and df["legacy_stem"] == att["legacy_stem"])
                ):
                    chosen_idx = idx_a
                    break
            if chosen_idx < 0:
                # Converted format match (e.g. .png -> .webp/.avif or .mov -> .mp4)
                for idx_a, att in enumerate(remaining_atts):
                    if df["stem_lower"] and att["stem_lower"] and df["stem_lower"] == att["stem_lower"]:
                        chosen_idx = idx_a
                        break
            if chosen_idx < 0 and remaining_atts:
                # Same-extension positional fallback within the matched post folder
                for idx_a, att in enumerate(remaining_atts):
                    if df["ext_lower"] and df["ext_lower"] == att["ext_lower"]:
                        chosen_idx = idx_a
                        break

            chosen_att = remaining_atts[chosen_idx] if chosen_idx >= 0 else None
            # If the API provides an exact byte size and the unconverted disk file has a different size,
            # treat it as mismatched so it stays queued for repair instead of being marked intact.
            is_size_mismatch = bool(
                chosen_att is not None
                and chosen_att.get("size", 0) > 0
                and df["ext_lower"] == chosen_att.get("ext_lower")
                and df["size"] != chosen_att["size"]
            )
            if is_size_mismatch:
                continue

            if chosen_idx >= 0:
                remaining_atts.pop(chosen_idx)

            file_id = (
                f"{pid}_{chosen_att['clean_rel']}"
                if chosen_att is not None
                else f"{pid}_/{df['filename']}"
            )
            dl_ts = datetime.datetime.fromtimestamp(df["mtime"]).isoformat()
            db_rows.append((
                svc,
                uid,
                cname,
                pid,
                ptitle,
                file_id,
                "",
                df["filename"],
                df["size"],
                df["ext_lower"],
                dl_ts,
                df["path"],
                0,
                now_iso,
            ))
            paired_count += 1

        summary["matched_posts"] += 1
        summary["matched_files"] += paired_count
        expected_cnt = len(atts)
        if expected_cnt <= 0 or not remaining_atts:
            summary["complete_posts"] += 1
        else:
            gap = len(remaining_atts)
            summary["partial_posts"] += 1
            summary["partial_missing_files"] += gap
            summary["missing_files"] += gap
            missing_rels = {a["clean_rel"].lower() for a in remaining_atts}
            summary["partial_post_objects"].append(_trim_post_to_missing_attachments(post, missing_rels))

    summary["unmatched_disk_files"] = max(0, len(disk_files) - len(used_paths))

    if db_rows and archive_manager is not None:
        if progress_callback:
            progress_callback(f"Saving {len(db_rows):,} matched files for {cname}…")
        _commit_matched_records(archive_manager, db_rows)

    summary["ok"] = True
    logger.info(
        f"🔄 [WatchlistRebuild] {cname}: matched {summary['matched_files']:,} file(s) across "
        f"{summary['matched_posts']:,}/{summary['online_posts']:,} post(s) "
        f"({summary['complete_posts']:,} complete, {summary['partial_posts']:,} partial, "
        f"{summary['missing_files']:,} missing file(s)).",
        category="watchlist",
    )
    return summary
