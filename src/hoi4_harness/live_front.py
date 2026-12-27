"""The live front tier: the harness country's top bar, wars and front, and the whole political and
control map, from the mod's daily lines in game.log, about one game day old.

The save the world picture comes from is written once a game month at best (live 12-16 it was 17
days behind). The mod's lines are written as the game runs:

* ``state`` / ``army`` / ``war`` / ``div`` / ``divend`` (llm_bridge_telemetry.txt,
  llm_bridge_divisions.txt): the harness country's own numbers, its wars and the states on its
  front, every telemetry tick. Lines of other harness countries are left alone.
* ``ctl`` (on_state_control_changed): one line per state changing controller anywhere in the
  world. ``ctl|state=<id>|to=<new>|from=<old>|owner=<owner>``.
* ``ownbegin`` / ``own`` ... / ``ownend|n=`` (llm_bridge_live.txt): every state's owner and
  controller after a load, a peace conference, an annexation, a civil war's end or a release. A
  sweep replaces the map only when the number of ``own`` lines equals n, the rule logtail keeps
  for a ``div`` run and its ``divend``.

The map starts from the newest save (``seed``); live changes stamped at or after the save's own
stamp (year, month, day, hour: an autosave is written at hour 1, so a flip at hour 12 of the same
day is after it) are laid on top, and a complete sweep at or after the save replaces it. A reload
(the log going back in time, the rule of ``baked.reload_point``) drops what the abandoned timeline
did after the reload. A reload to before the save (or a new game.log) makes the save a picture of
the abandoned timeline: until the log catches up with the save's stamp (or a new save is read),
the map is the newest sweep printed after the reload, or failing one the save with every change
since the reload laid on top. Whether ``on_startup`` prints a sweep after a load is not yet seen
live (llm_bridge_on_actions.txt), so the reader does not count on one.

Old-format ``evt`` kind 26/27 lines name a state, not an id, and are not read here.

``seq`` numbers count every change to the map this reader makes: each ``ctl`` line, and each
seed, complete sweep, reload and new log file. They only go up, so a cache keyed by ``seq``
never serves a map that has since changed, and ``changes_since(cursor)`` hands a consumer the
control changes it has not seen. A ``ControlChange`` keeps the seq it was given.

Fog: own exact numbers, and map facts every player sees (owner, controller, core, contested).
The war line is read raw; the consumer bands its division count through intel.
"""

from __future__ import annotations

import bisect
import re
import threading
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from . import game_calendar

SCHEMA = 5

#: ControlChanges kept, oldest dropped first.
MAX_CHANGES = 20_000
#: ``changes_since`` returns at most this many, the newest.
MAX_SINCE = 5_000
#: Complete sweeps kept (a reload can fall back to an older one).
MAX_SWEEPS = 4
#: Bytes read per step on a big first read, so memory stays bounded whatever the log's size.
CHUNK = 8 << 20
#: How much of the log's start identifies it (as logtail.HEAD_BYTES).
HEAD_BYTES = 256

_LINE = re.compile(r"LLMB\|v(?P<version>\d+)\|(?P<kind>\w+)\|(?P<fields>.*)$")
_STAMP = re.compile(r"^\[[^\]]*\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})\.(\d{1,2})\]")

#: Lines about the whole map, whichever country printed them.
WORLD_KINDS = frozenset({"ctl", "own", "ownbegin", "ownend"})
#: Lines about one harness country; only this reader's tag is kept.
TAG_KINDS = frozenset({"state", "army", "war", "div", "divend"})
_WORLD_B = frozenset(kind.encode() for kind in WORLD_KINDS)
_TAG_B = frozenset(kind.encode() for kind in TAG_KINDS)

Stamp = tuple  # (year, month, day, hour), as baked.reload_point compares them


@dataclass(frozen=True)
class KeyNumbers:
    """The harness country's own top bar, from the newest state line (and the army line after it).

    ``stab``, ``ws`` are percent (0-100), as the mod logs them; ``convoy_threat`` is 0-1."""
    date: str
    tag: str
    pp: float | None
    stab: float | None
    ws: float | None
    civ: float | None
    mil: float | None
    avail_civ: float | None
    manpower_k: float | None
    fuel_k: float | None
    max_fuel_k: float | None
    convoys: float | None
    convoy_threat: float | None
    casualties_k: float | None
    command_power: float | None
    divisions: int | None
    controlled_states: int | None
    occupied_states: int | None
    #: The top bar's free manpower in thousands (the mod's mpf_k, #517); None on an older mod,
    #: when ``manpower_k`` (the pool) is all there is. ``manpower_free_over``: past 2,000k.
    manpower_free_k: float | None = None
    manpower_free_over: bool = False


@dataclass(frozen=True)
class EnemyLine:
    """One war line, raw; the consumer bands ``divs`` through intel. ``surr`` is 0-100."""
    tag: str
    divs: int | None
    border: bool
    surr: float | None


@dataclass(frozen=True)
class FrontState:
    """One div line from the last complete run (its divend's n matched)."""
    state: int
    controller: str
    owner: str | None
    core: bool | None
    contested: bool | None
    own: int
    own_weak: int
    foe: int | None
    foe_weak: int
    #: #1150: how ``foe`` was cut to what a player sees (micro/foe_sight.fog_count) and its text.
    foe_basis: str | None = None
    foe_shown: str | None = None
    #: The mod's live border count (bfoe, bsum, bcap), micro/foe_sight.border_fields.
    foe_border: tuple | None = None


@dataclass(frozen=True)
class ControlChange:
    seq: int
    date: str
    state: int
    to: str
    frm: str
    owner: str | None
    #: (year, month, day, hour) from the engine's prefix; None for a line without one.
    stamp: tuple | None = field(default=None, compare=False)


@dataclass(frozen=True)
class StateControl:
    state: int
    controller: str
    owner: str | None
    source: str                # "save" | "live" | "sweep"
    since: str | None          # date of the live change or sweep; None if from the save


@dataclass(frozen=True)
class LiveFront:
    tag: str
    date: str | None
    numbers: KeyNumbers | None
    enemies: tuple[EnemyLine, ...]
    front: tuple[FrontState, ...]
    control: Mapping[int, StateControl]
    seed_date: str | None
    sweep_date: str | None
    seq: int
    _history: tuple[ControlChange, ...] = field(default=(), repr=False, compare=False)
    #: The save's own stamp (year, month, day, hour; hour 24 when the seed gave only a day).
    seed_stamp: tuple | None = None
    #: True while the save is from a timeline a reload abandoned (see the module docstring).
    seed_stale: bool = False
    #: ``seq`` at the last reload (or new game.log); 0 before any.
    reload_seq: int = 0
    #: The newest date of any LLMB line in the log, whatever country printed it: when it is well
    #: past ``date``, this country's lines have stopped (it is no longer a harness country).
    log_date: str | None = None
    #: The date of the last complete ``div`` run (its divend's n matched, n=0 included: at peace
    #: or with no division on the line), None before one (#577: coast_reserve reads it).
    front_date: str | None = None

    def changes_since(self, seq: int) -> list[ControlChange]:
        """Control changes after ``seq``, oldest first; the newest MAX_SINCE if there are more."""
        history = self._history
        at = bisect.bisect_right(history, seq, key=lambda change: change.seq)
        return list(history[max(at, len(history) - MAX_SINCE):])

    def since_seed(self, changes) -> list[ControlChange]:
        """The changes the save does not have: stamped at or after its stamp, or, while the save
        is stale, every change since the last reload."""
        if self.seed_stale:
            return [c for c in changes if c.seq > self.reload_seq]
        return [c for c in changes if after_stamp(c.stamp, c.date, self.seed_stamp, self.seed_date)]


def _iso(stamp: Stamp | None) -> str | None:
    if stamp is None:
        return None
    try:
        return game_calendar.iso(stamp[0], stamp[1], stamp[2])
    except ValueError:
        return None


def save_stamp(raw: str | None) -> Stamp | None:
    """A save's or a line's date ("1941.5.1.1", "1941.05.01", "1941-05-01") as (y, m, d, h). With
    only a day the hour is unknown and taken as 24, after every hour of that day: a change on the
    save's day is then counted as in the save, the rule before the hour was kept."""
    if not raw:
        return None
    match = re.fullmatch(r"\s*(\d{4})[.-](\d{1,2})[.-](\d{1,2})(?:[.-](\d{1,2}))?\s*", raw)
    if not match:
        return None
    year, month, day, hour = match.groups()
    stamp = (int(year), int(month), int(day), int(hour) if hour is not None else 24)
    return stamp if _iso(stamp) else None


def after_stamp(stamp: Stamp | None, iso: str | None, mark: Stamp | None, mark_iso: str | None) -> bool:
    """Whether a line stamped ``stamp`` (ISO day ``iso`` when it had no prefix) is at or after the
    save ``mark``. No mark: everything is."""
    if mark is None:
        return True
    if stamp is not None:
        return tuple(stamp) >= tuple(mark)
    return bool(iso) and iso >= (mark_iso or "")


def iso_date(raw: str | None) -> str | None:
    """A save's or a line's date ("1941.5.1.1", "1941.05.01", "1941-05-01") as ISO; None if neither."""
    if not raw:
        return None
    match = re.fullmatch(r"\s*(\d{4})[.-](\d{1,2})[.-](\d{1,2})(?:[.-]\d{1,2})?\s*", raw)
    return _iso(tuple(int(x) for x in match.groups())) if match else None


def _parse(line: str) -> tuple[str, Stamp | None, dict[str, str]] | None:
    match = _LINE.search(line)
    if not match or match.group("version") != str(SCHEMA):
        return None
    fields: dict[str, str] = {}
    for chunk in match.group("fields").split("|"):
        key, sep, value = chunk.partition("=")
        if not sep:
            continue
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            continue          # a token the game did not expand ("[?llmb_x]", "[THIS.GetID]")
        fields[key.strip()] = value
    stamped = _STAMP.match(line)
    stamp = tuple(int(x) for x in stamped.groups()) if stamped else None
    return match.group("kind"), stamp, fields


def parse_line(line: str) -> tuple[str, str | None, dict[str, str]] | None:
    """One mod line -> (kind, ISO date from the engine's prefix, fields). None for a line that is
    not an LLMB v5 line. A field whose value is still an unexpanded ``[?x]`` / ``[...]`` is
    dropped: unread, never zero."""
    parsed = _parse(line.rstrip("\r\n"))
    if parsed is None:
        return None
    kind, stamp, fields = parsed
    return kind, _iso(stamp), fields


def _float(raw: str | None) -> float | None:
    try:
        return float(raw) if raw not in (None, "") else None
    except ValueError:
        return None


def _int(raw: str | None) -> int | None:
    value = _float(raw)
    return int(value) if value is not None else None


def _border_of(fields):
    from .micro.foe_sight import border_fields

    return border_fields(fields)


def _flag(raw: str | None) -> bool | None:
    return {"1": True, "0": False}.get((raw or "").strip())


@dataclass
class _Sweep:
    stamp: Stamp | None
    date: str | None
    seq_at: int                          # the reader's seq when it completed
    states: dict[int, tuple[str, str | None]]   # state -> (controller, owner)


class LiveFrontReader:
    """Follows game.log for one harness country and the world map. ``poll`` reads only what is
    new; ``snapshot`` returns the last result with no IO. Thread-safe."""

    def __init__(self, log_path: Path, tag: str) -> None:
        self.path = Path(log_path)
        self.tag = tag.strip().upper()
        self._lock = threading.RLock()
        self._offset = 0
        self._identity: tuple[int, int] | None = None
        self._head = b""
        self._last_stamp: Stamp | None = None     # reload_point's newest stamp
        self._built_stamp: Stamp | None = None    # _last_stamp when the snapshot was built
        self._newest_iso: str | None = None       # any line's date, for a ctl line with no prefix
        self._seq = 0
        #: Reads that found the log going back in time.
        self.reloads = 0
        # the map
        self._seed: dict[int, tuple[str, str | None]] | None = None
        self._seed_date: str | None = None
        self._seed_stamp: Stamp | None = None
        #: seq and stamp (None: a new game.log) of the last reload; whether the save is stale.
        self._reload_seq = 0
        self._reload_stamp: Stamp | None = None
        self._reloaded = False
        self._stale = False
        self._sweeps: list[_Sweep] = []
        self._collect: dict[int, tuple[str, str | None]] | None = None
        self._collect_n = 0
        self._collect_stamp: Stamp | None = None
        self._changes: deque[tuple[Stamp | None, ControlChange]] = deque(maxlen=MAX_CHANGES)
        self._control: dict[int, StateControl] = {}
        self._base: tuple[str, object] = ("seed", None)
        self._dirty = False
        self._history: tuple[ControlChange, ...] = ()
        self._history_seq = -1
        # the country
        self._date: str | None = None
        self._state_fields: dict[str, str] | None = None
        self._state_date: str | None = None
        self._army_divs: int | None = None
        self._wars: list[EnemyLine] | None = None
        self._enemies: tuple[EnemyLine, ...] = ()
        self._divs: list[FrontState] = []
        self._front: tuple[FrontState, ...] = ()
        self._front_date: str | None = None
        self._changed = True
        self._snapshot = self._build()

    # --- public ------------------------------------------------------------------------------

    def seed(self, controllers: Mapping[int, str], owners: Mapping[int, str], date: str | None) -> None:
        """The map from a save. Changes dated after ``date`` are laid on top again, and a complete
        sweep at or after it wins. Call again on every new save: the change history is kept.
        ``date`` should be the save's own "1941.5.1.1" (its hour counts); an ISO day works, read
        as hour 0. ``LiveFront.seed_date`` is ISO."""
        with self._lock:
            seed: dict[int, tuple[str, str | None]] = {}
            for state, controller in controllers.items():
                seed[int(state)] = (str(controller), owners.get(state) or owners.get(int(state)))
            for state, owner in owners.items():
                seed.setdefault(int(state), (str(owner), str(owner)))
            # PublicWorld.date is the save's own "1941.5.1.1"; the map compares ISO dates.
            self._seed, self._seed_date = seed, iso_date(date)
            self._seed_stamp = save_stamp(date)
            self._stale = self._seed_is_stale()
            self._seq += 1
            self._dirty = self._changed = True
            self._rebuild()
            self._snapshot = self._build()

    def poll(self) -> LiveFront:
        """Read what the game appended since the last poll; the new picture."""
        with self._lock:
            try:
                self._read()
            except OSError:
                pass        # no log yet, or the game holds it: the last picture stands
            stale = self._seed_is_stale()
            if stale != self._stale:
                self._stale, self._dirty, self._changed = stale, True, True
            if self._dirty:
                self._rebuild()
            if self._changed or self._last_stamp != self._built_stamp:
                self._built_stamp = self._last_stamp      # log_date follows any country's line
                self._snapshot = self._build()
            return self._snapshot

    def snapshot(self) -> LiveFront:
        return self._snapshot

    # --- reading -----------------------------------------------------------------------------

    def _read(self) -> None:
        stat = self.path.stat()
        identity = (stat.st_dev, stat.st_ino)
        with self.path.open("rb") as handle:
            head = handle.read(HEAD_BYTES)
            replaced = self._identity not in (None, identity) or (
                bool(self._head) and not head.startswith(self._head))
            if stat.st_size < self._offset or replaced:
                self._new_file()
            self._identity, self._head = identity, head
            handle.seek(self._offset)
            while True:
                data = handle.read(CHUNK)
                if not data:
                    break
                end = data.rfind(b"\n") + 1
                if end == 0:
                    if len(data) < CHUNK:
                        break               # a line still being written waits for the next poll
                    self._offset += len(data)   # a line longer than a chunk is not ours
                    continue
                self._lines(data[:end])
                self._offset += end
                if end < len(data):
                    handle.seek(self._offset)

    def _new_file(self) -> None:
        """A new game.log (the game restarted): nothing the old one said carries over but the save."""
        self._offset, self._last_stamp = 0, None
        self._changes.clear()
        self._sweeps.clear()
        self._collect = None
        self._reset_country()
        self._date = None
        self._seq += 1
        # Whatever was loaded may be older than the save: a reload to an unknown point.
        self._reloaded, self._reload_seq, self._reload_stamp = True, self._seq, None
        self._stale = self._seed_is_stale()
        self._dirty = self._changed = True

    def _reset_country(self) -> None:
        self._wars = None
        self._divs = []

    def _lines(self, data: bytes) -> None:
        from .baked import reload_point  # lazily: baked imports much of the harness

        tag_field = b"|tag=" + self.tag.encode()
        last_key = None
        for raw in data.split(b"\n"):
            at = raw.find(b"LLMB|v")
            if at < 0:
                continue
            # The reload rule is baked.reload_point's, line by line. Lines of one tick share their
            # stamp, and a stamp equal to the newest one cannot be a reload: ask once per stamp.
            key = raw[:raw.find(b"]", 11)]
            if key != last_key:
                last_key = key
                back, self._last_stamp = reload_point(raw + b"\n", self._last_stamp)
                if back is not None:
                    self._reload(self._last_stamp)
            start = raw.find(b"|", at + 6) + 1
            kind = raw[start:raw.find(b"|", start)]
            if kind in _WORLD_B:
                pass
            elif kind in _TAG_B:
                tail = raw.find(tag_field, start)
                if tail < 0 or raw[tail + len(tag_field):tail + len(tag_field) + 1] not in (b"|", b"", b"\r"):
                    continue         # another country's line
            else:
                continue
            parsed = _parse(raw.decode("utf-8", "replace").rstrip("\r"))
            if parsed is None:
                continue
            kind_s, stamp, fields = parsed
            iso = _iso(stamp)
            if iso:
                self._newest_iso = iso
            if kind_s in WORLD_KINDS:
                self._world(kind_s, stamp, iso, fields)
            elif fields.get("tag", "").upper() == self.tag:
                self._country(kind_s, iso, fields)

    # --- the map -----------------------------------------------------------------------------

    def _world(self, kind: str, stamp: Stamp | None, iso: str | None, fields: dict[str, str]) -> None:
        if kind == "ctl":
            state, to = _int(fields.get("state")), fields.get("to", "").upper()
            if state is None or not to:
                return
            self._seq += 1
            change = ControlChange(seq=self._seq, date=iso or self._newest_iso or "", state=state, to=to,
                                   frm=fields.get("from", "").upper(),
                                   owner=fields.get("owner", "").upper() or None, stamp=stamp)
            self._changes.append((stamp, change))
            if not self._dirty and self._applies(change):
                self._lay(change)
            self._changed = True
        elif kind == "ownbegin":
            self._collect, self._collect_n, self._collect_stamp = {}, 0, stamp
        elif kind == "own":
            if self._collect is None:
                return
            state, ctl = _int(fields.get("state")), fields.get("ctl", "").upper()
            if state is None or not ctl:
                return              # left out: the count will not match and the sweep is dropped
            self._collect[state] = (ctl, fields.get("owner", "").upper() or None)
            self._collect_n += 1
        elif kind == "ownend":
            collected, counted, began = self._collect, self._collect_n, self._collect_stamp
            self._collect = None
            expected = _int(fields.get("n"))
            if collected is None or expected is None or counted != expected:
                return              # a partial sweep (or one begun before this reader) is ignored
            self._seq += 1
            self._sweeps.append(_Sweep(stamp=began or stamp, date=_iso(began or stamp) or iso,
                                       seq_at=self._seq, states=collected))
            del self._sweeps[:-MAX_SWEEPS]
            self._dirty = self._changed = True

    def _reload(self, stamp: Stamp) -> None:
        """The log went back to ``stamp``: what the abandoned timeline did after it is gone."""
        self.reloads += 1
        while self._changes and self._changes[-1][0] is not None and self._changes[-1][0] > stamp:
            self._changes.pop()
        self._sweeps = [s for s in self._sweeps if s.stamp is None or s.stamp <= stamp]
        self._collect = None
        self._reset_country()
        iso = _iso(stamp)
        if iso and self._date and self._date > iso:
            self._date = iso
        self._seq += 1
        self._reloaded, self._reload_seq, self._reload_stamp = True, self._seq, stamp
        self._stale = self._seed_is_stale()
        self._dirty = self._changed = True

    def _seed_is_stale(self) -> bool:
        """The save belongs to a timeline a reload abandoned: the log went back to before the
        save's stamp (or started over) and has not caught up with it since. Once the log passes
        the save's stamp, the save is taken as this timeline's (an autosave written since)."""
        mark = self._seed_stamp
        if mark is None or not self._reloaded:
            return False
        if self._reload_stamp is not None and tuple(self._reload_stamp) >= tuple(mark):
            return False
        return self._last_stamp is None or tuple(self._last_stamp) < tuple(mark)

    def _applies(self, change: ControlChange) -> bool:
        kind, mark = self._base
        if kind in ("sweep", "reload"):
            return change.seq > mark  # type: ignore[operator]
        return after_stamp(change.stamp, change.date, self._seed_stamp, self._seed_date)

    def _lay(self, change: ControlChange) -> None:
        before = self._control.get(change.state)
        owner = change.owner or (before.owner if before else None)
        self._control[change.state] = StateControl(change.state, change.to, owner, "live", change.date)

    def _rebuild(self) -> None:
        if self._stale:
            # Only a sweep printed after the reload describes the timeline now played.
            sweep = next((s for s in reversed(self._sweeps) if s.seq_at > self._reload_seq), None)
        else:
            sweep = self._sweeps[-1] if self._sweeps else None
            if sweep is not None and not after_stamp(sweep.stamp, sweep.date, self._seed_stamp,
                                                     self._seed_date):
                sweep = None
        if sweep is not None:
            self._control = {s: StateControl(s, ctl, owner, "sweep", sweep.date)
                             for s, (ctl, owner) in sweep.states.items()}
            self._base = ("sweep", sweep.seq_at)
        else:
            self._control = {s: StateControl(s, ctl, owner, "save", None)
                             for s, (ctl, owner) in (self._seed or {}).items()}
            self._base = ("reload", self._reload_seq) if self._stale else ("seed", self._seed_date)
        for _, change in self._changes:
            if self._applies(change):
                self._lay(change)
        self._dirty = False
        self._changed = True

    # --- the country -------------------------------------------------------------------------

    def _country(self, kind: str, iso: str | None, fields: dict[str, str]) -> None:
        if iso:
            self._date = iso
        self._changed = True
        if kind == "state":
            if self._wars is not None:
                self._enemies = tuple(self._wars)     # the last tick closes
            self._wars = []
            self._state_fields, self._state_date = fields, iso
        elif kind == "army":
            self._army_divs = _int(fields.get("divisions"))
        elif kind == "war":
            if self._wars is None:
                self._wars = []
            enemy = fields.get("enemy", "").upper()
            if enemy:
                self._wars.append(EnemyLine(tag=enemy, divs=_int(fields.get("divs")),
                                            border=fields.get("border") == "1",
                                            surr=_float(fields.get("surr"))))
        elif kind == "div":
            try:
                self._divs.append(FrontState(
                    state=int(fields["state"]), controller=fields.get("ctl", "").upper(),
                    owner=fields.get("owner", "").upper() or None,
                    core=_flag(fields.get("core")), contested=_flag(fields.get("cont")),
                    own=int(fields["own"]), own_weak=int(fields.get("own_weak", 0)),
                    foe=int(fields["foe"]), foe_weak=int(fields.get("foe_weak", 0)),
                    foe_border=_border_of(fields)))
            except (KeyError, ValueError):
                pass        # left out: the count will not match
        elif kind == "divend":
            expected = _int(fields.get("n"))
            lines, self._divs = self._divs, []
            if expected is not None and len(lines) >= expected:
                picture = [self._fogged(f, iso or self._date) for f in lines[len(lines) - expected:]]
                self._front = tuple(sorted(picture, key=lambda f: f.state))
                self._front_date = iso or self._date
            # The front closes the tick (emit_state, then emit_front): its wars are all in.
            if self._wars is not None:
                self._enemies = tuple(self._wars)
                self._wars = None

    def _fogged(self, f: FrontState, date) -> FrontState:
        """#1150: the mod's whole-state enemy count cut to what a player in the seat sees."""
        from dataclasses import replace

        from .micro import foe_sight

        wars = self._wars if self._wars is not None else self._enemies
        enemies = {w.tag for w in wars or ()} or None
        got = foe_sight.live(self.tag, date, f.state, f.controller, f.foe,
                             cont=None if f.contested is None else int(f.contested), enemies=enemies,
                             border=f.foe_border)
        weak = min(f.foe_weak, got.count) if got.basis in ("exact", "seen") and got.count is not None \
            else 0
        return replace(f, foe=got.count, foe_weak=weak, foe_basis=got.basis, foe_shown=got.shown)

    def _numbers(self) -> KeyNumbers | None:
        f = self._state_fields
        if f is None:
            return None
        manpower_k = _float(f.get("mp_k"))
        if manpower_k is None and _float(f.get("mp")) is not None:
            manpower_k = _float(f.get("mp")) / 1000          # an older mod: the deprecated raw count
        return KeyNumbers(
            date=self._state_date or "", tag=self.tag,
            pp=_float(f.get("pp")), stab=_float(f.get("stab")), ws=_float(f.get("ws")),
            civ=_float(f.get("civ")), mil=_float(f.get("mil")), avail_civ=_float(f.get("avail_civ")),
            manpower_k=manpower_k, fuel_k=_float(f.get("fuel_k")), max_fuel_k=_float(f.get("max_fuel_k")),
            convoys=_float(f.get("convoys")), convoy_threat=_float(f.get("cthreat")),
            casualties_k=_float(f.get("cas_k")), command_power=_float(f.get("cp")),
            divisions=self._army_divs, controlled_states=_int(f.get("cstates")),
            occupied_states=_int(f.get("ostates")), manpower_free_k=_float(f.get("mpf_k")),
            manpower_free_over=str(f.get("mpf_over", "")).strip() == "1")

    def _build(self) -> LiveFront:
        if self._history_seq != self._seq:
            self._history = tuple(change for _, change in self._changes)
            self._history_seq = self._seq
        sweep = self._sweeps[-1] if self._sweeps else None
        self._changed = False
        return LiveFront(
            tag=self.tag, date=self._date, numbers=self._numbers(), enemies=self._enemies,
            front=self._front, control=MappingProxyType(dict(self._control)),
            seed_date=self._seed_date, sweep_date=sweep.date if sweep else None,
            seq=self._seq, _history=self._history, seed_stamp=self._seed_stamp,
            seed_stale=self._stale, reload_seq=self._reload_seq, log_date=_iso(self._last_stamp),
            front_date=self._front_date)
