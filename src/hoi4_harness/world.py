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

import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .adapters import savegame as sg
from .types import GameState, ProductionLine

#: The game's intel bands (intel.py): exact from 70%, a range from 5%, unknown below.
EXACT, ESTIMATE = 0.70, 0.05
#: A country the mod has logged no intel line for: unknown, never an assumed level (it was 0.4,
#: which put every unlogged country in the estimate band; fair play, #246 item 4).
DEFAULT_INTEL = None
#: How many foreign countries the reader parses (each is ~0.25 s on a 60 MB save).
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
    #: Civil-war countries (D01, ...) and the country each split from (dynamic_tags).
    dynamic: dict[str, str] = field(default_factory=dict)
    #: The observed country's capital state (the country block's ``capital``), for supply paths.
    capital: int | None = None
    #: Ships and convoys the observed country lost or sank (losses.Losses, #246 item 10).
    losses: object | None = None
    #: The observed country's own division templates and experience pools (templates.py, #246 12).
    own_templates: list = field(default_factory=list)
    xp: dict = field(default_factory=dict)

    def owner_of(self, province: int, layer) -> str | None:
        state = layer.state_of(province) if layer is not None else None
        return self.states[state].owner if state in self.states else None

    def controller_of(self, province: int, layer) -> str | None:
        return self.controllers.get(province) or self.owner_of(province, layer)

    def factories(self, tag: str) -> dict[str, int]:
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


def read_controllers(text: str) -> dict[int, str]:
    return read_provinces(text)[0]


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
_ATTACK = re.compile(r"\battack_skill=(\d+)")
_DEFENSE = re.compile(r"\bdefense_skill=(\d+)")


def leader_skills(text: str) -> dict[str, tuple[int, int]]:
    """``leader id -> (attack skill, defence skill)`` for every general and field marshal. An army's
    ``leader={ id=163 type=4713 }`` names the character's rank block (``corps_commander={ id={ id=163
    type=4713 } ... attack_skill=3 defense_skill=2 }``), not the character, so the rank blocks are
    indexed by their own id (checked on the 1939 CHI save: leader 163 is Falkenhausen's)."""
    out: dict[str, tuple[int, int]] = {}
    found = list(_RANK_BLOCK.finditer(text))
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


def read_production(country: dict, names: dict[str, str]) -> list[ProductionLine]:
    holder = GameState()
    sg._read_production(holder, country.get("production") if isinstance(country, dict) else None,
                        names, set())
    return holder.production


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


def read_world(path: Path, me: str, *, layer=None, also: tuple[str, ...] = (),
               division_names=None) -> World:
    """The save at ``path``, read for country ``me``: its own block, and the countries next to it
    or named in ``also`` (its enemies, the person's country), up to MAX_COUNTRIES."""
    started = time.time()
    path = Path(path)
    with path.open("rb") as handle:
        magic = handle.read(8)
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
    wanted = [me] + [t for t in (*also, world.player, *enemies) if t and t != me]
    wanted += [t for t in neighbours_of(me, world.states, world.controllers, layer) if t not in wanted]
    wanted += [t for t in members if t not in wanted]
    skills_by_leader = None
    for tag in wanted[:MAX_COUNTRIES + 1]:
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
            except Exception as exc:  # noqa: BLE001 - a panel that cannot be read must not cost the army
                world.full_error = f"{tag}: {type(exc).__name__}: {exc}"
    world.full = shared
    world.dynamic = dynamic_tags(text)
    world.seconds = round(time.time() - started, 2)
    return world


_DYNAMIC = re.compile(r"\n\t(D\d\d)=\{\n")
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
    for m in _DYNAMIC.finditer(text, start):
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


def picture(world: World, me: str, intel: dict[str, Intel], layer) -> Picture:
    mine = world.countries.get(me, CountryPicture(me))
    held = set()
    if layer is not None:
        for sid, s in world.states.items():
            if s.owner == me:
                held |= {p for p in _provinces(layer, sid) if world.controllers.get(p, me) == me}
        held |= {p for p, c in world.controllers.items() if c == me}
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
        near = [d for d in country.divisions if d.province in seen]
        if near:
            contact[tag] = near
        foreign[tag] = _foreign(world, country, near, intel.get(tag) or Intel(
            DEFAULT_INTEL, DEFAULT_INTEL, DEFAULT_INTEL, DEFAULT_INTEL, assumed=True))
    pic = Picture(me, world.date, list(mine.divisions), contact, foreign, borders,
                  world.factories(me), list(mine.production), world, dict(intel), seen)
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


def _foreign(world: World, country: CountryPicture, near: list[Division], intel: Intel) -> dict:
    from . import intel as I

    out: dict = {"tag": country.tag, "intel": {
        "army": band(intel.army), "civilian": band(intel.civilian),
        **({"assumed": True} if intel.assumed else {})}}
    total = len(country.divisions)
    army = band(intel.army)
    if army == "exact":
        out["divisions"] = str(total)
        out["templates"] = _templates(country.divisions)
    elif army == "estimate":
        out["divisions"] = I.shown(total, intel.army, f"{country.tag}|army|{world.date}")
    else:
        out["divisions"] = f"at least {len(near)} seen" if near else "unknown"
    factories = world.factories(country.tag)
    civ = band(intel.civilian, "civilian")
    if civ == "exact":
        out["factories"] = factories
        out["production"] = [{"equipment": line.equipment, "factories": line.factories}
                             for line in sorted(country.production, key=lambda x: -x.factories)]
    elif civ == "estimate":
        out["factories"] = {k: I.shown(v, intel.civilian, f"{country.tag}|{k}|{world.date}",
                                       "civilian") for k, v in factories.items()}
        out["production"] = sorted({line.equipment for line in sorted(
            country.production, key=lambda x: -x.factories)[:4]})
    else:
        out["factories"] = "unknown"
        out["production"] = "unknown"
    return out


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
        kinds = ", ".join(f"{n} {t}" for t, n in list(_templates(foe).items())[:2])
        text += f" | facing {len(foe)} ({kinds})"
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
    from .pathchoice import path_progress

    try:
        lines = path_progress(index, pic.me, decisions["focuses_done"],
                              decisions.get("focus_current"))
    except Exception:  # noqa: BLE001 - an extra line; the brief must not fail on it
        return []
    return ["  " + line for line in lines]


def _economy_lines(pic: Picture, laws: list[str]) -> list[str]:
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
        from .playbook import switch_date

        full = getattr(world, "full", None)
        country = getattr(full, "countries", {}).get(pic.me) if full is not None else None
        # an empty stockpile is the case to report, so only an unread country gives None
        stock = getattr(country, "stockpile", None) if country is not None else None
        return EC.brief_lines(EC.checks(pic.production, pic.industry, in_use, laws, at_war, pic.date,
                                        switch_date(pic.me), stockpile=stock))
    except Exception:  # noqa: BLE001 - a check that fails costs only its line
        return []


def _own_laws(pic: Picture) -> list[str]:
    """The country's economy, trade and conscription laws from the save, or [] when unread."""
    full = getattr(getattr(pic, "world", None), "full", None)
    country = getattr(full, "countries", {}).get(pic.me) if full is not None else None
    ideas = getattr(country, "ideas", None)
    return list(ideas.get("laws", [])) if isinstance(ideas, dict) else []


def brief_lines(pic: Picture, index=None, layer=None, *, states: int = 6, countries: int = 4) -> list[str]:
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
    if pic.world is not None and pic.world.losses is not None:
        from . import losses as LS

        lines += LS.brief_lines(pic.world.losses, pic.world.date)
    lines += _abroad_lines(pic, layer, name_of)
    lines += _war_cause_lines(pic)
    lines += _war_vp_lines(pic, layer, index)
    lines += _civil_war_line(pic, "\n".join(lines))
    if pic.industry or pic.production:
        lines_ = sorted(pic.production, key=lambda x: -x.factories)
        making = ", ".join(f"{p.equipment} x{p.factories}" for p in lines_[:5]) or "nothing"
        fac = pic.industry or {}
        lines.append(f"  Industry: {fac.get('civ', 0)} civ / {fac.get('mil', 0)} mil / "
                     f"{fac.get('dock', 0)} dock; producing {making}"
                     + (f" (+{len(lines_) - 5} more lines)" if len(lines_) > 5 else ""))
    laws = _own_laws(pic)
    lines += _economy_lines(pic, laws)
    if laws:
        # Live 11-28: PP fell 188 -> 9 in three weeks and nothing said why; the AI had taken
        # war_economy. The laws are in the save; one line shows them, and a change, every brief.
        lines.append("  Laws: " + ", ".join(laws))
    lines += _path_lines(pic, index)
    order = sorted(by_state, key=lambda s: (-len(foe_by_neighbour.get(s, [])), -len(by_state[s])))
    for s in order[:states]:
        lines.append("  " + _group_line(index, s, by_state[s], foe_by_neighbour.get(s)))
    if len(order) > states:
        lines.append(f"  (+{len(order) - states} more states: inspect_world view=divisions)")
    for tag, info in list(_ranked(pic).items())[:countries]:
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

    if view in world_full.NEW_VIEWS:
        gap = _feature_gap(index, view, pic.me)
        if gap and view == "projects":
            return {"view": view, "exists": False, "note": gap + ": there are no special projects "
                    "in this game for your country, so there is nothing to show"}
        data = world_full.query(pic, view, ident, layer, limit)
        if gap and view == "economy" and isinstance(data, dict) and "industrial_organisations" in data:
            data["industrial_organisations"] = "none exist in this game"
            data["industrial_organisations_note"] = gap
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
        holder = pic.borders.get(sid, (None, ""))
        return {"view": "state", "state": sid, "name": _state_name(index, sid),
                "held_by": holder[0] or ("you" if own else "?"), "terrain": holder[1] or
                (own[0].terrain if own else ""),
                "own": [_division(d, index) for d in own],
                "enemy_seen": [_foreign_division(d, index, pic) for d in foe]}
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
                     + ", ".join(world_full.NEW_VIEWS)}


def _foreign_division(d: Division, index, pic: Picture) -> dict:
    """A foreign division in contact, as a player sees it: where it stands and what it is. Its
    organisation and strength bars only when it is in a battle with one of the country's own (the
    battle window lists them); never its supply, entrenchment, experience or equipment."""
    out = {"id": d.id, "country": d.country, "template": d.template,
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


def newest_save(save_dir: Path, game_date: str | None, player: str | None = None) -> Path | None:
    """The newest text save that belongs to this moment of this campaign: written last, not more
    than LOG_LAG_DAYS after the game's date (the log's date trails the game by up to one telemetry
    tick), not more than STALE_DAYS before it, and (when known) the same player."""
    if save_dir is None or not Path(save_dir).is_dir():
        return None
    from .adapters.savegame import save_files

    candidates = [p for p, _ in save_files(Path(save_dir))]
    for path in candidates[:6]:
        try:
            with path.open("rb") as handle:
                head = handle.read(4096).decode("utf-8", errors="replace")
        except OSError:
            continue
        if not head.startswith("HOI4txt"):
            continue
        match = re.search(r'\bdate="?([\d.]+)', head)
        saved = sg.save_date(match.group(1)) if match else None
        if player:
            who = re.search(r'\bplayer="?(\w+)', head)
            if who and who.group(1) != player:
                continue
        if game_date and saved:
            gap = _days(saved, game_date)
            if gap is None or gap < -LOG_LAG_DAYS or gap > STALE_DAYS:
                continue
        return path
    return None


def _days(a: str, b: str) -> int | None:
    from datetime import date

    try:
        ya, ma, da = _date_key(a)
        yb, mb, db = _date_key(b)
        return (date(yb, mb, db) - date(ya, ma, da)).days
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
        self._names = None
        self._history = None
        self._rules = None
        self._crossings = None
        #: One read at a time: the baked chat calls refresh from the watch thread (the brief) and
        #: the chat thread (a look); without it both parsed the same 74 MB save side by side.
        self._refresh_lock = threading.RLock()

    def _me(self, state: GameState) -> str:
        tag = (state.country or "").upper()
        return tag if len(tag) == 3 and tag != "___" else self.me

    def refresh(self, state: GameState) -> World | None:
        with self._refresh_lock:
            return self._refresh(state)

    def _refresh(self, state: GameState) -> World | None:
        self.me = self._me(state)
        # Bounded by the game's date whenever it is known, 1936-01-01 included: live 11-28 a
        # campaign starting on that date read a 1940 save left in the folder by another run, and
        # its front history then refused every real save as older (front report "first look"
        # for months). The date counts as unknown only where the reader says so.
        known = state.date and not (state.date == "1936-01-01" and not state.known("date"))
        path = newest_save(self.save_dir, state.date if known else None, self.player)
        if path is None:
            return self.world
        key = (str(path), path.stat().st_mtime)
        if key != self._key:
            try:
                enemies = tuple(w.against for w in state.wars if getattr(w, "against", None))
                before = faction_members(self.world)
                self.world = read_world(path, self.me, layer=self.layer,
                                        also=enemies + tuple(self.others),
                                        division_names=self.names())
                if before is not None:
                    self.faction_changes = faction_changes(before, faction_members(self.world))
                self.error = None
                self._record_fronts(self.world)
            except (OSError, ValueError) as exc:
                self.error = str(exc)
            self._key = key
        return self.world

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
        text = Path(path).read_text(encoding="utf-8", errors="replace")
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
        return picture(world, self.me, intel_from(state), self.layer)

    def brief_lines(self, state: GameState) -> list[str]:
        from .front_orders import Standing

        pic = self.picture(state)
        lines = brief_lines(pic, self.index, self.layer) if pic is not None else []
        if lines and pic is not None and pic.date and state.date:
            try:
                age = (date.fromisoformat(state.date) - date.fromisoformat(pic.date)).days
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
        return lines + self.intent_lines(state) + self.event_lines(state)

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
            days = (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days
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
        low = fuel["max"] and seen[dates[-1]] / fuel["max"] < 0.25
        if low:
            text += "; under 25% of capacity, armies lose performance"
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
            text = Path(path).read_text(encoding="utf-8", errors="replace")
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
            text = Path(path).read_text(encoding="utf-8", errors="replace")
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
        return data


def intel_from(state: GameState) -> dict[str, Intel]:
    raw = getattr(state, "intel", None) or {}
    return {tag: Intel(**{k: v for k, v in values.items() if k in ("civilian", "army", "navy", "air")})
            for tag, values in raw.items()}
