"""Multi-Source Creator Gap-Filling Engine (Issue #58-2).

Allows a Watchlist creator to have a **master source** (e.g. `cum.st`) plus one or more
**secondary/fallback sources** (e.g. `coomerfans.com`, `pawchive.pw`) that automatically
fill in missing date ranges, missing posts, or unavailable files while keeping the master
source authoritative.
"""

from __future__ import annotations

import datetime
import os
import threading
from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from core.filter_options import normalize_post_date_ymd
from core.legacy_library_adopter import extract_uuid_token, normalize_legacy_stem
from core.local_library_helpers import _normalize_post_title
from core.logger import logger
from core.parser import KemonoURLParser, canonical_site_url


def _post_attachments_list(post: Dict[str, Any]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    mf = post.get("file")
    if isinstance(mf, dict) and (mf.get("path") or mf.get("storageKey") or mf.get("url")):
        items.append(mf)
    for a in (post.get("attachments") or post.get("media") or []):
        if isinstance(a, dict) and (a.get("path") or a.get("storageKey") or a.get("url")):
            items.append(a)
    return items


def _attachment_sig_set(post: Dict[str, Any]) -> Tuple[Set[str], Set[str]]:
    """Return `(uuids, legacy_stems)` for all attachments in `post`."""
    uuids: Set[str] = set()
    stems: Set[str] = set()
    for a in _post_attachments_list(post):
        raw_p = str(a.get("path") or a.get("url") or a.get("storageKey") or "")
        raw_n = str(a.get("name") or a.get("originalFilename") or os.path.basename(raw_p.split("?", 1)[0]) or "")
        u = extract_uuid_token(raw_n) or extract_uuid_token(raw_p)
        if u:
            uuids.add(u)
        st = normalize_legacy_stem(raw_n)
        if st and len(st) >= 4:
            stems.add(st)
    return uuids, stems


def _adjacent_days(day_str: str) -> Tuple[str, ...]:
    if not day_str or len(day_str) < 10:
        return ()
    try:
        dt = datetime.date.fromisoformat(day_str[:10])
        return (
            dt.isoformat(),
            (dt - datetime.timedelta(days=1)).isoformat(),
            (dt + datetime.timedelta(days=1)).isoformat(),
        )
    except ValueError:
        return (day_str[:10],)


def merge_multi_source_posts(
    master_posts: List[Dict[str, Any]],
    secondary_posts: List[Dict[str, Any]],
    secondary_meta: Dict[str, str],
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """Merge gap-fill posts and missing files from `secondary_posts` into `master_posts`.

    The master source remains authoritative:
    - Posts absent from master (e.g. a missing date range) are appended as secondary gap-fill posts.
    - Posts matching a master post are checked for missing files (by UUID / normalized stem / count);
      if the master post is missing attachments, a supplement post carrying ONLY the missing
      secondary attachments is appended.
    """
    sec_domain = str(secondary_meta.get("domain") or "").strip().lower()
    sec_service = str(secondary_meta.get("service") or "").strip().lower()
    sec_uid = str(secondary_meta.get("user_id") or "").strip()
    sec_url = str(secondary_meta.get("url") or "").strip()

    merged: List[Dict[str, Any]] = list(master_posts or [])
    stats = {
        "secondary_scanned": len(secondary_posts or []),
        "added_posts": 0,
        "supplemented_posts": 0,
        "supplemented_files": 0,
    }
    if not secondary_posts:
        return merged, stats

    # Build O(1) lookup indexes over master posts
    master_by_id: Dict[str, Dict[str, Any]] = {}
    master_by_day_title: Dict[Tuple[str, str], Dict[str, Any]] = {}
    master_by_day: Dict[str, List[Tuple[str, Dict[str, Any]]]] = defaultdict(list)
    master_by_uuid: Dict[str, Dict[str, Any]] = {}
    master_att_sigs: Dict[int, Tuple[Set[str], Set[str], int]] = {}

    for mp in merged:
        if not isinstance(mp, dict):
            continue
        mpid = str(mp.get("id") or "").strip()
        if mpid:
            master_by_id[mpid] = mp
        mp_day = normalize_post_date_ymd(mp.get("published") or mp.get("added") or mp.get("createdAt") or "", fallback="")
        mp_ntitle = _normalize_post_title(str(mp.get("title") or ""))
        if mp_day and mp_ntitle:
            master_by_day_title[(mp_day, mp_ntitle)] = mp
        if mp_day:
            master_by_day[mp_day].append((mp_ntitle, mp))
        uuids, stems = _attachment_sig_set(mp)
        master_att_sigs[id(mp)] = (uuids, stems, len(_post_attachments_list(mp)))
        for u in uuids:
            master_by_uuid[u] = mp

    for sp in secondary_posts:
        if not isinstance(sp, dict):
            continue
        spid = str(sp.get("id") or "").strip()
        if not spid:
            continue
        sp_atts = _post_attachments_list(sp)
        if not sp_atts:
            continue

        sp_day = normalize_post_date_ymd(sp.get("published") or sp.get("added") or sp.get("createdAt") or "", fallback="")
        sp_ntitle = _normalize_post_title(str(sp.get("title") or ""))
        sp_uuids, _ = _attachment_sig_set(sp)

        # Find corresponding master post (if any)
        matched_master: Optional[Dict[str, Any]] = None
        if spid in master_by_id:
            cand = master_by_id[spid]
            cand_day = normalize_post_date_ymd(cand.get("published") or cand.get("added") or cand.get("createdAt") or "", fallback="")
            if not sp_day or not cand_day or cand_day in _adjacent_days(sp_day):
                matched_master = cand

        if matched_master is None and sp_uuids:
            for u in sp_uuids:
                if u in master_by_uuid:
                    matched_master = master_by_uuid[u]
                    break

        if matched_master is None and sp_day and sp_ntitle:
            for adj in _adjacent_days(sp_day):
                if (adj, sp_ntitle) in master_by_day_title:
                    matched_master = master_by_day_title[(adj, sp_ntitle)]
                    break
            if matched_master is None and len(sp_ntitle) >= 12:
                for adj in _adjacent_days(sp_day):
                    for m_ntitle, mp in master_by_day.get(adj, ()):
                        if len(m_ntitle) >= 12 and (m_ntitle.startswith(sp_ntitle) or sp_ntitle.startswith(m_ntitle)):
                            matched_master = mp
                            break
                    if matched_master is not None:
                        break

        tagged = dict(sp)
        tagged["_is_secondary_source"] = True
        tagged["_source_domain"] = sec_domain
        tagged["_source_service"] = sec_service or str(sp.get("service") or "")
        tagged["_source_user_id"] = sec_uid or str(sp.get("user") or "")
        tagged["_source_url"] = sec_url

        if matched_master is None:
            # Missing period / missing post on master -> include entire secondary post
            merged.append(tagged)
            stats["added_posts"] += 1
            if sp_day and sp_ntitle:
                master_by_day_title[(sp_day, sp_ntitle)] = tagged
            for u in sp_uuids:
                master_by_uuid[u] = tagged
            continue

        # Matched master post: check if secondary has attachments missing from master
        m_uuids, m_stems, m_cnt = master_att_sigs.get(id(matched_master), (set(), set(), 0))
        missing_atts: List[Dict[str, Any]] = []
        if m_cnt == 0:
            missing_atts = list(sp_atts)
        else:
            for a in sp_atts:
                raw_p = str(a.get("path") or a.get("url") or a.get("storageKey") or "")
                raw_n = str(a.get("name") or a.get("originalFilename") or os.path.basename(raw_p.split("?", 1)[0]) or "")
                au = extract_uuid_token(raw_n) or extract_uuid_token(raw_p)
                ast = normalize_legacy_stem(raw_n)
                if au and au in m_uuids:
                    continue
                if ast and ast in m_stems:
                    continue
                # Only treat as genuinely missing if secondary actually has more items than master
                # or has a distinct UUID not present in master
                if au or len(sp_atts) > m_cnt:
                    missing_atts.append(a)

        if missing_atts:
            supp = dict(tagged)
            supp["file"] = missing_atts[0]
            supp["attachments"] = missing_atts[1:]
            supp.pop("media", None)
            supp["_supplements_master_post_id"] = str(matched_master.get("id") or "")
            merged.append(supp)
            stats["supplemented_posts"] += 1
            stats["supplemented_files"] += len(missing_atts)

    return merged, stats


def fetch_merged_creator_posts(
    entry: Any,
    api_client: Any,
    *,
    cancel_event: Optional[threading.Event] = None,
    progress_callback: Optional[Callable[[str], None]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Fetch master posts for `entry`, then merge gap-fill posts from any `secondary_sources`."""
    cname = str(getattr(entry, "creator_name", "") or getattr(entry, "user_id", "") or "Creator").strip()
    svc = str(getattr(entry, "service", "") or "").strip().lower()
    uid = str(getattr(entry, "user_id", "") or "").strip()
    dom = str(getattr(entry, "domain", "") or "pawchive.pw").strip().lower()
    url = str(getattr(entry, "url", "") or "").strip() or canonical_site_url(dom, svc, uid)

    multi_stats: Dict[str, Any] = {
        "master_posts": 0,
        "secondary_sources_checked": 0,
        "secondary_added_posts": 0,
        "secondary_supplemented_posts": 0,
        "secondary_supplemented_files": 0,
    }

    parsed = KemonoURLParser.parse(url)
    if not parsed.is_valid:
        return [], multi_stats

    if progress_callback:
        progress_callback(f"Fetching master posts for {cname} ({dom})…")
    master_posts = api_client.fetch_user_posts(parsed, page_start=1, page_end=999999, cancel_event=cancel_event) or []
    if cancel_event and cancel_event.is_set():
        return master_posts, multi_stats

    if any(isinstance(p, dict) and p.get("_needs_coomerfans_media") for p in master_posts):
        from services.coomerfans_client import resolve_posts_media
        resolve_posts_media(
            master_posts,
            cancel_event=cancel_event,
            progress_callback=(
                (lambda c, t: progress_callback(f"Resolving CoomerFans media ({c}/{t})…"))
                if progress_callback else None
            ),
        )

    multi_stats["master_posts"] = len(master_posts)
    merged = list(master_posts)

    sec_sources = list(getattr(entry, "secondary_sources", None) or [])
    for sec in sec_sources:
        if cancel_event and cancel_event.is_set():
            break
        if not isinstance(sec, dict):
            continue
        sec_url = str(sec.get("url") or "").strip()
        if not sec_url:
            continue
        sec_parsed = KemonoURLParser.parse(sec_url)
        if not sec_parsed.is_valid:
            continue
        sec_dom = str(sec.get("domain") or sec_parsed.domain or "").strip().lower()
        if progress_callback:
            progress_callback(f"Checking fallback source ({sec_dom}) for {cname}…")
        try:
            sec_posts = api_client.fetch_user_posts(
                sec_parsed, page_start=1, page_end=999999, cancel_event=cancel_event
            ) or []
            if cancel_event and cancel_event.is_set():
                break
            if any(isinstance(p, dict) and p.get("_needs_coomerfans_media") for p in sec_posts):
                from services.coomerfans_client import resolve_posts_media
                resolve_posts_media(sec_posts, cancel_event=cancel_event)
            merged, s_stats = merge_multi_source_posts(merged, sec_posts, {
                "url": sec_url,
                "domain": sec_dom,
                "service": str(sec.get("service") or sec_parsed.service or ""),
                "user_id": str(sec.get("user_id") or sec_parsed.user_id or ""),
            })
            multi_stats["secondary_sources_checked"] += 1
            multi_stats["secondary_added_posts"] += s_stats["added_posts"]
            multi_stats["secondary_supplemented_posts"] += s_stats["supplemented_posts"]
            multi_stats["secondary_supplemented_files"] += s_stats["supplemented_files"]
            if s_stats["added_posts"] or s_stats["supplemented_posts"]:
                logger.info(
                    f"🔗 [MultiSource] {cname} ({sec_dom}): +{s_stats['added_posts']} missing post(s), "
                    f"+{s_stats['supplemented_files']} missing file(s) across {s_stats['supplemented_posts']} post(s).",
                    category="watchlist",
                )
        except Exception as ex:
            logger.warning(f"[MultiSource] Fallback source {sec_url} failed for {cname}: {ex}", category="watchlist")

    return merged, multi_stats
