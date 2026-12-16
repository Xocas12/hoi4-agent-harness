"""Special projects, raids and nuclear weapons as their screens show them (views
``special_projects``, ``raids``, ``nukes``), and the AI's raid targets (order ``raid_priority``).

``world_full.view_projects`` already lists the facilities and active projects. A player on the
special projects screen also reads what each project is (specialisation, complexity, parents,
what unlocks it, what it gives), the prototype rewards it has rolled, and whether a reward choice
waits; on the raids screen the raid types with their command power and preparation time, the
raids under way and those detected against them; on the top bar the nuclear bombs, and on the
map their reactors.

Where it comes from (checked 12-16 on a 1.20 autosave of 1939 and the 1.20 install):

* ``countries.<TAG>.program_status``: ``project_pool.project.<id>`` (``start``, ``completed``,
  ``progress.prototype_state.project_progress`` in percent, ``iterations``, ``history`` of
  prototype rewards, the last with ``option=undefined`` while a choice waits), ``program`` (one per
  facility: ``building``, ``province``, ``project``, ``scientist.scientist``), ``breakthrough``;
* ``common/special_projects/projects/*.txt``: ``specialization``, ``complexity``,
  ``prototype_time``, ``special_project_parent``, ``available``, ``resource_cost``,
  ``project_output``; names are the project id's localisation;
* top-level ``raids.countries``: one entry per country (``tag``), its ``raid_instance`` list
  (``type``, ``phase``, ``outcome``, ``target``, ``raid_source``, ``detected``,
  ``victim_country``); ``common/raids/*.txt`` ``types = { <id> = { category command_power
  days_to_prepare unit_requirements essential_equipment launchable ... } }`` and
  ``categories/*.txt``; names ``raid_type_<id>`` and ``raid_category_<id>``;
* ``countries.<TAG>.nukes = { { amount nukes_ready } { amount nukes_ready } }``: two entries,
  read as fission then thermonuclear bombs, the order of the two production defines
  (NUCLEAR_BOMB_PRODUCTION_SCALE, THERMONUCLEAR_BOMB_PRODUCTION_SCALE) and of the ``nuke_type``
  values in common/raids/_documentation.md. Both were 0 in every save at hand, so the order is
  not proven by a save; ``common/buildings`` (``nuclear_reactor = yes``) for the reactors and
  their country modifiers; the save's ``states.<id>.buildings`` for where they stand.

Never another country's projects, raids or bombs: none of these screens shows them.
"""

from __future__ import annotations

import re

from . import hooks
from . import savescan as S
from .baked_effects import _marker
from .event_steer import _Doc, _flat
from .spirits import _children

NUKE_TYPES = ("nuclear_bomb", "thermonuclear_bomb")

REFUSED = {
    "launch_nuke": (
        "a player drops a bomb through a nuclear raid: 20 command power, 30 days of preparation, "
        "10 strategic bombers (or a rocket site), at war with the target "
        "(common/raids/nuclear_raids.txt). The launch_nuke effect skips all of it. Weight the "
        "AI's raids with raid_priority instead; it launches its own nuclear strikes when it may"),
    "start_raid": (
        "no effect creates a raid: the raids screen picks units, a source and a target. "
        "raid_priority weights the game's AI raids against a country"),
    "start_special_project": (
        "no effect starts a project in a facility (complete_special_project finishes one at "
        "once, skipping the prototype time); prefer_special_project makes the AI start it in "
        "the next free facility of its kind"),
    "choose_prototype_reward": (
        "complete_prototype_reward_option runs in a SPECIAL_PROJECT scope, which no country "
        "effect reaches; the AI picks rewards by their ai_will_do"),
}


# --- game files -----------------------------------------------------------------------------


def _project_defs(index) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for path in S.files(index, "common/special_projects/projects"):
        text = S.read(path)
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for ident, a, b in _children(doc, -1, len(text)):
            def inner(key: str, limit: int = 400, a=a, b=b, doc=doc) -> str:
                return S.inner(doc, a, b, key, limit)
            out[ident] = {"specialization": (doc.value(a + 1, b, "specialization") or "")
                          .replace("specialization_", ""),
                          "complexity": (doc.value(a + 1, b, "complexity") or "").split(".")[-1],
                          "prototype_time": (doc.value(a + 1, b, "prototype_time") or "").split(".")[-1],
                          "parents": inner("special_project_parent").split(),
                          "available": inner("available"), "cost": inner("resource_cost", 200),
                          "output": inner("project_output", 600)}
    return out


def _raid_defs(index) -> tuple[dict[str, dict], dict[str, dict]]:
    types: dict[str, dict] = {}
    categories: dict[str, dict] = {}
    for path in S.files(index, "common/raids"):
        text = S.read(path)
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for top, (a, b) in [("types", x) for x in doc.blocks(0, len(text), "types")] + \
                           [("categories", x) for x in doc.blocks(0, len(text), "categories")]:
            for ident, ia, ib in _children(doc, a, b):
                def inner(key: str, limit: int = 300, ia=ia, ib=ib, doc=doc) -> str:
                    return S.inner(doc, ia, ib, key, limit)
                if top == "categories":
                    categories[ident] = {"intel": doc.value(ia + 1, ib, "intel_source") or "",
                                         "available": inner("available"), "visible": inner("visible")}
                    continue
                types[ident] = {
                    "category": doc.value(ia + 1, ib, "category") or "",
                    "command_power": doc.value(ia + 1, ib, "command_power"),
                    "days_to_prepare": doc.value(ia + 1, ib, "days_to_prepare"),
                    "units": inner("unit_requirements", 200),
                    "essential": inner("essential_equipment", 150),
                    "targets": inner("target_type", 150) or inner("target_types", 150),
                    "launchable": inner("launchable"), "available": inner("available"),
                    "visible": inner("visible"), "allowed": inner("allowed", 200),
                    "once": doc.value(ia + 1, ib, "fire_only_once") == "yes",
                    # the documented default is nuclear_bomb (common/raids/_documentation.md)
                    "nuke_type": doc.value(ia + 1, ib, "nuke_type") or ""}
    _expand_triggers(index, types)
    return types, categories


def _expand_triggers(index, types: dict[str, dict]) -> None:
    """A type whose ``allowed`` or ``visible`` calls a scripted trigger (``is_literally_china =
    yes``) gets that trigger's body added under ``who``, one level deep, so _for_me sees the tags
    it names."""
    called = {name for d in types.values()
              for name in re.findall(r"\b([A-Za-z0-9_]+)\s*=\s*yes\b", d["allowed"] + " " + d["visible"])}
    if not called:
        return
    bodies: dict[str, str] = {}
    for path in S.files(index, "common/scripted_triggers"):
        text = S.read(path)
        for m in re.finditer(r"(?m)^([A-Za-z0-9_]+)\s*=\s*\{", text):
            if m.group(1) in called and m.group(1) not in bodies:
                depth, i = 1, m.end()
                while i < len(text) and depth:
                    depth += {"{": 1, "}": -1}.get(text[i], 0)
                    i += 1
                bodies[m.group(1)] = _flat(text[m.end():i - 1], 2000)
    for d in types.values():
        names = re.findall(r"\b([A-Za-z0-9_]+)\s*=\s*yes\b", d["allowed"] + " " + d["visible"])
        d["who"] = " ".join(bodies[n] for n in names if n in bodies)


def _reactor_buildings(index) -> dict[str, str]:
    """Buildings with ``nuclear_reactor = yes`` -> their country modifiers."""
    out: dict[str, str] = {}
    for path in S.files(index, "common/buildings"):
        text = S.read(path)
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for a, b in doc.blocks(0, len(text), "buildings"):
            for ident, ba, bb in _children(doc, a, b):
                if doc.value(ba + 1, bb, "nuclear_reactor") == "yes":
                    found = doc.blocks(ba + 1, bb, "country_modifiers")
                    out[ident] = _flat(text[found[0][0] + 1:found[0][1]], 300) if found else ""
    return out


def _province_states(index) -> dict[str, str]:
    out = {}
    for info in (getattr(index, "states", None) or {}).values():
        for province in getattr(info, "provinces", ()):
            out[str(province)] = f"{info.name} ({info.id})"
    return out


# --- special projects -----------------------------------------------------------------------


def _status(project: dict) -> str:
    if project.get("completed") == "yes":
        return "completed"
    return "in progress" if project.get("start") == "yes" else "not started"


def _progress(project: dict) -> dict:
    progress = project.get("progress") if isinstance(project.get("progress"), dict) else {}
    proto = progress.get("prototype_state") if isinstance(progress.get("prototype_state"), dict) else {}
    out = {"progress_pct": round(S.num(proto.get("project_progress")), 1),
           "iterations": int(S.num(proto.get("iterations")))}
    history = [h for h in S.items(project.get("history")) if isinstance(h, dict)]
    rewards = [str(h.get("prototype_reward")) for h in history
               if h.get("prototype_reward") not in (None, "undefined")]
    if rewards:
        out["rewards_rolled"] = rewards[-4:]
    if history and history[-1].get("option") == "undefined":
        out["reward_choice_waiting"] = True
    return out


def special_projects(scan: S.SaveScan, index, me: str, ident: str | None) -> dict:
    status = scan.country(me, "program_status")
    if not isinstance(status, dict):
        return {"view": "special_projects", "country": me, "projects": None,
                "note": "no special projects in the save for your country (the feature needs "
                        "the DLC, or the save has none)"}
    pool = (status.get("project_pool") or {}).get("project") or {}
    pool = pool if isinstance(pool, dict) else {}
    defs = S.cached(index, "special_projects", _project_defs) if index is not None else {}
    if ident:
        if ident not in pool and ident not in defs:
            return {"error": f"no special project {ident!r}; open special_projects without an id"}
        d = defs.get(ident, {})
        names = S.loc(index, {ident, f"{ident}_desc", *d.get("parents", [])}) if index else {}
        out = {"view": "special_projects", "id": ident,
               "name": S.clean(names.get(ident, "")) or ident,
               "description": S.cut(S.clean(names.get(f"{ident}_desc", "")), 400),
               **{k: v for k, v in d.items() if v and k != "parents"},
               "needs_first": [S.clean(names.get(p, "")) or p for p in d.get("parents", [])]}
        if ident in pool:
            out["status"] = _status(pool[ident])
            out.update(_progress(pool[ident]))
        return out
    chars = scan.characters()
    states = S.cached(index, "province_states", _province_states) if index is not None else {}
    facilities = []
    for program in S.items(status.get("program")):
        if not isinstance(program, dict):
            continue
        sci = program.get("scientist") if isinstance(program.get("scientist"), dict) else {}
        char = chars.get(S.ident(sci.get("scientist"))) if sci.get("scientist") else {}
        one = {"facility": str(program.get("building", "")), "province": str(program.get("province", "")),
               "project": program.get("project") or None}
        where = states.get(one["province"])
        if where:
            one["state"] = where
        if char:
            from .world_full import _scientist, person

            one["scientist"] = {"name": S.name_of(index, str(char.get("name", "")),
                                                  person(char.get("token"))), **_scientist(char)}
        if program.get("unread_prototype_rewards") not in (None, "0"):
            one["unread_rewards"] = int(S.num(program.get("unread_prototype_rewards")))
        facilities.append(one)
    active, done, idle = [], [], []
    for pid, project in pool.items():
        if not isinstance(project, dict):
            continue
        state = _status(project)
        if state == "in progress":
            active.append({"id": pid, **_progress(project)})
        elif state == "completed":
            done.append(pid)
        else:
            idle.append(pid)
    names = S.loc(index, {*pool, *(f.get("facility", "") for f in facilities)}) if index else {}

    def n(pid: str) -> str:
        return S.clean(names.get(pid, "")) or pid

    for row in active:
        row["name"] = n(row["id"])
        d = defs.get(row["id"], {})
        row.update({k: d[k] for k in ("specialization", "complexity") if d.get(k)})
    for f in facilities:
        f["facility"] = n(f["facility"])
        if f.get("project"):
            f["project"] = n(str(f["project"]))
    by_spec: dict[str, list[str]] = {}
    for pid in idle:
        by_spec.setdefault(defs.get(pid, {}).get("specialization") or "other", []).append(pid)
    return {"view": "special_projects", "country": me, "facilities": facilities,
            "in_progress": active, "completed": [n(p) for p in done],
            "not_started_ids": {k: v for k, v in sorted(by_spec.items())},
            "breakthrough_points": {k.replace("specialization_", ""): int(S.num(v))
                                    for k, v in (status.get("breakthrough") or {}).items()},
            "note": "not_started_ids are every project the game lists for you, open or not; "
                    "id=<project id> shows what one needs and gives",
            "orders": {k: f"refused: {v}" for k, v in REFUSED.items()
                       if k in ("start_special_project", "choose_prototype_reward")}}


# --- raids ----------------------------------------------------------------------------------


def _raid_row(index, ident: str, d: dict) -> dict:
    return {"id": ident, "category": d["category"],
            **({"command_power": float(d["command_power"])} if _isnum(d["command_power"]) else {}),
            **({"days_to_prepare": int(float(d["days_to_prepare"]))}
               if _isnum(d["days_to_prepare"]) else {}),
            **({"needs": S.cut(" ".join(x for x in (d["units"], d["essential"]) if x), 220)}
               if d["units"] or d["essential"] else {})}


def _isnum(value) -> bool:
    try:
        float(value)
    except (TypeError, ValueError):
        return False
    return True


def _for_me(d: dict, me: str) -> bool:
    """A raid type meant for some other country (its ``allowed`` or ``visible`` names tags, not
    ours) is left out."""
    said = " ".join((d.get("allowed", ""), d.get("visible", ""), d.get("who", "")))
    tags = set(re.findall(r"(?:original_tag|tag)\s*=\s*([A-Z][A-Z0-9]{2})\b", said))
    return not tags or me in tags


def _instances(scan: S.SaveScan) -> list[tuple[str, dict]]:
    top = scan.top("raids") or {}
    out = []
    for entry in S.items(top.get("countries")):
        if isinstance(entry, dict) and entry.get("tag"):
            for raid in S.items(entry.get("raid_instance")):
                if isinstance(raid, dict):
                    out.append((str(entry["tag"]), raid))
    return out


def _instance(raid: dict) -> dict:
    target = raid.get("target") if isinstance(raid.get("target"), dict) else {}
    building = target.get("building") if isinstance(target.get("building"), dict) else {}
    where = (f"{building.get('template')} at province {building.get('location')}" if building
             else f"province {target.get('province')}" if target.get("province") else "?")
    source = raid.get("raid_source") if isinstance(raid.get("raid_source"), dict) else {}
    out = {"type": raid.get("type"), "phase": raid.get("phase"), "target": where,
           "victim": raid.get("victim_country")}
    if raid.get("outcome"):
        out["outcome"] = raid.get("outcome")
    if source:
        out["from"] = f"{source.get('type')} at province {source.get('province')}"
    if raid.get("end_date"):
        out["ended"] = raid.get("end_date")
    return out


def raids(scan: S.SaveScan, index, me: str, ident: str | None) -> dict:
    types, categories = S.cached(index, "raids", _raid_defs) if index is not None else ({}, {})
    if ident:
        if ident not in types:
            return {"error": f"no raid type {ident!r}; open raids without an id for the list"}
        d = types[ident]
        names = S.loc(index, {f"raid_type_{ident}", f"raid_category_{d['category']}"})
        cat = categories.get(d["category"], {})
        return {"view": "raids", **_raid_row(index, ident, d),
                "name": S.clean(names.get(f"raid_type_{ident}", "")) or ident,
                "category_name": S.clean(names.get(f"raid_category_{d['category']}", "")),
                "targets": d["targets"], "launch_needs": d["launchable"], "visible_when": d["visible"],
                "available_when": " ".join(x for x in (cat.get("available", ""), d["available"]) if x),
                "once_only": d["once"], **({"nuke_type": d["nuke_type"]} if d["nuke_type"] else {}),
                "detected_by": f"{cat.get('intel', '?')} intel"}
    found = _instances(scan)
    mine = [_instance(r) for tag, r in found if tag == me]
    against = [{"by": tag, **_instance(r)} for tag, r in found
               if tag != me and str(r.get("victim_country")) == me and r.get("detected") == "yes"]
    rows = [_raid_row(index, i, d) for i, d in sorted(types.items()) if _for_me(d, me)]
    names = S.loc(index, {f"raid_type_{r['id']}" for r in rows}) if index else {}
    for row in rows:
        row["name"] = S.clean(names.get(f"raid_type_{row['id']}", "")) or row["id"]
    return {"view": "raids", "country": me, "your_raids": mine[-15:],
            "detected_raids_against_you": against[-15:], "raid_types": rows,
            "note": "a raid type shows on the raids screen only when its category and type are "
                    "visible and available (DLC, technology, a completed project); id=<raid type> "
                    "shows its conditions",
            "orders": {"raid_priority": "weights the game's AI raids against a country",
                       **{k: f"refused: {v}" for k, v in REFUSED.items()
                          if k in ("start_raid", "launch_nuke")}}}


# --- nukes ----------------------------------------------------------------------------------


def _reactors(scan: S.SaveScan, me: str, kinds) -> list[dict]:
    """``states.<id>.buildings.<reactor>`` in states the country owns."""
    text = scan.text
    start = text.find("\nstates={")
    if start < 0:
        return []
    end = text.find("\nequipments={", start)
    end = end if end > 0 else len(text)
    out = []
    for kind in kinds:
        needle = f"\n\t\t\t{kind}={{"
        at = text.find(needle, start, end)
        while at >= 0:
            head = text.rfind("\n\t", start, at)
            while head >= 0 and not re.match(r"\n\t\d+=\{", text[head:head + 12]):
                head = text.rfind("\n\t", start, head)
            if head >= 0:
                state = re.match(r"\n\t(\d+)=", text[head:head + 12]).group(1)
                tail = text.find("\n\t}", at, end)
                owner = re.search(r'\n\t\towner="([A-Z0-9]{3})"', text[at:tail if tail > 0 else end])
                level = re.search(r"level=(\d+)", text[at:at + 200])
                if owner and owner.group(1) == me:
                    out.append({"building": kind, "state": int(state),
                                "level": int(level.group(1)) if level else 1})
            at = text.find(needle, at + 1, end)
    return out


def nukes(scan: S.SaveScan, index, me: str) -> dict:
    block = scan.country(me, "nukes") or {}
    stocks = [e for e in S.items(block) if isinstance(e, dict)]
    held = {}
    for kind, entry in zip(NUKE_TYPES, stocks, strict=False):
        held[kind] = {"amount": int(S.num(entry.get("amount"))),
                      "ready": int(S.num(entry.get("nukes_ready")))}
    buildings = S.cached(index, "reactor_buildings", _reactor_buildings) if index is not None else {}
    kinds = list(buildings) or ["nuclear_reactor", "nuclear_reactor_heavy_water"]
    pool = ((scan.country(me, "program_status") or {}).get("project_pool") or {}).get("project") or {}
    pool = pool if isinstance(pool, dict) else {}
    projects = {}
    for pid in ("sp_nuclear_reactor", "sp_nuclear_bomb", "sp_thermo_nuclear_bomb", "sp_nuclear_warheads"):
        if isinstance(pool.get(pid), dict):
            projects[pid] = {"status": _status(pool[pid]), **_progress(pool[pid])}
    types, _cats = S.cached(index, "raids", _raid_defs) if index is not None else ({}, {})
    strikes = [{**_raid_row(index, i, d), "bomb": d.get("nuke_type") or "nuclear_bomb"}
               for i, d in sorted(types.items()) if d.get("category") == "nuclear_raids"]
    return {"view": "nukes", "country": me,
            "bombs": held or "the save has no nukes block for your country",
            "bombs_note": "first entry read as fission bombs, second as thermonuclear (the save "
                          "does not name them; see projects_raids docstring)",
            "reactors": _reactors(scan, me, kinds),
            "reactor_effects": buildings,
            "projects": projects,
            "strikes": strikes,
            "how": "bombs come from nuclear_production (one bomb per NUCLEAR_BOMB_PRODUCTION_SCALE "
                   "= 2555 days per point; a reactor multiplies it); they are dropped through a "
                   "nuclear raid once sp_nuclear_bomb is completed (raid category nuclear_raids)",
            "orders": {"launch_nuke": f"refused: {REFUSED['launch_nuke']}",
                       "raid_priority": "weights the game's AI raids (nuclear ones too) against a country"}}


# --- the views and the order ----------------------------------------------------------------


def _scan(ctx):
    scan = S.of(ctx)
    return scan if scan.text else None


_NO_SAVE = {"error": "no save has been read yet (the game autosaves monthly)"}


@hooks.view("special_projects", "your special project facilities with their project, scientist "
                                "and pending reward, projects in progress (percent, rewards "
                                "rolled), completed and not started, breakthrough points; "
                                "id=project id: what it needs and gives")
def special_projects_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = _scan(ctx)
    return special_projects(scan, ctx.index, ctx.tag, ident) if scan else dict(_NO_SAVE)


@hooks.view("raids", "your raids under way and ended, raids detected against you, the raid types "
                     "open to your country with command power, preparation days and what each "
                     "needs; id=raid type: its targets and conditions")
def raids_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = _scan(ctx)
    return raids(scan, ctx.index, ctx.tag, ident) if scan else dict(_NO_SAVE)


@hooks.view("nukes", "your nuclear bombs (held and ready), reactors and where they stand, the "
                     "nuclear projects' progress and the nuclear strike raids")
def nukes_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = _scan(ctx)
    return nukes(scan, ctx.index, ctx.tag) if scan else dict(_NO_SAVE)


_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")


@hooks.order("raid_priority",
             "Weight the game's AI raids (air, paratrooper, nuclear, land) against a country: "
             "value is a percent change of the chance it picks that country's targets (200 = "
             "+200%, -50 = -50%). The AI still pays each raid's command power, preparation and "
             "units, and launches only what the game lets it.",
             {"type": "object", "properties": {
                 "target": {"type": "string", "description": "A country tag, e.g. GER."},
                 "value": {"type": "number", "minimum": -100, "maximum": 500}},
              "required": ["target", "value"]})
def raid_priority(args: dict, tag: str, index) -> list[str]:
    target = str(args.get("target") or "").upper()
    if not _TAG.match(target):
        raise hooks.OrderError(f"target {args.get('target')!r} is not a country tag")
    if target == tag.upper():
        raise hooks.OrderError("the target is your own country")
    tags = getattr(index, "tags", None)
    if tags and target not in tags and not re.match(r"^D\d{2}$", target):
        raise hooks.OrderError(f"there is no country {target} in this game")
    try:
        value = float(args.get("value"))
    except (TypeError, ValueError):
        raise hooks.OrderError(f"value is a number, got {args.get('value')!r}") from None
    if not -100 <= value <= 500:
        raise hooks.OrderError("value is a percent between -100 and 500")
    value = round(value)       # ai_strategy values are whole numbers (a save stores them so)
    mark = _marker("raid_priority", {"target": target, "value": value})
    return [f"if = {{ limit = {{ country_exists = {target} }} add_ai_strategy = {{ type = "
            f"raid_target_country id = {target} value = {value} }} {mark} }}"]


# --- special project preference ------------------------------------------------------------------
# A project's ai_will_do (common/special_projects/projects/documentation.md:142-148: "AI weight
# modifier for this project ... current Project scope - FROM = country") decides which project the
# AI starts in a free facility. The order sets the country flag llmb_sp_<project>; the mod
# overrides the project files with copies in which every project's ai_will_do gets
# ``modifier = { add = 1000 FROM = { has_country_flag = llmb_sp_<project> } }``: the flagged
# project is started first, in the next facility of its specialisation that is free, with a
# scientist the AI picks, taking the prototype time and resources the game charges. The patch is
# the same for every plan, so the live channel can set the flag with no new file.

PROJECT_FOLDER = "common/special_projects/projects"
PROJECT_FLAG = "llmb_sp_"
_ID = re.compile(r"^[A-Za-z0-9_]{1,80}$")


def project_patch(text: str) -> str:
    doc = _Doc(text, strict=False)
    edits: list[tuple[int, str]] = []
    for ident, a, b in _children(doc, -1, len(text)):
        if not _ID.match(ident):
            continue
        mod = f"modifier = {{ add = 1000 FROM = {{ has_country_flag = {PROJECT_FLAG}{ident} }} }}"
        ai = doc.blocks(a + 1, b, "ai_will_do")
        if ai:
            edits.append((ai[0][1], f" {mod} "))
        else:
            edits.append((b, f"\tai_will_do = {{ base = 1 {mod} }}\n"))
    for pos, insert in sorted(edits, key=lambda e: -e[0]):
        text = text[:pos] + insert + text[pos:]
    return text


def project_files(index, tag: str) -> dict[str, str]:
    """Every project file of the playset, patched (plan-independent: live-channel ready)."""
    if index is None or getattr(index, "playset", None) is None:
        return {}
    from . import industry_files as files

    out = {}
    for rel, path in files.source_files(index, PROJECT_FOLDER).items():
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        out[rel] = hooks.patched_header("projects_raids", tag) + project_patch(text)
    return out


@hooks.order("prefer_special_project",
             "Start this special project next: the AI starts it in the next free facility of its "
             "specialisation, with the scientist it picks, paying the prototype time and resources "
             "the game charges (the project must be available to you: parents done, DLC, "
             "conditions). clear: true drops it. Project ids are in the special_projects view.",
             {"type": "object", "properties": {"project": {"type": "string"},
                                               "clear": {"type": "boolean"}},
              "required": ["project"]})
def prefer_special_project(args: dict, tag: str, index) -> list[str]:
    project = str(args.get("project") or "")
    if not _ID.match(project):
        raise hooks.OrderError(f"project {project!r} is not a project id")
    if index is not None and getattr(index, "playset", None) is not None:
        known = _project_defs(index)
        if known and project not in known:
            raise hooks.OrderError(f"there is no special project {project} in this playset")
    if args.get("clear"):
        return [f"clr_country_flag = {PROJECT_FLAG}{project}"]
    return [f"set_country_flag = {PROJECT_FLAG}{project}"]


@hooks.mod_files
def special_project_files(index, tag: str, plan: dict, refused: list) -> dict[str, str]:
    wanted = any(isinstance(a, dict) and a.get("name") == "prefer_special_project"
                 for rule in (plan or {}).get("rules") or [] for a in (rule or {}).get("do") or [])
    return project_files(index, tag) if wanted else {}


def live_mod_files(index, tag: str) -> dict[str, str]:
    """The files the live channel's project op needs in place before launch."""
    return project_files(index, tag)


# --- the live channel (Track 5's mb_ops collects LIVE_OPS) ----------------------------------------


def _live_raid(tag: str, args: dict) -> str:
    return " ".join(raid_priority(args, tag, None))


def _live_ops():
    from .domain_glue import LiveOp

    return [LiveOp("raid_priority", {"target": {"type": "string"},
                                     "value": {"type": "number", "minimum": -100, "maximum": 500}},
                   _live_raid, "weight the AI's raids against a country (add_ai_strategy, "
                               "raid_target_country): no file needed, it takes effect at once"),
            LiveOp("prefer_special_project", {"project": {"type": "string"},
                                              "clear": {"type": "boolean"}},
                   lambda tag, args: " ".join(prefer_special_project(args, tag, None)),
                   "start this project next (needs live_mod_files installed)")]


LIVE_OPS = _live_ops()
