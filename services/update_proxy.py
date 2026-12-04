"""Updater proxy resolution, normalization, persistence, and HTTP/SOCKS transport helpers.

Keeps proxy support modular and under strict file-size limits for both `update_service`
and `update_installer`. Supports:
- Bare local port shorthand (`7890` or `:7890` -> `http://127.0.0.1:7890`)
- Host:port shorthand (`127.0.0.1:7890` -> `http://127.0.0.1:7890`)
- Full HTTP / HTTPS / SOCKS5 / SOCKS5h URLs
- Environment variable paste (`$env:HTTPS_PROXY = "http://127.0.0.1:7890"`)
- Automatic fallback to `requests` (for full HTTP/HTTPS/SOCKS5 proxy tunneling) or stdlib `urllib`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple

from core.path_utils import subprocess_env_kwargs

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_PROXY_ENV_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
_ACTIVE_PROXY: str = ""
_ENV_ASSIGN_RE = re.compile(
    r'^(?:\$env:|set\s+|export\s+)?(?:https?_proxy|all_proxy)\s*=\s*["\']?([^"\'\s;]+)["\']?',
    re.IGNORECASE,
)


def normalize_proxy_url(raw: str) -> str:
    """Normalize user-entered proxy strings, port shorthands, or env assignments into a clean proxy URL."""
    s = str(raw or "").strip()
    if not s:
        return ""
    m = _ENV_ASSIGN_RE.match(s)
    if m:
        s = m.group(1).strip()
    s = s.strip("\"'").strip()
    if not s:
        return ""
    # Port-only shorthand: "7890" or ":7890" -> "http://127.0.0.1:7890"
    port_cand = s[1:] if s.startswith(":") else s
    if port_cand.isdigit():
        port_num = int(port_cand)
        if 1 <= port_num <= 65535:
            return f"http://127.0.0.1:{port_num}"
        return ""
    if "://" not in s:
        return f"http://{s}"
    return s


def get_saved_updater_proxy(app_dir: str) -> str:
    """Read dedicated `updater_proxy_url` from `<app_dir>/config/settings.json`."""
    try:
        settings_path = os.path.join(app_dir, "config", "settings.json")
        if os.path.isfile(settings_path):
            with open(settings_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return normalize_proxy_url(str(data.get("updater_proxy_url") or ""))
    except Exception:
        pass
    return ""


def save_updater_proxy(proxy_url: str, app_dir: str) -> str:
    """Normalize and persist `updater_proxy_url` into `<app_dir>/config/settings.json`."""
    norm = normalize_proxy_url(proxy_url)
    try:
        cfg_dir = os.path.join(app_dir, "config")
        os.makedirs(cfg_dir, exist_ok=True)
        settings_path = os.path.join(cfg_dir, "settings.json")
        data: Dict[str, Any] = {}
        if os.path.isfile(settings_path):
            with open(settings_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                data = loaded
        data["updater_proxy_url"] = norm
        tmp_path = settings_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp_path, settings_path)
    except Exception:
        pass
    return norm


def resolve_proxy(app_dir: str, plan: Optional[Dict[str, Any]] = None) -> str:
    """Resolve effective updater proxy from plan, updater setting, app proxy, env, git, or Windows system proxy."""
    if plan and plan.get("proxy_url"):
        p = normalize_proxy_url(str(plan["proxy_url"]))
        if p:
            return p

    try:
        settings_path = os.path.join(app_dir, "config", "settings.json")
        if os.path.isfile(settings_path):
            with open(settings_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for key in ("updater_proxy_url", "proxy_url"):
                    p = normalize_proxy_url(str(data.get(key) or ""))
                    if p:
                        return p
    except Exception:
        pass

    for env_var in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        val = normalize_proxy_url(os.environ.get(env_var, ""))
        if val:
            return val

    if shutil.which("git"):
        try:
            res = subprocess.run(
                ["git", "config", "--get", "http.proxy"],
                capture_output=True, text=True, timeout=2, creationflags=NO_WINDOW,
                **subprocess_env_kwargs(),
            )
            if res.returncode == 0 and res.stdout.strip():
                p = normalize_proxy_url(res.stdout.strip())
                if p:
                    return p
        except Exception:
            pass

    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                if enabled:
                    server, _ = winreg.QueryValueEx(key, "ProxyServer")
                    if server:
                        server_str = str(server).strip()
                        if "=" in server_str:
                            for part in server_str.split(";"):
                                part = part.strip()
                                if part.lower().startswith("https="):
                                    return normalize_proxy_url(part[6:].strip())
                                if part.lower().startswith("http="):
                                    return normalize_proxy_url(part[5:].strip())
                        elif server_str:
                            return normalize_proxy_url(server_str)
        except Exception:
            pass

    return ""


def apply_proxy(proxy_url: str, *, clear_when_empty: bool = False) -> str:
    """Configure environment variables and urllib opener for HTTP/HTTPS/SOCKS proxy support."""
    global _ACTIVE_PROXY
    p = normalize_proxy_url(proxy_url)
    if not p:
        if clear_when_empty:
            _ACTIVE_PROXY = ""
            for env_name in _PROXY_ENV_KEYS:
                os.environ.pop(env_name, None)
            try:
                urllib.request.install_opener(urllib.request.build_opener())
            except Exception:
                pass
        return ""

    _ACTIVE_PROXY = p
    for env_name in _PROXY_ENV_KEYS:
        os.environ[env_name] = p

    try:
        if p.lower().startswith(("http://", "https://")):
            handler = urllib.request.ProxyHandler({"http": p, "https": p})
            urllib.request.install_opener(urllib.request.build_opener(handler))
        else:
            # urllib doesn't speak socks natively; keep default opener while requests handles SOCKS
            urllib.request.install_opener(urllib.request.build_opener())
    except Exception:
        pass
    return p


def get_active_proxy() -> str:
    return _ACTIVE_PROXY


def _requests_proxies(proxy_url: str = "") -> Optional[Dict[str, str]]:
    p = normalize_proxy_url(proxy_url) or _ACTIVE_PROXY
    if not p:
        return None
    return {"http": p, "https": p}


def http_get_bytes(
    url: str,
    headers: Dict[str, str],
    timeout: float = 15.0,
    proxy_url: str = "",
) -> Tuple[bytes, str]:
    """Fetch `url` returning `(content_bytes, final_url)` using `requests` (HTTP/SOCKS proxy safe) or `urllib`."""
    proxies = _requests_proxies(proxy_url)
    eff_timeout = max(float(timeout), 20.0 if proxies else float(timeout))
    try:
        import requests as _req  # type: ignore
    except Exception:
        _req = None

    if _req is not None:
        resp = _req.get(
            url,
            headers=headers,
            proxies=proxies,
            timeout=(min(eff_timeout, 25.0), eff_timeout),
            allow_redirects=True,
        )
        if resp.status_code >= 400:
            raise urllib.error.HTTPError(resp.url or url, resp.status_code, resp.reason or "", resp.headers, None)
        return resp.content, str(resp.url or url)

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
        return resp.read(), str(resp.geturl() or url)


def http_stream_download(
    url: str,
    dest: str,
    headers: Dict[str, str],
    *,
    timeout: float = 45.0,
    proxy_url: str = "",
    on_chunk: Optional[Callable[[bytes, int], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
) -> int:
    """Stream `url` to `dest` with full HTTP/HTTPS/SOCKS5 proxy support. Returns bytes written."""
    proxies = _requests_proxies(proxy_url)
    eff_timeout = max(float(timeout), 45.0 if proxies else float(timeout))
    try:
        import requests as _req  # type: ignore
    except Exception:
        _req = None

    done = 0
    if _req is not None:
        with _req.get(
            url,
            headers=headers,
            proxies=proxies,
            stream=True,
            timeout=(min(eff_timeout, 30.0), eff_timeout),
            allow_redirects=True,
        ) as resp:
            if resp.status_code >= 400:
                raise urllib.error.HTTPError(resp.url or url, resp.status_code, resp.reason or "", resp.headers, None)
            total = int(resp.headers.get("Content-Length") or 0)
            with open(dest, "wb") as out:
                for chunk in resp.iter_content(chunk_size=256 * 1024):
                    if is_cancelled and is_cancelled():
                        return -1
                    if not chunk:
                        continue
                    out.write(chunk)
                    done += len(chunk)
                    if on_chunk:
                        on_chunk(chunk, total)
        return done

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=eff_timeout) as resp, open(dest, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        while True:
            if is_cancelled and is_cancelled():
                return -1
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if on_chunk:
                on_chunk(chunk, total)
    return done
