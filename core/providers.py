"""
Which archive site a link or file server belongs to, which sites are switched off, and which
login cookie may be sent where.

Kemono and Coomer are currently in limbo (mostly not working), so they are switched off: their
code is kept, and removing an entry from DISABLED_PROVIDERS turns a site back on.
"""

import threading
from typing import Dict, Optional
from urllib.parse import urlparse

KEMONO = "kemono"
COOMER = "coomer"
PAWCHIVE = "pawchive"
CUMST = "cumst"
COOMERFANS = "coomerfans"

# Direct authenticated creator platforms (user logs into their own account)
PATREON = "patreon"
FANBOX = "fanbox"
SUBSCRIBESTAR = "subscribestar"
SUBSCRIBESTAR_ADULT = "subscribestar_adult"

ARCHIVE_PROVIDERS = (KEMONO, COOMER, PAWCHIVE, CUMST, COOMERFANS)
DIRECT_PROVIDERS = (PATREON, FANBOX, SUBSCRIBESTAR, SUBSCRIBESTAR_ADULT)
ALL_PROVIDERS = ARCHIVE_PROVIDERS + DIRECT_PROVIDERS

PROVIDER_NAMES = {
    KEMONO: "Kemono",
    COOMER: "Coomer",
    PAWCHIVE: "Pawchive",
    CUMST: "cum.st",
    COOMERFANS: "Coomer Fans",
    PATREON: "Patreon",
    FANBOX: "Pixiv Fanbox",
    SUBSCRIBESTAR: "SubscribeStar",
    SUBSCRIBESTAR_ADULT: "SubscribeStar Adult",
}

# Sites that are switched off, with where to go instead.
DISABLED_PROVIDERS: Dict[str, Dict[str, str]] = {
    KEMONO: {
        "alternative": PAWCHIVE,
        "message": "Kemono isn't working reliably right now, so it's turned off in Pawchive Downloader. "
                   "Pawchive (pawchive.pw) has the same creators and posts — open the same link on "
                   "pawchive.pw instead.",
    },
    COOMER: {
        "alternative": CUMST,
        "message": "Coomer isn't working reliably right now, so it's turned off in Pawchive Downloader. "
                   "Use cum.st instead: it hosts the same kind of creators (OnlyFans, Fansly, CandFans…).",
    },
}


def _host(url_or_host: str) -> str:
    s = (url_or_host or "").strip().lower()
    if "://" in s:
        s = urlparse(s).netloc
    return s.split("@")[-1].split(":")[0].strip(".")


def provider_for_host(url_or_host: str) -> str:
    """Return canonical provider ID for any archive or direct platform page/API/CDN host, else ''."""
    h = _host(url_or_host)
    if not h:
        return ""
    labels = h.split(".")
    if "coomerfans" in labels or h == "coomerfans.com" or h.endswith(".coomerfans.com"):
        return COOMERFANS
    if "kemono" in labels:
        return KEMONO
    if "coomer" in labels:
        return COOMER
    if h == "pawchive.pw" or h.endswith(".pawchive.pw"):
        return PAWCHIVE
    if h == "cum.st" or h.endswith(".cum.st"):
        return CUMST
    if h == "patreon.com" or h.endswith(".patreon.com") or h == "patreonusercontent.com" or h.endswith(".patreonusercontent.com"):
        return PATREON
    if h == "fanbox.cc" or h.endswith(".fanbox.cc"):
        return FANBOX
    if h == "subscribestar.adult" or h.endswith(".subscribestar.adult"):
        return SUBSCRIBESTAR_ADULT
    if h == "subscribestar.com" or h.endswith(".subscribestar.com"):
        return SUBSCRIBESTAR
    return ""


def is_direct_provider(provider_or_url: str) -> bool:
    p = (provider_or_url or "").strip().lower()
    if p in DIRECT_PROVIDERS:
        return True
    return provider_for_host(p) in DIRECT_PROVIDERS


def is_disabled(provider_or_url: str) -> bool:
    p = provider_or_url if provider_or_url in ALL_PROVIDERS else provider_for_host(provider_or_url)
    return p in DISABLED_PROVIDERS


def enabled_browser_providers() -> tuple:
    """Returns all registered archive providers that are currently enabled (not in DISABLED_PROVIDERS)."""
    return tuple(p for p in ARCHIVE_PROVIDERS if p not in DISABLED_PROVIDERS)


def disabled_message(provider_or_url: str) -> str:
    p = provider_or_url if provider_or_url in ARCHIVE_PROVIDERS else provider_for_host(provider_or_url)
    return DISABLED_PROVIDERS.get(p, {}).get("message", "")


def alternative_url(url: str) -> str:
    """The same link on the site that replaces a switched-off one, when the links match 1:1.

    Pawchive uses Kemono's service / creator / post IDs, so a Kemono link maps directly. Coomer and
    cum.st don't share link formats, so no automatic replacement is offered for Coomer.
    """
    if provider_for_host(url) != KEMONO:
        return ""
    parsed = urlparse(url if "://" in url else "https://" + url)
    path = parsed.path or "/"
    query = f"?{parsed.query}" if parsed.query else ""
    return f"https://pawchive.pw{path}{query}"


_RUNTIME_COOKIES_LOCK = threading.Lock()
_RUNTIME_COOKIES: Dict[str, Dict[str, str]] = {}
_RUNTIME_USER_AGENTS: Dict[str, str] = {}


def set_runtime_user_agent(provider: str, user_agent: str) -> None:
    """Store in-memory matched User-Agent for a provider (e.g. after in-app verification)."""
    pid = (provider or "").strip().lower()
    ua = (user_agent or "").strip()
    if not pid or not ua:
        return
    with _RUNTIME_COOKIES_LOCK:
        _RUNTIME_USER_AGENTS[pid] = ua


def get_runtime_user_agent(provider: str) -> str:
    pid = (provider or "").strip().lower()
    if not pid:
        return ""
    with _RUNTIME_COOKIES_LOCK:
        return _RUNTIME_USER_AGENTS.get(pid, "")


def set_runtime_cookies(provider: str, cookies: Dict[str, str]) -> bool:
    """Store in-memory runtime session cookies for a provider (shared with thumbnails/media/downloader).

    Returns True if any cookie value was added or changed.
    """
    pid = (provider or "").strip().lower()
    if not pid or not cookies:
        return False
    changed = False
    with _RUNTIME_COOKIES_LOCK:
        bucket = _RUNTIME_COOKIES.setdefault(pid, {})
        for k, v in cookies.items():
            ck = str(k or "").strip()
            cv = str(v or "").strip()
            if not ck or not cv:
                continue
            if bucket.get(ck) != cv:
                bucket[ck] = cv
                changed = True
    if changed:
        try:
            from bridge.thumbnail_provider import clear_remote_thumb_negative_cache
            clear_remote_thumb_negative_cache()
        except Exception:
            pass
    return changed


def get_runtime_cookies(provider: str) -> Dict[str, str]:
    """Return a shallow copy of in-memory runtime session cookies for a provider."""
    pid = (provider or "").strip().lower()
    if not pid:
        return {}
    with _RUNTIME_COOKIES_LOCK:
        return dict(_RUNTIME_COOKIES.get(pid, {}))


def get_runtime_cookie_header(provider: str) -> str:
    """Format in-memory runtime session cookies for a provider as a Cookie header string."""
    cookies = get_runtime_cookies(provider)
    if not cookies:
        return ""
    return "; ".join(f"{k}={v}" for k, v in cookies.items())


def clear_runtime_cookies(provider: str) -> None:
    pid = (provider or "").strip().lower()
    if not pid:
        return
    with _RUNTIME_COOKIES_LOCK:
        _RUNTIME_COOKIES.pop(pid, None)


def _merge_cookie_strings(base_cookie: str, runtime_cookies: Dict[str, str]) -> str:
    merged: Dict[str, str] = {}
    for item in (base_cookie or "").split(";"):
        if "=" in item:
            k, v = item.strip().split("=", 1)
            k = k.strip()
            if k:
                merged[k] = v.strip()
    for k, v in (runtime_cookies or {}).items():
        if k and v:
            merged[k] = v
    return "; ".join(f"{k}={v}" for k, v in merged.items())


def cookie_for_url(url: str, general_cookie: str = "") -> str:
    """The login cookie that may be sent to this URL — only to the site it belongs to.

    An account cookie saved for a site (Settings → Accounts) is used for that site only. The general
    cookie from Settings → Network is used for the archive sites that have no account cookie of their
    own. Direct platforms (Patreon, Fanbox, SubscribeStar) and CoomerFans NEVER fall back to the
    general archive cookie. Runtime session cookies acquired during browsing (e.g. CoomerFans) are
    merged automatically so thumbnails, previews, and downloads share the active session.
    """
    provider = provider_for_host(url)
    if not provider or provider in DISABLED_PROVIDERS:
        return ""
    try:
        from core.auth_manager import auth_manager
        account_cookie = auth_manager.get_credential(provider, "cookie")
    except Exception:
        account_cookie = ""
    if provider in DIRECT_PROVIDERS:
        return (account_cookie or "").strip()
    runtime = get_runtime_cookies(provider)
    if provider == COOMERFANS:
        return _merge_cookie_strings((account_cookie or "").strip(), runtime)
    base = normalize_cookie(account_cookie or general_cookie)
    return _merge_cookie_strings(base, runtime) if runtime else base


def user_agent_for_url(url: str) -> str:
    """Return the matched User-Agent saved during direct-platform login or CoomerFans verification, if any."""
    provider = provider_for_host(url)
    if provider not in DIRECT_PROVIDERS and provider != COOMERFANS:
        return ""
    rt_ua = get_runtime_user_agent(provider)
    if rt_ua:
        return rt_ua
    try:
        from core.auth_manager import auth_manager
        return (auth_manager.get_credential(provider, "user_agent") or "").strip()
    except Exception:
        return ""


def normalize_cookie(value: Optional[str]) -> str:
    """A bare JWT / session value becomes 'session=<value>'."""
    c = (value or "").strip()
    if not c:
        return ""
    if c.startswith("eyJ") and "session=" not in c:
        return f"session={c}"
    if "=" not in c:
        return f"session={c}"
    return c
