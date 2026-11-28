"""
Plug-and-Play Registry for Direct Authenticated Platforms.

New direct platforms only need to implement `BaseDirectProvider` and decorate the
class with `@register_direct_provider`.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Type

from core.parser import URLParseResult
from core.providers import provider_for_host
from services.direct_providers.base import BaseDirectProvider


class DirectProviderRegistry:
    """Central registry of direct authenticated creator platforms."""

    def __init__(self):
        self._providers: Dict[str, BaseDirectProvider] = {}

    def register(self, provider: BaseDirectProvider) -> BaseDirectProvider:
        pid = (provider.provider_id or "").strip().lower()
        if not pid:
            raise ValueError("Direct provider must define a non-empty provider_id.")
        self._providers[pid] = provider
        return provider

    def get(self, provider_id: str) -> Optional[BaseDirectProvider]:
        pid = (provider_id or "").strip().lower()
        return self._providers.get(pid)

    def get_for_url(self, url: str) -> Optional[BaseDirectProvider]:
        pid = provider_for_host(url)
        if pid and pid in self._providers:
            return self._providers[pid]
        for prov in self._providers.values():
            parsed = prov.parse_url(url)
            if parsed and parsed.is_valid:
                return prov
        return None

    def parse_url(self, url: str) -> Optional[URLParseResult]:
        if not url:
            return None
        pid = provider_for_host(url)
        if pid and pid in self._providers:
            res = self._providers[pid].parse_url(url)
            if res is not None:
                return res
        for prov in self._providers.values():
            res = prov.parse_url(url)
            if res is not None:
                return res
        return None

    def all_providers(self) -> List[BaseDirectProvider]:
        return sorted(self._providers.values(), key=lambda p: (p.browser_order, p.provider_id))

    def provider_ids(self) -> List[str]:
        return [p.provider_id for p in self.all_providers()]

    def invalidate_provider_caches(self, provider_id: str) -> None:
        prov = self.get(provider_id)
        if prov:
            prov.invalidate_caches()


direct_provider_registry = DirectProviderRegistry()


def register_direct_provider(cls: Type[BaseDirectProvider]) -> Type[BaseDirectProvider]:
    """Class decorator that instantiates and registers a direct provider."""
    direct_provider_registry.register(cls())
    return cls
