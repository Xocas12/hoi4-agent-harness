"""What the construction screen checks before it queues a building (#1356), read from the playset.

Every building a person can queue is in ``common/buildings`` (the loaded files, so a mod's own
buildings come with it): a state building has no ``province_max``; one with ``is_buildable = no``
is never queued by hand (dams, canals, landmarks). For each the screen checks, and this module
turns into the effect's ``limit``, one clause at a time so a refusal names the clause:

* ``owner`` and ``control``: the country owns and controls the state;
* ``dmz``: ``disabled_in_dmz = yes`` is not built in a demilitarized zone;
* ``coast``: ``only_costal = yes`` needs a coastal state or province;
* ``dlc``: the building's ``dlc_allowed`` trigger;
* ``tech``: a building some technology names in ``enable_building`` is hidden until the country
  has one of those technologies (the reactors' come from the sp_nuclear_reactor project's
  reward, ``set_technology``); the levels past the first are the game's slot rule;
* ``prerequisite``: ``building_prerequisite`` (a naval supply hub needs a level 8 naval base in
  the province);
* ``slot``: the game's own ``free_building_slots`` for the building, counting what is already
  queued: the level cap, the shared slots, ``state_max`` (one reactor per state), as the screen.

The queue then builds it with the civilian factories, at the screen's cost and speed: the effect
is ``add_building_construction`` with ``instant_build = no``."""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from . import hooks
from .event_steer import _Doc
from .industry_files import _cached, _texts
from .spirits import _children

#: game.log line of a clause that stopped a queued building: no space and no ``=`` (the console
#: splits quoted text on both), tag, building and clause.
LOG = 'log = "LLMB|v5|build|{tag}|{building}|{clause}"'
_QUOTED_SPACE = re.compile(r'"[^"]* [^"]*"')
_LOG = re.compile(r"LLMB\|v5\|build\|(?P<tag>\w+)\|(?P<building>[\w.\-]+)\|(?P<clause>\w+)")


@dataclass(frozen=True)
class Rule:
    id: str
    provincial: bool
    buildable: bool
    coastal: bool = False
    dmz: bool = False
    dlc: str = ""
    techs: tuple[str, ...] = ()
    prerequisite: tuple[str, int] | None = None
    base_cost: float = 0.0
    state_max: int | None = None
    #: tech -> the special projects whose reward sets it
    projects: dict[str, tuple[str, ...]] = field(default_factory=dict)


def _enabling_techs(index) -> dict[str, list[str]]:
    """building -> the technologies whose ``enable_building`` names it."""
    found: dict[str, list[str]] = {}
    for _path, text in _texts(index, "common/technologies"):
        if "enable_building" not in text:
            continue
        doc = _Doc(text, strict=False)
        for a, b in doc.blocks(0, len(text), "technologies"):
            for tech, x, y in _children(doc, a, b):
                for c, d in doc.blocks(x + 1, y, "enable_building"):
                    building = doc.value(c + 1, d, "building")
                    if building and tech not in found.setdefault(building, []):
                        found[building].append(tech)
    return found


_SET_TECH = re.compile(r"set_technology\s*=\s*\{(?P<body>[^{}]*)\}")
_TECH_KEY = re.compile(r"([A-Za-z0-9_]+)\s*=\s*\d")


def _project_techs(index) -> dict[str, list[str]]:
    """technology -> the special projects whose files set it (``set_technology``)."""
    found: dict[str, list[str]] = {}
    for _path, text in _texts(index, "common/special_projects/projects"):
        doc = _Doc(text, strict=False)
        for project, x, y in _children(doc, -1, len(text)):
            for m in _SET_TECH.finditer(text, x, y):
                for tech in _TECH_KEY.findall(m.group("body")):
                    if tech != "popup" and project not in found.setdefault(tech, []):
                        found[tech].append(project)
    return found


def rules(index) -> dict[str, Rule]:
    """building id -> its Rule, for every building of the playset."""
    def build() -> dict[str, Rule]:
        techs, projects = _enabling_techs(index), _project_techs(index)
        out: dict[str, Rule] = {}
        for _path, text in _texts(index, "common/buildings"):
            doc = _Doc(text, strict=False)
            for a, b in doc.blocks(0, len(text), "buildings"):
                for ident, x, y in _children(doc, a, b):
                    caps = doc.blocks(x + 1, y, "level_cap")
                    cap = caps[0] if caps else None
                    prov = doc.value(cap[0] + 1, cap[1], "province_max") if cap else None
                    smax = doc.value(cap[0] + 1, cap[1], "state_max") if cap else None
                    dlc = ""
                    for c, d in doc.blocks(x + 1, y, "dlc_allowed"):
                        dlc = " ".join(text[c + 1:d].split())
                    prereq = None
                    for p, q in doc.blocks(x + 1, y, "building_prerequisite"):
                        for c, d in doc.blocks(p + 1, q, "building_dependency"):
                            need = doc.value(c + 1, d, "building")
                            level = doc.value(c + 1, d, "level")
                            if need and level and level.isdigit():
                                prereq = (need, int(level))
                    cost = doc.value(x + 1, y, "base_cost") or ""
                    own = tuple(techs.get(ident, ()))
                    out[ident] = Rule(
                        ident, prov is not None, doc.value(x + 1, y, "is_buildable") != "no",
                        coastal=doc.value(x + 1, y, "only_costal") == "yes",
                        dmz=doc.value(x + 1, y, "disabled_in_dmz") == "yes",
                        dlc=dlc, techs=own, prerequisite=prereq,
                        base_cost=float(cost) if cost.replace(".", "", 1).isdigit() else 0.0,
                        state_max=int(float(smax)) if smax else None,
                        projects={t: tuple(projects[t]) for t in own if t in projects})
        return out
    return _cached(index, "_llmb_construction_rules", build)


def state_buildings(index) -> list[str]:
    """The playset's state buildings a person can queue, in file order."""
    return [r.id for r in rules(index).values() if r.buildable and not r.provincial]


def province_buildings(index) -> list[str]:
    return [r.id for r in rules(index).values() if r.buildable and r.provincial]


def coastal_provinces(index) -> frozenset[int] | None:
    """The playset's coastal land provinces (``map/definition.csv``), None when it cannot be read.
    A coastal-only province building is refused for any other province when the order is
    compiled, so the live table holds no leaf for it (#1356: op 24 would otherwise write every
    province times every naval building, and SOV's table no longer fit)."""
    def build() -> frozenset[int] | None:
        from .mapdata import read_definitions, resolve_file

        playset = getattr(index, "playset", None)
        path = resolve_file(playset, "map/definition.csv") if playset is not None else None
        if path is None:
            return None
        found = read_definitions(path.read_text(encoding="utf-8-sig", errors="replace"))
        return frozenset(p.id for p in found.values() if p.coastal and p.kind == "land")
    return _cached(index, "_llmb_coastal_provinces", build)


def clauses(rule: Rule, tag: str, province: int | None = None, *,
            coast_known: bool = False) -> list[tuple[str, str]]:
    """``(label, trigger)`` in the screen's order, in the state's scope. ``coast_known``: the
    province is known coastal from the map, so the coast clause is not written."""
    out = [("owner", f"is_owned_by = {tag}"), ("control", f"is_controlled_by = {tag}")]
    if rule.dmz:
        out.append(("dmz", "is_demilitarized_zone = no"))
    if rule.coastal and not coast_known:
        out.append(("coast", "is_coastal = yes"))
    if rule.dlc and not _QUOTED_SPACE.search(rule.dlc):
        # a quoted DLC name with a space cannot go through the console (check_console_line); the
        # game's own slot test declines a building of a DLC the game lacks
        out.append(("dlc", rule.dlc))
    if rule.techs:
        has = " ".join(f"has_tech = {t}" for t in rule.techs)
        out.append(("tech", f"{tag} = {{ OR = {{ {has} }} }}" if len(rule.techs) > 1
                    else f"{tag} = {{ {has} }}"))
    if rule.prerequisite and province is not None:
        need, level = rule.prerequisite
        out.append(("prerequisite", f"any_province_building_level = {{ province = {{ id = "
                                    f"{province} }} building = {need} level > {level - 1} }}"))
    where = f" province = {province}" if province is not None else ""
    out.append(("slot", f"free_building_slots = {{ building = {rule.id}{where} size > 0 "
                        "include_constructions = yes }"))
    return out


#: The clauses that hold for the whole state, the same in every province of it: in the live
#: province table they go in one scripted trigger and one scripted effect per country and
#: building (:func:`compact`), and each leaf keeps only the province's own (prerequisite, slot).
STATE_CLAUSES = ("owner", "control", "dmz", "coast", "dlc", "tech")

#: While set (:func:`compact`): ``{(tag, building): Rule}`` of the compact leaves written.
_COMPACT: ContextVar[dict | None] = ContextVar("llmb_construction_compact", default=None)


@contextmanager
def compact(found: dict):
    """Province leaves built inside call the shared trigger and effect of their country and
    building instead of writing the state's clauses out (#1356: op 24 writes one leaf for every
    province and building the screen allows, so a leaf must stay near its old size). ``found``
    collects what they call; :func:`definitions` writes it."""
    token = _COMPACT.set(found)
    try:
        yield found
    finally:
        _COMPACT.reset(token)


def trigger_name(tag: str, building: str) -> str:
    return f"llmb_cr_{tag.upper()}_{building}"


def why_name(tag: str, building: str) -> str:
    return f"llmb_crw_{tag.upper()}_{building}"


def _chain(rule: Rule, tag: str, parts: list[tuple[str, str]]) -> list[str]:
    out = []
    for i, (label, test) in enumerate(parts):
        word = "if" if i == 0 else "else_if"
        out.append(f"{word} = {{ limit = {{ NOT = {{ {test} }} }} "
                   f"{LOG.format(tag=tag, building=rule.id, clause=label)} }}")
    return out


def definitions(found: dict) -> tuple[str, dict[str, str]]:
    """``(scripted triggers file text, {effect body: effect name})`` for what :func:`compact`
    collected: the trigger holds when every state clause holds; the effect logs the first that
    does not, under the same clause names as the long form."""
    if not found:
        return "", {}
    lines = ["# GENERATED by hoi4_harness.construction_rules at install. Do not edit by hand.",
             "# The construction screen's state checks per country and province building (#1356).",
             ""]
    effects: dict[str, str] = {}
    for (tag, building), rule in sorted(found.items()):
        state = [c for c in clauses(rule, tag) if c[0] in STATE_CLAUSES]
        lines += [f"{trigger_name(tag, building)} = {{", *(f"\t{test}" for _l, test in state), "}", ""]
        # called when the leaf's own test failed: the first state clause that does not hold, or
        # else the province's slot (a prerequisite the leaf tests itself, before this)
        chain = _chain(rule, tag, state)
        chain.append(f"else = {{ {LOG.format(tag=tag, building=rule.id, clause='slot')} }}")
        effects[" ".join(chain)] = why_name(tag, building)
    return "\n".join(lines), effects


def guarded_build(rule: Rule, tag: str, province: int | None = None, marker: str = "", *,
                  coast_known: bool = False) -> str:
    """One level queued if every clause holds; else the first failing clause is logged."""
    where = f" province = {province}" if province is not None else ""
    build = (f"add_building_construction = {{ type = {rule.id} level = 1{where} "
             f"instant_build = no }}{marker}")
    every = clauses(rule, tag, province, coast_known=coast_known)
    found = _COMPACT.get()
    if found is not None and province is not None:
        found[(tag.upper(), rule.id)] = rule
        rest = dict(c for c in every if c[0] not in STATE_CLAUSES)
        ok = trigger_name(tag, rule.id) + " = yes"
        # one test for the build; on failure the shared effect names the clause, after the
        # province's prerequisite (which only the leaf can test)
        parts = [f"if = {{ limit = {{ {ok} {' '.join(rest.values())} }} {build} }}"]
        if "prerequisite" in rest:
            parts.append(f"else_if = {{ limit = {{ {ok} NOT = {{ {rest['prerequisite']} }} }} "
                         f"{LOG.format(tag=tag, building=rule.id, clause='prerequisite')} }}")
        parts.append(f"else = {{ {why_name(tag, rule.id)} = yes }}")
        return " ".join(parts)
    else:
        parts = _chain(rule, tag, every)
    parts.append(f"else = {{ {build} }}")
    return " ".join(parts)


def needs_text(rule: Rule) -> str:
    """What unlocks the building, in a person's words ('' when nothing does)."""
    if not rule.techs:
        return ""
    named = []
    for tech in rule.techs:
        projects = rule.projects.get(tech)
        named.append(f"{tech} (from the special project {' or '.join(projects)})" if projects
                     else tech)
    return "the technology " + " or ".join(named)


_WORDS = {
    "owner": "you do not own the state",
    "control": "you do not control the state",
    "dmz": "the state is demilitarized",
    "coast": "it needs a coastal state",
    "dlc": "it needs a DLC this game does not have",
    "prerequisite": "it needs a building there first",
    "slot": ("no free slot for it there (the level cap, the shared building slots, or the one per "
             "state limit), counting what is already queued"),
}

#: the playset index the news handler names technologies from (bind()).
_INDEX = None


def bind(index) -> None:
    global _INDEX
    _INDEX = index


def refusal(tag: str, building: str, clause: str, index=None) -> str:
    index = index if index is not None else _INDEX
    rule = rules(index).get(building) if index is not None else None
    why = _WORDS.get(clause, f"its {clause} condition does not hold")
    if clause == "tech":
        why = ("it needs " + needs_text(rule)) if rule and rule.techs else "it needs a technology"
    elif clause == "prerequisite" and rule and rule.prerequisite:
        why = f"it needs a level {rule.prerequisite[1]} {rule.prerequisite[0]} in the province first"
    return f"the construction screen refused {building}: {why}"


@hooks.news
def news(line: str, tag: str) -> str | None:
    m = _LOG.search(line)
    if m is None or m["tag"].upper() != str(tag).upper():
        return None
    return refusal(m["tag"], m["building"], m["clause"])
