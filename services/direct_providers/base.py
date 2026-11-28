"""
Plug-and-Play Direct Authenticated Provider Contract, Access Gating Model & HTTP Transport.

All direct platforms (`patreon`, `fanbox`, `subscribestar`, `subscribestar_adult`) implement
`BaseDirectProvider` and register via `@register_direct_provider`, exposing normalized
creator/post payloads, exact monochrome access/tier metadata, and governor-paced HTTP access.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests

from core.logger import logger
from core.parser import URLParseResult
from core.rate_governor_registry import ProviderRateGovernor, rate_governor_registry

try:
    from curl_cffi import requests as _curl_requests
    HAS_CURL_CFFI = True
except Exception:
    _curl_requests = None
    HAS_CURL_CFFI = False


# Normalized monochrome access-state identifiers (shared across Browser, Select Posts, Downloader)
ACCESS_FREE = "free"
ACCESS_UNLOCKED = "unlocked"
ACCESS_LOCKED_LOGIN = "locked_login"
ACCESS_LOCKED_NOT_SUBSCRIBED = "locked_not_subscribed"
ACCESS_LOCKED_HIGHER_TIER = "locked_higher_tier"

DOWNLOADABLE_ACCESS_STATES = frozenset({ACCESS_FREE, ACCESS_UNLOCKED})

DEFAULT_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/133.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class DirectAccessInfo:
    """Normalized per-post access & tier explanation (strictly monochrome in UI)."""
    access_state: str = ACCESS_FREE
    access_label: str = ""
    access_tooltip: str = ""
    required_tier_name: str = ""
    required_tier_price: str = ""
    viewer_tier_label: str = ""

    @property
    def is_downloadable(self) -> bool:
        return self.access_state in DOWNLOADABLE_ACCESS_STATES

    @property
    def is_locked(self) -> bool:
        return not self.is_downloadable

    def to_dict(self) -> Dict[str, Any]:
        return {
            "access_state": self.access_state,
            "is_locked": self.is_locked,
            "is_downloadable": self.is_downloadable,
            "access_label": self.access_label,
            "access_tooltip": self.access_tooltip,
            "required_tier_name": self.required_tier_name,
            "required_tier_price": self.required_tier_price,
            "viewer_tier_label": self.viewer_tier_label,
        }


def make_access_info(
    *,
    is_free: bool,
    can_view: bool,
    is_logged_in: bool,
    platform_name: str,
    viewer_relationship: str = "none",
    required_tier_name: str = "",
    required_tier_price: str = "",
    viewer_tier_label: str = "",
) -> DirectAccessInfo:
    """Compute a consistent, human-readable monochrome access state and explanation."""
    req_bits = " ".join(p for p in (required_tier_name.strip(), f"({required_tier_price})" if required_tier_price else "") if p).strip()
    if is_free:
        return DirectAccessInfo(
            access_state=ACCESS_FREE,
            access_label="Free",
            access_tooltip="Free public post — available to download without a subscription.",
            viewer_tier_label=viewer_tier_label,
        )
    if can_view:
        tip = f"Unlocked via your {platform_name} membership" + (f" ({viewer_tier_label})" if viewer_tier_label else "") + "."
        return DirectAccessInfo(
            access_state=ACCESS_UNLOCKED,
            access_label="",
            access_tooltip=tip,
            required_tier_name=required_tier_name,
            required_tier_price=required_tier_price,
            viewer_tier_label=viewer_tier_label,
        )
    if not is_logged_in:
        extra = f" (requires {req_bits})" if req_bits else ""
        return DirectAccessInfo(
            access_state=ACCESS_LOCKED_LOGIN,
            access_label="Sign in required",
            access_tooltip=f"Supporter-only post{extra}. Sign in to {platform_name} to check your access.",
            required_tier_name=required_tier_name,
            required_tier_price=required_tier_price,
        )
    if viewer_relationship == "subscribed":
        short_req = required_tier_price or required_tier_name
        lbl = f"Higher tier ({short_req})" if short_req else "Higher tier required"
        tip = f"Higher tier required — needs {req_bits or 'a higher tier'}."
        if viewer_tier_label:
            tip += f" Your current tier: {viewer_tier_label}."
        return DirectAccessInfo(
            access_state=ACCESS_LOCKED_HIGHER_TIER,
            access_label=lbl,
            access_tooltip=tip,
            required_tier_name=required_tier_name,
            required_tier_price=required_tier_price,
            viewer_tier_label=viewer_tier_label,
        )
    short_req = required_tier_price or required_tier_name
    lbl = f"Subscribers only ({short_req})" if short_req else "Subscribers only"
    tip = f"Requires an active {platform_name} subscription" + (f" ({req_bits})" if req_bits else "") + " to download."
    return DirectAccessInfo(
        access_state=ACCESS_LOCKED_NOT_SUBSCRIBED,
        access_label=lbl,
        access_tooltip=tip,
        required_tier_name=required_tier_name,
        required_tier_price=required_tier_price,
        viewer_tier_label=viewer_tier_label,
    )


class DirectHttpClient:
    """
    Governor-paced HTTP transport for direct platforms.
    Prefers `curl_cffi` Chrome TLS impersonation (prevents Cloudflare JA3 403s on Patreon)
    with automatic fallback to `requests.Session`, injecting only this provider's vault
    cookie and matched `User-Agent`.
    """

    def __init__(
        self,
        provider_id: str,
        display_name: str,
        base_domain: str,
        *,
        use_curl_cffi: bool = True,
        default_headers: Optional[Dict[str, str]] = None,
        timeout: int = 20,
    ):
        self.provider_id = provider_id
        self.display_name = display_name
        self.base_domain = base_domain
        self.timeout = timeout
        self._default_headers = dict(default_headers or {})
        self._use_curl = bool(use_curl_cffi and HAS_CURL_CFFI)
        self._lock = threading.RLock()
        self._session = self._build_session()
        self._proxy_cache: str = ""
        self._proxy_cache_ts: float = 0.0

    def _build_session(self):
        if self._use_curl and _curl_requests is not None:
            try:
                return _curl_requests.Session(impersonate="chrome")
            except Exception as e:
                logger.debug(f"[{self.display_name}] curl_cffi fallback to requests: {e}", category="http")
                self._use_curl = False
        return requests.Session()

    def governor(self) -> Optional[ProviderRateGovernor]:
        gov = rate_governor_registry.get_for_provider(self.provider_id)
        return gov if isinstance(gov, ProviderRateGovernor) else None

    def get_auth_context(self) -> Tuple[str, str]:
        """Return `(cookie_string, user_agent)` from the encrypted AuthManager vault."""
        try:
            from core.auth_manager import auth_manager
            cookie = (auth_manager.get_credential(self.provider_id, "cookie") or "").strip()
            ua = (auth_manager.get_credential(self.provider_id, "user_agent") or "").strip()
            return cookie, ua or DEFAULT_BROWSER_UA
        except Exception:
            return "", DEFAULT_BROWSER_UA

    def get_proxy_url(self) -> str:
        import json as _json
        import os as _os
        import time as _time

        now = _time.monotonic()
        if (now - self._proxy_cache_ts) < 15.0:
            return self._proxy_cache
        proxy = ""
        try:
            from core.path_utils import get_config_dir
            cfg = _os.path.join(get_config_dir(), "settings.json")
            if _os.path.isfile(cfg):
                with open(cfg, "r", encoding="utf-8") as fh:
                    proxy = str((_json.load(fh) or {}).get("proxy_url") or "").strip()
        except Exception:
            proxy = ""
        self._proxy_cache = proxy
        self._proxy_cache_ts = now
        return proxy

    def get(
        self,
        url: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        extra_headers: Optional[Dict[str, str]] = None,
        timeout: Optional[int] = None,
        cancel_event: Optional[threading.Event] = None,
        pace: bool = True,
        allow_redirects: bool = True,
    ) -> Optional[Any]:
        gov = self.governor()
        if gov is not None and pace:
            expired, _ = gov.is_auth_expired()
            if expired:
                return None
            if not gov.wait_for_api_slot(cancel_event=cancel_event):
                return None

        cookie, ua = self.get_auth_context()
        headers = dict(self._default_headers)
        headers["User-Agent"] = ua
        if cookie:
            headers["Cookie"] = cookie
        if extra_headers:
            headers.update(extra_headers)

        proxy = self.get_proxy_url()
        proxies = {"http": proxy, "https": proxy} if proxy else None
        host = urlparse(url).netloc.lower()
        t = timeout or self.timeout

        try:
            with self._lock:
                if gov is not None:
                    gov.record_request_sent(host)
                kwargs: Dict[str, Any] = {
                    "headers": headers,
                    "timeout": t,
                    "allow_redirects": allow_redirects,
                }
                if params:
                    kwargs["params"] = params
                if proxies:
                    kwargs["proxies"] = proxies
                resp = self._session.get(url, **kwargs)
        except Exception as e:
            logger.debug(f"[{self.display_name}] HTTP GET error ({url}): {e}", category="http")
            return None

        status = getattr(resp, "status_code", 0)
        if status == 401 and cookie and gov is not None:
            gov.trip_auth_expired(f"{self.display_name} session expired (HTTP 401) — please sign in again.")
        elif status == 429 and gov is not None:
            ra_raw = resp.headers.get("Retry-After") if hasattr(resp, "headers") else None
            ra_val = None
            if ra_raw:
                try:
                    ra_val = float(str(ra_raw).strip())
                except ValueError:
                    ra_val = None
            gov.on_429(host, retry_after_s=ra_val, active_streams=1)
        elif status in (200, 206) and gov is not None:
            gov.on_request_succeeded(host)
        return resp


@dataclass
class DirectBrowsePage:
    """Normalized paginated listing returned by direct providers for Browser & Select Posts."""
    items: List[Dict[str, Any]] = field(default_factory=list)
    total: int = 0
    has_more: bool = False
    next_cursor: str = ""
    error: str = ""
    auth_required: bool = False


class BaseDirectProvider(ABC):
    """
    Abstract plug-and-play contract for direct authenticated creator platforms.
    Implement this class and decorate with `@register_direct_provider` to plug a new
    direct platform into Quick Download, Select Posts, Browser, Auth, and Rate Guard.
    """

    provider_id: str = ""
    display_name: str = ""
    service_name: str = ""       # Canonical service name for shared Archive DB & folders (e.g. "patreon", "fanbox", "subscribestar")
    base_domain: str = ""
    login_url: str = ""
    required_cookie_names: Tuple[str, ...] = ()
    capture_domains: Tuple[str, ...] = ()
    accent_color: str = "#38BDF8"
    badge_icon: str = "🌐"
    browser_order: int = 200

    def is_logged_in(self) -> bool:
        try:
            from core.auth_manager import auth_manager
            return auth_manager.is_logged_in(self.provider_id)
        except Exception:
            return False

    @abstractmethod
    def parse_url(self, url: str) -> Optional[URLParseResult]:
        """Parse a direct platform creator or post URL, or return None if not owned by this provider."""
        ...

    @abstractmethod
    def validate_session(self, cookie: str = "", user_agent: str = "") -> Tuple[bool, str, Dict[str, Any]]:
        """Validate saved or candidate session cookies against the platform's account endpoint."""
        ...

    @abstractmethod
    def get_subscribed_creators(
        self,
        *,
        include_following: bool = True,
        cancel_event: Optional[threading.Event] = None,
    ) -> DirectBrowsePage:
        """Return the authenticated user's active paid memberships and/or followed creators."""
        ...

    @abstractmethod
    def search_creators(
        self,
        query: str = "",
        *,
        offset: int = 0,
        limit: int = 30,
        cancel_event: Optional[threading.Event] = None,
    ) -> DirectBrowsePage:
        """Publicly browse or search creators on this platform (works logged out and logged in)."""
        ...

    @abstractmethod
    def fetch_creator_profile(
        self,
        parsed: URLParseResult,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> Dict[str, Any]:
        """Return creator profile dict including canonical `id`, `name`, `avatar`, `viewer_relationship`, `viewer_tier_label`."""
        ...

    @abstractmethod
    def fetch_creator_posts(
        self,
        parsed: URLParseResult,
        *,
        page_start: int = 1,
        page_end: int = 999999,
        progress_callback: Optional[Callable] = None,
        cancel_event: Optional[threading.Event] = None,
        date_after: str = "",
        date_before: str = "",
        include_locked: bool = True,
    ) -> List[Dict[str, Any]]:
        """Return normalized post dicts with `access_state`, `is_locked`, `is_downloadable`, `access_label`, `access_tooltip`."""
        ...

    @abstractmethod
    def fetch_single_post(
        self,
        parsed: URLParseResult,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> Optional[Dict[str, Any]]:
        """Fetch a single normalized post dict including full unlocked media and access metadata."""
        ...

    def refresh_expiring_media_url(self, task: Any) -> Optional[str]:
        """Optional hook to lazily refresh expiring CDN/video URLs on HTTP 403."""
        return None

    def build_creator_url(self, creator_id: str, slug: str = "") -> str:
        return f"https://{self.base_domain}/{slug or creator_id}"

    def build_post_url(self, creator_id: str, post_id: str, slug: str = "") -> str:
        return f"https://{self.base_domain}/posts/{post_id}"

    def invalidate_caches(self) -> None:
        """Called when the user logs in or out so subscription/tier caches refresh cleanly."""
        return None
