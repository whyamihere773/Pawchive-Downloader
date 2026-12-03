"""
Per-Provider Adaptive Rate Governor Registry (`RateGovernorRegistry`).

Extends Pawchive Downloader's proven Two-Layer Ban-Averse Rate Governor architecture
(core/pawchive_rate_governor.py) to direct authenticated platforms (`patreon`, `fanbox`,
`subscribestar`, `subscribestar_adult`) in an isolated, additive plug-and-play registry:

- Separate governor instance and persisted calibration profile per platform, so a 429
  cooldown on Patreon never slows down Pawchive, Fanbox, or SubscribeStar.
- Natural API vs. CDN split:
  - Authenticated API / HTML page listing calls acquire gentle sequential slots with
    human-like jitter (0.5s-1.2s) to protect personal paid accounts from WAF triggers.
  - CDN media streams (`patreonusercontent.com`, `downloads.fanbox.cc`, CloudFront)
    cruise at normal browser concurrency (start 3, up to 4 streams) with adaptive backoff.
- Auth-aware Ban-Shield circuit breaker: HTTP 401 trips `auth_expired` immediately so
  batches pause cleanly with a re-login prompt instead of hammering the server.
"""

from __future__ import annotations

from collections import deque
import os
import random
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from core.logger import logger
from core.pawchive_rate_governor import PawchiveRateGovernor
from core.pawchive_rate_persistence import normalize_rate_guard_mode
from core.providers import (
    COOMER,
    COOMERFANS,
    CUMST,
    FANBOX,
    KEMONO,
    PATREON,
    PAWCHIVE,
    SUBSCRIBESTAR,
    SUBSCRIBESTAR_ADULT,
    provider_for_host,
)
from urllib.parse import urlparse


DIRECT_PROVIDER_PRESETS: Dict[str, Dict[str, Dict[str, float]]] = {
    PATREON: {
        "smart": {
            "start_rpm": 28.0,
            "floor_rpm": 10.0,
            "quota_floor_rpm": 4.0,
            "max_rpm": 36.0,
            "safety_ratio": 0.82,
            "start_streams": 3.0,
            "min_streams": 1.0,
            "max_streams": 4.0,
            "base_cd": 25.0,
            "api_min_gap": 0.25,
            "api_jitter": 0.15,
        },
        "cautious": {
            "start_rpm": 16.0,
            "floor_rpm": 8.0,
            "quota_floor_rpm": 4.0,
            "max_rpm": 22.0,
            "safety_ratio": 0.72,
            "start_streams": 2.0,
            "min_streams": 1.0,
            "max_streams": 2.0,
            "base_cd": 35.0,
            "api_min_gap": 0.85,
            "api_jitter": 0.35,
        },
    },
    FANBOX: {
        "smart": {
            "start_rpm": 30.0,
            "floor_rpm": 10.0,
            "quota_floor_rpm": 4.0,
            "max_rpm": 40.0,
            "safety_ratio": 0.82,
            "start_streams": 3.0,
            "min_streams": 1.0,
            "max_streams": 4.0,
            "base_cd": 20.0,
            "api_min_gap": 0.25,
            "api_jitter": 0.15,
        },
        "cautious": {
            "start_rpm": 18.0,
            "floor_rpm": 8.0,
            "quota_floor_rpm": 4.0,
            "max_rpm": 24.0,
            "safety_ratio": 0.72,
            "start_streams": 2.0,
            "min_streams": 1.0,
            "max_streams": 2.0,
            "base_cd": 30.0,
            "api_min_gap": 0.80,
            "api_jitter": 0.30,
        },
    },
    SUBSCRIBESTAR: {
        "smart": {
            "start_rpm": 24.0,
            "floor_rpm": 8.0,
            "quota_floor_rpm": 4.0,
            "max_rpm": 32.0,
            "safety_ratio": 0.80,
            "start_streams": 2.0,
            "min_streams": 1.0,
            "max_streams": 4.0,
            "base_cd": 25.0,
            "api_min_gap": 0.35,
            "api_jitter": 0.20,
        },
        "cautious": {
            "start_rpm": 14.0,
            "floor_rpm": 6.0,
            "quota_floor_rpm": 4.0,
            "max_rpm": 20.0,
            "safety_ratio": 0.72,
            "start_streams": 2.0,
            "min_streams": 1.0,
            "max_streams": 2.0,
            "base_cd": 35.0,
            "api_min_gap": 1.00,
            "api_jitter": 0.40,
        },
    },
}
DIRECT_PROVIDER_PRESETS[SUBSCRIBESTAR_ADULT] = DIRECT_PROVIDER_PRESETS[SUBSCRIBESTAR]

_GENERIC_SITE_PRESET: Dict[str, Dict[str, float]] = {
    "smart": {
        "start_rpm": 36.0,
        "floor_rpm": 12.0,
        "quota_floor_rpm": 4.0,
        "max_rpm": 50.0,
        "safety_ratio": 0.85,
        "start_streams": 3.0,
        "min_streams": 1.0,
        "max_streams": 5.0,
        "base_cd": 20.0,
        "api_min_gap": 0.20,
        "api_jitter": 0.10,
    },
    "cautious": {
        "start_rpm": 20.0,
        "floor_rpm": 8.0,
        "quota_floor_rpm": 4.0,
        "max_rpm": 28.0,
        "safety_ratio": 0.75,
        "start_streams": 2.0,
        "min_streams": 1.0,
        "max_streams": 2.0,
        "base_cd": 30.0,
        "api_min_gap": 0.60,
        "api_jitter": 0.25,
    },
}

DIRECT_PROVIDER_PRESETS[CUMST] = _GENERIC_SITE_PRESET
DIRECT_PROVIDER_PRESETS[COOMERFANS] = {
    "smart": {
        "start_rpm": 28.0,
        "floor_rpm": 10.0,
        "quota_floor_rpm": 4.0,
        "max_rpm": 38.0,
        "safety_ratio": 0.82,
        "start_streams": 3.0,
        "min_streams": 1.0,
        "max_streams": 4.0,
        "base_cd": 25.0,
        "api_min_gap": 0.25,
        "api_jitter": 0.15,
    },
    "cautious": {
        "start_rpm": 16.0,
        "floor_rpm": 8.0,
        "quota_floor_rpm": 4.0,
        "max_rpm": 22.0,
        "safety_ratio": 0.72,
        "start_streams": 2.0,
        "min_streams": 1.0,
        "max_streams": 2.0,
        "base_cd": 35.0,
        "api_min_gap": 0.75,
        "api_jitter": 0.30,
    },
}
DIRECT_PROVIDER_PRESETS[KEMONO] = _GENERIC_SITE_PRESET
DIRECT_PROVIDER_PRESETS[COOMER] = _GENERIC_SITE_PRESET


def _extract_root_site_key(host_or_url: str) -> Tuple[str, str]:
    """Derive a stable `(provider_id, root_domain)` pair for any generic HTTP host."""
    raw = (host_or_url or "").strip().lower()
    if "://" in raw:
        raw = urlparse(raw).netloc
    h = raw.split("@")[-1].split(":")[0].strip(".")
    if not h or h in ("localhost", "127.0.0.1"):
        return "", ""
    parts = [p for p in h.split(".") if p]
    if len(parts) < 2:
        return "", ""
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net") and len(parts[-1]) == 2:
        root = ".".join(parts[-3:])
    else:
        root = ".".join(parts[-2:])
    key = root.replace(".", "_")
    return key, root


class ProviderRateGovernor(PawchiveRateGovernor):
    """
    Platform-scoped adaptive rate governor built on PawchiveRateGovernor.
    Separates sequential API listing pacing from adaptive CDN stream pacing,
    and adds an auth-expired circuit breaker for direct user accounts.
    """

    def __init__(
        self,
        provider_id: str,
        display_name: str,
        host_suffixes: Iterable[str],
        api_hosts: Iterable[str] = (),
        presets: Optional[Dict[str, Dict[str, float]]] = None,
        persist_path: Optional[str] = None,
        mode: str = "smart",
        manual_rpm: float = 24.0,
        manual_max_streams: int = 3,
        manual_cooldown_s: int = 40,
        on_state_changed: Optional[Callable[[], None]] = None,
    ):
        self.provider_id = (provider_id or "").strip().lower()
        self.display_name = display_name or self.provider_id.capitalize()
        self._host_suffixes = tuple(s.strip().lower().lstrip(".") for s in host_suffixes if s and s.strip())
        self._api_hosts = tuple(s.strip().lower() for s in api_hosts if s and s.strip())
        if presets:
            self._PRESETS = presets  # instance-level override, never mutating class defaults
        self._api_lock = threading.Lock()
        self._api_next_slot: float = 0.0
        self._auth_expired: bool = False
        self._auth_expired_reason: str = ""
        self._auth_expired_ts: float = 0.0
        super().__init__(
            persist_path=persist_path,
            mode=mode,
            manual_rpm=manual_rpm,
            manual_max_streams=manual_max_streams,
            manual_cooldown_s=manual_cooldown_s,
            on_state_changed=on_state_changed,
        )

    def matches_host(self, host: str) -> bool:
        h = (host or "").strip().lower()
        if not h:
            return False
        for suf in self._host_suffixes:
            if h == suf or h.endswith("." + suf):
                return True
        return False

    def is_api_host(self, host: str) -> bool:
        h = (host or "").strip().lower()
        if not h or not self._api_hosts:
            return False
        return any(h == ah or h.endswith("." + ah) for ah in self._api_hosts)

    # ── Auth-Expired Circuit Breaker ──────────────────────────────────────────

    def trip_auth_expired(self, reason: str = "") -> None:
        """Immediately halt requests for this provider when HTTP 401 indicates session expiry."""
        with self._lock:
            self._auth_expired = True
            self._auth_expired_reason = reason or f"{self.display_name} session expired — please sign in again."
            self._auth_expired_ts = time.time()
            self._state = "auth_expired"
        logger.warning(
            f"🔒 [{self.display_name} Rate Guard] {self._auth_expired_reason}",
            category="auth",
        )
        self._notify()

    def clear_auth_expired(self) -> None:
        """Clear auth-expired state after the user re-authenticates."""
        changed = False
        with self._lock:
            if self._auth_expired or self._state == "auth_expired":
                self._auth_expired = False
                self._auth_expired_reason = ""
                self._auth_expired_ts = 0.0
                if self._state == "auth_expired":
                    self._state = "cruise"
                changed = True
        if changed:
            self._notify()

    def is_auth_expired(self) -> Tuple[bool, str]:
        with self._lock:
            return self._auth_expired, self._auth_expired_reason

    # ── Gentle Sequential API Slot Reservation ────────────────────────────────

    def reserve_api_slot(self, now: Optional[float] = None) -> float:
        """Reserve a polite sequential API call slot with jitter. Returns seconds to wait."""
        ts = time.time() if now is None else now
        with self._lock:
            if self._auth_expired:
                return 0.0
            cd_floor = self._domain_cooldown_until if ts < self._domain_cooldown_until else ts
            preset = self._PRESETS.get(self._mode, self._PRESETS["smart"])
            min_gap = float(preset.get("api_min_gap", 0.70))
            jitter = random.uniform(0.0, float(preset.get("api_jitter", 0.30)))
            if self._state in ("probing", "recovering"):
                min_gap *= 1.35
            slot = max(ts, cd_floor, self._api_next_slot)
            self._api_next_slot = slot + min_gap + jitter
            return max(0.0, slot - ts)

    def wait_for_api_slot(self, cancel_event: Optional[threading.Event] = None) -> bool:
        """Sleep politely until the next sequential API slot; returns False if cancelled."""
        wait_s = self.reserve_api_slot()
        if wait_s <= 0.0:
            return not (cancel_event and cancel_event.is_set())
        deadline = time.time() + wait_s
        while True:
            if cancel_event and cancel_event.is_set():
                return False
            rem = deadline - time.time()
            if rem <= 0.0:
                return True
            time.sleep(min(0.1, rem))

    # ── CDN / General Host Pacing Overrides ───────────────────────────────────

    def reserve_pace_slot(self, host: str, respect_cooldown: bool = True, now: Optional[float] = None) -> float:
        h = (host or "").strip().lower()
        if not self.matches_host(h):
            return 0.0
        ts = time.time() if now is None else now
        if self.is_api_host(h):
            return self.reserve_api_slot(now=ts)
        with self._lock:
            if self._state == "cooldown" and ts >= self._domain_cooldown_until:
                self._state = "probing"
            self._prune_telemetry_unlocked(ts)
            eff_rpm = self._effective_rpm_unlocked(ts)
            in_cautious = self._state in ("probing", "recovering")
            gap = max(0.30, 60.0 / max(6.0, eff_rpm) * (0.95 if in_cautious else 0.70))
            cd_floor = self._domain_cooldown_until if respect_cooldown else ts
            slot = max(ts, cd_floor, self._global_next_slot, self._node_next_slot.get(h, 0.0))
            self._global_sched_ts.append(slot)
            self._node_sched_ts.setdefault(h, deque()).append(slot)
            self._global_next_slot = max(self._global_next_slot, slot + gap * 0.65)
            self._node_next_slot[h] = max(self._node_next_slot.get(h, 0.0), slot + gap)
            return max(0.0, slot - ts)

    def record_request_sent(self, host: str, now: Optional[float] = None) -> None:
        h = (host or "").strip().lower()
        if not self.matches_host(h):
            return
        ts = time.time() if now is None else now
        weight = 1.0 if self.is_api_host(h) else 0.65
        with self._lock:
            self._prune_telemetry_unlocked(ts)
            item = (ts, weight)
            self._global_sent_1m.append(item)
            self._sent_1m_weight += weight
            self._global_sent_5m.append(item)
            self._sent_5m_weight += weight
            self._global_sent_60m.append(item)
            self._sent_60m_weight += weight
            self._node_sent_ts.setdefault(h, deque()).append(ts)

    def on_429(
        self,
        host: str,
        retry_after_s: Optional[float] = None,
        active_streams: int = 1,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        h = (host or "").strip().lower() or (self._host_suffixes[0] if self._host_suffixes else self.provider_id)
        ts = time.time() if now is None else now
        with self._lock:
            self._prune_telemetry_unlocked(ts)
            self._last_429_wall_ts = ts
            self._wave += 1
            self._wave_ts_60m.append(ts)
            preset = self._PRESETS.get(self._mode, self._PRESETS["smart"])
            base_cd = float(self._manual_cooldown_s if self._mode == "manual" else preset["base_cd"])
            cd = max(base_cd, float(retry_after_s or 0.0)) * min(3.0, 1.0 + 0.35 * max(0, self._wave - 1))
            cd = min(180.0, max(10.0, cd))
            self._domain_cooldown_until = max(self._domain_cooldown_until, ts + cd)
            self._cooldown_id += 1
            self._state = "cooldown"
            self._hot_node_until[h] = max(self._hot_node_until.get(h, 0.0), ts + cd + 60.0)
            if self._mode != "manual":
                observed = max(self._sent_1m_weight, self._target_global_rpm)
                self._danger_global_rpm = observed
                self._target_global_rpm = max(preset["floor_rpm"], observed * preset["safety_ratio"])
                if active_streams > 1:
                    self._danger_streams = active_streams
                    self._target_streams = max(int(preset["min_streams"]), active_streams - 1)
                self._clamp_target_unlocked()
                self._clamp_streams_unlocked()
            shield = self._consecutive_failed_probes >= 2
            if shield:
                self._state = "paused_shield"
            self._consecutive_failed_probes += 1
            res = {
                "provider_id": self.provider_id,
                "cooldown_s": round(cd, 1),
                "cooldown_until": self._domain_cooldown_until,
                "target_rpm": round(self._target_global_rpm, 1),
                "target_streams": int(self._target_streams),
                "shield_tripped": shield,
            }
        logger.warning(
            f"⏳ [{self.display_name} Rate Guard] HTTP 429 on {h} — cooling down {res['cooldown_s']}s "
            f"(target: {res['target_streams']} conn • {res['target_rpm']} req/min)",
            category="downloader",
        )
        self._save_async(force=True)
        self._notify()
        return res

    def snapshot(self, now: Optional[float] = None) -> Dict[str, Any]:
        snap = super().snapshot(now=now)
        with self._lock:
            snap["provider_id"] = self.provider_id
            snap["provider_name"] = self.display_name
            snap["auth_expired"] = self._auth_expired
            snap["auth_expired_reason"] = self._auth_expired_reason
            if self._auth_expired:
                snap["state"] = "auth_expired"
        return snap


class RateGovernorRegistry:
    """Thread-safe registry mapping providers and hosts to isolated adaptive governors."""

    def __init__(self, data_dir: Optional[str] = None):
        self._lock = threading.RLock()
        self._data_dir = data_dir
        self._governors: Dict[str, PawchiveRateGovernor] = {}
        self._enabled: bool = True
        self._mode: str = "smart"
        self._manual_rpm: float = 24.0
        self._manual_max_streams: int = 3
        self._manual_cooldown_s: int = 40
        self._on_state_changed: Optional[Callable[[str], None]] = None

    @property
    def is_enabled(self) -> bool:
        return bool(self._enabled)

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._enabled = bool(enabled)

    def recalibrate_all(self) -> None:
        with self._lock:
            govs = list(self._governors.values())
        for gov in govs:
            try:
                gov.recalibrate()
            except Exception:
                pass

    def configure(
        self,
        *,
        data_dir: Optional[str] = None,
        mode: Optional[str] = None,
        manual_rpm: Optional[float] = None,
        manual_max_streams: Optional[int] = None,
        manual_cooldown_s: Optional[int] = None,
        on_state_changed: Optional[Callable[[str], None]] = None,
    ) -> None:
        with self._lock:
            if data_dir is not None:
                self._data_dir = data_dir
            if mode is not None:
                self._mode = normalize_rate_guard_mode(mode)
            if manual_rpm is not None:
                self._manual_rpm = float(manual_rpm)
            if manual_max_streams is not None:
                self._manual_max_streams = int(manual_max_streams)
            if manual_cooldown_s is not None:
                self._manual_cooldown_s = int(manual_cooldown_s)
            if on_state_changed is not None:
                self._on_state_changed = on_state_changed
            for pid, gov in self._governors.items():
                if pid != PAWCHIVE:
                    gov.configure(
                        mode=self._mode,
                        manual_rpm=self._manual_rpm,
                        manual_max_streams=self._manual_max_streams,
                        manual_cooldown_s=self._manual_cooldown_s,
                    )

    def register_pawchive_governor(self, gov: PawchiveRateGovernor) -> None:
        with self._lock:
            self._governors[PAWCHIVE] = gov

    def _persist_path_for(self, provider_id: str) -> Optional[str]:
        base = self._data_dir
        if not base:
            try:
                from core.path_utils import get_data_dir
                base = os.path.join(get_data_dir(), "data")
            except Exception:
                return None
        os.makedirs(base, exist_ok=True)
        return os.path.join(base, f"{provider_id}_rate_profile.json")

    def get_for_provider(self, provider_id: str) -> Optional[PawchiveRateGovernor]:
        pid = (provider_id or "").strip().lower()
        if not pid:
            return None
        with self._lock:
            existing = self._governors.get(pid)
            if existing is not None:
                return existing
            spec = _DIRECT_GOVERNOR_SPECS.get(pid)
            if not spec:
                return None
            cb = (lambda p=pid: self._on_state_changed(p)) if self._on_state_changed else None
            gov = ProviderRateGovernor(
                provider_id=pid,
                display_name=spec["name"],
                host_suffixes=spec["hosts"],
                api_hosts=spec["api_hosts"],
                presets=DIRECT_PROVIDER_PRESETS.get(pid),
                persist_path=self._persist_path_for(pid),
                mode=self._mode,
                manual_rpm=self._manual_rpm,
                manual_max_streams=self._manual_max_streams,
                manual_cooldown_s=self._manual_cooldown_s,
                on_state_changed=cb,
            )
            self._governors[pid] = gov
            return gov

    def get(self, provider_id: str) -> Optional[PawchiveRateGovernor]:
        """Alias for `get_for_provider`."""
        return self.get_for_provider(provider_id)

    def get_for_host(self, host_or_url: str) -> Optional[PawchiveRateGovernor]:
        pid = provider_for_host(host_or_url)
        if not pid:
            return None
        return self.get_for_provider(pid)

    def get_or_create_for_host(self, host_or_url: str) -> Optional[PawchiveRateGovernor]:
        """Return the isolated governor for ANY HTTP site (known provider or dynamic per-domain fallback)."""
        known = self.get_for_host(host_or_url)
        if known is not None:
            return known
        key, root = _extract_root_site_key(host_or_url)
        if not key or not root:
            return None
        with self._lock:
            existing = self._governors.get(key)
            if existing is not None:
                return existing
            cb = (lambda p=key: self._on_state_changed(p)) if self._on_state_changed else None
            gov = ProviderRateGovernor(
                provider_id=key,
                display_name=root,
                host_suffixes=(root,),
                api_hosts=(),
                presets=_GENERIC_SITE_PRESET,
                persist_path=self._persist_path_for(key),
                mode=self._mode,
                manual_rpm=self._manual_rpm,
                manual_max_streams=self._manual_max_streams,
                manual_cooldown_s=self._manual_cooldown_s,
                on_state_changed=cb,
            )
            self._governors[key] = gov
            return gov

    def clear_auth_expired(self, provider_id: str) -> None:
        gov = self.get_for_provider(provider_id)
        if isinstance(gov, ProviderRateGovernor):
            gov.clear_auth_expired()

    def all_snapshots(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return {pid: gov.snapshot() for pid, gov in self._governors.items()}


_DIRECT_GOVERNOR_SPECS: Dict[str, Dict[str, Any]] = {
    PATREON: {
        "name": "Patreon",
        "hosts": ("patreon.com", "patreonusercontent.com"),
        "api_hosts": ("patreon.com", "www.patreon.com"),
    },
    FANBOX: {
        "name": "Pixiv Fanbox",
        "hosts": ("fanbox.cc", "pixiv.net", "pximg.net"),
        "api_hosts": ("api.fanbox.cc", "www.fanbox.cc"),
    },
    SUBSCRIBESTAR: {
        "name": "SubscribeStar",
        "hosts": ("subscribestar.com",),
        "api_hosts": ("subscribestar.com", "www.subscribestar.com"),
    },
    SUBSCRIBESTAR_ADULT: {
        "name": "SubscribeStar Adult",
        "hosts": ("subscribestar.adult",),
        "api_hosts": ("subscribestar.adult", "www.subscribestar.adult"),
    },
    CUMST: {
        "name": "cum.st",
        "hosts": ("cum.st",),
        "api_hosts": (),
    },
    COOMERFANS: {
        "name": "CoomerFans",
        "hosts": ("coomerfans.com",),
        "api_hosts": (),
    },
    KEMONO: {
        "name": "Kemono",
        "hosts": ("kemono.cr", "kemono.su", "kemono.party"),
        "api_hosts": (),
    },
    COOMER: {
        "name": "Coomer",
        "hosts": ("coomer.st", "coomer.su", "coomer.party"),
        "api_hosts": (),
    },
}


# Global Singleton
rate_governor_registry = RateGovernorRegistry()
