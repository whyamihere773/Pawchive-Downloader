"""Polite request pacing per cloud host.

Each host gets one process-wide pacer: API calls are spaced out, and when the host answers
"too many requests" every thread backs off together (Retry-After when given, else 5 s · 3ⁿ up to
5 min). Hammering a host that already said "slow down" is how IPs get banned.
"""

from __future__ import annotations

import email.utils
import threading
import time
from typing import Dict, Optional

from core.logger import logger


def parse_retry_after(value: Optional[str], default: Optional[float] = None) -> Optional[float]:
    """Seconds from a Retry-After header (seconds or an HTTP date); `default` when missing/garbled."""
    v = str(value or "").strip()
    if not v:
        return default
    if v.isdigit():
        return float(v)
    try:
        return float(v)
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(v)
        return max(0.0, when.timestamp() - time.time())
    except (TypeError, ValueError, IndexError, OverflowError):
        return default


class HostPacer:
    """Spacing between calls to one host, with shared backoff after rate limits. Thread-safe."""

    def __init__(self, host: str, min_interval: float = 0.25, max_backoff: float = 300.0) -> None:
        self.host = host
        self.min_interval = float(min_interval)
        self.max_backoff = float(max_backoff)
        self._lock = threading.Lock()
        self._next_at = 0.0
        self._strikes = 0

    def wait(self, min_interval: Optional[float] = None, cancel_event: Optional[threading.Event] = None) -> bool:
        """Block until this caller's slot; False when cancelled."""
        step = self.min_interval if min_interval is None else float(min_interval)
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_at)
            self._next_at = slot + step
        delay = slot - time.monotonic()
        if delay > 2.0:
            logger.debug(f"[{self.host}] waiting {delay:.1f}s before the next request", category="cloud")
        while delay > 0:
            if cancel_event is not None and cancel_event.is_set():
                return False
            time.sleep(min(delay, 0.25))
            delay = slot - time.monotonic()
        return not (cancel_event is not None and cancel_event.is_set())

    def penalize(self, retry_after: Optional[float] = None) -> float:
        """The host said "slow down": every caller waits. Returns the wait in seconds."""
        with self._lock:
            self._strikes = min(self._strikes + 1, 6)
            if retry_after is not None and retry_after > 0:
                delay = min(float(retry_after), 3600.0)
            else:
                delay = min(5.0 * (3 ** (self._strikes - 1)), self.max_backoff)
            self._next_at = max(self._next_at, time.monotonic() + delay)
        logger.warning(f"[{self.host}] rate limited — pausing requests for {delay:.0f}s (strike {self._strikes})",
                       category="cloud")
        return delay

    def ok(self) -> None:
        with self._lock:
            self._strikes = 0

    @property
    def strikes(self) -> int:
        return self._strikes


_PACERS: Dict[str, HostPacer] = {}
_PACERS_LOCK = threading.Lock()


def pacer_for(host: str, min_interval: float = 0.25, max_backoff: float = 300.0) -> HostPacer:
    """The process-wide pacer for a host (created on first use with these settings)."""
    with _PACERS_LOCK:
        p = _PACERS.get(host)
        if p is None:
            p = _PACERS[host] = HostPacer(host, min_interval, max_backoff)
        return p
