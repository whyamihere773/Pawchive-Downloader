"""
How creator folders are named: "Artist (@handle) [onlyfans]" (the default) or just "Artist (@handle)",
set with "Site in Folder Name" (Downloader -> Folder Organization & Naming).

New folders follow the setting; existing folders are found under either name AND by stable
`@handle` match, so toggling the setting OR a creator changing their display name never splits
their archive across two separate folders.
"""

import os
import re
from typing import List

include_service = True

_HANDLE_PAREN_RE = re.compile(r"\(@([A-Za-z0-9._\-]{2,80})\)")
_HANDLE_BARE_RE = re.compile(r"(?:^|\s)@([A-Za-z0-9._\-]{2,80})(?:\s|\[|$)")
_SERVICE_BRACKET_RE = re.compile(r"\[([A-Za-z0-9._\-]+)\]\s*$")


def extract_creator_handle(name: str) -> str:
    """Return the normalized lowercase @handle (without '@') embedded in a creator/folder name, or ''."""
    raw = str(name or "").strip()
    if not raw:
        return ""
    m = _HANDLE_PAREN_RE.search(raw)
    if m:
        return m.group(1).strip().lower()
    m = _HANDLE_BARE_RE.search(raw)
    if m:
        return m.group(1).strip().lower()
    return ""


def _extract_folder_service(folder_name: str) -> str:
    m = _SERVICE_BRACKET_RE.search(str(folder_name or "").strip())
    return m.group(1).strip().lower() if m else ""


def creator_folder(name: str, service: str) -> str:
    """The folder name for a creator (name already cleaned for the file system)."""
    return f"{name} [{service}]" if include_service and service else name


def creator_folder_names(name: str, service: str) -> List[str]:
    """Every name a creator's folder may have, the current setting's first."""
    tagged = f"{name} [{service}]" if service else name
    first = creator_folder(name, service)
    return [first] + [n for n in (tagged, name) if n != first]


def pick_creator_folder(parent: str, name: str, service: str) -> str:
    """The creator's folder inside parent: one that already exists under either exact name
    or under the same stable `@handle` (surviving display-name changes), else a new one
    named by the current setting."""
    for n in creator_folder_names(name, service):
        path = os.path.join(parent, n)
        if os.path.isdir(path):
            return path

    target_handle = extract_creator_handle(name)
    target_svc = (service or "").strip().lower()
    if target_handle and parent and os.path.isdir(parent):
        try:
            fallback_match = ""
            with os.scandir(parent) as it:
                for entry in it:
                    if not entry.is_dir():
                        continue
                    eh = extract_creator_handle(entry.name)
                    if not eh or eh != target_handle:
                        continue
                    esvc = _extract_folder_service(entry.name)
                    if target_svc and esvc:
                        if esvc == target_svc:
                            return entry.path
                        continue
                    if not fallback_match:
                        fallback_match = entry.path
            if fallback_match:
                return fallback_match
        except OSError:
            pass

    return os.path.join(parent, creator_folder(name, service))


def is_creator_folder(folder_name: str, name: str, service: str) -> bool:
    """The folder is this creator's, under either exact name or matching stable `@handle`."""
    low = (folder_name or "").lower()
    if any(low == n.lower() for n in creator_folder_names(name, service)):
        return True
    target_handle = extract_creator_handle(name)
    folder_handle = extract_creator_handle(folder_name)
    if target_handle and folder_handle and target_handle == folder_handle:
        target_svc = (service or "").strip().lower()
        folder_svc = _extract_folder_service(folder_name)
        if not target_svc or not folder_svc or target_svc == folder_svc:
            return True
    return False
