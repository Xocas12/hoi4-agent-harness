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
  at least N factories producing this equipment family" (#342), for a land family or a ship hull;
  ``equipment_production_min_factories`` (by equipment type) for a ship or plane role and convoys
  (#412: ships by hull or role, planes by role). It is how a plan sets its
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
so it is not used. The production view's ``your_actions`` (:data:`SCREEN_ACTIONS`) tells the model,
for each thing a person does on the production screen, which route it has and what kind.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import hooks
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


def _working(state) -> dict[str, int]:
    """#1449: the levels that work, for each building where fewer work than are built. The save
    keeps ``healthy_levels`` (and ``partial_health``, the next level's repair) beside ``level``: a
    bombed state keeps its levels but none may work (EDIT-B2, state 790 after a thermonuclear
    strike: arms_factory level 4, healthy_levels 0). A building without the key is whole."""
    out: dict[str, int] = {}
    for k, v in save.get(state, "buildings") or []:
        if not k or not isinstance(v, list):
            continue
        healthy = save.get(v, "healthy_levels")
        if healthy is None:
            continue
        level, works = int(save.num(save.get(v, "level"))), int(save.num(healthy))
        if works < level:
            out[k] = max(works, 0)
    return out


def _repairing(state) -> dict[str, float]:
    """#1449: ``partial_health`` of each damaged building, the share of its next level repaired."""
    out: dict[str, float] = {}
    for k, v in save.get(state, "buildings") or []:
        if k and isinstance(v, list) and save.get(v, "partial_health") is not None:
            out[k] = float(save.num(save.get(v, "partial_health")))
    return out


REPAIR_NOTE = ("damaged levels are built but do not work: they still take their slot and give "
               "nothing until repaired. The game repairs them by itself over time, level by "
               "level ('next level' is how far the one being repaired has come, from the save's "
               "partial_health); the construction screen's repair list sets which go first. "
               "Fallout on the state slows repairs: atomic by 40%, thermonuclear by 75% "
               "(common/dynamic_modifiers)")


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


def _queued_slots(ctx, industry, buildings) -> dict[str, int]:
    """#1427: shared-slot levels queued per state id, as the game's slot test counts them."""
    out: dict[str, int] = {}
    lines = save.get(industry.production, "general_lines") or []
    for key, item in lines:
        if key != "building" or save.get(item, "conversion") == "yes":
            continue            # #1440: a conversion replaces a factory and takes no new slot
        what = save.get(item, "building") or []
        info = buildings.get(str(save.get(what, "template", "")))
        if info is None or not info.shares_slots:
            continue
        where = str(save.get(what, "location", ""))
        sid = _province_state(ctx.index, where) if info.provincial else where
        if sid:
            out[sid] = out.get(sid, 0) + int(save.num(save.get(item, "amount"), 1))
    return out


def _state_line(ident, state, index, buildings, cats, factor, tag,
                queued: int = 0) -> tuple[int, str, dict]:
    levels = _levels(state)
    category = str(save.get(state, "state_category", "?"))
    extra = int(save.num(save.get(state, "extra_shared_slots")))
    cap = files.max_shared_slots(index)
    total = files.shared_slots(cats.get(category, 0), factor, extra, cap)
    used = sum(v for k, v in levels.items() if buildings.get(k) and buildings[k].shares_slots)
    owner = str(save.get(state, "owner", ""))
    controller = str(save.get(state, "controller", "") or owner)
    held = "" if owner == controller == tag else (f", occupied by {controller}" if owner == tag
                                                  else f", owned by {owner}, you control it")
    short = {"industrial_complex": "civ", "arms_factory": "mil", "dockyard": "dock",
             "infrastructure": "infra", "air_base": "air"}
    working = _working(state)
    parts = [f"{short.get(k, k)} {v}" + (f" ({working[k]} working)" if k in working else "")
             for k, v in sorted(levels.items(), key=lambda kv: kv[0]) if v]
    free = total - used
    left = free - queued
    line = (f"{_state_name(index, ident)} ({category}{held}): " + (", ".join(parts) or "no buildings")
            + f"; shared slots {used}/{total}, free {free}"
            + (f", queued {queued}, left {left}" if queued else ""))
    return left, line, {"category": category, "extra": extra, "total": total, "used": used,
                        "queued": queued, "left": left, "cap": cap,
                        "owner": owner, "controller": controller, "levels": levels,
                        "working": working}


@hooks.view("construction", "your construction queue, factories, each state's buildings and free "
                            "building slots, resources; id=<state id> for one state in full; "
                            "id=<building> for what one level gives and costs")
def construction_view(ctx, ident):
    if ident and str(ident).strip() in files.buildings(ctx.index):
        return building_view(ctx.index, str(ident).strip(), ctx.tag.upper())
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
        _free, line, facts = _state_line(key, state, index, buildings, cats, factor, tag,
                                         _queued_slots(ctx, industry, buildings).get(key, 0))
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
                                 "queued": facts["queued"], "left": facts["left"],
                                 "from": f"{cats.get(facts['category'], 0)} for a "
                                         f"{facts['category']}, x{1 + factor:g} building-slot "
                                         f"factor, +{facts['extra']} extra, at most "
                                         f"{facts['cap']} (MAX_SHARED_SLOTS)"},
                "buildings": {k: f"{v}/{caps.get(k) or '?'}"
                              + (f", {facts['working'][k]} working" if k in facts["working"] else "")
                              for k, v in facts["levels"].items()},
                **({"damaged": {k: f"{facts['levels'].get(k, 0) - w} of "
                                   f"{facts['levels'].get(k, 0)} not working, next level "
                                   f"{100 * min(max(_repairing(state).get(k, 0.0), 0.0), 1.0):.0f}%"
                                   f" repaired" for k, w in facts["working"].items()},
                    "damaged_note": REPAIR_NOTE} if facts["working"] else {}),
                "province_buildings": provinces,
                "resources": industry.state_resources.get(key, {}),
                "queued_here": here}
    states = []
    queued_by_state = _queued_slots(ctx, industry, buildings)
    totals = dict.fromkeys(FACTORIES, 0)
    broken = dict.fromkeys(FACTORIES, 0)
    for sid, state in industry.states.items():
        free, line, facts = _state_line(sid, state, index, buildings, cats, factor, tag,
                                        queued_by_state.get(sid, 0))
        if facts["controller"] == tag:
            for k in FACTORIES:
                totals[k] += facts["levels"].get(k, 0)
                if k in facts["working"]:
                    broken[k] += facts["levels"].get(k, 0) - facts["working"][k]
        states.append((free, sum(facts["levels"].get(k, 0) for k in FACTORIES), line))
    states.sort(key=lambda s: (-s[0], -s[1]))
    on_queue = sum(q["civilian_factories"] for q in queue)
    out = {"view": "construction", "date": industry.date,
           "factories_in_states_you_control": {"civilian": totals["industrial_complex"],
                                               "military": totals["arms_factory"],
                                               "dockyards": totals["dockyard"]},
           **({"of_them_damaged_not_working": {
               name: broken[k] for k, name in (("industrial_complex", "civilian"),
                                               ("arms_factory", "military"),
                                               ("dockyard", "dockyards")) if broken[k]},
               "damaged_note": REPAIR_NOTE} if any(broken.values()) else {}),
           "civilian_factories_on_construction": on_queue,
           "queue": queue[:MAX_QUEUE],
           "free_shared_slots": sum(max(s[0], 0) for s in states),
           "states": [s[2] for s in states[:MAX_STATES]],
           "resources": {"produced": industry.produced, "imported": industry.imported,
                         "exported": industry.exported},
           "notes": ["a state's line reads free (slots not built on), queued (levels waiting in the "
                     "construction queue, which the screen counts too) and left (what a new order "
                     "can still use)",
                     "shared slots are the state category's, times the building-slot factor of "
                     f"your technologies and spirits (x{1 + factor:g}), plus the state's extra "
                     "slots; other modifiers (occupation, a decision's) are not counted",
                     "civilian factories on consumer goods and trade are not in the save"]}
    if len(states) > MAX_STATES:
        out["states_not_shown"] = len(states) - MAX_STATES
    if len(queue) > MAX_QUEUE:
        out["queue_not_shown"] = (f"{len(queue) - MAX_QUEUE} more constructions; id=<state id> "
                                  "lists what is queued in one state")
    return out


def building_view(index, building: str, tag: str) -> dict:
    """One building as its construction-screen tooltip shows it (#1316): its description, what
    one level gives, the resources it extracts, its cost in production points, its level cap,
    and the country's own construction speed when the live modifier line has come in."""
    from .effect_words import NUMBERS_NOTE, words_for

    words = words_for(index)
    info = files.buildings(index).get(building)
    fx = files.building_effects(index).get(building, {})
    out: dict = {"view": "construction", "building": building, "name": words.name(building)}
    desc = words.tooltip(f"{building}_desc")
    if desc:
        out["description"] = desc
    gives = []
    if fx.get("state"):
        gives.append("in its state: " + ", ".join(words.modifier(k, v) for k, v in fx["state"]))
    if fx.get("country"):
        gives.append("for the country: " + ", ".join(words.modifier(k, v) for k, v in fx["country"]))
    if fx.get("resources"):
        gives.append("extracts " + ", ".join(f"{v} {words.name(r)}" for r, v in fx["resources"].items()))
    if gives:
        out["each_level_gives"] = gives
    costs = fx.get("costs") or {}
    if costs.get("base_cost"):
        out["cost"] = f"{costs['base_cost']} production points a level"
        if costs.get("per_level_extra_cost"):
            out["cost"] += f", {_signed(costs['per_level_extra_cost'])} for each level already built"
        if costs.get("per_controlled_building_extra_cost"):
            out["cost"] += (f", {_signed(costs['per_controlled_building_extra_cost'])} for each one "
                            "the country already controls")
    if info is not None:
        cap = info.province_max if info.provincial else info.state_max
        if cap:
            out["max_level"] = f"{cap} per {'province' if info.provincial else 'state'}"
        if info.shares_slots:
            out["uses"] = "one shared building slot of its state a level"
    speed = _construction_speed(tag)
    if speed is not None:
        out["your_construction_speed"] = (f"{_signed(f'{speed:g}')} (Construction Speed, every "
                                          "modifier summed, live)")
    out["numbers"] = NUMBERS_NOTE
    return out


def _signed(value) -> str:
    text = str(value)
    return text if text.startswith("-") else "+" + text


def _construction_speed(tag: str) -> float | None:
    try:
        from .country_screens import screens_for

        live = screens_for(tag)
    except Exception:  # noqa: BLE001 - no live screens: nothing to add
        return None
    if not getattr(live, "runs", 0):
        return None
    return (live.modifiers.get("economy") or {}).get("production_speed_buildings_factor")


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


#: What a person does on the production screen, and the route the model has for each (#412):
#: ``direct`` (an effect with the guards the click has), ``AI steering`` (the AI that runs the
#: country does it, steered by a strategy) or ``none`` (no effect or strategy reaches it).
SCREEN_ACTIONS = {
    "open a line / keep factories on an equipment": (
        "AI steering: production_target (a land family, a ship hull, or a ship or plane role) "
        "keeps at least that many factories or dockyards on it; the AI opens the line"),
    "close a line / take factories off": (
        "AI steering: production_target clear: true (or a lower number) drops the floor, and "
        "steer_production kind=equipment level=less lowers the AI's wish for the category; the AI "
        "closes the line itself"),
    "line priority (the arrows)": (
        "none: no effect or strategy sets a line's priority; the AI orders its lines"),
    "factories on one line (+/-)": (
        "AI steering: production_target sets the floor for the line's family, hull or role; a "
        "line's own count has no effect"),
    "ship and plane mix": (
        "AI steering: steer_production kind=units (unit_ratio) and production_target on the role"),
    "which design a line builds": (
        "AI steering: the AI builds the newest design of the family that is not obsolete "
        "(design_equipment obsolete_older arranges it, in a launch plan only: its list arguments "
        "do not fit the live channel); steer_production kind=variant weighs one chassis or "
        "airframe family against the others"),
    "licensed production": (
        "none: a licence is asked for or granted on the diplomacy screen; the AI uses a licence "
        "it holds when it chooses designs"),
    "equipment deficits": (
        "not in the save: the stockpile below is what is in store. The mod's weekly equip line "
        "(land families only: what the armies need against what they hold) is the brief's "
        "Equipment gap line where the brief carries it"),
}


def licence_strip(held: list[dict], unpaid_given: list[tuple[str, float, float]]) -> list[str]:
    """The alert strip's Not Paid Licenses in the game's words (#1143, row A12; localisation
    alert_non_payed_license_*: "There are countries not lending civilian factories for licensed
    production"): the holders of our licences lending fewer civilian factories than the licence
    needs (``lended_cic`` < ``required_cic``), and, for the licences we hold, ours."""
    out = []
    if unpaid_given:
        out.append("Not Paid Licenses: there are countries not lending civilian factories for "
                   "licensed production: " + ", ".join(
                       f"{holder} ({lent:g} of {needed:g} lent)" for holder, lent, needed in unpaid_given))
    ours = [h for h in held if h["civilian_factories_lent"] < h["civilian_factories_needed"]]
    if ours:
        out.append("You are not lending all the civilian factories your licences need: " + ", ".join(
            f"from {h['from']} ({h['civilian_factories_lent']:g} of "
            f"{h['civilian_factories_needed']:g} lent)" for h in ours))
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
                                   for e in save.every(licence, "equipment")],
                     "civilian_factories_lent": save.num(save.get(licence, "lended_cic", 0)),
                     "civilian_factories_needed": save.num(save.get(licence, "required_cic", 0))})
    given = [{"to": holder, "equipment": [industry.design(d) for d in designs]}
             for holder, designs in industry.licences_given]
    stock: dict[str, int] = {}
    for _k, e in save.get(production, "equipments") or []:
        if isinstance(e, list) and save.get(e, "id") is not None:
            name = industry.design(save.ref(save.get(e, "id")))
            stock[name] = stock.get(name, 0) + int(save.num(save.get(e, "amount")))
    ranked = sorted(stock.items(), key=lambda kv: -kv[1])
    # screen order: the factories are filled from the top; place is the row in its own list
    lines = sorted(lines, key=lambda kv: (kv[0], save.num(save.get(kv[1], "priority"))))
    seen: dict[str, int] = {}
    shown = []
    for k, v in lines:
        kind = k.split("_")[0]
        seen[kind] = seen.get(kind, 0) + 1
        shown.append({"place": seen[kind], **_line(industry, kind, v, mios)})
    actions = dict(SCREEN_ACTIONS)
    from . import linecmd

    if ctx.tag.upper() in linecmd.ROUTES:
        actions["close a line / take factories off"] = "direct: close_line, set_line_factories"
        actions["line priority (the arrows)"] = "direct: move_line"
        actions["factories on one line (+/-)"] = "direct: set_line_factories"
    out = {"view": "production", "date": industry.date,
           "lines": shown[:MAX_LINES],
           "licences_held": held, "licences_given": given,
           **({"alert_strip": strip} if (strip := licence_strip(held, industry.licences_unpaid))
              else {}),
           "stockpile": dict(ranked[:MAX_STOCK]),
           "your_actions": actions,
           "notes": ["factories is held/asked; a line holds only what the lines above it leave",
                     "output is the line's IC a day (the save's speed) and that over one unit's "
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
                               "strategy; queue it with queue_province_building (a province), as "
                               "the screen does")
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
#: transport_plane_equipment; planes and convoys are steered by type
#: (equipment_production_min_factories id = convoy, 8 uses; id = fighter / cas / cv_fighter /
#: cv_naval_bomber / tactical_bomber / strategic_bomber / scout_plane in ENG.txt and GER.txt).
#: small_plane_airframe is the family of fighters, CAS and naval bombers alike.
SEA_AIR_TYPES = frozenset({
    "convoy", "screen_ship", "capital_ship", "submarine", "carrier", "support_ship",
    "fighter", "heavy_fighter", "interceptor", "cas", "tactical_bomber", "strategic_bomber",
    "naval_bomber", "scout_plane", "maritime_patrol_plane", "suicide"})
#: The ship types whose families are hulls (common/units/equipment/ship_hull_*.txt,
#: support_ships.txt, repair_ships.txt): a target on a hull keeps factories on that archetype.
SHIP_TYPES = frozenset({"screen_ship", "capital_ship", "submarine", "carrier", "support_ship"})
#: The roles a ship, plane or convoy target can name (#412): script_enum_equipment_category's
#: naval and air entries, plus the carrier-plane ``ai_type`` values of plane_airframes.txt and
#: x_plane_airframes.txt (vanilla ENG.txt keeps factories on cv_fighter and cv_naval_bomber).
#: Each compiles to ``equipment_production_min_factories id = <role>``: "at least N factories
#: (dockyards, for ships) on equipment of that type". support_ship is not one (#483): see
#: :data:`MALFORMED_TYPE_IDS`.
ROLES = ("convoy", "screen_ship", "capital_ship", "submarine", "carrier",
         "fighter", "heavy_fighter", "interceptor", "cas", "tactical_bomber", "strategic_bomber",
         "naval_bomber", "scout_plane", "maritime_patrol_plane", "suicide",
         "cv_fighter", "cv_cas", "cv_naval_bomber", "cv_suicide", "cv_interceptor")
#: Ids that 1.20's script_enum_equipment_category lists but the engine rejects as an
#: ``equipment_production_min_factories`` id: rehearsal 8's error.log has one
#: ``Malformed token: support_ship`` per block of ``id = support_ship`` in llmb_GER_production.txt
#: (27 lines, #483), and no vanilla ai_strategy keys any category strategy by support_ship.
#: :func:`install_strategy_ids` takes these out of what the install offers.
MALFORMED_TYPE_IDS = frozenset({"support_ship"})
#: Roles production_target refuses, with the reason the model reads.
REFUSED_ROLES = {
    "support_ship": ("support_ship is not a role the game takes for a production target: 1.20 rejects "
                     "it as an equipment_production_min_factories id (Malformed token in error.log, "
                     "#483). Name the hull instead: support_ship_hull (support ships) or "
                     "repair_ship_hull (repair ships) keeps dockyards on that archetype"),
}
#: Words a model writes for a role. Cruisers are left out on purpose: a light cruiser is a screen
#: and a heavy-battery cruiser a capital ship (00_ship_modules.txt add_equipment_type), so the
#: word alone does not say which; name the role, or the hull (ship_hull_cruiser).
ROLE_ALIASES = {"destroyer": "screen_ship", "destroyers": "screen_ship", "screens": "screen_ship",
                "light_cruiser": "screen_ship", "heavy_cruiser": "capital_ship",
                "battleship": "capital_ship", "battleships": "capital_ship",
                "battlecruiser": "capital_ship", "capital_ships": "capital_ship",
                "sub": "submarine", "subs": "submarine", "submarines": "submarine",
                "carriers": "carrier", "aircraft_carrier": "carrier", "convoys": "convoy",
                "fighters": "fighter", "close_air_support": "cas", "naval_bombers": "naval_bomber",
                "tactical_bombers": "tactical_bomber", "strategic_bombers": "strategic_bomber",
                "heavy_fighters": "heavy_fighter", "interceptors": "interceptor",
                "carrier_fighter": "cv_fighter", "carrier_naval_bomber": "cv_naval_bomber",
                "carrier_cas": "cv_cas", "support_ships": "support_ship"}
#: Words a model writes for a land family that are not equipment ids (#578: rehearsal 9's desk
#: named medium_tank 17 times and light_tank 4, none of which reached the game). A word with no
#: entry here is also tried as ``<word>_chassis`` and ``<word>_equipment`` (medium_tank,
#: artillery, motorized, anti_air): :func:`target_id`.
FAMILY_ALIASES = {"rifles": "infantry_equipment", "guns": "infantry_equipment",
                  "trucks": "motorized_equipment", "trains": "train_equipment",
                  "armored_cars": "armored_car_equipment", "light_tanks": "light_tank_chassis",
                  "medium_tanks": "medium_tank_chassis", "heavy_tanks": "heavy_tank_chassis",
                  "modern_tanks": "modern_tank_chassis"}
#: What a target's id is: a land family or a ship hull (the archetype strategy), or a role
#: (the type strategy).
FAMILY, HULL, ROLE = "family", "hull", "role"


def production_variable(archetype: str) -> str:
    """The country variable a target sets: one per family, hull or role (their ids never clash:
    the one archetype named like a role, convoy, is targeted as the role)."""
    return f"llmb_pt_{archetype}"


def _role_of(family: str, types) -> str | None:
    """The role a plane or convoy family is built for: its type, ``cv_<type>`` for a carrier
    airframe (cv_small_plane_airframe is type fighter and ai_type cv_fighter)."""
    kinds = sorted(t for t in types if t in SEA_AIR_TYPES and t not in SHIP_TYPES)
    if not kinds:
        return None
    if family.startswith("cv_") and f"cv_{kinds[0]}" in ROLES:
        return f"cv_{kinds[0]}"
    return kinds[0]


def target_id(ident: str, index) -> tuple[str, str]:
    """``(id, FAMILY | HULL | ROLE)`` of what a production_target names: a land family (or any
    equipment of it), a ship hull (or any equipment of it), or a ship/plane/convoy role (named, or
    found from a plane or convoy equipment). Raises OrderError with the reason otherwise."""
    ident = str(ident or "").strip()
    if not _ID.match(ident):
        raise hooks.OrderError(f"{ident!r} is not an equipment id (e.g. infantry_equipment_1, "
                               "medium_tank_chassis_2, ship_hull_light_2, a family such as "
                               "artillery_equipment, or a role such as fighter or screen_ship)")
    role = ROLE_ALIASES.get(ident.lower(), ident.lower())
    if role in REFUSED_ROLES:
        raise hooks.OrderError(REFUSED_ROLES[role])
    if role in ROLES:
        return role, ROLE
    lookup = getattr(index, "equipment_archetype", None)
    if lookup is None:
        raise hooks.OrderError("production_target needs the playset's equipment files to find the "
                               "equipment's family, and none were read")
    family = lookup(ident)
    if not family:
        # A design's equipment as a save names it: a numbered derived family
        # (small_plane_cas_airframe_1, docs/world-file-sample) that no file defines.
        base = re.sub(r"_\d+$", "", ident)
        family = base if base != ident and lookup(base) == base else None
    if not family:
        # A family's short name (medium_tank, artillery, motorized, #578): the archetype it is
        # short for, when exactly that archetype is in the playset.
        low = ident.lower()
        for word in (FAMILY_ALIASES.get(low), f"{low}_chassis", f"{low}_equipment"):
            if word and lookup(word) == word:
                family = word
                break
    if not family or not _ID.match(family):
        raise hooks.OrderError(f"there is no equipment {ident!r} in this playset (ids are those of "
                               "common/units/equipment, e.g. infantry_equipment_1, a family such "
                               "as medium_tank_chassis or artillery_equipment, or a role: "
                               + ", ".join(ROLES) + ")")
    kinds = getattr(index, "equipment_archetype_types", None)
    types = tuple(kinds(family)) if kinds else ()
    if any(t in SHIP_TYPES for t in types):
        return family, HULL
    if any(t in SEA_AIR_TYPES for t in types):
        found = _role_of(family, types)
        if found:
            return found, ROLE
    return family, FAMILY


def _family(args, index) -> str:
    """The id a production_target sets: the family, hull or role (:func:`target_id`)."""
    return target_id(args.get("equipment"), index)[0]


def target_strategy(ident: str, value: int | None = None) -> str:
    """The ai_strategy of a target id (``value`` appended when given): the type strategy for a
    role, the archetype strategy for a land family or a hull."""
    if ident in ROLES:
        text = f"type = equipment_production_min_factories id = {ident}"
    else:
        text = f"type = equipment_production_min_factories_archetype id = {ident}"
    return text if value is None else f"{text} value = {value}"


TYPE_STRATEGY = "equipment_production_min_factories"
ARCHETYPE_STRATEGY = "equipment_production_min_factories_archetype"
_STRATEGY = re.compile(r"\btype\s*=\s*(equipment_production_min_factories(?:_archetype)?)\s+"
                       r"id\s*=\s*([A-Za-z0-9_]+)")


def strategy_ids(text: str) -> set[tuple[str, str]]:
    """``(strategy type, id)`` of every min_factories strategy in a generated strategy file."""
    return set(_STRATEGY.findall(text))


def _uncommented(path) -> str:
    return "\n".join(line.split("#", 1)[0] for line in
                     path.read_text(encoding="utf-8-sig", errors="replace").splitlines())


def install_strategy_ids(game_dir) -> dict[str, set[str]]:
    """The ids an install takes for the two min_factories strategies (#483), read from its files.

    * the type strategy (``id`` is "type = ..." of the equipment database, _documentation.md):
      common/script_enums.txt's ``script_enum_equipment_category``, plus the ``ai_type`` values
      the equipment files declare or common/units/equipment/_documentation.md lists (cv_fighter,
      cv_cas, ...; vanilla ENG.txt keys this strategy by cv_fighter), less
      :data:`MALFORMED_TYPE_IDS`, which the engine rejects although the enum lists them;
    * the archetype strategy: every archetype of common/units/equipment, ``is_archetype = yes``
      or a ``duplicate_archetypes`` entry.
    """
    game = Path(game_dir)
    types: set[str] = set()
    enums = game / "common" / "script_enums.txt"
    match = re.search(r"script_enum_equipment_category\s*=\s*\{([^{}]*)\}", _uncommented(enums))
    if match:
        types |= set(re.findall(r"[A-Za-z0-9_]+", match.group(1)))
    equipment_dir = game / "common" / "units" / "equipment"
    doc = equipment_dir / "_documentation.md"
    if doc.is_file():
        for listed in re.findall(r"ai_type\s*=\s*<([^>]*)>", doc.read_text(encoding="utf-8-sig",
                                                                           errors="replace")):
            types |= {t.strip() for t in listed.split("|") if _ID.match(t.strip())}
    archetypes: set[str] = set()
    for path in sorted(equipment_dir.glob("*.txt")):
        text = _uncommented(path)
        types |= set(re.findall(r"\bai_type\s*=\s*([A-Za-z0-9_]+)", text))
        archetypes |= _archetypes_in(text)
    return {TYPE_STRATEGY: types - MALFORMED_TYPE_IDS, ARCHETYPE_STRATEGY: archetypes}


def _archetypes_in(text: str) -> set[str]:
    """Archetype names of one equipment file: ``x = { ... is_archetype = yes ... }`` inside
    ``equipments``, and the keys of ``duplicate_archetypes``."""
    out: set[str] = set()
    for section in re.finditer(r"\b(equipments|duplicate_archetypes)\s*=\s*\{", text):
        depth, i, key, start = 1, section.end(), None, None
        token = re.compile(r"([A-Za-z0-9_]+)\s*=\s*\{|\{|\}")
        while depth and i < len(text):
            m = token.search(text, i)
            if not m:
                break
            if m.group(0) == "}":
                depth -= 1
                if depth == 1 and key:
                    body = text[start:m.start()]
                    if section.group(1) == "duplicate_archetypes" or re.search(
                            r"\bis_archetype\s*=\s*yes\b", body):
                        out.add(key)
                    key = None
            else:
                if depth == 1 and m.group(1):
                    key, start = m.group(1), m.end()
                depth += 1
            i = m.end()
    return out


@hooks.order("production_target",
             "Keep at least `factories` factories producing something, as the production screen's lines do: "
             "the game's AI, which runs your production, assigns them itself and keeps them there, opening a"
             " line if there is none, and builds the newest version you have researched (it cannot build "
             "what is not researched). Name one of: a land equipment family or any equipment of it "
             "(infantry_equipment_1 and infantry_equipment are the same target; tanks, tank "
             "destroyer/SPG/SPAA chassis, missiles, transport planes too); a ship hull or any ship of it "
             "(ship_hull_light, ship_hull_cruiser_2, ship_hull_submarine_1: dockyards on that hull; support "
             "and repair ships only by hull, support_ship_hull and repair_ship_hull); a ship "
             "role (screen_ship, capital_ship, submarine, carrier, convoy: dockyards on every hull built for"
             " it); a plane role (fighter, heavy_fighter, interceptor, cas, tactical_bomber, "
             "strategic_bomber, naval_bomber, scout_plane, maritime_patrol_plane, cv_fighter, cv_cas, "
             "cv_naval_bomber), or any plane or airframe, which names its role (CAS_equipment_1 and "
             "small_plane_cas_airframe_1 are cas, cv_small_plane_airframe_2 is cv_fighter). Ships by hull "
             "and the cv_cas role are documented for this strategy, never used with it by the game's files "
             "(unverified live). It stands until a later production_target for the same id replaces it "
             "(clear: true drops it). The game does not check how many factories or dockyards you own: keep "
             "the sum of your targets below them. "
             "A line gets no factory while the lines above it on the production screen take them all, "
             "whatever its target (the briefing names such lines). "
             "steer_production kind=min_factories adds to a role target "
             "(the game adds both); steer_production kind=units sets the mix. This is how a plan sets "
             "production; add_production_line is only a one-off line (the AI often removes those within "
             "days).",
             {"type": "object", "properties": {
                 "equipment": {"type": "string", "description": (
                     "a land equipment id or family (infantry_equipment_1, medium_tank_chassis_2, "
                     "medium_tank_destroyer_chassis), a ship hull or a ship of it "
                     "(ship_hull_light, ship_hull_heavy_2), a ship or plane role (screen_ship, "
                     "submarine, convoy, fighter, cas, naval_bomber, cv_fighter), or a plane or "
                     "airframe id (CAS_equipment_1, small_plane_cas_airframe_1), which names its role")},
                 "factories": {"type": "integer", "minimum": 1, "maximum": MAX_FACTORIES,
                               "description": "military factories, or dockyards for ships and "
                                              "convoys"},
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
    """Every id production_target can set (mb_ops' prod.families table, and the bands): the land
    families, the ship hulls and the ship/plane/convoy roles (#412), sorted."""
    try:
        families = set(index.equipment_archetypes())
    except Exception:  # noqa: BLE001 - no equipment files read: the roles still stand
        families = set()
    # the families of duplicate_archetypes (medium_tank_destroyer_chassis, the SPG/SPAA/flame
    # chassis), which production_target takes as families too (#345): their types are known
    families |= set(getattr(index, "_archetype_types", None) or ())
    kinds = getattr(index, "equipment_archetype_types", None)
    out = set(ROLES)
    for family in families:
        if not _ID.match(family):
            continue
        types = tuple(kinds(family)) if kinds else ()
        if any(t in SHIP_TYPES for t in types) or not any(t in SEA_AIR_TYPES for t in types):
            out.add(family)
    return sorted(out)


def family_refusal(ident, index) -> str | None:
    """Why a production_target naming ``ident`` cannot reach the game, with the names that can
    (#578), or None when it resolves to an entry of :func:`live_families` (the op 21
    ``prod.families`` table). None too when the playset's equipment was not read: nothing to check
    against, and the compile names what is wrong."""
    if index is None or getattr(index, "equipment_archetype", None) is None:
        return None
    known = live_families(index)
    if not set(known) - set(ROLES):
        return None                     # no land family read: the table is not known
    try:
        family = target_id(ident, index)[0]
    except hooks.OrderError as exc:
        reason = str(exc)
    else:
        if family in known:
            return None
        reason = f"{ident!r} is {family!r}, which production_target cannot set"
    return f"{reason}. The names production_target takes: {', '.join(known)}"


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
                      target_strategy(family), edges)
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
            strategy = target_strategy(building, value)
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


#: The ship roles' lines are named by hull in a save.
_ROLE_HULLS = {"screen_ship": ("ship_hull_light",), "capital_ship": ("ship_hull_heavy", "ship_hull_cruiser"),
               "submarine": ("ship_hull_submarine",), "carrier": ("ship_hull_carrier",)}


@hooks.government
def dead_targets(ctx):
    """A standing production_target the save shows with no factory working on it (#1349): the
    order was delivered, so only the save tells that it did nothing."""
    industry = save.from_context(ctx)
    if industry is None or industry.production is None:
        return []
    from . import savescan

    held = savescan.of(ctx).country(ctx.tag.upper(), "variables") or {}
    lines = []
    for kind, body in industry.production:
        if kind not in ("military_lines", "naval_lines"):
            continue
        ref = save.ref(save.get(body, "equipment_variant_index"))
        lines.append((industry.designs.get(ref, ("?",))[0], int(save.num(save.get(body, "active_factories"))),
                      int(save.num(save.get(body, "requested_factories")))))
    starved, missing = [], []
    for key, value in held.items():
        if not key.startswith("llmb_pt_") or save.num(value) < 1:
            continue
        ident = key[len("llmb_pt_"):]
        try:
            if target_id(ident, ctx.index)[0] != ident:
                continue
        except hooks.OrderError:
            continue                        # a construction target's variable: a building
        mine = [row for row in lines if _line_of(row[0], ident, ctx.index)]
        if any(active for _n, active, _r in mine):
            continue
        if mine:
            starved.append(f"{ident} {save.num(value):g} (its line has 0 of "
                           f"{sum(r for _n, _a, r in mine)} factories)")
        else:
            missing.append(f"{ident} {save.num(value):g}")
    why = []
    if starved:
        why.append(f"{', '.join(starved)}: the game fills lines from the top of the production screen "
                   "and the lines above took every factory")
    if missing:
        why.append(f"{', '.join(missing)}: there is no line for it (the game opens one once you have "
                   "a design and a factory for it)")
    if not why:
        return []
    from . import linecmd

    fix = ("move_line the line up, or set_line_factories lower on a line above; a higher target will "
           "not help" if ctx.tag.upper() in linecmd.ROUTES else
           "No order of yours moves a line or takes factories off one, so a higher target will not help")
    return [f"- production_target with NO EFFECT in the {industry.date} save: " + "; ".join(why)
            + f". {fix}"]


def _line_of(design: str, ident: str, index) -> bool:
    if design.startswith(_ROLE_HULLS.get(ident, (ident,))):
        return True
    try:
        return target_id(design, index)[0] == ident
    except hooks.OrderError:
        return False


@hooks.government
def industry_line(ctx):
    industry = save.from_context(ctx)
    if industry is None or industry.production is None:
        return []
    totals = dict.fromkeys(FACTORIES, 0)
    broken = dict.fromkeys(FACTORIES, 0)
    for state in industry.states.values():
        owner = str(save.get(state, "owner", ""))
        if str(save.get(state, "controller", "") or owner) == ctx.tag.upper():
            levels, working = _levels(state), _working(state)
            for k in FACTORIES:
                totals[k] += levels.get(k, 0)
                broken[k] += levels.get(k, 0) - working[k] if k in working else 0
    queued = [v for k, v in save.get(industry.production, "general_lines") or [] if k == "building"]
    lines = [(k, v) for k, v in industry.production if k in ("military_lines", "naval_lines")]
    def n(k):     # #1449: built, and how many of them do not work
        return f"{totals[k]}" + (f" ({broken[k]} damaged, not working)" if broken[k] else "")
    return [f"- industry: {n('industrial_complex')} civilian, {n('arms_factory')} military "
            f"factories, {n('dockyard')} dockyards; {len(queued)} constructions queued, "
            f"{len(lines)} production lines (views: construction, production, mio)"]
