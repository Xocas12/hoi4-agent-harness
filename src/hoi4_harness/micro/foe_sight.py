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


@dataclass
class Reading:
    """What one save shows ``tag``: foreign divisions in seen provinces, by state."""

    tag: str
    hour: int | None
    seen: dict[int, int] = field(default_factory=dict)
    provinces: int = 0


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
    for who, places in units.items():
        if who == me:
            continue
        for p in places:
            if p in seen_provinces:
                sid = layer.state_of(p)
                if sid is not None:
                    seen[int(sid)] = seen.get(int(sid), 0) + 1
    return Reading(me, hour, seen, len(seen_provinces))


def gate(state: int, controller: str | None, own: int, ally: int, foe: int,
         reading: Reading | None) -> tuple[int, bool]:
    """``(count, gated)``: the enemy count a player sees in ``state``. A state with our or an
    ally's division in it, or one we control, keeps the live count; otherwise it is capped at the
    reading's seen count. Without a reading the live count stands, ``gated`` False."""
    if reading is None:
        return foe, False
    if (own or 0) > 0 or (ally or 0) > 0 or (controller or "").upper() == reading.tag:
        return foe, True
    return min(foe, reading.seen.get(int(state), 0)), True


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


def clear() -> None:
    with _lock:
        _published.clear()
