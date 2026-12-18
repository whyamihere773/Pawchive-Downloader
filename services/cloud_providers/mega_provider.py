"""
Mega.nz Cloud Storage Provider
Provides authenticated (optional Mega.nz account `sid`) & anonymous API requests,
modern + legacy URL parsing (files, folders, targeted subfiles/subfolders, embeds),
AES-CTR streaming decryption with resume, HTTPS (`ssl=2`) media URLs, and parallel
folder traversal with transient error backoff.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import struct
import sys
from threading import Event, Lock
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import requests

from core.bandwidth_limiter import bandwidth_limiter
from services.cloud_providers.base import (
    CloudProvider,
    _active_cloud_lock,
    _active_cloud_resps,
    _inside,
    _safe_name,
    should_skip_cloud_file,
)
from services.cloud_providers.common.errors import CloudQuotaExceeded
from services.cloud_providers.common.link_runner import record_quota
from services.cloud_providers.common.password_prompt import report_password_needed, report_password_worked
from services.cloud_providers.common.selection import keep_selected, offer_preview, preview_failed
from services.cloud_providers.mega_password_link import MegaPasswordLinkError, password_link_data
from services.cloud_providers.mega_password_link import unlock as unlock_password_link
from services.cloud_providers.mega_auth import (
    MEGA_API_URL,
    MEGA_USER_AGENT,
    get_active_mega_sid,
    mega_error_message,
    next_mega_seq_id,
)

try:
    from Crypto.Cipher import AES
    PYCRYPTODOME_AVAILABLE = True
except ImportError:
    AES = None
    PYCRYPTODOME_AVAILABLE = False

_MEGA_HOST_RE = r"(?:www\.)?mega(?:\.co\.nz|\.nz|\.io)"
_MEGA_ID_RE = r"[a-zA-Z0-9_-]+"
_MEGA_KEY_RE = r"[a-zA-Z0-9_.-]+"

_MEGA_FOLDER_TARGET_FILE_RE = re.compile(
    rf"{_MEGA_HOST_RE}/folder/({_MEGA_ID_RE})#({_MEGA_KEY_RE})/file/({_MEGA_ID_RE})",
    re.IGNORECASE,
)
_MEGA_FOLDER_TARGET_SUB_RE = re.compile(
    rf"{_MEGA_HOST_RE}/folder/({_MEGA_ID_RE})#({_MEGA_KEY_RE})/folder/({_MEGA_ID_RE})",
    re.IGNORECASE,
)
_MEGA_FOLDER_MODERN_RE = re.compile(
    rf"{_MEGA_HOST_RE}/folder/({_MEGA_ID_RE})#({_MEGA_KEY_RE})",
    re.IGNORECASE,
)
_MEGA_FOLDER_LEGACY_RE = re.compile(
    rf"{_MEGA_HOST_RE}/#F!({_MEGA_ID_RE})!({_MEGA_KEY_RE})(?:[!/?]({_MEGA_ID_RE}))?",
    re.IGNORECASE,
)
_MEGA_FILE_MODERN_RE = re.compile(
    rf"{_MEGA_HOST_RE}/(?:file|embed)/({_MEGA_ID_RE})#({_MEGA_KEY_RE})",
    re.IGNORECASE,
)
_MEGA_FILE_LEGACY_RE = re.compile(
    rf"{_MEGA_HOST_RE}/#!({_MEGA_ID_RE})!({_MEGA_KEY_RE})",
    re.IGNORECASE,
)


def parse_mega_url(url: str) -> Optional[Dict[str, str]]:
    """
    Parse any modern or legacy Mega.nz / Mega.co.nz / Mega.io file or folder URL.

    Returns a dict with keys:
      - `kind`: `"folder"` or `"file"`
      - `id`: root folder handle or file handle
      - `key`: base64url decryption key
      - `target_file_id`: optional single file handle inside a shared folder
      - `target_folder_id`: optional subfolder handle inside a shared folder
    """
    raw = (url or "").strip()
    if not raw:
        return None

    m = _MEGA_FOLDER_TARGET_FILE_RE.search(raw)
    if m:
        return {
            "kind": "folder",
            "id": m.group(1),
            "key": m.group(2),
            "target_file_id": m.group(3),
            "target_folder_id": "",
        }

    m = _MEGA_FOLDER_TARGET_SUB_RE.search(raw)
    if m:
        return {
            "kind": "folder",
            "id": m.group(1),
            "key": m.group(2),
            "target_file_id": "",
            "target_folder_id": m.group(3),
        }

    m = _MEGA_FOLDER_MODERN_RE.search(raw)
    if m:
        return {
            "kind": "folder",
            "id": m.group(1),
            "key": m.group(2),
            "target_file_id": "",
            "target_folder_id": "",
        }

    m = _MEGA_FOLDER_LEGACY_RE.search(raw)
    if m:
        return {
            "kind": "folder",
            "id": m.group(1),
            "key": m.group(2),
            "target_file_id": "",
            "target_folder_id": m.group(3) or "",
        }

    m = _MEGA_FILE_MODERN_RE.search(raw) or _MEGA_FILE_LEGACY_RE.search(raw)
    if m:
        return {
            "kind": "file",
            "id": m.group(1),
            "key": m.group(2),
            "target_file_id": "",
            "target_folder_id": "",
        }

    return None


def _urlb64_to_b64(s: str) -> str:
    s += "=" * (-len(s) % 4)
    return s.replace("-", "+").replace("_", "/")


def _b64_to_bytes(s: str) -> bytes:
    return base64.b64decode(_urlb64_to_b64(s))


def _decrypt_mega_attribute(encrypted_attr_b64: str, key_bytes: bytes) -> Dict[str, Any]:
    _facade = sys.modules.get("services.cloud_downloader")
    _crypto_ok = getattr(_facade, "PYCRYPTODOME_AVAILABLE", PYCRYPTODOME_AVAILABLE) if _facade else PYCRYPTODOME_AVAILABLE
    if not _crypto_ok:
        return {}
    try:
        attr_bytes = _b64_to_bytes(encrypted_attr_b64)
        padded_len = (len(attr_bytes) + 15) & ~15
        padded_attr_bytes = attr_bytes.ljust(padded_len, b"\0")
        iv = b"\0" * 16
        cipher = AES.new(key_bytes, AES.MODE_CBC, iv)
        decrypted_attr = cipher.decrypt(padded_attr_bytes)
        json_str = decrypted_attr.strip(b"\0").decode("utf-8", errors="replace")
        if json_str.startswith("MEGA"):
            return json.loads(json_str[4:])
        return json.loads(json_str)
    except Exception:
        return {}


def _decrypt_mega_key(encrypted_key_b64: str, master_key_bytes: bytes) -> bytes:
    _facade = sys.modules.get("services.cloud_downloader")
    _crypto_ok = getattr(_facade, "PYCRYPTODOME_AVAILABLE", PYCRYPTODOME_AVAILABLE) if _facade else PYCRYPTODOME_AVAILABLE
    if not _crypto_ok:
        raise RuntimeError("pycryptodome is required for Mega download")
    key_bytes = _b64_to_bytes(encrypted_key_b64)
    cipher = AES.new(master_key_bytes, AES.MODE_ECB)
    return cipher.decrypt(key_bytes)


def _parse_mega_key(key_b64: str):
    key_bytes = _b64_to_bytes(key_b64)
    key_parts = struct.unpack(">" + "I" * (len(key_bytes) // 4), key_bytes)
    if len(key_parts) == 8:
        final_key = (
            key_parts[0] ^ key_parts[4],
            key_parts[1] ^ key_parts[5],
            key_parts[2] ^ key_parts[6],
            key_parts[3] ^ key_parts[7],
        )
        iv = (key_parts[4], key_parts[5], 0, 0)
        key_bytes = struct.pack(">" + "I" * 4, *final_key)
        iv_bytes = struct.pack(">" + "I" * 4, *iv)
        return key_bytes, iv_bytes, None
    elif len(key_parts) == 4:
        return key_bytes, None, None
    raise ValueError("Invalid Mega key length")


def _process_file_key(file_key_bytes: bytes) -> bytes:
    key_parts = struct.unpack(">" + "I" * 8, file_key_bytes)
    final_key_parts = (
        key_parts[0] ^ key_parts[4],
        key_parts[1] ^ key_parts[5],
        key_parts[2] ^ key_parts[6],
        key_parts[3] ^ key_parts[7],
    )
    return struct.pack(">" + "I" * 4, *final_key_parts)


def _extract_mega_err(res_json: Any) -> Optional[int]:
    if isinstance(res_json, int):
        return res_json
    if isinstance(res_json, list) and res_json and isinstance(res_json[0], int):
        return res_json[0]
    return None


def _mega_cs_post(
    session: requests.Session,
    payload: List[Dict[str, Any]],
    *,
    params: Optional[Dict[str, Any]] = None,
    sid_box: Optional[Dict[str, str]] = None,
    log_func: Callable[[str], None] = print,
    timeout: int = 25,
    max_retries: int = 3,
) -> Any:
    """POST a command list to Mega's `/cs` endpoint with `id`, optional `sid`, and backoff."""
    for attempt in range(max(1, max_retries)):
        req_params: Dict[str, Any] = {"id": next_mega_seq_id()}
        if params:
            req_params.update(params)
        active_sid = (sid_box.get("sid") or "").strip() if sid_box else ""
        if active_sid:
            req_params["sid"] = active_sid

        response = session.post(f"{MEGA_API_URL}/cs", params=req_params, json=payload, timeout=timeout)
        response.raise_for_status()
        res_json = response.json()
        err = _extract_mega_err(res_json)

        # If stored Mega account session expired (-15 ESID), gracefully fall back to anonymous for public links
        if err == -15 and active_sid and sid_box is not None:
            sid_box["sid"] = ""
            log_func("   [Mega] ⚠️ Stored Mega.nz session expired (ESID). Falling back to anonymous mode — please re-login in Settings → Accounts.")
            continue

        # Transient server busy (-3 EAGAIN) or temporarily unavailable (-18)
        if err in (-3, -18) and attempt + 1 < max_retries:
            time.sleep(0.8 * (attempt + 1))
            continue

        return res_json

    return -1


def _process_mega_folder(
    folder_id: str,
    folder_key: str,
    session: requests.Session,
    log_func: Callable[[str], None],
    *,
    sid_box: Optional[Dict[str, str]] = None,
    target_file_id: str = "",
    target_folder_id: str = "",
) -> Tuple[Optional[str], Optional[List[Dict[str, Any]]]]:
    master_key_bytes, _, _ = _parse_mega_key(folder_key)
    params = {"n": folder_id}
    payload = [{"a": "f", "c": 1, "ca": 1, "r": 1}]

    res_json = _mega_cs_post(
        session,
        payload,
        params=params,
        sid_box=sid_box,
        log_func=log_func,
        timeout=25,
    )

    err_code = _extract_mega_err(res_json)
    if err_code is not None:
        log_func(f"❌ Mega API error ({err_code}): {mega_error_message(err_code)}")
        preview_failed(mega_error_message(err_code))
        return None, None

    if not isinstance(res_json, list) or not res_json or not isinstance(res_json[0], dict) or "f" not in res_json[0]:
        log_func("❌ Invalid Mega folder response format")
        return None, None

    nodes = res_json[0]["f"]
    decrypted_nodes: Dict[str, Dict[str, Any]] = {}

    for node in nodes:
        try:
            k_str = node.get("k")
            if not k_str:
                continue
            encrypted_key_b64 = k_str.split(":")[-1]
            decrypted_key_raw = _decrypt_mega_key(encrypted_key_b64, master_key_bytes)
            attr_key = _process_file_key(decrypted_key_raw) if node.get("t") == 0 else decrypted_key_raw
            attrs = _decrypt_mega_attribute(node.get("a", ""), attr_key)
            name = _safe_name(attrs.get("n"), f"node_{node['h']}")
            raw_key_b64 = base64.b64encode(decrypted_key_raw).decode("utf-8")
            decrypted_nodes[node["h"]] = {
                "name": name,
                "parent": node.get("p"),
                "type": node.get("t"),
                "size": node.get("s", 0),
                "key": raw_key_b64,
            }
        except Exception:
            continue

    # Legacy `#F!fid!fkey!handle` can point to either a file or a subfolder
    eff_file_id = target_file_id
    eff_folder_id = target_folder_id
    if eff_folder_id and eff_folder_id in decrypted_nodes and decrypted_nodes[eff_folder_id].get("type") == 0:
        eff_file_id = eff_folder_id
        eff_folder_id = ""

    scope_root = eff_folder_id if (eff_folder_id and eff_folder_id in decrypted_nodes) else folder_id
    root_name = decrypted_nodes.get(scope_root, {}).get("name", f"mega_folder_{scope_root}")
    files_to_download: List[Dict[str, Any]] = []

    for handle, node_info in decrypted_nodes.items():
        if node_info.get("type") != 0:
            continue
        if eff_file_id and handle != eff_file_id:
            continue

        path_parts = [node_info["name"]]
        current_parent_id = node_info.get("parent")
        in_scope = (scope_root == folder_id)
        visited = set()
        while current_parent_id in decrypted_nodes and current_parent_id not in visited:
            visited.add(current_parent_id)
            if current_parent_id == scope_root:
                in_scope = True
                break
            if current_parent_id == folder_id:
                break
            parent_node = decrypted_nodes[current_parent_id]
            path_parts.insert(0, parent_node["name"])
            current_parent_id = parent_node.get("parent")

        if not in_scope and not eff_file_id:
            continue

        files_to_download.append({
            "h": handle,
            "s": node_info["size"],
            "key": node_info["key"],
            "relative_path": os.path.join(*path_parts) if path_parts else node_info["name"],
        })

    return root_name, files_to_download


def download_and_decrypt_mega_file(
    info: Dict[str, Any],
    download_dir: str,
    log_func: Callable[[str], None],
    progress_callback: Optional[Callable[[str, int, int, int, int], None]] = None,
    cancel_event: Optional[Event] = None,
    pause_event: Optional[Event] = None,
    file_index: int = 1,
    total_files: int = 1,
):
    file_name = info["file_name"]
    file_size = info.get("file_size", 0)
    dl_url = info["dl_url"]
    file_name = _safe_name(file_name, "mega_file")
    final_path = os.path.join(download_dir, file_name)
    tmp_path = final_path + ".part"
    if not _inside(download_dir, final_path):
        log_func(f"   [Mega] ⚠️ Skipping '{file_name}': unsafe file name")
        return False

    os.makedirs(download_dir, exist_ok=True)

    if os.path.exists(final_path) and os.path.getsize(final_path) == file_size and file_size > 0:
        log_func(f"   [Mega] ℹ️ File '{file_name}' already exists. Skipping.")
        if progress_callback:
            progress_callback(file_name, file_size, file_size, file_index, total_files)
        return True

    key, iv, _ = _parse_mega_key(_urlb64_to_b64(info["file_key"]))
    if iv is None:
        iv = b"\0" * 16
    nonce = iv[:8]
    initial_bytes = 0

    if os.path.exists(tmp_path):
        raw_size = os.path.getsize(tmp_path)
        aligned_size = (raw_size // 16) * 16
        if raw_size != aligned_size:
            try:
                with open(tmp_path, "r+b") as tf:
                    tf.truncate(aligned_size)
            except OSError:
                aligned_size = 0
        initial_bytes = aligned_size

    headers: Dict[str, str] = {"User-Agent": MEGA_USER_AGENT}
    if initial_bytes > 0:
        headers["Range"] = f"bytes={initial_bytes}-"
        log_func(f"   [Mega] Resuming '{file_name}' from {initial_bytes // 1024 // 1024} MB...")
    else:
        log_func(f"   [Mega] 🔽 Downloading '{file_name}' ({file_size // 1024 // 1024} MB)...")

    last_log_time = time.time()
    cancelled = False

    with requests.get(dl_url, headers=headers, stream=True, timeout=(15, 300)) as r:
        with _active_cloud_lock:
            _active_cloud_resps.add(r)
        try:
            if r.status_code == 509:
                has_acc = bool(get_active_mega_sid())
                hint = (
                    "Wait for your Mega transfer quota to reset."
                    if has_acc
                    else "Sign in to your Mega.nz account in Settings → Accounts for higher transfer quotas."
                )
                log_func(f"   [Mega] ⏳ Transfer quota used up (HTTP 509) on '{file_name}'. {hint} "
                         f"The link will wait and resume by itself.")
                # MEGA tells how long until the quota frees up; without it, look again in an hour
                left = r.headers.get("X-MEGA-Time-Left") or r.headers.get("x-mega-time-left") or ""
                wait_s = float(left) if left.isdigit() and int(left) > 0 else 3600.0
                raise CloudQuotaExceeded.after("mega", "ip", wait_s, "MEGA's transfer quota is used up", 509)

            r.raise_for_status()
            if initial_bytes > 0 and r.status_code != 206:
                initial_bytes = 0
            mode = "ab" if initial_bytes > 0 else "wb"
            counter = initial_bytes // 16
            cipher = AES.new(key, AES.MODE_CTR, nonce=nonce, initial_value=counter)
            downloaded = initial_bytes
            with open(tmp_path, mode) as f:
                for chunk in r.iter_content(chunk_size=16384):
                    if not chunk:
                        continue
                    if cancel_event and cancel_event.is_set():
                        log_func(f"   [Mega] Download cancelled for '{file_name}'.")
                        cancelled = True
                        break
                    while pause_event and pause_event.is_set():
                        time.sleep(0.5)
                        if cancel_event and cancel_event.is_set():
                            cancelled = True
                            break
                    if cancelled:
                        break

                    if not bandwidth_limiter.wait_for(len(chunk), cancel_event, pause_event):
                        log_func(f"   [Mega] Download cancelled for '{file_name}'.")
                        cancelled = True
                        break

                    decrypted = cipher.decrypt(chunk)
                    f.write(decrypted)
                    downloaded += len(chunk)

                    now = time.time()
                    if now - last_log_time >= 1.0:
                        if progress_callback:
                            progress_callback(file_name, downloaded, file_size, file_index, total_files)
                        last_log_time = now
        finally:
            with _active_cloud_lock:
                _active_cloud_resps.discard(r)

    if cancelled:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False

    if os.path.exists(tmp_path):
        os.replace(tmp_path, final_path)
        log_func(f"   [Mega] ✅ Completed: '{file_name}'")
        if progress_callback:
            progress_callback(file_name, file_size, file_size, file_index, total_files)
        return True
    return False


def download_mega_link(
    url: str,
    target_folder: str,
    log_func: Callable[[str], None] = print,
    progress_callback: Optional[Callable[[str, int, int, int, int], None]] = None,
    cancel_event: Optional[Event] = None,
    pause_event: Optional[Event] = None,
    max_workers: int = 6,
    skip_words: Optional[Union[str, List[str]]] = None,
    options: Optional[Any] = None,
    sid: Optional[str] = None,
    passwords: Optional[List[str]] = None,
):
    _facade = sys.modules.get("services.cloud_downloader")
    _crypto_ok = getattr(_facade, "PYCRYPTODOME_AVAILABLE", PYCRYPTODOME_AVAILABLE) if _facade else PYCRYPTODOME_AVAILABLE
    _req = getattr(_facade, "requests", requests) if _facade else requests
    _proc_folder = getattr(_facade, "_process_mega_folder", _process_mega_folder) if _facade else _process_mega_folder
    _dl_file = getattr(_facade, "download_and_decrypt_mega_file", download_and_decrypt_mega_file) if _facade else download_and_decrypt_mega_file
    if not _crypto_ok:
        log_func("❌ Mega download failed: 'pycryptodome' library is not available.")
        return False

    # Password-protected link (#P!): unlock it into the normal link with a known / typed password
    try:
        p_data = password_link_data(url)
    except MegaPasswordLinkError as e:
        log_func(f"   [Mega] ❌ {e}")
        preview_failed(str(e))
        return False
    if p_data is not None:
        tried = [p for p in (passwords or []) if p]
        for pw in tried:
            if cancel_event is not None and cancel_event.is_set():
                return False
            real = unlock_password_link(p_data, pw)
            if real:
                log_func("   [Mega] 🔓 Unlocked a password-protected link.")
                report_password_worked(pw)
                return download_mega_link(real, target_folder, log_func=log_func, progress_callback=progress_callback,
                                          cancel_event=cancel_event, pause_event=pause_event, max_workers=max_workers,
                                          skip_words=skip_words, options=options, sid=sid)
        msg = "This MEGA link is password-protected."
        log_func(f"   [Mega] ❌ {msg} " + ("None of the known passwords worked." if tried else "No password is known yet."))
        preview_failed(msg)
        report_password_needed("mega", msg, wrong=bool(tried))
        return False

    parsed = parse_mega_url(url)
    if not parsed:
        log_func(f"⚠️ Unrecognized Mega URL format: {url}")
        return False

    active_sid = (sid if sid is not None else get_active_mega_sid()) or ""
    sid_box = {"sid": active_sid}
    if active_sid:
        log_func("   [Mega] 🔐 Using authenticated Mega.nz account session.")

    session = _req.Session()
    session.headers.update({"User-Agent": MEGA_USER_AGENT})

    if parsed["kind"] == "folder":
        folder_id = parsed["id"]
        folder_key = parsed["key"]
        target_file_id = parsed["target_file_id"]
        target_folder_id = parsed["target_folder_id"]

        if target_file_id:
            log_func(f"   [Mega] Targeted file ({target_file_id}) inside folder ({folder_id}). Crawling structure...")
        elif target_folder_id:
            log_func(f"   [Mega] Targeted subfolder ({target_folder_id}) inside folder ({folder_id}). Crawling structure...")
        else:
            log_func(f"   [Mega] Folder detected ({folder_id}). Crawling structure...")

        # Call `_proc_folder` compatibly if a test monkeypatched the legacy 4-arg signature
        if _proc_folder is _process_mega_folder:
            root_name, files = _proc_folder(
                folder_id,
                folder_key,
                session,
                log_func,
                sid_box=sid_box,
                target_file_id=target_file_id,
                target_folder_id=target_folder_id,
            )
        else:
            root_name, files = _proc_folder(folder_id, folder_key, session, log_func)

        if not files:
            log_func(f"   [Mega] No files found in folder {folder_id}.")
            preview_failed("No files found in this MEGA folder (or the link is no longer available).")
            return False

        def _parts(f: Dict[str, Any]) -> List[str]:
            return [p for p in str(f.get("relative_path", "")).replace("\\", "/").split("/") if p]

        if offer_preview("mega", root_name or "", False, files, (),
                         rel_parts_of=lambda f: _parts(f)[:-1], name_of=lambda f: (_parts(f) or ["file"])[-1],
                         size_of=lambda f: int(f.get("s", 0) or 0)):
            return False                      # Select Posts only wanted to see the files
        files, _ = keep_selected(files, [], path_of=lambda f: "/".join(_parts(f)))
        if not files:
            log_func("   [Mega] None of the picked files are in this folder any more.")
            return False

        if skip_words or options:
            filtered_files = []
            for f in files:
                rel = f.get("relative_path", "")
                fsize = f.get("s", 0)
                skip, reason = should_skip_cloud_file(rel, skip_words=skip_words, file_size=fsize, options=options)
                if skip:
                    log_func(f"   [Mega] ⏭️ Skipping '{rel}': {reason}")
                else:
                    filtered_files.append(f)
            files = filtered_files
            if not files:
                log_func(f"   [Mega] All files in folder '{root_name}' matched skip filters.")
                return True

        workers = max(1, min(max_workers, 16))
        log_func(f"   [Mega] Found {len(files)} file(s) in folder '{root_name}'. Starting parallel downloads ({workers} threads)...")
        folder_path = os.path.join(target_folder, root_name)
        os.makedirs(folder_path, exist_ok=True)

        progress_lock = Lock()
        processed_count = 0
        quota_hits: List[CloudQuotaExceeded] = []
        total_files = len(files)

        def _mega_worker(file_data):
            nonlocal processed_count
            if (cancel_event and cancel_event.is_set()) or quota_hits:
                return
            try:
                res_json = _mega_cs_post(
                    session,
                    [{"a": "g", "g": 1, "ssl": 2, "n": file_data["h"]}],
                    params={"n": folder_id},
                    sid_box=sid_box,
                    log_func=log_func,
                    timeout=20,
                )
                err_code = _extract_mega_err(res_json)
                if err_code is not None:
                    log_func(f"   [Mega Worker] ⚠️ Skipping file '{file_data['relative_path']}': {mega_error_message(err_code)}")
                    return

                dl_temp_url = res_json[0]["g"]
                file_info = {
                    "file_name": os.path.basename(file_data["relative_path"]),
                    "file_size": file_data["s"],
                    "dl_url": dl_temp_url,
                    "file_key": file_data["key"],
                }
                sub_dir = os.path.dirname(file_data["relative_path"])
                save_dir = os.path.join(folder_path, sub_dir) if sub_dir else folder_path
                if save_dir != folder_path and not _inside(folder_path, save_dir):
                    log_func(f"   [Mega Worker] ⚠️ Skipping '{file_data['relative_path']}': unsafe folder name")
                    return

                _dl_file(
                    file_info,
                    save_dir,
                    log_func,
                    progress_callback,
                    cancel_event,
                    pause_event,
                    file_index=processed_count + 1,
                    total_files=total_files,
                )
            except CloudQuotaExceeded as q:
                with progress_lock:
                    quota_hits.append(q)
            except Exception as e:
                if not (cancel_event and cancel_event.is_set()):
                    log_func(f"   [Mega Worker] ❌ Error on '{file_data['relative_path']}': {e}")
            finally:
                with progress_lock:
                    processed_count += 1

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(_mega_worker, f) for f in files]
            for future in as_completed(futures):
                if cancel_event and cancel_event.is_set():
                    for f in futures:
                        f.cancel()
                    break
                if quota_hits:                     # the quota ran out: don't start the remaining files
                    for f in futures:
                        f.cancel()
                try:
                    future.result()
                except Exception:
                    pass
        if quota_hits:
            q = max(quota_hits, key=lambda h: h.until_ts)
            record_quota(q)
            raise q
        return True

    # Single file download
    file_id = parsed["id"]
    file_key = parsed["key"]
    res_json = _mega_cs_post(
        session,
        [{"a": "g", "g": 1, "ssl": 2, "p": file_id}],
        sid_box=sid_box,
        log_func=log_func,
        timeout=20,
    )

    err_code = _extract_mega_err(res_json)
    if err_code is not None:
        log_func(f"❌ Mega API error for file {file_id} ({err_code}): {mega_error_message(err_code)}")
        preview_failed(mega_error_message(err_code))
        return False

    data = res_json[0]
    dl_url = data["g"]
    file_size = data.get("s", 0)
    attrs_key, _, _ = _parse_mega_key(_urlb64_to_b64(file_key))
    file_attrs = _decrypt_mega_attribute(data["at"], attrs_key)
    file_name = file_attrs.get("n", f"mega_{file_id}.bin")
    if offer_preview("mega", file_name, True, [{"n": file_name, "s": file_size}], (),
                     rel_parts_of=lambda f: (), name_of=lambda f: f["n"], size_of=lambda f: int(f["s"] or 0)):
        return False                          # Select Posts only wanted to see the file

    if skip_words or options:
        skip, reason = should_skip_cloud_file(file_name, skip_words=skip_words, file_size=file_size, options=options)
        if skip:
            log_func(f"   [Mega] ⏭️ Skipping '{file_name}': {reason}")
            return True

    file_info = {
        "file_name": file_name,
        "file_size": file_size,
        "dl_url": dl_url,
        "file_key": file_key,
    }
    try:
        res = _dl_file(
            file_info,
            target_folder,
            log_func,
            progress_callback,
            cancel_event,
            pause_event,
            file_index=1,
            total_files=1,
        )
    except CloudQuotaExceeded as q:
        record_quota(q)
        raise
    return bool(res is not False)


class MegaCloudProvider(CloudProvider):
    """Plug-and-play provider for Mega.nz / Mega.co.nz / Mega.io file and folder links."""

    name = "mega"

    def can_handle(self, url: str) -> bool:
        return bool(re.search(r"mega(?:\.co\.nz|\.nz|\.io)/", url or "", re.IGNORECASE))

    def download(
        self,
        url: str,
        target_folder: str,
        log_func: Callable[[str], None] = print,
        progress_callback: Optional[Callable[..., None]] = None,
        cancel_event: Optional[Event] = None,
        pause_event: Optional[Event] = None,
        **kwargs: Any,
    ) -> bool:
        return bool(
            download_mega_link(
                url,
                target_folder,
                log_func=log_func,
                progress_callback=progress_callback,
                cancel_event=cancel_event,
                pause_event=pause_event,
                max_workers=kwargs.get("max_workers", 6),
                skip_words=kwargs.get("skip_words"),
                options=kwargs.get("options"),
                sid=kwargs.get("sid"),
                passwords=kwargs.get("passwords"),
            )
        )
