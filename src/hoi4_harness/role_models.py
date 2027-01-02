"""Which model each LLM role runs on (the cost-per-role settings).

A responder has several model roles, each its own ``claude`` session:

* ``planner``: the plan jobs (``plan`` session; the rules, the orders, the goals);
* ``goal_review``: a plan job that only a scheduled goal review woke (goal_review.py, #510);
  by default it rides on the planner's session, its own session only when its model differs;
* ``chat``: the reply to a chat line;
* ``quick``: the quick fallback that keeps a reply to the person inside its bound;
* ``speak``: the speak-first turn (the country writes on its own initiative);
* ``decide``: the decision desk (decisions.py: focus, events, diplomacy, production, prototypes);
* ``fact_guard``: the resend of a chat line the fact guard (chat_facts.py) or the say rules held
  back; by default it is asked of the session that wrote the line;
* ``urgent``: the short turn an urgent alert gets under ``--clock-hold urgent`` (urgent_lane.py,
  #761): a fast model, because the clock stands for seconds;
* ``judge``: ``review-run``, the model that reads a finished run and writes what went wrong;
* ``debrief``: the post-game debrief (debrief.py);
* ``team``: every specialist of a country run by a team (``--team``) or of the person's own
  country (``--delegate``), and ``team_<member>`` for one of them (``team_air``); ``team_head`` is
  the person's chief of staff. The head of a model's country is ``planner``. Without either, the
  army and the head run on ``--plan-model`` and the others on ``--chat-model``; the standard
  setup (``--team standard``) names its members' own in data/team_standard.json.

The defaults keep what the harness did before: ``--plan-model`` (sonnet) for planner,
goal_review, decide and debrief; ``--chat-model`` (haiku) for chat, quick, speak and fact_guard;
urgent on the chat model too; the judge on ``review-run --model``. ``--role-model ROLE=MODEL``
(repeatable, or comma separated)
and a JSON file (``--models-config``, ``{"role_models": {"planner": "opus"}}`` or the bare map)
override them; ``HOI4_ROLE_MODELS`` carries the same text to the responder processes play-ai
starts. The CLI wins over the file, the file over the environment.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path

ROLES = ("planner", "goal_review", "chat", "quick", "speak", "decide", "preanswer", "fact_guard",
         "urgent", "judge", "debrief")
#: The session role names the responder uses, mapped to the role a person configures.
SESSION_ROLE = {"plan": "planner", "chat": "chat", "quick": "quick", "speak": "speak",
                "decide": "decide", "preanswer": "preanswer", "goal_review": "goal_review",
                "fact_guard": "fact_guard",
                "urgent": "urgent",
                "debrief": "debrief", "judge": "judge"}
#: Which of the two base models (--plan-model, --chat-model) a role uses by default.
PLAN_SIDE = frozenset({"planner", "goal_review", "decide", "debrief", "judge"})
#: The specialists' roles (team/): ``team`` for all of them, ``team_<member>`` for one.
TEAM = "team"
_TEAM_ROLE = re.compile(r"^team(_[a-z][a-z0-9_]{1,19})?$")
#: Specialists whose work is short and regular: on the chat model unless told otherwise. The army,
#: a chief of staff and a member of the person's own making are not among them.
TEAM_LIGHT = frozenset({"team_air", "team_navy", "team_intelligence", "team_politics", "team_economy"})
ENV = "HOI4_ROLE_MODELS"
#: Accepted model names: the CLI aliases and a full model id (claude-...).
_MODEL = re.compile(r"^(haiku|sonnet|opus|fable|claude-[a-z0-9.\-]+)$")
_ALIASES = {"plan": "planner", "review": "goal_review", "goals": "goal_review",
            "factguard": "fact_guard", "fact-guard": "fact_guard", "goal-review": "goal_review",
            "decisions": "decide", "desk": "decide", "pre_answer": "preanswer",
            "pre-answer": "preanswer", "ahead": "preanswer"}


class RoleModelError(ValueError):
    """A ``ROLE=MODEL`` that names no role or no model."""


def role_name(text: str) -> str:
    role = text.strip().lower()
    role = _ALIASES.get(role, role)
    if role not in ROLES and not _TEAM_ROLE.match(role):
        raise RoleModelError(f"unknown role {text!r}; roles: {', '.join(ROLES)}, {TEAM}, "
                             f"{TEAM}_<member>")
    return role


def parse(specs: Iterable[str] | str | None) -> dict[str, str]:
    """``["planner=opus", "chat=haiku,quick=haiku"]`` -> ``{"planner": "opus", ...}``."""
    if specs is None:
        return {}
    if isinstance(specs, str):
        specs = [specs]
    out: dict[str, str] = {}
    for spec in specs:
        for item in str(spec).split(","):
            item = item.strip()
            if not item:
                continue
            role, sep, model = item.partition("=")
            if not sep or not model.strip():
                raise RoleModelError(f"{item!r} is not ROLE=MODEL (e.g. planner=opus)")
            model = model.strip()
            if not _MODEL.match(model.lower()):
                raise RoleModelError(f"{model!r} is not a model (haiku, sonnet, opus or a claude-... id)")
            out[role_name(role)] = model.lower() if model.lower() in ("haiku", "sonnet", "opus",
                                                                       "fable") else model
    return out


def load_file(path: str | Path) -> dict[str, str]:
    """A JSON file: ``{"role_models": {...}}`` or the bare ``{role: model}`` map."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("role_models"), dict):
        data = data["role_models"]
    if not isinstance(data, dict):
        raise RoleModelError(f"{path}: expected an object of role: model")
    return parse([f"{k}={v}" for k, v in data.items()])


def from_env(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    raw = (environ if environ is not None else os.environ).get(ENV, "").strip()
    return parse(raw) if raw else {}


def gather(cli: Iterable[str] | None = None, config: str | Path | None = None,
           environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The overrides in force: environment, then the file, then the CLI (each wins over the last)."""
    out = from_env(environ)
    if config:
        out.update(load_file(config))
    out.update(parse(list(cli or [])))
    return out


def to_text(overrides: Mapping[str, str]) -> str:
    """The ``HOI4_ROLE_MODELS`` / ``--role-model`` text for ``overrides`` (sorted, stable)."""
    team = sorted(role for role in overrides if _TEAM_ROLE.match(role))
    return ",".join(f"{role}={overrides[role]}" for role in (*ROLES, *team) if role in overrides)


def resolve(role: str, plan_model: str = "sonnet", chat_model: str = "haiku",
            overrides: Mapping[str, str] | None = None) -> str:
    """The model ``role`` (a configured role or a responder session role) runs on."""
    role = SESSION_ROLE.get(role, role)
    if overrides and role in overrides:
        return overrides[role]
    if _TEAM_ROLE.match(role):
        if overrides and TEAM in overrides and role != "team_head":
            return overrides[TEAM]
        return chat_model if role in TEAM_LIGHT else plan_model
    return plan_model if role in PLAN_SIDE else chat_model


def table(plan_model: str = "sonnet", chat_model: str = "haiku",
          overrides: Mapping[str, str] | None = None) -> dict[str, str]:
    return {role: resolve(role, plan_model, chat_model, overrides) for role in ROLES}


def describe(plan_model: str = "sonnet", chat_model: str = "haiku",
             overrides: Mapping[str, str] | None = None) -> str:
    """``planner=sonnet goal_review=sonnet chat=haiku ...``: the line a run logs at start."""
    return " ".join(f"{r}={m}" for r, m in table(plan_model, chat_model, overrides).items())
