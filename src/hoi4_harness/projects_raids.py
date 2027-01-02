"""Special projects, raids and nuclear weapons as their screens show them (views
``special_projects``, ``raids``, ``nukes``), and the three orders a player's choices on those
screens come down to: ``raid_priority`` (which country the AI's raids go at),
``prefer_special_project`` (which project the next free facility starts) and
``prefer_prototype_option`` (which option a prototype reward choice takes). The first two are
steered (mechanism (c)): the game's AI still picks the moment, the facility, the scientist and the
units, and pays every cost. The third is meant to be exact once the reward rolls, not yet seen
in a game (#554): the game still rolls
the reward when and as often as it would, and the copy of it that carries only the picked option
is the one that can roll (``reward_split``). Each also goes live through the mailbox
(``LIVE_OPS``: per-playset tables of the targets, projects and options, built when the live
channel is installed).

``world_full.view_projects`` already lists the facilities and active projects. A player on the
special projects screen also reads what each project is (specialisation, complexity, parents,
what unlocks it, what it gives), the prototype rewards it has rolled, and whether a reward choice
waits; on the raids screen the raid types with their command power and preparation time, the
raids under way and those detected against them; on the top bar the nuclear bombs, and on the
map their reactors.

Where it comes from (checked 12-16 on a 1.20 autosave of 1939 and the 1.20 install):

* ``countries.<TAG>.program_status``: ``project_pool.project.<id>`` (``start``, ``completed``,
  ``progress.prototype_state.project_progress`` in percent, ``iterations``,
  ``phase_progress`` (the current prototype iteration), ``history`` of prototype rewards: a
  completed project's last entry has option and reward ``undefined`` with progress 0 (checked
  12-24 on a 1.20 autosave of 1941: every completed project ends so), so only an unfinished
  project's last entry with ``option=undefined`` means a choice waits),
  ``program`` (one per facility: ``building``, ``province``, ``project``,
  ``scientist.scientist``), ``breakthrough``; ``countries.<TAG>.characters.
  character_status`` entries with ``scientist=yes`` are the country's scientists;
* ``common/special_projects/projects/*.txt``: ``specialization``, ``complexity``,
  ``prototype_time``, ``special_project_parent``, ``available``, ``resource_cost``,
  ``project_output``, ``unique_prototype_rewards`` (a reward with two or more ``option`` blocks
  is a choice the player makes); ``common/special_projects/prototype_rewards`` the generic
  rewards; names are the ids' localisation;
* top-level ``raids.countries``: one entry per country (``tag``), its ``raid_instance`` list
  (``type``, ``phase``, ``outcome``, ``target``, ``raid_source``, ``detected``,
  ``victim_country``); ``common/raids/*.txt`` ``types = { <id> = { category command_power
  days_to_prepare unit_requirements essential_equipment launchable ... } }`` and
  ``categories/*.txt``; names ``raid_type_<id>`` and ``raid_category_<id>``;
* ``countries.<TAG>.nukes = { { amount nukes_ready } { amount nukes_ready } }``: two entries,
  fission then thermonuclear; ``amount`` is 1000 x bombs + production progress toward the next
  bomb (#1332: cancelling a nuclear raid added exactly 1000, planning one took exactly 1000), so
  the fission count is floor(amount / 1000), cross-checked with the game's num_of_nukes
  (``llmb_nukes``) in raid_plan.bomb_counts. The thermonuclear entry is counted the same way
  (#1448: EDIT-B2 raid 555 took exactly 1000 from it at the plan, then hit). The
  entries follow the order of the two production defines (NUCLEAR_BOMB_PRODUCTION_SCALE,
  THERMONUCLEAR_BOMB_PRODUCTION_SCALE) and of the ``nuke_type`` values in
  common/raids/_documentation.md; ``common/buildings`` (``nuclear_reactor = yes``) for the reactors and
  their country modifiers; the save's ``states.<id>.buildings`` for where they stand.

Never another country's projects, raids or bombs: none of these screens shows them.
"""

from __future__ import annotations

import re

from . import hooks, raid_plan
from . import savescan as S
from .baked_effects import _marker
from .domain_glue import Alert, detector, save_date, save_text_of
from .event_steer import _Doc, _flat
from .spirits import _children

NUKE_TYPES = ("nuclear_bomb", "thermonuclear_bomb")

REFUSED = {
    "launch_nuke": (
        "the launch_nuke effect drops a bomb with none of a nuclear raid's costs. A player drops "
        "one through a nuclear raid: plan_raid with a nuclear type (nuclear_strike from an air "
        "base, a missile strike from a rocket site or a submarine), at its command power, "
        "preparation, bomb in stock and at war with the target for the launch, then launch_raid"),
    "start_raid": (
        "no effect creates a raid; plan_raid posts the raids screen's own command (type, "
        "target, source, unit), launch_raid and cancel_raid its buttons"),
    "choose_prototype_reward": (
        "complete_prototype_reward_option grants an option and, by its documentation, checks "
        "only the reward's fire_only_once and allowed, not that the reward rolled (#554): a "
        "reward a player does not get. prefer_prototype_option picks the option a "
        "reward carries when the game rolls it"),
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
                          "available": inner("available"), "conditions": inner("available", 10 ** 6),
                          "breakthrough_cost": inner("breakthrough_cost"),
                          "cost": inner("resource_cost", 200),
                          "output": inner("project_output", 600),
                          "choices": _choices(doc, a, b)}
    return out


def _options(doc, a: int, b: int) -> list[tuple[str, int, int]]:
    """``(token, open, close)`` of every ``option`` block directly inside a reward."""
    out = []
    for oa, ob in doc.blocks(a + 1, b, "option"):
        token = doc.value(oa + 1, ob, "token")
        if token and _TOKEN.match(token):
            out.append((token, oa, ob))
    return out


def _choice_options(doc, a: int, b: int) -> list[tuple[str, int, int]]:
    """The options of the reward ``(a, b)`` when it is a choice the harness can hand to the LLM
    (#554): two options or more, every one with a token, and not forced. A reward with
    ``force_reward_if_available`` is left to the game's AI: the split (``reward_split``) gates
    by weight, and the game takes a forced reward whatever its weight when it is the only forced
    one available, so a split copy could be granted next to the one already taken."""
    if doc.value(a + 1, b, "force_reward_if_available") == "yes":
        return []
    blocks = doc.blocks(a + 1, b, "option")
    options = _options(doc, a, b)
    return options if len(options) >= 2 and len(options) == len(blocks) else []


def _choices(doc, a: int, b: int) -> dict[str, list[str]]:
    """A project's unique prototype rewards that are a choice (``_choice_options``):
    ``{reward: [option tokens]}``."""
    out: dict[str, list[str]] = {}
    for ua, ub in doc.blocks(a + 1, b, "unique_prototype_rewards"):
        for reward, ra, rb in _children(doc, ua, ub):
            if VARIANT in reward:
                continue
            options = [t for t, _oa, _ob in _choice_options(doc, ra, rb)]
            if options:
                out[reward] = options
    return out


def _generic_choices(index) -> dict[str, list[str]]:
    """The generic prototype rewards (``common/special_projects/prototype_rewards``) that are a
    choice: ``{reward: [option tokens]}`` (one in 1.20: sp_nuclear_major_political_interference)."""
    out: dict[str, list[str]] = {}
    for path in S.files(index, REWARD_FOLDER):
        text = S.read(path)
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for ident, a, b in _children(doc, -1, len(text)):
            reward = doc.value(a + 1, b, "token") if ident == "prototype_reward" else ident
            options = [t for t, _oa, _ob in _choice_options(doc, a, b)]
            if reward and options and VARIANT not in reward:
                out[reward] = options
    return out


def ordered_choices(index) -> dict[str, list[str]]:
    """Every choice reward of the playset with its options in file order: the projects' unique
    rewards (projects by id), then the generic ones (by id)."""
    out: dict[str, list[str]] = {}
    for _pid, d in sorted((S.cached(index, "special_projects", _project_defs) or {}).items()):
        for reward, options in d.get("choices", {}).items():
            out.setdefault(reward, list(options))
    for reward, options in sorted(S.cached(index, "generic_prototype_choices", _generic_choices).items()):
        out.setdefault(reward, list(options))
    return out


def option_choices(index) -> dict[str, tuple[str, str]]:
    """Every option a prototype reward choice offers in this playset, by its key (``option_keys``):
    ``{key: (reward, project or "")}`` (generic rewards have no project)."""
    found: list[tuple[str, str, str]] = []
    for pid, d in sorted((S.cached(index, "special_projects", _project_defs) or {}).items()):
        for reward, options in d.get("choices", {}).items():
            found += [(reward, option, pid) for option in options]
    for reward, options in sorted(S.cached(index, "generic_prototype_choices", _generic_choices).items()):
        found += [(reward, option, "") for option in options]
    keys = option_keys([(r, o) for r, o, _p in found])
    out: dict[str, tuple[str, str]] = {}
    for r, o, p in found:
        for key in keys[(r, o)]:
            out.setdefault(key, (r, p))
    return out


def option_keys(pairs) -> dict[tuple[str, str], list[str]]:
    """``{(reward, option): [its keys]}``: ``<reward>:<option>`` always, and the bare option too
    when no other reward offers it (#554 review: 1.20's stronghold collapse_02 repeats
    collapse_01's tokens, and a bare pick of one went to the other)."""
    pairs = list(dict.fromkeys(pairs))
    count: dict[str, int] = {}
    for _r, option in pairs:
        count[option] = count.get(option, 0) + 1
    return {(r, o): [f"{r}:{o}"] + ([o] if count[o] == 1 else []) for r, o in pairs}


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
                    "nuke_type": doc.value(ia + 1, ib, "nuke_type") or "",
                    # what the screen's picks depend on (#1023: units, sources, targets, bombs)
                    **raid_plan.shape(text[ia + 1:ib])}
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
    if proto.get("phase_progress") is not None and project.get("completed") != "yes":
        out["iteration_progress_pct"] = round(min(S.num(proto.get("phase_progress")), 100.0), 1)
    history = [h for h in S.items(project.get("history")) if isinstance(h, dict)]
    rolled = [h for h in history if h.get("prototype_reward") not in (None, "undefined")]
    if rolled:
        # a split copy (R__llmb<k>, #554) is the reward R it stands for
        out["rewards_rolled"] = [base_reward(h.get("prototype_reward")) for h in rolled[-4:]]
    taken = [h for h in rolled if h.get("option") not in (None, "undefined")]
    if taken:
        out["last_option_taken"] = str(taken[-1].get("option"))
    # A completed project's history ends with option and reward both undefined (the completion,
    # progress 0), so only an unfinished project's undefined last option is read as a choice that
    # waits. No save at hand has an unfinished project ending so, so whether the game records the
    # rolled reward there before the option is chosen is not known: either shape counts.
    if history and history[-1].get("option") == "undefined" and project.get("completed") != "yes":
        out["reward_choice_waiting"] = True
    return out


def _scientists(scan: S.SaveScan, index, me: str, facilities: list[dict],
                assigned: dict[str, int]) -> list[dict]:
    """Every scientist of the country (``characters.character_status`` with ``scientist=yes``),
    with the facility they work in or ``free``: the scientist list of the projects screen."""
    from .world_full import _scientist, person

    chars = scan.characters()
    status = scan.country(me, "characters")
    out = []
    for entry in S.items((status or {}).get("character_status") if isinstance(status, dict) else None):
        if not (isinstance(entry, dict) and entry.get("scientist") == "yes"):
            continue
        cid = S.ident(entry.get("character"))
        char = chars.get(cid) if cid else None
        if not char:
            continue
        one = {"id": int(cid) if str(cid).isdigit() else cid,
               "name": S.name_of(index, str(char.get("name", "")), person(char.get("token"))),
               **_scientist(char)}
        at = assigned.get(str(cid))
        one["works_on"] = (f"{facilities[at]['facility']}: {facilities[at].get('project') or 'no project'}"
                           if at is not None else "free")
        out.append(one)
    return out


def _screen_facts(scan: S.SaveScan, index, me: str, defs: dict, facilities: list[dict]) -> dict:
    """What an order would be told (projectcmd, #1292), before it is given: per idle facility the
    projects that can start and what the others lack; who can be recruited, and the price; the
    faction's joint research (#1328)."""
    from . import joint_research, projectcmd
    from .world_full import _scientist, person

    state = projectcmd.project_state(scan.text, me)
    if state is None:
        return {}
    dlcs = getattr(getattr(index, "playset", None), "dlcs", None)
    prices = projectcmd.recruit_prices(index)
    for program in state.programs:
        row = next((f for f in facilities if f["province"] == str(program.province)), None)
        if row is None:
            continue
        if program.dismantling is not None:
            row["being_dismantled_days_left"] = program.dismantling
        if program.lead_leaving:
            row["scientist_leaving"] = True
        if program.project is not None or program.dismantling is not None:
            continue
        spec = program.specialization
        can, unsure, lack = [], {}, {}
        for pid, d in defs.items():
            p = state.pool.get(pid)
            if d.get("specialization") != spec or p is None or p.completed or state.runs(pid):
                continue
            why = projectcmd.blockers(state, pid, d, dlcs)
            if why:
                lack[pid] = "; ".join(why)
            elif projectcmd.conditions(state, d, dlcs)[0] is None:
                unsure[pid] = d.get("available", "")
            else:
                can.append(pid)
        row["can_start"] = can
        if unsure:
            row["can_start_if_this_holds"] = unsure
        if lack:
            row["cannot_start_yet"] = lack
        if program.lead is None or projectcmd.skill(state, program.lead.id, spec) == 0:
            row["needs_lead"] = (f"a scientist with {spec} skill; "
                                 + projectcmd.who_can_lead(state, spec, prices))
    chars, pool = scan.characters(), []
    for r in state.recruits:
        char = chars.get(r.id)
        if char:
            pool.append({"id": r.id, "name": S.name_of(index, str(char.get("name", "")),
                                                       person(char.get("token"))), **_scientist(char)})
    places = S.cached(index, "province_states", _province_states) if index is not None else {}
    shared = {i for s in (state.faction.shared if state.faction else ())
              for i in (s.program.project, s.program.building) if i}
    names = S.loc(index, shared) if index is not None and shared else {}
    joint = joint_research.view(state, me, places, lambda i: S.clean(names.get(i, "")) or i)
    return {**({"recruits": pool,
                "recruit_cost_up_to_pp": projectcmd.recruit_price(state, prices)} if pool else {}),
            **joint}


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
               **{k: v for k, v in d.items()
                  if v and k not in ("parents", "conditions", "breakthrough_cost")},
               "needs_first": [S.clean(names.get(p, "")) or p for p in d.get("parents", [])]}
        out.pop("choices", None)
        if d.get("choices"):
            out["prototype_choices"] = _choice_rows(index, d["choices"])
        from . import projectcmd

        if d:
            out["breakthrough_points_needed"] = projectcmd.points_cost(d)
        if ident in pool:
            out["status"] = _status(pool[ident])
            out.update(_progress(pool[ident]))
            state = projectcmd.project_state(scan.text, me)
            dlcs = getattr(getattr(index, "playset", None), "dlcs", None)
            why = projectcmd.blockers(state, ident, d, dlcs) if state else []
            if out["status"] == "not started":
                out["can_start"] = "; ".join(why) or "yes, in an idle facility with a fit lead"
        return out
    chars = scan.characters()
    states = S.cached(index, "province_states", _province_states) if index is not None else {}
    facilities = []
    assigned: dict[str, int] = {}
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
        if sci.get("scientist"):
            assigned[str(S.ident(sci.get("scientist")))] = len(facilities)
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
        taken = {base_reward(t) for t in S.items((pool.get(row["id"]) or {}).get("fire_only_once"))}
        open_choices = {r: o for r, o in (d.get("choices") or {}).items() if r not in taken}
        if open_choices:
            row["prototype_choices"] = _choice_rows(index, open_choices)
    for f in facilities:
        f["facility"] = n(f["facility"])
        if f.get("project"):
            f["project"] = n(str(f["project"]))
    scientists = _scientists(scan, index, me, facilities, assigned)
    recruiting = _screen_facts(scan, index, me, defs, facilities)
    by_spec: dict[str, list[str]] = {}
    for pid in idle:
        by_spec.setdefault(defs.get(pid, {}).get("specialization") or "other", []).append(pid)
    return {"view": "special_projects", "country": me, "facilities": facilities,
            "scientists": scientists,
            "in_progress": active, "completed": [n(p) for p in done],
            "not_started_ids": {k: v for k, v in sorted(by_spec.items())},
            "breakthrough_points": {k.replace("specialization_", ""): int(S.num(v) / 100) / 100
                                    for k, v in (status.get("breakthrough") or {}).items()},
            **recruiting,
            "note": "not_started_ids are every project the game lists for you, open or not; "
                    "id=<project id> shows what one needs and gives",
            "orders": {**PROJECT_ORDERS,
                       **{k: f"refused: {v}" for k, v in REFUSED.items()
                          if k == "choose_prototype_reward"}}}


#: What the special projects screen lets a player do, as the orders that do it.
PROJECT_ORDERS = {
    "start_special_project": "exact, with the command DLL (projects=command): starts the project "
                             "in a free facility of its kind with the scientist you give, as the "
                             "screen does",
    "assign_scientist, remove_scientist, cancel_special_project, recruit_scientist, "
    "dismantle_facility": "exact, with the command DLL (projects=command): the screen's other buttons",
    "share_facility, lend_scientist, recall_scientist": "exact, with the command DLL "
                                                        "(projects=command): the faction's joint "
                                                        "research (faction_research)",
    "prefer_special_project": "steered: the AI starts this project in the next free facility of "
                              "its kind, with the scientist it picks, paying what the game charges",
    "prefer_prototype_option": "exact once the reward rolls, not yet verified in a game (#554): "
                               "when the game rolls this reward in a project it can only come "
                               "with this option; the game still decides when and whether it "
                               "rolls (prototype_choices lists them)",
}


def _choice_rows(index, choices: dict[str, list[str]]) -> list[dict]:
    names = S.loc(index, {k for r, o in choices.items() for k in (r, *o)}) if index else {}
    return [{"reward": r, "name": S.clean(names.get(r, "")) or r,
             "options": [{"option": o, "name": S.clean(names.get(o, "")) or o} for o in opts]}
            for r, opts in sorted(choices.items())]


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
             else f"province {target.get('province')}" if target.get("province")
             else f"state {target.get('state')}" if target.get("state") else "?")
    source = raid.get("raid_source") if isinstance(raid.get("raid_source"), dict) else {}
    ident = raid.get("id") if isinstance(raid.get("id"), dict) else {}
    out = {**({"id": int(S.num(ident.get("id")))} if ident.get("id") is not None else {}),
           "type": raid.get("type"), "phase": raid.get("phase"), "target": where,
           "victim": raid.get("victim_country")}
    if raid.get("outcome"):
        out["outcome"] = raid.get("outcome")
    bombs = int(S.num(raid.get("nukes"))) if raid.get("nukes") is not None else 0
    if bombs > 0:
        # #1274: the game has put this many bombs on the raid; its launch needs no more from stock
        out["bombs_on_raid"] = bombs
    if source:
        out["from"] = f"{source.get('type')} at province {source.get('province')}"
    if raid.get("end_date"):
        out["ended"] = raid.get("end_date")
    if raid.get("phase") != "ENDED":
        out["auto_launch"] = auto_launch_text(raid)
    return out


def auto_launch(raid: dict) -> tuple[bool, int | None]:
    """#1469: (on, threshold %) of a raid's auto-launch from its save block. The toggle is the
    save's ``auto_launch`` (written only when on); ``auto_launch_option`` alone is a threshold
    with the toggle off, which is how EDIT-B3's 557 and 559 sat prepared for 17 days."""
    on = str(raid.get("auto_launch") or "").strip('"').lower() in ("yes", "1", "true")
    return on, raid_plan.auto_threshold(raid.get("auto_launch_option"))


def auto_launch_text(raid: dict) -> str:
    on, pct = auto_launch(raid)
    if not on:
        return ("off: it launches only by launch_raid (set_raid_auto_launch turns it on, with the "
                "success chance to wait for)")
    return (f"on: the game launches it by itself once prepared, when its success chance is above "
            f"{pct if pct is not None else '?'}% and the type's launchable holds (most often a war "
            "with the target's holder)")


def _fill_holders(scan: S.SaveScan, index, me: str, mine: list[dict]) -> None:
    """#1284: the save writes ``victim_country`` only once a raid has ended; until then a raid's
    victim is whoever holds its target now (raid_plan.victim_of), as the raids screen shows it."""
    if index is None or not any(not r.get("victim") and "id" in r for r in mine):
        return
    w = _world(scan, me)
    if w is None:
        return
    raids = {r.id: r for r in w.raids if r.tag == me}
    for row in mine:
        found = raids.get(row.get("id"))
        if row.get("victim") or found is None:
            continue
        holder = raid_plan.victim_of(found, w, index)
        if holder:
            row["victim"] = holder
            row["victim_is"] = "the target's holder now (the save names the victim once the raid ends)"


def _keep_live(rows: list[dict], cap: int) -> list[dict]:
    """#1305: every raid that has not ended, then the newest ended ones up to ``cap`` rows, in
    the save's order: a raid being prepared or under way never drops out of the view."""
    live = [i for i, r in enumerate(rows) if r.get("phase") != "ENDED"]
    ended = [i for i, r in enumerate(rows) if r.get("phase") == "ENDED"]
    keep = set(live) | set(ended[max(0, len(ended) - max(0, cap - len(live))):])
    return [r for i, r in enumerate(rows) if i in keep]


#: #1322: (country, raid id) -> the first save date it was seen ASSEMBLING in this run
_ASSEMBLING_SINCE: dict[tuple[str, int], str] = {}


def _days_between(a: str, b: str) -> int | None:
    """Days from save date ``a`` to ``b`` (y.m.d[.h] or y-m-d); the game's calendar has no leap days."""
    starts = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
    try:
        days = []
        for date in (a, b):
            y, m, d = (int(x) for x in re.split(r"[.-]", date)[:3])
            days.append(y * 365 + starts[m - 1] + d)
    except (ValueError, IndexError):
        return None
    return days[1] - days[0]


def stuck_raids(text: str, index, me: str) -> dict[int, str]:
    """#1322: ``{raid id: why}`` for our raids stuck in ASSEMBLING: one whose source names the
    wrong province (for good), one whose wing already sits at the source base, and one assembling
    longer than raid_plan.STUCK_DAYS since this run first saw it."""
    if index is None or "\nraids={" not in text:
        return {}
    try:
        w = raid_plan.world(text, me)
    except Exception:  # noqa: BLE001 - nothing to say without the screen's reading
        return {}
    date = save_date(text) or w.date
    out = {}
    for raid in w.raids:
        if raid.tag != me:
            continue
        key = (me, raid.id)
        if raid.phase != "ASSEMBLING":
            _ASSEMBLING_SINCE.pop(key, None)
            continue
        since = _ASSEMBLING_SINCE.setdefault(key, date)
        why = raid_plan.stuck_reason(raid, w, index)
        days = _days_between(since, date) if since and date else None
        if not why and days is not None and days > raid_plan.STUCK_DAYS:
            why = (f"assembling for {days} days (since {since}): its wing has not reached the "
                   "source base, or the game's other checks fail (the command power for it, the "
                   "type's available trigger). Check the wing's base in air_navy_command, or "
                   f"cancel_raid raid={raid.id} and plan it again from the wing's own base")
        if why:
            out[raid.id] = why
    return out


def _add_stuck(scan: S.SaveScan, index, me: str, mine: list[dict]) -> None:
    if not any(r.get("phase") == "ASSEMBLING" for r in mine):
        return
    stuck = stuck_raids(scan.text, index, me)
    for row in mine:
        if row.get("id") in stuck:
            row["stuck"] = stuck[row["id"]]


def raid_strip(index, screen: dict, mine: list[dict]) -> list[str]:
    """The raid icons of the alert strip in the game's words (#1139, row A54; localisation
    alert_raid_available_* and alert_raid_launchable_*): the raid types a unit of yours qualifies
    for with the command power (and bomb) in hand, and your raids in phase PREPARED.
    VERIFY IN A LIVE GAME: whether the game also asks for a target in reach before it lights
    raid_available (the save names no target list per type)."""
    out = []
    can = [r["id"] for r in screen.get("types_with_a_unit_of_yours") or [] if "short_of" not in r]
    if can:
        names = S.loc(index, {f"raid_type_{i}" for i in can}) if index is not None else {}
        shown = dict.fromkeys(S.clean(names.get(f"raid_type_{i}", "")) or i for i in can)  # #1305
        out.append("Raids available: the following raids can be created: " + ", ".join(shown))
    ready = [r for r in mine if r.get("phase") == "PREPARED"]
    if ready:
        out.append("Raids ready to launch: the following raids are ready to launch: " + ", ".join(
            f"{r.get('type')}" + (f" against {r['victim']}" if r.get("victim") else "")
            + f" ({r.get('target')}"
            + (f", id {r['id']}" if "id" in r else "") + ")" for r in ready))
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
                "detected_by": f"{cat.get('intel', '?')} intel",
                **_detail(scan, index, me, d), "reach": reach_note(me), "orders": raid_orders(me)}
    found = _instances(scan)
    mine = [_instance(r) for tag, r in found if tag == me]
    _fill_holders(scan, index, me, mine)
    _add_stuck(scan, index, me, mine)
    _add_odds(me, mine)
    _add_reach(me, mine)
    screen = _screen(scan, index, me, types)
    live_on_us = _live_victims(scan, index, me) if index is not None else {}

    def _on_us(r: dict) -> bool:
        rid = r.get("id")
        rid = str(rid.get("id")) if isinstance(rid, dict) else str(rid or "")
        return str(r.get("victim_country") or live_on_us.get(rid, "")) == me

    # #1502: a live raid names no victim in the save; its target's holder is read instead
    against = [{"by": tag, **_instance(r)} for tag, r in found
               if tag != me and _on_us(r) and r.get("detected") == "yes"]
    rows = [_raid_row(index, i, d) for i, d in sorted(types.items()) if _for_me(d, me)]
    names = S.loc(index, {f"raid_type_{r['id']}" for r in rows}) if index else {}
    for row in rows:
        row["name"] = S.clean(names.get(f"raid_type_{row['id']}", "")) or row["id"]
    strip = raid_strip(index, screen, mine)
    return {"view": "raids", "country": me, "your_raids": _keep_live(mine, 15),
            **({"alert_strip": strip} if strip else {}),
            "detected_raids_against_you": against[-15:], "raid_types": rows, **screen,
            "note": "a raid type shows on the raids screen only when its category and type are "
                    "visible and available (DLC, technology, a completed project); id=<raid type> "
                    "shows its conditions, targets, sources and the units of yours that qualify",
            "reach": reach_note(me), "orders": raid_orders(me)}


#: #1251: the raids screen offers only targets within reach; the create command does not check it,
#: and the harness does not check it yet. Read from hoi4.exe 1.20 (not seen live): the daily raid
#: update (0x1079606) cancels a raid not yet launched whose source can no longer reach the target,
#: except for types with unlimited_ai_range, which an LLM country (an AI to the engine) never loses.
#: Said wherever a raid is planned.
UNLIMITED_AI_RANGE = ("JAP_pearl_harbor_strike", "INS_militia_port_raid",
                      "AST_malaya_communist_foothold_raid")
REACH_NOTE = ("reach is not checked by the harness: the raids screen offers only targets your "
              "unit can reach from its source. Read from the game's code, not yet seen in a game: "
              "a raid planned out of reach is cancelled at the next daily update, and whether the "
              "command power comes back is unverified. Types with unlimited_ai_range ("
              + ", ".join(UNLIMITED_AI_RANGE) + " in the base game) are not cancelled for your "
              "country, out of reach or not, but a person could not plan them out of reach either. "
              "Judge the distance from the source to the target yourself")
#: #1256: the same when the command DLL can read reach for the country
REACH_READ = ("reach is read from the game where the command DLL can: plan_raid refuses a target "
              "the game's reach test puts out of reach (path, max_distance and the unit's range, "
              "without the unlimited_ai_range exemption the engine gives AI countries, which a "
              "person never gets), and each raid of yours still to launch shows in_reach. A source "
              "the game measures with its pathfinder (a naval base, a building) and any read that "
              "fails are not checked: judge those yourself. A raid out of reach is cancelled at the "
              "game's next daily update (read from its code, not yet seen in a game)")


def reach_note(me: str) -> str:
    """#1251 / #1256: the view's word on reach for this country."""
    return REACH_READ if me in REACH else REACH_NOTE


#: #1247: tag -> ``odds(raid_id) -> dict | str`` (deskcmd.RaidRoute.odds), the raids screen's
#: chances read from the game through the command DLL; cli._command_routes fills it.
ODDS: dict = {}
#: at most this many of a country's raids are read per view (each is one DLL query)
ODDS_PER_VIEW = 4
ODDS_NONE = ("not available: the command DLL is not in this game, and the chances are read from "
             "the game, never estimated")
ODDS_WORDS = ("the game's own figures for this raid, read from the game's functions now (its "
              "outcome roll's inputs; they move with air superiority, interception, anti-air and "
              "intel); not yet compared with the raids screen")


def _add_odds(me: str, mine: list[dict]) -> None:
    """The game's chances on each of the country's raids still to launch, newest first."""
    live = [r for r in mine if r.get("phase") in ("ASSEMBLING", "PREPARING", "PREPARED") and "id" in r]
    ask = ODDS.get(me)
    for row in sorted(live, key=lambda r: -r["id"])[:ODDS_PER_VIEW]:
        if ask is None:
            row["odds"] = ODDS_NONE
            continue
        try:
            got = ask(row["id"])
        except Exception as exc:  # noqa: BLE001 - a view never fails on a read
            got = f"not available: {type(exc).__name__}: {exc}"
        row["odds"] = ({"chances": got["chances"], "success_or_better": got["success_or_better"],
                        "risk_level": got["risk_level"], "source": ODDS_WORDS}
                       if isinstance(got, dict) else got)


#: #1256: tag -> ``reach(raid_id) -> dict | str`` (deskcmd.RaidRoute.reach), whether a raid's unit
#: reaches its target, read from the game through the command DLL; cli._command_routes fills it.
REACH: dict = {}
#: at most this many of a country's raids are read per view (each is one DLL query)
REACH_PER_VIEW = 4
REACH_UNCHECKED = "not checked"


def _add_reach(me: str, mine: list[dict]) -> None:
    """In reach or not for each of the country's raids still to launch, newest first, as the
    game's reach test reads it (without its unlimited_ai_range step, which a person never gets).
    No answer is "not checked", never "in reach"."""
    live = [r for r in mine if r.get("phase") in ("ASSEMBLING", "PREPARING", "PREPARED") and "id" in r]
    ask = REACH.get(me)
    for row in sorted(live, key=lambda r: -r["id"])[:REACH_PER_VIEW]:
        if ask is None:
            row["in_reach"] = f"{REACH_UNCHECKED}: the command DLL is not in this game"
            continue
        try:
            got = ask(row["id"])
        except Exception as exc:  # noqa: BLE001 - a view never fails on a read
            got = f"{type(exc).__name__}: {exc}"
        if isinstance(got, dict) and got.get("in_reach") is not None:
            row["in_reach"] = (
                f"yes: path {got['length']}" + (f" within the unit's range {got['unit_range']}"
                                                 if got["unit_range"] is not None else "")
                if got["in_reach"] else
                f"no: {got['why']} (path {got['length']}, unit's range {got['unit_range']}, "
                f"max_distance {got['max_distance']}); the game cancels it at its next daily update")
            row["in_reach"] += " (the game's distance units, read from the game now)"
        else:
            why = got.get("why") if isinstance(got, dict) else got
            row["in_reach"] = f"{REACH_UNCHECKED}: {why}"


#: Tags whose raid orders go through the command DLL in this process (cli._command_routes puts a
#: tag here when it builds deskcmd.RaidRoute): plan_raid, launch_raid and cancel_raid compile
#: only for them, since no effect can carry a raid.
ROUTED: set[str] = set()

#: What the game's own raid AI may still do to a raid the LLM made (#1024, read from hoi4.exe
#: 1.20.2.1 at 0x1b0f010): it runs for every AI country, and an LLM country is one to the engine.
AI_SIDE = ("the game's raid AI still runs for your country: it may launch a prepared raid of "
           "yours when its success chance is high enough, cancel one it scores at zero or one "
           "left launchable too long (RAIDS_CANCEL_AFTER_DAYS_LAUNCHABLE), and plan its own "
           "(raid_priority weights those). Check your raids' phase in this view")
#: Tags whose raid AI the command DLL holds now (#1120): deskcmd.RaidRoute.keep_hold adds a tag
#: on an ack and drops it on a refusal.
HELD: set[str] = set()
#: Days the game's raid AI leaves a prepared raid before cancelling it (defines
#: RAIDS_CANCEL_AFTER_DAYS_LAUNCHABLE). Only the raid AI reads it (0x1b0f148).
CANCEL_AFTER_DAYS_LAUNCHABLE = 60
HELD_SIDE = ("the game's raid AI is held for your country (#1120): it does not cancel, launch or "
             "plan your raids, and spends none of your command power on raids. Nothing launches "
             "a prepared raid for you: launch_raid it yourself. A prepared raid then waits for "
             "you; the game still drops a raid whose target, unit or base is lost. If the hold "
             "lapses (the harness stopped), the game's AI takes your raids back")


def ai_side(me: str) -> str:
    return HELD_SIDE if me.upper() in HELD else AI_SIDE


def raid_orders(me: str) -> dict:
    out = {"raid_priority": "steered: weights the game's AI raids against a country"}
    if me in ROUTED:
        out.update({
            "plan_raid": "the raids screen's own command (DLL): type, target, source, unit; the "
                         "game's check and costs apply",
            "launch_raid": "launch a prepared raid of yours by id (at war with the target)",
            "cancel_raid": "cancel a raid of yours by id before it is under way; a nuclear bomb "
                           "already on it goes back to your stock",
            "set_raid_risk": "turn a planned raid's risk dial: 0 low, 1 medium, 2 high",
            "set_raid_auto_launch": "turn a planned raid's auto-launch on or off",
            "ai": ai_side(me)})
    else:
        out.update({k: "not in this game: raids are carried only by the command DLL (raids="
                       "command with --command-dll)" for k in raid_plan.ORDERS})
    out.update({k: f"refused: {v}" for k, v in REFUSED.items() if k in ("start_raid", "launch_nuke")})
    return out


def _world(scan: S.SaveScan, me: str):
    cache = ("raid_world", me)
    if cache not in scan._parsed:        # noqa: SLF001 - the scan's own per-save cache
        try:
            scan._parsed[cache] = raid_plan.world(scan.text, me)   # noqa: SLF001
        except Exception:  # noqa: BLE001 - the view stands without the screen's side
            scan._parsed[cache] = None   # noqa: SLF001
    return scan._parsed[cache]           # noqa: SLF001


def _screen(scan: S.SaveScan, index, me: str, types: dict) -> dict:
    """What the raids screen's plan button offers now: the types with a unit that qualifies, a
    source, the command power and (nuclear) a bomb in stock."""
    if index is None or "\nstrategic_air={" not in scan.text:
        return {}
    w = _world(scan, me)
    if w is None:
        return {}
    air = S.cached(index, "raid_air_units", raid_plan.air_units)
    ready = []
    for ident, d in sorted(types.items()):
        if not _for_me(d, me) or not d.get("reqs"):
            continue
        units = raid_plan.qualifying(d, w, air)
        if not units["air_wings"] and not units["divisions"]:
            continue
        cost = float(d["command_power"]) if _isnum(d["command_power"]) else 0.0
        row = {"id": ident, "command_power": cost,
               "units": len(units["air_wings"]) + len(units["divisions"])}
        if cost > w.command_power + 1e-6:
            row["short_of"] = f"{cost - w.command_power:.1f} command power"
        if d.get("nukes"):
            kind = d.get("nuke_type") or "nuclear_bomb"
            have = w.nukes.get(kind)
            row["bombs"] = have if have is not None else raid_plan.NO_CONFIRMED_COUNT
            if raid_plan.bomb_short(have, int(d["nukes"]), kind):
                row["short_of"] = (f"a {kind.replace('_', ' ')}" if have is not None
                                   else f"a confirmed {kind.replace('_', ' ')}")
        ready.append(row)
    return {"command_power": round(w.command_power, 1),
            **({"command_power_from": raid_plan.cp_as_of(w).strip(" ()")} if w.date else {}),
            "bombs": {k: (v if v is not None else raid_plan.NO_CONFIRMED_COUNT)
                      for k, v in w.nukes.items()},
            "types_with_a_unit_of_yours": ready[:25],
            "raid_ai": ai_side(me)}


def _detail(scan: S.SaveScan | None, index, me: str, d: dict) -> dict:
    out = {"target_kinds": d.get("target_kinds"), "starts_from": d.get("starts"),
           **({"start_buildings": d["start_buildings"]} if d.get("start_buildings") else {}),
           **({"bombs_needed": d["nukes"]} if d.get("nukes") else {})}
    if scan is None or index is None or "\nstrategic_air={" not in scan.text:
        return out
    w = _world(scan, me)
    if w is None:
        return out
    air = S.cached(index, "raid_air_units", raid_plan.air_units)
    out["your_units_that_qualify"] = raid_plan.qualifying(d, w, air)
    out["your_sources"] = raid_plan.sources(d, w, index)
    out["command_power"] = {"needed": float(d["command_power"]) if _isnum(d["command_power"]) else 0,
                            "you_have": round(w.command_power, 1),
                            **({"from": raid_plan.cp_as_of(w).strip(" ()")} if w.date else {})}
    if d.get("nukes"):
        have = w.nukes.get(d.get("nuke_type") or "nuclear_bomb")
        out["bombs_in_stock"] = have if have is not None else raid_plan.NO_CONFIRMED_COUNT
    return out


# --- raid alerts (#855) ---------------------------------------------------------------------
# The three raid icons of the alert strip (alerts_l_english.yml:222-230), from one save to the
# next: "Incoming Raids Detected" (a raid on us whose plans were intercepted: the country and the
# raid), "Enemy Raids Executed" (a target of ours got hit, and how it ended; the game's own alert
# names no country, so the raider is named only when the raid was detected) and "Raids Completed"
# (our raid ended). A cancelled raid ended without being carried out: no completion alert, but
# our own raid cancelled gets the game's "Raid Canceled" message (#1431).

#: Snapshots of the last two saves read (the detector compares the previous one with the newest).
_RAID_SNAPS: dict[tuple, dict] = {}


def _text_key(text: str) -> tuple:
    return (len(text), hash(text[:4096]), hash(text[-4096:]))


def raid_snapshot(text: str, me: str, index=None) -> dict:
    """``{raid id: {by, victim, type, phase, outcome, detected, target}}`` for the raids on us and
    ours, from the save's ``raids`` block. #1502: the save names a raid's victim only once it has
    ended; with ``index``, a live raid of another country is ours when its target is ours now
    (raid_plan.victim_of, the game's own reading: the province's controller, else the state's)."""
    key = (_text_key(text), me, index is not None)
    if key in _RAID_SNAPS:
        return _RAID_SNAPS[key]
    out = {}
    scan = S.SaveScan(text)
    live_on_us = _live_victims(scan, index, me) if index is not None else {}
    global TOP_RAID_ID
    for tag, raid in _instances(scan):
        rid = raid.get("id")
        rid = str(rid.get("id")) if isinstance(rid, dict) else str(rid or "")
        if rid.isdigit() and int(rid) > TOP_RAID_ID:
            TOP_RAID_ID = int(rid)      # #1502: where the DLL's daily read looks (not shown)
        victim = str(raid.get("victim_country") or "") or (live_on_us.get(rid, "") if tag != me else "")
        if me not in (tag, victim):
            continue
        if not rid:
            continue
        row = _instance(raid)
        on, pct = auto_launch(raid)
        out[rid] = {"by": tag, "victim": victim, "type": str(row.get("type") or "?"),
                    "phase": str(row.get("phase") or ""), "outcome": str(row.get("outcome") or ""),
                    "detected": raid.get("detected") == "yes", "target": row["target"],
                    "auto_on": on, "auto_pct": pct,
                    "days_launchable": int(S.num(raid.get("nr_days_launchable") or 0)),
                    "bombs": row.get("bombs_on_raid", 0), "ended": str(row.get("ended") or "")}
    if len(_RAID_SNAPS) >= 4:
        _RAID_SNAPS.clear()
    _RAID_SNAPS[key] = out
    return out


def _live_victims(scan: S.SaveScan, index, me: str) -> dict[str, str]:
    """#1502: ``{raid id: victim}`` for the live raids of other countries whose save record names
    no victim yet, read from who holds each one's target now, as the game's own 0x10728a0 does:
    the province's controller, else its state's controller or owner. W1: read only for those
    targets (a whole raids-screen parse of a 1945 save took 16 s a save)."""
    if "raid_instance" not in scan.text:
        return {}
    text, out = scan.text, {}
    for tag, raid in _instances(scan):
        if tag == me or raid.get("victim_country") or raid.get("phase") == "ENDED":
            continue
        rid = raid.get("id")
        rid = str(rid.get("id")) if isinstance(rid, dict) else str(rid or "")
        target = raid.get("target") if isinstance(raid.get("target"), dict) else {}
        building = target.get("building") if isinstance(target.get("building"), dict) else {}
        try:
            v = _holder(text, int(S.num(building.get("location") or target.get("province") or 0)),
                        int(S.num(target.get("state") or 0)), index)
        except Exception:  # noqa: BLE001 - an unknown victim is simply not ours
            v = ""
        if rid and v:
            out[rid] = v
    return out


_ENTRY = re.compile(r"\n\t\d+=\{")


def _entry_field(text: str, block: str, ident: int, key: str) -> str:
    """``key`` ("controller", "owner") of entry ``ident`` in the top-level ``block`` of a save."""
    at = text.find(f"\n{block}={{")
    if at < 0:
        return ""
    nxt = re.compile(r"\n[a-z_]+=").search(text, at + len(block) + 3)
    end = nxt.start() if nxt else len(text)
    i = text.find(f"\n\t{ident}={{", at, end)
    if i < 0:
        return ""
    stop = _ENTRY.search(text, i + 2, end)
    found = re.compile(rf'\n\t\t{key}="(\w+)"').search(text, i, stop.start() if stop else end)
    return found.group(1) if found else ""


def _holder(text: str, province: int, state: int, index) -> str:
    """Who holds a raid's target: the province's controller where the save names one (an occupied
    province), else the state's controller, else its owner (raid_plan.victim_of's reading)."""
    if province:
        held = _entry_field(text, "provinces", province, "controller")
        if held:
            return held
        state = raid_plan.province_state(index).get(province) or state
    if not state:
        return ""
    return (_entry_field(text, "states", state, "controller")
            or _entry_field(text, "states", state, "owner"))


def _carried_out(row: dict) -> bool:
    return row["phase"] == "ENDED" and row["outcome"] not in ("", "CANCELED")


def _outcome(row: dict) -> str:
    return row["outcome"].lower().replace("_", " ")


#: #1470: (country, raid id) -> our raid as last seen not ended (its row, and who held its target
#: then when known). The detector compares only the saves it reads; a save read only to build a
#: watch is skipped, so the save showing a raid cancelled can be the "before" of the next
#: comparison. This remembers the raid alive so its cancellation is still said, once.
_LIVE_SEEN: dict[tuple[str, str], dict] = {}
#: #1483: (country, raid id) of our raids seen still preparing and not yet reported ready, and of
#: those reported waiting, so each is said once however the compared saves fall
_SEEN_PREPARING: set[tuple[str, str]] = set()
_WAITING_SAID: set[tuple[str, str]] = set()


def _remember_live(rows: dict, me: str, holders: dict | None) -> None:
    for rid, row in rows.items():
        if row["by"] == me and row["phase"] != "ENDED":
            if row["phase"] != "PREPARED":
                _SEEN_PREPARING.add((me, rid))
            seen = _LIVE_SEEN.get((me, rid), {})
            holder = (holders or {}).get(rid) or seen.get("holder", "")
            bombs = row.get("bombs") or seen.get("bombs", 0)
            _LIVE_SEEN[(me, rid)] = {**row, "holder": holder, "bombs": bombs}


def _cancel_text(rid: str, row: dict, seen: dict) -> str:
    """#1431/#1470: the game's "Raid Canceled" message, with the likely reason and the bomb."""
    now = row["victim"]
    then = seen.get("holder", "")
    if now and then and now != then:
        why = (f"the game cancelled it because its target passed from {then} to {now} "
               "(a raid ends when its target changes hands)")
    elif now:
        why = (f"if you did not cancel it, the game did: its target is now held by {now}; a raid is "
               "cancelled when its target changes hands or its unit or source no longer qualifies")
    else:
        why = ("if you did not cancel it, the game did, because its target, unit or source no "
               "longer qualifies")
    when = f" on {row['ended']}" if row.get("ended") else ""
    text = f"raid canceled: your {row['type']} raid {rid} on {row['target']} was canceled{when}; {why}"
    bombs = seen.get("bombs", 0) or 0
    if bombs and not row.get("bombs"):
        kind = "thermonuclear" if "thermonuclear" in row["type"] else "nuclear"
        text += (f". The {bombs} {kind} bomb{'s' if bombs > 1 else ''} it carried "
                 f"{'are' if bombs > 1 else 'is'} back in your stock")
    return text + " (raids view)"


def raid_alerts(before: dict, after: dict, me: str, date: str = "", holders: dict | None = None,
                *, incoming: bool = True, own: bool = True, baseline: bool = True) -> list:
    """What changed between two raid snapshots that the alert strip would show. ``holders``: who
    holds the target of each of our live raids in ``after`` (#1470), when known. ``incoming``:
    the raids on us (raid_detected, got_raided); ``own``: ours. #1502 W1: the raids on us are the
    responder's own save read's (feed_save), not the tree build's, whose pairs may never move."""
    out = []
    if own:
        _remember_live(before, me, None)
    if incoming:
        _INCOMING_LIVE.update((me, rid) for rid, row in before.items()
                              if row["victim"] == me and row["by"] != me and row["phase"] != "ENDED")
    if incoming and baseline and me not in _BASELINED:
        # the tree's first comparison: what the save before already showed detected is old news
        # (feed_save says it instead: its first save is news to the LLM of this session)
        _BASELINED.add(me)
        DETECT_SAID.update((me, rid) for rid, row in before.items()
                           if row["victim"] == me and row["by"] != me and row["detected"]
                           and row["phase"] != "ENDED")
    for rid, row in sorted(after.items(), key=lambda kv: kv[0]):
        was = before.get(rid)
        if row["victim"] == me and row["by"] != me:
            if not incoming:
                continue
            # #1502: said once per raid, whichever save (or the DLL's daily read) first shows it
            # detected, so a skipped save does not lose it and a later one does not repeat it
            if row["detected"] and row["phase"] != "ENDED" and (me, rid) not in DETECT_SAID:
                DETECT_SAID.add((me, rid))
                out.append(incoming_alert(me, rid, row["by"], row["type"], row["target"],
                                          row["phase"], date))
            if _carried_out(row) and (not (was and was["phase"] == "ENDED")
                                      or (me, rid) in _INCOMING_LIVE):
                _INCOMING_LIVE.discard((me, rid))
                who = f"{row['by']}'s " if row["detected"] else "an enemy "
                out.append(Alert("got_raided", 2, me,
                                 f"enemy raid executed: {who}{row['type']} raid hit {row['target']}, "
                                 f"ending in {_outcome(row)} (raids view)", date,
                                 f"{me}:got_raided:{rid}"))
        elif not own:
            continue
        elif row["by"] == me and row["phase"] == "PREPARED":
            # #1483: also when the save that first showed it prepared was not compared: it was seen
            # preparing in a save read before, and not reported ready since
            if not (was and was["phase"] == "PREPARED") or (me, rid) in _SEEN_PREPARING:
                _SEEN_PREPARING.discard((me, rid))
                out.append(Alert("raid_ready", 2, me, _ready_text(rid, row, me, date), date,
                                 f"{me}:raid_ready:{rid}"))
            # #1483: not displaced by the ready alert, and not tied to the previous save's count
            if row.get("days_launchable", 0) >= WAITING_DAYS and (me, rid) not in _WAITING_SAID:
                _WAITING_SAID.add((me, rid))
                out.append(Alert("raid_waiting", 2, me, _waiting_text(rid, row), date,
                                 f"{me}:raid_waiting:{rid}"))
        elif (row["by"] == me and row["phase"] == "ENDED" and row["outcome"] == "CANCELED"
              and ((was is not None and was["phase"] != "ENDED") or (me, rid) in _LIVE_SEEN)):
            # #1431: the game's "Raid Canceled" message (military_raids_l_english.yml); #1470: also
            # when the save that first showed it ended was one the detector did not compare
            seen = _LIVE_SEEN.pop((me, rid), None) or (was or {})
            out.append(Alert("raid_canceled", 2, me, _cancel_text(rid, row, seen), date,
                             f"{me}:raid_canceled:{rid}"))
        elif row["by"] == me and _carried_out(row) and (
                not (was and was["phase"] == "ENDED") or (me, rid) in _LIVE_SEEN):
            # #1483: also when the save that first showed it ended was not compared
            out.append(Alert("raid_completed", 2, me,
                             f"your {row['type']} raid on {row['target']} ended in {_outcome(row)} "
                             "(raids view)", date, f"{me}:raid_completed:{rid}"))
        if row["by"] == me and row["phase"] == "ENDED":
            _LIVE_SEEN.pop((me, rid), None)
            _SEEN_PREPARING.discard((me, rid))
            _WAITING_SAID.discard((me, rid))
    if own:
        _remember_live(after, me, holders)
    if incoming:
        _INCOMING_LIVE.update((me, rid) for rid, row in after.items()
                              if row["victim"] == me and row["by"] != me and row["phase"] != "ENDED")
    return out


#: #1502: the highest raid id in a save read so far: the daily DLL read looks below and just
#: above it (the game numbers raids in one sequence). The harness's own, never shown to the LLM.
TOP_RAID_ID = 0
#: #1502: (country, raid id) of raids on us already reported detected, by a save or the DLL's read
DETECT_SAID: set[tuple[str, str]] = set()
#: #1502 W1b: (country, raid id) of launched raids on us the DLL's daily read has said ended (the
#: result is the save's got_raided, which still follows)
ENDED_SAID: set[tuple[str, str]] = set()
#: #1502: (country, raid id) of raids on us seen live in a save read before; its hit is still news
#: when the save that first showed it ended was not compared
_INCOMING_LIVE: set[tuple[str, str]] = set()
#: #1502 W1: per country, the last save the responder's own raid read compared:
#: (its date and hour, its raid snapshot). Older saves (a reload, the start save) are not compared.
_FED: dict[str, tuple[tuple, dict]] = {}
#: #1502: the countries whose first tree comparison has been made (its "before" is the baseline)
_BASELINED: set[str] = set()
#: #1502 W1: the countries whose responder reads the raids on them from each save itself
#: (deskcmd.RaidRoute.warn); for the others the tree's pairs say them, as before
SAVE_FED: set[str] = set()


def forget_raids() -> None:
    """What the raid alerts remember, cleared (a new game; tests)."""
    for held in (DETECT_SAID, ENDED_SAID, _INCOMING_LIVE, _FED, _BASELINED, _PAIRS, _LIVE_SEEN,
                 _SEEN_PREPARING, _WAITING_SAID, _RAID_SNAPS, _STUCK_SAID):
        held.clear()


def incoming_alert(me: str, rid: str, by: str, rtype: str, target: str, phase: str,
                   date: str) -> Alert:
    """#1502: the game's "Incoming Raids Detected" alert: who, which raid, on what. A nuclear one is
    urgent; every one wakes the LLM, which can answer it before the raid is launched."""
    nuclear = "nuclear" in rtype
    when = {"PREPARED": "is ready to launch", "IN_PROGRESS": "has been launched"}.get(
        phase, "is being prepared")
    text = (f"incoming raid detected: {by}'s {rtype} raid {rid} on {target} {when}. Anti-air in "
            "the target's state and fighters on interception or air superiority over its region "
            "raise the chance to repel it (raids view)")
    return Alert("raid_detected", 3 if nuclear else 2, me, text, date, f"{me}:raid_detected:{rid}")


def _days_later(date: str, days: int) -> str:
    """``date`` (a save's y.m.d) plus ``days``; the game's calendar has no leap days."""
    month_days = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
    try:
        y, m, d = (int(x) for x in date.split(".")[:3])
    except ValueError:
        return ""
    d += days
    while d > month_days[m - 1]:
        d -= month_days[m - 1]
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return f"{y}.{m}.{d}"


#: #1469: a raid of ours prepared this many days without launching is reported, with the reason
WAITING_DAYS = 7


def _auto_words(row: dict) -> str:
    if not row.get("auto_on"):
        return "its auto-launch is off, so it goes only by launch_raid"
    pct = row.get("auto_pct")
    return (f"its auto-launch is on and waits for a success chance above "
            f"{pct if pct is not None else '?'}% (the raids view shows its odds)")


def _waiting_text(rid: str, row: dict) -> str:
    """#1469: a raid of ours prepared for a week or more that has not gone, and why."""
    return (f"your {row['type']} raid {rid} on {row['target']} has been prepared for "
            f"{row.get('days_launchable')} days and has not launched: {_auto_words(row)}; "
            "launching also needs the type's launchable (most often a war with "
            f"{row['victim'] or 'the target'}). launch_raid raid={rid} launches it now")


def _ready_text(rid: str, row: dict, me: str, date: str) -> str:
    """#1120: our raid is prepared. Nothing launches it while the raid AI is held; say until when
    it waits. #1469: and whether its auto-launch will launch it."""
    text = (f"your {row['type']} raid {rid} on {row['target']} is prepared: launch_raid raid={rid} "
            "launches it (launching needs what the type's launchable asks, most often a war with "
            f"{row['victim'] or 'the target'}); {_auto_words(row)}")
    if me in HELD:
        later = _days_later(date, CANCEL_AFTER_DAYS_LAUNCHABLE)
        return (text + ". The game's raid AI is held for you, so no one launches it for you and it "
                "does not expire; the game still drops it if its target, unit or base is lost. If "
                "the hold lapses, the game's AI cancels it " + str(CANCEL_AFTER_DAYS_LAUNCHABLE)
                + " days after it was prepared" + (f" (about {later})" if later else ""))
    later = _days_later(date, CANCEL_AFTER_DAYS_LAUNCHABLE)
    return (text + ". The game's raid AI may launch it when its success chance is high enough, and "
            f"cancels it {CANCEL_AFTER_DAYS_LAUNCHABLE} days after it was prepared"
            + (f" (about {later})" if later else ""))


@detector
def detect_raids(prev_ctx, ctx) -> list:
    """#855: raids detected against us, raids that hit us, our raids ended, since the previous
    save. Nothing from the first save read or an unchanged one. #1322: and our raids stuck in
    ASSEMBLING, once per raid."""
    if prev_ctx is None or ctx is None:
        return []
    old, new = save_text_of(prev_ctx), save_text_of(ctx)
    if not old or not new or old == new:
        return []
    me = str(ctx.tag).upper()
    date = save_date(new)
    # #1483: the same pair can be compared twice (the watch's build and the next log pass's);
    # what is said once (waiting, stuck, a missed end) goes to the first, whose alerts may be
    # dropped. The same pair gives the same alerts. The key keeps no text alive (#1418).
    pair = (me, save_date(old), len(old), hash(old), date, len(new), hash(new))
    if pair in _PAIRS:
        return list(_PAIRS[pair])
    index = getattr(ctx, "index", None)
    before = raid_snapshot(old, me, index)  # first: the new one's entry may clear the cache (#1418)
    after = raid_snapshot(new, me, index)
    # #1502 W1: with a raid route, the raids on us are the responder's own save read's (feed_save),
    # so they are told even when the tree's pairs never move; here only our own raids
    out = raid_alerts(before, after, me, date,
                      _holders(new, getattr(ctx, "index", None), me, after),
                      incoming=me not in SAVE_FED)
    out += stuck_alerts(new, getattr(ctx, "index", None), me, date)
    if len(_PAIRS) >= 8:
        _PAIRS.pop(next(iter(_PAIRS)))
    _PAIRS[pair] = tuple(out)
    return out


#: #1483: the alerts of the last pairs of saves compared, by (country, old save, new save)
_PAIRS: dict[tuple, tuple] = {}


def save_stamp(text: str) -> tuple:
    """A save's date and hour as numbers, ``()`` when its header has none."""
    found = re.search(r'(?m)^date\s*=\s*"?([0-9.]+)', text[:4096])
    try:
        return tuple(int(x) for x in found.group(1).split(".")) if found else ()
    except ValueError:
        return ()


def feed_save(text: str, me: str, index=None) -> list:
    """#1502 W1: the raids on us (raid_detected, got_raided) from a save the responder read itself,
    compared with the last one it fed, not with the tree's previous build (in W1 SPR's builds read
    one save for three game weeks, so nothing was said). A save no later than the last fed is not
    compared. The first one fed says every live raid on us it shows detected: the LLM has not
    heard of it in this session."""
    me = me.upper()
    stamp = save_stamp(text or "")
    if not stamp:
        return []
    last = _FED.get(me)
    if last is not None and stamp <= last[0]:
        return []
    after = raid_snapshot(text, me, index)
    before = last[1] if last is not None else after
    _FED[me] = (stamp, after)
    return raid_alerts(before, after, me, save_date(text), incoming=True, own=False, baseline=False)


def _holders(text: str, index, me: str, rows: dict) -> dict:
    """#1470: who holds the target of each of our live raids (the save names a raid's victim only
    once it ends), so a cancellation can say the target changed hands. Read only while one is live."""
    if index is None or not any(r["by"] == me and r["phase"] != "ENDED" for r in rows.values()):
        return {}
    try:
        from .armies_view import _scan_of_text  # the scan the other detectors share (#1418)
        w = _world(_scan_of_text(text), me)
        if w is None:
            return {}
        return {str(r.id): h for r in w.raids
                if r.tag == me and str(r.id) in rows and (h := raid_plan.victim_of(r, w, index))}
    except Exception:  # noqa: BLE001 - the alert stands without the holder
        return {}


#: #1322: raids already reported stuck, so the alert is said once
_STUCK_SAID: set[tuple[str, int, str]] = set()


def stuck_alerts(text: str, index, me: str, date: str = "") -> list:
    out = []
    for rid, why in sorted(stuck_raids(text, index, me).items()):
        kind = why.split(":", 1)[0].split(" ")[0]
        if (me, rid, kind) in _STUCK_SAID:
            continue
        _STUCK_SAID.add((me, rid, kind))
        out.append(Alert("raid_stuck", 2, me, f"your raid {rid} is stuck assembling: {why} "
                         "(raids view)", date, f"{me}:raid_stuck:{rid}:{kind}"))
    return out


# --- nukes ----------------------------------------------------------------------------------

#: #1228: the raid type that drops each kind of bomb (common/raids/nuclear_raids.txt)
STRIKE_OF = {"nuclear_bomb": "nuclear_strike", "thermonuclear_bomb": "thermonuclear_strike"}


def bomb_stock(text: str, me: str) -> dict[str, int | None]:
    """#1265, #1332: the country's own free bombs (raid_plan.bomb_counts: the save's nukes amount
    over 1000, cross-checked with num_of_nukes), None where no count is confirmed."""
    return raid_plan.bomb_counts(S.SaveScan(text), me)


def bomb_alerts(before: dict, after: dict, me: str, date: str = "") -> list:
    """#1228: a WAKE alert for each kind of bomb whose confirmed stock rose (#1265: a kind with no
    confirmed count before or after says nothing)."""
    out = []
    for kind in NUKE_TYPES:
        was, now = before.get(kind), after.get(kind)
        if was is not None and now is not None and now > was:
            name = kind.replace("_", " ")
            out.append(Alert("bomb_ready", 2, me,
                             f"you now hold {now} {name}{'s' if now != 1 else ''} (was {was}): "
                             f"plan_raid type={STRIKE_OF[kind]} drops one from an air base with a "
                             "strategic bomber wing in reach; the launch needs a war with the "
                             "target (nukes and raids views)", date,
                             f"{me}:bomb_ready:{kind}:{now}:{date}"))
    return out


def progress_scales(index) -> dict[str, float]:
    """#1265: production progress per bomb, NUCLEAR_BOMB_PRODUCTION_SCALE and
    THERMONUCLEAR_BOMB_PRODUCTION_SCALE from the game's (or a mod's) common/defines, else
    vanilla's 2555."""
    out = dict(raid_plan.BOMB_SCALE)
    names = {"NUCLEAR_BOMB_PRODUCTION_SCALE": "nuclear_bomb",
             "THERMONUCLEAR_BOMB_PRODUCTION_SCALE": "thermonuclear_bomb"}
    if index is None:
        return out
    for path in sorted(S.files(index, "common/defines"), key=str):
        if not str(path).endswith(".lua"):
            continue
        for define, kind in names.items():
            for m in re.finditer(rf"(?<![A-Z_]){define}\s*=\s*([0-9.]+)", S.read(path)):
                out[kind] = float(m.group(1))
    return out


def bomb_rows(scan: S.SaveScan, index, me: str) -> dict:
    """#1265, #1332: per kind, the free bombs and the production progress toward the next one."""
    counts = raid_plan.bomb_counts(scan, me)
    progress = raid_plan.bomb_progress(scan, me)
    whole = raid_plan.save_bombs(scan, me)
    on_raids = raid_plan.bombs_on_live_raids(scan, me)
    claims = raid_plan.bomb_claims(scan, me)
    block = scan.country(me, "nukes") or {}
    stocks = [e for e in S.items(block) if isinstance(e, dict)]
    ready = {k: int(S.num(e.get("nukes_ready"))) for k, e in zip(NUKE_TYPES, stocks, strict=False)}
    unit = raid_plan.BOMB_UNIT
    out = {}
    for kind in NUKE_TYPES:
        have, done = counts.get(kind), progress.get(kind, 0.0)
        row = {"bombs": have if have is not None else raid_plan.NO_CONFIRMED_COUNT,
               "production_progress": f"{done:.1f} of {unit:g} toward the next bomb "
                                      f"({100 * done / unit:.0f}%)",
               "save_nukes_ready": ready.get(kind, 0)}
        if on_raids.get(kind):
            row["bombs_on_your_raids"] = on_raids[kind]
        claim = claims.get(kind) or {}
        if claim.get("awaiting"):
            row["raids_awaiting_a_bomb"] = claim["awaiting"]
            row["awaiting_note"] = ("planned nuclear raids that carry no bomb yet: each holds one "
                                    "bomb of the stock, which the game takes at a later daily "
                                    "tick, so those bombs are not counted as free")
        if claim.get("uncovered"):
            row["raids_without_a_bomb"] = claim["uncovered"]
            row["without_note"] = ("these raids carry no bomb and your stock has none left for "
                                   "them: they cannot drop one until a bomb is made. Cancel one "
                                   "(cancel_raid) or wait for production")
        if have is None and kind in whole:
            row["inferred_bombs"] = whole[kind]
            row["inferred_note"] = ("floor(amount / 1000) for this block, not confirmed as a "
                                    "count in this save")
        out[kind] = row
    return out


@detector
def detect_bombs(prev_ctx, ctx) -> list:
    """#1228: the country's own bomb stock rose since the previous save."""
    if prev_ctx is None or ctx is None:
        return []
    old, new = save_text_of(prev_ctx), save_text_of(ctx)
    if not old or not new or old == new:
        return []
    me = str(ctx.tag).upper()
    from . import readings

    def stock(text: str) -> dict:
        # a save's reading is kept until the save after it has been compared (readings.kept)
        return readings.kept(text, "projects_raids.bomb_stock", lambda: bomb_stock(text, me), me)

    return bomb_alerts(stock(old), stock(new), me, save_date(new))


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
    held = bomb_rows(scan, index, me) if scan.country(me, "nukes") is not None else {}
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
            "bombs_note": "bombs is your free bombs of each kind: the save's nukes amount over 1000 "
                          "(1000 a bomb, the rest is progress toward the next; fission checked "
                          "against the game's own num_of_nukes), less the bombs already on your "
                          "raids. A nuclear or thermonuclear strike takes its bomb from stock "
                          "when it is planned, not when it launches. Cancelling a nuclear raid "
                          "that carries a bomb puts it back in your stock. save_nukes_ready "
                          "is shown as the save writes it; its meaning is not confirmed",
            "reactors": _reactors(scan, me, kinds),
            "reactor_effects": buildings,
            "projects": projects,
            "strikes": strikes,
            "how": "bombs come from nuclear_production: each day the amount grows by 1000 x "
                   "nuclear_production / NUCLEAR_BOMB_PRODUCTION_SCALE (2555), so 1 point is one "
                   "bomb in 7 years (V1-B's USA, 4.70 a day, had 12). Technology alone gives a "
                   "fraction of a point; nuclear reactors are what make bombs in wartime: each "
                   "one multiplies nuclear_production (reactor_effects). Queue one with "
                   "queue_construction (building nuclear_reactor or nuclear_reactor_heavy_water, "
                   "a state you own and control; one per state) once sp_nuclear_reactor is "
                   "completed: your civilian factories build it, as on the construction screen. "
                   "Bombs are dropped through a nuclear raid once sp_nuclear_bomb is "
                   "completed (raid category nuclear_raids)",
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

#: The raid weight is a percent of the game's own chance (100 = unchanged, 300 = three times as
#: likely, 0 = never), in steps of 25: an ai_strategy value is a constant in script, so the live
#: channel's shared ladder (raid_ladder_text) has one step per 25. The strategy's value is
#: weight - 100 (ai_strategy raid_target_country takes a percent change).
RAID_MAX = 600
RAID_STEP = 25
RAID_VAR = "llmb_raid_w"


def raid_value(args: dict) -> int:
    """The ai_strategy value an order asks for: ``weight`` (0..600, 100 = unchanged) as
    ``weight - 100``, or a plan's older ``value`` (-100..500) as it is; rounded to a step of 25,
    as the live ladder rounds."""
    if args.get("weight") not in (None, ""):
        try:
            weight = float(args.get("weight"))
        except (TypeError, ValueError):
            raise hooks.OrderError(f"weight is a number, got {args.get('weight')!r}") from None
        if not 0 <= weight <= RAID_MAX:
            raise hooks.OrderError(f"weight is a percent between 0 and {RAID_MAX} (100 = unchanged)")
        if weight != int(weight):
            # the live cell carries a whole number (mb_ops truncates); refuse rather than differ
            raise hooks.OrderError(f"weight is a whole number, got {args.get('weight')!r}")
        value = weight - 100
    else:
        try:
            value = float(args.get("value"))
        except (TypeError, ValueError):
            raise hooks.OrderError(f"value is a number, got {args.get('value')!r}") from None
        if not -100 <= value <= RAID_MAX - 100:
            raise hooks.OrderError("value is a percent between -100 and 500")
    return int(RAID_STEP * round(value / RAID_STEP))


@hooks.order("raid_priority",
             "Steered: weight the game's AI raids (air, paratrooper, nuclear, land) against a "
             "country. weight is a percent of the game's own chance of picking that country's "
             "targets: 100 = unchanged, 300 = three times as likely, 50 = half, 0 = never "
             f"(0..{RAID_MAX}, in steps of {RAID_STEP}). Sent during the game, a new weight "
             "replaces the one sent before for that country. The AI still pays each raid's "
             "command power, preparation and units, and launches only what the game lets it.",
             {"type": "object", "properties": {
                 "target": {"type": "string", "description": "A country tag, e.g. GER."},
                 "weight": {"type": "integer", "minimum": 0, "maximum": RAID_MAX,
                            "multipleOf": RAID_STEP}},
              "required": ["target", "weight"]})
def raid_priority(args: dict, tag: str, index) -> list[str]:
    target = str(args.get("target") or "").upper()
    if not _TAG.match(target):
        raise hooks.OrderError(f"target {args.get('target')!r} is not a country tag")
    if target == tag.upper():
        raise hooks.OrderError("the target is your own country")
    tags = getattr(index, "tags", None)
    if tags and target not in tags and not re.match(r"^D\d{2}$", target):
        raise hooks.OrderError(f"there is no country {target} in this game")
    value = raid_value(args)
    mark = _marker("raid_priority", {"target": target, "value": value})
    return [f"if = {{ limit = {{ country_exists = {target} }} add_ai_strategy = {{ type = "
            f"raid_target_country id = {target} value = {value} }} {mark} }}"]


# --- the raids screen's own commands (#1023) --------------------------------------------------

_ID_ARG = {"type": "integer", "minimum": 1}
_RAID_ARG = {"raid": {**_ID_ARG, "description": "The raid's id (raids view, your_raids)."}}


def _routed(name: str, tag: str) -> None:
    if tag.upper() not in ROUTED:
        raise hooks.OrderError(
            f"{name} is carried only by the command DLL (the raids screen's own command): this "
            "game has no raid route (raids=command and --command-dll). raid_priority weights the "
            "game's AI raids instead")


def _carried(name: str, args: dict) -> list[str]:
    # the order goes by command (deskcmd.RaidRoute); in a plan the game reads it only logs
    return [_marker(name, args)]


@hooks.order("plan_raid",
             "Plan a raid as the raids screen does, through its own command (DLL): the raid type "
             "(raids view), one target (target_province; target_state; or target_building with "
             "target_province, where it stands), one unit of yours that meets the type's "
             "requirements (air_wing or division, by id) and the source it starts from (source: "
             "air_base or rocket_site with source_state, naval_base or a building with "
             "source_province and source_building, carrier or submarine with source_ship; left "
             "out, the air wing's own base). The game charges the type's command power and runs "
             "its preparation days; a nuclear type takes a bomb of its kind from stock. Refused "
             "with the reason when the screen would not offer it; the game's own check decides "
             "the rest. The raids view shows the new raid's id and phase.",
             {"type": "object", "properties": {
                 "type": {"type": "string", "description": "The raid type id, e.g. nuclear_strike."},
                 "target_province": _ID_ARG, "target_state": _ID_ARG,
                 "target_building": {"type": "string",
                                     "description": "A building id, e.g. air_facility."},
                 "air_wing": _ID_ARG, "division": _ID_ARG,
                 "source": {"type": "string", "enum": list(raid_plan.SOURCES)},
                 "source_state": _ID_ARG, "source_province": _ID_ARG, "source_ship": _ID_ARG,
                 "source_building": {"type": "string"},
                 "risk_level": {"type": "integer", "minimum": 0, "maximum": 2,
                                "description": "0 low, 1 medium (the default), 2 high."},
                 "auto_launch": {"type": "boolean",
                                 "description": "Launch by itself once prepared."}},
              "required": ["type"]})
def plan_raid(args: dict, tag: str, index) -> list[str]:
    _routed("plan_raid", tag)
    rtype = str(args.get("type") or "")
    if not re.match(r"^[A-Za-z0-9_]+$", rtype):
        raise hooks.OrderError(f"type {rtype!r} is not a raid type id")
    types, _cats = S.cached(index, "raids", _raid_defs) if index is not None else ({}, {})
    if types and rtype not in types:
        raise hooks.OrderError(f"there is no raid type {rtype!r} (open the raids view for the list)")
    if not any(args.get(k) for k in ("target_province", "target_state")):
        raise hooks.OrderError("plan_raid needs target_province or target_state (and "
                               "target_building for a building)")
    if bool(args.get("air_wing")) == bool(args.get("division")):
        raise hooks.OrderError("a raid takes one unit: air_wing or division")
    return _carried("plan_raid", args)


@hooks.order("launch_raid",
             "Launch a prepared raid of yours (phase PREPARED), as the raids screen's launch button "
             "does, through its own command (DLL). Most types launch only at war with the target.",
             {"type": "object", "properties": _RAID_ARG, "required": ["raid"]})
def launch_raid(args: dict, tag: str, index) -> list[str]:
    _routed("launch_raid", tag)
    if not str(args.get("raid") or "").isdigit():
        raise hooks.OrderError("launch_raid needs raid, the raid's id")
    return _carried("launch_raid", args)


@hooks.order("cancel_raid",
             "Cancel a raid of yours that is assembling, preparing or prepared, as the raids "
             "screen's cancel button does, through its own command (DLL); its command power "
             "comes back as the game gives it, and a nuclear bomb already on the raid goes back "
             "to your stock.",
             {"type": "object", "properties": _RAID_ARG, "required": ["raid"]})
def cancel_raid(args: dict, tag: str, index) -> list[str]:
    _routed("cancel_raid", tag)
    if not str(args.get("raid") or "").isdigit():
        raise hooks.OrderError("cancel_raid needs raid, the raid's id")
    return _carried("cancel_raid", args)


@hooks.order("set_raid_risk",
             "Turn the risk dial of a raid of yours that is assembling, preparing or prepared, as "
             "the raids screen does, through its own command (DLL): 0 low, 1 medium (the default), "
             "2 high. A higher risk raises the success chance and the chance of disaster "
             "(RAID_*_RISK_SETTING_* in the defines).",
             {"type": "object", "properties": {
                 **_RAID_ARG,
                 "risk_level": {"type": "integer", "minimum": 0, "maximum": 2,
                                "description": "0 low, 1 medium, 2 high."}},
              "required": ["raid", "risk_level"]})
def set_raid_risk(args: dict, tag: str, index) -> list[str]:
    _routed("set_raid_risk", tag)
    if not str(args.get("raid") or "").isdigit():
        raise hooks.OrderError("set_raid_risk needs raid, the raid's id")
    if str(args.get("risk_level")) not in ("0", "1", "2"):
        raise hooks.OrderError("set_raid_risk needs risk_level 0, 1 or 2")
    return _carried("set_raid_risk", args)


@hooks.order("set_raid_auto_launch",
             "Turn auto-launch on or off for a raid of yours that is assembling, preparing or "
             "prepared, as the raids screen's toggle does, through its own command (DLL). With it "
             "on, the game launches the raid by itself once it is prepared and its success chance "
             "is above min_success (0, 20, 40, 60 or 80; default 40).",
             {"type": "object", "properties": {
                 **_RAID_ARG,
                 "auto_launch": {"type": "boolean", "description": "true: launch by itself."},
                 "min_success": {"type": "integer", "enum": [0, 20, 40, 60, 80],
                                 "description": "With auto_launch true: the success chance the "
                                                "game waits for before it launches, as the screen's "
                                                "list offers (default 40)."}},
              "required": ["raid", "auto_launch"]})
def set_raid_auto_launch(args: dict, tag: str, index) -> list[str]:
    _routed("set_raid_auto_launch", tag)
    if not str(args.get("raid") or "").isdigit():
        raise hooks.OrderError("set_raid_auto_launch needs raid, the raid's id")
    if not isinstance(args.get("auto_launch"), bool):
        raise hooks.OrderError("set_raid_auto_launch needs auto_launch, true or false")
    return _carried("set_raid_auto_launch", args)


#: The live channel's raid ladder: one scripted effect per target of modgen.DEFAULT_TAGS, a static
#: file committed in mod/llm_bridge (mod_texts; a test keeps it equal to the generator), shared by
#: every country. The op's leaf (one per target, the weight carried in its cell, not branched on)
#: copies the cell into RAID_VAR and calls the target's ladder. The ladder rounds the weight to a
#: step, then adds only the DIFFERENCE from the value the live channel applied last
#: (``llmb_raid_cur_<T>``): add_ai_strategy entries of one type and id are kept side by side, not
#: merged (a 1.20 autosave holds ``persistent_strategy={ type=6 id=2 value=-200 }`` twice in one
#: country), so the game sums them, and a second post must not stack on the first. A plan's
#: raid_priority (applied once at launch) is a separate entry the live weight adds to.
RAID_LADDER_FILE = "common/scripted_effects/llm_bridge_raid_ladder.txt"


def raid_ladder_effect(target: str) -> str:
    return f"llm_bridge_raid_ladder_{target}"


def raid_cur_var(target: str) -> str:
    return f"llmb_raid_cur_{target}"


def raid_ladder_text(targets) -> str:
    """The ladder file (check_variable: triggers_documentation.md; set_temp_variable /
    subtract_from_temp_variable: effects_documentation.md:7822/8199; add_ai_strategy:
    effects_documentation.md:742, raid_target_country: common/ai_strategy/_documentation.md:667)."""
    out = ["# GENERATED by hoi4_harness.projects_raids (python -m hoi4_harness.projects_raids --write "
           "mod/llm_bridge). Do not edit by hand.",
           f"# {RAID_VAR}: the weight in percent (100 = unchanged); llmb_raid_r: its value (weight - 100) "
           f"at the nearest step of {RAID_STEP};",
           "# llmb_raid_cur_<TAG>: the value applied last; only the difference is added.",
           "# Called by the live op's leaf (llmb_mb_a1: the weight) in the raiding country's scope.", ""]
    steps = list(range(0, RAID_MAX + 1, RAID_STEP))
    deltas = [d for d in range(-RAID_MAX, RAID_MAX + 1, RAID_STEP) if d]
    for target in targets:
        cur = raid_cur_var(target)
        out.append(f"{raid_ladder_effect(target)} = {{")
        out.append(f"\tif = {{ limit = {{ country_exists = {target} }}")
        out.append(f"\tset_variable = {{ {RAID_VAR} = llmb_mb_a1 }}")
        for i, weight in enumerate(steps):
            setr = f"set_temp_variable = {{ llmb_raid_r = {weight - 100} }}"
            if i == len(steps) - 1:
                out.append(f"\telse = {{ {setr} }}")
                continue
            word = "if" if i == 0 else "else_if"
            limit = f"check_variable = {{ {RAID_VAR} < {weight + RAID_STEP // 2 + 1} }}"
            out.append(f"\t{word} = {{ limit = {{ {limit} }} {setr} }}")
        out.append("\tset_temp_variable = { llmb_raid_d = llmb_raid_r }")
        out.append(f"\tsubtract_from_temp_variable = {{ llmb_raid_d = {cur} }}")
        for i, delta in enumerate(deltas):
            word = "if" if i == 0 else "else_if"
            out.append(f"\t{word} = {{ limit = {{ check_variable = {{ llmb_raid_d = {delta} }} }} "
                       f"add_ai_strategy = {{ type = raid_target_country id = {target} value = {delta} }} }}")
        out.append(f"\tset_variable = {{ {cur} = llmb_raid_r }}")
        out += ["\t}", "}", ""]
    return "\n".join(out)


def raid_targets(index=None) -> tuple[str, ...]:
    """The rows of the AI ops' target table ``ai.targets`` as mb_ops.live_tables builds it for an
    install (no target_tags: modgen.target_tags, every tag of the playset, #703), so the pick
    file maps a row to the tag the table holds there. test_419 checks the two agree."""
    from .modgen import target_tags

    return target_tags(getattr(index, "tags", None) or () if index is not None else ())


def laddered(index=None, tags=None) -> tuple[str, ...]:
    """The countries with a raid ladder: modgen.DEFAULT_TAGS the playset defines (``tags``), and in
    a mod the countries of its own that hold land (diplo_live.table_for, #1191)."""
    from .diplo_live import table_for
    from .modgen import DEFAULT_TAGS, default_tags

    more = table_for(index).steer - set(DEFAULT_TAGS) if index is not None else ()
    return (*default_tags(tags), *sorted(more))


def raid_branches(index, tag: str) -> tuple[tuple[int, ...], set[tuple[int, ...]]]:
    """The target rows ``tag``'s raid_priority finds a ladder for (mb_ops.LiveOp.branches)."""
    have = set(laddered(index)) - {tag.upper()}
    return (0,), {(r,) for r, t in enumerate(raid_targets(index), 1) if t in have}


def _live_raid(tag: str, args: dict) -> str:
    """The live leaf: one call for every target (the per-country op file has a 12 MB budget).
    The target's row rides in cell a0 (carried) and the weight in a1; the pick file turns the
    row into the target's ladder, never the country's own, and the ladder guards like the plan
    (the target exists)."""
    return f"{PICK_RAID} = yes"


# --- special project preference ------------------------------------------------------------------
# A project's ai_will_do decides which project the AI starts in a free facility. The order sets
# the country flag llmb_sp_<project>; the mod overrides the project files with copies in which
# every project's ai_will_do gets
# ``modifier = { add = 1000 ROOT = { has_country_flag = llmb_sp_<project> } }``: the flagged
# project is started first, in the next facility of its specialisation that is free, with a
# scientist the AI picks, taking the prototype time and resources the game charges. The patch is
# the same for every plan, so the live channel can set the flag with no new file.
#
# The scope is ROOT, the country (#547). common/special_projects/projects/documentation.md says
# "current Project scope - FROM = country" for ai_will_do, but the game evaluates FROM there as
# the project: rehearsals 8 and 9 logged "has_country_flag: Invalid Scope, supported: Country,
# provided: Special Project" for every patched project (161 and 68 lines), so the flag never
# counted. Every ai_will_do of 1.20's own project files names the country as ROOT
# (rocket_projects.txt ``ROOT = { tag = GER }``, nuclear_projects.txt ``ROOT = { original_tag =
# USA }``, land_projects.txt ``ROOT = { is_major = no }``), and none of those lines is in either
# error.log.
#
# Prototype reward options: the split (#554). 1.20 gives an option no weight (#547: ``ai_chance``
# was "Unexpected token" 144 times at load), and the game's AI takes an AI country's option the
# moment the reward rolls: no save at hand holds a rolled reward whose option is still undefined
# (two 1.20 saves, 1941 and 1944, every country), so there is no window to answer in later. Two
# routes were weighed and not taken:
#
# * ``sp:<project> = { complete_prototype_reward_option = { prototype_reward = R
#   prototype_reward_option = O } }`` (effects_documentation.md, scope SPECIAL_PROJECT; the key
#   is ``prototype_reward_option`` in hoi4.exe's token table, the documentation's example spells
#   it ``prototyp_reward_option``) GRANTS the option: it checks only the reward's fire_only_once
#   and allowed, not that the reward was rolled or is waiting. Fired when the game's AI has
#   already taken its own option it is a second reward; fired ahead of the roll it is a reward
#   with no prototype iteration behind it. A player gets one option per rolled reward, so this is
#   not a player's action.
# * the command DLL posting ``CPrototypeRewardOptionCommand``, the UI's own choice, answers a
#   window that an AI country never has open, and its layout is not read yet.
#
# What the patch does instead changes nothing about when or how often a reward comes, only which
# option it carries. Each choice reward R with options O1..On (``_choice_options``) is kept, and n
# copies are written next to it, ``R__llmb<k>``, each a copy of R (threshold, weight, fire_only_once,
# narrative names R's) with the one option Ok:
#
# * R's weight gets ``modifier = { factor = 0 FROM = { check_variable = { llmb_po_R > 0 } } }``
#   and copy k's ``modifier = { factor = 0 NOT = { FROM = { check_variable = { llmb_po_R = k } } } }``.
#   In a reward's weight ROOT is the project and FROM the country (prototype_rewards/
#   documentation.md, and 1.20's own generic_nuclear_prototype_rewards.txt weighs
#   ``FROM = { NOT = { has_government = fascism } }``). So with no pick R alone can roll, as in the
#   game; with pick k copy k alone can, at R's weight: the roll is the game's, the option is the
#   LLM's, and with one option the AI has nothing to choose.
# * a reward that fires once could fire once as R and once more as a copy after the pick, so every
#   option of R and of each copy sets the project flag ``llmb_pf_R`` (``FROM = { set_project_flag }``
#   in country_effects, where FROM is the project: the same files use
#   ``FROM = { add_project_progress_ratio }`` there), and the family's weights get
#   ``modifier = { factor = 0 has_project_flag = llmb_pf_R }``.
# * a generic reward's copies are added to every project's generic_prototype_rewards list that
#   names R.
#
# The project's history then reads ``prototype_reward=R__llmb<k> option=Ok``: the view maps the copy
# back to R. Not seen in a game yet; the checks a run must make are in docs/llm-decisions.md.

PROJECT_FOLDER = "common/special_projects/projects"
REWARD_FOLDER = "common/special_projects/prototype_rewards"
PROJECT_FLAG = "llmb_sp_"
OPTION_FLAG = "llmb_po_"
#: The project flag a fire-once choice reward's family sets when any of it fires (#554).
FIRED_FLAG = "llmb_pf_"
#: A split copy of a choice reward is ``<reward><VARIANT><k>`` (#554).
VARIANT = "__llmb"
_VARIANT_RE = re.compile(r"__llmb\d+$")
#: The country inside a project's ai_will_do (#547: not FROM, which is the project there).
PROJECT_SCOPE = "ROOT"
_ID = re.compile(r"^[A-Za-z0-9_]{1,80}$")
#: A reward or option token (1.20 has option tokens of 85 characters, #554 review).
_TOKEN = re.compile(r"^[A-Za-z0-9_]{1,128}$")
#: An option as the order and the live table name it: the bare token when one reward offers it,
#: or ``<reward>:<option>`` (always valid; the only form for a token two rewards share, as 1.20's
#: stronghold collapse_01 and collapse_02 do).
_OPTION_KEY = re.compile(r"^[A-Za-z0-9_]{1,128}(:[A-Za-z0-9_]{1,128})?$")


def option_variable(reward: str) -> str:
    """The country variable that holds the chosen option of a reward (its 1-based position)."""
    return f"{OPTION_FLAG}{reward}"


def _apply(text: str, edits: list[tuple[int, str]]) -> str:
    for pos, insert in sorted(edits, key=lambda e: -e[0]):
        text = text[:pos] + insert + text[pos:]
    return text


def variant(reward: str, k: int) -> str:
    """The split copy of ``reward`` that carries its k-th option (1-based)."""
    return f"{reward}{VARIANT}{k}"


def base_reward(token: str) -> str:
    """The choice reward a split copy stands for (``token`` itself when it is no copy)."""
    return _VARIANT_RE.sub("", str(token))


def _weight_edits(doc, a: int, b: int, mods: list[str]) -> list[tuple[int, str]]:
    """Add ``mods`` to the reward ``(a, b)``'s weight, or give it one at the game's default
    (NProject ITERATION_REWARD_DEFAULT_WEIGHT = 1.0) when it has none."""
    body = " ".join(mods)
    weight = doc.blocks(a + 1, b, "weight")
    if weight:
        return [(weight[0][1], f" {body} ")]
    return [(b, f"\tweight = {{ base = 1 {body} }}\n")]


def _fired_edits(doc, oa: int, ob: int, reward: str) -> list[tuple[int, str]]:
    """Make the option ``(oa, ob)`` set the family's fired flag on its project (FROM in
    country_effects)."""
    effect = f"FROM = {{ set_project_flag = {FIRED_FLAG}{reward} }}"
    for ia, ib in doc.blocks(oa + 1, ob, "iteration_output"):
        country = doc.blocks(ia + 1, ib, "country_effects")
        if country:
            return [(country[0][1], f" {effect} ")]
        return [(ib, f" country_effects = {{ {effect} }} ")]
    return [(ob, f" iteration_output = {{ country_effects = {{ {effect} }} }} ")]


def _key_start(text: str, brace: int) -> int:
    """Where the ``key = {`` whose brace is at ``brace`` starts."""
    m = re.search(r"[A-Za-z0-9_.\-]+\s*=\s*$", text[:brace])
    return m.start() if m else brace


def reward_split(doc, ident: str, a: int, b: int) -> tuple[list[tuple[int, str]], dict[str, list[str]]]:
    """The edits that split the choice reward ``ident = { (a) ... (b) }`` (``prototype_reward``
    with a ``token`` for the generic files' second form), and ``{reward: [copies]}``. No edit
    and no copy when it is not a choice the harness steers (``_choice_options``)."""
    text = doc.text
    reward = doc.value(a + 1, b, "token") if ident == "prototype_reward" else ident
    options = _choice_options(doc, a, b)
    if not reward or not _TOKEN.match(reward) or VARIANT in reward or not options:
        return [], {}
    once = doc.value(a + 1, b, "fire_only_once") == "yes"
    var = option_variable(reward)
    guard = [f"modifier = {{ factor = 0 has_project_flag = {FIRED_FLAG}{reward} }}"] if once else []
    edits = _weight_edits(doc, a, b, [f"modifier = {{ factor = 0 FROM = {{ check_variable = {{ "
                                      f"var = {var} value = 0 compare = greater_than }} }} }}", *guard])
    if once:
        for _t, oa, ob in options:
            edits += _fired_edits(doc, oa, ob, reward)
    copies = []
    for k, (_token, keep_a, keep_b) in enumerate(options, 1):
        # (start, end, insert) in the file's positions: the other options cut, the rest inserts
        ops = [(_key_start(text, oa), ob + 1, "") for _t, oa, ob in options if oa != keep_a]
        ops += [(pos, pos, ins) for pos, ins in _weight_edits(
            doc, a, b, [f"modifier = {{ factor = 0 NOT = {{ FROM = {{ check_variable = {{ "
                        f"var = {var} value = {k} compare = equals }} }} }} }}", *guard])]
        if once:
            ops += [(pos, pos, ins) for pos, ins in _fired_edits(doc, keep_a, keep_b, reward)]
        if not doc.blocks(a + 1, b, "narrative"):
            ops.append((a + 1, a + 1, f" narrative = {{ name = {reward} desc = {reward}_desc }}"))
        name = variant(reward, k)
        body = text[a:b + 1]
        for start, end, insert in sorted(ops, key=lambda o: (-o[0], -o[1])):
            body = body[:start - a] + insert + body[end - a:]
        if ident == "prototype_reward":
            body = re.sub(r"(\btoken\s*=\s*)\"?" + re.escape(reward) + r"\"?(?![A-Za-z0-9_])",
                          rf"\g<1>{name}", body, count=1)
            copies.append(f"prototype_reward = {body}")
        else:
            copies.append(f"{name} = {body}")
    indent = text[text.rfind("\n", 0, a) + 1:_key_start(text, a)]
    indent = indent if indent.strip() == "" else ""
    edits.append((b + 1, "".join(f"\n{indent}{c}" for c in copies)))
    return edits, {reward: [variant(reward, k) for k in range(1, len(options) + 1)]}


def project_patch(text: str, generic: dict[str, list[str]] | None = None) -> str:
    """A project file with every project's ai_will_do gated on its flag, every unique choice
    reward split (``reward_split``), and the copies of the generic choice rewards in ``generic``
    added after each ``generic_prototype_rewards`` entry that names their reward."""
    doc = _Doc(text, strict=False)
    edits: list[tuple[int, str]] = []
    for ident, a, b in _children(doc, -1, len(text)):
        if not _ID.match(ident):
            continue
        mod = f"modifier = {{ add = 1000 {PROJECT_SCOPE} = {{ has_country_flag = {PROJECT_FLAG}{ident} }} }}"
        ai = doc.blocks(a + 1, b, "ai_will_do")
        if ai:
            edits.append((ai[0][1], f" {mod} "))
        else:
            edits.append((b, f"\tai_will_do = {{ base = 1 {mod} }}\n"))
        for ua, ub in doc.blocks(a + 1, b, "unique_prototype_rewards"):
            for reward, ra, rb in list(_children(doc, ua, ub)):
                edits += reward_split(doc, reward, ra, rb)[0]
        for ga, gb in doc.blocks(a + 1, b, "generic_prototype_rewards"):
            for m in re.finditer(r"[A-Za-z0-9_]+", text[ga + 1:gb]):
                if m.group() in (generic or {}) and not doc.in_comment(ga + 1 + m.start()):
                    edits.append((ga + 1 + m.end(), " " + " ".join(generic[m.group()])))
    return _apply(text, edits)


def reward_patch(text: str) -> tuple[str, dict[str, list[str]]]:
    """A generic prototype reward file with its choice rewards split, and their copies."""
    doc = _Doc(text, strict=False)
    edits: list[tuple[int, str]] = []
    copies: dict[str, list[str]] = {}
    for ident, a, b in list(_children(doc, -1, len(text))):
        more, names = reward_split(doc, ident, a, b)
        edits += more
        copies.update(names)
    return _apply(text, edits), copies


def project_files(index, tag: str) -> dict[str, str]:
    """:func:`_project_files` through the disk cache (#823): the playset's and the tag's alone."""
    from . import gencache

    ps = gencache.playset_key(index)
    return dict(gencache.memo("project_files", ps and gencache.digest(ps, tag),
                              lambda: _project_files(index, tag)))


def _project_files(index, tag: str) -> dict[str, str]:
    """Every project file of the playset, patched, and every generic reward file with a choice
    reward in it, split (plan-independent: live-channel ready)."""
    if index is None or getattr(index, "playset", None) is None:
        return {}
    from . import industry_files as files

    out: dict[str, str] = {}
    generic: dict[str, list[str]] = {}
    for rel, path in files.source_files(index, REWARD_FOLDER).items():
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        patched, copies = reward_patch(text)
        if copies:
            generic.update(copies)
            out[rel] = hooks.patched_header("projects_raids", tag) + patched
    for rel, path in files.source_files(index, PROJECT_FOLDER).items():
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        out[rel] = hooks.patched_header("projects_raids", tag) + project_patch(text, generic)
    return dict(sorted(out.items()))


@hooks.order("prefer_special_project",
             "Steered: start this special project next: the AI starts it in the next free "
             "facility of its specialisation, with the scientist it picks, paying the prototype "
             "time and resources the game charges (the project must be available to you: parents "
             "done, DLC, conditions). A project already completed or under way cannot be started "
             "again: the order is refused. clear: true drops it. Project ids are in the "
             "special_projects view.",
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
    if _yes(args.get("clear")):
        return [f"clr_country_flag = {PROJECT_FLAG}{project}"]
    # as the live pick: a project already completed or running is not steered (#419)
    return [f"if = {{ limit = {{ {startable(project)} }} set_country_flag = {PROJECT_FLAG}{project} }}"]


def _projects_screen(name: str, instead: str = ""):
    """The body of an order only projectcmd.ProjectRoute carries: reached without the command DLL."""
    def refuse(args: dict, tag: str, index) -> list[str]:
        raise hooks.OrderError(f"{name} goes only through the projects screen's own command (the "
                               f"command DLL, projects=command){instead}")
    refuse.__name__ = name
    return refuse


_FACILITY = {"type": "integer", "description": "the facility's province id (special_projects view)"}
_SCIENTIST = {"type": "integer", "description": "a character id (special_projects view)"}
_PROJECT = {"type": "string"}

hooks.order("start_special_project",
            "Start a special project now, as the projects screen does: in an idle facility of its "
            "specialization (facility: a province id, or the best free one), led by a scientist with "
            "skill in it (scientist: needed when the facility has no lead). It takes the project's "
            "breakthrough points, 1 of its own specialization when it lists no cost. Everything the "
            "game asks is checked first: a start that cannot pass changes nothing and says what is "
            "missing. The special_projects view lists what each idle facility can start.",
            {"type": "object", "properties": {"project": _PROJECT, "facility": _FACILITY,
                                              "scientist": _SCIENTIST},
             "required": ["project"]})(_projects_screen(
                 "start_special_project",
                 "; no effect starts a project at a player's price. prefer_special_project steers the "
                 "AI to start it in the next free facility of its kind"))

hooks.order("assign_scientist",
            "Put one of your free scientists in charge of an idle special project facility; a lead it "
            "has goes free. The scientist needs skill in the facility's specialization. While a "
            "project runs the lead cannot be swapped: remove_scientist first.",
            {"type": "object", "properties": {"facility": _FACILITY, "scientist": _SCIENTIST},
             "required": ["facility", "scientist"]})(_projects_screen("assign_scientist"))

hooks.order("remove_scientist",
            "Take the lead scientist out of a special project facility: at once when it is idle, in "
            "10 days when a project runs.",
            {"type": "object", "properties": {"facility": _FACILITY},
             "required": ["facility"]})(_projects_screen("remove_scientist"))

hooks.order("cancel_special_project",
            "Cancel a special project that is under way. The facility is free after 10 days; the "
            "breakthrough points come back only when no prototype iteration was finished. "
            "start_special_project on it within those days takes the cancelling back.",
            {"type": "object", "properties": {"project": _PROJECT},
             "required": ["project"]})(_projects_screen("cancel_special_project"))

hooks.order("recruit_scientist",
            "Recruit a scientist from your pool (recruits in the special_projects view) for political "
            "power: 25, 50, 75, then 100, rising with the scientists you have available. Refused when "
            "you cannot pay the most it can cost.",
            {"type": "object", "properties": {"scientist": _SCIENTIST},
             "required": ["scientist"]})(_projects_screen("recruit_scientist"))

hooks.order("dismantle_facility",
            "Dismantle an idle special project facility for good: it takes 100 days. abort: true "
            "stops a dismantling under way.",
            {"type": "object", "properties": {"facility": _FACILITY, "abort": {"type": "boolean"}},
             "required": ["facility"]})(_projects_screen("dismantle_facility"))

hooks.order("share_facility",
            "Put one of your special project facilities into your faction's joint research, for 1 "
            "faction initiative: each ally can then lend it a scientist, which speeds its projects "
            "up. A faction shares at most 3. stop: true takes it back, and their scientists go home.",
            {"type": "object", "properties": {"facility": _FACILITY, "stop": {"type": "boolean"}},
             "required": ["facility"]})(_projects_screen("share_facility"))

hooks.order("lend_scientist",
            "Lend one of your free scientists to a facility an ally shares (faction_research in the "
            "special_projects view) for 25 political power. They work at a quarter of their strength; "
            "you get 10% of the progress of each finished iteration for the same project, and "
            "contribution in your faction every day. One per facility.",
            {"type": "object", "properties": {"facility": _FACILITY, "scientist": _SCIENTIST},
             "required": ["facility", "scientist"]})(_projects_screen("lend_scientist"))

hooks.order("recall_scientist",
            "Call a scientist you lent to an ally's facility home. It takes 10 days and works only for "
            "the last one that joined the facility, if nobody joins or leaves meanwhile; else only the "
            "facility's owner can send them home, by no longer sharing it.",
            {"type": "object", "properties": {"scientist": _SCIENTIST},
             "required": ["scientist"]})(_projects_screen("recall_scientist"))


@hooks.order("prefer_prototype_option",
             "Pick the option a prototype reward choice takes (the special_projects view lists "
             "each project's prototype_choices and their option ids; give reward too, or "
             "option as <reward>:<option>, when two rewards offer the same option). The game "
             "still rolls the reward at the end of a prototype iteration, when and as often as "
             "it would; when it rolls this reward it can only come with this option. Not yet "
             "verified in a game. A reward that already rolled is not changed. A later pick of "
             "another option of the same reward replaces it.",
             {"type": "object", "properties": {"option": {"type": "string"},
                                               "reward": {"type": "string"}},
              "required": ["option"]})
def prefer_prototype_option(args: dict, tag: str, index) -> list[str]:
    option = str(args.get("option") or "")
    if args.get("reward") and ":" not in option:
        option = f"{args['reward']}:{option}"
    if not _OPTION_KEY.match(option):
        raise hooks.OrderError(f"option {option!r} is not a prototype option id")
    if args.get("clear") not in (None, False, "", "no"):
        raise hooks.OrderError("there is no clear: pick another option of the same reward, which "
                               "replaces this one")
    index = index if index is not None else _bound_index()
    if index is None or getattr(index, "playset", None) is None:
        raise hooks.OrderError("no playset to find the option's reward in")
    known = option_choices(index)
    if option not in known:
        shared = sorted(k.split(":")[0] for k in known if k.endswith(f":{option}"))
        if len(shared) > 1:
            raise hooks.OrderError(f"{len(shared)} rewards offer option {option} "
                                   f"({', '.join(shared)}): give reward too")
        raise hooks.OrderError(f"no prototype reward choice in this playset has an option "
                               f"{option} (a reward with one option is not a choice)")
    reward = known[option][0]
    position = _reward_options(index)[reward].index(option.split(":")[-1]) + 1
    return [f"set_variable = {{ {option_variable(reward)} = {position} }}"]


def _reward_options(index) -> dict[str, list[str]]:
    """``{reward: [options in file order]}`` for every choice reward of the playset."""
    out: dict[str, list[str]] = {}
    for d in (S.cached(index, "special_projects", _project_defs) or {}).values():
        out.update(d.get("choices", {}))
    out.update(S.cached(index, "generic_prototype_choices", _generic_choices))
    return out


def _yes(value) -> bool:
    """A boolean argument as the plan gives it (True) or as the live table decodes it ("yes")."""
    return value is True or str(value).lower() in ("yes", "true", "1")


@hooks.mod_files
def special_project_files(index, tag: str, plan: dict, refused: list) -> dict[str, str]:
    wanted = any(isinstance(a, dict) and a.get("name") in ("prefer_special_project",
                                                           "prefer_prototype_option")
                 for rule in (plan or {}).get("rules") or [] for a in (rule or {}).get("do") or [])
    return project_files(index, tag) if wanted else {}


def live_mod_files(index, tag: str) -> dict[str, str]:
    """The files the live channel's project and option ops need in place before launch: the
    patched project files, and the pick file for this playset's tables (the raid
    ladder is static: mod_texts)."""
    files = project_files(index, tag)
    if files or getattr(index, "tags", None):
        files[PICK_FILE] = pick_text(*_live_lists(index), raid_targets(index), index)
    return files


def mod_texts(tags=None) -> dict[str, str]:
    """The static live-channel files of this module, relative to mod/llm_bridge. ``tags``: the
    playset's country tags (#1099); the ladder names only targets the playset defines."""
    from .modgen import DEFAULT_TAGS, default_tags

    # no tags given: the committed (vanilla) ladder, whatever playset this process installed last
    return {RAID_LADDER_FILE: raid_ladder_text(DEFAULT_TAGS if tags is None else default_tags(tags)),
            PICK_FILE: pick_text(VANILLA_PROJECTS, {r: list(o) for r, o in VANILLA_CHOICES.items()},
                                raid_targets())}


def write_mod(root) -> list:
    from pathlib import Path

    out = []
    for rel, text in mod_texts().items():
        path = Path(root) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        out.append(path)
    return out


# --- the live channel (mb_ops collects LIVE_OPS) ---------------------------------------------------
# The mailbox carries numbers, so each name travels as its row in a table: the raid target in the
# tags the AI ops know (modgen.DEFAULT_TAGS, kept to the playset's), the value in RAID_STEPS, the
# project and the option in the playset's own lists. The tables come from the playset bound to the
# live channel at install (mb_ops.install_live binds it through air_navy.bind_index before it
# collects the ops; bind_index here does the same for this module alone). Unbound (the route table
# at import, CI), they come from the 1.20 install's lists below, so the kinds are live either way;
# the numbers a post carries always come from the tables the install wrote.

_LIVE_INDEX: list = [None]


def bind_index(index) -> None:
    """The playset the live tables are built from (else air_navy's bound index, else 1.20's)."""
    _LIVE_INDEX[0] = index


def _bound_index():
    if _LIVE_INDEX[0] is not None:
        return _LIVE_INDEX[0]
    try:
        from . import air_navy

        return air_navy._LIVE_INDEX[0]
    except Exception:  # noqa: BLE001 - no bound index: the 1.20 lists
        return None


def _live_lists(index=None) -> tuple[tuple[str, ...], dict[str, list[str]]]:
    """(project ids, choice rewards with their options) for the live tables and the pick file
    (``index``: else the bound one; neither: the 1.20 lists)."""
    index = index if index is not None else _bound_index()
    projects, choices = VANILLA_PROJECTS, {r: list(o) for r, o in VANILLA_CHOICES.items()}
    if index is not None and getattr(index, "playset", None) is not None:
        try:
            projects = tuple(sorted(_project_defs(index))) or projects
            choices = ordered_choices(index) or choices
        except Exception:  # noqa: BLE001 - an unreadable playset keeps the 1.20 lists
            pass
    return projects, choices


def _option_rows(choices: dict[str, list[str]]) -> dict[str, tuple[str, int]]:
    """``{key: (reward, position)}`` for every option's keys (``option_keys``, as
    option_choices)."""
    keys = option_keys([(r, o) for r, options in choices.items() for o in options])
    return {key: (reward, k) for reward, options in choices.items()
            for k, option in enumerate(options, 1) for key in keys[(reward, option)]}


# The project, the option and the raid target travel in the op's cell (mb_ops.CARRIED or a
# carried Arg: not branched on), so each country's op file holds one leaf per op (per clear value),
# a single call; the shared pick file turns the row back into what the plan sets. The rows are the
# live tables' (sorted ids; raid_targets for ai.targets), so the file and the tables come from the
# same lists: the committed file from the 1.20 lists, and live_mod_files writes the playset's over
# it at install.
PICK_FILE = "common/scripted_effects/llm_bridge_project_picks.txt"
PICK_PREFER = "llm_bridge_sp_pick_prefer"
PICK_CLEAR = "llm_bridge_sp_pick_clear"
PICK_OPTION = "llm_bridge_po_pick"
PICK_RAID = "llm_bridge_raid_pick"
#: The mailbox answers (mb_ops.OK_RAN / OK_GUARD), written by the prefer pick itself.
OK_DONE, OK_REFUSED = 1, 2


def startable(project: str) -> str:
    """Triggers (country scope): ``project`` is neither completed nor being researched now
    (is_special_project_completed, is_special_project_being_researched:
    triggers_documentation.md, 1.20). A facility can only start a project that passes both."""
    return (f"NOT = {{ is_special_project_completed = sp:{project} }} "
            f"NOT = {{ is_special_project_being_researched = sp:{project} }}")


def pick_text(projects, choices: dict[str, list[str]], targets=(), index=None) -> str:
    """``index``: the playset; one with mods has raid ladders for its own countries too, and a raid
    order against a country that does not exist now answers ok=2 (#1191).
    The shared pick effects (check_variable: triggers_documentation.md; set/clr_country_flag,
    set_variable: effects_documentation.md); llmb_mb_a0 is the row of the op's first argument."""
    out = ["# GENERATED by hoi4_harness.projects_raids for the live channel's project and option "
           "ops. Do not edit by hand.",
           "# llmb_mb_a0: the row in the live table (sorted ids); each line is what the plan sets.", ""]

    def chain(name: str, lines: list[tuple[int, str]]) -> None:
        out.append(f"{name} = {{")
        for i, (row, body) in enumerate(lines):
            word = "if" if i == 0 else "else_if"
            out.append(f"\t{word} = {{ limit = {{ check_variable = {{ llmb_mb_a0 = {row} }} }} {body} }}")
        out.extend(["}", ""])

    rows = list(enumerate(sorted(projects), 1))
    # The prefer pick answers the mailbox itself (#419, rehearsal 8): ok=2 unless the project can
    # still be started, then 1 after its flag is set. The leaf's own ok=1 (mb_ops.ran_body) comes
    # before this call, so without it a project already completed (GER's flamethrower tank, done
    # in 1939) acked ok=1 for a steer no facility can act on.
    out.append(f"{PICK_PREFER} = {{")
    out.append(f"\tset_variable = {{ llmb_mb_ok = {OK_REFUSED} }}")
    for i, (row, p) in enumerate(rows):
        word = "if" if i == 0 else "else_if"
        out.append(f"\t{word} = {{ limit = {{ check_variable = {{ llmb_mb_a0 = {row} }} }} "
                   f"if = {{ limit = {{ {startable(p)} }} set_country_flag = {PROJECT_FLAG}{p} "
                   f"set_variable = {{ llmb_mb_ok = {OK_DONE} }} }} }}")
    out.extend(["}", ""])
    chain(PICK_CLEAR, [(r, f"clr_country_flag = {PROJECT_FLAG}{p}") for r, p in rows])
    have = set(laddered(index))
    mod = not getattr(getattr(index, "playset", None), "is_vanilla", True)

    def raid(t: str) -> str:
        if not mod:
            return f"if = {{ limit = {{ NOT = {{ tag = {t} }} }} {raid_ladder_effect(t)} = yes }}"
        return (f"if = {{ limit = {{ NOT = {{ tag = {t} }} country_exists = {t} }} "
                f"{raid_ladder_effect(t)} = yes }} "
                f"else = {{ set_variable = {{ llmb_mb_ok = {OK_REFUSED} }} }}")

    chain(PICK_RAID, [(r, raid(t)) for r, t in enumerate(targets, 1) if t in have])
    by_option = _option_rows(choices)
    chain(PICK_OPTION, [(r, f"set_variable = {{ {option_variable(by_option[o][0])} = {by_option[o][1]} }}")
                        for r, o in enumerate(sorted(by_option), 1)])
    return "\n".join(out)


def _live_project(tag: str, args: dict) -> str:
    return f"{PICK_CLEAR if _yes(args.get('clear')) else PICK_PREFER} = yes"


def _live_option(tag: str, args: dict) -> str:
    return f"{PICK_OPTION} = yes"


def _live_ops():
    from . import mb_ops
    from .mb_ops import VALUE_TABLE, Arg, LiveOp

    projects, choices = _live_lists()
    options = sorted(_option_rows(choices))
    for name, arg in (("prefer_special_project", "project"), ("prefer_prototype_option", "option")):
        mb_ops.CARRIED.setdefault(f"projects_raids.{name}", (arg,))     # the row rides in its cell
    clear = {"type": "boolean"}
    return [
        # The target's row in the AI ops' own target table (mb_ops.live_tables "ai.targets") and
        # the weight (VALUE table) both ride in their cells: one leaf, the pick file branches.
        LiveOp("raid_priority", (Arg("target", "ai.targets", carry=True),
                                 Arg("weight", VALUE_TABLE, RAID_MAX)),
               _live_raid, order="raid_priority", branches=raid_branches),
        LiveOp("prefer_special_project",
               {"type": "object", "properties": {"project": {"type": "string", "enum": list(projects)},
                                                 "clear": clear},
                "required": ["project"]},
               _live_project, order="prefer_special_project"),
        LiveOp("prefer_prototype_option",
               {"type": "object", "properties": {"option": {"type": "string", "enum": list(options)}},
                "required": ["option"]},
               _live_option, order="prefer_prototype_option",
               branches=lambda index, tag: ((0,), {(r,) for r in range(1, len(options) + 1)})),
    ]


class _LiveOps:
    """``LIVE_OPS``, built from the bound playset each time mb_ops collects it (an install binds
    the index first), so the tables are the playset's, not the import's."""

    def __iter__(self):
        return iter(_live_ops())

    def __len__(self) -> int:
        return len(_live_ops())

    def __bool__(self) -> bool:
        return True


#: The 1.20 install's project ids and choice options (common/special_projects, read 12-24): the
#: live tables when no playset is bound. tests/test_419_projects_raids_live.py checks them against
#: the install where it is present.
VANILLA_PROJECTS: tuple[str, ...] = (
    "sp_air_axial_jet_engine", "sp_air_bouncing_bomb", "sp_air_earthshaker_bomb",
    "sp_air_helicopter", "sp_air_intercontinental_bomber", "sp_air_jet_engine",
    "sp_air_mothership_aircraft", "sp_air_radar", "sp_air_supersonic_jet",
    "sp_commercial_nuclear_reactor", "sp_land_flamethrower_tank", "sp_land_land_cruiser",
    "sp_land_large_caliber_kinetic_energy_sabot", "sp_land_military_engineering_vehicles",
    "sp_land_multi_charge_large_caliber_gun", "sp_land_self_propelled_super_heavy_howitzer",
    "sp_land_stronghold_network", "sp_land_super_heavy_howitzer", "sp_land_super_heavy_railway_gun",
    "sp_naval_aip_engine", "sp_naval_anechoic_tiles", "sp_naval_cruiser_submarine",
    "sp_naval_escort_carrier", "sp_naval_fleet_submarine", "sp_naval_ice_carrier",
    "sp_naval_midget_submarine", "sp_naval_modern_battleship", "sp_naval_modern_carrier",
    "sp_naval_nuclear_missile_submarine", "sp_naval_nuclear_submarine", "sp_naval_nuclear_torpedo",
    "sp_naval_proximity_fuze", "sp_naval_rocket_launching_submarine", "sp_naval_submarine_carrier",
    "sp_naval_super_heavy_battleship", "sp_naval_support_ships", "sp_naval_torpedo_cruiser",
    "sp_naval_underway_replenishment", "sp_nuclear_bomb", "sp_nuclear_engines",
    "sp_nuclear_reactor", "sp_nuclear_warheads", "sp_rocket_interceptor",
    "sp_rockets_ballistic_missile", "sp_rockets_flying_bomb", "sp_rockets_ground_to_air_missile",
    "sp_rockets_long_range_ballistic_missile", "sp_rockets_medium_range_ballistic_missile",
    "sp_thermo_nuclear_bomb",
)
#: The 1.20 install's choice rewards with their options in file order (projects by id, then the
#: generic rewards): the pick file and option table when no playset is bound.
VANILLA_CHOICES: dict[str, tuple[str, ...]] = {
    "sp_air_axial_jet_engine_unique_reward": (
        "sp_air_axial_jet_engine_preference_fighter",
        "sp_air_axial_jet_engine_preference_compromise",
        "sp_air_axial_jet_engine_preference_bomber",
    ),
    "sp_air_earthshaker_bomb_unique_reward": (
        "sp_air_earthshaker_bomb_preference_naval_targetting",
        "sp_air_earthshaker_bomb_preference_raw_power",
        "sp_air_earthshaker_bomb_preference_both",
    ),
    "sp_air_helicopter_unique_reward": (
        "sp_air_helicopter_preference_speed",
        "sp_air_helicopter_preference_compromise",
        "sp_air_helicopter_preference_protection",
    ),
    "sp_air_intercontinental_bomber_unique_reward": (
        "sp_air_intercontinental_bomber_preference_balanced",
        "sp_air_intercontinental_bomber_preference_bombing_payload",
        "sp_air_intercontinental_bomber_preference_protection",
    ),
    "sp_air_jet_engine_unique_reward": (
        "sp_air_jet_engine_preference_fighter",
        "sp_air_jet_engine_preference_compromise",
        "sp_air_jet_engine_preference_bomber",
    ),
    "sp_air_mothership_unique_reward": (
        "sp_air_mothership_preference_speed_agility",
        "sp_air_mothership_preference_reliability",
        "sp_air_mothership_preference_strength",
    ),
    "sp_air_supersonic_jet_unique_reward": (
        "sp_air_supersonic_jet_preference_cost_reduction",
        "sp_air_supersonic_jet_preference_compromise",
        "sp_air_supersonic_jet_preference_cost_increase",
    ),
    "sp_commercial_nuclear_reactor_concerns_reward": (
        "sp_commercial_nuclear_reactor_concerns_reward_option_safety",
        "sp_commercial_nuclear_reactor_concerns_reward_option_ignore",
    ),
    "sp_land_reward_land_cruiser_chassis": (
        "sp_land_reward_option_land_cruiser_chassis_redesign",
        "sp_land_reward_option_land_cruiser_chassis_reinforce",
        "sp_land_reward_option_land_cruiser_chassis_lighter_materials",
    ),
    "sp_land_reward_land_cruiser_engine": (
        "sp_land_reward_option_land_cruiser_engine_leave",
        "sp_land_reward_option_land_cruiser_engine_modify",
        "sp_land_reward_option_land_cruiser_engine_new",
    ),
    "sp_land_reward_land_cruiser_turret": (
        "sp_land_reward_option_land_cruiser_turret_original",
        "sp_land_reward_option_land_cruiser_turret_simplify",
        "sp_land_reward_option_land_cruiser_turret_redesign",
    ),
    "sp_land_reward_land_cruiser_track": (
        "sp_land_reward_option_land_cruiser_track_current",
        "sp_land_reward_option_land_cruiser_track_reduce_armor",
        "sp_land_reward_option_land_cruiser_track_reinforce_track",
    ),
    "sp_land_reward_land_cruiser_communication": (
        "sp_land_reward_option_land_cruiser_communication_current",
        "sp_land_reward_option_land_cruiser_communication_new",
        "sp_land_reward_option_land_cruiser_communication_redesign",
    ),
    "sp_land_reward_land_cruiser_assembly": (
        "sp_land_reward_option_land_cruiser_assembly_all",
        "sp_land_reward_option_land_cruiser_assembly_key",
    ),
    "sp_land_reward_land_cruiser_suspension": (
        "sp_land_reward_option_land_cruiser_suspension_full",
        "sp_land_reward_option_land_cruiser_suspension_rear",
    ),
    "sp_land_reward_land_cruiser_ammunition": (
        "sp_land_reward_option_land_cruiser_ammunition_current",
        "sp_land_reward_option_land_cruiser_ammunition_simplified",
        "sp_land_reward_option_land_cruiser_ammunition_new",
    ),
    "sp_land_reward_self_propelled_super_heavy_howitzer_focus_preference": (
        "sp_land_reward_option_self_propelled_super_heavy_howitzer_focus_preference_balance",
        "sp_land_reward_option_self_propelled_super_heavy_howitzer_focus_preference_firepower",
        "sp_land_reward_option_self_propelled_super_heavy_howitzer_focus_preference_production",
    ),
    "sp_land_reward_stronghold_network_communication_system_overhaul": (
        "sp_land_reward_option_stronghold_network_communication_system_overhaul_standardize",
        "sp_land_reward_option_stronghold_network_communication_system_overhaul_further_study",
    ),
    "sp_land_reward_stronghold_network_breakthrough_in_concrete_reinforcement_01": (
        "sp_land_reward_option_stronghold_network_breakthrough_in_concrete_reinforcement_01_apply_and_document_discovery",
        "sp_land_reward_option_stronghold_network_breakthrough_in_concrete_reinforcement_01_use_in_current_project",
    ),
    "sp_land_reward_stronghold_network_breakthrough_in_concrete_reinforcement_02": (
        "sp_land_reward_option_stronghold_network_breakthrough_in_concrete_reinforcement_01_apply_and_document_discovery",
        "sp_land_reward_option_stronghold_network_breakthrough_in_concrete_reinforcement_01_use_in_current_project",
    ),
    "sp_land_reward_option_stronghold_network_collapse_01": (
        "sp_land_reward_option_stronghold_network_collapse_01_prioritize_scientist",
        "sp_land_reward_option_stronghold_network_collapse_01_prioritize_safety",
        "sp_land_reward_option_stronghold_network_collapse_01_continue_without_delay",
    ),
    "sp_land_reward_option_stronghold_network_collapse_02": (
        "sp_land_reward_option_stronghold_network_collapse_01_prioritize_safety",
        "sp_land_reward_option_stronghold_network_collapse_01_continue_without_delay",
    ),
    "sp_land_reward_super_heavy_howitzer_focus_preference": (
        "sp_land_reward_option_super_heavy_howitzer_focus_preference_balance",
        "sp_land_reward_option_super_heavy_howitzer_focus_preference_firepower",
        "sp_land_reward_option_super_heavy_howitzer_focus_preference_production",
    ),
    "sp_naval_aip_engine_unique_reward_a": (
        "sp_naval_aip_engine_preference_a",
        "sp_naval_aip_engine_preference_b",
        "sp_naval_aip_engine_preference_c",
    ),
    "sp_naval_anechoic_tiles_unique_reward_a": (
        "sp_naval_anechoic_tiles_preference_a",
        "sp_naval_anechoic_tiles_preference_b",
        "sp_naval_anechoic_tiles_preference_c",
    ),
    "sp_naval_cruiser_submarine_unique_reward_a": (
        "sp_naval_cruiser_submarine_preference_a",
        "sp_naval_cruiser_submarine_preference_b",
    ),
    "sp_naval_escort_carrier_unique_reward_a": (
        "sp_naval_escort_carrier_preference_a_a",
        "sp_naval_escort_carrier_preference_b_a",
        "sp_naval_escort_carrier_preference_c_a",
    ),
    "sp_naval_escort_carrier_unique_reward_b": (
        "sp_naval_escort_carrier_preference_a_b",
        "sp_naval_escort_carrier_preference_b_b",
        "sp_naval_escort_carrier_preference_c_b",
    ),
    "sp_naval_fleet_submarine_unique_reward_a": (
        "sp_naval_fleet_submarine_preference_a",
        "sp_naval_fleet_submarine_preference_b",
    ),
    "sp_naval_ice_carrier_unique_reward_a": (
        "sp_naval_ice_carrier_preference_a",
        "sp_naval_ice_carrier_preference_b",
    ),
    "sp_naval_midget_submarine_unique_reward_a": (
        "sp_naval_midget_submarine_preference_a",
        "sp_naval_midget_submarine_preference_b",
        "sp_naval_midget_submarine_preference_c",
    ),
    "sp_naval_modern_battleship_unique_reward_a": (
        "sp_naval_modern_battleship_preference_a_a",
        "sp_naval_modern_battleship_preference_b_a",
        "sp_naval_modern_battleship_preference_c_a",
    ),
    "sp_naval_modern_battleship_unique_reward_b": (
        "sp_naval_modern_battleship_preference_a_b",
        "sp_naval_modern_battleship_preference_b_b",
        "sp_naval_modern_battleship_preference_c_b",
    ),
    "sp_naval_modern_carrier_unique_reward_a": (
        "sp_naval_modern_carrier_preference_a_a",
        "sp_naval_modern_carrier_preference_b_a",
        "sp_naval_modern_carrier_preference_c_a",
    ),
    "sp_naval_modern_carrier_unique_reward_b": (
        "sp_naval_modern_carrier_preference_a_b",
        "sp_naval_modern_carrier_preference_b_b",
        "sp_naval_modern_carrier_preference_c_b",
    ),
    "sp_naval_nuclear_missile_submarine_unique_reward_a": (
        "sp_naval_nuclear_missile_submarine_preference_a",
        "sp_naval_nuclear_missile_submarine_preference_b",
        "sp_naval_nuclear_missile_submarine_preference_c",
    ),
    "sp_naval_nuclear_submarine_unique_reward_a": (
        "sp_naval_nuclear_submarine_preference_a",
        "sp_naval_nuclear_submarine_preference_b",
        "sp_naval_nuclear_submarine_preference_c",
    ),
    "sp_naval_nuclear_torpedo_unique_reward_a": (
        "sp_naval_nuclear_torpedo_preference_a",
        "sp_naval_nuclear_torpedo_preference_b",
    ),
    "sp_naval_proximity_fuzes_unique_reward_a": (
        "sp_naval_proximity_fuzes_preference_a",
        "sp_naval_proximity_fuzes_preference_b",
    ),
    "sp_naval_rocket_launching_submarine_unique_reward_a": (
        "sp_naval_rocket_launching_submarine_preference_a",
        "sp_naval_rocket_launching_submarine_preference_b",
        "sp_naval_rocket_launching_submarine_preference_c",
    ),
    "sp_naval_submarine_carrier_unique_reward_a": (
        "sp_naval_submarine_carrier_preference_a",
        "sp_naval_submarine_carrier_preference_b",
        "sp_naval_submarine_carrier_preference_c",
    ),
    "sp_naval_super_heavy_battleship_unique_reward_a": (
        "sp_naval_super_heavy_battleship_preference_a_a",
        "sp_naval_super_heavy_battleship_preference_b_a",
        "sp_naval_super_heavy_battleship_preference_c_a",
    ),
    "sp_naval_super_heavy_battleship_unique_reward_b": (
        "sp_naval_super_heavy_battleship_preference_a_b",
        "sp_naval_super_heavy_battleship_preference_b_b",
        "sp_naval_super_heavy_battleship_preference_c_b",
    ),
    "sp_naval_support_ships_unique_reward_a": (
        "sp_naval_support_ships_preference_a_a",
        "sp_naval_support_ships_preference_b_a",
        "sp_naval_support_ships_preference_c_a",
    ),
    "sp_naval_support_ships_unique_reward_b": (
        "sp_naval_support_ships_preference_a_b",
        "sp_naval_support_ships_preference_b_b",
        "sp_naval_support_ships_preference_c_b",
    ),
    "sp_naval_torpedo_cruiser_unique_reward_a": (
        "sp_naval_torpedo_cruiser_preference_a",
        "sp_naval_torpedo_cruiser_preference_b",
    ),
    "sp_naval_underway_replenishment_unique_reward_a": (
        "sp_naval_underway_replenishment_preference_a",
        "sp_naval_underway_replenishment_preference_c",
        "sp_naval_underway_replenishment_preference_b",
    ),
    "sp_nuclear_bomb_test_prototype_reward": (
        "sp_nuclear_bomb_test_prototype_reward_test_bomb",
        "sp_nuclear_bomb_test_prototype_reward_keep_bomb",
    ),
    "sp_nuclear_bomb_espionage_threats_reward": (
        "sp_nuclear_bomb_espionage_threats_reward_no",
        "sp_nuclear_bomb_espionage_threats_reward_increase_security",
    ),
    "sp_nuclear_design_choice_reward": (
        "sp_nuclear_design_choice_reward_graphite",
        "sp_nuclear_design_choice_reward_heavy_water",
    ),
    "sp_nuclear_isotope_separation_choice_reward": (
        "sp_nuclear_isotope_separation_choice_reward_gaseous",
        "sp_nuclear_isotope_separation_choice_reward_centrifugal",
    ),
    "sp_nuclear_reactor_tested_reward": (
        "nuclear_reactor_tested_reward_classify",
        "sp_nuclear_reactor_tested_reward_public",
    ),
    "sp_rocket_wind_tunnel_choice_reward": (
        "sp_rocket_wind_tunnel_choice_reward_reject",
        "sp_rocket_wind_tunnel_choice_reward_agree",
    ),
    "sp_rocket_guidance_system_choice_reward": (
        "sp_rocket_guidance_system_choice_reward_mechanical",
        "sp_rocket_guidance_system_choice_reward_radio",
    ),
    "sp_rocket_design_choice_reward": (
        "sp_rocket_design_choice_reward_balanced",
        "sp_rocket_design_choice_reward_range",
        "sp_rocket_design_choice_reward_payload",
    ),
    "sp_rocket_launch_site_choice_reward": (
        "sp_rocket_launch_site_choice_reward_reject",
        "sp_rocket_launch_site_choice_reward_accept",
    ),
    "sp_rocket_relay_failure_reward": (
        "sp_rocket_relay_failure_reward_accept",
        "sp_rocket_relay_failure_reward_reject",
    ),
    "sp_thermonuclear_bomb_test_reward": (
        "sp_thermonuclear_bomb_test_reward_option_no",
        "sp_thermonuclear_bomb_test_reward_option_yes",
    ),
    "sp_nuclear_major_political_interference_generic_reward": (
        "sp_nuclear_major_political_interference_generic_reward_option_keep",
        "sp_nuclear_major_political_interference_generic_reward_option_fire",
    ),
}
VANILLA_OPTIONS: tuple[str, ...] = tuple(sorted(_option_rows(VANILLA_CHOICES)))

LIVE_OPS = _LiveOps()


if __name__ == "__main__":  # pragma: no cover
    import sys

    if len(sys.argv) == 3 and sys.argv[1] == "--write":
        for written in write_mod(sys.argv[2]):
            print(written)
