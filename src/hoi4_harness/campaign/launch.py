"""Starting and stopping the game process, with no input sent to it.

``wmi_launch`` starts ``hoi4.exe`` outside the harness's process tree (play-ai's isolated launch,
``native.launch_isolated``, and the overnight rig use it); ``kill_pid`` stops exactly one process
id. Neither touches a window, the keyboard or the mouse.

This file was ``campaign/restart.py``. Its menu walk (``GameRestarter``: relaunch, then click
Single Player, Load, the save, Load and START) was deleted in #586 after #568 left it with no live
seams: an agent does not click (docs/no-input.md). A save is loaded by the game itself with
``play-ai --continue-save`` (``-continuelastsave``), or by the person.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def wmi_launch(game_dir: Path, args: list[str], *, run=subprocess.run) -> int | None:
    """Start ``hoi4.exe`` through ``Win32_Process.Create``: the new process belongs to WMI, not to
    this one, so stopping or crashing the harness does not take the game with it. Returns the new
    process id, or None."""
    if sys.platform != "win32":
        return None
    exe = Path(game_dir) / "hoi4.exe"
    command = " ".join([f'"{exe}"', *args])
    script = (f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
              f"@{{CommandLine={_ps_quote(command)}; CurrentDirectory={_ps_quote(str(game_dir))}}}; "
              "if ($r.ReturnValue -eq 0) { $r.ProcessId } else { exit 1 }")
    try:
        out = run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                  capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        return int(out.stdout.strip()) if out.returncode == 0 else None
    except ValueError:
        return None


def kill_pid(pid: int, *, run=subprocess.run) -> bool:
    """``taskkill`` of exactly one process id."""
    if sys.platform != "win32":
        return False
    try:
        return run(["taskkill", "/PID", str(int(pid)), "/F"], capture_output=True,
                   timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
