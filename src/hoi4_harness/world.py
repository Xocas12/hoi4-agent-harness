"""The world as one country's player sees it: the map, every division, others through intel (#139).

Two sources, each for what it alone has:

* **The text save** (``save_as_binary=no``; the game autosaves monthly, and the newest save of
  this campaign is used). Script cannot address a single division, but the save holds each one:
  its province, template, organisation, manpower against need, entrenchment and supply. It also
  holds every country's production lines, every state's owner and buildings, and the provinces
  a war has changed hands (``provinces={ N={ controller=TAG } }``).
* **The mod's intel line** (``LLMB|v5|intel``, weekly): the country's civilian, army, navy and air
  intel against each country that matters to it, from the 1.20 dynamic variables.

The save is omniscient, a player is not, so :func:`picture` filters it the way the game does for a
human:

* its own divisions, all of them;
* foreign divisions exactly where they stand next to its units or its territory (the map shows
  those), and beyond that only as its army intel allows: exact, an estimate, or unknown;
* foreign factories and production as its civilian intel allows, the way the intelligence ledger
  shows estimates.

Estimates are rounded, not randomised, so two looks at the same save agree.
"""

from __future__ import annotations

import bisect
import contextlib
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import game_calendar
from .adapters import savegame as sg
from .types import GameState, ProductionLine

#: The game's intel bands (intel.py): exact from 70%, a range from 5%, unknown below.
EXACT, ESTIMATE = 0.70, 0.05
#: A country the mod has logged no intel line for: unknown, never an assumed level (it was 0.4,
#: which put every unlogged country in the estimate band; fair play, #246 item 4).
DEFAULT_INTEL = None
#: How many foreign countries the reader parses (each is ~0.25 s on a 60 MB save). Enemies across
#: a land border are read on top of these (#721).
MAX_COUNTRIES = 16
#: A save older than this many days before the game's date is another moment, not this one.
STALE_DAYS = 62
#: How far a save may be dated after the last log line and still be this moment: the log's date
#: moves only on a telemetry tick (daily by default, every N days with --telemetry-hours, up to
#: cadence.SLOW_DAYS' 30), so the autosave of the 1st can be up to one interval ahead of it.
#: Further ahead is a save of another, later game left in the folder.
LOG_LAG_DAYS = 31
_BUILDINGS = {"industrial_complex": "civ", "arms_factory": "mil", "dockyard": "dock",
              "infrastructure": "infra"}


@dataclass
class Division:
    id: str
    country: str
    template: str
    province: int
    state: int | None = None
    terrain: str = ""
    organisation: float | None = None
    #: Manpower held against what the template needs, 0..1: how full the division is.
    manpower: float | None = None
    dig_in: float | None = None
    supply: float | None = None
    #: ``"<id>:<type>"``, how a combat block names a division (``unit={ id=1 type=51 }``): the id
    #: alone is not unique, the type is part of the key.
    key: str = ""
    #: The attack and defence skill of the general commanding its army (0 when none), from the
    #: army's ``leader`` and the character's ``corps_commander`` block.
    leader_attack: int = 0
    leader_defense: int = 0
    #: Absolute strength, the supply ceiling (``max_supply``) and the cap on entrenchment: the
    #: save writes no maximum organisation or strength for a division.
    strength: float | None = None
    max_supply: float | None = None
    dig_in_cap: float | None = None
    #: Days out of supply (the key is only written while the division is cut off), the raw
    #: experience points, the last combat's date, and the damage it took recently.
    out_of_supply_days: int | None = None
    experience: float | None = None
    last_combat: str | None = None
    str_damage: float | None = None
    org_damage: float | None = None
    #: Equipment held (items) and still requested by the reinforcement queue: the shortage.
    equipment_held: int | None = None
    equipment_missing: int | None = None
    #: How far the division has adapted to the climate it stands in, 0..1 (None: no block).
    acclimatisation: float | None = None
    #: Share of the template's combat battalions that are tanks (None: composition not in the save).
    armour: float | None = None
    #: The name the army screen shows ("7. Infanterie-Division"), when the playset's name lists
    #: tell it (division_names.py); "" when they do not.
    name: str = ""


@dataclass
class StatePicture:
    id: int
    owner: str | None
    civ: int = 0
    mil: int = 0
    dock: int = 0
    infra: int = 0
    #: Manpower available and locked in the state's pool, and the state's occupation block
    #: (resistance, compliance) when it has one.
    manpower: int = 0
    locked: int = 0
    resistance: dict | None = None
    #: Who holds the state when it is not its owner (the state's own ``controller``).
    controller: str | None = None


@dataclass
class CountryPicture:
    tag: str
    divisions: list[Division] = field(default_factory=list)
    production: list[ProductionLine] = field(default_factory=list)
    #: Everything but the army (world_full.FullCountry); None where it was not read.
    full: object | None = None
    #: The country has surrendered (its ``diplomacy`` block says ``capitulated=yes``; an exile
    #: keeps a few divisions and is still "at war").
    capitulated: bool = False
    #: Its capital state (the country block's ``capital``), a supply anchor for pockets.py.
    capital: int | None = None


@dataclass
class World:
    date: str | None
    path: Path | None
    player: str | None
    states: dict[int, StatePicture] = field(default_factory=dict)
    #: Provinces held by someone other than their state's owner (occupation, a front).
    controllers: dict[int, str] = field(default_factory=dict)
    countries: dict[str, CountryPicture] = field(default_factory=dict)
    #: The countries the observed country is at war with (its own ``war_relation`` entries) and
    #: every battle in the save's ``combat`` block (battles.RawBattle), for the battle picture.
    enemies: set[str] = field(default_factory=set)
    combat: list = field(default_factory=list)
    seconds: float = 0.0
    #: Victory points by province, and the shared parts of the other panels (factions, the
    #: country's intelligence networks): world_full.FullWorld.
    vp: dict[int, int] = field(default_factory=dict)
    #: Supply hub and railway levels by province (the logistics screen): province -> (hub, rail).
    logistics: dict[int, tuple[int, int]] = field(default_factory=dict)
    #: Land fort level by province (``bunker``), for battles and push orders (#246 item 24).
    forts: dict[int, int] = field(default_factory=dict)
    #: Naval base level by province: supply comes in by sea there (pockets.py).
    ports: dict[int, int] = field(default_factory=dict)
    #: Battalions of every country's templates, by (country, template name), for division size.
    template_battalions: dict[tuple[str, str], dict[str, int]] = field(default_factory=dict)
    full: object | None = None
    full_error: str | None = None
    #: The observed country's own tank, ship and plane designs (designers.Variant).
    variants: list = field(default_factory=list)
    #: tag -> cosmetic tag, for the countries that have one (focus_bypass, #615).
    cosmetic: dict[str, str] | None = None
    #: Civil-war countries (D01, ...) and the country each split from (dynamic_tags).
    dynamic: dict[str, str] = field(default_factory=dict)
    #: The observed country's capital state (the country block's ``capital``), for supply paths.
    capital: int | None = None
    #: Ships and convoys the observed country lost or sank (losses.Losses, #246 item 10).
    losses: object | None = None
    #: The observed country's own division templates and experience pools (templates.py, #246 12).
    own_templates: list = field(default_factory=list)
    xp: dict = field(default_factory=dict)
    #: Opinions as the diplomacy screen shows them: every country's opinion OF the observed one
    #: (its ``active_relations/<me>/cached_sum``) and the observed one's of every other.
    opinions_of_me: dict[str, int] = field(default_factory=dict)
    my_opinions: dict[str, int] = field(default_factory=dict)
    #: The trade screen: export deals (resources.export blocks) both ways (read_trade_deals).
    trade: dict = field(default_factory=dict)
    #: The observed country's construction queue (read_construction).
    construction: list = field(default_factory=list)

    def owner_of(self, province: int, layer) -> str | None:
        state = layer.state_of(province) if layer is not None else None
        return self.states[state].owner if state in self.states else None

    def controller_of(self, province: int, layer) -> str | None:
        return self.controllers.get(province) or self.owner_of(province, layer)

    def factories(self, tag: str) -> dict[str, int]:
        """Factories in the states ``tag`` OWNS. Not what the production screen shows: that
        counts what the country controls, occupied states' factories in part (#489: 74/108/19
        here against 166/159/26 on the screen in 1943). ``live_industry`` puts the screen's
        numbers in when the log has a state line; ``SAVE_FACTORIES`` labels these."""
        out = {"civ": 0, "mil": 0, "dock": 0}
        for s in self.states.values():
            if s.owner == tag:
                out["civ"] += s.civ
                out["mil"] += s.mil
                out["dock"] += s.dock
        return out


@dataclass
class Intel:
    civilian: float | None = None
    army: float | None = None
    navy: float | None = None
    air: float | None = None
    assumed: bool = False


#: Per thread, while the save watch's pass is of one version of the file whatever the file holds
#: by now (#1591): ``mark`` is its ``(path, mtime, size)`` and ``date`` the save's.
PASS = threading.local()


@contextlib.contextmanager
def pass_of(mark: tuple | None, date=None):
    """This thread's reads of a save's own half are of the save ``mark`` names (None: no change)."""
    before = (getattr(PASS, "mark", None), getattr(PASS, "date", None))
    if mark is not None:
        PASS.mark, PASS.date = mark, date
    try:
        yield
    finally:
        PASS.mark, PASS.date = before


def _save_text(path) -> str:
    """The save's text from the read every reader of this save shares (savegame.read_text)."""
    return sg.read_text(Path(path))


def text_of_world(world, path) -> str:
    """The text ``world`` was read from, which its characters hold; else the text of ``path``
    now. #1591: the game writes its next save over the same file, so a reader that opened the
    file again put the next save's facts beside this world and called them this save's."""
    text = getattr(getattr(getattr(world, "full", None), "chars", None), "text", None)
    return text if isinstance(text, str) and text else _save_text(path)


def band(value: float | None, kind: str = "army") -> str:
    from . import intel as I

    return I.band(value, kind)


# --- reading the save -------------------------------------------------------------------------


def _int(value) -> int | None:
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return None


def _level(building) -> int:
    if isinstance(building, dict):
        return _int(building.get("level")) or 0
    return _int(building) or 0


def read_states(text: str) -> dict[int, StatePicture]:
    out: dict[int, StatePicture] = {}
    for sid, block in (sg.top_block(text, "states") or {}).items():
        ident = _int(sid)
        if ident is None or not isinstance(block, dict):
            continue
        picture = StatePicture(ident, block.get("owner") if isinstance(block.get("owner"), str) else None)
        buildings = block.get("buildings")
        if isinstance(buildings, dict):
            for name, attribute in _BUILDINGS.items():
                setattr(picture, attribute, _level(buildings.get(name)))
        pool = block.get("manpower_pool")
        if isinstance(pool, dict):
            picture.manpower = _int(pool.get("available")) or 0
            picture.locked = _int(pool.get("locked")) or 0
        if isinstance(block.get("resistance"), dict) and block["resistance"]:
            picture.resistance = block["resistance"]
        if isinstance(block.get("controller"), str):
            picture.controller = block["controller"]
        out[ident] = picture
    return out


def read_provinces(text: str, forts: dict[int, int] | None = None, ports: dict[int, int] | None = None
                   ) -> tuple[dict[int, str], dict[int, int], dict[int, tuple[int, int]]]:
    """``provinces={ N={ controller=TAG victory_points=V buildings={ supply_node={ level } } } }``:
    who holds a province that is not its state's owner's, the victory points (the map's numbers),
    and the supply hubs and railways (province buildings, not state ones)."""
    controllers: dict[int, str] = {}
    points: dict[int, int] = {}
    logistics: dict[int, tuple[int, int]] = {}
    for pid, block in (sg.top_block(text, "provinces") or {}).items():
        ident = _int(pid)
        if ident is None or not isinstance(block, dict):
            continue
        if isinstance(block.get("controller"), str):
            controllers[ident] = block["controller"]
        value = block.get("victory_points")
        value = value.get("_items", [None])[0] if isinstance(value, dict) else value
        if _int(value):
            points[ident] = _int(value)
        buildings = block.get("buildings")
        if isinstance(buildings, dict):
            hub, rail = _level(buildings.get("supply_node")), _level(buildings.get("rail_way"))
            if hub or rail:
                logistics[ident] = (hub, rail)
            fort = _level(buildings.get("bunker"))
            if fort and forts is not None:
                # Land forts (#246 item 24), public on the map; coastal_bunker is a separate key.
                forts[ident] = fort
            port = _level(buildings.get("naval_base"))
            if port and ports is not None:
                ports[ident] = port
    return controllers, points, logistics


def read_templates(text: str) -> dict[str, dict[str, str]]:
    """country -> template id -> name."""
    return {tag: {k: v[0] for k, v in by_id.items()} for tag, by_id in _read_templates(text).items()}


def _read_templates(text: str) -> dict[str, dict[str, tuple[str, str]]]:
    """country -> template id -> (name, division names group)."""
    out: dict[str, dict[str, tuple[str, str]]] = {}
    templates = sg.top_block(text, "division_templates") or {}
    for t in sg._as_list(templates.get("division_template")):
        if isinstance(t, dict) and isinstance(t.get("country"), str):
            group = t.get("division_names_group")
            out.setdefault(t["country"], {})[sg._ident(t.get("id"))] = (
                str(t.get("name", "")), str(group) if isinstance(group, str) else "")
    return out


def _division_name(d: dict, group: str, names) -> str:
    """The game's name for division ``d`` (division_names.py), or ""."""
    if names is None:
        return ""
    raw = d.get("division_name")
    if not isinstance(raw, dict):
        return ""
    own = raw.get("name") if isinstance(raw.get("name"), str) else None
    order = _int(raw.get("name_order"))
    return names.name(group, order, own) or ""


def _capitulated(block: dict) -> bool:
    """``diplomacy={ capitulated=yes }`` in a country's block (checked on a 1943 save: NOR, HOL,
    FRA and POL have it, SOV and GER do not)."""
    diplomacy = block.get("diplomacy") if isinstance(block, dict) else None
    value = diplomacy.get("capitulated") if isinstance(diplomacy, dict) else None
    return str(value).lower() in ("yes", "true")


def _is_armour(kind: str) -> bool:
    kind = kind.lower()
    return (("armor" in kind or "armour" in kind or "tank" in kind) and "destroyer" not in kind
            and "anti" not in kind)


def read_template_armour(text: str) -> dict[str, dict[str, float]]:
    """country -> template id -> share of the template's combat battalions that are tanks."""
    out: dict[str, dict[str, float]] = {}
    templates = sg.top_block(text, "division_templates") or {}
    for t in sg._as_list(templates.get("division_template")):
        if not isinstance(t, dict) or not isinstance(t.get("country"), str):
            continue
        regiments = t.get("regiments")
        if not isinstance(regiments, dict):
            continue
        total = armour = 0
        for kind, value in regiments.items():
            if kind.startswith("_"):
                continue
            n = len(sg._as_list(value))
            total += n
            if _is_armour(kind):
                armour += n
        if total:
            out.setdefault(t["country"], {})[sg._ident(t.get("id"))] = armour / total
    return out


def _ratio(block, value_key: str, need_key: str) -> float | None:
    if not isinstance(block, dict):
        return None

    def total(node) -> float | None:
        if not isinstance(node, dict):
            return None
        values = [sg._number(v.get("value")) for v in sg._as_list(node.get("value")) if isinstance(v, dict)]
        values = [v for v in values if v is not None]
        return sum(values) if values else None

    have, need = total(block.get(value_key)), total(block.get(need_key))
    if have is None or not need:
        return None
    return max(0.0, min(1.0, have / need))


def _unit_key(value) -> str:
    """``{ id=31387 type=4713 }`` -> ``"31387:4713"``: the key a combat block names a unit by."""
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict) and value.get("id") is not None:
        return f"{value.get('id')}:{value.get('type', '')}"
    return ""


def _equipment_held(block) -> int | None:
    """Items a division holds: the ``amount`` of each entry of its ``equipment`` block."""
    equipment = block.get("equipment") if isinstance(block, dict) else None
    if not isinstance(equipment, dict):
        return None
    return sum(_int(item.get("amount")) or 0
               for item in sg._as_list(equipment.get("equipment")) if isinstance(item, dict))


def _equipment_missing(requests) -> int:
    """Items the reinforcement queue still asks for; a division with no requests block asks for none."""
    if not isinstance(requests, dict):
        return 0
    reinforcement = requests.get("reinforcement")
    if not isinstance(reinforcement, dict):
        return 0
    missing = 0
    for request in sg._as_list(reinforcement.get("request")):
        need = request.get("need") if isinstance(request, dict) else None
        if isinstance(need, dict):
            missing += sum(_int(v) or 0 for v in need.values() if not isinstance(v, (dict, list)))
    return missing


def _acclimatisation(block) -> float | None:
    """The adapted climate's value against ``max_acclimatization``: 1.0 is fully adapted."""
    if not isinstance(block, dict):
        return None
    limit = sg._number(block.get("max_acclimatization"))
    if not limit:
        return None
    active = block.get("actively_gaining")
    kinds = [str(active)] if isinstance(active, str) else [k for k in block if k.endswith("_climate")]
    values = [sg._number(block.get(k)) for k in kinds]
    values = [v for v in values if v is not None]
    return max(0.0, min(1.0, max(values) / limit)) if values else None


def read_divisions(country: dict, tag: str, templates: dict[str, str], layer,
                   armour: dict[str, float] | None = None, groups: dict[str, str] | None = None,
                   names=None) -> list[Division]:
    units = country.get("units") if isinstance(country, dict) else None
    out = []
    if not isinstance(units, dict):
        return out
    for d in sg._as_list(units.get("division")):
        if not isinstance(d, dict):
            continue
        province = _int(d.get("location"))
        if province is None:
            continue
        raw_id = d.get("id")
        ident = sg._ident(raw_id[0] if isinstance(raw_id, list) and raw_id else raw_id)
        state = layer.state_of(province) if layer is not None else None
        terrain = ""
        if layer is not None and province in layer.provinces:
            terrain = layer.provinces[province].terrain
        template_id = sg._ident(d.get("division_template_id"))
        out.append(Division(
            id=ident, country=tag,
            template=templates.get(template_id, "") or "?",
            name=_division_name(d, (groups or {}).get(template_id, ""), names),
            province=province, state=state, terrain=terrain,
            organisation=sg._number(d.get("organisation")),
            manpower=_ratio(d.get("army_manpower"), "army_manpower_value", "army_manpower_need"),
            dig_in=sg._number(d.get("dig_in")),
            supply=sg._number(d.get("army_current_supply_ratio")),
            key=_unit_key(raw_id), strength=sg._number(d.get("strength")),
            max_supply=sg._number(d.get("max_supply")), dig_in_cap=sg._number(d.get("dig_in_cap")),
            out_of_supply_days=_int(d.get("out_of_supply_days")),
            experience=sg._number(d.get("experience")),
            last_combat=d.get("last_combat_date") if isinstance(d.get("last_combat_date"), str) else None,
            str_damage=sg._number(d.get("str_damage")), org_damage=sg._number(d.get("org_damage")),
            equipment_held=_equipment_held(d), equipment_missing=_equipment_missing(d.get("requests")),
            acclimatisation=_acclimatisation(d.get("acclimatization")),
            armour=(armour or {}).get(sg._ident(d.get("division_template_id")))))
    return out


def army_leaders(block) -> dict[str, str]:
    """``unit key -> leader character id`` from every group in a country block that lists its
    units as ``member={ unit={ id type } }`` next to a ``leader`` (the armies)."""
    out: dict[str, str] = {}

    def walk(node, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        if "member" in node and isinstance(node.get("leader"), dict):
            leader = sg._ident(node["leader"])
            for m in sg._as_list(node["member"]):
                key = _unit_key(m.get("unit")) if isinstance(m, dict) else ""
                if key and leader:
                    out.setdefault(key, leader)
        for k, v in node.items():
            if isinstance(v, (dict, list)) and k not in ("units", "equipment", "production"):
                walk(v, depth + 1)

    walk(block)
    return out


_RANK_BLOCK = re.compile(r"(?:corps_commander|field_marshal)=\{\s*id=\{ id=(\d+) type=\d+ \}")
_RANK_BLOCKS = tuple(re.compile(rank + r"=\{\s*id=\{ id=(\d+) type=\d+ \}")
                     for rank in ("corps_commander", "field_marshal"))
_ATTACK = re.compile(r"\battack_skill=(\d+)")
_DEFENSE = re.compile(r"\bdefense_skill=(\d+)")


def leader_skills(text: str) -> dict[str, tuple[int, int]]:
    """``leader id -> (attack skill, defence skill)`` for every general and field marshal. An army's
    ``leader={ id=163 type=4713 }`` names the character's rank block (``corps_commander={ id={ id=163
    type=4713 } ... attack_skill=3 defense_skill=2 }``), not the character, so the rank blocks are
    indexed by their own id (checked on the 1939 CHI save: leader 163 is Falkenhausen's)."""
    out: dict[str, tuple[int, int]] = {}
    # Each rank's blocks are searched for by their literal start and put back in the order of
    # the text: the same matches as _RANK_BLOCK, whose alternation is tried at every character
    # of the save (#637: 1.4 s of a tree build on a 1941 save).
    found = sorted((m for rank in _RANK_BLOCKS for m in rank.finditer(text)), key=lambda m: m.start())
    for i, m in enumerate(found):
        end = min(m.end() + 3000, found[i + 1].start() if i + 1 < len(found) else len(text))
        chunk = text[m.end():end]
        cut = chunk.find("character={")
        if cut >= 0:
            chunk = chunk[:cut]
        a, d = _ATTACK.search(chunk), _DEFENSE.search(chunk)
        out[m.group(1)] = (int(a.group(1)) if a else 0, int(d.group(1)) if d else 0)
    return out


def _assign_generals(block, divisions, skills: dict[str, tuple[int, int]]) -> None:
    if not skills or not divisions:
        return
    leaders = army_leaders(block)
    for d in divisions:
        lid = leaders.get(d.key)
        if lid in skills:
            d.leader_attack, d.leader_defense = skills[lid]


def _line_short(line: dict) -> dict[str, float]:
    """The resources a production line lacks, by resource: the save's ``resources`` entries with
    ``need`` above zero (``{ resource=chromium amount=38 need=28 }``: 28 more wanted than it
    gets). {} when the line gets all it asks for. The fact check of 12-25 (#490): the model
    named steel and rubber shortages the save did not show, and missed the chromium one it did."""
    out: dict[str, float] = {}
    block = line.get("resources")
    items = block.get("_items", []) if isinstance(block, dict) else []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("resource"), str):
            continue
        try:
            need = float(item.get("need") or 0)
        except (TypeError, ValueError):
            continue
        if need > 0:
            out[item["resource"]] = out.get(item["resource"], 0.0) + need
    return out


def _line_counts(production) -> list[tuple[int | None, int | None, dict[str, float]]]:
    """(requested, active, short) factories of each military then naval line, in the order
    savegame._read_production reads them; ``short``: the resources it lacks (``_line_short``)."""
    out = []
    if not isinstance(production, dict):
        return out
    for key in ("military_lines", "naval_lines"):
        for line in sg._as_list(production.get(key)):
            if isinstance(line, dict):
                req = sg._integer(line.get("requested_factories"))
                act = sg._integer(line.get("active_factories"))
                out.append((req if req is not None else sg._integer(line.get("queued_factories")),
                            act if act is not None else 0, _line_short(line)))
    return out


def read_production(country: dict, names: dict[str, str]) -> list[ProductionLine]:
    """The country's lines; each also carries ``requested`` and ``active`` factories (the save's
    ``factories`` is what a line asked for, not what runs on it: live 1940.1.1 the USSR had 52
    of 60 requested running)."""
    holder = GameState()
    production = country.get("production") if isinstance(country, dict) else None
    sg._read_production(holder, production, names, set())
    counts = _line_counts(production)
    if len(counts) == len(holder.production):
        for line, (req, act, short) in zip(holder.production, counts, strict=True):
            line.requested, line.active, line.short = req, act, short
    return holder.production


def read_construction(country: dict) -> list[dict]:
    """The construction queue (``production.general_lines`` ``building`` entries): building,
    state, levels left, civilian factories on it, progress and days left."""
    production = country.get("production") if isinstance(country, dict) else None
    lines = production.get("general_lines") if isinstance(production, dict) else None
    out = []
    for entry in sg._as_list(lines.get("building") if isinstance(lines, dict) else None):
        what = entry.get("building") if isinstance(entry, dict) else None
        if not isinstance(what, dict):
            continue
        cost, done = sg._number(entry.get("cost")), sg._number(entry.get("produced")) or 0.0
        speed = sg._number(entry.get("speed"))
        out.append({"building": str(what.get("template", "?")), "where": _int(what.get("location")),
                    "levels": max(sg._integer(entry.get("amount")) or 1, 1),
                    "factories": sg._integer(entry.get("active_factories")) or 0,
                    "progress": round(done / cost, 2) if cost else None,
                    "days_left": round(max(cost - done, 0) / speed) if cost and speed else None})
    return out


_COUNTRY_HEAD = re.compile(r"\n\t([A-Z][A-Z0-9]{2})=\{\n")
#: _COUNTRY_HEAD from the line's first character on (sg.line_matches).
_COUNTRY_LINE = re.compile(r"\t([A-Z][A-Z0-9]{2})=\{\n")
_RELATIONS = re.compile(r"\n\t\tdiplomacy=\{\n\t\t\tactive_relations=\{\n")
_FIELD = re.compile(r'\b(country|resource|delivered|lended_cic)="?([\w.]+)"?')
_CACHED = re.compile(r"\n\t{5}cached_sum=(-?[\d.]+)")


def _country_heads(text: str) -> tuple[list[int], list[str]]:
    start = text.find("\ncountries={")
    if start < 0:
        return [], []
    found = sg.line_matches(text, _COUNTRY_LINE, "\t", start, lead=1)
    if found is not None:
        heads = [(m.start() - 1, m.group(1)) for m in found]
    else:
        heads = [(m.start(), m.group(1)) for m in _COUNTRY_HEAD.finditer(text, start)]
    return [p for p, _ in heads], [t for _, t in heads]


def _owner_at(pos: int, starts: list[int], tags: list[str]) -> str | None:
    import bisect

    k = bisect.bisect_right(starts, pos) - 1
    return tags[k] if k >= 0 else None


def opinions_of(text: str, me: str, heads=None) -> dict[str, int]:
    """Every country's opinion OF ``me``, as its diplomacy screen shows it: the ``cached_sum`` of
    the ``<me>`` entry in that country's ``active_relations`` (0 when it has an entry list but
    none for ``me``). Live 1940.1.1 the view gave the USSR's opinion of Germany (-85) as
    Germany's of the USSR (-10)."""
    starts, tags = heads or _country_heads(text)
    out: dict[str, int] = {}
    key = f"\n\t\t\t\t{me}={{\n"
    for m in _RELATIONS.finditer(text, starts[0] if starts else 0):
        tag = _owner_at(m.start(), starts, tags)
        if not tag or tag == me:
            continue
        end = text.find("\n\t\t\t}\n", m.end())
        at = text.find(key, m.end() - 1, end if end > 0 else len(text))
        if at < 0:
            out[tag] = 0
            continue
        stop = text.find("\n\t\t\t\t}", at + len(key))
        found = _CACHED.search(text, at, stop if stop > 0 else len(text))
        out[tag] = round(float(found.group(1))) if found else 0
    return out


def read_trade_deals(text: str, me: str, heads=None) -> dict:
    """The trade screen: what ``me`` exports (its own ``resources.export`` blocks) and imports
    (other countries' export blocks naming it), with the civilian factories each deal moves
    (``lended_cic``: the buyer pays the seller in factories). ``resources.delivery_routes`` is
    not trade: it is a cached path to every country (438 entries live), so it is not read."""
    starts, tags = heads or _country_heads(text)
    exports: dict[str, dict] = {}
    imports: dict[str, dict] = {}
    pos = starts[0] if starts else 0
    while True:
        pos = text.find("\texport={\n", pos)
        if pos < 0:
            break
        line = text.rfind("\n", 0, pos) + 1
        indent = text[line:pos + 1]
        end = text.find("\n" + indent + "}", pos)
        if end < 0:
            break
        found = dict(_FIELD.findall(text, pos, end))
        pos = end
        if "resource" not in found or "country" not in found:
            continue
        seller, buyer = _owner_at(line, starts, tags), found["country"]
        if me not in (seller, buyer) or seller == buyer:
            continue
        book, other = (exports, buyer) if seller == me else (imports, seller)
        deal = book.setdefault(other, {"resources": {}, "civ": 0})
        amount = round(float(found.get("delivered") or 0))
        deal["resources"][found["resource"]] = deal["resources"].get(found["resource"], 0) + amount
        deal["civ"] += round(float(found.get("lended_cic") or 0))
    return {"exports": exports, "imports": imports}


def neighbours_of(tag: str, states: dict[int, StatePicture], controllers: dict[int, str],
                  layer) -> list[str]:
    """Countries holding a province that borders one ``tag`` holds, most shared borders first."""
    if layer is None:
        return []
    mine = {p for sid, s in states.items() if s.owner == tag for p in _provinces(layer, sid)}
    mine = {p for p in mine if controllers.get(p, tag) == tag} | {
        p for p, c in controllers.items() if c == tag}
    counts: dict[str, int] = {}
    for p in mine:
        for n in layer.neighbours(p):
            if n in mine:
                continue
            state = layer.state_of(n)
            holder = controllers.get(n) or (states[state].owner if state in states else None)
            if holder and holder != tag:
                counts[holder] = counts.get(holder, 0) + 1
    return [t for t, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


def _rank_wanted(me: str, player: str | None, named, near: list[str], members,
                 states: dict[int, StatePicture]) -> list[str]:
    """The countries to read, most needed first, since only MAX_COUNTRIES of them are read. The
    person's country, then the named ones (enemies and ``also``) that share a border, most border
    first, then the other named ones by states owned, then other neighbours and faction members.
    Named countries used to go in the order given, which live is alphabetical: with 24 enemies the
    cut fell before SOV and the eastern front read as empty (#663)."""
    named = [t for t in dict.fromkeys(named) if t and t != me]
    size: dict[str, int] = {}
    for state in states.values():
        if state.owner:
            size[state.owner] = size.get(state.owner, 0) + 1
    wanted = [me] + ([player] if player and player != me else [])
    wanted += [t for t in near if t in named and t not in wanted]
    wanted += [t for t in sorted(named, key=lambda t: (-size.get(t, 0), t)) if t not in wanted]
    wanted += [t for t in near if t not in wanted]
    wanted += [t for t in members if t not in wanted]
    return wanted


def _provinces(layer, state: int) -> list[int]:
    found = layer.states.get(state) if layer is not None else None
    return list(getattr(found, "provinces", []) or [])


def _read_shared(text: str, world: World, me: str, layer, names):
    """The parts of the other panels that belong to no one country: factions, the country order,
    the air bases, the characters index, and the own country's intelligence networks."""
    from . import world_full as F

    try:
        shared = F.FullWorld()
        spans = sg.top_level_spans(text)
        shared.order = F.country_order(text, spans)
        shared.factions = F.read_factions(text, spans)
        shared.air_top = F.top(text, spans, "strategic_air")
        shared.base_state = F.read_air_bases(shared.air_top)
        shared.chars = F.Characters(text, spans)
        shared.doctrine_top = F.top(text, spans, "doctrine")
        index = shared.order.index(me) + 1 if me in shared.order else None
        shared.networks = F.read_networks(F.top(text, spans, "strategic_operatives"), index)
        shared.supply = F.read_supply(F.top(text, spans, "supply_system_2"), me)
        return shared
    except Exception as exc:  # noqa: BLE001
        world.full_error = f"shared: {type(exc).__name__}: {exc}"
        return None


_WAR_RELATION = re.compile(r'war_relation=\{[^{}]*?\bfirst="?([A-Z][A-Z0-9]{2})"?'
                           r'[^{}]*?\bsecond="?([A-Z][A-Z0-9]{2})"?')


def war_opponents(text: str, me: str) -> set[str]:
    """Every country at war with ``me``, from every ``war_relation`` in the save.

    A war is written once per pair, in the active_relations of the country listed ``first``.
    Live 11-28 France, Poland and Romania joined Czechoslovakia against Germany: their war
    relations sat in THEIR blocks (first=FRA, second=GER), Germany's own block had none, and the
    brief called them "at peace" and the front report left them out."""
    out: set[str] = set()
    for first, second in _WAR_RELATION.findall(text):
        if first == me and second != me:
            out.add(second)
        elif second == me and first != me:
            out.add(first)
    return out


_COSMETIC = re.compile(r'\n\t(?:([A-Z][A-Z0-9]{2})=\{|\tcosmetic_tag="?([A-Za-z0-9_]+))')
#: The two halves of _COSMETIC: a country's first line (from its tab on), a cosmetic tag's line.
_COSMETIC_COUNTRY = re.compile(r"\t([A-Z][A-Z0-9]{2})=\{")
_COSMETIC_TAG = re.compile(r'\n\t\tcosmetic_tag="?([A-Za-z0-9_]+)')


def read_cosmetic(text: str) -> dict[str, str]:
    """``{tag: cosmetic tag}`` from the save's ``countries`` block, by its layout."""
    start = text.find("\ncountries={")
    out: dict[str, str] = {}
    if start < 0:
        return out
    heads = sg.line_matches(text, _COSMETIC_COUNTRY, "\t", start, lead=1)
    if heads is not None:
        # The same two kinds of line _COSMETIC reads, each found on its own: the countries'
        # first lines by the save's line index, the cosmetic tags by their literal start.
        starts = [m.start() for m in heads]
        tags = [m.group(1) for m in heads]
        for m in _COSMETIC_TAG.finditer(text, start):
            k = bisect.bisect_right(starts, m.start()) - 1
            if k >= 0:
                out.setdefault(tags[k], m.group(1))
        return out
    tag = None
    for found, cosmetic in _COSMETIC.findall(text, start):
        if found:
            tag = found
        elif tag:
            out.setdefault(tag, cosmetic)
    return out


def read_world(path: Path, me: str, *, layer=None, also: tuple[str, ...] = (),
               division_names=None) -> World:
    """The save at ``path``, read for country ``me``: its own block, and the countries next to it
    or named in ``also`` (its enemies, the person's country), up to MAX_COUNTRIES."""
    started = time.time()
    path = Path(path)
    from .shared_read import read_shared

    magic = read_shared(path, 8)                         # never in the game's way (#1467)
    if magic.startswith(b"HOI4bin") or bytes(1) in magic:
        raise ValueError(f"{path.name} is a binary save: set save_as_binary=no in settings.txt")
    text = sg.read_text(path)
    head = sg._head(text)
    world = World(date=head.get("date") if isinstance(head.get("date"), str) else None,
                  path=path, player=head.get("player") if isinstance(head.get("player"), str) else None)
    world.date = sg.save_date(world.date) if world.date else None
    world.states = read_states(text)
    world.controllers, world.vp, world.logistics = read_provinces(text, world.forts, world.ports)
    full_templates = _read_templates(text)
    templates = {tag: {k: v[0] for k, v in by_id.items()} for tag, by_id in full_templates.items()}
    groups = {tag: {k: v[1] for k, v in by_id.items()} for tag, by_id in full_templates.items()}
    try:
        armour = read_template_armour(text)
    except Exception:  # noqa: BLE001 - template composition is an extra; the army reads without it
        armour = {}
    names = sg._equipment_names_fast(text) or sg._equipment_ids(sg.top_block(text, "equipments") or {})
    from . import world_full as F

    shared = _read_shared(text, world, me, layer, names)
    mine = sg.country_block(text, me)
    members = []
    enemies: list[str] = []
    if mine is not None and shared is not None:
        enemies = [t for t, r in F.read_relations(mine, me)[0].items() if "war" in r]
        found = shared.faction_of(me)
        members = [m for m in (found["members"] if found else []) if m != me]
    world.enemies = set(enemies) | war_opponents(text, me)
    world.cosmetic = read_cosmetic(text)
    if isinstance(mine, dict):
        world.capital = _int(mine.get("capital"))
    enemies = sorted(world.enemies)
    try:
        from .designers import read_variants

        world.variants = read_variants(text, me)
    except Exception as exc:  # noqa: BLE001 - designs that cannot be read must not cost the army
        world.full_error = world.full_error or f"designs: {type(exc).__name__}: {exc}"
    try:
        from . import losses as LS

        world.losses = LS.read(text, me)
    except Exception as exc:  # noqa: BLE001 - losses that cannot be read must not cost the army
        world.full_error = world.full_error or f"losses: {type(exc).__name__}: {exc}"
    try:
        from .battles import read_combat

        world.combat = read_combat(text)
    except Exception as exc:  # noqa: BLE001 - battles that cannot be read must not cost the army
        world.full_error = world.full_error or f"combat: {type(exc).__name__}: {exc}"
    try:
        from . import templates as TP

        world.own_templates = TP.read_own(text, me)
        world.xp = TP.read_xp(mine)
        world.template_battalions = TP.read_battalions(text)
    except Exception as exc:  # noqa: BLE001 - templates that cannot be read must not cost the army
        world.full_error = world.full_error or f"templates: {type(exc).__name__}: {exc}"
    near = neighbours_of(me, world.states, world.controllers, layer)
    wanted = _rank_wanted(me, world.player, (*also, *enemies), near, members, world.states)
    # An enemy across a land border is read whatever the cap: a front against a country left
    # unread printed as empty, "enemy seen 0" and "empty province: walk in" (#721).
    bordering = set(near) & world.enemies
    wanted = wanted[:MAX_COUNTRIES + 1] + [t for t in wanted[MAX_COUNTRIES + 1:] if t in bordering]
    skills_by_leader = wars = None
    for tag in wanted:
        block = mine if tag == me else sg.country_block(text, tag)
        if block is None:
            continue
        country = CountryPicture(tag, read_divisions(block, tag, templates.get(tag, {}), layer,
                                                   armour.get(tag), groups.get(tag, {}),
                                                   division_names),
                                 read_production(block, names),
                                 capitulated=_capitulated(block), capital=_int(block.get("capital")))
        world.countries[tag] = country
        try:
            if skills_by_leader is None:
                skills_by_leader = leader_skills(text)
            _assign_generals(block, country.divisions, skills_by_leader)
        except Exception as exc:  # noqa: BLE001 - generals are an extra; the army reads without them
            world.full_error = world.full_error or f"generals: {type(exc).__name__}: {exc}"
        if shared is not None:
            try:
                owned = [st for st in world.states.values() if st.owner == tag]
                country.full = shared.countries[tag] = F.read_country(
                    block, tag, names=names, chars=shared.chars, air_top=shared.air_top,
                    base_state=shared.base_state, states_owned=owned, layer=layer,
                    doctrine_top=shared.doctrine_top if tag == me else None,
                    index=(shared.order.index(tag) + 1 if tag in shared.order else None),
                    province_state=(layer.state_of if layer is not None else None), own=tag == me)
                if wars is None:
                    wars = F.read_wars(text)
                F.add_wars(country.full.relations, wars.get(tag, {}))
            except Exception as exc:  # noqa: BLE001 - a panel that cannot be read must not cost the army
                world.full_error = f"{tag}: {type(exc).__name__}: {exc}"
    world.full = shared
    world.dynamic = dynamic_tags(text)
    try:
        heads = _country_heads(text)
        world.opinions_of_me = opinions_of(text, me, heads)
        world.trade = read_trade_deals(text, me, heads)
        relations = ((mine.get("diplomacy") or {}).get("active_relations") or {}) if isinstance(
            mine, dict) and isinstance(mine.get("diplomacy"), dict) else {}
        world.my_opinions = {t: round(sg._number(r.get("cached_sum")) or 0) for t, r in relations.items()
                             if isinstance(r, dict) and t != me}
        world.construction = read_construction(mine) if isinstance(mine, dict) else []
    except Exception as exc:  # noqa: BLE001 - the diplomacy and trade screens are extras
        world.full_error = world.full_error or f"opinions/trade: {type(exc).__name__}: {exc}"
    world.seconds = round(time.time() - started, 2)
    return world


_DYNAMIC = re.compile(r"\n\t(D\d\d)=\{\n")
_DYNAMIC_LINE = re.compile(r"\t(D\d\d)=\{\n")
_ORIGINAL = re.compile(r'\n\t\toriginal_tag="?(\w{3})"?')


def dynamic_tags(text: str) -> dict[str, str]:
    """The civil-war countries in the save (D01, D02, ...) and the country each split from.

    Live 11-29 Germany's brief showed battles of D02 and D08 and divisions "out of supply in
    Extremadura, Vladivostok" while at peace: its volunteers in the Spanish and a Soviet civil
    war. The tags meant nothing to the model, which logged a "POL skirmish" it could not explain.
    """
    start = text.find("\ncountries={")
    if start < 0:
        return {}
    out: dict[str, str] = {}
    found = sg.line_matches(text, _DYNAMIC_LINE, "\t", start, lead=1)
    for m in found if found is not None else _DYNAMIC.finditer(text, start):
        # original_tag sits late in the block (126k characters in on a 1938 save).
        end = text.find("\n\t}\n", m.end())
        found = _ORIGINAL.search(text, m.end(), end if end > 0 else len(text))
        if found:
            out[m.group(1)] = found.group(1)
    return out


# --- what the country can see -------------------------------------------------------------------


def _about(n: int) -> str:
    if n < 10:
        return f"~{n}"
    step = 5 if n < 100 else 10
    return f"~{int(round(n / step) * step)}"


@dataclass
class Picture:
    """``World`` filtered to what ``me`` can see."""

    me: str
    date: str | None
    own: list[Division]
    #: Foreign divisions next to ``me``'s units or land, by country.
    contact: dict[str, list[Division]]
    foreign: dict[str, dict]
    #: Border states on the other side: state id -> (holder, terrain).
    borders: dict[int, tuple[str, str]]
    #: The country's own factories and production lines, from the same save.
    industry: dict[str, int] = field(default_factory=dict)
    production: list[ProductionLine] = field(default_factory=list)
    #: The save and the intel readings this picture was filtered from, for the other panels.
    world: World | None = None
    intel: dict[str, Intel] = field(default_factory=dict)
    #: The provinces the country sees (its land, where its divisions stand, their neighbours).
    seen: set[int] = field(default_factory=set)
    #: The battles it can see and how fit each of its divisions is (battles.py, condition.py).
    battles: list = field(default_factory=list)
    conditions: list = field(default_factory=list)
    #: Unit keys of the enemy divisions that are in a battle with one of the country's own.
    engaged: set[str] = field(default_factory=set)
    #: Unit keys of the country's own divisions in a battle.
    fighting: set[str] = field(default_factory=set)
    #: Faction partners, subjects and the overlord: their divisions are on the player's map.
    allies: set[str] = field(default_factory=set)
    allied: dict[str, list[Division]] = field(default_factory=dict)
    #: Where ``industry`` comes from (#489): the save's owned states, or the production screen.
    industry_source: str = ""


#: The labels of the country's own factory counts (#489). The production screen counts what the
#: country controls (an occupied state's factories in part); a save's states give what it owns.
SAVE_FACTORIES = ("save, states you own only: factories in occupied states are not counted, so the "
                  "production screen shows more")
LIVE_FACTORIES = "production screen, log {date}"


def live_industry(pic: Picture | None, state) -> None:
    """Put the production screen's own factory counts (the log's state line: ``civ``, ``mil``,
    ``doc``) into ``pic.industry``, labelled with the log date. Nothing changes without a state
    line that carries them: the save's owned-state counts stay, labelled as such (#489)."""
    if pic is None:
        return
    if not pic.industry_source:
        pic.industry_source = SAVE_FACTORIES
    if state is None or not getattr(state, "date", None):
        return
    fields = ("civilian_factories", "military_factories", "dockyards")
    known = getattr(state, "known", lambda _f: True)
    if not known("date") or not all(known(f) for f in fields):
        return
    civ, mil, dock = (getattr(state, f, None) for f in fields)
    if not all(isinstance(v, int) for v in (civ, mil, dock)) or not (civ or mil or dock):
        return                       # a state line never read leaves the GameState's zeros
    pic.industry = {"civ": civ, "mil": mil, "dock": dock}
    pic.industry_source = LIVE_FACTORIES.format(date=state.date)


def allies_of(world: World, me: str) -> set[str]:
    """Faction partners, subjects and overlord of ``me`` in the save (world_full), else none."""
    full = getattr(world, "full", None)
    if full is None:
        return set()
    out: set[str] = set()
    faction = full.faction_of(me) if hasattr(full, "faction_of") else None
    out |= set((faction or {}).get("members") or [])
    own = full.countries.get(me) if getattr(full, "countries", None) else None
    for other, rel in (own.relations if own is not None else {}).items():
        if "puppet" in rel:
            out.add(other)
    out.discard(me)
    return out


def _held(world: World, me: str, layer) -> set[int]:
    """The provinces ``me`` holds: its own not occupied by others, and others' it occupies."""
    held: set[int] = set()
    if layer is not None:
        for sid, s in world.states.items():
            if s.owner == me:
                held |= {p for p in _provinces(layer, sid) if world.controllers.get(p, me) == me}
        held |= {p for p, c in world.controllers.items() if c == me}
    return held


def picture(world: World, me: str, intel: dict[str, Intel], layer) -> Picture:
    mine = world.countries.get(me, CountryPicture(me))
    held = _held(world, me, layer)
    contact_provinces = held | {d.province for d in mine.divisions}
    seen = set(contact_provinces)
    borders: dict[int, tuple[str, str]] = {}
    if layer is not None:
        for p in contact_provinces:
            for n in layer.neighbours(p):
                seen.add(n)
                holder = world.controller_of(n, layer)
                state = layer.state_of(n)
                if holder and holder != me and state is not None and state not in borders:
                    terrain = layer.provinces[n].terrain if n in layer.provinces else ""
                    borders[state] = (holder, terrain)
    contact: dict[str, list[Division]] = {}
    foreign: dict[str, dict] = {}
    for tag, country in world.countries.items():
        if tag == me:
            continue
        # A division in a sea province is on transports: a player sees the convoy's ships, not
        # the divisions aboard (#704).
        near = [d for d in country.divisions if d.province in seen and not at_sea(d, layer)]
        if near:
            contact[tag] = near
        foreign[tag] = _foreign(world, country, near, intel.get(tag) or Intel(
            DEFAULT_INTEL, DEFAULT_INTEL, DEFAULT_INTEL, DEFAULT_INTEL, assumed=True))
    pic = Picture(me, world.date, list(mine.divisions), contact, foreign, borders,
                  world.factories(me), list(mine.production), world, dict(intel), seen)
    pic.industry_source = SAVE_FACTORIES
    # A player sees every allied division on the map (its faction partners, its subjects and its
    # overlord): fog audit row 4, the vision the LLM lacked.
    pic.allies = allies_of(world, me)
    pic.allied = {tag: list(world.countries[tag].divisions) for tag in sorted(pic.allies)
                  if tag in world.countries and world.countries[tag].divisions}
    from . import battles as B
    from . import condition as C

    pic.battles = B.resolve(world, me, layer, seen)
    fighting = {}
    for b in pic.battles:
        if b.own_side is None or b.kind != "land":
            continue
        raw = next((r for r in world.combat if r.ident == b.ident and r.kind == b.kind), None)
        if raw is not None:
            side = raw.attacker if b.own_side == "attacker" else raw.defender
            other = raw.defender if b.own_side == "attacker" else raw.attacker
            own_keys = {d.key for d in mine.divisions}
            for k in side.keys:
                if k in own_keys:
                    fighting[k] = "reserve" if k in side.reserves else "line"
            pic.engaged |= {k for k in other.keys if k not in own_keys}
    pic.conditions = C.assess(world, me, layer, fighting)
    pic.fighting = set(fighting)
    return pic


def at_sea(division: Division, layer) -> bool:
    """Whether ``division`` stands in a sea province (map/definition.csv type ``sea``), that is, on
    transports. Without the map, the save reader's ``ocean`` terrain says the same (#704)."""
    info = layer.provinces.get(division.province) if layer is not None else None
    if info is not None:
        return getattr(info, "kind", "") == "sea"
    return division.terrain == "ocean"


def _foreign(world: World, country: CountryPicture, near: list[Division], intel: Intel) -> dict:
    """Another country as its ledger row shows it (fog.py: the per-item NIntel thresholds of
    00_defines.lua). Divisions: a range from 5% army, exact from 70%; template names from 30%,
    template counts from 50% (exact 70%); factories from 10% civilian, exact from 50%. Its
    production lines are never in the ledger (fog.NEVER)."""
    from . import fog

    seed = world.date or ""
    tag = country.tag
    out: dict = {"tag": tag, "intel": {
        "army": band(intel.army), "civilian": band(intel.civilian, "civilian"),
        **({"assumed": True} if intel.assumed else {})}}
    total = len(country.divisions)
    shown = fog.show("divisions", total, tag, intel, seed)
    if fog.untag(shown) == fog.HIDDEN:
        out["divisions"] = f"at least {len(near)} seen" if near else fog.HIDDEN
    else:
        out["divisions"] = at_least(shown, len(near))
    if fog.allowed("template_basic", intel):
        counts = _templates(country.divisions)
        if fog.allowed("template_units", intel):
            # By name, not by count: an order by the true count would rank them (a leak).
            out["templates"] = {name: fog.show("template_units", n, tag, intel, f"{seed}|{name}")
                                for name, n in sorted(counts.items())}
        else:
            out["templates"] = sorted(counts)
    factories = world.factories(tag)
    if fog.allowed("factories", intel):
        out["factories"] = {k: fog.show(f"factories.{k}", v, tag, intel, seed)
                            for k, v in factories.items()}
    else:
        out["factories"] = fog.HIDDEN
    out["production"] = fog.HIDDEN
    return out


def at_least(shown: str, seen: int) -> str:
    """An intel range never lower than the divisions on the map: live 1940.1.1 the brief read
    "PER 0-32 (11 at the border)", a low end the screen itself contradicts."""
    if seen <= 0:
        return shown
    from . import fog

    tagged = (shown or "").startswith(fog.OPEN)
    m = re.fullmatch(r"(\d+)-(\d+)|~(\d+)", fog.untag(shown or ""))
    if not m:
        return shown
    low = int(m.group(1) or m.group(3))
    high = int(m.group(2) or m.group(3))
    low, high = max(low, seen), max(high, seen)
    text = f"{low}-{high}" if high > low else f"~{low}"
    return f"{fog.OPEN}{text}{fog.CLOSE}" if tagged else text


def _templates(divisions: list[Division]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for d in divisions:
        counts[d.template] = counts.get(d.template, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


# --- words for the brief and the query tool -------------------------------------------------------


def _avg(values) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def _state_name(index, state: int | None) -> str:
    if state is None:
        return "?"
    if index is not None:
        info = index.states.get(str(state))
        if info is not None and info.name:
            return info.name
    return f"state {state}"


def _group_line(index, state, divisions: list[Division], foe: list[Division] | None = None) -> str:
    org = _avg(d.organisation for d in divisions)
    mp = _avg(d.manpower for d in divisions)
    dig = _avg(d.dig_in for d in divisions)
    terrain = divisions[0].terrain if divisions else ""
    kinds = ", ".join(f"{n} {t}" for t, n in list(_templates(divisions).items())[:3])
    if state is None and terrain == "ocean":
        # A sea province has no state: these are divisions on transports (the 1940 Norway
        # landing read "? [ocean]" in the overnight campaign, 2026-11-22).
        text = f"At sea, on transports: {len(divisions)} ({kinds})"
    else:
        text = (f"{_state_name(index, state)}" + (f" [{terrain}]" if terrain else "")
                + f": {len(divisions)} ({kinds})")
    bits = []
    if org is not None:
        bits.append(f"org {org:.0f}")
    if mp is not None:
        bits.append(f"manpower {mp:.0%}")
    if dig:
        bits.append(f"dug in {dig:.0f}")
    if bits:
        text += " " + ", ".join(bits)
    if foe:
        by_country: dict[str, list[Division]] = {}
        for d in foe:
            by_country.setdefault(d.country, []).append(d)
        parts = []
        for tag, divs in sorted(by_country.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            kinds = ", ".join(f"{n} {t}" for t, n in list(_templates(divs).items())[:2])
            parts.append(f"{len(divs)} {tag} ({kinds})")
        text += " | facing " + ", ".join(parts)
    return text


def _abroad_lines(pic: Picture, layer, name_of) -> list[str]:
    """Own divisions standing in another country's land while not at war with it: volunteers
    (or troops with access). The civil-war tags among those countries are named by the country
    they split from, so 'D08' reads as a Soviet civil war and not as an unknown enemy."""
    world = getattr(pic, "world", None)
    if world is None or layer is None:
        return []
    enemies = getattr(world, "enemies", set()) or set()
    abroad: dict[str, list] = {}
    for d in pic.own:
        owner = world.owner_of(d.province, layer)
        if owner and owner != pic.me and owner not in enemies:
            abroad.setdefault(owner, []).append(d)
    if not abroad:
        return []

    parts = []
    for tag, divs in sorted(abroad.items(), key=lambda kv: -len(kv[1])):
        places = sorted({name_of(d.state) for d in divs})
        parts.append(f"{len(divs)} in {tag}'s land ({', '.join(places[:3])})")
    return ["  Abroad, not at war with the owner (volunteers or access; battles there are not "
            "wars of yours): " + "; ".join(parts)]


_COUNTRY_NAMES: dict[str, dict[str, str]] = {}


def country_names(index) -> dict[str, str]:
    """Tag -> English name from the game's localisation (world_public.country_names), once."""
    playset = getattr(index, "playset", None)
    game_dir = getattr(playset, "game_dir", None)
    if game_dir is None:
        return {}
    key = "|".join([str(game_dir)] + [str(m.path) for m in getattr(playset, "mods", ()) or ()])
    if key not in _COUNTRY_NAMES:
        from .world_public import country_names as read_names

        # the playset's own names too: a total conversion's countries (#656)
        _COUNTRY_NAMES[key] = read_names(Path(game_dir), playset)
    return _COUNTRY_NAMES[key]


def country_label(index, world, tag: str, more: str = "") -> str:
    """``Germany (GER)``; a civil-war tag reads ``Latvia split-off (D04)``. ``more`` goes inside
    the brackets after the tag."""
    from .world_public import SHOWN

    names = country_names(index)
    parent = (getattr(world, "dynamic", {}) or {}).get(tag)
    name = SHOWN.get(tag) or (f"{names.get(parent, parent)} split-off" if parent else names.get(tag))
    inner = tag + (f"; {more}" if more else "")
    return f"{name} ({inner})" if name else (f"{tag} ({more})" if more else tag)


def land_borders(pic: Picture, layer) -> dict[str, dict]:
    """Who holds the land across the country's own land borders, as the map shows it: per holder,
    the own states and theirs that touch, from the provinces each side holds (not from where
    divisions stand: a volunteer in Mexico gives no border with Guatemala)."""
    world = pic.world
    if world is None or layer is None:
        return {}
    held = _held(world, pic.me, layer)
    out: dict[str, dict] = {}
    for p in held:
        for n in layer.neighbours(p, straits=False):
            if n in held:
                continue
            holder = world.controller_of(n, layer)
            if not holder or holder == pic.me:
                continue
            entry = out.setdefault(holder, {"own": set(), "theirs": set()})
            entry["own"].add(layer.state_of(p))
            entry["theirs"].add(layer.state_of(n))
    return out


def _border_lines(pic: Picture, layer, index, always: tuple[str, ...] = ()) -> list[str]:
    """One line per country across a land border: who it is, its faction, war or peace, the own
    divisions in the touching states and its divisions in sight (0 is a reading too). Live
    1940.1.1 Germany, the other player, held four states on the USSR's border and no line
    named it."""
    borders = land_borders(pic, layer)
    if not borders:
        return []
    world = pic.world
    full = getattr(world, "full", None)
    enemies = getattr(world, "enemies", set()) or set()
    name_of = lambda state: _state_name(index, state)  # noqa: E731

    def rank(kv):
        tag, entry = kv
        return (tag not in enemies, tag not in always, -len(entry["own"]), tag)

    lines = ["  Land borders (who holds the land across them: their states | your states that touch, "
             "your divisions in those, theirs in sight):"]
    for tag, entry in sorted(borders.items(), key=rank):
        faction = full.faction_of(tag) if full is not None and hasattr(full, "faction_of") else None
        bits = [(faction.get("template") or "a faction") if faction else "no faction",
                "AT WAR with you" if tag in enemies else "at peace"]
        if tag in always:
            bits.append("the other player")
        own = sum(1 for d in pic.own if d.state in entry["own"])
        theirs = sorted(entry["theirs"] - {None}, key=lambda s: name_of(s))
        where = (", ".join(name_of(s) for s in theirs[:2])
                 + (f" +{len(theirs) - 2}" if len(theirs) > 2 else ""))
        lines.append(f"    {country_label(index, world, tag, '; '.join(bits))}: {where} | "
                     f"{len(entry['own'] - {None})} states of yours touch; yours there {own}, "
                     f"theirs in sight {len(pic.contact.get(tag, []))}")
    return lines


def _gap_text(pic: Picture) -> str:
    """What the military lines' running/requested numbers mean (#490). Live 12-25 the model read
    ``2/28`` as factories idle for want of resources; every factory was on a line and the lines
    simply asked for more than there were. Says whether every military factory is assigned, by
    how many the requests exceed what the country has, and which lines (if any) the save shows
    short of a resource."""
    military = [p for p in pic.production if p.kind == "military"]
    running = sum(getattr(p, "active", 0) or 0 for p in military)
    asked = sum(getattr(p, "requested", 0) or 0 for p in military)
    have = (pic.industry or {}).get("mil")
    if isinstance(have, int) and not (pic.industry_source or "").startswith("production screen"):
        have = max(have, running)       # owned states only undercount: every running one exists
    bits = []
    if asked > running:
        if isinstance(have, int) and have and running >= have:
            bits.append(f"all {have} military factories are assigned; the lines ask for {asked}, "
                        f"{asked - have} more than you have, so some lines get fewer than they ask "
                        "(no factory is idle)")
        elif isinstance(have, int) and have:
            bits.append(f"{running} of your {have} military factories run on lines in the save; "
                        f"the lines ask for {asked}")
        else:
            bits.append(f"{running} military factories run on lines, which ask for {asked}")
    short: dict[str, dict[str, float]] = {}
    for p in pic.production:
        for res, need in (getattr(p, "short", None) or {}).items():
            short.setdefault(p.equipment, {})
            short[p.equipment][res] = short[p.equipment].get(res, 0.0) + need
    if short:
        shown = list(short.items())
        bits.append("lines short of a resource (save; the rest get all they need): " + ", ".join(
            f"{eq} ({', '.join(f'{r} {max(1, round(n))}' for r, n in sorted(need.items()))})"
            for eq, need in shown[:4]) + (f" (+{len(shown) - 4} more lines)" if len(shown) > 4 else ""))
    elif any(hasattr(p, "short") for p in pic.production):
        bits.append("no line is short of a resource (save)")
    return "; ".join(bits)


def _industry_lines(pic: Picture, index) -> list[str]:
    """Factories, the production lines as running/requested factories at their efficiency, what
    the gap means and any resource shortage, the construction queue, and the civilian factories
    trade moves."""
    lines_ = sorted(pic.production, key=lambda x: -(x.factories or 0))

    def one(p) -> str:
        active, req = getattr(p, "active", None), getattr(p, "requested", None)
        text = f"{p.equipment} {active}/{req}" if active is not None and req is not None else \
            f"{p.equipment} x{p.factories}"
        return text + (f" @{p.efficiency:.0%}" if p.efficiency else "")

    making = ", ".join(one(p) for p in lines_[:5]) or "nothing"
    fac = pic.industry or {}
    gap = _gap_text(pic)
    source = pic.industry_source or SAVE_FACTORIES
    out = [f"  Industry ({source}): {fac.get('civ', 0)} civ / {fac.get('mil', 0)} mil / "
           f"{fac.get('dock', 0)} dock"
           + (f"; {gap}" if gap else "")
           + f"; lines running/requested @efficiency: {making}"
           + (f" (+{len(lines_) - 5} more lines)" if len(lines_) > 5 else "")]
    # #1342: the five shown are the largest, so a line the game gives nothing was never named
    idle = [f"{p.equipment} 0/{p.requested}" for p in pic.production
            if getattr(p, "requested", 0) and getattr(p, "active", None) == 0]
    if idle:
        from . import linecmd

        fix = (" (move_line it up, or set_line_factories lower on a line above)"
               if pic.me.upper() in linecmd.ROUTES else "")
        out.append("  Lines with no factory or dockyard (they are filled from the top of the "
                   "production screen down): " + ", ".join(idle) + fix)
    world = pic.world
    queue = list(getattr(world, "construction", None) or [])
    trade = getattr(world, "trade", None) or {}
    got = sum(d["civ"] for d in (trade.get("exports") or {}).values())
    paid = sum(d["civ"] for d in (trade.get("imports") or {}).values())
    if queue or got or paid:
        building = sum(q["factories"] for q in queue)
        shown = ", ".join(f"{q['building']}" + (f" x{q['levels']}" if q["levels"] > 1 else "")
                          + f" {_state_name(index, q['where'])}"
                          + (f" {q['progress']:.0%}" if q["progress"] is not None else "")
                          for q in queue[:4])
        civ = fac.get("civ", 0) + got - paid
        out.append(f"  Construction: {len(queue)} projects on {building} civilian factories"
                   + (f" ({shown}{' ...' if len(queue) > 4 else ''})" if queue else "")
                   + (f"; trade: +{got} civ from your exports, -{paid} civ for imports"
                      if got or paid else "")
                   + (f"; about {civ - building} civ left for consumer goods" if civ - building >= 0 else "")
                   + " (views: construction, economy)")
    return out


_VP_NAMES: dict[int, dict[int, str]] = {}


def vp_names(index) -> dict[int, str]:
    """Province -> English victory point name (``VICTORY_POINTS_<province>``), once per index."""
    if index is None:
        return {}
    key = id(index)
    if key not in _VP_NAMES:
        found: dict[int, str] = {}
        try:
            files = [p for p in index.playset.layered("localisation", "*.yml")
                     if "english" in p.as_posix().lower()]
            files.sort(key=lambda p: "replace" in p.parent.parts)
            for path in files:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
                if "VICTORY_POINTS_" not in text:
                    continue
                for prov, name in re.findall(r'^\s*VICTORY_POINTS_(\d+):\d*\s*"(.*)"', text, flags=re.M):
                    found[int(prov)] = name
        except Exception:  # noqa: BLE001 - no localisation: province numbers instead
            found = {}
        _VP_NAMES[key] = found
    return _VP_NAMES[key]


def _war_vp_lines(pic: Picture, layer, index, top: int = 3) -> list[str]:
    """#246 item 20: per enemy in contact, the victory points that decide its surrender (public on
    the map), largest first, and who holds them; and the player's own victory points held by others.
    Surrender progress follows the share of victory points lost (with modifiers), so these are
    the objectives."""
    world = pic.world
    if world is None or layer is None or not world.vp:
        return []
    names = vp_names(index)

    def label(p: int, v: int) -> str:
        # the state too: live 12-15 round 1 the model ordered "Cuenca", a victory point, as a state
        # and was refused twice; front orders take the state
        state = layer.state_of(p) if layer is not None else None
        where = f" in {_state_name(index, state)}" if state is not None else ""
        return f"{names.get(p) or f'province {p}'} {v}{where}"

    enemies = [t for t in sorted(world.enemies) if t in pic.contact]
    lines = []
    for tag in enemies[:3]:
        own = [(p, v, world.controller_of(p, layer)) for p, v in world.vp.items()
               if world.owner_of(p, layer) == tag]
        if not own:
            continue
        total = sum(v for _, v, _ in own)
        kept = sum(v for _, v, h in own if h == tag)
        biggest = sorted(own, key=lambda x: -x[1])[:top]
        bits = [label(p, v) + ("" if h == tag else f" (held by {h})") for p, v, h in biggest]
        lines.append(f"  To capitulate {tag}, take its victory points: " + ", ".join(bits)
                     + f"; it still holds {kept} of its {total}")
    mine = sorted(((p, v, world.controller_of(p, layer)) for p, v in world.vp.items()
                   if world.owner_of(p, layer) == pic.me), key=lambda x: -x[1])
    lost = [(p, v, h) for p, v, h in mine if h and h != pic.me]
    if lost:
        total = sum(v for _, v, _ in mine)
        gone = sum(v for _, v, _ in lost)
        bits = [f"{label(p, v)} (held by {h})" for p, v, h in lost[:top]]
        lines.append(f"  YOUR victory points held by others: {gone} of {total} (" + ", ".join(bits)
                     + "): each one raises your surrender progress")
    return lines


def _air_lines(pic: Picture, index) -> list[str]:
    """#246 item 9: the air map's colour over the regions the player's wings fly in (airsup.py)."""
    world = pic.world
    full = getattr(world, "full", None) if world is not None else None
    if full is None or getattr(full, "air_top", None) is None:
        return []
    from . import airsup as AS
    from . import world_full as F

    try:
        faction = full.faction_of(pic.me) if hasattr(full, "faction_of") else None
        friends = {m for m in (faction or {}).get("members", []) if m != pic.me}
        foes = set(world.enemies)
        air = {tag: F.read_air(full.air_top, tag, {}, full.base_state)
               for tag in {pic.me, *friends, *foes}}
        lines = AS.brief_lines(AS.estimate(air, pic.me, friends, foes), AS.region_names(index))
        lines += AS.overload_lines(AS.overloaded(air.get(pic.me, []),
                                                 F.read_air_capacity(full.air_top)),
                                   lambda state: _state_name(index, state))
        return lines
    except Exception:  # noqa: BLE001 - an estimate that fails costs only its line
        return []


def _stock_lines(pic: Picture, index) -> list[str]:
    """#1473: planes and missiles in the country's stock that no wing holds, and who deploys
    them (airnavy_cmd.stock_lines): on the brief, not only on a page the LLM has to open."""
    world = pic.world
    full = getattr(world, "full", None) if world is not None else None
    own = getattr(full, "countries", {}).get(pic.me) if full is not None else None
    if own is None:
        return []
    from . import airnavy_cmd as ANC

    try:
        return ANC.stock_lines(pic.me, pic.date or "", own.stockpile, full.air_top, index)
    except Exception:  # noqa: BLE001 - a stock that cannot be read costs only its lines
        return []


def _war_cause_lines(pic: Picture, limit: int = 8) -> list[str]:
    """Why each enemy is at war with the country, from the save: a guarantee of a country it
    fights, a faction shared with another enemy, a civil war. Live 11-29 wars arrived as "at
    war with CHL" with nothing on how one war became twelve (#234 item 4)."""
    world = getattr(pic, "world", None)
    full = getattr(world, "full", None) if world is not None else None
    enemies = sorted(getattr(world, "enemies", set()) or set()) if world is not None else []
    if full is None or not enemies:
        return []
    dynamic = getattr(world, "dynamic", {}) or {}
    causes: dict[str, list[str]] = {}
    for enemy in enemies:
        country = full.countries.get(enemy)
        relations = (getattr(country, "relations", None) or {}) if country is not None else {}
        # A guarantee of a country that is itself at war with us: it came in to protect it.
        guarded = sorted(t for t, r in relations.items()
                         if r.get("guarantee", {}).get("direction") == "to" and t in enemies)
        why = ""
        if guarded:
            why = f"guarantees {', '.join(guarded[:3])}"
        else:
            faction = full.faction_of(enemy) if hasattr(full, "faction_of") else None
            mates = [m for m in (faction or {}).get("members", []) if m in enemies and m != enemy]
            if faction and mates:
                why = (f"in the faction {faction.get('template', '?')} (leader "
                       f"{faction.get('leader', '?')})")
            elif enemy in dynamic:
                why = f"civil-war side of {dynamic[enemy]}"
        if why:
            causes.setdefault(why, []).append(enemy)
    if not causes:
        return []
    parts = [f"{', '.join(tags[:6])}{' +' + str(len(tags) - 6) if len(tags) > 6 else ''}: {why}"
             for why, tags in sorted(causes.items(), key=lambda kv: -len(kv[1]))[:limit]]
    return ["  Why they fight you (from the save): " + "; ".join(parts)]


def _civil_war_line(pic: Picture, shown: str) -> list[str]:
    """Name the civil-war tags (D01, ...) the lines above mention by the country they split from."""
    dynamic = getattr(getattr(pic, "world", None), "dynamic", {}) or {}
    named = sorted(set(re.findall(r"\bD\d\d\b", shown)) & set(dynamic))
    if not named:
        return []
    by_parent: dict[str, list[str]] = {}
    for tag in named:
        by_parent.setdefault(dynamic[tag], []).append(tag)
    parts = [f"{', '.join(tags)} from {parent}" for parent, tags in sorted(by_parent.items())]
    return ["  Civil-war sides (split from a country by a civil war): " + "; ".join(parts)]


def _path_lines(pic: Picture, index) -> list[str]:
    """Where the tree's territorial focuses stand (pathchoice.path_progress), from the save's
    completed focuses. Nothing without a playset index or a full read of the country."""
    if index is None:
        return []
    full = getattr(getattr(pic, "world", None), "full", None)
    country = getattr(full, "countries", {}).get(pic.me) if full is not None else None
    decisions = getattr(country, "decisions", None)
    if not isinstance(decisions, dict) or "focuses_done" not in decisions:
        return []
    from . import focus_bypass
    from .pathchoice import path_progress

    try:
        lines = path_progress(index, pic.me, decisions["focuses_done"],
                              decisions.get("focus_current"),
                              bypassed=focus_bypass.bypassed(
                                  index, pic.me, focus_bypass.from_world(pic.world, pic.me)))
    except Exception:  # noqa: BLE001 - an extra line; the brief must not fail on it
        return []
    return ["  " + line for line in lines]


def _economy_lines(pic: Picture, laws: list[str], index=None) -> list[str]:
    """The economy check (economy_check.py): the five habits measured on the save."""
    from . import economy_check as EC

    world = pic.world
    try:
        in_use = 0
        if world is not None and world.own_templates:
            from . import templates as TP

            in_use = sum(1 for t in TP.count_divisions(world.own_templates, pic.own)
                         if t.divisions and not t.obsolete)
        at_war = bool(getattr(world, "enemies", None))
        from .guidance.scope import of
        from .playbook import holds, switch_date

        scope = of(getattr(index, "playset", None))

        full = getattr(world, "full", None)
        country = getattr(full, "countries", {}).get(pic.me) if full is not None else None
        # an empty stockpile is the case to report, so only an unread country gives None
        stock = getattr(country, "stockpile", None) if country is not None else None
        return EC.brief_lines(EC.checks(pic.production, pic.industry, in_use, laws, at_war, pic.date,
                                        switch_date(pic.me), stockpile=stock,
                                        conversion=scope.kind == "conversion", dated=holds(pic.me, scope)))
    except Exception:  # noqa: BLE001 - a check that fails costs only its line
        return []


def _own_laws(pic: Picture) -> list[str]:
    """The country's economy, trade and conscription laws from the save, or [] when unread."""
    full = getattr(getattr(pic, "world", None), "full", None)
    country = getattr(full, "countries", {}).get(pic.me) if full is not None else None
    ideas = getattr(country, "ideas", None)
    return list(ideas.get("laws", [])) if isinstance(ideas, dict) else []


def brief_lines(pic: Picture, index=None, layer=None, *, states: int = 6, countries: int = 4,
                always: tuple[str, ...] = ()) -> list[str]:
    """The country's own section of the brief. ``always``: tags whose line is shown whatever
    their contact (the other player); enemies and the faction partners of the countries across
    a land border are always shown too, when they were read."""
    lines = [f"Forces and map (save of {pic.date or '?'}; own army in full, others as your intel "
             "and the map show them; inspect_world for more):"]
    by_state: dict[int | None, list[Division]] = {}
    for d in pic.own:
        by_state.setdefault(d.state, []).append(d)
    foe_by_neighbour: dict[int | None, list[Division]] = {}
    if layer is not None:
        contact_states = {}
        for divs in pic.contact.values():
            for d in divs:
                contact_states.setdefault(d.state, []).append(d)
        for s in by_state:
            near = []
            for p in {d.province for d in by_state[s]}:
                for n in layer.neighbours(p):
                    near += [d for divs in pic.contact.values() for d in divs if d.province == n]
            foe_by_neighbour[s] = list({id(d): d for d in near}.values())
    org = _avg(d.organisation for d in pic.own)
    mp = _avg(d.manpower for d in pic.own)
    lines.append(f"  Army: {len(pic.own)} divisions"
                 + (f", org {org:.0f}" if org is not None else "")
                 + (f", manpower {mp:.0%}" if mp is not None else ""))
    from . import battles as B
    from . import condition as C
    from . import templates as TP

    world = pic.world
    if world is not None and (world.own_templates or world.xp):
        lines += TP.brief_lines(TP.count_divisions(world.own_templates, pic.own), world.xp)
    name_of = lambda state: _state_name(index, state)  # noqa: E731
    lines += C.brief_lines(pic.conditions, name_of)
    lines += B.brief_lines(pic.battles, name_of)
    if pic.world is not None and layer is not None:
        from . import supply as SU

        try:
            lines += SU.brief_lines(SU.bottlenecks(pic.world, pic.me, layer, pic.world.capital,
                                                   pic.own), name_of)
        except Exception:  # noqa: BLE001 - a path that cannot be walked costs only its line
            pass
    lines += _air_lines(pic, index)
    lines += _stock_lines(pic, index)
    if pic.world is not None and pic.world.losses is not None:
        from . import losses as LS

        lines += LS.brief_lines(pic.world.losses, pic.world.date)
    lines += _abroad_lines(pic, layer, name_of)
    lines += _war_cause_lines(pic)
    lines += _war_vp_lines(pic, layer, index)
    lines += _civil_war_line(pic, "\n".join(lines))
    if pic.industry or pic.production:
        lines += _industry_lines(pic, index)
    laws = _own_laws(pic)
    lines += _economy_lines(pic, laws, index)
    if laws:
        # Live 11-28: PP fell 188 -> 9 in three weeks and nothing said why; the AI had taken
        # war_economy. The laws are in the save; one line shows them, and a change, every brief.
        lines.append("  Laws: " + ", ".join(laws))
    lines += _path_lines(pic, index)
    lines += _border_lines(pic, layer, index, always)
    order = sorted(by_state, key=lambda s: (-len(foe_by_neighbour.get(s, [])), -len(by_state[s])))
    for s in order[:states]:
        lines.append("  " + _group_line(index, s, by_state[s], foe_by_neighbour.get(s)))
    if len(order) > states:
        lines.append(f"  (+{len(order) - states} more states: look view=divisions)")
    for tag, info in _country_rows(pic, layer, countries, always):
        seen = len(pic.contact.get(tag, []))
        intel = info["intel"]
        note = " (intel assumed)" if intel.get("assumed") else ""
        prod = info["production"]
        if isinstance(prod, list) and prod and isinstance(prod[0], dict):
            prod = ", ".join(f"{p['equipment']} x{p['factories']}" for p in prod[:3])
        elif isinstance(prod, list):
            prod = ", ".join(prod) or "nothing seen"
        fac = info["factories"]
        if isinstance(fac, dict):
            fac = f"{fac['civ']} civ / {fac['mil']} mil / {fac['dock']} dock"
        # "In contact" read as a war to the model: a peacetime Germany "fought" CZE, POL and FRA
        # for eight months in its notes (overnight campaign, 2026-11-22). Say which it is.
        enemies = getattr(pic.world, "enemies", None) or set()
        where = "in contact, at war" if tag in enemies else "at the border, at peace"
        lines.append(f"  {tag}: divisions {info['divisions']}" + (f" ({seen} {where})" if seen else "")
                     + f"; factories {fac}; producing {prod}{note}")
    full = getattr(pic.world, "full", None)
    if full is not None:
        from . import world_full

        lines += world_full.brief_lines(full, pic.me, pic.intel)
    return lines


def _ranked(pic: Picture) -> dict[str, dict]:
    return dict(sorted(pic.foreign.items(),
                       key=lambda kv: (-len(pic.contact.get(kv[0], [])), kv[0])))


def _country_rows(pic: Picture, layer, countries: int, always: tuple[str, ...]) -> list[tuple[str, dict]]:
    """The countries the brief gives a line: the most in contact, then the other player, every
    enemy and the faction partners of those across a land border (each only when read)."""
    ranked = _ranked(pic)
    rows = list(ranked)[:countries]
    world = pic.world
    must = [t.upper() for t in always if t]
    must += sorted(getattr(world, "enemies", set()) or set())
    full = getattr(world, "full", None)
    if full is not None and hasattr(full, "faction_of"):
        for holder in land_borders(pic, layer):
            faction = full.faction_of(holder)
            must += [m for m in (faction or {}).get("members", []) if m != pic.me]
    rows += [t for t in dict.fromkeys(must) if t in ranked and t not in rows]
    return [(t, ranked[t]) for t in rows]


_VIEW_FEATURES = {"projects": "special_projects", "economy": "mios"}


def _feature_gap(index, view: str, me: str) -> str:
    """Why a view's feature does not exist for ``me`` with the DLCs that are on (docs/dlc.md);
    empty when it does, or when there is no playset to tell."""
    key = _VIEW_FEATURES.get(view)
    if index is None or key is None:
        return ""
    return index.mod_context().feature_gap(key, me)


def query(pic: Picture, view: str, ident: str | None, index=None, layer=None, limit: int = 60,
          history=None, odds=None, encirclement=None) -> dict:
    view = (view or "divisions").lower()
    if view == "pockets":
        from . import pockets as PK

        if encirclement is None:
            return {"view": "pockets", "note": "no pocket search: no map was read"}
        return PK.view(encirclement, lambda state: _state_name(index, state))
    if view == "odds":
        from . import frontodds as FO

        if odds is None:
            return {"view": "odds", "note": "no attack odds: no map or playset rules were read"}
        return FO.view(odds, lambda state: _state_name(index, state), limit)
    from . import world_full

    if view in ("diplomacy", "country") and ident:
        ident = _tag_for(pic, ident, index)
    if view in ("diplomacy", "country") and ident and ident.upper() != pic.me:
        gone = _gone(pic, ident.upper(), index, view)
        if gone is not None:
            return gone
    if view in world_full.NEW_VIEWS:
        gap = _feature_gap(index, view, pic.me)
        if gap and view == "projects":
            return {"view": view, "exists": False, "note": gap + ": there are no special projects "
                    "in this game for your country, so there is nothing to show"}
        data = world_full.query(pic, view, ident, layer, limit)
        if gap and view == "economy" and isinstance(data, dict) and "industrial_organisations" in data:
            data["industrial_organisations"] = "none exist in this game"
            data["industrial_organisations_note"] = gap
        if view == "diplomacy" and isinstance(data, dict) and "error" not in data:
            data = _diplomacy(data, pic, ident)
        elif view == "economy" and isinstance(data, dict) and data.get("tag") == pic.me:
            data = _economy(data, pic, index)
        elif view == "research" and isinstance(data, dict) and "error" not in data:
            data = _research(data, pic, index)
        return data
    if view == "templates":
        from . import templates as TP

        world = pic.world
        if world is None:
            return {"view": view, "note": "no save read yet"}
        return TP.view(TP.count_divisions(world.own_templates, pic.own), world.xp, limit)
    if view == "battles":
        from . import battles as B

        return B.view(pic.battles, lambda state: _state_name(index, state), limit)
    if view == "fronts":
        from . import frontreport as FR

        name_of = lambda state: _state_name(index, state)  # noqa: E731
        return FR.view(FR.report(history, pic, layer, name_of), history, limit)
    if view == "divisions":
        from . import condition as C

        name_of = lambda state: _state_name(index, state)  # noqa: E731
        rows = pic.conditions or []
        return {"view": "divisions", "date": pic.date, "count": len(rows), "shown": min(limit, len(rows)),
                "note": "worst first; organisation and strength shares are estimates against the "
                        "best copy of the same template (the save writes no maximum); supply is "
                        "the ratio over max_supply; attrition is not saved, its causes are shown",
                "divisions": [C.row(c, name_of) for c in rows[:limit]]}
    if view == "state":
        sid = _int(ident)
        if sid is None:
            return {"error": "view=state needs id=<state id>"}
        own = [d for d in pic.own if d.state == sid]
        foe = [d for divs in pic.contact.values() for d in divs if d.state == sid]
        holder, terrain = pic.borders.get(sid, (None, ""))
        out = {"view": "state", "state": sid, "name": _state_name(index, sid)}
        # Any state's owner and controller are on the map for everyone (live 1940.1.1 Moscow
        # and Kaunas read held_by "?": only border states and states with own units had one).
        found = pic.world.states.get(sid) if pic.world is not None else None
        if found is not None:
            controllers = _state_controllers(pic.world, sid, layer)
            mine = lambda t: "you" if t == pic.me else t  # noqa: E731
            out["owner"] = mine(found.owner) if found.owner else "?"
            if controllers and set(controllers) != {found.owner}:
                out["controlled_by"] = {mine(t): n for t, n in controllers.items()}
            holder = holder or (max(controllers, key=controllers.get) if controllers else found.owner)
        if not terrain and layer is not None:
            terrains = [layer.provinces[p].terrain for p in _provinces(layer, sid) if p in layer.provinces]
            terrain = max(set(terrains), key=terrains.count) if terrains else ""
        out.update({"held_by": ("you" if holder == pic.me else holder) or ("you" if own else "?"),
                    "terrain": terrain or (own[0].terrain if own else ""),
                    "own": [_division(d, index) for d in own],
                    "enemy_seen": [_foreign_division(d, index, pic) for d in foe]})
        from . import state_modifiers as SM

        out.update(SM.state_view(pic, sid, index))     # #824: what hovering the state shows
        from . import state_facts

        out.update(state_facts.state_view(pic, sid, index))  # #939: category, slots, demilitarised
        return out
    if view == "country":
        tag = (ident or "").upper()
        if tag == pic.me:
            return {"view": "country", "tag": tag, "note": "your own country: view=divisions"}
        if tag not in pic.foreign:
            return {"view": "country", "tag": tag, "known": False,
                    "note": "not a neighbour, an enemy or the person's country in this save"}
        return {"view": "country", **pic.foreign[tag],
                "in_contact": [_foreign_division(d, index, pic) for d in pic.contact.get(tag, [])][:limit]}
    if view == "borders":
        return {"view": "borders", "borders": [
            {"state": s, "name": _state_name(index, s), "held_by": h, "terrain": t}
            for s, (h, t) in sorted(pic.borders.items(), key=lambda kv: (kv[1][0], kv[0]))][:limit]}
    return {"error": f"unknown view {view!r}: divisions, battles, fronts, state, country, borders, "
                     + ", ".join(world_full.NEW_VIEWS)
                     + ". The world tree's files (INDEX.md names them): Read them"}


def _state_controllers(world: World, sid: int, layer) -> dict[str, int]:
    """Provinces of the state by who controls them (the owner where no one else does)."""
    owner = world.states[sid].owner if sid in world.states else None
    out: dict[str, int] = {}
    for p in _provinces(layer, sid):
        holder = world.controllers.get(p) or owner
        if holder:
            out[holder] = out.get(holder, 0) + 1
    if not out and sid in world.states and world.states[sid].controller:
        out[world.states[sid].controller] = 1
    return out


def _tag_for(pic: Picture, ident: str, index) -> str:
    """The tag a country page was asked for: a tag as given, or the tag of an English country name
    (``Germany`` -> ``GER``), preferring a country that holds land. Live the model asked for
    id=Germany and was told "GERMANY does not exist now"."""
    text = ident.strip()
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2}", text):
        return text.upper()
    want = text.lower()
    tags = [t for t, n in country_names(index).items() if n.lower() == want]
    world = pic.world
    alive = {s.owner for s in world.states.values()} if world is not None else set()
    tags.sort(key=lambda t: (t not in alive, t))
    return tags[0] if tags else text


def _gone(pic: Picture, tag: str, index, view: str) -> dict | None:
    """``{exists: False, ...}`` for a country that owns no state in the save, naming who holds
    the land it had in 1936 (world_public.start_map); None while it exists or when the save has
    no states to tell."""
    world = pic.world
    if world is None or not world.states or any(s.owner == tag for s in world.states.values()):
        return None
    if tag in pic.foreign and (pic.contact.get(tag) or world.countries.get(tag) and
                               world.countries[tag].divisions):
        return None             # an exile with divisions still fights; the save reads it
    from . import world_public as WP

    playset = getattr(index, "playset", None)
    game_dir = getattr(playset, "game_dir", None)
    start, _labels = WP.start_map(Path(game_dir), playset) if game_dir else ({}, {})
    held: dict[str, list[int]] = {}
    for sid, first in start.items():
        if first == tag and sid in world.states and world.states[sid].owner:
            held.setdefault(world.states[sid].owner, []).append(sid)
    if not re.fullmatch(r"[A-Z][A-Z0-9]{2}", tag):
        return {"view": view, "error": f"no country called {tag!r}: give its three-letter tag "
                "(Germany is GER) or its English name"}
    if not start or not any(first == tag for first in start.values()):
        note = f"{tag} owns no state in this save: it does not exist now (or never formed)"
    elif held:
        parts = [f"{country_label(index, world, owner)}: {len(ids)} state(s) "
                 f"({', '.join(_state_name(index, s) for s in sorted(ids)[:4])}"
                 f"{' ...' if len(ids) > 4 else ''})"
                 for owner, ids in sorted(held.items(), key=lambda kv: -len(kv[1]))]
        note = (f"{country_label(index, world, tag)} no longer exists; its 1936 land is held by "
                + "; ".join(parts))
    else:
        note = f"{country_label(index, world, tag)} no longer exists"
    return {"view": view, "tag": tag, "exists": False, "note": note}


def _diplomacy(data: dict, pic: Picture, ident: str | None) -> dict:
    """Opinions the way the diplomacy screen shows them, never the game AI's ``attitude``: on a
    country's page its opinion OF you; on your own page what others think of you, and yours of
    them beside it (live 1940.1.1 Germany's -10 of the USSR read as the USSR's -85 of Germany,
    with an AI attitude "allied" the screen never shows)."""
    world = pic.world
    theirs = getattr(world, "opinions_of_me", {}) or {}
    yours = getattr(world, "my_opinions", {}) or {}
    data = dict(data)
    tag = (ident or pic.me).upper()
    data.pop("towards_you", None)
    data.pop("opinions", None)
    for other, entry in list((data.get("treaties") or {}).items()):
        if isinstance(entry, dict) and "attitude" in entry:
            data["treaties"][other] = {k: v for k, v in entry.items() if k != "attitude"}
    if tag != pic.me:
        rel = {}
        if tag in theirs:
            rel["their_opinion_of_you"] = theirs[tag]
        if tag in yours:
            rel["your_opinion_of_them"] = yours[tag]
        data["opinion"] = rel or "not in the save"
        return data
    alive = {s.owner for s in world.states.values()} if world is not None else set()
    keep = set(getattr(world, "countries", {}) or {}) | set(getattr(world, "enemies", set()) or set())
    shown = sorted((t for t in alive | set(theirs) if t != pic.me and t in alive and (
        t in keep or abs(theirs.get(t, 0)) >= 50 or abs(yours.get(t, 0)) >= 50)),
        key=lambda t: (theirs.get(t, 0), t))
    data["opinions"] = {t: {"of_you": theirs.get(t), "yours_of_them": yours.get(t, 0)} for t in shown}
    data["opinions_note"] = ("of_you: that country's opinion of you; yours_of_them: yours of it; "
                             "neighbours, enemies, partners and anyone at 50 or more either way")
    return data


#: A view result is pasted into the model's prompt; the economy screen keeps to about this.
ECONOMY_CHARS = 8000


def _economy(data: dict, pic: Picture, index) -> dict:
    """The economy screen of the country's own: numbers first, then the lists; the real trade
    deals (exports and imports, from the save's ``resources.export`` blocks) instead of the
    cached delivery routes, which were 41k characters of paths to every country (live 1940.1.1)."""
    data = {k: v for k, v in data.items() if k != "trade_routes"}
    world = pic.world
    trade = getattr(world, "trade", None) or {}

    def deals(book: dict) -> dict:
        return {t: ", ".join(f"{r} {n}" for r, n in sorted(d["resources"].items(), key=lambda kv: -kv[1]))
                + f" ({d['civ']} civ)" for t, d in sorted(book.items(), key=lambda kv: -kv[1]["civ"])}

    exports, imports = trade.get("exports") or {}, trade.get("imports") or {}
    data["trade"] = {
        "civ_factories_from_buyers": sum(d["civ"] for d in exports.values()),
        "civ_factories_to_sellers": sum(d["civ"] for d in imports.values()),
        "exports": deals(exports) or "none", "imports": deals(imports) or "none",
        "note": "amounts are resource units a day delivered; a buyer pays the seller in civilian "
                "factories (in brackets)"}
    for key in ("stability_base", "war_support_base"):
        if key in data:
            data[key] = f"{data[key]}% (base, before modifiers; the top bar shows the real value)"
    fuel = data.get("fuel")
    if isinstance(fuel, dict):
        # The save's fuel_gain/fuel_cost read 2 and 0 in every save checked: never shown.
        fuel = {k: v for k, v in fuel.items() if k in ("stock", "max")}
        if fuel.get("max") and fuel.get("stock", 0) >= fuel["max"]:
            fuel["state"] = "full"
        data["fuel"] = fuel
    if pic.production:
        data["production_lines"] = [
            f"{p.equipment} {getattr(p, 'active', '?')}/{getattr(p, 'requested', p.factories)}"
            + (f" @{p.efficiency:.0%}" if p.efficiency else "")
            for p in sorted(pic.production, key=lambda x: -(x.factories or 0))]
    queue = list(getattr(world, "construction", None) or [])
    if queue:
        data["construction"] = [
            f"{q['building']}" + (f" x{q['levels']}" if q["levels"] > 1 else "")
            + f" in {_state_name(index, q['where'])}: {q['factories']} civ"
            + (f", {q['progress']:.0%}" if q["progress"] is not None else "")
            + (f", {q['days_left']}d" if q["days_left"] is not None else "") for q in queue]
    scalars = {k: v for k, v in data.items() if not isinstance(v, (dict, list))}
    nested = {k: v for k, v in data.items() if isinstance(v, (dict, list))}
    order = ("fuel", "manpower", "trade", "production_lines", "construction", "stockpile",
             "in_service", "industrial_organisations")
    out = {**scalars, **{k: nested[k] for k in order if k in nested},
           **{k: v for k, v in nested.items() if k not in order}}
    return _fit(out, ECONOMY_CHARS)


def _fit(data: dict, most: int) -> dict:
    """Trim the longest list or mapping until the result is under ``most`` characters, and say so."""
    import json

    cut = []
    for _ in range(40):
        if len(json.dumps(data, default=str)) <= most:
            break
        key = max((k for k, v in data.items() if isinstance(v, (dict, list)) and len(v) > 3),
                  key=lambda k: len(json.dumps(data[k], default=str)), default=None)
        if key is None:
            break
        value = data[key]
        keep = max(3, len(value) * 2 // 3)
        data[key] = dict(list(value.items())[:keep]) if isinstance(value, dict) else value[:keep]
        if key not in cut:
            cut.append(key)
    if cut:
        data["trimmed"] = f"{', '.join(cut)} cut to the largest entries to keep this screen short"
    return data


_TECH_COSTS: dict[int, tuple[object, dict]] = {}


def _tech_costs(index) -> dict:
    # Kept per index: the context re-parsed 26 technology files on every call (0.1 s each,
    # twice per world-tree log pass).
    held = _TECH_COSTS.get(id(index))
    if held is not None and held[0] is index:
        return held[1]
    try:
        ctx = index.mod_context()
        found = ctx._technologies(index.playset)  # noqa: SLF001 - the parsed tech list
    except Exception:  # noqa: BLE001 - without the files no estimate
        return {}
    _TECH_COSTS[id(index)] = (index, found)
    return found


def _research(data: dict, pic: Picture, index) -> dict:
    """Each running technology with its share done and days left at base speed (points a day 1;
    research bonuses make it sooner), and the national focus with its days left."""
    from . import tech_view

    data = dict(data)
    techs = _tech_costs(index) if index is not None else {}
    rows = []
    estimated = False
    for item in data.get("researching") or []:
        if not isinstance(item, dict):
            # a foreign country's research as its intel shows it (world_full: names only, #865):
            # what it researches, with no points to estimate from
            rows.append(item)
            continue
        row = dict(item)
        spec = techs.get(item.get("technology")) or {}
        try:
            cost = float(spec.get("research_cost"))
            start = int(float(spec.get("start_year") or 0))
        except (TypeError, ValueError):
            cost = start = None
        if cost and cost > 0:
            ahead = tech_view.days_ahead(start, pic.date)
            need = tech_view.points_needed(cost, ahead)
            points = float(item.get("points") or 0)
            row["done"] = f"{min(points / need, 1):.0%}"
            row["days_left_at_base_speed"] = tech_view.days_left(cost, ahead, points, 1.0)
            if ahead:
                row["years_ahead"] = round(ahead / 365, 2)
        estimated = True
        rows.append(row)
    if rows:
        data["researching"] = rows
    if estimated:
        data["research_note"] = ("days at base speed (1 point a day); research speed bonuses "
                                 "shorten them")
    focus, progress = data.get("focus_current"), data.get("focus_progress")
    if focus and index is not None:
        from . import focus_info

        try:
            found = (index.focuses_for(pic.me) or {}).get(focus)
            days = focus_info.days(found, focus_info.raw(index).get(focus)) if found else None
        except Exception:  # noqa: BLE001 - a focus the files do not have: no days
            days = None
        if days:
            data["focus_days_total"] = days
            data["focus_days_left"] = max(0, round(days - float(progress or 0)))
    return data


def _foreign_division(d: Division, index, pic: Picture) -> dict:
    """A foreign division in contact, as a player sees it: where it stands and what it is. Its
    organisation and strength bars only when it is in a battle with one of the country's own (the
    battle window lists them); never its supply, entrenchment, experience or equipment."""
    from . import fog

    # The template of a seen division shows from 30% army intel (ARMY_MIN_INTEL_TO_SHOW_BASIC_
    # TEMPLATE_INFO, 00_defines.lua:4082); below it the counter is a division of unknown kind.
    # An allied division is the player's to see in full.
    allied = d.country in getattr(pic, "allies", ())
    visible = allied or fog.allowed("template_basic", (pic.intel or {}).get(d.country))
    out = {"id": d.id, "country": d.country, "template": d.template if visible else fog.HIDDEN,
           "state": _state_name(index, d.state), "province": d.province, "terrain": d.terrain}
    if d.key in pic.engaged and pic.world is not None:
        from . import battles as B

        ref_org, ref_str = B.reference_maxima(pic.world)
        row = B.unit_row(d, ref_org, ref_str, own=False)
        out["in_battle_with_yours"] = True
        out.update({k: v for k, v in row.items() if k in ("org_pct", "strength_pct")})
    return out


def _division(d: Division, index) -> dict:
    out = {"id": d.id, "template": d.template, "state": _state_name(index, d.state),
           "province": d.province, "terrain": d.terrain}
    if d.name:
        out["name"] = d.name
    if d.organisation is not None:
        out["org"] = round(d.organisation, 1)
    if d.manpower is not None:
        out["manpower"] = f"{d.manpower:.0%}"
    if d.dig_in:
        out["dug_in"] = round(d.dig_in, 1)
    if d.supply is not None:
        out["supply"] = round(d.supply, 1)
    return out


# --- finding this campaign's newest save ----------------------------------------------------------


def _date_key(date: str | None) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", date or "")[:3]) or (0,)


#: A game.log line of the AI mod, with its game date: ``[12:00:01][1939.8.15.12]: LLMB|...``.
_LOG_DATE = re.compile(r"\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})[.\d]*\]: LLMB\|")


class Campaign:
    """The running session, so a save left in the folder by another campaign is never read as
    this one's (rehearsal 12-18: the game was loaded at 1939-08-15, the newest file was a stale
    1940-04-27 autosave, and the chat said Poland was already finished).

    ``started``: when the session began (epoch seconds); a save last written before it is from
    before this game ran. ``log_path``: game.log, the truth for the date: ``loaded()`` is the game
    date the current game was loaded at (the first LLMB line of the last load in the log)."""

    def __init__(self, log_path: Path | None, started: float | None = None,
                 start_save: str | None = None):
        #: the save play-ai had the game load (#558), None when the person loads it by hand
        self.start_save = Path(start_save).name if start_save else None
        self.log_path = Path(log_path) if log_path else None
        self.started = time.time() if started is None else float(started)
        self._offset = 0
        self._last: tuple[int, ...] | None = None
        self._loaded: str | None = None
        #: how many times the log's date went back after its first line: loads inside the session
        self._reloads = 0
        self._lock = threading.Lock()

    def loaded(self) -> str | None:
        """The game date the game shown by the log was loaded at, or None while the log holds no
        line written in this session (an old game.log from the last launch is not this game)."""
        if self.log_path is None:
            return None
        with self._lock:
            try:
                stat = self.log_path.stat()
            except OSError:
                return None
            if stat.st_mtime < self.started:
                self._offset, self._last, self._loaded, self._reloads = 0, None, None, 0
                return None
            if stat.st_size < self._offset:            # the game rewrote the log: a new launch
                self._offset, self._last, self._loaded, self._reloads = 0, None, None, 0
            try:
                with open(self.log_path, "rb") as fh:
                    fh.seek(self._offset)
                    data = fh.read()
            except OSError:
                return self._loaded
            cut = data.rfind(b"\n") + 1                  # a half-written line waits for the next look
            self._offset += cut
            for y, m, d in _LOG_DATE.findall(data[:cut].decode("utf-8", "replace")):
                day = (int(y), int(m), int(d))
                if self._last is None or day < self._last:
                    # The first line of the log, or the date went back: a save was loaded.
                    self._reloads += self._last is not None
                    self._loaded = f"{day[0]:04d}-{day[1]:02d}-{day[2]:02d}"
                self._last = day
            return self._loaded

    def start_slack(self) -> int:
        """How many days before the load day a save written before the session may be dated and
        still be the save it was loaded from (#558): RELOAD_SLACK_DAYS for the load the session
        started from, 0 once the session has loaded again. A later load may be of a save the
        readers cannot see (binary, or past the newest few files); a pre-session save a day or two
        before it is then likely the start save of the timeline that was left."""
        self.loaded()
        return RELOAD_SLACK_DAYS if self._reloads == 0 else 0

    def holds(self, first: str | None, last: str | None) -> bool | None:
        """Whether something written before the session and covering game dates ``first`` to
        ``last`` (a world tree, a front history) is this game's (#376). True for a Continue/Load
        of that campaign: the game was loaded at a date inside it (up to RELOAD_SLACK_DAYS past
        ``last``: the mod's first line comes up to a day after the save's date). True for the
        same run of the game seen again (the harness restarted while the game ran on): this
        launch's log was loaded at or before ``first`` and has since passed ``last``. False for
        anything else (another campaign, an earlier save of this one); None while the log has no
        line of this game. A date the log shows before the load (the lobby's 1936 history lines)
        is not an LLMB line, so it is never the load date."""
        loaded = self.loaded()
        if loaded is None:
            return None
        last = last or first
        first = first or last
        if not first:
            return False
        if self._last is None:
            return False
        now = f"{self._last[0]:04d}-{self._last[1]:02d}-{self._last[2]:02d}"
        into = _days(last, loaded)                  # loaded minus last
        if _days(first, loaded) is not None and _days(first, loaded) >= 0 \
                and into is not None and into <= RELOAD_SLACK_DAYS:
            return True                             # Continue / Load inside it
        start = _days(loaded, first)                # first minus loaded
        past = _days(last, now)                     # now minus last
        return start is not None and start >= 0 and past is not None and past >= -RELOAD_SLACK_DAYS


#: How far past the newest date of a tree or history the game may be loaded at and still be a
#: Continue of it (Campaign.holds): the mod's first line of a load can be the next day.
RELOAD_SLACK_DAYS = 2

#: The running session (begin_campaign), or None: then saves are judged by date alone.
CAMPAIGN: Campaign | None = None


#: The environment variable play-ai names that save to its responders in (#558).
START_SAVE_ENV = "HOI4_START_SAVE"


def begin_campaign(log_path: Path | None, started: float | None = None,
                   start_save: str | None = None) -> Campaign:
    """Mark the start of a play session: from now on a save must belong to it (save_fits)."""
    global CAMPAIGN
    CAMPAIGN = Campaign(log_path, started, start_save)
    return CAMPAIGN


def started_from(saved: str | None, loaded: str | None, slack: int = RELOAD_SLACK_DAYS) -> bool:
    """Whether a save dated ``saved`` can be the save the game was loaded from when the log's
    first date of that load is ``loaded``: the same day, or up to ``slack`` days before it (the
    mod's first line of a load can come a day or two after the save's date: rehearsal 9 loaded a
    1939-08-15 save and logged 08-16 first, #558). Never a save dated after the load."""
    gap = _days(saved, loaded) if saved and loaded else None
    return gap is not None and 0 <= gap <= slack


def fits(saved: str | None, mtime: float | None, game_date: str | None,
         campaign: Campaign | None = None) -> bool:
    """Whether a save dated ``saved`` and last written at ``mtime`` can be this moment of the
    running campaign.

    With a session (``campaign``): a save written before the session began is only this game's
    when it is the save the game was loaded from ("Continue" / "Load"): dated the day the log
    shows the load at, or up to RELOAD_SLACK_DAYS before it for the load the session started from
    (Campaign.start_slack: after a later load, the day itself), and never after the log's date.
    A save written during the session may run up to LOG_LAG_DAYS ahead of the log (the log's
    date moves on a telemetry tick). Without a session only the date bounds apply. Either way
    not more than STALE_DAYS before the game's date."""
    fresh = True
    if campaign is not None:
        fresh = mtime is not None and mtime >= campaign.started
        if not fresh and not started_from(saved, campaign.loaded(), campaign.start_slack()):
            return False
    if game_date and saved:
        gap = _days(saved, game_date)
        ahead = LOG_LAG_DAYS if fresh else 0
        if gap is None or gap < -ahead or gap > STALE_DAYS:
            return False
    return True


def _head(path: Path) -> str | None:
    from .shared_read import read_shared

    try:
        return read_shared(path, 4096).decode("utf-8", errors="replace")   # #1467
    except OSError:
        return None


def save_day(path: Path) -> str | None:
    """The game date a text save names in its head (ISO), else None."""
    head = _head(path)
    match = re.search(r'\bdate="?([\d.]+)', head or "")
    return sg.save_date(match.group(1)) if match else None


def older_than_held(path: Path, held, game_date: str | None) -> bool:
    """Whether the save at ``path`` is of an earlier game date than ``held`` (a World or
    PublicWorld, or None) while the game's date (``game_date``, None when unknown) has not gone
    back before it (#1517). A reader takes a newer save or a reload, never an older save of the
    same game after a newer one."""
    held_day = iso_day(getattr(held, "date", None))
    day = save_day(path)
    if not held_day or not day or day >= held_day:
        return False
    return not (game_date and iso_day(game_date) and iso_day(game_date) < held_day)


def iso_day(value) -> str | None:
    """``1936.5.1.12`` or ``1936-05-01`` as ``1936-05-01``; None when it is neither."""
    if not value:
        return None
    text = str(value)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return text
    try:
        return sg.save_date(text)
    except Exception:  # noqa: BLE001 - not a date
        return None


#: How many of the newest files are looked at whatever they are; older ones only as the save the
#: game was loaded from.
NEWEST_LOOKED_AT = 6
#: (path, mtime) -> head: a folder holds many old saves, and they do not change.
_OLD_HEADS: dict[tuple[str, float], str] = {}


def _old_head(path: Path, mtime: float) -> str | None:
    key = (str(path), mtime)
    head = _OLD_HEADS.get(key)
    if head is None:
        head = _head(path)
        if head is not None:
            _OLD_HEADS[key] = head
    return head


def start_first(files: list, campaign: Campaign | None = None) -> list:
    """``files`` (save_files) with the save play-ai loaded ahead of the others of its day (#558:
    another campaign's save of the same date may be newer)."""
    campaign = campaign if campaign is not None else CAMPAIGN
    named = getattr(campaign, "start_save", None)
    if not named or not campaign.start_slack():
        return files
    return sorted(files, key=lambda pm: pm[0].name != named)


def newest_save(save_dir: Path, game_date: str | None, player: str | None = None,
                campaign: Campaign | None = None) -> Path | None:
    """The newest text save that belongs to this moment of this campaign: written last, and
    fits() the game's date and the running session (``campaign``, by default CAMPAIGN), and
    (when known) the same player. A save written during the session always comes first; of the
    saves written before it that may be the one the game was loaded from, the one dated nearest
    the load day (an exact-day save over one two days older, whatever was written last). The
    save play-ai had the game load comes before them, and that save is looked for among every
    file, not only the newest: live 01-01 it was the 48th newest of 71 (#558)."""
    if save_dir is None or not Path(save_dir).is_dir():
        return None
    from .adapters.savegame import save_files

    campaign = campaign if campaign is not None else CAMPAIGN
    start: tuple[tuple[bool, int], Path] | None = None
    looking = campaign is not None and campaign.loaded() is not None
    named = getattr(campaign, "start_save", None) if looking and campaign.start_slack() else None
    for number, (path, mtime) in enumerate(save_files(Path(save_dir))):
        old = campaign is not None and mtime < campaign.started
        if number >= NEWEST_LOOKED_AT and not (looking and old):
            continue
        head = _old_head(path, mtime) if old else _head(path)
        if head is None or not head.startswith("HOI4txt"):
            continue
        match = re.search(r'\bdate="?([\d.]+)', head)
        saved = sg.save_date(match.group(1)) if match else None
        if player:
            who = re.search(r'\bplayer="?(\w+)', head)
            if who and who.group(1) != player:
                continue
        if not fits(saved, mtime, game_date, campaign):
            continue
        if campaign is None or (mtime is not None and mtime >= campaign.started):
            return path
        gap = _days(saved, campaign.loaded()) or 0          # fits(): 0..RELOAD_SLACK_DAYS
        rank = (path.name != named, gap)
        if start is None or rank < start[0]:
            start = (rank, path)
    return start[1] if start is not None else None


def _days(a: str, b: str) -> int | None:
    try:
        ya, ma, da = _date_key(a)
        yb, mb, db = _date_key(b)
        return game_calendar.ymd_number(yb, mb, db) - game_calendar.ymd_number(ya, ma, da)
    except (ValueError, TypeError):
        return None


def build_observer(config, index, fake=None) -> WorldObserver:
    """The observer for a run: the fake game's save folder, the configured one, or the game's."""
    from .adapters.savegame import find_save_dir
    from .mapdata import MapLayer

    save_dir = config.save_dir or (getattr(fake, "save_dir", None) if fake is not None
                                   else find_save_dir())
    layer = None
    if index is not None:
        try:
            layer = MapLayer.load(index.playset)
        except Exception:  # noqa: BLE001 - no map files: divisions without states, no contact
            layer = None
    me = (getattr(config, "rival", None) or getattr(config, "country", None) or "").upper()
    return WorldObserver(me, Path(save_dir) if save_dir else None, index=index, layer=layer,
                         run_dir=Path(config.run_dir))


def truce_until(text: str, me: str, other: str, today: str | None) -> str | None:
    """The date a truce between ``me`` and ``other`` runs to, when it is still running (#246 item
    18). The save keeps it in the country's relation entry for the other side
    (``MAN={ cached_sum=-100 truce_until="1939.8.1.1" ... }``, read on a 1940 save 11-29)."""
    if not me or not other:
        return None
    start = text.find("\ncountries={")
    head = re.compile(rf"\n\t{re.escape(me.upper())}=\{{\n").search(text, max(start, 0))
    if head is None:
        return None
    end = text.find("\n\t}\n", head.end())
    block = text[head.end():end if end > 0 else len(text)]
    found = re.search(rf'\n\t+{re.escape(other.upper())}=\{{[^{{}}]*?truce_until="([\d.]+)"', block)
    if not found:
        return None
    until = sg.save_date(found.group(1))
    return until if until and (not today or until > today) else None


def faction_members(world) -> dict[str, set[str]] | None:
    """Faction (its template name, else its leader) -> members, from a world's save; None when
    the save's factions were not read."""
    full = getattr(world, "full", None) if world is not None else None
    if full is None:
        return None
    out: dict[str, set[str]] = {}
    for f in getattr(full, "factions", []) or []:
        members = [m for m in f.get("members", []) if m]
        name = f.get("template") or (members[0] if members else "")
        if name:
            out[name] = set(members)
    return out


def faction_changes(before: dict[str, set[str]], after: dict[str, set[str]] | None) -> list[str]:
    """Joins, departures, new and dissolved factions between two saves (#246 item 30: the game's
    on_join_faction does not fire on add_to_faction, so the weekly member count was the only
    catch). Faction membership is public (the diplomacy screen)."""
    if after is None:
        return []
    out = []
    for name in sorted(set(before) | set(after)):
        was, now = before.get(name, set()), after.get(name, set())
        if not was:
            out.append(f"new faction {name} ({', '.join(sorted(now))})")
        elif not now:
            out.append(f"faction {name} dissolved")
        else:
            out += [f"{t} joined {name}" for t in sorted(now - was)]
            out += [f"{t} left {name}" for t in sorted(was - now)]
    return out


#: The picture lock of an observer made without one (WorldObserver.picture).
_PICTURES = threading.RLock()


#: Seconds the moment a new picture goes in waits for the looks under way (#949). A look takes
#: well under a second; past this the picture goes in anyway, as it did before there was a gate.
SWAP_PATIENCE_S = 5.0


class _Looks:
    """The looks that answer from the picture an observer holds, and the moment a new picture
    goes in (#949). Any number of looks at once. The swap waits for the looks under way, at most
    SWAP_PATIENCE_S, and no look begins while it lasts: a look sees the world, the front
    history, the intel ledger and the save's key of one save, never half of two."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._looking = 0
        self._swapping = False

    @contextlib.contextmanager
    def look(self):
        with self._cond:
            while self._swapping:
                self._cond.wait()
            self._looking += 1
        try:
            yield
        finally:
            with self._cond:
                self._looking -= 1
                if not self._looking:
                    self._cond.notify_all()

    @contextlib.contextmanager
    def swap(self):
        with self._cond:
            self._swapping = True
            until = time.monotonic() + SWAP_PATIENCE_S
            while self._looking and (left := until - time.monotonic()) > 0:
                self._cond.wait(left)
        try:
            yield
        finally:
            with self._cond:
                self._swapping = False
                self._cond.notify_all()


class WorldObserver:
    """Keeps the picture current for one country: rereads the newest save when it changes, and
    answers the brief and ``inspect_world`` from it."""

    def __init__(self, me: str, save_dir: Path | None, *, index=None, layer=None,
                 others: tuple[str, ...] = (), player: str | None = None,
                 run_dir: Path | None = None):
        self.run_dir = run_dir
        self.me = me
        self.save_dir = save_dir
        self.index = index
        self.layer = layer
        self.others = others
        self.player = player
        self._key: tuple | None = None
        self.world: World | None = None
        self.error: str | None = None
        #: The newest save's intel ledger of ``me`` (fog.ledger), published to fog on each read.
        self.ledger: dict[str, Intel] = {}
        self._names = None
        self._history = None
        self._rules = None
        self._crossings = None
        #: One read at a time: the baked chat calls refresh from the watch thread (the brief) and
        #: the chat thread (a look); without it both parsed the same 74 MB save side by side.
        self._refresh_lock = threading.RLock()
        #: One build of the picture at a time (picture).
        self._pic_lock = threading.RLock()
        #: The looks that answer from the picture held, and the moment a new one goes in (#949).
        self._looks = _Looks()
        #: Per thread: ``on`` while this thread's look answers from the picture held (look), and
        #: ``date``, the save of the picture its last query answered from (answered_from).
        self._look = threading.local()

    def _me(self, state: GameState) -> str:
        tag = (state.country or "").upper()
        return tag if len(tag) == 3 and tag != "___" else self.me

    def refresh(self, state: GameState) -> World | None:
        if getattr(getattr(self, "_look", None), "on", False):
            return self.world                   # a look from the picture held (look, #949)
        from . import heavy

        # #1572: never waited for with the process's heavy turn in hand. The reader at work
        # hands its turn on while the save worker parses and wants it back after: the save
        # watch's pass and the catch-up read each held what the other waited for, until the
        # turn's 20 s bound let one of them go ahead (an own-country read of 54 to 124 s)
        with heavy.locked(self._refresh_lock):
            return self._refresh(state)

    def _swap(self):
        """The moment a new picture goes in: no look from the picture held runs across it."""
        looks = getattr(self, "_looks", None)
        return looks.swap() if looks is not None else contextlib.nullcontext()

    def _holds(self, state: GameState) -> bool:
        """Whether the picture held can answer a look as it is (look)."""
        world, key = self.world, self._key
        if world is None or self.error or self._me(state) != self.me:
            return False
        known = state.date and not (state.date == "1936-01-01" and not state.known("date"))
        return fits(world.date, key[1] if key else None, state.date if known else None, CAMPAIGN)

    def look(self, state: GameState, view: str, ident: str | None, limit: int = 60) -> dict:
        """``query`` for a look made while something else reads the saves (the sight's watch,
        #949): answered from the picture held, without waiting for a read under way and without
        starting one. A read of a new save took the lock every look waits on for as long as the
        parse (8 to 18 s beside a running game, once a game month), and a look that came after
        the game wrote a save and before the watch read it parsed that save in its own thread.
        The watch reads a new save within its poll and the next look answers from it; which
        save an answer is from is ``answered_from``.

        Not from the picture held, but the way ``query`` always went: before the first picture;
        when the last read failed on a file the game still held (the look tries it again,
        #722); when the picture no longer fits the campaign (it is dropped, and a save that
        fits is read)."""
        looks, mine = getattr(self, "_looks", None), getattr(self, "_look", None)
        if looks is None or mine is None:
            return self.query(state, view, ident, limit)
        with looks.look():
            if self._holds(state):
                before, mine.on = getattr(mine, "on", False), True
                try:
                    return self.query(state, view, ident, limit)
                finally:
                    mine.on = before
        return self.query(state, view, ident, limit)

    def answered_from(self) -> str | None:
        """The date of the save the last ``query`` of this thread answered from (None before
        one, and when there was no picture)."""
        return getattr(getattr(self, "_look", None), "date", None)

    def _refresh(self, state: GameState) -> World | None:
        self.me = self._me(state)
        mark = getattr(PASS, "mark", None)
        if mark is not None:
            got = self._refresh_pass(state, mark)
            if got is not None:
                return got
            PASS.mark = None            # not to be had any more: the newest save, as ever
        # Bounded by the game's date whenever it is known, 1936-01-01 included: live 11-28 a
        # campaign starting on that date read a 1940 save left in the folder by another run, and
        # its front history then refused every real save as older (front report "first look"
        # for months). The date counts as unknown only where the reader says so.
        known = state.date and not (state.date == "1936-01-01" and not state.known("date"))
        path = newest_save(self.save_dir, state.date if known else None, self.player)
        if path is None:
            if self.world is not None and not fits(self.world.date, self._key[1] if self._key else None,
                                                   state.date if known else None, CAMPAIGN):
                # The save read before no longer fits (read while the date was unknown, or the
                # log moved back past it): the picture goes, rather than tell the model a
                # different campaign's world (rehearsal 12-18).
                from . import fog

                with self._swap():
                    self.world, self._key = None, None
                    self.ledger = {}
                    self._pic_memo = None
                    fog.withdraw(self.me)
            return self.world
        key = (str(path), path.stat().st_mtime)
        if key != self._key and older_than_held(path, self.world, state.date if known else None):
            # #1517: never back to an older save of the game (W1's watch read the start save of
            # 07-04 after the reader held 07-07); only a reload, the game's own date going back,
            # takes one
            return self.world
        if key != self._key:
            try:
                # The parse, during which a look goes on from the picture held (look, #949) ...
                world = self._read(path, self._also(state))
                # ... and the moment the new one goes in.
                self._take_in(world, key)
            except OSError as exc:
                # A save the game is still writing (a sharing lock on Windows): the next poll
                # tries the same file again instead of waiting for the next save (#722).
                self.error = str(exc)
                return self.world
            except ValueError as exc:
                self.error = str(exc)
            except Exception:
                # Anything else is not retried on every poll either: a 74 MB parse per call.
                self._key = key
                raise
            self._key = key
        return self.world

    def wanted_now(self) -> tuple | None:
        """What a read of a save begun now asks the save worker for (save_worker.own): the
        country, the map, the countries read beside it, the names. None without ``state_now``
        (the owner's reader of the game's state), or while no state names the country (#1591)."""
        source = getattr(self, "state_now", None)
        state = source() if source is not None else None
        if state is None:
            return None
        return self._me(state), self.layer, self._also(state), self.names()

    def _also(self, state: GameState) -> tuple[str, ...]:
        return tuple(w.against for w in state.wars if getattr(w, "against", None)) + tuple(self.others)

    def _refresh_pass(self, state: GameState, mark: tuple) -> World | None:
        """``_refresh`` inside a pass that is of the save ``mark`` names (#1591): the own half the
        save worker was asked for with the public one. None when it cannot be had."""
        from . import save_worker

        key = (mark[0], mark[1])
        if key == self._key:
            return self.world
        held, day = iso_day(getattr(self.world, "date", None)), iso_day(getattr(PASS, "date", None))
        if held and day and day < held:
            return None                 # the reader is ahead already (#1517): as ever
        world = save_worker.own(Path(mark[0]), self.me, layer=self.layer, also=self._also(state),
                                division_names=self.names(), mark=mark)
        if world is None:
            return None
        self._take_in(world, key)
        return world

    def _take_in(self, world: World, key: tuple) -> None:
        """The moment a new picture goes in: the world, the front history, the ledger and the
        key together, with no look from the picture held across it."""
        if hasattr(world, "__dict__"):
            # #1648: which save it is of, for the text that goes with it
            # (world_file.WorldFile._save_text_keyed)
            world.__dict__["_save_mark"] = key
        if self.world is not None and self.world is not world:
            # a build that is at the picture before has its own hold of these (WorldFile._context)
            getattr(self.world, "__dict__", {}).pop("_save_bytes", None)
        before = faction_members(self.world)
        with self._swap():
            self.world = world
            if before is not None:
                self.faction_changes = faction_changes(before, faction_members(world))
            self.error = None
            self._record_fronts(world)
            self._publish_ledger(world)
            self._key = key

    def _read(self, path: Path, also: tuple[str, ...]) -> World:
        """read_world for this country: by the process's save worker when it has one (#930:
        the parse then holds no interpreter lock here), else here as before. Whatever the
        worker cannot do, an unreadable save included, is done here, so an error is raised
        where it always was."""
        from . import save_worker

        names = self.names()
        world = save_worker.own(path, self.me, layer=self.layer, also=also, division_names=names)
        if world is None:
            from .adapters import savegame as sg

            try:
                when = Path(path).stat().st_mtime_ns
            except OSError:
                when = None             # read_world says what is wrong with it
            world = read_world(path, self.me, layer=self.layer, also=also, division_names=names)
            held = sg.held_bytes()
            if (held is not None and held[0][:2] == (str(Path(path).resolve()), when)
                    and hasattr(world, "__dict__")):
                # #1648: what it was read from (another reader may have taken the next save since)
                world.__dict__["_save_bytes"] = held
        return world

    def _publish_ledger(self, world: World) -> None:
        """Read the save's intel ledger of this country and publish it (fog.publish): every gate
        in the process uses it until the next save (fog audit F1)."""
        from . import fog

        try:
            self.ledger = fog.ledger(world, self.me)
        except Exception as exc:  # noqa: BLE001 - without a ledger every foreign number is ???
            self.ledger = {}
            world.full_error = world.full_error or f"intel ledger: {type(exc).__name__}: {exc}"
        fog.publish(self.me, self.ledger, world.date or "")

    def names(self):
        """The playset's division name lists (division_names.py), read once; None without one."""
        if self._names is None and self.index is not None:
            from .division_names import DivisionNames

            try:
                self._names = DivisionNames.from_playset(self.index.playset)
            except Exception:  # noqa: BLE001 - names are an extra; the army reads without them
                self._names = False
        return self._names or None

    @property
    def rules(self):
        """The playset's land-combat numbers (combat_rules.py), read once; None without a playset."""
        if self._rules is None and self.index is not None:
            from .combat_rules import CombatRules

            try:
                self._rules = CombatRules.from_playset(self.index.playset)
            except Exception:  # noqa: BLE001 - rules are an extra; the brief reads without them
                self._rules = False
        return self._rules or None

    @property
    def crossings(self):
        """River crossings by province pair (rivers.py), read once and cached on disk."""
        if self._crossings is None and self.index is not None and self.layer is not None:
            from .rivers import Crossings

            try:
                self._crossings = Crossings.load(self.layer, self.index.playset, self.rules)
            except Exception:  # noqa: BLE001 - no river picture: attacks read as river-free
                self._crossings = False
        return self._crossings or None

    def front_odds(self, pic) -> dict | None:
        """Attack odds by enemy state on the line (frontodds.py); None without map or rules."""
        rules = self.rules
        if pic is None or rules is None or self.layer is None:
            return None
        from . import frontodds as FO

        try:
            enc = self.encirclement(pic)
            encircled = set().union(*(pk.provinces for pk in enc.enemy_pockets)) if enc else set()
            own_encircled = set().union(*(pk.provinces for pk in enc.own_pockets)) if enc else set()
            return FO.by_sector(FO.approaches(pic, self.layer, rules, self.crossings,
                                              air=self.air_by_province(pic), encircled=encircled,
                                              own_encircled=own_encircled))
        except Exception as exc:  # noqa: BLE001 - odds that cannot be computed cost only their line
            if pic.world is not None:
                pic.world.full_error = pic.world.full_error or f"odds: {type(exc).__name__}: {exc}"
            return None

    def strategic_regions(self):
        """The playset's strategic regions (regions.py), named, read once; {} without an index."""
        if getattr(self, "_regions", None) is None:
            if self.index is None:
                return {}
            try:
                from .airsup import region_names
                from .regions import read_regions

                self._regions = read_regions(self.index.playset)
                for rid, name in region_names(self.index).items():
                    if rid in self._regions:
                        self._regions[rid].name = name
            except Exception:  # noqa: BLE001 - no map files
                self._regions = {}
        return self._regions

    def air_shares(self, pic) -> dict[int, float | None]:
        """Strategic region -> the player's share of the fighters there, for the regions its own wings
        fly in (airsup.py: the air map's colour, an estimate); {} when unknown."""
        world = pic.world if pic is not None else None
        full = getattr(world, "full", None) if world is not None else None
        if full is None or getattr(full, "air_top", None) is None or self.index is None:
            return {}
        from . import airsup as AS
        from . import world_full as F

        try:
            faction = full.faction_of(pic.me) if hasattr(full, "faction_of") else None
            friends = {m for m in (faction or {}).get("members", []) if m != pic.me}
            foes = set(world.enemies)
            air = {tag: F.read_air(full.air_top, tag, {}, full.base_state)
                   for tag in {pic.me, *friends, *foes}}
            return dict(AS.estimate(air, pic.me, friends, foes))
        except Exception:  # noqa: BLE001 - no air reading
            return {}

    def air_by_province(self, pic) -> dict[int, float | None]:
        """Province -> the player's share of the fighters over its strategic region (air_shares)."""
        shares = self.air_shares(pic)
        regions = self.strategic_regions() if shares else {}
        return {p: share for rid, share in shares.items()
                for p in getattr(regions.get(rid), "provinces", ())}

    def encirclement(self, pic):
        """Pockets on both sides and the cuts that would make more (pockets.py); None without a map.
        The player's faction counts as its side: its land carries supply too."""
        if pic is None or pic.world is None or self.layer is None:
            return None
        from . import pockets as PK

        key = (id(pic.world), pic.date)
        if getattr(self, "_enc_key", None) == key:
            return self._enc
        full = getattr(pic.world, "full", None)
        try:
            faction = full.faction_of(pic.me) if full is not None and hasattr(full, "faction_of") else None
            friends = {m for m in (faction or {}).get("members", []) if m != pic.me}
            enc = PK.read(pic, self.layer, friends)
        except Exception as exc:  # noqa: BLE001 - a search that fails costs only its lines
            pic.world.full_error = pic.world.full_error or f"pockets: {type(exc).__name__}: {exc}"
            enc = None
        self._enc_key, self._enc = key, enc
        return enc

    @property
    def history(self):
        """What the observer has seen of the fronts across saves (frontreport.py)."""
        if self._history is None:
            from .frontreport import FrontHistory

            self._history = FrontHistory.for_run(self.run_dir)
        return self._history

    def _record_fronts(self, world: World) -> None:
        try:
            self.history.record(world, self.me, self.layer)
        except Exception as exc:  # noqa: BLE001 - a history that cannot be kept must not cost the brief
            world.full_error = world.full_error or f"fronts: {type(exc).__name__}: {exc}"

    def exists(self, state: GameState, tag: str) -> bool | None:
        """Whether ``tag`` owns a state in the newest save; None when no save was read."""
        world = self.refresh(state)
        if world is None or not world.states:
            return None
        return any(s.owner == tag.upper() for s in world.states.values())

    def defenders(self, state: GameState, tag: str) -> dict | None:
        """Who would come to ``tag``'s side in a war, from the newest save: the countries that
        guarantee it and its faction's other members. None without a save."""
        world = self.refresh(state)
        path = getattr(world, "path", None) if world is not None else None
        if path is None:
            return None
        tag = tag.upper()
        cache = getattr(self, "_defenders", None)
        if cache is None or cache[0] != self._key:
            cache = (self._key, {})
            self._defenders = cache
        if tag in cache[1]:
            return cache[1][tag]
        text = text_of_world(world, path)
        # The save keeps a guarantee only in the guarantor's block (FRA={ ... ROM={ guarantee={
        # first="FRA" second="ROM" } } }), never in the guaranteed country's.
        guarantors = sorted(set(re.findall(
            rf'guarantee=\{{\s*first="(\w+)"\s*second="{re.escape(tag)}"', text)) - {self.me})
        full = getattr(world, "full", None)
        faction = full.faction_of(tag) if full is not None and hasattr(full, "faction_of") else None
        members = sorted(m for m in (faction or {}).get("members", []) if m not in (tag, self.me))
        found = {"guarantors": guarantors, "faction": members,
                 "faction_name": (faction or {}).get("template"),
                 "truce_until": truce_until(text, self.me, tag, getattr(state, "date", None))}
        cache[1][tag] = found
        return found

    def guarantees(self, state: GameState) -> set[str] | None:
        """The countries this one guarantees in the newest save, or None when no save (or no
        full read of it) is there: the directive feedback compares this, so unknown stays
        unknown rather than reading as "guarantees nobody"."""
        world = self.refresh(state)
        full = getattr(world, "full", None) if world is not None else None
        own = full.countries.get(self.me) if full is not None else None
        if own is None:
            return None
        return {tag for tag, rel in own.relations.items()
                if rel.get("guarantee", {}).get("direction") == "to"}

    def picture(self, state: GameState) -> Picture | None:
        world = self.refresh(state)
        if world is None:
            return None
        # One picture per save and ledger: the world tree asks a dozen views per pass, and each
        # rebuilt the picture (20 ms on a 1941 save).
        from . import fog

        # And one build of it at a time. The looks that waited for a save's read are let go
        # together; each found no picture of the new save yet and built its own (#928: ten
        # look threads of one responder, 88 of the 450 seconds they were sampled for).
        with getattr(self, "_pic_lock", None) or _PICTURES:
            got = fog.published(self.me)
            key = (self._key, id(world), id(got[0]) if got else None, id(self.layer))
            memo = getattr(self, "_pic_memo", None)
            if memo is not None and memo[0] == key:
                pic = memo[1]
            else:
                pic = picture(world, self.me, intel_from(state, self.me), self.layer)
                self._pic_memo = (key, pic)
        live_industry(pic, state)
        return pic

    def brief_lines(self, state: GameState) -> list[str]:
        from .front_orders import Standing

        pic = self.picture(state)
        lines = brief_lines(pic, self.index, self.layer, always=tuple(self.others)) if pic is not None else []
        if lines and pic is not None and pic.date and state.date:
            try:
                age = game_calendar.days_between(pic.date, state.date)
            except ValueError:
                age = None
            if age is not None and age > 3:
                # Live 11-29 a brief reprinted battles from a 14-day-old save as current; the age
                # was in no line. Everything in this section is that old.
                lines[0] = lines[0].replace(f"(save of {pic.date};",
                                            f"(save of {pic.date}, {age} days old, so older than "
                                            "the live lines above;", 1)
        if pic is not None:
            from . import frontreport as FR

            lines += FR.brief_lines(FR.report(self.history, pic, self.layer))
            from . import frontodds as FO

            lines += FO.brief_lines(self.front_odds(pic) or {},
                                    lambda sid: _state_name(self.index, sid))
            from . import pockets as PK

            enc = self.encirclement(pic)
            if enc is not None:
                lines += PK.brief_lines(enc, lambda sid: _state_name(self.index, sid))
        from .steering import Standing as SteerStanding

        orders = Standing(self.run_dir)
        today = getattr(state, "date", None)
        standing = orders.line(lambda s: _state_name(self.index, s), orders.stamp(today), today)
        steers = SteerStanding(self.run_dir).line()
        from . import law_queue

        queued = law_queue.brief_line(law_queue.load(self.run_dir), getattr(state, "political_power", None))
        lines += [line for line in (standing, steers, queued) if line]
        lines += self.fuel_lines(pic)
        changes = getattr(self, "faction_changes", None)
        if changes:
            lines.append("  Factions since the previous save: " + "; ".join(changes[:6]))
        # #1591: one brief is of one save. Each of these looked for a newer save again, and a save
        # that had landed since the picture was read was parsed there and then: up to three
        # parses in one pass of the watch, of which the last alone was of use.
        with self._one_save():
            return (lines + self.intent_lines(state) + self.event_lines(state)
                    + self.state_modifier_lines(state, pic))

    @contextlib.contextmanager
    def _one_save(self):
        """This thread's readers take the picture held: no refresh, so no newer save (#1591)."""
        look = getattr(self, "_look", None)
        if look is None:                # a stand-in made without __init__: as it was
            yield
            return
        was = getattr(look, "on", False)
        look.on = True
        try:
            yield
        finally:
            look.on = was

    def state_modifier_lines(self, state: GameState, pic=None) -> list[str]:
        """Modifiers gained or lost on the country's own states and the states across its
        borders since the previous save (#824, state_modifiers.py)."""
        pic = pic if pic is not None else self.picture(state)
        world = getattr(pic, "world", None) if pic is not None else None
        path = getattr(world, "path", None) if world is not None else None
        if path is None:
            return []
        if getattr(self, "_statemods_key", None) == self._key:
            return self._statemods_lines
        from . import state_modifiers as SM

        try:
            mods = SM.read(text_of_world(world, path))
        except (OSError, ValueError):
            return []
        watched = {sid for sid, s in world.states.items() if self.me in (s.owner, s.controller)}
        watched |= set(pic.borders)
        now = SM.signature(mods, self.me, watched)
        before = getattr(self, "_statemods_before", None)
        found = SM.changes(before, now) if before is not None else []
        lines = SM.brief_lines(found, lambda sid: _state_name(self.index, sid), self.index)
        self._statemods_before, self._statemods_key, self._statemods_lines = now, self._key, lines
        return lines

    def fuel_lines(self, pic) -> list[str]:
        """Fuel a day between the saves read (#246 item 11). The save's own fuel_gain and fuel_cost
        read 2 and 0 in every save checked (11-29) while Germany's stock rose 130k in 149 days,
        so the rate comes from the stock across saves, not from those fields."""
        world = getattr(pic, "world", None) if pic is not None else None
        full = getattr(world, "full", None) if world is not None else None
        own = full.countries.get(self.me) if full is not None else None
        fuel = ((getattr(own, "economy", None) or {}).get("fuel") or {}) if own is not None else {}
        if not fuel.get("max") or not pic.date:
            return []
        seen = getattr(self, "_fuel_seen", None)
        if seen is None:
            seen = self._fuel_seen = {}
        seen[pic.date] = float(fuel.get("stock", 0))
        dates = sorted(seen)[-8:]
        self._fuel_seen = {d: seen[d] for d in dates}
        try:
            days = game_calendar.days_between(dates[0], dates[-1])
        except ValueError:
            return []
        if days < 14:
            return []
        rate = (seen[dates[-1]] - seen[dates[0]]) / days
        if abs(rate) < 1:
            return []
        text = f"  Fuel trend (between saves): {rate:+,.0f} a day over {days} days"
        if rate < 0 and seen[dates[-1]] > 0:
            text += f", empty in about {seen[dates[-1]] / -rate:.0f} days at this rate"
        # The 25% of FUEL_PENALTY_START_RATIO is a unit's own tank, not this stockpile (#694):
        # a low stockpile that is filling costs nothing, and one that is draining is the warning.
        low = fuel["max"] and seen[dates[-1]] / fuel["max"] < 0.25
        if low and rate < 0:
            text += ("; the stockpile is under 25% of capacity: once it is empty, units run down "
                     "their own fuel and lose performance below 25% of it")
        return [text]

    #: A few words that mark a country's own events beside its tag (germany_mefo_bills.1).
    EVENT_HINTS = {"GER": ("germany", "german"), "SOV": ("soviet", "ussr"), "ENG": ("britain",
                   "uk", "england"), "FRA": ("france", "french"), "ITA": ("italy", "italian"),
                   "JAP": ("japan", "japanese"), "USA": ("usa", "america"),
                   "SWE": ("sweden", "swedish")}

    def event_lines(self, state: GameState) -> list[str]:
        """Events that fired since the previous save (about this country, or world news) and the
        ones scheduled for it (save_events.py). Live 11-29 the AI answered every event window
        and the model learned of none of them (#234 item 6)."""
        world = self.refresh(state)
        path = getattr(world, "path", None) if world is not None else None
        if path is None:
            return []
        if getattr(self, "_events_key", None) == self._key:
            return self._events_lines
        from . import save_events as SE

        try:
            text = text_of_world(world, path)
        except OSError:
            return []
        now = SE.fired(text)
        before = getattr(self, "_fired_before", None)
        new = SE.relevant(now - before, self.me, self.EVENT_HINTS.get(self.me, ())) if before else []
        scheduled = SE.delayed(text, self.me)
        lines: list[str] = []
        if new or scheduled:
            titles = self._event_titles({f"{i}.t" for i in new} | {f"{e}.t" for e, _ in scheduled})
            lines = SE.brief_lines(new, scheduled, titles)
        self._fired_before, self._events_key, self._events_lines = now, self._key, lines
        return lines

    def _event_titles(self, keys: set[str]) -> dict[str, str]:
        if self.index is None or not keys:
            return {}
        cache = getattr(self, "_titles", None)
        if cache is None:
            cache = self._titles = {}
        missing = keys - set(cache)
        if missing:
            from .pathchoice import _localisation

            found = _localisation(self.index, missing)
            cache.update({k: found.get(k, "") for k in missing})
        return {k: cache.get(k, "") for k in keys}

    def intent_lines(self, state: GameState) -> list[str]:
        """The game's AI's plans toward other countries, from the newest save's ``ai`` block
        (ai_intent.py). Nothing without a calibrated type table for this game version."""
        world = self.refresh(state)
        path = getattr(world, "path", None) if world is not None else None
        if path is None:
            return []
        key = (str(path), getattr(self, "_key", None))
        if getattr(self, "_intent_key", None) == key:
            return self._intent_lines
        from . import ai_intent as AI
        from .world_full import country_order

        lines: list[str] = []
        try:
            text = text_of_world(world, path)
            version = AI.save_version(text)
            types = AI.load_types(version) if version else {}
            if types:
                found = AI.plans(text, self.me, country_order(text), types)
                at_war = set(getattr(world, "enemies", set()) or set())
                lines = ["  " + line for line in AI.brief_lines(found, at_war)]
        except (OSError, ValueError):
            lines = []
        self._intent_key, self._intent_lines = key, lines
        return lines

    def front_readings(self, state: GameState) -> dict[str, str]:
        """``{enemy: "losing" | "stuck"}`` from the front report (frontreport.py), for the wake
        rules; empty when there is no text save yet."""
        pic = self.picture(state)
        if pic is None:
            return {}
        from . import frontreport as FR

        return {r["enemy"]: r["reading"]["kind"] for r in FR.report(self.history, pic, self.layer)
                if r.get("reading")}

    def variants(self, state: GameState) -> list | None:
        """The country's own designs from the newest text save; None when there is no save yet."""
        world = self.refresh(state)
        return None if world is None else list(world.variants)

    def query(self, state: GameState, view: str, ident: str | None, limit: int = 60) -> dict:
        pic = self.picture(state)
        mine = getattr(self, "_look", None)
        if mine is not None:
            mine.date = pic.date if pic is not None else None      # answered_from
        if pic is None:
            return {"error": "no text save of this campaign yet: the game autosaves monthly "
                             "(save_as_binary=no); until then only the brief's own numbers exist"
                             + (f" ({self.error})" if self.error else "")}
        wanted = (view or "").lower()
        data = query(pic, view, ident, self.index, self.layer, limit, history=self.history,
                     odds=self.front_odds(pic) if wanted == "odds" else None,
                     encirclement=self.encirclement(pic) if wanted == "pockets" else None)
        if "error" not in data and (not ident or ident.upper() == self.me):
            from .observation.mechanics import view_extras

            data.update(view_extras(state, (view or "").lower()))
            if wanted == "economy":
                data = self._economy_live(state, pic, data)
        return data

    def _economy_live(self, state: GameState, pic, data: dict) -> dict:
        """The economy screen with the top bar's own numbers where the mod logged them (the save
        has only the base stability and war support), the fuel trend between saves, and only the
        equipment gaps worth a look."""
        data = dict(data)
        for key, field_ in (("stability", "stability"), ("war_support", "war_support")):
            # only a reader of the mod's lines (it counts telemetry ticks) has the top bar; a
            # bare GameState holds defaults, not readings
            if getattr(state, "telemetry_ticks", None) is not None and state.known(field_):
                data.pop(f"{key}_base", None)
                data[key] = f"{getattr(state, field_) * 100:.1f}% (top bar, {state.date})"
        trend = self.fuel_lines(pic)
        if trend and isinstance(data.get("fuel"), dict):
            data["fuel"] = {**data["fuel"], "trend": trend[0].split(": ", 1)[-1]}
        data = _fuel_live(self.index, state, data)
        gaps = data.get("equipment_vs_need")
        if isinstance(gaps, dict):
            data["equipment_vs_need"] = {
                name: {k: v for k, v in line.items() if k != "short"} if real_gap(line) is False else line
                for name, line in gaps.items()}
        return _fit(data, ECONOMY_CHARS)


def _fuel_live(index, state: GameState, data: dict) -> dict:
    """The fuel tooltip's numbers (#1317): the stock and its change a day from the live state
    line, and the fuel the oil left after use gives (fuel_link)."""
    from . import fuel_link

    raw = state.raw if isinstance(getattr(state, "raw", None), dict) else {}
    extra = fuel_link.live(raw.get("topbar"))
    oil = (data.get("resources") or {}).get("oil") if isinstance(data.get("resources"), dict) else None
    line = fuel_link.from_oil(index, oil.get("net") if isinstance(oil, dict) else None)
    if line:
        extra["from_oil"] = line
    if not extra:
        return data
    fuel = data.get("fuel") if isinstance(data.get("fuel"), dict) else {}
    return {**data, "fuel": {**fuel, **extra}}


def real_gap(line: dict) -> bool | None:
    """Whether an equipment line is a gap a player would act on: None without a shortfall, False
    when the stockpile covers it or it is under 1% of the need (live 1940.1.1: "support_equipment
    short 1 (stock 2442)"), True otherwise."""
    if not isinstance(line, dict) or "short" not in line:
        return None
    short, need = line.get("short") or 0, line.get("need") or 0
    return not (short <= line.get("stock", 0) or (need and short < 0.01 * need))


def intel_from(state: GameState, me: str | None = None) -> dict[str, Intel]:
    """The intel every gate uses: the save's ledger as the last save read published it
    (fog.publish). The mod's raw ``intel`` line is never used: it logs the same four numbers for
    every target (fog audit F1). No ledger yet: nobody is known (every foreign number ???)."""
    from . import fog

    who = me or getattr(state, "country", None)
    got = fog.published(who) if who else None
    return dict(got[0]) if got else {}
