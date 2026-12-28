"""The division designer as a player sees it, and adding to a template in the baked plan.

The ``templates_detail`` view shows the country's templates with the numbers the division
designer shows: combat width, soft and hard attack, defence, breakthrough, organisation, HP,
speed, manpower, training time and the production cost of one division's equipment. They are
computed from the files the game computes them from:

* ``common/units/*.txt`` ``sub_units``: a battalion's ``combat_width``, ``max_strength``,
  ``max_organisation``, ``manpower``, ``training_time``, ``need = { <equipment> = n }``,
  ``transport``, ``affects_speed``, and its own percentage on the equipment's stats
  (``soft_attack = -0.5`` on support artillery is minus half);
* ``common/units/equipment/*.txt``: each equipment's stats, from its archetype and its own lines;
* the save: the template (``division_templates``, with each battalion's column and row), and which
  equipment the country has (an ``equipments`` entry ``creator="<TAG>"`` per researched type and
  per design). Each need is filled with the newest one the country has; a modular need (a tank
  chassis) with its newest current design, stats as the ``designs`` view sums them.

The sums are the designer's: attack, defence and breakthrough add up over battalions and support
companies, organisation is their average, speed the slowest that counts for speed. Country
modifiers (doctrines, research bonuses, spirits, the high command) are not in them.

``edit_template`` adds battalions and support companies to an existing template with the game's
``add_units_to_division_template`` (effects_documentation.md; used by common/decisions/GER.txt
together with ``army_experience = -15``) and takes the army experience the division designer asks,
behind ``has_army_experience``. Removing or swapping battalions has no effect in the game, so it is
refused. A new template is ``design_division_template``, which the plan already has.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from . import designers as D
from .designs import design_stats, marker, own_save, upgrade_effects
from .hooks import OrderError, order, view

#: The sub-unit lines that scale the equipment's stats.
SCALED = ("soft_attack", "hard_attack", "defense", "breakthrough")
#: ``common/defines`` prices of the division designer (NMilitary, 1.20: 20 / 5 / 10).
COST_DEFINES = ("BASE_DIVISION_BRIGADE_GROUP_COST", "BASE_DIVISION_BRIGADE_CHANGE_COST",
                "BASE_DIVISION_SUPPORT_SLOT_COST")
GRID_DEFINES = ("MAX_DIVISION_BRIGADE_WIDTH", "MAX_DIVISION_BRIGADE_HEIGHT",
                "MAX_DIVISION_SUPPORT_HEIGHT")
#: The regimental support row (1.19): its size, its price beside a support company's.
REGIMENT_DEFINES = ("MAX_REGIMENTAL_SUPPORT_WIDTH", "MAX_REGIMENTAL_SUPPORT_HEIGHT",
                    "REGIMENTAL_SUPPORT_SLOT_COST_MULTIPLIER")
#: How many battalions a regiment needs for the first company of its row; the define is a list.
REGIMENT_NEEDS = "REGIMENTAL_SUPPORT_REQUIRED_BATTALIONS"
#: What an AI-run country pays of a template's price.
AI_FACTOR = "DIVISION_TEMPLATE_XP_COST_FACTOR"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _\-.'()]{0,59}$")
#: Templates the overview gives numbers for (obsolete ones last); the rest are listed by name.
MAX_TEMPLATES = 40
_SAFE = re.compile(r"^[A-Za-z0-9_.\-]+$")


@dataclass
class SubUnit:
    id: str
    group: str
    width: float
    hp: float
    org: float
    manpower: float
    training: float
    need: dict[str, float]
    transport: str | None
    affects_speed: bool
    scale: dict[str, float]
    speed_scale: float
    #: ``allow_in_non_army_hq = no``: an Army HQ company, not for a division.
    hq_only: bool = False
    #: ``required_dlc``: the DLCs it needs (any of them).
    dlcs: tuple[str, ...] = ()
    #: ``divisional = no`` / ``regimental = no``: not a support company of the division / of a
    #: regiment (#1233). A regiment's takes only the groups listed (none listed: any).
    divisional: bool = True
    regimental: bool = True
    regiment_groups: tuple[str, ...] = ()


@dataclass
class Equipment:
    id: str
    archetype: str | None
    year: int
    is_archetype: bool
    stats: dict[str, float]


@dataclass
class UnitData:
    subs: dict[str, SubUnit] = field(default_factory=dict)
    equipment: dict[str, Equipment] = field(default_factory=dict)
    defines: dict[str, float] = field(default_factory=dict)
    #: :data:`REGIMENT_NEEDS`, one number a row of the regimental support
    regiment_needs: list[int] = field(default_factory=list)


def _num(val, default: float = 0.0) -> float:
    got = D._num(val)
    return default if got is None else got


def load_units(index) -> UnitData:
    cached = getattr(index, "_llmb_units", None)
    if cached is not None:
        return cached
    from .identifiers import BATTALION_GROUPS, SUPPORT_GROUPS

    data = UnitData()
    for path in index.playset.layered("common/units"):
        if "/equipment/" in path.as_posix():
            continue
        for top in D.parse_script(D._read(path)):
            if top.key != "sub_units" or not isinstance(top.val, list):
                continue
            for node in top.val:
                if not (node.key and isinstance(node.val, list)):
                    continue
                body = node.val
                group = D._get(body, "group")
                if group not in BATTALION_GROUPS | SUPPORT_GROUPS:
                    continue
                need = D._stats(D._get(body, "need"))
                transport = D._get(body, "transport")
                data.subs[node.key] = SubUnit(
                    id=node.key, group=str(group), width=_num(D._get(body, "combat_width")),
                    hp=_num(D._get(body, "max_strength")), org=_num(D._get(body, "max_organisation")),
                    manpower=_num(D._get(body, "manpower")), training=_num(D._get(body, "training_time")),
                    need=need, transport=transport if isinstance(transport, str) else None,
                    affects_speed=str(D._get(body, "affects_speed")) != "no",
                    scale={k: _num(D._get(body, k)) for k in SCALED if D._get(body, k) is not None},
                    speed_scale=_num(D._get(body, "maximum_speed")),
                    hq_only=str(D._get(body, "allow_in_non_army_hq")) == "no",
                    dlcs=tuple(D._words(D._get(body, "required_dlc"))),
                    divisional=str(D._get(body, "divisional")) != "no",
                    regimental=str(D._get(body, "regimental")) != "no",
                    regiment_groups=tuple(D._words(D._get(body, "allowed_battalion_groups"))))
    raw: dict[str, list] = {}
    for path in index.playset.layered("common/units/equipment"):
        if "/modules/" in path.as_posix() or "/upgrades/" in path.as_posix():
            continue
        for top in D.parse_script(D._read(path)):
            if top.key == "equipments" and isinstance(top.val, list):
                for node in top.val:
                    if node.key and isinstance(node.val, list):
                        raw[node.key] = node.val
    for ident, body in raw.items():
        arch = D._get(body, "archetype")
        arch = arch if isinstance(arch, str) else None
        stats: dict[str, float] = {}
        if arch and arch in raw:
            stats.update(_equip_stats(raw[arch]))
        stats.update(_equip_stats(body))
        data.equipment[ident] = Equipment(ident, arch, int(_num(D._get(body, "year"))),
                                          str(D._get(body, "is_archetype")) == "yes", stats)
    values: dict[str, float] = {}
    for path in index.playset.layered("common/defines", "*.lua"):
        script = D._read(path)
        for name, number in re.findall(r"^\s*(?:[A-Za-z]+\.)*([A-Z0-9_]+)\s*=\s*(-?[0-9.]+)", script, re.M):
            values[name] = float(number)
        for row in re.findall(REGIMENT_NEEDS + r"\s*=\s*\{([0-9\s]*)\}", script):
            data.regiment_needs = [int(n) for n in row.split()]
    data.defines = {k: values[k] for k in (*COST_DEFINES, *GRID_DEFINES, *REGIMENT_DEFINES,
                                           AI_FACTOR) if k in values}
    try:
        index._llmb_units = data
    except AttributeError:
        pass
    return data


def _equip_stats(body) -> dict[str, float]:
    return {n.key: float(n.val) for n in body if n.key and not isinstance(n.val, list)
            and n.key not in D._TEXT_KEYS and D._num(n.val) is not None}


# --- which equipment fills a need -----------------------------------------------------------------


def pick_equipment(index, units: UnitData, own, need: str) -> tuple[str | None, dict[str, float] | None]:
    """``(what, stats)``: the newest equipment of archetype ``need`` the country has; a modular one
    is its newest current design (designs.design_stats)."""
    data = index.designers()
    modular = [c for c in data.chassis.values() if c.archetype == need or c.id == need]
    if modular:
        designs = [v for v in own.variants if not v.obsolete and v.type in data.chassis
                   and (data.chassis[v.type].archetype == need or v.type == need)]
        if not designs:
            return None, None
        best = max(designs, key=lambda v: (data.chassis[v.type].year or 0, v.version))
        stats = design_stats(data, data.chassis[best.type], best.modules, best.upgrades,
                             upgrade_effects(index))
        return best.name or f"{best.type} v{best.version}", stats
    pool = [e for e in units.equipment.values()
            if not e.is_archetype and (e.archetype == need or e.id == need) and e.id in own.types]
    if not pool:
        return None, None
    best = max(pool, key=lambda e: (e.year, e.id))
    return best.id, best.stats


@dataclass
class Line:
    """One sub-unit with its equipment filled in."""

    id: str
    soft: float = 0.0
    hard: float = 0.0
    defense: float = 0.0
    breakthrough: float = 0.0
    speed: float | None = None
    cost: float = 0.0
    equipment: dict[str, str] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)


def sub_line(index, units: UnitData, own, sub: SubUnit) -> Line:
    line = Line(sub.id)
    speeds: list[float] = []
    for need, count in sub.need.items():
        what, stats = pick_equipment(index, units, own, need)
        if stats is None:
            line.missing.append(need)
            continue
        line.equipment[need] = what or need
        for attr, key in (("soft", "soft_attack"), ("hard", "hard_attack"), ("defense", "defense"),
                          ("breakthrough", "breakthrough")):
            setattr(line, attr, getattr(line, attr) + stats.get(key, 0.0) * (1 + sub.scale.get(key, 0.0)))
        line.cost += count * stats.get("build_cost_ic", 0.0)
        if stats.get("maximum_speed"):
            speeds.append(stats["maximum_speed"])
    if sub.transport:
        _what, stats = pick_equipment(index, units, own, sub.transport)
        if stats and stats.get("maximum_speed"):
            speeds = [stats["maximum_speed"]]
    if speeds:
        line.speed = min(speeds) * (1 + sub.speed_scale)
    return line


# --- the templates --------------------------------------------------------------------------------


@dataclass
class Template:
    name: str
    regiments: list[tuple[str, int, int]]      # (type, column, row)
    support: list[tuple[str, int]]             # (type, row)
    obsolete: bool
    locked: bool
    #: #1233: the save's ``(type, id)``, the regimental support ``(type, column, row)`` and the cap
    ident: tuple[int, int] = (0, 0)
    regimental: list[tuple[str, int, int]] = field(default_factory=list)
    cap: int = 0
    support_cells: list[tuple[str, int, int]] = field(default_factory=list)


def _cells(block) -> list[tuple[str, int, int]]:
    from .adapters import savegame as sg

    return [(kind, int(_num(pos.get("x"))), int(_num(pos.get("y"))))
            for kind, places in (block if isinstance(block, dict) else {}).items()
            if not kind.startswith("_") for pos in sg._as_list(places) if isinstance(pos, dict)]


def read_templates(text: str, tag: str) -> list[Template]:
    from .adapters import savegame as sg

    out = []
    block = sg.top_block(text, "division_templates") or {}
    for t in sg._as_list(block.get("division_template")):
        if not isinstance(t, dict) or t.get("country") != tag:
            continue
        regs, sup, row = (_cells(t.get(k)) for k in ("regiments", "support", "regimental_support"))
        ident = t.get("id") if isinstance(t.get("id"), dict) else {}
        out.append(Template(str(t.get("name", "")), sorted(regs, key=lambda r: (r[1], r[2])),
                            sorted(((k, y) for k, _x, y in sup), key=lambda s: s[1]),
                            str(t.get("obsolete", "")).lower() == "yes",
                            str(t.get("is_locked", "")).lower() == "yes",
                            (int(_num(ident.get("type"))), int(_num(ident.get("id")))),
                            sorted(row, key=lambda r: (r[1], r[2])), int(_num(t.get("division_cap"))),
                            sorted(sup, key=lambda r: (r[1], r[2]))))
    return out


def stats(index, units: UnitData, own, template: Template) -> dict:
    kinds = [k for k, _x, _y in template.regiments] + [k for k, _y in template.support]
    lines: dict[str, Line] = {}
    total = {"soft_attack": 0.0, "hard_attack": 0.0, "defense": 0.0, "breakthrough": 0.0,
             "hp": 0.0, "manpower": 0.0, "cost_ic": 0.0}
    width, orgs, speeds, training, unknown, missing = 0.0, [], [], 0.0, [], set()
    for kind in kinds:
        sub = units.subs.get(kind)
        if sub is None:
            unknown.append(kind)
            continue
        if kind not in lines:
            lines[kind] = sub_line(index, units, own, sub)
        line = lines[kind]
        missing.update(line.missing)
        total["soft_attack"] += line.soft
        total["hard_attack"] += line.hard
        total["defense"] += line.defense
        total["breakthrough"] += line.breakthrough
        total["hp"] += sub.hp
        total["manpower"] += sub.manpower
        total["cost_ic"] += line.cost
        width += sub.width
        orgs.append(sub.org)
        training = max(training, sub.training)
        if sub.affects_speed and line.speed:
            speeds.append(line.speed)
    out = {k: round(v, 1) for k, v in total.items()}
    out.update(width=D.fmt(width), org=round(sum(orgs) / len(orgs), 1) if orgs else 0,
               speed=round(min(speeds), 1) if speeds else None, training_days=D.fmt(training))
    if unknown:
        out["unknown_units"] = unknown
    if missing:
        out["no_equipment_for"] = sorted(missing)
    return {"totals": out, "lines": lines}


def _shape(t: Template) -> str:
    counts: dict[str, int] = {}
    for kind, _x, _y in t.regiments:
        counts[kind] = counts.get(kind, 0) + 1
    text = " + ".join(f"{n} {k}" for k, n in counts.items()) or "no battalions"
    if t.support:
        text += "; support " + ", ".join(k for k, _y in t.support)
    return text


def _compact(totals: dict) -> str:
    return (f"w{totals['width']} soft {totals['soft_attack']} hard {totals['hard_attack']} "
            f"def {totals['defense']} brk {totals['breakthrough']} org {totals['org']} "
            f"hp {totals['hp']} speed {totals['speed']} ic {totals['cost_ic']} "
            f"mp {D.fmt(totals['manpower'])}")


def unusable(index, units: UnitData, own, sub: SubUnit) -> str | None:
    """Why a player of ``own`` cannot put ``sub`` in a division template, or None."""
    if sub.hq_only:
        return f"{sub.id} goes only in an Army HQ template"
    active = index.playset.dlcs
    if sub.dlcs and active is not None and not set(sub.dlcs) & set(active):
        return f"{sub.id} needs {' or '.join(sub.dlcs)}"
    always, techs = index.subunit_unlock(sub.id)
    if not always and not (own.techs is not None and set(techs) & own.techs):
        return f"{sub.id} is not researched" if techs else f"nothing in this playset unlocks {sub.id}"
    lacking = [n for n in sub.need if pick_equipment(index, units, own, n)[1] is None]
    if lacking:
        return f"you have no {', '.join(lacking)} for {sub.id} (research it, or design one)"
    return None


def _unlocked_units(index, units: UnitData, own) -> dict[str, list[str]]:
    from .identifiers import SUPPORT_GROUPS

    out: dict[str, list[str]] = {"battalions": [], "support": []}
    for sub in sorted(units.subs.values(), key=lambda s: s.id):
        if unusable(index, units, own, sub) is None:
            if sub.group not in SUPPORT_GROUPS:
                out["battalions"].append(sub.id)
                continue
            if sub.divisional:
                out["support"].append(sub.id)
            if sub.regimental:
                out.setdefault("regimental", []).append(sub.id)
    return out


def _live(tag: str) -> bool:
    """Whether ``set_template`` reaches this country's running game (#1233)."""
    from . import templatecmd

    return tag.upper() in templatecmd.ROUTES


@view("templates_detail", "your division templates with the designer's numbers (width, soft/hard "
                          "attack, defence, breakthrough, org, HP, speed, IC, manpower) and the "
                          "battalions you can add; id=template name for each battalion's share and "
                          "the edit_template prices")
def templates_view(ctx, ident):
    if ctx.index is None:
        return {"error": "the playset's files are not loaded"}
    own = own_save(ctx.tag, ctx)
    if own is None:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    index, units = ctx.index, load_units(ctx.index)
    templates = read_templates(own.text, own.tag)
    if not ident:
        rows = []
        listed = sorted(templates, key=lambda t: (t.obsolete, t.name))
        for t in listed[:MAX_TEMPLATES]:
            got = stats(index, units, own, t)["totals"]
            rows.append(f"{t.name}{' (obsolete)' if t.obsolete else ''}{' (locked)' if t.locked else ''}"
                        f": {_shape(t)} | {_compact(got)}")
        return {"view": "templates_detail", "army_experience": own.xp.get("army"),
                "templates": rows, "can_add": _unlocked_units(index, units, own),
                **({"not_listed": [t.name for t in listed[MAX_TEMPLATES:]]}
                   if len(listed) > MAX_TEMPLATES else {}),
                "note": "numbers are the designer's sums with the newest equipment you have, before "
                        "doctrines, research bonuses and spirits; id=<template name> for the "
                        "detail. " + ("set_template makes, copies, changes or renames a template "
                                      "now, for the designer's army experience." if _live(own.tag) else
                                      "Templates change only through the plan written before "
                                      "launch: edit_template adds battalions or support companies "
                                      "for army experience, design_division_template makes a new "
                                      "template.")}
    found = [t for t in templates if t.name.lower() == ident.strip().lower()]
    if not found:
        return {"error": f"no template {ident!r}",
                "nearest": difflib.get_close_matches(ident, [t.name for t in templates], n=6)}
    t = found[-1]
    got = stats(index, units, own, t)
    per = {k: {"soft": round(x.soft, 2), "hard": round(x.hard, 2), "defense": round(x.defense, 2),
               "breakthrough": round(x.breakthrough, 2), "speed": x.speed and round(x.speed, 2),
               "cost_ic": round(x.cost, 1), "equipment": x.equipment, **({"missing": x.missing}
                                                                         if x.missing else {})}
           for k, x in got["lines"].items()}
    columns: dict[int, list[str]] = {}
    for kind, x, _y in t.regiments:
        columns.setdefault(x, []).append(kind)
    d = units.defines
    return {"view": "templates_detail", "id": t.name, "obsolete": t.obsolete, "locked": t.locked,
            "columns": {str(k): v for k, v in sorted(columns.items())},
            "support": [k for k, _y in t.support],
            **({"regimental_support": {str(x): k for k, x, _y in t.regimental}} if t.regimental else {}),
            **({"division_cap": t.cap} if t.cap else {}),
            "template_id": t.ident[1], "totals": got["totals"], "per_sub_unit": per,
            "edit_prices": {"battalion": d.get("BASE_DIVISION_BRIGADE_CHANGE_COST"),
                            "new_column": d.get("BASE_DIVISION_BRIGADE_GROUP_COST"),
                            "support_company": d.get("BASE_DIVISION_SUPPORT_SLOT_COST"),
                            "army_experience": own.xp.get("army")}}


# --- the order ------------------------------------------------------------------------------------


def plan_edit(index, own, tag: str, args: dict) -> tuple[str, float, list[str]]:
    """``(effect, army experience, technologies to test)`` for adding to a template."""
    from .identifiers import BATTALION_GROUPS, SUPPORT_GROUPS

    name = str(args.get("template") or "")
    if not _NAME.match(name) or '"' in name:
        raise OrderError("template is the template's name as the templates_detail view shows it "
                         "(letters, digits, spaces and _-.'() only)")
    units = load_units(index)
    d = units.defines
    gone = [k for k in COST_DEFINES + GRID_DEFINES if k not in d]
    if gone:
        raise OrderError("the division designer's prices cannot be read from this playset's "
                         f"defines ({', '.join(gone)}), so what to charge is unknown")
    if own is None:
        raise OrderError("the template's layout is read from the newest save, and none has been "
                         "read yet: wait for an autosave")
    found = [t for t in read_templates(own.text, tag) if t.name == name]
    if not found:
        names = [t.name for t in read_templates(own.text, tag)]
        raise OrderError(f"you have no template {name!r}"
                         + (f" (nearest: {', '.join(difflib.get_close_matches(name, names, n=4))})"
                            if names else ""))
    if len(found) > 1:
        # has_template and add_units_to_division_template go by name: with two templates of one
        # name the game may change the other one, whose layout (and so price) is not this one's.
        raise OrderError(f"you have {len(found)} templates named {name!r}: the game cannot tell "
                         "which one to change, so rename one in the division designer first")
    template = found[0]
    if template.locked:
        raise OrderError(f"{name} is locked: the division designer does not let you edit it")
    adds = args.get("add_battalions") or []
    support = args.get("add_support") or []
    if isinstance(support, str):
        support = [support]
    if not isinstance(support, list):
        raise OrderError("add_support is a list of support company ids")
    support = [str(s) for s in support]
    if not isinstance(adds, list) or (not adds and not support):
        raise OrderError("add_battalions [{type, count}] and/or add_support [types]: nothing to add")
    if args.get("remove_battalions") or args.get("remove_support"):
        raise OrderError("removing battalions or companies has no effect in the game "
                         "(add_units_to_division_template only adds): make a new template with "
                         "design_division_template instead")
    width, height = int(d["MAX_DIVISION_BRIGADE_WIDTH"]), int(d["MAX_DIVISION_BRIGADE_HEIGHT"])
    columns: dict[int, list[str]] = {}
    for kind, x, _y in template.regiments:
        columns.setdefault(x, []).append(kind)
    techs: list[str] = []

    def unlocked(kind: str, groups) -> SubUnit:
        sub = units.subs.get(kind)
        if sub is None or sub.group not in groups or not _SAFE.match(kind):
            what = "support company" if groups is SUPPORT_GROUPS else "battalion"
            raise OrderError(f"{kind!r} is not a {what} of this playset")
        why = unusable(index, units, own, sub)
        if why:
            raise OrderError(why)
        always, enablers = index.subunit_unlock(kind)
        if not always:
            if not enablers:
                raise OrderError(f"nothing in this playset unlocks {kind}, so the harness cannot tell "
                                 "that you may use it")
            if not all(_SAFE.match(t) for t in enablers):
                raise OrderError(f"a technology that unlocks {kind} is not an id")
            tests = [f"has_tech = {t}" for t in dict.fromkeys(enablers)]
            test = tests[0] if len(tests) == 1 else "OR = { " + " ".join(tests) + " }"
            if test not in techs:
                techs.append(test)
        return sub

    cost, regiments = 0.0, []
    for item in adds:
        if not isinstance(item, dict):
            raise OrderError("each of add_battalions is {\"type\": ..., \"count\": n}")
        kind = str(item.get("type") or "")
        raw = item.get("count", 1)
        try:
            count = int(raw)
            if isinstance(raw, bool) or float(raw) != count:
                raise ValueError(raw)
        except (TypeError, ValueError):
            raise OrderError("count is a whole number") from None
        if not 1 <= count <= width * height:
            raise OrderError(f"count is 1 to {width * height}")
        sub = unlocked(kind, BATTALION_GROUPS)
        for _ in range(count):
            # Same type first, then a column of its group with room, then a new column: how a
            # player fills the grid (a column holds one group: infantry, armour, mobile, support).
            same = [x for x, ks in sorted(columns.items()) if kind in ks and len(ks) < height]
            group = [x for x, ks in sorted(columns.items()) if len(ks) < height
                     and all(units.subs.get(k) and units.subs[k].group == sub.group for k in ks)]
            if same or group:
                x = (same or group)[0]
            else:
                free = [x for x in range(width) if x not in columns]
                if not free:
                    raise OrderError(f"{name} has no room for another {kind}: every column is full "
                                     f"or holds another kind ({width} columns of {height})")
                x = free[0]
                columns[x] = []
                cost += d["BASE_DIVISION_BRIGADE_GROUP_COST"]
            columns[x].append(kind)
            regiments.append(f"{kind} = {x}")
            cost += d["BASE_DIVISION_BRIGADE_CHANGE_COST"]
    have = [k for k, _y in template.support]
    if len(set(support)) != len(support):
        raise OrderError("each support company type goes in once")
    for kind in support:
        unlocked(kind, SUPPORT_GROUPS)
        if kind in have:
            raise OrderError(f"{name} already has {kind}")
        if len(have) >= int(d["MAX_DIVISION_SUPPORT_HEIGHT"]):
            raise OrderError(f"{name}'s support column is full ({int(d['MAX_DIVISION_SUPPORT_HEIGHT'])})")
        have.append(kind)
        cost += d["BASE_DIVISION_SUPPORT_SLOT_COST"]
    parts = [f'template_name = "{name}"']
    if regiments:
        parts.append("regiments = { " + " ".join(regiments) + " }")
    if support:
        parts.append("support = { " + " ".join(f"{k} = 0" for k in support) + " }")
    effect = "add_units_to_division_template = { " + " ".join(parts) + " }"
    return effect, cost, techs


@order("edit_template",
       "Add battalions and/or support companies to one of your division templates, paying the army "
       "experience the division designer asks (5 a battalion, 20 more for a new column, 10 a "
       "support company, from the game's defines; an upper bound). template = its name, "
       "add_battalions [{type, count}], add_support [types]. Removing or swapping is not possible "
       "(no game effect does it): design_division_template makes a new template. The rule waits "
       "until you have the experience and the technologies.",
       {"template": "template name", "add_battalions": [{"type": "battalion id", "count": "n"}],
        "add_support": ["support company id"]})
def edit_template(args: dict, tag: str, index) -> list[str]:
    if index is None or not hasattr(index, "playset"):
        raise OrderError("the playset's unit files are not loaded")
    own = own_save(tag)
    effect, cost, techs = plan_edit(index, own, tag.upper(), args)
    guard = " ".join([f'has_template = "{args["template"]}"', *techs,
                      f"has_army_experience > {cost - 0.01:g}"])
    return [f"if = {{ limit = {{ {guard} }} {effect} army_experience = -{D.fmt(cost)} "
            f"{marker('edit_template', args)} }}"]
