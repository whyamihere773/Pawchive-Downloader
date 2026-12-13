"""Legacy Download Adopter & Filename Intelligence Engine (Issue #58-3).

Adopts pre-existing downloads created before Pawchive Downloader (e.g. OF-DL, gallery-dl,
Cyberdrop-DL, manual browser saves) into a creator's standardized Pawchive library folder
and records them in `download_archive.db` so future downloads skip already-owned files.

Supports matching by:
- Canonical UUID tokens (e.g. `xxxxx-0198990c-52d0-7223-ab02-fd7a7cd8e5fd.mp4` -> `0198990c-...`)
- Legacy `*source.mp4` / `*_source.*` / `*_original.*` normalized stems
- Embedded Post IDs in filenames or folder names (`[12345678]`, `(12345678)`, `post_12345678`)
- Exact filenames, date/index-stripped filenames, and converted-format stems
- Exact `(byte_size, ext)` fallback when API provides exact file sizes
"""

from __future__ import annotations

import datetime
import os
import re
import shutil
import threading
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from core.filter_engine import FilterEngine, FilterOptions, MediaTypes
from core.filter_options import normalize_post_date_ymd
from core.local_library_helpers import _TYPE_SUBFOLDERS, _normalize_post_title, parse_post_folder_name
from core.logger import logger
from core.path_utils import ensure_filename_extension, post_id_tag

_IGNORED_EXTS = {
    ".part", ".tmp", ".crdownload", ".aria2", ".download",
    ".bak", ".swp", ".swo", ".temp", ".ds_store", ".url", ".lnk", ".db", ".sqlite",
}
_IGNORED_NAMES = {
    "thumbs.db", "desktop.ini", ".ds_store", "post_info.txt", "info.txt", "post_links.txt",
}

_UUID_RE = re.compile(
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
    re.IGNORECASE,
)
_LEADING_PREFIX_RE = re.compile(
    r"^(?:\d{4}[-_]\d{2}[-_]\d{2}(?:[T _-]\d{2}[-_:]\d{2}(?:[-_:]\d{2})?)?[ _-]+)?(?:\d{1,5}[ _-]+)?"
)
_TRAILING_SOURCE_RE = re.compile(
    r"(?:[ _-]+(?:source|original|orig|full|hd|raw|master)|\s*\(\d+\))+$",
    re.IGNORECASE,
)
_EMBEDDED_PID_PATTERNS = (
    re.compile(r"(?:^|[\s_\-\[\(])post[_\-\s#]?(\d{5,14})(?:$|[\s_\-\]\)\.])", re.IGNORECASE),
    re.compile(r"\[(\d{5,14})\]"),
    re.compile(r"\((\d{5,14})\)"),
    re.compile(r"^\d{4}[-_]\d{2}[-_]\d{2}[_\-\s]+(\d{6,14})[_\-\s]"),
    re.compile(r"^(\d{7,14})[_\-\s]"),
)


def extract_uuid_token(text: str) -> str:
    """Extract canonical lowercase UUID from a filename/URL (e.g. `2892ac-0198990c-...mp4`)."""
    m = _UUID_RE.search(str(text or ""))
    return m.group(1).lower() if m else ""


def extract_embedded_post_id(filename: str, folder_name: str = "") -> str:
    """Extract an embedded numeric post ID from a filename or parent folder name."""
    for candidate in (folder_name, filename):
        raw = str(candidate or "").strip()
        if not raw:
            continue
        for pat in _EMBEDDED_PID_PATTERNS:
            m = pat.search(raw)
            if m:
                return m.group(1)
    return ""


def is_source_media_variant(filename: str) -> bool:
    """Return True if filename uses a legacy `*source.<ext>` or `*_original.<ext>` suffix."""
    stem = os.path.splitext(os.path.basename(str(filename or "")))[0].strip().lower()
    return stem == "source" or stem.endswith(("source", "_source", "-source", "_original", "-original"))


def normalize_legacy_stem(filename: str) -> str:
    """Normalize a filename stem for legacy matching (strips dates, indices, `_source`, and hex UUID prefixes)."""
    base = os.path.basename(str(filename or "")).strip()
    stem, _ = os.path.splitext(base)
    uuid_tok = extract_uuid_token(stem)
    if uuid_tok:
        return uuid_tok
    cleaned = _LEADING_PREFIX_RE.sub("", stem).strip()
    cleaned = _TRAILING_SOURCE_RE.sub("", cleaned).strip(" _-.")
    return (cleaned or stem).lower()


def _clean_rel_for_attachment(item: Dict[str, Any]) -> str:
    raw = str(item.get("_orig_path") or item.get("path") or item.get("storageKey") or item.get("url") or "").strip()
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


def _flatten_online_attachments(posts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Build flat descriptors for every attachment across a creator's online posts."""
    out: List[Dict[str, Any]] = []
    for post in (posts or []):
        if not isinstance(post, dict):
            continue
        pid = str(post.get("id") or "").strip()
        if not pid:
            continue
        ptitle = str(post.get("title") or f"Post {pid}").strip()
        pub_ymd = normalize_post_date_ymd(
            post.get("published") or post.get("added") or post.get("createdAt") or "",
            fallback="",
        )
        raw_items: List[Dict[str, Any]] = []
        mf = post.get("file")
        if isinstance(mf, dict) and (mf.get("path") or mf.get("storageKey") or mf.get("url")):
            raw_items.append(mf)
        for a in (post.get("attachments") or post.get("media") or []):
            if isinstance(a, dict) and (a.get("path") or a.get("storageKey") or a.get("url")):
                raw_items.append(a)

        seen_rel: Set[str] = set()
        for idx, item in enumerate(raw_items, 1):
            clean_rel = _clean_rel_for_attachment(item)
            if not clean_rel:
                continue
            rel_low = clean_rel.lower()
            if rel_low in seen_rel:
                continue
            seen_rel.add(rel_low)
            name = str(item.get("name") or item.get("originalFilename") or os.path.basename(clean_rel) or f"file_{idx}").strip()
            name = ensure_filename_extension(name, source_path=clean_rel)
            stem, ext = os.path.splitext(name.lower())
            raw_sz = item.get("size") or item.get("file_size") or item.get("bytes") or 0
            try:
                sz = max(0, int(raw_sz or 0))
            except (TypeError, ValueError):
                sz = 0
            out.append({
                "post": post,
                "post_id": pid,
                "post_title": ptitle,
                "pub_date": pub_ymd,
                "norm_title": _normalize_post_title(ptitle),
                "att_index": idx,
                "clean_rel": clean_rel,
                "file_id": f"{pid}_{clean_rel}",
                "name": name,
                "name_lower": name.lower(),
                "stem_lower": stem,
                "legacy_stem": normalize_legacy_stem(name),
                "uuid": extract_uuid_token(name) or extract_uuid_token(clean_rel),
                "ext_lower": ext,
                "size": sz,
            })
    return out


def match_legacy_files_to_posts(
    disk_files: List[Dict[str, Any]],
    online_posts: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Match pre-existing disk files against online posts using O(1) multi-signal indexes.

    Returns `(matched_pairs, unmatched_files)` where each matched pair is:
    `{"disk": disk_rec, "attachment": att_rec, "reason": str}`.
    """
    atts = _flatten_online_attachments(online_posts)
    by_uuid: Dict[str, List[int]] = defaultdict(list)
    by_name: Dict[str, List[int]] = defaultdict(list)
    by_legacy_stem_ext: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    by_legacy_stem: Dict[str, List[int]] = defaultdict(list)
    by_post_id: Dict[str, List[int]] = defaultdict(list)
    by_size_ext: Dict[Tuple[int, str], List[int]] = defaultdict(list)

    for idx, att in enumerate(atts):
        if att["uuid"]:
            by_uuid[att["uuid"]].append(idx)
        by_name[att["name_lower"]].append(idx)
        if att["legacy_stem"] and len(att["legacy_stem"]) >= 4:
            by_legacy_stem_ext[(att["legacy_stem"], att["ext_lower"])].append(idx)
            by_legacy_stem[att["legacy_stem"]].append(idx)
        by_post_id[att["post_id"]].append(idx)
        if att["size"] > 0 and att["ext_lower"]:
            by_size_ext[(att["size"], att["ext_lower"])].append(idx)

    used_att_idxs: Set[int] = set()
    matched: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, Any]] = []

    def _pick_unused(candidates: List[int], prefer_ext: str = "", prefer_pid: str = "") -> int:
        avail = [i for i in candidates if i not in used_att_idxs]
        if not avail:
            return -1
        if prefer_pid:
            pid_hits = [i for i in avail if atts[i]["post_id"] == prefer_pid]
            if pid_hits:
                avail = pid_hits
        if prefer_ext:
            ext_hits = [i for i in avail if atts[i]["ext_lower"] == prefer_ext]
            if ext_hits:
                return ext_hits[0]
        return avail[0]

    for df in disk_files:
        f_uuid = df.get("uuid") or extract_uuid_token(df["filename"])
        f_pid = df.get("post_id") or ""
        f_ext = df.get("ext_lower") or ""
        f_name = df.get("filename_lower") or ""
        f_stem = df.get("legacy_stem") or normalize_legacy_stem(df["filename"])
        f_size = int(df.get("size") or 0)

        chosen = -1
        reason = ""

        # 1. Canonical UUID match (e.g. xxxxx-0198990c-52d0-7223-ab02-fd7a7cd8e5fd.mp4)
        if f_uuid and f_uuid in by_uuid:
            chosen = _pick_unused(by_uuid[f_uuid], prefer_ext=f_ext, prefer_pid=f_pid)
            if chosen >= 0:
                reason = "uuid"

        # 2. Exact filename match (preferring same post_id if known)
        if chosen < 0 and f_name in by_name:
            chosen = _pick_unused(by_name[f_name], prefer_ext=f_ext, prefer_pid=f_pid)
            if chosen >= 0:
                reason = "filename"

        # 3. Normalized legacy stem (`*source.mp4`, date/index-stripped, converted formats)
        if chosen < 0 and f_stem and len(f_stem) >= 4:
            if (f_stem, f_ext) in by_legacy_stem_ext:
                chosen = _pick_unused(by_legacy_stem_ext[(f_stem, f_ext)], prefer_pid=f_pid)
                if chosen >= 0:
                    reason = "legacy_stem"
            elif f_stem in by_legacy_stem:
                chosen = _pick_unused(by_legacy_stem[f_stem], prefer_pid=f_pid)
                if chosen >= 0:
                    reason = "legacy_stem_converted"

        # 4. Embedded post ID match (folder or filename carried post_id, e.g. `*source.mp4` inside post folder)
        if chosen < 0 and f_pid and f_pid in by_post_id:
            chosen = _pick_unused(by_post_id[f_pid], prefer_ext=f_ext)
            if chosen >= 0:
                reason = "post_id"

        # 5. Unique exact `(byte_size, ext)` match when API provides exact byte sizes
        if chosen < 0 and f_size > 0 and (f_size, f_ext) in by_size_ext:
            avail_sz = [i for i in by_size_ext[(f_size, f_ext)] if i not in used_att_idxs]
            if len(avail_sz) == 1:
                chosen = avail_sz[0]
                reason = "size_ext"

        if chosen >= 0:
            used_att_idxs.add(chosen)
            matched.append({"disk": df, "attachment": atts[chosen], "reason": reason})
        else:
            unmatched.append(df)

    return matched, unmatched


def scan_external_legacy_folder(
    source_dir: str,
    cancel_event: Optional[threading.Event] = None,
) -> List[Dict[str, Any]]:
    """Recursively scan an external pre-existing download folder for media files."""
    records: List[Dict[str, Any]] = []
    if not source_dir or not os.path.isdir(source_dir):
        return records
    norm_src = os.path.normpath(source_dir)
    for root, dirnames, files in os.walk(norm_src):
        if cancel_event and cancel_event.is_set():
            return records
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        folder_base = os.path.basename(root)
        post_folder = os.path.basename(os.path.dirname(root)) if folder_base.lower() in _TYPE_SUBFOLDERS else folder_base
        parsed_pub, parsed_pid, parsed_title = (
            parse_post_folder_name(post_folder) if os.path.normcase(root) != os.path.normcase(norm_src) else ("", "", "")
        )
        for fname in files:
            fn_low = fname.lower()
            if fn_low in _IGNORED_NAMES or fn_low.startswith("."):
                continue
            _, ext_low = os.path.splitext(fn_low)
            if ext_low in _IGNORED_EXTS:
                continue
            full_p = os.path.normpath(os.path.join(root, fname))
            try:
                st = os.stat(full_p)
                if st.st_size <= 0:
                    continue
                fsize = int(st.st_size)
                fmtime = float(st.st_mtime)
            except OSError:
                continue
            emb_pid = parsed_pid or extract_embedded_post_id(fname, post_folder)
            records.append({
                "path": full_p,
                "filename": fname,
                "filename_lower": fn_low,
                "ext_lower": ext_low,
                "uuid": extract_uuid_token(fname),
                "legacy_stem": normalize_legacy_stem(fname),
                "is_source_variant": is_source_media_variant(fname),
                "post_id": emb_pid,
                "pub_date": parsed_pub,
                "norm_title": _normalize_post_title(parsed_title),
                "size": fsize,
                "mtime": fmtime,
            })
    return records


def _safe_place_file(src_path: str, dest_path: str, move_files: bool) -> str:
    """Move or copy `src_path` to `dest_path` safely (never overwrites a distinct existing file)."""
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    if os.path.normcase(os.path.abspath(src_path)) == os.path.normcase(os.path.abspath(dest_path)):
        return dest_path

    final_dest = dest_path
    if os.path.exists(final_dest):
        try:
            if os.path.getsize(final_dest) == os.path.getsize(src_path):
                if move_files:
                    try:
                        os.unlink(src_path)
                    except OSError:
                        pass
                return final_dest
        except OSError:
            pass
        stem, ext = os.path.splitext(dest_path)
        n = 2
        while os.path.exists(final_dest):
            final_dest = f"{stem}_{n}{ext}"
            n += 1

    if move_files:
        try:
            os.replace(src_path, final_dest)
            return final_dest
        except OSError:
            # Cross-drive safe move: copy + verify byte count + unlink source
            shutil.copy2(src_path, final_dest)
            if os.path.getsize(final_dest) == os.path.getsize(src_path):
                os.unlink(src_path)
            return final_dest
    else:
        shutil.copy2(src_path, final_dest)
        return final_dest


def _build_standardized_dest(
    target_dir: str,
    att: Dict[str, Any],
    disk_rec: Dict[str, Any],
    options: FilterOptions,
) -> str:
    """Compute the standardized Pawchive target path for an adopted legacy file."""
    pid = att["post_id"]
    ptitle = FilterEngine.clean_filesystem_text(att["post_title"], max_len=80, fallback=f"Post {pid}")
    pub_date = att["pub_date"]
    dest_dir = target_dir

    if getattr(options, "subfolder_per_post", True):
        tag = post_id_tag(pid)
        if getattr(options, "date_prefix", True) and pub_date:
            sub = f"{pub_date} {ptitle} {tag}".strip()
        else:
            sub = f"{ptitle} {tag}".strip()
        dest_dir = os.path.join(dest_dir, FilterEngine.clean_filesystem_text(sub, max_len=110, fallback=f"Post {tag}"))

    ext = disk_rec["ext_lower"] or att["ext_lower"]
    grp = str(getattr(options, "group_file_type", "none") or "none").lower()
    if grp in ("inside", "type"):
        if ext in MediaTypes.IMAGE_EXTS:
            dest_dir = os.path.join(dest_dir, "Images")
        elif ext in MediaTypes.VIDEO_EXTS:
            dest_dir = os.path.join(dest_dir, "Video")
        elif ext in MediaTypes.ARCHIVE_EXTS:
            dest_dir = os.path.join(dest_dir, "Archive")
        elif ext in MediaTypes.AUDIO_EXTS:
            dest_dir = os.path.join(dest_dir, "Audio")
        else:
            dest_dir = os.path.join(dest_dir, "Other")

    # Standardize filename cleanly (preserving original disk extension so no format corruption occurs)
    base_name = att["name"]
    base_stem, _ = os.path.splitext(base_name)
    safe_stem = FilterEngine.clean_filesystem_text(base_stem, max_len=90, fallback=f"file_{att['att_index']}")
    if not getattr(options, "subfolder_per_post", True) and getattr(options, "date_prefix", True) and pub_date:
        final_fn = f"{pub_date}_{pid}_{safe_stem}{ext}"
    else:
        final_fn = f"{att['att_index']:03d}_{safe_stem}{ext}"
    return os.path.join(dest_dir, final_fn)


def adopt_legacy_folder_for_creator(
    entry: Any,
    source_dir: str,
    target_dir: str,
    api_client: Any,
    archive_manager: Any,
    *,
    options: Optional[FilterOptions] = None,
    move_files: bool = False,
    dry_run: bool = True,
    cancel_event: Optional[threading.Event] = None,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Scan an external folder of pre-existing downloads, match them to a Watchlist creator's
    online posts (master + secondary sources), standardize their folder/file layout, and
    register them in `download_archive.db` so Pawchive skips re-downloading them."""
    from core.watchlist_multisource import fetch_merged_creator_posts
    from core.watchlist_rebuilder import _commit_matched_records

    opts = options or FilterOptions()
    cname = str(getattr(entry, "creator_name", "") or getattr(entry, "user_id", "") or "Creator").strip()
    svc = str(getattr(entry, "service", "") or "").strip().lower()
    uid = str(getattr(entry, "user_id", "") or "").strip()

    result: Dict[str, Any] = {
        "ok": False,
        "dry_run": bool(dry_run),
        "move_files": bool(move_files),
        "creator_name": cname,
        "source_dir": source_dir,
        "target_dir": target_dir,
        "total_scanned": 0,
        "online_posts": 0,
        "matched_files": 0,
        "matched_posts": 0,
        "adopted_files": 0,
        "unmatched_files": 0,
        "reason_counts": {},
        "sample_plan": [],
        "error": "",
    }

    if not source_dir or not os.path.isdir(source_dir):
        result["error"] = f"Source folder does not exist: {source_dir}"
        return result

    if progress_callback:
        progress_callback(f"Scanning pre-existing files in {os.path.basename(source_dir)}…")
    disk_files = scan_external_legacy_folder(source_dir, cancel_event=cancel_event)
    result["total_scanned"] = len(disk_files)
    if cancel_event and cancel_event.is_set():
        result["error"] = "Cancelled"
        return result
    if not disk_files:
        result["ok"] = True
        return result

    online_posts, _ms = fetch_merged_creator_posts(
        entry,
        api_client,
        cancel_event=cancel_event,
        progress_callback=progress_callback,
    )
    if cancel_event and cancel_event.is_set():
        result["error"] = "Cancelled"
        return result
    result["online_posts"] = len(online_posts)
    if not online_posts:
        result["ok"] = True
        result["unmatched_files"] = len(disk_files)
        return result

    if progress_callback:
        progress_callback(f"Matching {len(disk_files):,} file(s) against {len(online_posts):,} online post(s)…")
    matched, unmatched = match_legacy_files_to_posts(disk_files, online_posts)
    result["matched_files"] = len(matched)
    result["unmatched_files"] = len(unmatched)
    matched_pids = {m["attachment"]["post_id"] for m in matched}
    result["matched_posts"] = len(matched_pids)

    reasons: Dict[str, int] = defaultdict(int)
    for m in matched:
        reasons[m["reason"]] += 1
    result["reason_counts"] = dict(reasons)

    plan_entries: List[Dict[str, Any]] = []
    for m in matched:
        dest = _build_standardized_dest(target_dir, m["attachment"], m["disk"], opts)
        plan_entries.append({
            "src": m["disk"]["path"],
            "dest": dest,
            "filename": os.path.basename(dest),
            "post_id": m["attachment"]["post_id"],
            "post_title": m["attachment"]["post_title"],
            "reason": m["reason"],
            "attachment": m["attachment"],
            "disk": m["disk"],
        })

    result["sample_plan"] = [
        {
            "src": p["src"],
            "dest": p["dest"],
            "post_id": p["post_id"],
            "post_title": p["post_title"],
            "reason": p["reason"],
        }
        for p in plan_entries[:30]
    ]

    if dry_run:
        result["ok"] = True
        return result

    now_iso = datetime.datetime.now().isoformat()
    db_rows: List[Tuple] = []
    adopted = 0
    for idx, p in enumerate(plan_entries, 1):
        if cancel_event and cancel_event.is_set():
            result["error"] = "Cancelled"
            return result
        if progress_callback and (idx == len(plan_entries) or idx % 20 == 0):
            verb = "Moving" if move_files else "Copying"
            progress_callback(f"{verb} & standardizing {idx:,}/{len(plan_entries):,} matched file(s)…")
        try:
            final_dest = _safe_place_file(p["src"], p["dest"], move_files=move_files)
            att = p["attachment"]
            df = p["disk"]
            dl_ts = datetime.datetime.fromtimestamp(df["mtime"]).isoformat()
            db_rows.append((
                svc,
                uid,
                cname,
                att["post_id"],
                att["post_title"],
                att["file_id"],
                "",
                os.path.basename(final_dest),
                df["size"],
                df["ext_lower"],
                dl_ts,
                final_dest,
                0,
                now_iso,
            ))
            adopted += 1
        except Exception as ex:
            logger.debug(f"[LegacyAdopt] Failed placing {p['src']}: {ex}", category="archive")

    if db_rows and archive_manager is not None:
        _commit_matched_records(archive_manager, db_rows)

    result["adopted_files"] = adopted
    result["ok"] = True
    logger.info(
        f"📥 [LegacyAdopt] {cname}: adopted {adopted:,}/{len(matched):,} matched file(s) "
        f"({len(unmatched):,} unmatched, mode={'move' if move_files else 'copy'}).",
        category="watchlist",
    )
    return result
