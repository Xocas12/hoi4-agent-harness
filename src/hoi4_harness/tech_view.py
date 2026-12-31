"""The research screen's shape and your research bonuses (view ``tech``, parity 4c, R4).

A player reads this on the research screen: each folder's tree with every technology's year, what
leads to it and what it leads to, the technologies that exclude each other, which are researched,
being researched or open, the penalty for researching ahead of time, and the research bonuses
waiting to be used (from focuses, decisions and events), each with its percent, what it applies to
and how many uses are left.

* no id: your research bonuses, and how many technologies you have researched per folder;
* ``id=<technology>``: its year, cost, folder, prerequisites, what it leads to, what it excludes,
  its state for you, the years ahead at the save's date, and the bonuses that would apply;
* ``id=<folder>``: the folder's technologies by year with their state.

``id=<technology>`` also says what it does, as its tooltip on the research screen does (#1315):
its modifiers and its bonuses to unit and equipment types in the playset's words
(effect_words), what researching it runs (``on_research_complete``), and the names of what it
unlocks: equipment (non-modular ones with their base stats from ``common/units/equipment``,
labelled base stats: the screens add the country's modifiers), sub-units, buildings, designer
modules and tactics.

Another country's research is on its intel-gated ``research id=TAG`` view, and its bonuses are
on none of your screens, so ``id=TAG`` is refused here.

Where it comes from: ``common/technologies`` (``start_year``, ``research_cost``, ``folder``,
``path = { leads_to_tech }``, ``xor``, ``categories``), and the save's
``countries.<TAG>.technology`` (checked on 1.20 saves of 1942-09 and 1947-07, 12-25):

* ``technologies.<tech>``: ``level`` once researched, ``research_points`` while under way;
* ``slots.<tech>``: being researched now;
* ``limited_use_bonus={ bonus uses id name category technology ahead_reduction }``: a bonus,
  ``uses`` 1 when absent; ``category`` may repeat;
* a technology under way lists the bonuses it took in its own ``limited_use_bonus={ id }``
  (and the bonus then has ``claim``): shown as ``applied_to``;
* ``limited_use_cost_reduction_bonus={ cost_reduction uses id name }``.
"""

from __future__ import annotations

import math
import re

from . import game_calendar, hooks
from . import savescan as S

OTHER = ("another country's research bonuses are on none of your screens; its research is the "
         "research view with id=TAG, as far as your intel shows")
#: Points a technology of research_cost 1 needs (NTechnology BASE_TECH_COST) and the share each year
#: ahead of its start_year adds (BASE_YEAR_AHEAD_PENALTY_FACTOR).
BASE_TECH_COST, YEAR_AHEAD = 110.0, 2.0
_VAR = re.compile(r"(?m)^\s*(@[A-Za-z0-9_]+)\s*=\s*(-?[0-9.]+)")


def tree(index) -> dict[str, dict]:
    """technology -> {year, cost, folder, leads_to, xor, categories, prerequisites}."""
    from .event_steer import _Doc
    from .spirits import _children

    out: dict[str, dict] = {}
    for path in S.files(index, "common/technologies"):
        text = S.read(path)
        if not text:
            continue
        variables = dict(_VAR.findall(text))
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for a, b in doc.blocks(0, len(text), "technologies"):
            for tech, ta, tb in _children(doc, a, b):
                if tech.startswith("@"):
                    continue

                def value(key: str, ta=ta, tb=tb, doc=doc, variables=variables):
                    got = doc.value(ta + 1, tb, key)
                    return variables.get(got, got) if got is not None else None

                leads = []
                for x, y in doc.blocks(ta + 1, tb, "path"):
                    leads += re.findall(r"leads_to_tech\s*=\s*([A-Za-z0-9_]+)", text[x + 1:y])
                folders = []
                for x, y in doc.blocks(ta + 1, tb, "folder"):
                    found = re.search(r"\bname\s*=\s*([A-Za-z0-9_]+)", text[x + 1:y])
                    if found and found.group(1) not in folders:
                        folders.append(found.group(1))
                xor, categories = [], []
                for x, y in doc.blocks(ta + 1, tb, "xor"):
                    xor += re.findall(r"[A-Za-z0-9_]+", re.sub(r"#[^\n]*", "", text[x + 1:y]))
                for x, y in doc.blocks(ta + 1, tb, "categories"):
                    categories += re.findall(r"[A-Za-z0-9_]+", re.sub(r"#[^\n]*", "", text[x + 1:y]))
                try:
                    year = int(float(value("start_year"))) if value("start_year") else None
                except ValueError:
                    year = None
                try:
                    cost = float(value("research_cost")) if value("research_cost") else None
                except ValueError:
                    cost = None
                out[tech] = {"year": year, "cost": cost, "folder": folders[0] if folders else None,
                             "folders": folders, "leads_to": leads,
                             "xor": [t for t in xor if t != tech], "categories": categories,
                             "prerequisites": []}
    for tech, spec in out.items():
        for nxt in spec["leads_to"]:
            if nxt in out:
                out[nxt]["prerequisites"].append(tech)
    return out


#: A technology's lines that are not what it does (cost, layout, the AI's weights, links).
TECH_META = frozenset({
    "research_cost", "start_year", "is_special_project_tech", "show_effect_as_desc",
    "xp_research_type", "xp_boost_cost", "xp_research_bonus", "force_use_small_tech_layout",
    "show_equipment_icon", "sub_tech_index", "desc", "categories", "ai_will_do", "folder", "path",
    "special_project_specialization", "allow", "allow_branch", "sub_technologies",
    "ai_research_weights", "on_research_complete_limit", "XOR", "xor", "dependencies",
    "doctrine", "doctrine_name", "icon", "picture",
})
#: ``enable_*`` block -> what the look calls the things it unlocks.
UNLOCKS = {"enable_equipments": "equipment", "enable_subunits": "sub_units",
           "enable_equipment_modules": "modules", "enable_tactic": "tactics"}
#: Equipment lines that are not stats.
NOT_STATS = frozenset({"year", "priority", "visual_level", "lend_lease_cost", "is_buildable",
                       "interface_overview_category_index", "sprite", "type", "group_by",
                       "air_map_icon_frame", "is_convertable", "can_license", "picture"})


def effects(index) -> dict[str, dict]:
    """technology -> {modifiers: [(key, value)], units: [(type, [(stat, value)])],
    on_complete: [nodes], unlocks: {kind: [ids]}} from ``common/technologies`` (#1315)."""
    from .modcontext import script as P

    out: dict[str, dict] = {}
    for path in S.files(index, "common/technologies"):
        text = S.read(path)
        if not text:
            continue
        variables = dict(_VAR.findall(text))
        try:
            nodes = P.parse(text)
        except Exception:  # noqa: BLE001 - an unreadable file adds nothing
            continue
        for key, _op, body in nodes:
            if key != "technologies" or not isinstance(body, list):
                continue
            for tech, _o, spec in body:
                if not tech or tech.startswith("@") or not isinstance(spec, list):
                    continue
                one: dict = {"modifiers": [], "units": [], "on_complete": [], "unlocks": {}}
                for k, _o2, v in spec:
                    if k is None or k in TECH_META:
                        continue
                    if k in UNLOCKS:
                        ids = [x for kk, _o3, x in v if kk is None] if isinstance(v, list) else [v]
                        one["unlocks"].setdefault(UNLOCKS[k], []).extend(ids)
                    elif k == "enable_building" and isinstance(v, list):
                        building = P.text(v, "building")
                        if building:
                            level = P.text(v, "level")
                            one["unlocks"].setdefault("buildings", []).append(
                                building + (f" (level {level})" if level else ""))
                    elif k == "on_research_complete" and isinstance(v, list):
                        one["on_complete"] = v
                    elif isinstance(v, list):
                        stats = [(a, variables.get(b, b)) for a, _o3, b in v
                                 if a and isinstance(b, str)]
                        if stats:
                            one["units"].append((k, stats))
                    else:
                        one["modifiers"].append((k, variables.get(v, v)))
                out[tech] = one
    return out


def does(index, tech: str) -> dict:
    """What ``tech`` does and unlocks, in the playset's words (the ``tech id=`` look)."""
    from .effect_words import words_for

    spec = S.cached(index, "tech_effects", effects).get(tech) if index is not None else None
    if not spec:
        return {}
    words = words_for(index)
    parts = [words.modifier(k, v) for k, v in spec["modifiers"]]
    for unit, stats in spec["units"]:
        name = words.name(unit)
        if name == unit and unit.startswith("category_"):
            name = unit[len("category_"):].replace("_", " ")
        parts.append(f"{name}: " + ", ".join(words.modifier(a, b) for a, b in stats))
    parts += words.effects(spec["on_complete"])
    out: dict = {}
    if parts:
        out["does"] = "; ".join(p for p in parts if p)
    unlocks = {}
    for kind, ids in spec["unlocks"].items():
        if kind == "equipment":
            unlocks[kind] = [_equipment(index, words, e) for e in ids]
        elif kind == "buildings":
            unlocks[kind] = [words.name(b.split(" ")[0]) + b[len(b.split(" ")[0]):] for b in ids]
        else:
            unlocks[kind] = [f"{words.name(i)} ({i})" if words.name(i) != i else i for i in ids]
    if unlocks:
        out["unlocks"] = unlocks
    return out


def _equipment(index, words, ident: str) -> str:
    """``Infantry Equipment I (infantry_equipment_1): base stats soft_attack 3, ...``."""
    name = words.name(ident)
    head = f"{name} ({ident})" if name != ident else ident
    designers = getattr(index, "designers", None)
    try:
        chassis = designers().chassis if callable(designers) else {}
    except Exception:  # noqa: BLE001 - no designer data: treated as non-modular
        chassis = {}
    if ident in chassis:
        return head + ": modular (stats from the design: the designs look)"
    try:
        from .template_designer import load_units

        found = load_units(index).equipment.get(ident)
    except Exception:  # noqa: BLE001 - no unit files: the name alone
        found = None
    if found is None or not found.stats:
        return head
    stats = ", ".join(f"{k} {v:g}" for k, v in found.stats.items() if k not in NOT_STATS)
    return head + (f": base stats {stats}" if stats else "")


def claims(block: dict) -> dict[str, str]:
    """bonus id -> the technology it is already applied to: a technology under way lists the
    bonuses it took in its own ``limited_use_bonus={ id ... }`` (and the bonus has ``claim``)."""
    out: dict[str, str] = {}
    entries = block.get("technologies") if isinstance(block.get("technologies"), dict) else {}
    for tech, entry in entries.items():
        if isinstance(entry, dict) and "level" not in entry:
            for ident in S.items(entry.get("limited_use_bonus")):
                if isinstance(ident, str):
                    out[ident] = tech
    return out


def bonuses(block: dict, index) -> list[dict]:
    out = []
    taken = claims(block)
    for b in S.items(block.get("limited_use_bonus")):
        if not isinstance(b, dict):
            continue
        name = str(b.get("name") or "")
        row = {"from": (S.clean(S.name_of(index, name, name)) if index is not None else name) or "(unnamed)",
               "percent": round(100 * S.num(b.get("bonus"))), "uses": int(S.num(b.get("uses"), 1))}
        tech = taken.get(S.ident(b.get("id")))
        if tech or b.get("claim") is not None:
            row["applied_to"] = tech or "a technology under way"
        cats = [str(c) for c in S.items(b.get("category")) if isinstance(c, str)]
        if cats:
            row["categories"] = cats
        techs = [str(t) for t in S.items(b.get("technology")) if isinstance(t, str)]
        if techs:
            row["technologies"] = techs
        if b.get("ahead_reduction") is not None:
            row["years_ahead_reduction"] = S.num(b.get("ahead_reduction"))
        out.append(row)
    for b in S.items(block.get("limited_use_cost_reduction_bonus")):
        if isinstance(b, dict):
            name = str(b.get("name") or "")
            out.append({"from": (S.clean(S.name_of(index, name, name)) if index is not None else name),
                        "cost_reduction_percent": round(100 * S.num(b.get("cost_reduction"))),
                        "uses": int(S.num(b.get("uses"), 1))})
    return out


def applying(own: list[dict], tech: str, spec: dict) -> list[dict]:
    """The research bonuses ``tech`` would take: not one another technology holds."""
    return [b for b in own if (set(b.get("categories", [])) & set(spec["categories"])
                               or tech in b.get("technologies", []))
            and b.get("applied_to") in (None, tech)]


def _states(block: dict) -> tuple[set[str], set[str]]:
    entries = block.get("technologies") if isinstance(block.get("technologies"), dict) else {}
    done = {t for t, e in entries.items() if isinstance(e, dict) and "level" in e}
    slots = block.get("slots") if isinstance(block.get("slots"), dict) else {}
    return done, {t for t in slots if t != "empty"}


def _state(tech: str, spec: dict, done: set[str], busy: set[str]) -> str:
    if tech in done:
        return "researched"
    if tech in busy:
        return "researching"
    if any(x in done or x in busy for x in spec.get("xor", [])):
        return "excluded by an alternative you took"
    prereq = spec.get("prerequisites") or []
    if not prereq or any(p in done for p in prereq):
        return "open"
    return "locked: research a prerequisite first"


def save_date(text: str) -> str | None:
    found = re.search(r'(?m)^date\s*=\s*"?(\d+\.\d+\.\d+)', text[:4096])
    return found.group(1) if found else None


def days_ahead(year: int | None, date: str | None) -> int:
    """Days until 1 January of a technology's ``year``, 0 once it has come. The engine counts the
    penalty by these days, not by whole years (0xb23d60 in 1.20.2.1, #1089)."""
    now = game_calendar.parse(date) if date else None
    if not year or not now:
        return 0
    return max(0, game_calendar.ymd_number(year, 1, 1) - game_calendar.ymd_number(*now))


def points_needed(cost: float, ahead_days: float) -> float:
    """Research points a technology needs that is ``ahead_days`` ahead of its time."""
    return cost * BASE_TECH_COST * (1 + YEAR_AHEAD * max(0.0, ahead_days) / game_calendar.YEAR_DAYS)


def days_left(cost: float, ahead_days: float, done: float, per_day: float) -> int:
    """Days until ``done`` points, growing by ``per_day``, reach what is needed: the need itself
    falls day by day while the technology is ahead of its time."""
    ahead_days = max(0.0, ahead_days)
    falls = cost * BASE_TECH_COST * YEAR_AHEAD / game_calendar.YEAR_DAYS
    days = (points_needed(cost, ahead_days) - done) / (per_day + falls)
    if days > ahead_days:
        days = (cost * BASE_TECH_COST - done) / per_day
    return max(0, math.ceil(days))


def slots(block: dict, text: str, span: tuple[int, int] | None) -> list[dict]:
    """The research slots in the screen's order, from 1: ``technology``, ``points`` so far and
    ``points_per_day``, or ``empty`` and the points it saved. ``span`` is the country's block in
    ``text``: a parsed ``slots`` block folds its empty slots into one key and loses the order."""
    from . import industry_save as save

    tech = save.find(text, "technology", 2, *span) if span else None
    found = save.find(text, "slots", 3, *tech) if tech else None
    if found is None:
        return []
    entries = block.get("technologies") if isinstance(block.get("technologies"), dict) else {}
    out = []
    for n, (name, body) in enumerate(save.parse(text, found[0] + 1, found[1]), 1):
        if name == "empty":
            out.append({"slot": n, "empty": True,
                        "saved_points": round(save.num(save.get(body, "points")), 1)})
            continue
        entry = entries.get(name) if isinstance(entries.get(name), dict) else {}
        out.append({"slot": n, "technology": str(name),
                    "points": round(S.num(entry.get("research_points")), 1),
                    "points_per_day": round(save.num(save.get(body, "points_factor")), 2)})
    return out


def price(spec: dict, date: str | None, applies: list[dict]) -> dict:
    """What the screen says a technology costs today: the points, how far ahead of its time it is
    and the penalty for it, less what a bonus that applies takes off."""
    ahead = days_ahead(spec.get("year"), date)
    if not spec.get("cost"):
        return {"years_ahead": round(ahead / 365, 2)}
    less = max((b.get("years_ahead_reduction") or 0 for b in applies), default=0)
    paid = max(0.0, ahead - 365 * less)
    return {"years_ahead": round(ahead / 365, 2),
            **({"ahead_penalty": f"+{YEAR_AHEAD * paid / 365:.0%}"} if ahead else {}),
            "points_needed_today": round(points_needed(spec["cost"], paid))}


def view(scan: S.SaveScan, index, me: str, ident: str | None) -> dict:
    me = me.upper()
    block = scan.country(me, "technology") or {}
    done, busy = _states(block)
    techs = S.cached(index, "tech_tree", tree) if index is not None else {}
    own_bonuses = bonuses(block, index)
    if ident and ident.strip().upper() == me:
        ident = None                   # your own tag: your own research screen
    if ident:
        key = ident.strip()
        if key in techs:
            spec = techs[key]
            applies = applying(own_bonuses, key, spec)
            return {"view": "tech", "technology": key, "name": S.clean(S.name_of(index, key, key)),
                    "year": spec["year"], "cost": spec["cost"], "folder": spec["folder"],
                    **({"also_in_folders": spec["folders"][1:]} if spec.get("folders", [])[1:] else {}),
                    "prerequisites": spec["prerequisites"], "leads_to": spec["leads_to"],
                    "excludes": spec["xor"], "categories": spec["categories"],
                    "state": _state(key, spec, done, busy), **price(spec, save_date(scan.text), applies),
                    "bonuses_that_apply": applies, **does(index, key)}
        folder = {t: s for t, s in techs.items() if key in s.get("folders", [])}
        if folder:
            rows = sorted(folder.items(), key=lambda kv: (kv[1].get("year") or 0, kv[0]))
            return {"view": "tech", "folder": key, "technologies": [
                {"technology": t, "year": s.get("year"), "state": _state(t, s, done, busy)} for t, s in rows]}
        if scan.has_country(key.upper()) and key.upper() != me:
            return {"error": OTHER}
        return {"error": f"no technology or folder {ident!r} in the playset"}
    by_folder: dict[str, list[int]] = {}
    for tech, spec in techs.items():
        for name in spec.get("folders", []):  # a technology in no folder is on no screen
            counts = by_folder.setdefault(name, [0, 0])
            counts[1] += 1
            if tech in done:
                counts[0] += 1
    return {"view": "tech", "country": me, "research_bonuses": own_bonuses,
            "researching": sorted(busy),
            "researched_by_folder": {f: f"{d} of {n}" for f, (d, n) in sorted(by_folder.items())},
            "note": "id=<technology> for its year, prerequisites, what it leads to and excludes, and "
                    "which bonuses apply; id=<folder> for a folder's tree by year. Researching ahead "
                    "of a technology's year costs more, counted by the day: +200% a year ahead, "
                    "falling as its year comes near; the slots are the "
                    "research_slots view. applied_to: the bonus "
                    "is already taken by that technology under way. With some DLC the screen shows "
                    "one folder of a pair (air_techs_folder or bba_air_techs_folder, naval_folder or "
                    "mtgnavalfolder, armour_folder or nsb_armour_folder): the other stays at 0."}


@hooks.view("tech", "the research tree and your research bonuses: no id: bonuses (percent, what for, "
                    "uses) and researched per folder; id=technology: year, cost, prerequisites, leads "
                    "to, excludes, state, years ahead, points needed, bonuses that apply; "
                    "id=folder: its tree by year")
def tech_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    return view(scan, ctx.index, ctx.tag, ident)


def _register() -> None:
    try:
        from . import world_file
    except ImportError:  # pragma: no cover
        return
    from .armies_view import own_page

    world_file.register_page("you/tech.md", own_page(
        "Research tree and bonuses", "tech", "Your research bonuses and the tree (look view=tech)."))


_register()
