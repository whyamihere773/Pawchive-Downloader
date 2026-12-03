"""
Direct Authenticated Platform Definitions for AuthManager (`SUPPORTED_PROVIDERS`).

Separated from `core/auth_manager.py` to keep `auth_manager.py` well under 1,000 lines
and make adding new direct platforms plug-and-play (AGENTS.md Rules 1 & 5).
"""

from __future__ import annotations

from typing import Any, Dict, List

DIRECT_AUTH_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "patreon": {
        "id": "patreon",
        "name": "Patreon",
        "domain": "patreon.com",
        "mirror_domains": ["patreon.com", "www.patreon.com"],
        "cookie_domains": ["patreon.com"],
        "icon": "🎨",
        "category": "Direct Platform",
        "auth_type": "cookie",
        "supports_credentials_login": False,
        "supports_web_login": True,
        "supports_browser_import": True,
        "supports_test_connection": True,
        "fields": [
            {
                "key": "cookie",
                "label": "Session Cookie (session_id)",
                "placeholder": "session_id=... (or paste full Cookie header)",
                "is_secret": True,
            }
        ],
        "features": [
            "Browse your subscribed & followed creators",
            "Download unlocked posts, inline images & videos",
            "Automatic tier-lock detection & shared deduplication",
        ],
        "help_tip": "Sign in with the in-app Patreon window (handles 2FA & verification) or use 1-Click Browser Import.",
    },
    "fanbox": {
        "id": "fanbox",
        "name": "Pixiv Fanbox",
        "domain": "fanbox.cc",
        "mirror_domains": ["fanbox.cc", "www.fanbox.cc", "api.fanbox.cc"],
        "cookie_domains": ["fanbox.cc"],
        "icon": "📦",
        "category": "Direct Platform",
        "auth_type": "cookie",
        "supports_credentials_login": False,
        "supports_web_login": True,
        "supports_browser_import": True,
        "supports_test_connection": True,
        "fields": [
            {
                "key": "cookie",
                "label": "Session Cookie (FANBOXSESSID)",
                "placeholder": "FANBOXSESSID=...",
                "is_secret": True,
            }
        ],
        "features": [
            "Browse your supporting & followed Fanbox creators",
            "Download unlocked images, article blocks & ZIP files",
            "Exact yen plan comparison for higher-tier posts",
        ],
        "help_tip": "Sign in with the in-app Fanbox window (via Pixiv) or use 1-Click Browser Import.",
    },
    "subscribestar": {
        "id": "subscribestar",
        "name": "SubscribeStar",
        "domain": "subscribestar.com",
        "mirror_domains": ["subscribestar.com", "www.subscribestar.com"],
        "cookie_domains": ["subscribestar.com"],
        "icon": "⭐",
        "category": "Direct Platform",
        "auth_type": "cookie",
        "supports_credentials_login": False,
        "supports_web_login": True,
        "supports_browser_import": True,
        "supports_test_connection": True,
        "fields": [
            {
                "key": "cookie",
                "label": "Session Cookie (_subscribestar_session)",
                "placeholder": "_subscribestar_session=...",
                "is_secret": True,
            }
        ],
        "features": [
            "Browse your active subscribestar.com subscriptions",
            "Download unlocked galleries, videos & attachments",
            "Separate session from SubscribeStar Adult",
        ],
        "help_tip": "Sign in with the in-app SubscribeStar window or use 1-Click Browser Import.",
    },
    "subscribestar_adult": {
        "id": "subscribestar_adult",
        "name": "SubscribeStar Adult",
        "domain": "subscribestar.adult",
        "mirror_domains": ["subscribestar.adult", "www.subscribestar.adult"],
        "cookie_domains": ["subscribestar.adult"],
        "icon": "🌟",
        "category": "Direct Platform",
        "auth_type": "cookie",
        "supports_credentials_login": False,
        "supports_web_login": True,
        "supports_browser_import": True,
        "supports_test_connection": True,
        "fields": [
            {
                "key": "cookie",
                "label": "Session Cookie (_subscribestar_session)",
                "placeholder": "_subscribestar_session=...",
                "is_secret": True,
            }
        ],
        "features": [
            "Browse your active subscribestar.adult subscriptions",
            "Download unlocked galleries, videos & attachments",
            "Separate session from subscribestar.com",
        ],
        "help_tip": "Sign in with the in-app SubscribeStar Adult window or use 1-Click Browser Import.",
    },
}

CLOUD_AUTH_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "mega": {
        "id": "mega",
        "name": "MEGA.nz",
        "domain": "mega.nz",
        "mirror_domains": ["mega.nz", "mega.co.nz", "mega.io"],
        "icon": "☁️",
        "category": "Cloud Storage",
        "auth_type": "account",
        "supports_credentials_login": True,
        "supports_mfa": True,
        "supports_web_login": True,
        "supports_browser_import": False,
        "supports_manual_cookie": False,
        "supports_test_connection": True,
        "fields": [
            {
                "key": "username",
                "label": "MEGA Email",
                "placeholder": "MEGA.nz account email...",
                "is_secret": False,
            },
            {
                "key": "password",
                "label": "Password",
                "placeholder": "MEGA.nz password...",
                "is_secret": True,
            },
        ],
        "features": [
            "In-app MEGA.nz Sign-In window (handles 2FA & security verification)",
            "Higher transfer quotas for file & folder downloads",
            "Authenticated HTTPS streaming AES-CTR decryption",
        ],
        "help_tip": "Click 'Sign In' to log in via the official in-app MEGA.nz window (recommended — handles 2FA & MEGA's anti-bot verification automatically). Only your encrypted session token is stored in the DPAPI vault.",
    },
}


def cookie_domains_for_provider(provider_id: str) -> List[str]:
    """Return domain filters for scoped browser cookie extraction."""
    pid = (provider_id or "").strip().lower()
    spec = DIRECT_AUTH_PROVIDERS.get(pid)
    if spec:
        return list(spec.get("cookie_domains") or [spec["domain"]])
    fallback_map = {
        "pawchive": ["pawchive.pw"],
        "cumst": ["cum.st"],
        "kemono": ["kemono"],
        "coomer": ["coomer"],
    }
    return fallback_map.get(pid, [])
