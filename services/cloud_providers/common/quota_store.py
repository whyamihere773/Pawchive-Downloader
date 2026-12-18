"""What each cloud host's quota currently blocks, and until when — kept across app restarts.

`config/cloud_quota_state.json`: {provider: {scope: {until, reason, detected_at}}}.
A link is checked here before it starts, so a quota that is still exhausted parks the link right
away instead of spending requests (and goodwill) on a host that already said no.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict, Optional, Tuple

from core.atomic_io import atomic_write_json
from core.logger import logger

_FILE = "cloud_quota_state.json"


def _config_dir() -> str:
    from core.path_utils import get_config_dir
    return get_config_dir()


class QuotaStore:
    def __init__(self, path: Optional[str] = None) -> None:
        self._path = path or os.path.join(_config_dir(), _FILE)
        self._lock = threading.Lock()
        self._data: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self._load()

    @property
    def path(self) -> str:
        return self._path

    def _load(self) -> None:
        try:
            if os.path.isfile(self._path):
                with open(self._path, "r", encoding="utf-8") as fh:
                    raw = json.load(fh) or {}
                if isinstance(raw, dict):
                    self._data = {str(p): {str(s): dict(v) for s, v in (scopes or {}).items() if isinstance(v, dict)}
                                  for p, scopes in raw.items() if isinstance(scopes, dict)}
        except Exception as e:
            logger.warning(f"[CloudQuota] Couldn't read the saved quota state ({e}); starting fresh.", category="cloud")
            self._data = {}
        self._prune_unlocked(time.time())

    def _save_unlocked(self) -> None:
        try:
            atomic_write_json(self._path, self._data, indent=1)
        except Exception as e:
            logger.warning(f"[CloudQuota] Couldn't save the quota state: {e}", category="cloud")

    def _prune_unlocked(self, now: float) -> bool:
        changed = False
        for prov in list(self._data):
            for scope in list(self._data[prov]):
                if float(self._data[prov][scope].get("until") or 0) <= now:
                    del self._data[prov][scope]
                    changed = True
            if not self._data[prov]:
                del self._data[prov]
        return changed

    def block(self, provider: str, scope: str, until_ts: float, reason: str) -> None:
        with self._lock:
            cur = self._data.setdefault(provider, {}).get(scope)
            if cur and float(cur.get("until") or 0) >= until_ts:
                return
            self._data[provider][scope] = {"until": round(float(until_ts), 1), "reason": reason,
                                           "detected_at": round(time.time(), 1)}
            self._save_unlocked()
        logger.info(f"[CloudQuota] {provider} {scope}: blocked until "
                    f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(until_ts))} ({reason})", category="cloud")

    def blocked_until(self, provider: str, scope: str = "ip") -> Optional[Tuple[float, str]]:
        """(until, reason) when `scope` — or the whole host ("ip"/"account:…") — is still blocked."""
        now = time.time()
        with self._lock:
            if self._prune_unlocked(now):
                self._save_unlocked()
            scopes = self._data.get(provider) or {}
            best: Optional[Tuple[float, str]] = None
            for s, v in scopes.items():
                host_wide = s == "ip" or s.startswith("account:")
                if s == scope or host_wide:
                    cand = (float(v.get("until") or 0), str(v.get("reason") or ""))
                    if best is None or cand[0] > best[0]:
                        best = cand
            return best

    def clear(self, provider: str, scope: Optional[str] = None) -> None:
        with self._lock:
            if provider not in self._data:
                return
            if scope is None:
                del self._data[provider]
            else:
                self._data[provider].pop(scope, None)
            self._save_unlocked()

    def snapshot(self) -> Dict[str, Dict[str, Dict[str, Any]]]:
        with self._lock:
            return json.loads(json.dumps(self._data))


_STORE: Optional[QuotaStore] = None
_STORE_LOCK = threading.Lock()


def quota_store() -> QuotaStore:
    global _STORE
    with _STORE_LOCK:
        if _STORE is None:
            _STORE = QuotaStore()
        return _STORE


def reset_quota_store_for_tests(path: Optional[str] = None) -> QuotaStore:
    global _STORE
    with _STORE_LOCK:
        _STORE = QuotaStore(path)
        return _STORE
