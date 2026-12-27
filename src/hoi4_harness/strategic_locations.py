"""Strategic locations (D23): the map icon (``mapicons.gui strategic_location_mapicon``) and the
province tooltip (``STRATEGIC_LOCATION_DESC``, ``STRATEGIC_LOCATION_EXTRA_LEVEL``): which provinces
are a natural harbour, a defensive chokepoint, a defensible coastline or a favourable approach, and
the building limits each raises there.

Where it comes from: the game files, which is where the game itself takes them from.

* ``common/strategic_locations/*.txt``: each location's extra max levels per province building
  (``natural_harbor = { naval_base = 2 }``; documentation.md in that folder);
* ``history/states/*.txt``: ``strategic_province_location = { <location> = <province> }`` (and
  ``strategic_state_location``, effects_documentation.md "strategic_province_location" and
  "strategic_state_location") put them on provinces when the game starts. In 1.20 vanilla 15 states
  carry 24 of them (Malta, the Canary Islands, Okinawa and the Pacific islands). No vanilla event,
  decision or focus adds one later, so the files are the live map.

The map shows these icons on every province, foreign ones included: nothing here is behind fog.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import hooks

_BLOCK = re.compile(r"\bstrategic_(?:province|state)_location\s*=\s*\{([^{}]*)\}")
_PAIR = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(-?\d+)")
_STATE_ID = re.compile(r"\bid\s*=\s*(\d+)")
_DEF = re.compile(r"(?m)^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\{([^{}]*)\}")
_LOC = re.compile(r'(?m)^\s*([A-Za-z_][A-Za-z0-9_]*):\d*\s*"(.*)"')
_COLOR = re.compile(r"§.|£\S+")


@dataclass(frozen=True)
class Location:
    key: str
    province: int
    state: int


def _strip(text: str) -> str:
    return re.sub(r"#[^\n]*", "", text)


def definitions(playset) -> dict[str, dict[str, int]]:
    """location -> {province building: extra max levels}."""
    out: dict[str, dict[str, int]] = {}
    for path in playset.layered("common/strategic_locations", "*.txt"):
        text = _strip(path.read_text(encoding="utf-8-sig", errors="replace"))
        for key, body in _DEF.findall(text):
            out[key] = {b: int(n) for b, n in _PAIR.findall(body)}
    return out


def placed(playset) -> list[Location]:
    """Every strategic location the state history files put on a province."""
    out: list[Location] = []
    for path in playset.layered("history/states", "*.txt"):
        text = _strip(path.read_text(encoding="utf-8-sig", errors="replace"))
        if "strategic_" not in text:
            continue
        sid = _STATE_ID.search(text)
        for body in _BLOCK.findall(text):
            for key, province in _PAIR.findall(body):
                out.append(Location(key, int(province), int(sid.group(1)) if sid else 0))
    return out


def names(playset, keys) -> dict[str, str]:
    """The locations' names as the tooltip shows them (localisation/english)."""
    want = set(keys)
    out: dict[str, str] = {}
    for path in playset.layered("localisation/english", "*.yml"):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        if not any(k in text for k in want - set(out)):
            continue
        for key, value in _LOC.findall(text):
            if key in want:
                out[key] = _COLOR.sub("", value).strip()
    return {k: out.get(k) or k.replace("_", " ").title() for k in want}


_CACHE: dict[int, tuple] = {}


def _read(index):
    playset = getattr(index, "playset", None)
    if playset is None:
        return None
    key = id(playset)
    if key not in _CACHE:
        defs, where = definitions(playset), placed(playset)
        _CACHE[key] = (defs, where, names(playset, {w.key for w in where} | set(defs)))
    return _CACHE[key]


def _state_name(index, sid: int) -> str:
    states = getattr(index, "states", None) or {}
    info = states.get(sid) or states.get(str(sid))
    return f"{info.name} ({sid})" if info is not None and getattr(info, "name", "") else f"state {sid}"


def _line(loc: Location, defs, label, index) -> str:
    raises = ", ".join(f"{b.replace('_', ' ')} max level {n:+d}" for b, n in defs.get(loc.key, {}).items())
    return (f"{label.get(loc.key, loc.key)} at province {loc.province} in {_state_name(index, loc.state)}"
            + (f": {raises}" if raises else ""))


@hooks.view("strategic_locations", "the map's strategic locations (natural harbour, defensive "
                                   "chokepoint, defensible coastline, favourable approach): the "
                                   "province and the building limits each raises; id=state id")
def strategic_locations(ctx: hooks.ViewContext, ident: str | None) -> dict:
    got = _read(ctx.index)
    if got is None:
        return {"error": "the game files are not known to the harness (no game_dir)"}
    defs, where, label = got
    rows = where
    if ident:
        try:
            sid = int(str(ident).strip())
        except ValueError:
            return {"error": "id is a state id"}
        rows = [w for w in where if w.state == sid]
    rows = sorted(rows, key=lambda w: (w.state, w.province))
    return {"view": "strategic_locations",
            "locations": [_line(w, defs, label, ctx.index) for w in rows] or "none",
            "note": "the map icon and the province tooltip: each location raises the province's max "
                    "level of these buildings; from the game files, as the game places them at the start"}
