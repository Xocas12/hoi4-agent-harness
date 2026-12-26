"""The game rows of a play-ai session's ``pids.json`` (#354).

The live channel (memchannel.open_game) attaches only to a PID listed as a live ``game`` row of a
pid file: ``{"pid": N, "role": "game", "image": "hoi4.exe", "status": "live"}``, the format of the
overnight rig's PidBook (scripts/overnight.py). play-ai starts its responders before the game, so
it keeps such a file for them: the game it launched (the hooked game's PID, or the process it
spawned), and otherwise the newest ``hoi4.exe`` created after the session started whose command
line names the session's user folder (#680). A game that was already running when the session
started is never listed, nor one the person started on their own folder. A game that exits is marked ``dead``;
a relaunched one gets a new ``live`` row, which is how a responder's LiveLink notices a relaunch.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

GAME_IMAGE = "hoi4.exe"
#: A process created this many seconds before the session started still counts as its game
#: (clocks, the moment ``since`` is taken).
SLACK_S = 2.0
#: Seconds between two looks at the process list.
WATCH_S = 2.0

#: (pid, creation time in seconds since the epoch) of every running ``hoi4.exe``.
Finder = Callable[[], list[tuple[int, float]]]


def _filetime_to_epoch(ft: int) -> float:
    return ft / 1e7 - 11_644_473_600.0


def list_processes(image: str = GAME_IMAGE) -> list[tuple[int, float]]:
    """(pid, creation time) of every process named ``image``: Toolhelp32 for the names and
    GetProcessTimes for the times, with query-only access (nothing is read from the process).
    Empty off Windows, and for a process whose time cannot be read."""
    from . import plat

    if not plat.is_windows():
        from .plat import process

        try:                       # /proc on Linux, ps on macOS (#469)
            return process.list_games(None if image == GAME_IMAGE else image)
        except process.ProcessListError:
            return []
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4

    snap = k.CreateToolhelp32Snapshot(0x2, 0)          # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []
    pids = []
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        ok = k.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == image.lower():
                pids.append(int(entry.th32ProcessID))
            ok = k.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    out = []
    for pid in pids:
        handle = k.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            continue
        try:
            times = [wintypes.FILETIME() for _ in range(4)]
            if k.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                ft = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
                out.append((pid, _filetime_to_epoch(ft)))
        finally:
            k.CloseHandle(handle)
    return out


def command_line(pid: int) -> str | None:
    """The command line of process ``pid``, or None when it cannot be read. Windows:
    NtQueryInformationProcess(ProcessCommandLineInformation) with query-only access (Windows 8.1
    and later; nothing else is read from the process). Linux: /proc/<pid>/cmdline. macOS: ps."""
    import sys

    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            k = ctypes.WinDLL("kernel32", use_last_error=True)
            nt = ctypes.WinDLL("ntdll")
            k.OpenProcess.restype = wintypes.HANDLE
            k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            nt.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                     wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
            handle = k.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
            if not handle:
                return None
            try:
                size = wintypes.ULONG(0)
                buf = ctypes.create_string_buffer(65536)
                status = nt.NtQueryInformationProcess(handle, 60, buf, len(buf), ctypes.byref(size))
                if status != 0:
                    return None

                class Unicode(ctypes.Structure):
                    _fields_ = [("Length", ctypes.c_ushort), ("MaximumLength", ctypes.c_ushort),
                                ("Buffer", ctypes.c_void_p)]

                text = Unicode.from_buffer(buf)
                return ctypes.wstring_at(text.Buffer, text.Length // 2) if text.Buffer else ""
            finally:
                k.CloseHandle(handle)
        except (OSError, AttributeError, ValueError):
            return None
    if sys.platform.startswith("linux"):
        try:
            with open(f"/proc/{int(pid)}/cmdline", "rb") as fh:
                return fh.read().replace(b"\0", b" ").decode("utf-8", "replace")
        except OSError:
            return None
    try:
        import subprocess

        out = subprocess.run(["ps", "-o", "command=", "-p", str(int(pid))], capture_output=True,
                             text=True, timeout=5)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def names_folder(text: str | None, folder: Path) -> bool:
    """Whether a command line names ``folder`` (case and slashes ignored)."""
    if not text:
        return False
    norm = lambda value: str(value).replace("\\", "/").rstrip("/").lower()  # noqa: E731
    return norm(Path(folder)) in norm(text)


class GamePids:
    """``path``: the session's pids.json, game rows only. ``since``: when the session started
    (epoch seconds); ``find``: the running games (list_processes).

    #680: a process the session did not launch (``record``) is adopted only when ``owns(pid)``
    says it is this session's game: by default, when its command line names ``user_dir`` (the
    session's user folder; ``-userdir=<folder>`` on a game started by hand does that). Without
    ``user_dir`` or ``owns`` nothing is adopted: another HOI4 the person starts from Steam, on
    their own folder and perhaps ironman, is never the session's game."""

    def __init__(self, path: Path, *, since: float, find: Finder = list_processes,
                 user_dir: Path | None = None, owns: Callable[[int], bool] | None = None,
                 cmdline: Callable[[int], str | None] = command_line):
        self.path, self.since, self.find = Path(path), float(since), find
        if owns is None and user_dir is not None:
            owns = lambda pid: names_folder(cmdline(pid), Path(user_dir))  # noqa: E731
        self.owns = owns
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def rows(self) -> list[dict]:
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    def _save(self, rows: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
        for attempt in range(20):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:           # Windows: a reader has it open this instant (#710)
                time.sleep(0.01 * (attempt + 1))
        os.replace(tmp, self.path)

    def reset(self) -> None:
        """A new session: no game yet (the last session's rows are not this one's games)."""
        with self._lock:
            self._save([])

    def live(self) -> list[int]:
        return [int(r["pid"]) for r in self.rows() if r.get("status") == "live"]

    @staticmethod
    def _row(pid: int, created: float | None) -> dict:
        from . import plat

        return {"pid": int(pid), "role": "game", "image": plat.game_image(), "status": "live",
                "started": dt.datetime.now().isoformat(timespec="seconds"), "created": created}

    def record(self, pid: int) -> None:
        """The game this session launched (``pid`` known from the launch), live now. Its
        creation time is filled in from the process list when it is there."""
        created = dict(self.find()).get(int(pid))
        with self._lock:
            rows = self.rows()
            if not any(r.get("pid") == int(pid) and r.get("status") == "live" for r in rows):
                rows.append(self._row(pid, created))
                self._save(rows)

    def refresh(self) -> list[int]:
        """Mark live rows whose game has exited (or whose PID now belongs to a newer process)
        ``dead``, and add the newest ``hoi4.exe`` created since the session started when no
        live row names a running game. The live PIDs after the change."""
        running = dict(self.find())
        with self._lock:
            rows, changed = self.rows(), False
            for row in rows:
                if row.get("status") != "live":
                    continue
                pid, created = int(row.get("pid", 0)), row.get("created")
                now = running.get(pid)
                reused = (now is not None and created is not None and abs(now - float(created)) > 1.0)
                if now is None or reused:
                    row["status"], changed = "dead", True
                elif created is None:
                    row["created"], changed = now, True
            live = {int(r["pid"]) for r in rows if r.get("status") == "live"}
            if not live:
                fresh = sorted(((created, pid) for pid, created in running.items()
                                if created >= self.since - SLACK_S), reverse=True)
                for created, pid in fresh:
                    same = [r for r in rows if r.get("pid") == pid and r.get("created") == created]
                    if same:                       # back after a look that missed it
                        same[-1]["status"] = "live"
                    elif self.owns is not None and self._owns(pid):
                        rows.append(self._row(pid, created))
                    else:
                        continue                   # not this session's game (#680)
                    changed = True
                    break
            if changed:
                self._save(rows)
            return [int(r["pid"]) for r in rows if r.get("status") == "live"]

    def _owns(self, pid: int) -> bool:
        try:
            return bool(self.owns(pid))
        except Exception:  # noqa: BLE001 - unreadable: not this session's game
            return False

    # --- a thread that keeps the file current while the session runs -------------------------

    def start(self, every: float = WATCH_S) -> GamePids:
        def run() -> None:
            while not self._stop.is_set():
                try:
                    self.refresh()
                except Exception:  # noqa: BLE001 - the next look tries again
                    pass
                self._stop.wait(every)

        self._thread = threading.Thread(target=run, name="game-pids", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
