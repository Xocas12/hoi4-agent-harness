"""Live sight by memory read (#574): engine objects of the running game, read and never written.

The third route of docs/live-sight.md. Script cannot see a battle, a division's supply, an
operation's days or the exact political power; the save has them minutes to a game month late.
The engine has them now, in objects this module finds two ways:

* **from a root**: a global of the executable (the game state) and pointers followed from it
  (the country table by tag index, a country's operation list and timed decisions);
* **by class**: every live object of a class starts with the address of its vtable, which is the
  image's load address plus the RVA cmdmap reads from the MSVC run-time type information. One
  pass over private read-write memory at 8-byte alignment finds them (:func:`scan_instances`).

Field offsets are data (``data/mem_offsets.json``), each with how it was derived from the
executable and a status. **Only a field whose status is ``confirmed`` is ever read into an
answer**: confirmed means the calibration (memcal.py, ``scripts/memcal.py``) saw it agree with a
save written at the same paused moment, on this build (the table's PE timestamp must be the
running image's). As committed nothing is confirmed, so every look falls back to the save and
no memory is scanned.

Read-only by construction: :class:`ReadOnly` keeps the process's ``read`` and ``regions`` and
nothing else, so no code here can reach a write; pointers are followed only when they look like
user-space addresses and the read comes back whole; a list whose entry does not start with its
class's vtable is dropped whole; a scanned object is checked for its vtable again at read time.

The views answer about the model's own country only (its top bar, operations, missions, projects
and divisions, and the battles it is a side of): what its own screens show a person.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from . import cmdmap

DATA = Path(__file__).resolve().parent / "data" / "mem_offsets.json"
#: A table to use instead of the packaged one (the rig's, freshly calibrated).
ENV_TABLE = "HOI4_MEM_OFFSETS"
#: ``0`` turns the route off whatever the table says.
ENV_SWITCH = "HOI4_MEMSIGHT"
CONFIRMED = "confirmed"
STATUSES = ("unknown", "unconfirmed", "candidate", CONFIRMED, "refuted")
#: struct format and divisor per numeric type. fixed32 and fixed64 are the engine's fixed point
#: (three and five decimals: what the save prints).
NUMERIC = {"u8": ("<B", 1), "i32": ("<i", 1), "u32": ("<I", 1), "i64": ("<q", 1), "f32": ("<f", 1),
           "f64": ("<d", 1), "fixed32": ("<i", 1000), "fixed64": ("<q", 100000)}
TYPES = (*NUMERIC, "ptr", "tag", "country_ptr", "char4", "str", "array", "vector")
LOW, HIGH = 0x10000, 0x7FFFFFFFFFFF
#: The most entries a list may claim; more is a misread, not a list.
MAX_LIST = 8192
MAX_TEXT = 256
CHUNK = 4 << 20
#: A scanned list of objects older than this is refreshed in the background when asked for.
RESCAN_S = 60.0
#: A scanned list older than this is not shown at all (objects come and go): the look waits for
#: the new scan.
STALE_S = 300.0


def hexint(value) -> int:
    return int(value, 16) if isinstance(value, str) else int(value)


def path_of(fd: dict | None) -> tuple[int, ...] | None:
    """A field's ``at`` as numbers: every offset but the last is a pointer to follow."""
    at = (fd or {}).get("at")
    return tuple(hexint(x) for x in at) if at else None


def is_confirmed(fd: dict | None) -> bool:
    return bool(fd) and fd.get("status") == CONFIRMED and bool(fd.get("type")) and path_of(fd) is not None


def playset_key(tags: Iterable[str] | None) -> str | None:
    """A short hash of a playset's tags (the dynamic D01..D99 left out): the country order a
    calibration stored is only used for the same set."""
    tags = sorted({str(t).upper() for t in (tags or ())} - {f"D{n:02d}" for n in range(100)})
    return hashlib.sha1(",".join(tags).encode()).hexdigest()[:12] if tags else None


class Table:
    """``mem_offsets.json``: the document itself, with the few lookups the reader needs."""

    def __init__(self, doc: dict, path: Path | None = None):
        self.doc, self.path = doc, path
        self.mtime: float | None = None

    @classmethod
    def load(cls, path: Path | str | None = None) -> Table:
        """The table at ``path``, else the one ``HOI4_MEM_OFFSETS`` names, else the packaged one.
        A named file that does not exist yet (the rig's, before its first calibration) gives the
        packaged table, with ``path`` still the named file: :meth:`changed` sees it appear."""
        path = Path(path or os.environ.get(ENV_TABLE) or DATA)
        source = path if path.is_file() else DATA
        table = cls(json.loads(source.read_text(encoding="utf-8")), path)
        table.mtime = cls._mtime(path)
        return table

    @staticmethod
    def _mtime(path: Path | None) -> float | None:
        try:
            return None if path is None else path.stat().st_mtime
        except OSError:
            return None

    def changed(self) -> bool:
        """Was the table's file written (or made) since it was loaded? A calibration did that."""
        return self.path is not None and self._mtime(self.path) != self.mtime

    def save(self, path: Path | str | None = None) -> Path:
        path = Path(path or self.path or DATA)
        part = path.with_name(path.name + ".part")
        part.write_text(json.dumps(self.doc, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(part, path)                   # a reader never sees half a table
        return path

    @property
    def timestamp(self) -> int | None:
        return (self.doc.get("image") or {}).get("pe_timestamp")

    @property
    def classes(self) -> dict:
        return self.doc.get("classes") or {}

    def klass(self, name: str) -> dict:
        return self.classes.get(name) or {}

    def field(self, cls: str, name: str) -> dict | None:
        return (self.klass(cls).get("fields") or {}).get(name)

    def vtable_rva(self, cls: str) -> int | None:
        rva = self.klass(cls).get("vtable_rva")
        return None if rva is None else hexint(rva)

    def span(self, cls: str) -> int:
        return hexint(self.klass(cls).get("span") or 0x200)

    def root(self, name: str) -> dict | None:
        return (self.doc.get("roots") or {}).get(name)

    def any_confirmed(self) -> bool:
        return any(is_confirmed(fd) for c in self.classes.values() for fd in (c.get("fields") or {}).values())

    def order(self, playset: str | None) -> list[str] | None:
        """The country order a calibration stored, for the same playset only."""
        row = (self.doc.get("image") or {}).get("tag_order") or {}
        if playset and row.get("playset") == playset and row.get("tags"):
            return list(row["tags"])
        return None


class ReadOnly:
    """A process's ``read`` and ``regions``, and nothing that writes."""

    def __init__(self, mem):
        self._read, self._regions = mem.read, mem.regions
        self._bases = (lambda: image_bases(mem))
        self.pid = getattr(mem, "pid", 0)

    def read(self, address: int, size: int) -> bytes:
        return self._read(address, size)

    def regions(self) -> list[tuple[int, int]]:
        return self._regions()

    def image_bases(self) -> list[int]:
        return self._bases()


def image_bases(mem) -> list[int]:
    """Where images are loaded in the process, lowest first. A fake names its own
    (``image_bases()``); a WinProcess is asked with VirtualQueryEx (Type == MEM_IMAGE), which
    reads nothing. Elsewhere: none (the RTTI this route uses is the Windows build's)."""
    own = getattr(mem, "image_bases", None)
    if callable(own):
        return list(own())
    k, h = getattr(mem, "_k", None), getattr(mem, "_h", None)
    if k is None or not h:
        return []
    import ctypes

    class MBI(ctypes.Structure):
        _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                    ("AllocationProtect", ctypes.c_ulong), ("PartitionId", ctypes.c_ushort),
                    ("RegionSize", ctypes.c_size_t), ("State", ctypes.c_ulong),
                    ("Protect", ctypes.c_ulong), ("Type", ctypes.c_ulong)]

    out: list[int] = []
    address = 0
    mbi = MBI()
    while address < 0x7FFFFFFF0000:
        if not k.VirtualQueryEx(h, ctypes.c_void_p(address), ctypes.byref(mbi), ctypes.sizeof(mbi)):
            break
        base = int(mbi.AllocationBase or 0)
        if mbi.State == 0x1000 and mbi.Type == 0x1000000 and base and base not in out:
            out.append(base)
        address = int(mbi.BaseAddress or 0) + (mbi.RegionSize or 0x1000)
    return out


def find_base(mem, timestamp: int | None) -> int | None:
    """The load address of the image whose PE timestamp is ``timestamp``; None when none is."""
    if timestamp is None:
        return None
    for base in image_bases(mem):
        if cmdmap.loaded_timestamp(mem.read(base, 0x400)) == timestamp:
            return base
    return None


def scan_instances(mem, targets: dict[int, str], *, chunk: int = CHUNK,
                   stop: Callable[[], bool] | None = None,
                   pause: Callable[[], None] | None = None) -> dict[str, list[int]]:
    """Every 8-byte-aligned address in the process's private read-write memory that holds one of
    ``targets`` (vtable address -> class name): the live objects of those classes, and whatever
    freed block still starts with the pointer (the reader checks again; the calibration counts
    them against the save). ``pause`` runs between chunks, ``stop`` ends the pass early."""
    out: dict[str, list[int]] = {name: [] for name in targets.values()}
    pats = [(struct.pack("<Q", addr), name) for addr, name in targets.items()]
    if not pats:
        return out
    chunk -= chunk % 8
    for base, size in mem.regions():
        off = 0
        while off < size:
            if stop is not None and stop():
                return out
            n = min(chunk, size - off)
            data = mem.read(base + off, n)
            for pat, name in pats:
                i = data.find(pat)
                while i >= 0:
                    if (base + off + i) % 8 == 0:
                        out[name].append(base + off + i)
                    i = data.find(pat, i + 1)
            # A page given back since regions() comes back as a short read: what was read has
            # been searched; go on after the page that could not be.
            off += n if len(data) >= n else (len(data) // 0x1000 + 1) * 0x1000
            if pause is not None:
                pause()
    return out


class Reader:
    """Objects and fields of one attached process. ``strict`` (the look) reads only confirmed
    fields and roots; the calibration reads any field that has an offset."""

    def __init__(self, mem, table: Table, base: int, *, order: list[str] | None = None,
                 strict: bool = True):
        self.mem, self.table, self.base, self.strict = mem, table, base, strict
        self.order = list(order) if order else None
        #: The tag index of the save's first country (1: index 0 is "no country").
        self.index_base = int((table.field("game_state", "countries") or {}).get("index_base", 1))
        self._map: dict[str, int] | None = None
        self._by_addr: dict[int, str] = {}

    # --- bytes ------------------------------------------------------------------------------

    def raw(self, address: int, size: int) -> bytes | None:
        if not LOW <= address <= HIGH:
            return None
        data = self.mem.read(address, size)
        return data if len(data) == size else None

    def q(self, address: int) -> int | None:
        data = self.raw(address, 8)
        return None if data is None else struct.unpack("<Q", data)[0]

    def ptr(self, address: int) -> int | None:
        value = self.q(address)
        return value if value is not None and LOW <= value <= HIGH else None

    # --- classes ----------------------------------------------------------------------------

    def vtable(self, cls: str) -> int | None:
        rva = self.table.vtable_rva(cls)
        return None if rva is None else self.base + rva

    def is_a(self, address: int | None, cls: str) -> bool:
        want = self.vtable(cls)
        return bool(address) and want is not None and self.q(address) == want

    def usable(self, fd: dict | None) -> bool:
        if not fd or path_of(fd) is None or not fd.get("type"):
            return False
        return is_confirmed(fd) if self.strict else True

    # --- values -----------------------------------------------------------------------------

    def resolve(self, address: int, at: tuple[int, ...]) -> int | None:
        for off in at[:-1]:
            nxt = self.ptr(address + off)
            if nxt is None:
                return None
            address = nxt
        return address + at[-1]

    def pointers(self, data_at: int, count: int, of: str | None) -> list[int] | None:
        """``count`` pointers at ``data_at``. With a class that has a vtable, an entry that is
        neither null nor an object of it makes the whole list a misread (None)."""
        if count == 0:
            return []
        if not 0 < count <= MAX_LIST:
            return None
        data = self.raw(data_at, 8 * count)
        if data is None:
            return None
        out = [p for (p,) in struct.iter_unpack("<Q", data)]
        if of and self.vtable(of) is not None:
            for p in out:
                if p and not self.is_a(p, of):
                    return None
        return out

    def decode(self, address: int, typ: str, of: str | None = None):
        if typ in NUMERIC:
            fmt, div = NUMERIC[typ]
            data = self.raw(address, struct.calcsize(fmt))
            if data is None:
                return None
            value = struct.unpack(fmt, data)[0]
            return value / div if div != 1 else value
        if typ == "ptr":
            return self.ptr(address)
        if typ == "tag":
            data = self.raw(address, 4)
            n = None if data is None else struct.unpack("<i", data)[0]
            return self.tag_at(n)
        if typ == "country_ptr":
            p = self.ptr(address)
            self.country_map()
            return self._by_addr.get(p) if p else None
        if typ == "char4":
            data = self.raw(address, 4)
            if data is None or data[3] != 0:
                return None
            text = data[:3].decode("latin-1")
            return text if text.isascii() and text.isalnum() and text == text.upper() else None
        if typ == "str":
            head = self.raw(address, 32)
            if head is None:
                return None
            size, cap = struct.unpack_from("<QQ", head, 16)
            if size > MAX_TEXT or cap < size or cap < 15:
                return None
            body = head[:size] if cap == 15 else self.raw(struct.unpack_from("<Q", head)[0], size)
            if body is None:
                return None
            try:
                text = body.decode("utf-8")
            except UnicodeDecodeError:
                return None
            return text if text.isprintable() else None
        if typ == "array":                       # the engine's array: data, capacity, count at +0xc
            head = self.raw(address, 16)
            if head is None:
                return None
            data_at, count = struct.unpack_from("<Q", head)[0], struct.unpack_from("<i", head, 12)[0]
            return [] if count == 0 else self.pointers(data_at, count, of)
        if typ == "vector":                      # std::vector<T*>: begin, end
            head = self.raw(address, 16)
            if head is None:
                return None
            begin, end = struct.unpack("<QQ", head)
            if end < begin or (end - begin) % 8:
                return None
            return [] if end == begin else self.pointers(begin, (end - begin) // 8, of)
        return None

    def value(self, address: int | None, cls: str, name: str):
        fd = self.table.field(cls, name)
        if not address or not self.usable(fd):
            return None
        at = self.resolve(address, path_of(fd))
        return None if at is None else self.decode(at, fd["type"], fd.get("of"))

    # --- roots and countries ----------------------------------------------------------------

    def tag_at(self, index: int | None) -> str | None:
        """The tag with this tag index, by the country order (None without one)."""
        i = None if index is None else index - self.index_base
        return self.order[i] if self.order and i is not None and 0 <= i < len(self.order) else None

    def root(self, name: str = "game_state") -> int | None:
        rd = self.table.root(name)
        if not rd or rd.get("rva") is None or (self.strict and rd.get("status") != CONFIRMED):
            return None
        p = self.ptr(self.base + hexint(rd["rva"]))
        cls = rd.get("class")
        if p is None or (cls and self.vtable(cls) is not None and not self.is_a(p, cls)):
            return None
        return p

    def countries(self) -> list[int] | None:
        """The country table by tag index (0 where there is none), or None when unreadable."""
        return self.value(self.root(), "game_state", "countries")

    def country_map(self, refresh: bool = False) -> dict[str, int]:
        """tag -> address. By the tag text in each object when that field is usable, else by the
        country order the table was calibrated with (the same playset only)."""
        if self._map is not None and not refresh:
            return self._map
        out: dict[str, int] = {}
        table = self.countries() or []
        by_text = self.usable(self.table.field("country", "tag_text"))
        for i, p in enumerate(table):
            if not p:
                continue
            if by_text:
                tag = self.value(p, "country", "tag_text")
            else:
                tag = self.tag_at(i)
            if isinstance(tag, str) and tag not in out:
                out[tag] = p
        self._map, self._by_addr = out, {p: t for t, p in out.items()}
        return out

    def country(self, tag: str) -> int | None:
        p = self.country_map().get(str(tag).upper())
        if p and not self.is_a(p, "country"):
            p = self.country_map(refresh=True).get(str(tag).upper())
        return p if p and self.is_a(p, "country") else None


# --- the views ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class View:
    """One screen's memory answer: the class, the fields shown, the ones it is nothing without
    (``need``), the field that names the object's country (``owner``) or its two sides."""
    cls: str
    fields: tuple[str, ...]
    need: tuple[str, ...] = ()
    owner: str | None = None
    sides: tuple[str, ...] = ()
    what: str = ""
    note: str = ""


VIEWS: dict[str, View] = {
    "top": View("country", ("political_power", "command_power", "fuel", "fuel_capacity", "convoys"),
                what="the top bar's exact numbers"),
    "operations": View("operation", ("id", "duration_days", "target", "state"), what="operations"),
    "missions": View("timed_decision", ("name", "days_left", "state"), need=("days_left",),
                     what="mission and timed-decision timers"),
    "battles": View("land_combat", ("id", "province", "duration_hours", "attacker", "defender",
                                    "phase", "progress"), need=("province", "attacker", "defender"),
                    sides=("attacker", "defender"), what="land battles",
                    note="battles where this country leads a side; one it only takes part in under "
                         "another country's lead is not listed here (the save screen has it)"),
    "supply": View("unit", ("id", "province", "supply_ratio", "organisation"), need=("supply_ratio",),
                   owner="owner", what="division supply"),
    "projects": View("project", ("id", "progress", "phase_progress"), need=("progress",),
                     what="special projects"),
}


class MemSight:
    """The memory route of one game process: attach, keep the scanned lists, answer views.

    ``state``: ``off`` (switched off), ``unconfirmed`` (the table has nothing confirmed: nothing
    is opened or scanned), ``new``, ``ready``, ``failed``; ``why`` says it in words."""

    def __init__(self, mem, table: Table | None = None, *, clock: Callable[[], float] = time.time,
                 threaded: bool = True, playset: str | None = None,
                 log: Callable[[str], None] | None = None):
        self.table = table if table is not None else Table.load()
        self.mem = ReadOnly(mem)
        self.clock, self.threaded, self.playset, self.log = clock, threaded, playset, log
        self.reader: Reader | None = None
        self.state, self.why = "new", "not started"
        self.found: dict[str, list[int]] = {}
        #: When the pass that made ``found`` began (its objects are at least that old).
        self.scanned_at: float | None = None
        self.scan_started: float | None = None
        self.scan_error: str | None = None
        self.scans = 0
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    # --- attaching --------------------------------------------------------------------------

    def start(self) -> MemSight:
        """Attach once. Cheap: a walk of the image list and one 1 KB read. The scan, when a
        confirmed class needs one, runs in its own thread."""
        if self.state != "new":
            return self
        if os.environ.get(ENV_SWITCH, "").strip() == "0":
            self.state, self.why = "off", f"switched off ({ENV_SWITCH}=0)"
        elif not self.table.any_confirmed():
            self.state = "unconfirmed"
            self.why = ("no memory offset is confirmed for this build yet (the calibration of "
                        "rehearsal 10, scripts/memcal.py, confirms them against a save)")
        else:
            error = None
            try:
                base = find_base(self.mem, self.table.timestamp)
            except Exception as exc:  # noqa: BLE001 - a failed attach is a reason, never a crash
                base, error = None, f"the game's images could not be listed: {type(exc).__name__}: {exc}"
            if base is None:
                self.state = "failed"
                self.why = error or (
                    f"the offset table is for the hoi4.exe with PE timestamp {self.table.timestamp} "
                    "and no image loaded in the game has it (another build): run the calibration "
                    "again for this build")
            else:
                self.reader = Reader(self.mem, self.table, base, order=self.table.order(self.playset))
                self.state, self.why = "ready", "attached"
                self._rescan()
        if self.log is not None:
            self.log(f"memory sight: {self.state} ({self.why})")
        return self

    # --- scanned lists ----------------------------------------------------------------------

    def _route(self, cls: str) -> dict:
        row = self.table.klass(cls).get("instances") or {}
        return row if row.get("status") == CONFIRMED else {}

    def scan_classes(self) -> list[str]:
        """The classes a pass must look for, given what is confirmed: a view's own class when its
        list comes from the scan, or the object that holds its list."""
        out: list[str] = []
        for view in VIEWS.values():
            route = self._route(view.cls)
            want = view.cls if route.get("route") == "scan" else route.get("holder")
            if want and want != "game_state" and want not in out and self.table.vtable_rva(want) is not None:
                out.append(want)
        return out

    def _rescan(self) -> None:
        classes = self.scan_classes()
        if not classes or self.reader is None:
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self.scan_started = self.clock()
            if not self.threaded:
                self._scan(classes)
                return
            self._thread = threading.Thread(target=self._scan, args=(classes,), daemon=True,
                                            name="memsight-scan")
            self._thread.start()

    def _scan(self, classes: list[str]) -> None:
        reader, began = self.reader, self.scan_started
        targets = {reader.vtable(c): c for c in classes}
        try:
            found = scan_instances(self.mem, targets,
                                   pause=(lambda: time.sleep(0)) if self.threaded else None)
        except Exception as exc:  # noqa: BLE001 - said on the next look, which starts another pass
            self.scan_error = f"{type(exc).__name__}: {exc}"
            if self.log is not None:
                self.log(f"memory sight: scan failed: {self.scan_error}")
            return
        self.found, self.scanned_at, self.scan_error = found, began, None
        self.scans += 1

    # --- answering --------------------------------------------------------------------------

    def _objects(self, view: View, tag: str) -> tuple[list[int] | None, str | None, float | None]:
        """``(addresses, why not, when the list was made)``; the time is None for a list read now."""
        r = self.reader
        kl = self.table.klass(view.cls)
        if view.cls == "country":
            p = r.country(tag)
            return ([p], None, None) if p else \
                (None, f"{tag} was not found in the game's country table", None)
        if kl.get("locate") == "member":
            pcls, pfield = kl["parent"]
            if not r.usable(self.table.field(pcls, pfield)):
                return None, f"the list of {view.what} ({pcls}.{pfield}) is not confirmed", None
            owner = r.country(tag)
            if not owner:
                return None, f"{tag} was not found in the game's country table", None
            got = r.value(owner, pcls, pfield)
            if got is None:
                return None, f"the list of {view.what} did not read as a list of {view.cls} objects", None
            return [p for p in got if p], None, None
        route = self._route(view.cls)
        if not route:
            return None, f"how to list {view.what} in memory is not confirmed", None
        if route.get("route") == "holder":
            hcls, hfield = route["holder"], route["field"]
            holders = [r.root()] if hcls == "game_state" else [p for p in self.found.get(hcls, ())
                                                               if r.is_a(p, hcls)]
            if hcls != "game_state" and self.scanned_at is None:
                return None, self._scanning(), None
            if len(holders) != 1 or not holders[0]:
                return None, f"expected one {hcls} object, found {len(holders)}", None
            got = r.value(holders[0], hcls, hfield)
            if got is None:
                return None, f"the list of {view.what} did not read as a list of {view.cls} objects", None
            return [p for p in got if p], None, None
        if self.scanned_at is None:
            return None, self._scanning(), None
        listed = self.scanned_at
        if self.clock() - listed > RESCAN_S:
            self._rescan()
        if self.clock() - self.scanned_at > STALE_S:
            age = self.clock() - self.scanned_at
            return None, (f"the scanned list of {view.what} is {age:.0f} s old; a new scan has "
                          "started, ask again shortly"), None
        listed = self.scanned_at
        return [p for p in self.found.get(view.cls, ()) if r.is_a(p, view.cls)], None, listed

    def _scanning(self) -> str:
        if self.scan_error is not None and not (self._thread is not None and self._thread.is_alive()):
            error, self.scan_error = self.scan_error, None
            self._rescan()                       # a failed pass is tried again by the look that meets it
            return f"the memory scan failed ({error}); another has started, ask again shortly"
        ago = self.clock() - self.scan_started if self.scan_started is not None else 0.0
        return f"the first memory scan is still running (started {ago:.0f} s ago); ask again shortly"

    def view(self, key: str, tag: str) -> dict:
        """``{"ok": True, "rows": [...], "fields", "not_confirmed", "read_at", "listed_at"}`` or
        ``{"ok": False, "why"}``. Only confirmed fields are in a row."""
        view = VIEWS.get(key)
        if view is None:
            return {"ok": False, "why": f"no memory view {key!r}"}
        if self.table.changed():
            # The calibration wrote the table while this session ran: take it up without a restart
            # (a field it refuted must stop being read at once).
            self.table = Table.load(self.table.path)
            self.reader, self.found, self.scanned_at = None, {}, None
            self.state, self.why = "new", "the offset table changed"
        self.start()
        if self.state != "ready" or self.reader is None:
            return {"ok": False, "why": self.why}
        r, tag = self.reader, str(tag).upper()
        have = [n for n in view.fields if r.usable(self.table.field(view.cls, n))]
        rest = [n for n in view.fields if n not in have]
        lacking = [n for n in view.need if n not in have]
        if not have or lacking:
            return {"ok": False, "not_confirmed": rest,
                    "why": f"the memory offsets for {view.what} are not confirmed for this build "
                           f"(still unconfirmed: {', '.join(lacking or rest)})"}
        if view.owner and not r.usable(self.table.field(view.cls, view.owner)):
            return {"ok": False, "not_confirmed": [*rest, view.owner],
                    "why": f"which country each of the {view.what} belongs to is not confirmed"}
        try:
            if view.owner and not r.country(tag):
                return {"ok": False, "not_confirmed": rest,
                        "why": f"{tag} was not found in the game's country table"}
            objects, why, listed = self._objects(view, tag)
            if objects is None:
                return {"ok": False, "why": why, "not_confirmed": rest}
            rows = []
            for p in objects:
                owner = r.value(p, view.cls, view.owner) if view.owner else tag
                if owner is None:                # whose it is could not be read: not "not ours"
                    return {"ok": False, "not_confirmed": rest,
                            "why": f"the country of one of the {view.what} could not be read; ask again"}
                if owner != tag:
                    continue
                row = {n: r.value(p, view.cls, n) for n in have}
                if any(row[n] is None for n in have):
                    return {"ok": False, "not_confirmed": rest,
                            "why": f"an object of the {view.what} could not be read whole (it changed "
                                   "under the read); ask again"}
                if view.sides and tag not in (row.get(s) for s in view.sides):
                    continue
                rows.append({k: (round(v, 5) if isinstance(v, float) else v) for k, v in row.items()})
        except Exception as exc:  # noqa: BLE001 - a look never fails on a read
            return {"ok": False, "why": f"memory read failed: {type(exc).__name__}: {exc}"}
        return {"ok": True, "rows": rows, "fields": have, "not_confirmed": rest, "note": view.note,
                "read_at": self.clock(), "listed_at": listed}

    def status(self) -> dict:
        return {"state": self.state, "why": self.why, "scans": self.scans,
                "scan_age_s": None if self.scanned_at is None else round(self.clock() - self.scanned_at, 1)}


# --- the status table of docs/live-sight.md ---------------------------------------------------


def status_rows(table: Table | None = None) -> list[tuple[str, str, str, str, str]]:
    """``(object, field, offset, status, how it is known)`` for every field of the table."""
    table = table if table is not None else Table.load(DATA)
    out = []
    for name, rd in (table.doc.get("roots") or {}).items():
        out.append((f"root {name}", "-", f"image+{rd.get('rva')}", rd.get("status", "unknown"),
                    f"{rd.get('confidence', '-')}: {rd.get('derived', '')}"))
    for cname, kl in table.classes.items():
        for fname, fd in (kl.get("fields") or {}).items():
            at = fd.get("at")
            where = " -> ".join(at) + f" ({fd.get('type')})" if at else "-"
            how = fd.get("derived", "")
            if fd.get("confidence"):
                how = f"{fd['confidence']}: {how}"
            out.append((f"{cname} ({cmdmap.plain(kl['rtti']) if kl.get('rtti') else '-'})", fname, where,
                        fd.get("status", "unknown"), how))
    return out


def status_markdown(table: Table | None = None) -> str:
    rows = ["| Object | Field | Offset | Status | Derived |", "|---|---|---|---|---|"]
    rows += [f"| {o} | {f} | {w} | {s} | {h.replace('|', '/')} |" for o, f, w, s, h in status_rows(table)]
    return "\n".join(rows)


def for_session(session, *, tags: Iterable[str] | None = None,
                log: Callable[[str], None] | None = None) -> MemSight | None:
    """The MemSight of a live session's game process (one per session, made on first use)."""
    if session is None:
        return None
    sight = getattr(session, "_memsight", None)
    if sight is None:
        mem = getattr(session, "mem", None) or getattr(getattr(session, "locator", None), "mem", None)
        if mem is None:
            return None
        sight = MemSight(mem, playset=playset_key(tags), log=log)
        session._memsight = sight
    return sight
