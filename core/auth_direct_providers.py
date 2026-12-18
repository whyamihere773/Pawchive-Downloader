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
    "gofile": {
        "id": "gofile",
        "name": "Gofile",
        "domain": "gofile.io",
        "mirror_domains": ["gofile.io"],
        "cookie_domains": ["gofile.io"],
        "icon": "📁",
        "category": "Cloud Storage",
        "auth_type": "token",
        "auth_hooks": "services.cloud_providers.gofile_auth",
        "login_flow": "email_link",
        "supports_credentials_login": True,
        "supports_mfa": False,
        "supports_web_login": False,
        "supports_browser_import": True,
        "supports_manual_cookie": True,
        "supports_test_connection": True,
        "validate_on_save": True,
        "manual_button": "Paste Token",
        "manual_label": "API Token or Login Link",
        "manual_placeholder": "Paste your API token (gofile.io/myprofile) or the login link from Gofile's email...",
        "login_user_placeholder": "Gofile account email...",
        "login_secret_placeholder": "Login link or API token from the email...",
        "login_send_label": "Send Login Link",
        "fields": [
            {
                "key": "token",
                "label": "API Token",
                "placeholder": "32-character Gofile account token...",
                "is_secret": True,
            },
        ],
        "features": [
            "Whole folders with every subfolder, rebuilt exactly",
            "Premium: fast official listings & one-file folder ZIPs",
            "Password-protected folders & resumable downloads",
        ],
        "options": [
            {
                "key": "premium_zip",
                "label": "Premium: download whole folders as one ZIP",
                "tip": "Gofile builds the ZIP for you and Pawchive unpacks it in place. Used only when the whole folder is wanted — with filters on, or when some files are already downloaded, files are fetched one by one instead.",
                "default": True,
                "requires_tier": "premium",
            },
        ],
        "help_tip": "Gofile accounts have no password: enter your email to get a login link, then paste that link (or your API token from gofile.io/myprofile). 1-Click Import works if you're signed in to gofile.io in your browser. Without an account, downloads use a guest account.",
    },
    "gdrive": {
        "id": "gdrive",
        "name": "Google Drive",
        "domain": "drive.google.com",
        "mirror_domains": ["drive.google.com", "docs.google.com", "drive.usercontent.google.com"],
        "cookie_domains": ["google.com"],
        "icon": "🟢",
        "category": "Cloud Storage",
        "auth_type": "cookie",
        "auth_hooks": "services.cloud_providers.gdrive_auth",
        "supports_credentials_login": False,
        "supports_mfa": False,
        "supports_web_login": False,
        "supports_browser_import": True,
        "supports_manual_cookie": True,
        "supports_test_connection": True,
        "validate_on_save": True,
        "manual_label": "Google Cookies",
        "manual_placeholder": "Paste the Cookie header from a signed-in drive.google.com tab...",
        "fields": [],
        "features": [
            "Public files and folders work without an account",
            "Signed in: files shared only with your Google account",
            "Download-quota waits resume by themselves",
        ],
        "help_tip": "Public Google Drive links need no account. To download files shared only with you, sign in to Google in your browser and use 1-Click Import. Google's per-file download quota can't be lifted by an account: those files wait and resume by themselves.",
    },
    "pixeldrain": {
        "id": "pixeldrain",
        "name": "Pixeldrain",
        "domain": "pixeldrain.com",
        "mirror_domains": ["pixeldrain.com", "pixeldrain.net"],
        "cookie_domains": ["pixeldrain.com"],
        "icon": "💧",
        "category": "Cloud Storage",
        "auth_type": "token",
        "auth_hooks": "services.cloud_providers.pixeldrain_auth",
        "supports_credentials_login": True,
        "supports_mfa": True,
        "supports_web_login": False,
        "supports_browser_import": True,
        "supports_manual_cookie": True,
        "supports_test_connection": True,
        "validate_on_save": True,
        "manual_button": "Paste API Key",
        "manual_label": "API Key",
        "manual_placeholder": "Paste an API key from pixeldrain.com/user/api_keys...",
        "login_user_placeholder": "Pixeldrain user name or e-mail...",
        "login_secret_placeholder": "Password (or the login link from Pixeldrain's e-mail)...",
        "fields": [
            {
                "key": "token",
                "label": "API Key",
                "placeholder": "Pixeldrain API key...",
                "is_secret": True,
            },
        ],
        "features": [
            "Files, lists and shared folders, rebuilt exactly",
            "Free daily limits watched: links wait and resume by themselves",
            "Premium: no free limits, more downloads at once",
        ],
        "help_tip": "Sign in with your Pixeldrain user name and password (plus your 2FA code if you use one), or paste an API key from pixeldrain.com/user/api_keys. Without an account, downloads use Pixeldrain's free daily limits; when they run out, links wait and resume by themselves.",
    },
}


def auth_hooks_for(provider_id: str):
    """The sign-in hook module of a provider whose spec names one (`auth_hooks`), or None.

    A hook module may define `login(manager, username, password, mfa_code)`, `validate(manager)`
    and `normalize_credentials(creds)`; AuthManager calls whichever exist.
    """
    spec = CLOUD_AUTH_PROVIDERS.get((provider_id or "").strip().lower()) or {}
    module_path = spec.get("auth_hooks")
    if not module_path:
        return None
    try:
        import importlib
        return importlib.import_module(module_path)
    except Exception:
        return None


def extra_summary_fields(meta: Dict[str, Any], p_data: Dict[str, Any], logged_in: bool,
                         option_values: Dict[str, Any]) -> Dict[str, Any]:
    """Optional per-provider UI fields for the Accounts card (labels, login flow, account options)."""
    out: Dict[str, Any] = {
        key: meta[key] for key in (
            "login_flow", "manual_button", "manual_label", "manual_placeholder",
            "login_user_placeholder", "login_secret_placeholder", "login_send_label",
        ) if meta.get(key)
    }
    tier = str(p_data.get("tier") or "")
    out["options"] = [
        {
            "key": opt["key"],
            "label": opt.get("label", opt["key"]),
            "tip": opt.get("tip", ""),
            "value": bool(option_values.get(opt["key"], opt.get("default", False))),
            "available": logged_in and (not opt.get("requires_tier") or opt.get("requires_tier") == tier),
        }
        for opt in meta.get("options") or []
    ]
    return out


def cookie_domains_for_provider(provider_id: str) -> List[str]:
    """Return domain filters for scoped browser cookie extraction."""
    pid = (provider_id or "").strip().lower()
    spec = DIRECT_AUTH_PROVIDERS.get(pid) or CLOUD_AUTH_PROVIDERS.get(pid)
    if spec and (spec.get("cookie_domains") or pid in DIRECT_AUTH_PROVIDERS):
        return list(spec.get("cookie_domains") or [spec["domain"]])
    fallback_map = {
        "pawchive": ["pawchive.pw"],
        "cumst": ["cum.st"],
        "kemono": ["kemono"],
        "coomer": ["coomer"],
    }
    return fallback_map.get(pid, [])
