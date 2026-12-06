"""
Cross-Platform Path Resolver for Pawchive Downloader
Provides clean, transparent resolution between Windows portable folders and
Linux / macOS XDG Base Directory specifications (~/.config, ~/.local/share).
"""

import hashlib
import os
import re
import sys
from typing import Any, Dict, List, Mapping, Optional


def get_base_dir() -> str:
    """Return the root application directory."""
    if getattr(sys, "frozen", False):
        if hasattr(sys, "_MEIPASS") and os.path.exists(os.path.join(sys._MEIPASS, "qml")):
            return sys._MEIPASS
        exe_dir = os.path.dirname(os.path.realpath(sys.executable))
        cand = os.path.join(exe_dir, "_internal")
        return cand if os.path.exists(cand) else exe_dir
    # Check if installed system-wide on Linux (e.g. via PKGBUILD / pacman)
    if sys.platform != "win32" and os.path.exists("/usr/share/pawchive/qml"):
        return "/usr/share/pawchive"
    # When running from source, root is the project root (parent of core/)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _is_dir_writable(path: str) -> bool:
    """Check if a directory is writable or can be created."""
    try:
        os.makedirs(path, exist_ok=True)
        test_file = os.path.join(path, ".write_test")
        with open(test_file, "w") as f:
            f.write("1")
        os.remove(test_file)
        return True
    except Exception:
        return False


_rescued_from_internal = False


def _rescue_from_internal() -> None:
    """Packaged Windows builds keep config/, data/ and dependencies/ next to the .exe. The first 1.2.2
    build used the ones inside "_internal" instead, so it didn't see the user's settings, watchlist
    and logins. Anything it saved there is copied next to the .exe, only where no file of that name
    exists yet (the user's real files always win)."""
    global _rescued_from_internal
    if _rescued_from_internal or sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    _rescued_from_internal = True
    import shutil
    internal, root = get_base_dir(), get_app_root()
    if os.path.normcase(os.path.abspath(internal)) == os.path.normcase(os.path.abspath(root)):
        return
    for sub in ("config", "data", "dependencies"):
        src_root = os.path.join(internal, sub)
        if not os.path.isdir(src_root):
            continue
        for dirpath, _dirs, files in os.walk(src_root):
            dst_dir = os.path.normpath(os.path.join(root, sub, os.path.relpath(dirpath, src_root)))
            for name in files:
                # SQLite's side files belong to the database next to them: one copied next to a
                # different database (the user's own) would be read as part of it and damage it
                if name.lower().endswith(("-wal", "-shm", "-journal")):
                    continue
                dst = os.path.join(dst_dir, name)
                if os.path.exists(dst):
                    continue
                try:
                    os.makedirs(dst_dir, exist_ok=True)
                    shutil.copy2(os.path.join(dirpath, name), dst)
                except OSError:
                    pass


def get_config_dir(custom_dir: Optional[str] = None) -> str:
    """
    Resolve the configuration directory:
    - If custom_dir is provided, use it.
    - On Windows: portable `config` next to the .exe (or main.py when running from source).
    - On Linux/macOS:
      - If running from source and `<base_dir>/config` is writable, use it.
      - Otherwise, use `$XDG_CONFIG_HOME/pawchive` (defaults to `~/.config/pawchive`).
    """
    if custom_dir:
        os.makedirs(custom_dir, exist_ok=True)
        return custom_dir

    # A different settings folder (the test suite uses this so it never touches real settings)
    env_dir = os.environ.get("PAWCHIVE_CONFIG_DIR")
    if env_dir:
        os.makedirs(env_dir, exist_ok=True)
        return env_dir

    if sys.platform == "win32":
        _rescue_from_internal()
        local_cfg = os.path.join(get_app_root(), "config")
        os.makedirs(local_cfg, exist_ok=True)
        return local_cfg

    base_dir = get_base_dir()
    local_cfg = os.path.join(base_dir, "config")

    # On Linux / POSIX:
    # If running from source (not frozen) and local_cfg is writable, keep local config
    if not getattr(sys, "frozen", False) and _is_dir_writable(local_cfg):
        return local_cfg

    # Use standard XDG config directory
    xdg_config = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    app_config = os.path.join(xdg_config, "pawchive")
    os.makedirs(app_config, exist_ok=True)
    return app_config


def migrate_legacy_files(new_dir: str, legacy_dir: str, names) -> None:
    """Copies files from an older storage location into new_dir when new_dir doesn't have them yet.

    Some settings used to be kept next to the code (inside "_internal" in packaged builds, or in a
    folder that isn't writable for system-wide Linux installs) instead of the app's config folder.
    """
    import shutil
    try:
        new_abs = os.path.normcase(os.path.abspath(new_dir))
        # Explicit config/data overrides (used by tests & sandboxes) must start clean
        for env_var in ("PAWCHIVE_CONFIG_DIR", "PAWCHIVE_DATA_DIR"):
            env_path = os.environ.get(env_var)
            if not env_path:
                continue
            env_abs = os.path.normcase(os.path.abspath(env_path))
            try:
                if os.path.commonpath([env_abs, new_abs]) == env_abs:
                    return
            except ValueError:
                pass
        if not legacy_dir or os.path.normcase(os.path.abspath(legacy_dir)) == new_abs:
            return
        for name in names:
            src = os.path.join(legacy_dir, name)
            dst = os.path.join(new_dir, name)
            if os.path.isfile(src) and not os.path.exists(dst):
                os.makedirs(new_dir, exist_ok=True)
                shutil.copy2(src, dst)
    except Exception:
        pass


def get_data_dir() -> str:
    """
    Resolve data/state directory:
    - On Windows: the folder of the .exe (or main.py when running from source).
    - On Linux/macOS: `$XDG_DATA_HOME/pawchive` (defaults to `~/.local/share/pawchive`),
      or `<base_dir>` if running from source and writable.
    """
    env_dir = os.environ.get("PAWCHIVE_DATA_DIR")
    if env_dir:
        os.makedirs(env_dir, exist_ok=True)
        return env_dir

    if sys.platform == "win32":
        _rescue_from_internal()
        return get_app_root()

    base_dir = get_base_dir()

    if not getattr(sys, "frozen", False) and _is_dir_writable(base_dir):
        return base_dir

    xdg_data = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
    app_data = os.path.join(xdg_data, "pawchive")
    os.makedirs(app_data, exist_ok=True)
    return app_data


def get_app_root() -> str:
    """The folder the user sees: next to the .exe / binary, or the folder holding main.py."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.realpath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_logs_dir() -> str:
    """Resolve directory where log files should be written.

    Always `logs/` next to the app (the .exe, the Linux binary or main.py). Only when that folder
    can't be written (a system-wide or read-only install) do logs go to the user's folder instead.
    """
    local_logs = os.path.join(get_app_root(), "logs")
    if _is_dir_writable(local_logs):
        return local_logs

    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        logs_dir = os.path.join(base, "Pawchive Downloader", "logs")
    else:
        xdg_state = os.environ.get("XDG_STATE_HOME")
        if xdg_state:
            logs_dir = os.path.join(xdg_state, "pawchive", "logs")
        else:
            logs_dir = os.path.join(get_data_dir(), "logs")
    os.makedirs(logs_dir, exist_ok=True)
    return logs_dir


def get_legacy_logs_dirs() -> list:
    """Folders older versions wrote logs to (their files are moved into the new layout)."""
    dirs = [os.path.join(get_base_dir(), "logs")]          # Windows builds: _internal/logs
    if sys.platform != "win32" and getattr(sys, "frozen", False):   # Linux builds used the user's folder
        xdg_state = os.environ.get("XDG_STATE_HOME")
        if xdg_state:
            dirs.append(os.path.join(xdg_state, "pawchive", "logs"))
        xdg_data = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
        dirs.append(os.path.join(xdg_data, "pawchive", "logs"))
    return dirs


def get_dependencies_dir() -> str:
    """Resolve directory where helper binaries (yt-dlp, 7za) reside or should be downloaded."""
    if sys.platform == "win32":
        _rescue_from_internal()
        local_deps = os.path.join(get_app_root(), "dependencies")
        os.makedirs(local_deps, exist_ok=True)
        return local_deps

    base_dir = get_base_dir()
    local_deps = os.path.join(base_dir, "dependencies")

    if not getattr(sys, "frozen", False) and _is_dir_writable(local_deps):
        return local_deps

    app_data = get_data_dir()
    deps_dir = os.path.join(app_data, "bin")
    os.makedirs(deps_dir, exist_ok=True)
    return deps_dir


def unique_name_in_batch(folder: str, name: str, taken: set) -> str:
    """The path for `name` in `folder` that no other file of the same batch uses yet.

    Albums (Bunkr, Telegram…) can hold different files with the same name; giving them all the
    same path made the second one count as "already downloaded" (or overwrite / mix with the
    first). Later ones become "name (2).ext", "name (3).ext"… Only names used in this batch are
    avoided, not files already on disk, so running the same album again finds its own files.
    `taken` holds normcase'd paths and is updated.
    """
    stem, ext = os.path.splitext(name)
    path = os.path.join(folder, name)
    n = 2
    while os.path.normcase(path) in taken:
        path = os.path.join(folder, f"{stem} ({n}){ext}")
        n += 1
    taken.add(os.path.normcase(path))
    return path


# ── Post info files ────────────────────────────────────────────────────────
# A post with its own folder keeps "post_info.txt"; posts sharing one folder (Subfolder per post
# off) each get "post_info [<post id>].txt" so they don't overwrite or skip each other.
POST_INFO_NAME = "post_info.txt"
_POST_INFO_RE = re.compile(r"post_info(?: \[[^\]/\\]+\])?\.txt", re.IGNORECASE)


def post_id_tag(post_id) -> str:
    """The post id as it goes into a file name: album "posts" use a link as their id, which
    isn't a valid name, so ids that aren't short and plain become a short hash."""
    tag = str(post_id)
    if not re.fullmatch(r"[\w.-]{1,40}", tag):
        tag = hashlib.md5(tag.encode("utf-8")).hexdigest()[:8]
    return tag


def post_info_name(post_id=None) -> str:
    """'post_info.txt', or 'post_info [<id>].txt' for a post that shares its folder."""
    if post_id is None or str(post_id) == "":
        return POST_INFO_NAME
    return f"post_info [{post_id_tag(post_id)}].txt"


def is_post_info_name(name: str) -> bool:
    return bool(name) and _POST_INFO_RE.fullmatch(name) is not None


def post_info_files(folder: str, limit: int = 2000) -> List[str]:
    """Post info files in `folder`: 'post_info.txt' first, then the per-post ones by name."""
    try:
        names = [n for n in os.listdir(folder) if is_post_info_name(n)]
    except OSError:
        return []
    names.sort(key=lambda n: (n.lower() != POST_INFO_NAME, n.lower()))
    return [os.path.join(folder, n) for n in names[:limit]]


def post_info_attached_files(info_path: str) -> List[str]:
    """The names listed under "--- Attached Files ---" in a post info file."""
    names: List[str] = []
    try:
        with open(info_path, "r", encoding="utf-8", errors="replace") as f:
            in_files = False
            for line in f:
                if line.startswith("--- "):
                    in_files = line.strip() == "--- Attached Files ---"
                    continue
                if in_files and line.strip():
                    names.append(line.strip())
    except OSError:
        pass
    return names


def _lists_file(info_path: str, file_name: str) -> bool:
    want = file_name.strip().lower()
    return any(n.lower() == want for n in post_info_attached_files(info_path))


_TYPE_FOLDERS = {"images", "video", "archive", "audio", "other"}


def info_dirs_for(folder: str) -> List[str]:
    """Folders that can hold the post info of a file in `folder`: the folder itself and, when
    files are grouped by type, the matching "Other" folder (where a post's text goes) —
    Post/Images -> Post/Other, Creator/Images/Post -> Creator/Other/Post."""
    dirs = [folder]
    parts = os.path.normpath(folder).split(os.sep)
    for i in range(len(parts) - 1, max(len(parts) - 3, 0) - 1, -1):
        if parts[i].lower() in _TYPE_FOLDERS:
            if parts[i].lower() != "other":
                dirs.append(os.sep.join(parts[:i] + ["Other"] + parts[i + 1:]))
            break
    return dirs


def post_info_for_file(folder: str, file_name: str = "", post_id: str = "") -> str:
    """The post info file in `folder` that belongs to a file of it, or "".

    The post's own one when the id is known, else 'post_info.txt', else the per-post file that
    lists `file_name` among its attached files."""
    if post_id:
        own = os.path.join(folder, post_info_name(post_id))
        if os.path.isfile(own):
            return own
    plain = os.path.join(folder, POST_INFO_NAME)
    if os.path.isfile(plain):
        return plain
    if file_name:
        stem, ext = os.path.splitext(file_name)
        # numbered or disambiguated copies ("name [123].ext", "name (2).ext") list the original name
        base = re.sub(r"(?: \[[^\]]+\])?(?: \(\d+\))?$", "", stem) + ext
        for info in post_info_files(folder, limit=500):
            if _lists_file(info, file_name) or (base != file_name and _lists_file(info, base)):
                return info
    return ""


# ── Subprocess environment (frozen POSIX builds) ─────────────────────────────
def _bundle_dirs() -> List[str]:
    """Return normalized bundle directories injected into linker/Qt env by PyInstaller."""
    dirs: List[str] = []
    for cand in (
        getattr(sys, "_MEIPASS", None),
        get_base_dir() if getattr(sys, "frozen", False) else None,
        os.path.join(get_app_root(), "_internal") if getattr(sys, "frozen", False) else None,
    ):
        if cand:
            norm = cand.replace("\\", "/").rstrip("/")
            if norm and norm not in dirs:
                dirs.append(norm)
    return dirs


def _is_in_bundle_dir(entry: str, bundle_dirs: List[str]) -> bool:
    norm = entry.strip().replace("\\", "/").rstrip("/")
    if not norm:
        return False
    return any(norm == b or norm.startswith(b + "/") for b in bundle_dirs)


def clean_subprocess_env(
    env: Optional[Mapping[str, str]] = None,
    extra: Optional[Mapping[str, str]] = None,
) -> Optional[Dict[str, str]]:
    """Return an env dict with PyInstaller's bundled library/Qt paths removed on frozen POSIX builds.

    PyInstaller prepends ``_internal`` to ``LD_LIBRARY_PATH`` (saving the original value in
    ``LD_LIBRARY_PATH_ORIG``). External tools such as ``yt-dlp``, ``bash``, ``ffmpeg``,
    ``7z``, ``git``, or ``xdg-open`` fail with symbol lookup errors if they inherit older
    bundled ``.so`` files instead of the host distribution's libraries.
    """
    frozen_posix = bool(getattr(sys, "frozen", False)) and sys.platform != "win32"
    if not frozen_posix and env is None and extra is None:
        return None

    out = dict(os.environ if env is None else env)
    if frozen_posix:
        bundle_dirs = _bundle_dirs()
        sep = ":"
        pairs = [("LD_LIBRARY_PATH", "LD_LIBRARY_PATH_ORIG")]
        if sys.platform == "darwin":
            pairs.extend([
                ("DYLD_LIBRARY_PATH", "DYLD_LIBRARY_PATH_ORIG"),
                ("DYLD_FRAMEWORK_PATH", "DYLD_FRAMEWORK_PATH_ORIG"),
            ])
        for var, orig_var in pairs:
            if orig_var in out:
                orig = out.pop(orig_var)
                if orig:
                    out[var] = orig
                else:
                    out.pop(var, None)
            elif var in out and bundle_dirs:
                kept = [p for p in out[var].split(sep) if p and not _is_in_bundle_dir(p, bundle_dirs)]
                if kept:
                    out[var] = sep.join(kept)
                else:
                    out.pop(var, None)

        for qt_var in ("QT_PLUGIN_PATH", "QML_IMPORT_PATH", "QML2_IMPORT_PATH"):
            if qt_var in out and bundle_dirs:
                kept = [p for p in out[qt_var].split(sep) if p and not _is_in_bundle_dir(p, bundle_dirs)]
                if kept:
                    out[qt_var] = sep.join(kept)
                else:
                    out.pop(qt_var, None)

    if extra:
        out.update(extra)
    return out


def subprocess_env_kwargs(
    env: Optional[Mapping[str, str]] = None,
    extra: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Return ``{'env': ...}`` when cleaned/custom env is needed, else ``{}``."""
    cleaned = clean_subprocess_env(env=env, extra=extra)
    return {"env": cleaned} if cleaned is not None else {}


_VALID_EXT_RE = re.compile(r"^\.(?:[a-z][a-z0-9]{0,9}|7z|3gp|3g2)$")

_KNOWN_COMMON_EXTS = frozenset({
    # Images
    ".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".gif", ".webp", ".bmp", ".tiff", ".tif",
    ".avif", ".heic", ".heif", ".apng", ".svg", ".ico", ".raw", ".cr2", ".nef", ".dng",
    # Videos
    ".mp4", ".m4v", ".mkv", ".webm", ".mov", ".avi", ".flv", ".wmv", ".mpg", ".mpeg",
    ".ts", ".m2ts", ".3gp", ".3g2", ".ogv", ".m3u8",
    # Audio
    ".mp3", ".wav", ".flac", ".ogg", ".oga", ".m4a", ".aac", ".opus", ".wma", ".aiff", ".mid", ".midi",
    # Archives
    ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso", ".cbz", ".cbr", ".zst", ".lz4", ".cab",
    # Art / Documents / 3D / Software
    ".pdf", ".psd", ".psb", ".clip", ".sai", ".sai2", ".kra", ".mdp", ".ai", ".eps", ".procreate",
    ".abr", ".brushset", ".sut", ".txt", ".md", ".rtf", ".doc", ".docx", ".xls", ".xlsx", ".csv",
    ".json", ".xml", ".html", ".htm", ".epub", ".mobi", ".swf", ".fla", ".blend", ".fbx", ".obj",
    ".stl", ".glb", ".gltf", ".vrm", ".pmx", ".pmd", ".unitypackage", ".apk", ".exe", ".msi", ".dmg",
    ".bin", ".torrent", ".srt", ".ass", ".vtt", ".lrc", ".ttf", ".otf",
})


def extract_valid_extension(path_or_url: str) -> str:
    """Return a clean lowercase file extension (e.g. '.zip') from a path or URL, or '' if none/invalid."""
    if not path_or_url:
        return ""
    clean = str(path_or_url).split("#", 1)[0].split("?", 1)[0].strip().rstrip(".,;!?")
    if not clean:
        return ""
    base = clean.replace("\\", "/").rsplit("/", 1)[-1]
    if not base or "." not in base:
        return ""
    _, ext = os.path.splitext(base)
    ext_low = ext.lower()
    if _VALID_EXT_RE.fullmatch(ext_low):
        return ext_low
    return ""


def ensure_filename_extension(raw_name: str, source_path: str = "", mime_ext: str = "") -> str:
    """Ensure `raw_name` carries a real file extension derived from `source_path` or `mime_ext` when missing.

    Handles server attachments whose display name omits the extension (e.g. name='HanSongYi',
    path='/173/10/...124.zip' -> 'HanSongYi.zip') or contains non-extension dots such as version
    numbers ('Pack v1.2' + '...zip' -> 'Pack v1.2.zip'), without modifying valid extensions.
    """
    name = str(raw_name or "").strip().rstrip(".,;!?")
    path_ext = extract_valid_extension(source_path)
    m_ext = str(mime_ext or "").strip().lower()
    if m_ext and not m_ext.startswith("."):
        m_ext = "." + m_ext
    if m_ext and not _VALID_EXT_RE.fullmatch(m_ext):
        m_ext = ""
    fallback_ext = path_ext or m_ext
    if not name:
        return fallback_ext
    if not fallback_ext:
        return name

    _, cur_ext_raw = os.path.splitext(name)
    cur_ext = cur_ext_raw.lower()
    if not cur_ext:
        return f"{name}{fallback_ext}"
    if cur_ext == fallback_ext:
        return name
    if not _VALID_EXT_RE.fullmatch(cur_ext):
        src_raw_ext = os.path.splitext(str(source_path or "").split("#", 1)[0].split("?", 1)[0])[1].lower()
        if src_raw_ext and src_raw_ext == cur_ext:
            return name
        return f"{name}{fallback_ext}"
    if path_ext in _KNOWN_COMMON_EXTS and cur_ext not in _KNOWN_COMMON_EXTS:
        return f"{name}{path_ext}"
    return name
