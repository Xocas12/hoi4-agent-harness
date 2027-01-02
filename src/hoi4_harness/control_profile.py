"""The control profile (#641): how much of an LLM country the LLM runs, domain by domain.

The game's AI (vanilla, or an AI overhaul such as Expert AI) runs an LLM country in play-ai: the
country is ``is_ai = yes`` and the LLM reaches it through the mod and the command DLL. The
profile says, per domain, how far the LLM takes over from that AI:

    ai       the game's AI decides alone. The LLM gets no tool for the domain, an order in it is
             refused, and the mod writes no patched copy for it (the AI mod's files stand).
    steer    the LLM sets standing weights and targets (ai_strategy, focus weights, production
             minimums, front orders) and the AI decides within them.
    decide   the LLM makes the choice itself: exact orders the mod carries as an effect, and the
             decision desk asks it at each decision point (decisions.py). Exact where the mod
             has an exact gate (focus pick, event answers, prototypes, laws, templates,
             doctrines); still weighed by the AI where it has none (production factories,
             answers to diplomatic requests).
    command  as ``decide``, and carried by the command DLL as the UI's own command where that
             route is built (production lines, event answers, diplomacy sends, focus picks,
             doctrines, unit orders, the clock). Without ``--command-dll`` the domain stays on the
             mod's route and says so.

Not every domain can honour every level: :data:`DOMAINS` lists the levels each one has, and a
profile that asks for another is refused with the ones it has. Presets go from abstract to full
(:data:`PRESETS`); ``standard`` is what play-ai did before profiles existed.

The older switches are aliases (:func:`resolve`): ``--decide kind=llm`` is ``decide``,
``kind=game_ai`` is ``steer`` (the plan's steering still applies, as it did); a
``--command-route`` word is ``command`` for its domain. The desk settings
(:meth:`Profile.decide`) and route words (:meth:`Profile.route_words`) derived from the profile
are what the old flags gave.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

AI, STEER, DECIDE, COMMAND = "ai", "steer", "decide", "command"
LEVELS: tuple[str, ...] = (AI, STEER, DECIDE, COMMAND)
#: The environment variable read when neither --control nor --control-file is given.
ENV = "HOI4_CONTROL"
FILE_NAME = "control.json"


class ControlError(ValueError):
    pass


@dataclass(frozen=True)
class Domain:
    """One part of the country. ``kinds`` maps the lowest level that offers an order kind (or a
    tool) to those kinds: a kind offered at ``steer`` is offered at every level above it too."""

    name: str
    title: str
    levels: tuple[str, ...]
    #: level -> what that level really does here (the prompt, the docs, the start log)
    does: Mapping[str, str]
    kinds: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: the decision desk's kind (decisions.KINDS), asked at ``decide`` and above
    desk: str | None = None
    #: steer_patch kinds whose patched copies serve this domain (none are written at ``ai``)
    patch: tuple[str, ...] = ()
    #: the --command-route words of this domain at ``command``
    route: tuple[str, ...] = ()

    def offered(self, level: str) -> set[str]:
        rank = LEVELS.index(level)
        return {k for lv, ks in self.kinds.items() if LEVELS.index(lv) <= rank for k in ks}


_D = Domain
DOMAINS: dict[str, Domain] = {d.name: d for d in (
    _D("strategy", "grand strategy", (AI, STEER), {
        AI: "the game's AI picks whom to court, contain and attack",
        STEER: "you set standing directives toward countries (ai_strategy); the AI acts on them"},
       {STEER: ("set_ai_directive", "clear_ai_directives")}),
    _D("focus", "national focus", (AI, STEER, DECIDE, COMMAND), {
        AI: "the game's AI picks every focus (its own or the AI mod's focus weights and plans)",
        STEER: "you weigh a focus path (set_focus_path); the AI picks along it",
        DECIDE: "you pick each next focus when the slot frees; the pick gate makes it exact",
        COMMAND: "as decide, and your pick is started by the focus window's own command (DLL) "
                 "when the slot is free"},
       {STEER: ("set_focus_path",)}, desk="focus", patch=("focus", "continuous"),
       route=("focus",)),
    _D("events", "events", (AI, STEER, DECIDE, COMMAND), {
        AI: "the game's AI answers every event",
        STEER: "you answer events ahead in your plan (answer_events); the rest are the AI's",
        DECIDE: "you are asked for each expected event window; the answer is exact",
        COMMAND: "as decide, and an open event is answered by the game's own command (DLL)"},
       {STEER: ("answer_events",)}, desk="events", patch=("event",), route=("events",)),
    _D("diplomacy", "diplomacy", (AI, STEER, DECIDE, COMMAND), {
        AI: "the game's AI runs diplomacy, factions and peace bids",
        STEER: "you lean the AI's diplomacy (diplomacy_steer, faction rules, peace aims)",
        DECIDE: "you also take exact acts (guarantee, embargo, recalls) and answer requests",
        COMMAND: "as decide, and a send is posted as the diplomacy screen's command (DLL); "
                 "answer_request answers a human player's requests by that screen's commands, and "
                 "send_request, where it is offered, sends requests by them"},
       {STEER: ("diplomacy_steer", "grant_license", "set_faction_rule",
                "faction_initiative_priority", "add_faction_goal", "peace_aims"),
        DECIDE: ("diplomacy_act", "revoke_guarantee", "trade_embargo", "recall_attache",
                 "recall_volunteers", "kick_from_faction", "dismantle_faction"),
        COMMAND: ("answer_request", "send_request")},
       desk="diplomacy", patch=("diplo",), route=("diplomacy",)),
    _D("politics", "politics", (AI, STEER, DECIDE), {
        AI: "the game's AI runs laws, advisors, decisions and political power",
        STEER: "you weigh what experience and political power go to (steer_spending)",
        DECIDE: "you change laws, hire and fire advisors, take decisions and press buttons"},
       {STEER: ("steer_spending",),
        DECIDE: ("change_law", "hire_advisor", "fire_advisor", "take_decision", "press",
                 "click_gui_button", "set_occupation_law", "set_idea_slot", "clear_idea_slot",
                 "check_office_slot")},
       patch=("decision",)),
    _D("research", "research", (AI, STEER, COMMAND), {
        AI: "the game's AI picks every technology",
        STEER: "you put a technology first (steer_research); the AI fills the slots",
        COMMAND: "you also put a technology in a research slot yourself, or change one "
                 "(set_research, the research screen's own command through the DLL); the AI fills "
                 "a slot you leave empty"},
       {STEER: ("steer_research",), COMMAND: ("set_research",)}, route=("research",)),
    _D("doctrines", "doctrines", (AI, STEER, DECIDE, COMMAND), {
        AI: "the game's AI picks grand doctrines and subdoctrines",
        STEER: "you weigh doctrines for the AI (steer_doctrine: more, only, forbid); it takes "
               "them when it spends the experience",
        DECIDE: "you also take a grand doctrine or a subdoctrine at once (set_doctrine), paying "
                "its experience",
        COMMAND: "as decide, and set_doctrine is posted as the officer corps screen's own command "
                 "(DLL), at the experience the screen asks"},
       {STEER: ("steer_doctrine",), DECIDE: ("set_doctrine",)}, patch=("doctrine",),
       route=("doctrines",)),
    _D("production", "production", (AI, STEER, DECIDE, COMMAND), {
        AI: "the game's AI runs production lines and the market",
        STEER: "you set factory minimums and shares (production_target, steer_production, "
               "steer_market); the AI keeps the lines",
        DECIDE: "you also open lines and are asked for the factory split; the AI still keeps "
                "the lines and may not hold a minimum",
        COMMAND: "as decide, and the lines themselves are edited by the game's own command (DLL)"},
       {STEER: ("production_target", "steer_production", "steer_market"),
        DECIDE: ("add_production_line",),
        COMMAND: ("set_line_factories", "move_line", "close_line")},
       desk="production", route=("production",)),
    _D("construction", "construction", (AI, STEER, DECIDE), {
        AI: "the game's AI builds",
        STEER: "you set building targets (construction_target; construction_level_target only "
                 "at the next launch)",
        DECIDE: "you also queue buildings in named states and provinces"},
       {STEER: ("construction_target", "construction_level_target"),
        DECIDE: ("queue_construction", "queue_province_building")}),
    _D("templates", "division templates", (AI, STEER, DECIDE, COMMAND), {
        AI: "the game's AI designs and picks division templates",
        STEER: "you weigh which kinds of division it builds (steer_army)",
        DECIDE: "you design and edit templates in the plan written before launch; no order "
                "changes a template in a running game yet, where the game's AI does it",
        COMMAND: "you make, copy, change and rename division templates in the running game "
                 "(set_template, the division designer's own command through the DLL, for the army "
                 "experience it asks); the game's AI still makes templates of its own beside "
                 "yours"},
       {STEER: ("steer_army",), DECIDE: ("design_division_template", "edit_template"),
        COMMAND: ("set_template",)},
       route=("templates",)),
    _D("trade", "trade", (AI, COMMAND), {
        AI: "the game's AI buys the resources the country lacks",
        COMMAND: "you also buy a resource from the country you pick, change a deal or end it "
                 "(trade_resource, the trade screen's own command through the DLL, for the civilian "
                 "factories it asks; view trade shows who sells what); the game's AI still trades "
                 "beside you, and trims an import above the need it computes"},
       {COMMAND: ("trade_resource",)}, route=("trade",)),
    _D("projects", "special projects, prototypes, designs and MIOs", (AI, STEER, DECIDE, COMMAND), {
        AI: "the game's AI runs special projects, designs and MIOs",
        STEER: "you weigh which project starts next and where MIO points go",
        DECIDE: "you also pick prototype options, design equipment and take MIO traits",
        COMMAND: "as decide, and you work the projects screen yourself: recruit, assign and remove "
                 "scientists, start and cancel projects, dismantle a facility, share one with your "
                 "faction and lend scientists to allies (the screens' own commands through the DLL)"},
       {STEER: ("prefer_special_project", "prefer_mio_trait", "attach_mio_policy"),
        DECIDE: ("prefer_prototype_option", "design_equipment", "unlock_mio_trait"),
        COMMAND: ("start_special_project", "assign_scientist", "remove_scientist",
                  "cancel_special_project", "recruit_scientist", "dismantle_facility",
                  "share_facility", "lend_scientist", "recall_scientist")},
       desk="prototypes", route=("projects",)),
    _D("intelligence", "intelligence", (AI, STEER, COMMAND), {
        AI: "the game's AI runs the agency and operatives",
        STEER: "you point the agency (steer_intelligence, missions, operations, upgrades)",
        COMMAND: "you run the agency yourself: you found it, queue its upgrades, hire operatives, "
                 "give each one its mission, choose the ciphers and run the operations (run_agency, "
                 "hire_operative, dismiss_operative, set_operative_mission, run_decryption, "
                 "prepare_operation, crew_operation, launch_operation, cancel_operation, "
                 "change_operation), posted as the intelligence screen's own commands (DLL) at the "
                 "screen's costs; the game's AI is "
                 "held off your spies meanwhile, so what you leave undone stays undone"},
       {STEER: ("steer_intelligence", "spy_mission", "spy_operation", "agency_upgrade",
                "decrypt_cipher", "recruit_operative"),
        COMMAND: ("run_agency", "hire_operative", "dismiss_operative", "set_operative_mission",
                  "run_decryption", "prepare_operation", "crew_operation", "launch_operation",
                  "cancel_operation", "change_operation")},
       route=("intelligence",)),
    _D("navy", "navy", (AI, STEER, COMMAND), {
        AI: "the game's AI runs the fleets",
        STEER: "you weigh where and how the navy fights; the AI assigns the fleets",
        COMMAND: "as steer, and you order your own task forces yourself (fleet_order: mission, "
                 "sea regions, engagement, repair, home base, moves), posted as the navy "
                 "screen's own commands (DLL); the game's AI still runs the fleets you leave to "
                 "it, and an order it undoes is given again a few times, then reported"},
       {STEER: ("steer_navy", "naval_blockade", "naval_invasion_priority",
                "naval_mission_priority", "invasion_sea_control", "coast_defense", "navy_reflex",
                "set_region_order"),
        COMMAND: ("fleet_order",)},
       route=("navy",)),
    _D("air", "air force", (AI, STEER, COMMAND), {
        AI: "the game's AI runs the air wings",
        STEER: "you weigh air missions by region",
        COMMAND: "as steer, and you order your own air wings yourself (wing_order: mission, "
                 "region, rebase, day or night, aggressiveness, split, disband), posted as the "
                 "air screen's own commands (DLL); the game's AI still runs the wings you leave "
                 "to it, and an order it undoes is given again a few times, then reported"},
       {STEER: ("air_mission", "set_region_order"), COMMAND: ("wing_order",)},
       route=("air",)),
    _D("raids", "raids and nuclear strikes", (AI, STEER, COMMAND), {
        AI: "the game's AI plans, launches and cancels raids, nuclear strikes too",
        STEER: "you weigh the AI's raids by target country (raid_priority); it plans and "
               "launches them",
        COMMAND: "as steer, and you plan, launch and cancel raids and nuclear strikes yourself "
                 "(plan_raid, launch_raid, cancel_raid; set_raid_risk and "
                 "set_raid_auto_launch on a planned raid), posted as the raids screen's own "
                 "commands (DLL) at the screen's costs; the AI's raid planner still runs beside "
                 "you"},
       {STEER: ("raid_priority",), COMMAND: ("plan_raid", "launch_raid", "cancel_raid",
                                             "set_raid_risk", "set_raid_auto_launch")},
       route=("raids",)),
    _D("fronts", "battle plans and front allocation", (AI, STEER), {
        AI: "the game's AI draws the plans and moves the armies",
        STEER: "you say what each front is for (front_intent, set_front_order, set_ai_posture); "
               "the AI allocates and moves the divisions"},
       {STEER: ("set_front_order", "set_ai_posture", "front_intent")}, patch=("ability",)),
    _D("micro", "unit micro", (AI, COMMAND), {
        AI: "no unit order is given: the AI moves every division",
        COMMAND: "a front intent that moves or pulls back divisions also orders them, one by one, "
                 "through the command DLL, with the front steering beside it"},
       route=("fronts",)),
    _D("timing", "game speed and pauses", (AI, STEER, COMMAND), {
        AI: "you have no clock tool; the harness holds the clock while you decide, or the person "
            "owns it",
        STEER: "you may read the clock and set the game's speed, not pause it (game_clock, through "
               "the command DLL; only when the harness owns the clock)",
        COMMAND: "you may pause the game or set its speed (game_clock, through the command DLL; "
                 "only when the harness owns the clock and the pause setting allows it)"},
       {STEER: ("game_clock",)}),
)}

#: Tools (not order kinds) that belong to a domain.
TOOLS: dict[str, str] = {"front_intent": "fronts", "game_clock": "timing"}

#: set_region_order's air orders (``clear`` is either domain's; the rest are the navy's).
_REGION_AIR = {"air_superiority"}


def _preset(default: str, **levels: str) -> dict[str, str]:
    out = {name: default if default in d.levels else d.levels[0] for name, d in DOMAINS.items()}
    out.update(levels)
    return out


PRESETS: dict[str, dict[str, str]] = {
    # only the country's general path is the LLM's
    "advisor": _preset(AI, strategy=STEER),
    # the path and the fronts
    "general": _preset(AI, strategy=STEER, fronts=STEER),
    # what play-ai did before profiles: the five desk kinds decided, every order tool offered,
    # no command route, no unit orders, the clock tool where the harness owns the clock
    "standard": {**_preset(STEER), "focus": DECIDE, "events": DECIDE, "diplomacy": DECIDE,
                 "production": DECIDE, "projects": DECIDE, "politics": DECIDE,
                 "construction": DECIDE, "templates": DECIDE, "doctrines": DECIDE, "micro": AI,
                 "timing": COMMAND},
    # every domain at the most it can take, unit micro included
    "commander": {name: d.levels[-1] for name, d in DOMAINS.items()},
}
#: the preset a spec of pairs alone applies over (``--control focus=steer``), and the default's
#: own preset (#814)
DEFAULT_PRESET = "commander"
#: what play-ai runs with no --control, --control-file or $HOI4_CONTROL: the LLM keeps every
#: domain, but the game's AI moves single divisions (micro=ai). ``--control commander`` still
#: gives the LLM unit micro; a saved session's recorded profile names its own micro level.
DEFAULT_SPEC = "commander,micro=ai"
#: what --decide / --command-route alone apply over (play-ai before profiles)
LEGACY_PRESET = "standard"

#: --decide kinds (decisions.KINDS) -> domain
DECIDE_KINDS = {"focus": "focus", "events": "events", "diplomacy": "diplomacy",
                "production": "production", "prototypes": "projects"}
#: --command-route words -> (domain, option): "unproven", "unpaired" or None
ROUTE_WORDS: dict[str, tuple[str, str | None]] = {
    "production": ("production", None),
    "production-unproven": ("production", "unproven"),
    "events": ("events", None), "events-unproven": ("events", "unproven"),
    "diplomacy": ("diplomacy", None), "diplomacy-unproven": ("diplomacy", "unproven"),
    "fronts": ("micro", None), "fronts-unpaired": ("micro", "unpaired"),
    "fronts-nohold": ("micro", "nohold"),
    "fronts-conc": ("micro", "conc"),
    "focus": ("focus", None), "focus-unproven": ("focus", "unproven"),
    "doctrines": ("doctrines", None), "doctrines-unproven": ("doctrines", "unproven"),
    "projects": ("projects", None), "projects-unproven": ("projects", "unproven"),
    "raids": ("raids", None), "raids-unproven": ("raids", "unproven"),
    "research": ("research", None), "research-unproven": ("research", "unproven"),
    "intelligence": ("intelligence", None),
    "intelligence-unproven": ("intelligence", None),
    "air": ("air", None), "air-unproven": ("air", "unproven"),
    "navy": ("navy", None), "navy-unproven": ("navy", "unproven"),
    "templates": ("templates", None), "templates-unproven": ("templates", "unproven"),
    "trade": ("trade", None), "trade-unproven": ("trade", "unproven"),
}
#: Domains whose command route posts a layout only read from the executable until it is
#: confirmed live: ``unproven=<domain>`` lets it post as read (the rehearsal's switch).
UNPROVEN = ("production", "events", "focus", "doctrines", "templates", "trade")
#: Domains that have left UNPROVEN: ``unproven=<domain>`` in an older spec is still taken (it
#: changes nothing their confirmed layouts need, and posts the layouts still static as read).
#: raids: launch and the raid AI hold passed live (#1218). air and navy: P1b, P10R3 and P10R4,
#: per layout (#1235). diplomacy, projects, research: what passed live is confirmed, each order
#: on its own (tests/test_1020_live_evidence.py).
PROVEN = ("raids", "air", "navy", "diplomacy", "projects", "research")
#: Domains that were UNPROVEN until a rig run confirmed them: ``unproven=<domain>`` in a profile
#: written before that is read and changes nothing.
CONFIRMED = ("intelligence",)
#: Domains the command DLL's AI filter can keep from the game's AI (#1275, ``aifilter=``).
AI_FILTER_DOMAINS = ("air", "navy")
#: ``aifilter=off`` (#1459): the words that turn the filter off where it is on by itself
AI_FILTER_OFF = ("off", "none", "no", "false", "0")


def default_filter(preset: str, levels: Mapping[str, str]) -> frozenset:
    """The domains the filter holds when ``aifilter=`` names nothing (#1459): in the commander
    preset, each of air and navy that is at command. There the LLM gives the wings and fleets
    their orders, and in the full game of 2027-01-01 the game's AI, left free, undid 796 of
    them. Every other preset: none, as before."""
    if preset != "commander":
        return frozenset()
    return frozenset(d for d in AI_FILTER_DOMAINS if levels.get(d) == COMMAND)

_LEVEL_WORDS = {"llm": DECIDE, "model": DECIDE, "game": AI, "game_ai": AI, "game-ai": AI,
                "dll": COMMAND}
_DOMAIN_WORDS = {"grand_strategy": "strategy", "goals": "strategy", "focuses": "focus",
                 "event": "events", "diplo": "diplomacy", "laws": "politics",
                 "tech": "research", "doctrine": "doctrines", "industry": "production",
                 "building": "construction", "division_templates": "templates",
                 "prototypes": "projects", "special_projects": "projects",
                 "spies": "intelligence", "battle_plans": "fronts", "front": "fronts",
                 "units": "micro", "unit_micro": "micro", "clock": "timing", "speed": "timing",
                 "raid": "raids", "nukes": "raids", "nuclear": "raids", "resources": "trade",
                 "trades": "trade"}


def _domain(word) -> str:
    w = str(word).strip().lower().replace("-", "_")
    w = _DOMAIN_WORDS.get(w, w)
    if w not in DOMAINS:
        raise ControlError(f"unknown domain {word!r}; the domains are {', '.join(DOMAINS)}")
    return w


def _level(domain: str, word) -> str:
    w = str(word).strip().lower()
    w = _LEVEL_WORDS.get(w, w)
    if w not in LEVELS:
        raise ControlError(f"{domain}={word!r}: the levels are {', '.join(LEVELS)}")
    return w


@dataclass(frozen=True)
class Profile:
    levels: Mapping[str, str]
    #: the preset the profile started from
    preset: str = DEFAULT_PRESET
    #: domains whose command route posts a layout read from the executable, not yet confirmed
    unproven: frozenset = frozenset()
    #: unit orders posted without the front steering beside them (the pairing check's control arm)
    unpaired: bool = False
    #: --command-route words with no route (kept so the start log says so)
    unknown_routes: tuple[str, ...] = ()
    #: unit orders posted once, with no hold pass after them (#798: the benchmark's arm that
    #: tells a tug of war with the game's AI from orders that hurt by themselves)
    nohold: bool = False
    #: who may pause the game (pausing.py, #854): auto, off, urgent, own, all or slow
    pause: str = "auto"
    #: the hold pass keeps force in the destination's sector (within tactical.SECTOR_STEPS
    #: provinces), not on the state itself (#923: the benchmark's micro_conc arm)
    conc: bool = False
    #: #1275: the domains (air, navy) whose fleets and wings the LLM ordered are kept from the
    #: game's AI by the command DLL's filter. #1459: unless aifilter= names some, or says off,
    #: they are :func:`default_filter`'s (air and navy at command in the commander preset)
    aifilter: frozenset = frozenset()
    #: whether the harness slows an unattended game its LLM countries cannot follow (pacer.py,
    #: #1567): auto or off
    pace: str = "auto"

    def level(self, domain: str) -> str:
        return self.levels[domain]

    def owns(self, domain: str) -> bool:
        return self.levels[domain] != AI

    # --- what the LLM is offered -------------------------------------------------------------

    def offered_kinds(self) -> set[str]:
        out: set[str] = set()
        for name, d in DOMAINS.items():
            out |= d.offered(self.levels[name])
        return out

    @staticmethod
    def kind_domains(kind: str, args: Mapping | None = None) -> list[str]:
        """The domains an order kind (or tool) belongs to: one, except set_region_order whose
        ``order`` is ``clear`` or missing (navy or air)."""
        if kind == "set_region_order":
            order = str((args or {}).get("order") or "")
            if order in _REGION_AIR:
                return ["air"]
            return ["navy"] if order and order != "clear" else ["navy", "air"]
        return [name for name, d in DOMAINS.items() if any(kind in ks for ks in d.kinds.values())]

    def refusal(self, kind: str, args: Mapping | None = None) -> str | None:
        """Why the LLM may not give this order (None: it may). A kind no domain lists is not
        this module's to refuse."""
        domains = self.kind_domains(kind, args)
        if not domains:
            return None
        if any(kind in DOMAINS[n].offered(self.levels[n]) for n in domains):
            return None
        name = domains[0]
        level = self.levels[name]
        if level == AI:
            return (f"{DOMAINS[name].title} is the game's AI's in this game's control profile "
                    f"({name}=ai): you give no orders there")
        need = min((lv for lv, ks in DOMAINS[name].kinds.items() if kind in ks), key=LEVELS.index)
        return (f"{kind} needs {name}={need} and this game's control profile has {name}={level} "
                f"({DOMAINS[name].does[level]})")

    def tool_offered(self, tool: str) -> bool:
        domain = TOOLS.get(tool)
        return domain is None or tool in DOMAINS[domain].offered(self.levels[domain])

    # --- what the harness runs ---------------------------------------------------------------

    def decide(self) -> dict[str, str]:
        """The decision desk's settings (decisions.parse's shape): llm at decide or command."""
        from . import decisions

        return {kind: (decisions.LLM if self.levels[DECIDE_KINDS[kind]] in (DECIDE, COMMAND)
                       else decisions.GAME_AI) for kind in decisions.KINDS}

    def route_words(self) -> list[str]:
        """The --command-route words this profile asks for (cli._command_routes, _front_command)."""
        words = []
        for name, d in DOMAINS.items():
            if self.levels[name] != COMMAND:
                continue
            for word in d.route:
                if name == "micro" and self.unpaired:
                    word = "fronts-unpaired"
                elif name == "micro" and self.nohold:
                    word = "fronts-nohold"
                elif name == "micro" and self.conc:
                    word = "fronts-conc"
                elif name in self.unproven:
                    word = f"{word}-unproven"
                words.append(word)
        return words

    def patch_kinds(self) -> tuple[str, ...]:
        """steer_patch kinds to write copies for: none of a domain at ``ai``."""
        from . import steer_patch

        wanted = {k for name, d in DOMAINS.items() if self.levels[name] != AI for k in d.patch}
        return tuple(k for k in steer_patch.KINDS if k in wanted)

    def plan_copies(self) -> bool:
        """steer_patch's strategy plan copies (the historical focus lists switched off while the
        LLM holds its pick): only the focus pick (``decide``) ever sets that hold."""
        return self.levels["focus"] in (DECIDE, COMMAND)

    # --- words -------------------------------------------------------------------------------

    def text(self) -> str:
        """The canonical spec, every domain then the options; :func:`parse` reads it back."""
        parts = [f"{self.preset}"] + [f"{n}={self.levels[n]}" for n in DOMAINS]
        parts += [f"unproven={d}" for d in sorted(self.unproven)]
        if self.unpaired:
            parts.append("unpaired=micro")
        if self.nohold:
            parts.append("nohold=micro")
        if self.conc:
            parts.append("conc=micro")
        if self.pause != "auto":
            parts.append(f"pause={self.pause}")
        if self.pace != "auto":
            parts.append(f"pace={self.pace}")
        if self.aifilter != default_filter(self.preset, self.levels):
            # only what differs from the preset's own is written, so parse() reads it back
            parts += [f"aifilter={d}" for d in sorted(self.aifilter)] or ["aifilter=off"]
        return ",".join(parts)

    def table(self) -> list[tuple[str, str, str]]:
        return [(n, self.levels[n], DOMAINS[n].does[self.levels[n]]) for n in DOMAINS]

    def route_gap(self, domain: str, dll: bool | None) -> str:
        """Why a domain at ``command`` does not go through the command DLL in this game ('' when
        it does, or when ``dll`` is None: not known). #892: the routes fall back to the mod route
        by themselves, and the prompt must say so."""
        if dll is None or self.levels[domain] != COMMAND:
            return ""
        if not dll:
            return "no command DLL is loaded in this game"
        from . import postable

        # #1248: from the layouts' status and unproven=, as the route itself decides
        if postable.domain_posts(domain, domain in self.unproven) is False:
            return postable.GAP
        return ""

    def _does(self, name: str, dll: bool | None) -> str:
        d, level = DOMAINS[name], self.levels[name]
        gap = self.route_gap(name, dll)
        if not gap:
            return d.does[level]
        if DECIDE in d.levels:
            return f"{d.does[DECIDE]} (by the mod's route: {gap})"
        if name == "timing":
            return f"you have no clock tool in this game ({gap})"
        if name == "micro":
            return (f"no unit order is given ({gap}): the AI moves every division; your front "
                    "intents still steer the fronts")
        if STEER in d.levels:
            return f"{d.does[STEER]} (its commands are not posted: {gap})"
        return f"{d.does[d.levels[0]]} ({gap})"

    def prompt_text(self, base_ai: str | None = None, dll: bool | None = None) -> str:
        """The system prompt's block: what the LLM owns, what the game's AI owns. ``dll``: whether
        the command DLL is in this session (None: not known, every level as written)."""
        who = base_ai or "the game's AI"
        mine = [n for n in DOMAINS if self.owns(n)]
        theirs = [n for n in DOMAINS if not self.owns(n) and n != "timing"]
        lines = [f"Who runs what (the {self.preset} control profile). Underneath you, {who} runs "
                 "the country; you take over from it only where this says so:"]
        lines += [f"- {DOMAINS[n].title} ({n}={self.levels[n]}): {self._does(n, dll)}"
                  for n in mine]
        if theirs:
            names = ", ".join(DOMAINS[n].title for n in theirs)
            lines.append(f"{who[0].upper()}{who[1:]} alone runs: {names}. You give no orders "
                         "there and have no tools for them; an order there is refused. You may "
                         "talk about them, but do not promise what only the AI decides.")
        if not self.owns("timing"):
            lines.append("The game clock is not yours: the harness holds it while you decide, or "
                         "the person runs it.")
        return "\n".join(lines)


def _check(levels: Mapping[str, str]) -> None:
    for name, d in DOMAINS.items():
        level = levels[name]
        if level not in d.levels:
            raise ControlError(f"{name}={level}: {d.title} can be {', '.join(d.levels)}, not "
                               f"{level} (docs/control-levels.md)")
    if levels["micro"] == COMMAND and levels["fronts"] == AI:
        raise ControlError("micro=command needs fronts=steer: unit orders come from front intents, "
                           "and with fronts=ai there are none")


def _pairs(spec: str) -> tuple[str | None, list[tuple[str, str]]]:
    """``(preset, [(key, value), ...])`` from ``"general,micro=command"`` or ``"focus=steer"``."""
    preset = None
    pairs: list[tuple[str, str]] = []
    for part in re.split(r"[,\s;]+", spec.strip()):
        if not part:
            continue
        key, sep, value = part.partition("=")
        if not sep:
            if preset is not None or pairs:
                raise ControlError(f"{part!r}: a preset name goes first, and once")
            if key.lower() not in PRESETS:
                raise ControlError(f"unknown preset {key!r}; the presets are {', '.join(PRESETS)}")
            preset = key.lower()
            continue
        pairs.append((key, value))
    return preset, pairs


def build(preset: str | None = None, pairs: Iterable[tuple[str, str]] = (),
          unproven: Iterable[str] = (), unpaired: bool = False,
          unknown_routes: Iterable[str] = (), nohold: bool = False, pause: str = "auto",
          conc: bool = False, aifilter: Iterable[str] = (), pace: str = "auto") -> Profile:
    """A profile: the preset's levels, then each ``(domain, level)`` pair (``unproven=<domain>``,
    ``unpaired=micro``, ``nohold=micro``, ``conc=micro``, ``pause=<mode>``, ``pace=<mode>`` and
    ``aifilter=<air|navy|off>`` are the options). With no ``aifilter`` named the filter is
    :func:`default_filter`'s; a domain named holds that one only; ``off`` holds none."""
    from . import pacer, pausing

    name = (preset or DEFAULT_PRESET).lower()
    if name not in PRESETS:
        raise ControlError(f"unknown preset {preset!r}; the presets are {', '.join(PRESETS)}")
    levels = dict(PRESETS[name])
    unproven_set = {_domain(u) for u in unproven}
    filter_words = [str(u).strip().lower() for u in aifilter]
    for key, value in pairs:
        k = str(key).strip().lower()
        if k == "unproven":
            unproven_set.add(_domain(value))
        elif k == "aifilter":
            filter_words.append(str(value).strip().lower())
        elif k == "unpaired":
            unpaired = True
        elif k == "nohold":
            nohold = True
        elif k == "conc":
            conc = True
        elif k == "pause":
            try:
                pause = pausing.word(value)
            except ValueError as exc:
                raise ControlError(str(exc)) from None
        elif k == "pace":
            pace = value
        else:
            domain = _domain(key)
            levels[domain] = _level(domain, value)
    _check(levels)
    unproven_set -= set(CONFIRMED)
    bad = unproven_set - set(UNPROVEN) - set(PROVEN)
    if bad:
        raise ControlError(f"unproven= takes {', '.join(UNPROVEN)}, not {', '.join(sorted(bad))}")
    try:
        pause, pace = pausing.word(pause), pacer.word(pace)
    except ValueError as exc:
        raise ControlError(str(exc)) from None
    off = [w for w in filter_words if w in AI_FILTER_OFF]
    if off and len(off) != len(filter_words):
        raise ControlError("aifilter=off goes alone: it holds no domain, so none is named with it")
    filter_set = set() if off else {_domain(w) for w in filter_words}
    if filter_set - set(AI_FILTER_DOMAINS):
        raise ControlError(f"aifilter= takes {', '.join(AI_FILTER_DOMAINS)} or off, not "
                           f"{', '.join(sorted(filter_set - set(AI_FILTER_DOMAINS)))}")
    if not filter_words:
        filter_set = set(default_filter(name, levels))
    if nohold and conc:
        raise ControlError("nohold=micro and conc=micro both change the hold pass: name one")
    return Profile(levels, name, frozenset(unproven_set), bool(unpaired), tuple(unknown_routes),
                   bool(nohold), pause, bool(conc), frozenset(filter_set), pace)


def parse(spec: str | Mapping | None) -> Profile:
    """A profile from ``"commander"``, ``"general,micro=command"``, ``"focus=steer"`` (over
    ``commander``), a mapping (:func:`from_mapping`) or None (:data:`DEFAULT_SPEC`)."""
    if spec is None or spec == "":
        return build(*_pairs(DEFAULT_SPEC))
    if isinstance(spec, Mapping):
        return from_mapping(spec)
    preset, pairs = _pairs(str(spec))
    return build(preset, pairs)


def from_mapping(data: Mapping) -> Profile:
    """``{"preset": "general", "levels": {"micro": "command"}, "unproven": ["events"],
    "unpaired": false}``; domain keys may also sit at the top level."""
    if not isinstance(data, Mapping):
        raise ControlError("a control profile file holds a JSON object")
    levels = data.get("levels") or {}
    if not isinstance(levels, Mapping):
        raise ControlError("levels: an object of domain -> level")
    pairs = list(levels.items())
    pairs += [(k, v) for k, v in data.items()
              if k not in ("preset", "levels", "unproven", "unpaired", "nohold", "conc", "comment",
                           "pause", "pace", "aifilter")]
    unproven = data.get("unproven") or []
    if isinstance(unproven, str):
        unproven = [unproven]
    return build(data.get("preset"), pairs, unproven, bool(data.get("unpaired")),
                 nohold=bool(data.get("nohold")), pause=data.get("pause") or "auto",
                 conc=bool(data.get("conc")), aifilter=_filter_words(data),
                 pace=data.get("pace") or "auto")


def _words(value) -> list[str]:
    return [value] if isinstance(value, str) else list(value or [])


def _filter_words(data: Mapping) -> list[str]:
    """``aifilter`` of a control file: a domain or a list of them, ``"off"``, or ``false`` or an
    empty list for off. A file that does not name it (or has null) leaves the preset's own."""
    value = data.get("aifilter")
    if value is None:
        return []
    if value is False or (not isinstance(value, str) and not list(value)):
        return ["off"]
    return _words(value)


def load_file(path: str | Path) -> Profile:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ControlError(f"{path}: cannot be read ({exc})") from exc
    except ValueError as exc:
        raise ControlError(f"{path}: not JSON ({exc})") from exc
    return from_mapping(data)


def _decide_named(spec) -> set[str]:
    """The --decide kinds a spec names (``all`` names every one): only those change a level."""
    from . import decisions

    named: set[str] = set()
    items = (spec.items() if isinstance(spec, Mapping)
             else (p.partition("=")[::2] for p in re.split(r"[,\s]+", str(spec)) if p))
    for kind, _who in items:
        k = decisions._KIND_WORDS.get(str(kind).strip().lower())
        if k == "all":
            named |= set(decisions.KINDS)
        elif k:
            named.add(k)
    return named


def resolve(control: str | None = None, control_file: str | Path | None = None,
            decide: str | Mapping | None = None, command_route: str | None = None,
            environ: Mapping[str, str] | None = None) -> Profile:
    """The one profile, from every way of saying it, in this order:

    1. ``--control-file`` (JSON), then ``--control`` over it (``HOI4_CONTROL`` when neither is
       given): a preset name first sets every level again; pairs change one domain each;
    2. ``--decide`` (``HOI4_DECISIONS`` when neither a profile nor --decide is given): a kind it
       names is ``decide`` for llm and ``steer`` for game_ai;
    3. ``--command-route``: each word is ``command`` for its domain (``fronts`` raises
       ``fronts`` to ``steer`` when it was ``ai``, as unit orders come from front intents).

    ControlError names the word or the level that cannot be honoured."""
    from . import decisions

    environ = os.environ if environ is None else environ
    base = load_file(control_file) if control_file else None
    spec = control if control is not None else (None if control_file else environ.get(ENV))
    if spec:
        preset, pairs = _pairs(str(spec))
        if base is not None and preset is None:
            preset, pairs = base.preset, [*base.levels.items(), *pairs]
        profile = build(preset, pairs, base.unproven if base else (),
                        base.unpaired if base else False, nohold=base.nohold if base else False,
                        pause=base.pause if base else "auto", conc=base.conc if base else False,
                        aifilter=_carried_filter(base, pairs), pace=base.pace if base else "auto")
    elif base is not None:
        profile = base
    elif decide or command_route or environ.get(decisions.ENV):
        # the old --decide / --command-route flags describe play-ai before profiles: they apply
        # over ``standard``, as they always did, not over the commander default (#814)
        profile = build(LEGACY_PRESET)
    else:
        profile = build(*_pairs(DEFAULT_SPEC))
    levels = dict(profile.levels)
    if decide is None and not (control_file or spec):
        decide = environ.get(decisions.ENV)
    if decide:
        try:
            settings = decisions.parse(decide)
        except decisions.DecisionError as exc:
            raise ControlError(f"--decide: {exc}") from exc
        for kind in _decide_named(decide):
            # llm raises a domain to decide (a command domain stays command), game_ai lowers it
            # to steer (an ai domain stays ai): the profile's own --decide text reads back to it
            domain = DECIDE_KINDS[kind]
            rank = LEVELS.index(levels[domain])
            if settings[kind] == decisions.LLM:
                levels[domain] = LEVELS[max(rank, LEVELS.index(DECIDE))]
            else:
                levels[domain] = LEVELS[min(rank, LEVELS.index(STEER))]
    unproven, unpaired, unknown = set(profile.unproven), profile.unpaired, []
    nohold, conc = profile.nohold, profile.conc
    for word in (w.strip().lower() for w in (command_route or "").split(",")):
        if not word:
            continue
        if word not in ROUTE_WORDS:
            unknown.append(word)
            continue
        domain, option = ROUTE_WORDS[word]
        levels[domain] = COMMAND
        if domain == "micro" and levels["fronts"] == AI:
            levels["fronts"] = STEER
        if option == "unproven":
            unproven.add(domain)
        elif option == "unpaired":
            unpaired = True
        elif option == "nohold":
            nohold = True
        elif option == "conc":
            conc = True
    _check(levels)
    # #1466: the filter's domains were left out here, so aifilter= never reached a session. What
    # was named stands; what was not follows the levels as they are now (#1459)
    named = profile.aifilter != default_filter(profile.preset, profile.levels)
    aifilter = profile.aifilter if named else default_filter(profile.preset, levels)
    return Profile(levels, profile.preset, frozenset(unproven), unpaired, tuple(unknown), nohold,
                   profile.pause, conc, frozenset(aifilter), profile.pace)


def _carried_filter(base: Profile | None, pairs) -> list[str]:
    """The control file's own filter words under a spec laid over it: none when the spec names
    ``aifilter`` itself, or when the file left the preset's own."""
    if base is None or any(str(k).strip().lower() == "aifilter" for k, _v in pairs):
        return []
    if base.aifilter == default_filter(base.preset, base.levels):
        return []
    return sorted(base.aifilter) or ["off"]


def save(run_dir: Path, profile: Profile) -> Path:
    """``<run>/control.json``, in the shape :func:`load_file` reads."""
    path = Path(run_dir) / FILE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"preset": profile.preset, "levels": dict(profile.levels),
                                "unproven": sorted(profile.unproven),
                                "unpaired": profile.unpaired, "nohold": profile.nohold,
                                "conc": profile.conc, "pause": profile.pause,
                                "pace": profile.pace,
                                # #1466: an empty list reads back as off, not as the preset's own
                                "aifilter": sorted(profile.aifilter)}, indent=1),
                    encoding="utf-8")
    return path


def describe(profile: Profile) -> list[str]:
    """The start log's lines: the preset, then one line per domain."""
    changed = dict(profile.levels) != PRESETS[profile.preset]
    out = [f"control profile: {profile.preset}{' with overrides' if changed else ''}"]
    width = max(len(n) for n in DOMAINS)
    out += [f"  {n.ljust(width)}  {lv.ljust(7)}  {does}" for n, lv, does in profile.table()]
    out += [f"  --command-route: {w} has no command route; it stays on the mod route"
            for w in profile.unknown_routes]
    from . import pacer, pausing

    out += ["  " + line for line in pausing.describe(profile.pause, profile.levels["timing"])]
    out.append("  " + pacer.describe(profile.pace))
    return out
