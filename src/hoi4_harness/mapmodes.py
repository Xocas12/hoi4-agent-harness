"""Flattened map modes: the map a human glances at, as small PNGs the model can Read (Track 6).

A person playing HOI4 sees the map. The model sees text, and a front of 300 provinces is hard to
picture from a list. These images are the map modes a person would flick through, flattened and
cropped to the theatre:

* ``control`` (the front): province controller; occupied land striped in the owner's colour;
  the front of the country and its faction against its enemies drawn black.
* ``momentum``: who gained and lost land over an N-day window (green: gained by the country,
  red: lost by it, yellow: changed hands between others).
* ``political``: state owners.
* ``factions``: faction colours from the save.
* ``infrastructure``: state infrastructure level, railways and supply hubs.

Fog: everything drawn is public on the game's own map. Territorial control, owners, factions,
wars, infrastructure levels, railways and supply hubs are visible to a human for every country.
No unit, division, fleet or wing is drawn, and nothing gated by intel (rail damage needs 0.4
civilian intel, defines ``CIVILIAN_MIN_INTEL_TO_SHOW_RAIL_STAUS``) is read: only building
``level=`` values.

Data:

* the save is read by regex over only the ``provinces``, ``states``, ``countries`` (for
  ``war_relation``) and top-level ``faction`` blocks, plus ``date=`` from the header. The header
  is never decoded otherwise, so the player field cannot reach an image, a sidecar or a log;
* the province-id raster is ``map/provinces.bmp`` through a 2^24 colour lookup table,
  decimated 2x and cached as ``pid-<key>.npy`` under ``%LOCALAPPDATA%/hoi4-harness/mapcache``;
* provinces, states and playset layering come from :class:`hoi4_harness.mapdata.MapLayer`.

Between saves, ``live_ctl`` (state -> controller, from the mod's ``ctl``/``div`` lines) and
``live_pc`` (per-province bits from ``pc`` lines, see :func:`parse_pc_line`) are laid over the
save. Each image gets a ``.md`` sidecar that maps grid cells to state ids and names, so "F3 is
red" can become an order on state 214.

numpy and Pillow are needed to render (not part of the core install); without them every entry
point raises :class:`MapUnavailable`. :mod:`hoi4_harness.map_snapshots` needs neither.
"""

from __future__ import annotations

import colorsys
import hashlib
import json
import logging
import os
import re
import tempfile
import textwrap
import time
import zlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import map_snapshots
from .map_snapshots import DifferentGame, NoMomentum, Ring, Window, owner_change_share

_log = logging.getLogger(__name__)

RENDER_VERSION = 3
MODES = ("control", "momentum", "political", "factions", "infrastructure")
DEFAULT_MODES = MODES
#: Claude shrinks any image whose long side exceeds 1568 px.
LONG_SIDE_CAP = 1568
LONG_SIDE = 1400
#: Never blow a small crop up by more than this.
UPSCALE_CAP = 1.5
#: Token budget per image (tokens ~ width x height / 750).
MAX_TOKENS = 1600
DECIMATE = 2
MANIFEST = ".mapmodes.json"
#: States named per grid cell in a sidecar (split and changed states are always named).
CELL_STATES = 12
#: Smallest crop (full-map pixels). A small theatre is shown with more of its surroundings
#: rather than blown up past UPSCALE_CAP, so it still reaches about 700 tokens.
MIN_CROP = (560, 440)
#: os.replace retries when a reader holds the target open (Windows): attempts, first sleep (s).
REPLACE_TRIES = 8
REPLACE_SLEEP = 0.02

SEA = (38, 58, 88)
LAKE = (60, 90, 130)
WASTE = (95, 95, 95)
GAINED = (40, 200, 60)
LOST = (220, 40, 40)
MOVED = (235, 200, 50)
NO_FACTION = (170, 170, 170)

__all__ = [
    "MODES", "MapImage", "MapUnavailable", "DifferentGame", "NoMomentum", "SaveMap",
    "read_save", "render", "render_set", "parse_pc_line", "parse_pc_lines", "controller_array",
    "live_ctl_from_lines", "PcLines", "hoi4_date",
    "tokens_for", "output_size",
]


class MapUnavailable(RuntimeError):
    """The map cannot be drawn: numpy/Pillow missing, a binary save, no game files."""


@dataclass
class MapImage:
    path: Path
    sidecar_path: Path
    tokens: int
    changed: bool
    mode: str = ""
    width: int = 0
    height: int = 0
    seconds: float = 0.0
    note: str = ""
    #: map pixels (x0, y0, x1, y1) shown, and the header band's height in image pixels
    crop: tuple[int, int, int, int] = (0, 0, 0, 0)
    header_h: int = 0

    def pixel_for(self, x: float, y: float) -> tuple[int, int] | None:
        """The image pixel showing map pixel (x, y), or None outside the crop."""
        x0, y0, x1, y1 = self.crop
        if not (x0 <= x < x1 and y0 <= y < y1) or x1 <= x0 or y1 <= y0:
            return None
        map_h = self.height - self.header_h
        return (int((x - x0) * self.width / (x1 - x0)),
                int((y - y0) * map_h / (y1 - y0)) + self.header_h)


def tokens_for(width: int, height: int) -> int:
    """Claude's image token estimate."""
    return round(width * height / 750)


# --- the save -------------------------------------------------------------------------------

_TOP = re.compile(rb"\n[a-z_]+=")
_HEADER_DATE = re.compile(rb'\ndate="(\d+\.\d+\.\d+(?:\.\d+)?)"')
_PROV = re.compile(rb'\n\t(\d+)=\{|\n\t\tcontroller="(\w+)"|\n\t\tvictory_points=([\d.]+)'
                   rb"|\n\t\t\t(rail_way|supply_node)=\{\s*level=(\d+)")
_STATE = re.compile(rb'\n\t(\d+)=\{|\n\t\towner="(\w+)"|\n\t\tcontroller="(\w+)"'
                    rb"|\n\t\t\tinfrastructure=\{\s*level=(\d+)")
_WAR = re.compile(rb'war_relation=\{\s*first="(\w+)"\s*second="(\w+)"')
_FACTION_COLOR = re.compile(rb"\n\tcolor=\{\s*(\d+)\s+(\d+)\s+(\d+)\s*\}")
_FACTION_MEMBERS = re.compile(rb"\n\tmembers=\{([^}]*)\}")
_FACTION_TEMPLATE = re.compile(rb'\n\ttemplate="([^"]*)"')
_FACTION_NAME = re.compile(rb'\n\tname="([^"]*)"')


@dataclass
class Faction:
    name: str
    color: tuple[int, int, int]
    members: list[str]

    @property
    def leader(self) -> str:
        return self.members[0] if self.members else ""


@dataclass
class SaveMap:
    """The few save facts the map needs. ``prov_ctl`` holds only the provinces whose
    controller differs from their state owner: that is how the save writes it."""

    date: str
    prov_ctl: dict[int, str] = field(default_factory=dict)
    state_owner: dict[int, str] = field(default_factory=dict)
    state_ctl: dict[int, str] = field(default_factory=dict)
    wars: set[tuple[str, str]] = field(default_factory=set)
    factions: list[Faction] = field(default_factory=list)
    infra: dict[int, int] = field(default_factory=dict)
    rail: dict[int, int] = field(default_factory=dict)
    supply_nodes: set[int] = field(default_factory=set)
    vp: dict[int, float] = field(default_factory=dict)
    digest: str = ""

    def enemies_of(self, tag: str) -> set[str]:
        out = set()
        for a, b in self.wars:
            if a == tag:
                out.add(b)
            elif b == tag:
                out.add(a)
        return out

    def faction_of(self, tag: str) -> Faction | None:
        for f in self.factions:
            if tag in f.members:
                return f
        return None


def _block(data: bytes, name: bytes, start: int = 0) -> tuple[int, int]:
    """[start, end) of the top-level ``name={`` block, or (-1, -1)."""
    at = data.find(b"\n" + name + b"={", start)
    if at < 0:
        return -1, -1
    nxt = _TOP.search(data, at + len(name) + 3)
    return at, (nxt.start() if nxt else len(data))


def _load_bytes(source: Any) -> bytes:
    if isinstance(source, bytes):
        return source
    from .adapters.savegame import save_bytes

    if isinstance(source, Path):
        return save_bytes(source)       # shared with the other readers of this save
    if isinstance(source, str):
        if source.startswith("HOI4txt") or "\n" in source:
            return source.encode("utf-8", errors="replace")
        return save_bytes(Path(source))
    raise TypeError(f"not a save: {type(source).__name__}")


def read_save(source: Any) -> SaveMap:
    """Read the map facts from a text save (path, text or bytes). Only ``date=`` is taken
    from the header."""
    if isinstance(source, SaveMap):
        return source
    data = _load_bytes(source)
    if not data.startswith(b"HOI4txt"):
        raise MapUnavailable("not a text save (binary or compressed): the map needs save_as_binary=no")
    m = _HEADER_DATE.search(data, 0, 4000)
    date = m.group(1).decode() if m else "?"
    out = SaveMap(date=date)
    a, b = _block(data, b"provinces")
    if a >= 0:
        cur = None
        for m in _PROV.finditer(data, a, b):
            if m.group(1):
                cur = int(m.group(1))
            elif cur is None:
                continue
            elif m.group(2):
                out.prov_ctl[cur] = m.group(2).decode()
            elif m.group(3):
                out.vp[cur] = float(m.group(3))
            elif m.group(4) == b"rail_way":
                out.rail[cur] = int(m.group(5))
            elif m.group(4) == b"supply_node" and int(m.group(5)) > 0:
                out.supply_nodes.add(cur)
    a, b = _block(data, b"states")
    if a >= 0:
        cur = None
        for m in _STATE.finditer(data, a, b):
            if m.group(1):
                cur = int(m.group(1))
            elif cur is None:
                continue
            elif m.group(2):
                out.state_owner[cur] = m.group(2).decode()
            elif m.group(3):
                out.state_ctl[cur] = m.group(3).decode()
            else:
                out.infra[cur] = int(m.group(4))
    a, b = _block(data, b"countries")
    if a >= 0:
        for m in _WAR.finditer(data, a, b):
            x, y = m.group(1).decode(), m.group(2).decode()
            out.wars.add((x, y) if x < y else (y, x))
    pos = 0
    while True:
        a, b = _block(data, b"faction", pos)
        if a < 0:
            break
        pos = b
        body = data[a:b]
        members = _FACTION_MEMBERS.search(body)
        tags = re.findall(rb'"(\w+)"', members.group(1)) if members else []
        col = _FACTION_COLOR.search(body)
        name = _FACTION_NAME.search(body) or _FACTION_TEMPLATE.search(body)
        label = name.group(1).decode("utf-8", "replace") if name else ""
        label = label.replace("faction_template_", "").replace("_", " ") or "faction"
        out.factions.append(Faction(label, tuple(int(c) for c in col.groups()) if col else NO_FACTION,
                                    [t.decode() for t in tags]))
    h = hashlib.sha1()
    for part in (out.date, sorted(out.prov_ctl.items()), sorted(out.state_owner.items()),
                 sorted(out.wars), [(f.name, f.members) for f in out.factions], sorted(out.infra.items()),
                 sorted(out.rail.items()), sorted(out.supply_nodes)):
        h.update(repr(part).encode())
    out.digest = h.hexdigest()
    return out


# --- live lines -----------------------------------------------------------------------------

_PC = re.compile(r"LLMB\|v\d+\|pc\|(?P<fields>[^\r\n]*)")


_TAG = re.compile(r"[A-Z][A-Z0-9]{2}")


def _pc_fields(line: str) -> dict[str, str] | None:
    m = _PC.search(line)
    if not m:
        return None
    fields = {}
    for part in m.group("fields").split("|"):
        if "=" in part:
            k, v = part.split("=", 1)
            fields[k.strip()] = v.strip()
    return fields


def _pc_reading(fields: dict[str, str], tag: str | None) -> tuple[int, str, list[bool]] | str:
    """(state, tag, bits), or why the line was refused."""
    who = (fields.get("tag") or tag or "").strip().upper()
    if not who:
        return "no tag= field and no tag given by the caller"
    if not _TAG.fullmatch(who):
        return f"bad tag {who!r}"
    try:
        state = int(fields.get("state", ""))
    except ValueError:
        return f"bad state {fields.get('state', '')!r}"
    try:
        chunks = [int(float(c)) for c in re.split(r"[,\s;]+", fields.get("own", "")) if c]
    except ValueError:
        return f"bad own {fields.get('own', '')!r}"
    if not chunks:
        return "no own= bits"
    if any(c < 0 or c >= 1 << 16 for c in chunks):
        return f"own chunk outside 16 bits: {fields.get('own', '')!r}"
    return state, who, [bool(c >> i & 1) for c in chunks for i in range(16)]


def parse_pc_line(line: str, tag: str | None = None) -> tuple[int, str, list[bool]] | None:
    """``LLMB|v5|pc|state=64|own=<c0>,<c1>,...`` -> (state, tag, bits).

    The PLAN's format (Track 5 decision 2, research-map-images.md section 4) carries no tag: the
    country whose ROOT ran the check is the one the caller reads the log for, so pass ``tag``.
    A ``tag=`` field on the line, if the mod adds one, wins over the caller's. ``own`` is a list
    of 16-bit chunks (comma, dot or space separated); bit ``i`` of chunk ``j`` is province
    ``16*j + i`` of the state in the order its ``history/states`` file lists them; a set bit
    means that country controls the province. Anything else returns None; use
    :func:`parse_pc_lines` to learn why."""
    fields = _pc_fields(line)
    if fields is None:
        return None
    got = _pc_reading(fields, tag)
    return None if isinstance(got, str) else got


class PcLines(dict):
    """State -> (tag, bits), the newest reading per state, plus the ``pc`` lines refused.

    ``rejected`` holds (reason, line) for each ``pc`` line that could not be read, so a format
    mismatch with the mod is reported (render_set writes it to INDEX.md) instead of vanishing."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.rejected: list[tuple[str, str]] = []


def parse_pc_lines(lines: Iterable[str], tag: str | None = None) -> PcLines:
    """The newest ``pc`` reading per state; refused ``pc`` lines are counted in ``.rejected``
    and logged once per call. ``tag``: the country the log's ROOT is (see :func:`parse_pc_line`)."""
    out = PcLines()
    for line in lines:
        fields = _pc_fields(line)
        if fields is None:
            continue
        got = _pc_reading(fields, tag)
        if isinstance(got, str):
            out.rejected.append((got, line.strip()[-200:]))
            continue
        out[got[0]] = (got[1], got[2])
    if out.rejected:
        _log.warning("mapmodes: %d pc line(s) refused, first: %s", len(out.rejected), out.rejected[0][0])
    return out


_LIVE = re.compile(r"(?:\[(?P<date>\d+\.\d+\.\d+(?:\.\d+)?)\][^\n]*?)?"
                   r"LLMB\|v\d+\|(?P<kind>div|ctl)\|(?P<fields>[^\r\n]*)")


def live_ctl_from_lines(lines: Iterable[str], since: str | None = None) -> tuple[dict[int, str], str | None]:
    """State -> controller from the mod's log lines, newest wins, and the newest line date.

    Reads ``div`` lines (``state=``, ``ctl=``) and ``ctl`` lines (``state=``, ``to=``). Only the
    state and its controller are taken: control is public, but ``div``'s ``foe=`` counts every
    enemy division in the state, which a person does not see, so it never reaches a map. Lines
    dated on or before ``since`` (the save's date) are skipped: the save already has them.
    For Track 3 when live_front's reader is not wired; its StateControl values work too."""
    floor = map_snapshots.day_number(since) * 24 + _hour(since) if since else None
    out: dict[int, str] = {}
    newest: str | None = None
    newest_n = -1
    for line in lines:
        m = _LIVE.search(line)
        if not m:
            continue
        date = m.group("date")
        if date and floor is not None:
            try:
                if map_snapshots.day_number(date) * 24 + _hour(date) <= floor:
                    continue
            except ValueError:
                continue
        fields = dict(part.split("=", 1) for part in m.group("fields").split("|") if "=" in part)
        tag = (fields.get("ctl") if m.group("kind") == "div" else fields.get("to")) or ""
        try:
            state = int(fields.get("state", ""))
        except ValueError:
            continue
        if not re.fullmatch(r"[A-Z][A-Z0-9]{2}", tag.strip().upper()):
            continue
        out[state] = tag.strip().upper()
        if date:
            try:
                n = map_snapshots.day_number(date) * 24 + _hour(date)
            except ValueError:
                continue
            if n > newest_n:
                newest, newest_n = date, n
    return out, newest


_ISO = re.compile(r"\s*(\d{1,4})-(\d{1,2})-(\d{1,2})(?:[T ](\d{1,2})(?::\d{2}){0,2})?\s*")


def hoi4_date(value: Any) -> str | None:
    """A live date in the game's dotted form, as the ring and the titles use it.

    Takes a HOI4 date (``1941.5.2`` or ``1941.05.02.24``, returned as given), an ISO date
    (``1941-05-02``, what live_front's ``LiveFront.date`` and ``StateControl.since`` carry), a
    live_front ``Stamp`` tuple ``(year, month, day[, hour])`` or a ``datetime.date``. None or ""
    gives None; anything else raises ValueError naming the value."""
    if value is None or value == "":
        return None
    if isinstance(value, (tuple, list)):
        if not 3 <= len(value) <= 4 or not all(isinstance(v, int) for v in value):
            raise ValueError(f"live_date: not a date stamp: {value!r}")
        out = ".".join(str(int(v)) for v in value)
    elif hasattr(value, "year") and hasattr(value, "month") and hasattr(value, "day"):
        out = f"{value.year}.{value.month}.{value.day}"
        if getattr(value, "hour", None) is not None:
            out += f".{value.hour}"
    else:
        text = str(value).strip()
        m = _ISO.fullmatch(text)
        if m:
            out = f"{int(m.group(1))}.{int(m.group(2))}.{int(m.group(3))}"
            if m.group(4) is not None:
                out += f".{int(m.group(4))}"
        else:
            out = text
    if not re.fullmatch(r"\d{1,4}\.\d{1,2}\.\d{1,2}(?:\.\d{1,2})?", out):
        raise ValueError(f"live_date: not a HOI4 or ISO date: {value!r}")
    try:
        map_snapshots.day_number(out)
    except ValueError:
        raise ValueError(f"live_date: not a HOI4 or ISO date: {value!r}") from None
    return out


def _has_hour(date: str) -> bool:
    return len(str(date).split(".")) > 3


def _live_is_stale(live_date: str, save_date: str) -> bool:
    """True when the log's date is not after the save's: the save already has those lines.

    A date without an hour (ISO, or a day stamp) is only known to the day, so it is stale only
    when its day is before the save's day."""
    live_n, save_n = _hour_number(live_date), _hour_number(save_date)
    if live_n is None or save_n is None:
        return False
    if not _has_hour(live_date):
        return live_n // 24 < save_n // 24
    return live_n <= save_n


def _hour_number(date: str | None) -> int | None:
    try:
        return map_snapshots.day_number(str(date)) * 24 + _hour(str(date))
    except ValueError:
        return None


def _hour(date: str) -> int:
    parts = str(date).split(".")
    return int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0


def _ctl_tag(value: Any) -> str | None:
    if isinstance(value, str):
        return value.upper() or None
    if getattr(value, "source", None) == "save":
        # live_front's StateControl seeded from a save: the save passed here is the authority
        return None
    tag = getattr(value, "controller", None) or getattr(value, "ctl", None)
    return str(tag).upper() if tag else None


def live_changes(save: SaveMap, live_ctl: Mapping[int, Any] | None) -> list[int]:
    """The states whose live controller differs from the save's: what the log really moved.

    live_front's full ``LiveFront.control`` mapping can be passed as it is: entries with
    ``source == "save"`` and entries that agree with the save are not counted."""
    out = []
    for sid, value in (live_ctl or {}).items():
        tag = _ctl_tag(value)
        if tag and tag != save.state_ctl.get(int(sid), save.state_owner.get(int(sid))):
            out.append(int(sid))
    return sorted(out)


def controller_array(save: SaveMap, layer, live_ctl: Mapping[int, Any] | None = None,
                     live_pc: Mapping[int, tuple[str, Sequence[bool]]] | None = None
                     ) -> tuple[dict[int, str], dict[int, str]]:
    """(province -> controller, province -> owner) for every land province with an owner,
    with the live overlay applied. This is what the ring keeps per day.

    A live state controller that differs from the save's state controller repaints the whole
    state (the log only knows the state); one that agrees keeps the save's province detail.
    ``pc`` bits then set individual provinces."""
    ctl: dict[int, str] = {}
    own: dict[int, str] = {}
    for sid, state in layer.states.items():
        owner = save.state_owner.get(sid)
        if not owner:
            continue
        for p in state.provinces:
            prov = layer.provinces.get(p)
            if prov is None or prov.kind != "land":
                continue
            own[p] = owner
            ctl[p] = save.prov_ctl.get(p, owner)
    for sid, value in (live_ctl or {}).items():
        tag = _ctl_tag(value)
        state = layer.states.get(int(sid))
        if not tag or state is None:
            continue
        if tag == save.state_ctl.get(int(sid), save.state_owner.get(int(sid))):
            continue
        for p in state.provinces:
            if p in ctl:
                ctl[p] = tag
    for sid, (tag, bits) in (live_pc or {}).items():
        state = layer.states.get(int(sid))
        if state is None:
            continue
        owner = save.state_owner.get(int(sid))
        others = [ctl[p] for p in state.provinces if p in ctl and ctl[p] != tag]
        fallback = others[0] if others else (owner if owner and owner != tag else None)
        for i, p in enumerate(state.provinces):
            if p not in ctl or i >= len(bits):
                continue
            if bits[i]:
                ctl[p] = tag
            elif ctl[p] == tag and fallback:
                ctl[p] = fallback
    return ctl, own


# --- game files -----------------------------------------------------------------------------

_LAYERS: dict[str, Any] = {}
_LOC: dict[str, dict[str, str]] = {}
_COLOURS: dict[str, dict[str, tuple[int, int, int]]] = {}


def _need_libs():
    try:
        import numpy as np
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:  # pragma: no cover - the core install has neither
        raise MapUnavailable("map images need numpy and Pillow (pip install numpy pillow)") from exc
    return np, Image, ImageDraw, ImageFont


def _default_playset():
    from .identifiers import Playset
    from .paths import find_game_dir
    game = find_game_dir(Path(os.environ["HOI4_GAME_DIR"]) if os.environ.get("HOI4_GAME_DIR") else None)
    if game is None:
        raise MapUnavailable("no HOI4 install found: set HOI4_GAME_DIR")
    return Playset.from_paths(game)


def _playset_key(playset) -> str:
    return "|".join([str(playset.game_dir)] + [str(m.path) for m in playset.mods])


def _layer_for(playset, layer=None):
    if layer is not None:
        return layer
    from .mapdata import MapLayer
    key = _playset_key(playset)
    if key not in _LAYERS:
        _LAYERS[key] = MapLayer.load(playset)
    return _LAYERS[key]


def default_cache_dir() -> Path:
    if os.environ.get("HOI4_MAP_CACHE"):
        return Path(os.environ["HOI4_MAP_CACHE"])
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "hoi4-harness" / "mapcache"
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "hoi4-harness" / "mapcache"


def _hsv(h: float, s: float, v: float) -> tuple[int, int, int]:
    if h > 1 or s > 1 or v > 1:          # hsv360 { 0-360 0-100 0-100 }
        h, s, v = h / 360, s / 100, v / 100
    r, g, b = colorsys.hsv_to_rgb(h, s, v)
    return round(r * 255), round(g * 255), round(b * 255)


_COLOR_ENTRY = re.compile(r"^\s*(\w{3})\s*=\s*\{(.*?)^\s*\}", re.S | re.M)
_COLOR_VAL = re.compile(r"\b(color_ui|color)\s*=\s*(rgb|hsv360|hsv)?\s*\{\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)")


def country_colours(playset) -> dict[str, tuple[int, int, int]]:
    """Tag -> map colour from ``common/countries/colors.txt`` (``color_ui`` first, as the map
    mode uses; rgb or hsv)."""
    key = _playset_key(playset)
    if key in _COLOURS:
        return _COLOURS[key]
    from .mapdata import resolve_file
    out: dict[str, tuple[int, int, int]] = {}
    path = resolve_file(playset, "common/countries/colors.txt")
    if path is not None:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        text = re.sub(r"#[^\n]*", "", text)
        for m in _COLOR_ENTRY.finditer(text):
            vals = {v.group(1): v for v in _COLOR_VAL.finditer(m.group(2))}
            v = vals.get("color_ui") or vals.get("color")
            if v is None:
                continue
            a, b, c = float(v.group(3)), float(v.group(4)), float(v.group(5))
            kind = (v.group(2) or "rgb").lower()
            if kind == "rgb":
                rgb = (int(a), int(b), int(c))
            elif kind == "hsv360":
                rgb = _hsv(a, b, c) if max(a, b, c) > 1 else _hsv(a * 360, b * 100, c * 100)
            else:
                rgb = _hsv(a, b, c)
            out[m.group(1)] = tuple(max(0, min(255, x)) for x in rgb)
    _COLOURS[key] = out
    return out


def _fallback_colour(tag: str) -> tuple[int, int, int]:
    h = zlib.crc32(tag.encode()) % 360
    return _hsv(h, 45, 75)


_LOC_LINE = re.compile(r'^\s*((?:STATE|VICTORY_POINTS)_\d+):\d*\s*"([^"\n]*)"', re.M)


def place_names(playset) -> dict[str, str]:
    """``STATE_<id>`` / ``VICTORY_POINTS_<province>`` -> English name."""
    key = _playset_key(playset)
    if key in _LOC:
        return _LOC[key]
    found: dict[str, str] = {}
    try:
        files = [p for p in playset.layered("localisation", "*.yml") if "english" in p.as_posix().lower()]
        files.sort(key=lambda p: "replace" in p.parent.parts)
        for path in files:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            if "STATE_" not in text and "VICTORY_POINTS_" not in text:
                continue
            for k, v in _LOC_LINE.findall(text):
                found[k] = v
    except OSError:
        found = {}
    _LOC[key] = found
    return found


@dataclass
class Raster:
    pid: Any            # (H/step, W/step) uint16 province ids
    step: int
    width: int          # full map width/height in pixels
    height: int
    n: int
    land: Any           # bool[n]
    lake: Any           # bool[n]
    state: Any          # int32[n], 0 = none


_RASTERS: dict[str, Raster] = {}


def load_raster(layer, cache_dir: Path | None = None) -> Raster:
    """The decimated province-id raster, built once per map and cached as .npy."""
    np, Image, _, _ = _need_libs()
    key = layer.cache_key or "nokey"
    if key in _RASTERS:
        return _RASTERS[key]
    cache = Path(cache_dir) if cache_dir else default_cache_dir()
    path = cache / f"pid-{key}-s{DECIMATE}.npy"
    pid = None
    if path.is_file():
        try:
            pid = np.load(path)
        except (OSError, ValueError):
            pid = None
    if pid is None:
        bmp_path = getattr(layer, "_bmp_path", None)
        if bmp_path is None:
            raise MapUnavailable("the map layer has no provinces.bmp")
        img = np.asarray(Image.open(bmp_path).convert("RGB"))[::DECIMATE, ::DECIMATE]
        packed = ((img[..., 0].astype(np.uint32) << 16) | (img[..., 1].astype(np.uint32) << 8)
                  | img[..., 2].astype(np.uint32))
        lut = np.zeros(1 << 24, dtype=np.uint16)
        for prov in layer.provinces.values():
            if 0 < prov.id < 65536:
                lut[prov.colour] = prov.id
        pid = lut[packed]
        try:
            cache.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".pid.", suffix=".npy", dir=cache)
            with os.fdopen(fd, "wb") as fh:
                np.save(fh, pid)
            os.replace(tmp, path)
        except OSError:
            pass
    n = max(int(pid.max()), max(layer.provinces, default=0)) + 1
    land = np.zeros(n, dtype=bool)
    lake = np.zeros(n, dtype=bool)
    for p, prov in layer.provinces.items():
        if p < n:
            land[p] = prov.kind == "land"
            lake[p] = prov.kind == "lake"
    state = np.zeros(n, dtype=np.int32)
    for sid, st in layer.states.items():
        for p in st.provinces:
            if 0 <= p < n:
                state[p] = sid
    r = Raster(pid, DECIMATE, layer.width or pid.shape[1] * DECIMATE,
               layer.height or pid.shape[0] * DECIMATE, n, land, lake, state)
    _RASTERS[key] = r
    return r


# --- the scene: one save + overlay, shared by every mode -------------------------------------


@dataclass
class _Static:
    layer: Any
    raster: Raster
    colours: dict[str, tuple[int, int, int]]
    names: dict[str, str]
    playset: Any = None


class _Scene:
    def __init__(self, save: SaveMap, tag: str, static: _Static,
                 live_ctl=None, live_pc=None, live_date: str | None = None):
        np = _need_libs()[0]
        self.np = np
        self.save, self.tag, self.st = save, tag.upper(), static
        self.stale_live = False
        live_date = hoi4_date(live_date)
        if live_date and _live_is_stale(live_date, save.date):
            # log lines older than the save describe a map the save has already replaced
            live_ctl, live_pc, live_date, self.stale_live = None, None, None, True
        self.live_date = live_date
        #: states the log moved away from the save's controller (not every entry passed)
        self.live_states = live_changes(save, live_ctl)
        self.live_pc_states = sorted(int(s) for s in (live_pc or {}))
        self.ctl_map, self.own_map = controller_array(save, static.layer, live_ctl, live_pc)
        r = static.raster
        tags = sorted(set(self.ctl_map.values()) | set(self.own_map.values()) | {self.tag})
        self.tags = ["---"] + tags
        self.ti = {t: i for i, t in enumerate(self.tags)}
        self.ctl = np.zeros(r.n, dtype=np.int32)
        self.own = np.zeros(r.n, dtype=np.int32)
        for p, t in self.ctl_map.items():
            if p < r.n:
                self.ctl[p] = self.ti[t]
        for p, t in self.own_map.items():
            if p < r.n:
                self.own[p] = self.ti[t]
        self.enemies = {t for t in save.enemies_of(self.tag)}
        fac = save.faction_of(self.tag)
        self.side = {self.tag} | (set(fac.members) if fac else set())
        self.side -= self.enemies
        self.me_i = self.ti[self.tag]
        self.side_i = [self.ti[t] for t in self.side if t in self.ti]
        self.en_i = [self.ti[t] for t in self.enemies if t in self.ti]
        self.pal = np.array([(150, 150, 150)] + [static.colours.get(t) or _fallback_colour(t)
                                                 for t in tags], dtype=np.uint8)
        self.crop = self._theatre()
        self._samples: dict[tuple, Any] = {}

    @property
    def date(self) -> str:
        return self.live_date or self.save.date

    # crop -------------------------------------------------------------------------------
    def _theatre(self) -> tuple[int, int, int, int]:
        """Bounding box (full-map pixels) of the country's fronts with its enemies (2nd-98th
        percentile of front pixels) joined with the bulk of its land (10th-90th percentile of
        its province centres), padded 25%."""
        np, r = self.np, self.st.raster
        sub = r.pid[::2, ::2]
        f = r.step * 2
        lm = r.land[sub]
        cm = self.ctl[sub]
        # the bulk of the country by province, not by pixel: a few huge desert provinces
        # (Rio de Oro for SPR) must not drag the crop away from the provinces that matter
        provs = self.st.layer.provinces
        cx, cy = [], []
        for p in sorted(set(q for q, t in self.ctl_map.items() if t == self.tag)
                        | set(q for q, t in self.own_map.items() if t == self.tag)):
            prov = provs.get(p)
            if prov is not None and prov.pixels:
                cx.append(prov.centroid[0] / f)
                cy.append(prov.centroid[1] / f)
        if not cx:
            return 0, 0, r.width, r.height
        xs_all = [np.percentile(cx, 10), np.percentile(cx, 90)]
        ys_all = [np.percentile(cy, 10), np.percentile(cy, 90)]
        if self.en_i:
            me_m = np.isin(cm, self.side_i) & lm
            en_m = np.isin(cm, self.en_i) & lm
            fr = np.zeros_like(me_m)
            fr[:, 1:] |= (me_m[:, 1:] & en_m[:, :-1]) | (en_m[:, 1:] & me_m[:, :-1])
            fr[1:, :] |= (me_m[1:, :] & en_m[:-1, :]) | (en_m[1:, :] & me_m[:-1, :])
            # the country's own fronts decide the theatre, not a far ally's
            mine_c = cm == self.me_i
            own_fr = fr & (mine_c | np.roll(mine_c, 1, 0) | np.roll(mine_c, 1, 1))
            fy, fx = np.nonzero(own_fr if own_fr.any() else fr)
            if len(fx):
                xs_all += [np.percentile(fx, 2), np.percentile(fx, 98)]
                ys_all += [np.percentile(fy, 2), np.percentile(fy, 98)]
        return self._pad(f * min(xs_all), f * min(ys_all), f * max(xs_all), f * max(ys_all))

    def _pad(self, bx0, by0, bx1, by1) -> tuple[int, int, int, int]:
        r = self.st.raster
        px, py = max(160, 0.25 * (bx1 - bx0)), max(110, 0.25 * (by1 - by0))
        x0, x1 = _span(bx0 - px, bx1 + px, MIN_CROP[0], r.width)
        y0, y1 = _span(by0 - py, by1 + py, MIN_CROP[1], r.height)
        return x0, y0, x1, y1

    def union_crop(self, provinces: Iterable[int]) -> tuple[int, int, int, int]:
        """The theatre widened to take in ``provinces`` (momentum changes)."""
        boxes = [self.st.layer.provinces[p].bbox for p in provinces
                 if p in self.st.layer.provinces and self.st.layer.provinces[p].pixels]
        if not boxes:
            return self.crop
        x0, y0, x1, y1 = self.crop
        bx0 = min(min(b[0] for b in boxes), x0)
        by0 = min(min(b[1] for b in boxes), y0)
        bx1 = max(max(b[2] for b in boxes), x1)
        by1 = max(max(b[3] for b in boxes), y1)
        if (bx0, by0, bx1, by1) == (x0, y0, x1, y1):
            return self.crop
        r = self.st.raster
        return (max(0, bx0 - 60), max(0, by0 - 60), min(r.width, bx1 + 60), min(r.height, by1 + 60))

    def sample(self, crop, width, height):
        """Province ids at output resolution (nearest neighbour)."""
        key = (crop, width, height)
        if key not in self._samples:
            np, r = self.np, self.st.raster
            x0, y0, x1, y1 = crop
            xs = ((x0 + (np.arange(width) + 0.5) * (x1 - x0) / width) / r.step).astype(np.int64)
            ys = ((y0 + (np.arange(height) + 0.5) * (y1 - y0) / height) / r.step).astype(np.int64)
            xs = np.clip(xs, 0, r.pid.shape[1] - 1)
            ys = np.clip(ys, 0, r.pid.shape[0] - 1)
            self._samples[key] = r.pid[ys[:, None], xs[None, :]]
        return self._samples[key]


def _span(a: float, b: float, least: int, limit: int) -> tuple[int, int]:
    """[a, b) widened about its middle to at least ``least`` (shifted to stay on the map) and
    clipped to [0, limit)."""
    if b - a < least:
        mid = (a + b) / 2
        a, b = mid - least / 2, mid + least / 2
        if a < 0:
            a, b = 0, b - a
        if b > limit:
            a, b = a - (b - limit), limit
    return max(0, int(a)), min(limit, int(b))


def output_size(crop_w: float, crop_h: float, header_h: int = 0, long_side: int = LONG_SIDE,
                max_tokens: int = MAX_TOKENS) -> tuple[int, int]:
    """Map area size for a crop: long side ``long_side`` (at most 1568), upscale at most 1.5x,
    and the whole image (with its header) within ``max_tokens``."""
    long_side = min(long_side, LONG_SIDE_CAP)
    scale = min(UPSCALE_CAP, long_side / max(crop_w, crop_h, 1))
    w, h = crop_w * scale, crop_h * scale
    budget = max_tokens * 750
    if w * (h + header_h) > budget:
        # solve w*(h+H) = budget for a common factor k on (w, h): k^2 wh + k wH = budget
        a, b = w * h, w * header_h
        k = (-b + (b * b + 4 * a * budget) ** 0.5) / (2 * a)
        w, h = w * k, h * k
    return max(64, int(w)), max(48, int(h))


# --- drawing --------------------------------------------------------------------------------

_FONTS: dict[int, Any] = {}


def _font(size: int):
    if size in _FONTS:
        return _FONTS[size]
    _, _, _, ImageFont = _need_libs()
    font = None
    for name in ("arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"):
        try:
            font = ImageFont.truetype(name, size)
            break
        except OSError:
            continue
    if font is None:
        try:
            font = ImageFont.load_default(size=size)
        except TypeError:  # pragma: no cover - Pillow < 10.1
            font = ImageFont.load_default()
    _FONTS[size] = font
    return font


def _edges(np, a, mask=None):
    """True where a pixel differs from its right or lower neighbour (both in ``mask``)."""
    out = np.zeros(a.shape, dtype=bool)
    h = a[:, 1:] != a[:, :-1]
    v = a[1:, :] != a[:-1, :]
    if mask is not None:
        h &= mask[:, 1:] & mask[:, :-1]
        v &= mask[1:, :] & mask[:-1, :]
    out[:, 1:] |= h
    out[1:, :] |= v
    return out


def _dilate(np, m):
    out = m.copy()
    out[1:] |= m[:-1]
    out[:-1] |= m[1:]
    out[:, 1:] |= m[:, :-1]
    out[:, :-1] |= m[:, 1:]
    return out


def _dim(np, rgb, mask, keep: float = 0.35, toward: float = 150):
    rgb[mask] = (rgb[mask] * keep + toward * (1 - keep)).astype(np.uint8)


_ANCHORS: dict[str, dict[int, tuple[float, float]]] = {}
_VP_ROW = re.compile(r"^(\d+);38;(-?[\d.]+);-?[\d.]+;(-?[\d.]+);", re.M)


def _vp_anchors(layer) -> dict[int, tuple[float, float]]:
    """Province -> where the game draws its victory point (unitstacks type 38), in map pixels.
    A regex over just those rows: MapLayer's full unitstacks parse takes ~4 s, this ~0.1 s."""
    key = layer.cache_key or str(id(layer))
    if key not in _ANCHORS:
        out: dict[int, tuple[float, float]] = {}
        path = getattr(layer, "_stacks_path", None)
        try:
            text = Path(path).read_text(encoding="utf-8-sig", errors="replace") if path else ""
        except OSError:
            text = ""
        for m in _VP_ROW.finditer(text):
            out[int(m.group(1))] = (float(m.group(2)), layer.height - float(m.group(3)))
        _ANCHORS[key] = out
    return _ANCHORS[key]


class _Labels:
    """Text placement with collision avoidance."""

    def __init__(self, draw, width, height, top):
        self.d, self.w, self.h, self.top = draw, width, height, top
        self.boxes: list[tuple[int, int, int, int]] = []

    def free(self, box) -> bool:
        x0, y0, x1, y1 = box
        if x0 < 0 or y0 < self.top or x1 > self.w or y1 > self.h:
            return False
        return all(x1 <= a or x0 >= c or y1 <= b or y0 >= d for a, b, c, d in self.boxes)

    def put(self, x, y, text, font, fill=(255, 255, 255), stroke=(0, 0, 0), anchor="mm",
            tries=((0, 0), (0, -14), (0, 14), (-24, 0), (24, 0), (0, -28), (0, 28))) -> bool:
        for dx, dy in tries:
            box = self.d.textbbox((x + dx, y + dy), text, font=font, anchor=anchor, stroke_width=2)
            box = (box[0] - 1, box[1] - 1, box[2] + 1, box[3] + 1)
            if self.free(box):
                self.d.text((x + dx, y + dy), text, font=font, fill=fill, anchor=anchor,
                            stroke_width=2, stroke_fill=stroke)
                self.boxes.append(box)
                return True
        return False


@dataclass
class _Drawn:
    image: Any
    width: int
    height: int
    header_h: int
    grid: tuple[int, int]
    crop: tuple[int, int, int, int]
    sub: Any
    sidecar_rows: dict[int, str]
    legend: str
    title: str
    stats: list[str]
    extra_lines: list[str] = field(default_factory=list)


def _legend_lines(draw, text: str, font, width: int) -> list[str]:
    avg = max(5, draw.textlength("abcdefghijKLMNOP", font=font) / 16)
    return textwrap.wrap(text, width=max(20, int((width - 12) / avg))) or [""]


def _paint(scene: _Scene, mode: str, window: Window | None = None,
           long_side: int = LONG_SIDE, max_tokens: int = MAX_TOKENS) -> _Drawn:
    np, Image, ImageDraw, _ = _need_libs()
    st, save, r = scene.st, scene.save, scene.st.raster
    stats: list[str] = []
    prev_ctl = None
    crop = scene.crop
    if mode == "momentum":
        if window is None:
            raise NoMomentum("momentum needs a previous snapshot")
        prev_ctl = np.zeros(r.n, dtype=np.int32)
        for p, t in window.old_ctl.items():
            if p < r.n:
                if t not in scene.ti:
                    scene.ti[t] = len(scene.tags)
                    scene.tags.append(t)
                    scene.pal = np.vstack([scene.pal, np.array([st.colours.get(t) or _fallback_colour(t)],
                                                               dtype=np.uint8)])
                prev_ctl[p] = scene.ti[t]
        land = r.land
        gained = land & (scene.ctl == scene.me_i) & (prev_ctl != scene.me_i) & (prev_ctl > 0)
        lost = land & (scene.ctl != scene.me_i) & (prev_ctl == scene.me_i) & (scene.ctl > 0)
        moved = land & (scene.ctl != prev_ctl) & ~gained & ~lost & (prev_ctl > 0) & (scene.ctl > 0)
        stats.append(f"{int(gained.sum())} provinces gained by {scene.tag}, {int(lost.sum())} lost, "
                     f"{int(moved.sum())} changed hands between others (whole map)")
        changed_p = np.nonzero(gained | lost)[0].tolist()
        crop = scene.union_crop(changed_p)
    font, small, big = _font(13), _font(11), _font(16)
    tmp = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    title, legend, swatches = _title_legend(scene, mode, window)
    cw, ch = crop[2] - crop[0], crop[3] - crop[1]
    # header height depends on the wrapped legend, which depends on the width: two passes
    w0, _ = output_size(cw, ch, 60, long_side, max_tokens)
    lines = _legend_lines(tmp, legend, font, w0)
    header_h = 26 + 17 * len(lines) + (20 if swatches else 0) + 4
    W, H = output_size(cw, ch, header_h, long_side, max_tokens)
    lines = _legend_lines(tmp, legend, font, W)
    header_h = 26 + 17 * len(lines) + (20 if swatches else 0) + 4

    sub = scene.sample(crop, W, H)
    lsub = r.land[sub]
    csub = scene.ctl[sub]
    osub = scene.own[sub]
    if mode == "political":
        rgb = scene.pal[osub]
    elif mode == "factions":
        fpal = np.zeros((len(scene.tags) + 1, 3), dtype=np.uint8)
        fpal[:] = NO_FACTION
        for f in save.factions:
            for t in f.members:
                if t in scene.ti:
                    fpal[scene.ti[t]] = f.color
        rgb = fpal[osub]
    elif mode == "infrastructure":
        level = np.zeros(r.n, dtype=np.float32)
        for p, sid in enumerate(r.state.tolist()):
            if sid and r.land[p]:
                level[p] = save.infra.get(sid, 0)
        ramp = np.array([(247, 244, 214), (230, 214, 150), (205, 190, 110), (160, 180, 110),
                         (110, 165, 120), (70, 145, 130), (50, 120, 140), (45, 95, 140),
                         (40, 70, 130), (35, 50, 110), (30, 35, 90)], dtype=np.uint8)
        rgb = ramp[np.clip(level[sub].astype(np.int64), 0, 10)]
    else:
        rgb = scene.pal[csub]
    rgb = np.ascontiguousarray(rgb)
    if mode in ("control", "momentum"):
        focus = scene.side_i + scene.en_i
        neutral = lsub & ~np.isin(csub, focus) & (osub != scene.me_i)
        _dim(np, rgb, neutral)
    if mode == "control":
        occ = (csub != osub) & lsub & (osub > 0)
        yy, xx = np.indices(sub.shape)
        stripe = ((xx + yy) // 5) % 2 == 0
        hit = occ & stripe
        rgb[hit] = scene.pal[osub[hit]]
    if mode == "momentum":
        rgb = (rgb.astype(np.float32) * 0.45 + 120).astype(np.uint8)
        g, lo, mv = gained[sub], lost[sub], moved[sub]
        rgb[mv] = MOVED
        rgb[g] = GAINED
        rgb[lo] = LOST
    sea = ~lsub
    rgb[sea] = SEA
    rgb[sea & r.lake[sub]] = LAKE
    wasteland = lsub & (osub == 0)
    rgb[wasteland] = WASTE

    # borders
    if mode in ("political", "factions"):
        b = _edges(np, osub, lsub)
        rgb[b] = (rgb[b] * 0.45).astype(np.uint8)
    elif mode == "infrastructure":
        ssub = r.state[sub]
        b = _edges(np, ssub, lsub)
        rgb[b] = (rgb[b] * 0.7).astype(np.uint8)
        b = _edges(np, osub, lsub)
        rgb[b] = (40, 40, 40)
    else:
        b = _edges(np, csub, lsub)
        rgb[b] = (rgb[b] * 0.5).astype(np.uint8)
    coast = _edges(np, lsub)
    rgb[coast] = (20, 22, 30)
    if mode in ("control", "momentum") and scene.en_i:
        me = np.isin(csub, scene.side_i) & lsub
        en = np.isin(csub, scene.en_i) & lsub
        fh = (me[:, 1:] & en[:, :-1]) | (en[:, 1:] & me[:, :-1])
        fv = (me[1:, :] & en[:-1, :]) | (en[1:, :] & me[:-1, :])
        front = np.zeros(sub.shape, bool)
        front[:, 1:] |= fh
        front[1:, :] |= fv
        rgb[_dilate(np, front)] = (0, 0, 0)

    canvas = Image.new("RGB", (W, H + header_h), (0, 0, 0))
    canvas.paste(Image.fromarray(rgb), (0, header_h))
    d = ImageDraw.Draw(canvas)
    sx, sy = W / cw, H / ch

    def to_out(x, y):
        return (x - crop[0]) * sx, (y - crop[1]) * sy + header_h

    if mode == "infrastructure":
        _draw_rails(d, scene, crop, to_out, W, H, header_h)
    labels = _Labels(d, W, H + header_h, header_h)
    # victory points: the biggest first
    vps = sorted(((v, p) for p, v in save.vp.items() if v >= 1), reverse=True)
    anchors = _vp_anchors(st.layer)
    shown = 0
    for v, p in vps:
        prov = st.layer.provinces.get(p)
        if prov is None or not prov.pixels:
            continue
        x, y = anchors.get(p) or prov.centroid
        if not (crop[0] <= x < crop[2] and crop[1] <= y < crop[3]):
            continue
        if shown >= 24 or (v < 5 and shown >= 10):
            break
        ox, oy = to_out(x, y)
        name = st.names.get(f"VICTORY_POINTS_{p}")
        if not name:
            continue
        text = f"{name} {int(v)}" if v >= 10 else name
        if labels.put(ox + 4, oy, text, small, anchor="lm", tries=((0, 0), (-8, -10), (-8, 10))):
            d.rectangle((ox - 2, oy - 2, ox + 2, oy + 2), fill=(255, 255, 255), outline=(0, 0, 0))
            shown += 1
    # country tags at the middle of each large region they hold in the crop
    by = osub if mode in ("political", "factions", "infrastructure") else csub
    counts = np.bincount(by[lsub].ravel(), minlength=len(scene.tags))
    min_px = max(900, int(0.004 * lsub.sum()))
    order = np.argsort(-counts)
    yy, xx = np.nonzero(lsub[::4, ::4])
    bsmall = by[::4, ::4][yy, xx]
    for k in order:
        if counts[k] < min_px or k == 0:
            break
        sel = bsmall == k
        if not sel.any():
            continue
        px, py = xx[sel] * 4, yy[sel] * 4
        mx, my = np.median(px), np.median(py)
        i = int(np.argmin((px - mx) ** 2 + (py - my) ** 2))
        labels.put(float(px[i]), float(py[i]) + header_h, scene.tags[k],
                   big if k == scene.me_i else font)
    # header
    d.rectangle((0, 0, W, header_h - 1), fill=(0, 0, 0))
    d.text((6, 4), title, fill=(255, 255, 255), font=big)
    y = 24
    for line in lines:
        d.text((6, y), line, fill=(220, 220, 220), font=font)
        y += 17
    if swatches:
        x = 6
        for colour, label in swatches:
            if x > W - 60:
                break
            d.rectangle((x, y + 3, x + 12, y + 15), fill=colour, outline=(255, 255, 255))
            d.text((x + 16, y + 1), label, fill=(230, 230, 230), font=font)
            x += 26 + int(d.textlength(label, font=font))
    # grid, so the model can name a place
    gx = max(4, min(16, round(W / 140)))
    gy = max(2, min(16, round(H / 140)))
    for i in range(1, gx):
        x = i * W // gx
        d.line((x, header_h, x, H + header_h), fill=(235, 235, 235), width=1)
    for j in range(1, gy):
        y = header_h + j * H // gy
        d.line((0, y, W, y), fill=(235, 235, 235), width=1)
    for i in range(gx):
        for j in range(gy):
            d.text((i * W // gx + 3, header_h + j * H // gy + 2), f"{chr(65 + i)}{j + 1}",
                   fill=(255, 255, 255), font=small, stroke_width=1, stroke_fill=(0, 0, 0))
    rows = _state_cells(scene, mode, sub, lsub, gx, gy, W, H, window)
    extra = []
    if mode == "factions":
        shown = {scene.tags[k] for k in np.unique(osub[lsub]).tolist() if k}
        for f in save.factions:
            members = [t for t in f.members if t in shown]
            if members:
                extra.append(f"Faction {f.name} (leader {f.leader}): {', '.join(members)}.")
    return _Drawn(canvas, W, H + header_h, header_h, (gx, gy), crop, sub, rows, legend, title, stats, extra)


def _title_legend(scene: _Scene, mode: str, window: Window | None):
    save = scene.save
    date = scene.date
    live = ""
    if scene.live_date and scene.live_date != save.date:
        if scene.live_states:
            live = f"; live control for {len(scene.live_states)} states from the log, save {save.date}"
        elif scene.live_pc_states:
            live = (f"; live province control for {len(scene.live_pc_states)} states from the log, "
                    f"save {save.date}")
        else:
            live = f"; log read to {scene.live_date}: no control change since the save {save.date}"
    swatches: list[tuple[tuple[int, int, int], str]] = []
    enemies = ", ".join(sorted(scene.enemies)) or "none"
    if mode == "control":
        title = f"CONTROL  {scene.tag}  {date}"
        legend = (f"Colour = controller; stripes = occupied (owner's colour); black line = front of "
                  f"{scene.tag} and its faction against its enemies: {enemies}. Neutrals dimmed{live}.")
    elif mode == "momentum":
        assert window is not None
        title = f"MOMENTUM  {scene.tag}  {window.old_date} -> {date}  ({window.days} days)"
        legend = (f"Control changes over {window.days} days. Black line = current front against: {enemies}"
                  f"{live}.")
        swatches = [(GAINED, f"gained by {scene.tag}"), (LOST, f"lost by {scene.tag}"),
                    (MOVED, "changed hands between others")]
    elif mode == "political":
        title = f"POLITICAL  {scene.tag}  {save.date}"
        legend = "Colour = owner (who holds the state by right, not who occupies it)."
    elif mode == "factions":
        title = f"FACTIONS  {scene.tag}  {save.date}"
        legend = "Colour = faction of the owner; grey = in no faction."
        swatches = [(f.color, f"{f.name} ({f.leader})") for f in save.factions if f.members]
    else:
        title = f"INFRASTRUCTURE  {scene.tag}  {save.date}"
        legend = ("Shade = state infrastructure level 0 (pale) to 10 (dark blue); lines = railways "
                  "(thicker = higher level); white squares = supply hubs. Dark lines = country borders.")
    return title, legend, swatches


def _draw_rails(d, scene: _Scene, crop, to_out, W, H, header_h) -> None:
    from .mapdata import resolve_file
    st = scene.st
    if st.playset is None:
        return
    path = resolve_file(st.playset, "map/railways.txt")
    provs = st.layer.provinces
    if path is not None:
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            parts = line.split("#", 1)[0].split()
            if len(parts) < 4:
                continue
            try:
                ids = [int(x) for x in parts[2:]]
                base = int(parts[0])
            except ValueError:
                continue
            for a, b in zip(ids, ids[1:], strict=False):
                pa, pb = provs.get(a), provs.get(b)
                if pa is None or pb is None:
                    continue
                la, lb = scene.save.rail.get(a), scene.save.rail.get(b)
                level = min(la, lb) if la is not None and lb is not None else (
                    base if not scene.save.rail else 0)
                if level <= 0:
                    continue
                (ax, ay), (bx, by) = pa.centroid, pb.centroid
                if not ((crop[0] <= ax < crop[2] and crop[1] <= ay < crop[3])
                        or (crop[0] <= bx < crop[2] and crop[1] <= by < crop[3])):
                    continue
                d.line((*to_out(ax, ay), *to_out(bx, by)), fill=(25, 25, 25), width=1 + (level >= 3)
                       + (level >= 5))
    for p in sorted(scene.save.supply_nodes):
        prov = provs.get(p)
        if prov is None:
            continue
        x, y = prov.centroid
        if crop[0] <= x < crop[2] and crop[1] <= y < crop[3]:
            ox, oy = to_out(x, y)
            d.rectangle((ox - 3, oy - 3, ox + 3, oy + 3), fill=(255, 255, 255), outline=(0, 0, 0))


def _state_cells(scene: _Scene, mode, sub, lsub, gx, gy, W, H, window) -> dict[int, str]:
    """Sidecar rows: grid cell -> 'id Name CTL ...' for each state, in the cell holding most of it."""
    np, r = scene.np, scene.st.raster
    ssub = r.state[sub]
    cols = (np.arange(W) * gx // W)[None, :]
    rows = (np.arange(H) * gy // H)[:, None]
    cell = (rows * gx + cols).astype(np.int64)
    mask = lsub & (ssub > 0)
    sid = ssub[mask].astype(np.int64)
    cid = np.broadcast_to(cell, sub.shape)[mask]
    G = gx * gy
    key = sid * G + cid
    counts = np.bincount(key)
    nz = np.nonzero(counts)[0]
    best: dict[int, tuple[int, int]] = {}
    for k in nz.tolist():
        s, c = divmod(k, G)
        n = int(counts[k])
        if s not in best or n > best[s][1]:
            best[s] = (c, n)
    total: dict[int, int] = {}
    for k in nz.tolist():
        total[k // G] = total.get(k // G, 0) + int(counts[k])
    by_cell: dict[int, list[tuple[int, int]]] = {}
    for s, (c, _) in best.items():
        by_cell.setdefault(c, []).append((total[s], s))
    gained = lost = None
    if mode == "momentum" and window is not None:
        gained, lost = {}, {}
        for p, (old, new) in window.changed().items():
            s = int(r.state[p]) if p < r.n else 0
            if not s:
                continue
            if new == scene.tag and old != scene.tag:
                gained[s] = gained.get(s, 0) + 1
            elif old == scene.tag and new != scene.tag:
                lost[s] = lost.get(s, 0) + 1
    out: dict[int, str] = {}
    states = scene.st.layer.states
    for c in sorted(by_cell):
        items = []
        hidden = 0
        for rank, (_, s) in enumerate(sorted(by_cell[c], reverse=True)):
            st = states.get(s)
            name = scene.st.names.get(st.name_key if st else "", "") or (st.name_key if st else f"STATE_{s}")
            owner = scene.save.state_owner.get(s, "")
            provs = [p for p in (st.provinces if st else []) if p in scene.ctl_map]
            held = {}
            for p in provs:
                held[scene.ctl_map[p]] = held.get(scene.ctl_map[p], 0) + 1
            main = max(held, key=held.get) if held else owner
            extra = ""
            if mode == "political":
                extra = owner
            elif mode == "factions":
                extra = owner          # the faction of each owner is listed once, above the grid
            elif mode == "infrastructure":
                extra = f"{owner} infra {scene.save.infra.get(s, 0)}"
            else:
                extra = main
                if owner and owner != main:
                    extra += f" (owner {owner})"
                if len(held) > 1:
                    parts = sorted(held.items(), key=lambda x: -x[1])
                    extra += " split " + "/".join(f"{t}:{n}" for t, n in parts)
                if gained is not None and (gained.get(s) or lost.get(s)):
                    extra += f" [+{gained.get(s, 0)} -{lost.get(s, 0)} provinces]"
            # the biggest states of each cell, plus every split or changed one: those are the
            # ones an order is likely to name
            if rank >= CELL_STATES and len(held) < 2 and not (
                    gained is not None and (gained.get(s) or lost.get(s))):
                hidden += 1
                continue
            items.append(f"{s} {name} {extra}".rstrip())
        out[c] = "; ".join(items) + (f"; +{hidden} smaller" if hidden else "")
    return out


def _sidecar_text(drawn: _Drawn, png: Path, mode: str) -> str:
    gx, gy = drawn.grid
    lines = [f"# {drawn.title}", "",
             f"Image: {png.name} ({drawn.width}x{drawn.height} px, about "
             f"{tokens_for(drawn.width, drawn.height)} tokens). Map crop x {drawn.crop[0]}-{drawn.crop[2]}, "
             f"y {drawn.crop[1]}-{drawn.crop[3]} (map pixels).",
             f"Legend: {drawn.legend}"]
    lines += [f"{s}." for s in drawn.stats]
    lines += drawn.extra_lines
    lines += ["", f"## Grid: columns A-{chr(64 + gx)} left to right, rows 1-{gy} top to bottom",
              "Each state is listed once, in the cell holding most of it: id, name, controller"
              + (" (owner if different), split = provinces per controller" if mode in ("control", "momentum")
                 else "") + ".", ""]
    for c, text in sorted(drawn.sidecar_rows.items()):
        row, col = divmod(c, gx)
        lines.append(f"{chr(65 + col)}{row + 1}: {text}")
    return "\n".join(lines) + "\n"


# --- public entry points --------------------------------------------------------------------


def _static(layer=None, playset=None) -> _Static:
    _need_libs()
    if playset is None and layer is None:
        playset = _default_playset()
    layer = _layer_for(playset, layer) if playset is not None else layer
    colours = country_colours(playset) if playset is not None else {}
    names = place_names(playset) if playset is not None else {}
    _vp_anchors(layer)
    return _Static(layer, load_raster(layer), colours, names, playset)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        _replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _replace(src: str, dst: Path) -> None:
    """os.replace, retried on PermissionError: on Windows it fails while any reader (Track 2
    base64-ing a PNG, Track 3 reading INDEX.md) has the target open."""
    delay = REPLACE_SLEEP
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.5)


def _read_manifest(folder: Path) -> dict:
    try:
        return json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _split_states(scene: _Scene) -> list[int]:
    """States held by more than one controller (always named in a sidecar, whatever the mode)."""
    held: dict[int, set[str]] = {}
    for sid, state in scene.st.layer.states.items():
        tags = {scene.ctl_map[p] for p in state.provinces if p in scene.ctl_map}
        if len(tags) > 1:
            held[sid] = tags
    return sorted(held)


def _digest(scene: _Scene, mode: str, window: Window | None, long_side: int) -> str:
    np = scene.np
    h = hashlib.sha1()
    if mode in ("political", "factions", "infrastructure"):
        # drawn from the save alone (title dated by the save): a live update does not touch them,
        # except through the crop and the split states the sidecar names
        h.update(f"{RENDER_VERSION}|{mode}|{scene.tag}|{long_side}|{scene.crop}|{scene.save.digest}".encode())
        h.update(repr(_split_states(scene)).encode())
        return h.hexdigest()
    h.update(f"{RENDER_VERSION}|{mode}|{scene.tag}|{long_side}|{scene.crop}|{scene.date}".encode())
    h.update(repr((scene.live_states, scene.live_pc_states)).encode())
    h.update(repr(scene.tags).encode())
    h.update(np.ascontiguousarray(scene.ctl).tobytes())
    h.update(np.ascontiguousarray(scene.own).tobytes())
    h.update(repr(sorted(scene.enemies)).encode())
    h.update(repr(sorted(scene.side)).encode())
    h.update(repr(sorted(scene.save.vp.items())).encode())
    if window is not None:
        h.update(f"{window.old_date}|{window.days}".encode())
        h.update(repr(sorted(window.old_ctl.items())).encode())
    return h.hexdigest()


def _render_scene(scene: _Scene, mode: str, out_png: Path, window: Window | None = None,
                  long_side: int = LONG_SIDE, max_tokens: int = MAX_TOKENS, force: bool = False) -> MapImage:
    t0 = time.perf_counter()
    out_png = Path(out_png)
    sidecar = out_png.with_suffix(".md")
    digest = _digest(scene, mode, window, long_side)
    manifest = _read_manifest(out_png.parent)
    entry = manifest.get(out_png.name)
    if (not force and entry and entry.get("digest") == digest and out_png.is_file() and sidecar.is_file()):
        return MapImage(out_png, sidecar, entry.get("tokens", 0), False, mode, entry.get("width", 0),
                        entry.get("height", 0), time.perf_counter() - t0, entry.get("note", ""),
                        tuple(entry.get("crop", (0, 0, 0, 0))), entry.get("header_h", 0))
    drawn = _paint(scene, mode, window, long_side, max_tokens)
    import io
    buf = io.BytesIO()
    drawn.image.save(buf, format="PNG", optimize=False, compress_level=6)
    _atomic_write(out_png, buf.getvalue())
    _atomic_write(sidecar, _sidecar_text(drawn, out_png, mode).encode("utf-8"))
    tokens = tokens_for(drawn.width, drawn.height)
    manifest = _read_manifest(out_png.parent)
    note = "; ".join(drawn.stats)
    manifest[out_png.name] = {"digest": digest, "tokens": tokens, "width": drawn.width,
                              "height": drawn.height, "date": scene.date, "mode": mode, "note": note,
                              "crop": list(drawn.crop), "header_h": drawn.header_h}
    _atomic_write(out_png.parent / MANIFEST, json.dumps(manifest, indent=1).encode("utf-8"))
    return MapImage(out_png, sidecar, tokens, True, mode, drawn.width, drawn.height,
                    time.perf_counter() - t0, note, drawn.crop, drawn.header_h)


def _window_from_prev(scene: _Scene, prev: Any) -> Window:
    if isinstance(prev, Window):
        return prev
    if isinstance(prev, Mapping):
        old = {int(k): str(v) for k, v in prev.items() if v}
        return Window("previous", scene.date, 0, old, dict(scene.ctl_map), {}, dict(scene.save.state_owner))
    old_save = read_save(prev)
    share = owner_change_share(old_save.state_owner, scene.save.state_owner)
    if share > map_snapshots.DIFFERENT_GAME_SHARE:
        raise DifferentGame(f"different game, no momentum: {share:.0%} of states changed owner between "
                            f"{old_save.date} and {scene.date}")
    old_ctl, _ = controller_array(old_save, scene.st.layer)
    try:
        days = map_snapshots.day_number(scene.date) - map_snapshots.day_number(old_save.date)
    except ValueError:
        days = 0
    return Window(old_save.date, scene.date, days, old_ctl, dict(scene.ctl_map),
                  dict(old_save.state_owner), dict(scene.save.state_owner))


def render(save: Any, tag: str, mode: str, out_png: str | os.PathLike, prev: Any = None,
           live_ctl: Mapping[int, Any] | None = None, *, live_pc=None, live_date: str | None = None,
           layer=None, playset=None, ring: Ring | None = None, window_days: int = 30,
           long_side: int = LONG_SIDE, force: bool = False) -> MapImage:
    """Render one map mode to ``out_png`` (plus ``out_png`` with ``.md``: the grid sidecar).

    ``save``: a text save path, its text or bytes, or a :class:`SaveMap`. ``prev`` (momentum
    only): an older save, a :class:`map_snapshots.Window`, or a province -> controller mapping;
    without it momentum uses ``ring.window(window_days)``. ``live_ctl``: state -> controller (a
    tag, or an object with ``.controller`` such as live_front's StateControl) newer than the save;
    ``live_pc``: :func:`parse_pc_lines` output. ``changed`` is False when the inputs match the
    last render of this file and nothing was written."""
    if mode not in MODES:
        raise ValueError(f"unknown map mode {mode!r}: one of {', '.join(MODES)}")
    static = _static(layer, playset)
    scene = _Scene(read_save(save), tag, static, live_ctl, live_pc, live_date)
    window = None
    if mode == "momentum":
        if prev is not None:
            window = _window_from_prev(scene, prev)
        elif ring is not None:
            window = ring.window(window_days)
        else:
            raise NoMomentum("momentum needs prev= or ring=")
    return _render_scene(scene, mode, Path(out_png), window, long_side, force=force)


def _write_failed(exc: OSError) -> str:
    return f"write failed, the previous image (if any) is left: {type(exc).__name__}: {exc}"


def render_set(tree_dir: str | os.PathLike, save: Any, tag: str, *, modes: Sequence[str] = DEFAULT_MODES,
               live_ctl: Mapping[int, Any] | None = None, live_pc=None, live_date: str | None = None,
               layer=None, playset=None, ring: Ring | None = None, prev: Any = None,
               momentum_days: Sequence[int] = (30,), long_side: int = LONG_SIDE) -> dict[str, MapImage]:
    """Write ``<tree_dir>/maps/<mode>.png`` (+ ``.md``) for every mode, skipping unchanged ones,
    and ``maps/INDEX.md`` listing what exists and why anything is missing.

    With ``ring`` the current control array (after the live overlay) is added for the scene's
    date first, then momentum uses ``ring.window(days)`` for each of ``momentum_days``: the first
    window is ``momentum.png``, later ones ``momentum_<N>d.png``. With ``prev`` (and no ring)
    momentum compares against that save. A refused momentum ("different game", "no snapshots
    yet") is written to INDEX.md and its stale PNG removed, never drawn wrong.

    ``live_date`` may be a HOI4 date, an ISO date (live_front's ``LiveFront.date``) or a
    live_front stamp; see :func:`hoi4_date`. ``live_ctl`` may be live_front's whole
    ``LiveFront.control``: only states whose controller differs from the save are counted as
    live. A mode that fails to write (a file held open past the retries, a full disk) is
    reported in INDEX.md and the other modes still render; ``pc`` lines refused by
    :func:`parse_pc_lines` are counted there too."""
    t0 = time.perf_counter()
    folder = Path(tree_dir) / "maps"
    folder.mkdir(parents=True, exist_ok=True)
    static = _static(layer, playset)
    savemap = read_save(save)
    scene = _Scene(savemap, tag, static, live_ctl, live_pc, live_date)
    if ring is not None:
        ring.add(scene.date if scene.date != "?" else savemap.date, scene.ctl_map,
                 dict(savemap.state_owner))
    out: dict[str, MapImage] = {}
    notes: dict[str, str] = {}
    for mode in modes:
        if mode not in MODES:
            raise ValueError(f"unknown map mode {mode!r}")
    for mode in modes:
        if mode != "momentum":
            try:
                out[mode] = _render_scene(scene, mode, folder / f"{mode}.png", None, long_side)
            except OSError as exc:
                _log.warning("mapmodes: %s not written: %s", mode, exc)
                notes[mode] = _write_failed(exc)
            continue
        for i, days in enumerate(momentum_days or (30,)):
            name = "momentum" if i == 0 else f"momentum_{int(days)}d"
            try:
                if ring is not None:
                    window = ring.window(days)
                elif prev is not None:
                    window = _window_from_prev(scene, prev)
                else:
                    raise NoMomentum("no earlier snapshot: momentum starts after the second game day")
                out[name] = _render_scene(scene, "momentum", folder / f"{name}.png", window, long_side)
            except (NoMomentum, DifferentGame) as exc:
                notes[name] = str(exc)
                for stale in (folder / f"{name}.png", folder / f"{name}.md"):
                    try:
                        stale.unlink()
                    except OSError:
                        pass
            except OSError as exc:
                _log.warning("mapmodes: %s not written: %s", name, exc)
                notes[name] = _write_failed(exc)
    index = [f"# Maps for {scene.tag}, {scene.date}", "",
             "Flattened map modes; each PNG has a .md beside it mapping grid cells to states. "
             "Everything drawn is public on the game map (no units).", ""]
    for name, img in out.items():
        index.append(f"- {name}.png: {img.width}x{img.height}, ~{img.tokens} tokens"
                     + (f" ({img.note})" if img.note else "") + ("" if img.changed else " (unchanged)"))
    for name, why in notes.items():
        index.append(f"- {name}: not drawn: {why}")
    rejected = getattr(live_pc, "rejected", None)
    if rejected:
        index.append(f"- live province bits: {len(rejected)} pc line(s) refused, first: {rejected[0][0]}")
    if scene.stale_live:
        index.append("- live control: the log is older than the save, so the save is shown")
    index.append("")
    index.append(f"Rendered in {time.perf_counter() - t0:.2f} s.")
    text = "\n".join(index) + "\n"
    idx = folder / "INDEX.md"
    old = idx.read_text(encoding="utf-8") if idx.is_file() else None
    if old is None or old.split("Rendered in")[0] != text.split("Rendered in")[0]:
        try:
            _atomic_write(idx, text.encode("utf-8"))
        except OSError as exc:
            _log.warning("mapmodes: INDEX.md not written: %s", exc)
    return out
