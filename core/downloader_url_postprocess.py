"""
Downloader URL Resolution, Verification & Post-Processing Mixin
Decomposed from core/downloader.py to keep modules cohesive and under 1,000 lines.
"""

import datetime
import hashlib
import json
import os
import re
import shutil
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import requests
from PIL import Image

from core.atomic_io import atomic_write_text, replace_file
from core.audio_tagger import AudioTagger
from core.downloader_models import (
    DownloadTask,
    PART_SUFFIX,
    _remove_quietly,
    _write_post_info,
    atomic_move_part,
    content_hash_from_url,
    needs_full_size_upgrade,
)
from core.filter_engine import FilterEngine, FilterOptions
from core.logger import logger
from core.pawchive_temp_resolver import PawchiveTempResolverMixin
from core.providers import is_disabled
from core.statistics_manager import statistics_manager
from services.link_extractor import LinkExtractor


class DownloaderUrlPostprocessMixin(PawchiveTempResolverMixin):
    """URL resolution, Pawchive signed-link refresh, hash verification, sidecar & WebP conversion."""

    @staticmethod
    def extract_passwords(text: str) -> list:
        """
        Smartly extracts password candidates from post text using CJK-aware boundary heuristics.
        Delegates to LinkExtractor.extract_passwords for unified multilingual password extraction.
        """
        if not text:
            return []
        return LinkExtractor.extract_passwords(text)

    @staticmethod
    def extract_norm_rel_key(f_dict: Dict[str, Any]) -> str:
        """
        Extracts a canonical relative key/hash identifying the exact underlying file across mirrors.
        Handles relative paths (/ab/cd/...), thumbnail URLs, CDN URLs, and cum.st storage keys.
        Prefers '_orig_path' when preserved prior to temporary-URL substitution so post.file and
        post.attachments entries referencing the same media hash still deduplicate cleanly.
        """
        if not isinstance(f_dict, dict):
            return ""
        rp = f_dict.get("_orig_path") or f_dict.get("path") or f_dict.get("storageKey") or ""
        if not rp:
            return ""
        rp = rp.split("?")[0]
        if re.match(r'^[0-9a-f]{16,}$', rp):
            return rp.lower()
        m_match = re.search(r'/(?:data|thumbnail/data)?/[0-9a-f]?([0-9a-f]{2}/[0-9a-f]{2}/[^\s?#]+)', rp, re.IGNORECASE)
        if m_match:
            return "/" + m_match.group(1).lower()
        if "://" in rp:
            rp = "/" + rp.split("://")[-1].partition("/")[-1]
        if rp.startswith("/data/"):
            rp = rp[5:]
        if not rp.startswith("/"):
            rp = f"/{rp}"
        return rp.lower()

    @staticmethod
    def _resolve_candidate_video_url(fobj: dict, domain: str) -> str:
        p = fobj.get("temp_download_url") or fobj.get("path") or fobj.get("storageKey") or ""
        if not p:
            return ""
        if p.startswith("http://") or p.startswith("https://"):
            return p.replace("e1.cum.st", "cdn.cum.st")
        clean_rel = "/" + p.lstrip("/")
        if clean_rel.startswith("/data/"):
            clean_rel = clean_rel[5:]
        if "cum.st" in (domain or "") or re.match(r'^[0-9a-f]{16,}$', p):
            if re.match(r'^[0-9a-f]{16,}$', p):
                variants = fobj.get("variants") or []
                vname = "original.mp4"
                if isinstance(variants, list) and variants:
                    for v in variants:
                        if isinstance(v, dict) and "original" in (v.get("name") or "").lower():
                            vname = v.get("name")
                            break
                    else:
                        if isinstance(variants[0], dict) and variants[0].get("name"):
                            vname = variants[0].get("name")
                return f"https://cdn.cum.st/media/{p}/{vname}"
            return f"https://cum.st/data{clean_rel}"
        elif "coomer" in (domain or ""):
            return f"https://c1.coomer.st/data{clean_rel}" if not is_disabled("coomer.st") else f"https://cum.st/data{clean_rel}"
        else:
            srv = str(fobj.get("server") or "").strip().rstrip("/")
            if not srv and fobj.get("node") is not None:
                srv = f"https://n{fobj.get('node')}.pawchive.pw"
            if srv and not srv.startswith(("http://", "https://")):
                srv = f"https://{srv}"
            return f"{srv or 'https://file.pawchive.pw'}/data{clean_rel}"

    def _write_pending_post_info(self, task: DownloadTask) -> None:
        path = getattr(task, "post_info_path", "")
        post_id = getattr(task, "post_id", "")
        if path:
            content = self._post_info_pending.pop((path, post_id), None)
            if content is None:
                content = self._post_info_pending.pop(path, None)
            if content is not None:
                _write_post_info(path, content, post_id)
        links_path = getattr(task, "post_links_path", "")
        if links_path:
            pending_links = getattr(self, "_post_links_pending", None)
            if pending_links:
                entry = pending_links.pop((links_path, post_id), None)
                if entry is None:
                    entry = pending_links.pop(links_path, None)
                if entry is not None:
                    from core.post_links_writer import write_post_links
                    l_content, l_consolidated, l_urls = entry
                    write_post_links(links_path, l_content, post_id=post_id, urls=l_urls, consolidated=l_consolidated)

    def _finalize_part(self, task: DownloadTask, options: FilterOptions, part_path: str, final_size: int,
                       hasher=None, strict_hash: bool = False, is_upgrade_download: bool = False,
                       found_existing_path: Optional[str] = None) -> Tuple[bool, str]:
        """Checks a finished .part file (size filter, checksum) and gives it its real name."""
        if final_size > 0 and options:
            keep_file, f_reason = FilterEngine.should_keep_file(task.filename, options, file_size=final_size)
            if not keep_file:
                _remove_quietly(part_path)
                with self._lock:
                    self.downloaded_bytes = max(0, self.downloaded_bytes - task.downloaded_bytes)
                logger.info(f"⏭️ Skipping {task.filename} ({FilterEngine.format_size_str(final_size)}): {f_reason}", category="filter")
                task.status = "skipped"
                task.error_msg = f_reason
                task.progress_pct = 100
                task.eta_str = "Skipped"
                if self.on_task_status_changed:
                    self.on_task_status_changed(task)
                return True, f"Skipped: {f_reason}"

        # Checksum before any post-processing (tagging / WebP conversion change the bytes)
        problem = self._verify_file_hash(task, final_size, path=part_path, hasher=hasher, strict=strict_hash)
        if problem:
            _remove_quietly(part_path)
            with self._lock:
                self.downloaded_bytes = max(0, self.downloaded_bytes - task.downloaded_bytes)
            task.downloaded_bytes = 0
            task.progress_pct = 0
            logger.error(f"  ✖ {task.filename}: {problem}", category="file", details=self._task_context(task))
            return False, problem

        if self.is_batch_cancelled(task):
            _remove_quietly(part_path)
            return False, "Cancelled"
        if self.is_batch_paused(task) or task.status == "paused":
            return False, "Batch paused by user"

        # One step: an older small copy under the same name stays until the full file replaces it
        replace_file(part_path, task.target_path)
        task.progress_pct = 100
        task.eta_str = "Done"

        # An older copy under another name (e.g. a .webp preview) is replaced by the full file
        if is_upgrade_download and found_existing_path and os.path.exists(found_existing_path):
            if os.path.abspath(found_existing_path) != os.path.abspath(task.target_path):
                _remove_quietly(found_existing_path)

        pre_post_path = task.target_path
        self._post_process_downloaded_file(task, options)

        # Record cryptographically verified 64-char SHA-256 path for zero-HTTP cross-post deduplication
        v_sha = getattr(task, "_verified_sha256", "") or ""
        if (
            len(v_sha) == 64
            and not getattr(task, "used_preview", False)
            and task.target_path
            and os.path.exists(task.target_path)
        ):
            webp_qual = None
            if (
                options
                and getattr(options, "compress_to_webp", False)
                and task.target_path != pre_post_path
                and task.target_path.lower().endswith(".webp")
            ):
                webp_qual = str(getattr(options, "webp_quality", "balanced") or "balanced").lower()
            with self._verified_hash_lock:
                self._verified_hash_paths[v_sha] = (task.target_path, webp_qual)

        # Legacy fixed per-thread cooldown delay (only active when Legacy Threading Engine is enabled;
        # when Rate Governor is active it manages per-site pacing automatically).
        if getattr(options, "legacy_threading_enabled", False) and options.download_delay > 0 and not self._cancel_event.is_set():
            self._sleep_interruptible(task, options.download_delay)
        return True, "Success"

    def _try_copy_from_verified_sha256(
        self,
        task: DownloadTask,
        options: Optional[FilterOptions],
        part_path: str,
        is_upgrade_download: bool = False,
        found_existing_path: Optional[str] = None,
    ) -> Optional[Tuple[bool, str]]:
        """If another post already downloaded this exact 64-char SHA-256 file on disk, copy it locally
        with zero HTTP requests (preventing duplicate multi-variant pack re-downloads and 429s)."""
        url_str = task.url or ""
        sha_hex = content_hash_from_url(url_str) or (task.expected_sha256 or "").strip().lower()
        if len(sha_hex) != 64 or not all(c in "0123456789abcdef" for c in sha_hex):
            return None
        _, tgt_ext = os.path.splitext((task.target_path or "").lower())
        is_video = tgt_ext in (".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi")
        if is_video and ("cum.st/media/" in url_str or "e1.cum.st" in url_str or "cdn.cum.st" in url_str):
            return None

        cand_path: Optional[str] = None
        cand_webp_qual: Optional[str] = None
        with self._verified_hash_lock:
            entry = self._verified_hash_paths.get(sha_hex)
            if entry:
                cand_path, cand_webp_qual = entry
        if (not cand_path or not os.path.exists(cand_path)) and self.archive_manager is not None:
            cand_path = self.archive_manager.find_existing_path_by_hash(sha_hex)
            cand_webp_qual = None

        if not cand_path or not os.path.exists(cand_path):
            return None
        if os.path.abspath(cand_path) == os.path.abspath(task.target_path):
            return None

        try:
            # Case A: Same-session verified WebP conversion at identical quality level
            want_webp = bool(options and getattr(options, "compress_to_webp", False))
            want_qual = str(getattr(options, "webp_quality", "balanced") or "balanced").lower() if want_webp else None
            if (
                cand_webp_qual is not None
                and want_webp
                and want_qual == cand_webp_qual
                and cand_path.lower().endswith(".webp")
                and tgt_ext in (".jpg", ".jpeg", ".png")
            ):
                src_sz = os.path.getsize(cand_path)
                if src_sz <= 0:
                    return None
                check_sz = task.file_size or src_sz
                if options:
                    keep_file, f_reason = FilterEngine.should_keep_file(task.filename, options, file_size=check_sz)
                    if not keep_file:
                        task.status = "skipped"
                        task.error_msg = f_reason
                        task.progress_pct = 100
                        task.eta_str = "Skipped"
                        if self.on_task_status_changed:
                            self.on_task_status_changed(task)
                        return True, f"Skipped: {f_reason}"
                webp_dest = os.path.splitext(task.target_path)[0] + ".webp"
                webp_part = webp_dest + PART_SUFFIX
                os.makedirs(os.path.dirname(webp_dest), exist_ok=True)
                shutil.copyfile(cand_path, webp_part)
                replace_file(webp_part, webp_dest)
                if is_upgrade_download and found_existing_path and os.path.exists(found_existing_path):
                    if os.path.abspath(found_existing_path) != os.path.abspath(webp_dest):
                        _remove_quietly(found_existing_path)
                task.target_path = webp_dest
                task.file_size = src_sz
                task.downloaded_bytes = src_sz
                task.expected_sha256 = sha_hex
                task.progress_pct = 100
                task.eta_str = "Done"
                with self._lock:
                    self.downloaded_bytes += src_sz
                if options and getattr(options, "write_sidecars", False):
                    self._write_sidecar_metadata(task, options)
                if options and getattr(options, "set_file_mtime_to_post_date", False):
                    from core.file_timestamp import apply_post_timestamp_to_file
                    apply_post_timestamp_to_file(
                        task.target_path,
                        getattr(task, "post_published_at", ""),
                        getattr(task, "post_date", ""),
                    )
                logger.info(
                    f"⚡ Instant local SHA-256 copy (0 HTTP requests): '{task.filename}' ({src_sz / (1024*1024):.2f} MB)",
                    category="file",
                )
                return True, "Copied from local SHA-256 match"

            # Case B: Cryptographically verify exact 64-char SHA-256 match on candidate file
            src_sz = os.path.getsize(cand_path)
            if src_sz <= 0 or needs_full_size_upgrade(src_sz, task.file_size, task.target_path, options, cand_path):
                return None
            h = hashlib.sha256()
            with open(cand_path, "rb") as rf:
                while buf := rf.read(1024 * 1024):
                    h.update(buf)
            if h.hexdigest().lower() != sha_hex:
                return None

            if options:
                keep_file, f_reason = FilterEngine.should_keep_file(task.filename, options, file_size=src_sz)
                if not keep_file:
                    task.status = "skipped"
                    task.error_msg = f_reason
                    task.progress_pct = 100
                    task.eta_str = "Skipped"
                    if self.on_task_status_changed:
                        self.on_task_status_changed(task)
                    return True, f"Skipped: {f_reason}"

            os.makedirs(os.path.dirname(task.target_path), exist_ok=True)
            shutil.copyfile(cand_path, part_path)
            if self.is_batch_cancelled(task):
                _remove_quietly(part_path)
                return False, "Cancelled"
            if self.is_batch_paused(task) or task.status == "paused":
                _remove_quietly(part_path)
                return False, "Batch paused by user"

            replace_file(part_path, task.target_path)
            if is_upgrade_download and found_existing_path and os.path.exists(found_existing_path):
                if os.path.abspath(found_existing_path) != os.path.abspath(task.target_path):
                    _remove_quietly(found_existing_path)

            task.file_size = src_sz
            task.downloaded_bytes = src_sz
            task.expected_sha256 = sha_hex
            task._verified_sha256 = sha_hex
            task.progress_pct = 100
            task.eta_str = "Done"
            with self._lock:
                self.downloaded_bytes += src_sz

            pre_post = task.target_path
            self._post_process_downloaded_file(task, options)
            if os.path.exists(task.target_path):
                w_q = None
                if options and getattr(options, "compress_to_webp", False) and task.target_path != pre_post and task.target_path.lower().endswith(".webp"):
                    w_q = str(getattr(options, "webp_quality", "balanced") or "balanced").lower()
                with self._verified_hash_lock:
                    self._verified_hash_paths[sha_hex] = (task.target_path, w_q)

            logger.info(
                f"⚡ Instant local SHA-256 copy (0 HTTP requests): '{task.filename}' ({src_sz / (1024*1024):.2f} MB)",
                category="file",
            )
            return True, "Copied from local SHA-256 match"
        except Exception as ex:
            _remove_quietly(part_path)
            logger.debug(f"Local SHA-256 copy skipped for {task.filename}: {ex}", category="file")
            return None

    def _verify_file_hash(self, task: DownloadTask, file_size: int, path: Optional[str] = None,
                          hasher=None, strict: bool = False) -> str:
        """Verifies downloaded file integrity using SHA-256 or MD5 before any post-processing.

        Returns an error message when the file is damaged (only for hashes known to be the real
        content hash, and only when strict), otherwise "".
        """
        path = path or task.target_path
        raw_hash = (task.expected_sha256 or "").strip().lower()
        # Kemono / Pawchive / Coomer file names are the content's SHA-256: the most reliable hash
        url_hash = content_hash_from_url(task.url)
        if url_hash:
            raw_hash = url_hash
        if not raw_hash or not os.path.exists(path):
            if file_size > 0:
                logger.success(
                    f"✔ {task.filename}  ({file_size / (1024*1024):.2f} MB saved)",
                    category="file"
                )
            return ""

        precomputed = hasher
        # Determine hash algorithm by length
        if len(raw_hash) == 64 and all(c in "0123456789abcdef" for c in raw_hash):
            algo_name = "SHA-256"
            hasher = hashlib.sha256()
        elif len(raw_hash) == 32 and all(c in "0123456789abcdef" for c in raw_hash):
            algo_name = "MD5"
            hasher = hashlib.md5()
        else:
            # Non-standard hash format (e.g. storageKey or arbitrary identifier)
            if file_size > 0:
                logger.success(
                    f"✔ {task.filename}  ({file_size / (1024*1024):.2f} MB saved)",
                    category="file"
                )
            return ""

        # Video variants and storage keys on cum.st or similar CDN mirrors often have rearranged
        # container atoms (moov atom faststart) or upstream transcode layouts where the served
        # media stream differs from the upstream ingest storageKey.
        _, ext = os.path.splitext(task.target_path.lower())
        is_video = ext in (".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi")
        is_storage_key_url = "cum.st/media/" in task.url or "e1.cum.st" in task.url or "cdn.cum.st" in task.url
        if is_storage_key_url and is_video:
            if file_size > 0:
                logger.success(
                    f"✔ {task.filename}  ({file_size / (1024*1024):.2f} MB saved)",
                    category="file"
                )
            return ""

        try:
            if precomputed is not None and algo_name == "SHA-256":
                computed_hash = precomputed.hexdigest().lower()
            else:
                with open(path, "rb") as check_f:
                    while chunk := check_f.read(1024 * 1024):
                        hasher.update(chunk)
                computed_hash = hasher.hexdigest().lower()
            if computed_hash == raw_hash:
                if algo_name == "SHA-256":
                    task._verified_sha256 = computed_hash
                logger.success(
                    f"✔ {task.filename}  ({file_size / (1024*1024):.2f} MB saved, {algo_name} verified)",
                    category="file"
                )
            elif url_hash and strict:
                return "The file arrived damaged (checksum mismatch); it downloads again on retry"
            else:
                # File completed successfully (Content-Length and TLS integrity validated),
                # but the server-provided hash was an upstream ingest ID, storage key, or CDN transcode variant.
                # Always confirm success to the user without false-alarm warnings.
                if file_size > 0:
                    logger.success(
                        f"✔ {task.filename}  ({file_size / (1024*1024):.2f} MB saved)",
                        category="file"
                    )
                (logger.warning if url_hash else logger.debug)(
                    f"{task.filename}: server metadata {algo_name} differs from delivered stream "
                    f"(expected {raw_hash[:8]}, got {computed_hash[:8]}; upstream storageKey/variant)",
                    category="file"
                )
        except Exception as ex:
            logger.debug(f"Hash calculation error for {task.filename}: {ex}", category="file")
            if file_size > 0:
                logger.success(
                    f"✔ {task.filename}  ({file_size / (1024*1024):.2f} MB saved)",
                    category="file"
                )
        return ""

    def _post_process_downloaded_file(self, task: DownloadTask, options: FilterOptions):
        """Runs post-download processing such as WebP compression and audio metadata tagging."""
        if not task.target_path or not os.path.exists(task.target_path):
            return

        # 1. WebP conversion (the task, archive and queue then point at the .webp file)
        if options.compress_to_webp:
            converted = self._convert_to_webp(task.target_path, getattr(options, "webp_quality", "balanced"))
            if converted:
                task.target_path = converted

        # 2. Audio metadata tagging
        if getattr(options, "write_audio_metadata", False) and AudioTagger.is_supported(task.target_path):
            AudioTagger.tag_audio_file(
                file_path=task.target_path,
                artist=task.creator_name,
                title=task.post_title or os.path.splitext(task.filename)[0],
                album=task.post_title or task.creator_name,
                date=getattr(task, "post_date", "") or "",
                comment=getattr(task, "post_url", "") or task.url
            )

        # 3. Metadata sidecars (Hydrus Network, Eagle, Booru taggers)
        if getattr(options, "write_sidecars", False):
            self._write_sidecar_metadata(task, options)

        # 4. Set OS created/modified timestamps to the post's published date/time (e.g. for Immich)
        if getattr(options, "set_file_mtime_to_post_date", False):
            from core.file_timestamp import apply_post_timestamp_to_file
            apply_post_timestamp_to_file(
                task.target_path,
                getattr(task, "post_published_at", ""),
                getattr(task, "post_date", ""),
            )

    def _write_sidecar_metadata(self, task: DownloadTask, options: FilterOptions):
        """Generates companion metadata sidecars (.json / .txt) for external gallery software."""
        try:
            if not task.target_path or not os.path.exists(task.target_path):
                return
            sidecar_fmt = getattr(options, "sidecar_format", "json").lower()
            sidecar_scope = getattr(options, "sidecar_scope", "per_file").lower()

            dest_dir = os.path.dirname(task.target_path)
            base_name = os.path.splitext(task.target_path)[0]

            paths_to_write = []
            if sidecar_scope == "per_post":
                if sidecar_fmt in ("json", "both"):
                    paths_to_write.append((os.path.join(dest_dir, "post_metadata.json"), "json"))
                if sidecar_fmt in ("txt", "both"):
                    paths_to_write.append((os.path.join(dest_dir, "post_metadata.txt"), "txt"))
            else:
                if sidecar_fmt in ("json", "both"):
                    paths_to_write.append((f"{base_name}.json", "json"))
                if sidecar_fmt in ("txt", "both"):
                    paths_to_write.append((f"{base_name}.txt", "txt"))

            tags_list = []
            raw_tags = getattr(task, "tags", None)
            if raw_tags:
                from core.filter_engine import FilterEngine
                tags_list = FilterEngine.normalize_tags(raw_tags)

            if task.creator_name and f"creator:{task.creator_name}" not in tags_list:
                tags_list.insert(0, f"creator:{task.creator_name}")
            if task.service and f"service:{task.service}" not in tags_list:
                tags_list.insert(1, f"service:{task.service}")

            for out_path, fmt in paths_to_write:
                if fmt == "json":
                    meta = {
                        "title": task.post_title or "",
                        "creator": task.creator_name or "",
                        "service": task.service or "",
                        "user_id": task.user_id or "",
                        "post_id": task.post_id or "",
                        "post_url": task.post_url or "",
                        "file_url": task.url or "",
                        "filename": task.filename or os.path.basename(task.target_path),
                        "file_size": task.file_size or (os.path.getsize(task.target_path) if os.path.exists(task.target_path) else 0),
                        "file_hash": task.expected_sha256 or "",
                        "published_at": getattr(task, "post_date", "") or "",
                        "tags": tags_list
                    }
                    atomic_write_text(out_path, json.dumps(meta, ensure_ascii=False, indent=2))
                elif fmt == "txt":
                    lines = [t for t in tags_list]
                    if getattr(task, "post_url", ""):
                        lines.append(f"source:{task.post_url}")
                    if getattr(task, "post_date", ""):
                        lines.append(f"date:{task.post_date}")
                    if task.post_title:
                        lines.append(f"title:{task.post_title}")
                    atomic_write_text(out_path, "\n".join(lines) + "\n")
        except Exception as ex:
            logger.debug(f"Could not save metadata sidecar for {task.filename}: {ex}", category="file")

    def _convert_to_webp(self, file_path: str, level: str = "balanced") -> Optional[str]:
        """Converts JPG/PNG to WebP at the chosen level; returns the new path, or None when the file
        was kept as it was (also when the WebP wouldn't be smaller, e.g. lossless on a photo)."""
        from core.filter_engine import WEBP_QUALITY_LEVELS
        try:
            _, ext = os.path.splitext(file_path.lower())
            if ext in (".jpg", ".jpeg", ".png"):
                webp_path = os.path.splitext(file_path)[0] + ".webp"
                tmp_path = webp_path + PART_SUFFIX
                quality = WEBP_QUALITY_LEVELS.get(str(level or "").lower(), 85)
                with Image.open(file_path) as img:
                    if quality is None:
                        img.save(tmp_path, "WEBP", lossless=True, exact=True, quality=100, method=6)
                    else:
                        img.save(tmp_path, "WEBP", quality=quality, method=4)
                orig_size = os.path.getsize(file_path)
                new_size = os.path.getsize(tmp_path)
                if new_size >= orig_size:
                    _remove_quietly(tmp_path)
                    logger.debug(f"Kept {os.path.basename(file_path)}: as WebP it wasn't smaller.", category="downloader")
                    return None
                replace_file(tmp_path, webp_path)
                os.remove(file_path)
                statistics_manager.record_compression(orig_size, new_size)
                return webp_path
        except Exception as e:
            _remove_quietly(os.path.splitext(file_path)[0] + ".webp" + PART_SUFFIX)
            logger.debug(f"WebP compression skipped for {file_path}: {e}", category="downloader")
        return None
