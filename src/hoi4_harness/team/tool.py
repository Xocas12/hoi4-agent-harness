"""The ``team`` tool: how a member and the head talk to the harness about each other.

One tool with one ``do``, offered to every member; the head has more words. The same objects may
come in the answer's ``team`` list, for a model that finishes without another tool call.
"""

from __future__ import annotations

import copy

from ..actions.registry import ToolSpec
from .budget import RESOURCES
from .roster import HEAD, PERSON

NAME = "team"
BOTH = {
    "status": "who runs what, the goals, what is free of each shared resource, the open requests",
    "ask": "ask another member (or the head) for something: to, what, why, by (a date)",
    "answer": "answer a request made to you, once: id, answer (yes or no), text",
    "appeal": "take a no you were given to the head, once: id, text",
    "reserve": "keep an amount of a shared resource for something: resource, amount, why, days",
    "release": "give a reservation back: id",
}
MEMBER = {"object": "say once why your goal is wrong: text"}
HEAD_WORDS = {
    "goal": "set a member's goal: to, text, by (a date), priority",
    "overrule": "stop a member's turn in progress and give it a new goal: to, text",
    "cancel": "take back one order that has not gone out, or drop one rule: id",
    "take": "run an area yourself until a date: area, until, why",
    "give": "give an area to a member, or back to it: area, to",
    "share": "the most of a resource a member may use: resource, to, percent",
    "floor": "a stock nobody spends below: resource, amount (0 lifts it), except (members)",
}
#: Words of the head's that a person's chief of staff does not have: the person says who runs what.
PERSONS = ("take", "give")

_PROPERTIES = {
    "to": {"type": "string"}, "what": {"type": "string"}, "text": {"type": "string"},
    "why": {"type": "string"}, "by": {"type": "string", "description": "a date, 1940-05-10"},
    "until": {"type": "string", "description": "a date"}, "id": {"type": "string"},
    "answer": {"type": "string", "enum": ["yes", "no"]},
    "priority": {"type": "string", "enum": ["low", "normal", "high"]},
    "area": {"type": "string"}, "resource": {"type": "string", "enum": list(RESOURCES)},
    "amount": {"type": "number", "minimum": 0}, "percent": {"type": "number", "minimum": 0, "maximum": 100},
    "days": {"type": "integer", "minimum": 1, "maximum": 120},
    "except": {"type": "array", "items": {"type": "string"}},
}


def words_for(member: str, seat: str) -> dict[str, str]:
    if member != HEAD:
        return {**BOTH, **MEMBER}
    return {**BOTH, **{k: v for k, v in HEAD_WORDS.items() if seat != PERSON or k not in PERSONS}}


def spec(member: str, seat: str) -> ToolSpec:
    words = words_for(member, seat)
    return ToolSpec(NAME, "Work with the others who run this country with you. do is one of: "
                    + "; ".join(f"{k} ({v})" for k, v in words.items()) + ".",
                    {"type": "object",
                     "properties": {"do": {"type": "string", "enum": list(words)}, **_PROPERTIES},
                     "required": ["do"], "additionalProperties": False})


def answer_schema(base: dict, member: str, seat: str) -> dict:
    """``base`` (tools.PLAN_SCHEMA) with the ``team`` list in it."""
    out = copy.deepcopy(base)
    out["properties"]["team"] = {"type": "array", "items": copy.deepcopy(spec(member, seat).parameters)}
    if member != HEAD:                       # goals are the head's, set with the tool
        for key in ("goals", "goals_decision", "goals_why"):
            out["properties"].pop(key, None)
    return out
