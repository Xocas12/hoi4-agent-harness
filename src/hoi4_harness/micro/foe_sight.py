"""Enemy division counts gated by what a player sees (#840).

The live front picture (``div`` lines) and the ``look`` answer count every enemy division in an
enemy-held state that borders ours. A person under fog of war sees enemy counters only in the
provinces next to the provinces they hold or stand in (radar, air recon and intel can show more;
they are not modelled here, so the gate errs towards showing less). Script has no trigger for a
division's province (1.20 ``triggers_documentation.md`` has none), so the gate is computed here,
from a save:

* the provinces the country controls (the save's ``provinces`` block, ``controller=``; a province
  without one is held by its state's ``controller``, else its ``owner``) and the provinces its
  divisions stand in;
* every neighbour of those (the map layer): together, the provinces a player sees;
* the foreign divisions standing in a seen province, counted by state.

:func:`gate` caps the live count of a state with none of our divisions in it, not controlled by
us, at that seen count; contact states and our own are left alone, and a count is never raised.
own_units.Source publishes a reading from the save it already reads (:func:`publish`); the
readers of the live lines ask :func:`current`, which answers only for a reading at most
``FRESH_HOURS`` game hours old.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

#: A reading older than this (game hours) is not used.
FRESH_HOURS = 72

_COUNTRY = re.compile(rb"\n\t([A-Z][A-Z0-9]{2})=\{")
_DIVISION = re.compile(rb"\n\t\t\tdivision=\{")
_LOC = re.compile(rb"\n\t\t\t\tlocation=(\d+)")
_ENTRY = re.compile(rb"\n\t(\d+)=\{")
_CONTROLLER = re.compile(rb'\n\t\tcontroller="([A-Z0-9]{3})"')
_OWNER = re.compile(rb'\n\t\towner="([A-Z0-9]{3})"')
_TOP = re.compile(rb"\n[a-z_][a-z_0-9]*=")
_DATE = re.compile(rb'date="([0-9.]+)"')


@dataclass
class Reading:
    """What one save shows ``tag``: foreign divisions in seen provinces, by state.

    ``seen_by``: the same by owner (#1150), so a count of enemies leaves out allied and neutral
    divisions standing next to the border. ``full``: states whose every province was in sight."""

    tag: str
    hour: int | None
    seen: dict[int, int] = field(default_factory=dict)
    provinces: int = 0
    seen_by: dict[int, dict[str, int]] = field(default_factory=dict)
    full: frozenset[int] = frozenset()
    date: str | None = None


def _section(data: bytes, name: bytes) -> tuple[int, int]:
    start = data.find(b"\n" + name + b"={")
    if start < 0:
        return -1, -1
    # the next top-level key: a lone "}" at column 0 also ends wrapped number lists in a save
    end = _TOP.search(data, start + 1)
    return start, (end.start() if end else len(data))


def _entries(data: bytes, start: int, end: int):
    """``(id, block)`` of the depth-1 ``<id>={`` entries of a section."""
    marks = [(int(m.group(1)), m.end()) for m in _ENTRY.finditer(data, start, end)]
    for i, (ident, at) in enumerate(marks):
        stop = marks[i + 1][1] if i + 1 < len(marks) else end
        yield ident, data[at:stop]


def controllers(data: bytes, layer) -> dict[int, str]:
    """Province -> controlling tag: the ``provinces`` block's ``controller``, else the state's
    ``controller``, else its ``owner`` (the ``states`` block)."""
    owners: dict[int, str] = {}
    s0, s1 = _section(data, b"states")
    if s0 >= 0:
        for sid, block in _entries(data, s0, s1):
            # a state held by another than its owner carries ``controller``
            m = _CONTROLLER.search(block) or _OWNER.search(block)
            if m:
                owners[sid] = m.group(1).decode()
    out: dict[int, str] = {}
    p0, p1 = _section(data, b"provinces")
    explicit: dict[int, str] = {}
    if p0 >= 0:
        for pid, block in _entries(data, p0, p1):
            m = _CONTROLLER.search(block)
            if m:
                explicit[pid] = m.group(1).decode()
    for sid, owner in owners.items():
        for pid in _state_provinces(layer, sid):
            out[pid] = explicit.get(pid, owner)
    for pid, tag in explicit.items():
        out.setdefault(pid, tag)
    return out


def _state_provinces(layer, sid: int) -> list[int]:
    state = getattr(layer, "states", {}).get(int(sid))
    return list(getattr(state, "provinces", None) or [])


def divisions_by_country(data: bytes) -> dict[str, list[int]]:
    """Tag -> the province of each of its divisions, from the ``countries`` block."""
    c0, c1 = _section(data, b"countries")
    if c0 < 0:
        return {}
    heads = [(m.group(1).decode(), m.start()) for m in _COUNTRY.finditer(data, c0, c1)]
    out: dict[str, list[int]] = {}
    for i, (tag, at) in enumerate(heads):
        stop = heads[i + 1][1] if i + 1 < len(heads) else c1
        for m in _DIVISION.finditer(data, at, stop):
            loc = _LOC.search(data, m.end(), min(stop, m.end() + 4000))
            if loc:
                out.setdefault(tag, []).append(int(loc.group(1)))
    return out


def read(data: bytes, tag: str, layer, hour: int | None = None) -> Reading:
    """The seen foreign divisions of ``tag`` in a save's text, by state."""
    me = tag.upper()
    ctl = controllers(data, layer)
    units = divisions_by_country(data)
    eyes = {p for p, who in ctl.items() if who == me} | set(units.get(me, []))
    seen_provinces = set(eyes)
    for p in eyes:
        seen_provinces.update(layer.neighbours(p))
    seen: dict[int, int] = {}
    seen_by: dict[int, dict[str, int]] = {}
    for who, places in units.items():
        if who == me:
            continue
        for p in places:
            if p in seen_provinces:
                sid = layer.state_of(p)
                if sid is not None:
                    seen[int(sid)] = seen.get(int(sid), 0) + 1
                    by = seen_by.setdefault(int(sid), {})
                    by[who] = by.get(who, 0) + 1
    full = frozenset(int(sid) for sid in getattr(layer, "states", {})
                     if _state_provinces(layer, sid)
                     and all(p in seen_provinces for p in _state_provinces(layer, sid)))
    m = _DATE.search(data[:400])
    return Reading(me, hour, seen, len(seen_provinces), seen_by, full,
                   m.group(1).decode() if m else None)


def gate(state: int, controller: str | None, own: int, ally: int, foe: int,
         reading: Reading | None) -> tuple[int, bool]:
    """``(count, gated)``, kept for older callers: :func:`fog_count`'s number, with ``gated``
    True when a fresh reading narrowed it. Without a reading the live count stands, ``gated``
    False (the callers that show text use :func:`fog_count`, which never passes it on)."""
    if reading is None:
        return foe, False
    got = fog_count(state, controller, foe, reading, me=reading.tag)
    return got.count, True


@dataclass(frozen=True)
class Fogged:
    """An enemy count as a player in the seat sees it (#1150).

    ``count``: the number the harness may use (never above the live count; 1 for presence only).
    ``basis``: exact (every province in sight, or a state we hold outright), seen (a fresh save
    read: enemies in provinces next to ours), intel (the ledger's range for the controller),
    present (the counter is there, its size is not known), none (the mod saw none).
    ``shown``: the text for the model."""

    count: int
    basis: str
    shown: str


#: The words for a state whose count is not visible (#1150).
PRESENT = "enemy divisions are present in this state (how many is not visible from here)"


def _low(text: str) -> int | None:
    m = re.match(r"\D*(\d+)", text or "")
    return int(m.group(1)) if m else None


def fog_count(state: int, controller: str | None, foe: int, reading: Reading | None, *,
              me: str, cont: int | None = None, enemies=None, intel=None,
              seed: str = "") -> Fogged:
    """``foe``, the mod's whole-state count of enemy divisions in ``state``, cut to what ``me``
    sees (#1150). In order: exact where every province is in sight (a state we hold outright,
    ``cont`` 0, or one the fresh ``reading`` saw whole); else the reading's enemies in seen
    provinces (``enemies``: the tags at war with us; None counts every foreign division); else
    the intel ledger's divisions range for the controller (``intel``: its four values); else
    presence only. A count is never raised."""
    foe = max(0, int(foe or 0))
    if enemies is None:
        enemies = enemies_of(me)
    mine = (controller or "").upper() == (me or "").upper()
    if mine and cont == 0:
        return Fogged(foe, "exact", str(foe))
    if reading is not None:
        if int(state) in reading.full:
            return Fogged(foe, "exact", str(foe))
        by = reading.seen_by.get(int(state))
        if enemies is not None and by is not None:
            wanted = {str(t).upper() for t in enemies}
            seen = sum(n for t, n in by.items() if t.upper() in wanted)
        else:
            seen = reading.seen.get(int(state), 0)
        count = min(foe, seen)
        return Fogged(count, "seen", f"{count} seen next to your lines" + (
            f" (save read of {reading.date})" if reading.date else ""))
    if foe == 0:
        # The mod saw none in the whole state; a player would see none on the border. The text
        # does not claim more than that.
        return Fogged(0, "none", "none seen")
    if intel is not None and controller and not mine:
        from .. import fog

        shown = fog.show("divisions", foe, controller, intel, seed)
        if fog.untag(shown) != fog.HIDDEN:
            low = _low(fog.untag(shown))
            return Fogged(min(foe, low if low is not None else foe) or 1, "intel",
                          f"{shown} (your intel on {controller})")
    return Fogged(1, "present", PRESENT)


def words(row) -> str:
    """A row's enemy count as the model is shown it (#1150): the number where it is exact or
    seen, else the intel range or the presence words."""
    basis = getattr(row, "foe_basis", None)
    if basis in ("intel", "present") and getattr(row, "foe_shown", None):
        return row.foe_shown
    return str(row.foe)


def counted(rows) -> bool:
    """Whether every row's count is a number a player has (exact or seen), so a sum means
    something."""
    return all(getattr(r, "foe_basis", None) in (None, "exact", "seen", "none") for r in rows)


def live(tag: str, date, state: int, controller: str | None, foe: int, *, cont: int | None = None,
         enemies=None) -> Fogged:
    """:func:`fog_count` for a live line of ``date`` (any game stamp): the fresh reading, the
    published intel ledger and its seed day are looked up here, so every reader of the mod's
    ``div`` lines cuts the count the same way (#1150)."""
    from .. import fog
    from ..watch import game_hour

    try:
        hour = game_hour(date) if date else None
    except Exception:  # noqa: BLE001 - no hour, no fresh reading
        hour = None
    reading = current(tag, hour)
    intel = fog.intel_for(tag).get((controller or "").upper())
    seed = fog.seed_date(tag, fog.day(date) if date else "")
    return fog_count(state, controller, foe, reading, me=tag, cont=cont, enemies=enemies,
                     intel=intel, seed=seed)


# --- the published reading ------------------------------------------------------------------------

_lock = threading.Lock()
_published: dict[str, Reading] = {}


def publish(reading: Reading) -> None:
    with _lock:
        _published[reading.tag] = reading


def current(tag: str, now_hour: int | None) -> Reading | None:
    """The newest reading for ``tag`` when it is at most FRESH_HOURS game hours old."""
    with _lock:
        got = _published.get((tag or "").upper())
    if got is None or got.hour is None or now_hour is None:
        return None
    return got if 0 <= now_hour - got.hour <= FRESH_HOURS else None


_enemies: dict[str, frozenset[str]] = {}


def note_enemies(tag: str, enemies) -> None:
    """The tags at war with ``tag`` as the live wars last said (logtail), for readers that have
    no war list of their own (the look answer)."""
    with _lock:
        _enemies[(tag or "").upper()] = frozenset(str(t).upper() for t in enemies or ())


def enemies_of(tag: str) -> frozenset[str] | None:
    with _lock:
        return _enemies.get((tag or "").upper()) or None


def clear() -> None:
    with _lock:
        _published.clear()
        _enemies.clear()
