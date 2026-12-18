"""The shared steps of downloading one cloud link: quota check → list → plan → download → report.

Providers supply how to list a link and how to download one file; this module does the rest the
same way for every host. When a quota runs out, the reached state is recorded in the quota store
and CloudQuotaExceeded is raised out of the provider, which the queue turns into a waiting-list
entry (resumed after the reset, after a restart too).
"""

from __future__ import annotations

import dataclasses
from threading import Event
from typing import Any, Callable, List, Optional, Union

from core.logger import logger
from services.cloud_providers.common.errors import (
    AUTH_REQUIRED,
    CANCELLED,
    FORBIDDEN,
    NOT_FOUND,
    PASSWORD,
    UNSUPPORTED,
    CloudError,
    CloudQuotaExceeded,
    describe_duration,
)
from services.cloud_providers.common.password_prompt import report_password_needed
from services.cloud_providers.common.quota_store import quota_store
from services.cloud_providers.common.selection import (
    keep_selected,
    offer_preview,
    preview_failed,
    remember_listing,
    remembered_listing,
)
from services.cloud_providers.common.tree import (
    CloudTree,
    FileJob,
    ProgressCb,
    plan_jobs,
    run_jobs,
    save_root_for,
)

_KIND_HINTS = {
    NOT_FOUND: "The link no longer exists (deleted or expired).",
    PASSWORD: "The link is password-protected and none of the known passwords worked.",
    AUTH_REQUIRED: "This link needs a signed-in account (Settings → Accounts).",
    FORBIDDEN: "The host refused the download.",
    UNSUPPORTED: "This kind of link isn't supported yet.",
}


def describe_error(e: CloudError) -> str:
    text = str(e).strip()
    hint = _KIND_HINTS.get(e.kind, "")
    if hint and hint.lower() not in text.lower():
        return f"{text} — {hint}" if text else hint
    return text or hint or "unknown error"


def check_parked(provider: str, scope: str) -> None:
    """Raise CloudQuotaExceeded right away when the host's quota is known to be still exhausted."""
    hit = quota_store().blocked_until(provider, scope)
    if hit is not None:
        until, reason = hit
        raise CloudQuotaExceeded(provider, scope, until, reason or "quota still exhausted")


def record_quota(q: CloudQuotaExceeded) -> None:
    quota_store().block(q.provider, q.scope, q.until_ts, q.reason)


def download_listed_link(
    *,
    provider: str,
    label: str,
    url: str,
    target_folder: str,
    list_tree: Callable[[], CloudTree],
    worker: Callable[[FileJob, Callable[[int, int], None]], str],
    fallback_name: str,
    log_func: Callable[[str], None] = print,
    progress_callback: Optional[ProgressCb] = None,
    cancel_event: Optional[Event] = None,
    max_workers: int = 4,
    skip_words: Optional[Union[str, List[str]]] = None,
    options: Optional[Any] = None,
    precheck_scope: str = "ip",
    scope_of: Optional[Callable[[FileJob], str]] = None,
    before_run: Optional[Callable[[List[FileJob]], None]] = None,
) -> bool:
    """True when everything is on disk; False on failure; raises CloudQuotaExceeded when parked."""
    check_parked(provider, precheck_scope)
    cached = remembered_listing(provider, url)        # a file preview right after Select Posts listed it
    if cached is not None:
        tree, worker = dataclasses.replace(cached[0], files=list(cached[0].files), folders=list(cached[0].folders)), cached[1]
        return _download_tree(provider=provider, label=label, url=url, target_folder=target_folder, tree=tree,
                              worker=worker, fallback_name=fallback_name, log_func=log_func,
                              progress_callback=progress_callback, cancel_event=cancel_event, max_workers=max_workers,
                              skip_words=skip_words, options=options, scope_of=scope_of, before_run=before_run)
    try:
        tree = list_tree()
    except CloudQuotaExceeded as q:
        record_quota(q)
        log_func(f"   [{label}] ⏳ {q.reason} — the link will resume in about {q.describe_wait()}.")
        preview_failed(f"{q.reason} — try again in about {q.describe_wait()}.")
        raise
    except CloudError as e:
        if e.kind != CANCELLED:
            log_func(f"   [{label}] ❌ {describe_error(e)}")
            preview_failed(describe_error(e))
        if e.kind == PASSWORD:
            report_password_needed(provider, str(e), wrong="refused" in str(e).lower())
        return False
    except Exception as e:
        logger.exception(f"[{label}] listing failed: {e}", category="cloud")
        log_func(f"   [{label}] ❌ Couldn't read the link: {e}")
        preview_failed(f"Couldn't read the link: {e}")
        return False
    if cancel_event is not None and cancel_event.is_set():
        return False
    if tree.error:
        log_func(f"   [{label}] ❌ {tree.error}")
        preview_failed(tree.error)
        return False
    if offer_preview(provider, tree.root_name, tree.is_file, tree.files, tree.folders, notes=tree.notes):
        remember_listing(provider, url, (tree, worker))
        return False                          # Select Posts only wanted to see the files
    return _download_tree(provider=provider, label=label, url=url, target_folder=target_folder, tree=tree,
                          worker=worker, fallback_name=fallback_name, log_func=log_func,
                          progress_callback=progress_callback, cancel_event=cancel_event, max_workers=max_workers,
                          skip_words=skip_words, options=options, scope_of=scope_of, before_run=before_run)


def _download_tree(*, provider: str, label: str, url: str, target_folder: str, tree: CloudTree,
                   worker: Callable[[FileJob, Callable[[int, int], None]], str], fallback_name: str,
                   log_func: Callable[[str], None], progress_callback: Optional[ProgressCb],
                   cancel_event: Optional[Event], max_workers: int, skip_words: Any, options: Any,
                   scope_of: Optional[Callable[[FileJob], str]],
                   before_run: Optional[Callable[[List[FileJob]], None]]) -> bool:
    for note in tree.notes:
        log_func(f"   [{label}] ⚠️ {note}")
    tree.files, tree.folders = keep_selected(tree.files, tree.folders)

    save_root = save_root_for(tree, target_folder, fallback_name)
    jobs, stats = plan_jobs(tree, target_folder, save_root, label=label, log_func=log_func,
                            skip_words=skip_words, options=options)
    folders = len(tree.folders) + (0 if tree.is_file else 1)
    log_func(f"   [{label}] Found {len(tree.files)} file(s) in {folders} folder(s): {len(jobs)} to download, "
             f"{stats.present} already here, {stats.filtered} filtered out.")
    problems = stats.unsafe + tree.unavailable + tree.skipped_folders
    if not jobs:
        if tree.files and not problems:
            log_func(f"   [{label}] ✅ Everything is already downloaded.")
        return problems == 0
    if before_run is not None:
        try:
            before_run(jobs)                 # e.g. the free daily quota is already used up
        except CloudQuotaExceeded as q:
            record_quota(q)
            log_func(f"   [{label}] ⏳ {q.reason} — the link will resume in about {q.describe_wait()}.")
            raise

    workers = max(1, min(int(max_workers or 1), len(jobs)))
    log_func(f"   [{label}] Downloading {len(jobs)} file(s) ({workers} at a time)…")
    out = run_jobs(jobs, worker, label=label, max_workers=workers, log_func=log_func,
                   progress_callback=progress_callback, cancel_event=cancel_event, scope_of=scope_of)
    if out.cancelled:
        log_func(f"   [{label}] Download cancelled.")
        return False
    log_func(f"   [{label}] Finished: {out.done} downloaded, {stats.present} already here, {out.failed} failed, "
             f"{out.parked_jobs} waiting for quota, {stats.filtered} filtered out.")
    first = out.earliest_park()
    if first is not None:
        for q in out.parked:
            record_quota(q)
        latest = max(out.parked, key=lambda q: q.until_ts)
        log_func(f"   [{label}] ⏳ {out.parked_jobs} file(s) wait for the quota to reset "
                 f"(about {describe_duration(latest.wait_s)}); they'll resume automatically.")
        raise CloudQuotaExceeded(provider, first.scope if len(out.parked) == 1 else "link:" + url,
                                 latest.until_ts, latest.reason)
    return out.failed == 0 and problems == 0
