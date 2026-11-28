"""
In-Memory Page Cache & Background Lookahead Prefetcher for Direct Browser Providers.

Provides:
- Thread-safe TTL page cache keyed by `(provider_id, creator_id, query, page_size, page_idx)`
  so clicking Previous or reopening a creator returns in <1ms.
- In-flight request coalescing: if a user clicks Next while the background prefetcher is
  already fetching Page N+1, the foreground call awaits the in-flight result instead of
  issuing a duplicate HTTP request.
- Automatic background lookahead prefetching (default: next 2 pages) plus optional
  thumbnail pre-warming callback so images pop in immediately on page flip.
"""

from __future__ import annotations

from collections import OrderedDict
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.browser_providers.dto import BrowserPageResult


class DirectBrowserPageCache:
    """Bounded LRU page cache + coalescing background prefetcher."""

    def __init__(
        self,
        *,
        ttl_seconds: float = 300.0,
        max_pages: int = 160,
        lookahead_pages: int = 2,
    ):
        self._ttl = max(10.0, float(ttl_seconds))
        self._max_pages = max(16, int(max_pages))
        self._lookahead = max(0, int(lookahead_pages))
        self._lock = threading.Lock()
        self._pages: "OrderedDict[Tuple[str, str, str, int, int], Tuple[float, BrowserPageResult]]" = OrderedDict()
        self._inflight: Dict[Tuple[str, str, str, int, int], threading.Event] = {}
        self._prefetch_gen: int = 0
        self._thumb_prewarmer: Optional[Callable[[List[str], str], None]] = None

    def set_thumbnail_prewarmer(self, fn: Optional[Callable[[List[str], str], None]]) -> None:
        self._thumb_prewarmer = fn

    def invalidate(self, provider_id: str = "", creator_id: str = "") -> None:
        with self._lock:
            self._prefetch_gen += 1
            if not provider_id and not creator_id:
                self._pages.clear()
                return
            for k in list(self._pages.keys()):
                if (not provider_id or k[0] == provider_id) and (not creator_id or k[1] == creator_id):
                    self._pages.pop(k, None)

    def _get_cached_locked(self, key: Tuple[str, str, str, int, int]) -> Optional[BrowserPageResult]:
        entry = self._pages.get(key)
        if entry is None:
            return None
        ts, res = entry
        if (time.monotonic() - ts) > self._ttl:
            self._pages.pop(key, None)
            return None
        self._pages.move_to_end(key)
        return res

    def _put_cached_locked(self, key: Tuple[str, str, str, int, int], res: BrowserPageResult) -> None:
        self._pages[key] = (time.monotonic(), res)
        self._pages.move_to_end(key)
        while len(self._pages) > self._max_pages:
            self._pages.popitem(last=False)

    def _clone_result(self, res: BrowserPageResult) -> BrowserPageResult:
        return BrowserPageResult(
            items=[dict(it) for it in res.items],
            total=res.total,
            offset=res.offset,
            page_size=res.page_size,
            has_more=res.has_more,
            error=res.error,
            auth_required=res.auth_required,
        )

    def _prewarm_thumbs(self, provider_id: str, res: BrowserPageResult) -> None:
        fn = self._thumb_prewarmer
        if fn is None or not res.items:
            return
        urls = [str(it.get("thumbnail_url") or "").strip() for it in res.items if it.get("thumbnail_url")]
        if urls:
            try:
                fn(urls, provider_id)
            except Exception:
                pass

    def get_or_fetch(
        self,
        *,
        provider_id: str,
        creator_id: str,
        query: str,
        page_size: int,
        page_idx: int,
        fetcher: Callable[[int], BrowserPageResult],
        cancel_event: Optional[threading.Event] = None,
        schedule_prefetch: bool = True,
    ) -> BrowserPageResult:
        key = (provider_id, str(creator_id), (query or "").strip().lower(), int(page_size), int(page_idx))

        while True:
            with self._lock:
                cached = self._get_cached_locked(key)
                if cached is not None:
                    out = self._clone_result(cached)
                    has_more = cached.has_more
                    break
                wait_ev = self._inflight.get(key)
                if wait_ev is None:
                    wait_ev = threading.Event()
                    self._inflight[key] = wait_ev
                    is_owner = True
                else:
                    is_owner = False

            if is_owner:
                try:
                    res = fetcher(page_idx)
                    if not res.error and not res.auth_required and not (cancel_event and cancel_event.is_set()):
                        with self._lock:
                            self._put_cached_locked(key, res)
                    out = self._clone_result(res)
                    has_more = res.has_more
                finally:
                    with self._lock:
                        ev = self._inflight.pop(key, None)
                        if ev is not None:
                            ev.set()
                break

            # Coalesce onto an existing in-flight fetch (e.g. background prefetch of Next Page)
            while not wait_ev.wait(timeout=0.05):
                if cancel_event and cancel_event.is_set():
                    return BrowserPageResult(items=[], total=0, offset=(page_idx - 1) * page_size, page_size=page_size, has_more=False)

        if schedule_prefetch and self._lookahead > 0 and has_more and not out.error and not out.auth_required:
            self._schedule_lookahead(
                provider_id=provider_id,
                creator_id=str(creator_id),
                query=(query or "").strip().lower(),
                page_size=int(page_size),
                start_page=int(page_idx) + 1,
                fetcher=fetcher,
            )
        return out

    def _schedule_lookahead(
        self,
        *,
        provider_id: str,
        creator_id: str,
        query: str,
        page_size: int,
        start_page: int,
        fetcher: Callable[[int], BrowserPageResult],
    ) -> None:
        with self._lock:
            gen = self._prefetch_gen
            targets = []
            for p in range(start_page, start_page + self._lookahead):
                k = (provider_id, creator_id, query, page_size, p)
                cached_p = self._get_cached_locked(k)
                if cached_p is not None:
                    if not cached_p.has_more:
                        break
                    continue
                if k not in self._inflight:
                    targets.append(p)
        if not targets:
            return

        def _worker():
            for p in targets:
                with self._lock:
                    if self._prefetch_gen != gen:
                        return
                    k = (provider_id, creator_id, query, page_size, p)
                    if self._get_cached_locked(k) is not None or k in self._inflight:
                        continue
                    ev = threading.Event()
                    self._inflight[k] = ev
                try:
                    res = fetcher(p)
                    if not res.error and not res.auth_required:
                        with self._lock:
                            if self._prefetch_gen == gen:
                                self._put_cached_locked(k, res)
                        self._prewarm_thumbs(provider_id, res)
                    if not res.has_more:
                        return
                except Exception:
                    return
                finally:
                    with self._lock:
                        done_ev = self._inflight.pop(k, None)
                        if done_ev is not None:
                            done_ev.set()

        threading.Thread(
            target=_worker,
            daemon=True,
            name=f"BrowserPrefetch-{provider_id}-{start_page}",
        ).start()
