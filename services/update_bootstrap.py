"""Two-stage self-bootstrapping handoff for the Pawchive Downloader updater.

Guarantees forward & backward compatibility across arbitrary future app/installer rewrites:
1. Stage 1 (currently installed updater) downloads & SHA-256-verifies the new release archive
   into a temporary staging folder (`%TEMP%/pawchive_update_*`).
2. Stage 1 inspects the verified staging folder for the incoming version's updater
   (`updater.exe`, `updater`, `updater.py`, or a custom `.pawchive_bootstrap.json` descriptor)
   and spawns it from `%TEMP%` with:
       --install-staged <stage_root> --plan <plan.json> --no-wait [--console]
3. Stage 1 exits immediately so ZERO files inside `target_dir` remain open or locked
   (eliminating Windows/exFAT self-replacement locks), while Version N's own updater
   performs the installation using Version N's rules.
4. If spawning from `%TEMP%` fails for any OS reason (e.g. `noexec /tmp` on hardened Linux),
   Stage 1 seamlessly falls back to in-process installation.

Eternal CLI contract (MUST remain accepted by all future versions):
    updater(.exe) --install-staged <stage_root> --plan <plan.json> [--no-wait] [--console]
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional

from services import update_service as us

BOOTSTRAP_CONTRACT_VERSION = 1
BOOTSTRAP_MANIFEST_NAME = ".pawchive_bootstrap.json"
COMPLETED_MARKER_NAME = ".pawchive_stage_completed"
_MIN_LINUX_TMP_FREE_BYTES = 1800 * 1024 * 1024  # 1.8 GB (326 MB tar.gz + ~850 MB unpacked + headroom)


def _dir_is_noexec(path: str) -> bool:
    """Detect POSIX `noexec` mounts (e.g. hardened `/tmp`) so Stage 2 binaries can execute."""
    if sys.platform == "win32" or not hasattr(os, "statvfs"):
        return False
    st_noexec = getattr(os, "ST_NOEXEC", 0)
    if not st_noexec:
        return False
    try:
        return bool(os.statvfs(path).f_flag & st_noexec)
    except OSError:
        return False


def create_staging_work_dir(expected_archive_size: int = 0) -> str:
    """Create a temporary staging folder, avoiding Linux `noexec` or low-RAM `tmpfs` `/tmp` mounts."""
    default_tmp = tempfile.gettempdir()
    if sys.platform.startswith("linux"):
        need = max(_MIN_LINUX_TMP_FREE_BYTES, int(expected_archive_size or 0) * 4)
        tmp_ok = not _dir_is_noexec(default_tmp)
        if tmp_ok:
            try:
                tmp_ok = shutil.disk_usage(default_tmp).free >= need
            except OSError:
                tmp_ok = False
        if not tmp_ok:
            xdg_cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
            cache_base = os.path.join(xdg_cache, "pawchive-updater")
            try:
                os.makedirs(cache_base, exist_ok=True)
                if not _dir_is_noexec(cache_base) and shutil.disk_usage(cache_base).free >= need:
                    return tempfile.mkdtemp(prefix="pawchive_update_", dir=cache_base)
            except OSError:
                pass
    return tempfile.mkdtemp(prefix="pawchive_update_")


def has_bootstrap_target(stage_root: str, is_source: bool = False) -> bool:
    """Return True when `stage_root` contains a valid self-bootstrapping updater or manifest."""
    fs_root = us.fs_path(stage_root)
    if os.path.isfile(os.path.join(fs_root, BOOTSTRAP_MANIFEST_NAME)):
        return True
    if is_source:
        return os.path.isfile(os.path.join(fs_root, "updater.py"))
    exe_name = "updater.exe" if sys.platform == "win32" else "updater"
    return os.path.isfile(os.path.join(fs_root, exe_name))


def resolve_staged_updater_command(
    stage_root: str,
    plan: Dict[str, Any],
    plan_path: str,
    *,
    console_mode: bool = False,
) -> List[str]:
    """Build the command line to invoke the incoming updater inside `stage_root`."""
    abs_stage = os.path.abspath(stage_root)
    manifest_path = os.path.join(us.fs_path(abs_stage), BOOTSTRAP_MANIFEST_NAME)

    base_cmd: List[str] = []
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            raw_cmd = meta.get("command")
            if isinstance(raw_cmd, list) and raw_cmd:
                rel_exe = str(raw_cmd[0])
                exe_full = os.path.normpath(os.path.join(abs_stage, rel_exe))
                # Refuse any command escaping stage_root
                real_stage = os.path.realpath(abs_stage)
                real_exe = os.path.realpath(exe_full)
                if (real_exe == real_stage or real_exe.startswith(real_stage + os.sep)) and os.path.isfile(us.fs_path(exe_full)):
                    base_cmd = [exe_full] + [str(a) for a in raw_cmd[1:]]
        except (OSError, ValueError, TypeError):
            base_cmd = []

    if not base_cmd:
        if plan.get("is_source"):
            script = os.path.join(abs_stage, "updater.py")
            if not os.path.isfile(us.fs_path(script)):
                return []
            py = us.gui_python(plan.get("python_exe") or sys.executable) if not console_mode else (plan.get("python_exe") or sys.executable)
            base_cmd = [py, script]
        else:
            exe_name = "updater.exe" if sys.platform == "win32" else "updater"
            exe_path = os.path.join(abs_stage, exe_name)
            if not os.path.isfile(us.fs_path(exe_path)):
                return []
            if sys.platform != "win32":
                try:
                    os.chmod(exe_path, os.stat(exe_path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                except OSError:
                    pass
            base_cmd = [exe_path]

    args = base_cmd + ["--install-staged", abs_stage, "--plan", os.path.abspath(plan_path), "--no-wait"]
    if console_mode:
        args.append("--console")
    if plan.get("software_render") or os.environ.get("QT_QUICK_BACKEND", "").strip().lower() == "software":
        args.append("--software-render")
    return args


def spawn_staged_installer(
    stage_root: str,
    work_dir: str,
    plan: Dict[str, Any],
    *,
    console_mode: bool = False,
    on_log: Optional[Any] = None,
) -> bool:
    """Persist handoff state into `plan.json` and launch the staged updater from `work_dir`.

    Returns True when the staged updater process started successfully; False if unavailable
    or blocked by OS policy (e.g. `noexec /tmp`), allowing seamless in-process fallback.
    """
    if plan.get("_bootstrapped") or plan.get("_disable_bootstrap"):
        return False

    plan_path = str(plan.get("_plan_path") or "")
    if not plan_path:
        import tempfile
        plan_dir = tempfile.mkdtemp(prefix="pawchive_plan_")
        plan_path = os.path.join(plan_dir, "plan.json")
        plan["_plan_path"] = plan_path

    handoff_plan = {k: v for k, v in plan.items() if not k.startswith("_")}
    handoff_plan["bootstrap_contract"] = BOOTSTRAP_CONTRACT_VERSION
    handoff_plan["staged_work_dir"] = os.path.abspath(work_dir)
    handoff_plan["no_wait"] = True

    cmd = resolve_staged_updater_command(stage_root, plan, plan_path, console_mode=console_mode)
    if not cmd:
        return False

    try:
        with open(plan_path, "w", encoding="utf-8") as f:
            json.dump(handoff_plan, f, indent=1)
    except OSError as e:
        if on_log:
            on_log(f"bootstrap: couldn't write handoff plan ({e!r}); continuing in-process")
        return False

    try:
        if console_mode:
            # In console mode, wait synchronously for Stage 2 to finish so terminal output & exit code stay intact
            proc = subprocess.run(cmd, cwd=os.path.abspath(work_dir), **us.subprocess_env_kwargs())
            plan["_staged_console_rc"] = int(proc.returncode)
            return True
        subprocess.Popen(
            cmd,
            cwd=os.path.abspath(work_dir),
            **us.detached_popen_kwargs(),
            **us.subprocess_env_kwargs(),
        )
        if on_log:
            on_log(f"bootstrap: handed off installation to staged updater: {cmd[0]}")
        return True
    except OSError as e:
        if on_log:
            on_log(f"bootstrap: staged updater launch failed ({e!r}); falling back to in-process install")
        return False


def mark_staged_work_dir_completed(work_dir: str) -> None:
    """Write a completion marker in `work_dir` so Pawchive cleans up `%TEMP%` immediately on next start."""
    if not work_dir or not os.path.isdir(us.fs_path(work_dir)):
        return
    marker = os.path.join(us.fs_path(work_dir), COMPLETED_MARKER_NAME)
    try:
        with open(marker, "w", encoding="utf-8") as f:
            f.write(str(time.time()))
    except OSError:
        pass
