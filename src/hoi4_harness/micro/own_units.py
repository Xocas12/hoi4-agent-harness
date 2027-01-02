"""Where the own divisions stand, from a save no older than the front desk may act on (#639).

The tactical controller names a division by the ``{id, type}`` handle a save writes, and it may
only act on a save at most ``FRESH_HOURS`` (72 game hours; 240 before #733) behind the game: an
older one does not say where the divisions stand now. The world tree's save runs a median 55 game
days behind at speed 5 (#637), because it parses the whole 75 MB save for every page. The
controller needs four things per division (handle, province, organisation, and the state the map
puts that province in), all inside one block of the save: ``countries={ <TAG>={ ... units={
division={ ... } } } }``.

``read_units`` finds that block by its indentation, which the game writes the same way in every
text save (one tab per level), and reads only it: about 0.3 s on a 75 MB 1941 save, most of it
reading the file (docs/front-intent.md, "Divisions from a fresh save").

``Source`` is what the front desk asks: the own divisions of the newest whole save in the saves
folder, when it is fresh. When none is, it asks the game for an autosave through the command
DLL (``CAutosave``, confirmed in the rig: the game writes ``autosave.hoi4`` within about 2 s,
also while paused) at most once every ``ASK_EVERY_S``, and answers None: the intent waits and a
later tick reads the save. A read runs on a worker thread, and no call waits for it longer than
``bound_s`` (the tool server's look bound, ``tools.LOOK_BOUND_S`` where the session has one):
then the call answers None and a later one takes the result.

Nothing here pauses the game or changes its speed; the autosave is the only command it asks for.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..shared_read import read_shared


def _env_number(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value > 0 else default


#: A save more than this many game hours behind the game does not say where the divisions stand.
#: ``HOI4_MICRO_FRESH_HOURS`` overrides it (the bench's micro_live arm, #734).
FRESH_HOURS = int(_env_number("HOI4_MICRO_FRESH_HOURS", 72))
#: A save dated this far after the game.log's hour is another, later game's (world.LOG_LAG_DAYS).
AHEAD_HOURS = 31 * 24
#: A save written in the last SETTLE_S seconds may still be being written: not read yet.
SETTLE_S = 2.0
#: At most one autosave asked for in this many wall seconds (``HOI4_MICRO_ASK_EVERY_S``, #734).
ASK_EVERY_S = _env_number("HOI4_MICRO_ASK_EVERY_S", 60.0)
#: How long one call waits for a read, when the session has no look bound to give.
BOUND_S = 20.0
#: The header is read for the date only (it also holds the player's name, which is never kept).
HEAD_BYTES = 64 * 1024

_DATE = re.compile(rb'(?m)^date="?(\d{3,4}\.\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)"?\r?$')
_ID = re.compile(rb"(?m)^\t\t\t\tid=\{ id=(\d+) type=(\d+) \}")
_LOC = re.compile(rb"(?m)^\t\t\t\tlocation=(\d+)")
_ORG = re.compile(rb"(?m)^\t\t\t\torganisation=(-?[\d.]+)")
_PATH = re.compile(rb"(?m)^\t\t\t\tpath=\{\s*([\d\s]*?)\s*\}")
#: A division that is retreating: it cannot be given orders until it stands (#775).
_RETREAT = re.compile(rb"(?m)^\t\t\t\tretreat=yes\r?$")
#: A division on the rails (a strategic redeployment the game's AI or a player ordered).
_RAILS = re.compile(rb"(?m)^\t\t\t\tstrategic_redeployment=yes\r?$")
#: A land battle in the save's top-level ``combat`` block: its id line, then its province (#731).
_BATTLE = re.compile(rb"\n\tland_combat=\{\r?\n\t\tid=\{[^}\n]*\}\r?\n\t\tlocation=(\d+)")


@dataclass(frozen=True)
class Unit:
    """One own division as the save wrote it: ``key`` is world.Division.key, ``"<id>:<type>"``."""

    key: str
    province: int
    organisation: float | None = None
    #: The last province of the division's ``path``: where it is marching to, None when it stands.
    heading: int | None = None
    #: ``retreat=yes`` in the save: the division is falling back from a lost battle (#775).
    retreating: bool = False
    #: ``strategic_redeployment=yes``: on the rails. Recorded on the order rows only (#775).
    redeploying: bool = False


def save_date(path) -> str | None:
    """The game date of a text save (``1941.9.14.20``), from its header only; None for a binary
    save, a file that cannot be read or one with no date line."""
    try:
        head = read_shared(Path(path), HEAD_BYTES)       # never in the game's way (#1467)
    except OSError:
        return None
    if not head.startswith(b"HOI4txt"):
        return None
    m = _DATE.search(head)
    return m.group(1).decode("ascii") if m else None


def _line(data: bytes, text: bytes, start: int, end: int = -1) -> int:
    """Where the line ``text`` starts (a newline before it, a newline after it), at or after
    ``start`` and before ``end``; -1 when there is none."""
    stop = len(data) if end < 0 else end
    pos = start
    while True:
        at = data.find(text, pos, stop)
        if at < 0:
            return -1
        after = at + len(text)
        if (at == 0 or data[at - 1:at] == b"\n") and data[after:after + 1] in (b"\n", b"\r"):
            return at
        pos = at + 1


def _close(data: bytes, depth: int, start: int, end: int = -1) -> int:
    """Where the block opened at ``start`` on indent ``depth`` closes: the first line after it
    that is ``depth`` tabs and a brace. -1 when the save ends first (it was still being
    written)."""
    return _line(data, b"\t" * depth + b"}", start + 1, end)


def units_of(data: bytes, tag: str) -> list[Unit] | None:
    """The divisions in ``tag``'s ``units`` block of a save's text, None when the save has no such
    block or it is cut short."""
    countries = _line(data, b"countries={", 0)
    if countries < 0:
        return None
    me = _line(data, b"\t" + tag.upper().encode("ascii") + b"={", countries)
    if me < 0:
        return None
    mine_end = _close(data, 1, me)
    if mine_end < 0:
        return None
    units = _line(data, b"\t\tunits={", me, mine_end)
    if units < 0:
        return []                                 # a country with no units block has none
    units_end = _close(data, 2, units, mine_end)
    if units_end < 0:
        return None
    block = data[units:units_end]
    out: list[Unit] = []
    for chunk in re.split(rb"\n\t\t\tdivision=\{\r?\n", block)[1:]:
        # the division's own block ends at its closing brace; the id line is its first field
        end = re.search(rb"\n\t\t\t\}", chunk)
        body = chunk[:end.start()] if end else chunk
        ident, loc = _ID.search(body), _LOC.search(body)
        if ident is None or loc is None:
            continue
        org, path = _ORG.search(body), _PATH.search(body)
        steps = path.group(1).split() if path else []
        out.append(Unit(f"{int(ident.group(1))}:{int(ident.group(2))}", int(loc.group(1)),
                        float(org.group(1)) if org else None, int(steps[-1]) if steps else None,
                        _RETREAT.search(body) is not None, _RAILS.search(body) is not None))
    return out


def read_units(path, tag: str) -> tuple[str | None, list[Unit]] | None:
    """``(date, units)`` of ``tag`` in the save at ``path``, reading only the header and the
    country's units block; None for a binary save or one that is not whole there."""
    try:
        data = read_shared(Path(path))         # never in the game's way (#1467)
    except OSError:
        return None
    if not data.startswith(b"HOI4txt"):
        return None
    m = _DATE.search(data, 0, HEAD_BYTES)
    units = units_of(data, tag)
    if units is None:
        return None
    return (m.group(1).decode("ascii") if m else None), units


def battles_of(data: bytes) -> frozenset[int]:
    """The provinces with a land battle in them, from the save's top-level ``combat`` block (#731):
    the game refuses a strategic redeployment that ends in one. Empty when the save has none."""
    start = _line(data, b"combat={", 0)
    if start < 0:
        return frozenset()
    end = _close(data, 0, start)
    return frozenset(int(m.group(1)) for m in _BATTLE.finditer(data, start, end if end > 0 else len(data)))


def read_picture(path, tag: str) -> tuple[str | None, list[Unit], frozenset[int]] | None:
    """``(date, units, battles)``: :func:`read_units` and the provinces with a land battle in
    them (:func:`battles_of`), from one read of the file. None as for read_units."""
    try:
        data = read_shared(Path(path))         # never in the game's way (#1467)
    except OSError:
        return None
    if not data.startswith(b"HOI4txt"):
        return None
    m = _DATE.search(data, 0, HEAD_BYTES)
    units = units_of(data, tag)
    if units is None:
        return None
    return (m.group(1).decode("ascii") if m else None), units, battles_of(data)


def divisions(units, tag: str, layer=None) -> list:
    """world.Division for each unit, its state from ``layer`` (None without a map)."""
    from ..world import Division

    out = []
    for u in units:
        ident = u.key.partition(":")[0]
        state = layer.state_of(u.province) if layer is not None else None
        out.append(Division(id=ident, country=tag.upper(), template="", province=u.province,
                            state=state, organisation=u.organisation, key=u.key))
    return out


def _hour(date) -> int | None:
    from ..watch import game_hour

    return game_hour(date)


def others_of(data: bytes, tag: str, layer) -> frozenset[int]:
    """#805: the provinces a save shows another country controlling than ``tag``. A player sees
    them on the map and does not order a division into one beyond the line."""
    from . import foe_sight

    tag = tag.upper()
    return frozenset(p for p, who in foe_sight.controllers(data, layer).items() if who != tag)


class Source:
    """``source() -> list[world.Division] | None``: the own divisions of the newest whole save in
    ``saves`` (a folder of ``*.hoi4``), when it is at most ``fresh_hours`` behind ``now()``
    (the game hour). None while there is none: then the game is asked for an autosave
    (``ask()``, at most once every ``ask_every_s``) and a later call reads it. ``why`` says what
    the last call found, for the intent's listing and the decisions log.

    ``layer`` is the map, or a callable returning it, read at each call: a save read before the
    map was loaded still gives states once it is."""

    def __init__(self, saves: Path, tag: str, *, now: Callable[[], int | None], layer=None,
                 ask: Callable[[], object] | None = None, bound_s: float | None = None,
                 fresh_hours: int = FRESH_HOURS, ask_every_s: float = ASK_EVERY_S,
                 settle_s: float = SETTLE_S, wall: Callable[[], float] = time.time,
                 clock: Callable[[], float] = time.monotonic,
                 read: Callable = read_picture, log: Callable[[str], None] | None = None):
        self.saves, self.tag = Path(saves), tag.upper()
        self.now, self._layer, self.ask = now, layer, ask
        if bound_s is None:
            try:
                from .. import tools

                bound_s = float(getattr(tools, "LOOK_BOUND_S", BOUND_S))
            except Exception:  # noqa: BLE001 - the tools module is a help here, not a need
                bound_s = BOUND_S
        self.bound_s = float(bound_s)
        self.fresh_hours, self.ask_every_s, self.settle_s = fresh_hours, ask_every_s, settle_s
        self.wall, self.clock, self.read = wall, clock, read
        self.log = log or (lambda text: None)
        self.why = "no save read yet"
        #: (path, mtime_ns, size), date and units of the last save read
        self._have: tuple | None = None
        self._date: str | None = None
        self._units: list[Unit] = []
        #: provinces with a land battle in the last save read (#731); read by tactical.plan
        self.battles: frozenset[int] = frozenset()
        #: division key -> the province it is marching to, in the last save read (the hold)
        self.headings: dict[str, int] = {}
        #: the divisions the same save shows retreating (#775)
        self.retreating: frozenset[str] = frozenset()
        self.redeploying: frozenset[str] = frozenset()
        #: the provinces the same save shows another country controlling (#805): no unit order
        #: is sent into one (tactical.target_of)
        self.others: frozenset[int] = frozenset()
        self._asked_at: float | None = None
        #: how the last ask went: "asked" or the reason it could not be
        self.asked = ""
        self._worker: tuple[threading.Thread, tuple, dict] | None = None
        self._lock = threading.Lock()
        #: wall seconds the last finished read took (the measurement #639 asks for)
        self.read_s: float | None = None

    @property
    def layer(self):
        return self._layer() if callable(self._layer) else self._layer

    @property
    def date(self) -> str | None:
        return self._date

    def _fresh(self, date, hour) -> bool:
        saved = _hour(date)
        if saved is None or hour is None:
            return False
        return -AHEAD_HOURS <= hour - saved <= self.fresh_hours

    def _newest(self) -> tuple | None:
        """``(path, mtime_ns, size)`` of the newest save written at least ``settle_s`` ago."""
        found = None
        try:
            entries = list(self.saves.glob("*.hoi4"))
        except OSError:
            return None
        limit = self.wall() - self.settle_s
        for p in entries:
            if p.stem.lower().endswith("_temp"):
                continue                   # still being written: never held open (#1467)
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_mtime > limit:
                continue
            if found is None or st.st_mtime_ns > found[1]:
                found = (p, st.st_mtime_ns, st.st_size)
        return found

    def _ask(self, why: str) -> None:
        now = self.clock()
        if self._asked_at is not None and now - self._asked_at < self.ask_every_s:
            self.why = f"{why}; a save was asked for {now - self._asked_at:.0f} s ago"
            return
        if self.ask is None:
            self.asked = "this session cannot ask the game for a save"
            self.why = f"{why}; {self.asked}"
            return
        self._asked_at = now
        try:
            self.ask()
            self.asked = "asked"
            self.why = f"{why}; asked the game for an autosave"
            self.log(f"micro {self.tag}: {self.why}")
        except Exception as exc:  # noqa: BLE001 - a refused ask is a reason, never a crash
            self.asked = f"{type(exc).__name__}: {exc}"
            self.why = f"{why}; the game could not be asked for a save ({self.asked})"

    def _start(self, key: tuple) -> None:
        box: dict = {}

        def run() -> None:
            started = self.clock()
            try:
                box["got"] = self.read(key[0], self.tag)
            except Exception as exc:  # noqa: BLE001 - reported by the caller
                box["error"] = f"{type(exc).__name__}: {exc}"
            box["s"] = self.clock() - started
            self._publish_sight(key[0], box.get("got"), box)

        thread = threading.Thread(target=run, daemon=True, name=f"own-units-{self.tag}")
        self._worker = (thread, key, box)
        thread.start()

    def _publish_sight(self, path, got, box: dict | None = None) -> None:
        """#840: the enemy divisions a player sees, from the same save, for the live readers.
        #805: with ``box``, also the provinces another country controls, into ``box["others"]``."""
        layer = self.layer
        if not got or layer is None or not hasattr(layer, "neighbours"):
            return
        try:
            from . import foe_sight

            data = read_shared(Path(path))
        except OSError as exc:
            self.log(f"micro {self.tag}: the save could not be read again ({exc})")
            return
        if box is not None:
            try:
                box["others"] = others_of(data, self.tag, layer)
            except Exception as exc:  # noqa: BLE001 - without it orders go out as before
                self.log(f"micro {self.tag}: the province control reading failed "
                         f"({type(exc).__name__}: {exc})")
        try:
            foe_sight.publish(foe_sight.read(data, self.tag, layer, _hour(got[0])))
        except Exception as exc:  # noqa: BLE001 - the gate is a help; a failed reading is logged
            self.log(f"micro {self.tag}: the fog-of-war reading failed ({type(exc).__name__}: {exc})")

    def _collect(self, wait_s: float) -> None:
        if self._worker is None:
            return
        thread, key, box = self._worker
        thread.join(max(0.0, wait_s))
        if thread.is_alive():
            self.why = (f"still reading {key[0].name} after {self.bound_s:g} s; a later call "
                        "takes it")
            return
        self._worker = None
        self.read_s = box.get("s")
        got = box.get("got")
        if got is None:
            self.why = (f"{key[0].name} could not be read for {self.tag}'s units "
                        f"({box.get('error') or 'a binary save, or not whole yet'})")
            return
        try:
            st = key[0].stat()
            if (st.st_mtime_ns, st.st_size) != key[1:]:
                self.why = f"{key[0].name} changed while it was read; a later call reads it again"
                return
        except OSError:
            return
        self._have, (self._date, self._units) = key, tuple(got[:2])
        self.battles = frozenset(got[2]) if len(got) > 2 else frozenset()
        self.headings = {u.key: u.heading for u in self._units if getattr(u, "heading", None)}
        self.retreating = frozenset(u.key for u in self._units if getattr(u, "retreating", False))
        self.redeploying = frozenset(u.key for u in self._units if getattr(u, "redeploying", False))
        self.others = frozenset(box.get("others") or ())

    def __call__(self) -> list | None:
        with self._lock:
            started = self.clock()
            hour = self.now()
            if hour is None:
                self.why = "the game hour is not known, so no save can be judged fresh"
                return None
            self._collect(self.bound_s)
            newest = self._newest()
            if newest is not None and newest != self._have and self._worker is None:
                date = save_date(newest[0])
                if self._fresh(date, hour):
                    self._start(newest)
                    self._collect(self.bound_s - (self.clock() - started))
            if self._have is not None and self._fresh(self._date, hour):
                self.why = f"the save of {self._date} ({self._have[0].name})"
                return divisions(self._units, self.tag, self.layer)
            if self._worker is not None:
                return None
            behind = ""
            if self._date is not None and _hour(self._date) is not None:
                behind = f" (the newest read is of {self._date})"
            self._ask(f"no save within {self.fresh_hours} game hours of the game{behind}")
            return None
