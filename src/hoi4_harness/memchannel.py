"""The live order channel: write the mod's mailbox registers in the running game's memory.

HOI4 1.20 runs nothing new while a game is running except through the console, which shows
(research-runtime-actions.md). The mod therefore keeps a register file of country variables
(modgen ``_mailbox``: beacon, op, a0..a7, seq, ack, spare), created at startup and never
cleared, and runs an op each game hour when ``seq`` differs from ``ack``. This module finds
those cells in hoi4.exe's memory and writes them: args, then op, then seq. The mod's ``mb|ack``
line in game.log is the receipt. Nothing is typed, nothing shows, nothing is written to the
install, and no game code is touched: only data cells the mod created.

How the cells are found (#324, docs/live-channel.md "Memory layout"): every script variable is a
heap node that carries its own name, and the value is an int64 at scale 100000. varnodes.py
finds the beacon node by its 32-byte name header and a value in the slot's range, then every
other cell by name near it, then self-checks the values. No log timing and no discovery window
are involved, so game speed does not matter. The 12-17 value search (i32/i64 x1000, f32, f64
over the discovery values) could never match a real cell, which is why it never attached.

The states of one country's channel (:class:`MemChannel`)::

    detached -> locating (worker thread, off Session.lock)
             -> [disc == 1: ending_disc (write spare = 9 once, wait for disc == 0)]
             -> echo (op 1 with a random a0; the ack line must echo it) -> ready <-> paused
    ready -> re-find (detached, the old beacon's memory first) on: a node no longer carries its
             name | the beacon leaves the slot's range | the beacon stands still while game.log
             moves on | no ack within 3 game hours (counted from the beacon read after seq is
             written; this one first re-checks the located cells at their addresses, once)
    any failure -> backoff 10, 20, 40, 80, 160 s, then every 300 s; reset when ready

Nothing disables the channel for good; only a refused game (a PID not in pids.json, an ironman
or binary save) is permanent, and that is decided before a channel exists.

Safety, every write:

* only a PID from a rig/harness ``pids.json`` (role ``game``, image hoi4.exe) is opened;
* an ironman save (or a binary save, which cannot be checked) is refused;
* before every write the cell's 40 bytes are read: the node must still carry its name;
* every write is 8 bytes (an int64 at the calibrated scale) and is read back; a mismatch, or
  an ack line whose op or arguments differ from what was written, stops all writes for 10
  minutes (the write breaker) and starts a re-find;
* seq is written last, and only while seq == ack (nothing pending);
* nothing is written until the beacon cell has changed since the cells were attached and within
  the last PAUSE_S (frozen nodes a load left intact never change);
* a timed-out op is called retracted only when game.log proves no dispatch raced the take-back
  (:meth:`MemChannel._retract`);
* every decision goes to ``<run>/memchannel.jsonl`` (one row per round, not per read), and
  ``<run>/memchannel-metrics.json`` holds the state, the locate timings and the ack latencies.

Off by default: the harness flag is ``--live-channel`` (Track 3), which also writes the
installed mod's switch (``modgen.write_live_config``).
"""

from __future__ import annotations

import functools
import json
import os
import random
import re
import struct
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from . import chanturn, modgen, varnodes
from .modlines import MbLine, parse_mb
from .varnodes import BEACON, CELL_NAMES, DISC, Cells, check_cells, classify_beacon, guard

REGISTERS = modgen.MB_REGISTERS
#: The fixed-point scales a beacon is tried at (replaces the 12-17 ENCODINGS; 100000 measured).
SCALES = varnodes.SCALES
OP, SEQ, ACK, SPARE = "llmb_mb_op", "llmb_mb_seq", "llmb_mb_ack", "llmb_mb_spare"
ARGS = tuple(f"llmb_mb_a{i}" for i in range(8))
GAME_IMAGE = "hoi4.exe"
SEQ_WRAP = 1_000_000
#: The largest op or argument value posted. A bound on what the mod's script means by its
#: arguments (indexes into op tables, counts, state ids), not on the cell's width: every cell is
#: an int64 at scale 100000 and every write is 8 bytes.
MAX_CELL = 2_000_000
OP_ECHO = 1
#: Backoff after a failure (seconds), then BACKOFF_CAP_S for every later try; reset when ready.
BACKOFF_S = (10, 20, 40, 80, 160)
BACKOFF_CAP_S = 300
BREAKER_S = 600
#: The beacon and this country's game.log lines both still for this long: the game is paused.
PAUSE_S = 5.0
#: The beacon still for this long while this country's lines kept arriving in the last
#: STALE_RECENT_S: the cells are stale (game.log lags by 0.4-4 s, bursts by up to 8 s).
STALE_S = 20.0
STALE_RECENT_S = 5.0
#: A line logged after the beacon cell last moved whose beacon value is 1..AHEAD_LIMIT-1 hours
#: ahead of the cell (mod 1000) cannot come from it: the game sets the cell before it logs it.
#: Three such lines and the cell is stale (a load moved the variables).
AHEAD_LIMIT = 500
#: Game hours a post may wait for its ack before it is taken back and the cells re-found.
ACK_HOURS = 3
#: Seconds the ack line may trail the ack cell (game.log is flushed when the game chooses).
LINE_GRACE_S = 15.0
GUARD_EVERY_S = 2.0
METRICS_EVERY_S = 10.0
ECHO_TIMEOUT_S = 120.0
DISC_WRITES = 3
#: The locate worker starts below normal priority (the game keeps the CPU). After this long, if
#: its read rate projects a locate longer than PROMOTE_PROJECTED_S, it raises itself to normal,
#: once: on 12-18, under load from other test runs, a below-normal locate read 0.034 GB/s and
#: took 234 s where the same game read at normal priority took 21.9 s.
PROMOTE_AFTER_S = 10.0
PROMOTE_PROJECTED_S = 60.0
#: No scan while the mod has not logged for this country since the channel (re)started looking:
#: its mailbox nodes do not exist before on_startup or the daily watchdog runs, so a scan at the
#: main menu or the loading screen finds nothing (12-18 rehearsal 2: seven 7 GB scans from
#: 08:12:48, the save launched at 08:25:03, and the failures had pushed the backoff to 300 s).
#: Unless the rest of the mod has been logging dated LLMB lines for GATE_FALLBACK_S: a mod with
#: the mailbox switch off, or an older one, still gets a scan and its normal backoff.
GATE_FALLBACK_S = 60.0
THREAD_PRIORITY_BELOW_NORMAL, THREAD_PRIORITY_NORMAL = -1, 0


class ChannelError(RuntimeError):
    """The channel cannot be used (refused PID, ironman save, no access)."""


class Refused(ChannelError):
    pass


class ProcessMemory(Protocol):
    pid: int

    def regions(self) -> list[tuple[int, int]]:
        """(base, size) of every private, committed, read-write region."""

    def read(self, address: int, size: int) -> bytes: ...

    def write(self, address: int, data: bytes) -> None: ...


@dataclass(frozen=True)
class Ack:
    seq: int
    op: int
    args: tuple[int, ...]
    ok: int
    wall_s: float
    game_hours: int | None
    line: str = ""


@dataclass(frozen=True)
class Timeout:
    """No ack in time. ``retracted``: the helper took the op back before the game ran it
    (op zeroed, seq set back to ack), so it will never run and the plan fallback is safe.
    Not retracted: the game may have run it, or may still: do NOT fall back to the plan."""
    seq: int
    op: int
    wall_s: float
    reason: str = "no ack line"
    retracted: bool = False


@dataclass(frozen=True)
class NotReady:
    """Nothing was written. ``transient``: the channel may take it later (locating, paused,
    backing off, another op pending: the order is queued, #349); False: it never will (no live
    route, an argument outside the installed tables: the order stays a plan order)."""
    reason: str
    transient: bool = True


# --- encoding: int64 fixed point at the calibrated scale ---------------------------------------


def encode(value: float, scale: int) -> bytes:
    return struct.pack("<q", int(round(value * scale)))


def decode(data: bytes, scale: int) -> float:
    return struct.unpack("<q", data)[0] / scale


# --- opening the game --------------------------------------------------------------------------


def allowed_pids(pid_files: Iterable[Path]) -> set[int]:
    """Live ``game`` rows of the rig's or harness's pids.json files (scripts/overnight.py PidBook)."""
    from . import plat

    out = set()
    images = plat.game_images()          # hoi4.exe, and off Windows the native build's hoi4 (#469)
    for path in pid_files:
        try:
            rows = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for row in rows if isinstance(rows, list) else []:
            if (isinstance(row, dict) and row.get("role") == "game" and row.get("status") == "live"
                    and str(row.get("image", "")).lower() in images):
                try:
                    out.add(int(row["pid"]))
                except (KeyError, TypeError, ValueError):
                    pass
    return out


_IRONMAN = re.compile(rb"\bironman\s*=\s*\"?(yes|no|1|0)\"?")


def save_is_ironman(path: Path) -> bool:
    """True for an ironman save, and for any save that cannot be checked (binary, unreadable).
    Reads only the first 256 KB and never returns or logs anything but the flag."""
    from .shared_read import read_shared

    try:
        head = read_shared(Path(path), 256 << 10)        # never in the game's way (#1467)
    except OSError:
        return True
    if not head.startswith(b"HOI4txt"):
        return True          # binary saves are what ironman writes, and cannot be checked here
    m = _IRONMAN.search(head)
    return bool(m and m.group(1) in (b"yes", b"1"))


def open_game(pid: int, *, pid_files: Iterable[Path], save: Path | None,
              opener: Callable[[int], ProcessMemory] | None = None) -> ProcessMemory:
    """Open hoi4.exe ``pid`` for the mailbox, or raise Refused.

    ``pid`` must be a live ``game`` row of one of ``pid_files``; ``save`` (the save the game was
    started on) must be a text, non-ironman save."""
    if int(pid) not in allowed_pids(pid_files):
        raise Refused(f"PID {pid} is not a game this rig or harness started (pids.json)")
    if save is None or save_is_ironman(Path(save)):
        raise Refused("refusing: the save is ironman, binary or unknown (mailbox writes need a "
                      "text, non-ironman throwaway save)")
    from . import plat

    if opener is None:
        # Windows: WinProcess.open, as always. Linux: /proc/<pid>/mem. macOS: the task port.
        # A refusal there is a ChannelError that says which privilege is missing (#470).
        from .plat import memory

        opener = WinProcess.open if plat.is_windows() else memory.opener()
    process = opener(int(pid))
    image = getattr(process, "image", GAME_IMAGE)
    if str(image).lower().replace("\\", "/").rsplit("/", 1)[-1] not in plat.game_images():
        close_process(process)               # a reused PID: never keep a handle to someone else
        raise Refused(f"PID {pid} is {image}, not {GAME_IMAGE}")
    return process


def close_process(process) -> None:
    """Close a ProcessMemory's handle if it has one (WinProcess); fakes have nothing to close."""
    close = getattr(process, "close", None)
    if close is not None:
        try:
            close()
        except Exception:  # noqa: BLE001 - closing is best effort
            pass


def process_alive(process) -> bool:
    """False once the process has exited (WinProcess.alive); a fake without ``alive`` is alive.

    An exited process does not make reads fail: ReadProcessMemory returns nothing and
    VirtualQueryEx lists no regions, so without this a dead game looks like a game whose
    mailbox cannot be found, forever (#324 review)."""
    alive = getattr(process, "alive", None)
    if alive is None:
        return True
    try:
        return bool(alive())
    except Exception:  # noqa: BLE001
        return False


class WinProcess:
    """ReadProcessMemory / WriteProcessMemory on Windows (same user, no admin).

    Access: PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, plus PROCESS_VM_WRITE |
    PROCESS_VM_OPERATION unless opened ``read_only`` (the probes). ``regions`` keeps MEM_COMMIT +
    MEM_PRIVATE pages that are PAGE_READWRITE and not guarded: where the heap's variable nodes
    live, and not the image, mapped files or stacks' guard. ``read`` returns what it got: a read
    that runs into a page decommitted since ``regions`` comes back short, not empty."""

    READ_ACCESS = 0x0010 | 0x0400
    PROCESS_ACCESS = READ_ACCESS | 0x0020 | 0x0008
    MEM_COMMIT, MEM_PRIVATE, PAGE_READWRITE, PAGE_GUARD = 0x1000, 0x20000, 0x04, 0x100
    #: A read or a write of at most this many bytes keeps the interpreter (#1624). A post is
    #: ten cells, each a 40-byte guard read, an 8-byte write and a read back: calls of a few
    #: microseconds. Made the usual way each lets go of the interpreter, and a thread that
    #: computes then keeps it until it is made to give it back, so the ten writes of one post
    #: took over a second in 22% of the posts of the live run U1599A (0.02 s when the
    #: process is quiet). A scan's reads are megabytes and still let go of it.
    QUICK_BYTES = 4096

    def __init__(self, pid: int, handle, kernel32, read_only: bool = False, quick=None):
        self.pid = pid
        self._h = handle
        self._k = kernel32
        #: kernel32 bound so that a call keeps the interpreter (``open``); else the same as _k.
        self._quick = quick if quick is not None else kernel32
        self.read_only = read_only
        self.image = self._image()
        self.create_time = self._create_time()

    @classmethod
    def open(cls, pid: int, read_only: bool = False) -> WinProcess:
        import ctypes
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.ReadProcessMemory.argtypes = (wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t))
        k.WriteProcessMemory.argtypes = (wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                         ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t))
        k.VirtualQueryEx.argtypes = (wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t)
        k.VirtualQueryEx.restype = ctypes.c_size_t
        k.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                 ctypes.POINTER(wintypes.DWORD))
        k.GetProcessTimes.argtypes = (wintypes.HANDLE, *(ctypes.POINTER(wintypes.FILETIME),) * 4)
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        quick = None
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            # 64-bit Windows has one calling convention, so kernel32 can be called through
            # PyDLL, whose calls do not let go of the interpreter (QUICK_BYTES, #1624)
            quick = ctypes.PyDLL("kernel32", use_last_error=True)
            quick.ReadProcessMemory.argtypes = k.ReadProcessMemory.argtypes
            quick.WriteProcessMemory.argtypes = k.WriteProcessMemory.argtypes
        handle = k.OpenProcess(cls.READ_ACCESS if read_only else cls.PROCESS_ACCESS, False, int(pid))
        if not handle:
            raise ChannelError(f"OpenProcess({pid}) failed: error {ctypes.get_last_error()}")
        try:
            return cls(int(pid), handle, k, read_only, quick)
        except Exception:
            k.CloseHandle(handle)
            raise

    def _image(self) -> str:
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if self._k.QueryFullProcessImageNameW(self._h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""

    def _create_time(self) -> int:
        import ctypes
        from ctypes import wintypes

        times = [wintypes.FILETIME() for _ in range(4)]
        if not self._k.GetProcessTimes(self._h, *(ctypes.byref(t) for t in times)):
            return 0
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime

    def regions(self) -> list[tuple[int, int]]:
        import ctypes

        class MBI(ctypes.Structure):
            _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                        ("AllocationProtect", ctypes.c_ulong), ("PartitionId", ctypes.c_ushort),
                        ("RegionSize", ctypes.c_size_t), ("State", ctypes.c_ulong),
                        ("Protect", ctypes.c_ulong), ("Type", ctypes.c_ulong)]

        out = []
        address = 0
        mbi = MBI()
        while address < 0x7FFFFFFF0000:
            if not self._k.VirtualQueryEx(self._h, ctypes.c_void_p(address), ctypes.byref(mbi),
                                          ctypes.sizeof(mbi)):
                break
            size = mbi.RegionSize or 0x1000
            if (mbi.State == self.MEM_COMMIT and mbi.Type == self.MEM_PRIVATE
                    and mbi.Protect & 0xFF == self.PAGE_READWRITE and not mbi.Protect & self.PAGE_GUARD):
                out.append((int(mbi.BaseAddress or 0), int(size)))
            address = int(mbi.BaseAddress or 0) + size
        return out

    def read(self, address: int, size: int) -> bytes:
        import ctypes

        buf = ctypes.create_string_buffer(size)
        got = ctypes.c_size_t(0)
        k = self._quick if size <= self.QUICK_BYTES else self._k
        k.ReadProcessMemory(self._h, ctypes.c_void_p(address), buf, size, ctypes.byref(got))
        return buf.raw[:got.value]

    def write(self, address: int, data: bytes) -> None:
        import ctypes

        if self.read_only:
            raise ChannelError("this process handle was opened read-only")
        put = ctypes.c_size_t(0)
        k = self._quick if len(data) <= self.QUICK_BYTES else self._k
        if not k.WriteProcessMemory(self._h, ctypes.c_void_p(address), data, len(data),
                                    ctypes.byref(put)) or put.value != len(data):
            raise ChannelError(f"WriteProcessMemory at {address:#x} failed: error {ctypes.get_last_error()}")

    def alive(self) -> bool:
        """GetExitCodeProcess says STILL_ACTIVE (259). A closed handle is not alive."""
        import ctypes
        from ctypes import wintypes

        if not self._h:
            return False
        code = wintypes.DWORD(0)
        if not self._k.GetExitCodeProcess(self._h, ctypes.byref(code)):
            return False
        return code.value == 259

    def close(self) -> None:
        if self._h:
            self._k.CloseHandle(self._h)
            self._h = None


# --- following game.log --------------------------------------------------------------------------


#: Sight answers a channel keeps (#496), and lines per answer (an owner sweep is ~1,100).
SIGHTS_KEPT = 32
SIGHT_LINES_MAX = 4000
_SIGHT_HEAD = re.compile(r"LLMB\|v5\|sight\|tag=(?P<tag>[A-Za-z0-9]{3})\|q=(?P<q>-?[\d.]+)")


class LogFollower:
    """New complete lines of game.log since the last call (restarts when the file shrinks)."""

    def __init__(self, path: Path, from_end: bool = True):
        self.path = Path(path)
        self._pos = self.path.stat().st_size if from_end and self.path.exists() else 0
        self._rest = b""

    def __call__(self) -> list[str]:
        try:
            size = self.path.stat().st_size
        except OSError:
            return []
        if size < self._pos:
            self._pos, self._rest = 0, b""
        if size == self._pos:
            return []
        with open(self.path, "rb") as fh:
            fh.seek(self._pos)
            data = fh.read(size - self._pos)
        self._pos = size
        data = self._rest + data
        *lines, self._rest = data.split(b"\n")
        return [line.decode("utf-8", errors="replace").rstrip("\r") for line in lines]


# --- one locate per game, shared by every channel and every responder ----------------------------


def rejected_beacon(report, slot: int) -> int | None:
    """The beacon a rejected slot was weighed at last, or None (#1136). A beacon refused for its
    registers comes first; one taken for a copy only when there is no other (after a load in run
    mode a neighbour's nodes can leave the live beacon looking like a copy: the channel then
    tells the two apart by whether the beacon moves, see MemChannel._ask_rediscovery)."""
    rows = [r for r in report.weighed.get(slot, []) if not r.get("took")]
    rows.sort(key=lambda r: str(r.get("why", "")).startswith("a copy"))
    for row in rows[:1]:
        try:
            return int(str(row["beacon"]), 16)
        except (KeyError, ValueError):
            return None
    return None


#: What ``MemChannel._begin`` returns when the seq node moved during its write (#1148).
MAY_RUN = "the write of seq may have landed before its node moved"
#: How long a locate waits for another process's locate of the same game (the lock) before it
#: scans on its own. P9's full passes took 200-354 s, past the old 180 s, so three responders
#: scanned 40 GB each at once. A holder that exits, crashes or fails releases the lock at once
#: (the OS drops a dead process's file lock; a failed locate releases it in ``finally``), so a
#: longer wait never outlasts the holder (#1145).
LOCK_WAIT_S = 900.0


class CellCache:
    """``<dir>/memcells-<pid>-<create_time>.json``: the cells a locate found, by slot, so every
    LiveLink and every restarted harness on the same game loads them (about 1 ms, then the
    guard and the self-check) instead of scanning 8 GB again. ``memcells-<pid>.lock`` makes the
    locate itself one at a time across processes; the holder writes the cache."""

    def __init__(self, directory: Path | None, pid: int, create_time: int):
        self.dir = Path(directory) if directory else None
        self.path = self.dir / f"memcells-{pid}-{create_time}.json" if self.dir else None
        self.lock_path = self.dir / f"memcells-{pid}.lock" if self.dir else None

    def load(self) -> dict[int, Cells]:
        if self.path is None:
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return {int(slot): Cells.from_json(row) for slot, row in (data.get("slots") or {}).items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def load_rejected(self) -> dict[int, tuple[float, str, int | None]]:
        """The slots the last locate of this game rejected: (time, why, beacon or None) (#1145).
        A responder that waited for that locate takes its answer instead of scanning again."""
        if self.path is None:
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return {int(s): (float(r["t"]), str(r["why"]), None if r.get("at") is None else int(r["at"]))
                    for s, r in (data.get("rejected") or {}).items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def load_confirmed(self) -> dict[int, dict[str, int]]:
        """Every slot's cells as last confirmed in this game process, rejected ones included
        (#1148): a re-find prefers its own and leaves out the others'."""
        if self.path is None:
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return {int(s): {n: int(a, 16) for n, a in addrs.items()}
                    for s, addrs in (data.get("confirmed") or {}).items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def save(self, found: dict[int, Cells], drop: Iterable[int] = (), t: float = 0.0,
             rejected: dict[int, tuple[str, int | None]] | None = None) -> None:
        if self.path is None:
            return
        have = self.load()
        confirmed = {**{s: c.addrs for s, c in have.items()}, **self.load_confirmed()}
        refused = {s: {"t": r[0], "why": r[1], "at": r[2]} for s, r in self.load_rejected().items()}
        for slot in drop:
            have.pop(slot, None)
        have.update(found)
        confirmed.update({s: c.addrs for s, c in found.items()})
        for slot in found:
            refused.pop(slot, None)
        for slot, (why, at) in (rejected or {}).items():
            refused[slot] = {"t": t, "why": why, "at": at}
        body = {"slots": {str(s): c.to_json() for s, c in sorted(have.items())},
                "scale": next((c.scale for c in have.values()), None), "t": t,
                "rejected": {str(s): r for s, r in sorted(refused.items())},
                "confirmed": {str(s): {n: hex(a) for n, a in addrs.items()}
                              for s, addrs in sorted(confirmed.items())}}
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(body, indent=1), encoding="utf-8")
        # On Windows the replace fails (WinError 5) while another process has the cache open
        # for reading (load): try a few times, then leave the old file (the caller already has
        # its result; the cache only spares the next process a scan).
        for attempt in range(5):
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                if attempt == 4:
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
                    raise
                time.sleep(0.05 * (attempt + 1))

    def lock(self, wait_s: float, sleep: Callable[[float], None], clock: Callable[[], float]):
        """A held lock (call ``release()``), or None after ``wait_s`` (another process holds it)."""
        if self.lock_path is None:
            return _NoLock()
        self.dir.mkdir(parents=True, exist_ok=True)
        handle = open(self.lock_path, "a+b")             # noqa: SIM115 - closed by release()
        deadline = clock() + wait_s
        while True:
            if _try_lock(handle):
                return _FileLock(handle)
            if clock() >= deadline:
                handle.close()
                return None
            sleep(0.5)


class _NoLock:
    def release(self) -> None:
        pass


class _FileLock:
    def __init__(self, handle):
        self.handle = handle

    def release(self) -> None:
        try:
            _unlock(self.handle)
        finally:
            self.handle.close()


def _try_lock(handle) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(handle) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _thread_priority(level: int, thread_id: int | None = None) -> bool:
    """Set the calling thread's priority, or that of thread ``thread_id`` (Windows; elsewhere
    nothing). True when it took.

    The handle types must be declared: with ctypes' default int, GetCurrentThread's pseudo
    handle (-2) is passed as a 32-bit int and SetThreadPriority fails with ERROR_INVALID_HANDLE.
    Until 12-18 it was called that way, so the "below normal" locate worker ran at normal."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetCurrentThread.restype = wintypes.HANDLE
        k.GetCurrentThread.argtypes = ()
        k.SetThreadPriority.argtypes = (wintypes.HANDLE, ctypes.c_int)
        k.SetThreadPriority.restype = wintypes.BOOL
        if thread_id is None:
            return bool(k.SetThreadPriority(k.GetCurrentThread(), level))
        k.OpenThread.restype = wintypes.HANDLE
        k.OpenThread.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = k.OpenThread(0x0020, False, thread_id)        # THREAD_SET_INFORMATION
        if not handle:
            return False
        try:
            return bool(k.SetThreadPriority(handle, level))
        finally:
            k.CloseHandle(handle)
    except (OSError, AttributeError):
        return False


class _Promoting:
    """The process memory as the locate worker reads it: counts the bytes, and once the locate
    has run PROMOTE_AFTER_S, raises the worker to normal priority when the rate so far projects
    a locate longer than PROMOTE_PROJECTED_S (a below-normal thread starves on a loaded PC)."""

    def __init__(self, mem: ProcessMemory, clock: Callable[[], float], set_priority: Callable[[int], None],
                 note: Callable[..., None]):
        self.mem, self.clock, self.set_priority, self.note = mem, clock, set_priority, note
        self.t0 = clock()
        self.bytes = 0
        self.total = 0
        self.promoted = False
        #: Wall seconds of each read call (the locate row's read_ms_p50 / p99).
        self.read_s: list[float] = []
        self._once = threading.Lock()

    def regions(self) -> list[tuple[int, int]]:
        got = self.mem.regions()
        self.total = max(self.total, sum(size for _, size in got))
        return got

    def read(self, address: int, size: int) -> bytes:
        r0 = time.perf_counter()
        data = self.mem.read(address, size)
        self.read_s.append(time.perf_counter() - r0)
        self.bytes += len(data)
        self.check()
        return data

    def check(self, set_priority: Callable[[int], None] | None = None, by: str = "read") -> bool:
        """Promote once when the locate has run PROMOTE_AFTER_S and projects past
        PROMOTE_PROJECTED_S, or has read nothing at all yet. Called after every read, and from
        outside the worker (``by="timer"``, :meth:`Locator.nudge`): a worker starved before its
        first read returns cannot promote itself (12-18: under 1 MB read after 20.7 s)."""
        if self.promoted or not self.total:
            return False
        spent = self.clock() - self.t0
        if spent < PROMOTE_AFTER_S:
            return False
        projected = spent * self.total / self.bytes if self.bytes else float("inf")
        if projected <= PROMOTE_PROJECTED_S:
            return False
        with self._once:
            if self.promoted:
                return False
            self.promoted = True
        (set_priority or self.set_priority)(THREAD_PRIORITY_NORMAL)
        self.note("locate_priority", level="normal", after_s=round(spent, 3), by=by,
                  gb_per_s=round(self.bytes / spent / 1e9, 4),
                  projected_s=round(projected, 1) if projected != float("inf") else None)
        return True


class Locator:
    """Runs :func:`varnodes.locate_mailboxes` for one game, at most one at a time, in a worker
    thread (``threaded``) so a channel's poll and post never wait behind a scan, and shares the
    result with every channel of the session and, through :class:`CellCache`, every process.

    ``want(slot, newer_than)``: ("ok", Cells) | ("fail", why) | ("pending", None). A result is
    only given when it is newer than ``newer_than`` (None: any), so a channel whose cells went
    bad asks for a fresh locate and gets one."""

    def __init__(self, mem: ProcessMemory, *, cache_dir: Path | None = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 threaded: bool = False, note: Callable[..., None] | None = None,
                 lock_wait_s: float = LOCK_WAIT_S, move_wait_s: float = 6.0,
                 set_priority: Callable[[int], None] | None = None, slots: Iterable[int] | None = None,
                 isolated: bool | None = None):
        self.mem = mem
        #: Run the locate in a child process (memlocate.py) rather than a thread of this one
        #: (#423). The scan is about 24 s of Python CPU; in the responder its thread shared the
        #: GIL with the save reader, the world tree and the fast path, and rehearsal 8's two
        #: locates took 105 s and 436 s (process CPU 95 s and 389 s over them) where the
        #: standalone CLI took 27 s. A child has a GIL of its own. Default: threaded, on a real
        #: game process (WinProcess); the child's result reaches this one through CellCache.
        self.isolated = (threaded and isinstance(mem, WinProcess)) if isolated is None else isolated
        #: The slots of the session's countries. A first attach's beacon pass stops once each of
        #: these, and each slot whose country game.log shows logging mailbox lines (``saw``: the
        #: other responders' countries, so the cache still serves them), has a confirmed live
        #: beacon. None: the full pass.
        self.slots = sorted(set(slots)) if slots is not None else None
        self.logging: set[int] = set()
        #: The priority of the thread that runs a locate: below normal at the start of each
        #: locate, raised to normal when it starves (_Promoting). Default: the worker thread's
        #: real priority when threaded; a synchronous locator leaves its caller's thread alone.
        self.set_priority = set_priority or (_thread_priority if threaded else None)
        #: Raise the running worker from outside it (nudge): an injected set_priority is used
        #: as is; the default one targets the worker thread by its id.
        self._promote_outside = set_priority or (self._worker_priority if threaded else None)
        self._promoting: _Promoting | None = None
        self.cache = CellCache(cache_dir, getattr(mem, "pid", 0), getattr(mem, "create_time", 0))
        self.clock, self.sleep = clock, sleep
        self.threaded = threaded
        self.note = note or (lambda *a, **k: None)
        self.lock_wait_s, self.move_wait_s = lock_wait_s, move_wait_s
        self.found: dict[int, Cells] = {}
        self.rejected: dict[int, tuple[float, str]] = {}
        #: The beacon address a slot was last rejected at (#1136): its retry looks there first
        #: (a 64 MB pass) instead of reading all memory for beacons again (40 GB live in P9).
        self.rejected_at: dict[int, int] = {}
        #: Every slot's cells as last confirmed in this game process (#1148), kept when a slot
        #: is rejected: a re-find prefers its own nodes and leaves out the other slots'.
        self.confirmed: dict[int, dict[str, int]] = {}
        self.done_t: float | None = None
        self.error: str | None = None
        self.locates = 0
        self.cache_loads = 0
        self.reports: list[dict] = []
        self._mutex = threading.Lock()
        self._thread: threading.Thread | None = None

    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _worker_priority(self, level: int) -> bool:
        thread = self._thread
        return _thread_priority(level, thread.native_id) if thread is not None else False

    def saw(self, slot: int) -> None:
        """A country with mailbox slot ``slot`` logs mailbox lines: its mod is running."""
        if slot:
            self.logging.add(slot)

    def nudge(self) -> bool:
        """The promote check from outside the worker (MemChannel polls it while it locates)."""
        prom = self._promoting
        if prom is None or not self.busy() or self._promote_outside is None:
            return False
        return prom.check(self._promote_outside, by="timer")

    def want(self, slot: int, newer_than: float | None = None, near: int | None = None,
             scan: bool = True):
        """``scan=False``: answer from what was found or cached, else ("wait", None) and no
        scan is started (MemChannel's readiness gate)."""
        floor = -1e300 if newer_than is None else newer_than
        with self._mutex:
            if self.busy():
                return "pending", None
            have = self.found.get(slot)
            if have is not None and have.t > floor:
                return "ok", have
            cached = self.cache.load().get(slot)
            if cached is not None and cached.t > floor:
                self.cache_loads += 1
                self.found[slot] = cached
                return "ok", cached
            if self.done_t is not None and self.done_t > floor:
                rej = self.rejected.get(slot)
                return "fail", (rej[1] if rej and rej[0] > floor else self.error
                                or f"no beacon node for slot {slot} in the game's memory")
            if not scan:
                return "wait", None
            # a first attach scans for every slot (one scan serves every country, and the cache
            # every responder) and stops once the slots of the session and of every country seen
            # logging are confirmed; a re-find (near given) only for its own; either way the
            # result must hold the asker's slot
            stop_for = None
            if near is None and self.slots is not None:
                stop_for = sorted(set(self.slots) | self.logging | {slot})
            args = ([slot] if near is not None else None, near, floor, slot, stop_for)
            if self.threaded:
                self._thread = threading.Thread(target=self._run, args=args, daemon=True,
                                                name="memchannel-locate")
                self._thread.start()
                return "pending", None
        self._run(*args)
        with self._mutex:
            have = self.found.get(slot)
            if have is not None and have.t > floor:
                return "ok", have
            rej = self.rejected.get(slot)
            return "fail", (rej[1] if rej and rej[0] > floor else self.error
                            or f"no beacon node for slot {slot} in the game's memory")

    def _run(self, slots: list[int] | None, near: int | None, floor: float,
             asking: int | None = None, stop_for: list[int] | None = None) -> None:
        if self.isolated and self.cache.path is not None and getattr(self.mem, "pid", 0):
            if self._run_child(slots, near, floor, asking, stop_for):
                return
        self._run_here(slots, near, floor, asking, stop_for)

    def _child_command(self, slots, near, floor, asking, stop_for) -> list[str]:
        # "--name=value": a negative floor would read as an option of its own
        cmd = [sys.executable, "-m", "hoi4_harness.memlocate", f"--pid={self.mem.pid}",
               f"--cache-dir={self.cache.dir}", f"--floor={float(floor)!r}",
               f"--move-wait={float(self.move_wait_s)!r}", f"--lock-wait={float(self.lock_wait_s)!r}"]
        if slots:
            cmd.append("--slots=" + ",".join(str(s) for s in slots))
        if near is not None:
            cmd.append(f"--near={int(near)}")
        if asking is not None:
            cmd.append(f"--asking={int(asking)}")
        if stop_for:
            cmd.append("--stop-for=" + ",".join(str(s) for s in stop_for))
        # #1096: the child starts with the committed slot table (112 tags); this process may use
        # the playset's (KaiserreduX: 413, RUS at 341), and a beacon above the table's end is
        # no beacon at all to classify_beacon. Live 12-27 RUS never attached for that reason.
        cmd.append("--slot-tags=" + ",".join(modgen.slot_table()))
        return cmd

    def _run_child(self, slots, near, floor, asking, stop_for) -> bool:
        """The locate in a child process (``isolated``). True when the child answered (its
        result is taken in, found or not); False to run it here instead (no child)."""
        import subprocess

        cmd = self._child_command(slots, near, floor, asking, stop_for)
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = 0x08000000           # CREATE_NO_WINDOW
        src = str(Path(__file__).resolve().parents[1])
        env = {**os.environ, "PYTHONPATH": os.pathsep.join(
            p for p in (src, os.environ.get("PYTHONPATH", "")) if p)}
        t0 = self.clock()
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=self.lock_wait_s + 900,
                                  env=env, **kwargs)
            answer = json.loads((done.stdout or "").strip().splitlines()[-1])
        except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
            self.note("locate_child_failed", why=f"{type(exc).__name__}: {exc}")
            return False
        if not answer.get("opened", True):
            self.note("locate_child_failed", why=str(answer.get("error")))
            return False
        now = self.clock()
        cached = self.cache.load()
        given = {}
        for slot, row in (answer.get("cells") or {}).items():
            try:
                given[int(slot)] = Cells.from_json(row)
            except (KeyError, TypeError, ValueError, AttributeError):
                pass
        with self._mutex:
            for slot in answer.get("found") or []:
                cells = given.get(int(slot)) or cached.get(int(slot))
                if cells is not None:
                    cells.t = now
                    cells.source = "scan" if answer.get("ran") else "cache"
                    self.found[int(slot)] = cells
            for slot, why in (answer.get("rejected") or {}).items():
                self.found.pop(int(slot), None)
                self.rejected[int(slot)] = (now, str(why))
            for slot, addr in (answer.get("rejected_at") or {}).items():
                try:
                    self.rejected_at[int(slot)] = int(addr)
                except (TypeError, ValueError):
                    pass
            self.error = answer.get("error")
            if answer.get("ran"):
                self.locates += 1
            else:
                self.cache_loads += 1
            for report in answer.get("reports") or []:
                self.reports = (self.reports + [report])[-5:]
            self.done_t = now
        for row in answer.get("notes") or []:
            if isinstance(row, dict) and row.get("kind"):
                self.note(str(row["kind"]), **{k: v for k, v in row.items() if k != "kind"},
                          isolated=True)
        for report in answer.get("reports") or []:
            self.note("locate", near=hex(near) if near else None, isolated=True,
                      wall_s=round(now - t0, 3), **report)
        if answer.get("error"):
            self.note("locate_error", why=answer["error"], isolated=True)
        return True

    def _run_here(self, slots: list[int] | None, near: int | None, floor: float,
                  asking: int | None = None, stop_for: list[int] | None = None) -> None:
        mem = self.mem
        cpu0 = time.thread_time()
        pcpu0 = time.process_time()
        priority = "unchanged"
        if self.set_priority is not None:
            took = self.set_priority(THREAD_PRIORITY_BELOW_NORMAL)
            priority = "below normal" if took is not False else "unchanged (SetThreadPriority failed)"
            mem = _Promoting(self.mem, self.clock, self.set_priority, self.note)
        lock = self.cache.lock(self.lock_wait_s, self.sleep, self.clock)
        if isinstance(mem, _Promoting):
            mem.t0 = self.clock()             # the scan's own time, not the wait for the lock
            self._promoting = mem
        try:
            # someone may have located while this one waited for the lock: enough only when it
            # found the slot that asked (another country's fresh entry is not an answer)
            fresh = {s: c for s, c in self.cache.load().items() if c.t > floor}
            need = asking if asking is not None else (slots[0] if slots else None)
            if fresh and (need in fresh if need is not None else True):
                with self._mutex:
                    self.found.update(fresh)
                    self.cache_loads += 1
                    self.done_t = self.clock()
                return
            # #1145: or it rejected the slot that asked: the same pass again would read the same
            # memory and reject it the same way; take that answer (its retry goes near the beacon)
            refused = self.cache.load_rejected().get(need) if need is not None and near is None else None
            if refused is not None and refused[0] > floor:
                with self._mutex:
                    self.found.update(fresh)
                    self.found.pop(need, None)
                    self.rejected[need] = (self.clock(), refused[1])
                    if refused[2] is not None:
                        self.rejected_at[need] = refused[2]
                    self.cache_loads += 1
                    self.done_t = self.clock()
                self.note("locate_shared_reject", slot=need, why=refused[1])
                return
            known = {**self.cache.load_confirmed(),
                     **{s: c.addrs for s, c in self.cache.load().items()}}
            with self._mutex:
                known.update(self.confirmed)
                known.update({s: c.addrs for s, c in self.found.items()})
            report = varnodes.locate_mailboxes(
                mem, slots, near=near, clock=self.clock, sleep=self.sleep,
                move_wait_s=self.move_wait_s, note=self.note, stop_for=stop_for,
                known_cells=known)
            now = self.clock()
            for cells in report.cells.values():
                cells.t = now
            summary = report.summary()
            # cpu_s far below scan_s: the worker waited (CPU starved, or the GIL held by the
            # responder's other threads); close to it: the reads themselves were slow
            summary["cpu_s"] = round(time.thread_time() - cpu0, 3)
            # the whole responder's CPU over the same span: with cpu_s, GIL waits (the process
            # busy, this thread not) apart from a CPU-starved process (both low)
            summary["process_cpu_s"] = round(time.process_time() - pcpu0, 3)
            if isinstance(mem, _Promoting) and mem.read_s:
                summary["read_ms_p50"] = round(1000 * _pct(mem.read_s, 0.50), 3)
                summary["read_ms_p99"] = round(1000 * _pct(mem.read_s, 0.99), 3)
                summary["reads"] = len(mem.read_s)
            summary["priority"] = ("raised to normal" if isinstance(mem, _Promoting) and mem.promoted
                                   else priority)
            # the result first: a cache that cannot be written must not throw a finished scan away
            with self._mutex:
                self.locates += 1
                self.found.update(report.cells)
                self.confirmed.update({s: dict(c.addrs) for s, c in report.cells.items()})
                for s, why in report.rejected.items():
                    self.found.pop(s, None)
                    self.rejected[s] = (now, why)
                    at = rejected_beacon(report, s)
                    if at is not None:
                        self.rejected_at[s] = at
                self.error = None
                self.reports = (self.reports + [summary])[-5:]
                self.done_t = now
            self.note("locate", near=hex(near) if near else None, **summary)
            if lock is not None:
                try:
                    self.cache.save(report.cells, drop=report.rejected, t=now,
                                    rejected={s: (why, rejected_beacon(report, s))
                                              for s, why in report.rejected.items()})
                except OSError as exc:
                    self.note("cache_save_failed", why=f"{type(exc).__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001 - a failed locate is a backoff, never a crash
            with self._mutex:
                self.error = f"locate failed: {type(exc).__name__}: {exc}"
                self.done_t = self.clock()
            self.note("locate_error", why=self.error)
        finally:
            self._promoting = None
            if lock is not None:
                lock.release()

    def known(self, slot: int) -> Cells | None:
        """The last located (or cached) cells of ``slot``, whatever their age: a re-check's input."""
        with self._mutex:
            have = self.found.get(slot)
        if have is None:
            have = self.cache.load().get(slot)
        return have


# --- the channel -----------------------------------------------------------------------------------


@dataclass
class _Pending:
    seq: int
    op: int
    args: tuple[int, ...]
    prev: int
    mark: int
    t0: float
    b0: int
    hour0: int | None
    acked_at: float | None = None
    ack_hours: int | None = None
    echo: bool = False


def _pct(values: list[float], q: float) -> float | None:
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    return values[min(len(values) - 1, max(0, int(round(q * len(values))) - 1))]


def _rows_in_one_write(method):
    """The journal rows a channel's ``method`` notes go out in one write when it returns (#1624).

    A post writes ten cells and each write has its row. Written one by one, every row made
    the folder, opened the file, wrote and closed it: four more calls that let go of the
    interpreter between two writes to the game, so a thread that computes stood between
    them. Each row keeps its own time. A process killed between the writes and the row
    write loses the rows of that one post, at most eleven. Only the rows of the thread that
    posts are held back: the locator notes from a thread of its own, and writes at once."""
    @functools.wraps(method)
    def run(self, *args, **kw):
        if self._batch is not None or self.journal is None:
            return method(self, *args, **kw)
        rows: list[str] = []
        self._batch = (threading.get_ident(), rows)
        try:
            return method(self, *args, **kw)
        finally:
            self._batch = None
            if rows:
                self._write_rows(rows)
    return run


class MemChannel:
    """One harness country's mailbox in one running game.

    ``log`` returns the game.log lines written since its last call (a :class:`LogFollower`).
    Drive it with :meth:`poll` (never blocks behind a scan when its locator is threaded) or
    :meth:`discover` (polls until ready); then :meth:`post`."""

    def __init__(self, mem: ProcessMemory, tag: str, log: Callable[[], list[str]],
                 run_dir: Path | None = None, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, locator: Locator | None = None,
                 rng: random.Random | None = None, echo_timeout_s: float = ECHO_TIMEOUT_S):
        self.mem = mem
        self.tag = tag.upper()
        self.slot = modgen.mb_slot(self.tag)
        if self.slot == 0:
            raise Refused(f"{self.tag} has no mailbox slot (not a country tag of the installed "
                          "playset: modgen.write_playset_tags)")
        self._log = log
        self.journal = Path(run_dir) / "memchannel.jsonl" if run_dir else None
        #: The rows held back for one write and the thread whose rows they are
        #: (``_rows_in_one_write``), and whether the journal's folder has been made.
        self._batch: tuple[int, list[str]] | None = None
        self._journal_dir = False
        self.clock, self.sleep = clock, sleep
        self.locator = locator or Locator(mem, clock=clock, sleep=sleep, note=self._note, slots=[self.slot])
        self.rng = rng or random.Random()
        self.echo_timeout_s = echo_timeout_s
        now = clock()
        self.state, self.reason, self.since = "detached", "not attached yet", now
        self.cells: dict[str, int] = {}
        self.scale: int | None = None
        self.lines: list[MbLine] = []
        #: Every click-marker line (``LLMB|v5|click|<nonce>``: an order passed its own guard).
        #: Untagged, so with several countries it holds theirs too.
        self.clicks: list[str] = []
        #: Live sight answers (#496, world_sight.py): each ``LLMB|v5|sight|tag=<this>|q=<seq>``
        #: header opens a block that holds every LLMB line logged after it until this country's
        #: next mb line (the op's ack: the dispatch logs it right after the body), as
        #: ``{"q": seq, "lines": [...], "closed": bool}``, newest last.
        self.sights: deque[dict] = deque(maxlen=SIGHTS_KEPT)
        self._sight_open: dict | None = None
        self.pending: _Pending | None = None
        self.breaker_until = -1e300
        self.retry_at = 0.0
        self._failed_at = now
        self.changed = True
        self._newer_than: float | None = None
        self._near: int | None = None
        self._near_retry: int | None = None     # #1136: the rejected beacon being retried near
        #: #1148: the last write's node lost its name before the read-back; the op/seq a post
        #: wrote when its seq node moved so (it may run: a not-retracted Timeout)
        self._put_lost = False
        self._unsure: tuple[int, int] | None = None
        #: #1136: the rejected beacon's (address, value) when last seen, and the beacon this
        #: failure chain asked the mod to rediscover at (MemChannel._ask_rediscovery)
        self._redisc_seen: tuple[int, int] | None = None
        self._redisc_asked: int | None = None
        self._bad_checks = 0
        self._backoff_n = 0
        #: The readiness gate (GATE_FALLBACK_S): this country's mailbox lines read so far, how
        #: many had been read when the channel (re)started looking (a count, not a time: lines
        #: read in the same poll as a re-find came before it), and since when the rest of the
        #: mod has been logging while this country's lines were missing.
        self._evidence_n = 0
        self._gate_n = 0
        self._chatter_from: float | None = None
        self._chatter_at = -1e300
        #: The last failure came from a locate that ran before this country's mod had logged:
        #: its first line cuts that backoff short (once; the next locate has the evidence).
        self._failed_blind = False
        self._attach_t0 = now
        self._beacon_raw: int | None = None
        self._beacon_at = now
        #: The beacon cell has changed since the cells were attached. Frozen nodes a load left
        #: intact (names and values in place) never change, so no write goes out before this.
        self._moved = False
        self._log_at = now
        self._line_times: list[float] = []
        self._inconsistent: set[int] = set()
        self._h_max: int | None = None
        self._h_ref: int | None = None
        self._unjudged: list[tuple[int, int]] = []
        self._last_guard = now
        self._disc_tries = 0
        self._disc_b: int | None = None
        self._seq_wait_b: int | None = None
        #: An ack timeout asks for a re-check of the located cells at their addresses before a
        #: full locate; one re-check per failure chain (cleared when the channel is ready).
        self._reverify = False
        self._reverified = False
        self.metrics: dict = {"attaches": 0, "refinds": 0, "backoffs": 0, "breaker_trips": 0,
                              "posts": 0, "acks": 0, "timeouts": 0, "attach_s": [], "locate": None,
                              "ack_wall_s": [], "ack_hours": [], "last_failure": None}

    # --- the log ---------------------------------------------------------------------------

    def _feed(self) -> list[MbLine]:
        new = []
        now = self.clock()
        for raw in self._log():
            got = parse_mb(raw)
            if got is None and "LLMB|v5|click|" in raw:
                self.clicks.append(raw)
            if got is None and "LLMB|v5|" in raw:
                self._sight_line(raw)
            elif got is not None and got.tag == self.tag and self._sight_open is not None:
                self._sight_open["closed"] = True
                self._sight_open = None
            if got is not None and got.tag != self.tag:
                self.locator.saw(modgen.mb_slot(got.tag))
            if got is None or got.tag != self.tag:
                if "LLMB|v5|" in raw and "][" in raw:          # the rest of the mod, dated
                    if self._chatter_from is None:
                        self._chatter_from = now
                    self._chatter_at = now
                continue
            new.append(got)
            self.lines.append(got)
            self._evidence_n += 1
            self.locator.saw(self.slot)
            self._log_at = now
            self._line_times = (self._line_times + [now])[-40:]
            stamp = _hour_number(got)
            if "b" in got.fields and stamp is not None:
                # judged against the next beacon read (_observe_beacon), which comes after it
                self._unjudged = (self._unjudged + [(stamp, got.int("b"))])[-64:]
            if stamp is not None:
                self._h_max = stamp if self._h_max is None else max(self._h_max, stamp)
        if len(self.lines) > 5000 and self.pending is None:
            del self.lines[:-2000]
        return new

    def _sight_line(self, raw: str) -> None:
        head = _SIGHT_HEAD.search(raw)
        if head is not None and head.group("tag").upper() == self.tag:
            if self._sight_open is not None:
                self._sight_open["closed"] = True
            try:
                q = int(round(float(head.group("q"))))
            except ValueError:
                q = None
            self._sight_open = {"q": q, "lines": [raw], "closed": False}
            self.sights.append(self._sight_open)
        elif self._sight_open is not None:
            if len(self._sight_open["lines"]) < SIGHT_LINES_MAX:
                self._sight_open["lines"].append(raw)

    def sight(self, seq: int) -> dict | None:
        """The sight block whose header carried ``seq`` (newest first), or None."""
        for block in reversed(self.sights):
            if block["q"] == seq:
                return block
        return None

    # --- journal, state --------------------------------------------------------------------------

    def _note(self, kind: str, **fields) -> None:
        if self.journal is None:
            return
        row = {"t": round(self.clock(), 3), "kind": kind, "tag": self.tag, **fields}
        line = json.dumps(row, default=str) + "\n"
        held = self._batch
        if held is not None and held[0] == threading.get_ident():
            held[1].append(line)
            return
        self._write_rows([line])

    def _write_rows(self, rows: list[str]) -> None:
        """Append ``rows`` to the journal in one write. The folder is made once, and again
        when it has gone."""
        for again in (False, True):
            try:
                if again or not self._journal_dir:
                    self.journal.parent.mkdir(parents=True, exist_ok=True)
                    self._journal_dir = True
                with open(self.journal, "a", encoding="utf-8") as fh:
                    fh.write("".join(rows))
                return
            except FileNotFoundError:
                continue                    # the folder was removed: made again, once
            except OSError:
                return

    def _set(self, state: str, reason: str) -> None:
        if state != self.state or reason != self.reason:
            self._note("state", state=state, reason=reason, was=self.state,
                       after_s=round(self.clock() - self.since, 3))
            if state != self.state:
                self.since = self.clock()
            self.state, self.reason = state, reason
            self.changed = True

    def _refind(self, why: str, reverify: bool = False) -> None:
        """The cells are no longer trusted: locate again (the old beacon's memory first).

        ``reverify``: the failure says nothing against the cells themselves (an ack timeout), so
        first re-check the located cells where they are (17 reads of 40 bytes) and attach again
        if they pass; once per failure chain, so cells that pass but do not work still get a
        full locate at the next failure."""
        self._reverify = reverify and not self._reverified
        self.metrics["refinds"] += 1
        self.metrics["last_failure"] = why
        self._near = self.cells.get(BEACON) or self._near
        self._drop_cells()
        self._newer_than = self.clock()
        self._attach_t0 = self.clock()
        self._backoff_n = 0                   # a reload does not inherit an old failure chain
        self._reset_gate()
        self._set("detached", f"re-finding: {why}")

    def _fail(self, why: str) -> None:
        delay = BACKOFF_S[self._backoff_n] if self._backoff_n < len(BACKOFF_S) else BACKOFF_CAP_S
        self._backoff_n += 1
        self.metrics["backoffs"] += 1
        self.metrics["last_failure"] = why
        if self.cells:
            self._near = self.cells.get(BEACON)
        self._drop_cells()
        self._failed_blind = self._evidence_n == self._gate_n
        self._failed_at = self.clock()
        self._reset_gate(chatter=False)       # the fallback's 60 s need not be waited again
        self.retry_at = self._failed_at + delay
        self._set("backoff", why)

    def _drop_cells(self) -> None:
        self.cells, self.scale, self.pending = {}, None, None
        self._beacon_raw = None
        self._moved = False
        self._inconsistent.clear()
        self._disc_tries, self._disc_b, self._seq_wait_b = 0, None, None

    def _trip(self, why: str) -> None:
        self.breaker_until = self.clock() + BREAKER_S
        self.metrics["breaker_trips"] += 1
        self._note("breaker", why=why, until_s=BREAKER_S)

    def breaker_on(self) -> bool:
        return self.clock() < self.breaker_until

    def status(self) -> str:
        """What the channel is doing, for people (baked.Delivery, the metrics file)."""
        now = self.clock()
        if self.breaker_on():
            until = time.strftime("%H:%M", time.localtime(time.time() + self.breaker_until - now))
            return f"write breaker until {until}"
        if self.state in ("detached", "locating"):
            return f"locating ({now - self.since:.0f} s)"
        if self.state == "waiting":
            return f"waiting for {self.tag}'s mailbox lines in game.log ({now - self.since:.0f} s)"
        if self.state == "ending_disc":
            return "ending discovery"
        if self.state == "echo":
            return "checking the channel with an echo"
        if self.state == "backoff":
            return f"backing off: {self.reason}, retry in {max(0.0, self.retry_at - now):.0f} s"
        if self.state == "paused":
            return "game paused"
        return self.state

    def ready(self) -> bool:
        return self.state == "ready" and not self.breaker_on()

    # --- memory ------------------------------------------------------------------------------------

    def _get(self, name: str) -> int | None:
        """The cell's int64, or None (the re-find is started) when the node lost its name."""
        if name not in self.cells:
            return None
        raw = guard(self.mem, self.cells[name], name)
        if raw is None:
            # Re-check the cells where they are first (rehearsal 7, 12-24: llmb_mb_slot failed
            # its name check once, the full locate took 237 s, and every cell was found at the
            # same address). A real load fails the re-check and gets the full locate.
            self._refind(f"{name} no longer carries its name (freed or reused: a load?)", reverify=True)
        return raw

    def _put(self, name: str, value: int, mod_may_write: Iterable[int] = ()) -> bool:
        """Guard, write 8 bytes, read back. False (and the cells are re-found) on any mismatch,
        except a read-back in ``mod_may_write`` (values the mod itself writes to this cell at
        its tick): then False with no breaker and no re-find, and the caller tries again."""
        if self.breaker_on() or self._get(name) is None:
            return False
        want = encode(value, self.scale)
        address = self.cells[name]
        try:
            self.mem.write(address, want)
        except (ChannelError, OSError, ValueError) as exc:
            self._trip(f"write of {name} failed: {exc}")
            self._refind(f"write of {name} failed")
            return False
        back = guard(self.mem, address, name)
        self._note("write", reg=name, addr=hex(address), value=value)
        self._put_lost = back is None
        if back is None:
            # #1148: the node lost its name between the guard and the read-back: the game freed
            # and made it again (live, 48 bytes on), so the write may or may not have reached
            # the new node. Not a fault of the cells: no breaker, re-find (re-check first).
            self._refind(f"{name} no longer carries its name (freed or reused: moved during a "
                         "write)", reverify=True)
            return False
        if (back is not None and back != struct.unpack("<q", want)[0] and self.scale
                and back % self.scale == 0 and back // self.scale in set(mod_may_write)):
            self._note("overwritten_by_mod", reg=name, value=back // self.scale)
            return False
        if back != struct.unpack("<q", want)[0]:
            self._trip(f"read-back of {name}: {back} != {struct.unpack('<q', want)[0]}")
            self._refind(f"read-back mismatch on {name}")
            return False
        return True

    def _beacon_now(self) -> int | None:
        """Read the beacon cell now (and record it): the baseline for counting game hours from
        a write. The last poll's reading is stale by however long the writes took (12-18: ten
        guarded writes, 0.86 s, about 4 game hours at the speed the game ran)."""
        raw = guard(self.mem, self.cells[BEACON], BEACON) if BEACON in self.cells else None
        if raw is not None and self.scale:
            self._observe_beacon(raw, self.clock())
        return self._beacon_raw

    def _hours_since(self, b_raw: int | None) -> int:
        if b_raw is None or self._beacon_raw is None or not self.scale:
            return 0
        return (self._beacon_raw // self.scale - b_raw // self.scale) % modgen.BEACON_SLOT

    def _observe_beacon(self, raw: int, now: float) -> bool:
        """Record a fresh read of the beacon cell. True when it has not moved since the last read.

        The lines read since the last read are judged here, against a cell value read AFTER
        them: a line logged after the cell last moved (stamp past ``_h_ref``) whose beacon value
        is ahead of the cell is impossible for the live cell (the game sets it before it logs
        it), so it counts toward a stale cell."""
        unjudged, self._unjudged = self._unjudged, []
        if raw != self._beacon_raw:
            if self._beacon_raw is not None:
                self._moved = True
            self._beacon_raw, self._beacon_at = raw, now
            self._h_ref = self._h_max
            self._inconsistent.clear()
            return False
        cell = raw // self.scale
        for stamp, b in unjudged:
            if self._h_ref is not None and stamp > self._h_ref:
                if 0 < (b - cell) % modgen.BEACON_SLOT < AHEAD_LIMIT:
                    self._inconsistent.add(b)
        return True

    def _paused(self, now: float) -> bool:
        return now - self._beacon_at > PAUSE_S and now - self._log_at > PAUSE_S

    def _beacon_live(self, now: float) -> bool:
        """May the cells be written now? Only when the beacon cell has been seen to change since
        the cells were attached, and changed within the last PAUSE_S.

        Nodes a load freed but left intact pass every guard (name, slot, on, h agrees with the
        beacon), but their beacon never changes again. Cells loaded from the cache, and cells
        just back from a pause (a save loaded in the meantime: the game is still while it
        loads), are therefore written only after a tick has moved the beacon (#324 review)."""
        return self._moved and now - self._beacon_at <= PAUSE_S

    def _stale_why(self, now: float) -> str | None:
        """Why the beacon cell is no longer this country's live beacon, judged against game.log
        (call right after _observe_beacon reported it still), or None."""
        if len(self._inconsistent) >= 3:
            return "the beacon stands still while game.log moves on"
        recent = [t for t in self._line_times if t > now - STALE_RECENT_S]
        if now - self._beacon_at > STALE_S and len(recent) >= 3:
            return (f"the beacon has not moved for {now - self._beacon_at:.0f} s while game.log "
                    "keeps moving")
        return None

    def _watch(self, now: float) -> bool:
        """Is the attached beacon still this country's live beacon? Re-finds when not."""
        raw = self._get(BEACON)
        if raw is None:
            return False
        if classify_beacon(raw, [self.slot]) != (self.slot, self.scale):
            self._refind(f"the beacon holds {raw / self.scale:g}, outside slot {self.slot}'s range")
            return False
        if self._observe_beacon(raw, now):
            why = self._stale_why(now)
            if why is not None:
                self._refind(why)
                return False
        if now - self._last_guard >= GUARD_EVERY_S:
            self._last_guard = now
            for name in CELL_NAMES:
                if self._get(name) is None:
                    return False
        return True

    # --- the state machine -------------------------------------------------------------------------

    def poll(self) -> str:
        """One step (non-blocking, except a synchronous locator's scan). Returns the state."""
        self._feed()
        now = self.clock()
        if self.state == "backoff":
            if self._failed_blind and self._evidence_n > self._gate_n:
                # that locate ran before the mod made its nodes: its failure says nothing
                self._failed_blind = False
                self._backoff_n = 0
                self._note("backoff_cut", why="the mod's first mailbox line since the failure",
                           was_retry_in_s=round(self.retry_at - now, 3))
                self.retry_at = now
            if now < self.retry_at:
                return self.state
            # any locate that finished after the failure will do (another channel's included)
            self._newer_than = self._failed_at
            self._attach_t0 = now
            self._set("detached", "retrying after backoff")
        if self.state in ("detached", "locating", "waiting"):
            self._locate_step()
            if self.state not in ("ending_disc", "echo"):
                return self.state
            now = self.clock()
        if not self._watch(now):
            return self.state
        if self.state == "ending_disc":
            self._end_disc_step()
        elif self.state == "echo":
            self._echo_step(now)
        elif self.state in ("ready", "paused"):
            disc = self._get(DISC)
            if disc is None:
                return self.state
            if disc:
                # on_startup ran again (a new game, or the daily watchdog): discovery restarted
                self._note("disc_again")
                self._set("ending_disc", "the mod restarted discovery")
                return self.state
            paused = self._paused(now)
            if paused and self.state == "ready":
                self._set("paused", "game paused")
            elif not paused and self.state == "paused":
                self._set("ready", "ready")
        return self.state

    def _locate_step(self) -> None:
        if self._reverify:
            self._reverify = False
            known = self.locator.known(self.slot)
            if known is not None and known.slot == self.slot:
                ok, why, raws = check_cells(self.mem, known)
                if ok:
                    self._reverified = True
                    self._attach(known, raws, "reverify")
                    return
                self._note("reverify_failed", why=why)
        # a located or cached result needs no gate; only a new scan waits for the mod's lines
        status, got = self.locator.want(self.slot, self._newer_than, near=self._near,
                                        scan=self._gate_open())
        if status == "wait":
            if self.state != "waiting":
                self._set("waiting", f"no {self.tag} mailbox line in game.log yet: the mod has not "
                          "made its nodes (the menu, a loading screen, a paused game)")
            return
        if status == "pending":
            self.locator.nudge()
            if self.state != "locating":
                self._set("locating", "the locate is running")
            return
        if status == "fail":
            # #1136: a slot rejected at a beacon is retried near that beacon first; a near pass
            # that does not find it there reads all memory as before
            at = self.locator.rejected_at.get(self.slot)
            self._ask_rediscovery(at)
            if self._near_retry is not None:            # the near retry failed too: all memory next
                self._near = self._near_retry = None
            elif self._near is None and at is not None:
                self._near = self._near_retry = at
            self._fail(str(got))
            return
        cells: Cells = got
        self._feed()                  # drain what piled up during the locate: older than the cells
        ok, why, raws = check_cells(self.mem, cells)
        if cells.slot != self.slot:
            ok, why = False, f"cells of slot {cells.slot}, not {self.slot}"
        if not ok:
            self._note("check_failed", why=why, source=cells.source)
            self._bad_checks += 1
            if self._bad_checks >= 2:
                self._bad_checks = 0
                self._fail(f"the found cells failed the self-check: {why}")
            else:
                self._newer_than = self.clock()
            return
        self._bad_checks = 0
        self._attach(cells, raws, cells.source)

    def _ask_rediscovery(self, at: int | None) -> None:
        """#1136: a slot rejected in run mode cannot be told from a neighbour whose nodes sit
        nearer its beacon (a load moves the nodes but does not run on_startup, so discovery does
        not restart by itself). Its registers carry its own values only in discovery, so ask the
        mod for it: write MB_REDISCOVER into the beacon (llm_bridge_mb_tick). Only into this
        slot's beacon (the guard reads the name back, the value must be in this slot's range),
        and only once the beacon has been seen to move between two failed locates: a frozen
        copy never moves and is never written. Once per failure chain."""
        if at is None or self._redisc_asked == at:
            return
        raw = guard(self.mem, at, BEACON)
        got = classify_beacon(raw, [self.slot]) if raw is not None else None
        if got is None or got[0] != self.slot:
            self._redisc_seen = None
            return
        seen, self._redisc_seen = self._redisc_seen, (at, raw)
        if seen is None or seen[0] != at or seen[1] == raw:
            return
        try:
            self.mem.write(at, struct.pack("<q", modgen.MB_REDISCOVER * got[1]))
        except OSError as e:
            self._note("rediscover_failed", beacon=hex(at), why=str(e))
            return
        self._redisc_asked = at
        self._note("rediscover", beacon=hex(at), why="the slot was rejected in run mode and its "
                   "beacon moves: asked the mod to restart discovery")

    def _reset_gate(self, chatter: bool = True) -> None:
        self._gate_n = self._evidence_n
        if chatter:
            self._chatter_from = None

    def _gate_open(self) -> bool:
        """May a new scan start? Only once this country's mod has logged a mailbox line (any
        kind: disc, run, b, ack, redisc) since the channel started looking (GATE_FALLBACK_S)."""
        if self._evidence_n > self._gate_n:
            return True
        now = self.clock()
        if (self._chatter_from is not None and now - self._chatter_from >= GATE_FALLBACK_S
                and now - self._chatter_at <= PAUSE_S):
            if self.state == "waiting":
                self._note("gate_fallback", why=f"the mod has logged for {now - self._chatter_from:.0f} s "
                           f"without a {self.tag} mailbox line")
            return True
        return False

    def _attach(self, cells: Cells, raws: dict[str, int], source: str) -> None:
        self.cells, self.scale = dict(cells.addrs), cells.scale
        self._near = self._near_retry = None
        self._redisc_seen = self._redisc_asked = None
        self._beacon_raw, self._beacon_at = raws[BEACON], self.clock()
        self._moved = False
        self._h_ref = self._h_max
        self._inconsistent.clear()
        self._unjudged = []
        self._last_guard = self.clock()
        self.metrics["locate"] = self.locator.reports[-1] if self.locator.reports else None
        self.metrics["source"] = source
        self._note("attached", source=source, scale=self.scale,
                   cells={k: hex(v) for k, v in self.cells.items()}, windows=cells.windows,
                   disc=raws[DISC] // self.scale)
        if raws[DISC]:
            self._set("ending_disc", "the mod is in discovery mode")
        else:
            self._set("echo", "checking the channel with an echo")

    def _end_disc_step(self) -> None:
        disc = self._get(DISC)
        if disc is None:
            return
        if disc == 0:
            self._note("disc_ended", writes=self._disc_tries)
            self._set("echo", "checking the channel with an echo")
            return
        if self.breaker_on() or not self._beacon_live(self.clock()):
            return
        if self._disc_b is None or self._hours_since(self._disc_b) >= 3:
            if self._disc_tries >= DISC_WRITES:
                self._fail(f"the mod stayed in discovery after {DISC_WRITES} writes of spare = "
                           f"{modgen.MB_DONE}")
                return
            # the mod rewrites spare every discovery hour (llm_bridge_mb_disc_step) and zeroes it
            # when it leaves discovery (llm_bridge_mb_to_run): an hour landing between the write
            # and the read-back is the mod's own write, not corruption (#324 review)
            if self._put(SPARE, modgen.MB_DONE, mod_may_write=_disc_spare_values(self.slot)):
                self._disc_tries += 1
                self._disc_b = self._beacon_now()

    def _echo_step(self, now: float) -> None:
        if self.breaker_on():
            return
        if self.pending is None:
            seq, ack = self._get(SEQ), self._get(ACK)
            if seq is None or ack is None:
                return
            if seq != ack:                       # an op pending from the save: the mod runs it
                if self._seq_wait_b is None:
                    self._seq_wait_b = self._beacon_raw
                elif self._hours_since(self._seq_wait_b) >= ACK_HOURS:
                    self._fail("seq != ack for 3 game hours (the mod is not dispatching)")
                return
            if not self._beacon_live(now):
                return                           # not before a tick has shown the cells are live
            a0 = self.rng.randrange(1, MAX_CELL)
            err = self._begin(OP_ECHO, [a0, 0, 0, 0, 0, 0, 0, 0], echo=True)
            if err and self.state == "echo":
                self._fail(f"echo not written: {err}")
            return
        got = self._check(self.echo_timeout_s, hard=False)
        if got is None:
            return
        if isinstance(got, Ack) and got.ok == 1 and got.op == OP_ECHO:
            self._backoff_n = 0
            self._reverified = False
            self.metrics["attaches"] += 1
            self.metrics["attach_s"] = (self.metrics["attach_s"] + [round(now - self._attach_t0, 3)])[-20:]
            self._note("ready", attach_s=round(now - self._attach_t0, 3))
            self._set("ready", "ready")
        elif self.state == "echo":
            self._fail(f"echo failed: {got}")

    # --- posting -------------------------------------------------------------------------------------

    @_rows_in_one_write
    def _begin(self, op: int, args: Sequence[int], echo: bool = False) -> str | None:
        """Write args, op, then seq = ack + 1 (each guarded and read back). None when posted."""
        for name in (OP, *ARGS):
            if self._get(name) is None:
                return f"{name} lost its node"
        seq_raw, ack_raw = self._get(SEQ), self._get(ACK)
        if seq_raw is None or ack_raw is None:
            return "seq or ack lost its node"
        if seq_raw != ack_raw:
            return f"op seq={seq_raw // self.scale} is still pending (no ack yet)"
        prev = ack_raw // self.scale
        seq = prev % (SEQ_WRAP - 1) + 1
        for name, value in zip(ARGS, args, strict=True):
            if not self._put(name, value):
                return f"the write of {name} did not hold"
        if not self._put(OP, op):
            return "the write of the op did not hold"
        mark = len(self.lines)
        if not self._put(SEQ, seq):
            if self._put_lost:
                # the seq write may have landed before the node moved: the op may run
                self._unsure = (seq, op)
                return MAY_RUN
            return "the write of seq did not hold"
        self.metrics["posts"] += 1
        # the ack timeout counts game hours from HERE: the beacon read after seq is written, not
        # the poll's reading from before the ten writes (12-18: timed out 80 ms after the post)
        b0 = self._beacon_now()
        self.pending = _Pending(seq, op, tuple(args), prev, mark, self.clock(), b0 or 0,
                                self._newest_hour(), echo=echo)
        self._note("post", seq=seq, op=op, args=list(args), echo=echo)
        return None

    def _check(self, timeout_s: float, hard: bool) -> Ack | Timeout | None:
        """The pending post's outcome, or None while it is still in flight. The ack cell says
        when the game ran it; the ack line (op, arguments, ok) must then agree."""
        p = self.pending
        self._feed()
        now = self.clock()
        # the beacon BEFORE the ack cell: the hours judged below have all passed before the ack
        # read, so a read stalled under load cannot count hours the ack read did not see
        beacon = guard(self.mem, self.cells[BEACON], BEACON) if BEACON in self.cells else None
        ack_raw = self._get(ACK)
        if ack_raw is None:
            self.pending = None
            return Timeout(p.seq, p.op, now - p.t0, "the ack node vanished (a load?)", retracted=False)
        if beacon is not None and self._observe_beacon(beacon, now) and ack_raw != p.seq * self.scale:
            why = self._stale_why(now)
            if why is not None:
                # a load moved the variables under the post: these cells are frozen copies, so
                # nothing is written to them (no retraction); whether the op is in the save the
                # game loaded is unknown, so no plan fallback either
                self.pending = None
                self.metrics["timeouts"] += 1
                self._note("timeout", seq=p.seq, op=p.op, retracted=False, why=f"stale: {why}")
                self._refind(why)
                return Timeout(p.seq, p.op, now - p.t0, f"the cells went stale during the post "
                               f"({why}); nothing was taken back", retracted=False)
        if ack_raw == p.seq * self.scale:
            if p.acked_at is None:
                p.acked_at = now
                p.ack_hours = self._hours_since(p.b0)
            line = self._ack_line(p.seq, p.mark)
            if line is not None:
                self.pending = None
                return self._acked(line, p, now)
            if now - p.acked_at > LINE_GRACE_S:
                self.pending = None
                self._note("ack_no_line", seq=p.seq, op=p.op)
                return Timeout(p.seq, p.op, now - p.t0, "the game ran it (ack cell) but no ack line "
                               "arrived: the op ran, its result is unknown", retracted=False)
            return None
        hours = self._hours_since(p.b0)
        late = now - p.t0 > timeout_s and (hard or not self._paused(now))
        if hours >= ACK_HOURS or late:
            self.metrics["timeouts"] += 1
            out = self._retract(p, now)
            self.pending = None
            if hours >= ACK_HOURS and self.cells:
                self._refind(f"no ack within {ACK_HOURS} game hours", reverify=True)
            return out
        return None

    def _acked(self, line: MbLine, p: _Pending, now: float) -> Ack | Timeout:
        op, args = line.int("op"), tuple(line.int(f"a{i}") for i in range(8))
        # game hours from the post to the ack, by the beacon cell (game.log's stamps would add
        # its flush lag); the log's stamps only when the cell was not seen acking
        end_hour = _hour_number(line)
        hours = p.ack_hours
        if hours is None and end_hour is not None and p.hour0 is not None:
            hours = end_hour - p.hour0
        if op != p.op or args != tuple(p.args):
            self._trip(f"ack seq={p.seq} shows op {op} {list(args)}, written {p.op} {list(p.args)}")
            self._note("ack_mismatch", seq=p.seq, op=op, args=list(args), wrote=[p.op, *p.args])
            self._refind("an ack line did not match what was written")
            return Timeout(p.seq, p.op, now - p.t0, "the game ran a different op or arguments than "
                           "written; writes are stopped for 10 minutes", retracted=False)
        self.metrics["acks"] += 1
        self.metrics["ack_wall_s"] = (self.metrics["ack_wall_s"] + [round(now - p.t0, 3)])[-200:]
        if hours is not None:
            self.metrics["ack_hours"] = (self.metrics["ack_hours"] + [hours])[-200:]
        ack = Ack(p.seq, op, args, line.int("ok"), now - p.t0, hours)
        self._note("ack", seq=p.seq, op=op, ok=ack.ok, wall_s=round(ack.wall_s, 3), game_hours=hours,
                   echo=p.echo)
        return ack

    def _ack_line(self, seq: int, mark: int) -> MbLine | None:
        for line in self.lines[mark:]:
            if line.kind == "ack" and line.int("seq") == seq:
                return line
        return None

    def _retract(self, p: _Pending, now: float) -> Ack | Timeout:
        """Take a timed-out op back so it can never run late (the plan fallback would run it
        twice) nor run later with another post's arguments. ``retracted=True`` only when it is
        proven the game did not run it.

        The writes race the game thread: the mod's dispatch (llm_bridge_mb_tick) reads op, runs
        the op's effect, THEN logs the ack line (op, seq read at that moment) and sets
        ``ack = seq``. A dispatch already inside the effect when op is zeroed logs ``op=0``; one
        inside it when seq is set back sets ack to the old seq. Neither the ack line's op nor
        the ack cell proves a retraction (#324 review). So:

        1. zero the op cell (guarded, read back): a dispatch that reads op from here runs op 0;
        2. read the ack cell: at ``seq`` the game dispatched: go to 4; at ``prev``, 3;
        3. write seq back to ``prev``; if ack reached ``seq`` meanwhile, seq is set to ``seq``
           again so nothing stays pending;
        4. read the beacon cell, then wait for a ``mb|b`` line at or past that hour: the tick
           that logs it started after the writes, so every dispatch that could have raced them
           has logged its ack line before it. Then: an ack line for ``seq`` with the posted op
           is an Ack (it ran); no ack line at all since the post is a proven retraction; any
           other ack line (op 0, seq set back) is not proven either way: Timeout, not
           retracted (no fallback: an order lost beats an order run twice)."""
        wall = now - p.t0
        sc = self.scale
        got = self._get(OP)
        if got is None:
            return Timeout(p.seq, p.op, wall, "the op node vanished", retracted=False)
        if got != p.op * sc:
            self._note("timeout", seq=p.seq, op=p.op, retracted=False, why=f"op cell holds {got / sc:g}")
            self._refind("the op cell changed under the helper")
            return Timeout(p.seq, p.op, wall, "the op cell changed under the helper", retracted=False)
        if not self._put(OP, 0):
            return Timeout(p.seq, p.op, wall, "could not take the op back", retracted=False)
        ack = self._get(ACK)
        if ack != p.seq * sc:
            if ack is None or ack != p.prev * sc:
                self._note("timeout", seq=p.seq, op=p.op, retracted=False, why=f"ack cell holds {ack}")
                if self.cells:
                    self._refind("the ack cell changed under the helper")
                return Timeout(p.seq, p.op, wall, "the ack cell changed under the helper", retracted=False)
            if not self._put(SEQ, p.prev):
                self._note("timeout", seq=p.seq, op=p.op, retracted=False, why="seq not reset")
                return Timeout(p.seq, p.op, wall, "op zeroed but seq could not be set back: the game "
                               "may still dispatch", retracted=False)
            again = self._get(ACK)
            if again == p.seq * sc:              # dispatched between the read and the write
                self._put(SEQ, p.seq)
        return self._settle(p, wall)

    def _settle(self, p: _Pending, wall: float) -> Ack | Timeout:
        """Step 4 of :meth:`_retract`: what the log proves about the taken-back op."""
        b_raw = guard(self.mem, self.cells[BEACON], BEACON) if BEACON in self.cells else None
        if b_raw is None or not self.scale:
            self._note("timeout", seq=p.seq, op=p.op, retracted=False, why="no beacon to settle on")
            return Timeout(p.seq, p.op, wall, "the op was taken back but the beacon could not be "
                           "read to prove it did not run", retracted=False)
        b_after = b_raw // self.scale
        deadline = self.clock() + LINE_GRACE_S
        while True:
            self._feed()
            since = [line for line in self.lines[p.mark:] if line.kind == "ack"]
            ran = [line for line in since if line.int("seq") == p.seq and line.int("op") == p.op]
            if ran:
                return self._acked(ran[0], p, self.clock())
            if self._b_line_reached(b_after):
                if not since:
                    self._note("timeout", seq=p.seq, op=p.op, retracted=True)
                    return Timeout(p.seq, p.op, wall, "no ack; retracted (it will not run)", retracted=True)
                self._note("timeout", seq=p.seq, op=p.op, retracted=False, why="dispatch raced the "
                           "retraction", lines=[f"seq={x.int('seq')} op={x.int('op')} ok={x.int('ok')}"
                                                for x in since][:4])
                return Timeout(p.seq, p.op, wall, "the game dispatched while the op was being taken "
                               "back: it may have run", retracted=False)
            if self.clock() >= deadline:
                break
            self.sleep(0.05)
        self._note("timeout", seq=p.seq, op=p.op, retracted=False, why="no beacon line to settle on")
        return Timeout(p.seq, p.op, wall, "the op was taken back, but no game.log beacon line came to "
                       "prove it did not run", retracted=False)

    def _b_line_reached(self, b_after: int) -> bool:
        """The newest ``mb|b`` line of this country is for the beacon hour ``b_after`` or later."""
        for line in reversed(self.lines):
            if line.kind == "b" and "b" in line.fields:
                return 0 <= (line.int("b") - b_after) % modgen.BEACON_SLOT < AHEAD_LIMIT
        return False

    def post(self, op: int, args: Sequence[int] = (), *, timeout_s: float = 30.0,
             step_s: float = 0.05) -> Ack | Timeout | NotReady:
        """Write one op and wait (at most ``timeout_s``) for its ack. NotReady at once whenever
        the channel is not ready: it never waits behind a locate."""
        if self.breaker_on():
            return NotReady(self.status())
        if self.state == "paused":
            return NotReady("game paused")
        if self.state != "ready":
            return NotReady(f"the live channel is {self.status()}")
        args = [int(a) for a in args] + [0] * (8 - len(args))
        if len(args) != 8:
            return NotReady("at most 8 arguments", transient=False)
        # op 0 is what a retraction leaves in the op cell: never a real op
        if not 1 <= int(op) <= MAX_CELL or any(not 0 <= a <= MAX_CELL for a in args):
            return NotReady(f"op must be 1..{MAX_CELL} and arguments 0..{MAX_CELL} "
                            "(what the mod's op tables can mean)", transient=False)
        self._feed()
        if not self._watch(self.clock()) or self.state != "ready":
            return NotReady(f"the live channel is {self.status()}")
        if self._paused(self.clock()):
            self._set("paused", "game paused")
            return NotReady("game paused")
        if self.pending is not None:
            return NotReady(f"op seq={self.pending.seq} is still pending")
        # Not a byte before a tick shows the cells are live: after a pause (a save may have been
        # loaded meanwhile, leaving these nodes freed but intact) the first write waits for the
        # beacon to move; a frozen beacon never does, and the stale rules re-find (#324 review).
        # Nothing is written while waiting, so NotReady here is a safe plan fallback.
        deadline = self.clock() + timeout_s
        while not self._beacon_live(self.clock()):
            if self.clock() >= deadline:
                return NotReady(f"the beacon has not moved for {self.clock() - self._beacon_at:.0f} s "
                                "(waiting for a game hour before writing)")
            self.sleep(step_s)
            self._feed()
            if not self._watch(self.clock()) or self.state != "ready":
                return NotReady(f"the live channel is {self.status()}")
            if self._paused(self.clock()):
                self._set("paused", "game paused")
                return NotReady("game paused")
        err = self._begin(int(op), args)
        if err is MAY_RUN:
            seq, op_n = self._unsure
            self._note("timeout", seq=seq, op=op_n, retracted=False,
                       why="seq's node moved during the write: the op may run")
            return Timeout(seq, op_n, 0.0, "seq's node moved during the write: the game may run "
                           "the op (not retracted: do not fall back to the plan)", retracted=False)
        if err is not None:
            return NotReady(err)
        while True:
            got = self._check(timeout_s, hard=True)
            if got is not None:
                return got
            self.sleep(step_s)

    def discover(self, timeout_s: float = 600.0, step_s: float = 0.05) -> bool:
        """Poll until ready or ``timeout_s`` of (the channel's) clock."""
        deadline = self.clock() + timeout_s
        while self.clock() < deadline:
            if self.poll() == "ready":
                return True
            self.sleep(step_s)
        self._note("discover_timeout", seconds=timeout_s)
        return False

    def _newest_hour(self) -> int | None:
        for line in reversed(self.lines):
            n = _hour_number(line)
            if n is not None:
                return n
        return None

    def snapshot(self) -> dict:
        m = dict(self.metrics)
        now = self.clock()
        m.update(state=self.state, status=self.status(), reason=self.reason,
                 in_state_s=round(now - self.since, 3), scale=self.scale,
                 cells={k: hex(v) for k, v in self.cells.items()},
                 ack_wall_p50=_pct(m["ack_wall_s"], 0.5), ack_wall_p95=_pct(m["ack_wall_s"], 0.95),
                 ack_hours_p50=_pct(m["ack_hours"], 0.5), ack_hours_p95=_pct(m["ack_hours"], 0.95))
        return m


def _disc_spare_values(slot: int) -> set[int]:
    """What the mod writes to slot ``slot``'s spare register itself: its discovery values
    (llm_bridge_mb_disc_step: DISC_BASE + DISC_SLOT*slot + k + DISC_STRIDE*i, i = spare's
    register index, k = 0..DISC_STRIDE-1) and 0 (llm_bridge_mb_to_run)."""
    i = REGISTERS.index(SPARE)
    base = modgen.DISC_BASE + modgen.DISC_SLOT * slot + modgen.DISC_STRIDE * i
    return {0, *range(base, base + modgen.DISC_STRIDE)}


def _hour_number(line: MbLine) -> int | None:
    """Hours since 1.1.1 of a line's engine date stamp (for game-hour latencies)."""
    if not line.date:
        return None
    try:
        y, m, d = (int(x) for x in line.date.split("."))
    except ValueError:
        return None
    days = y * 365 + sum((31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)[:m - 1]) + d
    return days * 24 + (line.hour or 0)



# --- a session: every harness country of one running game ------------------------------------------


class _Fanout:
    """One game.log follower shared by several channels: each gets every new line once."""

    def __init__(self, source: Callable[[], list[str]], tags: Iterable[str]):
        self.source = source
        self.queues: dict[str, list[str]] = {t.upper(): [] for t in tags}

    def pump(self) -> None:
        lines = self.source()
        if lines:
            for queue in self.queues.values():
                queue.extend(lines)

    def reader(self, tag: str) -> Callable[[], list[str]]:
        def read() -> list[str]:
            self.pump()
            queue = self.queues[tag.upper()]
            out, queue[:] = list(queue), []
            return out
        return read


class Session:
    """The live channel for a running game: one MemChannel per harness country, one log, one
    :class:`Locator` (one scan serves every country; the cache in ``cache_dir`` serves every
    responder process on the same game).

    Track 3: ``Session.start(...)`` once the game is up and ``--live-channel`` is set; keep
    calling ``poll()`` (a background thread, every ~50 ms) until ``ready(tag)``; then
    ``deliver_order(tag, order)`` for each order. NotReady, or a Timeout with ``retracted``,
    means: compile the order into the plan instead (the fallback), and log why. A Timeout that
    is not retracted means the order may have run or may still run: do not fall back (it would
    run twice); the ack line, if it comes, is in the channel's ``lines``."""

    def __init__(self, mem: ProcessMemory, tags: Sequence[str], log: Callable[[], list[str]],
                 mod_dir: Path | None, run_dir: Path | None, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, cache_dir: Path | None = None,
                 threaded: bool = False, rng: random.Random | None = None, index=None,
                 peers: Sequence[str] = (), **kw):
        self.mem = mem
        #: The playset index: names in an order (a state, a region) are resolved with it before
        #: encoding (mb_ops.normalise_order, #349). Delivery sets it when it has one.
        self.index = index
        self.mod_dir = Path(mod_dir) if mod_dir is not None else None
        self._tables: dict[str, tuple] = {}
        self.run_dir = Path(run_dir) if run_dir else None
        self.clock = clock
        #: One caller at a time: LiveLink's thread polls every 50 ms while the responder posts;
        #: the channels, the shared log follower and its fan-out queues are not thread-safe
        #: (a line read by one between the other's copy and clear was lost, 12-17 review). The
        #: locate runs in the Locator's own thread, outside this lock. It has a line (#1624,
        #: chanturn.py): a look somebody waits for goes ahead of the background posts and of
        #: the orders that ask for it after the look began; orders keep the order they asked in.
        self.lock = chanturn.TurnLock()
        self.fanout = _Fanout(log, tags)
        journal = self.run_dir / "memchannel.jsonl" if self.run_dir else None

        def note(kind: str, **fields) -> None:
            if journal is None:
                return
            try:
                journal.parent.mkdir(parents=True, exist_ok=True)
                with open(journal, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"t": round(clock(), 3), "kind": kind, **fields}, default=str) + "\n")
            except OSError:
                pass

        if mod_dir is not None:
            # the slot table the install wrote for the playset's country tags (#703): a country
            # outside the committed DEFAULT_TAGS has its slot only there
            modgen.load_slot_tags(Path(mod_dir))
            from . import diplo_live

            diplo_live.load(mod_dir)        # the countries its diplomacy ops can name (#1184)
        self.locator = Locator(mem, cache_dir=cache_dir if cache_dir is not None else run_dir,
                               clock=clock, sleep=sleep, threaded=threaded, note=note,
                               # #1145: the session's other LLM countries too (``peers``), so the
                               # first pass confirms every slot of the game and the other
                               # responders attach from its cache instead of scanning again
                               slots=[s for t in [*tags, *peers] if (s := modgen.mb_slot(t))])
        self.channels = {t.upper(): MemChannel(mem, t, self.fanout.reader(t), run_dir, clock=clock,
                                               sleep=sleep, locator=self.locator, rng=rng, **kw)
                         for t in tags}
        self._metrics_at = -1e300
        self.tables = self.op_table = None
        if mod_dir is not None and (Path(mod_dir) / "llmb_mb_tables.json").exists():
            from .mb_ops import load_installed

            self.tables, self.op_table = load_installed(Path(mod_dir))

    @classmethod
    def start(cls, *, pid: int, pid_files: Iterable[Path], save: Path, game_log: Path,
              tags: Sequence[str], mod_dir: Path, run_dir: Path, cache_dir: Path | None = None,
              opener: Callable[[int], ProcessMemory] | None = None, threaded: bool = True,
              **kw) -> Session:
        mem = open_game(pid, pid_files=pid_files, save=save, opener=opener)
        try:
            return cls(mem, tags, LogFollower(game_log), mod_dir, run_dir, cache_dir=cache_dir,
                       threaded=threaded, **kw)
        except Exception:
            close_process(mem)
            raise

    def alive(self) -> bool:
        """The game process is still running (a dead one reads as empty memory, not an error)."""
        return process_alive(self.mem)

    def close(self) -> None:
        """Close the process handle (the session cannot be used afterwards)."""
        with self.lock:
            close_process(self.mem)

    def poll(self) -> dict[str, str]:
        with chanturn.background(), self.lock:      # the poll waits for looks and orders
            out = {tag: ch.poll() for tag, ch in self.channels.items()}
            self.write_metrics()
            return out

    def write_metrics(self, force: bool = False) -> None:
        """``<run>/memchannel-metrics.json``: every 10 s and on each state change."""
        if getattr(self, "run_dir", None) is None:
            return
        changed = any(ch.changed for ch in self.channels.values())
        due = self.clock() - self._metrics_at >= METRICS_EVERY_S
        if self.run_dir is None or not (force or changed or due):
            return
        for ch in self.channels.values():
            ch.changed = False
        self._metrics_at = self.clock()
        body = {"t": round(self.clock(), 3), "wall": time.strftime("%Y-%m-%d %H:%M:%S"),
                "locates": self.locator.locates, "cache_loads": self.locator.cache_loads,
                "locate_reports": self.locator.reports,
                "channels": {tag: ch.snapshot() for tag, ch in self.channels.items()}}
        turns = getattr(getattr(self, "lock", None), "stats", None)
        if turns is not None:
            body["turns"] = turns()       # #1624: who had the channel, and how long each waited
        try:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.run_dir / "memchannel-metrics.json.tmp"
            tmp.write_text(json.dumps(body, indent=1, default=str), encoding="utf-8")
            os.replace(tmp, self.run_dir / "memchannel-metrics.json")
        except OSError:
            pass

    def ready(self, tag: str | None = None) -> bool:
        if tag is None:
            return all(ch.ready() for ch in self.channels.values())
        ch = self.channels.get(tag.upper())
        return bool(ch and ch.ready())

    def status(self, tag: str) -> str:
        ch = self.channels.get(tag.upper())
        return ch.status() if ch is not None else f"not set up for {tag}"

    def tables_for(self, tag: str) -> tuple:
        """``(tables, op table)`` of ``tag``'s install: its own file (#349) or the shared one."""
        tag = tag.upper()
        cache = self.__dict__.setdefault("_tables", {})
        if tag not in cache:
            got = (getattr(self, "tables", None), getattr(self, "op_table", None))
            mod_dir = getattr(self, "mod_dir", None)
            if mod_dir is not None:
                from .mb_ops import load_installed, tables_file

                if (mod_dir / tables_file(tag)).exists():
                    try:
                        got = load_installed(mod_dir, tag)
                    except (OSError, ValueError):
                        pass
            cache[tag] = got
        return cache[tag]

    def encode(self, tag: str, op_name: str, args: dict) -> tuple[int, list[int]]:
        """The numbers a post carries (OpError when it cannot be encoded)."""
        from .mb_ops import OpError, encode_installed

        tables, op_table = self.tables_for(tag)
        if tables is None:
            raise OpError("no installed op tables (mb_ops.install_live was not run)")
        if op_name.startswith("diplo_live.") and getattr(self, "mod_dir", None) is not None:
            from .diplo_live import mismatch

            why = mismatch(self.mod_dir, tables)
            if why:
                raise OpError(why)
        return encode_installed(op_name, args, tables, op_table)

    def _same_tables(self, tag: str, ch, timeout_s: float) -> NotReady | None:
        """None once the running game has confirmed that it numbers the countries as this session's
        installed tables do (#1194, mb_ops.OP_TABLES); a NotReady that says why not until then.
        Asked once per country: a running game cannot load another mod, so its answer stands.
        Vanilla's tables carry no number, and nothing is asked."""
        from .diplo_live import OTHER_TABLE
        from .mb_ops import OK_RAN, OK_TABLE, OK_UNKNOWN, OP_TABLES, TABLES_ID

        number = getattr(self.tables_for(tag)[0], "extra", {}).get(TABLES_ID)
        agreed = self.__dict__.setdefault("_tables_agreed", {})
        if not number or agreed.get(tag) == OK_RAN:
            return None
        if tag not in agreed:
            got = ch.post(OP_TABLES, [int(number[0])], timeout_s=timeout_s)
            if isinstance(got, NotReady):
                return got
            if not isinstance(got, Ack) or got.ok not in (OK_RAN, OK_TABLE, OK_UNKNOWN):
                return NotReady("the running game has not confirmed its country numbers yet")
            agreed[tag] = got.ok        # 0: its mod is from an install without the check
        return None if agreed[tag] == OK_RAN else NotReady(OTHER_TABLE.format(where="running game"),
                                                           transient=False)

    def post(self, tag: str, op_name: str, args: dict, timeout_s: float = 30.0):
        from .mb_ops import OpError

        ch = self.channels.get(tag.upper())
        if ch is None:
            return NotReady(f"no channel for {tag}", transient=False)
        try:
            op, numbers = self.encode(tag, op_name, args)
        except OpError as exc:
            return NotReady(str(exc), transient=False)
        with self.lock:
            out = self._same_tables(tag.upper(), ch, timeout_s)
            if out is None:
                out = ch.post(op, numbers, timeout_s=timeout_s)
            self.write_metrics()
            return out

    def deliver_order(self, tag: str, order: dict, timeout_s: float = 30.0):
        """A baked order through the mailbox: Ack (ok=1 the order's own guard passed and it was
        given, 2 a guard said no, 0 unknown op/index), NotReady or a retracted Timeout (the
        caller compiles it into the plan), or a Timeout that is not retracted (may still run:
        no fallback)."""
        from .mb_ops import OpError, normalise_order, order_to_op

        if str((order or {}).get("name")) == "set_focus_path":
            # one order, several wants: the path's focuses each get a weight (focus_steer, 2b)
            from .focus_steer import deliver_live

            return deliver_live(self, tag, order, timeout_s=timeout_s)
        if str((order or {}).get("name")) == "steer_doctrine":
            # one doctrine's weight (#641): a steer_patch want on its row
            from .steer_patch import deliver_doctrine

            return deliver_doctrine(self, tag, order, timeout_s=timeout_s)
        if str((order or {}).get("name")) == "pick_focus":
            # the LLM's one focus: the pick gate's variables (#477)
            from .focus_steer import deliver_pick

            return deliver_pick(self, tag, order, timeout_s=timeout_s)
        try:
            tables, op_table_ = self.tables_for(tag)
            order = normalise_order(order, getattr(self, "index", None), tables, tag)
            op_name, args = order_to_op(order, op_table_)
        except OpError as exc:
            return NotReady(str(exc), transient=False)
        return self.post(tag, op_name, args, timeout_s=timeout_s)

    def stats(self) -> dict[str, dict]:
        return {tag: ch.snapshot() for tag, ch in self.channels.items()}


# --- the night's stages (overnight S8): python -m hoi4_harness.memchannel ---------------------------


def _wait_ready(session: Session, ch: MemChannel, discover_s: float, step_s: float, clock, sleep) -> None:
    deadline = clock() + discover_s
    while clock() < deadline and not ch.ready():
        session.poll()
        if ch.ready():
            break
        sleep(step_s)


def run_stage(session: Session, stage: str, *, tag: str, hours: int = 500, posts: int = 200,
              order: dict | None = None, discover_s: float = 900.0, step_s: float = 0.05,
              clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
              rng=None) -> dict:
    """One S8 stage; returns the report (also what ``main`` prints).

    * ``discover``: find the cells, end discovery, pass the echo. PASS: ready, one cell per name.
    * ``watch``: discover, then keep polling (never posting) for ``hours`` game hours. PASS: ready
      at the end, every re-find found the cells again.
    * ``echo``: discover, then ``posts`` op-1 posts with a random a0. PASS: every ack echoes a0
      and seq, p95 wall time <= 5 s.
    * ``order``: one baked order through ``deliver_order``. PASS: ok=1 in the ack line AND the
      order's click marker in game.log (the marker is logged inside the order's own guard).
    """
    rng = rng or random.Random()
    ch = session.channels[tag.upper()]
    report: dict = {"stage": stage, "tag": tag.upper()}
    started = clock()
    _wait_ready(session, ch, discover_s, step_s, clock, sleep)
    report["ready"] = ch.ready()
    report["attach_s"] = round(clock() - started, 3)
    report["scale"] = ch.scale
    report["cells"] = {r: hex(a) for r, a in ch.cells.items()}
    report["locate"] = session.locator.reports[-1:] or None
    if not ch.ready():
        report.update(passed=False, reason=ch.status())
        return report
    if stage == "discover":
        report["passed"] = len(ch.cells) == len(CELL_NAMES)
    elif stage == "watch":
        first = ch._newest_hour()
        refinds = ch.metrics["refinds"]
        while True:
            session.poll()
            now = ch._newest_hour()
            if first is not None and now is not None and now - first >= hours:
                break
            sleep(step_s)
        report.update(game_hours=(ch._newest_hour() or 0) - (first or 0),
                      refinds=ch.metrics["refinds"] - refinds, backoffs=ch.metrics["backoffs"])
        _wait_ready(session, ch, discover_s, step_s, clock, sleep)
        report["passed"] = ch.ready()
    elif stage == "echo":
        hours_taken, walls, bad = [], [], []
        for i in range(posts):
            a0 = rng.randrange(1, MAX_CELL)
            with session.lock:
                got = ch.post(OP_ECHO, [a0, i])
            if not isinstance(got, Ack) or got.args[:2] != (a0, i) or got.ok != 1:
                bad.append({"i": i, "got": repr(got)[:200]})
                _wait_ready(session, ch, discover_s, step_s, clock, sleep)
                continue
            hours_taken.append(got.game_hours)
            walls.append(got.wall_s)
        report.update(posts=posts, acks=len(walls), bad=bad[:10],
                      p50_hours=_pct(hours_taken, 0.5), p95_hours=_pct(hours_taken, 0.95),
                      p99_hours=_pct(hours_taken, 0.99),
                      p50_wall_s=_pct(walls, 0.5), p95_wall_s=_pct(walls, 0.95),
                      p99_wall_s=_pct(walls, 0.99))
        p95 = report["p95_wall_s"]
        report["passed"] = not bad and p95 is not None and p95 <= 5.0
    elif stage == "order":
        before = len(ch.clicks)
        got = session.deliver_order(tag, order or {})
        clicks = ch.clicks[before:]
        report["result"] = repr(got)
        report["click_lines"] = len(clicks)
        report["passed"] = isinstance(got, Ack) and got.ok == 1 and bool(clicks)
    else:
        raise ValueError(f"unknown stage {stage!r}")
    session.write_metrics(force=True)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="python -m hoi4_harness.memchannel",
                                description="The live mailbox's stages (S8; docs/live-channel.md).")
    p.add_argument("stage", choices=("discover", "watch", "echo", "order"))
    p.add_argument("--pid", type=int, required=True)
    p.add_argument("--pids", type=Path, action="append", required=True, help="pids.json (repeatable)")
    p.add_argument("--save", type=Path, required=True, help="the text, non-ironman save the game runs")
    p.add_argument("--log", type=Path, required=True, help="the rig's game.log")
    p.add_argument("--mod", type=Path, required=True, help="the installed llm_bridge mod")
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--cache-dir", type=Path, default=None,
                   help="where memcells-<pid>-*.json lives (default: the first --pids file's folder)")
    p.add_argument("--tag", required=True)
    p.add_argument("--tags", default="", help="every harness country (comma separated)")
    p.add_argument("--hours", type=int, default=500)
    p.add_argument("--posts", type=int, default=200)
    p.add_argument("--order", default="", help='a baked order as JSON for the "order" stage')
    args = p.parse_args(argv)
    tags = [t for t in (args.tags or args.tag).upper().split(",") if t]
    try:
        session = Session.start(pid=args.pid, pid_files=args.pids, save=args.save, game_log=args.log,
                                tags=tags, mod_dir=args.mod, run_dir=args.run,
                                cache_dir=args.cache_dir or Path(args.pids[0]).parent)
    except ChannelError as exc:
        print(json.dumps({"stage": args.stage, "passed": False, "reason": str(exc)}))
        return 2
    report = run_stage(session, args.stage, tag=args.tag, hours=args.hours, posts=args.posts,
                       order=json.loads(args.order) if args.order else None)
    args.run.mkdir(parents=True, exist_ok=True)
    (args.run / f"memchannel-{args.stage}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report))
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
