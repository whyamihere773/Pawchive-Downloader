"""Cross-platform post published timestamp helper for downloaded media files.

Sets OS modified & accessed timestamps (`os.utime`) on every platform and also sets
the Windows file creation timestamp (`kernel32.SetFileTime`) so media managers like
Immich, Plex, Jellyfin, and file explorers sort downloaded batches by the post's
original publish date/time instead of today's download date.
"""

from __future__ import annotations

import datetime
import os
import re
import sys
from email.utils import parsedate_to_datetime
from typing import Optional

from core.logger import logger

_EPOCH_DIFF_WINDOWS = 116444736000000000  # 100-ns ticks between 1601-01-01 and 1970-01-01
_MIN_UNIX_TS = 315532800.0                # 1980-01-01T00:00:00Z (safe FAT/ZIP/NTFS floor)
_MAX_UNIX_TS = 4102444800.0               # 2100-01-01T00:00:00Z
_YMD_ONLY_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_ISO_PREFIX_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T\s](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?$"
)


def parse_published_timestamp(raw_published: str = "", fallback_date: str = "") -> Optional[float]:
    """Parse a post's published timestamp (ISO-8601, epoch, RFC-2822, or YYYY-MM-DD) into a Unix float."""
    candidates = [raw_published, fallback_date]
    for raw in candidates:
        if raw is None:
            continue
        if isinstance(raw, (int, float)):
            ts = float(raw)
            if ts > 1e11:  # milliseconds -> seconds
                ts /= 1000.0
            if _MIN_UNIX_TS <= ts <= _MAX_UNIX_TS:
                return ts
            continue

        text = str(raw).strip()
        if not text:
            continue

        # Numeric epoch string
        if re.fullmatch(r"\d{9,13}(?:\.\d+)?", text):
            ts = float(text)
            if ts > 1e11:
                ts /= 1000.0
            if _MIN_UNIX_TS <= ts <= _MAX_UNIX_TS:
                return ts
            continue

        # Date-only YYYY-MM-DD -> local midnight so Immich / Explorer show the exact calendar day
        m_ymd = _YMD_ONLY_RE.match(text)
        if m_ymd:
            try:
                dt = datetime.datetime(int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3)), 0, 0, 0)
                ts = dt.timestamp()
                if _MIN_UNIX_TS <= ts <= _MAX_UNIX_TS:
                    return ts
            except (ValueError, OSError):
                continue

        # ISO-8601 date + time (with optional Z / offset)
        m_iso = _ISO_PREFIX_RE.match(text)
        if m_iso:
            try:
                iso_norm = text[:-1] + "+00:00" if text.endswith("Z") else text
                dt = datetime.datetime.fromisoformat(iso_norm)
                ts = dt.timestamp()
                if _MIN_UNIX_TS <= ts <= _MAX_UNIX_TS:
                    return ts
            except (ValueError, OSError):
                pass

        # Generic fromisoformat fallback
        try:
            iso_norm = text[:-1] + "+00:00" if text.endswith("Z") else text
            dt = datetime.datetime.fromisoformat(iso_norm)
            ts = dt.timestamp()
            if _MIN_UNIX_TS <= ts <= _MAX_UNIX_TS:
                return ts
        except (ValueError, OSError):
            pass

        # RFC-2822 fallback (e.g. "Mon, 08 Nov 2026 14:23:10 GMT")
        try:
            dt = parsedate_to_datetime(text)
            if dt is not None:
                ts = dt.timestamp()
                if _MIN_UNIX_TS <= ts <= _MAX_UNIX_TS:
                    return ts
        except (TypeError, ValueError, OSError):
            pass

        # Embedded YYYY-MM-DD prefix fallback (e.g. "2026-11-08 extra")
        m_sub = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
        if m_sub:
            try:
                dt = datetime.datetime(int(m_sub.group(1)), int(m_sub.group(2)), int(m_sub.group(3)), 0, 0, 0)
                ts = dt.timestamp()
                if _MIN_UNIX_TS <= ts <= _MAX_UNIX_TS:
                    return ts
            except (ValueError, OSError):
                pass

    return None


def _set_windows_file_times(file_path: str, timestamp: float) -> bool:
    """Set creation, last-access, and last-write timestamps on Windows via kernel32.SetFileTime."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class _FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        ticks = int(timestamp * 10_000_000) + _EPOCH_DIFF_WINDOWS
        if ticks <= 0:
            return False
        ft = _FILETIME(ticks & 0xFFFFFFFF, (ticks >> 32) & 0xFFFFFFFF)

        FILE_WRITE_ATTRIBUTES = 0x0100
        FILE_SHARE_READ = 0x0001
        FILE_SHARE_WRITE = 0x0002
        FILE_SHARE_DELETE = 0x0004
        OPEN_EXISTING = 3
        FILE_ATTRIBUTE_NORMAL = 0x80
        INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.SetFileTime.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME)
        ]
        kernel32.SetFileTime.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        win_path = os.path.abspath(file_path)
        if len(win_path) >= 240 and not win_path.startswith("\\\\?\\"):
            win_path = "\\\\?\\" + win_path

        handle = kernel32.CreateFileW(
            win_path,
            FILE_WRITE_ATTRIBUTES,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            None,
            OPEN_EXISTING,
            FILE_ATTRIBUTE_NORMAL,
            None,
        )
        if handle == INVALID_HANDLE_VALUE or not handle:
            return False
        try:
            ft_ref = ctypes.byref(ft)
            return bool(kernel32.SetFileTime(handle, ft_ref, ft_ref, ft_ref))
        finally:
            kernel32.CloseHandle(handle)
    except Exception as ex:
        logger.debug(f"[FileTimestamp] Windows SetFileTime skipped for {file_path}: {ex}", category="file")
        return False


def apply_file_timestamps(file_path: str, timestamp: float) -> bool:
    """Apply `timestamp` (Unix epoch seconds) to `file_path`'s modified/accessed (and Windows created) times."""
    if not file_path or not os.path.isfile(file_path):
        return False
    if not (_MIN_UNIX_TS <= float(timestamp) <= _MAX_UNIX_TS):
        return False
    ok_utime = False
    try:
        os.utime(file_path, (float(timestamp), float(timestamp)))
        ok_utime = True
    except OSError as ex:
        logger.debug(f"[FileTimestamp] os.utime failed for {file_path}: {ex}", category="file")
    ok_win = _set_windows_file_times(file_path, float(timestamp)) if sys.platform == "win32" else False
    return ok_utime or ok_win


def apply_post_timestamp_to_file(file_path: str, raw_published: str = "", fallback_date: str = "") -> bool:
    """Convenience helper: parse post publish date/time and apply it to `file_path`."""
    ts = parse_published_timestamp(raw_published, fallback_date)
    if ts is None:
        return False
    return apply_file_timestamps(file_path, ts)
