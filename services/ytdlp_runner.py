"""
One yt-dlp run, watched so it can never hang a download worker.

yt-dlp's output is read on two small threads, so this loop always gets a turn to check whether
the user cancelled, paused or removed the download, and whether yt-dlp is still doing anything.
A run that shows no sign of life (no output and no growing file) for the stall limit is stopped:
a connection that hangs near the end, or a merge that never finishes, used to keep the worker
(and with it the rest of the queue) waiting for hours. Stopping kills yt-dlp's whole process
tree, so a merging ffmpeg doesn't keep running or keep the file locked.
"""

import os
import sys
import time
import queue
import signal
import threading
import subprocess
from collections import deque
from typing import Callable, Optional, Tuple

from core.logger import logger
from core.path_utils import subprocess_env_kwargs

STALL_LIMIT_S = 300          # no output and no file growth for this long: yt-dlp is stuck
_FILE_CHECK_AFTER_S = 30     # quiet for this long: look whether its files are still growing...
_FILE_CHECK_EVERY_S = 10     # ...this often
_EXIT_GRACE_S = 10           # yt-dlp exited but a child still holds its output open
_ERR_TAIL_LINES = 200

# What a run ended with, besides (ok, message, error text)
PAUSED = "Paused"            # the whole queue was paused: the caller waits, then runs it again
BATCH_PAUSED = "Batch paused by user"
CANCELLED = "Cancelled"


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop yt-dlp and anything it started (ffmpeg while merging)."""
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            pass                    # already gone (its children were stopped with it, or have exited)
        elif sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                           timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass


def _pump(stream, is_err: bool, out: "queue.Queue") -> None:
    try:
        for line in iter(stream.readline, ""):
            out.put((is_err, line))
    except Exception:
        pass
    finally:
        out.put((is_err, None))


class _FileWatch:
    """Notices yt-dlp's files growing (a long merge prints nothing, but its output file grows)."""

    def __init__(self, folder: str, prefix: str):
        self.folder = folder
        self.prefix = prefix
        self.sizes = {}

    def grew(self) -> bool:
        if not self.prefix:
            return False
        grew = False
        try:
            with os.scandir(self.folder) as it:
                for e in it:
                    if not e.name.startswith(self.prefix):
                        continue
                    try:
                        # Not e.stat(): on Windows a folder listing shows a stale size for a file
                        # that's still open for writing (exactly the file a merge is filling)
                        size = os.stat(e.path).st_size
                    except OSError:
                        continue
                    if size != self.sizes.get(e.name):
                        grew = grew or e.name in self.sizes or size > 0
                        self.sizes[e.name] = size
        except OSError:
            return False
        return grew


def parse_progress(line: str):
    """'PROGRESS:done/total:speed:eta' → (done_bytes, total_bytes, speed_text, eta_text), or None."""
    if not line.startswith("PROGRESS:"):
        return None
    try:
        parts = line[9:].split(":")
        if len(parts) < 3:
            return None
        bytes_part = parts[0].split("/")
        done_b = int(float(bytes_part[0])) if bytes_part[0] and bytes_part[0] != "NA" else 0
        total_b = int(float(bytes_part[1])) if len(bytes_part) > 1 and bytes_part[1] and bytes_part[1] != "NA" else 0
        speed_val = float(parts[1]) if parts[1] and parts[1] != "NA" else 0.0
        if speed_val > 1024 * 1024:
            speed_str = f"{speed_val / (1024 * 1024):.2f} MB/s"
        elif speed_val > 1024:
            speed_str = f"{speed_val / 1024:.1f} KB/s"
        else:
            speed_str = f"{int(speed_val)} B/s"
        eta_val = int(float(parts[2])) if parts[2] and parts[2] != "NA" else 0
        eta_str = f"{eta_val // 60}m {eta_val % 60}s" if eta_val > 60 else f"{eta_val}s"
        return done_b, total_b, speed_str, eta_str
    except Exception:
        return None


def run_once(
    cmd: list,
    folder: str,
    file_prefix: str,
    on_progress: Optional[Callable[[int, int, str, str], None]],
    is_cancelled: Callable[[], bool],
    is_batch_paused: Callable[[], bool],
    is_paused: Callable[[], bool],
    track: Callable[[subprocess.Popen, bool], None],
    stall_limit: float = STALL_LIMIT_S,
) -> Tuple[bool, str, str]:
    """Runs yt-dlp once: (ok, message, yt-dlp's error text). The message is CANCELLED, BATCH_PAUSED
    or PAUSED when it was stopped for one of those."""
    creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    popen_kw = {} if sys.platform == "win32" else {"start_new_session": True}
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=creationflags,
        **popen_kw,
        **subprocess_env_kwargs(),
    )
    track(proc, True)
    try:
        lines: "queue.Queue" = queue.Queue()
        for stream, is_err in ((proc.stdout, False), (proc.stderr, True)):
            threading.Thread(target=_pump, args=(stream, is_err, lines), daemon=True,
                             name="yt-dlp-output").start()
        err_tail: deque = deque(maxlen=_ERR_TAIL_LINES)
        files = _FileWatch(folder, file_prefix)
        open_streams = 2
        last_activity = time.monotonic()
        last_file_check = 0.0
        exited_at = None

        while open_streams:
            if is_cancelled():
                kill_tree(proc)
                return False, CANCELLED, ""
            if is_batch_paused():
                kill_tree(proc)
                return False, BATCH_PAUSED, ""
            if is_paused():
                kill_tree(proc)
                return False, PAUSED, ""
            try:
                is_err, line = lines.get(timeout=0.5)
            except queue.Empty:
                now = time.monotonic()
                if proc.poll() is not None:
                    exited_at = exited_at or now
                    if now - exited_at > _EXIT_GRACE_S:
                        break       # a leftover child keeps the output open; yt-dlp itself is done
                    continue
                idle = now - last_activity
                if idle >= _FILE_CHECK_AFTER_S and now - last_file_check >= _FILE_CHECK_EVERY_S:
                    last_file_check = now
                    if files.grew():
                        last_activity = now
                        continue
                if idle >= stall_limit:
                    kill_tree(proc)
                    mins = max(1, int(round(stall_limit / 60)))
                    msg = f"yt-dlp stopped making progress for {mins} minute{'s' if mins != 1 else ''}, so it was stopped"
                    logger.warning(f"⏱️ [yt-dlp] {msg}: {cmd[-1]}", category="ytdlp")
                    return False, msg, msg
                continue
            if line is None:
                open_streams -= 1
                continue
            last_activity = time.monotonic()
            if is_err:
                err_tail.append(line)
                continue
            prog = parse_progress(line.strip())
            if prog and on_progress:
                on_progress(*prog)

        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
        if proc.returncode == 0:
            return True, "Completed", ""
        full_err = "".join(err_tail).strip() or f"yt-dlp exited with code {proc.returncode}"
        err_msg = full_err.split("ERROR:")[-1].strip() if "ERROR:" in full_err else full_err
        return False, err_msg[:120], full_err
    except BaseException:
        kill_tree(proc)
        raise
    finally:
        track(proc, False)
