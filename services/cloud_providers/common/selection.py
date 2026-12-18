"""Look at a cloud link's files before downloading, and download only the ones picked.

Two switches, set on the calling thread around `provider.download(...)`, work the same for every
host without new provider methods:

* `preview_listing()`: the provider lists the link as usual, hands the listing over and stops
  before creating folders or downloading anything (`download` then returns False).
* `only_files(paths)`: only files whose path inside the link ("Sub/Folder/name.ext", as shown in
  the preview) is in `paths` are downloaded; folders without picked files aren't created.

Hosts that use `download_listed_link` get both automatically; hosts with their own runner call
`offer_preview()` after listing and `keep_selected()` before planning.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Tuple

_local = threading.local()


@dataclass
class ListedFile:
    path: str                       # "Sub/Folder/name.ext" inside the link
    name: str
    folder: str                     # "Sub/Folder" ("" for the link's top level)
    size: int = 0
    available: bool = True          # False: listed but can't be downloaded (e.g. cold storage)
    thumb: str = ""                 # a thumbnail address the host gives out (not every host does)


@dataclass
class Listing:
    provider: str = ""
    root_name: str = ""
    is_file: bool = False
    files: List[ListedFile] = field(default_factory=list)
    folders: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    error: str = ""
    # Live listing: called with each new batch of files (and the link's name) while listing goes on
    on_batch: Optional[Callable[[List["ListedFile"], str], None]] = None
    sent: int = 0


@contextmanager
def preview_listing(on_batch: Optional[Callable[[List[ListedFile], str], None]] = None) -> Iterator[Listing]:
    """Within this block, providers list the link into the yielded Listing and download nothing.
    `on_batch` gets the files folder by folder as they're found (hosts that report progress)."""
    box = Listing(on_batch=on_batch)
    prev = getattr(_local, "preview", None)
    _local.preview = box
    try:
        yield box
    finally:
        _local.preview = prev


@contextmanager
def only_files(paths: Optional[Iterable[str]]) -> Iterator[None]:
    """Within this block, providers download only these paths (None = everything)."""
    prev = getattr(_local, "only", None)
    _local.only = None if paths is None else {_norm(p) for p in paths}
    try:
        yield
    finally:
        _local.only = prev


def previewing() -> bool:
    return getattr(_local, "preview", None) is not None


def selected_paths() -> Optional[Set[str]]:
    return getattr(_local, "only", None)


def _norm(path: str) -> str:
    return "/".join(p for p in str(path or "").replace("\\", "/").split("/") if p).lower()


def _default_thumb(f: Any) -> str:
    meta = getattr(f, "meta", None) or {}
    return str(getattr(f, "thumb", "") or meta.get("thumb") or "")


def _to_listed(f: Any, rel_parts_of, name_of, size_of, available_of, thumb_of) -> ListedFile:
    parts = tuple(str(p) for p in rel_parts_of(f) if str(p))
    name = str(name_of(f) or "file")
    return ListedFile("/".join(parts + (name,)), name, "/".join(parts), max(0, int(size_of(f) or 0)),
                      bool(available_of(f)), str(thumb_of(f) or ""))


def stream_listing(
    root_name: str,
    files: Sequence[Any],
    *,
    rel_parts_of: Callable[[Any], Sequence[str]] = lambda f: getattr(f, "rel_parts", ()),
    name_of: Callable[[Any], str] = lambda f: getattr(f, "name", ""),
    size_of: Callable[[Any], int] = lambda f: int(getattr(f, "size", 0) or 0),
    available_of: Callable[[Any], bool] = lambda f: True,
    thumb_of: Callable[[Any], str] = _default_thumb,
) -> None:
    """While a preview is being taken: hand over the files listed since the last call (the window
    shows them right away). Listers call this after each folder; it costs nothing otherwise."""
    box: Optional[Listing] = getattr(_local, "preview", None)
    if box is None or box.on_batch is None or len(files) <= box.sent:
        return
    new = [_to_listed(f, rel_parts_of, name_of, size_of, available_of, thumb_of) for f in files[box.sent:]]
    box.sent = len(files)
    try:
        box.on_batch(new, root_name)
    except Exception:
        pass


def offer_preview(
    provider: str,
    root_name: str,
    is_file: bool,
    files: Sequence[Any],
    folders: Sequence[Sequence[str]] = (),
    *,
    rel_parts_of: Callable[[Any], Sequence[str]] = lambda f: getattr(f, "rel_parts", ()),
    name_of: Callable[[Any], str] = lambda f: getattr(f, "name", ""),
    size_of: Callable[[Any], int] = lambda f: int(getattr(f, "size", 0) or 0),
    available_of: Callable[[Any], bool] = lambda f: True,
    thumb_of: Callable[[Any], str] = _default_thumb,
    notes: Sequence[str] = (),
) -> bool:
    """When a preview is being taken: fill it and return True (the caller stops); else False."""
    box: Optional[Listing] = getattr(_local, "preview", None)
    if box is None:
        return False
    box.provider, box.root_name, box.is_file = provider, root_name, bool(is_file)
    box.files = [_to_listed(f, rel_parts_of, name_of, size_of, available_of, thumb_of) for f in files]
    box.folders = ["/".join(str(p) for p in rel) for rel in folders]
    box.notes = list(notes)
    if box.on_batch is not None and len(box.files) > box.sent:      # whatever wasn't streamed yet
        rest, box.sent = box.files[box.sent:], len(box.files)
        try:
            box.on_batch(rest, root_name)
        except Exception:
            pass
    return True


def keep_selected(
    files: List[Any],
    folders: List[Tuple[str, ...]],
    *,
    path_of: Callable[[Any], str] = lambda f: getattr(f, "rel_path", ""),
) -> Tuple[List[Any], List[Tuple[str, ...]]]:
    """Drop files that weren't picked, and folders that hold none of the picked files."""
    picked = selected_paths()
    if picked is None:
        return files, folders
    kept = [f for f in files if _norm(path_of(f)) in picked]
    needed: Set[Tuple[str, ...]] = set()
    for f in kept:
        parts = tuple(p for p in str(path_of(f)).replace("\\", "/").split("/") if p)[:-1]
        for i in range(1, len(parts) + 1):
            needed.add(parts[:i])
    return kept, [rel for rel in folders if tuple(rel) in needed]


def listing_to_dict(listing: Listing) -> Dict[str, Any]:
    return {"provider": listing.provider, "root_name": listing.root_name, "is_file": listing.is_file,
            "files": [f.__dict__ for f in listing.files], "folders": listing.folders, "notes": listing.notes,
            "error": listing.error}


def preview_failed(message: str) -> None:
    """Record why a preview couldn't list the link (shown instead of an empty window)."""
    box: Optional[Listing] = getattr(_local, "preview", None)
    if box is not None and not box.error:
        box.error = str(message or "The link couldn't be read.")


# ── Reusing a preview's listing (so a file preview doesn't list the whole link again) ──
_LISTING_TTL_S = 15 * 60
_LISTING_MAX = 8
_listings: Dict[Tuple[str, str], Tuple[float, Any]] = {}
_listings_lock = threading.Lock()


@contextmanager
def reuse_listing() -> Iterator[None]:
    """Within this block, a link listed for Select Posts in the last few minutes isn't listed again."""
    prev = getattr(_local, "reuse", False)
    _local.reuse = True
    try:
        yield
    finally:
        _local.reuse = prev


def remember_listing(provider: str, url: str, state: Any) -> None:
    """Keep what a provider needs to download from a link it just listed for a preview."""
    import time as _time
    with _listings_lock:
        _listings[(provider, url)] = (_time.monotonic(), state)
        if len(_listings) > _LISTING_MAX:
            oldest = min(_listings, key=lambda k: _listings[k][0])
            _listings.pop(oldest, None)


def remembered_listing(provider: str, url: str) -> Any:
    """That state, when reuse is on (see reuse_listing) and it's recent enough; else None."""
    import time as _time
    if not getattr(_local, "reuse", False):
        return None
    with _listings_lock:
        hit = _listings.get((provider, url))
        if hit is None or _time.monotonic() - hit[0] > _LISTING_TTL_S:
            return None
        return hit[1]
