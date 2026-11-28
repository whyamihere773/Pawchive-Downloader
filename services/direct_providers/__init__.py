"""
Direct Authenticated Creator Platforms Package.

Importing this package registers all built-in direct providers (`fanbox`, `patreon`,
`subscribestar`, `subscribestar_adult`) with `direct_provider_registry`.
"""

from services.direct_providers.base import (
    ACCESS_FREE,
    ACCESS_LOCKED_HIGHER_TIER,
    ACCESS_LOCKED_LOGIN,
    ACCESS_LOCKED_NOT_SUBSCRIBED,
    ACCESS_UNLOCKED,
    BaseDirectProvider,
    DirectAccessInfo,
    DirectBrowsePage,
    DirectHttpClient,
    make_access_info,
)
from services.direct_providers.registry import (
    DirectProviderRegistry,
    direct_provider_registry,
    register_direct_provider,
)


def load_builtin_direct_providers() -> None:
    """Import built-in direct provider modules (idempotent)."""
    for mod_name in (
        "services.direct_providers.fanbox_client",
        "services.direct_providers.patreon_client",
        "services.direct_providers.subscribestar_client",
    ):
        try:
            __import__(mod_name)
        except ImportError:
            pass


load_builtin_direct_providers()

__all__ = [
    "ACCESS_FREE",
    "ACCESS_UNLOCKED",
    "ACCESS_LOCKED_LOGIN",
    "ACCESS_LOCKED_NOT_SUBSCRIBED",
    "ACCESS_LOCKED_HIGHER_TIER",
    "DirectAccessInfo",
    "DirectBrowsePage",
    "DirectHttpClient",
    "BaseDirectProvider",
    "DirectProviderRegistry",
    "direct_provider_registry",
    "register_direct_provider",
    "load_builtin_direct_providers",
]
