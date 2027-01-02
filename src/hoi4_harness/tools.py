"""The baked AI player's tools: one definition, rendered for MCP (the CLI) and for the SDK.

Before this module the order surface was a list of schemas pasted into the prompt, and the model
learned what was refused only after it had told the person it acted (research-tooling.md section
5). Here every order kind is a tool that checks its arguments and returns the compile result in
the same loop:

* ``validate(kind, args)`` checks the arguments against the kind's schema first and names the
  path and the expected shape (``battalions[0]: expected an object {type: string, count: integer
  1..25}, got a string``), so a missing field is never a ``bad arguments ('level')`` KeyError;
* ``ToolHost.call`` then runs the compile function the turn engine injects
  (``compile_fn(tag, order) -> {accepted, pp_cost, lines} | {refused, reason}``) and returns
  either result as text the model can act on;
* ``add_rule`` checks every order of a rule and stages the rule only when all of them compile:
  the turn engine reads what was staged with ``ToolHost.changes()``;
* the kinds that always refuse (``CANNOT_DO``) are not tools; their reasons are one
  reference file (``cannot_do_text()``), and ``declare_war`` is gone from ``diplomacy_act``.

A result never says an order ran. It says when it can: within a second or two on the live
channel, otherwise at the next launch (the rule is then checked every game hour).

The MCP server (hoi4_mcp.py) runs in its own process, started by ``claude.exe``; it forwards each
call to a ``ToolServer`` in the harness process (a localhost socket with a token), where the
compile function and the plan live. ``make_mcp_config`` writes the config the CLI loads.
"""

from __future__ import annotations

import copy
import difflib
import json
import os
import re
import secrets
import socket
import socketserver
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import plan_readback, playset_text
from .actions.registry import ToolSpec

__all__ = [
    "CANNOT_DO", "CHAT_SCHEMA", "PLAN_SCHEMA", "RULE_SCHEMA", "Outcome", "ToolHost", "ToolServer",
    "ToolSpec", "cannot_do_text", "chat_specs", "check", "coerce", "compile_with_channel", "kinds",
    "make_mcp_config", "order_schema", "order_specs", "shape", "to_mcp", "to_sdk", "validate",
    "write_reference", "write_views",
]

#: Kinds that exist only to be refused: not offered as tools, explained in reference/cannot_do.md.
# Empty since integration: Track 9b made unlock_mio_trait, attach_mio_policy and
# recruit_operative real orders (mio.py, espionage.py) and Track 9a made air_mission one
# (air_navy.py, the region's strategic_air_importance). The mechanism stays for any kind that
# has to be withdrawn again; the levers no effect reaches are listed in cannot_do.md below.
CANNOT_DO: tuple[str, ...] = ()
#: Values taken out of an order's enum because the order always refuses them, with the reason.
REMOVED_VALUES: dict[str, dict[str, dict[str, str]]] = {
    "diplomacy_act": {"action": {"declare_war": (
        "declaring war has no faithful effect: a player needs a justified war goal first. Use "
        "diplomacy_act action=justify_war_goal, then set_ai_directive directive=prepare_war or "
        "declare_war: the game's AI declares when the goal is ready")}},
}
#: Proper JSON Schemas for plugin orders whose registered parameters are an example, not a schema.
SCHEMA_OVERRIDES: dict[str, dict] = {
    "design_equipment": {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["tank", "ship", "plane"]},
            "base": {"type": "string", "description": "Chassis type id (a type, not an archetype; "
                                                      "see the designs view)."},
            "name": {"type": "string", "maxLength": 40},
            "modules": {"type": "object", "additionalProperties": {"type": "string"},
                        "description": "{slot: module id or \"empty\"}, changed from the parent."},
            "upgrades": {"type": "object", "additionalProperties": {"type": "integer", "minimum": 0},
                         "description": "{upgrade: level}, only up."},
            "parent": {"type": ["string", "integer"], "description": "A design of the same chassis, "
                                                                     "by version or name."},
            "obsolete_older": {"type": "boolean"}},
        "required": ["kind", "base", "name"], "additionalProperties": False},
    "edit_template": {
        "type": "object",
        "properties": {
            "template": {"type": "string", "description": "The template's name."},
            "add_battalions": {"type": "array", "items": {
                "type": "object", "properties": {"type": {"type": "string"},
                                                 "count": {"type": "integer", "minimum": 1,
                                                           "maximum": 25}},
                "required": ["type", "count"], "additionalProperties": False}},
            "add_support": {"type": "array", "items": {"type": "string"}}},
        "required": ["template"], "additionalProperties": False},
}
FOCUS_SCHEMA = {
    "type": "object",
    "properties": {"focuses": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                               "description": "Focus ids, in the order you want them."},
                   "goal": {"type": "string",
                            "description": "A focus id to work towards: its prerequisites are "
                                           "taken first (after any focuses named)."},
                   "avoid": {"type": "array", "items": {"type": "string"},
                             "description": "Focus ids the AI must not take (live only)."}},
    "minProperties": 1, "additionalProperties": False}
EVENT_SCHEMA = {
    "type": "object",
    "properties": {"events": {"type": "object", "minProperties": 1,
                              "additionalProperties": {"type": ["integer", "string"]},
                              "description": "{event id: option number from 1, or the option's "
                                             "name}"}},
    "required": ["events"], "additionalProperties": False}
FOCUS_DESCRIPTION = ("The national focuses you want, in the order you want them, or a goal focus to "
                     "work towards; the game's AI then takes these over any other it could take, "
                     "and (live) never one in avoid; a later set_focus_path replaces the path. It still "
                     "takes only a focus whose prerequisites and conditions hold.")
EVENT_DESCRIPTION = ("How you answer event windows: the option you pick in each (a number from 1, or "
                     "the option's name; 0 or \"ai\" withdraws your live answer), for "
                     "country and news events open in your window or expected (the alerts list both, "
                     "with their options). An option you cannot click (its condition fails) is not "
                     "taken. An answer is spent when the event is answered. Events left out are "
                     "answered by the game's AI.")

_RULE_ID = "^[A-Za-z0-9_]{1,40}$"
CONDITION = {"type": ["object", "array"],
             "description": "A condition: an object with one key (see reference/conditions.md), "
                            "or a list meaning all of them. Omit for always."}
ORDER_ITEM = {"type": "object",
              "properties": {"name": {"type": "string", "description": "The order kind."},
                             "arguments": {"type": "object"}},
              "required": ["name"]}
RULE_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "description": "letters, digits and _, up to 40"},
        "when": CONDITION,
        "every_weeks": {"type": "integer", "minimum": 1, "maximum": 52},
        "do": {"type": "array", "items": ORDER_ITEM, "minItems": 1},
        "why": {"type": "string"}},
    "required": ["id", "do"]}
MESSAGES = {"type": "array", "items": {
    "type": "object", "properties": {"to": {"type": "string", "description": "A country tag, "
                                                                             "\"person\", \"global\" "
                                                                             "or faction:<id>"},
                                     "text": {"type": "string"}},
    "required": ["to", "text"]}}
#: A chat answer: what to say and to whom, whether a plan job should run, and small rule edits.
CHAT_SCHEMA = {
    "type": "object",
    "properties": {
        "messages": MESSAGES,
        "wants_plan_change": {"type": "boolean"},
        "rules": {"type": "array", "items": RULE_SCHEMA},
        "drop": {"type": "array", "items": {"type": "string"}},
        # The person asked for quiet: no speak turn for this many game days (replies still go).
        "quiet_days": {"type": "integer", "minimum": 0, "maximum": 60}},
    "required": ["messages", "wants_plan_change"]}
# The structured ``rules`` are NOT checked against the order schemas: stage them with
# ToolHost.stage(answer), never straight into baked.compile_plan.
#: A plan answer: the rules added or changed, the ids dropped, the plan in a few sentences.
PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "rules": {"type": "array", "items": RULE_SCHEMA},
        "drop": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
        "goals": {"type": "array", "items": {"type": "string"}},
        # A goal review's answer (#510): what it did with the goals, and why.
        "goals_decision": {"type": "string", "enum": ["keep", "change", "drop"]},
        "goals_why": {"type": "string"},
        "messages": MESSAGES},
    "required": ["rules", "summary"]}
#: A turn to speak first (#323): what to say and to whom, and whether a plan job should run.
#: No rules here: the speak turn has no order tools, a plan job stages orders.
SPEAK_SCHEMA = {
    "type": "object",
    "properties": {
        "messages": MESSAGES,
        "wants_plan_change": {"type": "boolean"}},
    "required": ["messages", "wants_plan_change"]}


# --- the order kinds -------------------------------------------------------------------------


def _sources() -> dict[str, tuple[str, dict]]:
    """Every order kind a plan can hold: ``{kind: (description, parameters as registered)}``."""
    from . import baked, baked_effects, hooks
    from .actions import catalog

    hooks.load()
    from . import surface_ops  # noqa: F401 - registers press and its aliases take_decision, click_gui_button
    out: dict[str, tuple[str, dict]] = {}
    for name in baked.ACTIONS:
        spec = catalog.get(name)
        if spec is not None:
            out[name] = (baked.DESCRIPTIONS.get(name, spec.description), spec.parameters)
    for name, order in hooks.ORDERS.items():
        out[name] = (order.description, order.parameters)
    for name, order in baked_effects.ORDERS.items():
        out[name] = (order.description, order.parameters)
    out[baked.FOCUS_ORDER] = (FOCUS_DESCRIPTION, FOCUS_SCHEMA)
    out[baked.EVENT_ORDER] = (EVENT_DESCRIPTION, EVENT_SCHEMA)
    return out


def kinds(include_refused: bool = False) -> list[str]:
    """Every order kind, in the order the plan prompt lists them (``CANNOT_DO`` only on request)."""
    return [k for k in _sources() if include_refused or k not in CANNOT_DO]


def _removed(kind: str) -> dict[str, dict[str, str]]:
    """The values this process does not offer: those always refused, those no command route may
    post yet (live_routes.closed_values) and those its command route cannot post in this game
    (live_routes.withheld_values, #1248)."""
    from . import live_routes

    out = {arg: dict(values) for arg, values in REMOVED_VALUES.get(kind, {}).items()}
    for arg, values in [*live_routes.closed_values(kind).items(),
                        *live_routes.withheld_values(kind).items()]:
        out.setdefault(arg, {}).update(values)
    return out


def order_schema(kind: str) -> dict:
    """The kind's parameters as a JSON Schema: overrides applied, removed values taken out."""
    kind = strip_tool_prefix(kind)
    sources = _sources()
    if kind not in sources:
        raise KeyError(kind)
    description, params = sources[kind]
    schema = copy.deepcopy(SCHEMA_OVERRIDES.get(kind) or params)
    if schema.get("type") != "object" or "properties" not in schema:
        schema = {"type": "object", "properties": {}, "additionalProperties": True}
    schema.setdefault("required", [])
    for arg, removed in _removed(kind).items():
        prop = schema["properties"].get(arg)
        if isinstance(prop, dict) and "enum" in prop:
            prop["enum"] = [v for v in prop["enum"] if v not in removed]
    return playset_text.current().schema(schema)


#: What the model is told about a kind while the live channel is on (#349).
LIVE_NOTES = {
    "set_front_order": " Orders: push, exploit, attack, careful, probe, hold, reserve, invade, "
                       "withdraw, thin, reinforce, clear; the state by id or name.",
    "steer_production": " id takes a category (infantry, armor, fighter, ...) or an equipment "
                        "archetype (infantry_equipment_1 means infantry).",
    "set_ai_directive": " While the game runs, weight is ignored: the directive has the mod's "
                        "fixed weight.",
    "production_target": " While the game runs the target is held at the nearest step at or "
                         "below the number asked (1-6, 8, 10, 12, 15, 20, 25, 30, 40, 50, 60, 80, "
                         "100, 125, 150, 200, 250, 300, and the launch plan's own numbers).",
    "construction_target": " While the game runs the target is held at the nearest step at or "
                           "below the number asked (as for production_target).",
    "steer_navy": " While the game runs kind dominance is not available (it names a sea region): "
                  "use set_region_order with order dominate.",
}


#: What run_agency's description says of the actions it offers only when they may be posted.
SPY_MASTER_NOTES = {
    "become_spy_master": " become_spy_master takes your faction's spy master seat while it is empty "
                         "(3 different upgrades and 1 faction initiative).",
    "ask_for_spy_master": " ask_for_spy_master asks the ally who holds that seat for it (the same, "
                          "180 days after the seat last changed; the ally answers yes or no, and you "
                          "pay on a yes).",
    "take_faction_post": " take_faction_post takes one of your faction's other intelligence posts "
                         "while nobody holds it (post; 3 different upgrades and 1 faction "
                         "initiative, 180 days after it last changed).",
    "ask_for_faction_post": " ask_for_faction_post asks the ally who holds the post for it (the "
                            "same conditions; the ally answers yes or no).",
    "operations_priority": " operations_priority sets how your operations rank for equipment "
                           "(priority).",
    "appoint_post_advisor": " appoint_post_advisor puts one of your advisors who are not hired in a "
                            "faction intelligence post you hold, spy_master included, in place of "
                            "the one there (post, advisor; intelligence_agency lists who may; free).",
    "leave_faction_post": " leave_faction_post gives up a post you hold (post), with the advisor in it "
                          "and the operative slot it gives; anyone in the faction may then take it.",
}


def _description(kind: str, live: bool = False) -> str:
    description = _sources()[kind][0]
    if live and kind in LIVE_NOTES:
        description += LIVE_NOTES[kind]
    if kind == "diplomacy_act":
        description += (" (No declare_war: justify a war goal with justify_war_goal and let the "
                        "game's AI declare through set_ai_directive.)")
    if kind == "run_agency":
        closed = _removed(kind).get("action", {})
        description += "".join(text for action, text in SPY_MASTER_NOTES.items() if action not in closed)
    if kind == "dismantle_faction":
        description += " Permanent: confirm must be true."
    from . import live_routes

    for arg, values in live_routes.withheld_values(kind).items():
        description += "".join(f" Not in this game ({arg} {value}): {why}."
                               for value, why in values.items())
    return playset_text.fit(description)


# --- validation ------------------------------------------------------------------------------

_TYPES: dict[str, type | tuple[type, ...]] = {
    "string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list,
    "object": dict, "null": type(None)}
_ARTICLE = {"object": "an object", "array": "a list", "integer": "an integer", "string": "a string",
            "number": "a number", "boolean": "true or false", "null": "null"}


def _type_name(value) -> str:
    if isinstance(value, bool):
        return "true or false"
    for name in ("string", "integer", "number", "array", "object"):
        if isinstance(value, _TYPES[name]):
            return _ARTICLE[name]
    return "null" if value is None else type(value).__name__


def _is(value, expected: str) -> bool:
    if expected in ("integer", "number") and isinstance(value, bool):
        return False
    if expected == "integer" and isinstance(value, float) and value.is_integer():
        return True
    py = _TYPES.get(expected)
    return py is not None and isinstance(value, py)


def shape(schema: dict, depth: int = 0) -> str:
    """A schema in one short line: ``{technology: string, level: "first"|"clear", note?: string}``."""
    if not isinstance(schema, dict):
        return "any"
    if "const" in schema:
        return json.dumps(schema["const"])
    if "enum" in schema:
        values = [json.dumps(v) for v in schema["enum"]]
        return "|".join(values[:12]) + ("|..." if len(values) > 12 else "")
    kind = schema.get("type")
    if isinstance(kind, list):
        return " or ".join(shape({**schema, "type": k}, depth) for k in kind)
    if kind == "object" or "properties" in schema:
        props = schema.get("properties") or {}
        extra = schema.get("additionalProperties")
        if not props and isinstance(extra, dict):
            return "{<key>: " + shape(extra, depth + 1) + "}"
        if depth > 2:
            return "{...}"
        required = set(schema.get("required") or [])
        parts = [f"{k}{'' if k in required else '?'}: {shape(v, depth + 1)}" for k, v in props.items()]
        return "{" + ", ".join(parts) + "}"
    if kind == "array":
        return "[" + shape(schema.get("items") or {}, depth + 1) + "]"
    if kind in ("integer", "number"):
        low, high = schema.get("minimum"), schema.get("maximum")
        if low is not None and high is not None:
            return f"{kind} {low:g}..{high:g}"
        if low is not None:
            return f"{kind} >= {low:g}"
        if high is not None:
            return f"{kind} <= {high:g}"
    return str(kind or "any")


def check(value, schema: dict, path: str = "") -> list[str]:
    """Problems with ``value`` against ``schema`` (the JSON Schema subset the orders use), each
    naming the path and what was expected. Empty means valid."""
    where = path or "arguments"
    if not isinstance(schema, dict) or not schema:
        return []
    kind = schema.get("type")
    if kind:
        allowed = kind if isinstance(kind, list) else [kind]
        if not any(_is(value, k) for k in allowed):
            return [f"{where}: expected {shape(schema)}, got {_type_name(value)}"
                    + (f" {json.dumps(value)[:40]}" if isinstance(value, (str, int, float))
                       and not isinstance(value, bool) else "")]
    if "const" in schema and value != schema["const"]:
        return [f"{where}: must be {json.dumps(schema['const'])}, got {json.dumps(value)[:40]}"]
    if "enum" in schema and value not in schema["enum"]:
        close = difflib.get_close_matches(str(value), [str(v) for v in schema["enum"]], n=1)
        hint = f" (did you mean {close[0]!r}?)" if close else ""
        return [f"{where}: {json.dumps(value)[:40]} is not one of {shape({'enum': schema['enum']})}"
                + hint]
    errors: list[str] = []
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{where}: {value:g} is below the minimum {schema['minimum']:g}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{where}: {value:g} is above the maximum {schema['maximum']:g}")
    if isinstance(value, str):
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{where}: longer than {schema['maxLength']} characters")
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{where}: shorter than {schema['minLength']} characters")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{where}: {value[:40]!r} does not match {schema['pattern']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{where}: needs at least {schema['minItems']} item(s), got {len(value)}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{where}: at most {schema['maxItems']} item(s), got {len(value)}")
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(value):
                errors += check(item, schema["items"], f"{where}[{i}]")
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        prefix = f"{path}." if path else ""
        if "minProperties" in schema and len(value) < schema["minProperties"]:
            errors.append(f"{where}: needs at least {schema['minProperties']} field(s); expected "
                          f"{shape(schema)}")
        for name in schema.get("required") or []:
            if name not in value:
                errors.append(f"{prefix}{name}: missing (required, {shape(props.get(name, {}))})")
        extra = schema.get("additionalProperties", True)
        for name, item in value.items():
            if name in props:
                errors += check(item, props[name], f"{prefix}{name}")
            elif extra is False:
                close = difflib.get_close_matches(str(name), list(props), n=1)
                hint = f" (did you mean {close[0]!r}?)" if close else ""
                errors.append(f"{prefix}{name}: unknown field{hint}; the fields are "
                              f"{', '.join(props) or '(none)'}")
            elif isinstance(extra, dict):
                errors += check(item, extra, f"{prefix}{name}")
    return errors


def coerce(value, schema: dict):
    """``value`` with the harmless mismatches a model makes put right: a number where the schema
    wants a string id (``state: 219``), a whole-number string or float where it wants an integer,
    ``"true"``/``"false"`` for a boolean. Anything else is left for ``check`` to refuse."""
    if not isinstance(schema, dict):
        return value
    kind = schema.get("type")
    kinds_ = kind if isinstance(kind, list) else [kind] if kind else []
    if isinstance(value, dict):
        props = schema.get("properties") or {}
        extra = schema.get("additionalProperties")
        return {k: coerce(v, props.get(k) or (extra if isinstance(extra, dict) else {}))
                for k, v in value.items()}
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [coerce(v, schema["items"]) for v in value]
    if any(_is(value, k) for k in kinds_) and not (
            "integer" in kinds_ and isinstance(value, float)):
        return value
    if "string" in kinds_ and isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if "integer" in kinds_:
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
            return int(value.strip())
    if "number" in kinds_ and isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return value
    if "boolean" in kinds_ and isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    return value


def _cannot_do_reason(kind: str) -> str:
    from . import hooks

    hooks.load()
    order = hooks.ORDERS.get(kind)
    if order is None:
        return "it cannot be ordered"
    try:
        order.fn({}, "TAG", None)
    except ValueError as exc:
        return str(exc)
    return order.description


_TOOL_PREFIX = re.compile(r"^mcp__[A-Za-z0-9_-]+?__(?=[A-Za-z])")


def strip_tool_prefix(kind):
    """``kind`` without a leading ``mcp__<server>__``: the model sees its tools as
    ``mcp__hoi4__production_target`` and now and then writes that as an order kind (rehearsal 1,
    nine production_target refusals in one turn). Anything that is not a string comes back as is."""
    return _TOOL_PREFIX.sub("", kind.strip()) if isinstance(kind, str) else kind


def validate(kind: str, args) -> list[str]:
    """Why ``args`` cannot be an order of ``kind`` (empty: the shape is right; the compile still
    checks the values against the game). Every message names the field and the expected shape."""
    kind = strip_tool_prefix(kind)
    sources = _sources()
    if kind in CANNOT_DO:
        return [f"{kind} cannot be ordered: {_cannot_do_reason(kind)} (reference/cannot_do.md)"]
    if kind not in sources:
        close = difflib.get_close_matches(str(kind), list(sources), n=3)
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        return [f"{kind!r} is not an order kind.{hint} The kinds are in reference/orders.md."]
    schema = order_schema(kind)
    if args is None:
        args = {}
    if not isinstance(args, dict):
        return [f"arguments: expected an object {shape(schema)}, got {_type_name(args)}"]
    for arg, removed in _removed(kind).items():
        if args.get(arg) in removed:
            return [f"{arg}: {args[arg]!r} cannot be ordered: {removed[args[arg]]}"]
    errors = check(args, schema)
    if errors:
        errors.append(f"expected: {kind} {shape(schema)}")
    return errors


# --- tool specs ------------------------------------------------------------------------------

def _timing(live: bool) -> str:
    return ("takes effect within a second or two, a few game hours at high speed (live channel)"
            if live else "takes effect at next launch, rule checked hourly")


def timing_text(kind: str | None, *, channel_on: bool, ready: bool, conditional: bool = False) -> str:
    """When an order (or a rule) takes effect, as the model is told: the route table's words
    while the live channel is configured (live_routes.text), the launch otherwise."""
    if not channel_on:
        return _timing(False)
    from . import live_routes

    if kind is None:
        return (live_routes.CONDITIONAL_TEXT if conditional
                else live_routes.LIVE_TEXT if ready else live_routes.QUEUED_TEXT)
    return live_routes.text(kind, conditional, ready=ready)


def hidden_text(hidden: dict[str, str]) -> str:
    if not hidden:
        return ""
    return (" Not available while the game runs: "
            + "; ".join(f"{k} ({why})" for k, why in sorted(hidden.items())) + ".")


def _profile_kinds(profile) -> list[str]:
    """The order kinds a control profile (control_profile.Profile, #641) offers; every kind
    without one."""
    if profile is None:
        return kinds()
    return [k for k in kinds() if profile.refusal(k) is None]


def _meta_specs(tag: str, live: bool = False, profile=None) -> list[ToolSpec]:
    from . import live_routes

    item = ORDER_ITEM
    note = ""
    if live or profile is not None:
        # #349: while the live channel is configured, the kinds that cannot reach a running game
        # are not offered (the list does not change while the channel locates: config, not state).
        # #641: nor the kinds of a domain the control profile leaves to the game's AI.
        offered = [k for k in _profile_kinds(profile) if not live or live_routes.is_live(k)]
        item = copy.deepcopy(ORDER_ITEM)
        item["properties"]["name"] = {"type": "string", "enum": offered,
                                      "description": "The order kind."}
        if live:
            note = hidden_text(live_routes.hidden(_profile_kinds(profile)))
    return [
        ToolSpec("add_rule",
                 f"Add a rule to {tag}'s plan, or replace the rule with this id: when the condition "
                 "holds, the orders run (each order is {name, arguments}, as the order tools take "
                 "them). Every order is checked now; the rule is staged only if all of them "
                 "compile, otherwise the refusals come back for you to fix. A staged rule is not "
                 "done: it takes effect when the game picks it up." + note,
                 {"type": "object",
                  "properties": {"id": {"type": "string", "pattern": _RULE_ID,
                                        "description": "letters, digits and _, up to 40"},
                                 "when": CONDITION,
                                 "every_weeks": {"type": "integer", "minimum": 1, "maximum": 52,
                                                 "description": "Run again every N weeks while the "
                                                                "condition holds."},
                                 "do": {"type": "array", "items": item, "minItems": 1},
                                 "why": {"type": "string"}},
                  "required": ["id", "do"], "additionalProperties": False}),
        ToolSpec("drop_rule", f"Take rules out of {tag}'s plan by id: id=<one id>, or ids=[...] for "
                              "several in one call (each answered on its own line).",
                 {"type": "object", "properties": {"id": {"type": "string"},
                                                   "ids": {"type": "array", "items": {"type": "string"},
                                                           "minItems": 1, "maxItems": 40}},
                  "required": [], "additionalProperties": False}),
        ToolSpec("plan", f"{tag}'s plan: the rules in force, the ones staged or dropped this turn, "
                         "what was refused, and when changes take effect.",
                 {"type": "object", "properties": {}, "required": [], "additionalProperties": False}),
        ToolSpec("look", "Open a file of the tree or a game screen: view=file id=<path> (a page: "
                         "you/army.md#2; a country: GER), find id=<word> (searches every file), "
                         "changes, events, or a screen (divisions, battles, fronts, state id=<state "
                         "number>, country id=<TAG>, odds, focus <id>, event <id>, the plugin views). "
                         "The tree's files can also be Read directly. view=now asks the running "
                         "game itself (live, seconds old): id=<state id or name, p<province>, TAG, "
                         "front, map, me, coast (coastal states with none of your divisions, "
                         "divisions off the front, front states fewest first), or a screen name>; "
                         "facets narrows it. The answer gives its "
                         "as-of and where it came from. Each turn the harness already looks up the "
                         "states and countries the conversation names, and a line naming one is "
                         "checked against the game before it is sent.",
                 {"type": "object", "properties": {
                     "view": {"type": "string",
                              "description": "file, find, changes, events, now, or a screen"},
                     "id": {"type": "string", "description": "the path, word, state number or tag"},
                     "facets": {"type": "array", "items": {"type": "string"},
                                "description": "view=now only: e.g. control, divisions, buildings, "
                                               "occupation (a state); politics, army, industry, "
                                               "territory, war (a country)"}},
                  "required": ["view"], "additionalProperties": False}),
        ToolSpec("say", "Have a message reach a country by a game event when a condition holds "
                        "(a promise kept at the right hour, a warning). Staged like a rule.",
                 {"type": "object", "properties": {"id": {"type": "string", "pattern": _RULE_ID},
                                                   "to": {"type": "string"},
                                                   "title": {"type": "string"},
                                                   "text": {"type": "string"}, "when": CONDITION},
                  "required": ["id", "to", "text"], "additionalProperties": False}),
    ]


WATCH = ToolSpec(
    "watch",
    "Keep something fresh without asking (#496): the harness looks at each watched subject live "
    "on its cadence and keeps the answers, each with its as-of, in views/watch.md. action=add "
    "subject=<what look view=now id= takes> every_hours=<game hours> (facets narrow it; id names "
    "it), action=remove id=<id>, action=list. The list is yours to change and is kept across "
    "restarts; the front and your top bar are on it daily until you remove them. The budget per "
    "game day is in every answer.",
    {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["add", "remove", "list"]},
        "subject": {"type": "string", "description": "a state id or name, several (comma-separated), "
                                                     "p<province>, a TAG, front, map or me"},
        "every_hours": {"type": "integer", "minimum": 1, "maximum": 720},
        "facets": {"type": "array", "items": {"type": "string"}},
        "id": {"type": "string", "pattern": "^[a-z0-9_-]{1,32}$"}},
     "required": ["action"], "additionalProperties": False})


GAME_CLOCK = ToolSpec(
    "game_clock",
    "The game's clock. It is offered only when no person owns the clock. action=status (paused or "
    "running, and the speed), action=pause seconds=<1-600> (the game runs again by itself after "
    "that, or on resume), action=resume, action=set_speed speed=<1 slowest .. 5>. It acts at once, "
    "not through a rule. Measured speeds: 1 = 0.5, 2 = 1.6, 3 = 3.2, 4 = 5.4, 5 = 9.0 game hours a "
    "second. When the harness holds the game for a turn (every turn, only urgent ones, or never: "
    "this game's pause setting) it pauses it until the turn's orders are applied and runs it at "
    "speed 1 while they are delivered. Whether pause is yours at all is the same setting: a pause "
    "it does not allow is refused with the reason, and status and set_speed still work. Resume is "
    "refused while any country decides. "
    "While the game is paused no order reaches it: a pause you ask for also holds your own orders "
    "until it ends.",
    {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["status", "pause", "resume", "set_speed"]},
        "speed": {"type": "integer", "minimum": 1, "maximum": 5},
        "seconds": {"type": "integer", "minimum": 1, "maximum": 600}},
     "required": ["action"], "additionalProperties": False})


def _front_intent_spec() -> ToolSpec:
    from . import front_intent

    return ToolSpec(front_intent.TOOL["name"], front_intent.TOOL["description"],
                    front_intent.TOOL["parameters"])


#: The front intent tool (#530): hold, attack, pull back, reserve, move N divisions.
FRONT_INTENT = _front_intent_spec()


def _front_intent_for(profile) -> ToolSpec:
    """front_intent as offered: without unit micro (micro=ai, the play-ai default) its text
    promises no unit orders."""
    from . import control_profile, front_intent

    if profile is None or profile.levels.get("micro") == control_profile.COMMAND:
        return FRONT_INTENT
    tool = front_intent.tool_for(False)
    return ToolSpec(tool["name"], tool["description"], tool["parameters"])


CHECK_ORDER = ToolSpec(
    "check_order",
    "Check one order without staging it: {name, arguments}. Returns accepted (with its political "
    "power cost) or the reason it is refused.",
    {"type": "object", "properties": {"name": {"type": "string"}, "arguments": {"type": "object"}},
     "required": ["name"], "additionalProperties": False})


def order_specs(tag: str, live: bool = False, clock: bool = False, profile=None) -> list[ToolSpec]:
    """The planner's tools: add_rule, drop_rule, plan, look, say, check_order, the goal reviews
    (goal_review, #510), and one per order kind (which checks and compiles the order; it does not
    stage it). ``live``: the live channel is configured, so the kinds with no live route are left
    out (live_routes). ``clock``: the harness owns the game clock and the command DLL is
    configured, so game_clock is offered (never when a person owns the clock, #481). ``profile``
    (control_profile.Profile, #641): a domain it leaves to the game's AI gets no tool, and
    front_intent and game_clock follow their domains (fronts, timing)."""
    from . import goal_review, live_routes, surface_ops
    from .prod_ledger import WATCH_TOOL as PRODUCTION_WATCH

    def wanted(tool: str) -> bool:
        return profile is None or profile.tool_offered(tool)

    fronts = [_front_intent_for(profile)] if wanted(FRONT_INTENT.name) else []
    specs = (_meta_specs(tag, live, profile) + [CHECK_ORDER, *goal_review.SPECS, PRODUCTION_WATCH]
             + ([WATCH, *fronts] if live else [])
             + ([GAME_CLOCK] if clock and wanted(GAME_CLOCK.name) else []))
    for kind in _profile_kinds(profile):
        if live and not live_routes.is_live(kind):
            continue
        offer = surface_ops.offer_text(tag) if kind == surface_ops.ORDER else ""
        specs.append(ToolSpec(kind, _description(kind, live) + offer + " Checks the order and returns what "
                              "it compiles to; it does not run it: put it in add_rule.",
                              order_schema(kind)))
    return specs


def chat_specs(tag: str, live: bool = False, clock: bool = False, profile=None) -> list[ToolSpec]:
    """The chat's tools: few, so the tool block stays small and the reply fast."""
    from . import goal_review

    clock = clock and (profile is None or profile.tool_offered(GAME_CLOCK.name))
    return (_meta_specs(tag, live, profile)[:3] + [CHECK_ORDER, *goal_review.SPECS]
            + ([GAME_CLOCK] if clock else []))


def to_mcp(specs: Iterable[ToolSpec]) -> list[dict]:
    return [{"name": s.name, "description": s.description, "inputSchema": s.parameters} for s in specs]


def to_sdk(specs: Iterable[ToolSpec], cache_prefix: bool = True) -> list[dict]:
    from .agent.llm.anthropic_provider import wire_tools

    return wire_tools(list(specs), cache_prefix)


# --- the host: compile, stage, report --------------------------------------------------------


@dataclass
class Outcome:
    text: str
    is_error: bool = False
    data: dict = field(default_factory=dict)


def _normalise(result) -> tuple[bool, float, list[str], str]:
    """``(accepted, pp_cost, lines, reason)`` from a compile_fn result."""
    if not isinstance(result, dict):
        return False, 0.0, [], f"the compiler returned {type(result).__name__}, not a result"
    refused = result.get("refused")
    if refused or result.get("accepted") is False:
        reason = result.get("reason") or (refused if isinstance(refused, str) else "") or "refused"
        return False, 0.0, [], str(reason)
    return True, float(result.get("pp_cost") or 0.0), list(result.get("lines") or []), ""


#: The longest a ``look`` holds the tool server (#631). A look can wait on a save read or a
#: world tree build (their locks, or a first parse of the save): past this it is answered "not
#: ready" and the read goes on in its own thread, so the same look later takes its result.
LOOK_BOUND_S = 20.0
#: #1572: a tool call slower than this says in the log where its seconds went.
SLOW_TOOL_S = 2.0
#: #1612: the tools whose arguments go to the log whole (up to this many characters): what the
#: model staged, dropped or changed in its plan. U1599A's grade could not quote the rule SOV's
#: model wrote for wing 551 (rule air_fix): only the staging's summary was kept.
PLAN_TOOLS = ("add_rule", "drop_rule")
ARGS_LOG_CHARS = 6000
#: How many looks keep their last answer for a look the bound stops (#637).
LAST_LOOKS = 64

#: Looks answered by the live game, not from the save: they have caps of their own and run here
#: (the screen they fall back to is bounded by the responder).
LIVE_VIEWS = ("now", "live")

#: How long the turn engine waits for a call still running when a turn reached its deadline.
SETTLE_S = LOOK_BOUND_S + 10.0
#: Tools that stage nothing and run outside ToolHost's lock (#675): a look reading a save for
#: minutes must not queue the next add_rule behind it.
UNLOCKED_TOOLS = ("look",)


class ToolHost:
    """The harness side of the tools for one country: checks, compiles, stages, reports.

    ``compile_fn(tag, order) -> {accepted, pp_cost, lines} | {refused, reason}`` is the turn
    engine's (baked._order behind it). ``plan`` is the plan in force (``plan_fn`` returns it fresh
    each call instead), ``look_fn(view, id) -> dict | str`` opens a view, ``say_fn(tag, rule) ->
    dict`` compiles a say rule, ``condition_fn(when) -> None`` raises ValueError for a bad
    condition, ``live`` (or a callable) says whether the live channel is up."""

    def __init__(self, tag: str, compile_fn: Callable[[str, dict], dict], *,
                 plan: dict | None = None, plan_fn: Callable[[], dict] | None = None,
                 look_fn: Callable[[str, str | None], object] | None = None,
                 watch=None,
                 say_fn: Callable[[str, dict], dict] | None = None,
                 condition_fn: Callable[[object], object] | None = None,
                 live: bool | Callable[[], bool] = False, look_chars: int = 40000,
                 log: Callable[[str], None] | None = None, channel_on: bool | None = None,
                 rule_check: Callable[[dict], str | None] | None = None,
                 review_fn: Callable[[str, dict], tuple[bool, str]] | None = None):
        self.tag = tag.upper()
        self.compile_fn = compile_fn
        self.plan_in_force = plan or {"rules": []}
        self.plan_fn = plan_fn
        self.look_fn = look_fn
        #: watch.WatchList (#496), when the live channel is configured.
        self.watch = watch
        #: front_intent.FrontDesk (#530), when the live channel is configured.
        self.fronts = None
        self.say_fn = say_fn
        self.condition_fn = condition_fn if condition_fn is not None else _baked_condition
        self.live = live
        #: ``--live-channel`` is configured (#349): hidden kinds are refused and the timing text
        #: is the route table's.
        self.channel_on = bool(channel_on)
        #: ``rule_check(rule) -> reason | None``: why a conditional rule cannot be held live.
        self.rule_check = rule_check
        #: ``review_fn(tool, args) -> (ok, text)``: the goal review tools (goal_review, #510).
        self.review_fn = review_fn
        #: ``production_fn(args) -> (ok, text)``: production_watch, the model's own production
        #: alerts (prod_ledger.Ledger.tool, #570). None: not in this session.
        self.production_fn = None
        #: ``controls_fn(state) -> True / False / None``: whether the country holds the state now
        #: (False: it held it and lost it; None: unknown). Flags orders aimed at a lost state (#516).
        self.controls_fn: Callable[[int], bool | None] | None = None
        #: ``clock_fn(args) -> (ok, text)``: the game_clock tool (clock.ClockTool.call, #481). Set
        #: only when the harness owns the clock; None means the tool is neither offered nor run.
        self.clock_fn: Callable[[dict], tuple[bool, str]] | None = None
        #: control_profile.Profile (#641): the domains the LLM owns. None: every order is offered.
        self.profile = None
        self.look_chars = look_chars
        self._log = log or (lambda message: None)
        self._lock = threading.Lock()
        #: Counts reset(): a call that began in an earlier turn is not staged in this one (#675).
        self.turn = 0
        self.look_bound_s = LOOK_BOUND_S
        #: What the look made in this thread spent on its answer and on its text (``_record``).
        self._spent = threading.local()
        #: Looks still running past the bound: key -> (thread, result box).
        self._looking: dict[tuple, tuple[threading.Thread, dict]] = {}
        #: Guards ``_looking``: looks run outside ``_lock`` and may overlap (#675).
        self._look_lock = threading.Lock()
        #: The last answer of each look the bound let through: key -> (result, monotonic time).
        #: A look the bound stops while a save is read answers with it, marked (#637).
        self._last_looks: dict[tuple, tuple[object, float]] = {}
        #: (tool, seconds until its reply was ready) since the last ``take_timings`` (#631).
        self._timings: list[tuple[str, float]] = []
        self.reset()

    def take_timings(self) -> list[tuple[str, float]]:
        """The reply times since the last take, and forget them."""
        out, self._timings = self._timings, []
        return out

    def settled_changes(self, timeout: float = SETTLE_S) -> tuple[dict, list[str]]:
        """``(changes(), refused)`` once a call still running has finished (#631): a turn that
        reached its deadline can end while its last add_rule is still being checked. Past
        ``timeout`` the changes are what is staged by then."""
        held = self._lock.acquire(timeout=timeout)
        try:
            return self.changes(), list(self.refused)
        finally:
            if held:
                self._lock.release()

    def reset(self) -> None:
        """Forget what this turn staged (after the turn engine took ``changes()``)."""
        self.turn = getattr(self, "turn", 0) + 1
        self.staged: dict[str, dict] = {}
        self.dropped: list[str] = []
        self.says: dict[str, dict] = {}
        self.refused: list[str] = []
        self.calls: list[tuple[str, dict, Outcome]] = []

    def is_live(self) -> bool:
        return bool(self.live() if callable(self.live) else self.live)

    def changes(self) -> dict:
        """What this turn staged: ``{"rules": [...], "drop": [...], "say": [...]}`` for
        baked.merge_rules and the say compiler."""
        return {"rules": list(self.staged.values()), "drop": list(self.dropped),
                "say": list(self.says.values())}

    def call(self, name: str, args, *, sent: float | None = None,
             deadline: float | None = None) -> Outcome:
        """One tool call. ``sent`` (``time.time()`` of the caller, same machine): the reply time
        then counts from the request leaving the MCP process, so a harness too busy to pick the
        request up shows too (#631). ``deadline`` (``time.time()``): when the caller gives up on
        the reply; a call that reaches the lock after it, or after the turn it was sent in ended
        (``reset``), is not run, so nothing is staged behind the model's back (#675). A ``look``
        stages nothing and does not take the lock: a slow save read never holds up a staging
        call."""
        queued = max(0.0, time.time() - sent) if sent is not None else 0.0
        started = time.monotonic()
        turn = self.turn
        if strip_tool_prefix(name) in UNLOCKED_TOOLS:
            outcome = self._run(name, args)
            with self._lock:
                return self._record(name, args, outcome, queued + time.monotonic() - started, queued)
        with self._lock:
            if self.turn != turn:
                outcome = Outcome(f"{name} not run: the turn it was sent in has ended; nothing "
                                  "was staged", True)
            elif deadline is not None and time.time() > deadline:
                outcome = Outcome(f"{name} not run: its caller stopped waiting for the reply; "
                                  "nothing was staged", True)
            else:
                outcome = self._run(name, args)
            return self._record(name, args, outcome, queued + time.monotonic() - started, queued)

    def _run(self, name: str, args) -> Outcome:
        try:
            return self._call(name, args if args is not None else {})
        except Exception as exc:  # noqa: BLE001 - a tool must answer, never kill the loop
            return Outcome(f"{name} failed inside the harness ({type(exc).__name__}: {exc}); "
                           "nothing was staged", True)

    def _record(self, name: str, args, outcome: Outcome, took: float, queued: float = 0.0) -> Outcome:
        """Under ``_lock``: the call's row, its reply time and its log line. A slow call gets a
        second line (#1572): the seconds before it was taken up, and for a look the seconds of
        its answer and of its text."""
        self.calls.append((name, args, outcome))
        self._timings.append((strip_tool_prefix(name), took))
        self._log(f"tool {name}: {'refused' if outcome.is_error else 'ok'} in {took:.2f} s: "
                  f"{outcome.text[:160]}")
        if strip_tool_prefix(name) in PLAN_TOOLS:
            try:
                text = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
            except (TypeError, ValueError):
                text = repr(args)
            cut = "" if len(text) <= ARGS_LOG_CHARS else f" ... ({len(text)} characters in all)"
            self._log(f"tool {name}: as the model gave it: {text[:ARGS_LOG_CHARS]}{cut}")
        if took >= SLOW_TOOL_S:
            parts = [f"{queued:.2f} s before the call was taken up"]
            spent = getattr(self._spent, "look", None) if strip_tool_prefix(name) == "look" else None
            if spent:
                parts += [f"{seconds:.2f} s {what}" for what, seconds in spent]
            self._log(f"tool {name}: where its {took:.2f} s went: " + ", ".join(parts))
        self._spent.look = None
        return outcome

    def _call(self, name: str, args) -> Outcome:
        if not isinstance(args, dict):
            return Outcome(f"{name}: arguments must be an object", True)
        name = strip_tool_prefix(name)
        handlers = {"add_rule": self._add_rule, "drop_rule": self._drop_rule, "plan": self._plan,
                    "look": self._look, "say": self._say, "check_order": self._check_order,
                    "watch": self._watch, "front_intent": self._front_intent}
        if name in handlers:
            # checked against the schema without the live enum, so a hidden kind is refused by
            # compile_order with its reason, not by a bare "not one of"
            meta = {s.name: s for s in _meta_specs(self.tag) + [CHECK_ORDER, WATCH, FRONT_INTENT]}
            errors = check(args, meta[name].parameters)
            if errors:
                return Outcome(f"{name} refused: " + "; ".join(errors)
                               + f". Expected: {name} {shape(meta[name].parameters)}", True)
            return handlers[name](args)
        if name == GAME_CLOCK.name:
            if self.profile is not None and not self.profile.tool_offered(name):
                return Outcome("game_clock refused: " + self.profile.refusal(name), True)
            if self.clock_fn is None:
                return Outcome("game_clock is not available: a person owns the game clock, or the "
                               "command DLL is not part of this session", True)
            errors = check(args, GAME_CLOCK.parameters)
            if errors:
                return Outcome("game_clock refused: " + "; ".join(errors)
                               + f". Expected: game_clock {shape(GAME_CLOCK.parameters)}", True)
            ok, text = self.clock_fn(args)
            return Outcome(text if ok else f"game_clock refused: {text}", not ok)
        from . import goal_review
        from .prod_ledger import WATCH_TOOL as PRODUCTION_WATCH

        if name == PRODUCTION_WATCH.name:
            errors = check(args, PRODUCTION_WATCH.parameters)
            if errors:
                return Outcome(f"{name} refused: " + "; ".join(errors)
                               + f". Expected: {name} {shape(PRODUCTION_WATCH.parameters)}", True)
            if self.production_fn is None:
                return Outcome(f"{name} is not available in this session", True)
            ok, text = self.production_fn(args)
            return Outcome(text if ok else f"{name} refused: {text}", not ok)
        if name in goal_review.NAMES:
            spec = {s.name: s for s in goal_review.SPECS}[name]
            errors = check(args, spec.parameters)
            if errors:
                return Outcome(f"{name} refused: " + "; ".join(errors)
                               + f". Expected: {name} {shape(spec.parameters)}", True)
            if self.review_fn is None:
                return Outcome(f"{name} is not available in this session", True)
            ok, text = self.review_fn(name, args)
            return Outcome(text if ok else f"{name} refused: {text}", not ok)
        return self._order_tool(name, args)

    def compile_order(self, order: dict) -> tuple[bool, str, dict]:
        """``(accepted, text, data)`` for one ``{name, arguments}``: validated, then compiled."""
        if not isinstance(order, dict) or not isinstance(order.get("name"), str):
            return False, 'an order is {"name": <kind>, "arguments": {...}}', {}
        kind, args = strip_tool_prefix(order["name"]), order.get("arguments")
        if args is None:
            args = {}
        why = (self.profile.refusal(kind, args if isinstance(args, dict) else None)
               if self.profile is not None else None)
        if why:
            return False, f"{kind} refused: {why}", {"refused": True, "reason": why}
        if self.channel_on:
            from . import live_routes

            found = live_routes.route_order(kind, args if isinstance(args, dict) else None)
            if isinstance(found, live_routes.Hidden) and kind in _sources():
                return False, (f"{kind} refused: not available while the game runs: "
                               f"{found.reason}"), {"refused": True}
        if kind in _sources() and kind not in CANNOT_DO and isinstance(args, dict):
            args = coerce(args, order_schema(kind))
        errors = validate(kind, args)
        if errors:
            return False, f"{kind} refused: " + "; ".join(errors), {"refused": True}
        try:
            result = self.compile_fn(self.tag, {"name": kind, "arguments": args})
        except Exception as exc:  # noqa: BLE001 - the compiler's crash is a refusal, with its words
            text = str(exc) if isinstance(exc, ValueError) else f"{type(exc).__name__}: {exc}"
            return False, f"{kind} refused: {text}", {"refused": True}
        accepted, cost, lines, reason = _normalise(result)
        if not accepted:
            return False, f"{kind} refused: {reason}", {"refused": True, "reason": reason}
        price = (f"costs {cost:g} political power (the rule waits until you have it); "
                 if cost else "")
        if self.channel_on and kind in ("production_target", "construction_target") \
                and not args.get("clear"):
            from . import production

            asked = args.get("factories" if kind == "production_target" else "count")
            edges = production.BAND_EDGES if kind == "production_target" else production.BUILDING_EDGES
            try:
                held = production.held_at(int(asked), edges)
                if held != int(asked):
                    price += f"held at {held} (asked {int(asked)}) while the game runs; "
            except (TypeError, ValueError):
                pass
        # ``order`` is what was checked and compiled (coerced): the rule stores this, not the raw input
        return True, f"{kind} accepted: {price}{len(lines)} effect line(s)", {
            "accepted": True, "pp_cost": cost, "lines": lines,
            "order": {"name": kind, "arguments": args}}

    def _order_tool(self, kind: str, args: dict) -> Outcome:
        ok, text, data = self.compile_order({"name": kind, "arguments": args})
        if not ok:
            self.refused.append(text)
            return Outcome(text + ". Nothing was staged.", True, data)
        return Outcome(f"{text}. Checked only, not staged: put it in add_rule; then "
                       f"{self._when(kind)}.", False, data)

    def _when(self, kind: str | None, conditional: bool = False) -> str:
        if not self.channel_on:
            return f"it {_timing(self.is_live())}"
        return timing_text(kind, channel_on=True, ready=self.is_live(), conditional=conditional)

    def _check_order(self, args: dict) -> Outcome:
        return self._order_tool(args["name"], args.get("arguments") or {})

    def _add_rule(self, args: dict) -> Outcome:
        rid = args["id"]
        if str(rid).startswith("goal_review__"):
            # the id the live-rule judge holds a goal review under (goal_review.RULE_PREFIX)
            return Outcome(f"rule {rid} refused: ids starting goal_review__ are the harness's "
                           "own for goal reviews; pick another id", True,
                           {"refused": True, "problems": ["reserved id"]})
        when = args.get("when", {"always": True})
        problems: list[str] = []
        try:
            self.condition_fn(when)
        except ValueError as exc:
            problems.append(f"when: {exc}")
        accepted: list[str] = []
        compiled: list[dict] = []
        for i, order in enumerate(args["do"]):
            ok, text, data = self.compile_order(order)
            (accepted if ok else problems).append(f"do[{i}] {text}")
            if ok:
                compiled.append(data["order"])
        if problems:
            self.refused += [f"rule {rid}: {p}" for p in problems]
            return Outcome(f"rule {rid} refused, nothing was staged:\n- " + "\n- ".join(problems)
                           + "\nFix these and call add_rule again.", True,
                           {"refused": True, "problems": problems})
        rule = {k: args[k] for k in ("id", "when", "every_weeks", "why") if k in args}
        conditional = bool(rule.get("every_weeks")) or rule.get("when", {"always": True}) not in (
            {"always": True}, {}, None, [])
        if self.channel_on and conditional and self.rule_check is not None:
            why = self.rule_check({**rule, "do": compiled})
            if why:
                self.refused.append(f"rule {rid}: {why}")
                return Outcome(f"rule {rid} refused, nothing was staged: {why}. While the game "
                               "runs, a rule's condition is checked by the harness; use the "
                               "conditions in reference/conditions.md.", True,
                               {"refused": True, "problems": [why]})
        # the orders as checked; every_weeks as the whole number compile_plan demands (2.0 -> 2)
        rule["do"] = compiled
        if "every_weeks" in rule:
            rule["every_weeks"] = int(rule["every_weeks"])
        self.staged[rid] = rule
        if rid in self.dropped:
            self.dropped.remove(rid)
        if self.channel_on:
            kinds_ = sorted({o["name"] for o in compiled})
            when = self._when(kinds_[0] if len(kinds_) == 1 else None, conditional)
            tail = f"\nIt is not done yet: {when}."
        else:
            tail = f"\nIt is not done yet: it {_timing(self.is_live())}."
        return Outcome(f"rule {rid} staged ({len(accepted)} order(s)):\n- " + "\n- ".join(accepted)
                       + tail, False, {"staged": rid})

    def stage(self, answer: dict) -> list[Outcome]:
        """Stage a structured answer's ``rules`` and ``drop`` (CHAT_SCHEMA / PLAN_SCHEMA) through
        add_rule and drop_rule, so they get the same checks as the tool path.

        Required call site: the structured schemas let any order arguments through (ORDER_ITEM),
        and ``baked.compile_plan`` does not check the order schemas (dismantle_faction without
        ``confirm: true`` compiles). Never hand ``answer["rules"]`` to compile_plan or merge_rules
        directly: call ``host.stage(answer)`` and pass ``host.changes()`` on. A refused rule is not
        staged; its reason is in the returned outcomes and in ``self.refused``."""
        outcomes: list[Outcome] = []
        if not isinstance(answer, dict):
            return [Outcome("the answer is not an object", True)]
        rules = answer.get("rules") or []
        for rule in rules if isinstance(rules, list) else [rules]:
            outcome = self.call("add_rule", rule)
            if outcome.is_error and not (outcome.data or {}).get("refused"):
                self.refused.append(outcome.text)
            outcomes.append(outcome)
        drops = answer.get("drop") or []
        for rid in drops if isinstance(drops, list) else [drops]:
            outcomes.append(self.call("drop_rule", {"id": rid}))
        return outcomes

    def _drop_rule(self, args: dict) -> Outcome:
        ids = ([args["id"]] if "id" in args else []) + list(args.get("ids") or [])
        if not ids:
            return Outcome("drop_rule takes id=<rule id> or ids=[<rule id>, ...]", True)
        if len(ids) == 1:
            return self._drop_one(str(ids[0]))
        # Several in one call (#595): one round trip of the model instead of one per rule.
        outs = [self._drop_one(str(rid)) for rid in dict.fromkeys(ids)]
        dropped = [o.data["dropped"] for o in outs if not o.is_error]
        return Outcome("\n".join(o.text for o in outs), not dropped,
                       {"dropped": dropped} if dropped else {})

    def _drop_one(self, rid: str) -> Outcome:
        known = {str(r.get("id")) for r in self._current().get("rules") or [] if isinstance(r, dict)}
        if rid not in known and rid not in self.staged:
            return Outcome(f"there is no rule {rid!r} in the plan; the ids are "
                           f"{', '.join(sorted(known)) or '(none)'}", True)
        self.staged.pop(rid, None)
        if rid in known and rid not in self.dropped:
            self.dropped.append(rid)
        if self.channel_on:
            return Outcome(f"rule {rid} dropped now (live); what it already did stays.", False,
                           {"dropped": rid})
        return Outcome(f"rule {rid} dropped; the game stops running it: it "
                       f"{_timing(self.is_live())}.", False, {"dropped": rid})

    def _current(self) -> dict:
        if self.plan_fn is not None:
            try:
                return self.plan_fn() or {"rules": []}
            except Exception:  # noqa: BLE001 - the plan view must not fail the turn
                return self.plan_in_force
        return self.plan_in_force

    def _plan(self, args: dict) -> Outcome:
        plan = self._current()
        lines = [f"{self.tag}'s plan in force:"]
        for rule in plan.get("rules") or []:
            if not isinstance(rule, dict):
                continue
            rid = str(rule.get("id"))
            mark = " (DROPPED this turn)" if rid in self.dropped else (
                " (REPLACED this turn)" if rid in self.staged else "")
            # #516: the orders in force (delivered, with date and ack) and the ones not yet out.
            lines += plan_readback.rule_lines(rule, self.controls_fn, mark)
        for key, label in (("pending", "pending"), ("refused", "refused at the last compile")):
            for item in plan.get(key) or []:
                lines.append(f"- {label}: {item}")
        if self.staged:
            lines.append("Staged this turn (not done yet): " + ", ".join(self.staged))
        if self.says:
            lines.append("Say rules staged this turn: " + ", ".join(self.says))
        if self.refused:
            lines.append("Refused this turn:\n  - " + "\n  - ".join(self.refused[-10:]))
        if plan.get("next_launch"):
            lines.append(f"Next launch: {plan['next_launch']}")
        if self.channel_on:
            lines.append(f"Changes: {self._when(None)}; a rule with a condition or a repeat: "
                         f"{self._when(None, True)}.")
        else:
            lines.append(f"Changes {_timing(self.is_live())}.")
        return Outcome("\n".join(lines), False, {"rules": len(plan.get("rules") or [])})

    def _look(self, args: dict) -> Outcome:
        if self.look_fn is None:
            return Outcome("look is not available here; the views are files: Read views/ and "
                           "reference/", True)
        view, ident, facets = args["view"], args.get("id"), args.get("facets")
        began = time.monotonic()
        self._spent.look = None

        def read():
            from . import heavy

            # #1572: a look is answered first. Until it is (three seconds at the most) no heavy
            # job of this process is given its turn and one that pauses stands still
            with heavy.urgent():
                if facets:
                    try:
                        return self.look_fn(view, ident, facets=facets)
                    except TypeError:           # a look without facets (no live channel)
                        pass
                return self.look_fn(view, ident)

        if str(view).lower() in LIVE_VIEWS:
            result = read()
        else:
            key = (str(view).lower(), str(ident), str(facets))
            done, result = self._bounded(key, read)
            if not done:
                last = self._last_looks.get(key)
                if last is None:
                    return Outcome(f"look {view}: not ready after {self.look_bound_s:g} s (the harness "
                                   "is still reading the save or building the tree). Go on with what "
                                   "you have, or ask for the same look again later.", True)
                result, at = last
                ago = max(0, round((time.monotonic() - at) / 60))
                head = (f"look {view}: the harness is reading a newer save (not ready after "
                        f"{self.look_bound_s:g} s). This is the same look's last answer, from "
                        f"{ago} min ago; its own as-of date says how old it is.\n")
                text = result if isinstance(result, str) else json.dumps(
                    result, ensure_ascii=False, indent=1, default=str)
                text = head + text
                if len(text) > self.look_chars:
                    text = text[:self.look_chars] + "\n... (cut)"
                return Outcome(text, False)
            if not (isinstance(result, dict) and set(result) == {"error"}):
                if len(self._last_looks) >= LAST_LOOKS and key not in self._last_looks:
                    self._last_looks.pop(next(iter(self._last_looks)))
                self._last_looks[key] = (result, time.monotonic())
        answered = time.monotonic()
        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False,
                                                                  indent=1, default=str)
        is_error = isinstance(result, dict) and set(result) == {"error"}
        if len(text) > self.look_chars:
            text = text[:self.look_chars] + "\n... (cut)"
        self._spent.look = [("for the answer", answered - began),
                            ("to write it out", time.monotonic() - answered)]
        return Outcome(text, is_error)

    def _bounded(self, key: tuple, read: Callable[[], object]) -> tuple[bool, object]:
        """``(True, read())`` within ``look_bound_s``, else ``(False, None)`` while ``read`` goes
        on in its thread; the same look then waits on that thread, not a second read (#631)."""
        with self._look_lock:
            pending = self._looking.get(key)
            if pending is None:
                box: dict = {}

                def run() -> None:
                    try:
                        box["result"] = read()
                    except BaseException as exc:  # noqa: BLE001 - raised in the caller's thread
                        box["error"] = exc

                thread = threading.Thread(target=run, daemon=True, name=f"look-{self.tag}")
                pending = (thread, box)
                self._looking[key] = pending       # a look overlapping this one waits on it
                thread.start()
        thread, box = pending
        thread.join(self.look_bound_s)
        if thread.is_alive():
            return False, None
        with self._look_lock:
            if self._looking.get(key) is pending:
                self._looking.pop(key, None)
        if "error" in box:
            raise box["error"]
        return True, box.get("result")

    def _front_intent(self, args: dict) -> Outcome:
        if self.profile is not None and not self.profile.tool_offered("front_intent"):
            return Outcome("front_intent refused: " + self.profile.refusal("front_intent"), True)
        if self.fronts is None:
            return Outcome("front_intent needs the live channel (play-ai --live-channel); without "
                           "it use set_front_order in a rule: the plan carries it at the next "
                           "launch", True)
        ok, text = self.fronts.call(args)
        return Outcome(text if ok else f"front_intent refused: {text}", not ok)

    def _watch(self, args: dict) -> Outcome:
        if self.watch is None:
            return Outcome("watch needs the live channel (play-ai --live-channel); without it the "
                           "screens are as of the newest save", True)
        action = args["action"]
        try:
            if action == "add":
                if not args.get("subject"):
                    return Outcome("watch add needs a subject", True)
                ident = self.watch.add(args["subject"], args.get("every_hours", 24),
                                       args.get("facets"), args.get("id"))
                head = f"watching {ident}."
            elif action == "remove":
                if not args.get("id"):
                    return Outcome("watch remove needs the id (action=list shows them)", True)
                head = (f"stopped watching {args['id']}." if self.watch.remove(args["id"])
                        else f"nothing watched as {args['id']}.")
            else:
                head = ""
        except ValueError as exc:
            return Outcome(f"watch {action} refused: {exc}\n{self.watch.listing()}", True)
        return Outcome((head + "\n" if head else "") + self.watch.listing(), False)

    def _say(self, args: dict) -> Outcome:
        if self.say_fn is None:
            return Outcome("say is not available in this session", True)
        try:
            self.condition_fn(args.get("when", {"always": True}))
        except ValueError as exc:
            return Outcome(f"say {args['id']} refused: when: {exc}", True)
        try:
            result = self.say_fn(self.tag, dict(args))
        except ValueError as exc:
            return Outcome(f"say {args['id']} refused: {exc}", True)
        accepted, _cost, _lines, reason = _normalise(result or {"accepted": True})
        if not accepted:
            return Outcome(f"say {args['id']} refused: {reason}", True)
        self.says[args["id"]] = dict(args)
        return Outcome(f"say {args['id']} staged: it {_timing(self.is_live())}.", False)


def _baked_condition(when) -> None:
    from . import baked

    try:
        baked.trigger(when, None)
    except baked.PlanError as exc:
        raise ValueError(str(exc)) from None


def compile_with_channel(channel) -> Callable[[str, dict], dict]:
    """A ``compile_fn`` over a console channel (baked.offline_channel): baked._order, and the
    plan's focus path and event answers checked as compile_plan checks them."""
    from . import baked, surface_ops

    index = getattr(channel, "index", None)
    surface_ops.bind(index=index)

    def compile_fn(tag: str, order: dict) -> dict:
        name = order.get("name")
        try:
            if name == baked.FOCUS_ORDER:
                known = index.focuses_for(tag) if hasattr(index, "focuses_for") else None
                focuses = list((order.get("arguments") or {}).get("focuses") or [])
                lines = baked._focus_order(order, known, focuses)
                return {"accepted": True, "pp_cost": 0.0, "lines": lines}
            if name == baked.EVENT_ORDER:
                from . import event_steer

                events = event_steer.catalog(index) if hasattr(index, "playset") else {}
                lines = baked._event_order(order, events, {})
                return {"accepted": True, "pp_cost": 0.0, "lines": lines}
            lines, cost = baked._order(channel, tag, order)
        except baked.PlanError as exc:
            return {"refused": True, "reason": str(exc)}
        return {"accepted": True, "pp_cost": cost, "lines": lines}

    return compile_fn


# --- the socket the MCP process calls --------------------------------------------------------


#: A client that dropped its connection (Windows: WinError 10053/10054 on the socket).
CLIENT_GONE = (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)


class ToolServer:
    """``host`` served on 127.0.0.1 for the MCP process: one JSON line in, one out, with a token.

    Request ``{"token", "name", "arguments"}`` (or ``{"token", "list": true}`` for the specs);
    reply ``{"text", "is_error"}``."""

    def __init__(self, host: ToolHost, *, toolset: str = "plan", token: str | None = None):
        self.host = host
        self.toolset = toolset
        self.token = token or secrets.token_hex(16)
        server = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                name = None
                try:
                    for raw in self.rfile:
                        try:
                            request = json.loads(raw.decode("utf-8"))
                        except ValueError:
                            break
                        name = (request.get("name") or ("list" if request.get("list") else None)
                                if isinstance(request, dict) else None)
                        reply = server.answer(request)
                        self.wfile.write((json.dumps(reply) + "\n").encode("utf-8"))
                        self.wfile.flush()
                        name = None
                except CLIENT_GONE as exc:
                    server.client_gone(exc, name)

        class Server(socketserver.ThreadingTCPServer):
            def handle_error(self, request, client_address):
                exc = sys.exc_info()[1]
                if isinstance(exc, CLIENT_GONE):   # a backstop: handle() reports its own
                    server.client_gone(exc, None)
                else:
                    super().handle_error(request, client_address)

        self._server = Server(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True,
                                        name=f"tool-server-{host.tag}")
        self._thread.start()

    def client_gone(self, exc: BaseException, name: str | None) -> None:
        """The MCP client closed its socket before its reply: its claude process ended under a
        call (a chat deadline, a rebuild). One line, not socketserver's traceback (#321).

        With no call in flight (``name`` None) nothing was lost: the client closed between calls,
        as its claude process does when its turn is over (rehearsal 6, 12-19: "went away before a
        reply" right after the call had been answered). Not logged."""
        if not name:
            return
        what = f"the reply to {name}"
        self.host._log(f"tool server {self.host.tag}: the MCP client went away before {what} "
                       f"({type(exc).__name__}); its claude session had ended")

    @property
    def endpoint(self) -> str:
        host, port = self._server.server_address[:2]
        return f"{host}:{port}"

    def answer(self, request: dict) -> dict:
        if not isinstance(request, dict) or not secrets.compare_digest(
                str(request.get("token") or ""), self.token):
            return {"text": "bad token", "is_error": True}
        if request.get("list"):
            on, clock = self.host.channel_on, self.host.clock_fn is not None
            profile = self.host.profile
            specs = (order_specs(self.host.tag, on, clock, profile) if self.toolset == "plan"
                     else chat_specs(self.host.tag, on, clock, profile))
            return {"tools": to_mcp(specs)}
        sent, deadline = request.get("sent"), request.get("deadline")
        outcome = self.host.call(str(request.get("name") or ""), request.get("arguments"),
                                 sent=sent if isinstance(sent, (int, float)) else None,
                                 deadline=deadline if isinstance(deadline, (int, float)) else None)
        return {"text": outcome.text, "is_error": outcome.is_error}

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def call_endpoint(endpoint: str, token: str, request: dict, timeout: float = 120.0) -> dict:
    """One request to a ToolServer (used by the MCP process). The request carries when it was
    sent and when this side stops waiting (``deadline``): the harness does not run a call that
    reaches it later (#675)."""
    host, _, port = endpoint.rpartition(":")
    with socket.create_connection((host or "127.0.0.1", int(port)), timeout=timeout) as conn:
        now = time.time()
        conn.sendall((json.dumps({**request, "token": token, "sent": now,
                                  "deadline": now + timeout}) + "\n").encode("utf-8"))
        data = b""
        while not data.endswith(b"\n"):
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
    return json.loads(data.decode("utf-8"))


def _pythonw() -> str:
    """The interpreter for the MCP child: pythonw on Windows, which opens no console window even
    when its parent (claude.exe, itself started with CREATE_NO_WINDOW) does not pass one."""
    exe = Path(sys.executable)
    if sys.platform == "win32":
        quiet = exe.with_name("pythonw.exe")
        if quiet.exists():
            return str(quiet)
    return str(exe)


def make_mcp_config(run_dir: str | Path, tag: str, compile_fn_endpoint, *, toolset: str = "plan",
                    token: str | None = None, python: str | None = None,
                    name: str | None = None) -> Path:
    """Write ``<run_dir>/mcp_<TAG>_<toolset>.json`` for ``claude --mcp-config``: the server ``hoi4``
    (tools appear as ``mcp__hoi4__<name>``), forwarding to ``compile_fn_endpoint`` (a ToolServer,
    or its ``host:port`` with ``token``). ``name``: the file's name part when two servers of one
    toolset run side by side (the urgent lane's, #761: ``mcp_<TAG>_urgent.json``)."""
    if isinstance(compile_fn_endpoint, ToolServer):
        token = token or compile_fn_endpoint.token
        toolset = compile_fn_endpoint.toolset if toolset == "plan" else toolset
        endpoint = compile_fn_endpoint.endpoint
    else:
        endpoint = str(compile_fn_endpoint)
    if not token:
        raise ValueError("make_mcp_config needs the ToolServer's token")
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    src = str(Path(__file__).resolve().parents[1])
    env = {"HOI4_MCP_TOKEN": token, "PYTHONPATH": os.pathsep.join(
        [src] + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else [])),
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    config = {"mcpServers": {"hoi4": {
        "type": "stdio", "command": python or _pythonw(),
        "args": ["-m", "hoi4_harness.hoi4_mcp", "--tag", tag.upper(), "--endpoint", endpoint,
                 "--toolset", toolset],
        "env": env}}}
    path = run_dir / f"mcp_{tag.upper()}_{name or toolset}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(config, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


# --- reference and view files in the tree ----------------------------------------------------


def cannot_do_text() -> str:
    """reference/cannot_do.md: what a player does that this player cannot order, and why."""
    lines = ["# What you cannot order, and what to do instead", "",
             "These are not tools. Each is refused by the game's rules as the harness keeps them "
             "(no effect does it at a player's price), with the nearest thing that works.", ""]
    for kind in CANNOT_DO:
        lines += [f"## {kind}", _cannot_do_reason(kind), ""]
    for kind, args in REMOVED_VALUES.items():
        for arg, values in args.items():
            for value, reason in values.items():
                lines += [f"## {kind} {arg}={value}", reason, ""]
    lines += ["## dismantle_faction without confirm",
              "Dismantling your faction is permanent: the order needs confirm: true.", ""]
    lines += _domain_cannot_do()
    return "\n".join(lines)


def _domain_cannot_do() -> list[str]:
    """The levers each domain module says no effect reaches (fronts: Track 8) and the roadmap's
    "Not possible faithfully" rows, so the model reads one file for everything it cannot order."""
    out: list[str] = []
    try:
        from . import front_orders

        out += [front_orders.cannot_do_text(), ""]
    except Exception:          # noqa: BLE001 - a broken domain module must not hide the rest
        pass
    out += ["## Not possible faithfully", ""]
    out += [f"- {action}: {why}" for action, why in NOT_FAITHFUL]
    out.append("")
    return out


#: docs/roadmap.md "Not possible faithfully", one row each with its reason and the substitute
#: where there is one (#465). The test reads the roadmap table, so a new row there fails it until
#: it is added here. Steerable kinds (diplo_live.STEER_ACTIONS) do not belong on this list.
NOT_FAITHFUL: tuple[tuple[str, str], ...] = (
    ("Game speed", "the clock is the person's when a person plays, and you cannot touch it. Only "
                   "in a session with nobody at the clock and the command DLL loaded is "
                   "game_clock among your tools; if it is not there, you cannot."),
    ("Create armies; paradrop targets; exercises",
     "no effect orders these except cheats and no command for them is confirmed; the game's AI "
     "draws the fronts. Steer it with set_front_order and steer_army."),
    ("Garrison templates", "a UI-only command; no effect sets one."),
    ("Reorder or cancel production lines; edit queued construction",
     "no effect or confirmed command does it; the game's AI does. production_target sets a "
     "factory floor on a family (with the command DLL in the game, on the lines themselves); "
     "construction_target steers what is built."),
    ("XP research boosts", "no script route."),
    ("Preferred tactic", "no script route."),
    ("Joint research facility", "no script route."),
    ("Refit, repair, shore bombardment; creating or merging task forces",
     "not reachable by script. Steer naval missions and priorities with the navy orders."),
    ("One air wing's mission or base", "no effect sets it, and the game's AI re-plans air every 4 "
     "days. Order the region's air_mission instead."),
    ("MIO assignment to a line or research", "no effect does it."),
    ("Requesting lend-lease", "the engine's request action has no script route. Sending it is "
     "set_ai_directive lend_lease."),
    ("Declaring war without a justified goal", "a player needs the goal first: diplomacy_act "
     "action=justify_war_goal, then set_ai_directive prepare_war or declare_war."),
    ("Reading stability's breakdown", "no variable or trigger in 1.20 gives it."),
    ("Army motorization button", "a UI-only order-group setting; no effect sets it. A command "
     "route is designed (docs/llm-control-design.md) but not built."),
    ("Supply-node motorization priority", "a UI-only per-hub setting; no effect sets it. A command "
     "route is designed (docs/llm-control-design.md) but not built."),
)


def orders_text(tag: str, live: bool = False) -> str:
    """reference/orders.md. ``live``: the live channel is configured, so only the kinds with a
    live route are listed, and the others are named with their reason at the end (#349)."""
    from . import live_routes

    lines = [f"# Orders {tag} can give", "",
             "Each is {name, arguments}; put orders in a rule (add_rule). `?` marks an optional "
             "field.", ""]
    if live:
        lines += ["The game is running with the live channel: these orders reach it within a "
                  "second or two. The orders listed at the end cannot reach a running game and "
                  "are refused.", ""]
    for kind in kinds():
        if live and not live_routes.is_live(kind):
            continue
        lines += [f"## {kind}", f"`{kind} {shape(order_schema(kind))}`", "",
                  _description(kind, live), ""]
    if live:
        lines += ["## Not available while the game runs", ""]
        lines += [f"- {k}: {why}" for k, why in sorted(live_routes.hidden(kinds()).items())]
        lines.append("")
    return "\n".join(lines)


def conditions_text() -> str:
    from . import baked

    return "\n".join(["# Conditions (`when`)", "",
                      "An object with one key; a list means all of them.", ""]
                     + [f"- `{k}`: {v}" for k, v in baked.CONDITIONS.items()]) + "\n"


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def write_reference(tree_dir: str | Path, tag: str, live: bool = False) -> list[Path]:
    """reference/cannot_do.md, reference/orders.md, reference/conditions.md in the tree
    (``live``: the live channel is configured; orders.md offers only the live kinds)."""
    root = Path(tree_dir) / "reference"
    return [_write(root / "cannot_do.md", cannot_do_text()),
            _write(root / "orders.md", orders_text(tag.upper(), live)),
            _write(root / "conditions.md", conditions_text())]


_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.\-]+")


def write_views(tree_dir: str | Path, lookup: Callable[[str, str | None], object],
                wanted: Iterable[tuple[str, str | None]], asof: str = "") -> list[Path]:
    """Views that are not files yet, written as views/<view>.md or views/<view>/<id>.md so a plain
    Read reaches them. A view that fails is written with its error, not skipped. ``asof``: the
    game date they are read at, in the same header line as every page of the tree (#423)."""
    out = []
    for view, ident in wanted:
        try:
            result = lookup(view, ident)
        except Exception as exc:  # noqa: BLE001 - one view must not stop the others
            result = {"error": f"{type(exc).__name__}: {exc}"}
        body = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False,
                                                                  indent=1, default=str)
        name = _SAFE_NAME.sub("_", view)
        rel = Path("views") / (f"{name}/{_SAFE_NAME.sub('_', str(ident))}.md" if ident else f"{name}.md")
        title = f"# {view}" + (f" {ident}" if ident else "")
        head = (f"{title}\nsource: save | as of {asof} | file: {rel.as_posix()}" if asof else title)
        out.append(_write(Path(tree_dir) / rel, f"{head}\n\n{body}\n"))
    return out
