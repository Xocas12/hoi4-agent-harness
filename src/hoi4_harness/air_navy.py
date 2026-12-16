"""Air missions and naval task forces: what a player sees on the air and navy panels, and the
naval steering the game's AI really has (#9).

**Views** (read from the newest save's text, cached per save file):

* ``air_missions``: the country's air wings by strategic region, with mission, size and plane
  type, and the air map's colour over each region it flies in (airsup.estimate: own and faction
  fighters against the enemy's, as a band, never the enemy's plane count). The save's wing
  ``mission.type`` is a bit mask in the order of the air ``MISSION_COMMAND_POWER_COSTS`` list of
  common/defines/00_defines.lua (bit 0 AIR_SUPERIORITY ... bit 14 RECON, bit 15 NAVAL_PATROL):
  checked on a 1939 save, where every active wing's ``executing_mission`` agreed with its bit
  (1 = air_superiority, 16384 = recon) and each plane type's ``allow_mission_type`` mask held only
  missions that type can fly (fighters 2053 = superiority + interception + training).
* ``task_forces``: the country's fleets and task forces with ships, mission, region and admiral;
  enemy task forces only where a player would see them (below). The task force's
  ``mission.mission`` is an index into the naval ``MISSION_FUEL_COSTS`` list of the defines
  (0 HOLD ... 7 TRAIN, 8 RESERVE_FLEET, 9 NAVAL_INVASION_SUPPORT): checked on the same save, where
  every task force of a "Reserve fleet" read 8, and the one with ``num_convoys_in_regions`` read 4.

Enemy fleets: the save keeps no per-country record of which foreign ships were spotted, so this
shows an enemy task force only in a sea region where the country has a task force of its own or
flies a naval-search mission (naval strike, port strike, recon, naval patrol, mines), and a
submarine-only task force only while it is in combat. That is narrower than the game (radar and
coastal spotting are not modelled); in a watched region every enemy surface task force is listed,
where the game's spotting can still miss one. No admiral, no organisation, no mission.

**Orders** (``ai_strategy`` blocks in ``common/ai_strategy/llmb_<TAG>_air_navy.txt``, each on
while the country carries its flag; the order sets the flag, as steering.py does):

* ``naval_mission_priority``: ``naval_mission_threshold`` with a ``MISSION_*`` id. The value is
  added to the define ``MIN_NAVAL_MISSION_PRIO_TO_ASSIGN`` (patrol 200, convoy escort 100...), the
  priority a sea region needs to get that mission; vanilla JAP.txt raises convoy escort's by 150
  ("puts our threshold at 250"), ENG.txt lowers patrol's by 100.
* ``naval_invasion_priority``: ``naval_invasion_focus`` (how much the AI wants naval invasions,
  vanilla 10-400 in ENG.txt/JAP.txt), or with a sea region ``naval_invasion_support_priority``
  (ENG.txt: 200 for the Mediterranean, -100 to keep its navy out of the Bismarck Sea).
* ``invasion_sea_control``: ``naval_invasion_dominance_weight`` (documented with value 30): more
  of the navy seeks control of the regions its invasions cross.
* ``air_mission``: always refused, naming the faithful order that comes nearest. No ai_strategy
  type picks an air wing's mission (the documentation's only air token is
  ``strategic_air_importance``, which set_region_order air_superiority / steer_air already use),
  and no effect assigns one.

Not duplicated here: naval_dominance, naval_convoy_raid_region, naval_avoid_region,
strike_force_home_base and strategic_air_importance (set_region_order, steer_navy, steer_air),
``invade`` (set_ai_directive invade).
"""

from __future__ import annotations

import re
from pathlib import Path

from . import hooks
from .adapters import savegame as sg

# --- what the save's numbers mean ----------------------------------------------------------------

#: Air missions in the order of ``MISSION_COMMAND_POWER_COSTS`` (00_defines.lua, NAir): bit i.
AIR_MISSIONS = ("air superiority", "close air support", "interception", "strategic bombing",
                "naval strike", "nuke drop", "paradrop", "naval kamikaze", "port strike",
                "logistics strike", "air supply", "training", "mine laying", "mine sweeping",
                "recon", "naval patrol")
#: The save's ``executing_mission`` is the same list's define name in lower case (checked on 1937
#: saves: cas = bit 1, strategic_bomber = bit 3, attack_logistics = bit 9, naval_patrol = bit 15).
EXECUTING = dict(zip(("air_superiority", "cas", "interception", "strategic_bomber", "naval_bomber",
                      "drop_nuke", "paradrop", "naval_kamikaze", "port_strike", "attack_logistics",
                      "air_supply", "training", "naval_mines_planting", "naval_mines_sweeping",
                      "recon", "naval_patrol"), AIR_MISSIONS, strict=True))
#: Naval missions in the order of ``MISSION_FUEL_COSTS`` (00_defines.lua, NNavy).
NAVAL_MISSIONS = ("hold", "patrol", "strike force", "convoy raiding", "convoy escort",
                  "mine laying", "mine sweeping", "training", "reserve fleet",
                  "naval invasion support")
#: Air missions over a sea region that look for ships (and so would show a player an enemy fleet).
SEARCHING = frozenset({"naval strike", "port strike", "recon", "naval patrol", "mine laying",
                       "mine sweeping", "naval kamikaze"})
PLANES = {"fighter": "fighter", "cv_fighter": "carrier fighter", "heavy_fighter": "heavy fighter",
          "cas": "CAS", "cv_cas": "carrier CAS", "tac_bomber": "tactical bomber",
          "strat_bomber": "strategic bomber", "nav_bomber": "naval bomber",
          "cv_nav_bomber": "carrier naval bomber", "scout_plane": "recon",
          "transport_plane": "transport", "interceptor": "interceptor",
          "maritime_patrol_plane": "maritime patrol", "suicide": "kamikaze"}
#: What airsup.estimate counts as a fighter (it compares the save's type names, pretty-printed).
_AIRSUP_TYPE = {"fighter": "fighter", "heavy_fighter": "heavy fighter", "interceptor": "interceptor",
                "cv_fighter": "cv fighter"}

MAX_CHARS = 14000


def air_mission(mask: int) -> str:
    """The missions a wing's ``mission.type`` names ('idle' for 0; several joined with ' + ', as a
    wing can hold CAS and logistics strike at once: 514 on a 1939 save)."""
    if mask <= 0:
        return "idle"
    names = [name for bit, name in enumerate(AIR_MISSIONS) if mask & (1 << bit)]
    return " + ".join(names) if names else f"mission {mask}"


def _flies(mission: str, wanted) -> bool:
    """Whether a wing's mission label holds one of ``wanted``."""
    return any(part in wanted for part in mission.split(" + "))


def _number(key: str) -> int | None:
    """A region id typed as ASCII digits; anything else (also '²', which isdigit() accepts) None."""
    return int(key) if re.fullmatch(r"[0-9]+", key) else None


def naval_mission(value: int) -> str:
    return NAVAL_MISSIONS[value] if 0 <= value < len(NAVAL_MISSIONS) else f"mission {value}"


# --- reading the save ---------------------------------------------------------------------------


def _int(value, default: int = 0) -> int:
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return default


def _num(value) -> float:
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return 0.0


def _ref(value) -> int:
    """``{ id=5 type=65 }``, ``{ { id=5 ... } }`` or ``5`` -> 5."""
    if isinstance(value, list):
        value = value[0] if value else None
    if isinstance(value, dict):
        if "id" in value:
            return _int(value.get("id"))
        items = value.get("_items") or []
        return _ref(items[0]) if items else 0
    return _int(value)


def _block_at(text: str, key: str) -> str | None:
    match = re.search(rf"(?m)^{key}=\{{", text)
    if not match:
        return None
    open_at = match.end() - 1
    return text[open_at:sg.matching_brace(text, open_at)]


def read_air(text: str) -> tuple[dict[str, list[dict]], dict[int, int]]:
    """Every country's wings (``{tag: [wing]}``) and air base id -> state, from ``strategic_air``."""
    body = _block_at(text, "strategic_air")
    if body is None:
        return {}, {}
    parsed = sg.parse_clausewitz(body[1:-1])
    bases = {}
    for base in sg._as_list(parsed.get("air_base")):
        if isinstance(base, dict) and base.get("state"):
            bases[_ref(base.get("id"))] = _int(base.get("state"))
    out: dict[str, list[dict]] = {}
    for tag, block in parsed.items():
        if not re.fullmatch(r"[A-Z][A-Z0-9]{2}", tag) or not isinstance(block, dict):
            continue
        rows = out.setdefault(tag, [])
        for pool in sg._as_list(block.get("air_wing_pool")):
            if not isinstance(pool, dict):
                continue
            kind = str(pool.get("definition") or "?")
            base = _ref(pool.get("air_base"))
            for wing in sg._as_list(pool.get("air_wings")):
                if not isinstance(wing, dict):
                    continue
                mission = wing.get("mission") if isinstance(wing.get("mission"), dict) else {}
                mask = _int(mission.get("type"))
                name = air_mission(mask)
                if mission.get("executing_mission"):
                    raw = str(mission["executing_mission"])
                    name = EXECUTING.get(raw, raw.replace("_", " "))
                rows.append({
                    "wing": str(wing.get("name") or "?"), "kind": kind,
                    "type": PLANES.get(kind, kind.replace("_", " ")),
                    "planes": _int(wing.get("count")), "base": base, "state": bases.get(base),
                    "mission": name, "active": mission.get("active") == "yes",
                    "region": (_int(mission.get("strategic_region")) or None) if mask else None,
                    "efficiency": round(_num(mission.get("effectiveness")) * 100) if mask else None,
                    "experience": round(_num(wing.get("experience")), 1)})
    return out, bases


def read_admirals(text: str) -> dict[int, str]:
    """Naval headquarters id -> its admiral's name (``navy_leader`` blocks of the characters)."""
    out: dict[int, str] = {}
    for match in re.finditer(r"(?m)^[ \t]*navy_leader=\{", text):
        open_at = match.end() - 1
        body = text[open_at:sg.matching_brace(text, open_at)]
        hq = re.search(r"naval_headquarter=\{\s*id=(\d+)", body)
        name = re.search(r'\bname=(?:"([^"]*)"|([^\s}]+))', body)
        if hq and name:
            out[int(hq.group(1))] = _person(name.group(1) or name.group(2) or "")
    return out


def _person(token: str) -> str:
    """``ENG_henry_harwood`` -> ``Henry Harwood``; a written name stays as it is."""
    if " " in token or "_" not in token:
        return token.strip() or "?"
    text = re.sub(r"^[A-Z][A-Z0-9]{2}_", "", token).replace("_", " ").strip()
    return text.title() or "?"


def read_fleets(text: str) -> list[dict]:
    """Every country's task forces, with the fleet each belongs to."""
    out: list[dict] = []
    pos = 0
    pattern = re.compile(r"(?m)^[ \t]*fleet=\{")
    while True:
        match = pattern.search(text, pos)
        if not match:
            break
        open_at = match.end() - 1
        end = sg.matching_brace(text, open_at)
        pos = end
        body = text[open_at:end]
        if "task_force=" not in body:
            continue
        fleet = sg.parse_clausewitz(body[1:-1])
        for tf in sg._as_list(fleet.get("task_force")):
            if not isinstance(tf, dict):
                continue
            ships: dict[str, int] = {}
            org = strength = 0.0
            for ship in sg._as_list(tf.get("ship")):
                if isinstance(ship, dict):
                    kind = str(ship.get("definition") or "?")
                    ships[kind] = ships.get(kind, 0) + 1
                    org += _num(ship.get("organisation"))
                    strength += _num(ship.get("strength"))
            count = sum(ships.values())
            mission = tf.get("mission") if isinstance(tf.get("mission"), dict) else {}
            regions = mission.get("accessible_regions")
            regions = [_int(r) for r in (regions.get("_items", []) if isinstance(regions, dict) else [])]
            combat = str(tf.get("last_combat_date") or "1.1.1.1")
            out.append({
                "tag": str(tf.get("logical_country") or "?"), "fleet": str(fleet.get("name") or "?"),
                "name": str(tf.get("name") or "?"), "ships": ships, "count": count,
                "location": _int(tf.get("location")), "home_base": _int(fleet.get("home_base")) or None,
                "mission": naval_mission(_int(mission.get("mission"))),
                "mission_regions": [r for r in regions if r],
                "hq": _ref(tf.get("naval_headquarter")),
                "org": round(org / count, 1) if count else None,
                "strength": round(strength / count, 1) if count else None,
                "last_combat": None if combat.startswith("1.1.1") else combat})
    return out


# --- the map: provinces to strategic regions, names -------------------------------------------

_MAPS: dict[int, tuple[dict[int, int], dict[int, str], set[int]]] = {}


def region_map(index) -> tuple[dict[int, int], dict[int, str], set[int]]:
    """(province -> strategic region, region -> name, sea region ids) of the playset."""
    if index is None or not hasattr(index, "playset"):
        return {}, {}, set()
    key = id(index)
    if key not in _MAPS:
        try:
            from .airsup import region_names
            from .regions import read_regions

            regions = read_regions(index.playset)
            provinces = {p: rid for rid, r in regions.items() for p in r.provinces}
            _MAPS[key] = (provinces, region_names(index), {rid for rid, r in regions.items() if r.sea})
        except Exception:  # noqa: BLE001 - no map files: region numbers only
            _MAPS[key] = ({}, {}, set())
    return _MAPS[key]


# --- the views ----------------------------------------------------------------------------------

_CACHE: dict[tuple, dict] = {}


def _read(ctx) -> dict:
    """The parsed air and navy of the newest save, kept while the file is unchanged."""
    path = getattr(ctx, "save_path", None)
    key: tuple = ("text", id(ctx))
    if path is not None:
        try:
            stat = Path(path).stat()
            key = (str(path), stat.st_size, stat.st_mtime)
        except OSError:
            pass
    if key not in _CACHE:
        text = ctx.text()
        air, bases = read_air(text)
        _CACHE.clear()
        _CACHE[key] = {"air": air, "bases": bases, "fleets": read_fleets(text),
                       "admirals": read_admirals(text)}
    return _CACHE[key]


def sides(world, me: str) -> tuple[set[str], set[str]]:
    """(friends, enemies) of ``me`` from the public world: faction partners and wars."""
    friends: set[str] = set()
    foes: set[str] = set()
    if world is None:
        return friends, foes
    for _name, _ideology, members in getattr(world, "factions", []) or []:
        if me in members:
            friends |= set(members)
    for (kind, first, second) in (getattr(world, "relations", {}) or {}):
        if kind == "war_relation" and me in (first, second):
            foes.add(second if first == me else first)
    friends.discard(me)
    return friends - foes, foes


def _region(rid, names: dict[int, str]) -> str:
    return f"{names.get(rid) or 'region'} ({rid})" if rid else "?"


def _wing_line(w: dict) -> str:
    state = "" if w["active"] or w["mission"] == "idle" else ", not flying now"
    eff = f", {w['efficiency']}% efficiency" if w.get("efficiency") is not None and w["active"] else ""
    return (f"{w['wing']}: {w['planes']} {w['type']}, {w['mission']}{state}{eff}, "
            f"base state {w['state'] or '?'}, xp {w['experience']:g}")


def _fit(out: dict, key: str) -> dict:
    """Trim a list in ``out`` until the view fits the prompt budget."""
    import json

    while len(json.dumps(out)) > MAX_CHARS and out.get(key):
        out[key].pop()
        out["truncated"] = f"more {key} left out: open one with id"
    return out


@hooks.view("air_missions", "your air wings by region with mission, size, plane type, and the air "
            "map's colour where you fly; id=region id or wing name for the detail")
def air_view(ctx, ident: str | None) -> dict:
    from . import airsup

    data = _read(ctx)
    me = (ctx.tag or "").upper()
    mine = data["air"].get(me, [])
    _prov, names, _sea = region_map(ctx.index)
    friends, foes = sides(ctx.world, me)
    for_airsup = {tag: [{**w, "type": _AIRSUP_TYPE.get(w["kind"], w["type"]),
                         "mission": ("idle" if not w["active"] else "air_superiority" if _flies(
                             w["mission"], ("air superiority", "interception")) else "flying")}
                        for w in rows] for tag, rows in data["air"].items()}
    colour = {r: airsup.band(s) for r, s in airsup.estimate(for_airsup, me, friends, foes)}
    out: dict = {"view": "air_missions", "country": me}
    if not mine:
        return {**out, "note": "no air wings in the last save"}
    if ident:
        key = str(ident).strip()
        rid = _number(key)
        rows = ([w for w in mine if w["region"] == rid] if rid is not None
                else [w for w in mine if key.lower() in w["wing"].lower()])
        if not rows:
            return {**out, "error": f"no wing of yours flies in region {key} or is named like it"}
        if rid is not None:
            out["region"] = _region(rid, names)
            out["air"] = colour.get(rid, "no active mission of yours here, so no colour shown")
        out["wings"] = [_wing_line(w) for w in rows]
        return _fit(out, "wings")
    by_region: dict = {}
    idle: dict[str, int] = {}
    for w in mine:
        if w["mission"] == "idle" or not w["region"]:
            idle[w["type"]] = idle.get(w["type"], 0) + w["planes"]
            continue
        group = by_region.setdefault(w["region"], {})
        label = f"{w['type']} {w['mission']}" + ("" if w["active"] else " (not flying)")
        group[label] = group.get(label, 0) + w["planes"]
    regions = []
    for rid, group in sorted(by_region.items(), key=lambda kv: -sum(kv[1].values())):
        regions.append(f"{_region(rid, names)}: " + ", ".join(f"{n} {label}" for label, n in group.items())
                       + f"; air: {colour.get(rid, 'not shown (no active mission here)')}")
    out["regions"] = regions
    out["idle_planes"] = idle
    out["totals"] = {"wings": len(mine), "planes": sum(w["planes"] for w in mine)}
    out["note"] = ("air colour is an estimate from fighters on superiority/interception, yours and "
                   "your faction's against your enemies'; the enemy's plane count is not shown")
    return _fit(out, "regions")


def _ships(ships: dict[str, int]) -> str:
    return ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(ships.items(), key=lambda kv: -kv[1]))


def _where(tf: dict, provinces: dict[int, int], names: dict[int, str]) -> str:
    rid = provinces.get(tf["location"])
    return _region(rid, names) if rid else f"province {tf['location']}"


@hooks.view("task_forces", "your fleets and task forces with ships, mission, region, admiral; enemy "
            "task forces where your ships or search planes are; id=task force name or region id")
def navy_view(ctx, ident: str | None) -> dict:
    data = _read(ctx)
    me = (ctx.tag or "").upper()
    provinces, names, sea = region_map(ctx.index)
    _friends, foes = sides(ctx.world, me)
    mine = [tf for tf in data["fleets"] if tf["tag"] == me]
    out: dict = {"view": "task_forces", "country": me}
    present = {provinces.get(tf["location"]) for tf in mine} - {None}
    for tag, rows in data["air"].items():
        if tag == me:
            present |= {w["region"] for w in rows if w["active"] and _flies(w["mission"], SEARCHING)}
    spotted = []
    for tf in data["fleets"]:
        if tf["tag"] not in foes or not tf["count"]:
            continue
        rid = provinces.get(tf["location"])
        subs_only = set(tf["ships"]) <= {"submarine"}
        if rid in present and (not subs_only or tf["last_combat"]):
            spotted.append({"tag": tf["tag"], "region": _region(rid, names), "ships": _ships(tf["ships"])})

    def line(tf: dict) -> str:
        admiral = data["admirals"].get(tf["hq"])
        regions = (" in " + ", ".join(_region(r, names) for r in tf["mission_regions"][:4])
                   if tf["mission_regions"] else "")
        return (f"{tf['fleet']} / {tf['name']}: {_ships(tf['ships']) or 'no ships'}; "
                f"{tf['mission']}{regions}; at {_where(tf, provinces, names)}"
                + (f"; admiral {admiral}" if admiral else "")
                + (f"; org {tf['org']:g}" if tf["org"] is not None else "")
                + (f"; last combat {tf['last_combat']}" if tf["last_combat"] else ""))

    if ident:
        key = str(ident).strip()
        rid = _number(key)
        if rid is not None:
            out["region"] = _region(rid, names) + (" (sea)" if rid in sea else "")
            out["task_forces"] = [line(tf) for tf in mine
                                  if provinces.get(tf["location"]) == rid or rid in tf["mission_regions"]]
            out["enemy_spotted"] = [s for s in spotted if s["region"].endswith(f"({rid})")]
        else:
            rows = [tf for tf in mine if key.lower() in (tf["name"] + " " + tf["fleet"]).lower()]
            if not rows:
                return {**out, "error": f"no task force or fleet of yours named like {key!r}"}
            out["task_forces"] = [line(tf) + f"; home base province {tf['home_base']}; "
                                  f"avg strength {tf['strength']}" for tf in rows]
        return _fit(out, "task_forces")
    if not mine:
        out["note"] = "no ships in the last save"
    out["task_forces"] = [line(tf) for tf in sorted(mine, key=lambda t: -t["count"])]
    out["enemy_spotted"] = spotted[:30]
    out["note_enemy"] = ("enemy task forces only in regions where your ships are or your planes search "
                         "the sea; submarines only in combat")
    return _fit(out, "task_forces")


# --- the orders ---------------------------------------------------------------------------------

#: Order name -> (ai_strategy type, needs an id, level -> value). Values are the game's own.
NAVAL_THRESHOLD_IDS = {
    "patrol": "MISSION_PATROL", "convoy_escort": "MISSION_CONVOY_ESCORT",
    "strike_force": "MISSION_STRIKE_FORCE", "convoy_raiding": "MISSION_CONVOY_RAIDING",
    "mines_planting": "MISSION_MINES_PLANTING", "mines_sweeping": "MISSION_MINES_SWEEPING",
    "naval_invasion_support": "MISSION_NAVAL_INVASION_SUPPORT"}
#: The threshold is ADDED to: lower means more regions get the mission (ENG -100, JAP +150).
THRESHOLD = {"more": -100, "less": 150}
INVASION_FOCUS = {"more": 30, "much_more": 400}
INVASION_REGION = {"more": 200, "less": -100}
SEA_CONTROL = {"more": 30}
LEVEL = {"type": "string", "description": "more | less | clear (clear: back to the game's own)"}


def _level(*values: str) -> dict:
    """The level field of one order: only the values its compile accepts."""
    return {"type": "string", "enum": [*values, "clear"],
            "description": " | ".join(values) + " | clear (clear: back to the game's own)"}
FILE = "common/ai_strategy/llmb_{tag}_air_navy.txt"


def flag(tag: str, kind: str, ident: str, level: str) -> str:
    return f"llmb_{tag.upper()}_an_{kind}_{ident.lower()}_{level}"


def _levels(name: str, args: dict, allowed) -> str:
    level = str(args.get("level") or "").lower()
    if level != "clear" and level not in allowed:
        raise hooks.OrderError(f"{name}: level is one of {', '.join([*allowed, 'clear'])}, not {level!r}")
    return level


def _effect(tag: str, kind: str, ident: str, levels, level: str) -> list[str]:
    body = [f"clr_country_flag = {flag(tag, kind, ident, lv)}" for lv in levels]
    if level != "clear":
        body.append(f"set_country_flag = {flag(tag, kind, ident, level)}")
    return [" ".join(body)]


def strategy(name: str, args: dict, index) -> tuple[str, str, dict[str, int], str, str]:
    """(kind, id, levels, level, ai_strategy text without value) for one order; refuses bad args."""
    if name == "naval_mission_priority":
        mission = str(args.get("mission") or "").lower()
        if mission not in NAVAL_THRESHOLD_IDS:
            raise hooks.OrderError(f"mission is one of {', '.join(NAVAL_THRESHOLD_IDS)}, not {mission!r}")
        level = _levels(name, args, THRESHOLD)
        return ("mission", mission, THRESHOLD, level,
                f"type = naval_mission_threshold id = {NAVAL_THRESHOLD_IDS[mission]}")
    if name == "naval_invasion_priority":
        region = args.get("region")
        if region in (None, ""):
            if str(args.get("level") or "").lower() == "less":
                raise hooks.OrderError("there is no documented way to make the AI want fewer naval "
                                       "invasions overall; name a sea region to keep its invasions out")
            return ("invfocus", "all", INVASION_FOCUS, _levels(name, args, INVASION_FOCUS),
                    "type = naval_invasion_focus")
        rid = str(region).strip()
        if _number(rid) is None:
            raise hooks.OrderError(f"region {region!r} is not a strategic region id (a number)")
        _prov, _names, sea = region_map(index)
        if sea and int(rid) not in sea:
            raise hooks.OrderError(f"region {rid} is not a sea region")
        return ("invregion", rid, INVASION_REGION, _levels(name, args, INVASION_REGION),
                f"type = naval_invasion_support_priority id = {rid}")
    if name == "invasion_sea_control":
        return ("invsea", "all", SEA_CONTROL, _levels(name, args, SEA_CONTROL),
                "type = naval_invasion_dominance_weight")
    raise hooks.OrderError(f"{name} is not an air/navy order")


def _compile(name: str):
    def fn(args: dict, tag: str, index) -> list[str]:
        kind, ident, levels, level, _text = strategy(name, args, index)
        return _effect(tag, kind, ident, levels, level)
    return fn


hooks.order("naval_mission_priority",
            "How readily your navy takes a mission (patrol, convoy_escort, strike_force, "
            "convoy_raiding, mines_planting, mines_sweeping, naval_invasion_support): more = more "
            "sea regions get it, less = fewer (the game's naval_mission_threshold); clear undoes it.",
            {"type": "object",
             "properties": {"mission": {"type": "string", "enum": list(NAVAL_THRESHOLD_IDS)},
                            "level": _level(*THRESHOLD)},
             "required": ["mission", "level"]})(_compile("naval_mission_priority"))
hooks.order("naval_invasion_priority",
            "How much your navy wants naval invasions (no region: more | much_more | clear), or how "
            "much it supports invasions through one sea region (region id: more | less | clear).",
            {"type": "object", "properties": {"level": _level("more", "much_more", "less"),
                                "region": {"type": ["string", "integer"],
                                           "description": "A sea region id (less needs one)."}},
             "required": ["level"]})(_compile("naval_invasion_priority"))
hooks.order("invasion_sea_control",
            "More of your navy fights for control of the sea regions your invasions cross "
            "(level more | clear).",
            {"type": "object", "properties": {"level": _level(*SEA_CONTROL)}, "required": ["level"]}
            )(_compile("invasion_sea_control"))


@hooks.order("air_mission",
             "Choosing a wing's mission by type (CAS, bombing, naval strike, recon...) cannot be "
             "done without the console: always refused, with the nearest order that works.",
             {"type": "object", "properties": {"mission": {"type": "string"},
                                               "region": {"type": "string"}},
              "required": ["mission"]})
def air_mission_order(args: dict, tag: str, index) -> list[str]:
    mission = str(args.get("mission") or "").lower().replace(" ", "_")
    if mission in ("air_superiority", "interception"):
        raise hooks.OrderError("use set_region_order {region, order: air_superiority} (or steer_air "
                               "importance): the game's AI then sends its fighters there")
    raise hooks.OrderError("no effect assigns an air mission and the game's AI has no strategy that "
                           "picks one by type (only strategic_air_importance, per region); use "
                           "set_region_order air_superiority for the region, steer_production units "
                           "for the plane mix, and the AI flies the missions its planes suit")


ORDER_NAMES = ("naval_mission_priority", "naval_invasion_priority", "invasion_sea_control")


@hooks.mod_files
def strategy_file(index, tag: str, plan: dict, refused: list) -> dict[str, str]:
    """One ai_strategy block per (order, id, level) the plan uses, on while the flag is set."""
    tag = tag.upper()
    blocks: dict[str, str] = {}
    for rule in (plan or {}).get("rules") or []:
        for action in (rule or {}).get("do") or []:
            if not isinstance(action, dict) or action.get("name") not in ORDER_NAMES:
                continue
            try:
                kind, ident, levels, level, text = strategy(action["name"], dict(
                    action.get("arguments") or {}), index)
            except ValueError:  # OrderError, or a bad value: the compiler named it already
                continue
            if level == "clear":
                continue
            name = flag(tag, kind, ident, level)
            blocks[name] = "\n".join([
                f"{name} = {{",
                f"\tenable = {{ tag = {tag} has_country_flag = {name} }}",
                "\tabort_when_not_enabled = yes",
                f"\tai_strategy = {{ {text} value = {levels[level]} }}",
                "}", ""])
    if not blocks:
        return {}
    head = ("# WRITTEN by hoi4-harness (src/hoi4_harness/air_navy.py) for " + tag + ": naval "
            "steering of the baked plan.\n# Each block is on while the country carries its flag "
            "(set by the plan's order). Do not edit by hand.\n\n")
    return {FILE.format(tag=tag): head + "\n".join(blocks[k] for k in sorted(blocks))}
