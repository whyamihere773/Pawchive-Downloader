"""
Direct Platform Fetch & Access-Gate Enforcement Adapter.

Keeps `core/api_content_fetcher.py`, `core/api_listings_profile.py`, and
`bridge/app_bridge_mixins/download_fetch_mixin.py` slim while enforcing backend
download access gating:
  - Free / public posts are always downloadable (even logged out).
  - Unlocked posts are downloadable when the user is signed in with active access.
  - Locked posts are NEVER queued for download, and clear human-readable notices are
    emitted explaining how many posts were skipped and why.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.logger import logger
from core.parser import URLParseResult
from core.providers import is_direct_provider
from services.direct_providers.base import ACCESS_FREE, ACCESS_UNLOCKED
from services.direct_providers.registry import direct_provider_registry


def is_parsed_direct(parsed: Optional[URLParseResult]) -> bool:
    if parsed is None:
        return False
    if getattr(parsed, "is_direct_provider", False):
        return True
    return is_direct_provider(getattr(parsed, "provider", "") or getattr(parsed, "domain", ""))


def get_direct_provider_for_parsed(parsed: Optional[URLParseResult]):
    if parsed is None:
        return None
    pid = (getattr(parsed, "provider", "") or "").strip().lower()
    prov = direct_provider_registry.get(pid)
    if prov is not None:
        return prov
    raw = getattr(parsed, "raw_url", "") or getattr(parsed, "domain", "")
    return direct_provider_registry.get_for_url(raw)


def filter_downloadable_posts(
    posts: List[Dict[str, Any]],
    *,
    platform_name: str = "",
    is_logged_in: bool = False,
) -> Tuple[List[Dict[str, Any]], int, str]:
    """
    Enforces the backend access gate on direct-platform posts.
    Returns `(downloadable_posts, locked_count, notice_message)`.
    """
    downloadable: List[Dict[str, Any]] = []
    locked_count = 0
    higher_tier_count = 0

    for p in posts or []:
        if not isinstance(p, dict):
            continue
        is_locked = bool(p.get("is_locked", False))
        access_state = str(p.get("access_state") or "").strip().lower()
        if access_state and access_state not in (ACCESS_FREE, ACCESS_UNLOCKED):
            is_locked = True
        if is_locked:
            locked_count += 1
            if access_state == "locked_higher_tier":
                higher_tier_count += 1
            continue
        downloadable.append(p)

    notice = ""
    plat = platform_name or "this platform"
    if locked_count > 0:
        if not downloadable:
            if not is_logged_in:
                notice = (
                    f"No free posts available to download ({locked_count} supporter-only post(s) locked). "
                    f"Sign in to {plat} with an active subscription to download paid posts."
                )
            elif higher_tier_count > 0:
                notice = (
                    f"All {locked_count} post(s) require a higher {plat} tier than your current membership."
                )
            else:
                notice = (
                    f"No downloadable posts ({locked_count} locked — an active {plat} subscription is required)."
                )
        else:
            if not is_logged_in:
                notice = (
                    f"Queued {len(downloadable)} free post(s); skipped {locked_count} supporter-only post(s) "
                    f"(sign in to {plat} to access subscribed content)."
                )
            elif higher_tier_count > 0:
                notice = (
                    f"Queued {len(downloadable)} unlocked post(s); skipped {locked_count} post(s) "
                    f"requiring a higher {plat} tier."
                )
            else:
                notice = (
                    f"Queued {len(downloadable)} downloadable post(s); skipped {locked_count} locked post(s)."
                )

    return downloadable, locked_count, notice


def fetch_direct_profile(parsed: URLParseResult, cancel_event: Optional[threading.Event] = None) -> Dict[str, Any]:
    prov = get_direct_provider_for_parsed(parsed)
    if prov is None:
        return {}
    profile = prov.fetch_creator_profile(parsed, cancel_event=cancel_event) or {}
    # Sync canonical numeric creator ID back onto parsed so Archive DB & creator folders deduplicate with Pawchive
    canon_id = str(profile.get("id") or "").strip()
    if canon_id and (not parsed.user_id or not parsed.user_id.isdigit()):
        parsed.user_id = canon_id
    return profile


def fetch_direct_single_post(
    parsed: URLParseResult,
    *,
    enforce_access_gate: bool = False,
    cancel_event: Optional[threading.Event] = None,
) -> Optional[Dict[str, Any]]:
    prov = get_direct_provider_for_parsed(parsed)
    if prov is None:
        return None
    post = prov.fetch_single_post(parsed, cancel_event=cancel_event)
    if post is None:
        return None
    if enforce_access_gate and post.get("is_locked"):
        reason = post.get("access_tooltip") or post.get("access_label") or f"Post is locked on {prov.display_name}."
        logger.warning(f"🔒 Blocked locked direct post download: {reason}", category="auth")
        return None
    return post


def fetch_direct_user_posts(
    parsed: URLParseResult,
    *,
    page_start: int = 1,
    page_end: int = 999999,
    progress_callback: Optional[Callable] = None,
    cancel_event: Optional[threading.Event] = None,
    date_after: str = "",
    date_before: str = "",
    include_locked: bool = True,
    enforce_access_gate: bool = False,
) -> List[Dict[str, Any]]:
    prov = get_direct_provider_for_parsed(parsed)
    if prov is None:
        return []
    posts = prov.fetch_creator_posts(
        parsed,
        page_start=page_start,
        page_end=page_end,
        progress_callback=progress_callback,
        cancel_event=cancel_event,
        date_after=date_after,
        date_before=date_before,
        include_locked=include_locked,
    )
    if enforce_access_gate:
        allowed, locked_cnt, notice = filter_downloadable_posts(
            posts,
            platform_name=prov.display_name,
            is_logged_in=prov.is_logged_in(),
        )
        if notice:
            if not allowed:
                logger.warning(f"🔒 {notice}", category="auth")
            else:
                logger.info(f"🔒 {notice}", category="auth")
        return allowed
    return posts
