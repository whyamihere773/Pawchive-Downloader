"""Updater proxy resolution, normalization, persistence, and HTTP/SOCKS transport helpers.

Keeps proxy support modular and under strict file-size limits for both `update_service`
and `update_installer`. Supports:
- Bare local port shorthand (`7890` or `:7890` -> `http://127.0.0.1:7890`)
- Host:port shorthand (`127.0.0.1:7890` -> `http://127.0.0.1:7890`)
- Full HTTP / HTTPS / SOCKS5 / SOCKS5h URLs
- Explicit `"direct"` / `"none"` / `"off"` override to bypass broken system/git/env proxies
- Environment variable paste (`$env:HTTPS_PROXY = "http://127.0.0.1:7890"`)
- Isolated per-request proxy sessions (`trust_env=False`) so updater proxies never pollute
  the main Downloader's `os.environ`
- Automatic direct-connection fallback when an auto-detected system/git/env proxy is dead
- Resumable HTTP `Range` streaming downloads + `certifi` CA bundle verification.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple

from core.path_utils import subprocess_env_kwargs

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DIRECT_PROXY_SENTINEL = "direct"
_DIRECT_TOKENS = {"direct", "none", "off", "no-proxy", "noproxy"}
_AUTO_PROXY_SOURCES = {"env", "git", "windows_registry"}
_PROXY_ENV_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
_ACTIVE_PROXY: str = ""
_ACTIVE_PROXY_SOURCE: str = ""
_ENV_ASSIGN_RE = re.compile(
    r'^(?:\$env:|set\s+|export\s+)?(?:https?_proxy|all_proxy)\s*=\s*["\']?([^"\'\s;]+)["\']?',
    re.IGNORECASE,
)


def _ssl_context() -> ssl.SSLContext:
    """Build an SSL context backed by `certifi` when available (fixes non-Ubuntu Linux PyInstaller builds)."""
    try:
        import certifi  # type: ignore
        cafile = certifi.where()
        if cafile and os.path.isfile(cafile):
            return ssl.create_default_context(cafile=cafile)
    except Exception:
        pass
    return ssl.create_default_context()


def is_direct_override(raw: str) -> bool:
    return str(raw or "").strip().strip("\"'").lower() in _DIRECT_TOKENS


def normalize_proxy_url(raw: str) -> str:
    """Normalize user-entered proxy strings, port shorthands, `'direct'`, or env assignments."""
    s = str(raw or "").strip()
    if not s:
        return ""
    m = _ENV_ASSIGN_RE.match(s)
    if m:
        s = m.group(1).strip()
    s = s.strip("\"'").strip()
    if not s:
        return ""
    if s.lower() in _DIRECT_TOKENS:
        return DIRECT_PROXY_SENTINEL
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
                raw = str(data.get("updater_proxy_url") or "")
                norm = normalize_proxy_url(raw)
                return "" if norm == DIRECT_PROXY_SENTINEL else norm
    except Exception:
        pass
    return ""


def get_saved_updater_proxy_raw(app_dir: str) -> str:
    """Return normalized `updater_proxy_url` including `'direct'` when explicitly set."""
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
    return "" if norm == DIRECT_PROXY_SENTINEL else norm


def resolve_proxy_with_source(app_dir: str, plan: Optional[Dict[str, Any]] = None) -> Tuple[str, str]:
    """Return `(effective_proxy_url, source)` where `source` identifies explicit vs auto-detected proxies."""
    if plan and plan.get("proxy_url"):
        p = normalize_proxy_url(str(plan["proxy_url"]))
        if p == DIRECT_PROXY_SENTINEL:
            return "", "direct"
        if p:
            return p, "plan"

    try:
        settings_path = os.path.join(app_dir, "config", "settings.json")
        if os.path.isfile(settings_path):
            with open(settings_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                upd_p = normalize_proxy_url(str(data.get("updater_proxy_url") or ""))
                if upd_p == DIRECT_PROXY_SENTINEL:
                    return "", "direct"
                if upd_p:
                    return upd_p, "updater_setting"
                app_p = normalize_proxy_url(str(data.get("proxy_url") or ""))
                if app_p == DIRECT_PROXY_SENTINEL:
                    return "", "direct"
                if app_p:
                    return app_p, "app_setting"
    except Exception:
        pass

    for env_var in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        val = normalize_proxy_url(os.environ.get(env_var, ""))
        if val and val != DIRECT_PROXY_SENTINEL:
            return val, "env"

    if shutil.which("git"):
        try:
            res = subprocess.run(
                ["git", "config", "--get", "http.proxy"],
                capture_output=True, text=True, timeout=2, creationflags=NO_WINDOW,
                **subprocess_env_kwargs(),
            )
            if res.returncode == 0 and res.stdout.strip():
                p = normalize_proxy_url(res.stdout.strip())
                if p and p != DIRECT_PROXY_SENTINEL:
                    return p, "git"
        except Exception:
            pass

    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            ) as key:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                if enabled:
                    server, _ = winreg.QueryValueEx(key, "ProxyServer")
                    if server:
                        server_str = str(server).strip()
                        if "=" in server_str:
                            for part in server_str.split(";"):
                                part = part.strip()
                                if part.lower().startswith("https="):
                                    cand = normalize_proxy_url(part[6:].strip())
                                    if cand and cand != DIRECT_PROXY_SENTINEL:
                                        return cand, "windows_registry"
                                if part.lower().startswith("http="):
                                    cand = normalize_proxy_url(part[5:].strip())
                                    if cand and cand != DIRECT_PROXY_SENTINEL:
                                        return cand, "windows_registry"
                        elif server_str:
                            cand = normalize_proxy_url(server_str)
                            if cand and cand != DIRECT_PROXY_SENTINEL:
                                return cand, "windows_registry"
        except Exception:
            pass

    return "", ""


def resolve_proxy(app_dir: str, plan: Optional[Dict[str, Any]] = None) -> str:
    """Resolve effective updater proxy URL (empty string when direct)."""
    p, _ = resolve_proxy_with_source(app_dir, plan)
    return p


def set_active_proxy(proxy_url: str, source: str = "") -> str:
    """Set the updater's isolated active proxy WITHOUT mutating process-wide `os.environ`."""
    global _ACTIVE_PROXY, _ACTIVE_PROXY_SOURCE
    norm = normalize_proxy_url(proxy_url)
    if norm == DIRECT_PROXY_SENTINEL:
        _ACTIVE_PROXY = ""
        _ACTIVE_PROXY_SOURCE = "direct"
        return ""
    _ACTIVE_PROXY = norm
    _ACTIVE_PROXY_SOURCE = source or ("explicit" if norm else "")
    return _ACTIVE_PROXY


def apply_proxy(proxy_url: str, *, clear_when_empty: bool = False) -> str:
    """Configure environment variables and urllib opener (used by standalone `updater` process)."""
    norm = normalize_proxy_url(proxy_url)
    is_direct = (norm == DIRECT_PROXY_SENTINEL)
    p = "" if is_direct else norm
    set_active_proxy(norm, source="direct" if is_direct else ("explicit" if p else ""))

    if not p:
        if clear_when_empty or is_direct:
            for env_name in _PROXY_ENV_KEYS:
                os.environ.pop(env_name, None)
            try:
                urllib.request.install_opener(urllib.request.build_opener())
            except Exception:
                pass
        return ""

    for env_name in _PROXY_ENV_KEYS:
        os.environ[env_name] = p

    try:
        if p.lower().startswith(("http://", "https://")):
            handler = urllib.request.ProxyHandler({"http": p, "https": p})
            urllib.request.install_opener(urllib.request.build_opener(handler))
        else:
            urllib.request.install_opener(urllib.request.build_opener())
    except Exception:
        pass
    return p


def get_active_proxy() -> str:
    return _ACTIVE_PROXY


def get_active_proxy_source() -> str:
    return _ACTIVE_PROXY_SOURCE


def _resolve_request_proxy(proxy_url: str = "", proxy_source: str = "") -> Tuple[str, str]:
    norm = normalize_proxy_url(proxy_url)
    if norm == DIRECT_PROXY_SENTINEL:
        return "", "direct"
    if norm:
        return norm, proxy_source or "explicit"
    return _ACTIVE_PROXY, proxy_source or _ACTIVE_PROXY_SOURCE


def _should_fallback_direct(err: Exception, p_url: str, p_source: str) -> bool:
    """Retry direct when an auto-detected proxy (env/git/registry) fails to connect."""
    if not p_url or p_source not in _AUTO_PROXY_SOURCES:
        return False
    if isinstance(err, urllib.error.HTTPError):
        return False
    return True


def _get_once(
    url: str,
    headers: Dict[str, str],
    eff_timeout: float,
    p_url: str,
) -> Tuple[bytes, str]:
    proxies = {"http": p_url, "https": p_url} if p_url else None
    try:
        import requests as _req  # type: ignore
    except Exception:
        _req = None

    if _req is not None:
        with _req.Session() as sess:
            sess.trust_env = False
            resp = sess.get(
                url,
                headers=headers,
                proxies=proxies,
                timeout=(min(eff_timeout, 25.0), eff_timeout),
                allow_redirects=True,
            )
            if resp.status_code >= 400:
                raise urllib.error.HTTPError(resp.url or url, resp.status_code, resp.reason or "", resp.headers, None)
            return resp.content, str(resp.url or url)

    ctx = _ssl_context()
    handlers: list = [urllib.request.HTTPSHandler(context=ctx)]
    if p_url and p_url.lower().startswith(("http://", "https://")):
        handlers.insert(0, urllib.request.ProxyHandler({"http": p_url, "https": p_url}))
    else:
        handlers.insert(0, urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers=headers)
    with opener.open(req, timeout=eff_timeout) as resp:
        return resp.read(), str(resp.geturl() or url)


def http_get_bytes(
    url: str,
    headers: Dict[str, str],
    timeout: float = 15.0,
    proxy_url: str = "",
    proxy_source: str = "",
    on_log: Optional[Callable[[str], None]] = None,
) -> Tuple[bytes, str]:
    """Fetch `url` with isolated proxy session and automatic direct fallback for stale auto-detected proxies."""
    p_url, p_src = _resolve_request_proxy(proxy_url, proxy_source)
    eff_timeout = max(float(timeout), 20.0 if p_url else float(timeout))
    try:
        return _get_once(url, headers, eff_timeout, p_url)
    except Exception as err:
        if _should_fallback_direct(err, p_url, p_src):
            if on_log:
                on_log(f"Auto-detected {p_src} proxy ({p_url}) failed ({err!r}); retrying direct connection.")
            return _get_once(url, headers, float(timeout), "")
        raise


def _stream_once(
    url: str,
    dest: str,
    headers: Dict[str, str],
    eff_timeout: float,
    p_url: str,
    *,
    resume_from: int = 0,
    on_chunk: Optional[Callable[[bytes, int], None]] = None,
    on_reset: Optional[Callable[[], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
) -> int:
    proxies = {"http": p_url, "https": p_url} if p_url else None
    req_headers = dict(headers)
    if resume_from > 0:
        req_headers["Range"] = f"bytes={resume_from}-"

    try:
        import requests as _req  # type: ignore
    except Exception:
        _req = None

    if _req is not None:
        with _req.Session() as sess:
            sess.trust_env = False
            with sess.get(
                url,
                headers=req_headers,
                proxies=proxies,
                stream=True,
                timeout=(min(eff_timeout, 30.0), eff_timeout),
                allow_redirects=True,
            ) as resp:
                if resp.status_code == 416 and resume_from > 0:
                    # Range not satisfiable -> restart from 0 cleanly
                    if on_reset:
                        on_reset()
                    return _stream_once(
                        url, dest, headers, eff_timeout, p_url,
                        resume_from=0, on_chunk=on_chunk, on_reset=on_reset, is_cancelled=is_cancelled,
                    )
                if resp.status_code >= 400:
                    raise urllib.error.HTTPError(resp.url or url, resp.status_code, resp.reason or "", resp.headers, None)

                is_partial = (resp.status_code == 206 and resume_from > 0)
                if not is_partial and resume_from > 0 and on_reset:
                    on_reset()
                done = resume_from if is_partial else 0
                rem_len = int(resp.headers.get("Content-Length") or 0)
                total = (resume_from + rem_len) if (is_partial and rem_len) else rem_len
                mode = "ab" if is_partial else "wb"
                with open(dest, mode) as out:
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

    ctx = _ssl_context()
    handlers: list = [urllib.request.HTTPSHandler(context=ctx)]
    if p_url and p_url.lower().startswith(("http://", "https://")):
        handlers.insert(0, urllib.request.ProxyHandler({"http": p_url, "https": p_url}))
    else:
        handlers.insert(0, urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers=req_headers)
    with opener.open(req, timeout=eff_timeout) as resp:
        code = getattr(resp, "status", None) or resp.getcode()
        is_partial = (code == 206 and resume_from > 0)
        if not is_partial and resume_from > 0 and on_reset:
            on_reset()
        done = resume_from if is_partial else 0
        rem_len = int(resp.headers.get("Content-Length") or 0)
        total = (resume_from + rem_len) if (is_partial and rem_len) else rem_len
        mode = "ab" if is_partial else "wb"
        with open(dest, mode) as out:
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


def http_stream_download(
    url: str,
    dest: str,
    headers: Dict[str, str],
    *,
    timeout: float = 45.0,
    proxy_url: str = "",
    proxy_source: str = "",
    resume: bool = False,
    on_chunk: Optional[Callable[[bytes, int], None]] = None,
    on_reset: Optional[Callable[[], None]] = None,
    on_log: Optional[Callable[[str], None]] = None,
    is_cancelled: Optional[Callable[[], bool]] = None,
) -> int:
    """Stream `url` to `dest` with Range resume, SOCKS5/HTTP proxy support, and auto-proxy direct fallback."""
    p_url, p_src = _resolve_request_proxy(proxy_url, proxy_source)
    eff_timeout = max(float(timeout), 45.0 if p_url else float(timeout))
    resume_from = 0
    if resume and os.path.isfile(dest):
        try:
            resume_from = max(0, os.path.getsize(dest))
        except OSError:
            resume_from = 0

    try:
        return _stream_once(
            url, dest, headers, eff_timeout, p_url,
            resume_from=resume_from, on_chunk=on_chunk, on_reset=on_reset, is_cancelled=is_cancelled,
        )
    except Exception as err:
        if _should_fallback_direct(err, p_url, p_src):
            if on_log:
                on_log(f"Auto-detected {p_src} proxy ({p_url}) failed ({err!r}); retrying download direct.")
            cur_resume = os.path.getsize(dest) if (resume and os.path.isfile(dest)) else 0
            return _stream_once(
                url, dest, headers, float(timeout), "",
                resume_from=cur_resume, on_chunk=on_chunk, on_reset=on_reset, is_cancelled=is_cancelled,
            )
        raise
