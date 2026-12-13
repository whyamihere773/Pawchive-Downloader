"""Creator Profile Helpers & Local Actor Registry (Issue #58).

Provides:
- Social link normalization & platform icon detection (X/Twitter, Instagram, TikTok, etc.)
- Secondary/fallback creator source URL parsing & validation (cum.st, coomerfans.com, pawchive.pw, etc.)
- Persistent local `ActorRegistry` (`actors.json`) mapping actors/performers to custom photos,
  aliases, social links, notes, and cross-creator aggregations across the Watchlist.
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from core.atomic_io import atomic_write_json
from core.logger import logger
from core.path_translation import localize_path

_SOCIAL_PLATFORMS = (
    (("x.com", "twitter.com"), "x", "X / Twitter", "𝕏"),
    (("instagram.com", "instagr.am"), "instagram", "Instagram", "📷"),
    (("tiktok.com",), "tiktok", "TikTok", "🎵"),
    (("onlyfans.com",), "onlyfans", "OnlyFans", "💎"),
    (("fansly.com",), "fansly", "Fansly", "💙"),
    (("patreon.com",), "patreon", "Patreon", "🎨"),
    (("reddit.com",), "reddit", "Reddit", "👽"),
    (("youtube.com", "youtu.be"), "youtube", "YouTube", "▶️"),
    (("linktr.ee", "beacons.ai", "allmylinks.com", "linkin.bio", "carrd.co"), "linkhub", "Links", "🔗"),
    (("twitch.tv",), "twitch", "Twitch", "🎮"),
    (("bsky.app",), "bluesky", "Bluesky", "🦋"),
    (("fanbox.cc",), "fanbox", "Fanbox", "📦"),
    (("fantia.jp",), "fantia", "Fantia", "🌸"),
    (("t.me", "telegram.me"), "telegram", "Telegram", "✈️"),
)

_PROVIDER_LABELS = {
    "cum.st": "cum.st",
    "coomerfans.com": "CoomerFans",
    "pawchive.pw": "Pawchive",
    "kemono.cr": "Kemono",
    "kemono.su": "Kemono",
    "coomer.st": "Coomer",
    "coomer.su": "Coomer",
    "patreon.com": "Patreon",
    "fanbox.cc": "Fanbox",
    "subscribestar.adult": "SubscribeStar",
}


def normalize_social_link(raw: Any) -> Optional[Dict[str, str]]:
    """Normalize a social link string or dict into `{platform, label, icon, url}`."""
    if isinstance(raw, dict):
        url = str(raw.get("url") or "").strip()
        custom_label = str(raw.get("label") or "").strip()
    else:
        url = str(raw or "").strip()
        custom_label = ""
    if not url:
        return None
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url.lstrip("/")

    try:
        parsed = urlparse(url)
        host = (parsed.netloc or "").lower().split(":", 1)[0]
        if host.startswith("www."):
            host = host[4:]
        if not host or "." not in host:
            return None
    except Exception:
        return None

    platform = "website"
    label = host
    icon = "🌐"
    for hosts, p_id, p_label, p_icon in _SOCIAL_PLATFORMS:
        if any(host == h or host.endswith("." + h) for h in hosts):
            platform = p_id
            label = p_label
            icon = p_icon
            break

    return {
        "platform": platform,
        "label": custom_label or label,
        "icon": icon,
        "url": url,
    }


def normalize_social_links(items: Any) -> List[Dict[str, str]]:
    """Deduplicate and normalize a list of social link dicts or URLs."""
    if not isinstance(items, list):
        return []
    out: List[Dict[str, str]] = []
    seen = set()
    for it in items:
        norm = normalize_social_link(it)
        if not norm:
            continue
        key = norm["url"].rstrip("/").lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(norm)
    return out


def normalize_secondary_source(raw: Any) -> Optional[Dict[str, str]]:
    """Parse and validate a secondary/fallback source URL or dict for a creator."""
    if isinstance(raw, dict):
        url = str(raw.get("url") or "").strip()
        custom_label = str(raw.get("label") or "").strip()
    else:
        url = str(raw or "").strip()
        custom_label = ""
    if not url:
        return None
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url.lstrip("/")

    from core.parser import KemonoURLParser
    parsed = KemonoURLParser.parse(url)
    if not parsed.is_valid or not parsed.user_id:
        return None

    dom = str(parsed.domain or "").strip().lower()
    svc = str(parsed.service or "").strip().lower()
    uid = str(parsed.user_id or "").strip()
    slug = str((parsed.extra_data or {}).get("username") or "").strip()
    label = custom_label or _PROVIDER_LABELS.get(dom, dom or "Source")
    return {
        "url": url,
        "domain": dom,
        "service": svc,
        "user_id": uid,
        "username": slug,
        "label": label,
    }


def normalize_secondary_sources(items: Any, primary_url: str = "") -> List[Dict[str, str]]:
    """Deduplicate and validate secondary sources, excluding duplicates of the primary URL."""
    if not isinstance(items, list):
        return []
    primary_key = (primary_url or "").strip().rstrip("/").lower()
    out: List[Dict[str, str]] = []
    seen = set()
    if primary_key:
        seen.add(primary_key)
    for it in items:
        norm = normalize_secondary_source(it)
        if not norm:
            continue
        url_key = norm["url"].rstrip("/").lower()
        id_key = (norm["domain"], norm["service"], norm["user_id"].lower())
        if url_key in seen or id_key in seen:
            continue
        seen.add(url_key)
        seen.add(id_key)
        out.append(norm)
    return out


def normalize_actor_list(raw: Any) -> List[str]:
    """Normalize a list or comma-separated string of actor/performer names."""
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.split(",")]
    elif isinstance(raw, list):
        parts = [str(p or "").strip() for p in raw]
    else:
        return []
    out: List[str] = []
    seen = set()
    for p in parts:
        if not p:
            continue
        k = p.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(p)
    return out


class ActorRegistry:
    """Thread-safe persistent registry of actor profiles (`actors.json`)."""

    def __init__(self, config_dir: str):
        self.config_dir = config_dir
        self.file_path = os.path.join(config_dir, "actors.json")
        self._lock = threading.RLock()
        self._actors: Dict[str, Dict[str, Any]] = {}
        self.load()

    def load(self) -> None:
        with self._lock:
            self._actors = {}
            if not os.path.isfile(self.file_path):
                return
            try:
                with open(self.file_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                raw_list = data.get("actors", []) if isinstance(data, dict) else []
                for item in raw_list:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name") or "").strip()
                    if not name:
                        continue
                    key = name.lower()
                    photo = localize_path(str(item.get("photo_path") or "").strip())
                    self._actors[key] = {
                        "name": name,
                        "photo_path": os.path.normpath(photo) if photo else "",
                        "social_links": normalize_social_links(item.get("social_links") or []),
                        "notes": str(item.get("notes") or "").strip(),
                    }
            except Exception as ex:
                logger.warning(f"Could not load actors.json: {ex}", category="watchlist")

    def save(self) -> None:
        with self._lock:
            os.makedirs(self.config_dir, exist_ok=True)
            payload = {
                "version": 1,
                "actors": sorted(self._actors.values(), key=lambda a: a["name"].lower()),
            }
            try:
                atomic_write_json(self.file_path, payload, indent=2)
            except Exception as ex:
                logger.warning(f"Could not save actors.json: {ex}", category="watchlist")

    def upsert_actor(
        self,
        name: str,
        *,
        photo_path: Optional[str] = None,
        social_links: Optional[List[Any]] = None,
        notes: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        clean_name = str(name or "").strip()
        if not clean_name:
            return None
        key = clean_name.lower()
        with self._lock:
            rec = dict(self._actors.get(key) or {
                "name": clean_name,
                "photo_path": "",
                "social_links": [],
                "notes": "",
            })
            rec["name"] = clean_name
            if photo_path is not None:
                p = str(photo_path or "").replace("file:///", "").replace("file://", "").strip()
                rec["photo_path"] = os.path.normpath(p) if p else ""
            if social_links is not None:
                rec["social_links"] = normalize_social_links(social_links)
            if notes is not None:
                rec["notes"] = str(notes or "").strip()
            self._actors[key] = rec
            self.save()
            return dict(rec)

    def remove_actor(self, name: str) -> bool:
        key = str(name or "").strip().lower()
        if not key:
            return False
        with self._lock:
            if key in self._actors:
                self._actors.pop(key, None)
                self.save()
                return True
        return False

    def get_actor(self, name: str) -> Optional[Dict[str, Any]]:
        key = str(name or "").strip().lower()
        with self._lock:
            rec = self._actors.get(key)
            return dict(rec) if rec else None

    def build_actor_directory(self, watchlist_entries: List[Any]) -> List[Dict[str, Any]]:
        """Aggregate all actors across the registry and Watchlist entries in O(N)."""
        with self._lock:
            bucket: Dict[str, Dict[str, Any]] = {}
            for k, rec in self._actors.items():
                bucket[k] = {
                    "key": k,
                    "name": rec["name"],
                    "photo_path": rec.get("photo_path", ""),
                    "social_links": list(rec.get("social_links") or []),
                    "notes": rec.get("notes", ""),
                    "creators": [],
                    "creator_count": 0,
                }

        for entry in (watchlist_entries or []):
            entry_actors = getattr(entry, "actors", None) or []
            if not entry_actors:
                continue
            c_info = {
                "creator_name": str(getattr(entry, "creator_name", "") or getattr(entry, "user_id", "")),
                "username": str(getattr(entry, "username", "") or ""),
                "service": str(getattr(entry, "service", "") or ""),
                "user_id": str(getattr(entry, "user_id", "") or ""),
                "download_dir": str(getattr(entry, "download_dir", "") or ""),
                "avatar_path": str(getattr(entry, "avatar_path", "") or ""),
            }
            for raw_actor in entry_actors:
                aname = str(raw_actor or "").strip()
                if not aname:
                    continue
                akey = aname.lower()
                if akey not in bucket:
                    bucket[akey] = {
                        "key": akey,
                        "name": aname,
                        "photo_path": "",
                        "social_links": [],
                        "notes": "",
                        "creators": [],
                        "creator_count": 0,
                    }
                bucket[akey]["creators"].append(c_info)
                bucket[akey]["creator_count"] = len(bucket[akey]["creators"])
                # Fallback photo: if actor has no dedicated portrait yet, inherit linked creator avatar
                if not bucket[akey]["photo_path"] and c_info["avatar_path"]:
                    bucket[akey]["photo_path"] = c_info["avatar_path"]

        return sorted(
            bucket.values(),
            key=lambda a: (-a["creator_count"], a["name"].lower()),
        )
