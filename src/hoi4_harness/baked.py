"""A baked plan: an LLM country steered with no input at all, by rules compiled into the mod.

HOI4 1.20 runs no new orders while a game is running except through the console
(docs/inbox.md: the inbox file is never reloaded), and the console is visible. A person who
wants to see nothing gets this instead: before the game starts, the model writes a plan for
its country, and the harness compiles it into the installed mod, which the game loads at launch:

* ``common/scripted_effects/llm_bridge_plan.txt``: ``llm_bridge_plan_rules``, one guarded block
  per rule. The first week its condition holds a rule logs ``LLMB|v5|plan|tag=..|rule=<id>`` and
  runs its orders. Each order has its own done-flag, set where the order is known to have run
  (inside the game's guard for a law, a decision, an advisor), so an order the game refused that
  week is tried again the next week while the condition holds. When every order is done the rule
  is done (``rule=<id>|done``) and never runs again.
* ``common/on_actions/llm_bridge_plan.txt``: at startup the country is marked (it reports to
  game.log, so the chat can see how its game goes); every week, in its own scope, the rules
  are checked.

A rule's orders are the console channel's own (adapters/console.py ``plan``), converted line by
line as the inbox does (inbox.py ``to_script``): AI directives and postures, steering, laws,
advisors, decisions, construction. What it costs in political power becomes part of its
condition, so a law waits until the country can pay for it.

The conditions are a small vocabulary (``CONDITIONS``) compiled to HOI4 triggers, each checked
against the playset (tags) so a typo is refused here, not silently false in the game.

The plan changes only when the game is launched again: a chat (``chat_once``) can rewrite it,
and the reply says so.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .actions import catalog
from .inbox import InboxError, to_script
from .types import ActionCall, GameState

EFFECTS_FILE = "common/scripted_effects/llm_bridge_plan.txt"
ON_ACTIONS_FILE = "common/on_actions/llm_bridge_plan.txt"
PLAN_FILE = "baked_plan.json"
FLAG_PREFIX = "llmb_plan_"

#: The orders a plan may hold: the console channel's, minus those that need a live game.
ACTIONS = (
    "set_ai_directive", "clear_ai_directives", "set_ai_posture", "steer_research",
    "steer_production", "steer_army", "steer_spending", "steer_navy", "steer_air",
    "steer_intelligence", "steer_market", "set_region_order", "diplomacy_act", "take_decision",
    "change_law", "hire_advisor", "queue_construction", "fire_advisor", "set_occupation_law",
    "design_division_template", "set_production", "add_production_line", "queue_province_building",
    "set_front_order",
)
#: Orders the plan adds itself (no console form): the national focus path (focus_steer.py).
FOCUS_ORDER = "set_focus_path"
MAX_EVERY_WEEKS = 52

CONDITIONS = {
    "always": "true: fires the first week of the game",
    "after": "a date YYYY.M.D: the game date is past it",
    "before": "a date YYYY.M.D: the game date is before it",
    "at_war": "true or false: this country is at war",
    "at_war_with": "TAG: this country is at war with TAG",
    "war_between": "[TAG, TAG]: those two countries are at war",
    "capitulated": "TAG: TAG has capitulated",
    "exists": "TAG: TAG exists",
    "faction_with": "TAG: this country is in a faction with TAG",
    "surrender_over": "0..1: this country's surrender progress is above it",
    "controls_state": "state id: this country controls that state",
    "focus_done": "focus id: this country completed that national focus",
    "pp_over": "number: this country has more political power than that",
    "war_support_over": "percent 0..100: this country's war support is above it",
    "stability_over": "percent 0..100: this country's stability is above it",
    "all": "[conditions]: every one holds",
    "any": "[conditions]: at least one holds",
    "not": "condition: it does not hold",
}

_TAG = re.compile(r"^[A-Z0-9]{3}$")
_DATE = re.compile(r"^\d{4}\.\d{1,2}\.\d{1,2}$")
_ID = re.compile(r"^[A-Za-z0-9_]{1,40}$")
_SYMBOL = re.compile(r"^[A-Za-z0-9_.]+$")
_COST = re.compile(r"costs (?P<cost>[0-9.]+) political power")


class PlanError(ValueError):
    """A plan, a rule or a condition that cannot be compiled."""


# --- conditions ------------------------------------------------------------------------


def _tag(value, tags) -> str:
    tag = str(value).strip().upper()
    if not _TAG.match(tag) or (tags and tag not in tags):
        raise PlanError(f"{value!r} is not a country tag in this playset")
    return tag


def trigger(cond, tags=None) -> str:
    """One condition (a dict with one key, or a list meaning all of them) as HOI4 trigger text."""
    if isinstance(cond, list):
        return " ".join(trigger(c, tags) for c in cond) or "always = yes"
    if not isinstance(cond, dict) or len(cond) != 1:
        raise PlanError(f"a condition is an object with one key, got {cond!r}")
    (key, value), = cond.items()
    if key == "always":
        return "always = yes"
    if key in ("after", "before"):
        if not _DATE.match(str(value)):
            raise PlanError(f"{key}: {value!r} is not a date like 1938.6.1")
        return f"date {'>' if key == 'after' else '<'} {value}"
    if key == "at_war":
        return f"has_war = {'yes' if value else 'no'}"
    if key == "at_war_with":
        return f"has_war_with = {_tag(value, tags)}"
    if key == "war_between":
        if not isinstance(value, list) or len(value) != 2:
            raise PlanError("war_between takes two tags")
        a, b = (_tag(v, tags) for v in value)
        return f"{a} = {{ has_war_with = {b} }}"
    if key == "capitulated":
        tag = _tag(value, tags)
        return f"country_exists = {tag} {tag} = {{ has_capitulated = yes }}"
    if key == "exists":
        return f"country_exists = {_tag(value, tags)}"
    if key == "faction_with":
        return f"is_in_faction_with = {_tag(value, tags)}"
    if key in ("surrender_over", "pp_over"):
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise PlanError(f"{key} takes a number, got {value!r}") from None
        if key == "surrender_over" and not 0 <= number <= 1:
            raise PlanError("surrender_over is between 0 and 1")
        return (f"surrender_progress > {number:g}" if key == "surrender_over"
                else f"has_political_power > {number:g}")
    if key in ("war_support_over", "stability_over"):
        try:
            percent = float(value)
        except (TypeError, ValueError):
            raise PlanError(f"{key} takes a percent, got {value!r}") from None
        if not 0 <= percent <= 100:
            raise PlanError(f"{key} is a percent between 0 and 100")
        word = "has_war_support" if key == "war_support_over" else "has_stability"
        return f"{word} > {percent / 100:g}"
    if key == "controls_state":
        try:
            return f"controls_state = {int(value)}"
        except (TypeError, ValueError):
            raise PlanError(f"controls_state takes a state id, got {value!r}") from None
    if key == "focus_done":
        if not _SYMBOL.match(str(value)):
            raise PlanError(f"focus_done: {value!r} is not a focus id")
        return f"has_completed_focus = {value}"
    if key in ("all", "any"):
        if not isinstance(value, list) or not value:
            raise PlanError(f"{key} takes a list of conditions")
        inner = " ".join(trigger(c, tags) for c in value)
        return inner if key == "all" else f"OR = {{ {inner} }}"
    if key == "not":
        return f"NOT = {{ {trigger(value, tags)} }}"
    raise PlanError(f"unknown condition {key!r}; known: {', '.join(CONDITIONS)}")


# --- orders ----------------------------------------------------------------------------


def _order(channel, tag: str, action: dict) -> tuple[list[str], float]:
    """One order as effect script in the country's scope, and the political power it needs."""
    if not isinstance(action, dict) or "name" not in action:
        raise PlanError(f"an order is {{\"name\": ..., \"arguments\": {{...}}}}, got {action!r}")
    name, args = action["name"], action.get("arguments") or {}
    if name not in ACTIONS:
        raise PlanError(f"{name!r} is not an order a plan can hold")
    from .adapters.console import Refused

    call = ActionCall(name=name, arguments=dict(args))
    cost = 0.0
    # The game checks a law's or decision's own conditions when the order runs (the console's
    # effect carries them as its guard); offline only the price is known, and it goes into the
    # rule's condition. War support and stability are set high so that check is left to the game.
    probe = dict(country=tag, war_support=100.0, stability=100.0)
    try:
        planned = channel.plan(call, GameState(**probe))
    except Refused as exc:
        match = _COST.search(str(exc))
        if not match:
            raise PlanError(f"{name} {json.dumps(args)}: {exc}") from None
        cost = float(match.group("cost"))
        try:
            planned = channel.plan(call, GameState(**probe, political_power=1e9))
        except Refused as again:
            raise PlanError(f"{name} {json.dumps(args)}: {again}") from None
    except (KeyError, TypeError, ValueError) as exc:
        raise PlanError(f"{name} {json.dumps(args)}: bad arguments ({exc})") from None
    script = []
    for line in planned.lines:
        try:
            line_tag, body = to_script(line, channel.config.effect_command)
        except InboxError as exc:
            raise PlanError(f"{name}: {exc}") from None
        script.append(body if line_tag == tag else f"{line_tag} = {{ {body} }}")
    return script, cost


# --- the plan --------------------------------------------------------------------------


_MARKER = re.compile(r'log = "LLMB\|v5\|click\|(?P<nonce>[A-Za-z0-9]+)"')


def _set_flag(name: str, days: int | None) -> str:
    return (f"set_country_flag = {{ flag = {name} days = {days} }}" if days
            else f"set_country_flag = {name}")


def _done_flag(body: str, done: str, days: int | None = None) -> tuple[str, str]:
    """``body`` with the done-flag ``done`` set where the order is known to have run.

    An order the console channel guards (a law's conditions, a decision's, an advisor's) logs
    its marker inside the guard: the flag is set right there, so a week the guard fails leaves
    it unset and the rule tries again the next week. An order with no marker is done once run.
    The flag is named after the rule and the order's place in it, not the marker (a new nonce
    each compile), so a plan compiled again keeps a saved game's progress."""
    match = _MARKER.search(body)
    if match is None:
        return f"{body} {_set_flag(done, days)}", done
    return body[:match.start()] + f"{_set_flag(done, days)} " + body[match.start():], done


@dataclass
class Compiled:
    files: dict[str, str]
    rules: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)


def _focus_ids(plan: dict) -> list[str]:
    """Every focus the plan names in a set_focus_path order, in order of first mention."""
    out: list[str] = []
    for rule in plan.get("rules") or []:
        for action in (rule or {}).get("do") or []:
            if isinstance(action, dict) and action.get("name") == FOCUS_ORDER:
                for focus in (action.get("arguments") or {}).get("focuses") or []:
                    if isinstance(focus, str) and focus not in out:
                        out.append(focus)
    return out


def _focus_order(action: dict, known: dict | None, every: list[str]) -> list[str]:
    """``set_focus_path``: the flags that make the AI take these focuses, in this order."""
    from . import focus_steer

    focuses = (action.get("arguments") or {}).get("focuses")
    if not isinstance(focuses, list) or not focuses:
        raise PlanError(f"{FOCUS_ORDER} takes {{\"focuses\": [focus ids, in order]}}")
    for focus in focuses:
        if not isinstance(focus, str) or not _SYMBOL.match(focus):
            raise PlanError(f"{FOCUS_ORDER}: {focus!r} is not a focus id")
        if known is not None and focus not in known:
            raise PlanError(f"{FOCUS_ORDER}: there is no focus {focus!r} in this country's tree")
    script = [f"clr_country_flag = {focus_steer.FLAG_PREFIX}{f}" for f in every if f not in focuses]
    script += [f"set_country_flag = {focus_steer.FLAG_PREFIX}{f}" for f in focuses]
    script.append(f"set_country_flag = {focus_steer.FLAG_PLAN}")
    return script


def compile_plan(plan: dict, tag: str, channel) -> Compiled:
    """The mod files for ``plan``; a rule or order that cannot compile is left out and named."""
    tag = tag.upper()
    index = getattr(channel, "index", None)
    tags = getattr(index, "tags", None)
    known = None
    if index is not None and hasattr(index, "focuses_for"):
        known = index.focuses_for(tag)
    every_focus = [f for f in _focus_ids(plan) if known is None or f in known]
    blocks, names, refused, seen = [], [], [], set()
    for number, rule in enumerate(plan.get("rules") or [], 1):
        rid = str((rule or {}).get("id") or f"r{number}")
        where = f"rule {rid}"
        try:
            if not _ID.match(rid) or rid in seen:
                raise PlanError("a rule id is letters, digits and _ (up to 40), each used once")
            seen.add(rid)
            limit = trigger(rule.get("when", {"always": True}), tags)
            weeks = rule.get("every_weeks")
            if weeks is not None:
                if not isinstance(weeks, int) or not 1 <= weeks <= MAX_EVERY_WEEKS:
                    raise PlanError(f"every_weeks is a whole number from 1 to {MAX_EVERY_WEEKS}")
        except PlanError as exc:
            refused.append(f"{where}: {exc}")
            continue
        # A repeating rule's flags expire, so it runs again every N weeks while its condition holds.
        days = weeks * 7 if weeks else None
        flag = FLAG_PREFIX + rid
        orders, done_flags = [], []
        for number_in_rule, action in enumerate(rule.get("do") or [], 1):
            try:
                if isinstance(action, dict) and action.get("name") == FOCUS_ORDER:
                    lines, need = _focus_order(action, known, every_focus), 0.0
                else:
                    lines, need = _order(channel, tag, action)
            except PlanError as exc:
                refused.append(f"{where}: {exc}")
                continue
            body, done = _done_flag(" ".join(lines), f"{flag}_{number_in_rule}",
                                    days - 1 if days else None)
            limit_order = f"NOT = {{ has_country_flag = {done} }}"
            if need:
                limit_order += f" has_political_power > {need - 0.01:g}"
            orders.append(f"if = {{ limit = {{ {limit_order} }} {body} }}")
            done_flags.append(done)
        if not orders:
            refused.append(f"{where}: no order in it could be compiled, so it was left out")
            continue
        note = " ".join(str(rule.get("why") or "").split())[:200]
        all_done = " ".join(f"has_country_flag = {d}" for d in done_flags)
        block = ([f"\t# {rid}: {note}"] if note else [f"\t# {rid}"]) + [
            "\tif = {",
            f"\t\tlimit = {{ NOT = {{ has_country_flag = {flag} }} {limit} }}",
            f"\t\tif = {{ limit = {{ NOT = {{ has_country_flag = {flag}_on }} }} "
            f"{_set_flag(flag + '_on', days - 1 if days else None)} "
            f'log = "LLMB|v5|plan|tag=[ROOT.GetTag]|rule={rid}" }}',
            *[f"\t\t{order}" for order in orders],
            f"\t\tif = {{ limit = {{ {all_done} }} {_set_flag(flag, days)} "
            f'log = "LLMB|v5|plan|tag=[ROOT.GetTag]|rule={rid}|done" }}',
            "\t}",
        ]
        blocks += block
        names.append(rid)
    header = ("# WRITTEN by hoi4-harness (src/hoi4_harness/baked.py): the baked plan for "
              f"{tag}.\n# The game reads it at launch. Do not edit by hand. See docs/baked-plan.md.\n")
    effects = header + "\nllm_bridge_plan_rules = {\n" + "\n".join(blocks) + "\n}\n"
    on_actions = header + (
        "\non_actions = {\n"
        "\ton_startup = {\n\t\teffect = {\n"
        f"\t\t\tif = {{ limit = {{ country_exists = {tag} }} {tag} = {{ llm_bridge_mark_harness = yes }} }}\n"
        "\t\t}\n\t}\n"
        "\ton_weekly = {\n\t\teffect = {\n"
        f"\t\t\tif = {{ limit = {{ tag = {tag} }} llm_bridge_plan_rules = yes }}\n"
        "\t\t}\n\t}\n}\n")
    files = {EFFECTS_FILE: effects, ON_ACTIONS_FILE: on_actions}
    if every_focus and index is not None and hasattr(index, "playset"):
        files.update(_focus_files(index, tag, every_focus, refused))
    return Compiled(files, names, refused)


FOCUS_HEADER = "# PATCHED by hoi4-harness (focus_steer.py): the AI takes the plan's focus path.\n"


def _focus_files(index, tag: str, focuses: list[str], refused: list[str]) -> dict[str, str]:
    from . import focus_steer

    ranks = {focus: rank for rank, focus in enumerate(focuses)}
    out = {}
    for path in focus_steer.tree_files(index, tag):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            patched, count = focus_steer.patch(text, ranks)
        except (OSError, ValueError) as exc:
            refused.append(f"focus path: {path.name} could not be patched ({exc})")
            continue
        if count:
            out[f"common/national_focus/{path.name}"] = FOCUS_HEADER + patched
    if not out:
        refused.append(f"focus path: no focus tree file for {tag} was found, so the AI picks focuses")
    return out


def install(compiled: Compiled, mod_dir: Path) -> list[Path]:
    """Write the compiled files into the installed mod folder."""
    # A focus path dropped from the plan must not leave its patched tree behind.
    focus_dir = Path(mod_dir) / "common" / "national_focus"
    for old in sorted(focus_dir.glob("*.txt")) if focus_dir.exists() else []:
        rel = f"common/national_focus/{old.name}"
        if rel not in compiled.files:
            try:
                if old.read_text(encoding="utf-8", errors="replace").startswith(FOCUS_HEADER):
                    old.unlink()
            except OSError:
                pass
    out = []
    for rel, text in compiled.files.items():
        path = Path(mod_dir) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        out.append(path)
    return out


def uninstall(mod_dir: Path) -> list[Path]:
    """Remove the plan files (the mod then plays no plan)."""
    gone = []
    paths = [Path(mod_dir) / rel for rel in (EFFECTS_FILE, ON_ACTIONS_FILE)]
    paths += sorted((Path(mod_dir) / "common" / "national_focus").glob("*.txt"))
    for path in paths:
        if not path.exists():
            continue
        if path.parent.name == "national_focus":
            try:
                if not path.read_text(encoding="utf-8", errors="replace").startswith(FOCUS_HEADER):
                    continue          # not ours
            except OSError:
                continue
        path.unlink()
        gone.append(path)
    return gone


# --- the model -------------------------------------------------------------------------


def reference(index, tag: str, limit: int = 400) -> str:
    """What the plan can name, from the playset: ids the model would otherwise guess."""
    if index is None:
        return ""
    parts = []
    try:
        focuses = index.focuses_for(tag)
        lines = []
        for focus in focuses.values():
            need = " | ".join("/".join(group) for group in focus.prerequisites)
            name = index.focus_name(focus.id) if hasattr(index, "focus_name") else None
            lines.append(f"{focus.id}" + (f" ({name})" if name and name != focus.id else "")
                         + (f" <- {need}" if need else ""))
        parts.append(f"National focuses of {tag} (id (name) <- prerequisites; / = any of):\n"
                     + "\n".join(lines[:limit]))
    except Exception:  # noqa: BLE001 - the sheet is a help, never a reason to fail
        pass
    try:
        ctx = index.mod_context()
        laws = ctx.ideas()["laws"]
        parts.append("Laws (group: ids):\n" + "\n".join(
            f"{group}: {', '.join(r['id'] for r in options)}" for group, options in sorted(laws.items())))
        advisors = ctx.advisors(tag)
        parts.append(f"Advisors {tag} can hire (character, slot, cost):\n" + "\n".join(
            f"{a['character']}, {a['slot']}, {a['cost'] if a['cost'] is not None else '?'}"
            for a in advisors[:limit]))
        decisions = ctx.decision_for(tag)
        parts.append(f"Decisions {tag} may get (id):\n" + ", ".join(d.id for d in decisions[:limit]))
    except Exception:  # noqa: BLE001
        pass
    try:
        parts.append("Equipment for production lines:\n" + ", ".join(sorted(index.equipment_types())))
        units = index.sub_units()
        from .identifiers import BATTALION_GROUPS, SUPPORT_GROUPS

        parts.append("Battalions for templates:\n" + ", ".join(
            sorted(u for u, s in units.items() if s.group in BATTALION_GROUPS)))
        parts.append("Support companies for templates:\n" + ", ".join(
            sorted(u for u, s in units.items() if s.group in SUPPORT_GROUPS)))
    except Exception:  # noqa: BLE001
        pass
    try:
        own = [st for st in index.states.values() if st.owner == tag]
        parts.append(f"States {tag} owns at the start (id name):\n" + ", ".join(
            f"{st.id} {st.name}" for st in sorted(own, key=lambda st: int(st.id))))
        parts.append("Technologies:\n" + ", ".join(sorted(index.technologies)))
    except Exception:  # noqa: BLE001
        pass
    return "\n\n".join(parts)


def system_prompt(tag: str, player: str, instructions: str | None = None, sheet: str = "") -> str:
    specs = []
    for name in ACTIONS:
        spec = catalog.get(name)
        if spec is not None:
            specs.append(f"- {name}: {spec.description}\n  arguments: {json.dumps(spec.parameters)}")
    specs.append(f"- {FOCUS_ORDER}: the national focuses you want, in the order you want them; the game's "
                 "AI then takes these over any other it could take (a later set_focus_path replaces "
                 'the path).\n  arguments: {"focuses": ["focus ids, in order"]}')
    conditions = "\n".join(f"- {k}: {v}" for k, v in CONDITIONS.items())
    told = (f"\n\nInstructions from the person, given before the game:\n{instructions.strip()}\n"
            if instructions and instructions.strip() else "")
    ref = f"\n\nReference (ids from this game's files):\n{sheet}" if sheet else ""
    return f"""You are a player in a game of Hearts of Iron IV 1.20 (vanilla), starting 1936.
You play {tag}; another player, a person, plays {player}. Play {tag} the way a good human
player would: to win, by your own judgement.{told}

You cannot touch the game while it runs. You write a plan before it starts, and the harness compiles
it into the game: rules checked once a week in {tag}'s scope. A rule runs its orders the first week its
condition holds. An order the game refuses that week (a law short of war support, a decision not yet
available) is retried weekly while the condition holds; once every order has run, the rule is done. A
rule with "every_weeks": N runs again every N weeks while its condition holds (keep building, keep
adjusting). Orders that cost political power wait until {tag} can pay. The game's AI carries out what
you steer and runs what you leave alone (battle plans, division moves), so steer as much as you can:
focus path, research, production lines, templates, construction, laws, advisors, diplomacy, fronts.
You can rewrite the plan between game sessions.

Orders (the arguments follow each schema):
{chr(10).join(specs)}

Conditions (an object with one key; a list means all of them):
{conditions}

Reply with one JSON object and nothing else:
{{"rules": [{{"id": "short_id", "when": <condition>, "every_weeks": <optional N>,
  "do": [{{"name": "<order>", "arguments": {{...}}}}], "why": "one line"}}],
  "summary": "two or three sentences: the plan in plain words"}}
A rule id that already fired in this game keeps its flag: reuse an id to keep a rule as done, use a new
id to have it fire again.{ref}"""


def ask(client, tag: str, player: str, request: str, instructions: str | None = None,
        sheet: str = "") -> dict:
    """One model call; the JSON object it answered."""
    from .agent.llm.base import Msg
    from .agent.llm.claude_cli import extract_json

    system = system_prompt(tag, player, instructions, sheet)
    prose = getattr(client, "prose", None)
    if prose is not None:
        with prose():
            response = client.complete(system, [Msg(role="user", text=request)])
    else:
        response = client.complete(system, [Msg(role="user", text=request)])
    return extract_json(response.text)


def make_plan(client, channel, tag: str, player: str, request: str = "",
              retries: int = 1, instructions: str | None = None) -> tuple[dict, Compiled]:
    """Ask for a plan, compile it, and give the model one go at what was refused."""
    ask_text = request or f"Write {tag}'s plan for this game."
    sheet = reference(getattr(channel, "index", None), tag)
    plan = ask(client, tag, player, ask_text, instructions, sheet)
    compiled = compile_plan(plan, tag, channel)
    for _ in range(retries):
        if not compiled.refused:
            break
        fix = (f"{ask_text}\n\nYour plan was:\n{json.dumps(plan)}\n\nThese parts could not be "
               "compiled and were left out:\n- " + "\n- ".join(compiled.refused)
               + "\n\nReply with the whole plan again, fixed.")
        plan = ask(client, tag, player, fix, instructions, sheet)
        compiled = compile_plan(plan, tag, channel)
    return plan, compiled


def offline_channel(game_dir: Path, tag: str):
    """A console channel that only plans (no driver, nothing sent), for compiling."""
    from .adapters.console import ConsoleChannel, ConsoleConfig
    from .config import HarnessConfig

    config = HarnessConfig(game_dir=Path(game_dir), country=tag)
    return ConsoleChannel(None, ConsoleConfig(country=tag), index=config.build_index(),
                          sleep=lambda seconds: None)


# --- the chat --------------------------------------------------------------------------


def latest_state(log_path: Path | None, tag: str) -> str | None:
    """The last state line the country logged (it is marked at startup), or None."""
    if log_path is None:
        return None
    try:
        with Path(log_path).open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - 262144))
            tail = handle.read().decode("utf-8", "replace")
    except OSError:
        return None
    needle = "|state|"
    lines = [ln for ln in tail.splitlines() if needle in ln and f"tag={tag}" in ln]
    return lines[-1].split("LLMB|", 1)[-1] if lines else None


def chat_once(client, channel, chat, tag: str, player: str, plan: dict, mod_dir: Path | None,
              log_path: Path | None = None, run_dir: Path | None = None,
              instructions: str | None = None, sheet: str = "") -> tuple[dict, str | None]:
    """Answer the person's new messages; rewrite the plan if the model chose to.

    Returns the plan in force and the reply sent (None when there was nothing new)."""
    new = chat.new()
    if not new:
        return plan, None
    history = [f"{m.frm} -> {m.to}: {m.text}" for m in chat.log.visible_to(tag)][-20:]
    state = latest_state(log_path, tag)
    request = (
        f"The other player ({player}) wrote to you in the game's chat. You play {tag}. Your plan in "
        f"force:\n{json.dumps(plan)}\n\n"
        + (f"{tag}'s latest state line from the game: {state}\n\n" if state else "")
        + "The chat (newest last):\n" + "\n".join(history)
        + "\n\nReply as yourself, a player in this game talking to another player. What you say, "
        "what you promise, whether you keep it, and whether you change your plan is your call. "
        "A revised plan takes effect the next time the game is launched, not now. Reply with one "
        'JSON object: {"reply": "your message", "rules": [...] (only if you revise your plan), '
        '"summary": "..." (only with rules)}')
    data = ask(client, tag, player, request, instructions, sheet)
    chat.mark_seen()
    reply = " ".join(str(data.get("reply") or "").split()) or "..."
    if data.get("rules"):
        compiled = compile_plan(data, tag, channel)
        if compiled.rules:
            plan = {"rules": data["rules"], "summary": data.get("summary", "")}
            if mod_dir is not None:
                install(compiled, mod_dir)
            if run_dir is not None:
                save(run_dir, plan, compiled)
    chat.send("person", reply)
    return plan, reply


def save(run_dir: Path, plan: dict, compiled: Compiled) -> Path:
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / PLAN_FILE
    path.write_text(json.dumps({"plan": plan, "rules": compiled.rules,
                                "refused": compiled.refused}, indent=2), encoding="utf-8")
    return path


def load(run_dir: Path) -> dict | None:
    try:
        return json.loads((Path(run_dir) / PLAN_FILE).read_text(encoding="utf-8"))["plan"]
    except (OSError, ValueError, KeyError):
        return None
