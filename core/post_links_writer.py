"""
Post Links Sidecar Writer & Pawchive Temporary File Helpers

Handles:
1. Saving external cloud/mirror links discovered in posts via LinkExtractor into
   `post_links.txt` right next to the post's files (or a consolidated single-directory
   list with post name + ID + links when `subfolder_per_post` is disabled).
2. Normalizing Pawchive temporary/expiring file modes (`all`, `temp_first`, `temp_only`,
   `permanent_only`), detecting expiring `tX.pawchive.pw` items, and parsing expiry timestamps.
"""

from __future__ import annotations

import datetime
import os
import re
import threading
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.atomic_io import atomic_write_text
from core.logger import logger
from services.link_extractor import LinkExtractor

POST_LINKS_FILENAME = "post_links.txt"

PAWCHIVE_TEMP_FILES_MODES = ("all", "temp_first", "temp_only", "permanent_only")

_TEMP_HOST_RE = re.compile(r"\bt\d+\.pawchive\.pw\b", re.IGNORECASE)
_post_links_lock = threading.Lock()


def normalize_pawchive_temp_files_mode(value: Any, legacy_bool: Optional[bool] = None) -> str:
    """Normalize Pawchive temporary file mode with seamless backward compatibility."""
    raw = str(value or "").strip().lower()
    if raw in PAWCHIVE_TEMP_FILES_MODES:
        return raw
    if legacy_bool is False:
        return "permanent_only"
    return "all"


def is_pawchive_temporary_file(fobj: Any) -> bool:
    """Return True when a post file/attachment dict represents an expiring Pawchive temp file."""
    if not isinstance(fobj, dict):
        return False
    if bool(fobj.get("is_temporary")):
        return True
    if bool(fobj.get("temp_url")) or bool(fobj.get("temp_download_url")):
        return True
    for key in ("path", "url", "server"):
        raw = str(fobj.get(key) or "")
        if raw and _TEMP_HOST_RE.search(raw):
            return True
    return False


def _parse_expiry_value(val: Any) -> float:
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val) if val > 0 else 0.0
    s = str(val).strip()
    if not s:
        return 0.0
    try:
        num = float(s)
        return num if num > 0 else 0.0
    except ValueError:
        pass
    try:
        iso = s.replace("Z", "+00:00") if s.endswith("Z") else s
        return datetime.datetime.fromisoformat(iso).timestamp()
    except Exception:
        return 0.0


def pawchive_temp_expiry_ts(fobj: Any) -> float:
    """Extract Unix expiry timestamp (seconds) from a Pawchive temporary file dict or signed URL."""
    if not isinstance(fobj, dict):
        return 0.0
    for key in ("temp_expires", "expires_at", "expires"):
        ts = _parse_expiry_value(fobj.get(key))
        if ts > 0:
            return ts
    for key in ("temp_url", "temp_download_url", "path", "url"):
        raw = str(fobj.get(key) or "").strip()
        if not raw or "?" not in raw:
            continue
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(raw).query)
            for qk in ("e", "exp", "expires"):
                vals = qs.get(qk)
                if vals:
                    ts = _parse_expiry_value(vals[0])
                    if ts > 0:
                        return ts
        except Exception:
            continue
    return 0.0


def extract_post_link_entries(post: Dict[str, Any]) -> List[Tuple[str, str]]:
    """Extract deduplicated (platform, url) pairs from a post using LinkExtractor."""
    if not isinstance(post, dict):
        return []
    try:
        links_by_platform = LinkExtractor.extract_links_from_post(post)
    except Exception as ex:
        logger.debug(f"Could not extract links for post {post.get('id', '')}: {ex}", category="downloader")
        return []
    if not links_by_platform:
        return []

    entries: List[Tuple[str, str]] = []
    seen_urls = set()
    for platform in sorted(links_by_platform.keys()):
        for url in links_by_platform.get(platform) or []:
            clean_url = str(url or "").strip()
            if not clean_url or clean_url in seen_urls:
                continue
            seen_urls.add(clean_url)
            entries.append((str(platform or "link").upper(), clean_url))
    return entries


def format_post_links_content(
    *,
    post_id: str,
    post_title: str,
    date_str: str,
    passwords: List[str],
    entries: List[Tuple[str, str]],
    consolidated: bool,
) -> str:
    """Format extracted post links for either a per-post folder or a consolidated directory file."""
    title_clean = " ".join(str(post_title or "").split()) or (f"Post {post_id}" if post_id else "Untitled Post")
    pid_clean = str(post_id or "").strip()
    date_clean = str(date_str or "").strip()
    pw_list = [str(p).strip() for p in (passwords or []) if str(p).strip()]

    lines: List[str] = []
    if consolidated:
        header = f"[Post ID: {pid_clean}] {title_clean}" if pid_clean else title_clean
        if date_clean and date_clean != "0000-00-00":
            header = f"{header} ({date_clean})"
        lines.append(header)
        if pw_list:
            lines.append(f"  Password(s): {', '.join(pw_list)}")
        for platform, url in entries:
            lines.append(f"  [{platform}] {url}")
    else:
        lines.append(f"Title: {title_clean}")
        if pid_clean:
            lines.append(f"Post ID: {pid_clean}")
        if date_clean and date_clean != "0000-00-00":
            lines.append(f"Date: {date_clean}")
        if pw_list:
            lines.append(f"Password(s): {', '.join(pw_list)}")
        lines.append("")
        for platform, url in entries:
            lines.append(f"[{platform}] {url}")
    return "\n".join(lines).rstrip() + "\n"


def prepare_post_links(
    *,
    post: Dict[str, Any],
    post_id: str,
    post_title: str,
    date_str: str,
    passwords: List[str],
    post_folder: str,
    post_subfolder_name: str,
    options: Any,
    _get_dest_folder: Callable[[str], str],
) -> Tuple[str, str, bool, List[str]]:
    """Prepare `post_links.txt` target path and content if `options.save_post_links` is enabled.

    Returns `(links_path, content, is_consolidated, urls)`.
    Returns `("", "", False, [])` when disabled or when the post contains no external links.
    """
    if not getattr(options, "save_post_links", False):
        return "", "", False, []

    entries = extract_post_link_entries(post)
    if not entries:
        return "", "", False, []

    consolidated = not bool(post_subfolder_name)
    if consolidated or getattr(options, "group_file_type", "none") == "creator":
        links_dir = _get_dest_folder(POST_LINKS_FILENAME)
    else:
        links_dir = post_folder

    from core.filter_options import fit_path_for_windows
    links_path = fit_path_for_windows(os.path.join(links_dir, POST_LINKS_FILENAME))
    content = format_post_links_content(
        post_id=post_id,
        post_title=post_title,
        date_str=date_str,
        passwords=passwords,
        entries=entries,
        consolidated=consolidated,
    )
    urls = [u for _, u in entries]
    return links_path, content, consolidated, urls


def write_post_links(
    path: str,
    content: str,
    post_id: str = "",
    urls: Optional[List[str]] = None,
    consolidated: bool = False,
) -> bool:
    """Thread-safely write or append `post_links.txt`, avoiding duplicate entries."""
    if not path or not content:
        return False
    try:
        with _post_links_lock:
            parent_dir = os.path.dirname(path)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            if not os.path.exists(path):
                atomic_write_text(path, content.rstrip() + "\n")
                logger.debug(f"Saved extracted post links to {path}", category="file")
                return True

            try:
                with open(path, "r", encoding="utf-8", errors="replace") as rf:
                    existing = rf.read()
            except OSError:
                existing = ""

            url_list = [u for u in (urls or []) if u]
            if consolidated:
                pid_marker = f"[Post ID: {post_id}]" if post_id else ""
                if pid_marker and pid_marker in existing:
                    if not url_list or all(u in existing for u in url_list):
                        return False
                elif url_list and all(u in existing for u in url_list) and not pid_marker:
                    return False

                chunk = content.rstrip() + "\n"
                with open(path, "a", encoding="utf-8", errors="replace") as af:
                    if existing.strip():
                        if not existing.endswith("\n"):
                            af.write("\n")
                        if not existing.endswith("\n\n"):
                            af.write("\n")
                    af.write(chunk)
                logger.debug(f"Appended extracted post links for post {post_id} to {path}", category="file")
                return True

            if url_list and all(u in existing for u in url_list):
                return False
            if not url_list and content.strip() in existing:
                return False

            atomic_write_text(path, content.rstrip() + "\n")
            logger.debug(f"Updated extracted post links at {path}", category="file")
            return True
    except Exception as ex:
        logger.debug(f"Could not save post links to {path}: {ex}", category="file")
        return False
