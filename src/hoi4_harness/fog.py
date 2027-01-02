"""Fog of war exactly as the game draws it: every foreign number through the game's own intel rules.

A human player sees another country's divisions, factories, ships, planes, stockpile, manpower,
fuel, research and focus only as far as its intel ledger allows, and each item has its own
thresholds in ``common/defines/00_defines.lua`` (``NIntel``, 1.20 lines 3803-4266; each Rule
carries its own file:line): below
``*_MIN`` the screen shows ``???``, between ``*_MIN`` and ``*_MAX`` a range whose width falls from
``*_RANGE_AT_LOWEST_INTEL`` to nothing, from ``*_MAX`` the exact value. Non-numeric items (the
current focus at 0.7 civilian, the taken focuses at 0.5, researched technology at 0.7 ...) have a
single threshold.

Nothing here is hard-coded: :func:`load` reads the table from the installed defines once. When
that read fails, every foreign number shows ``???`` and :func:`status` says why (loud, never exact).

Interface (shared by every track):

* ``show(item, true_value, tag, intel, seed_date) -> str``: ``"???"``, ``"a-b"`` (or ``"~a"``) or
  the exact value. The range is placed, and its width scaled by a hidden factor, by a hash of
  ``(tag, item, intel step)``, never centred on the truth and never a fixed function of the
  truth, so the same country prints the same range on every page of one save (F4) and neither
  the width nor many days' midpoints give the true value back. ``seed_date`` is kept in the
  signature for callers; the placement no longer moves with it.
* ``allowed(item, intel) -> bool``: whether a non-numeric item (or any of a numeric item) shows.
* ``ledger(save_text_or_world, me) -> dict[tag, Intel]``: the save's intel ledger
  (``countries/<me>/intel/intel``), the source of truth for every gate (F1).
* ``intel_for(me, live=None)``: the ledger the last save read published for ``me``, in the
  ``{tag: {"civilian", "army", "navy", "air"}}`` shape the live readers use; the mod's raw
  ``intel`` line (every target the same four numbers, F1) is never trusted.
* ``tagging()``: a context in which every ``show`` result is wrapped in sentinels, so a test can
  require that every foreign number on a page came out of ``show`` (the leak scan).
"""

from __future__ import annotations

import os
import re
import threading
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import modlines

#: What a hidden number reads as, the way the game prints it.
HIDDEN = "???"
#: Sentinels around a ``show`` result in tagging mode.
OPEN, CLOSE = "\u27e6", "\u27e7"

#: The intel kinds and their index in the game's four-value arrays (COUNTRY_LEVEL_INTEL_MAXIMUMS
#: and the INTEL_TO_SHOW_* rows: civilian, army, navy, air).
KINDS = ("civilian", "army", "navy", "air")


@dataclass(frozen=True)
class Rule:
    """One row of the game's intel table.

    ``low``: below it, ``???``. ``high``: from it, exact (None: a single threshold, shown
    exactly from ``low``). ``widest``: the half-width of the range at ``low``, as a share of the
    true value. ``line``: where the defines set it (``00_defines.lua:4108``)."""

    item: str
    define: str
    kind: str
    low: float
    high: float | None = None
    widest: float = 1.0
    line: str = ""


# Item -> (define stem or name, intel kind, array index or None). A stem with MIN/MAX is a range
# item; a name without is a single threshold. Every define named here is in 1.20's
# common/defines/00_defines.lua NIntel (3803-4266); the loader reports any it cannot find.
RANGES: dict[str, tuple[str, str]] = {
    "divisions": ("ARMY_ARMY_COUNT", "army"),                     # 00_defines.lua:4071-4073
    "deployed_manpower": ("ARMY_DEPLOYED_MANPOWER_COUNT", "army"),  # :4077-4079
    "template_units": ("ARMY_TEMPLATE_UNIT_COUNT", "army"),       # :4083-4085
    "stockpile": ("ARMY_STOCKPILE_COUNT", "army"),                # :4088-4090
    "factories": ("CIVILIAN_PRODUCTION", "civilian"),             # :4010-4012
    "fuel": ("CIVILIAN_FUEL", "civilian"),                        # :4014-4016
    "manpower": ("CIVILIAN_MANPOWER", "civilian"),                # :4018-4020
    "convoys": ("CIVILIAN_CONVOYS", "civilian"),                  # :4022-4023 (no MAX: never exact)
    "trucks": ("CIVILIAN_TRUCKS", "civilian"),
    "trains": ("CIVILIAN_TRAINS", "civilian"),
    "supply": ("CIVILIAN_SUPPLY", "civilian"),
    "fleets": ("NAVY_FLEET_COUNT", "navy"),
    "task_forces": ("NAVY_TASKFORCE_COUNT", "navy"),
    "ships": ("NAVY_SHIP_COUNT", "navy"),
    "ship_types": ("NAVY_SHIP_TYPE_COUNT", "navy"),
    "navy_manpower": ("NAVY_DEPLOYED_MANPOWER_COUNT", "navy"),
    "naval_missions": ("NAVY_MAPICON_MISSION_COUNT", "navy"),
    "air_wings": ("AIR_AIRWING_COUNT", "air"),
    "wing_types": ("AIR_WING_TYPE_COUNT", "air"),
    "air_manpower": ("AIR_DEPLOYED_MANPOWER_COUNT", "air"),
}
GATES: dict[str, tuple[str, str, int | None]] = {
    "template_basic": ("ARMY_MIN_INTEL_TO_SHOW_BASIC_TEMPLATE_INFO", "army", None),
    "template_exact": ("ARMY_MIN_INTEL_TO_SHOW_EXACT_TEMPLATE_INFO", "army", None),
    "equipment_ratio": ("ARMY_MIN_INTEL_TO_SHOW_EQUIPMENT_RATIO", "army", None),
    "equipment_design": ("ARMY_MIN_INTEL_TO_SHOW_EQUIPMENT_DESIGN_DETAILS", "army", None),
    "fake_divisions": ("ARMY_MIN_INTEL_RATIO_NEEDED_FOR_REVEALING_FAKE_ENEMY_INTEL", "army", None),
    "supply_routes": ("ARMY_MIN_INTEL_FOR_SUPPLY_ROUTES", "army", None),
    "focus_tree": ("CIVILIAN_INTEL_NEEDED_TO_SHOW_FOCUS_TREE", "civilian", None),
    "current_focus": ("CIVILIAN_INTEL_NEEDED_TO_SHOW_CURRENT_FOCUS", "civilian", None),
    "focus_progress": ("CIVILIAN_INTEL_NEEDED_TO_SHOW_CURRENT_FOCUS_PROGRESS", "civilian", None),
    "industry_graph": ("CIVILIAN_MIN_INTEL_TO_SHOW_INDUSTRY_GRAPH", "civilian", None),
    "convoys_graph": ("CIVILIAN_MIN_INTEL_TO_SHOW_CONVOYS_GRAPH", "civilian", None),
    "trade_routes": ("CIVILIAN_MIN_INTEL_FOR_TRADE_ROUTES", "civilian", None),
    "tech_count": ("INTEL_TO_SHOW_TECH_COUNT", "civilian", 0),
    "researched": ("INTEL_TO_SHOW_PREVIOUSLY_RESEARCHED", "civilian", 0),
    "researching": ("INTEL_TO_SHOW_CURRENTLY_RESEARCHED", "civilian", 0),
    # { army, navy, air } (00_defines.lua: INTEL_TO_SHOW_GRAND_DOCTRINE's own comment).
    "grand_doctrine.army": ("INTEL_TO_SHOW_GRAND_DOCTRINE", "army", 0),
    "grand_doctrine.navy": ("INTEL_TO_SHOW_GRAND_DOCTRINE", "navy", 1),
    "grand_doctrine.air": ("INTEL_TO_SHOW_GRAND_DOCTRINE", "air", 2),
    "subdoctrines.army": ("INTEL_TO_SHOW_SUBDOCTRINES", "army", 0),
    "subdoctrines.navy": ("INTEL_TO_SHOW_SUBDOCTRINES", "navy", 1),
    "subdoctrines.air": ("INTEL_TO_SHOW_SUBDOCTRINES", "air", 2),
    "mastery.army": ("INTEL_TO_SHOW_MASTERY", "army", 0),
    "ideas": ("INTEL_TO_SHOW_IDEAS", "civilian", 0),
    "ship_categories": ("NAVY_MIN_INTEL_TO_SHOW_EXISTING_CATEGORY_TYPES", "navy", None),
    "ship_classes": ("NAVY_MIN_INTEL_TO_SHOW_SHIP_CLASSES", "navy", None),
    "all_naval_ports": ("NAVY_MAPICON_SHOW_ALL_NAVAL_PORTS", "navy", None),
    "wing_classes": ("AIR_MIN_INTEL_TO_SHOW_AIRWING_CLASSES", "air", None),
    "all_air_ports": ("AIR_MAPICON_SHOW_ALL_AIR_PORTS", "air", None),
}
#: Items the intel ledger never reveals, whatever the level: where another country's task forces
#: and air wings are and what they do (only spotting shows those), its production lines, its
#: event queue, the war goals it could use. ``allowed`` is always False for them.
NEVER = frozenset({"fleet_positions", "wing_positions", "production_lines", "scheduled_events",
                   "usable_wargoals", "spy_operations"})

_DEFAULT_INSTALLS = (
    Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV"),
    Path("C:/Program Files/Steam/steamapps/common/Hearts of Iron IV"),
    Path.home() / ".local/share/Steam/steamapps/common/Hearts of Iron IV",
)


@dataclass
class Table:
    rules: dict[str, Rule]
    path: str = ""
    error: str = ""
    #: MAP_INTEL_VISIBILITY_CUTOFFS: (army intel threshold, map intel gained), ascending.
    map_cutoffs: tuple[tuple[float, float], ...] = ()
    missing: tuple[str, ...] = ()


_lock = threading.RLock()
_table: Table | None = None
_tagging = threading.local()
#: me -> (ledger, save date) published by the last save read (see ``publish``).
_published: dict[str, tuple[dict, str]] = {}


# --- reading the defines ---------------------------------------------------------------------------


def _install() -> Path | None:
    # HOI4_GAME_DIR is the install everywhere else (config.game_dir, the CLI's --game-dir); the
    # two older names stay as fallbacks (#690).
    env = (os.environ.get("HOI4_GAME_DIR") or os.environ.get("HOI4_INSTALL_DIR")
           or os.environ.get("HOI4_GAME_INSTALL"))
    from .plat import gamepaths

    for candidate in ([Path(env)] if env else []) + list(_DEFAULT_INSTALLS) + list(
            gamepaths.install_candidates()):
        if (candidate / "common" / "defines" / "00_defines.lua").is_file():
            return candidate
    return None


def parse_defines(text: str, origin: str = "00_defines.lua") -> Table:
    """The NIntel block's numbers and arrays, with the line each is on."""
    values = nintel_values(text)
    if values is None:
        return Table({}, origin, "no NIntel block in the defines")
    return _build(values, origin)


def from_values(values: dict, origin: str = "00_defines.lua") -> Table:
    """A table from :func:`nintel_values` output (``{name: (number or list, line)}``), e.g. a
    copy of the 1.20 defines kept beside the tests so they read the same table without the game."""
    return _build({k: ([float(x) for x in v] if isinstance(v, list) else float(v), int(line))
                   for k, (v, line) in values.items()}, origin)


def nintel_values(text: str) -> dict[str, tuple[object, int]] | None:
    """Every ``NAME = number`` / ``NAME = { ... }`` of the NIntel block with its file line, or
    None when the text has no NIntel block."""
    start = re.search(r"^NIntel\s*=\s*\{", text, re.M)
    if not start:
        return None
    base_line = text.count("\n", 0, start.start()) + 1
    body = text[start.end():]
    end = re.search(r"^N[A-Z][A-Za-z]*\s*=\s*\{", body, re.M)
    body = body[:end.start()] if end else body
    clean = re.sub(r"--[^\n]*", "", body)
    values: dict[str, tuple[object, int]] = {}
    for m in re.finditer(r"^\s*([A-Z][A-Z0-9_]*)\s*=\s*(\{[^}]*\}|-?[\d.]+)", clean, re.M):
        line = base_line + clean.count("\n", 0, m.start(2))
        raw = m.group(2)
        if raw.startswith("{"):
            nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", raw)]
            values[m.group(1)] = (nums, line)
        else:
            values[m.group(1)] = (float(raw), line)
    return values


def _first(values: dict, names: list[str]) -> tuple[float | None, int]:
    for name in names:
        if name in values and isinstance(values[name][0], float):
            return values[name][0], values[name][1]
    return None, 0


def _build(values: dict, origin: str) -> Table:
    rules: dict[str, Rule] = {}
    missing: list[str] = []
    for item, (stem, kind) in RANGES.items():
        low, line = _first(values, [f"{stem}_RANGE_INTEL_MIN", f"{stem}_INTEL_MIN"])
        high, _ = _first(values, [f"{stem}_RANGE_INTEL_MAX", f"{stem}_INTEL_MAX"])
        widest, _ = _first(values, [f"{stem}_INTEL_RANGE_AT_LOWEST_INTEL",
                                    f"{stem}_RANGE_INTEL_RANGE_AT_LOWEST_INTEL",
                                    f"{stem}_RANGE_AT_LOWEST_INTEL"])
        if low is None:
            missing.append(stem)
            continue
        # A row without MAX (CIVILIAN_CONVOYS in 1.20) is never exact below 100% intel; a row
        # without a width gets the widest the table uses (1.0): the cautious reading.
        rules[item] = Rule(item, stem, kind, low, 1.0 if high is None else high,
                           1.0 if widest is None else widest, f"{origin}:{line}")
    for item, (name, kind, index) in GATES.items():
        found = values.get(name)
        if found is None:
            missing.append(name)
            continue
        value, line = found
        if isinstance(value, list):
            if index is None or index >= len(value):
                missing.append(f"{name}[{index}]")
                continue
            value = value[index]
        rules[item] = Rule(item, name, kind, float(value), None, 0.0, f"{origin}:{line}")
    cutoffs = values.get("MAP_INTEL_VISIBILITY_CUTOFFS")
    pairs: tuple = ()
    if cutoffs and isinstance(cutoffs[0], list) and len(cutoffs[0]) % 2 == 0:
        nums = cutoffs[0]
        pairs = tuple((nums[i], nums[i + 1]) for i in range(0, len(nums), 2))
    error = "" if rules else "no intel row found in NIntel"
    return Table(rules, origin, error, pairs, tuple(missing))


def load(path: str | os.PathLike | None = None, *, force: bool = False) -> Table:
    """The table, read once per process (``force`` rereads). ``path``: a defines file or the
    game's install folder; default ``HOI4_GAME_DIR`` or the Steam install."""
    global _table
    with _lock:
        if _table is not None and not force and path is None:
            return _table
        try:
            target = Path(path) if path is not None else _install()
            if target is not None and target.is_dir():
                target = target / "common" / "defines" / "00_defines.lua"
            if target is None or not target.is_file():
                table = Table({}, str(target or ""), "00_defines.lua not found (set HOI4_GAME_DIR)")
            else:
                text = target.read_text(encoding="utf-8-sig", errors="replace")
                table = parse_defines(text, "00_defines.lua")
                table.path = str(target)
        except Exception as exc:  # noqa: BLE001 - a broken read hides everything, never exacts
            table = Table({}, str(path or ""), f"{type(exc).__name__}: {exc}")
        _table = table
        return table


def use(table: Table | None) -> None:
    """Install a table (tests), or None to read the defines again on next use."""
    global _table
    with _lock:
        _table = table


def status() -> str:
    """'' when the table is loaded; otherwise why every foreign number reads ???."""
    table = load()
    return table.error


def rule(item: str) -> Rule | None:
    table = load()
    return table.rules.get(item) or table.rules.get(item.split(".", 1)[0])


def rules() -> dict[str, Rule]:
    return dict(load().rules)


# --- intel values -----------------------------------------------------------------------------------


def level(intel, kind: str) -> float | None:
    """One intel value (0-1) from an Intel, a dict, a number, or None."""
    if intel is None:
        return None
    if isinstance(intel, (int, float)):
        value = float(intel)
    elif isinstance(intel, dict):
        value = intel.get(kind, intel.get("airforce") if kind == "air" else None)
    else:
        value = getattr(intel, kind, None)
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value / 100.0 if value > 1.0 else value


def allowed(item: str, intel) -> bool:
    """Whether the game shows any of ``item`` at this intel (a range item: from its MIN)."""
    if item in NEVER:
        return False
    found = rule(item)
    if found is None:
        return False
    value = level(intel, found.kind)
    return value is not None and value >= found.low


def exact(item: str, intel) -> bool:
    """Whether the game shows ``item`` exactly at this intel."""
    found = rule(item)
    if found is None or item in NEVER:
        return False
    value = level(intel, found.kind)
    if value is None:
        return False
    return value >= (found.high if found.high is not None else found.low)


def _fmt(value) -> str:
    if isinstance(value, float) and not value.is_integer():
        return f"{value:.1f}"
    return str(int(round(value)))


def _wrap(text: str) -> str:
    return f"{OPEN}{text}{CLOSE}" if getattr(_tagging, "on", False) else text


def show(item: str, true_value, tag: str, intel, seed_date: str) -> str:
    """``true_value`` as the game shows it to a country with ``intel`` over ``tag``."""
    found = rule(item)
    if found is None or true_value is None or item in NEVER:
        return _wrap(HIDDEN)
    value = level(intel, found.kind)
    if value is None or value < found.low:
        return _wrap(HIDDEN)
    try:
        true = float(true_value)
    except (TypeError, ValueError):
        return _wrap(HIDDEN)
    if found.high is None or value >= found.high:
        return _wrap(_fmt(true))
    span = max(found.high - found.low, 1e-9)
    half = found.widest * min(1.0, max(0.0, (found.high - value) / span))
    where, scale = _placement(tag, item, value)
    # The width is the define's width times a hidden factor in [0.5, 1]: a fixed function of
    # (true, intel) would hand the truth back as (high - low) / (2 * half), since the tree prints
    # the intel level beside the range.
    width = 2 * half * scale * max(abs(true), 1.0)
    low = max(0, round(true - where * width))
    high = max(low, round(true - where * width + width))
    return _wrap(f"{low}-{high}" if high > low else f"~{low}")


#: Intel moves in steps of this size before a range is placed afresh.
PLACEMENT_STEP = 0.05


def _placement(tag: str, item: str, value: float) -> tuple[float, float]:
    """Where the truth sits in the range (0-1) and the hidden width factor (0.5-1), from a hash
    of (tag, item, the intel step). Not the date: a placement drawn afresh every day lets a reader
    average the midpoints back to the truth. It moves only when intel crosses a 5% step."""
    step = int((value + 1e-9) / PLACEMENT_STEP)
    digest = zlib.crc32(f"{tag}|{item}|{step}".encode())
    where = (digest % 1000) / 1000.0
    scale = 0.5 + 0.5 * (((digest >> 10) % 1000) / 1000.0)
    return where, scale


def day(text) -> str:
    """``1941.5.1.12`` / ``1941-05-01`` -> ``1941-05-01``: one seed per save day, whoever asks."""
    nums = re.findall(r"\d+", str(text or ""))
    if len(nums) >= 3:
        return f"{int(nums[0]):04d}-{int(nums[1]):02d}-{int(nums[2]):02d}"
    return str(text or "")


@contextmanager
def tagging():
    """Wrap every ``show`` result in sentinels while the block runs (this thread)."""
    before = getattr(_tagging, "on", False)
    _tagging.on = True
    try:
        yield
    finally:
        _tagging.on = before


def strip_tagged(text: str) -> str:
    """The text with every sentinel-wrapped span removed (what the leak scan looks at)."""
    return re.sub(f"{OPEN}[^{CLOSE}]*{CLOSE}", " ", text)


def untag(text: str) -> str:
    return text.replace(OPEN, "").replace(CLOSE, "")


# --- the ledger -------------------------------------------------------------------------------------


def _intel_cls():
    from .world import Intel

    return Intel


def ledger(save_text_or_world, me: str) -> dict:
    """The save's intel ledger of ``me``: ``countries.<me>.intel.intel`` (one entry per country in
    the save's country order, percent), as ``world.Intel`` by tag. Accepts the save's text, a
    path, or a world.World (its ``path`` and ``full.order``)."""
    from . import world_full as F
    from .adapters import savegame as sg

    me = me.upper()
    order: list[str] = []
    source = save_text_or_world
    held = None
    if not isinstance(source, (str, bytes, os.PathLike)):
        order = list(getattr(getattr(source, "full", None), "order", []) or [])
        # #1591: the text that world was read from; its file may hold the next save by now
        held = getattr(getattr(getattr(source, "full", None), "chars", None), "text", None)
        source = getattr(source, "path", None)
        if source is None:
            return {}
    if isinstance(held, str) and held:
        text = held
    elif isinstance(source, os.PathLike) or (isinstance(source, str) and "\n" not in source
                                             and len(source) < 500):
        text = sg.read_text(Path(source))
    else:
        text = source.decode("utf-8", "replace") if isinstance(source, bytes) else source
    if not order:
        order = F.country_order(text)
    block = sg.country_block(text, me)
    items = F._items(F._dig(block, "intel", "intel")) if isinstance(block, dict) else []
    Intel = _intel_cls()
    out: dict = {}
    for number, entry in enumerate(items):
        if not isinstance(entry, dict) or not entry or not 1 <= number <= len(order):
            continue
        tag = order[number - 1]
        if tag == me:
            continue

        def share(key: str, entry=entry) -> float | None:
            try:
                # The game writes slightly negative levels (army=-0.2, #623).
                return max(0.0, min(1.0, float(entry[key]) / 100.0))
            except (KeyError, TypeError, ValueError):
                return None

        out[tag] = Intel(civilian=share("civilian"), army=share("army"), navy=share("navy"),
                         air=share("airforce"))
    return out


def publish(me: str, found: dict, save_date: str) -> None:
    """Record the ledger the newest save gave ``me``: every reader in the process (the live
    brief's war lines, tier A, the picture) gates by it from now on."""
    with _lock:
        _published[me.upper()] = (dict(found), str(save_date or ""))


def latest_seed_date(fallback: str = "") -> str:
    """The save date of the newest ledger published in this process (one game per process):
    callers that do not know whose ledger they gate by still seed ranges like everyone else."""
    with _lock:
        dates = [d for _, d in _published.values() if d]
    return max(dates) if dates else fallback


def published(me: str) -> tuple[dict, str] | None:
    with _lock:
        return _published.get(me.upper())


def withdraw(me: str) -> None:
    """Take back the ledger published for ``me``: its save turned out not to be this campaign's
    (world.WorldObserver drops it), so nothing gates by that save's intel any more."""
    with _lock:
        _published.pop(me.upper(), None)


def forget() -> None:
    with _lock:
        _published.clear()


def seed_date(me: str | None, fallback: str = "") -> str:
    """The date ranges are seeded with: the published save's, so a range is the same in the
    brief, tier A and the tree until the next save (F4)."""
    if me:
        got = published(me)
        if got and got[1]:
            return got[1]
    return fallback


def as_dict(intel) -> dict:
    return {k: level(intel, k) for k in KINDS}


def intel_for(me: str | None, live: dict | None = None) -> dict:
    """Intel by tag as ``{civilian, army, navy, air}`` (0-1) for the live readers: the published
    ledger only. ``live`` (the mod's raw ``intel`` lines, the same four numbers for every
    target, F1) is ignored on purpose; bucket lines go through :func:`reconcile`."""
    got = published(me) if me else None
    if not got:
        return {}
    return {tag: as_dict(value) for tag, value in got[0].items()}


# --- the mod's bucket line (Track 5: LLMB|v5|intelb) ----------------------------------------------

#: Coarse intel buckets (:func:`bucket_of`). The intelb line's own bands are
#: modlines.INTELB_THRESHOLDS.
BUCKETS = (0.0, 0.05, 0.1, 0.3, 0.5, 0.7, 0.8, 0.9)


def bucket_of(value: float | None) -> int | None:
    if value is None:
        return None
    return max((i for i, edge in enumerate(BUCKETS) if value + 1e-9 >= edge), default=0)


def parse_intelb(line: str) -> tuple[str, str, dict[str, int]] | None:
    """``LLMB|v5|intelb|tag=GER|of=SOV|civ=3|army=2|navy=1|air=0`` -> (me, of, bands by kind).
    The values are the mod's bands 0..8, not percent (#624): :func:`modlines.parse_intelb`."""
    got = modlines.parse_intelb(line)
    if got is None:
        return None
    names = {"civ": "civilian"}
    return got.tag, got.of, {names.get(k, k): band for k, band in got.bands.items()}


def _day(text: str) -> tuple[int, ...] | None:
    m = re.search(r"(\d{4})\D(\d{1,2})\D(\d{1,2})", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def reconcile(base: dict, lines: list[str], me: str, asof: str = "") -> tuple[dict, list[str]]:
    """Fold ``intelb`` lines into a ledger. A band that matches the ledger level keeps the exact
    value; one band away replaces it by the band's lower end (newer, cautious), as does a band the
    ledger has no value for (#1209); further off it is dropped and named in the returned problems
    (an Alert for the caller). A line dated before ``asof``, the date of the ledger's save, is
    skipped: the save is newer."""
    Intel = _intel_cls()
    out = dict(base)
    problems: list[str] = []
    since = _day(asof)
    for line in lines:
        parsed = parse_intelb(line)
        if parsed is None or parsed[0] != me.upper():
            continue
        dated = modlines.parse_intelb(line).date
        if since and dated and _day(dated) < since:
            continue
        _, of, bands = parsed
        before = base.get(of)
        merged = as_dict(before) if before is not None else {k: None for k in KINDS}
        bad = []
        for kind, band in bands.items():
            had = merged.get(kind)
            if had is None:
                # Nothing in the save to check it against (a country the ledger has no row for):
                # the live band is what the intel screen shows, so its lower end stands (#1209).
                merged[kind] = modlines.floor(band)
                continue
            had_band = modlines.band_of(had)
            if abs(band - had_band) > 1:
                bad.append(f"{kind} band {band} vs ledger {had:.2f} (band {had_band})")
                continue
            merged[kind] = max(0.0, had) if band == had_band else modlines.floor(band)
        if bad:
            problems.append(f"intelb {me}->{of} dropped: " + ", ".join(bad))
            continue
        if merged != as_dict(before):
            out[of] = Intel(**merged)
    return out, problems
