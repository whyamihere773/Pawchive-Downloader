"""Saved passwords for locked cloud links, kept in config/cloud_link_passwords.json.

* per link: the password that opened a link (a Gofile folder, a Proton share, …) is used first
  the next time that link is opened;
* used list: every password that ever opened a link, on any host, newest first. Creators often
  reuse one password for all their links, so these are tried on any locked link before asking.

Lookups are dict-based (O(1) per link); the used list is bounded.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.parse import urlsplit

from core.atomic_io import atomic_write_json
from core.logger import logger

_FILE = "cloud_link_passwords.json"
_VERSION = 1
_MAX_USED = 200          # kept in the list
MAX_AUTO_TRIES = 12      # tried on a locked link before asking (hosts ban IPs that guess a lot)


def _config_dir() -> str:
    from core.path_utils import get_config_dir
    return get_config_dir()


def link_key(url: str) -> str:
    """The same link written differently gives the same key (no scheme, www., query or #part)."""
    u = str(url or "").strip()
    if "://" not in u:
        u = "https://" + u
    parts = urlsplit(u)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host + parts.path.rstrip("/")


class LinkPasswords:
    def __init__(self, path: Optional[str] = None) -> None:
        self._path = path or os.path.join(_config_dir(), _FILE)
        self._lock = threading.Lock()
        self._links: Dict[str, Dict[str, Any]] = {}
        self._used: List[Dict[str, Any]] = []
        self._listeners: List[Callable[[], None]] = []
        self._load()

    # ── storage ──────────────────────────────────────────────────────────
    def _load(self) -> None:
        try:
            if os.path.isfile(self._path):
                import json
                with open(self._path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                self._links = {str(k): dict(v) for k, v in (data.get("links") or {}).items()
                               if isinstance(v, dict) and v.get("password")}
                self._used = [dict(u) for u in (data.get("used") or []) if isinstance(u, dict) and u.get("password")]
        except Exception as e:
            logger.warning(f"[CloudPasswords] Couldn't read saved link passwords: {e}", category="cloud")

    def _save_unlocked(self) -> None:
        try:
            atomic_write_json(self._path, {"version": _VERSION, "links": self._links, "used": self._used}, indent=1)
        except Exception as e:
            logger.warning(f"[CloudPasswords] Couldn't save link passwords: {e}", category="cloud")

    def _changed(self) -> None:
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:
                pass

    def add_listener(self, cb: Callable[[], None]) -> None:
        if cb not in self._listeners:
            self._listeners.append(cb)

    def remove_listener(self, cb: Callable[[], None]) -> None:
        if cb in self._listeners:
            self._listeners.remove(cb)

    # ── reading ──────────────────────────────────────────────────────────
    def password_for(self, url: str) -> str:
        with self._lock:
            entry = self._links.get(link_key(url))
            return str(entry["password"]) if entry else ""

    def used(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(u) for u in self._used]

    def candidates(self, url: str, first: Sequence[str] = (), limit: int = MAX_AUTO_TRIES) -> List[str]:
        """Passwords to try on a link: its saved one, then `first`, then the used list (newest first)."""
        out: List[str] = []
        for p in [self.password_for(url), *first, *(u["password"] for u in self.used())]:
            p = str(p or "")
            if p and p not in out:
                out.append(p)
            if len(out) >= limit:
                break
        return out

    # ── writing ──────────────────────────────────────────────────────────
    def record_success(self, url: str, password: str, provider: str, *, for_link: bool = True) -> None:
        """A password opened `url`: keep it for that link (unless told not to) and at the top of the list."""
        pw = str(password or "")
        if not pw:
            return
        now = round(time.time(), 1)
        with self._lock:
            if for_link:
                self._links[link_key(url)] = {"password": pw, "provider": provider, "saved_at": now}
            entry = next((u for u in self._used if u["password"] == pw), None)
            if entry is None:
                entry = {"password": pw, "providers": [], "uses": 0}
            else:
                self._used.remove(entry)
            if provider and provider not in entry["providers"]:
                entry["providers"] = (list(entry.get("providers") or []) + [provider])[-8:]
            entry["uses"] = int(entry.get("uses") or 0) + 1
            entry["last_used"] = now
            self._used.insert(0, entry)
            del self._used[_MAX_USED:]
            self._save_unlocked()
        logger.info(f"[CloudPasswords] Saved the password that opened a {provider or 'cloud'} link "
                    f"({'kept for this link' if for_link else 'list only'}).", category="cloud")
        self._changed()

    def forget_used(self, password: str) -> bool:
        """Remove a password from the list and from every link that used it."""
        pw = str(password or "")
        with self._lock:
            n_used, n_links = len(self._used), len(self._links)
            self._used = [u for u in self._used if u["password"] != pw]
            self._links = {k: v for k, v in self._links.items() if v.get("password") != pw}
            hit = n_used != len(self._used) or n_links != len(self._links)
            if hit:
                self._save_unlocked()
        if hit:
            self._changed()
        return hit


_instance: Optional[LinkPasswords] = None
_instance_lock = threading.Lock()


def link_passwords() -> LinkPasswords:
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = LinkPasswords()
        return _instance
