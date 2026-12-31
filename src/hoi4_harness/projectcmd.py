"""The projects screen's own commands: recruit, assign, start, remove, cancel, dismantle (#1020,
#1292, #1295), and the faction screen's for joint research (joint_research.py, #1328).

No script effect starts a special project: ``complete_special_project`` finishes one at once and
``add_project_progress_ratio`` gives progress, both skipping what a player pays. The projects
screen posts these commands, read from the 1.20.2.1 executable (``cmd_layouts.json``):

* ``CRecruitScientistCommand``: a character of the country's recruit pool joins it.
* ``CAttachScientistCommand`` / ``CUnattachScientistCommand``: the lead scientist of a facility.
  Taking the lead out of a running project takes DAYS_TO_REMOVE_SCIENTIST (10) days, else none.
* ``CStartProjectCommand`` / ``CStopProjectCommand``: stopping takes DEFAULT_STOP_PROJECT_DAYS (10).
* ``CDismantleFacilityCommand`` / ``CAbortDismantleFacilityCommand``: 100 days.

None but the recruiting one names the country that posts it, and the game's own checks are thin
(an attach takes any scientist, a recruit is not refused for its price), so the harness reads a
fresh save first and posts nothing when the order cannot pass:

* the facility is this country's, idle, and not being dismantled;
* the project is in its pool, not completed, not running, its parents all completed, its
  ``available`` conditions hold, and the breakthrough points are there. A project without
  ``breakthrough_cost`` costs **1** point of its own specialization (seen in saves: the USA's
  nuclear points fall by 1.0 at each such start);
* the lead has a skill in the facility's specialization (without one the game refuses the start,
  seen live 12-30) and is not leaving;
* a recruit can be paid for. The price goes by how many scientists the country has available; the
  game's count is not in the save, so the check uses the most it can be: all of them.

What cannot be read is not a refusal: it is left to the game's own check.

The layouts are ``static`` until a rig run reads the effect back, so the route posts only with
``unproven=projects`` (``--command-route projects-unproven``). Without the command DLL the orders
are refused with the reason: there is no mod route at a player's price, and
``prefer_special_project`` is the steered substitute.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import cmdchannel, joint_research
from . import industry_save as save
from .deskcmd import SAVE, SAVE_WAIT_S, EventRoute, Refused, _country, _Route
from .prodcmd import NotNow

START, ATTACH = "CStartProjectCommand", "CAttachScientistCommand"
STOP, UNATTACH = "CStopProjectCommand", "CUnattachScientistCommand"
RECRUIT = "CRecruitScientistCommand"
DISMANTLE, ABORT = "CDismantleFacilityCommand", "CAbortDismantleFacilityCommand"
ORDER = "start_special_project"
#: every order this route carries, with the commands it posts
ORDERS = {ORDER: (START, ATTACH), "assign_scientist": (ATTACH, UNATTACH),
          "remove_scientist": (UNATTACH,), "cancel_special_project": (STOP,),
          "recruit_scientist": (RECRUIT,), "dismantle_facility": (DISMANTLE, ABORT),
          **joint_research.ORDERS}
#: the facility building of each specialization (common/buildings/00_buildings.txt)
FACILITIES = {"land": "land_facility", "naval": "naval_facility", "air": "air_facility",
              "nuclear": "nuclear_facility"}
#: RECRUIT_SCIENTIST_COST (00_defines.lua): political power by the number of scientists available
RECRUIT_COST = (25.0, 50.0, 75.0, 100.0)
#: a project's ``current_state``
RUNNING, COMPLETED, STOPPING, REWARD = 0, 1, 2, 3
#: points in the save are ten-thousandths
POINT = 10000
#: A start posted right after an attach is checked before the game has run the attach: asked again
#: this many times, this far apart.
START_TRIES, START_WAIT_S = 4, 1.5


@dataclass(frozen=True)
class Handle:
    """A game object's ``{type, id}`` as the save writes it (``id={ id=N type=M }``)."""
    type: int
    id: int


@dataclass(frozen=True)
class Program:
    """One facility of the country (``program_status.program``)."""
    handle: Handle
    province: int
    building: str
    project: str | None
    lead: Handle | None
    supporting: tuple[Handle, ...] = ()
    #: the lead was taken out and leaves in some days (``delayed_unassigned_scientist timed=yes``)
    lead_leaving: bool = False
    #: days until the facility is gone (``delayed_dismantle_facility timed=yes``), None when it stays
    dismantling: int | None = None
    #: ids of the supporting scientists that were called home and leave in some days
    supporting_leaving: frozenset[int] = frozenset()

    @property
    def specialization(self) -> str:
        return self.building.removesuffix("_facility")


@dataclass(frozen=True)
class Project:
    handle: Handle
    started: bool
    completed: bool
    state: int = RUNNING
    iterations: int = 0


@dataclass(frozen=True)
class ProjectState:
    """One country's projects screen. A fact the save does not hold is None: it blocks nothing."""
    programs: tuple[Program, ...]
    pool: dict
    #: this country's scientists (``characters.character_status`` with ``scientist=yes``)
    scientists: tuple[Handle, ...] = field(default_factory=tuple)
    #: scientists that work in another country's facility (a faction's supporting scientists)
    lent: frozenset[int] = frozenset()
    recruits: tuple[Handle, ...] = ()
    #: breakthrough points by specialization
    points: dict | None = None
    power: float | None = None
    #: {character id: {specialization: level}}, only for characters the save describes
    skills: dict = field(default_factory=dict)
    techs: frozenset[str] | None = None
    doctrines: frozenset[str] | None = None
    #: the faction's joint research (joint_research.Faction), None without a faction
    faction: object = None

    def busy(self) -> set[Handle]:
        out = {p.lead for p in self.programs if p.lead is not None}
        out.update(h for p in self.programs for h in p.supporting)
        out.update(s for s in self.scientists if s.id in self.lent)
        return out

    def free(self) -> list[Handle]:
        busy = self.busy()
        return [s for s in self.scientists if s not in busy]

    def runs(self, project: str) -> Program | None:
        return next((p for p in self.programs if p.project == project), None)


def _handle(node) -> Handle | None:
    if not isinstance(node, list):
        return None
    try:
        return Handle(int(save.get(node, "type")), int(save.get(node, "id")))
    except (TypeError, ValueError):
        return None


def _int(value) -> int:
    return int(save.num(value))


def _program(body) -> Program | None:
    h = _handle(save.get(body, "id"))
    if h is None:
        return None
    sci = save.get(body, "scientist")
    lead = _handle(save.get(sci, "scientist"))
    supporting, leaving = [], set()
    for _k, entry in save.get(body, "supportive_scientist") or []:
        s = _handle(save.get(entry, "scientist"))
        if s is not None:
            supporting.append(s)
            if save.get(save.get(entry, "delayed_unassigned_scientist"), "timed") == "yes":
                leaving.add(s.id)
    project = save.get(body, "project")
    gone = save.get(body, "delayed_dismantle_facility")
    left = (max(0, _int(save.get(gone, "target")) - _int(save.get(gone, "current")))
            if save.get(gone, "timed") == "yes" else None)
    return Program(h, _int(save.get(body, "province")), str(save.get(body, "building") or "").strip('"'),
                   str(project) if isinstance(project, str) and project else None, lead,
                   tuple(supporting),
                   save.get(save.get(sci, "delayed_unassigned_scientist"), "timed") == "yes", left,
                   frozenset(leaving))


def _lent(text: str, own: tuple[int, int]) -> frozenset[int]:
    """Characters in any other country's ``supportive_scientist`` lists."""
    out, key = set(), "\tsupportive_scientist={"        # a plain find: a pattern took 12 s in a late save
    at = text.find(key)
    while at >= 0:
        start = at + len(key)
        if not own[0] <= at < own[1]:
            out.update(int(i) for i in re.findall(r"scientist=\{\s*id=(\d+)",
                                                  text[start:save.close(text, start - 1)]))
        at = text.find(key, start)
    return frozenset(out)


def project_state(text: str, tag: str) -> ProjectState | None:
    """``tag``'s :class:`ProjectState` in a text save; None when the save has no
    ``program_status`` for it (no special projects: the DLC is off, or the country has none)."""
    from .deskcmd import doctrine_state
    from .savescan import SaveScan
    from .tech_view import _states
    from .world_full import _scientist

    own = _country(text, tag)
    if own is None:
        return None
    span = save.find(text, "program_status", 2, own[0], own[1])
    if span is None:
        return None
    node = save.parse(text, span[0] + 1, span[1])
    programs = [p for p in map(_program, save.every(node, "program")) if p is not None]
    pool = {}
    for name, body in save.get(save.get(node, "project_pool"), "project") or []:
        h = _handle(save.get(body, "id"))
        if h is not None:
            now = save.get(body, "progress")
            pool[name] = Project(h, save.get(body, "start") == "yes", save.get(body, "completed") == "yes",
                                 _int(save.get(now, "current_state")),
                                 _int(save.get(save.get(now, "prototype_state"), "iterations")))
    points = save.get(node, "breakthrough")
    scientists, recruits = [], []
    chars = save.find(text, "characters", 2, own[0], own[1])
    if chars is not None:
        people = save.parse(text, chars[0] + 1, chars[1])
        for body in save.every(people, "character_status"):
            h = _handle(save.get(body, "character"))
            if h is not None and save.get(body, "scientist") == "yes":
                scientists.append(h)
        for body in save.every(save.get(people, "recruit_scientist"), "scientist"):
            h = _handle(body)
            if h is not None:
                recruits.append(h)
    scan = SaveScan(text)
    known = scan.characters()
    skills = {}
    leads = [p.lead for p in programs if p.lead is not None]
    for h in (*scientists, *recruits, *leads):
        char = known.get(str(h.id)) or known.get(h.id)
        if char and isinstance(char.get("scientist"), dict):
            skills[h.id] = _scientist(char).get("skills") or {}
    politics = save.find(text, "politics", 2, own[0], own[1])
    power = (save.get(save.parse(text, politics[0] + 1, politics[1]), "political_power")
             if politics is not None else None)
    tech = scan.country(tag.upper(), "technology")
    doctrine = doctrine_state(text, tag)
    return ProjectState(
        tuple(programs), pool, tuple(scientists), _lent(text, own), tuple(recruits),
        {k.removeprefix("specialization_"): save.num(v) / POINT for k, v in points if k}
        if isinstance(points, list) else None,
        save.num(power) if power is not None else None, skills,
        frozenset(_states(tech)[0]) if isinstance(tech, dict) else None,
        frozenset(d for grand, tracks in doctrine.folders.values() for d in (grand, *tracks) if d)
        if doctrine is not None else None, joint_research.read(scan, tag.upper()))


# --- what the screen would say ------------------------------------------------------------------


def points_cost(definition: dict) -> dict[str, float]:
    """The breakthrough points a project takes: ``breakthrough_cost``, or 1 of its own
    specialization when it has none. A cost worked out by script counts with its base."""
    from .modcontext import script

    out = {}
    for key, _op, value in script.parse(definition.get("breakthrough_cost") or ""):
        if key and key.startswith("specialization_"):
            n = script.number(value if isinstance(value, str) else script.text(value, "base"))
            if n is not None:
                out[key.removeprefix("specialization_")] = n
    spec = definition.get("specialization")
    if not out and not definition.get("breakthrough_cost") and spec:
        out[spec] = 1.0
    return out


def _unmet(nodes, state: ProjectState, dlcs) -> tuple[bool | None, list[str]]:
    """Whether a block of conditions holds, going by what the save and the DLC list decide
    (None when another trigger could), and the conditions that fail, in words."""
    whole: bool | None = True
    why: list[str] = []
    nodes = list(nodes)
    i = 0
    while i < len(nodes):
        key, _op, value = nodes[i]
        i += 1
        if key == "if" and isinstance(value, list):
            chain = [value]
            while i < len(nodes) and nodes[i][0] in ("else_if", "else"):
                chain.append(nodes[i][2])
                i += 1
            got, said = _branch(chain, state, dlcs)
        else:
            got, said = _one(key, value, state, dlcs)
        if got is False:
            whole, why = False, why + said
        elif got is None and whole:
            whole = None
    return whole, why


def _branch(chain, state, dlcs) -> tuple[bool | None, list[str]]:
    """An if / else_if / else: the branch taken decides. When the save cannot tell which one is
    taken, they decide only together: every branch that could be taken fails."""
    may: list[tuple[bool | None, list[str]]] = []
    for block in chain:
        limit = next((n[2] for n in block if n[0] == "limit"), None)
        taken = True if limit is None else _unmet(limit, state, dlcs)[0]
        if taken is False:
            continue
        may.append(_unmet([n for n in block if n[0] != "limit"], state, dlcs))
        if taken:
            break
    else:
        may.append((True, []))          # no branch taken: nothing asked
    if all(g is False for g, _ in may):
        return False, [" or ".join(dict.fromkeys(" and ".join(said) for _g, said in may))]
    return (True if all(g is True for g, _ in may) else None), []


def _one(key, value, state, dlcs) -> tuple[bool | None, list[str]]:
    if isinstance(value, str):
        have, word = {"has_tech": (state.techs, "the technology "),
                      "has_doctrine": (state.doctrines, "the doctrine "),
                      "has_dlc": (dlcs, "the DLC ")}.get(key, (None, ""))
        if key == "always":
            return value == "yes", ["it is never available"]
        return (None, []) if have is None else (value in have, [word + value])
    if key in ("FROM", "AND"):
        return _unmet(value, state, dlcs)
    parts = [_one(k, v, state, dlcs) for k, _o, v in value]
    if key == "OR":
        if any(g is True for g, _ in parts):
            return True, []
        if not parts or any(g is None for g, _ in parts):
            return None, []
        return False, [" or ".join(w for _g, said in parts for w in said)]
    if key == "NOT":
        if any(g is True for g, _ in parts):
            return False, ["something it excludes"]
        return (True if all(g is False for g, _ in parts) else None), []
    return None, []


def conditions(state: ProjectState, definition: dict | None, dlcs=None) -> tuple[bool | None, list[str]]:
    """Whether a project's ``available`` block holds (None: the save cannot tell), and what fails."""
    from .modcontext import script

    try:
        return _unmet(script.parse((definition or {}).get("conditions") or ""), state, dlcs)
    except (ValueError, IndexError):
        return None, []


def blockers(state: ProjectState, project: str, definition: dict | None, dlcs=None) -> list[str]:
    """Why ``project`` cannot start in any facility of ``state`` now, in words; [] when nothing
    the save shows is in the way."""
    p = state.pool.get(project)
    if p is None:
        return [f"{project} is not in your project pool (not available to you)"]
    if p.completed or p.state == COMPLETED:
        return [f"{project} is completed"]
    if state.runs(project) is not None:
        return [f"{project} is already under way" if p.state != STOPPING
                else f"{project} is being cancelled"]
    d, out = definition or {}, []
    missing = [x for x in d.get("parents") or [] if not (state.pool.get(x) and state.pool[x].completed)]
    if missing:
        out.append("complete first: " + ", ".join(missing))
    if not p.started and state.points is not None:      # a paid one goes on without a new payment
        for spec, n in points_cost(d).items():
            have = state.points.get(spec, 0.0)
            if have < n:
                out.append(f"costs {n:g} {spec} breakthrough point{'' if n == 1 else 's'}, "
                           f"you have {have:.2f}")
    held, why = conditions(state, d, dlcs)
    if held is False:
        out.append("needs " + " and ".join(why))
    return out


def recruit_price(state: ProjectState, prices=RECRUIT_COST) -> float:
    """The most the next recruit can cost: the price goes by the number of the country's scientists
    that are available, and those who are not are not told apart in the save."""
    return float(prices[min(len(state.scientists), len(prices) - 1)])


def skill(state: ProjectState, ident: int, spec: str) -> int | None:
    got = state.skills.get(ident)
    return None if got is None else int(got.get(spec, 0))


def who_can_lead(state: ProjectState, spec: str, prices=RECRUIT_COST) -> str:
    """The scientists that could lead a facility of ``spec``, as one sentence part."""
    free = sorted(((skill(state, s.id, spec) or 0, s.id) for s in state.free()), reverse=True)
    free = [f"{i} (skill {n})" for n, i in free if n]
    if free:
        return f"free scientists with it: {', '.join(free[:6])}"
    hire = [str(r.id) for r in state.recruits if skill(state, r.id, spec)]
    if hire:
        return (f"none of your free scientists has it; recruit_scientist {hire[0]} has it, for up to "
                f"{recruit_price(state, prices):g} political power")
    return "none of your free scientists has it, and nobody in the recruit pool"


# --- the commands of each order -------------------------------------------------------------------


def _at(program: Program) -> dict:
    return {"program_type": program.handle.type, "program_id": program.handle.id}


def _who(h: Handle) -> dict:
    return {"scientist_type": h.type, "scientist_id": h.id}


def _facility(state: ProjectState, province) -> Program:
    got = next((p for p in state.programs if p.province == _int(province)), None)
    if got is None:
        raise Refused(f"you have no facility in province {province}; yours: "
                      + (", ".join(f"{p.province} ({p.building})" for p in state.programs) or "none"))
    return got


def _stays(program: Program) -> None:
    if program.dismantling is not None:
        raise Refused(f"the facility in province {program.province} is being dismantled "
                      f"({program.dismantling} days left)")


def _candidate(state: ProjectState, scientist, spec: str, prices) -> Handle:
    """The free scientist ``scientist`` of this country, fit to lead a facility of ``spec``."""
    pick = next((s for s in state.scientists if s.id == _int(scientist)), None)
    if pick is None:
        hire = any(r.id == _int(scientist) for r in state.recruits)
        raise Refused(f"scientist {scientist} is not one of your scientists"
                      + ("; recruit_scientist brings them in first" if hire else ""))
    if pick in state.busy():
        raise Refused(f"scientist {scientist} works in another facility")
    if skill(state, pick.id, spec) == 0:
        raise Refused(f"scientist {scientist} has no {spec} skill, and a {spec} facility needs a lead "
                      f"with it; {who_can_lead(state, spec, prices)}")
    return pick


def plan_start(state: ProjectState, project: str, specialization: str | None,
               facility: int | None = None, scientist: int | None = None, *,
               definition: dict | None = None, dlcs=None,
               prices=RECRUIT_COST) -> list[tuple[str, dict]]:
    """The commands that start ``project``, in order: ``[(command, recipe values)]``. Refused
    (nothing to post) with every reason the save shows."""
    p = state.pool.get(project)
    there = state.runs(project)
    if p is not None and there is not None and p.state == STOPPING:
        # the screen's start button on a project being cancelled: it goes on
        if there.lead_leaving:
            raise Refused(f"{project} is being cancelled and its lead scientist is leaving")
        return [(START, {**_at(there), "project_type": p.handle.type, "project_id": p.handle.id})]
    stop = blockers(state, project, definition or {"specialization": specialization}, dlcs)
    if stop:
        raise Refused("; ".join(stop))
    spec = specialization or ""
    building = FACILITIES.get(spec)
    mine = [pr for pr in state.programs if building is None or pr.building == building]
    if facility is not None:
        mine = [pr for pr in mine if pr.province == _int(facility)]
        if not mine:
            raise Refused(f"you have no {building or 'facility'} in province {facility}")
    where = building or "facility"
    if not mine:
        raise Refused(f"you have no {where}")
    free = [pr for pr in mine if pr.project is None and pr.dismantling is None]
    if not free:
        if any(pr.project is None for pr in mine):
            _stays(next(pr for pr in mine if pr.project is None))
        raise Refused(f"no free {where}: each runs a project ("
                      + ", ".join(f"{pr.province}: {pr.project}" for pr in mine if pr.project) + ")")
    # without a facility named: one whose lead can do it, then one with no lead
    fit = spec or None

    def rank(pr: Program) -> int:
        if pr.lead is None:
            return 1
        return 2 if pr.lead_leaving or (fit and skill(state, pr.lead.id, fit) == 0) else 0

    program = min(free, key=rank)
    spec = fit or program.specialization
    steps: list[tuple[str, dict]] = []
    lead = program.lead
    if lead is not None and program.lead_leaving:
        raise Refused(f"the lead scientist of the facility in province {program.province} is leaving")
    if scientist is not None and (lead is None or lead.id != _int(scientist)):
        if lead is not None:
            raise Refused(f"the facility in province {program.province} already has a lead "
                          f"scientist ({lead.id}); assign_scientist changes it")
        lead = _candidate(state, scientist, spec, prices)
        steps.append((ATTACH, {**_at(program), "lead": 1, **_who(lead)}))
    if lead is None:
        raise Refused(f"the facility in province {program.province} has no scientist (the game's AI "
                      "may have taken a lead without the skill out) and no project starts without "
                      f"one with {spec} skill: give scientist (a character id); "
                      + who_can_lead(state, spec, prices))
    if skill(state, lead.id, spec) == 0:
        raise Refused(f"the lead scientist {lead.id} of the facility in province {program.province} "
                      f"has no {spec} skill; assign_scientist changes the lead; "
                      + who_can_lead(state, spec, prices))
    steps.append((START, {**_at(program), "project_type": p.handle.type, "project_id": p.handle.id}))
    return steps


def plan_assign(state: ProjectState, facility, scientist, prices=RECRUIT_COST) -> list[tuple[str, dict]]:
    """The lead of an idle facility, replaced when it has one: the screen's scientist picker."""
    program = _facility(state, facility)
    _stays(program)
    if program.lead is not None and program.lead.id == _int(scientist):
        raise Refused(f"scientist {scientist} already leads the facility in province {program.province}")
    if program.project is not None and program.lead is not None:
        raise Refused(f"{program.project} runs in province {program.province}: its lead can only be "
                      "taken out first (remove_scientist, 10 days)")
    if program.lead_leaving:
        raise Refused(f"the old lead of the facility in province {program.province} is still leaving")
    pick = _candidate(state, scientist, program.specialization, prices)
    out = [(UNATTACH, {**_at(program), **_who(program.lead)})] if program.lead is not None else []
    return [*out, (ATTACH, {**_at(program), "lead": 1, **_who(pick)})]


def plan_remove(state: ProjectState, facility) -> list[tuple[str, dict]]:
    program = _facility(state, facility)
    if program.lead is None:
        raise Refused(f"the facility in province {program.province} has no lead scientist")
    if program.lead_leaving:
        raise Refused(f"the lead of the facility in province {program.province} is leaving already")
    return [(UNATTACH, {**_at(program), **_who(program.lead)})]


def plan_cancel(state: ProjectState, project: str) -> list[tuple[str, dict]]:
    p, there = state.pool.get(project), state.runs(project)
    if p is None or there is None or p.completed:
        running = ", ".join(x.project for x in state.programs if x.project) or "none"
        raise Refused(f"{project} is not under way; under way: {running}")
    if p.state == STOPPING:
        raise Refused(f"{project} is being cancelled already")
    if p.state == REWARD:
        raise Refused(f"{project} waits for a prototype reward to be picked, and the game does not "
                      "stop a project meanwhile; try again when it is picked")
    return [(STOP, {"project_type": p.handle.type, "project_id": p.handle.id})]


def plan_recruit(state: ProjectState, scientist, country: int, prices=RECRUIT_COST) -> list[tuple[str, dict]]:
    pick = next((r for r in state.recruits if r.id == _int(scientist)), None)
    if pick is None:
        if any(s.id == _int(scientist) for s in state.scientists):
            raise Refused(f"scientist {scientist} is yours already")
        raise Refused(f"{scientist} is not in your recruit pool; it has: "
                      + (", ".join(str(r.id) for r in state.recruits) or "nobody now"))
    price = recruit_price(state, prices)
    if state.power is None:
        raise Refused("your political power could not be read, and the game does not check the price")
    if state.power < price:
        raise Refused(f"recruiting costs up to {price:g} political power, you have {state.power:.0f}")
    return [(RECRUIT, {**_who(pick), "country": country})]


def plan_dismantle(state: ProjectState, facility, abort: bool = False) -> list[tuple[str, dict]]:
    program = _facility(state, facility)
    if abort:
        if program.dismantling is None:
            raise Refused(f"the facility in province {program.province} is not being dismantled")
        return [(ABORT, _at(program))]
    _stays(program)
    if program.project is not None:
        raise Refused(f"{program.project} runs in province {program.province}: cancel it first "
                      "(cancel_special_project)")
    return [(DISMANTLE, _at(program))]


class ProjectRoute(_Route):
    """``route(order, rule) -> Delivered`` for :data:`ORDERS` (Delivery.command_routes). The
    commands go alone: there is no mod route to fall back on, so when one cannot be posted the
    order is refused with the reason rather than carried by something else. ``specializations``:
    ``{project: definition}`` of the playset (projects_raids._project_defs)."""

    kind = "projects"
    needed = (SAVE,)

    def __init__(self, tag: str, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], specializations: Callable[[], dict], *,
                 dlcs=None, prices=RECRUIT_COST, save_wait_s: float = SAVE_WAIT_S, **kw):
        super().__init__(tag, lambda order, rule=None: None, channel, indexes, **kw)
        self.autosave, self.specializations, self.save_wait_s = Path(autosave), specializations, save_wait_s
        self.dlcs, self.prices = dlcs, tuple(prices) or RECRUIT_COST

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def offers(self, kind: str) -> bool:
        """An order is offered when every command it may need can be posted (#1248)."""
        return self.usable() and all(self._usable(c) for c in ORDERS.get(kind, ()))

    def _refuse(self, name: str, ident: str, why: str, **kw):
        from .baked import Delivered

        self._log(f"projects {self.tag}: {name} {ident}: {why}; nothing posted")
        return Delivered("live", False, text=f"{name} {ident} refused: {why}", **kw)

    def _plan(self, name: str, args: dict, state: ProjectState) -> list[tuple[str, dict]]:
        ident = str(args.get("project") or "")
        if name in joint_research.ORDERS:
            return joint_research.plan(name, args, state, self.tag, self._index(self.tag))
        if name == ORDER:
            d = (self.specializations() or {}).get(ident) or {}
            return plan_start(state, ident, d.get("specialization"), args.get("facility"),
                              args.get("scientist"), definition=d, dlcs=self.dlcs, prices=self.prices)
        if name == "assign_scientist":
            return plan_assign(state, args.get("facility"), args.get("scientist"), self.prices)
        if name == "remove_scientist":
            return plan_remove(state, args.get("facility"))
        if name == "cancel_special_project":
            return plan_cancel(state, ident)
        if name == "recruit_scientist":
            return plan_recruit(state, args.get("scientist"), self._index(self.tag), self.prices)
        abort = str(args.get("abort")).lower() in ("yes", "true", "1")
        return plan_dismantle(state, args.get("facility"), abort)

    def __call__(self, order: dict, rule: str | None = None):
        from .baked import Delivered

        name = str((order or {}).get("name") or ORDER)
        args = (order or {}).get("arguments") or {}
        ident = " ".join(str(args[k]) for k in ("project", "scientist", "facility")
                         if args.get(k) is not None and not (k != "project" and args.get("project")))
        try:
            for command in ORDERS[name]:
                if not self._usable(command):
                    raise NotNow(f"{command}'s layout is not confirmed for this game build")
            channel = self._ready()
            if not channel.class_tests_on():
                raise NotNow("the command DLL's check is not the engine's wrapper on this thread "
                             "(#542): a handle of the wrong kind would not be refused", later=True)
            state = project_state(self._save(channel), self.tag)
            if state is None:
                raise Refused("the save has no special projects for your country")
            steps = self._plan(name, args, state)
            recipes = [(command, cmdchannel.recipe_for(command, layouts=self.layouts,
                                                       allow_static=self.unproven, class_tests=True,
                                                       **values)) for command, values in steps]
        except Refused as exc:
            return self._refuse(name, ident, str(exc))
        except NotNow as exc:
            return self._refuse(name, ident, f"cannot be posted now: {exc}", pending=bool(exc.later))
        except Exception as exc:  # noqa: BLE001 - nothing was sent
            return self._refuse(name, ident, f"command route failed: {type(exc).__name__}: {exc}")
        done: list[str] = []
        for command, recipe in recipes:
            tries = START_TRIES if command == START and ATTACH in done else 1
            for again in range(tries):
                if again:
                    self._sleep(START_WAIT_S)
                try:
                    ack = channel.post_wait(recipe, self.ack_s)
                except (cmdchannel.NotReady, OSError) as exc:
                    return self._stopped(name, ident, command, done, args,
                                         f"not sent ({type(exc).__name__}: {exc})")
                if ack is None or ack.posted or ack.refused:
                    break
            if ack is None:
                return Delivered("live", False, pending=True,
                                 text=f"{name} {ident}: {command} sent, not answered yet"
                                      + self._after(done, args))
            if ack.refused or not ack.posted:
                said = getattr(ack, "reason", "")
                why = ack.refused or "refused by the game's own check" + (f": {said}" if said else "")
                return self._stopped(name, ident, command, done, args, why, guard=not ack.refused)
            done.append(command)
        self._log(f"projects {self.tag}: {ident} {_LOGGED[name]} by the projects screen's commands")
        return Delivered("live", True, text=f"{name} {ident}: {_said(name, args, state, self.prices)}")

    def _after(self, done: list[str], args: dict) -> str:
        """What the commands before the one that failed have changed."""
        if ATTACH in done:
            return (f"; scientist {args.get('scientist')} is now the facility's lead, and stays: "
                    "start again without attaching, or remove_scientist")
        return "; the old lead was taken out of the facility" if UNATTACH in done else ""

    def _stopped(self, name, ident, command, done, args, why, guard=False):
        from .baked import Delivered

        text = f"{name} {ident}: {command} {why}{self._after(done, args)}"
        self._log(f"projects {self.tag}: {text}")
        return Delivered("live", False, guard=guard, text=text)


#: the log's verb (docs/live-order-checks.md greps "<project> started by the projects screen's ...")
_LOGGED = {ORDER: "started", "assign_scientist": "assigned", "remove_scientist": "taken out",
           "cancel_special_project": "cancelled", "recruit_scientist": "recruited",
           "dismantle_facility": "dismantling changed", "share_facility": "shared or taken back",
           "lend_scientist": "lent", "recall_scientist": "called home"}


def _said(name: str, args: dict, state: ProjectState, prices) -> str:
    """What the order did, once the game took its commands."""
    if name in joint_research.ORDERS:
        return joint_research.said(name, args)
    if name == ORDER:
        return "started by the projects screen's own command; the next save shows it under way"
    if name == "assign_scientist":
        return "leads the facility from now"
    if name == "recruit_scientist":
        return (f"recruited, for up to {recruit_price(state, prices):g} political power (the price goes "
                "by how many scientists you have available)")
    if name == "cancel_special_project":
        p = state.pool[str(args.get("project"))]
        return ("being cancelled: 10 days until the facility is free; "
                + ("the breakthrough points come back" if p.iterations == 0 else
                   "the breakthrough points do not come back, an iteration is finished"))
    if name == "remove_scientist":
        busy = _facility(state, args.get("facility")).project
        return "the lead leaves in 10 days, as a project runs" if busy else "the lead is out"
    return "changed: a facility takes 100 days to dismantle, and the same order with abort stops it"


def specializations(index) -> dict:
    """``{project: {"specialization": ...}}`` from the playset (projects_raids' reading)."""
    from . import projects_raids
    from . import savescan as S

    if index is None:
        return {}
    return S.cached(index, "special_projects", projects_raids._project_defs) or {}


_PRICES = re.compile(r"\bRECRUIT_SCIENTIST_COST\s*=\s*\{([^}]*)\}")


def recruit_prices(index) -> tuple[float, ...]:
    """RECRUIT_SCIENTIST_COST of the playset, the last file's; the game's own when there is none."""
    from . import savescan as S

    def build(index):
        got = RECRUIT_COST
        for path in S.files(index, "common/defines"):
            for m in _PRICES.finditer(S.read(path)):
                found = tuple(float(n) for n in re.findall(r"\d+(?:\.\d+)?", re.sub(r"--[^\n]*", "", m[1])))
                got = found or got
        return got

    return S.cached(index, "recruit_scientist_cost", build) if index is not None else RECRUIT_COST
