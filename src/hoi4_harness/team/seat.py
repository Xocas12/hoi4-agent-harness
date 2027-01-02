"""What a model can do in a country a person plays (docs/team-play.md, "Your country").

The game's AI does not run a person's country, so an order that only changes what that AI wants
does nothing there. Every order kind is in one of three lists: :data:`NUDGE` (it steers the AI),
:data:`DIRECT` (it does the thing itself, at the price of the game's own screen) or :data:`THEIRS`
(it is the person's alone). A test fails when a kind is in none.

:func:`areas` says for every area of the control profile whether it can be handed to a model in this
game, and why not when it cannot. It asks the same gates the orders pass (postable.py, the routes'
own ``usable``), so an area opens here on the day its commands are confirmed. The setup window, the
command line and the chat all show these words; an area that cannot run is shown, never hidden.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .. import control_profile as CP

NUDGE = frozenset({
    "set_ai_directive", "clear_ai_directives", "set_ai_posture", "set_front_order",
    "set_focus_path", "answer_events", "diplomacy_steer", "grant_license", "set_faction_rule",
    "faction_initiative_priority", "peace_aims", "steer_spending", "steer_research",
    "steer_doctrine", "production_target", "steer_production", "steer_market",
    "construction_target", "construction_level_target", "steer_army", "prefer_special_project",
    "prefer_mio_trait", "attach_mio_policy", "prefer_prototype_option", "steer_intelligence",
    "spy_mission", "spy_operation", "agency_upgrade", "decrypt_cipher", "steer_navy",
    "naval_blockade", "naval_invasion_priority", "naval_mission_priority", "invasion_sea_control",
    "coast_defense", "navy_reflex", "set_region_order", "air_mission", "raid_priority",
})
DIRECT = frozenset({
    "diplomacy_act", "revoke_guarantee", "trade_embargo", "recall_attache", "recall_volunteers",
    "kick_from_faction", "dismantle_faction", "add_faction_goal", "change_law",
    "hire_advisor", "fire_advisor", "take_decision", "press", "click_gui_button",
    "set_occupation_law", "set_idea_slot", "clear_idea_slot", "check_office_slot", "set_research",
    "set_doctrine", "add_production_line", "set_line_factories", "move_line", "close_line",
    "queue_construction", "queue_province_building", "design_division_template", "edit_template",
    "set_template", "trade_resource", "design_equipment", "unlock_mio_trait",
    "start_special_project", "assign_scientist", "remove_scientist", "cancel_special_project",
    "recruit_scientist", "dismantle_facility", "share_facility", "lend_scientist",
    "recall_scientist", "recruit_operative", "run_agency", "hire_operative", "dismiss_operative",
    "set_operative_mission", "run_decryption", "prepare_operation", "crew_operation",
    "launch_operation", "cancel_operation", "change_operation", "fleet_order", "wing_order",
    "plan_raid", "launch_raid", "cancel_raid", "set_raid_risk", "set_raid_auto_launch",
    # not order kinds of tools.py: the desk's pick and the front desk's unit orders
    "pick_focus", "front_intent", "unit_order", "army_plan",
})
#: Kinds that would take something off the person's own screen.
THEIRS = {"answer_request": "a request from another country opens on the person's own screen and is "
                            "theirs to answer"}
#: front_intent's intents that are unit orders; the others ask the game's AI to hold or attack.
UNIT_INTENTS = ("move", "pull_back")

NEEDS_DLL = "it needs the command DLL (direct orders), which is off"
NOT_PROVEN = "its commands have not been proven in a live game"
NEVER = {
    "strategy": "it only steers the game's AI, which does not play your country",
    "timing": "the clock is always yours",
}
#: Areas a model can run in part: what it can do, in the words the person reads.
PARTLY = {
    "diplomacy": "guarantees, embargoes, recalls and leaving or closing a faction; not treaties, "
                 "requests or wars",
    "fronts": "it can move divisions between states and pull them back, no more: your battle plans "
              "stay yours",
    "production": "it can edit the lines you have",
}
#: What the areas are called to a person.
TITLES = {
    "strategy": "Grand strategy", "focus": "National focus", "events": "Events",
    "diplomacy": "Diplomacy", "politics": "Laws, advisors and decisions", "research": "Research",
    "doctrines": "Doctrines", "production": "Production", "construction": "Construction",
    "templates": "Division templates", "trade": "Trade", "projects": "Special projects and designs",
    "intelligence": "Intelligence", "navy": "Navy", "air": "Air force",
    "raids": "Raids and nuclear strikes", "fronts": "Moving divisions", "micro": "Moving divisions",
    "timing": "The clock",
}


@dataclass(frozen=True)
class Area:
    name: str
    title: str
    ok: bool
    #: Why not, or what it can do when that is only a part ("" when it is all of it).
    why: str = ""
    #: Open only because ``unproven=`` opened it for a test.
    testing: bool = False

    def words(self) -> str:
        if not self.ok:
            word = "not available" if self.name in NEVER else "not available yet"
            return f"{self.title}: {word}. {self.why[:1].upper()}{self.why[1:]}."
        out = self.title + (" (being tested)" if self.testing else "")
        return f"{out}: {self.why}." if self.why else f"{out}."


def kind_refusal(kind: str, args: dict | None = None) -> str | None:
    """Why an order of ``kind`` would do nothing in a person's country (None: it may)."""
    if kind == "front_intent":
        intent = str((args or {}).get("intent") or "")
        if args is not None and intent and intent not in UNIT_INTENTS:
            return (f"front_intent {intent} asks the game's AI, and the game's AI does not move this "
                    f"country's divisions; {' and '.join(UNIT_INTENTS)} order the divisions themselves")
        return None
    if kind in THEIRS:
        return f"{kind}: {THEIRS[kind]}"
    if kind in DIRECT:
        return None
    return f"{kind} steers the game's AI, and the game's AI does not run a person's country"


def _fronts(lay: dict) -> bool:
    from ..postable import layout_ok

    return any(layout_ok(c, False, lay) for c in ("CMoveCommand", "CStrategicRedeploymentCommand"))


#: The army area with the plans' own commands (#1383).
PLANS = "it can start, stop and pace the battle plans you draw, and move divisions; the drawing stays yours"


def plans_post(unproven: bool) -> bool:
    """Whether the army card's plan buttons may be posted in this game (plancmd.PlanRoute)."""
    from .. import postable
    from ..plancmd import PlanRoute

    return bool(PlanRoute.usable(postable._Probe(PlanRoute, unproven, postable.layouts())))


def posts(domain: str, unproven: bool) -> bool | None:
    """Whether ``domain``'s commands go through the DLL in this game (None: it has none)."""
    from .. import postable

    if domain in ("fronts", "micro"):
        return _fronts(postable.layouts())
    if domain == "production":
        from ..linecmd import LineRoute

        return bool(LineRoute.usable(postable._Probe(LineRoute, unproven, postable.layouts())))
    return postable.domain_posts(domain, unproven)


#: Areas with orders the mod runs by itself at the screen's price, without the DLL.
BY_SCRIPT = frozenset({"politics", "construction", "doctrines", "diplomacy"})


def area(domain: str, profile=None, dll: bool = True) -> Area:
    title = TITLES[domain]
    if domain in NEVER:
        return Area(domain, title, False, NEVER[domain])
    if domain == "micro":
        return Area(domain, title, area("fronts", profile, dll).ok, "part of moving divisions")
    named = profile is not None and domain in profile.unproven
    # both must say so: the layouts, and the project's own list of what a live game has shown
    proven = domain not in CP.UNPROVEN and posts(domain, False)
    if domain in BY_SCRIPT:
        why = PARTLY.get(domain, "")
        if domain == "diplomacy" and dll and (proven or (named and posts(domain, True))):
            why = ""
        return Area(domain, title, True, why)
    if not dll:
        return Area(domain, title, False, NEEDS_DLL)
    if proven:
        if domain == "fronts" and plans_post(named):
            why = PLANS if plans_post(False) else f"{PLANS} (the plans are being tested)"
            return Area(domain, title, True, why)
        return Area(domain, title, True, PARTLY.get(domain, ""))
    if named and posts(domain, True):
        return Area(domain, title, True, PARTLY.get(domain, ""), testing=True)
    return Area(domain, title, False, NOT_PROVEN)


def areas(profile=None, dll: bool = True) -> list[Area]:
    """Every area of the control profile, in its order (``micro`` is part of ``fronts``)."""
    return [area(d, profile, dll) for d in CP.DOMAINS if d != "micro"]


def refused(profile=None, dll: bool = True) -> dict[str, str]:
    """domain -> why it cannot be handed to a model in this game."""
    return {d: a.why for d in CP.DOMAINS if not (a := area(d, profile, dll)).ok}


def fit(roster, named: Iterable[str], profile=None, dll: bool = True) -> tuple[list[str], list[str]]:
    """``roster`` (a person's delegates) cut down to what can run in this game: ``(left out, wrong)``,
    a line per area. Wrong: an area the person named themselves (``named``, the members given with
    their areas), or a member with nothing left to run."""
    import dataclasses

    no, left, wrong = refused(profile, dll), [], []
    for name, m in list(roster.members.items()):
        bad = [f"{name}: {area(a, profile, dll).words()}" for a in m.areas if a in no]
        kept = tuple(a for a in m.areas if a not in no)
        if bad and (name in named or not kept):
            wrong += bad
        else:
            left += bad
        if kept:
            roster.members[name] = dataclasses.replace(m, areas=kept)
        else:
            del roster.members[name]
    if roster.preset and roster.members:        # the setup was named, not each part of it: what
        return left + wrong, []                 # cannot run yet stays the person's
    return left, wrong


def spec_for(chosen: Iterable[str]) -> str:
    """``--delegate`` for the areas ticked in the setup window: each goes to the standard member
    that owns it, who gets only the ticked ones."""
    from .roster import STANDARD

    chosen = set(chosen)
    if "fronts" in chosen:
        chosen.add("micro")
    parts = []
    for name, (own, _title) in STANDARD.items():
        mine = [a for a in own if a in chosen]
        if mine:
            parts.append(name if len(mine) == len(own) else f"{name}={'+'.join(mine)}")
    return ",".join(parts)


def member_for(domain: str) -> str:
    from .roster import STANDARD

    return next((n for n, (own, _t) in STANDARD.items() if domain in own), domain)


def profile_for(profile):
    """The control profile of a person's own responder: every area a model may be given at the most
    it can take, nothing of the game's AI steered, no clock."""
    import dataclasses

    levels = {name: d.levels[-1] for name, d in CP.DOMAINS.items()}
    levels.update(strategy=CP.AI, timing=CP.AI, fronts=CP.STEER, micro=CP.COMMAND)
    return dataclasses.replace(profile, levels=levels, pause="off", aifilter=frozenset(),
                               unpaired=False, nohold=False, conc=False)


#: Words a person may use for an area or a member, in the chat and on the command line.
WORDS = {
    "airforce": "air", "air force": "air", "planes": "air", "wings": "air", "fleet": "navy",
    "ships": "navy", "spies": "intelligence", "intel": "intelligence", "agency": "intelligence",
    "laws": "politics", "advisors": "politics", "decisions": "politics", "divisions": "fronts",
    "front": "fronts", "building": "construction", "buildings": "construction", "tech": "research",
    "technology": "research", "doctrine": "doctrines", "factories": "production", "lines": "production",
    "focuses": "focus", "event": "events", "diplo": "diplomacy", "nukes": "raids", "raid": "raids",
    "projects": "projects", "designs": "projects", "special projects": "projects",
    "template": "templates",
}


def named(text: str, roster=None) -> list[str]:
    """The areas a person means by ``text``: an area's name, a word for it, or a member (all of
    its areas). [] when it is none."""
    from .roster import STANDARD

    word = " ".join(str(text or "").lower().replace("the ", " ").split())
    if roster is not None and word in roster.members:
        return list(roster.members[word].areas)
    word = WORDS.get(word, word)
    if word in STANDARD and word not in CP.DOMAINS:
        return list(STANDARD[word][0])
    if word == "fronts":
        return ["fronts", "micro"]
    return [word] if word in CP.DOMAINS else []
