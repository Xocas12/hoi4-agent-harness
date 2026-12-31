"""Starting a special project by the projects screen's own commands (#1020).

No script effect starts a special project: ``complete_special_project`` finishes one at once and
``add_project_progress_ratio`` gives progress, both skipping what a player pays. The projects
screen posts two commands, read from the 1.20.2.1 executable (``cmd_layouts.json``):

* ``CAttachScientistCommand`` (factory 0x1f74f10, 0x40 bytes): the facility's program handle at
  +0x28, a byte at +0x30 (1 = the lead scientist, the slot the screen's scientist picker fills;
  0 = a supporting one), the scientist's character handle at +0x34. Execute 0x14e7d10.
* ``CStartProjectCommand`` (factory 0x1f75110, 0x38 bytes): the program handle at +0x28 and the
  project handle at +0x30. Its validity check (0x1f75ca0) refuses an invalid program or project and
  a program that already runs a project, then asks 0x1c92ad0, the game's own "can this project
  start here" (the breakthrough cost included), so the engine charges what the screen charges.

Neither command names the country that posts it, so the harness makes sure, from the save, that
the facility is this country's, the project is in this country's project pool and not started,
and the scientist is this country's and free. A scientist is attached first when the facility has
none: the screen's picker does the same, and a project with no scientist makes no progress
(``SCIENTIST_SKILL_LEVEL_SPEED_MODIFIER`` starts at -100%).

Both layouts are ``static`` until a rig run reads the effect back, so the route posts only with
``unproven=projects`` (``--command-route projects-unproven``). Without the command DLL the order is
refused with the reason: there is no mod route that starts a project at a player's price, and
``prefer_special_project`` is the steered substitute.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import cmdchannel
from . import industry_save as save
from .deskcmd import SAVE, SAVE_WAIT_S, EventRoute, Refused, _country, _Route
from .prodcmd import NotNow

START, ATTACH = "CStartProjectCommand", "CAttachScientistCommand"
ORDER = "start_special_project"
#: the facility building of each specialization (common/buildings/00_buildings.txt)
FACILITIES = {"land": "land_facility", "naval": "naval_facility", "air": "air_facility",
              "nuclear": "nuclear_facility"}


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


@dataclass(frozen=True)
class Project:
    handle: Handle
    started: bool
    completed: bool


@dataclass(frozen=True)
class ProjectState:
    programs: tuple[Program, ...]
    pool: dict
    #: this country's scientists (``characters.character_status`` with ``scientist=yes``)
    scientists: tuple[Handle, ...] = field(default_factory=tuple)

    def busy(self) -> set[Handle]:
        out = {p.lead for p in self.programs if p.lead is not None}
        out.update(h for p in self.programs for h in p.supporting)
        return out


def _handle(node) -> Handle | None:
    if not isinstance(node, list):
        return None
    try:
        return Handle(int(save.get(node, "type")), int(save.get(node, "id")))
    except (TypeError, ValueError):
        return None


def project_state(text: str, tag: str) -> ProjectState | None:
    """``tag``'s facilities, project pool and scientists in a text save; None when the save has no
    ``program_status`` for it (no special projects: the DLC is off, or the country has none)."""
    own = _country(text, tag)
    if own is None:
        return None
    span = save.find(text, "program_status", 2, own[0], own[1])
    if span is None:
        return None
    node = save.parse(text, span[0] + 1, span[1])
    programs = []
    for body in save.every(node, "program"):
        h = _handle(save.get(body, "id")) if isinstance(body, list) else None
        if h is None:
            continue
        sci = save.get(body, "scientist")
        lead = _handle(save.get(sci, "scientist")) if isinstance(sci, list) else None
        supporting = []
        for _k, entry in save.get(body, "supportive_scientist") or []:
            s = _handle(save.get(entry, "scientist")) if isinstance(entry, list) else None
            if s is not None:
                supporting.append(s)
        project = save.get(body, "project")
        programs.append(Program(h, int(save.num(save.get(body, "province"))),
                                str(save.get(body, "building") or "").strip('"'),
                                str(project) if isinstance(project, str) and project else None,
                                lead, tuple(supporting)))
    pool = {}
    holder = save.get(save.get(node, "project_pool"), "project")
    for name, body in holder or []:
        h = _handle(save.get(body, "id")) if isinstance(body, list) else None
        if h is not None:
            pool[name] = Project(h, save.get(body, "start") == "yes", save.get(body, "completed") == "yes")
    scientists = []
    chars = save.find(text, "characters", 2, own[0], own[1])
    if chars is not None:
        for body in save.every(save.parse(text, chars[0] + 1, chars[1]), "character_status"):
            if isinstance(body, list) and save.get(body, "scientist") == "yes":
                h = _handle(save.get(body, "character"))
                if h is not None:
                    scientists.append(h)
    return ProjectState(tuple(programs), pool, tuple(scientists))


def plan_start(state: ProjectState, project: str, specialization: str | None,
               facility: int | None = None, scientist: int | None = None) -> list[tuple[str, dict]]:
    """The commands that start ``project``, in order: ``[(command, recipe values)]``. Refused
    (nothing to post) with the reason the screen would give."""
    p = state.pool.get(project)
    if p is None:
        raise Refused(f"{project} is not in your project pool (not available to you)")
    if p.completed:
        raise Refused(f"{project} is completed")
    if p.started or any(pr.project == project for pr in state.programs):
        raise Refused(f"{project} is already under way")
    building = FACILITIES.get(specialization or "")
    mine = [pr for pr in state.programs if building is None or pr.building == building]
    if facility is not None:
        mine = [pr for pr in mine if pr.province == int(facility)]
        if not mine:
            raise Refused(f"you have no {building or 'facility'} in province {facility}")
    free = [pr for pr in mine if pr.project is None]
    if not free:
        where = building or "facility"
        raise Refused(f"no free {where}: each runs a project" if mine else f"you have no {where}")
    program = free[0]
    steps: list[tuple[str, dict]] = []
    lead = program.lead
    if scientist is not None and (lead is None or lead.id != int(scientist)):
        if lead is not None:
            raise Refused(f"the facility in province {program.province} already has a lead "
                          "scientist; pick that facility's scientist or another facility")
        pick = next((s for s in state.scientists if s.id == int(scientist)), None)
        if pick is None:
            raise Refused(f"scientist {scientist} is not one of your scientists")
        if pick in state.busy():
            raise Refused(f"scientist {scientist} works in another facility")
        lead = pick
        steps.append((ATTACH, {"program_type": program.handle.type, "program_id": program.handle.id,
                               "lead": 1, "scientist_type": pick.type, "scientist_id": pick.id}))
    if lead is None:
        idle = [s.id for s in state.scientists if s not in state.busy()]
        raise Refused("the facility has no scientist and a project makes no progress without one: "
                      "give scientist (a character id of the special_projects view)"
                      + (f"; free scientists: {', '.join(map(str, idle[:8]))}" if idle
                         else "; you have no free scientist"))
    steps.append((START, {"program_type": program.handle.type, "program_id": program.handle.id,
                          "project_type": p.handle.type, "project_id": p.handle.id}))
    return steps


class ProjectRoute(_Route):
    """``route(order, rule) -> Delivered`` for ``start_special_project`` (Delivery.command_routes).
    The command goes alone: there is no mod route to fall back on, so when it cannot be posted the
    order is refused with the reason rather than carried by something else."""

    kind = "projects"
    needed = (START, ATTACH, SAVE)

    def __init__(self, tag: str, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], specializations: Callable[[], dict], *,
                 save_wait_s: float = SAVE_WAIT_S, **kw):
        super().__init__(tag, lambda order, rule=None: None, channel, indexes, **kw)
        self.autosave, self.specializations, self.save_wait_s = Path(autosave), specializations, save_wait_s

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def _refuse(self, ident: str, why: str, **kw):
        from .baked import Delivered

        self._log(f"projects {self.tag}: {ident}: {why}; nothing posted")
        return Delivered("live", False, text=f"{ORDER} {ident} refused: {why}", **kw)

    def __call__(self, order: dict, rule: str | None = None):
        from .baked import Delivered

        args = (order or {}).get("arguments") or {}
        ident = str(args.get("project") or "")
        try:
            channel = self._ready()
            if not channel.class_tests_on():
                raise NotNow("the command DLL's check is not the engine's wrapper on this thread "
                             "(#542): a handle of the wrong kind would not be refused", later=True)
            state = project_state(self._save(channel), self.tag)
            if state is None:
                raise Refused("the save has no special projects for your country")
            spec = (self.specializations() or {}).get(ident, {}).get("specialization")
            steps = plan_start(state, ident, spec, args.get("facility"), args.get("scientist"))
            recipes = [(name, cmdchannel.recipe_for(name, layouts=self.layouts,
                                                    allow_static=self.unproven, class_tests=True,
                                                    **values)) for name, values in steps]
        except Refused as exc:
            return self._refuse(ident, str(exc))
        except NotNow as exc:
            return self._refuse(ident, f"cannot be posted now: {exc}", pending=bool(exc.later))
        except Exception as exc:  # noqa: BLE001 - nothing was sent
            return self._refuse(ident, f"command route failed: {type(exc).__name__}: {exc}")
        done = []
        for name, recipe in recipes:
            try:
                ack = channel.post_wait(recipe, self.ack_s)
            except (cmdchannel.NotReady, OSError) as exc:
                return self._refuse(ident, f"{name} not sent ({type(exc).__name__}: {exc})"
                                    + (f" after {', '.join(done)}" if done else ""))
            if ack is None:
                return Delivered("live", False, pending=True,
                                 text=f"{ORDER} {ident}: {name} sent, not answered yet")
            if ack.refused or not ack.posted:
                why = ack.refused or ("refused by the game's own check"
                                      + cmdchannel.said(ack))
                return Delivered("live", False, guard=not ack.refused,
                                 text=f"{ORDER} {ident}: {name} {why}"
                                      + (f" (after {', '.join(done)})" if done else ""))
            done.append(name)
        self._log(f"projects {self.tag}: {ident} started by the projects screen's commands")
        return Delivered("live", True, text=f"{ORDER} {ident}: started by the projects screen's "
                                             "own command; the next save shows it under way")


def specializations(index) -> dict:
    """``{project: {"specialization": ...}}`` from the playset (projects_raids' reading)."""
    from . import projects_raids
    from . import savescan as S

    if index is None:
        return {}
    return S.cached(index, "special_projects", projects_raids._project_defs) or {}
