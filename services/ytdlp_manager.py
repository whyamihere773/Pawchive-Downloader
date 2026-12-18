"""
Embedded Streaming Downloader Subsystem
Manages automatic updating, binary resolution, and background execution of yt-dlp.
"""

import os
import sys
import time
import shutil
import threading
import subprocess
import requests
from typing import Optional, Callable, Tuple
from core.logger import logger
from core.bandwidth_limiter import bandwidth_limiter
from core.path_utils import subprocess_env_kwargs
from services.ytdlp_runner import (BATCH_PAUSED, CANCELLED, PAUSED, STALL_LIMIT_S, kill_tree,
                                   run_once)

# Browsers yt-dlp can read a sign-in from (Settings: "Use browser sign-in" for embedded videos)
COOKIE_BROWSERS = ("firefox", "chrome", "edge", "brave", "opera", "vivaldi", "chromium", "safari")
# yt-dlp's own messages when it can't read a browser's sign-in (not a video's "sign in to watch")
_COOKIE_ERRORS = ("cookie database", "cookies database", "decrypt with dpapi", "failed to decrypt",
                  "unsupported browser specified for cookies", "keyring")


def is_cookie_error(text: str) -> bool:
    """yt-dlp couldn't read the browser's sign-in (browser not installed, its cookie file locked or
    encrypted: Chrome, Edge and Brave on Windows lock theirs while open and newer ones encrypt it)."""
    t = (text or "").lower()
    return any(k in t for k in _COOKIE_ERRORS)


class YtDlpManager:
    """
    Manages the standalone yt-dlp.exe binary in the dependencies/ folder,
    handles automatic startup updates from GitHub, and executes media downloads
    with real-time progress callbacks and cancellation support.
    """

    GITHUB_LATEST_RELEASE_URL = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
    GITHUB_DIRECT_DOWNLOAD_URL = (
        "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
        if sys.platform == "win32"
        else "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp"
    )

    def __init__(self, base_dir: Optional[str] = None):
        self.binary_name = "yt-dlp.exe" if sys.platform == "win32" else "yt-dlp"
        if base_dir:
            self.base_dir = base_dir
            self.dependencies_dir = os.path.join(self.base_dir, "dependencies")
        else:
            from core.path_utils import get_dependencies_dir, get_base_dir
            self.base_dir = get_base_dir()
            self.dependencies_dir = get_dependencies_dir()

        self.exe_path = os.path.join(self.dependencies_dir, self.binary_name)
        self._update_in_progress = False
        self._lock = threading.Lock()
        self._active_processes: set = set()
        self._proc_lock = threading.Lock()
        self.cookies_browser = ""          # browser whose sign-in embedded videos use ("" = none)
        self._cookies_failed = ""          # that browser's sign-in couldn't be read (warned once)

    def set_cookies_browser(self, browser: str) -> None:
        browser = (browser or "").strip().lower()
        self.cookies_browser = browser if browser in COOKIE_BROWSERS else ""
        self._cookies_failed = ""

    def get_executable_path(self) -> str:
        """Returns path to yt-dlp executable, checking local dependencies or system PATH."""
        if os.path.exists(self.exe_path):
            return self.exe_path
        if sys.platform != "win32":
            system_bin = shutil.which(self.binary_name)
            if system_bin:
                return system_bin
        os.makedirs(self.dependencies_dir, exist_ok=True)
        return self.exe_path

    def is_binary_available(self) -> bool:
        """Checks if yt-dlp exists and is executable."""
        if os.path.exists(self.exe_path) and os.path.getsize(self.exe_path) > 1024 * 1024:
            return True
        if sys.platform != "win32" and shutil.which(self.binary_name):
            return True
        return False

    def download_latest_binary(self, force: bool = False) -> bool:
        """
        Downloads the latest official standalone yt-dlp binary from GitHub releases.
        """
        if not force and self.is_binary_available():
            return True

        os.makedirs(self.dependencies_dir, exist_ok=True)
        temp_exe = f"{self.exe_path}.{os.getpid()}_{threading.get_ident()}_{time.time_ns()}.tmp"
        logger.info(f"Downloading latest {self.binary_name} from GitHub to {self.dependencies_dir}...", category="ytdlp")

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "application/octet-stream, */*"
        }

        try:
            with requests.get(self.GITHUB_DIRECT_DOWNLOAD_URL, headers=headers, stream=True, timeout=60) as resp:
                resp.raise_for_status()
                total_bytes = int(resp.headers.get("content-length", 0))
                downloaded = 0

                with open(temp_exe, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=128 * 1024):
                        if chunk:
                            from core.statistics_manager import statistics_manager
                            f.write(chunk)
                            statistics_manager.record_download(len(chunk), category="media")
                            downloaded += len(chunk)

            got = os.path.getsize(temp_exe) if os.path.exists(temp_exe) else 0
            if total_bytes and got != total_bytes:
                logger.warning(f"yt-dlp download incomplete ({got} of {total_bytes} bytes); not installed.", category="ytdlp")
                os.remove(temp_exe)
                return False
            if got > 1024 * 1024 and not self._checksum_ok(temp_exe):
                os.remove(temp_exe)
                return False
            if got > 1024 * 1024:
                os.replace(temp_exe, self.exe_path)
                if sys.platform != "win32":
                    try:
                        os.chmod(self.exe_path, 0o755)
                    except Exception:
                        pass
                logger.success(f"{self.binary_name} successfully installed ({downloaded / (1024*1024):.2f} MB)", category="ytdlp")
                return True
            return False

        except Exception as e:
            if not self.is_binary_available():
                logger.error(f"Failed to download {self.binary_name}: {e}", category="ytdlp")
            if os.path.exists(temp_exe):
                try:
                    os.remove(temp_exe)
                except Exception:
                    pass
            return False

    def _checksum_ok(self, path: str) -> bool:
        """Compares the downloaded file with the SHA-256 list yt-dlp publishes with each release.
        When the list can't be fetched the file is accepted (it came over HTTPS from GitHub)."""
        import hashlib
        try:
            r = requests.get("https://github.com/yt-dlp/yt-dlp/releases/latest/download/SHA2-256SUMS", timeout=20)
            if r.status_code != 200:
                return True
            expected = ""
            for line in r.text.splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1].lstrip("*") == self.binary_name:
                    expected = parts[0].lower()
                    break
            if not expected:
                return True
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            if h.hexdigest().lower() != expected:
                logger.error("The downloaded yt-dlp doesn't match its published checksum; it was not installed.", category="ytdlp")
                return False
            logger.debug("yt-dlp checksum verified.", category="ytdlp")
            return True
        except Exception as e:
            logger.debug(f"yt-dlp checksum check skipped: {e}", category="ytdlp")
            return True

    def update_binary_via_cli(self) -> bool:
        """
        Runs `yt-dlp.exe -U` to update in-place if binary already exists.
        """
        if not self.is_binary_available():
            return self.download_latest_binary()
        if not os.path.exists(self.exe_path):
            # Only a system-wide yt-dlp (Linux package / pip): its package manager updates it
            # ("-U" used to be run on a local copy that doesn't exist)
            logger.info("Using the system's yt-dlp; update it with your package manager.", category="ytdlp")
            return True

        try:
            logger.info("Checking for yt-dlp updates...", category="ytdlp")
            creationflags = 0
            if sys.platform == "win32":
                creationflags = subprocess.CREATE_NO_WINDOW

            proc = subprocess.run(
                [self.exe_path, "-U"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
                timeout=45,
                **subprocess_env_kwargs(),
            )

            output = (proc.stdout or "") + (proc.stderr or "")
            if "up to date" in output.lower():
                logger.info("yt-dlp is already up to date.", category="ytdlp")
                return True
            elif ("updated yt-dlp" in output.lower() or proc.returncode == 0) and "symbol lookup error" not in output.lower():
                logger.success("yt-dlp successfully updated to latest version!", category="ytdlp")
                return True
            else:
                logger.debug(f"yt-dlp -U output: {output.strip()}", category="ytdlp")
                # Fallback to direct github binary download if in-place update fails
                return self.download_latest_binary(force=True)
        except Exception as e:
            logger.debug(f"CLI update failed ({e}), falling back to direct download...", category="ytdlp")
            return self.download_latest_binary(force=True)

    def check_for_updates_async(self):
        """
        Asynchronously checks/downloads/updates yt-dlp.exe in a background thread
        so it never blocks UI launch.
        """
        with self._lock:
            if self._update_in_progress:
                return
            self._update_in_progress = True

        def _bg_worker():
            try:
                if not self.is_binary_available():
                    self.download_latest_binary()
                else:
                    self.update_binary_via_cli()
            except Exception as ex:
                logger.debug(f"Background yt-dlp update check exception: {ex}", category="ytdlp")
            finally:
                with self._lock:
                    self._update_in_progress = False

        threading.Thread(target=_bg_worker, daemon=True).start()

    def cancel_all(self):
        """Instantly terminates all active yt-dlp child processes."""
        with self._proc_lock:
            procs = list(self._active_processes)
            self._active_processes.clear()
        for proc in procs:
            kill_tree(proc)

    def download_media(
        self,
        url: str,
        target_folder: str,
        custom_filename: Optional[str] = None,
        cancel_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
        progress_callback: Optional[Callable[[int, int, str, str], None]] = None,
        timeout: int = STALL_LIMIT_S,
        referer: str = "",
        cookie_header: str = "",
        user_agent: str = "",
        should_cancel: Optional[Callable[[], bool]] = None,
        should_pause: Optional[Callable[[], bool]] = None,
    ) -> Tuple[bool, str]:
        """
        Executes yt-dlp.exe on a media URL, writing output to target_folder with
        live progress reporting.

        progress_callback signature: (done_bytes, total_bytes, speed_str, eta_str)
        timeout: seconds with no sign of progress before the run is stopped as stuck.
        should_cancel / should_pause: this download alone was cancelled (or removed) / paused.
        Returns: (success: bool, error_msg_or_filename: str)
        """
        if cancel_event and cancel_event.is_set():
            return False, "Cancelled"

        if not self.is_binary_available():
            ok = self.download_latest_binary()
            if not ok or not self.is_binary_available():
                return False, f"{self.binary_name} is missing and could not be downloaded."

        browser = self.cookies_browser
        if not cookie_header and browser and self._cookies_failed != browser:
            ok, msg, raw = self._download_media(url, target_folder, custom_filename, cancel_event, pause_event,
                                                progress_callback, timeout, referer, browser, cookie_header, user_agent,
                                                should_cancel=should_cancel, should_pause=should_pause)
            if ok or not is_cookie_error(raw):
                return ok, msg
            # Not the video's fault: download without the sign-in (and stop trying it this session)
            self._cookies_failed = browser
            logger.warning(f"Couldn't use {browser.capitalize()}'s sign-in for embedded videos ({msg}). Downloading "
                           f"them without it. Firefox works best; Chrome, Edge and Brave have to be closed, and "
                           f"their newest versions can't be read at all.", category="ytdlp")
        ok, msg, _raw = self._download_media(url, target_folder, custom_filename, cancel_event, pause_event,
                                             progress_callback, timeout, referer, "", cookie_header, user_agent,
                                             should_cancel=should_cancel, should_pause=should_pause)
        return ok, msg

    def _download_media(self, url, target_folder, custom_filename, cancel_event, pause_event, progress_callback,
                        timeout, referer, browser, cookie_header="", user_agent="",
                        should_cancel=None, should_pause=None) -> Tuple[bool, str, str]:
        """One yt-dlp run: (success, message, yt-dlp's whole error text)."""
        os.makedirs(target_folder, exist_ok=True)

        name_stem = ""
        if custom_filename:
            name_stem = os.path.splitext(custom_filename)[0]
            out_template = os.path.join(target_folder, f"{name_stem}.%(ext)s")
        else:
            out_template = os.path.join(target_folder, "%(title).100s [%(id)s].%(ext)s")

        # Command with custom progress formatting on stdout
        cmd = [
            self.get_executable_path(),
            "--no-playlist",
            "--no-warnings",
            "--newline",
            # A connection that goes quiet fails (and is retried by yt-dlp) instead of waiting forever
            "--socket-timeout", "30",
            "-o", out_template,
            "--progress-template", "download:PROGRESS:%(progress.downloaded_bytes)s/%(progress.total_bytes_estimate|progress.total_bytes)s:%(progress.speed)s:%(progress.eta)s",
        ]
        if bandwidth_limiter.is_enabled():
            rate_bps = int(bandwidth_limiter.get_rate_bps())
            if rate_bps > 0:
                cmd += ["--limit-rate", f"{rate_bps}"]
        # Domain-locked Vimeo embeds & authenticated HLS streams need matching Referer / Cookie / User-Agent
        u_low = (url or "").lower()
        if referer and ("vimeo.com" in u_low or ".m3u8" in u_low or "patreon" in u_low or "mux.com" in u_low):
            cmd += ["--referer", referer]
        if user_agent:
            cmd += ["--user-agent", user_agent]
        if cookie_header:
            cmd += ["--add-header", f"Cookie: {cookie_header}"]
        elif browser:
            cmd += ["--cookies-from-browser", browser]
        cmd.append(url)

        def cancelled() -> bool:
            return bool((cancel_event and cancel_event.is_set()) or (should_cancel and should_cancel()))

        prev = [0]

        def on_progress(done_b, total_b, speed_str, eta_str):
            if done_b > prev[0]:
                from core.statistics_manager import statistics_manager
                statistics_manager.record_download(done_b - prev[0], category="media")
                prev[0] = done_b
            if progress_callback:
                progress_callback(done_b, total_b, speed_str, eta_str)

        def track(proc, active):
            with self._proc_lock:
                (self._active_processes.add if active else self._active_processes.discard)(proc)

        while True:
            # Paused (the whole queue): yt-dlp isn't running; it picks up its partial file once resumed
            while pause_event and pause_event.is_set():
                if cancelled():
                    return False, CANCELLED, ""
                if should_pause and should_pause():
                    return False, BATCH_PAUSED, ""
                time.sleep(0.3)
            if cancelled():
                return False, CANCELLED, ""
            try:
                ok, msg, raw = run_once(
                    cmd, target_folder, name_stem, on_progress,
                    is_cancelled=cancelled,
                    is_batch_paused=lambda: bool(should_pause and should_pause()),
                    is_paused=lambda: bool(pause_event and pause_event.is_set()),
                    track=track,
                    stall_limit=timeout or STALL_LIMIT_S,
                )
            except Exception as e:
                if cancelled():
                    return False, CANCELLED, ""
                return False, str(e), str(e)
            if msg != PAUSED:
                return ok, msg, raw
