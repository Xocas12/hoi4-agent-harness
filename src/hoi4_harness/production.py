"""The construction and production screens, and construction priorities the game's AI follows.

Views (what the country's player sees on those screens, from the newest text save):

* ``construction``: the construction queue (building, where, progress, civilian factories on it,
  levels), factory counts, and every state the country owns or controls with its buildings and
  free shared building slots; ``id=<state id>`` for one state in full (its province buildings,
  resources, what is queued there). Resources: produced, imported, exported.
* ``production``: the production lines (design, factories, efficiency, output, priority, the MIO
  assigned, resource shortfalls), licences held and given, and the equipment stockpile;
  ``id=<line id>`` for one line in full.

Orders (both steer the AI, which runs the country's construction and pays for it the way a
player does, with civilian factories over time; nothing is built by script):

* ``construction_target``: ``ai_strategy`` ``building_target``, "build until the country has at
  least N of this building";
* ``construction_level_target``: ``ai_strategy`` ``building_level_target``, "build this building
  in this state (or province) up to level N", queued before the AI's other construction.
* ``production_target``: ``ai_strategy`` ``equipment_production_min_factories_archetype``, "keep
  at least N factories producing this equipment family" (#342). It is how a plan sets its
  production: the AI that runs the country assigns the factories itself and keeps them there.
  A line opened by script (``add_production_line``) is the AI's to keep or not, and in the runs
  measured with ``scripts/contested_report.py`` it removed them within days (CHI 1939: both lines,
  after 8 days and after 1 day).

Each target is a block in ``common/ai_strategy/llmb_<TAG>_production.txt``, enabled while a
country variable equals the target's value (``check_variable`` with ``compare = equals``, the
long form of common/characters/AST.txt; ETH.txt gates strategies on ``check_variable``); the
order sets the variable, so a later order for the same building replaces the earlier target
(only one block of a building is ever on: the game ADDS the values of active strategies with the
same building and target), and ``clear`` sets it to 0. Strategy types and fields are from
``common/ai_strategy/_documentation.md`` (1.20) and its uses in ENG.txt and BUL.txt.

Not done, and why: queuing a building directly is ``queue_construction`` (the console planner,
already an order); reordering or cancelling the queue and editing a production line's factories
have no effect at all (mouse only); ``build_railway`` builds instantly (no civilian-factory time),
so it is not used.
"""

from __future__ import annotations

import re

from . import hooks, steering
from . import industry_files as files
from . import industry_save as save

_ID = re.compile(r"^[A-Za-z0-9_]+$")
MAX_STATES = 45
MAX_STOCK = 40
MAX_QUEUE = 30
MAX_LINES = 40
FACTORIES = ("industrial_complex", "arms_factory", "dockyard")


def _industry(ctx):
    industry = save.from_context(ctx)
    if industry is None:
        raise LookupError("no text save has been read yet (the game autosaves monthly; "
                          "set save_as_binary=no)")
    if industry.production is None:
        raise LookupError(f"{ctx.tag} is not in the last save")
    return industry


def _levels(state) -> dict[str, int]:
    return {k: int(save.num(save.get(v, "level"))) for k, v in save.get(state, "buildings") or []
            if k and isinstance(v, list)}


def _slot_factor(ctx, industry) -> float:
    ideas: dict[str, str] = {}
    country = getattr(ctx.world, "countries", {}).get(ctx.tag.upper()) if ctx.world else None
    if country is not None and ctx.index is not None:
        try:
            from .spirits import Spirits

            spirits = getattr(ctx.index, "_llmb_spirits", None) or Spirits(ctx.index)
            try:
                ctx.index._llmb_spirits = spirits
            except AttributeError:
                pass
            ideas = {i: spirits.ideas[i].effects for i in country.ideas if i in spirits.ideas}
        except Exception:  # noqa: BLE001 - the slots stand without the spirits' share
            ideas = {}
    return files.slot_factor(ctx.index, industry.technologies, ideas)


def _state_name(index, ident: str) -> str:
    states = getattr(index, "states", None) or {}
    info = states.get(str(ident))
    return f"{ident} {info.name}" if info is not None and info.name else str(ident)


def _province_state(index, province: str) -> str | None:
    for state in (getattr(index, "states", None) or {}).values():
        if province in state.provinces:
            return state.id
    return None


def _queue(ctx, industry, buildings) -> list[dict]:
    lines = save.get(industry.production, "general_lines") or []
    out = []
    for n, (_k, item) in enumerate([(k, v) for k, v in lines if k == "building"], 1):
        what = save.get(item, "building") or []
        kind = str(save.get(what, "template", "?"))
        where = str(save.get(what, "location", "?"))
        info = buildings.get(kind)
        if info is not None and info.provincial:
            state = _province_state(ctx.index, where)
            place = f"province {where}" + (f" in {_state_name(ctx.index, state)}" if state else "")
        else:
            place = _state_name(ctx.index, where)
        done, cost = save.num(save.get(item, "produced")), save.num(save.get(item, "cost"))
        entry = {"n": n, "building": kind, "where": place,
                 "progress": f"{done:.0f}/{cost:.0f} ({100 * done / cost:.0f}%)" if cost else "?",
                 "civilian_factories": int(save.num(save.get(item, "active_factories"))),
                 "levels": int(save.num(save.get(item, "amount"), 1))}
        speed = save.num(save.get(item, "speed"))
        if speed and cost:
            entry["days_left"] = round(max(cost - done, 0) / speed)
        out.append(entry)
    return out


def _state_line(ident, state, index, buildings, cats, factor, tag) -> tuple[int, str, dict]:
    levels = _levels(state)
    category = str(save.get(state, "state_category", "?"))
    extra = int(save.num(save.get(state, "extra_shared_slots")))
    total = files.shared_slots(cats.get(category, 0), factor, extra)
    used = sum(v for k, v in levels.items() if buildings.get(k) and buildings[k].shares_slots)
    owner = str(save.get(state, "owner", ""))
    controller = str(save.get(state, "controller", "") or owner)
    held = "" if owner == controller == tag else (f", occupied by {controller}" if owner == tag
                                                  else f", owned by {owner}, you control it")
    short = {"industrial_complex": "civ", "arms_factory": "mil", "dockyard": "dock",
             "infrastructure": "infra", "air_base": "air"}
    parts = [f"{short.get(k, k)} {v}" for k, v in sorted(levels.items(), key=lambda kv: kv[0]) if v]
    free = total - used
    line = (f"{_state_name(index, ident)} ({category}{held}): " + (", ".join(parts) or "no buildings")
            + f"; shared slots {used}/{total}, free {free}")
    return free, line, {"category": category, "extra": extra, "total": total, "used": used,
                        "owner": owner, "controller": controller, "levels": levels}


@hooks.view("construction", "your construction queue, factories, each state's buildings and free "
                            "building slots, resources; id=<state id> for one state in full")
def construction_view(ctx, ident):
    try:
        industry = _industry(ctx)
    except LookupError as exc:
        return {"error": str(exc)}
    index = ctx.index
    buildings, cats = files.buildings(index), files.categories(index)
    factor = _slot_factor(ctx, industry)
    tag = ctx.tag.upper()
    queue = _queue(ctx, industry, buildings)
    if ident:
        key = str(ident).strip()
        if key not in industry.states:
            return {"error": f"state {key} is not owned or controlled by {tag} in the last save"}
        state = industry.states[key]
        _free, line, facts = _state_line(key, state, index, buildings, cats, factor, tag)
        info = (getattr(index, "states", None) or {}).get(key)
        provinces = {}
        for prov in sorted(info.provinces if info else (), key=lambda p: int(p) if p.isdigit() else 0):
            have = industry.province_buildings.get(prov)
            if have:
                provinces[prov] = {k: v for k, v in have.items() if v}
        caps = {k: buildings[k].state_max for k in facts["levels"] if k in buildings}
        here = [q for q in queue if q["where"].startswith(f"{key} ") or q["where"] == key
                or f" in {key} " in q["where"] + " "]
        return {"view": "construction", "state": _state_name(index, key), "summary": line,
                "owner": facts["owner"], "controller": facts["controller"],
                "category": facts["category"],
                "shared_slots": {"total": facts["total"], "used": facts["used"],
                                 "free": facts["total"] - facts["used"],
                                 "from": f"{cats.get(facts['category'], 0)} for a "
                                         f"{facts['category']}, x{1 + factor:g} building-slot "
                                         f"factor, +{facts['extra']} extra"},
                "buildings": {k: f"{v}/{caps.get(k) or '?'}" for k, v in facts["levels"].items()},
                "province_buildings": provinces,
                "resources": industry.state_resources.get(key, {}),
                "queued_here": here}
    states = []
    totals = dict.fromkeys(FACTORIES, 0)
    for sid, state in industry.states.items():
        free, line, facts = _state_line(sid, state, index, buildings, cats, factor, tag)
        if facts["controller"] == tag:
            for k in FACTORIES:
                totals[k] += facts["levels"].get(k, 0)
        states.append((free, sum(facts["levels"].get(k, 0) for k in FACTORIES), line))
    states.sort(key=lambda s: (-s[0], -s[1]))
    on_queue = sum(q["civilian_factories"] for q in queue)
    out = {"view": "construction", "date": industry.date,
           "factories_in_states_you_control": {"civilian": totals["industrial_complex"],
                                               "military": totals["arms_factory"],
                                               "dockyards": totals["dockyard"]},
           "civilian_factories_on_construction": on_queue,
           "queue": queue[:MAX_QUEUE],
           "free_shared_slots": sum(max(s[0], 0) for s in states),
           "states": [s[2] for s in states[:MAX_STATES]],
           "resources": {"produced": industry.produced, "imported": industry.imported,
                         "exported": industry.exported},
           "notes": ["shared slots are the state category's, times the building-slot factor of "
                     f"your technologies and spirits (x{1 + factor:g}), plus the state's extra "
                     "slots; other modifiers (occupation, a decision's) are not counted",
                     "civilian factories on consumer goods and trade are not in the save"]}
    if len(states) > MAX_STATES:
        out["states_not_shown"] = len(states) - MAX_STATES
    if len(queue) > MAX_QUEUE:
        out["queue_not_shown"] = (f"{len(queue) - MAX_QUEUE} more constructions; id=<state id> "
                                  "lists what is queued in one state")
    return out


def _mio_names(production) -> dict[str, str]:
    return {save.ref(save.get(body, "id")) or "": token
            for token, body in save.get(production, "industrial_organisations") or []
            if token and isinstance(body, list)}


def _line(industry, kind: str, body, mios: dict[str, str], full: bool = False) -> dict:
    factories = int(save.num(save.get(body, "active_factories")))
    effs = [save.num(v) for v in save.bare(save.get(body, "factory_efficiencies"))]
    used = effs[:factories] if factories else []
    speed, cost = save.num(save.get(body, "speed")), save.num(save.get(body, "cost"))
    out = {"id": save.ref(save.get(body, "id")), "kind": kind,
           "equipment": industry.design(save.ref(save.get(body, "equipment_variant_index"))),
           "factories": f"{factories}/{int(save.num(save.get(body, 'requested_factories')))}",
           "efficiency": f"{sum(used) / len(used):.0f}%" if used else "-",
           "output": (f"{speed:.1f} IC/day, about {speed / cost:.2f} a day" if cost and speed
                      else "nothing yet"),
           "priority": int(save.num(save.get(body, "priority")))}
    amount = save.num(save.get(body, "amount"), -1)
    if amount > 0:
        out["ordered"] = int(amount)
    mio = save.ref(save.get(body, "industrial_manufacturer"))
    if mio:
        out["mio"] = mios.get(mio, f"#{mio}")
    short = {str(save.get(r, "resource")): save.num(save.get(r, "need"))
             for _k, r in save.get(body, "resources") or [] if save.get(r, "resource")}
    if any(short.values()):
        out["resource_shortfall"] = {k: v for k, v in short.items() if v}
    if full:
        out["resources_used"] = {str(save.get(r, "resource")): save.num(save.get(r, "amount"))
                                 for _k, r in save.get(body, "resources") or []
                                 if save.get(r, "resource")}
        out["factory_efficiencies"] = [round(e, 1) for e in used]
        out["unit_cost_ic"] = cost
        out["progress_on_current_unit_ic"] = save.num(save.get(body, "produced"))
    return out


@hooks.view("production", "your production lines (design, factories, efficiency, output, MIO), "
                          "licences held and given, equipment stockpile; id=<line id> for one line")
def production_view(ctx, ident):
    try:
        industry = _industry(ctx)
    except LookupError as exc:
        return {"error": str(exc)}
    production = industry.production
    mios = _mio_names(production)
    named = files.names(ctx.index, set(mios.values()))
    mios = {i: f"{named[t]} ({t})" if t in named else t for i, t in mios.items()}
    lines = [(k, v) for k, v in production if k in ("military_lines", "naval_lines")]
    if ident:
        for kind, body in lines:
            if save.ref(save.get(body, "id")) == str(ident).strip():
                return {"view": "production",
                        **_line(industry, kind.split("_")[0], body, mios, full=True)}
        return {"error": f"no production line {ident} (line ids are in the production view)"}
    held = []
    for licence in save.every(save.get(production, "production_licenses"), "owned_license"):
        held.append({"from": str(save.get(licence, "giver", "?")),
                     "equipment": [industry.design(save.ref(e))
                                   for e in save.every(licence, "equipment")]})
    given = [{"to": holder, "equipment": [industry.design(d) for d in designs]}
             for holder, designs in industry.licences_given]
    stock: dict[str, int] = {}
    for _k, e in save.get(production, "equipments") or []:
        if isinstance(e, list) and save.get(e, "id") is not None:
            name = industry.design(save.ref(save.get(e, "id")))
            stock[name] = stock.get(name, 0) + int(save.num(save.get(e, "amount")))
    ranked = sorted(stock.items(), key=lambda kv: -kv[1])
    out = {"view": "production", "date": industry.date,
           "lines": [_line(industry, k.split("_")[0], v, mios) for k, v in lines[:MAX_LINES]],
           "licences_held": held, "licences_given": given,
           "stockpile": dict(ranked[:MAX_STOCK]),
           "notes": ["output is the line's IC a day (the save's speed) and that over one unit's "
                     "cost; efficiency is the average of the line's factories",
                     "the stockpile is what is in store, not what the army still needs (that is "
                     "not in the save)"]}
    if len(lines) > MAX_LINES:
        out["lines_not_shown"] = len(lines) - MAX_LINES
    if len(ranked) > MAX_STOCK:
        out["stockpile_not_shown"] = len(ranked) - MAX_STOCK
    return out


# --- orders -----------------------------------------------------------------------------------

def _building(args, index, provincial_ok: bool):
    ident = str(args.get("building") or "")
    known = files.buildings(index) if index is not None else {}
    if not _ID.match(ident) or (known and ident not in known):
        raise hooks.OrderError(f"there is no building {ident!r} (ids are those of common/buildings, "
                               "e.g. industrial_complex, arms_factory, dockyard, infrastructure)")
    info = known.get(ident)
    if info is not None and info.provincial and not provincial_ok:
        raise hooks.OrderError(f"{ident} is a province building: a country-wide count of it has no "
                               "strategy; use construction_level_target with a province")
    return ident, info


def _whole(value, low: int, high: int, what: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise hooks.OrderError(f"{what} is a whole number, got {value!r}") from None
    if not low <= number <= high:
        raise hooks.OrderError(f"{what} is from {low} to {high}")
    return number


def target_variable(building: str) -> str:
    return f"llmb_bt_{building}"


def level_variable(building: str, location: int) -> str:
    return f"llmb_blt_{building}_{location}"


@hooks.order("construction_target",
             "Have your construction aim for at least `count` of a building in the whole country "
             "(the AI building your country queues it ahead of its own picks, and pays for it in "
             "civilian-factory time as you would). A later order for the same building replaces "
             "it; clear: true drops it.",
             {"type": "object", "properties": {
                 "building": {"type": "string", "description": "e.g. industrial_complex, arms_factory, "
                                                               "dockyard, synthetic_refinery"},
                 "count": {"type": "integer", "minimum": 1, "maximum": 2000},
                 "clear": {"type": "boolean"}},
              "required": ["building"]})
def construction_target(args, tag, index):
    building, _info = _building(args, index, provincial_ok=False)
    if args.get("clear"):
        return [f"set_variable = {{ {target_variable(building)} = 0 }}"]
    count = _whole(args.get("count"), 1, 2000, "count")
    return [f"set_variable = {{ {target_variable(building)} = {count} }}"]


@hooks.order("construction_level_target",
             "Have your construction raise one building in one place to at least `level`: a state "
             "id for a state building (factories, infrastructure, air base, AA, radar, refinery), a "
             "province id for a province building (naval base, bunker, supply hub). The missing "
             "levels are queued ahead of other construction and built with civilian factories as "
             "usual. clear: true drops it.",
             {"type": "object", "properties": {
                 "building": {"type": "string"},
                 "location": {"type": "integer", "minimum": 1, "maximum": 200000,
                              "description": "state or province id"},
                 "level": {"type": "integer", "minimum": 1}, "clear": {"type": "boolean"}},
              "required": ["building", "location"]})
def construction_level_target(args, tag, index):
    building, info = _building(args, index, provincial_ok=True)
    location = _whole(args.get("location"), 1, 200000, "location")
    states = getattr(index, "states", None) or {}
    if info is not None and not info.provincial and states and str(location) not in states:
        raise hooks.OrderError(f"there is no state {location} ({building} is a state building: "
                               "location is a state id)")
    if info is not None and info.provincial and states and _province_state(index, str(location)) is None:
        raise hooks.OrderError(f"there is no province {location} in any state ({building} is a province "
                               "building: location is a province id)")
    variable = level_variable(building, location)
    if args.get("clear"):
        return [f"set_variable = {{ {variable} = 0 }}"]
    cap = (info.province_max if info.provincial else info.state_max) if info is not None else None
    level = _whole(args.get("level"), 1, cap or 50, "level" + (f" (at most {cap} for {building})"
                                                              if cap else ""))
    return [f"set_variable = {{ {variable} = {level} }}"]


MAX_FACTORIES = 300
#: Equipment ``type`` values of ships, planes and convoys. Across 1.20's common/ai_strategy,
#: equipment_production_min_factories_archetype is used only on land families, missiles and
#: transport_plane_equipment; ships, planes and convoys are steered by type
#: (equipment_production_min_factories id = convoy, 8 uses), which steer_production min_factories
#: compiles to. small_plane_airframe is the family of fighters, CAS and naval bombers alike.
SEA_AIR_TYPES = frozenset({
    "convoy", "screen_ship", "capital_ship", "submarine", "carrier", "support_ship",
    "fighter", "heavy_fighter", "interceptor", "cas", "tactical_bomber", "strategic_bomber",
    "naval_bomber", "scout_plane", "maritime_patrol_plane", "suicide"})


def production_variable(archetype: str) -> str:
    return f"llmb_pt_{archetype}"


def _family(args, index) -> str:
    """The equipment family (archetype) an equipment id or a family id names."""
    ident = str(args.get("equipment") or "").strip()
    lookup = getattr(index, "equipment_archetype", None)
    if not _ID.match(ident):
        raise hooks.OrderError(f"{ident!r} is not an equipment id (e.g. infantry_equipment_1, "
                               "medium_tank_chassis_2, or a family such as artillery_equipment)")
    if lookup is None:
        raise hooks.OrderError("production_target needs the playset's equipment files to find the "
                               "equipment's family, and none were read")
    family = lookup(ident)
    if not family or not _ID.match(family):
        raise hooks.OrderError(f"there is no equipment {ident!r} in this playset (ids are those of "
                               "common/units/equipment, e.g. infantry_equipment_1)")
    kinds = getattr(index, "equipment_archetype_types", None)
    sea_air = [t for t in (kinds(family) if kinds else ()) if t in SEA_AIR_TYPES]
    if sea_air:
        steer = next((t for t in sea_air if t in steering.EQUIPMENT), None)
        raise hooks.OrderError(
            f"{family} is a ship, plane or convoy family ({', '.join(sea_air)}): the game's own AI "
            "files use this strategy only for land equipment, missiles and transport planes, so "
            "nothing shows it holds factories on ships, planes or convoys. "
            + (f"Use steer_production kind=min_factories id={steer} (the AI's own way to keep "
               "factories on that type), and steer_production kind=units for the mix."
               if steer else "Use steer_production kind=units for the mix."))
    return family


@hooks.order("production_target",
             "Keep at least `factories` military factories producing a land equipment family "
             "(guns, artillery, support, trucks, tanks and their tank destroyer, SPG and SPAA "
             "chassis, missiles, transport planes). The game's AI, which runs your production, "
             "assigns them itself and keeps them there, opening a line if there is none, and builds "
             "the newest version of the family you have researched (it cannot build what is not "
             "researched). Name the family or any equipment of it: infantry_equipment_1 and "
             "infantry_equipment are the same target, as are medium_tank_destroyer_equipment_1 and "
             "medium_tank_destroyer_chassis. Ships, planes and convoys are refused: steer them with "
             "steer_production kind=min_factories (id=convoy, cas, fighter, screen_ship, ...) and "
             "kind=units. It stands until a later production_target "
             "for the same family replaces it (clear: true drops it). The game does not check how "
             "many factories you own: keep the sum of your targets below your military factories. "
             "This is how a plan sets production; use add_production_line only for a one-off line "
             "(the AI often removes those within days).",
             {"type": "object", "properties": {
                 "equipment": {"type": "string", "description": (
                     "a land equipment id (infantry_equipment_1, medium_tank_chassis_2, "
                     "medium_tank_destroyer_equipment_1, artillery_equipment_1) or its family "
                     "(infantry_equipment, medium_tank_chassis, medium_tank_destroyer_chassis)")},
                 "factories": {"type": "integer", "minimum": 1, "maximum": MAX_FACTORIES},
                 "clear": {"type": "boolean"}},
              "required": ["equipment"]})
def production_target(args, tag, index):
    family = _family(args, index)
    if args.get("clear"):
        return [f"set_variable = {{ {production_variable(family)} = 0 }}"]
    factories = _whole(args.get("factories"), 1, MAX_FACTORIES, "factories")
    return [f"set_variable = {{ {production_variable(family)} = {factories} }}"]


def strategy_file(tag: str) -> str:
    return f"common/ai_strategy/llmb_{tag.upper()}_production.txt"


def _targets(plan: dict, index) -> list[tuple[str, str, int, int | None]]:
    """``(order, building or equipment family, value, location)`` of every target in the plan
    that compiles."""
    out = []
    for rule in (plan or {}).get("rules") or []:
        for action in (rule or {}).get("do") or []:
            if not isinstance(action, dict):
                continue
            name, args = action.get("name"), action.get("arguments") or {}
            if name not in ("construction_target", "construction_level_target",
                            "production_target") or args.get("clear"):
                continue
            try:
                if name == "production_target":
                    production_target(args, "", index)
                    out.append((name, _family(args, index), int(args["factories"]), None))
                elif name == "construction_target":
                    construction_target(args, "", index)
                    out.append((name, str(args["building"]), int(args["count"]), None))
                else:
                    construction_level_target(args, "", index)
                    out.append((name, str(args["building"]), int(args["level"]), int(args["location"])))
            except hooks.OrderError:
                continue        # refused at compile: the plan's reply names it
    return sorted(set(out), key=lambda t: (t[0], t[1], t[3] or 0, t[2]))


#: Countries whose live channel is installed (baked.install_live_for, #349): their production and
#: construction targets are written as range bands, so a value the live op sets mid-game (op 21 /
#: 22) is held at the band it falls in; the files are read only at launch.
LIVE_TAGS: set[str] = set()
#: The band edges (factories, or buildings): a value is held at the largest edge at or below it.
#: The launch plan's own values are added, so they stay exact.
BAND_EDGES = (1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40, 50, 60, 80, 100, 125, 150, 200,
              250, 300)
BUILDING_EDGES = BAND_EDGES + (400, 500, 750, 1000, 1500, 2000)


def band_edges(edges, exact=()) -> list[int]:
    return sorted({int(e) for e in edges} | {int(v) for v in exact if int(v) >= 1})


def held_at(value: int, edges) -> int:
    """The value a band holds for ``value`` (0: below the lowest edge, i.e. off)."""
    below = [e for e in edges if e <= int(value)]
    return below[-1] if below else 0


def _bands(tag: str, variable: str, block: str, strategy: str, edges: list[int]) -> list[str]:
    """One block per band: on while ``lo - 0.5 < variable < next - 0.5``, so exactly one is on for
    any value from the lowest edge up (check_variable compares fixed-point values)."""
    out = []
    for i, lo in enumerate(edges):
        enable = f"check_variable = {{ {variable} > {lo - 0.5:g} }}"
        if i + 1 < len(edges):
            enable += f" check_variable = {{ {variable} < {edges[i + 1] - 0.5:g} }}"
        out += [f"{block}_b{lo} = {{",
                f"\tallowed = {{ original_tag = {tag} }}",
                f"\tenable = {{ {enable} }}",
                "\tabort_when_not_enabled = yes",
                f"\tai_strategy = {{ {strategy} value = {lo} }}",
                "}", ""]
    return out


def live_families(index) -> list[str]:
    """The land equipment families production_target can name (mb_ops' prod.families table)."""
    from .mb_ops import _land_families

    return sorted(_land_families(index))


#: The state buildings a live country gets bands for, by their ``common/buildings`` ids (the ids
#: construction_target takes and building_target reads; not the catalog's abstract names).
LIVE_BUILDINGS = ("industrial_complex", "arms_factory", "dockyard", "infrastructure", "air_base",
                  "anti_air_building", "radar_station", "synthetic_refinery", "fuel_silo",
                  "rocket_site", "nuclear_reactor", "energy_infrastructure",
                  "industrial_infrastructure")


def live_buildings(index=None, plan: dict | None = None) -> list[str]:
    """The buildings op 22 (build.buildings) and the bands name: :data:`LIVE_BUILDINGS` that the
    playset has as state buildings, plus every building a construction_target of the plan names.
    The op table and the band file are written from this one list, so they cannot disagree."""
    known = files.buildings(index) if index is not None else {}
    out = [b for b in LIVE_BUILDINGS
           if not known or (b in known and not known[b].provincial)]
    for name, building, _value, _loc in _targets(plan, index):
        if name == "construction_target" and building not in out:
            out.append(building)
    return out


def band_text(index, tag: str, plan: dict) -> list[str]:
    """The range bands of every live family and building (#349)."""
    targets = _targets(plan, index)
    exact_pt = [v for n, _b, v, _loc in targets if n == "production_target"]
    exact_bt = [v for n, _b, v, _loc in targets if n == "construction_target"]
    out = ["# Live channel (#349): every family and building as range bands, so a target set in the",
           "# running game is held at its band (exactly one block of a family or building is on).", ""]
    edges = band_edges(BAND_EDGES, exact_pt)
    for family in live_families(index):
        out += _bands(tag, production_variable(family), f"llmb_{tag}_pt_{family}",
                      f"type = equipment_production_min_factories_archetype id = {family}", edges)
    edges = band_edges(BUILDING_EDGES, exact_bt)
    for building in live_buildings(index, plan):
        out += _bands(tag, target_variable(building), f"llmb_{tag}_bt_{building}",
                      f"type = building_target id = {building}", edges)
    return out


@hooks.mod_files
def strategies(index, tag, plan, refused):
    """One ai_strategy block per target the plan names, on while the country's variable holds it
    (only one value of a building or family is ever on: the game adds the values of active
    strategies with the same type and id). A live country (LIVE_TAGS) gets range bands for every
    family and building instead (#349)."""
    tag = tag.upper()
    if tag in LIVE_TAGS:
        live = [(n, b, v, loc) for n, b, v, loc in _targets(plan, index)
                if n == "construction_level_target"]
        out = [hooks.patched_header("production", tag).replace("# PATCHED", "# WRITTEN"),
               f"# The baked plan's construction and production targets for {tag} (production.py).",
               ""] + band_text(index, tag, plan)
        for _name, building, value, location in live:
            variable = level_variable(building, location)
            block = f"llmb_{tag}_blt_{building}_{location}_{value}"
            strategy = f"type = building_level_target id = {building} target = {location} value = {value}"
            out += [f"{block} = {{",
                    f"\tallowed = {{ original_tag = {tag} }}",
                    f"\tenable = {{ check_variable = {{ var = {variable} value = {value} "
                    "compare = equals } }",
                    "\tabort_when_not_enabled = yes",
                    f"\tai_strategy = {{ {strategy} }}",
                    "}", ""]
        return {strategy_file(tag): "\n".join(out)}
    targets = _targets(plan, index)
    if not targets:
        return {}
    out = [hooks.patched_header("production", tag).replace("# PATCHED", "# WRITTEN"),
           f"# The baked plan's construction and production targets for {tag} (production.py).",
           "# Each block is on while the country variable holds its value; the plan's orders set the",
           "# variables.", ""]
    for name, building, value, location in targets:
        if name == "production_target":
            variable, block = production_variable(building), f"llmb_{tag}_pt_{building}_{value}"
            strategy = f"type = equipment_production_min_factories_archetype id = {building} value = {value}"
        elif name == "construction_target":
            variable, block = target_variable(building), f"llmb_{tag}_bt_{building}_{value}"
            strategy = f"type = building_target id = {building} value = {value}"
        else:
            variable = level_variable(building, location)
            block = f"llmb_{tag}_blt_{building}_{location}_{value}"
            strategy = f"type = building_level_target id = {building} target = {location} value = {value}"
        out += [f"{block} = {{",
                f"\tallowed = {{ original_tag = {tag} }}",
                f"\tenable = {{ check_variable = {{ var = {variable} value = {value} compare = equals }} }}",
                "\tabort_when_not_enabled = yes",
                f"\tai_strategy = {{ {strategy} }}",
                "}", ""]
    return {strategy_file(tag): "\n".join(out)}


@hooks.government
def industry_line(ctx):
    industry = save.from_context(ctx)
    if industry is None or industry.production is None:
        return []
    totals = dict.fromkeys(FACTORIES, 0)
    for state in industry.states.values():
        owner = str(save.get(state, "owner", ""))
        if str(save.get(state, "controller", "") or owner) == ctx.tag.upper():
            levels = _levels(state)
            for k in FACTORIES:
                totals[k] += levels.get(k, 0)
    queued = [v for k, v in save.get(industry.production, "general_lines") or [] if k == "building"]
    lines = [(k, v) for k, v in industry.production if k in ("military_lines", "naval_lines")]
    return [f"- industry: {totals['industrial_complex']} civilian, {totals['arms_factory']} military "
            f"factories, {totals['dockyard']} dockyards; {len(queued)} constructions queued, "
            f"{len(lines)} production lines (views: construction, production, mio)"]
