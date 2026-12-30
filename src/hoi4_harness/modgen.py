"""Generate the mod's per-target directive plumbing (#7).

``set_ai_directive`` names a country, but an ``ai_strategy`` block names its
target as a literal (``id = "GER"``): Paradox script has no variable-driven
``id`` that is known to work in this scope. The hand-written blocks therefore
hardcoded example targets, and "protect Finland" biased the AI toward whatever
tag the file happened to contain -- the hybrid layer existing without working.

So the certain-but-verbose route: one ``ai_strategy`` block per (directive,
target), each gated on its own country flag, generated from a template. Raising
a directive is two stable clicks rather than one decision per pair:

1. ``Target: POL`` -- a decision that makes POL the selected target;
2. ``Directive: protect`` -- a decision that raises ``protect`` against
   whichever target is selected, by setting ``llmb_protect_POL``.

That keeps the decision list at (targets + directives) entries instead of their
product, and keeps the harness side untouched: ``set_ai_directive`` in the
catalog does not know any of this exists.

Theater postures (#9) ride the same plumbing. A theater is the country a front
faces, and ``front_unit_request`` accepts a literal ``tag`` (vanilla's CHI.txt
writes ``tag = KHM``), so each (posture, tag) gets a block gated on
``llmb_posture_<posture>_<TAG>``. The selected target is reused: ``Target: GER``
then ``Theater posture: offensive``. Balanced is the absence of both flags.

The committed files carry the countries a 1936 campaign most plausibly names
(DEFAULT_TAGS); a test fails when they drift from what this module would write.
The installed copy is written for every country tag of the playset at install
(``write_playset_tags``, #703): a released or formed nation, any other vanilla
tag and every tag of a total conversion gets its blocks and a mailbox slot.
``hoi4-harness mod-directives --tags ...`` still writes a chosen list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from . import bundle
from .actions.catalog import AI_DIRECTIVES
from .adapters.logtail import SCHEMA_VERSION
from .cadence import DAILY_HOURS, SUBDAILY_HOURS, SUPPORTED_HOURS

if TYPE_CHECKING:
    from .identifiers import IdentifierIndex

#: The countries a directive can name: the ones a 1936 campaign most plausibly names
#: first, then the rest of the world, so a world-conquest run can target anyone.
DEFAULT_TAGS = (
    "GER", "ENG", "FRA", "ITA", "SOV", "USA", "JAP", "CHI", "PRC", "MAN",
    "POL", "CZE", "AUS", "HUN", "ROM", "YUG", "GRE", "BUL", "ALB", "TUR",
    "SPR", "POR", "BEL", "HOL", "LUX", "DEN", "NOR", "SWE", "FIN", "EST",
    "LAT", "LIT", "SWI", "IRE", "CAN", "AST", "NZL", "SAF", "RAJ", "SIA",
    "PHI", "MEX", "BRA", "ARG", "PER", "IRQ", "SAU", "EGY", "ETH",
    # The rest of the 1936 world: every other tag that owns a state in the base game's
    # history/states at the 1936 start (a conquest campaign names any of them).
    "AFA", "AFG", "BHU", "BOL", "BRM", "CHL", "COL", "COS", "CUB", "DOM", "ECU", "ELS",
    "GUA", "GXC", "HAI", "HON", "ICE", "INS", "JOR", "KUW", "LEB", "LIB", "MAL", "MEN",
    "MON", "NEP", "NIC", "OMA", "PAL", "PAN", "PAR", "PRU", "SHX", "SIK", "SLO", "SYR",
    "TAN", "TIB", "URG", "VEN", "XSM", "YEM", "YUN",
    # Civil-war breakaways get dynamic tags (late.py): a directive at one needs its blocks too
    # (live 2026-11-22: "no directive plumbing for D03" while D03 attacked the Republic).
    *(f"D{n:02d}" for n in range(1, 21)),
)

#: Directive -> the ai_strategy entries it raises, as (type, value).
#: VERIFY against common/ai_strategy in your install: an unrecognised type is
#: ignored silently, so a wrong name here is a directive that does nothing --
#: which the brief's directive-effect line (#11) is there to reveal.
STRATEGIES: dict[str, tuple[tuple[str, int], ...]] = {
    "invade": (("conquer", 150), ("invade", 150)),
    "protect": (("protect", 150),),
    "contain": (("contain", 150),),
    "befriend": (("befriend", 150),),
    "antagonize": (("antagonize", 150),),
    "ignore": (("ignore", 150),),
    # Diplomacy the AI carries out itself, with its own acceptance and timing (the effects for
    # these would force the other side's answer, or skip the justification time).
    "prepare_war": (("prepare_for_war", 150),),
    "declare_war": (("declare_war", 150),),
    # The veto: vanilla keeps its AI out of a war the same way (GER.txt: declare_war HOL -2000,
    # BUL.txt: declare_war SOV -2000). Live 11-29 the AI declared war on the USSR in 1939-09
    # while at war with Poland and Britain, and the model had no way to say no.
    "avoid_war": (("declare_war", -2000), ("prepare_for_war", -2000)),
    "volunteers": (("send_volunteers_desire", 200),),
    "lend_lease": (("send_lend_lease_desire", 200),),
    "ally": (("alliance", 150),),
    # Intelligence against one country: operative_mission / operative_operation take the target
    # as mission_target / operation_target (ai_strategy/_documentation.md). A "kind:name" type
    # is written by _strategy_body.
    "spy_on": (("operative_mission:build_intel_network", 800),),
    "sabotage": (("operative_operation:operation_targeted_sabotage_industry", 800),),
    "steal_tech": (("operative_operation:operation_steal_tech_civilian", 800),),
    # diplo_action_desire / diplo_action_acceptance targets as vanilla common/ai_strategy uses
    # them (GER.txt, ENG.txt...): id = the other country, target = the diplomatic action. No
    # non-aggression-pact id exists in the game's files, so there is no directive for one.
    "ask_military_access": (("diplo_action_desire:military_access", 300),),
    "ask_docking_rights": (("diplo_action_desire:docking_rights", 300),),
    "ask_air_base_access": (("diplo_action_desire:air_base_access", 300),),
    "offer_docking_rights": (("diplo_action_desire:offer_docking_rights", 300),),
    "offer_air_base_access": (("diplo_action_desire:offer_air_base_access", 300),),
    "ask_market_access": (("diplo_action_desire:market_access_rights", 300),),
    "call_to_arms": (("diplo_action_desire:call_allies", 300),),
    "join_their_war": (("diplo_action_desire:join_allies", 300),),
    "accept_requests": tuple((f"diplo_action_acceptance:{a}", 300) for a in (
        "military_access", "docking_rights", "air_base_access", "call_allies")),
    "refuse_requests": tuple((f"diplo_action_acceptance:{a}", -1000) for a in (
        "military_access", "docking_rights", "air_base_access", "call_allies")),
    # Held (#394): written only while config.SURRENDER_SWITCH is on (catalog.SURRENDER_DIRECTIVES
    # joins AI_DIRECTIVES). UNPROVEN: no vanilla file uses target = peace_proposal; the name is the
    # loc key's (DIPLOMACY_PEACE_PROPOSAL_*). +/-100, not 1000: the acceptance value is shown to
    # the other side on the tooltip (DR_STRATEGY_ACCEPTANCE / _RELUCTANCE), and a +/-1000 term
    # would tell the person the answer before the AI's own reasons (the DIPLOMACY_ACCEPT_
    # CONDITIONAL_SURRENDER_* terms of 00_defines.lua run -20 to +20 per unit) are read. Starting
    # values, to calibrate (docs/peace-surrender-live-tests.md, test C).
    "offer_conditional_surrender": (("diplo_action_desire:peace_proposal", 100),),
    "accept_surrender": (("diplo_action_acceptance:peace_proposal", 100),),
    "refuse_surrender": (("diplo_action_acceptance:peace_proposal", -100),),
}
#: Directives without the Expert AI boost: a +/-10000 term would decide the answer outright and
#: show it on the tooltip.
NO_STRONG = frozenset({"offer_conditional_surrender", "accept_surrender", "refuse_surrender"})

#: The extra weight each directive gets while the global flag ``llmb_strong_directives`` is
#: set (``effect <TAG> llm_bridge_strong_directives``, sent by the harness when the base AI is
#: Expert AI: docs/expert-ai.md). Expert AI's own country plans weigh 500 to 5000 for the same
#: types (``antagonize POL 5000`` in its GER_EAI.txt), so a 150 directive would be noise next to
#: them. The strong block adds to the normal one; it does not replace it. A starting point,
#: not a measured value: unverified against the live game.
STRONG_BOOST = 10000
STRONG_FLAG = "llmb_strong_directives"
#: The same for a theater posture's front_unit_request.
STRONG_POSTURE_BOOST = 1000

#: Event codes the generated effects emit; mirrored in adapters/logtail.py.
EVENT_TARGET_SELECTED = 13
EVENT_DIRECTIVE_RAISED = 14
EVENT_THEATER_POSTURE = 15
#: The telemetry cadence was set (cadence.py); detail is the hours between two ticks.
EVENT_TELEMETRY_CADENCE = 20
#: The game fires an event delayed by ``hours = N`` one hour early. Live on 1.20 (2026-11-29,
#: Sweden 1936) the 12-hour chain printed at 01:00, 12:00, 23:00, 10:00 and 21:00: every 11
#: hours. The chain asks for one hour more, so the period is the one the cadence names.
EVENT_HOUR_EARLY = 1

#: Theater posture -> the front_unit_request value it raises against the tag.
#: Mirrors the global posture blocks in llm_bridge_directives.txt, which use 50
#: and 100 and are additive with these. "balanced" sets neither flag.
THEATER_POSTURES: dict[str, int] = {"defensive": 50, "offensive": 100}
THEATER_POSTURE_CHOICES = (*THEATER_POSTURES, "balanced")

HEADER = (
    "# GENERATED by `hoi4-harness mod-directives` from src/hoi4_harness/modgen.py.\n"
    "# Do not edit by hand: change the generator and regenerate.\n"
)


@dataclass(frozen=True)
class GeneratedFile:
    path: str          # relative to the mod root (mod/llm_bridge)
    text: str
    bom: bool = False  # HOI4 reads localisation only as UTF-8 with a BOM


def generate(tags: tuple[str, ...] | list[str] = DEFAULT_TAGS,
             mod_root: Path | None = None) -> list[GeneratedFile]:
    """The playset-independent generated files. ``mod_root``: the mod whose domain files say
    which hourly hooks exist (``defined_hooks``; default the repo's mod)."""
    from . import front_orders, reflex_conditions, steering

    tags = tuple(dict.fromkeys(tag.strip().upper() for tag in tags if tag.strip()))
    for tag in tags:
        if not (len(tag) == 3 and tag.isalnum()):
            raise ValueError(f"{tag!r} is not a country tag (three letters or digits)")
    missing = set(AI_DIRECTIVES) - set(STRATEGIES)
    if missing:
        raise ValueError(f"no ai_strategy mapping for directive(s): {', '.join(sorted(missing))}")
    return [
        GeneratedFile("common/ai_strategy/llm_bridge_targets.txt", _strategies(tags)),
        GeneratedFile("common/scripted_effects/llm_bridge_targets.txt", _effects(tags)),
        GeneratedFile("common/decisions/llm_bridge_target_decisions.txt", _decisions(tags)),
        GeneratedFile("common/scripted_effects/llm_bridge_cadence.txt", _cadence_effects()),
        GeneratedFile(front_orders.FILE, front_orders.strategies()),
        GeneratedFile(steering.FILE, steering.strategies()),
        GeneratedFile("events/llm_bridge_cadence_events.txt", _cadence_events()),
        GeneratedFile(HOURLY_PATH, _hourly_effects(defined_hooks(mod_root))),
        GeneratedFile(HOUR_EVENTS_PATH, _hour_events()),
        GeneratedFile(MAILBOX_PATH, _mailbox()),
        GeneratedFile(reflex_conditions.SCRIPTED_TRIGGERS_PATH,
                      reflex_conditions.scripted_triggers_text(HEADER)),
        # The empty inbox: the game must know both events at load. The harness rewrites the
        # INSTALLED copies while it runs (inbox.py); this repo copy stays empty.
        *(GeneratedFile(rel, text) for rel, text in _empty_inbox().items()),
        GeneratedFile(
            "localisation/english/llm_bridge_targets_l_english.yml", _localisation(tags), bom=True
        ),
    ]


def write(mod_dir: Path, tags=DEFAULT_TAGS) -> list[Path]:
    written = []
    for item in generate(tags, mod_root=mod_dir if (Path(mod_dir) / "common").is_dir() else None):
        target = mod_dir / item.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(item.text, encoding="utf-8-sig" if item.bom else "utf-8", newline="\n")
        written.append(target)
    return written


def drift(mod_dir: Path, tags=DEFAULT_TAGS) -> list[str]:
    """Generated files whose committed copy differs from what would be written."""
    stale = []
    for item in generate(tags, mod_root=mod_dir if (Path(mod_dir) / "common").is_dir() else None):
        target = mod_dir / item.path
        # Bytes, not text: utf-8-sig reads a file with or without its BOM, and
        # the game ignores localisation that has lost it.
        wanted = item.text.encode("utf-8-sig" if item.bom else "utf-8")
        current = target.read_bytes().replace(b"\r\n", b"\n") if target.exists() else None
        if current != wanted:
            stale.append(item.path)
    return stale


# --- the four files ----------------------------------------------------------


def _strategies(tags: tuple[str, ...]) -> str:
    out = [
        HEADER,
        "# One block per (directive, target), each gated on its own flag. The",
        "# harness-side vocabulary is set_ai_directive {directive, target}.",
        "",
    ]
    for posture, value in THEATER_POSTURES.items():
        for tag in tags:
            flag = f"llmb_posture_{posture}_{tag}"
            out += [
                f"{flag} = {{",
                f"	enable = {{ has_country_flag = {flag} }}",
                f"	abort = {{ NOT = {{ has_country_flag = {flag} }} }}",
                f"	ai_strategy = {{ type = front_unit_request tag = {tag} value = {value} }}",
                "}",
                "",
                *_strong_block(flag, [f"type = front_unit_request tag = {tag} "
                                      f"value = {STRONG_POSTURE_BOOST}"]),
            ]
    for directive in AI_DIRECTIVES:
        for tag in tags:
            flag = f"llmb_{directive}_{tag}"
            out.append(f"{flag} = {{")
            out.append(f"\tenable = {{ has_country_flag = {flag} }}")
            out.append(f"\tabort = {{ NOT = {{ has_country_flag = {flag} }} }}")
            for kind, value in STRATEGIES[directive]:
                out.append(f"\tai_strategy = {{ {_strategy_body(kind, tag, value)} }}")
            out.append("}")
            out.append("")
            if directive in NO_STRONG:
                continue
            # The boost follows the directive's sign: a veto gets stronger, never flipped.
            out += _strong_block(flag, [_strategy_body(kind, tag,
                                                       STRONG_BOOST if value > 0 else -STRONG_BOOST)
                                        for kind, value in STRATEGIES[directive]])
    return "\n".join(out)


def _strategy_body(kind: str, tag: str, value: int) -> str:
    """The inside of one ``ai_strategy`` block for ``kind`` against ``tag``."""
    if kind.startswith("operative_mission:"):
        return (f"type = operative_mission mission = {kind.split(':', 1)[1]} value = {value} "
                f"mission_target = {tag}")
    if kind.startswith("operative_operation:"):
        return (f"type = operative_operation operation = {kind.split(':', 1)[1]} value = {value} "
                f"operation_target = {tag}")
    if kind.startswith(("diplo_action_desire:", "diplo_action_acceptance:")):
        kind, action = kind.split(":", 1)
        return f'type = {kind} id = "{tag}" target = {action} value = {value}'
    return f'type = {kind} id = "{tag}" value = {value}'


def _strong_block(flag: str, strategies: list[str]) -> list[str]:
    """The boost a directive gets while ``llmb_strong_directives`` is set (Expert AI as the base
    AI): on only while both the directive's own flag and the global flag are set. The abort is
    an OR of two NOTs because ``NOT = { a b }`` is a NOR in this script language."""
    return [
        f"{flag}_strong = {{",
        f"\tenable = {{ has_country_flag = {flag} has_global_flag = {STRONG_FLAG} }}",
        f"\tabort = {{ OR = {{ NOT = {{ has_country_flag = {flag} }} "
        f"NOT = {{ has_global_flag = {STRONG_FLAG} }} }} }}",
        *(f"\tai_strategy = {{ {s} }}" for s in strategies),
        "}",
        "",
    ]


def _effects(tags: tuple[str, ...]) -> str:
    out = [HEADER, "llm_bridge_clear_target = {"]
    out += [f"\tclr_country_flag = llmb_target_{tag}" for tag in tags]
    out += ["}", ""]
    for tag in tags:
        out += [
            f"llm_bridge_select_{tag} = {{",
            "\tllm_bridge_clear_target = yes",
            f"\tset_country_flag = llmb_target_{tag}",
            # A literal log line, like the raise effects below: llmb_event_detail
            # is never set here, so llm_bridge_emit_event printed detail=0.
            f'\tlog = "LLMB|v{SCHEMA_VERSION}|evt|tag=[ROOT.GetTag]|kind={EVENT_TARGET_SELECTED}'
            f'|detail={tag}"',
            "}",
            "",
        ]
    for directive in AI_DIRECTIVES:
        out.append(f"llm_bridge_raise_{directive} = {{")
        for tag in tags:
            # Each branch logs its own literal line, so the directive and its
            # target reach the harness without a variable that has to expand:
            # the log reader rebuilds the standing directives from these, which
            # is what lets set_ai_directive be verified rather than assumed.
            out.append(
                f"\tif = {{ limit = {{ has_country_flag = llmb_target_{tag} }} "
                f"set_country_flag = llmb_{directive}_{tag} "
                f'log = "LLMB|v{SCHEMA_VERSION}|evt|tag=[ROOT.GetTag]|kind={EVENT_DIRECTIVE_RAISED}'
                f'|detail={directive} {tag}" }}'
            )
        out += ["}", ""]
    out.append("llm_bridge_clear_theater_postures = {")
    for posture in THEATER_POSTURES:
        out += [f"\tclr_country_flag = llmb_posture_{posture}_{tag}" for tag in tags]
    out += ["}", ""]
    for posture in THEATER_POSTURE_CHOICES:
        out.append(f"llm_bridge_raise_theater_{posture} = {{")
        for tag in tags:
            # Clear this tag's two flags, then set the one asked for. One literal
            # log line per branch, as for directives, so the log reader learns
            # "<posture> <TAG>" without a variable that has to expand.
            sets = [f"clr_country_flag = llmb_posture_{p}_{tag}" for p in THEATER_POSTURES]
            if posture in THEATER_POSTURES:
                sets.append(f"set_country_flag = llmb_posture_{posture}_{tag}")
            out.append(
                f"\tif = {{ limit = {{ has_country_flag = llmb_target_{tag} }} "
                + " ".join(sets)
                + f' log = "LLMB|v{SCHEMA_VERSION}|evt|tag=[ROOT.GetTag]|kind={EVENT_THEATER_POSTURE}'
                f'|detail={posture} {tag}" }}'
            )
        out += ["}", ""]
    out.append("llm_bridge_clear_target_directives = {")
    for directive in AI_DIRECTIVES:
        out += [f"\tclr_country_flag = llmb_{directive}_{tag}" for tag in tags]
    out += ["\tllm_bridge_clear_theater_postures = yes", "\tllm_bridge_clear_target = yes", "}", ""]
    return "\n".join(out)


def _decision(name: str, effect: str) -> list[str]:
    return [
        f"\t{name} = {{",
        "\t\ticon = generic_political_actions",
        "\t\tcost = 0",
        "\t\tfire_only_once = no",
        "\t\tdays_re_enable = 0",
        "\t\tavailable = { always = yes }",
        "\t\tcomplete_effect = {",
        f"\t\t\t{effect} = yes",
        "\t\t}",
        "\t\tai_will_do = { factor = 0 }",
        "\t}",
        "",
    ]


def _decisions(tags: tuple[str, ...]) -> str:
    out = [
        HEADER,
        "# Pick a target, then a directive or theater posture: targets + choices rather",
        "# than their product. Instant, free and idempotent, like the rest of the",
        "# bridge's decisions, so a mis-click costs nothing.",
        "",
        "llm_bridge_target_category = {",
        "",
    ]
    for tag in tags:
        out += _decision(f"llmb_target_{tag}", f"llm_bridge_select_{tag}")
    for directive in AI_DIRECTIVES:
        out += _decision(f"llmb_directive_{directive}", f"llm_bridge_raise_{directive}")
    for posture in THEATER_POSTURE_CHOICES:
        out += _decision(f"llmb_theater_{posture}", f"llm_bridge_raise_theater_{posture}")
    out.append("}")
    out.append("")
    return "\n".join(out)


def _localisation(tags: tuple[str, ...]) -> str:
    lines = [
        "l_english:",
        ' llm_bridge_target_category:0 "LLM Bridge: targets"',
        ' llm_bridge_target_category_desc:0 "Choose a country, then a directive to raise against it."',
    ]
    for tag in tags:
        lines.append(f' llmb_target_{tag}:0 "Target: {tag}"')
        lines.append(f' llmb_target_{tag}_desc:0 "Make {tag} the target of the next directive."')
    for directive in AI_DIRECTIVES:
        lines.append(f' llmb_directive_{directive}:0 "Directive: {directive}"')
        lines.append(
            f' llmb_directive_{directive}_desc:0 "Tell the AI to {directive} the selected target."'
        )
    for posture in THEATER_POSTURE_CHOICES:
        lines.append(f' llmb_theater_{posture}:0 "Theater posture: {posture}"')
        lines.append(
            f' llmb_theater_{posture}_desc:0 "Hold the {posture} posture on fronts against '
            'the selected target."'
        )
    return "\n".join(lines) + "\n"


# --- the telemetry cadence (cadence.py) ----------------------------------------


def _cadence_effects() -> str:
    """The telemetry tick and the effects that set how often it runs.

    ``llm_bridge_daily_tick`` is what ``on_daily`` calls for the player: once a day it either
    prints (the default, and every N days when slower) or leaves the printing to the event
    chain (below 24 hours) and only checks that the chain is alive. The chain is one hidden
    event per supported hour count, because ``hours`` in ``country_event`` is a literal (no
    vanilla file passes a variable, and the documentation shows no variable form). Per value N
    the country keeps ``llmb_tick_inflight_N``, the number of events of that chain waiting to
    fire, and the rules that make it idempotent are these three:

    * a chain is started only while ``inflight_N < 1``, so setting the same cadence twice, or
      A -> B -> A before A's event has fired, never leaves two events of one chain waiting;
    * an event that fires re-schedules itself only while ``llmb_tick_hours`` still equals its N,
      so changing the cadence ends the old chain at its next firing with nothing to cancel;
    * ``inflight`` and ``llmb_tick_hours`` are country variables, so both survive a save and
      load with the scheduled event itself.

    The daily tick restarts a chain whose event was lost (a country that stopped existing): every
    firing sets ``llmb_tick_alive`` and the tick clears it, so a day without a firing, which a
    live chain never has, resets the stuck counter and starts the chain again. That takes one
    to two days after the loss.
    """
    gate = "llm_bridge_is_harness = yes"
    out = [
        HEADER,
        "# Telemetry cadence. llmb_tick_hours: 0 or 24 = once a day (the default), 1..12 = the",
        "# event chain, a multiple of 24 = every N days. Set with `effect <TAG> llm_bridge_",
        "# telemetry_every_<H>h` (hoi4-harness: --telemetry-hours). See docs/mod-bridge.md.",
        "",
        "# One tick: the state line (with its army, war and probe lines) and the front picture.",
        "llm_bridge_emit_tick = {",
        "\tllm_bridge_emit_state = yes",
        "\tllm_bridge_emit_front = yes",
        "\t# Province control of contested front states (llm_bridge_pc.txt, generate_pc).",
        "\tllm_bridge_emit_pc = yes",
        "}",
        "",
        "# on_daily, in the player's scope. The three limits are mutually exclusive.",
        "llm_bridge_daily_tick = {",
        "\tif = {",
        "\t\tlimit = { check_variable = { llmb_tick_hours > 24 } }",
        "\t\tsubtract_from_variable = { llmb_tick_left = 1 }",
        "\t\tif = {",
        "\t\t\tlimit = { check_variable = { llmb_tick_left < 1 } }",
        "\t\t\tset_variable = { llmb_tick_left = llmb_tick_days }",
        "\t\t\tllm_bridge_emit_tick = yes",
        "\t\t}",
        "\t}",
        "\tif = {",
        f"\t\tlimit = {{ check_variable = {{ llmb_tick_hours > 0 }} "
        f"check_variable = {{ llmb_tick_hours < {DAILY_HOURS} }} }}",
        "\t\t# The event chain prints. Every firing sets llmb_tick_alive; a day with none means",
        "\t\t# the event was lost (the country stopped existing), so forget the stuck counter and",
        "\t\t# start the chain again. A live chain fires at least twice a day: never doubled.",
        "\t\tif = {",
        "\t\t\tlimit = { check_variable = { llmb_tick_alive < 1 } }",
    ]
    for hours in SUBDAILY_HOURS:
        out += [
            "\t\t\tif = {",
            f"\t\t\t\tlimit = {{ check_variable = {{ llmb_tick_hours = {hours} }} }}",
            f"\t\t\t\tset_variable = {{ llmb_tick_inflight_{hours} = 0 }}",
            f"\t\t\t\tllm_bridge_tick_schedule_{hours} = yes",
            "\t\t\t}",
        ]
    out += [
        "\t\t}",
        "\t\tset_variable = { llmb_tick_alive = 0 }",
        "\t}",
        "\tif = {",
        f"\t\tlimit = {{ OR = {{ check_variable = {{ llmb_tick_hours < 1 }} "
        f"check_variable = {{ llmb_tick_hours = {DAILY_HOURS} }} }} }}",
        "\t\tllm_bridge_emit_tick = yes",
        "\t}",
        "}",
        "",
    ]
    for hours in SUBDAILY_HOURS:
        out += [
            f"llm_bridge_tick_schedule_{hours} = {{",
            f"\tadd_to_variable = {{ llmb_tick_inflight_{hours} = 1 }}",
            f"\tcountry_event = {{ id = llmb_tick.{hours} hours = {hours + EVENT_HOUR_EARLY} }}",
            "}",
            "",
            f"llm_bridge_tick_fire_{hours} = {{",
            f"\tsubtract_from_variable = {{ llmb_tick_inflight_{hours} = 1 }}",
            "\tif = {",
            f"\t\tlimit = {{ check_variable = {{ llmb_tick_hours = {hours} }} }}",
            "\t\tset_variable = { llmb_tick_alive = 1 }",
            f"\t\tif = {{ limit = {{ {gate} }} llm_bridge_emit_tick = yes }}",
            f"\t\tllm_bridge_tick_schedule_{hours} = yes",
            "\t}",
            "}",
            "",
        ]
    for hours in SUPPORTED_HOURS:
        out.append(f"llm_bridge_telemetry_every_{hours}h = {{")
        out.append(f"\tset_variable = {{ llmb_tick_hours = {hours} }}")
        if hours in SUBDAILY_HOURS:
            out += [
                "\tif = {",
                f"\t\tlimit = {{ check_variable = {{ llmb_tick_inflight_{hours} < 1 }} }}",
                f"\t\tllm_bridge_tick_schedule_{hours} = yes",
                "\t}",
                "\tset_variable = { llmb_tick_alive = 1 }",
            ]
        else:
            out += [
                f"\tset_variable = {{ llmb_tick_days = {max(hours // 24, 1)} }}",
                "\tset_variable = { llmb_tick_left = 1 }",
            ]
        out += [
            f"\tset_variable = {{ llmb_event_kind = {EVENT_TELEMETRY_CADENCE} }}",
            f"\tset_variable = {{ llmb_event_detail = {hours} }}",
            "\tllm_bridge_emit_event = yes",
            "\tset_variable = { llmb_event_detail = 0 }",
            "}",
            "",
        ]
    return "\n".join(out)


def _empty_inbox() -> dict[str, str]:
    from .inbox import render

    return render([])


def _cadence_events() -> str:
    out = [
        HEADER,
        "# The hidden events of the sub-daily telemetry chain: one per supported hour count,",
        "# because the delay of country_event is a literal. See llm_bridge_cadence.txt.",
        "",
        "add_namespace = llmb_tick",
        "",
    ]
    for hours in SUBDAILY_HOURS:
        out += [
            "country_event = {",
            f"\tid = llmb_tick.{hours}",
            "\thidden = yes",
            "\tis_triggered_only = yes",
            f"\timmediate = {{ llm_bridge_tick_fire_{hours} = yes }}",
            "}",
            "",
        ]
    return "\n".join(out)


# --- the focus / research probe (#2) -----------------------------------------

PROBE_PATH = "common/scripted_effects/llm_bridge_probe.txt"
_ID = re.compile(r"^[A-Za-z0-9_.\-]+$")


def generate_probe(index: IdentifierIndex) -> GeneratedFile:
    """The daily probe that says which focus and which technologies are running.

    1.19.5.0 has no variable or loc object for the current focus, and no
    on_action for a finished one, but it does have triggers that take an id:
    ``focus_progress``, ``has_completed_focus``, ``has_focus_tree`` and
    ``is_researching_technology``. So the mod asks, once a day, about every id
    the install defines and logs the ones that answer yes; the log reader turns
    a focus or technology that stops answering into the completion event.

    Focuses are gated on the country's focus tree so only its own are tested;
    shared focuses are gated on any tree that pulls them in. Output is sorted,
    so it is deterministic for a given playset.
    """
    def ok(ident: str) -> bool:
        return bool(_ID.match(ident))

    def focus_block(ident: str, indent: str) -> str:
        return (f"{indent}if = {{ limit = {{ focus_progress = {{ focus = {ident} progress > 0 }} "
                f"NOT = {{ has_completed_focus = {ident} }} }} "
                f'log = "LLMB|v{SCHEMA_VERSION}|focus|tag=[THIS.GetTag]|id={ident}" }}')

    out = [
        HEADER.replace("hoi4-harness mod-directives", "hoi4-harness mod-probe"),
        "# Daily probe: one `focus` line for the focus being worked on, one `bop` line",
        "# per active balance of power bar and one `research` line per technology",
        "# being researched. Called from",
        "# llm_bridge_emit_state, right after the state line.",
        "",
        "llm_bridge_emit_probe = {",
    ]
    trees = sorted((t for t in index.trees if t.id and ok(t.id)), key=lambda t: t.id)
    for tree in trees:
        ids = sorted(f for f in tree.focuses if ok(f))
        if not ids:
            continue
        out.append(f"\tif = {{ limit = {{ has_focus_tree = {tree.id} }}")
        out += [focus_block(f, "\t\t") for f in ids]
        out.append("\t}")
    shared_users = sorted(t.id for t in trees if t.shared)
    shared = sorted(f for f in index.shared_focuses if ok(f))
    if shared and shared_users:
        users = " ".join(f"has_focus_tree = {t}" for t in shared_users)
        out.append(f"\tif = {{ limit = {{ OR = {{ {users} }} }}")
        out += [focus_block(f, "\t\t") for f in shared]
        out.append("\t}")
    # Balance of power (#135): the active bar's value and weekly change, x100 like stab/ws.
    # power_balance_value and power_balance_weekly are country-scope dynamic variables in
    # 1.20's dynamic_variables_documentation.md. UNVERIFIED in the live game.
    try:
        bars = sorted(b for b in index.mod_context().balances() if ok(b))
    except Exception:  # noqa: BLE001 - a playset without readable bop files has no bars
        bars = []
    for bar in bars:
        out.append(
            f"	if = {{ limit = {{ has_power_balance = {{ id = {bar} }} }} "
            "set_variable = { llmb_bop = power_balance_value } "
            "multiply_variable = { llmb_bop = 100 } "
            "set_variable = { llmb_bop_w = power_balance_weekly } "
            "multiply_variable = { llmb_bop_w = 100 } "
            f'log = "LLMB|v{SCHEMA_VERSION}|bop|tag=[THIS.GetTag]|id={bar}|value=[?llmb_bop]'
            f'|weekly=[?llmb_bop_w]" }}'
        )
    # Civil-war breakaways (late.py): every dynamic country with the country it broke away from.
    from .late import probe_lines

    out += probe_lines(index.tags, SCHEMA_VERSION)
    for tech in sorted(t for t in index.technologies if ok(t)):
        out.append(
            f"\tif = {{ limit = {{ is_researching_technology = {tech} }} "
            f'log = "LLMB|v{SCHEMA_VERSION}|research|tag=[THIS.GetTag]|id={tech}" }}'
        )
    out += ["}", ""]
    return GeneratedFile(PROBE_PATH, "\n".join(out))


def generate_research(index: IdentifierIndex) -> GeneratedFile:
    """The research_tech blocks (steering.research_strategies), one per technology."""
    from . import steering

    return GeneratedFile(steering.RESEARCH_FILE, steering.research_strategies(index.technologies))


def generate_regions(index: IdentifierIndex) -> GeneratedFile:
    """The navy and air steers (steering.region_strategies): per strategic region and country."""
    from . import steering

    every, sea = steering.regions(index.playset)
    return GeneratedFile(steering.REGIONS_FILE,
                         steering.region_strategies(every, sea,
                                                    steering.steer_tags(index),
                                                    index.equipment_archetypes()))


def generate_reserves(index: IdentifierIndex) -> GeneratedFile:
    """The reserve blocks (front_orders.reserves), one per state of the playset."""
    from . import front_orders

    ids = [s for s in index.states if str(s).isdigit()]
    return GeneratedFile(front_orders.RESERVES_FILE, front_orders.reserves(ids))


def generate_demand(index: IdentifierIndex) -> GeneratedFile:
    """The theatre demand blocks (front_orders.demand, #825), one per state of the playset."""
    from . import front_orders

    ids = [s for s in index.states if str(s).isdigit()]
    return GeneratedFile(front_orders.DEMAND_FILE, front_orders.demand(ids))


def write_probe(mod_dir: Path, index: IdentifierIndex) -> Path:
    """The playset-specific files: the focus/research/bop probe and the reserve blocks."""
    from . import regions

    target = mod_dir / PROBE_PATH
    region_file = GeneratedFile(regions.FILE, regions.strategies(regions.read_regions(index.playset)))
    try:
        pc_file = [generate_pc(index)]
    except Exception:  # noqa: BLE001 - a playset without readable history/states keeps the stub
        pc_file = []
    from . import focus_external

    b33 = GeneratedFile(focus_external.FILE, focus_external.generate(index, SCHEMA_VERSION))
    for item in (generate_probe(index), b33, generate_reserves(index), generate_demand(index),
                 generate_research(index),
                 generate_regions(index), region_file, *pc_file):
        out = mod_dir / item.path
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(item.text, encoding="utf-8", newline="\n")
    if index.tags:
        write_playset_tags(mod_dir, index.tags)      # the slot table and directive targets (#703)
    else:
        use_playset_tags(None)
    from . import playset_static

    # the diplomacy, raid, politics, faction, navy/air and party-watch files: the playset's tags,
    # ideologies, regions and faction goals, not vanilla's (#1099)
    playset_static.write(mod_dir, index)
    return target


# --- the hourly chain (reflex layer) and the live mailbox (Track 5) ------------------------------
#
# Every token below is in the 1.20 install's documentation/ (a test greps every keyword of the
# generated files against it, tests/test_mod_docs.py):
#   country_event                   effects_documentation.md:2944
#   set_variable / add_to_variable  effects_documentation.md:7890 / :2344
#   subtract_from_variable          effects_documentation.md:8215
#   multiply_variable               effects_documentation.md:5029
#   modulo_variable                 effects_documentation.md:5000
#   log                             effects_documentation.md:4803
#   if                              effects_documentation.md:4678
#   check_variable                  triggers_documentation.md:2136 (var against number or var)
#   has_variable                    triggers_documentation.md:5042
#   tag                             triggers_documentation.md:7727
#   on_startup / on_daily           common/on_actions/_documentation.md:8 / :9

#: The domains whose reflex effect the hourly chain calls when the owning track's file defines
#: it (llm_bridge_<x>_hourly): Track 8 front, Track 9a navy and air, Track 9b spy and dlc.
HOURLY_HOOKS = ("front", "navy", "air", "spy", "dlc")
HOURLY_PATH = "common/scripted_effects/llm_bridge_hourly.txt"
HOURLY_PLAN_PATH = "common/scripted_effects/llm_bridge_hourly_plan.txt"
HOUR_EVENTS_PATH = "events/llm_bridge_hour_events.txt"
MAILBOX_PATH = "common/scripted_effects/llm_bridge_mailbox.txt"
#: ``llmb_r1`` / ``llmb_r2``: the scripted effects that set ``llmb_mb_ok`` to 1 / 2 (mb_ops leaves).
OK_SET_EFFECT = "llmb_r"
MAILBOX_CONFIG_PATH = "common/scripted_effects/llm_bridge_mb_config.txt"
MAILBOX_DISPATCH_TAGS_PATH = "common/scripted_effects/llm_bridge_mb_dispatch_tags.txt"
PC_PATH = "common/scripted_effects/llm_bridge_pc.txt"
REPO_MOD = bundle.root() / "mod" / "llm_bridge"

#: The mailbox registers, in register order: r0 is the beacon. Each is a country variable the
#: mod creates at startup and never clears, so its cell stays where it is (memchannel.py).
MB_REGISTERS = ("llmb_mb_beacon", "llmb_mb_op", *(f"llmb_mb_a{i}" for i in range(8)),
                "llmb_mb_seq", "llmb_mb_ack", "llmb_mb_spare")
#: Discovery values: register i of slot s at step k holds DISC_BASE + DISC_SLOT*s + DISC_STRIDE*i + k,
#: k = 0..DISC_STRIDE-1 (unique per register and step). The beacon holds BEACON_BASE +
#: BEACON_SLOT*s + (hour counter mod BEACON_SLOT) in both modes. All stay under the 2,147,483
#: a 32-bit x1000 fixed-point variable can hold.
DISC_BASE = 200_000
DISC_SLOT = 1_000
DISC_STRIDE = 13
BEACON_BASE = 1_000_000
BEACON_SLOT = 1_000
#: Written by the helper into the beacon: "search again" (the mod restarts discovery).
MB_REDISCOVER = 7
#: Written by the helper into the spare register during discovery: "found them, run".
MB_DONE = 9
#: Discovery gives up (goes to run mode, logs timeout=1) after this many hours.
MB_DISC_MAX_HOURS = 24 * 30
#: The committed slot table: slot = position + 1; 0 = not in the table. An install writes the
#: playset's table (``slot_tags``), which keeps these first, so their slots never move.
MB_SLOT_TAGS = DEFAULT_TAGS
#: The most slots a table holds: a discovery value (DISC_BASE + DISC_SLOT*slot + up to
#: DISC_STRIDE*13) must stay below BEACON_BASE, or a register could read as a beacon.
MB_MAX_SLOTS = (BEACON_BASE - DISC_BASE) // DISC_SLOT - 1
#: The installed slot effect (the playset's table) and the table as the harness reads it back.
MAILBOX_SLOTS_PATH = "common/scripted_effects/llm_bridge_mb_slots.txt"
SLOTS_FILE = "llmb_mb_slots.json"
_TAG_RE = re.compile(r"[A-Z0-9]{3}")
#: The slot table this process uses: the committed one until ``use_slot_tags`` (an install, or a
#: session reading the installed mod's SLOTS_FILE) sets the playset's.
_SLOT_TABLE: list[tuple[str, ...]] = [MB_SLOT_TAGS]


def _playset_extra(tags) -> list[str]:
    """The playset's valid country tags that DEFAULT_TAGS does not hold, sorted."""
    have = {str(t).strip().upper() for t in (tags or ())}
    return sorted(t for t in have if _TAG_RE.fullmatch(t) and t not in DEFAULT_TAGS)


def slot_tags(tags) -> tuple[str, ...]:
    """The mailbox slot table for a playset's country tags (#703): DEFAULT_TAGS in their committed
    positions, then every other tag of the playset, sorted, up to MB_MAX_SLOTS."""
    return (*MB_SLOT_TAGS, *_playset_extra(tags))[:MB_MAX_SLOTS]


def target_tags(tags) -> tuple[str, ...]:
    """The countries a directive, a posture or a live op can name in this playset (#703), in the
    order of the live table ``ai.targets``: DEFAULT_TAGS the playset has, sorted (the rows an
    install had before #703, so a row never moves), then every other tag of the playset, sorted.
    No tags known: DEFAULT_TAGS, sorted."""
    have = {str(t).strip().upper() for t in (tags or ())}
    if not have:
        return tuple(sorted(DEFAULT_TAGS))
    return (*sorted(t for t in DEFAULT_TAGS if t in have), *_playset_extra(have))


def use_slot_tags(tags) -> None:
    """Make ``tags`` (a whole table, as ``slot_tags`` builds it) the table ``mb_slot`` reads."""
    _SLOT_TABLE[0] = tuple(str(t).upper() for t in tags)


#: The playset's country tags this process uses for the per-target static files (#1099): None
#: until an install or a session's installed mod names them, and DEFAULT_TAGS stand.
_PLAYSET_TAGS: list[frozenset[str] | None] = [None]


def use_playset_tags(tags) -> None:
    """Make ``tags`` (the playset's country tags, or None for vanilla's) the set
    :func:`default_tags` keeps DEFAULT_TAGS to."""
    _PLAYSET_TAGS[0] = None if tags is None else frozenset(str(t).upper() for t in tags)


def default_tags(tags=None) -> tuple[str, ...]:
    """DEFAULT_TAGS, kept to the countries the playset defines (#1099): ``tags`` when given, else
    the set :func:`use_playset_tags` made this process's. A conversion mod has no YUG or RAJ, and
    a file naming one is a script error there. No playset known: DEFAULT_TAGS unchanged."""
    have = _PLAYSET_TAGS[0] if tags is None else frozenset(str(t).upper() for t in tags)
    if not have:
        return DEFAULT_TAGS
    return tuple(t for t in DEFAULT_TAGS if t in have)


def slot_table() -> tuple[str, ...]:
    return _SLOT_TABLE[0]


def load_slot_tags(mod_dir: Path) -> bool:
    """Use the slot table an install wrote into ``mod_dir`` (SLOTS_FILE); False when none is
    there (the committed table stays)."""
    import json

    try:
        data = json.loads((Path(mod_dir) / SLOTS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    tags = data.get("slots") if isinstance(data, dict) else None
    if not isinstance(tags, list) or not tags:
        return False
    use_slot_tags(tags)
    targets = data.get("targets")
    # the playset's tags, as the install wrote its files (#1099); an install from before #1099
    # wrote vanilla's files, so a table left by another playset must not stay
    use_playset_tags(targets if isinstance(targets, list) and targets else None)
    return True


def mb_slot(tag: str) -> int:
    tag = tag.upper()
    table = _SLOT_TABLE[0]
    return table.index(tag) + 1 if tag in table else 0


def mailbox_slots(tags=MB_SLOT_TAGS, present=None) -> str:
    """``llm_bridge_mb_slot``: sets ``llmb_mb_slot`` to the country's slot (position in ``tags``
    + 1, 0 when absent). The repo ships it for MB_SLOT_TAGS; ``write_playset_tags`` writes the
    playset's at install. Run once per harness country at startup, so its length costs nothing
    an hour."""
    out = [
        HEADER,
        "# Which slot this country's mailbox values use (memchannel.py): its position in the",
        "# install's slot table (modgen.slot_tags, written for the playset's country tags), +1.",
        "llm_bridge_mb_slot = {",
        "\tset_variable = { llmb_mb_slot = 0 }",
    ]
    have = None if not present else {str(t).upper() for t in present}
    first = True
    for i, tag in enumerate(tags):
        if have is not None and tag not in have:
            continue        # a slot the playset has no country for keeps its number unused (#1099)
        word = "if" if first else "else_if"
        first = False
        out.append(f"\t{word} = {{ limit = {{ tag = {tag} }} set_variable = {{ llmb_mb_slot = {i + 1} }} }}")
    return "\n".join(out + ["}", ""])


def write_playset_tags(mod_dir: Path, tags) -> list[Path]:
    """Write the playset's slot table and directive targets into the installed mod (#703): the
    slot effect and SLOTS_FILE (slot_tags), and the four directive files (target_tags). The
    committed copies are DEFAULT_TAGS' (``drift``); this runs on the installed copy only. Makes
    the table this process's too."""
    import json

    mod_dir = Path(mod_dir)
    slots = slot_tags(tags)
    targets = target_tags(tags)
    files = [GeneratedFile(MAILBOX_SLOTS_PATH, mailbox_slots(slots, tags)),
             GeneratedFile(SLOTS_FILE, json.dumps({"slots": list(slots), "targets": list(targets)},
                                                  indent=0) + "\n"),
             GeneratedFile("common/ai_strategy/llm_bridge_targets.txt", _strategies(targets)),
             GeneratedFile("common/scripted_effects/llm_bridge_targets.txt", _effects(targets)),
             GeneratedFile("common/decisions/llm_bridge_target_decisions.txt", _decisions(targets)),
             GeneratedFile("localisation/english/llm_bridge_targets_l_english.yml",
                           _localisation(targets), bom=True)]
    written = []
    for item in files:
        target = mod_dir / item.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(item.text, encoding="utf-8-sig" if item.bom else "utf-8", newline="\n")
        written.append(target)
    use_tags_of(tags)
    return written


def use_tags_of(tags) -> None:
    """Make the slot table and the directive targets of a playset with the country tags ``tags``
    this process's, as :func:`write_playset_tags` does, without writing a file."""
    use_slot_tags(slot_tags(tags))
    use_playset_tags(target_tags(tags))


def defined_hooks(mod_root: Path | None = None) -> tuple[str, ...]:
    """The HOURLY_HOOKS whose ``llm_bridge_<x>_hourly`` some scripted effect file defines.

    The hourly chain calls only those, so a track that has not landed yet costs nothing and the
    game never logs an unknown effect. When a track adds its file the committed hourly file
    drifts (``drift``) and is regenerated."""
    root = Path(mod_root) if mod_root is not None else REPO_MOD
    folder = root / "common" / "scripted_effects"
    found = set()
    if folder.is_dir():
        wanted = {f"llm_bridge_{h}_hourly": h for h in HOURLY_HOOKS}
        names = "|".join(HOURLY_HOOKS)
        pattern = re.compile(rf"(?m)^(llm_bridge_(?:{names})_hourly)\s*=\s*\{{")
        for path in sorted(folder.glob("*.txt")):
            if path.name == Path(HOURLY_PATH).name:
                continue
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            found.update(wanted[m.group(1)] for m in pattern.finditer(text))
    return tuple(h for h in HOURLY_HOOKS if h in found)


def _hourly_effects(hooks: tuple[str, ...]) -> str:
    """The 1-hour chain every harness country runs, whatever the telemetry cadence.

    Same shape as the telemetry chain (``_cadence_effects``): an inflight counter keeps one event
    waiting per country, the daily watchdog restarts a chain whose event was lost, and the delay
    asks for one hour more than wanted because the game fires a delayed event an hour early
    (EVENT_HOUR_EARLY, live 2026-11-29)."""
    out = [
        HEADER,
        "# The hourly chain (reflex layer). Each hour, in every harness country's scope:",
        "#   llm_bridge_hourly_plan   the baked plan's rules (Track 3 overwrites the empty stub)",
        "#   llm_bridge_mb_tick       the live mailbox (memchannel.py)",
        "#   llm_bridge_<x>_hourly    each domain's reflexes, called only when a file defines it",
        f"# Domain hooks found when this was generated: {', '.join(hooks) or 'none'}.",
        "",
        "llm_bridge_hour_tick = {",
        "\tllm_bridge_hourly_plan = yes",
        "\tllm_bridge_mb_tick = yes",
        *(f"\tllm_bridge_{h}_hourly = yes" for h in hooks),
        "}",
        "",
        "llm_bridge_hour_schedule = {",
        "\tadd_to_variable = { llmb_hour_inflight = 1 }",
        f"\tcountry_event = {{ id = llmb_hour.1 hours = {1 + EVENT_HOUR_EARLY} }}",
        "}",
        "",
        "# on_startup (new game and every load) and the daily watchdog: start the chain unless one",
        "# event is already waiting (a loaded save keeps its scheduled event and the counter).",
        "llm_bridge_hour_start = {",
        "\tif = {",
        "\t\tlimit = { check_variable = { llmb_hour_inflight < 1 } }",
        "\t\tllm_bridge_hour_schedule = yes",
        "\t}",
        "\tset_variable = { llmb_hour_alive = 1 }",
        "}",
        "",
        "# The hidden event llmb_hour.1 runs this. The chain stops by itself when the country is",
        "# no longer a harness country (the watchdog starts it again when it is).",
        "llm_bridge_hour_fire = {",
        "\tsubtract_from_variable = { llmb_hour_inflight = 1 }",
        "\tif = {",
        "\t\tlimit = { llm_bridge_is_harness = yes }",
        "\t\tset_variable = { llmb_hour_alive = 1 }",
        "\t\tllm_bridge_hour_tick = yes",
        "\t\tllm_bridge_hour_schedule = yes",
        "\t}",
        "}",
        "",
        "# on_daily, harness countries only: a day without a firing means the event was lost.",
        "llm_bridge_hour_watchdog = {",
        "\t# The mailbox switch as the mod says now, every day: on_startup has not been seen to",
        "\t# fire on a loaded save, and a save keeps the switch of the launch that wrote it.",
        "\tllm_bridge_mb_config = yes",
        "\tif = {",
        "\t\tlimit = { check_variable = { llmb_hour_alive < 1 } }",
        "\t\tset_variable = { llmb_hour_inflight = 0 }",
        "\t\tllm_bridge_hour_start = yes",
        "\t}",
        "\tset_variable = { llmb_hour_alive = 0 }",
        "\t# A country marked after on_startup ran (a new game) gets its mailbox here.",
        "\tif = {",
        "\t\tlimit = { NOT = { has_variable = llmb_mb_beacon } }",
        "\t\tllm_bridge_mb_startup = yes",
        "\t}",
        "}",
        "",
    ]
    return "\n".join(out)


def _hour_events() -> str:
    return "\n".join([
        HEADER,
        "# The hidden event of the 1-hour reflex chain (llm_bridge_hourly.txt).",
        "",
        "add_namespace = llmb_hour",
        "",
        "country_event = {",
        "\tid = llmb_hour.1",
        "\thidden = yes",
        "\tis_triggered_only = yes",
        "\timmediate = { llm_bridge_hour_fire = yes }",
        "}",
        "",
    ])


def hourly_plan_stub() -> str:
    """The empty plan hook. Track 3's install overwrites the installed copy with one
    ``if = { limit = { tag = X } llm_bridge_plan_rules_X = yes }`` per country; its uninstall
    writes this back."""
    return "\n".join([
        HEADER,
        "# Empty until a baked plan is installed (baked.py writes one branch per AI country).",
        "llm_bridge_hourly_plan = {",
        "}",
        "",
    ])


def mailbox_config(enabled: bool = False, strong: bool | None = None) -> str:
    """``llm_bridge_mb_config``: whether the mailbox runs. Off in the repo; the harness writes
    the installed copy with ``write_live_config`` when ``--live-channel`` is given. ``strong``
    (#641): True sets the strong directive weights' global flag (an AI mod is underneath and the
    LLM steers), False clears it, None leaves it. The watchdog runs this every day in every
    harness country, so it holds after a load too (on_startup is not seen to fire on one)."""
    lines = [f"\tset_variable = {{ llmb_mb_on = {1 if enabled else 0} }}"]
    if strong is not None:
        lines.append(f"\t{'set' if strong else 'clr'}_global_flag = {STRONG_FLAG}")
    return "\n".join([
        HEADER,
        "# The live mailbox's switch (memchannel.py, --live-channel). 0 = off: no register churn,",
        "# no mb lines. Rewritten in the installed mod by modgen.write_live_config.",
        "llm_bridge_mb_config = {",
        *lines,
        "}",
        "",
    ])


def ok_set_effects() -> list[str]:
    """``llmb_r1`` / ``llmb_r2``: set the op's answer (the ack's ok=) to 1 / 2 (#438). Every leaf
    of the generated op tables calls one (13 bytes where the set_variable was 33, at ~40k
    leaves). Written in the tag dispatch file, which every install rewrites together with the op
    files (mb_ops.install) and the stub carries too, so an installed mod never has op files that
    call them without them. Same variable the mailbox zeroes and the ack line prints."""
    out = []
    for ok in (1, 2):
        out += [f"{OK_SET_EFFECT}{ok} = {{", f"\tset_variable = {{ llmb_mb_ok = {ok} }}", "}", ""]
    return out


def mailbox_dispatch_stub() -> str:
    """The empty tag dispatch: the generated ops (mb_ops.install) replace it at install."""
    return "\n".join([
        HEADER,
        "# Empty until mb_ops.install writes the ops (10 and up) for the installed countries.",
        "llm_bridge_mb_dispatch_tags = {",
        "}",
        "",
        *ok_set_effects(),
    ])


def write_live_config(mod_dir: Path, enabled: bool, strong: bool | None = None) -> Path:
    """Write the installed mailbox switch. ``strong`` None keeps what the file already says about
    the strong directive weights (another country's install must not drop it, #641)."""
    target = Path(mod_dir) / MAILBOX_CONFIG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    if strong is None:
        try:
            old = target.read_text(encoding="utf-8")
        except OSError:
            old = ""
        if f"set_global_flag = {STRONG_FLAG}" in old:
            strong = True
        elif f"clr_global_flag = {STRONG_FLAG}" in old:
            strong = False
    target.write_text(mailbox_config(enabled, strong), encoding="utf-8", newline="\n")
    return target


def _mailbox() -> str:
    regs = MB_REGISTERS
    out = [
        HEADER,
        "# The live mailbox (memchannel.py; PLAN.md Track 5 decision 3; research-runtime-actions.md (b)).",
        "# A register file of country variables, created at startup and never cleared, that the",
        "# harness finds in the game's memory and writes: args, then op, then seq. Each hour, if",
        "# seq differs from ack, the op runs and an ack line says so. Two modes:",
        "#   discovery: every register holds a value that changes each hour and is logged",
        f"#     (r_i = {DISC_BASE} + {DISC_SLOT}*slot + {DISC_STRIDE}*i + k), so the helper can find each",
        "#     cell by a differential search. Ends when the helper writes 9 into the spare register,",
        f"#     or after {MB_DISC_MAX_HOURS} hours.",
        "#   run: the beacon moves each hour and is logged; the other registers are the helper's.",
        f"# The beacon is {BEACON_BASE} + {BEACON_SLOT}*slot + (hour counter mod {BEACON_SLOT}) in",
        f"# both modes. The helper writes {MB_REDISCOVER} into the beacon to ask for a new discovery.",
        "# Lines: mb|disc (each discovery hour), mb|run (the switch to run mode), mb|b (each run",
        "# hour), mb|ack (an op ran), mb|redisc.",
        "",
        "# llm_bridge_mb_slot (the country's slot) is in llm_bridge_mb_slots.txt: an install writes",
        "# it for the playset's country tags (modgen.write_playset_tags, #703).",
        "",
    ]
    out += [
        "# on_startup (every load) for each harness country: create the registers and start a",
        "# discovery. Values pending from before the save are dropped (seq = ack), never replayed.",
        "llm_bridge_mb_startup = {",
        "\tllm_bridge_mb_config = yes",
        "\tllm_bridge_mb_slot = yes",
        *(f"\tset_variable = {{ {r} = 0 }}" for r in regs),
        "\tset_variable = { llmb_mb_h = 0 }",
        "\tset_variable = { llmb_mb_k = 0 }",
        "\tset_variable = { llmb_mb_base = 0 }",
        "\tset_variable = { llmb_mb_ok = 0 }",
        "\tset_variable = { llmb_mb_dh = 0 }",
        "\tset_variable = { llmb_mb_disc = 1 }",
        "}",
        "",
        "llm_bridge_mb_set_beacon = {",
        "\tset_variable = { llmb_mb_beacon = llmb_mb_slot }",
        f"\tmultiply_variable = {{ llmb_mb_beacon = {BEACON_SLOT} }}",
        f"\tadd_to_variable = {{ llmb_mb_beacon = {BEACON_BASE} }}",
        "\tadd_to_variable = { llmb_mb_beacon = llmb_mb_h }",
        "}",
        "",
        "llm_bridge_mb_disc_step = {",
        "\tadd_to_variable = { llmb_mb_k = 1 }",
        f"\tmodulo_variable = {{ llmb_mb_k = {DISC_STRIDE} }}",
        "\tadd_to_variable = { llmb_mb_dh = 1 }",
        "\tset_variable = { llmb_mb_base = llmb_mb_slot }",
        f"\tmultiply_variable = {{ llmb_mb_base = {DISC_SLOT} }}",
        f"\tadd_to_variable = {{ llmb_mb_base = {DISC_BASE} }}",
        "\tadd_to_variable = { llmb_mb_base = llmb_mb_k }",
    ]
    for i, reg in enumerate(regs[1:], start=1):
        out.append(f"\tset_variable = {{ {reg} = llmb_mb_base }}")
        out.append(f"\tadd_to_variable = {{ {reg} = {DISC_STRIDE * i} }}")
    out += [
        f'\tlog = "LLMB|v{SCHEMA_VERSION}|mb|disc|tag=[THIS.GetTag]|slot=[?llmb_mb_slot]|k=[?llmb_mb_k]'
        '|b=[?llmb_mb_beacon]"',
        "}",
        "",
        "# Discovery is over: zero the helper's registers and say so.",
        "llm_bridge_mb_to_run = {",
        "\tset_variable = { llmb_mb_disc = 0 }",
        *(f"\tset_variable = {{ {r} = 0 }}" for r in regs[1:]),
        f'\tlog = "LLMB|v{SCHEMA_VERSION}|mb|run|tag=[THIS.GetTag]|slot=[?llmb_mb_slot]|b=[?llmb_mb_beacon]'
        '|dh=[?llmb_mb_dh]"',
        "}",
        "",
        "# The fixed ops; 10 and up go to the generated per-country tables (mb_ops.py).",
        "llm_bridge_mb_dispatch = {",
        "\tset_variable = { llmb_mb_ok = 0 }",
        "\tif = {",
        "\t\tlimit = { check_variable = { llmb_mb_op = 1 } }",
        "\t\tset_variable = { llmb_mb_ok = 1 }",
        "\t}",
        "\telse_if = {",
        "\t\tlimit = { check_variable = { llmb_mb_op = 2 } }",
        "\t\tset_variable = { llmb_mb_ok = 1 }",
        "\t}",
        "\telse_if = {",
        "\t\tlimit = { check_variable = { llmb_mb_op > 9 } }",
        "\t\tllm_bridge_mb_dispatch_tags = yes",
        "\t}",
        f'\tlog = "LLMB|v{SCHEMA_VERSION}|mb|ack|tag=[THIS.GetTag]|seq=[?llmb_mb_seq]|op=[?llmb_mb_op]'
        + "".join(f"|a{i}=[?llmb_mb_a{i}]" for i in range(8)) + '|ok=[?llmb_mb_ok]"',
        "}",
        "",
        "# The hourly step (llm_bridge_hour_tick).",
        "llm_bridge_mb_tick = {",
        "\tif = {",
        "\t\tlimit = { check_variable = { llmb_mb_on > 0 } }",
        "\t\tadd_to_variable = { llmb_mb_h = 1 }",
        f"\t\tmodulo_variable = {{ llmb_mb_h = {BEACON_SLOT} }}",
        "\t\tif = {",
        f"\t\t\tlimit = {{ check_variable = {{ llmb_mb_beacon = {MB_REDISCOVER} }} }}",
        "\t\t\tset_variable = { llmb_mb_disc = 1 }",
        "\t\t\tset_variable = { llmb_mb_dh = 0 }",
        f'\t\t\tlog = "LLMB|v{SCHEMA_VERSION}|mb|redisc|tag=[THIS.GetTag]"',
        "\t\t}",
        "\t\tllm_bridge_mb_set_beacon = yes",
        "\t\tif = {",
        "\t\t\tlimit = { check_variable = { llmb_mb_disc > 0 } }",
        "\t\t\tif = {",
        f"\t\t\t\tlimit = {{ check_variable = {{ llmb_mb_spare = {MB_DONE} }} }}",
        "\t\t\t\tllm_bridge_mb_to_run = yes",
        "\t\t\t}",
        "\t\t\telse_if = {",
        f"\t\t\t\tlimit = {{ check_variable = {{ llmb_mb_dh > {MB_DISC_MAX_HOURS - 1} }} }}",
        "\t\t\t\tllm_bridge_mb_to_run = yes",
        f'\t\t\t\tlog = "LLMB|v{SCHEMA_VERSION}|mb|timeout|tag=[THIS.GetTag]"',
        "\t\t\t}",
        "\t\t\telse = {",
        "\t\t\t\tllm_bridge_mb_disc_step = yes",
        "\t\t\t}",
        "\t\t}",
        "\t\telse = {",
        "\t\t\tif = {",
        "\t\t\t\tlimit = { NOT = { check_variable = { llmb_mb_seq = llmb_mb_ack } } }",
        "\t\t\t\tllm_bridge_mb_dispatch = yes",
        "\t\t\t\tset_variable = { llmb_mb_ack = llmb_mb_seq }",
        "\t\t\t}",
        f'\t\t\tlog = "LLMB|v{SCHEMA_VERSION}|mb|b|tag=[THIS.GetTag]|b=[?llmb_mb_beacon]|seq=[?llmb_mb_seq]'
        '|ack=[?llmb_mb_ack]"',
        "\t\t}",
        "\t}",
        "}",
        "",
    ]
    return "\n".join(out)


def pc_stub() -> str:
    return "\n".join([
        HEADER.replace("hoi4-harness mod-directives", "hoi4-harness mod-probe"),
        "# Province control of contested front states: generated per playset by write_probe",
        "# (generate_pc). Empty here; the installed copy carries the states.",
        "llm_bridge_emit_pc = {",
        "}",
        "",
    ])


def generate_pc(index: IdentifierIndex) -> GeneratedFile:
    """``LLMB|v5|pc|tag=..|state=..|own=c0,c1,..`` for each contested front state, each tick.

    A front state that one side holds whole needs no province bits; one split between two
    controllers does (the map draws the split, mapmodes.parse_pc_lines). Bit i of chunk j is the
    state's (16*j+i)-th province in its history/states order; a set bit means ROOT controls it
    (controls_province, triggers_documentation.md:2346). The state is picked with ``state = N``
    (triggers_documentation.md:7639) in a chain: no state-id variable exists to branch on
    (dynamic_variables_documentation.md:1103 lists none). Contested front states are few, so the
    chain runs a handful of times a tick.
    Scopes: every_state effects_documentation.md:4156, is_fully_controlled_by
    triggers_documentation.md:5663, is_controlled_by :5430, any_neighbor_state :1502."""
    states = sorted((sid, [str(p) for p in provinces])
                    for sid, provinces in state_provinces(index.playset).items() if provinces)
    out = [
        HEADER.replace("hoi4-harness mod-directives", "hoi4-harness mod-probe"),
        "# Province control of contested front states (generate_pc). Called from llm_bridge_emit_tick.",
        "",
        "llm_bridge_emit_pc = {",
        "\tif = {",
        "\t\tlimit = { has_war = yes }",
        "\t\tevery_state = {",
        "\t\t\tlimit = {",
        "\t\t\t\tNOT = { is_fully_controlled_by = CONTROLLER }",
        "\t\t\t\tOR = {",
        "\t\t\t\t\tis_controlled_by = ROOT",
        "\t\t\t\t\tany_neighbor_state = { is_controlled_by = ROOT }",
        "\t\t\t\t}",
        "\t\t\t}",
    ]
    for n, (sid, provinces) in enumerate(states):
        word = "if" if n == 0 else "else_if"
        chunks = (len(provinces) + 15) // 16
        out.append(f"\t\t\t{word} = {{ limit = {{ state = {sid} }}")
        out += [f"\t\t\t\tset_temp_variable = {{ llmb_pc{c} = 0 }}" for c in range(chunks)]
        for j, prov in enumerate(provinces):
            out.append(f"\t\t\t\tif = {{ limit = {{ ROOT = {{ controls_province = {prov} }} }} "
                       f"add_to_temp_variable = {{ llmb_pc{j // 16} = {1 << (j % 16)} }} }}")
        own = ",".join(f"[?llmb_pc{c}]" for c in range(chunks))
        out.append(f'\t\t\t\tlog = "LLMB|v{SCHEMA_VERSION}|pc|tag=[ROOT.GetTag]|state=[THIS.GetID]'
                   f'|own={own}"')
        out.append("\t\t\t}")
    out += ["\t\t}", "\t}", "}", ""]
    return GeneratedFile(PC_PATH, "\n".join(out))


def state_provinces(playset) -> dict[int, list[int]]:
    """State id -> its provinces in history/states file order: the order mapmodes reads the
    ``pc`` bits in, taken from the very reader the map uses (mapdata.MapLayer._read_states), so
    the two cannot disagree. Reads only history/states, not the map picture."""
    from .mapdata import MapLayer

    layer = MapLayer(width=0, height=0, provinces={}, adjacent={}, straits={})
    layer._read_states(playset)
    return {sid: list(state.provinces) for sid, state in layer.states.items()}


#: Files the repo ships empty and an install overwrites (the installed copy only): never part of
#: ``generate``/``write``, so regenerating the directives cannot wipe an installed plan.
def stubs() -> list[GeneratedFile]:
    return [
        GeneratedFile(HOURLY_PLAN_PATH, hourly_plan_stub()),
        GeneratedFile(MAILBOX_CONFIG_PATH, mailbox_config(False)),
        GeneratedFile(MAILBOX_DISPATCH_TAGS_PATH, mailbox_dispatch_stub()),
        GeneratedFile(PC_PATH, pc_stub()),
        GeneratedFile(MAILBOX_SLOTS_PATH, mailbox_slots()),
    ]
