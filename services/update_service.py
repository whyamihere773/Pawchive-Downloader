"""
Pawchive Downloader — update checks and shared update rules.

Used by the app (to check for updates and start the updater) and by the updater itself
(to install them). Standard library only: it must load in the updater before anything else,
on every Linux distribution and on Windows.

Versions are standardised for every kind of install:
  • the version number always comes from version.json ("1.2.1")
  • source checkouts also know their commit, shown as "1.2.1 (ad0390c)"

How updates are found:
  • release builds: the latest GitHub release, compared by version number, and only when the
    release has a download for this platform
  • source installs: GitHub's own comparison of the local commit with `main`; an update is offered
    only when the install is strictly behind (local commits or another branch never trigger it)
  • source installs without a known commit: version.json on `main`, compared by version number
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from typing import Any, Callable, Dict, List, Optional, Tuple
from core.path_utils import clean_subprocess_env, subprocess_env_kwargs
from services.update_proxy import (
    DIRECT_PROXY_SENTINEL,
    apply_proxy,
    get_active_proxy,
    get_active_proxy_source,
    get_saved_updater_proxy as _get_saved_updater_proxy_impl,
    get_saved_updater_proxy_raw as _get_saved_updater_proxy_raw_impl,
    http_get_bytes,
    http_stream_download,
    is_direct_override,
    normalize_proxy_url,
    resolve_proxy as _resolve_proxy_impl,
    resolve_proxy_with_source as _resolve_proxy_with_source_impl,
    save_updater_proxy as _save_updater_proxy_impl,
    set_active_proxy,
)

GITHUB_OWNER = "whyamihere773"
GITHUB_REPO = "Pawchive-Downloader"
GITHUB_BRANCH = "main"
USER_AGENT = "Pawchive-Downloader-Updater/2.0"

# Never touched by an update (top-level folder names / file names, compared in lower case)
PROTECTED_DIRS = {
    "config", "downloads", "temp", "logs", "data", "models", "scratch",
    "venv", ".venv", "env", ".git", ".idea", ".vscode", "__pycache__", ".update_backup",
}
PROTECTED_FILES = {
    "settings.json", "watchlist.json", "known.txt", "cookies.txt", "link_vault.json",
    "link_vault.json.bak", "storage_pools.json", "schedules.json", "download_archive.db",
    "credentials_vault.enc", ".credential_key", "history.json", "session.json", "recovery_journal.json",
    "download_archive.db-wal", "download_archive.db-shm", "download_archive.db.bak",
    "history.db", "history.db-wal", "history.db-shm", "history.json.migrated",
    "link_vault.db", "link_vault.db-wal", "link_vault.db-shm", "link_vault.json.migrated", "link_vault.json.bak.migrated",
    "watchlist.db", "watchlist.db-wal", "watchlist.db-shm", "watchlist.db.bak", "watchlist.json.migrated",
    "recovery_journal.db", "recovery_journal.db-wal", "recovery_journal.db-shm", "recovery_journal.json.migrated",
    ".env", ".env.local", ".install_manifest.json", ".pawchive_update_state.json",
}
UPDATE_STATE_FILE = ".pawchive_update_state.json"   # commit installed from an archive over a git checkout
INSTALL_MANIFEST = ".install_manifest.json"          # files the last update installed
BACKUP_DIR = ".update_backup"                        # old files kept until an update is confirmed




NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def resolve_proxy(app_dir: Optional[str] = None, plan: Optional[Dict[str, Any]] = None) -> str:
    """Finds configured proxy from plan, updater setting, settings.json, environment, git, or Windows system proxy."""
    return _resolve_proxy_impl(app_dir or get_app_dir(), plan)


def resolve_proxy_with_source(app_dir: Optional[str] = None, plan: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """Return `(proxy_url, source)` where `source` identifies explicit vs auto-detected proxies."""
    return _resolve_proxy_with_source_impl(app_dir or get_app_dir(), plan)


def get_saved_updater_proxy(app_dir: Optional[str] = None) -> str:
    """Read dedicated `updater_proxy_url` from `<app_dir>/config/settings.json`."""
    return _get_saved_updater_proxy_impl(app_dir or get_app_dir())


def get_saved_updater_proxy_raw(app_dir: Optional[str] = None) -> str:
    """Read normalized `updater_proxy_url` including `'direct'` when explicitly set."""
    return _get_saved_updater_proxy_raw_impl(app_dir or get_app_dir())


def save_updater_proxy(proxy_url: str, app_dir: Optional[str] = None) -> str:
    """Normalize and save `updater_proxy_url` into `<app_dir>/config/settings.json`."""
    return _save_updater_proxy_impl(proxy_url, app_dir or get_app_dir())



# ── Paths & platform ────────────────────────────────────────────────────────
def is_compiled() -> bool:
    """True when running as a packaged build (PyInstaller) rather than from source."""
    return bool(getattr(sys, "frozen", False))


def get_app_dir() -> str:
    """The installation root (real folder of the executable even via symlink, or project root from source)."""
    if is_compiled():
        return os.path.dirname(os.path.realpath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def platform_key() -> str:
    """'windows', 'linux' or 'other'. macOS isn't a supported update target."""
    if sys.platform == "win32":
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    return "other"


def edition(is_source: bool) -> str:
    """Which kind of install this is: 'windows', 'linux', 'macos' (compiled builds) or 'source'."""
    if is_source:
        return "source"
    key = platform_key()
    return "macos" if key == "other" and sys.platform == "darwin" else key


def detect_package_manager(app_dir: Optional[str] = None) -> str:
    """Return 'flatpak', 'pacman', or '' when this install is externally package-managed."""
    if not sys.platform.startswith("linux"):
        return ""
    if os.environ.get("FLATPAK_ID") or os.path.exists("/.flatpak-info"):
        return "flatpak"
    if is_compiled():
        target = app_dir or get_app_dir()
        if os.path.isfile(os.path.join(target, ".pacman-managed")):
            return "pacman"
    return ""


def managed_update_hint(package_manager: str) -> str:
    """User-facing update guidance for read-only package-managed Linux installs."""
    if package_manager == "flatpak":
        return (
            "This install is managed by Flatpak (Experimental). "
            "Download the latest .flatpak bundle from the Release page to update."
        )
    if package_manager == "pacman":
        return (
            "This install is managed by pacman / AUR (Experimental). "
            "Update via your AUR helper or install the latest Arch package from the Release page."
        )
    return ""


def edition_label(is_source: bool, is_git: bool = False, package_manager: str = "") -> str:
    """What the user sees: 'Windows build', 'Linux build', 'Flatpak (Experimental)', 'Source code (git)'..."""
    if is_source:
        return "Source code (git)" if is_git else "Source code"
    if package_manager == "flatpak":
        return "Flatpak (Experimental)"
    if package_manager == "pacman":
        return "Arch / pacman (Experimental)"
    return {"windows": "Windows build", "linux": "Linux build", "macos": "macOS build"}.get(edition(False), "Build")


def is_protected(rel_path: str) -> bool:
    """rel_path uses '/' separators, relative to the app folder."""
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p and p != "."]
    if not parts:
        return True
    if [p.lower() for p in parts[:2]] == ["_internal", "logs"]:      # where older Windows builds kept logs
        return True
    return parts[0].lower() in PROTECTED_DIRS or parts[-1].lower() in PROTECTED_FILES


# ── Versions ────────────────────────────────────────────────────────────────
def parse_version(text: str) -> Tuple:
    """'v1.2.10-beta.2' -> comparable tuple. Releases sort after their pre-releases."""
    s = (text or "").strip().lstrip("vV")
    s = s.split("+", 1)[0]
    core, _, pre = s.partition("-")
    nums = []
    for part in core.split(".")[:4]:
        m = re.match(r"\d+", part)
        nums.append(int(m.group(0)) if m else 0)
    while len(nums) < 3:
        nums.append(0)
    pre_key: Tuple = (1,)
    if pre:
        pre_key = (0,) + tuple((0, int(p)) if p.isdigit() else (1, p) for p in re.split(r"[.\-]", pre))
    return tuple(nums) + pre_key


def is_newer(remote: str, local: str) -> bool:
    return bool(remote) and parse_version(remote) > parse_version(local or "0")


def _read_version_file(app_dir: str) -> Dict[str, Any]:
    try:
        with open(os.path.join(app_dir, "version.json"), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _safe_dir_arg(app_dir: str) -> str:
    """git -c safe.directory=<this folder>: git refuses checkouts owned by another user
    (WSL /mnt drives, Docker volumes, NTFS mounts). Only this folder is trusted."""
    return "safe.directory=" + os.path.abspath(app_dir).replace("\\", "/")


def git_command(
    app_dir: str,
    *args: str,
    proxy_url: str = "",
    force_direct: bool = False,
) -> List[str]:
    cmd = ["git", "-c", _safe_dir_arg(app_dir)]
    if force_direct:
        cmd.extend(["-c", "http.proxy=", "-c", "https.proxy="])
    elif proxy_url and proxy_url != DIRECT_PROXY_SENTINEL:
        cmd.extend(["-c", f"http.proxy={proxy_url}", "-c", f"https.proxy={proxy_url}"])
    cmd.extend(args)
    return cmd


def _git_head(app_dir: str) -> str:
    """Commit of the checkout: git if it works, else .git/HEAD (loose or packed refs)."""
    if shutil.which("git"):
        try:
            res = subprocess.run(git_command(app_dir, "rev-parse", "HEAD"), cwd=app_dir,
                                 capture_output=True, text=True, timeout=5,
                                 creationflags=NO_WINDOW, **subprocess_env_kwargs())
            sha = res.stdout.strip()
            if res.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", sha):
                return sha
        except (OSError, subprocess.SubprocessError):
            pass
    git_dir = os.path.join(app_dir, ".git")
    try:
        with open(os.path.join(git_dir, "HEAD"), "r", encoding="utf-8") as f:
            head = f.read().strip()
        if re.fullmatch(r"[0-9a-f]{40}", head):
            return head
        if head.startswith("ref:"):
            ref = head[4:].strip()
            ref_path = os.path.join(git_dir, *ref.split("/"))
            if os.path.exists(ref_path):
                with open(ref_path, "r", encoding="utf-8") as rf:
                    sha = rf.read().strip()
                    return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else ""
            packed = os.path.join(git_dir, "packed-refs")
            if os.path.exists(packed):
                with open(packed, "r", encoding="utf-8") as pf:
                    for line in pf:
                        parts = line.strip().split(" ", 1)
                        if len(parts) == 2 and parts[1] == ref and re.fullmatch(r"[0-9a-f]{40}", parts[0]):
                            return parts[0]
    except OSError:
        pass
    return ""


def git_branch(app_dir: str) -> str:
    """Current branch name ('' when detached or unknown)."""
    try:
        with open(os.path.join(app_dir, ".git", "HEAD"), "r", encoding="utf-8") as f:
            head = f.read().strip()
        if head.startswith("ref: refs/heads/"):
            return head[len("ref: refs/heads/"):]
    except OSError:
        pass
    return ""


def get_local_version_info() -> Dict[str, Any]:
    """{"version", "commit", "short_commit", "is_git", "display", ...} for this install."""
    app_dir = get_app_dir()
    data = _read_version_file(app_dir)
    info: Dict[str, Any] = {
        "version": str(data.get("version") or "0.0.0"),
        "date": str(data.get("date") or ""),
        "commit": "",
        "short_commit": "",
        "is_git": False,
        "is_source": not is_compiled(),
        "branch": "",
    }
    if info["is_source"]:
        if os.path.isdir(os.path.join(app_dir, ".git")):
            info["is_git"] = True
            info["branch"] = git_branch(app_dir)
            info["commit"] = _git_head(app_dir)
        # An archive update over a git checkout records the commit it really installed
        try:
            with open(os.path.join(app_dir, UPDATE_STATE_FILE), "r", encoding="utf-8") as f:
                state = json.load(f)
            installed = str(state.get("installed_commit", "")).strip()
            if installed and (not info["commit"] or state.get("replaced_over_head") == info["commit"]):
                info["commit"] = installed
                info["from_update_state"] = True
        except (OSError, ValueError):
            pass
        info["short_commit"] = info["commit"][:7]
    info["display"] = version_display(info["version"], info["short_commit"])
    pkg_mgr = detect_package_manager(app_dir) if not info["is_source"] else ""
    info["package_manager"] = pkg_mgr
    info["can_self_update"] = not bool(pkg_mgr)
    info["edition"] = edition(info["is_source"])
    info["edition_label"] = edition_label(info["is_source"], info["is_git"], package_manager=pkg_mgr)
    return info


def version_display(version: str, short_commit: str = "") -> str:
    """'1.2.1' for releases, '1.2.1 (ad0390c)' for source checkouts."""
    v = (version or "").lstrip("vV") or "?"
    return f"{v} ({short_commit})" if short_commit else v


# ── GitHub ──────────────────────────────────────────────────────────────────
def _github_headers(accept: str = "application/vnd.github+json") -> Dict[str, str]:
    headers = {"User-Agent": USER_AGENT, "Accept": accept}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token.strip()}"
    return headers


def _default_diag_log(msg: str) -> None:
    try:
        from core.logger import logger
        logger.debug(f"[Updater] {msg}", category="system")
    except Exception:
        pass


def _get_json(url: str, timeout: float, on_log: Optional[Callable[[str], None]] = None) -> Any:
    raw, _ = http_get_bytes(url, headers=_github_headers(), timeout=timeout, on_log=on_log or _default_diag_log)
    return json.loads(raw.decode("utf-8"))


def _http_error_text(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        if e.code in (403, 429):
            return "GitHub is limiting requests right now. Try again in a few minutes."
        if e.code == 404:
            return "Not found on GitHub."
        return f"GitHub answered {e.code}."
    low = str(e).lower()
    if "socks" in low and ("missing dependencies" in low or "invalidschema" in low):
        return "SOCKS5 proxy support requires PySocks (`pip install PySocks`) or use an HTTP proxy port."
    if isinstance(e, (urllib.error.URLError, TimeoutError)) or "timed out" in low or "timeout" in low or "proxy" in low or "connection" in low:
        return "Couldn't reach GitHub (HTTPS timeout/connection error). If you use a VPN/proxy, enter your proxy port or URL in Proxy settings and try again."
    return str(e) or e.__class__.__name__


def find_matching_release_asset(
    assets: list,
    platform: Optional[str] = None,
    package_manager: str = "",
) -> Dict[str, Any]:
    """The release file for this platform: {"url", "name", "size", "sha256"}, or {} if there's none."""
    plat = platform or platform_key()
    pkg_mgr = (package_manager or "").strip().lower()
    best, best_score = {}, 0
    for a in assets or []:
        name = str(a.get("name", "")).lower()
        url = a.get("browser_download_url", "")
        if not url:
            continue
        score = 0
        if plat == "windows":
            if "windows" in name or re.search(r"\bwin(64|32)?\b", name.replace("-", " ").replace("_", " ")):
                score += 20
            if any(k in name for k in ("linux", "darwin", "macos", "osx")):
                score -= 50
            score += 8 if name.endswith(".zip") else 0
        elif plat == "linux":
            if "linux" in name:
                score += 20
            if any(k in name for k in ("windows", "darwin", "macos", "osx")) or name.endswith(".exe"):
                score -= 50
            if pkg_mgr == "flatpak":
                score += 12 if name.endswith(".flatpak") else -50
            elif pkg_mgr == "pacman":
                score += 12 if name.endswith((".pkg.tar.zst", ".pkg.tar.xz")) else -50
            else:
                if name.endswith((".flatpak", ".pkg.tar.zst", ".pkg.tar.xz", ".pkgbuild", ".deb", ".rpm", ".appimage")):
                    score -= 50
                else:
                    score += 8 if name.endswith((".tar.gz", ".tgz")) else (3 if name.endswith(".zip") else -50)
        if score > best_score:
            digest = str(a.get("digest") or "")
            best_score = score
            best = {
                "url": url,
                "name": a.get("name", ""),
                "size": int(a.get("size") or 0),
                "sha256": digest.split(":", 1)[1].lower() if digest.lower().startswith("sha256:") else "",
            }
    return best


def check_for_updates(
    timeout: float = 12,
    proxy_url: str = "",
    on_log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Ask GitHub whether this install can be updated. Never raises."""
    log_fn = on_log or _default_diag_log
    norm_arg = normalize_proxy_url(proxy_url)
    if norm_arg == DIRECT_PROXY_SENTINEL:
        eff_proxy, eff_source = "", "direct"
    elif norm_arg:
        eff_proxy, eff_source = norm_arg, "explicit"
    else:
        eff_proxy, eff_source = resolve_proxy_with_source()
    # Isolated update proxy state — never mutates process-wide os.environ in the main app
    set_active_proxy(DIRECT_PROXY_SENTINEL if eff_source == "direct" else eff_proxy, source=eff_source)
    local = get_local_version_info()
    pkg_mgr = local.get("package_manager", "")
    res: Dict[str, Any] = {
        "update_available": False,
        "local_version": local["version"],
        "local_display": local["display"],
        "edition": local["edition"],
        "edition_label": local["edition_label"],
        "package_manager": pkg_mgr,
        "can_self_update": local.get("can_self_update", True),
        "update_hint": managed_update_hint(pkg_mgr),
        "remote_version": "",
        "remote_display": "",
        "commits_behind": 0,
        "notes": "",
        "download_url": "",
        "sha256": "",
        "size": 0,
        "commit": "",
        "branch": GITHUB_BRANCH,
        "published_at": "",
        "release_url": "",
        "message": "",
        "error": "",
        "proxy_url": eff_proxy,
        "proxy_source": eff_source,
        "kind": "release" if not local["is_source"] else ("source-git" if local["is_git"] else "source-archive"),
    }
    base = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}"
    try:
        if not local["is_source"]:
            return _check_release(res, local, base, timeout, log_fn=log_fn)
        return _check_source(res, local, base, timeout, log_fn=log_fn)
    except Exception as e:  # network / JSON trouble: log exact cause, never crash the app
        log_fn(
            f"Update check failed (kind={res['kind']}, proxy={eff_proxy or 'direct'}, "
            f"source={eff_source or 'none'}): {type(e).__name__}: {e}"
        )
        res["error"] = _http_error_text(e)
        return res


def _check_release_html(res: Dict[str, Any], local: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    """Fallback when api.github.com is rate limited or unreachable.
    Discovers release tag via redirect and downloads assets without consuming REST quota."""
    tag_url = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
    _, final_url = http_get_bytes(tag_url, headers=_github_headers("text/html,application/xhtml+xml"), timeout=timeout)

    tag = final_url.rstrip("/").split("/")[-1].strip()
    if not tag or not tag.lower().startswith("v"):
        raise ValueError(f"Could not resolve release tag from {final_url}")

    clean_ver = tag.lstrip("vV")
    res.update({
        "remote_version": clean_ver,
        "remote_display": clean_ver,
        "release_url": f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/tag/{tag}",
    })

    if not is_newer(tag, local["version"]):
        res["message"] = "You're running the latest version."
        return res

    # Extract assets from expanded_assets fragment (served on github.com web, no REST API limit)
    assets = []
    try:
        assets_url = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/expanded_assets/{tag}"
        assets_raw, _ = http_get_bytes(assets_url, headers=_github_headers("text/html"), timeout=timeout)
        html = assets_raw.decode("utf-8", errors="ignore")

        for block in re.findall(r'<li[^>]*>(.*?)</li>', html, re.DOTALL):
            link_m = re.search(r'href="([^"]+/releases/download/[^"]+/([^"]+))"', block)
            if not link_m:
                continue
            url_path, filename = link_m.group(1), link_m.group(2)
            digest_m = re.search(r'sha256:([0-9a-fA-F]{64})', block)
            digest = f"sha256:{digest_m.group(1)}" if digest_m else ""
            assets.append({
                "name": filename,
                "browser_download_url": f"https://github.com{url_path}" if url_path.startswith("/") else url_path,
                "digest": digest,
                "size": 0,
            })
    except Exception:
        pass

    # Safety convention fallback if expanded_assets didn't parse
    pkg_mgr = local.get("package_manager", "")
    if not assets:
        plat = platform_key()
        if plat == "windows":
            conv_name = f"Pawchive-Downloader-{tag}-Windows.zip"
        elif pkg_mgr == "flatpak":
            conv_name = f"Pawchive-Linux-{tag}-Flatpak-Experimental-x86_64.flatpak"
        elif pkg_mgr == "pacman":
            conv_name = f"Pawchive-Linux-{tag}-Arch-Experimental-x86_64.pkg.tar.zst"
        else:
            conv_name = f"Pawchive-Linux-{tag}-Portable-x86_64.tar.gz"
        assets.append({
            "name": conv_name,
            "browser_download_url": f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases/download/{tag}/{conv_name}",
            "digest": "",
            "size": 0,
        })

    asset = find_matching_release_asset(assets, package_manager=pkg_mgr)
    if not asset:
        res["message"] = f"Version {res['remote_version']} is out, but it has no download for this system yet."
        return res

    # Retrieve notes & release date from version.json on raw.githubusercontent.com (Fastly CDN, zero API quota)
    try:
        raw_url = f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}/main/version.json"
        raw_bytes, _ = http_get_bytes(raw_url, headers=_github_headers("application/json"), timeout=timeout)
        raw_data = json.loads(raw_bytes.decode("utf-8"))
        for entry in raw_data.get("history", []):
            if str(entry.get("version", "")).strip() == clean_ver:
                res["notes"] = entry.get("notes", "")
                res["published_at"] = entry.get("date", "")
                break
        if not res["published_at"] and str(raw_data.get("version", "")).strip() == clean_ver:
            res["published_at"] = raw_data.get("date", "")
    except Exception:
        pass

    res.update({
        "update_available": True,
        "download_url": asset["url"],
        "sha256": asset["sha256"],
        "size": asset["size"],
    })
    return res


def _check_release(
    res: Dict[str, Any],
    local: Dict[str, Any],
    base: str,
    timeout: float,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    diag = log_fn or _default_diag_log
    try:
        data = _get_json(f"{base}/releases/latest", timeout, on_log=diag)
        tag = str(data.get("tag_name", "")).strip()
        res.update({
            "remote_version": tag.lstrip("vV"),
            "remote_display": tag.lstrip("vV"),
            "notes": data.get("body", "") or "",
            "published_at": data.get("published_at", "") or "",
            "release_url": data.get("html_url", "") or "",
        })
        if not is_newer(tag, local["version"]):
            res["message"] = "You're running the latest version."
            return res
        asset = find_matching_release_asset(data.get("assets", []), package_manager=local.get("package_manager", ""))
        if not asset:
            res["message"] = f"Version {res['remote_version']} is out, but it has no download for this system yet."
            return res
        res.update({"update_available": True, "download_url": asset["url"], "sha256": asset["sha256"], "size": asset["size"]})
        return res
    except Exception as e:
        diag(f"GitHub REST releases/latest failed ({type(e).__name__}: {e}); trying HTML release fallback.")
        try:
            return _check_release_html(res, local, timeout)
        except Exception as html_err:
            diag(f"GitHub HTML release fallback also failed ({type(html_err).__name__}: {html_err}).")
            raise e


def _check_source_fallback(res: Dict[str, Any], local: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    """Fallback for source installs when api.github.com is rate limited or unreachable."""
    app_dir = get_app_dir()
    remote_sha = ""
    p_url = get_active_proxy()
    force_direct = (get_active_proxy_source() == "direct")
    if shutil.which("git"):
        try:
            ls_res = subprocess.run(
                git_command(
                    app_dir,
                    "ls-remote",
                    f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}.git",
                    f"refs/heads/{GITHUB_BRANCH}",
                    proxy_url=p_url,
                    force_direct=force_direct,
                ),
                cwd=app_dir, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW,
                **subprocess_env_kwargs(),
            )
            if ls_res.returncode == 0 and ls_res.stdout.strip():
                remote_sha = ls_res.stdout.strip().split()[0]
        except Exception:
            pass

    raw_url = f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}/{GITHUB_BRANCH}/version.json"
    raw_ver, notes, published_at = "", "", ""
    try:
        raw_bytes, _ = http_get_bytes(raw_url, headers=_github_headers("application/json"), timeout=timeout)
        raw_data = json.loads(raw_bytes.decode("utf-8"))
        raw_ver = str(raw_data.get("version", "")).strip()
        published_at = str(raw_data.get("date", "")).strip()
        for entry in raw_data.get("history", []):
            if entry.get("version") == raw_ver:
                notes = entry.get("notes", "")
                break
    except Exception:
        pass

    if remote_sha:
        res["commit"] = remote_sha
        res["download_url"] = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/archive/{remote_sha}.zip"
    else:
        res["download_url"] = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/archive/refs/heads/{GITHUB_BRANCH}.zip"

    res["remote_version"] = raw_ver or local["version"]
    res["published_at"] = published_at
    res["notes"] = notes
    res["release_url"] = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/commits/{GITHUB_BRANCH}"

    local_sha = local.get("commit", "")
    if local_sha and remote_sha and local_sha == remote_sha:
        res["message"] = "You're running the latest version."
        res["remote_display"] = version_display(res["remote_version"], remote_sha[:7])
        return res

    newer = is_newer(res["remote_version"], local["version"])
    if not newer and local_sha and remote_sha and local_sha == remote_sha:
        res["message"] = "You're running the latest version."
        return res

    if newer or (local_sha and remote_sha and local_sha != remote_sha):
        res["update_available"] = True
        res["commits_behind"] = 1
        res["remote_display"] = res["remote_version"] if newer else f"{res['remote_version']} (new commits)"
        return res

    res["message"] = "You're running the latest version."
    return res


def _check_source(
    res: Dict[str, Any],
    local: Dict[str, Any],
    base: str,
    timeout: float,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    diag = log_fn or _default_diag_log
    try:
        head = _get_json(f"{base}/commits/{GITHUB_BRANCH}", timeout, on_log=diag)
        remote_sha = str(head.get("sha", ""))
        res["commit"] = remote_sha
        res["published_at"] = head.get("commit", {}).get("committer", {}).get("date", "") or ""
        res["release_url"] = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/commits/{GITHUB_BRANCH}"
        try:
            remote_ver = str(_get_json(f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}/{remote_sha}/version.json", timeout).get("version", ""))
        except Exception:
            remote_ver = ""
        res["remote_version"] = remote_ver or local["version"]
        res["download_url"] = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/archive/{remote_sha}.zip"

        local_sha = local["commit"]
        if local_sha and local_sha == remote_sha:
            res["message"] = "You're running the latest version."
            res["remote_display"] = version_display(res["remote_version"], remote_sha[:7])
            return res

        behind = None
        if local_sha:
            try:
                cmp = _get_json(f"{base}/compare/{local_sha}...{GITHUB_BRANCH}", timeout)
                status = cmp.get("status")
                if status == "ahead":          # main has commits this install doesn't
                    behind = int(cmp.get("ahead_by") or 0)
                    msgs = [c.get("commit", {}).get("message", "").splitlines()[0] for c in (cmp.get("commits") or [])]
                    res["notes"] = "\n".join(f"• {m}" for m in reversed(msgs[-12:]) if m)
                elif status in ("identical", "behind"):
                    behind = 0                 # same, or this install has extra commits
                else:                          # "diverged": local work on top of an older base
                    res["message"] = "Your copy has its own changes on top of an older version; update it with git."
                    return res
            except urllib.error.HTTPError as e:
                if e.code != 404:              # 404: a local-only commit GitHub doesn't know
                    raise
        if behind is None:
            behind = 1 if is_newer(remote_ver, local["version"]) else 0

        if behind <= 0:
            res["message"] = "You're running the latest version."
            return res
        if local["is_git"] and local.get("branch") not in ("", GITHUB_BRANCH):
            res["message"] = f"You're on the '{local['branch']}' branch; switch to '{GITHUB_BRANCH}' or update with git."
            return res

        res["update_available"] = True
        res["commits_behind"] = behind
        if is_newer(res["remote_version"], local["version"]):
            res["remote_display"] = res["remote_version"]
        else:
            res["remote_display"] = f"{res['remote_version']} + {behind} new change{'s' if behind != 1 else ''}"
        if not res["notes"]:
            res["notes"] = head.get("commit", {}).get("message", "") or ""
        return res
    except Exception as e:
        diag(f"GitHub REST source check failed ({type(e).__name__}: {e}); trying git/raw fallback.")
        try:
            return _check_source_fallback(res, local, timeout)
        except Exception as fb_err:
            diag(f"GitHub source fallback also failed ({type(fb_err).__name__}: {fb_err}).")
            raise e



# ── Archives ────────────────────────────────────────────────────────────────
def fs_path(path: str) -> str:
    """Return an extended-length Windows path (\\\\?\\...) so deep trees bypass MAX_PATH."""
    if sys.platform != "win32" or not path:
        return path
    if path.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    abs_p = os.path.abspath(path)
    if abs_p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_p[2:]
    if len(abs_p) >= 2 and abs_p[1] == ":":
        return "\\\\?\\" + abs_p
    return abs_p


def safe_extract(archive_path: str, dest_dir: str) -> None:
    """Extract a .zip / .tar.* refusing anything that would land outside dest_dir
    (absolute paths, '..', links pointing outside, device files). Raises ValueError."""
    dest = os.path.realpath(dest_dir)
    fs_archive = fs_path(archive_path)
    fs_dest = fs_path(dest)

    def inside(path: str) -> bool:
        p = os.path.realpath(os.path.join(dest, path))
        return p == dest or p.startswith(dest + os.sep)

    if zipfile.is_zipfile(fs_archive):
        with zipfile.ZipFile(fs_archive) as zf:
            bad = zf.testzip()
            if bad:
                raise ValueError(f"The download is damaged ({bad}).")
            for m in zf.infolist():
                if os.path.isabs(m.filename) or m.filename.startswith(("/", "\\")) or not inside(m.filename):
                    raise ValueError(f"Unsafe path in the update package: {m.filename}")
            zf.extractall(fs_dest)
        return
    if tarfile.is_tarfile(fs_archive):
        with tarfile.open(fs_archive, "r:*") as tf:
            members = []
            for m in tf.getmembers():
                if m.isdev() or m.isfifo():
                    continue
                if os.path.isabs(m.name) or not inside(m.name):
                    raise ValueError(f"Unsafe path in the update package: {m.name}")
                if m.issym() and (os.path.isabs(m.linkname) or not inside(os.path.join(os.path.dirname(m.name), m.linkname))):
                    raise ValueError(f"Unsafe link in the update package: {m.name}")
                if m.islnk() and not inside(m.linkname):
                    raise ValueError(f"Unsafe link in the update package: {m.name}")
                members.append(m)
            if hasattr(tarfile, "data_filter"):        # Python 3.12+ and security backports
                tf.extractall(fs_dest, members=members, filter="data")
            else:
                tf.extractall(fs_dest, members=members)
        return
    raise ValueError("The download isn't a zip or tar archive.")


# ── Starting the updater ────────────────────────────────────────────────────
def build_update_plan(info: Dict[str, Any]) -> Dict[str, Any]:
    """Everything the updater needs, so it never has to guess."""
    app_dir = get_app_dir()
    saved_raw = get_saved_updater_proxy_raw(app_dir)
    if saved_raw == DIRECT_PROXY_SENTINEL or info.get("proxy_source") == "direct":
        plan_proxy = DIRECT_PROXY_SENTINEL
    else:
        plan_proxy = info.get("proxy_url") or resolve_proxy(app_dir)
    return {
        "version": 2,
        "target_dir": app_dir,
        "pid": os.getpid(),
        "proxy_url": plan_proxy,
        "kind": info.get("kind", "release"),
        "is_source": not is_compiled(),
        "download_url": info.get("download_url", ""),
        "sha256": info.get("sha256", ""),
        "size": int(info.get("size") or 0),
        "commit": info.get("commit", ""),
        "branch": info.get("branch", GITHUB_BRANCH),
        "from_display": info.get("local_display", ""),
        "edition": info.get("edition") or edition(not is_compiled()),
        "edition_label": info.get("edition_label") or edition_label(not is_compiled()),
        "to_display": info.get("remote_display", "") or info.get("remote_version", ""),
        "to_version": info.get("remote_version", ""),
        "notes": (info.get("notes", "") or "")[:6000],
        "python_exe": sys.executable if not is_compiled() else "",
        "app_executable": os.path.abspath(sys.executable) if is_compiled() else "",
        "software_render": os.environ.get("QT_QUICK_BACKEND", "").strip().lower() == "software",
        "repo_url": f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}.git",
        "created": time.time(),
    }


def updater_command(app_dir: str, python_exe: str = "") -> List[str]:
    """How to start the updater for this install."""
    if is_compiled():
        exe = os.path.join(app_dir, "updater.exe" if sys.platform == "win32" else "updater")
        if not os.path.exists(exe):
            raise FileNotFoundError("The updater program is missing from the install folder.")
        return [exe]
    script = os.path.join(app_dir, "updater.py")
    if not os.path.exists(script):
        raise FileNotFoundError("updater.py is missing from the app folder.")
    return [gui_python(python_exe or sys.executable), script]


def gui_python(python_exe: str) -> str:
    """On Windows prefer pythonw.exe next to python.exe, so no console window pops up."""
    if sys.platform == "win32" and python_exe.lower().endswith("python.exe"):
        cand = python_exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.exists(cand):
            return cand
    return python_exe


# Console tools (git, pip) started from the window app: no console window flashing up on Windows


def detached_popen_kwargs() -> Dict[str, Any]:
    kw: Dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "close_fds": True}
    if sys.platform == "win32":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    return kw


def launch_updater(info: Dict[str, Any]) -> str:
    """Write the update plan to a private folder and start the updater. Returns the plan path.
    The caller then closes the app normally; the updater waits for it to exit."""
    if not info.get("update_available"):
        raise RuntimeError("There's no update to install.")
    pkg_mgr = info.get("package_manager") or detect_package_manager()
    if pkg_mgr or info.get("can_self_update") is False:
        raise RuntimeError(
            managed_update_hint(pkg_mgr)
            or "This install is managed by a package manager and cannot self-update."
        )
    plan = build_update_plan(info)
    plan_dir = tempfile.mkdtemp(prefix="pawchive_plan_")
    plan_path = os.path.join(plan_dir, "plan.json")
    with open(plan_path, "w", encoding="utf-8") as f:
        json.dump(plan, f, indent=1)
    cmd = updater_command(plan["target_dir"], plan["python_exe"]) + ["--plan", plan_path]
    if plan.get("software_render"):
        cmd.append("--software-render")
    # Run with cwd=plan_dir (temp folder) so updater never holds a working-directory lock on target_dir
    subprocess.Popen(cmd, cwd=plan_dir, **detached_popen_kwargs(), **subprocess_env_kwargs())
    return plan_path


def cleanup_update_leftovers(app_dir: Optional[str] = None, max_age_hours: float = 12.0) -> None:
    """Remove old update backups and stale temp folders. Only touches the updater's own folders."""
    app_dir = app_dir or get_app_dir()
    backup_root = fs_path(os.path.join(app_dir, BACKUP_DIR))
    if os.path.isdir(backup_root):
        for name in os.listdir(backup_root):
            shutil.rmtree(fs_path(os.path.join(backup_root, name)), ignore_errors=True)
        try:
            os.rmdir(backup_root)
        except OSError:
            pass
    tmp_roots = [tempfile.gettempdir()]
    if sys.platform.startswith("linux"):
        xdg_cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
        tmp_roots.append(os.path.join(xdg_cache, "pawchive-updater"))
    cutoff = time.time() - max_age_hours * 3600
    for tmp in tmp_roots:
        if not os.path.isdir(tmp):
            continue
        try:
            for name in os.listdir(tmp):
                if name.startswith(("pawchive_plan_", "pawchive_update_", "pawchive_updater_run_")):
                    p = fs_path(os.path.join(tmp, name))
                    try:
                        done_marker = os.path.join(p, ".pawchive_stage_completed") if os.path.isdir(p) else ""
                        if (done_marker and os.path.exists(done_marker)) or os.path.getmtime(p) < cutoff:
                            if os.path.isdir(p):
                                shutil.rmtree(p, ignore_errors=True)
                            else:
                                os.remove(p)
                    except OSError:
                        pass
        except OSError:
            pass
