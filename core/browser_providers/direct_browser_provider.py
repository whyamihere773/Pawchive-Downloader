"""
Plug-and-Play Native Browser Adapter for Direct Authenticated Platforms.

Wraps every registered `BaseDirectProvider` (`patreon`, `fanbox`, `subscribestar`,
`subscribestar_adult`) as a first-class `BaseBrowserProvider` inside `browser_registry`:
- Supports "My Subscriptions" (`subscriptions`), "Following" (`following`), and
  "Discover / Search" (`discover`) views.
- Allows browsing all public creators & post previews even while logged out.
- Annotates every creator & post card with strict monochrome access metadata
  (`access_state`, `is_locked`, `is_downloadable`, `access_label`, `access_tooltip`,
  `viewer_relationship`, `viewer_tier_label`) so UI + Cart Dispatch enforce access gating.
"""

from __future__ import annotations

import html as html_lib
import inspect
import threading
from typing import Any, Callable, Dict, List, Optional

from core.browser_providers.direct_browser_cache import DirectBrowserPageCache
from core.browser_providers.dto import (
    BrowserPageResult,
    ProviderCapabilities,
    build_creator_card_dto,
    build_media_attachment_dto,
    build_post_card_dto,
)
from core.browser_providers.provider_contract import BaseBrowserProvider
from core.browser_providers.registry import browser_registry
from core.parser import URLParseResult
from services.direct_providers import BaseDirectProvider, DirectBrowsePage, direct_provider_registry


class DirectPlatformBrowserProvider(BaseBrowserProvider):
    """Generic BrowserView adapter backed by any `BaseDirectProvider`."""

    def __init__(self, direct_provider: BaseDirectProvider):
        super().__init__()
        self._dp = direct_provider
        self.provider_id = direct_provider.provider_id
        self.display_name = direct_provider.display_name
        self.base_domain = direct_provider.base_domain
        self.order = direct_provider.browser_order
        self._creator_meta: Dict[str, Dict[str, str]] = {}
        self._page_cache = DirectBrowserPageCache(ttl_seconds=300.0, max_pages=160, lookahead_pages=2)
        self._page_cache.set_thumbnail_prewarmer(self._prewarm_thumbnails)
        self._fetch_sig_params = set(inspect.signature(direct_provider.fetch_creator_posts).parameters.keys())

    @staticmethod
    def _prewarm_thumbnails(urls: List[str], provider_id: str) -> None:
        try:
            from bridge.thumbnail_provider import prewarm_remote_thumbnails
            prewarm_remote_thumbnails(urls, provider_id=provider_id)
        except Exception:
            pass

    def set_thumbnail_prewarmer(self, fn: Optional[Callable[[List[str], str], None]]) -> None:
        self._page_cache.set_thumbnail_prewarmer(fn)

    def is_enabled(self) -> bool:
        return bool(self.provider_id)

    def _browse_page_config(self) -> tuple[int, int]:
        """Return `(browser_page_size, upstream_pages_per_browser_page)` tuned per platform."""
        if "subscribestar" in self.provider_id:
            return 18, 3  # 3 x 6-post SubscribeStar pages = 18 cards per Browser page
        if self.provider_id == "fanbox":
            return 20, 2  # 2 x 10-post Fanbox pages = 20 cards per Browser page
        return 25, 1      # 1 x 25-post Patreon lightweight page

    def capabilities(self) -> ProviderCapabilities:
        page_sz, _ = self._browse_page_config()
        return ProviderCapabilities(
            supports_creator_search=True,
            supports_global_post_search=False,
            supports_creator_post_search=True,
            supports_tag_filter=False,
            supports_service_filter=True,
            supports_dms=False,
            supports_favorites=False,
            requires_cookie_auth=False,
            page_size=page_sz,
            services=(
                ("all", "My Creators"),
                ("subscriptions", "Paid Subscriptions"),
                ("following", "Following / Free"),
                ("discover", "Discover"),
            ),
            sort_options=(("popular", "Default"),),
            accent_color=self._dp.accent_color,
            badge_icon=self._dp.badge_icon,
        )

    def get_manifest_entry(self) -> Dict[str, Any]:
        entry = super().get_manifest_entry()
        entry["isDirectPlatform"] = True
        return entry

    def invalidate_favorite_cache(self) -> None:
        super().invalidate_favorite_cache()
        self._page_cache.invalidate()
        self._dp.invalidate_caches()

    def build_creator_url(self, service: str, creator_id: str) -> str:
        return self._dp.build_creator_url(creator_id)

    def build_post_url(self, service: str, creator_id: str, post_id: str) -> str:
        return self._dp.build_post_url(creator_id, post_id)

    def _to_creator_dto(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        cid = str(raw.get("creator_id") or raw.get("id") or raw.get("slug") or "").strip()
        camp_id = str(raw.get("campaign_id") or "").strip()
        slug = str(raw.get("slug") or cid).strip()
        name = str(raw.get("name") or slug or cid).strip()
        url = str(raw.get("url") or self._dp.build_creator_url(cid, slug))
        if cid:
            self._creator_meta[cid] = {"campaign_id": camp_id, "slug": slug, "url": url}
        dto = build_creator_card_dto(
            provider_id=self.provider_id,
            service=self._dp.service_name,
            creator_id=cid,
            name=name,
            url=url,
            avatar_url=str(raw.get("avatar_url") or raw.get("avatar") or ""),
            banner_url=str(raw.get("banner_url") or raw.get("banner") or ""),
            post_count=int(raw.get("post_count") or 0),
            is_favorited=bool(raw.get("is_favorited", False)),
        )
        dto["is_direct_platform"] = True
        dto["creator_slug"] = slug
        if camp_id:
            dto["campaign_id"] = camp_id
        dto["viewer_relationship"] = str(raw.get("viewer_relationship") or ("none" if self._dp.is_logged_in() else "logged_out"))
        dto["viewer_tier_label"] = str(raw.get("viewer_tier_label") or "")
        dto["can_download_creator"] = dto["viewer_relationship"] in ("subscribed", "following")
        return dto

    def _to_post_dto(self, raw: Dict[str, Any], creator_id: str, creator_name: str) -> Dict[str, Any]:
        pid = str(raw.get("id") or "").strip()
        cid = str(raw.get("user") or creator_id or "").strip()
        cname = str(raw.get("creator_name") or creator_name or cid).strip()
        is_locked = bool(raw.get("is_locked", False))

        media_list: List[Dict[str, Any]] = []
        if not is_locked:
            main_f = raw.get("file")
            if isinstance(main_f, dict) and (main_f.get("url") or main_f.get("path")):
                u = html_lib.unescape(str(main_f.get("url") or main_f.get("path")).strip())
                tu = html_lib.unescape(str(main_f.get("thumbnail") or "").strip())
                dto_m = build_media_attachment_dto(
                    name=str(main_f.get("name") or "file"),
                    url=u,
                    thumbnail_url=tu,
                    file_size=int(main_f.get("bytes") or main_f.get("size") or 0),
                )
                if not dto_m.get("thumbnail_url") and dto_m.get("media_type") == "image":
                    dto_m["thumbnail_url"] = u
                media_list.append(dto_m)
            for att in raw.get("attachments") or []:
                if isinstance(att, dict) and (att.get("url") or att.get("path")):
                    u = html_lib.unescape(str(att.get("url") or att.get("path")).strip())
                    tu = html_lib.unescape(str(att.get("thumbnail") or "").strip())
                    dto_a = build_media_attachment_dto(
                        name=str(att.get("name") or "attachment"),
                        url=u,
                        thumbnail_url=tu,
                        file_size=int(att.get("bytes") or att.get("size") or 0),
                    )
                    if not dto_a.get("thumbnail_url") and dto_a.get("media_type") == "image":
                        dto_a["thumbnail_url"] = u
                    media_list.append(dto_a)

        from core.browser_providers.dto import html_to_readable_text
        content_txt = html_to_readable_text(str(raw.get("content") or ""))
        thumb_u = html_lib.unescape(str(raw.get("thumbnail") or "").strip())
        dto = build_post_card_dto(
            provider_id=self.provider_id,
            service=self._dp.service_name,
            creator_id=cid,
            post_id=pid,
            creator_name=cname,
            title=str(raw.get("title") or f"Post {pid}"),
            url=str(raw.get("url") or self._dp.build_post_url(cid, pid, str(raw.get("creator_slug") or ""))),
            thumbnail_url=thumb_u,
            published_at=str(raw.get("published") or ""),
            content_snippet=content_txt,
            tags=list(raw.get("tags") or []),
            attachments=media_list,
        )
        dto["content_text"] = content_txt
        dto["is_direct_platform"] = True
        dto["creator_slug"] = str(raw.get("creator_slug") or "")
        dto["access_state"] = str(raw.get("access_state") or ("locked_login" if is_locked else "free"))
        dto["is_locked"] = is_locked
        dto["is_downloadable"] = not is_locked
        dto["access_label"] = str(raw.get("access_label") or ("Locked" if is_locked else ""))
        dto["access_tooltip"] = str(raw.get("access_tooltip") or "")
        dto["required_tier_name"] = str(raw.get("required_tier_name") or "")
        dto["required_tier_price"] = str(raw.get("required_tier_price") or "")
        dto["viewer_tier_label"] = str(raw.get("viewer_tier_label") or "")
        return dto

    def list_creators(
        self,
        query: str = "",
        service: str = "all",
        tag: str = "",
        sort: str = "popular",
        offset: int = 0,
        limit: int = 50,
        cancel_event: Optional[threading.Event] = None,
    ) -> BrowserPageResult:
        svc = (service or "all").strip().lower()
        q = (query or "").strip()

        # When searching by text, always search publicly across all creators
        if q or svc == "discover":
            page = self._dp.search_creators(q, offset=offset, limit=limit, cancel_event=cancel_event)
        elif svc in ("subscriptions", "favorites"):
            page = self._dp.get_subscribed_creators(include_following=False, cancel_event=cancel_event)
            if not page.items and not page.auth_required and not page.error:
                page.error = f"No active paid {self.display_name} subscriptions found. Switch to 'Following / Free' or 'Discover' to browse."
        elif svc == "following":
            page = self._dp.get_subscribed_creators(include_following=True, cancel_event=cancel_event)
            page.items = [it for it in page.items if it.get("viewer_relationship") == "following"]
            page.total = len(page.items)
            if not page.items and not page.auth_required and not page.error:
                page.error = f"No followed / free {self.display_name} creators found."
        else:
            # Default ("all" = My Creators): strictly show ONLY user's subscribed & followed/free creators (never Discover!)
            if self._dp.is_logged_in():
                page = self._dp.get_subscribed_creators(include_following=True, cancel_event=cancel_event)
                if not page.items and not page.auth_required and not page.error:
                    page.error = (
                        f"No subscribed or followed {self.display_name} creators found. "
                        "Switch to 'Discover' to browse public creators."
                    )
            else:
                page = DirectBrowsePage(
                    items=[],
                    total=0,
                    has_more=False,
                    auth_required=True,
                    error=f"Sign in to {self.display_name} to view your subscribed & followed creators, or switch to 'Discover'.",
                )

        dtos = [self._to_creator_dto(it) for it in page.items]
        return BrowserPageResult(
            items=dtos,
            total=page.total,
            offset=offset,
            page_size=limit,
            has_more=page.has_more,
            error=page.error,
            auth_required=page.auth_required,
        )

    def list_creator_posts(
        self,
        service: str,
        creator_id: str,
        creator_name: str = "",
        query: str = "",
        offset: int = 0,
        limit: int = 25,
        cancel_event: Optional[threading.Event] = None,
    ) -> BrowserPageResult:
        cfg_page_sz, sub_pages = self._browse_page_config()
        page_sz = max(1, int(limit or cfg_page_sz))
        page_idx = max(1, (int(offset or 0) // page_sz) + 1)
        meta = self._creator_meta.get(str(creator_id), {})
        slug = meta.get("slug") or str(creator_id)
        camp_id = meta.get("campaign_id") or ""
        extra: Dict[str, Any] = {"slug": slug}
        if camp_id:
            extra["campaign_id"] = camp_id
        parsed = URLParseResult(
            domain=self.base_domain,
            service=self._dp.service_name,
            user_id=str(creator_id),
            raw_url=meta.get("url") or self._dp.build_creator_url(str(creator_id), slug),
            is_valid=True,
            provider=self.provider_id,
            extra_data=extra,
        )
        q_low = (query or "").strip().lower()

        def _fetch_page(target_page: int, *, use_cancel: bool = False) -> BrowserPageResult:
            total_holder = [0]

            def _on_prog(_pg: int, _cnt: int, tot: Optional[int] = None) -> None:
                if isinstance(tot, int) and tot > 0:
                    total_holder[0] = tot

            up_start = (target_page - 1) * sub_pages + 1
            up_end = target_page * sub_pages
            fetch_kwargs: Dict[str, Any] = {
                "page_start": up_start,
                "page_end": up_end,
                "progress_callback": _on_prog,
                "cancel_event": cancel_event if use_cancel else None,
                "include_locked": True,
            }
            if "hydrate_bodies" in self._fetch_sig_params:
                fetch_kwargs["hydrate_bodies"] = False
            if "lightweight" in self._fetch_sig_params:
                fetch_kwargs["lightweight"] = True
            raw_posts = self._dp.fetch_creator_posts(parsed, **fetch_kwargs)
            dtos = []
            for rp in raw_posts:
                dto = self._to_post_dto(rp, creator_id=str(creator_id), creator_name=creator_name)
                if q_low and q_low not in dto["title"].lower() and q_low not in dto["content_text"].lower():
                    continue
                dtos.append(dto)
            page_off = (target_page - 1) * page_sz
            min_full_page = max(5, page_sz - 4)
            has_more = len(raw_posts) >= min_full_page
            reported_total = total_holder[0]
            total = reported_total if (reported_total > 0 and not q_low) else (page_off + len(dtos) + (page_sz if has_more else 0))
            return BrowserPageResult(
                items=dtos,
                total=max(total, page_off + len(dtos)),
                offset=page_off,
                page_size=page_sz,
                has_more=has_more,
            )

        return self._page_cache.get_or_fetch(
            provider_id=self.provider_id,
            creator_id=str(creator_id),
            query=q_low,
            page_size=page_sz,
            page_idx=page_idx,
            fetcher=lambda p: _fetch_page(p, use_cancel=(p == page_idx)),
            cancel_event=cancel_event,
            schedule_prefetch=True,
        )

    def get_post_detail(
        self,
        service: str,
        creator_id: str,
        post_id: str,
        creator_name: str = "",
        cancel_event: Optional[threading.Event] = None,
    ) -> Optional[Dict[str, Any]]:
        meta = self._creator_meta.get(str(creator_id), {})
        slug = meta.get("slug") or str(creator_id)
        extra: Dict[str, Any] = {"slug": slug}
        if meta.get("campaign_id"):
            extra["campaign_id"] = meta["campaign_id"]
        parsed = URLParseResult(
            domain=self.base_domain,
            service=self._dp.service_name,
            user_id=str(creator_id),
            post_id=str(post_id),
            raw_url=self._dp.build_post_url(str(creator_id), str(post_id), slug),
            is_valid=True,
            provider=self.provider_id,
            extra_data=extra,
        )
        raw = self._dp.fetch_single_post(parsed, cancel_event=cancel_event)
        if not raw or not str(raw.get("id") or "").strip():
            return None
        dto = self._to_post_dto(raw, creator_id=str(creator_id), creator_name=creator_name)
        dto["content_full"] = dto.get("content_text") or dto.get("content_snippet") or ""
        return dto


def register_direct_browser_providers() -> None:
    """Register a `DirectPlatformBrowserProvider` for every registered direct provider."""
    for dp in direct_provider_registry.all_providers():
        if browser_registry.get_provider(dp.provider_id) is None:
            browser_registry.register(DirectPlatformBrowserProvider(dp))


register_direct_browser_providers()
