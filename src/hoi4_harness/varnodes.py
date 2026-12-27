"""Find the llm_bridge mailbox cells in hoi4.exe by their variable-name nodes (#324).

What a live probe of the running game measured on 2026-12-18 (docs/live-channel.md, "Memory layout"):

* every script variable is a heap node that carries its own name: an MSVC ``std::string`` with
  the name inline (16-byte buffer, then size, then capacity = 15), then the value as an int64
  fixed point with scale 100000. The name starts at value - 32, its size is at value - 16, the
  capacity at value - 8. Every ``llmb_mb_*`` name is 15 characters or fewer, so all are inline;
* each country's mailbox nodes sit near that country's beacon node (all within -1.2 KB..+23 KB
  in the 12-18 game), one node per name. Elsewhere there are thousands of copies of the names
  (script parse copies), some even with the full 32-byte header, but none of them near a live
  beacon and none whose value moves.

So the cells are found from their names alone: one pass over memory for the beacon's 32-byte
header, keep the nodes whose value is in a slot's beacon range at one of :data:`SCALES`, then
each register by name in a window around its beacon, then a self-check of the values (``slot``
equals the slot, ``on`` >= 1, ``h`` agrees with the beacon). No log timing, no discovery
window, no value guessing. Everything here only reads.
"""

from __future__ import annotations

import struct
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Protocol

from . import modgen

VALUE_OFFSET = 32
NODE_CAP = 15
PAGE = 4096
CHUNK = 4 << 20
#: Bytes re-read past each chunk end, so a header (32) plus its value (8) split across two
#: chunks is still seen whole.
OVERLAP = VALUE_OFFSET + 8
#: Fixed-point scales tried for the beacon; the first that makes ``slot`` exact wins.
#: 100000 is what the 1.17+ engine uses (measured 12-18); the others are guards against a
#: different build, so a layout change shows up as a clear self-check failure, not a miss.
SCALES = (100000, 1000, 65536, 1)
WINDOWS = (("256K", 256 << 10), ("4M", 4 << 20))
#: A beacon candidate still missing more names than this after the windows gets no pass over all
#: memory for them: it is a copy (a live beacon had all 15 within 23 KB), and the pass costs a
#: whole scan.
FULL_PASS_MAX = 3

BEACON = "llmb_mb_beacon"
REGISTERS = modgen.MB_REGISTERS                     # beacon, op, a0..a7, seq, ack, spare
H, SLOT, ON, DISC = "llmb_mb_h", "llmb_mb_slot", "llmb_mb_on", "llmb_mb_disc"
#: Every cell the channel uses: the registers it writes and the state it reads.
CELL_NAMES = (*REGISTERS, H, SLOT, ON, DISC)


class Readable(Protocol):
    def regions(self) -> list[tuple[int, int]]: ...

    def read(self, address: int, size: int) -> bytes: ...


# --- node layouts (#470) -------------------------------------------------------------------------
#
# The node measured on hoi4.exe is ``pair<const std::string, int64>`` with MSVC's std::string.
# The Linux binary is built against libstdc++ and the macOS one against libc++, whose strings
# are laid out differently, so where the name, its length and the value sit is data: one
# :class:`NodeLayout` per C++ library. Only ``msvc`` was measured on a running game. The others
# are what those libraries' headers define for a short (inline) string; that the game keeps its
# variables in the same pair on those platforms is an assumption, and ``hoi4-harness mem-probe``
# is what checks it on a running game (docs/platforms.md).
#
# A process object names its layout in a ``layout`` attribute. One without it (WinProcess, the
# fakes) is MSVC, and takes the code path it always took, byte for byte.


@dataclass(frozen=True)
class NodeLayout:
    """Where a short string's parts and the value sit, counted from the string's first byte.

    ``header``: the string's size, which is also the value's offset. ``name_at``: the inline
    characters (NUL-terminated). ``size_at`` and ``size_kind``: the length field (``u64``, a
    byte ``u8``, or a byte holding twice the length ``u8x2``). ``cap_at``/``cap``: a capacity
    field that must hold ``cap``, or None. ``ptr_at``: a pointer that must point at the inline
    characters (libstdc++), or None. ``room``: the longest inline name."""
    name: str
    header: int
    name_at: int
    size_at: int
    size_kind: str
    room: int
    cap_at: int | None = None
    cap: int = 0
    ptr_at: int | None = None

    @property
    def span(self) -> int:
        """The header and the 8-byte value: what one read of a node covers."""
        return self.header + 8

    def header_bytes(self, name: str, at: int) -> bytes:
        """The string object for ``name`` when it sits at address ``at`` (for the fakes and the
        tests; unspecified bytes are zero)."""
        raw = name.encode("ascii")
        assert len(raw) <= self.room, name
        out = bytearray(self.header)
        out[self.name_at:self.name_at + len(raw)] = raw
        if self.size_kind == "u64":
            struct.pack_into("<Q", out, self.size_at, len(raw))
        else:
            out[self.size_at] = len(raw) * 2 if self.size_kind == "u8x2" else len(raw)
        if self.cap_at is not None:
            struct.pack_into("<Q", out, self.cap_at, self.cap)
        if self.ptr_at is not None:
            struct.pack_into("<Q", out, self.ptr_at, at + self.name_at)
        return bytes(out)

    def matches(self, data: bytes, i: int, addr: int, raw: bytes) -> bool:
        """``data[i:i + header]`` is the string ``raw`` when it sits at address ``addr``."""
        n = len(raw)
        a = i + self.name_at
        if data[a:a + n] != raw or data[a + n:a + n + 1] != b"\0":
            return False
        if self.size_kind == "u64":
            if struct.unpack_from("<Q", data, i + self.size_at)[0] != n:
                return False
        elif data[i + self.size_at] != (n * 2 if self.size_kind == "u8x2" else n):
            return False
        if self.cap_at is not None and struct.unpack_from("<Q", data, i + self.cap_at)[0] != self.cap:
            return False
        if self.ptr_at is None:
            return True
        return struct.unpack_from("<Q", data, i + self.ptr_at)[0] == addr + self.name_at

    def to_json(self) -> dict:
        return dict(vars(self))

    @classmethod
    def from_json(cls, row: dict) -> NodeLayout:
        made = cls(str(row["name"]), int(row["header"]), int(row["name_at"]), int(row["size_at"]),
                   str(row["size_kind"]), int(row["room"]),
                   None if row.get("cap_at") is None else int(row["cap_at"]), int(row.get("cap") or 0),
                   None if row.get("ptr_at") is None else int(row["ptr_at"]))
        made.check()
        return made

    def check(self) -> None:
        """ValueError unless every field lies inside the header: a described layout (JSON) must
        not make the scan read outside the bytes it holds."""
        width = 8 if self.size_kind == "u64" else 1
        if self.size_kind not in ("u64", "u8", "u8x2"):
            raise ValueError(f"size_kind {self.size_kind!r} is not u64, u8 or u8x2")
        if self.header <= 0 or self.header % 8 or self.header > 256:
            raise ValueError("header must be a multiple of 8 between 8 and 256")
        if self.room < 1 or self.name_at < 0 or self.name_at + self.room + 1 > self.header:
            raise ValueError("the inline name (room + its NUL) must lie inside the header")
        for at, size in ((self.size_at, width), (self.cap_at, 8), (self.ptr_at, 8)):
            if at is not None and not 0 <= at <= self.header - size:
                raise ValueError(f"offset {at} lies outside the header")


#: MSVC: 16 inline bytes, size, capacity 15. Measured on hoi4.exe 1.20 (12-18).
MSVC = NodeLayout("msvc", 32, 0, 16, "u64", 15, cap_at=24, cap=15)
#: libstdc++ (GCC 5+ ABI): a pointer to the inline buffer, size, 16 inline bytes. Not measured.
LIBSTDCXX = NodeLayout("libstdcxx", 32, 16, 8, "u64", 15, ptr_at=0)
#: libc++, the usual layout (x86-64): a byte holding twice the length, 22 inline bytes. Not measured.
LIBCXX = NodeLayout("libcxx", 24, 1, 0, "u8x2", 22)
#: libc++, the alternate layout (Apple arm64): 23 inline bytes, the length in the last byte. Not measured.
LIBCXX_ALT = NodeLayout("libcxx-alt", 24, 0, 23, "u8", 22)
LAYOUTS = {layout.name: layout for layout in (MSVC, LIBSTDCXX, LIBCXX, LIBCXX_ALT)}


def layout_of(proc) -> NodeLayout:
    """The layout ``proc`` names; MSVC for a process that names none."""
    return getattr(proc, "layout", None) or MSVC


def node_pattern(name: str) -> bytes:
    """The 32 bytes before a variable's value: the name NUL-padded to 16, size u64, cap u64 = 15."""
    assert len(name) <= NODE_CAP, name
    return name.encode("ascii").ljust(16, b"\0") + struct.pack("<QQ", len(name), NODE_CAP)


@dataclass
class ReadStats:
    bytes_enumerated: int = 0
    bytes_read: int = 0
    bytes_lost: int = 0
    chunk_failures: int = 0
    reads: int = 0

    def add(self, other: ReadStats) -> None:
        for key in vars(self):
            setattr(self, key, getattr(self, key) + getattr(other, key))


@dataclass(frozen=True)
class Node:
    addr: int            # the value's address (header at addr - 32)
    raw: int             # the int64 read with the header


def read_robust(proc: Readable, address: int, size: int, stats: ReadStats) -> list[tuple[int, bytes]]:
    """``size`` bytes at ``address`` as contiguous runs ``[(addr, data)]``. A read that fails or
    comes back short keeps what it got, then retries the rest page by page; pages that cannot
    be read are counted in ``stats.bytes_lost`` and split the runs."""
    stats.reads += 1
    data = proc.read(address, size) or b""
    if len(data) == size:
        stats.bytes_read += size
        return [(address, data)]
    stats.chunk_failures += 1
    runs: list[tuple[int, bytearray]] = []
    if data:
        runs.append((address, bytearray(data)))
    pos = address + len(data)
    end = address + size
    while pos < end:
        step = min(PAGE - pos % PAGE, end - pos)
        stats.reads += 1
        page = proc.read(pos, step) or b""
        if page:
            if runs and runs[-1][0] + len(runs[-1][1]) == pos:
                runs[-1][1].extend(page)
            else:
                runs.append((pos, bytearray(page)))
        if len(page) < step:
            stats.bytes_lost += step - len(page)
        pos += step
    out = [(a, bytes(d)) for a, d in runs]
    stats.bytes_read += sum(len(d) for _, d in out)
    return out


def _scan(data: bytes, base: int, prefix: bytes, wanted: dict[bytes, str], limit: int,
          out: dict[str, list[Node]]) -> None:
    """Record every 8-aligned header of ``wanted`` that starts before ``limit`` in ``data``."""
    i = data.find(prefix)
    while i != -1 and i < limit:
        if (base + i) % 8 == 0 and i + OVERLAP <= len(data):
            name = wanted.get(data[i:i + VALUE_OFFSET])
            if name is not None:
                raw = struct.unpack_from("<q", data, i + VALUE_OFFSET)[0]
                out[name].append(Node(base + i + VALUE_OFFSET, raw))
        i = data.find(prefix, i + 1)


def _scan_layout(data: bytes, base: int, key: bytes, raws: dict[str, bytes], limit: int,
                 layout: NodeLayout, out: dict[str, list[Node]]) -> None:
    """As :func:`_scan`, for a layout other than MSVC: every 8-aligned string object of one of
    ``raws`` (name -> its bytes) that starts before ``limit``. ``key`` is the bytes every wanted
    name starts with; a hit is checked against each name by the layout."""
    i = data.find(key)
    while i != -1:
        start = i - layout.name_at
        if start >= limit:
            break
        if start >= 0 and (base + start) % 8 == 0 and start + layout.span <= len(data):
            for name, raw in raws.items():
                if layout.matches(data, start, base + start, raw):
                    value = struct.unpack_from("<q", data, start + layout.header)[0]
                    out[name].append(Node(base + start + layout.header, value))
                    break
        i = data.find(key, i + 1)


def _prefix(patterns: Sequence[bytes]) -> bytes:
    if len(patterns) == 1:
        return patterns[0]
    first = patterns[0]
    n = 0
    while n < len(first) and all(len(p) > n and p[n] == first[n] for p in patterns):
        n += 1
    return first[:max(n, 1)]


def clip(regions: Iterable[tuple[int, int]], lo: int, hi: int) -> list[tuple[int, int]]:
    """The parts of ``regions`` inside [lo, hi)."""
    out = []
    for base, size in regions:
        a, b = max(base, lo), min(base + size, hi)
        if a < b:
            out.append((a, b - a))
    return out


def find_nodes(proc: Readable, names: Iterable[str], regions: Iterable[tuple[int, int]] | None = None,
               *, stats: ReadStats | None = None, near: tuple[int, int] | None = None,
               chunk: int | None = None, where: list[dict] | None = None,
               stop: Callable[[dict[str, list[Node]]], bool] | None = None) -> dict[str, list[Node]]:
    """Every 8-aligned node of ``names`` in ``regions`` (default: ``proc.regions()``), read in
    ``chunk`` pieces that overlap by :data:`OVERLAP` bytes. ``near=(lo, hi)`` clips the regions.

    ``where``: gets one row per node found, where it sat in the scan (the bytes read before its
    chunk, the region's index, base and size). ``stop(found so far)``: asked after every chunk
    that found a node; True ends the pass there."""
    chunk = chunk or CHUNK                           # read at call time (tests shrink it)
    names = list(dict.fromkeys(names))
    layout = layout_of(proc)
    msvc = layout is MSVC                            # the measured layout keeps its own code
    header = layout.header
    if msvc:
        wanted = {node_pattern(n): n for n in names}
        prefix = _prefix(list(wanted))
    else:
        raws = {n: n.encode("ascii") for n in names}
        key = _prefix([raw + b"\0" for raw in raws.values()])
    out: dict[str, list[Node]] = {n: [] for n in names}
    stats = stats if stats is not None else ReadStats()
    regions = list(proc.regions() if regions is None else regions)
    if near is not None:
        regions = clip(regions, *near)
    stopped = False
    for index, (base, size) in enumerate(regions):
        if stopped:
            break
        stats.bytes_enumerated += size
        offset = 0
        while offset < size:
            n = min(chunk, size - offset)
            extra = min(OVERLAP if msvc else max(OVERLAP, layout.span), size - offset - n)
            before = stats.bytes_read
            had = sum(len(v) for v in out.values())
            for addr, data in read_robust(proc, base + offset, n + extra, stats):
                # a header starting in the overlap belongs to the next chunk
                limit = base + offset + n - addr
                if msvc:
                    _scan(data, addr, prefix, wanted, limit, out)
                else:
                    _scan_layout(data, addr, key, raws, limit, layout, out)
            if extra:
                stats.bytes_read -= extra            # counted once, by the next chunk
            offset += n
            if sum(len(v) for v in out.values()) > had:
                if where is not None:
                    for name, nodes in out.items():
                        for node in nodes:
                            if base + offset - n <= node.addr - header < base + offset:
                                where.append({"name": name, "addr": hex(node.addr), "raw": node.raw,
                                              "scanned_before": before, "region": index,
                                              "region_base": hex(base), "region_size": size})
                if stop is not None and stop(out):
                    stopped = True
                    break
    for name in out:
        out[name] = sorted(set(out[name]), key=lambda node: node.addr)
    return out


def guard(proc: Readable, addr: int, name: str) -> int | None:
    """The cell's int64 when the 40 bytes at ``addr - 32`` are still ``name``'s node, else None.
    Cheap (one 40-byte read): run before every write, so a node freed or reused after a load is
    never written."""
    layout = layout_of(proc)
    if layout is not MSVC:
        start = addr - layout.header
        data = proc.read(start, layout.span)
        if len(data) != layout.span or not layout.matches(data, 0, start, name.encode("ascii")):
            return None
        return struct.unpack_from("<q", data, layout.header)[0]
    data = proc.read(addr - VALUE_OFFSET, OVERLAP)
    if len(data) != OVERLAP or data[:VALUE_OFFSET] != node_pattern(name):
        return None
    return struct.unpack_from("<q", data, VALUE_OFFSET)[0]


# --- the beacon, the registers near it, the self-check -------------------------------------------


def beacon_low(slot: int) -> int:
    return modgen.BEACON_BASE + modgen.BEACON_SLOT * slot


def classify_beacon(raw: int, slots: Iterable[int] | None = None) -> tuple[int, int] | None:
    """(slot, scale) when ``raw`` is an exact integer in a slot's beacon range at one of SCALES.
    A slot asked for by name (``slots``) counts up to MB_MAX_SLOTS even past this process's slot
    table (#1096: a locate child with the committed 112-tag table dropped KaiserreduX's RUS at
    slot 341); unasked, a slot must be in the table."""
    allowed = set(slots) if slots is not None else None
    top = max(len(modgen.slot_table()),
              min(max(allowed, default=0), modgen.MB_MAX_SLOTS) if allowed else 0)
    for scale in SCALES:
        if raw <= 0 or raw % scale:
            continue
        value = raw // scale
        slot = (value - modgen.BEACON_BASE) // modgen.BEACON_SLOT
        if 1 <= slot <= top and value >= modgen.BEACON_BASE and (allowed is None or slot in allowed):
            return slot, scale
    return None


@dataclass
class Cells:
    """One country's mailbox: ``addrs[name]`` is the value address of each of CELL_NAMES."""
    slot: int
    scale: int
    addrs: dict[str, int]
    windows: dict[str, str] = field(default_factory=dict)
    t: float = 0.0
    source: str = "scan"

    def to_json(self) -> dict:
        return {"slot": self.slot, "scale": self.scale, "addrs": {k: hex(v) for k, v in self.addrs.items()},
                "windows": self.windows, "t": self.t}

    @classmethod
    def from_json(cls, row: dict) -> Cells:
        return cls(int(row["slot"]), int(row["scale"]), {k: int(v, 16) for k, v in row["addrs"].items()},
                   dict(row.get("windows") or {}), float(row.get("t") or 0.0), "cache")


def check_cells(proc: Readable, cells: Cells) -> tuple[bool, str, dict[str, int]]:
    """The self-check, no timing: every node still carries its name, ``slot`` equals the slot
    exactly at the scale, ``on`` >= 1, ``h`` agrees with the beacon (re-read once: an hour may
    tick between two reads), the registers are integers at the scale. (ok, why, raw values)."""
    raws: dict[str, int] = {}
    for name in CELL_NAMES:
        addr = cells.addrs.get(name)
        raw = guard(proc, addr, name) if addr is not None else None
        if raw is None:
            return False, f"{name}: no node at its address", raws
        raws[name] = raw
    sc = cells.scale
    if raws[SLOT] != cells.slot * sc:
        return False, f"slot node holds {raws[SLOT] / sc:g}, not {cells.slot}", raws
    if raws[ON] < sc:
        return False, "the mailbox switch (llmb_mb_on) is off", raws
    for _ in range(3):
        if _h_agrees(raws[BEACON], raws[H], cells):
            break
        b1 = guard(proc, cells.addrs[BEACON], BEACON)
        h = guard(proc, cells.addrs[H], H)
        b2 = guard(proc, cells.addrs[BEACON], BEACON)
        if None in (b1, h, b2):
            return False, "beacon or h node vanished while checking", raws
        raws[H] = h
        raws[BEACON] = b2
        if _h_agrees(b1, h, cells) or _h_agrees(b2, h, cells):
            break
    else:
        return False, (f"h ({raws[H] / sc:g}) disagrees with the beacon ({raws[BEACON] / sc:g})"), raws
    for name in (*REGISTERS[1:], DISC):
        if raws[name] % sc:
            return False, f"{name} holds {raws[name] / sc:g}, not an integer at scale {sc}", raws
    return True, "", raws


def _h_agrees(beacon_raw: int, h_raw: int, cells: Cells) -> bool:
    sc = cells.scale
    if beacon_raw % sc or h_raw % sc:
        return False
    return (beacon_raw // sc - beacon_low(cells.slot)) % modgen.BEACON_SLOT == h_raw // sc


@dataclass
class LocateReport:
    cells: dict[int, Cells] = field(default_factory=dict)
    rejected: dict[int, str] = field(default_factory=dict)
    stats: ReadStats = field(default_factory=ReadStats)
    scan_s: float = 0.0
    beacons: int = 0
    passes: list[str] = field(default_factory=list)
    #: Where each beacon in a wanted slot's range sat in the scan (find_nodes ``where``).
    beacon_where: list[dict] = field(default_factory=list)
    #: Per slot, every beacon node of it the locate weighed: ``{"beacon": addr, "took": bool,
    #: "why": reason it was refused, or ""}`` (#769: which node it took and why not the others).
    weighed: dict[int, list[dict]] = field(default_factory=dict)

    def weigh(self, slot: int, beacon: int, why: str = "") -> None:
        rows = self.weighed.setdefault(slot, [])
        for row in rows:
            if row["beacon"] == hex(beacon):
                row["why"] = row["why"] or why
                return
        rows.append({"beacon": hex(beacon), "took": False, "why": why})

    def summary(self) -> dict:
        gb = self.stats.bytes_read / 1e9
        return {"scan_s": round(self.scan_s, 3), "gb_read": round(gb, 3),
                "gb_per_s": round(gb / self.scan_s, 3) if self.scan_s > 0 else None,
                "bytes_enumerated": self.stats.bytes_enumerated, "bytes_lost": self.stats.bytes_lost,
                "chunk_failures": self.stats.chunk_failures, "beacon_nodes": self.beacons,
                "passes": self.passes, "found": sorted(self.cells),
                "rejected": {str(k): v for k, v in self.rejected.items()},
                "windows": {str(s): c.windows for s, c in self.cells.items()},
                "took": {str(s): hex(c.addrs[BEACON]) for s, c in self.cells.items()},
                "weighed": {str(s): rows for s, rows in sorted(self.weighed.items())},
                "beacon_where": self.beacon_where[:16]}


def _nearest_to(beacon: int, nodes: list[Node], beacons: Sequence[int]) -> list[Node]:
    """The ``nodes`` that lie nearer ``beacon`` than any other of ``beacons`` (#769). One node
    is kept whatever lies near it, as it always was: the filter only settles several."""
    others = [b for b in beacons if b != beacon]
    if len(nodes) < 2 or not others:
        return nodes
    return [n for n in nodes
            if all(abs(n.addr - beacon) < abs(n.addr - b) for b in others)]


#: The most beacons a joint assignment weighs at once (their orders are tried one by one).
JOINT_MAX = 6


def _jointly(beacon: int, nodes: list[Node], beacons: Sequence[int], half: int) -> Node | None:
    """``beacon``'s node of one name when the nearest-beacon rule cannot tell (#769 live).

    Rehearsal 10 S5 and the 12-27 rig run: GER's and SOV's beacons 49,792 bytes apart, and SOV's
    ``llmb_mb_ack`` 25,680 bytes before SOV's beacon, which is 24,112 bytes after GER's: nearer
    GER's. So GER's window held two ack nodes nearer GER and SOV's none, and both were refused.
    Each live mailbox has one node of each name, so when the beacons around this one (within
    ``half``) and the nodes of the name around them are as many, the nodes are shared out one per
    beacon in the order with the least total distance. Only a strict best counts: a tie, or a
    count that does not match (a stray node, a frozen copy's beacon), stays a miss. The self-check
    and the echo still decide whether the cells work."""
    cluster = sorted({b for b in beacons if abs(b - beacon) <= half} | {beacon})
    if len(cluster) < 2 or len(cluster) > JOINT_MAX:
        return None
    lo, hi = cluster[0] - half, cluster[-1] + half
    pool = sorted((n for n in nodes if lo <= n.addr <= hi), key=lambda n: n.addr)
    if len(pool) != len(cluster):
        return None
    from itertools import permutations
    orders = list(permutations(pool))
    costs = sorted((sum(abs(n.addr - b) for n, b in zip(order, cluster, strict=True)), i)
                   for i, order in enumerate(orders))
    if len(costs) > 1 and costs[0][0] == costs[1][0]:
        return None
    return orders[costs[0][1]][cluster.index(beacon)]


def owns(name: str, raw: int, slot: int, scale: int) -> bool:
    """Whether a node of ``name`` holding ``raw`` can only be ``slot``'s (#1136). In discovery mode
    register i of slot s holds DISC_BASE + DISC_SLOT*s + DISC_STRIDE*i + k, k < DISC_STRIDE: one
    slot's and one register's values, nobody else's. The slot node holds the slot. Any other
    value (run mode, h, on, disc) names no owner."""
    if scale <= 0 or raw % scale:
        return False
    value = raw // scale
    if name == SLOT:
        return value == slot
    if name not in REGISTERS[1:]:
        return False
    low = modgen.DISC_BASE + modgen.DISC_SLOT * slot + modgen.DISC_STRIDE * REGISTERS.index(name)
    return low <= value < low + modgen.DISC_STRIDE


def _owned(name: str, nodes: list[Node], slot: int | None, scale: int | None) -> list[Node]:
    if slot is None or not scale:
        return []
    return [n for n in nodes if owns(name, n.raw, slot, scale)]


def _pick(name: str, beacon: int, nodes: list[Node], beacons: Sequence[int], slot: int | None,
          scale: int | None, known: dict[str, int] | None = None,
          others: frozenset[int] = frozenset()) -> tuple[Node | None, str]:
    """``name``'s node for the mailbox at ``beacon`` among ``nodes``, and how it was told:
    a value only ``slot`` can hold first (#1136), then the one node nearer this beacon than any
    other (#769). Several nodes with this slot's values, or several nearest: none, never a guess.

    #1148: a node confirmed as another slot's in this game process (``others``) is never a
    candidate, and the node confirmed as this slot's (``known``), still carrying its name, is
    preferred over the nearest rule. V1-A: SOV's h node was freed and made again 48 bytes on;
    the re-find then had SOV's own seq and ENG's both nearest SOV's beacon and refused the slot
    for good, though both addresses had been confirmed seconds before."""
    nodes = [n for n in nodes if n.addr not in others]
    mine = _owned(name, nodes, slot, scale)
    if len(mine) == 1:
        return mine[0], "value"
    if len(mine) > 1:
        return None, "several"
    if known and known.get(name) is not None:
        here = [n for n in nodes if n.addr == known[name]]
        if here:
            return here[0], "known"
    near = _nearest_to(beacon, nodes, beacons)
    return (near[0], "nearest") if len(near) == 1 else (None, "")


def _candidates(name: str, beacon: int, nodes: list[Node], beacons: Sequence[int],
                slot: int | None, scale: int | None, label: str,
                others: frozenset[int] = frozenset()) -> str:
    """What a miss saw, for the rejection (#1136): zero nodes, or several, and whose."""
    if not nodes:
        return f"{name}: no node within {label}"
    theirs = sum(1 for n in nodes if n.addr in others)
    if theirs:
        nodes = [n for n in nodes if n.addr not in others]
        if not nodes:
            return f"{name}: {theirs} node(s) within {label}, all confirmed as other slots'"
    near = _nearest_to(beacon, nodes, beacons)
    mine = _owned(name, nodes, slot, scale)
    addrs = ", ".join(hex(n.addr) for n in (mine or near or nodes)[:4])
    return (f"{name}: {len(nodes)} node(s) within {label}, {len(near)} nearer this beacon than "
            f"another, {len(mine)} holding this slot's values ({addrs})")


def _discovery_or_nothing(slot: int, found: dict[str, int], where: dict[str, str],
                          missing: list[str], seen: dict[str, str]) -> None:
    """A slot in discovery has every register holding its own values (#1136): one taken by value
    means the rest must be too. A register taken as the nearest node then is a neighbour's (P9:
    with FRA's seq unreadable, GER's seq was nearest FRA's beacon), so it goes back to missing."""
    if not any(where.get(n, "").endswith("value") for n in REGISTERS[1:]):
        return
    for name in REGISTERS[1:]:
        if name in found and not where.get(name, "").endswith("value"):
            seen[name] = (f"{name}: slot {slot} is in discovery but the node taken, "
                          f"{found.pop(name):#x}, holds none of its values (a neighbour's)")
            where.pop(name, None)
            missing.append(name)


def _registers_near(proc: Readable, regions: list[tuple[int, int]], beacon: int, names: Sequence[str],
                    stats: ReadStats, beacons: Sequence[int] = (), slot: int | None = None,
                    scale: int | None = None, seen: dict[str, str] | None = None,
                    known: dict[str, int] | None = None, others: frozenset[int] = frozenset()
                    ) -> tuple[dict[str, int], dict[str, str], list[str]]:
    """Each name's one node near ``beacon``: ±256 KB, then ±4 MB. (found, window, still missing).

    ``beacons``: the value addresses of every live-looking beacon node (any slot). Every country
    has a node of each name, and two countries' mailboxes can sit within a window of each other:
    rehearsal 10 S5 had GER's and SOV's beacons 49 KB apart, so each name had two nodes in both
    windows and both live mailboxes were taken for copies in all 12 locates (#769). A name's
    node nearer another beacon is that country's and is left out; two nodes still nearest this
    beacon remain a miss (a copy beside the live node is not guessed between)."""
    found: dict[str, int] = {}
    where: dict[str, str] = {}
    missing = list(names)
    for i, (label, half) in enumerate(WINDOWS):
        if not missing or (i and len(missing) > len(names) // 2):
            # a live beacon had every register within 23 KB (12-18); a beacon-named node with
            # most of them missing nearby is a copy, not worth a wider search
            break
        hits = find_nodes(proc, missing, regions, stats=stats, near=(beacon - half, beacon + half))
        for name in list(missing):
            got, how = _pick(name, beacon, hits[name], beacons, slot, scale, known, others)
            if seen is not None:
                seen[name] = _candidates(name, beacon, hits[name], beacons, slot, scale, label, others)
            if got is not None:
                found[name] = got.addr
                where[name] = label if how == "nearest" else f"{label}+{how}"
                missing.remove(name)
                if seen is not None:
                    seen.pop(name, None)
    half = WINDOWS[0][1]
    near = sorted(b for b in beacons if abs(b - beacon) <= half)
    if missing and len(missing) <= FULL_PASS_MAX and len(near) >= 2:
        # #769: a neighbour's register past the midpoint; share the nodes out jointly
        span = (min(near + [beacon]) - half, max(near + [beacon]) + half)
        hits = find_nodes(proc, missing, regions, stats=stats, near=span)
        for name in list(missing):
            got = _jointly(beacon, hits[name], beacons, half)
            if got is not None:
                found[name] = got.addr
                where[name] = "joint"
                missing.remove(name)
    return found, where, missing


def locate_mailboxes(proc: Readable, slots: Iterable[int] | None = None, *,
                     regions: Sequence[tuple[int, int]] | None = None,
                     near: int | None = None, near_span: int = 64 << 20,
                     clock: Callable[[], float] = time.monotonic,
                     sleep: Callable[[float], None] = time.sleep,
                     move_wait_s: float = 6.0, note: Callable[..., None] | None = None,
                     stop_for: Iterable[int] | None = None,
                     known_cells: dict[int, dict[str, int]] | None = None) -> LocateReport:
    """Find every wanted slot's mailbox cells (default: every slot whose beacon is found).

    1. beacon pass: the beacon's 32-byte header over all memory (``near`` given: first only the
       regions within ``near_span`` of it, the old beacon of a re-find); keep the nodes whose
       value is in a slot's range at one of SCALES;
    2. register pass per beacon: each other name's node in a ±256 KB window, then ±4 MB, then
       one pass over all memory for whatever is still missing; a name with 0 or several nodes
       is a miss;
    3. the self-check (:func:`check_cells`); a slot with several beacons that pass is settled
       by which one moves within ``move_wait_s``, else rejected.

    ``stop_for``: the full beacon pass ends once each of these slots has a beacon whose
    registers are all nearby, that passes the self-check and that moves. A
    country has one live node; copies lack the registers nearby and the nodes a load froze in
    place do not move, so a beacon that does all three is the one the full pass would pick."""
    note = note or (lambda *a, **k: None)
    started = clock()
    report = LocateReport()
    wanted = set(slots) if slots is not None else None
    known_cells = {int(s): dict(c) for s, c in (known_cells or {}).items()}

    def mine_of(slot: int) -> dict[str, int] | None:
        """The cells confirmed as ``slot``'s earlier in this game process (#1148)."""
        return known_cells.get(slot)

    def theirs_of(slot: int) -> frozenset[int]:
        """Every register address confirmed as another slot's in this game process (#1148)."""
        return frozenset(a for s, cells in known_cells.items() if s != slot
                         for n, a in cells.items() if n != BEACON)
    regions = list(proc.regions() if regions is None else regions)
    beacons: list[Node] = []
    if near is not None:
        local = clip(regions, near - near_span, near + near_span)
        beacons = find_nodes(proc, [BEACON], local, stats=report.stats)[BEACON]
        report.passes.append("beacon:near")
        got = {c[0] for b in beacons if (c := classify_beacon(b.raw, wanted)) is not None}
        if wanted is None or not wanted <= got:
            beacons = []
    others = [n for n in CELL_NAMES if n != BEACON]
    ended: list[bool] = []
    stop_set = set(stop_for) if stop_for else set()
    if not beacons:
        where: list[dict] = []
        stop = None
        if stop_set:
            confirmed: set[int] = set()
            seen: set[int] = set()

            def stop(found: dict[str, list[Node]]) -> bool:
                for node in found[BEACON]:
                    if node.addr in seen:
                        continue
                    seen.add(node.addr)
                    got = classify_beacon(node.raw, stop_set)
                    if got is None or got[0] in confirmed:
                        continue
                    regs, at, missing = _registers_near(
                        proc, regions, node.addr, others, report.stats,
                        [b.addr for b in found[BEACON] if classify_beacon(b.raw) is not None],
                        slot=got[0], scale=got[1], known=mine_of(got[0]), others=theirs_of(got[0]))
                    if missing:
                        continue
                    cells = Cells(got[0], got[1], {BEACON: node.addr, **regs}, {BEACON: "beacon", **at})
                    if check_cells(proc, cells)[0] and _moving(proc, [cells], clock, sleep, move_wait_s):
                        confirmed.add(got[0])
                if stop_set <= confirmed:
                    ended.append(True)
                    return True
                return False
        beacons = find_nodes(proc, [BEACON], regions, stats=report.stats, where=where, stop=stop)[BEACON]
        report.passes.append("beacon:all, stopped early" if ended else "beacon:all")
        report.beacon_where = [w for w in where if classify_beacon(w["raw"], wanted) is not None]
    by_slot: dict[int, list[tuple[Node, int]]] = {}
    for node in beacons:
        got = classify_beacon(node.raw, wanted)
        if got is not None:
            by_slot.setdefault(got[0], []).append((node, got[1]))
    report.beacons = sum(len(v) for v in by_slot.values())
    # every beacon-valued node, of any slot: another country's mailbox near this one (#769)
    every = [node.addr for node in beacons if classify_beacon(node.raw) is not None]
    pending: list[tuple[int, Node, int, dict[str, int], dict[str, str], list[str]]] = []
    for slot, nodes in sorted(by_slot.items()):
        for node, scale in nodes:
            report.weigh(slot, node.addr)
            seen: dict[str, str] = {}
            found, where, missing = _registers_near(proc, regions, node.addr, others, report.stats,
                                                    every, slot=slot, scale=scale, seen=seen,
                                                    known=mine_of(slot), others=theirs_of(slot))
            pending.append((slot, node, scale, found, where, missing, seen))
    leftover = sorted({n for *_, missing, _seen in pending for n in missing
                       if len(missing) <= FULL_PASS_MAX})
    if leftover:
        report.passes.append("registers:all")
        everywhere = find_nodes(proc, leftover, regions, stats=report.stats)
        for slot, _node, scale, found, where, missing, seen in pending:
            if len(missing) > FULL_PASS_MAX:
                continue
            for name in list(missing):
                # one node of the name in all memory, or (#1136: with three countries every name
                # has at least three) the one holding a value only this slot can hold
                pool = [n for n in everywhere[name] if n.addr not in theirs_of(slot)]
                mine = _owned(name, pool, slot, scale)
                was = (mine_of(slot) or {}).get(name)
                here = [n for n in pool if n.addr == was] if was is not None and not mine else []
                pick = pool[0] if len(pool) == 1 else (
                    mine[0] if len(mine) == 1 else here[0] if here else None)
                if pick is not None:
                    found[name] = pick.addr
                    where[name] = ("full" if len(pool) == 1 else "full+value" if mine else "full+known")
                    missing.remove(name)
                    seen.pop(name, None)
                else:
                    seen[name] = (seen.get(name, name) + f"; in all memory {len(everywhere[name])} "
                                  f"node(s), {len(mine)} holding this slot's values")
    passing: dict[int, list[Cells]] = {}
    copies: dict[int, int] = {}
    for slot, node, scale, found, where, missing, seen in pending:
        if len(missing) > FULL_PASS_MAX:
            copies[slot] = copies.get(slot, 0) + 1          # a copy of the name, not a mailbox
            note("locate_copy", slot=slot, beacon=hex(node.addr), missing=len(missing))
            report.weigh(slot, node.addr, f"a copy: {len(missing)} of its registers have no single "
                                          "node nearer it than another beacon")
            continue
        _discovery_or_nothing(slot, found, where, missing, seen)
        if missing:
            why = f"no single node for {', '.join(missing)} near the beacon at {node.addr:#x}"
            if seen:
                why += " (" + "; ".join(seen[n] for n in missing if n in seen) + ")"
            note("locate_reject", slot=slot, beacon=hex(node.addr), why=why,
                 candidates={n: seen.get(n) for n in missing})
            report.rejected.setdefault(slot, why)
            report.weigh(slot, node.addr, why)
            continue
        cells = Cells(slot, scale, {BEACON: node.addr, **found}, {BEACON: "beacon", **where})
        ok, why, _ = check_cells(proc, cells)
        if not ok:
            note("locate_reject", slot=slot, beacon=hex(node.addr), why=why)
            report.rejected.setdefault(slot, why)
            report.weigh(slot, node.addr, f"self-check: {why}")
            continue
        passing.setdefault(slot, []).append(cells)
    for slot, options in passing.items():
        # a pass that stopped early may have reached only a frozen copy of a slot it was not
        # stopping for (its live node later in memory): keep that slot only if its beacon moves,
        # else leave it out (no rejection either: nobody asked, and its own locate will look)
        unconfirmed = bool(ended) and slot not in stop_set
        if len(options) > 1 or unconfirmed:
            weighed = options
            options = _moving(proc, options, clock, sleep, move_wait_s)
            for cells in weighed:
                if cells not in options:
                    report.weigh(slot, cells.addrs[BEACON], "passes the self-check but its beacon "
                                                            f"did not move in {move_wait_s:g} s")
            if unconfirmed and len(options) != 1:
                note("locate_skip", slot=slot, why="the pass stopped early and its beacon did not move")
                continue
            if len(options) != 1:
                report.rejected[slot] = (f"{len(options)} beacons pass the self-check and "
                                         f"{'none' if not options else 'several'} moved")
                note("locate_reject", slot=slot, why=report.rejected[slot])
                for cells in options:
                    report.weigh(slot, cells.addrs[BEACON], report.rejected[slot])
                continue
        report.cells[slot] = options[0]
        report.rejected.pop(slot, None)
        for row in report.weighed.get(slot, []):
            row["took"] = row["beacon"] == hex(options[0].addrs[BEACON])
    for slot, n in copies.items():
        if ended and slot not in stop_set:
            continue                                     # the live node may be past the stop
        if slot not in report.cells and slot not in report.rejected:
            report.rejected[slot] = (f"no live beacon node for slot {slot} ({n} node(s) named "
                                     f"{BEACON} without their registers nearby: copies)")
    if wanted is not None:
        for slot in wanted - set(report.cells) - set(report.rejected):
            report.rejected[slot] = f"no beacon node for slot {slot}"
    report.scan_s = clock() - started
    for cells in report.cells.values():
        cells.t = time.time()
    return report


def _moving(proc: Readable, options: list[Cells], clock, sleep, wait_s: float) -> list[Cells]:
    first = {id(c): guard(proc, c.addrs[BEACON], BEACON) for c in options}
    deadline = clock() + wait_s
    while clock() < deadline:
        sleep(0.25)
        moved = [c for c in options if guard(proc, c.addrs[BEACON], BEACON) not in (first[id(c)], None)]
        if moved:
            return moved
    return []
