"""The live order channel: write the mod's mailbox registers in the running game's memory.

HOI4 1.20 runs nothing new while a game is running except through the console, which shows
(research-runtime-actions.md). The mod therefore keeps a register file of country variables
(modgen ``_mailbox``: beacon, op, a0..a7, seq, ack, spare), created at startup and never
cleared, and runs an op each game hour when ``seq`` differs from ``ack``. This module finds
those cells in hoi4.exe's memory and writes them: args, then op, then seq. The mod's ``mb|ack``
line in game.log is the receipt. Nothing is typed, nothing shows, nothing is written to the
install, and no game code is touched: only data cells the mod created and announced.

How the cells are found (a differential value search, as a memory scanner's "next scan"):

* discovery: each register holds ``DISC_BASE + DISC_SLOT*slot + DISC_STRIDE*i + k`` and the mod
  logs ``k`` every hour; the beacon holds ``BEACON_BASE + BEACON_SLOT*slot + h``. One full scan
  of the private committed read-write pages keeps every cell whose value lies in those ranges,
  in each encoding (``i32x1000``, ``i64x1000``, ``f32``, ``f64``: the game stores variables as
  fixed point, the width is decided by what matches). Each later pass re-reads only the
  candidates after the log shows a new ``k``: a register follows the log, a decoy does not.
  When every register has exactly one candidate that followed the log twice, the helper writes
  ``MB_DONE`` into the spare register and the mod switches to run mode (``mb|run``) and zeroes
  the helper's registers.
* run: the beacon moves each hour and is logged (``mb|b``). Before every post the beacon is read
  and compared with the log; a mismatch (the variable map rehashed, the game was reloaded)
  starts a new search: find the beacon alone, write ``MB_REDISCOVER`` into it, and discover
  again. A ``disc`` line while ready (llm_bridge_mb_startup ran: a new game's on_startup, or the
  daily watchdog of a country with no mailbox yet; it set seq = ack) does the same without the
  beacon step. A loaded save prints no ``disc`` line: on_startup has not been seen to fire on a
  load (the 12-16 game.log of 4 reloads has no boot line), so the beacon check before the next
  post finds the load instead. An op pending in that save is not dropped: it runs once at the
  first hourly tick after the load (the load rewound whatever it did the first time).

Safety, every write:

* only a PID from a rig/harness ``pids.json`` (role ``game``, image hoi4.exe) is opened;
* an ironman save (or a binary save, which cannot be checked) is refused;
* compare before write: each cell must hold exactly the value last logged or last written;
* integer-valued cells only, in the encoding discovery found;
* three failed searches disable the channel for the session (``ready()`` stays False and
  Track 3's ``deliver()`` falls back to the plan);
* every read, write and decision goes to ``<run>/memchannel.jsonl``.

Off by default: the harness flag is ``--live-channel`` (Track 3), which also writes the
installed mod's switch (``modgen.write_live_config``).
"""

from __future__ import annotations

import json
import re
import struct
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from . import modgen
from .modlines import MbLine, parse_mb

REGISTERS = modgen.MB_REGISTERS
BEACON, OP, SEQ, ACK, SPARE = "llmb_mb_beacon", "llmb_mb_op", "llmb_mb_seq", "llmb_mb_ack", "llmb_mb_spare"
ARGS = tuple(f"llmb_mb_a{i}" for i in range(8))
#: name -> (struct code, scale, width). Variables are fixed point (script_concept_documentation.md:190).
ENCODINGS: dict[str, tuple[str, int, int]] = {
    "i32x1000": ("i", 1000, 4),
    "i64x1000": ("q", 1000, 8),
    "f32": ("f", 1, 4),
    "f64": ("d", 1, 8),
}
GAME_IMAGE = "hoi4.exe"
MAX_SEARCHES = 3
#: Refines a register's candidate must survive (each with the log's k moving) to count as found.
MIN_MOVES = 2
#: Scan reads are cut into chunks of this many bytes.
CHUNK = 16 << 20
SEQ_WRAP = 1_000_000
#: How many steps a cell may be ahead of the newest log line (the line is written after the
#: variables are set, and game.log is flushed when the game chooses).
AHEAD = 2
#: The largest value written: non-negative and inside a 32-bit x1000 variable, so a 4-byte write
#: is right whether the game stores 32 or 64 bits (the high half stays 0).
MAX_CELL = 2_000_000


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
    """No ack line in time. ``retracted``: the helper took the op back before the game ran it
    (op zeroed, seq set back to ack), so it will never run and the plan fallback is safe.
    Not retracted: the game may have run it, or may still: do NOT fall back to the plan."""
    seq: int
    op: int
    wall_s: float
    reason: str = "no ack line"
    retracted: bool = False


@dataclass(frozen=True)
class NotReady:
    reason: str


# --- encodings -----------------------------------------------------------------------------------


def encode(value: float, encoding: str) -> bytes:
    code, scale, _ = ENCODINGS[encoding]
    if code in "iq":
        return struct.pack("<" + code, int(round(value * scale)))
    return struct.pack("<" + code, float(value))


def decode(data: bytes, encoding: str) -> float:
    code, scale, _ = ENCODINGS[encoding]
    raw = struct.unpack("<" + code, data)[0]
    return raw / scale if code in "iq" else float(raw)


def scan_buffer(data: bytes, base: int, ranges: Sequence[tuple[float, float]],
                encodings: Iterable[str] = ENCODINGS) -> list[tuple[int, str, float]]:
    """(address, encoding, value) of every aligned cell of ``data`` whose decoded value is an
    integer inside one of ``ranges`` (low inclusive, high exclusive). numpy when available."""
    out: list[tuple[int, str, float]] = []
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - the pure path is exercised when numpy is absent
        np = None
    for enc in encodings:
        code, scale, width = ENCODINGS[enc]
        usable = len(data) - len(data) % width
        if usable <= 0:
            continue
        if np is not None:
            dtype = {"i": "<i4", "q": "<i8", "f": "<f4", "d": "<f8"}[code]
            arr = np.frombuffer(data, dtype=dtype, count=usable // width)
            mask = None
            if code in "iq":
                # one unsigned compare per range: (raw - low) wraps above the span when raw < low
                unsigned = arr.view(np.uint32 if code == "i" else np.uint64)
                utype = unsigned.dtype.type
                for low, high in ranges:
                    lo, span = int(low * scale), int((high - low) * scale)
                    m = (unsigned - utype(lo % (1 << (8 * width)))) < utype(span)
                    mask = m if mask is None else mask | m
            else:
                for low, high in ranges:
                    m = (arr >= low) & (arr < high)
                    mask = m if mask is None else mask | m
            hits = np.flatnonzero(mask)
            if not len(hits):
                continue
            raws = arr[hits]
            if code in "iq":
                keep = raws % scale == 0
                values = raws // scale
            else:
                keep = raws == np.floor(raws)
                values = raws
            for i, value in zip(hits[keep].tolist(), values[keep].tolist(), strict=True):
                out.append((base + i * width, enc, float(value)))
        else:
            fmt = "<" + code
            for i, (raw,) in enumerate(struct.iter_unpack(fmt, data[:usable])):
                value = raw / scale if code in "iq" else raw
                if any(low <= value < high for low, high in ranges):
                    if (code in "iq" and raw % scale) or value != int(value):
                        continue
                    out.append((base + i * width, enc, float(value)))
    return out


# --- opening the game --------------------------------------------------------------------------


def allowed_pids(pid_files: Iterable[Path]) -> set[int]:
    """Live ``game`` rows of the rig's or harness's pids.json files (scripts/overnight.py PidBook)."""
    out = set()
    for path in pid_files:
        try:
            rows = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for row in rows if isinstance(rows, list) else []:
            if (isinstance(row, dict) and row.get("role") == "game" and row.get("status") == "live"
                    and str(row.get("image", "")).lower() == GAME_IMAGE):
                try:
                    out.add(int(row["pid"]))
                except (KeyError, TypeError, ValueError):
                    pass
    return out


_IRONMAN = re.compile(rb"\bironman\s*=\s*\"?(yes|no|1|0)\"?")


def save_is_ironman(path: Path) -> bool:
    """True for an ironman save, and for any save that cannot be checked (binary, unreadable).
    Reads only the first 256 KB and never returns or logs anything but the flag."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(256 << 10)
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
    process = (opener or WinProcess.open)(int(pid))
    image = getattr(process, "image", GAME_IMAGE)
    if str(image).lower().rsplit("\\", 1)[-1] != GAME_IMAGE:
        raise Refused(f"PID {pid} is {image}, not {GAME_IMAGE}")
    return process


class WinProcess:
    """ReadProcessMemory / WriteProcessMemory on Windows (same user, no admin).

    Access: PROCESS_VM_READ | PROCESS_VM_WRITE | PROCESS_VM_OPERATION | PROCESS_QUERY_INFORMATION.
    ``regions`` keeps MEM_COMMIT + MEM_PRIVATE pages that are PAGE_READWRITE and not guarded:
    where a heap-allocated variable map lives, and not the image, mapped files or stacks' guard."""

    PROCESS_ACCESS = 0x0010 | 0x0020 | 0x0008 | 0x0400
    MEM_COMMIT, MEM_PRIVATE, PAGE_READWRITE, PAGE_GUARD = 0x1000, 0x20000, 0x04, 0x100

    def __init__(self, pid: int, handle, kernel32):
        self.pid = pid
        self._h = handle
        self._k = kernel32
        self.image = self._image()

    @classmethod
    def open(cls, pid: int) -> WinProcess:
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
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = k.OpenProcess(cls.PROCESS_ACCESS, False, int(pid))
        if not handle:
            raise ChannelError(f"OpenProcess({pid}) failed: error {ctypes.get_last_error()}")
        return cls(int(pid), handle, k)

    def _image(self) -> str:
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if self._k.QueryFullProcessImageNameW(self._h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""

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
        if not self._k.ReadProcessMemory(self._h, ctypes.c_void_p(address), buf, size, ctypes.byref(got)):
            return b""
        return buf.raw[:got.value]

    def write(self, address: int, data: bytes) -> None:
        import ctypes

        put = ctypes.c_size_t(0)
        if not self._k.WriteProcessMemory(self._h, ctypes.c_void_p(address), data, len(data),
                                          ctypes.byref(put)) or put.value != len(data):
            raise ChannelError(f"WriteProcessMemory at {address:#x} failed: error {ctypes.get_last_error()}")

    def close(self) -> None:
        if self._h:
            self._k.CloseHandle(self._h)
            self._h = None


# --- following game.log --------------------------------------------------------------------------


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


# --- the channel -----------------------------------------------------------------------------------


@dataclass
class Cand:
    address: int
    encoding: str
    register: str
    last: float
    moves: int = 0


@dataclass
class Stats:
    searches: int = 0
    failed_searches: int = 0
    full_scans: int = 0
    refines: int = 0
    scan_seconds: list[float] = field(default_factory=list)
    scanned_bytes: int = 0
    beacon_checks: int = 0
    beacon_mismatches: int = 0
    posts: int = 0
    acks: int = 0
    timeouts: int = 0
    stale_refusals: int = 0


class MemChannel:
    """One harness country's mailbox in one running game.

    ``log`` returns the game.log lines written since its last call (a :class:`LogFollower`).
    Drive it with :meth:`poll` (non-blocking) or :meth:`discover` (blocking); then :meth:`post`.
    """

    def __init__(self, mem: ProcessMemory, tag: str, log: Callable[[], list[str]],
                 run_dir: Path | None = None, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep,
                 encodings: Sequence[str] = tuple(ENCODINGS), max_searches: int = MAX_SEARCHES):
        self.mem = mem
        self.tag = tag.upper()
        self.slot = modgen.mb_slot(self.tag)
        if self.slot == 0:
            raise Refused(f"{self.tag} has no mailbox slot (modgen.MB_SLOT_TAGS)")
        self._log = log
        self.journal = Path(run_dir) / "memchannel.jsonl" if run_dir else None
        self.clock, self.sleep = clock, sleep
        self.encodings = tuple(encodings)
        self.max_searches = max_searches
        self.stats = Stats()
        self.state = "searching"        # searching -> ready; disabled after max_searches failures
        self.reason = "not searched yet"
        self.phase = "wait"             # wait | scan | refine | done_written | beacon_scan | redisc
        self.cands: dict[str, list[Cand]] = {}
        self.cells: dict[str, int] = {}
        self.encoding: str | None = None
        self.expect: dict[str, float] = {}
        self.lines: list[MbLine] = []          # every mb line of this tag, in order
        #: Every click-marker line (``LLMB|v5|click|<nonce>``: an order passed its own guard).
        #: Untagged, so with several countries it holds theirs too.
        self.clicks: list[str] = []
        self.mode: str | None = None           # the mod's mode as the log last said: disc | run
        self._recent_k: list[int] = []
        self._recent_b: list[int] = []
        self._done_tries = 0
        self._seen_since_scan = 0
        self._last_seq = 0
        #: Register candidates kept while the discovery window is reopened (see _hold).
        self._held: dict[str, list[Cand]] = {}

    # --- the log ---------------------------------------------------------------------------

    def _feed(self) -> list[MbLine]:
        new = []
        for raw in self._log():
            got = parse_mb(raw)
            if got is None and "LLMB|v5|click|" in raw:
                self.clicks.append(raw)
            if got is None or got.tag != self.tag:
                continue
            new.append(got)
            self.lines.append(got)
            if "b" in got.fields:
                self._recent_b = (self._recent_b + [got.int("b")])[-6:]
            if got.kind == "disc":
                self._recent_k = (self._recent_k + [got.int("k")])[-6:]
                if self.mode == "run" and self.state == "ready":
                    self._restart("a disc line while ready: the game was loaded")
                self.mode = "disc"
            elif got.kind == "run":
                self.mode = "run"
            elif got.kind == "b":
                self.mode = "run"
            elif got.kind == "ack" and self.state == "ready":
                self.expect[ACK] = got.int("seq")
            elif got.kind == "redisc":
                self.mode = "disc"
        return new

    # --- journal -----------------------------------------------------------------------------

    def _note(self, kind: str, **fields) -> None:
        if self.journal is None:
            return
        row = {"t": round(self.clock(), 3), "kind": kind, "tag": self.tag, **fields}
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        with open(self.journal, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")

    def _read_cell(self, address: int, encoding: str, register: str = "") -> float | None:
        width = ENCODINGS[encoding][2]
        data = self.mem.read(address, width)
        value = decode(data, encoding) if len(data) == width else None
        self._note("read", addr=hex(address), enc=encoding, reg=register, value=value)
        return value

    def _write_cell(self, register: str, value: float) -> None:
        address = self.cells[register]
        self.mem.write(address, encode(value, self.encoding))
        self._note("write", addr=hex(address), enc=self.encoding, reg=register, value=value)

    # --- discovery ------------------------------------------------------------------------------

    def _disc_value(self, i: int, k: int) -> int:
        return modgen.DISC_BASE + modgen.DISC_SLOT * self.slot + modgen.DISC_STRIDE * i + k

    def _ranges(self, with_registers: bool = True) -> list[tuple[float, float]]:
        b0 = modgen.BEACON_BASE + modgen.BEACON_SLOT * self.slot
        out = [(b0, b0 + modgen.BEACON_SLOT)]
        if with_registers:
            out.append((self._disc_value(1, 0), self._disc_value(len(REGISTERS), 0)))
        return out

    def _classify(self, value: float) -> tuple[str, int] | None:
        """Which register a value belongs to, and its k (or h for the beacon)."""
        b0 = modgen.BEACON_BASE + modgen.BEACON_SLOT * self.slot
        v = int(value)
        if b0 <= v < b0 + modgen.BEACON_SLOT:
            return BEACON, v - b0
        d0 = self._disc_value(0, 0)
        i, k = divmod(v - d0, modgen.DISC_STRIDE)
        if 1 <= i < len(REGISTERS) and v >= d0:
            return REGISTERS[i], k
        return None

    def full_scan(self, beacon_only: bool = False) -> int:
        """Scan every private RW region once; keep the cells in the mailbox's value ranges."""
        started = self.clock()
        ranges = self._ranges(with_registers=not beacon_only)
        found: dict[str, list[Cand]] = {}
        total = 0
        for base, size in self.mem.regions():
            offset = 0
            while offset < size:
                n = min(CHUNK, size - offset)
                data = self.mem.read(base + offset, n)
                total += len(data)
                for address, enc, value in scan_buffer(data, base + offset, ranges, self.encodings):
                    got = self._classify(value)
                    if got is None:
                        continue
                    found.setdefault(got[0], []).append(Cand(address, enc, got[0], value))
                offset += n
        # A cell an i32 matches is matched by the i64 reading of the same address too (the high
        # half is 0 for any value we use). Keep the narrower: a 4-byte write is right for both,
        # an 8-byte write into a 4-byte cell would clobber its neighbour.
        for register, cands in found.items():
            narrow: dict[int, Cand] = {}
            for cand in cands:
                have = narrow.get(cand.address)
                if have is None or ENCODINGS[cand.encoding][2] < ENCODINGS[have.encoding][2]:
                    narrow[cand.address] = cand
            found[register] = list(narrow.values())
        self.cands = found
        self.stats.full_scans += 1
        self.stats.scanned_bytes += total
        seconds = self.clock() - started
        self.stats.scan_seconds.append(seconds)
        self._note("scan", beacon_only=beacon_only, bytes=total, seconds=round(seconds, 3),
                   candidates={k: len(v) for k, v in found.items()})
        return sum(len(v) for v in found.values())

    def _k_ok(self, k: int) -> bool:
        """A register's step is the log's newest, or up to AHEAD steps past it (the game sets the
        variables before it writes the line, and game.log may be flushed late). Never behind:
        a copy that lags, or a cell a rehash left behind, is not the register."""
        if not self._recent_k:
            return False
        return (k - self._recent_k[-1]) % modgen.DISC_STRIDE <= AHEAD

    def _b_ok(self, value: float | None, newest: int | None = None) -> bool:
        newest = self._recent_b[-1] if newest is None and self._recent_b else newest
        if value is None or newest is None or value != int(value):
            return False
        b0 = modgen.BEACON_BASE + modgen.BEACON_SLOT * self.slot
        if not b0 <= int(value) < b0 + modgen.BEACON_SLOT:
            return False
        return (int(value) - newest) % modgen.BEACON_SLOT <= AHEAD

    def refine(self, feed: bool = True) -> dict[str, int]:
        """Re-read every candidate; keep those that move with the log, drop the rest.

        Runs only after the log moved. A candidate is kept while its value is the log's newest
        step (or just ahead, see ``_k_ok``); ``moves`` counts the passes where its value changed.
        A static decoy is dropped as soon as the log moves past its value.

        The log is read BEFORE the cells: the game sets a variable before it logs it, so a cell
        read after the log is never behind it, even when a game hour ticks between two cell
        reads (it is then up to one step ahead, which ``_k_ok`` accepts). Read the other way
        round, a tick between the cells and the log made every real register look one step
        behind and dropped it (review finding: one tick inside a refine failed the search).
        ``feed=False``: the caller has just read the log itself."""
        if feed:
            self._feed()
        reads = []
        for register, cands in self.cands.items():
            for cand in cands:
                reads.append((cand, self._read_cell(cand.address, cand.encoding, register)))
        kept: dict[str, list[Cand]] = {}
        for cand, value in reads:
            if value is None or value != int(value):
                continue
            got = self._classify(value)
            if got is None or got[0] != cand.register:
                continue
            ok = self._b_ok(value) if cand.register == BEACON else self._k_ok(got[1])
            if not ok:
                continue
            if value != cand.last:
                cand.moves += 1
                cand.last = value
            kept.setdefault(cand.register, []).append(cand)
        self.cands = kept
        self.stats.refines += 1
        counts = {r: len(kept.get(r, [])) for r in REGISTERS}
        self._note("refine", newest_k=self._recent_k[-1:], newest_b=self._recent_b[-1:],
                   counts=counts)
        return counts

    def _converged(self, registers: Sequence[str] = REGISTERS) -> bool:
        """Each register has exactly one candidate, and it has moved with the log MIN_MOVES times."""
        for register in registers:
            cands = self.cands.get(register, [])
            if len(cands) != 1 or cands[0].moves < MIN_MOVES:
                return False
        return len({self.cands[r][0].encoding for r in registers}) == 1

    def _fail_search(self, why: str) -> None:
        self.stats.failed_searches += 1
        self._note("search_failed", why=why, failed=self.stats.failed_searches)
        if self.stats.failed_searches >= self.max_searches:
            self.state = "disabled"
            self.reason = f"{self.stats.failed_searches} failed searches; last: {why}"
            self._note("disabled", why=self.reason)
            return
        self.phase = "wait"
        self.cands = {}
        self._held = {}
        self.reason = why

    def _hold(self) -> bool:
        """The mod left discovery (its MB_DISC_MAX_HOURS window ran out, logged ``mb|timeout``)
        while the helper was still scanning or refining. The cells have not moved (the
        variables are never cleared, only zeroed), so the scan's candidates are still good:
        keep the register candidates aside, find the beacon among the scan's beacon candidates,
        ask for a new discovery (which reopens the window), and refine the kept candidates
        then, with no second full scan. A scan slower than the window (review finding: 800
        game hours per scan at high speed) therefore still converges. False: nothing to hold."""
        if self._held or not self.cands.get(BEACON):
            return False
        self._held = {r: c for r, c in self.cands.items() if r != BEACON and c}
        if not self._held:
            return False
        self.cands = {BEACON: self.cands[BEACON]}
        self.phase = "beacon_refine"
        self._seen_since_scan = 0
        self._note("hold", why="discovery window ended during the search",
                   held={r: len(c) for r, c in self._held.items()})
        return True

    def _restart(self, why: str) -> None:
        self.state = "searching"
        self.phase = "wait"
        self.cells, self.cands, self.encoding = {}, {}, None
        self._held = {}
        self.reason = why
        self._note("restart", why=why)

    def poll(self) -> str:
        """One step of the search (non-blocking). Returns the state."""
        new = self._feed()
        if self.state != "searching":
            return self.state
        if self.phase == "wait":
            if self.mode == "disc" and self._recent_k:
                self.stats.searches += 1
                self.full_scan()
                self._feed()                         # lines written during the scan
                self.phase = "refine"
                self._seen_since_scan = 0
                if not self.cands:
                    self._fail_search("no cell holds a discovery value")
            elif self.mode == "run" and self._recent_b:
                self.stats.searches += 1
                self.full_scan(beacon_only=True)
                self._feed()
                self.phase = "beacon_refine"
                if not self.cands.get(BEACON):
                    self._fail_search("no cell holds the beacon")
            return self.state
        if self.phase in ("refine", "beacon_refine"):
            if not any(line.kind in ("disc", "b", "run", "redisc") for line in new):
                return self.state                     # nothing moved since the last pass
            self._feed()                               # the log before the cells (refine)
            if self.phase == "refine" and self.mode != "disc":
                if not self._hold():
                    self._fail_search("discovery ended before the registers were found")
                return self.state
            counts = self.refine(feed=False)
            wanted = (BEACON,) if self.phase == "beacon_refine" else REGISTERS
            if any(counts[r] == 0 for r in wanted):
                missing = [r for r in wanted if counts[r] == 0]
                self._fail_search(f"lost track of {', '.join(missing)}")
                return self.state
            self._seen_since_scan += 1
            if self._converged(wanted):
                self.encoding = self.cands[wanted[0]][0].encoding
                self.cells = {r: self.cands[r][0].address for r in wanted}
                if self.phase == "beacon_refine":
                    self._ask_rediscovery()
                else:
                    self._write_done()
            elif self._seen_since_scan > 12:
                self._fail_search("candidates did not narrow to one per register in 12 passes")
            return self.state
        if self.phase == "redisc":
            if any(line.kind in ("redisc", "disc") for line in new):
                self.phase = "wait"
                if self._held:
                    # the window is open again: refine the scan's candidates, no new scan
                    beacon = self.cands.get(BEACON, [])
                    self.cands = {**self._held, BEACON: beacon}
                    self._held = {}
                    self.phase = "refine"
                    self.encoding = None
                    self._seen_since_scan = 0
                    self._note("resume", candidates={r: len(c) for r, c in self.cands.items()})
                else:
                    self.cells, self.cands = {}, {}
            elif self._seen_since_scan > 6:
                self._fail_search("the mod did not restart discovery")
            else:
                self._seen_since_scan += 1 if any(line.kind == "b" for line in new) else 0
            return self.state
        if self.phase == "done_written":
            run = [line for line in new if line.kind == "run"]
            if run:
                self.expect = {r: 0 for r in REGISTERS if r != BEACON}
                self._recent_b = [run[-1].int("b")]
                if not self._verify_run_cells():
                    self._fail_search("registers did not read 0 after the switch to run mode")
                    return self.state
                self.state = "ready"
                self.reason = "ready"
                # later searches in this session read only the encoding that matched (a full
                # pass per encoding is the scan's whole cost: about 0.3 GB/s each, measured)
                self.encodings = (self.encoding,)
                self._last_seq = 0
                self._note("ready", cells={r: hex(a) for r, a in self.cells.items()},
                           encoding=self.encoding)
            elif any(line.kind == "disc" for line in new):
                self._done_tries += 1
                if self._done_tries > 5:
                    self._fail_search("the mod did not take the done mark")
                else:
                    self._write_done()                # the mod overwrote it before reading it
        return self.state

    def _write_done(self) -> None:
        """Compare, then write MB_DONE into the spare register."""
        value = self._read_cell(self.cells[SPARE], self.encoding, SPARE)
        got = self._classify(value) if value is not None and value == int(value) else None
        if got is None or got[0] != SPARE or not self._k_ok(got[1]):
            self._note("refuse_write", reg=SPARE, value=value, newest_k=self._recent_k[-1:])
            self.phase = "refine"
            return
        self._write_cell(SPARE, modgen.MB_DONE)
        self.phase = "done_written"

    def _ask_rediscovery(self) -> None:
        value = self._read_cell(self.cells[BEACON], self.encoding, BEACON)
        if not self._b_ok(value):
            self._note("refuse_write", reg=BEACON, value=value, newest_b=self._recent_b[-1:])
            self.phase = "beacon_refine"
            return
        self._write_cell(BEACON, modgen.MB_REDISCOVER)
        self.phase = "redisc"
        self._seen_since_scan = 0

    def _verify_run_cells(self) -> bool:
        for register, want in self.expect.items():
            got = self._read_cell(self.cells[register], self.encoding, register)
            if got != want:
                return False
        return True

    def discover(self, timeout_s: float = 600.0, step_s: float = 0.05) -> bool:
        """Poll until ready, disabled, or ``timeout_s`` of wall time."""
        deadline = self.clock() + timeout_s
        while self.clock() < deadline:
            state = self.poll()
            if state in ("ready", "disabled"):
                return state == "ready"
            self.sleep(step_s)
        self._note("discover_timeout", seconds=timeout_s)
        return False

    def ready(self) -> bool:
        return self.state == "ready"

    # --- run mode ------------------------------------------------------------------------------

    def check_beacon(self) -> bool:
        """The beacon cell holds the log's newest beacon (or just ahead). False starts a search."""
        if self.state != "ready":
            return False
        self._feed()
        newest = self._recent_b[-1] if self._recent_b else None
        value = self._read_cell(self.cells[BEACON], self.encoding, BEACON)
        self.stats.beacon_checks += 1
        if self._b_ok(value, newest):
            return True
        self._feed()
        if self._b_ok(value):                          # a line arrived between the two reads
            return True
        self.stats.beacon_mismatches += 1
        self._note("beacon_mismatch", value=value, logged=self._recent_b[-3:])
        self._restart("beacon mismatch")
        return False

    def post(self, op: int, args: Sequence[int] = (), *, timeout_s: float = 30.0,
             step_s: float = 0.05, grace_s: float = 2.0) -> Ack | Timeout | NotReady:
        """Write one op and wait for its ack line. Compare before every write.

        Nothing may be pending when the op is written (seq == ack, in the helper's books and in
        the cells): the mod dispatches only while seq != ack, so the args and op written first
        can never be read with another post's op or args; seq, written last, is the only
        trigger. On timeout the op is taken back (:meth:`_retract`); a Timeout that is not
        ``retracted`` means the order may still run."""
        if self.state != "ready":
            return NotReady(self.reason)
        args = [int(a) for a in args] + [0] * (8 - len(args))
        if len(args) != 8:
            return NotReady("at most 8 arguments")
        # op 0 is what a retraction leaves in the op cell: never a real op
        if not 1 <= int(op) <= MAX_CELL or any(not 0 <= a <= MAX_CELL for a in args):
            return NotReady(f"op must be 1..{MAX_CELL} and arguments 0..{MAX_CELL} (a 4-byte write)")
        if not self.check_beacon():
            return NotReady("beacon mismatch: searching again")
        if self.expect.get(SEQ) != self.expect.get(ACK):
            self._note("refuse_write", why="pending", seq=self.expect.get(SEQ), ack=self.expect.get(ACK))
            return NotReady(f"op seq={self.expect.get(SEQ)} is still pending (no ack line yet): "
                            "wait for it before posting another")
        stale = []
        for register in (OP, *ARGS, SEQ, ACK):
            got = self._read_cell(self.cells[register], self.encoding, register)
            if got != self.expect.get(register):
                stale.append((register, got, self.expect.get(register)))
        if stale:
            self.stats.stale_refusals += 1
            self._note("refuse_write", stale=[list(s) for s in stale])
            self._restart(f"stale cell {stale[0][0]}: {stale[0][1]} != {stale[0][2]}")
            return NotReady("a cell did not hold the expected value: searching again")
        prev = int(self.expect[SEQ])
        seq = prev % (SEQ_WRAP - 1) + 1
        for register, value in zip(ARGS, args, strict=True):
            self._write_cell(register, value)
            self.expect[register] = value
        self._write_cell(OP, op)
        self.expect[OP] = op
        mark = len(self.lines)
        self._write_cell(SEQ, seq)
        self.expect[SEQ] = seq
        self.stats.posts += 1
        started = self.clock()
        start_hour = self._newest_hour()
        while self.clock() - started < timeout_s:
            self._feed()
            line = self._ack_line(seq, mark)
            if line is not None:
                return self._acked(line, seq, started, start_hour)
            if self.state != "ready":
                break
            self.sleep(step_s)
        self.stats.timeouts += 1
        return self._retract(op, seq, prev, mark, started, start_hour, step_s, grace_s)

    def _ack_line(self, seq: int, mark: int) -> MbLine | None:
        for line in self.lines[mark:]:
            if line.kind == "ack" and line.int("seq") == seq:
                return line
        return None

    def _acked(self, line: MbLine, seq: int, started: float, start_hour: int | None) -> Ack:
        self.expect[ACK] = seq
        self.stats.acks += 1
        end_hour = _hour_number(line)
        hours = end_hour - start_hour if end_hour is not None and start_hour is not None else None
        ack = Ack(seq, line.int("op"), tuple(line.int(f"a{i}") for i in range(8)),
                  line.int("ok"), self.clock() - started, hours)
        self._note("ack", seq=seq, op=ack.op, ok=ack.ok, wall_s=round(ack.wall_s, 3),
                   game_hours=hours)
        return ack

    def _retract(self, op: int, seq: int, prev: int, mark: int, started: float,
                 start_hour: int | None, step_s: float, grace_s: float) -> Ack | Timeout:
        """Take a timed-out op back so it can never run late (the plan fallback would run it
        twice) nor run later with another post's arguments.

        1. zero the op cell (compare first): from here a dispatch runs op 0, i.e. nothing;
        2. read the ack cell: if it reached ``seq`` the game dispatched in the meantime; the
           ack line says which op ran (the real one: an Ack; op 0: retracted). No line within
           ``grace_s``: unknown, not retracted;
        3. else write seq back to ack (compare first) and read ack again: a dispatch between
           2 and 3 ran op 0; seq is then set to ``seq`` again so nothing stays pending.
        The window where the game could read the op before step 1 and log after it is inside
        one script evaluation (microseconds); the line's op tells it apart in every other case."""
        wall = self.clock() - started
        self._feed()
        line = self._ack_line(seq, mark)
        if line is not None:
            return self._acked(line, seq, started, start_hour)
        if self.state != "ready":
            # a disc line: llm_bridge_mb_startup (a new game's on_startup, or the daily watchdog)
            # set seq = ack, dropping the op unrun
            self._note("timeout", seq=seq, op=op, retracted=True, why="game loaded")
            return Timeout(seq, op, wall, "the game was loaded: the op was dropped", retracted=True)
        got = self._read_cell(self.cells[OP], self.encoding, OP)
        if got != op:
            self._note("timeout", seq=seq, op=op, retracted=False, why=f"op cell holds {got}")
            self._restart(f"stale cell {OP} while retracting: {got} != {op}")
            return Timeout(seq, op, wall, "the op cell changed under the helper", retracted=False)
        self._write_cell(OP, 0)
        self.expect[OP] = 0
        ack = self._read_cell(self.cells[ACK], self.encoding, ACK)
        if ack == seq:
            deadline = self.clock() + grace_s
            while True:
                self._feed()
                line = self._ack_line(seq, mark)
                if line is not None:
                    if line.int("op") == op:
                        return self._acked(line, seq, started, start_hour)
                    self.expect[ACK] = seq
                    self._note("timeout", seq=seq, op=op, retracted=True, why="dispatched as op 0")
                    return Timeout(seq, op, wall, "retracted: the game ran op 0", retracted=True)
                if self.clock() >= deadline:
                    break
                self.sleep(step_s)
            self.expect[ACK] = seq
            self._note("timeout", seq=seq, op=op, retracted=False, why="ack cell moved, no line")
            return Timeout(seq, op, wall, "the game dispatched but its ack line did not arrive: "
                           "the op may have run", retracted=False)
        if ack != prev:
            self._note("timeout", seq=seq, op=op, retracted=False, why=f"ack cell holds {ack}")
            self._restart(f"stale cell {ACK} while retracting: {ack} != {prev}")
            return Timeout(seq, op, wall, "the ack cell changed under the helper", retracted=False)
        got = self._read_cell(self.cells[SEQ], self.encoding, SEQ)
        if got != seq:
            self._note("timeout", seq=seq, op=op, retracted=True, why=f"seq cell holds {got}; op is 0")
            self._restart(f"stale cell {SEQ} while retracting: {got} != {seq}")
            return Timeout(seq, op, wall, "retracted (op zeroed); the seq cell changed", retracted=True)
        self._write_cell(SEQ, prev)
        self.expect[SEQ] = prev
        again = self._read_cell(self.cells[ACK], self.encoding, ACK)
        if again == seq:                       # dispatched (op 0) between the read and the write
            self._write_cell(SEQ, seq)
            self.expect[SEQ] = self.expect[ACK] = seq
        self._note("timeout", seq=seq, op=op, retracted=True)
        return Timeout(seq, op, wall, "no ack line; retracted (it will not run)", retracted=True)

    def _newest_hour(self) -> int | None:
        for line in reversed(self.lines):
            n = _hour_number(line)
            if n is not None:
                return n
        return None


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
    """The live channel for a running game: one MemChannel per harness country, one log.

    Track 3: ``Session.start(...)`` once the game is up and ``--live-channel`` is set; keep
    calling ``poll()`` (a background thread, every ~50 ms) until ``ready(tag)``; then
    ``deliver_order(tag, order)`` for each order. NotReady, or a Timeout with ``retracted``,
    means: compile the order into the plan instead (the fallback), and log why. A Timeout that
    is not retracted means the order may have run or may still run: do not fall back (it would
    run twice); the ack line, if it comes, is in the channel's ``lines``."""

    def __init__(self, mem: ProcessMemory, tags: Sequence[str], log: Callable[[], list[str]],
                 mod_dir: Path | None, run_dir: Path | None, **kw):
        self.mem = mem
        #: One caller at a time: LiveLink's thread polls every 50 ms while the responder posts;
        #: the channels, the shared log follower and its fan-out queues are not thread-safe
        #: (a line read by one between the other's copy and clear was lost, 12-17 review).
        self.lock = threading.RLock()
        self.fanout = _Fanout(log, tags)
        self.channels = {t.upper(): MemChannel(mem, t, self.fanout.reader(t), run_dir, **kw) for t in tags}
        self.tables = self.op_table = None
        if mod_dir is not None and (Path(mod_dir) / "llmb_mb_tables.json").exists():
            from .mb_ops import load_installed

            self.tables, self.op_table = load_installed(Path(mod_dir))

    @classmethod
    def start(cls, *, pid: int, pid_files: Iterable[Path], save: Path, game_log: Path,
              tags: Sequence[str], mod_dir: Path, run_dir: Path,
              opener: Callable[[int], ProcessMemory] | None = None, **kw) -> Session:
        mem = open_game(pid, pid_files=pid_files, save=save, opener=opener)
        return cls(mem, tags, LogFollower(game_log), mod_dir, run_dir, **kw)

    def poll(self) -> dict[str, str]:
        with self.lock:
            return {tag: ch.poll() for tag, ch in self.channels.items()}

    def ready(self, tag: str | None = None) -> bool:
        if tag is None:
            return all(ch.ready() for ch in self.channels.values())
        ch = self.channels.get(tag.upper())
        return bool(ch and ch.ready())

    def post(self, tag: str, op_name: str, args: dict, timeout_s: float = 30.0):
        from .mb_ops import OpError, encode_installed

        ch = self.channels.get(tag.upper())
        if ch is None:
            return NotReady(f"no channel for {tag}")
        if self.tables is None:
            return NotReady("no installed op tables (mb_ops.install_live was not run)")
        try:
            op, numbers = encode_installed(op_name, args, self.tables, self.op_table)
        except OpError as exc:
            return NotReady(str(exc))
        with self.lock:
            return ch.post(op, numbers, timeout_s=timeout_s)

    def deliver_order(self, tag: str, order: dict, timeout_s: float = 30.0):
        """A baked order through the mailbox: Ack (ok=1 the order's own guard passed and it was
        given, 2 a guard said no, 0 unknown op/index), NotReady or a retracted Timeout (the
        caller compiles it into the plan), or a Timeout that is not retracted (may still run:
        no fallback)."""
        from .mb_ops import OpError, order_to_op

        try:
            op_name, args = order_to_op(order)
        except OpError as exc:
            return NotReady(str(exc))
        return self.post(tag, op_name, args, timeout_s=timeout_s)

    def stats(self) -> dict[str, dict]:
        return {tag: dict(vars(ch.stats), state=ch.state, reason=ch.reason, encoding=ch.encoding)
                for tag, ch in self.channels.items()}


# --- the night's stages (overnight S8): python -m hoi4_harness.memchannel ---------------------------


def _percentile(values: list[float], q: float) -> float | None:
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    return values[min(len(values) - 1, max(0, int(round(q * len(values))) - 1))]


def run_stage(session: Session, stage: str, *, tag: str, hours: int = 500, posts: int = 200,
              order: dict | None = None, discover_s: float = 900.0, step_s: float = 0.05,
              clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
              rng=None) -> dict:
    """One S8 stage; returns the report (also what ``main`` prints).

    * ``discover``: find the registers. PASS: ready, one cell per register.
    * ``watch``: discover, then read the beacon every poll for ``hours`` game hours; never write.
      PASS: 0 beacon mismatches outside re-searches that found the cells again.
    * ``echo``: discover, then ``posts`` op-1 posts with a random a0. PASS: every ack echoes a0
      and seq, p99 <= 2 game hours.
    * ``order``: one baked order through ``deliver_order``. PASS: ok=1 in the ack line AND the
      order's click marker in game.log (the marker is logged inside the order's own guard;
      ok=1 alone was set before the guard until the review fix in mb_ops.ran_body).
    """
    import random

    rng = rng or random.Random()
    ch = session.channels[tag.upper()]
    report: dict = {"stage": stage, "tag": tag.upper()}
    deadline = clock() + discover_s
    while clock() < deadline and not session.ready(tag):
        session.poll()
        if ch.state == "disabled":
            break
        sleep(step_s)
    report["ready"] = ch.ready()
    report["encoding"] = ch.encoding
    report["cells"] = {r: hex(a) for r, a in ch.cells.items()}
    report["scan_seconds"] = [round(s, 2) for s in ch.stats.scan_seconds]
    report["scanned_gb"] = round(ch.stats.scanned_bytes / 1e9, 2)
    if not ch.ready():
        report.update(passed=False, reason=ch.reason)
        return report
    if stage == "discover":
        report["passed"] = len(ch.cells) == len(REGISTERS)
    elif stage == "watch":
        first = ch._newest_hour()
        rehits = 0
        while True:
            session.poll()
            if ch.ready():
                ch.check_beacon()
            elif ch.state == "disabled":
                break
            else:
                rehits += 1
            now = ch._newest_hour()
            if first is not None and now is not None and now - first >= hours:
                break
            sleep(step_s)
        report.update(game_hours=(ch._newest_hour() or 0) - (first or 0),
                      beacon_checks=ch.stats.beacon_checks, mismatches=ch.stats.beacon_mismatches,
                      searches=ch.stats.searches, failed_searches=ch.stats.failed_searches)
        report["passed"] = ch.ready() and ch.stats.failed_searches == 0
    elif stage == "echo":
        hours_taken, walls, bad = [], [], []
        for i in range(posts):
            a0 = rng.randrange(1, MAX_CELL)
            got = ch.post(OP_ECHO, [a0, i])
            if not isinstance(got, Ack) or got.args[0] != a0 or got.ok != 1:
                bad.append({"i": i, "got": repr(got)[:200]})
                if not ch.ready():
                    deadline = clock() + discover_s
                    while clock() < deadline and not ch.ready() and ch.state != "disabled":
                        session.poll()
                        sleep(step_s)
                continue
            hours_taken.append(got.game_hours)
            walls.append(got.wall_s)
        report.update(posts=posts, acks=len(walls), bad=bad[:10],
                      p50_hours=_percentile(hours_taken, 0.5), p99_hours=_percentile(hours_taken, 0.99),
                      p50_wall_s=_percentile(walls, 0.5), p99_wall_s=_percentile(walls, 0.99))
        p99 = report["p99_hours"]
        report["passed"] = not bad and p99 is not None and p99 <= 2
    elif stage == "order":
        before = len(ch.clicks)
        got = session.deliver_order(tag, order or {})
        clicks = ch.clicks[before:]
        report["result"] = repr(got)
        report["click_lines"] = len(clicks)
        report["passed"] = isinstance(got, Ack) and got.ok == 1 and bool(clicks)
    else:
        raise ValueError(f"unknown stage {stage!r}")
    return report


OP_ECHO = 1


def main(argv: Sequence[str] | None = None) -> int:
    import argparse

    p = argparse.ArgumentParser(prog="python -m hoi4_harness.memchannel",
                                description="The live mailbox's overnight stages (S8).")
    p.add_argument("stage", choices=("discover", "watch", "echo", "order"))
    p.add_argument("--pid", type=int, required=True)
    p.add_argument("--pids", type=Path, action="append", required=True, help="pids.json (repeatable)")
    p.add_argument("--save", type=Path, required=True, help="the text, non-ironman save the game runs")
    p.add_argument("--log", type=Path, required=True, help="the rig's game.log")
    p.add_argument("--mod", type=Path, required=True, help="the installed llm_bridge mod")
    p.add_argument("--run", type=Path, required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--tags", default="", help="every harness country (comma separated)")
    p.add_argument("--hours", type=int, default=500)
    p.add_argument("--posts", type=int, default=200)
    p.add_argument("--order", default="", help='a baked order as JSON for the "order" stage')
    args = p.parse_args(argv)
    tags = [t for t in (args.tags or args.tag).upper().split(",") if t]
    try:
        session = Session.start(pid=args.pid, pid_files=args.pids, save=args.save, game_log=args.log,
                                tags=tags, mod_dir=args.mod, run_dir=args.run)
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
