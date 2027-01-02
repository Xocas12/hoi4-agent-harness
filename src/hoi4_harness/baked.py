"""A baked plan: an LLM country steered with no input at all, by rules compiled into the mod.

HOI4 1.20 runs no new orders while a game is running except through the console
(docs/inbox.md: the inbox file is never reloaded), and the console is visible. A person who
wants to see nothing gets this instead: before the game starts, the model writes a plan for
its country, and the harness compiles it into the installed mod, which the game loads at launch:

* ``common/scripted_effects/llm_bridge_plan_<TAG>.txt``: ``llm_bridge_plan_rules_<TAG>``, one guarded block
  per rule. The first hour its condition holds a rule logs ``LLMB|v5|plan|tag=..|rule=<id>`` and
  runs its orders. Each order has its own done-flag, set where the order is known to have run
  (inside the game's guard for a law, a decision, an advisor), so an order the game refused that
  hour is tried again the next hour while the condition holds. When every order is done the rule
  is done (``rule=<id>|done``) and never runs again (``every_weeks`` rules: their flags expire).
* ``common/scripted_effects/llm_bridge_hourly_plan.txt``: ``llm_bridge_hourly_plan``, which the
  mod's hourly chain (modgen, Track 5) runs in every harness country's scope: one
  ``if = { limit = { tag = X } llm_bridge_plan_rules_X = yes }`` per installed country, so a rule
  answers its condition within a game hour (the reflex layer). Uninstall writes the empty stub.
* ``common/on_actions/llm_bridge_plan_<TAG>.txt``: at startup the country is marked (it reports to
  game.log, so the chat can see how its game goes); every week its volunteer watch logs.

A rule's orders are the console channel's own (adapters/console.py ``plan``), converted line by
line as the inbox does (inbox.py ``to_script``): AI directives and postures, steering, laws,
advisors, decisions, construction. What it costs in political power becomes part of its
condition, so a law waits until the country can pay for it.

The conditions are a small vocabulary (``CONDITIONS``) compiled to HOI4 triggers, each checked
against the playset (tags) so a typo is refused here, not silently false in the game.

A running game picks up a revised plan only at the next launch, unless the live channel carries
the order (``Delivery``, Track 5): the responder (responder.py) delivers what it can live, puts the
rest in the plan, and says which happened.
"""

from __future__ import annotations

import calendar
import contextlib
import hashlib
import json
import logging
import os
import re
import threading
import time
import traceback
import types
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import hooks, playset_countries, playset_text, reflex_conditions, war_ledger, world_news
from .actions import catalog
from .inbox import InboxError, to_script
from .playset_countries import majors
from .types import ActionCall, GameState

_logger = logging.getLogger(__name__)
#: A settle listener this slow is logged: the live queue posts nothing meanwhile (#929).
SLOW_LISTENER_S = 1.0

PLAN_FILE = "baked_plan.json"
#: Plan files from before one country had one each (removed by uninstall).
LEGACY_FILES = ("common/scripted_effects/llm_bridge_plan.txt", "common/on_actions/llm_bridge_plan.txt")


def effects_file(tag: str) -> str:
    """Each AI country has its own plan files, so several can play in one game."""
    return f"common/scripted_effects/llm_bridge_plan_{tag.upper()}.txt"


def on_actions_file(tag: str) -> str:
    return f"common/on_actions/llm_bridge_plan_{tag.upper()}.txt"
FLAG_PREFIX = "llmb_plan_"
#: The flag op 26 sets to switch a launch-plan rule off (mb_ops.plan_off_flag), followed by the
#: rule's :func:`plan_version`.
PLAN_OFF_PREFIX = "llmb_plan_off_"


def plan_version(rule: dict, rid: str | None = None) -> str:
    """``<rule id>_<digest of its condition, orders and repeat>``: the version of a plan rule op 26
    switches off. Keyed on content, so the flag a save keeps for a switched-off version never
    stops a later version that reuses the id (#349 review: nothing clears the flag)."""
    rid = str(rid if rid is not None else rule.get("id"))
    return f"{rid}_{_digest([rule.get('when'), list(rule.get('do') or []), rule.get('every_weeks')])}"

#: The orders a plan may hold: the console channel's, minus those that need a live game.
ACTIONS = (
    "set_ai_directive", "clear_ai_directives", "set_ai_posture", "steer_research",
    "steer_production", "steer_army", "steer_spending", "steer_navy",
    "steer_intelligence", "steer_market", "set_region_order", "diplomacy_act", "take_decision",
    "change_law", "hire_advisor", "queue_construction", "fire_advisor", "set_occupation_law",
    "design_division_template", "add_production_line", "queue_province_building",
    "set_front_order",
)
# set_production is not offered: it is planned against a probe state with no factories, so in a
# plan it is always refused ("0 free"). A plan sets production with production_target
# (production.py: the AI's own min-factories strategy, which it keeps), not add_production_line,
# whose lines the AI removed within days in every measured run (#342).
#: Descriptions that fit a plan better than the console catalog's (the prompt and the plan tools).
DESCRIPTIONS = {
    "add_production_line": (
        "open one production line now for an equipment (infantry_equipment_1), with the game's "
        "add_equipment_production effect, once the technology that unlocks it is researched. The "
        "line is the AI's to keep: it runs your production and removed such lines within days in "
        "the runs measured. To set what you produce, use production_target, which the AI keeps; "
        "this is only a head start for it. It adds a line even when one for that equipment exists, "
        "so give the rule no every_weeks. factories is the number requested; the line gets the "
        "factories that are free."),
}
#: Orders a plan cannot hold, and what to use instead (the refusal says so, #342).
INSTEAD = {
    "set_production": ("use production_target (equipment, factories): the AI that runs your "
                       "production keeps that many factories on the equipment's family. "
                       "set_production edits a line on the production screen, which a plan has no "
                       "access to"),
    "release_subject": ("no 1.20 button frees a subject: the diplomacy screen only reduces your "
                        "subject's autonomy (reduce_autonomy, diplomacy_steer) and the subject "
                        "raises its own until it is free, so end_puppet would do what no player "
                        "can click (#459)"),
}
#: Orders the plan adds itself (no console form): the national focus path (focus_steer.py).
FOCUS_ORDER = "set_focus_path"
#: Which option the game's AI takes in an event window, by event (event_steer.py).
EVENT_ORDER = "answer_events"
#: Orders that press something on a screen, and how long a refused one is not sent again while the
#: screen still does not offer it (#1296).
PRESS_ORDERS = ("press", "take_decision", "click_gui_button")
REFUSAL_HELD_DAYS = 30
MAX_EVERY_WEEKS = 52
#: Senders whose volunteers the AI country sees every week, besides the person and itself.
VOLUNTEER_SENDERS = ("GER", "SOV", "ENG", "FRA", "ITA", "JAP", "USA")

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
    # Front and coast guards (#515): reflex_conditions' vocabulary, the mod's own triggers. Fog:
    # own states, own divisions, enemy divisions inside land this country holds. The two the live
    # judge reads from the front picture work in a rule added while the game runs; the others
    # only in the plan the game reads at launch.
    **{key: text + ("" if key in reflex_conditions.LIVE_JUDGED else
                    " (launch plan only: refused while the game runs)")
       for key, text in reflex_conditions.CONDITIONS.items()},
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


class WaitsForSave(PlanError):
    """An order that cannot be compiled only because no save has been read yet (#1223)."""


#: What no order or condition argument may hold: the characters that open, close or end a piece
#: of effect or trigger script. Every line the inbox carries is built by the harness from checked
#: values; text from the model never reaches it as script (#1355).
SCRIPT_CHARS = frozenset('{}="#<>\n\r')


def refuse_script_text(value, where: str) -> None:
    """Refuse ``value`` (lists and objects at any depth, keys included) if a string in it holds
    one of SCRIPT_CHARS."""
    if isinstance(value, str):
        bad = sorted(SCRIPT_CHARS.intersection(value))
        if bad:
            raise PlanError(f"{where}: {value!r} holds {' '.join(repr(c) for c in bad)}, which "
                            "no argument may hold (orders and conditions take names, ids and "
                            "numbers, never script)")
    elif isinstance(value, dict):
        for key, item in value.items():
            refuse_script_text(key, where)
            refuse_script_text(item, where)
    elif isinstance(value, (list, tuple)):
        for item in value:
            refuse_script_text(item, where)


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
    refuse_script_text(cond, "condition")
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
    if key in reflex_conditions.CONDITIONS:
        try:
            return reflex_conditions.trigger(key, value, tags)
        except reflex_conditions.ConditionError as exc:
            raise PlanError(f"{key}: {exc}") from None
    raise PlanError(f"unknown condition {key!r}; known: {', '.join(CONDITIONS)}")


# --- orders ----------------------------------------------------------------------------


def _order(channel, tag: str, action: dict) -> tuple[list[str], float]:
    """One order as effect script in the country's scope, and the political power it needs."""
    if not isinstance(action, dict) or "name" not in action:
        raise PlanError(f"an order is {{\"name\": ..., \"arguments\": {{...}}}}, got {action!r}")
    name, args = action["name"], action.get("arguments") or {}
    refuse_script_text(action, str(name))
    from . import baked_effects, hooks

    hooks.load()
    if name in hooks.ORDERS:
        try:
            lines = hooks.ORDERS[name].fn(dict(args), tag, getattr(channel, "index", None))
        except hooks.NeedsSave as exc:
            raise WaitsForSave(f"{name} {json.dumps(args)}: {exc}") from None
        except ValueError as exc:      # hooks.OrderError, or a plugin's own check
            raise PlanError(f"{name} {json.dumps(args)}: {exc}") from None
        return list(lines), 0.0

    if name in baked_effects.ORDERS:
        try:
            return baked_effects.compile_order(name, dict(args), tag,
                                               getattr(channel, "index", None)), 0.0
        except baked_effects.OrderError as exc:
            raise PlanError(f"{name} {json.dumps(args)}: {exc}") from None
    if name not in ACTIONS:
        instead = f": {INSTEAD[name]}" if name in INSTEAD else ""
        raise PlanError(f"{name!r} is not an order a plan can hold{instead}")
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
    except Exception as exc:  # noqa: BLE001 - one order must never lose the whole plan
        raise PlanError(f"{name} {json.dumps(args)}: could not be compiled "
                        f"({type(exc).__name__}: {exc})") from None
    script = []
    for line in planned.lines:
        try:
            line_tag, body = to_script(line, channel.config.effect_command)
        except InboxError as exc:
            raise PlanError(f"{name}: {exc}") from None
        script.append(body if line_tag == tag else f"{line_tag} = {{ {body} }}")
    return script, cost


#: tag -> the compiler channel (offline_channel or the session's console channel) that
#: compile_order / effect_body use when none is passed (use_channel; Track 5's dispatch calls
#: effect_body(tag, order) with no channel).
_CHANNELS: dict[str, object] = {}


def use_channel(tag: str, channel) -> None:
    """The channel ``compile_order(tag, ...)`` and ``effect_body(tag, ...)`` compile with."""
    _CHANNELS[tag.upper()] = channel


def compile_order(tag: str, order: dict, channel=None) -> dict:
    """One order compiled for ``tag``: ``{accepted, pp_cost, lines}`` or ``{refused, reason}``.

    The compile function Track 2's ToolHost is given (``compile_fn``): the same ``_order`` the
    plan install runs, plus the plan's own focus-path and event-answer orders."""
    from . import tools

    channel = channel if channel is not None else _CHANNELS.get(tag.upper())
    if channel is None:
        return {"refused": True, "reason": f"no compiler for {tag} (baked.use_channel was not called)"}
    return tools.compile_with_channel(channel)(tag.upper(), order)


def effect_body(tag: str, order: dict, channel=None) -> str:
    """The effect script of one order in ``tag``'s scope (Track 5's live dispatch body). Raises
    PlanError when the order does not compile."""
    result = compile_order(tag, order, channel)
    if not result.get("accepted"):
        raise PlanError(str(result.get("reason") or "refused"))
    return "\n".join(result.get("lines") or [])



# --- delivery: the live channel, or the plan for the next launch (Track 3 / Track 5) ------------

DELIVER_LOG = "deliver.jsonl"
DELIVER_TIMEOUT_S = 30.0


@dataclass(frozen=True)
class Delivered:
    """How one order went. ``channel``: ``live`` (the mailbox carried it), ``queued`` (waiting for
    the live channel to be ready: #349; it is in the plan too, marked ``queued``, so a relaunch
    still runs it) or ``plan`` (it goes into the plan the game reads at the next launch).
    ``pending``: sent live, no ack, not taken back: it may still run, so it is NOT put in the
    plan (it would run twice). ``text`` is what the model and the person are told."""

    channel: str
    ok: bool
    pending: bool = False
    text: str = ""
    #: The live queue's item id (channel ``queued``).
    item: str | None = None
    #: The game's own guard refused it (Ack ok=2: political power, or the order's condition):
    #: a live rule that fired keeps it and tries again later (#349 review).
    guard: bool = False

    @property
    def live(self) -> bool:
        return self.channel == "live"


#: The orders that only steer a MIO's next trait point (mio.py): an ack is not the trait taken.
MIO_TRAIT_ORDERS = ("unlock_mio_trait", "prefer_mio_trait")

#: Seconds Delivery.deliver waits for the ack when the channel is ready and the queue empty
#: (#349: the responder's apply must not hold the plan lock for the 30 s an ack may take).
QUICK_ACK_S = 3.0


class Delivery:
    """``deliver(order)`` for one country: the live channel when ``--live-channel`` is set, the
    order kind has a live route (live_routes) and the memchannel session is ready() for the tag;
    queued while the channel is not ready yet (``queue=True``, #349); otherwise the plan, logged
    with its reason in ``<run_dir>/deliver.jsonl``.

    Fallback rules (memchannel.Session): a permanent NotReady, a retracted Timeout or an Ack with
    ok != 1 fall back to the plan; a transient NotReady queues (with a queue); a Timeout that was
    not retracted never falls back (the game may still run it). ``session`` is a
    memchannel.Session or a callable returning one (None while the game's memory is not
    attached yet). ``listeners``: ``fn(item, Delivered)`` for each queued order that settled
    later (the responder updates the plan and tells the model)."""

    def __init__(self, tag: str, session=None, *, enabled: bool = False, run_dir: Path | None = None,
                 timeout_s: float = DELIVER_TIMEOUT_S, log=None, clock=time.time,
                 queue: bool = False, index=None, quick_s: float = QUICK_ACK_S,
                 start: bool = True):
        self.tag = tag.upper()
        self._session = session
        self.enabled = enabled
        self.run_dir = Path(run_dir) if run_dir else None
        self.timeout_s = timeout_s
        self._log = log or (lambda message: None)
        self.clock = clock
        self.history: list[dict] = []
        self.index = index
        self.quick_s = quick_s
        #: ``() -> game.log's path``, set by the responder: names a refused press's condition.
        self.game_log_of = None
        #: (item, target) -> (words, game date) of a press the game refused (#1296).
        self._refused_press: dict[tuple[str, str], tuple] = {}
        self.listeners: list = []
        #: ``(listener, seconds, order name)`` of the settle listeners that held the drainer (#929)
        self.slow_listeners: list = []
        self.probe_listeners: list = []
        #: item id -> the Delivered a queued order settled to (read by the quick path).
        self._settled: dict[str, Delivered] = {}
        #: order name -> a command route that carries it instead (#725: ``set_doctrine`` at
        #: ``doctrines=command``, deskcmd.DoctrineRoute). The route gets the order and the rule and
        #: falls back to :meth:`deliver_mod` itself; empty: every order takes the mod's route.
        self.command_routes: dict = {}
        #: Per thread: set inside :meth:`urgent_scope` (an urgent turn's apply, #764).
        self._scope = threading.local()
        self.queue = None
        if queue and enabled:
            from .live_queue import LiveQueue

            self.queue = LiveQueue(self.tag, lambda: self.session, run_dir=self.run_dir,
                                   settle=self._settle, on_drop=self._dropped, timeout_s=timeout_s,
                                   clock=clock)
            if start:
                self.queue.start()

    @property
    def session(self):
        try:
            session = self._session() if callable(self._session) else self._session
        except (AttributeError, TypeError) as exc:
            self._harness_bug(exc)
            raise
        if session is not None and self.index is not None and getattr(session, "index", 1) is None:
            session.index = self.index
        return session

    #: #1564: set when taking the live session raised a programming error
    harness_bug: str | None = None

    def _harness_bug(self, exc: Exception) -> None:
        """#1564: an AttributeError or TypeError from the session's getter is the harness's own
        bug (in U1459S a rebound name), not a game that is not ready: said once in the log, loud,
        and kept for :meth:`why_not_live`. The exception goes on as before."""
        text = (f"HARNESS BUG (not the game): the live channel's session for {self.tag} could not "
                f"be taken: {type(exc).__name__}: {exc}. No order of {self.tag} reaches the game "
                "by the live channel until this is fixed")
        if text != self.harness_bug:
            self.harness_bug = text
            self._log(text)

    @contextlib.contextmanager
    def urgent_scope(self):
        """Orders this thread queues meanwhile go ahead of the queue's backlog (#764): an urgent
        turn's orders, which otherwise waited behind a load's 64 to 100 diplomacy answers."""
        scope = self.__dict__.setdefault("_scope", threading.local())
        before = getattr(scope, "urgent", False)
        scope.urgent = True
        try:
            yield self
        finally:
            scope.urgent = before

    def why_not_live(self) -> str | None:
        """None when an order can go live now, else the reason it cannot."""
        if not self.enabled:
            return "the live channel is off (no --live-channel)"
        try:
            session = self.session
        except (AttributeError, TypeError):
            return self.harness_bug
        if session is None:
            return "the live channel is not attached to the game yet"
        try:
            if not session.ready(self.tag):
                status = getattr(session, "status", None)
                what = status(self.tag) if callable(status) else "finding its cells in the game's memory"
                # e.g. "locating (12 s)", "ending discovery", "game paused",
                # "backing off: <reason>, retry in 40 s", "write breaker until 21:40"
                return f"the live channel is not ready: {what}"
        except Exception as exc:  # noqa: BLE001 - a broken channel is a fallback, not a crash
            return f"the live channel failed ({type(exc).__name__}: {exc})"
        return None

    def live_ready(self) -> bool:
        return self.why_not_live() is None

    def deliver(self, order: dict, rule: str | None = None) -> Delivered:
        route = self.command_routes.get(str((order or {}).get("name") or ""))
        if route is not None:
            return route(order, rule)
        return self.deliver_mod(order, rule)

    def deliver_mod(self, order: dict, rule: str | None = None) -> Delivered:
        """The mod's route: the live channel, or the plan."""
        from . import live_routes, save_guard

        name = str((order or {}).get("name") or "?")
        # #1455: no read before an order takes a save older than this. #1588: by the order's
        # name, for the reads its delivery can change (save_guard.APART)
        save_guard.posted(name)
        if not self.enabled:
            why = "the live channel is off (no --live-channel)"
            return self._done(order, self._plan(name, why), why)
        found = live_routes.route_order(name, (order or {}).get("arguments"))
        if isinstance(found, live_routes.Hidden):
            why = f"{name} has no live route: {found.reason}"
            return self._done(order, self._plan(name, why), why)
        args = (order or {}).get("arguments") or {}
        if name in PRESS_ORDERS and (same := self._unchanged_refusal(name, args)) is not None:
            return self._done(order, same, same.text)
        if name == EVENT_ORDER and isinstance(args.get("events"), dict):
            return self._deliver_events(order, rule)
        if name == "production_target":
            # refused before it is queued, not queued and then dropped by the encode (#578)
            from .production import family_refusal

            refused = family_refusal(args.get("equipment"), self.index)
            if refused is not None:
                return self._done(order, Delivered("plan", False, text=f"{name} refused: {refused}"),
                                  refused)
        if name in MIO_TRAIT_ORDERS:
            # #1285: a trait the last save shows out of reach is refused before it is posted,
            # naming what is missing (the game's guard would ack ok=2 and say nothing)
            from .mio import trait_refusal

            refused = trait_refusal(self.tag, args, self.index)
            if refused is not None:
                return self._done(order, Delivered("plan", False, text=f"{name} refused: {refused}"),
                                  refused)
        if self.queue is not None:
            return self._enqueue(order, rule)
        why = self.why_not_live()
        if why is not None:
            return self._done(order, self._plan(name, why), why)
        from . import memchannel

        try:
            result = self.session.deliver_order(self.tag, order, timeout_s=self.timeout_s)
        except Exception as exc:  # noqa: BLE001
            result = memchannel.NotReady(f"{type(exc).__name__}: {exc}")
        out, why, _final = self._outcome(name, result, order)
        return self._done(order, out, why)

    def _deliver_events(self, order: dict, rule: str | None) -> Delivered:
        """``answer_events`` live (parity 2c): one ``steer_patch.want`` post per option of each
        event answered (event_steer.live_orders), each through the normal path (queue, ack,
        fallback). An answer that cannot go live (the weights are not installed, a hidden event,
        an option without a weight) stays a plan order, with the reason."""
        from . import event_steer

        name = EVENT_ORDER
        try:
            posts, notes = event_steer.live_orders(order, self.index, self.tag)
        except event_steer.LiveRefused as exc:
            return self._done(order, self._plan(name, str(exc)), str(exc))
        start = len(self.history)
        weights = len(posts)
        if self._rows_live():
            from .steer_patch import batch

            posts = batch(posts)        # one post per event's options, not one per option (#929)
        results = [self.deliver(post, rule) for post in posts]
        if any(r.channel == "plan" for r in results):
            why = next((row.get("why") for row in self.history[start:]
                        if row.get("channel") == "plan" and row.get("why")), "it was not delivered")
            if any(r.channel != "plan" for r in results):
                why += (" (its other option weights were set live or are queued: repeat the order, "
                        "or answer 0 to clear them)")
            return self._done(order, self._plan(name, why), why)
        note = f" ({'; '.join(notes)})" if notes else ""
        queued = [r for r in results if r.channel == "queued"]
        if queued:
            out = Delivered("queued", True, text=f"{name} queued: goes live when the channel is ready "
                                                 f"({weights} option weights){note}",
                            item=queued[-1].item)
        else:
            pending = any(r.pending for r in results)
            out = Delivered("live", all(r.ok for r in results), pending=pending,
                            text=f"{name} delivered live: the game's AI will take the option you "
                                 f"chose when the window opens ({weights} option weights set; "
                                 f"spent when the event is answered){note}")
        event_steer.record_answer(self.tag, order, self.index)
        return self._done(order, out, "")

    def _rows_live(self) -> bool:
        """The installed op table of this country carries steer_patch.want_rows (#929): a mod
        installed before it took one post per option, and still does."""
        from .steer_patch import ROWS_OP_NAME

        tables_for = getattr(self.session, "tables_for", None)
        if tables_for is None:
            return False
        try:
            table = (tables_for(self.tag) or (None, None))[1]
        except Exception:  # noqa: BLE001 - no table: as before
            return False
        return isinstance(table, dict) and ROWS_OP_NAME in table

    # --- the queue (#349) ----------------------------------------------------------------------

    def _enqueue(self, order: dict, rule: str | None) -> Delivered:
        name = str((order or {}).get("name") or "?")
        why = self.why_not_live()
        empty = len(self.queue) == 0
        urgent = getattr(getattr(self, "_scope", None), "urgent", False)
        item = self.queue.put_order(order, rule, urgent=urgent)
        if why is None and empty:
            # Ready and nothing ahead: the drainer posts it now; wait a little for the ack.
            result = self.queue.wait(item, self.quick_s)
            if result is not None:
                return self._settled.pop(item.id, None) or self._outcome(name, result, order)[0]
        state = why or "posting"
        age = self._channel_age()
        text = (f"{name} queued: goes live when the channel is ready ({state}"
                f"{f', {age:.0f}s' if age is not None else ''})")
        out = Delivered("queued", True, text=text, item=item.id)
        self._row(order, out, why or "waiting for the ack", channel="queued", item=item)
        return out

    def _channel_age(self) -> float | None:
        session = self.session
        try:
            ch = session.channels.get(self.tag) if session is not None else None
            since = getattr(ch, "state_since", None)
            return (ch.clock() - since) if since is not None else None
        except Exception:  # noqa: BLE001
            return None

    def _outcome(self, name: str, result, order: dict | None = None) -> tuple[Delivered, str, bool]:
        """``(Delivered, why, final)``: final False = a transient failure (retry when queued)."""
        from . import memchannel

        if isinstance(result, memchannel.Ack):
            if result.ok == 1:
                hours = f", {result.game_hours} game hour(s)" if result.game_hours is not None else ""
                extra = ""
                if name == FOCUS_ORDER:
                    from . import focus_steer

                    extra = focus_steer.note(self.tag, getattr(self.session, "run_dir", None))
                if name in MIO_TRAIT_ORDERS and not ((order or {}).get("arguments") or {}).get("clear"):
                    # #1285: the ack is the flag set, not the trait taken
                    return Delivered("live", True, text=(
                        f"{name} set live (ack after {result.wall_s:.1f} s): the MIO's next trait "
                        "point goes to it. It is NOT taken yet; the status line says when a save "
                        "shows it not applied, and why")), "", True
                return Delivered("live", True, text=f"{name} delivered live: the game ran it "
                                 f"(ack after {result.wall_s:.1f} s{hours}){extra}"), "", True
            if result.ok == 2 and name == "queue_province_building":
                out, why = self._province_refused(order)
                return out, why, True
            if result.ok == 2 and name in PRESS_ORDERS:
                out, why = self._press_refused(name, order)
                return out, why, True
            why = ("the game's guard said no (political power, or the order's own condition)"
                   if result.ok == 2 else "the game did not know the op or one of its arguments")
            if result.ok == 3:                  # mb_ops.OK_TABLE (#1184)
                from .diplo_live import OTHER_TABLE

                why = OTHER_TABLE.format(where="running game")
            args = (order or {}).get("arguments") or {}
            if result.ok == 2 and name == "diplomacy_act" and args.get("action") == "guarantee":
                from .policy_effects import guarantee_refused

                # #673: which rules the guard checks, so the model can tell which one failed
                why = guarantee_refused()
            named = None
            if result.ok == 2 and name in ("change_law", "hire_advisor"):
                from .picks import pick_refusal

                # #1341, #1261: already held, the price against what was held, what a greyed
                # one needs, or the full slot with who holds it
                named = pick_refusal(self.tag, name, args)
                why = named or why
            if result.ok == 2 and name in MIO_TRAIT_ORDERS:
                from .mio import trait_refusal

                # #1285: the guard carries the trait's own conditions; name the one that failed
                why = (trait_refusal(self.tag, args, self.index)
                       or "the game's guard said no: the MIO is not on the screen, the trait or one "
                          "exclusive with it is taken, or its own conditions do not hold (view mio "
                          "id=<MIO> lists them)")
            out = self._plan(name, why)
            if named:
                out = replace(out, text=f"{name} not done, the game refused it: {why}")
            if result.ok == 2:
                out = replace(out, guard=True)
            return out, why, True
        if isinstance(result, memchannel.Timeout):
            if result.retracted:
                why = f"no ack in {result.wall_s:.0f} s and the op was taken back"
                return self._plan(name, why), why, False
            out = Delivered("live", False, pending=True,
                            text=f"{name} was sent live but not acknowledged in {result.wall_s:.0f} s; "
                                 "the game may still run it, so it was NOT put in the plan as well")
            return out, result.reason, True
        why = getattr(result, "reason", None) or f"unexpected result {result!r}"
        return self._plan(name, why), why, not getattr(result, "transient", False)

    def _settle(self, item, result) -> bool:
        """The live queue's callback: one post's result. False: retry later (transient)."""
        if item.kind != "order":
            final = not (getattr(result, "transient", False) and not hasattr(result, "ok"))
            from . import memchannel

            if isinstance(result, memchannel.Timeout) and result.retracted:
                final = False
            if final:
                self._row({"name": item.op, "arguments": item.args}, None, getattr(result, "reason", ""),
                          channel="probe", item=item, result=result)
                for fn in list(self.probe_listeners):
                    try:
                        fn(item, result)
                    except Exception:  # noqa: BLE001
                        pass
            return final
        name = str((item.order or {}).get("name") or "?")
        out, why, final = self._outcome(name, result, item.order)
        if not final:
            return False
        self._row(item.order, out, why, channel="dequeued", item=item)
        self._done(item.order, out, why)
        self._settled[item.id] = out
        for fn in list(self.listeners):
            began = time.monotonic()
            try:
                fn(item, out)
            except Exception:  # noqa: BLE001 - a listener must never stop the drainer
                pass
            took = time.monotonic() - began
            if took >= SLOW_LISTENER_S:
                # the drainer posts nothing while a listener runs (#929)
                _logger.warning("delivery %s: a settle listener (%s) took %.1f s on %s", self.tag,
                             getattr(fn, "__qualname__", repr(fn)), took, name)
                self.slow_listeners.append((getattr(fn, "__qualname__", repr(fn)), round(took, 1), name))
        return True

    def _dropped(self, item, why: str) -> None:
        out = Delivered("superseded", True, text=f"{(item.order or {}).get('name')} dropped from the "
                                                 f"live queue: {why}", item=item.id)
        self._row(item.order or {"name": item.op}, out, why, channel="superseded", item=item)
        if item.kind == "order":
            for fn in list(self.listeners):
                try:
                    fn(item, out)
                except Exception:  # noqa: BLE001
                    pass

    def probe(self, op: str, args: dict, key: str, rule: str | None = None):
        """Queue a condition probe (lowest priority). None without a queue."""
        if self.queue is None:
            return None
        return self.queue.put_probe(op, args, key, rule)

    def close(self) -> None:
        if self.queue is not None:
            self.queue.stop()

    @staticmethod
    def _press_key(args: dict) -> tuple[str, str]:
        item = args.get("item") or args.get("decision_id") or (
            f"{args.get('gui')}.{args.get('button')}")
        return str(item), str(args.get("target") or "")

    def _press_refused(self, name: str, order: dict | None) -> tuple[Delivered, str]:
        """The guard refused a press: nothing happened, and the reason is the clause the game
        logged, not a promise of a next launch (#1296)."""
        from . import surface_ops

        item, target = self._press_key((order or {}).get("arguments") or {})
        what = item + (f" on {target}" if target else "")
        log = self.game_log_of() if self.game_log_of else None
        found = surface_ops.logged_refusal(log, self.tag, item) if log else None
        if found:
            words = surface_ops.refusal_words(self.tag, item, found[0])
            self._refused_press[(item, target)] = (words, found[1], self._offer(item))
        else:
            words = "a condition or the cost is not met (the game's note names which)"
        why = f"the game refused {what}: {words}"
        return Delivered("plan", False, guard=True,
                         text=f"{name} did nothing: {why}. Do not order it again until that "
                              "has changed"), why

    def _offer(self, item: str) -> tuple[str | None, str]:
        """How the screen shows ``item``, and the date of the probe that says so."""
        from . import surface_page

        data = surface_page.page_data(self.tag, self.index)
        state = surface_page.on_screen(self.tag, self.index).get(item)
        return state, str(data.get("date") or "")

    def _unchanged_refusal(self, name: str, args: dict) -> Delivered | None:
        """A press refused less than REFUSAL_HELD_DAYS ago that the screen still does not offer
        is not sent again (#1296). Without a probe date to compare, it is sent."""
        key = self._press_key(args)
        held = self._refused_press.get(key)
        if held is None:
            return None
        from .game_calendar import days_between
        from .surface_probe import PRESS_NOW, UNCHECKED
        from .world_news import iso_day

        state, probed = self._offer(key[0])
        # offered again: by a newer probe, or in a state it was not in when it was refused
        offered = state == PRESS_NOW and (probed != held[2][1] or held[2][0] != state)
        offered = offered or (state == UNCHECKED and held[2][0] not in (state, PRESS_NOW))
        try:
            since = days_between(iso_day(held[1]), iso_day(probed))
        except ValueError:
            since = None
        if offered or since is None or since >= REFUSAL_HELD_DAYS:
            del self._refused_press[key]
            return None
        what = key[0] + (f" on {key[1]}" if key[1] else "")
        return Delivered("plan", False, guard=True,
                         text=f"{name} was not sent: the game refused {what} on {held[1]} "
                              f"({held[0]}) and nothing has changed since")

    def _province_refused(self, order: dict | None) -> tuple[Delivered, str]:
        """The game's guard refused a province building (Ack ok=2). The compiled leaf builds only
        ``if is_owned_by = <tag>`` and a slot is free, and the live table also holds the person's
        and the neighbours' provinces (mb_ops.province_domain): one of those is owned only after
        a peace hands it over, never while it is merely occupied. Not a plan fallback that
        "takes effect at the next launch" (play-ai never relaunches, #349 review); a live rule
        holding it still retries once a game day (live_rules.RETRY_HOURS), which succeeds once a
        peace transfers it."""
        args = (order or {}).get("arguments") or {}
        province = args.get("province")
        own = None
        if self.index is not None:
            try:
                from .mb_ops import _own_provinces

                own = int(province) in _own_provinces(self.index, self.tag)
            except Exception:  # noqa: BLE001 - no index or an odd id: the general wording
                own = None
        if own is False:
            why = (f"the game refused it: it builds only in a province {self.tag} owns, and "
                   f"province {province} was not {self.tag}'s at launch. Occupying a province "
                   "does not make it yours; it is yours once a peace hands it over")
        else:
            why = (f"the game refused it: province {province} has no free slot for it, or it is "
                   f"not {self.tag}'s (occupied provinces count only once a peace hands them over)")
        text = (f"queue_province_building not built: {why}. It will not happen while that holds; "
                "a live rule that fired it tries again once a game day")
        return Delivered("plan", False, text=text, guard=True), why

    @staticmethod
    def _plan(name: str, why: str) -> Delivered:
        from .mb_ops import NOT_LIVE_ITEM, NOT_LIVE_PROVINCE

        if NOT_LIVE_ITEM in str(why):
            # An item the live tree has no leaf for (#428): the plan is read only at a launch,
            # which play-ai does not do during a match.
            return Delivered("plan", False, text=f"{name} is not live: {why}. It stays in the plan "
                                                 "for a relaunch only, so it will not happen "
                                                 "while this game runs")
        if NOT_LIVE_PROVINCE in str(why):
            # Rehearsal 1: GER's supply hubs in Norway went "into the plan" with ok=true, and
            # play-ai never relaunches during a match, so they never happened.
            return Delivered("plan", False, text=f"{name} is not live: {why}. It stays in the plan "
                                                 "for a relaunch only, so it will not happen "
                                                 "while this game runs; use a province of the "
                                                 "live table instead")
        return Delivered("plan", True, text=f"{name} goes into the plan: it takes effect at the "
                                            f"next launch, not now ({why})")

    def _row(self, order, out: Delivered | None, why: str, *, channel: str, item=None,
             result=None) -> None:
        """One row of deliver.jsonl for the queue's steps (queued, dequeued, probe)."""
        row = {"ts": self.clock(), "tag": self.tag, "order": order, "channel": channel,
               "ok": None if out is None else out.ok, "why": why}
        if item is not None:
            row.update(item=item.id, rule=item.rule, wait_s=round(self.clock() - (item.t or self.clock()), 3))
        if result is not None:
            row.update(result=type(result).__name__, ack_ok=getattr(result, "ok", None))
        session = self.session if channel != "queued" else None
        if order and session is not None:
            try:
                from .mb_ops import normalise_order, order_to_op

                if channel == "probe":
                    op_name, args = order.get("name"), order.get("arguments") or {}
                else:
                    tables, op_table_ = session.tables_for(self.tag)
                    norm = normalise_order(order, getattr(session, "index", None), tables)
                    op_name, args = order_to_op(norm, op_table_)
                row["op"], row["args"] = session.encode(self.tag, op_name, args)
            except Exception:  # noqa: BLE001 - the numbers are a help in the log, never a blocker
                pass
        self._write(row)

    def _write(self, row: dict) -> None:
        if self.run_dir is not None:
            try:
                self.run_dir.mkdir(parents=True, exist_ok=True)
                with (self.run_dir / DELIVER_LOG).open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row, default=str) + "\n")
            except OSError:
                pass

    def _done(self, order: dict, out: Delivered, why: str) -> Delivered:
        row = {"ts": self.clock(), "tag": self.tag, "order": order, "channel": out.channel,
               "ok": out.ok, "pending": out.pending, "why": why}
        self.history.append(row)
        if out.channel == "plan":
            self._log(f"deliver {self.tag}: fallback to the plan: {why}")
        self._write(row)
        return out


def live_eligible(rule: dict) -> bool:
    """A rule the live channel can carry now: no condition (always) and no repeat."""
    when = rule.get("when", {"always": True})
    return (not rule.get("every_weeks")) and when in ({"always": True}, {}, None, [])


def deliver_rule(delivery: Delivery, rule: dict) -> tuple[dict | None, list[Delivered]]:
    """Each order of an always-rule through ``delivery``. Returns the rule left for the plan (its
    orders that fell back, and those queued, marked ``"queued": <item id>``; the rule is marked
    ``"delivered": "live"`` when every order went live) and the results."""
    orders = rule.get("do") or []
    results = [delivery.deliver(o, rule.get("id")) for o in orders]
    left = []
    for order, result in zip(orders, results, strict=True):
        if result.channel == "plan":
            left.append(order)
        elif result.channel == "queued":
            left.append({**order, "queued": result.item})
    if not left:
        return {**rule, "delivered": "live"}, results
    out = {**rule, "do": left}
    if any(o.get("queued") for o in left):
        out["queued"] = True
    return out, results


def install_live_for(mod_dir: Path, tag: str, channel, *, states=None, index=None,
                     plan: dict | None = None, person: str | None = None,
                     first=(), profile=None, strong: bool | None = None,
                     llm=None) -> list[Path]:
    """``mb_ops.install_live`` for one country, keeping every other country's op tables: the tag
    dispatch is rewritten from the op files present (each responder installs only its own).
    Then the domain files the live MIO and project ops need (written once: a file another
    country's install patched first is left alone).

    ``llm``: the session's LLM countries, when the caller knows them (play-ai names them to every
    helper): the static strategies are allowed for exactly those and this one (#1282). None: for
    this one and the countries the installed files name already."""
    from . import mb_ops

    mod_dir = Path(mod_dir)
    with _INSTALL_LOCK, install_lock(mod_dir):
        index = index if index is not None else getattr(channel, "index", None)
        # #1282: the install below writes the per-target strategies again from their generator,
        # without the countries allowed so far. The session's countries when they are known; else
        # the ones the files name now, read before anything is written
        from . import ai_allowed

        before = ai_allowed.named(mod_dir)
        allowed = ({str(t).upper() for t in llm if t} if llm is not None else set(before))
        allowed.add(tag.upper())
        # steer_patch first: its op (steer_patch.want) has a leaf only once its dispatch is in
        # the mod, and the op files are compiled next (docs/steer-patch.md, 2b)
        steer = _install_steer(mod_dir, tag, index, profile)
        written = steer + mb_ops.install_live(mod_dir, [tag.upper()], channel, states=states,
                                              plan=plan, person=person, first=first)
        folder = mod_dir / "common" / "scripted_effects"
        tags = sorted(p.stem.rsplit("_", 1)[-1] for p in folder.glob("llm_bridge_mb_ops_*.txt"))
        stub = mod_dir / mb_ops.DISPATCH_TAGS_FILE
        stub.write_text(mb_ops.dispatch_tags_text(tags), encoding="utf-8", newline="\n")
        # #699: the static strategies are allowed for the harness countries only. With the
        # session's countries known the lines are replaced, so a country of an earlier session,
        # or one that is no LLM country any more, is not left in them
        written += ai_allowed.restrict(mod_dir, sorted(allowed), replace=llm is not None)
        if before - allowed:
            # said out loud: right for a country of an earlier session, and the first thing to
            # look at when a helper was told too few countries (--llm-tags names all of them)
            _logger.warning("ai strategies: %s no longer allowed; this session's LLM countries "
                            "are %s", ", ".join(sorted(before - allowed)), ", ".join(sorted(allowed)))
        if strong is not None:
            # #641: the directive and posture weights an AI mod needs, set daily by the mailbox
            # config every harness country runs (modgen.mailbox_config)
            from . import modgen

            written.append(modgen.write_live_config(mod_dir, True, strong=strong))
        written += _install_surface(mod_dir, tag, index)
        written += _write_live_files(mod_dir, tag, index, plan)
        # The production and construction targets as range bands (production.LIVE_TAGS), so ops
        # 21 and 22 can move them in the running game; every later plan install keeps the bands.
        from . import production

        production.LIVE_TAGS.add(tag.upper())
        try:
            for rel, text in production.strategies(index, tag, plan or {"rules": []}, []).items():
                path = mod_dir / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                written.append(path)
        except Exception:  # noqa: BLE001 - without the bands the targets keep the plan's exact blocks
            pass
    return written


def _live_tags(mod_dir: Path) -> set[str]:
    """The countries whose live op file is in the mod (each LLM country's responder writes its own)."""
    folder = Path(mod_dir) / "common" / "scripted_effects"
    stems = (p.stem.rsplit("_", 1)[-1] for p in folder.glob("llm_bridge_mb_ops_*.txt"))
    return {s for s in stems if _TAG.match(s)}


def _install_steer(mod_dir: Path, tag: str, index, profile=None) -> list[Path]:
    """steer_patch's copies, dispatch and row table for every LLM country whose live install is in
    the mod plus ``tag`` (one install serves all: the copies are the same for any set of tags,
    and an install drops the copies the new set does not need), bound to ``index``'s playset (the
    session's merged playset, wave 3d) and stamped with its hash. A focus file a plan already
    copied (focus_steer's header) is left to that copy, which gets the gates in place, so one
    copy carries both. Nothing when the index has no playset (a test's fake). ``profile``
    (control_profile.Profile, #641): only the kinds of the domains the LLM owns are copied."""
    if index is None or getattr(index, "playset", None) is None:
        return []
    from . import focus_steer, steer_patch

    tags = sorted(_live_tags(mod_dir) | {tag.upper()})
    refused: list[str] = []
    try:
        if profile is None:
            written = steer_patch.install(mod_dir, index, tags, refused)
        else:
            written = steer_patch.install(mod_dir, index, tags, refused,
                                          kinds=profile.patch_kinds(), plans=profile.plan_copies())
    except Exception as exc:  # noqa: BLE001 - without it the weighed orders fall back to the plan
        _logger.warning("steer_patch install failed: %s: %s", type(exc).__name__, exc)
        print(f"steer patch: not installed ({type(exc).__name__}: {exc}); the focus path and the "
              "other weighed orders go into the plan", flush=True)
        return []
    focus_dir = Path(mod_dir) / "common" / "national_focus"
    for path in sorted(focus_dir.glob("*.txt")) if focus_dir.exists() else []:
        if _focus_owner(path) is None:
            continue
        rel = f"common/national_focus/{path.name}"
        try:
            text = steer_patch.read_text(path)
            rows = focus_steer.gate_rows(index, rel)
            if not rows:
                continue
            if focus_steer.gated(text):      # gated by an earlier country's install: it answers
                refused[:] = [r for r in refused if rel not in r]
                continue
            text, _count = focus_steer.compose(text, rows)
            with path.open("w", encoding="utf-8", newline="") as handle:
                handle.write(text)
        except (OSError, ValueError) as exc:
            refused.append(f"steer_patch: {rel} (a plan's focus path) could not be gated ({exc})")
            continue
        written.append(path)
        refused[:] = [r for r in refused if rel not in r]
    try:
        from .playset_files import playset_stamp, stamp_json

        stamp_json(Path(mod_dir) / steer_patch.ROWS_FILE, playset_stamp(index.playset))
    except Exception as exc:  # noqa: BLE001 - an unstamped table fails the start check, which says so
        _logger.warning("steer_patch rows not stamped: %s", exc)
    steer_patch.mark_installed(mod_dir)
    for line in refused:
        print(f"steer patch: {line}", flush=True)
    return written


def _install_surface(mod_dir: Path, tag: str, index) -> list[Path]:
    """The probe's three files for one LLM country (wave 3c, #427), at its live install: every
    LLM country's responder runs this, so the probe does not depend on the plan's ``mod_files``
    hook having run with an index. The press tree (3b, #428) is written by
    ``mb_ops.install_live`` itself, with the op file whose leaf calls it."""
    return _write_surface_probe(mod_dir, tag, index)


def _write_surface_probe(mod_dir: Path, tag: str, index, *, only_missing: bool = False) -> list[Path]:
    """The probe's files for ``tag`` (scripted effect, on_actions, layout). ``only_missing``: write
    them only when one is absent (a plan install removes a country's hook files its compile did
    not write, e.g. a compile without an index)."""
    if index is None or not hasattr(index, "mod_context"):
        return []
    try:
        from . import surface_probe

        catalog = surface_probe.catalog_for(index)
        tag = tag.upper()
        names = [f"common/scripted_effects/{surface_probe.effect_name(tag)}.txt",
                 f"common/on_actions/llmb_{tag}_surface_on_actions.txt",
                 f"llmb_{tag}_surface_layout.txt"]
        if only_missing and all((Path(mod_dir) / rel).is_file() for rel in names):
            return []
        files = surface_probe.mod_files_for(catalog, tag)
    except Exception as exc:  # noqa: BLE001 - no probe: the page says nothing is known yet
        _logger.warning("surface probe %s not written: %s: %s", tag, type(exc).__name__, exc)
        print(f"surface probe: {tag}'s probe files were not written ({type(exc).__name__}: {exc})",
              flush=True)
        return []
    written = []
    for rel, text in files.items():
        path = Path(mod_dir) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    try:
        surface_probe.remember_layout(surface_probe.Layout.from_json(files[names[2]]))
    except Exception:  # noqa: BLE001
        pass
    return written


def write_live_files(mod_dir: Path, tag: str, index, plan: dict | None = None) -> list[Path]:
    """The domain files the live MIO and project ops need (mio / projects_raids live_mod_files).
    A plan install removes this country's hook files its plan does not name, so the responder
    calls this again after each install while the live channel is on."""

    with _INSTALL_LOCK, install_lock(mod_dir):
        return (_write_live_files(Path(mod_dir), tag, index, plan)
                + _write_surface_probe(Path(mod_dir), tag, index, only_missing=True))


def _write_live_files(mod_dir: Path, tag: str, index, plan: dict | None) -> list[Path]:
    from . import hooks as _hooks

    written: list[Path] = []
    files: dict[str, str] = {}
    try:
        from . import mio, projects_raids

        files.update(mio.live_mod_files(index, tag, plan))
        files.update(projects_raids.live_mod_files(index, tag))
    except Exception:  # noqa: BLE001 - without them those two ops refuse in the game
        files = {}
    try:
        from . import politics_live

        # the occupation laws' ai_will_do read the default the live op stores (#416)
        files.update(politics_live.occupation_files(index))
    except Exception as exc:  # noqa: BLE001 - the op still sets the default and clears overrides
        _logger.warning("occupation law files not written: %s: %s", type(exc).__name__, exc)
    try:
        from . import peace

        # the peace op's leaf calls llmb_<TAG>_peace_live: written with every op file (wave 2d)
        written += peace.install_live(mod_dir, index, tag)
    except Exception as exc:  # noqa: BLE001 - the peace aims then work only from the plan
        _logger.warning("peace files for %s not written: %s: %s", tag, type(exc).__name__, exc)
    for rel, text in files.items():
        path = mod_dir / rel
        if path.exists():
            head = path.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0]
            # another country's patch stays; the shared occupation laws (tag=ALL, the same for
            # every country) are rewritten, so a game patch or a new term reaches them (#416)
            shared = head == _hooks.patched_header("politics_live", "ALL").rstrip("\n")
            if head.startswith(_hooks.PATCHED) and f"tag={tag.upper()}" not in head and not shared:
                continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


# --- the plan --------------------------------------------------------------------------


_MARKER = re.compile(r'log = "LLMB\|v5\|click\|(?P<nonce>[A-Za-z0-9]+)"')


def _set_flag(name: str, days: int | None) -> str:
    # ``value = 1`` is not optional: without it the game stores value=0, which has_country_flag
    # reads as unset, so a repeating rule ran every week (save of the 12-16 live run).
    return (f"set_country_flag = {{ flag = {name} value = 1 days = {days} }}" if days
            else f"set_country_flag = {name}")


def _done_flag(body: str, done: str, days: int | None = None) -> tuple[str, str]:
    """``body`` with the done-flag ``done`` set where the order is known to have run.

    An order the console channel guards (a law's conditions, a decision's, an advisor's) logs
    its marker inside the guard: the flag is set right there, so a week the guard fails leaves
    it unset and the rule tries again the next week. An order with no marker is done once run.
    The flag is named after the rule and the order's content (see ``_digest``), not the marker
    (a new nonce each compile): a plan compiled again keeps a saved game's progress, and a revised
    plan whose rule keeps its id but changes an order runs the changed order."""
    match = _MARKER.search(body)
    if match is None:
        return f"{body} {_set_flag(done, days)}", done
    flag = _set_flag(done, days)
    if _not_country_scope(body, match.start()):
        # the marker sits in a state's scope (a province building's order): the flag is the
        # country's, so it is set on ROOT (set_country_flag in a state scope is a script error)
        flag = f"ROOT = {{ {flag} }}"
    return body[:match.start()] + f"{flag} " + body[match.start():], done



def _not_country_scope(body: str, end: int) -> bool:
    """Whether position ``end`` of ``body`` sits in a scope that is not a country: the innermost
    scope-changing block is a state or province id (a country tag's block, ``FIN = { }`` of a
    list row press, keeps the flag the country's)."""
    from .mb_ops import _BRACES, _SAME_SCOPE

    stack: list[str] = []
    for m in _BRACES.finditer(body, 0, end):
        if m.group(0) == "}":
            if stack:
                stack.pop()
        else:
            stack.append(m.group(1) or "")
    moved = [key for key in stack if key not in _SAME_SCOPE]
    return bool(moved) and moved[-1].isdigit()


def _digest(value) -> str:
    """Six hex characters naming ``value``'s content, the same on every compile."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]


@dataclass
class Compiled:
    files: dict[str, str]
    rules: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    #: The plan's event answers (event id -> option), and the index the event files come from:
    #: install() writes the event files, which every AI country's plan shares.
    answers: dict = field(default_factory=dict)
    index: object = None
    #: Say rules (say_rules.py, Track 4): {rel path: text} of the events and loc files, which
    #: install() writes (the loc file with a BOM); their checks are in the rules effect.
    say_files: dict = field(default_factory=dict)
    says: list[str] = field(default_factory=list)
    #: Rules the live channel already delivered (``"delivered": "live"``): kept in the plan,
    #: not compiled, so a relaunch does not run them a second time.
    live: list[str] = field(default_factory=list)
    #: ``{"rule", "order"}`` of each order left out only because no save has been read yet
    #: (#1223): plan_waiting gives them to the running game once one has.
    waiting: list[dict] = field(default_factory=list)


def _focus_ids(plan: dict, known: dict | None = None) -> list[str]:
    """Every focus on the path of a set_focus_path order of the plan (a ``goal`` expanded to its
    prerequisites with ``known``), in order of first mention."""
    from . import focus_steer

    out: list[str] = []
    for rule in plan.get("rules") or []:
        for action in (rule or {}).get("do") or []:
            if isinstance(action, dict) and action.get("name") == FOCUS_ORDER:
                args = action.get("arguments") or {}
                try:
                    path = focus_steer.order_path(args, known)[0]
                except focus_steer.PathError:
                    path = [f for f in args.get("focuses") or [] if isinstance(f, str)]
                for focus in path:
                    if focus not in out:
                        out.append(focus)
    return out


def _focus_order(action: dict, known: dict | None, every: list[str]) -> list[str]:
    """``set_focus_path``: the flags that make the AI take these focuses, in this order."""
    from . import focus_steer

    refuse_script_text(action, FOCUS_ORDER)

    try:
        focuses, _avoid = focus_steer.order_path(action.get("arguments") or {}, known)
    except focus_steer.PathError as exc:
        raise PlanError(str(exc)) from None
    if not focuses:
        raise PlanError(f"{FOCUS_ORDER}: a path of only focuses to avoid can go live only")
    for focus in focuses:
        if not _SYMBOL.match(focus):
            raise PlanError(f"{FOCUS_ORDER}: {focus!r} is not a focus id")
    # avoid: the plan's flags already weigh every focus off the path x0.05 (focus_steer.patch);
    # only a live want (focus_steer.deliver_live) can forbid one outright.
    script = [f"clr_country_flag = {focus_steer.FLAG_PREFIX}{f}" for f in every if f not in focuses]
    script += [f"set_country_flag = {focus_steer.FLAG_PREFIX}{f}" for f in focuses]
    script.append(f"set_country_flag = {focus_steer.FLAG_PLAN}")
    return script


def compile_plan(plan: dict, tag: str, channel, watch: tuple[str, ...] = ()) -> Compiled:
    """The mod files for ``plan``; a rule or order that cannot compile is left out and named."""
    tag = tag.upper()
    index = getattr(channel, "index", None)
    tags = getattr(index, "tags", None)
    known = None
    if index is not None and hasattr(index, "focuses_for"):
        known = index.focuses_for(tag)
    every_focus = [f for f in _focus_ids(plan, known) if known is None or f in known]
    blocks, names, refused, seen = [], [], [], set()
    answers: dict[str, int] = {}
    events: dict | None = None
    delivered: list[str] = []
    waiting: list[dict] = []
    for number, rule in enumerate(plan.get("rules") or [], 1):
        rid = str((rule or {}).get("id") or f"r{number}")
        where = f"rule {rid}"
        if isinstance(rule, dict) and rule.get("delivered") == "live":
            delivered.append(rid)
            seen.add(rid)
            continue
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
        # Flags are named by content, not by position: a revised plan that keeps a rule's id but
        # changes its orders must not inherit the old orders' progress from a saved game (it did:
        # v2's opening rule never ran, because v1's opening was done in the save).
        actions = list(rule.get("do") or [])
        flag = f"{FLAG_PREFIX}{rid}_{_digest([actions, weeks])}"
        orders, done_flags, used = [], [], set()
        for action in actions:
            try:
                if isinstance(action, dict) and action.get("name") == FOCUS_ORDER:
                    lines, need = _focus_order(action, known, every_focus), 0.0
                elif isinstance(action, dict) and action.get("name") == EVENT_ORDER:
                    if events is None:
                        from . import event_steer

                        events = event_steer.catalog(index) if hasattr(index, "playset") else {}
                    lines, need = _event_order(action, events, answers), 0.0
                else:
                    lines, need = _order(channel, tag, action)
            except WaitsForSave:
                waiting.append({"rule": rid, "order": action})
                continue
            except PlanError as exc:
                refused.append(f"{where}: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001 - one order must never lose the whole plan
                refused.append(f"{where}: {action.get('name') if isinstance(action, dict) else action}"
                               f" could not be compiled ({type(exc).__name__}: {exc})")
                continue
            done = f"{FLAG_PREFIX}{rid}_o{_digest(action)}"
            while done in used:  # the same order twice in one rule
                done += "x"
            used.add(done)
            body, done = _done_flag(" ".join(lines), done,
                                    days - 1 if days else None)
            limit_order = f"NOT = {{ has_country_flag = {done} }}"
            if need:
                limit_order += f" has_political_power > {need - 0.01:g}"
            orders.append(f"if = {{ limit = {{ {limit_order} }} {body} }}")
            done_flags.append(done)
        if not orders:
            if any(w["rule"] == rid for w in waiting):
                continue
            refused.append(f"{where}: no order in it could be compiled, so it was left out")
            continue
        note = " ".join(str(rule.get("why") or "").split())[:200]
        all_done = " ".join(f"has_country_flag = {d}" for d in done_flags)
        block = ([f"\t# {rid}: {note}"] if note else [f"\t# {rid}"]) + [
            "\tif = {",
            # plan_off: op 26 (mb_ops) drops a launch-plan rule in a running game (#349)
            f"\t\tlimit = {{ NOT = {{ has_country_flag = {flag} }} "
            f"NOT = {{ has_country_flag = {PLAN_OFF_PREFIX}{plan_version(rule, rid)} }} {limit} }}",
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
    say_files, say_ids = _compile_says(plan, tag, tags, watch, refused, blocks)
    header = ("# WRITTEN by hoi4-harness (src/hoi4_harness/baked.py): the baked plan for "
              f"{tag}.\n# The game reads it at launch. Do not edit by hand. See docs/baked-plan.md.\n")
    effects = (header + f"\nllm_bridge_plan_rules_{tag} = {{\n" + "\n".join(blocks) + "\n}\n"
               + volunteer_watch(tag, watch))
    on_actions = header + (
        "\non_actions = {\n"
        "\ton_startup = {\n\t\teffect = {\n"
        f"\t\t\tif = {{ limit = {{ country_exists = {tag} }} {tag} = {{ llm_bridge_mark_harness = yes }} }}\n"
        "\t\t}\n\t}\n"
        # on_startup has not been seen to fire on a loaded save (the 12-16 game.log has no
        # kind=16 line), so a country loaded from a save is also marked on its first day.
        "\ton_daily = {\n\t\teffect = {\n"
        f"\t\t\tif = {{ limit = {{ tag = {tag} NOT = {{ has_country_flag = llmb_harness }} }} "
        "llm_bridge_mark_harness = yes }\n"
        "\t\t}\n\t}\n"
        # The rules run hourly (llm_bridge_hourly_plan.txt, written by install); only the
        # volunteer watch stays weekly (GameNews closes a week on its volbegin line).
        "\ton_weekly = {\n\t\teffect = {\n"
        f"\t\t\tif = {{ limit = {{ tag = {tag} }} llm_bridge_plan_watch_{tag} = yes }}\n"
        "\t\t}\n\t}\n}\n")
    files = {effects_file(tag): effects, on_actions_file(tag): on_actions}
    if every_focus and index is not None and hasattr(index, "playset"):
        files.update(_focus_files(index, tag, every_focus, refused))
    from . import hooks

    hooks.load()
    for extra in hooks.MOD_FILES:
        try:
            files.update(extra(index, tag, plan, refused))
        except Exception as exc:  # noqa: BLE001 - one feature's files must never lose the plan
            refused.append(f"{getattr(extra, '__module__', 'a feature')}: its files could not be "
                           f"written ({type(exc).__name__}: {exc})")
    # The event files are shared by every AI country, so install() writes them (event_steer).
    return Compiled(files, names, refused, answers=answers,
                    index=index if hasattr(index, "playset") else None,
                    say_files=say_files, says=say_ids, live=delivered,
                    waiting=waiting)


def _compile_says(plan: dict, tag: str, tags, watch: tuple[str, ...], refused: list[str],
                  blocks: list[str]) -> tuple[dict, list[str]]:
    """The plan's say rules (``plan["says"]``: ``{id, to, title?, text, when?}``, staged by the
    ``say`` tool): ``when`` compiled like a rule's condition, ``to: person`` resolved to the
    person's country (the first of ``watch``), each rule's check put in the hourly rules effect
    (``blocks``). Returns the say files for install() and the compiled ids."""
    says = plan.get("says") or []
    if not says:
        return {}, []
    from . import say_rules

    person = watch[0].upper() if watch else ""
    converted = []
    for say in says:
        if not isinstance(say, dict):
            refused.append(f"say {say!r}: not an object")
            continue
        from .chat_facts import _RELATIVE

        stale = _RELATIVE.search(f"{say.get('title') or ''} {say.get('text') or ''}")
        if stale:
            # A say rule fires when its condition holds, days or months after it was written
            # (#493: "folded last week" went out 33 days after the fall): no relative dates.
            refused.append(f"say {say.get('id')}: \"{stale.group(0)}\" will be wrong by the time it "
                           "fires; name the event or its date instead")
            continue
        try:
            when = trigger(say.get("when", {"always": True}), tags)
            to = str(say.get("to") or "").strip()
            to = person if to.lower() == "person" else to.upper()
            if not to:
                raise PlanError("to: the person has no country in this game")
        except PlanError as exc:
            refused.append(f"say {say.get('id')}: {exc}")
            continue
        converted.append({**say, "when": when, "to": to})
    files, compiled, bad = say_rules.compile_says(tag, converted)
    refused += bad
    if compiled:
        blocks.append("\t# say rules (say_rules.py): each fires its event once, when its condition holds")
        blocks += [f"\t{item.on_action_snippet}" for item in compiled]
    return files, [item.rule_id for item in compiled]


def _event_order(action: dict, events: dict, answers: dict[str, int]) -> list[str]:
    """``answer_events``: the flags that make the AI take the chosen option of each event."""
    from . import event_steer

    refuse_script_text(action, EVENT_ORDER)
    chosen = (action.get("arguments") or {}).get("events")
    if not isinstance(chosen, dict) or not chosen:
        raise PlanError(f'{EVENT_ORDER} takes {{"events": {{"event id": option number or name}}}}')
    lines = []
    for ident, choice in chosen.items():
        event = events.get(str(ident))
        if event is None:
            raise PlanError(f"{EVENT_ORDER}: there is no country or news event {ident!r}")
        if str(choice).strip().lower() in event_steer.CLEAR_WORDS:
            continue                    # the game's AI answers it (a live answer withdrawn)
        n = event_steer.resolve(event, choice)
        if n is None:
            raise PlanError(f"{EVENT_ORDER}: {ident} has no option {choice!r} (it has "
                            f"{len(event.options)}, numbered from 1)")
        answers[event.id] = n
        lines += event_steer.answer_script(event.id, n, len(event.options))
    return lines


def volunteer_watch(tag: str, watch: tuple[str, ...] = ()) -> str:
    """``llm_bridge_plan_watch_<TAG>``: a weekly line per country holding volunteers from a
    watched sender, so the AI player learns of volunteers within the week, not at the monthly save.

    The mod's first volunteer lines (removed 11-22) compared every pair of countries through
    nested ROOT/PREV scopes and the game crashed (deep recursion) right after them. This one has no
    scope changes but the one every_country, a constant sender tag, and a guard that the sender
    exists. Bands, not counts: the trigger only compares."""
    named = dict.fromkeys([*watch, tag, *majors(VOLUNTEER_SENDERS, live=False)])
    senders = [t.upper() for t in named if _TAG.match(t.upper())]
    from .event_steer import WATCH_FLAG

    lines = [f"llm_bridge_plan_watch_{tag.upper()} = {{",
             f"\tset_country_flag = {WATCH_FLAG}",
             '\tlog = "LLMB|v5|volbegin|tag=[THIS.GetTag]"']
    for sender in senders:
        line = f'log = "LLMB|v5|vol|from={sender}|to=[THIS.GetTag]|n='
        lines += [
            f"\tif = {{ limit = {{ country_exists = {sender} }}",
            "\t\tevery_country = {",
            f"\t\t\tlimit = {{ has_volunteers_amount_from = {{ tag = {sender} count > 0 }} }}",
            f"\t\t\tif = {{ limit = {{ has_volunteers_amount_from = {{ tag = {sender} count > 9 }} }} "
            f'{line}10+" }}',
            f"\t\t\telse_if = {{ limit = {{ has_volunteers_amount_from = {{ tag = {sender} count > 4 }} }} "
            f'{line}5+" }}',
            f'\t\t\telse = {{ {line}1+" }}',
            "\t\t}",
            "\t}",
        ]
    return "\n".join(lines) + "\n}\n"


_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")


FOCUS_HEADER = "# PATCHED by hoi4-harness (focus_steer.py): the AI takes the plan's focus path."


def focus_header(tag: str) -> str:
    return f"{FOCUS_HEADER} tag={tag.upper()}\n"


def _focus_owner(path: Path) -> str | None:
    """The AI country a patched focus file belongs to, or None when it is not ours."""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            first = handle.readline()
    except OSError:
        return None
    if not first.startswith(FOCUS_HEADER):
        return None
    match = re.search(r"tag=([A-Z0-9]{3})", first)
    return match.group(1) if match else ""


def _focus_files(index, tag: str, focuses: list[str], refused: list[str]) -> dict[str, str]:
    from . import focus_steer, gencache, steer_patch

    ranks = {focus: rank for rank, focus in enumerate(focuses)}
    out = {}
    for path in focus_steer.tree_files(index, tag):
        rel = f"common/national_focus/{path.name}"
        try:
            # One copy per path (2b): with steer_patch installed this process, the copy carries
            # its gates too, so live wants keep working over the plan's flags.
            rows = focus_steer.gate_rows(index, rel) if steer_patch.bound() else {}
            # #823: from the disk cache when the file, the gates and the path are unchanged
            patched, count = gencache.of_file(
                "focus_compose", path, lambda path=path, rows=rows: focus_steer.compose(
                    path.read_text(encoding="utf-8-sig", errors="replace"), rows, ranks),
                rows, ranks)
        except (OSError, ValueError) as exc:
            refused.append(f"focus path: {path.name} could not be patched ({exc})")
            continue
        if count:
            out[f"common/national_focus/{path.name}"] = focus_header(tag) + patched
    gencache.flush()
    if not out:
        refused.append(f"focus path: no focus tree file for {tag} was found, so the AI picks focuses")
    return out


def install(compiled: Compiled, mod_dir: Path, tag: str | None = None) -> list[Path]:
    """Write the compiled files into the installed mod folder.

    A focus tree another AI country's plan already patched is left alone (two AIs on one tree
    cannot both steer it), and this country's patched trees that its new plan no longer needs
    are removed. The event files are written for every AI country's answers at once
    (event_steer.install); installs are serialised, since play sessions plan AIs in threads."""

    prepared = None
    if compiled.index is not None:
        from . import event_steer

        # composed before the shared lock: it is the slow part, and other countries' live
        # installs wait on that lock (a restarted responder waited 8+ minutes, 12-27)
        try:
            prepared = event_steer.prepare(Path(mod_dir), compiled.index,
                                           (tag or _tag_of(compiled)).upper(), compiled.answers)
        except OSError:
            prepared = None
    with _INSTALL_LOCK, install_lock(mod_dir):
        return _install(compiled, mod_dir, tag, prepared)


_INSTALL_LOCK = threading.Lock()
#: How long a responder waits for another country's install of the mod (#576): one country's live
#: tables took 104 to 118 s offline (scripts/multi_overhead.py), and six countries install in turn.
INSTALL_WAIT_S = 1800.0


def install_lock(mod_dir: Path):
    """The cross-process lock every install into the mod takes (#576). chat.FileLock broke a lock
    older than 10 s, so a second LLM country's responder took over the first one's live install
    (about 100 s) and both wrote the shared dispatch and sizes files at once. This one is taken
    over only when its holder's process is gone."""
    from .cmdchannel import FileLock as OwnedLock

    path = Path(mod_dir) / ".llmb_install.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    return OwnedLock(path, stale_s=30.0, wait_s=INSTALL_WAIT_S)


def _install(compiled: Compiled, mod_dir: Path, tag: str | None, prepared=None) -> list[Path]:
    tag = (tag or _tag_of(compiled)).upper()
    focus_dir = Path(mod_dir) / "common" / "national_focus"
    for old in sorted(focus_dir.glob("*.txt")) if focus_dir.exists() else []:
        if _focus_owner(old) == tag and f"common/national_focus/{old.name}" not in compiled.files:
            old.unlink()
            # steer_patch's gated copy goes back in its place (2b), or live wants lose the file
            _restore_steer_copy(Path(mod_dir), compiled.index, f"common/national_focus/{old.name}")
    from . import hooks

    for old in hooks.owned_files(Path(mod_dir), tag):      # a feature's files this plan dropped
        if old.relative_to(Path(mod_dir)).as_posix() not in compiled.files:
            old.unlink(missing_ok=True)
    for rel in LEGACY_FILES:                  # one shared plan file from before: never two plans
        legacy = Path(mod_dir) / rel
        if legacy.exists():
            legacy.unlink()
    out = []
    for rel, text in compiled.files.items():
        path = Path(mod_dir) / rel
        if rel.startswith("common/national_focus/") and path.exists():
            from . import steer_patch

            owner = _focus_owner(path)
            if owner is None and steer_patch.owned(path):
                owner = tag       # steer_patch's gated copy: the plan's copy composes over it (2b)
            if owner not in (tag, ""):
                compiled.refused.append(f"focus path: {path.name} is steered by {owner or 'another mod'}'s "
                                        "plan already, so the AI picks this country's focuses")
                continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        out.append(path)
    from . import say_rules

    say_rules.uninstall(Path(mod_dir), tag)       # a plan without says leaves none
    out += say_rules.write(Path(mod_dir), compiled.say_files)
    out.append(write_hourly(Path(mod_dir)))
    if compiled.index is not None:
        from . import event_steer

        # The plan files are written by now: an event-file failure is reported, never thrown,
        # so the plan, its run dir and the reply already sent stay one story (review 12-16).
        try:
            out += event_steer.install(Path(mod_dir), compiled.index, tag, compiled.answers,
                                       compiled.refused, prepared)
        except (OSError, TimeoutError, event_steer.BookError) as exc:
            compiled.refused.append(f"events: the event files were not updated ({exc}); the "
                                    "answers in force are those of the last install")
    return out


def _restore_steer_copy(mod_dir: Path, index, rel: str) -> Path | None:
    """Write steer_patch's gated copy of the focus file ``rel`` (no plan flags) when steer_patch
    is installed in ``mod_dir`` and the playset holds the file; else nothing."""
    from . import focus_steer, steer_patch

    if index is None or steer_patch.installed_fingerprint(mod_dir) is None:
        return None
    try:
        source = steer_patch.source_files(index, "focus").get(rel)
        rows = focus_steer.gate_rows(index, rel)
        if source is None or not rows:
            return None
        text, _count = steer_patch.patch_text("focus", steer_patch.read_text(source), rows)
    except Exception:  # noqa: BLE001 - the game's own weights then, until the next live install
        return None
    path = mod_dir / rel
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(steer_patch.with_header(text))
    return path


def _tag_of(compiled: Compiled) -> str:
    for rel in compiled.files:
        match = re.search(r"llm_bridge_plan_([A-Z0-9]{3})\.txt$", rel)
        if match:
            return match.group(1)
    return ""


def uninstall(mod_dir: Path, tag: str | None = None) -> list[Path]:
    """Remove plan files: one country's, or every AI country's (the mod then plays no plan)."""
    mod_dir = Path(mod_dir)
    gone = []
    if tag:
        paths = [mod_dir / effects_file(tag), mod_dir / on_actions_file(tag)]
    else:
        paths = [mod_dir / rel for rel in LEGACY_FILES]
        paths += sorted((mod_dir / "common" / "scripted_effects").glob("llm_bridge_plan_*.txt"))
        paths += sorted((mod_dir / "common" / "on_actions").glob("llm_bridge_plan_*.txt"))
    from . import event_steer

    for path in sorted((mod_dir / "common" / "national_focus").glob("*.txt")):
        owner = _focus_owner(path)
        if owner is not None and (not tag or owner in (tag.upper(), "")):
            paths.append(path)
    from . import hooks

    paths += hooks.owned_files(mod_dir, tag)
    for path in paths:
        if path.exists():
            path.unlink()
            gone.append(path)
    from . import say_rules

    with _INSTALL_LOCK, install_lock(mod_dir):
        gone += event_steer.uninstall(mod_dir, tag)
        gone += say_rules.uninstall(mod_dir, tag)
        if (mod_dir / "common").is_dir():
            write_hourly(mod_dir)          # the countries left, or the empty stub
    return gone


_PLAN_EFFECTS = re.compile(r"^llm_bridge_plan_([A-Z0-9]{3})\.txt$")


def installed_tags(mod_dir: Path) -> list[str]:
    """The countries whose plan files are in the installed mod."""
    folder = Path(mod_dir) / "common" / "scripted_effects"
    if not folder.is_dir():
        return []
    return sorted(m.group(1) for p in folder.glob("llm_bridge_plan_*.txt")
                  if (m := _PLAN_EFFECTS.match(p.name)))


def hourly_plan_text(tags) -> str:
    """``llm_bridge_hourly_plan``: one branch per installed country, which the mod's hourly
    chain runs in each harness country's scope (modgen.HOURLY_PLAN_PATH; empty: the stub)."""
    from . import modgen

    tags = sorted({t.upper() for t in tags})
    if not tags:
        return modgen.hourly_plan_stub()
    return "\n".join([
        "# WRITTEN by hoi4-harness (src/hoi4_harness/baked.py install): the baked plans' rules,",
        "# checked every game hour in the country's own scope (the reflex layer).",
        "llm_bridge_hourly_plan = {",
        *(f"\tif = {{ limit = {{ tag = {t} }} llm_bridge_plan_rules_{t} = yes }}" for t in tags),
        "}",
        ""])


def write_hourly(mod_dir: Path) -> Path:
    """Rewrite the installed hourly plan hook from the plan files present (call under
    _INSTALL_LOCK): each responder installs only its own country, so the hook is derived from
    what is installed, never from one process's memory."""
    from . import modgen

    path = Path(mod_dir) / modgen.HOURLY_PLAN_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    text = hourly_plan_text(installed_tags(mod_dir))
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)
    return path


# --- the model -------------------------------------------------------------------------


def reference(index, tag: str, limit: int = 400, start: str | None = None) -> str:
    """What the plan can name, from the playset: ids the model would otherwise guess. ``start``:
    the bookmark, so the state list is the one on that date, not 1936's (#327)."""
    if index is None:
        return ""
    parts = []
    try:
        from . import focus_info

        focuses = index.focuses_for(tag)
        texts = focus_info.raw(index)
        lines = [focus_info.line(focus, index.focus_name(focus.id)
                                 if hasattr(index, "focus_name") else None, texts.get(focus.id))
                 for focus in focuses.values()]
        parts.append(f"National focuses of {tag} (id (name) <- prerequisites; / = any of; "
                     "[days]; x = taking it closes these; (if) = it has a condition of its own; "
                     "open the focus view for what one "
                     "gives):\n"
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
        on = START_DATES.get(str(start or "1936"))
        own = [st for st in index.states.values() if st.owner_at(on) == tag]
        parts.append(f"States {tag} owns at the start (id name):\n" + ", ".join(
            f"{st.id} {st.name}" for st in sorted(own, key=lambda st: int(st.id))))
        parts.append("Technologies:\n" + ", ".join(sorted(index.technologies)))
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import baked_effects

        parts += baked_effects.reference_lines(index)
    except Exception:  # noqa: BLE001 - the sheet is a help; a part that fails is left out
        pass
    return "\n\n".join(parts)


#: The game's two bookmarks (common/bookmarks/*.txt), as the plan prompt names them (#327).
STARTS = {
    "1936": "starting 1 January 1936 (the 1936 bookmark)",
    "1939": "starting 14 August 1939 (the 1939 bookmark). The game sets up the historical situation "
            "of that date: the annexations, focuses, laws and alliances of 1936 to 1939 are already "
            "in place as they happened in history, so plan from August 1939, not from 1936",
}

#: The bookmarks' dates (common/bookmarks/*.txt), for the history blocks dated before them.
START_DATES = {"1936": (1936, 1, 1), "1939": (1939, 8, 14)}


def start_text(start: str | None) -> str:
    """How the plan prompt names the start; an unknown start is refused, never guessed."""
    key = str(start or "1936")
    if key not in STARTS:
        raise ValueError(f"start {start!r}: the game's bookmarks are {', '.join(STARTS)}")
    game = playset_text.current()
    if game.conversion:                 # its own bookmark's date; the base game's history is not its
        from types import SimpleNamespace

        from .situation import start_bookmark

        year, month, day = start_bookmark(SimpleNamespace(playset=game.playset), key)[0]
        return f"starting {day} {calendar.month_name[month]} {year}"
    if key == "1939" and game.scope.kind == "modded":
        return STARTS[key].replace("The game sets up", "The base game sets up")
    return STARTS[key]


#: The playset's country names and mod (playset_names.from_index), set once per process by
#: make_plan: every prompt names a country as the playset does, "Russian Republic (RUS)", and
#: says which mod the game runs. Until then (and in vanilla without names) the tag alone.
PLAYSET: dict = {"names": {}, "mod": None}


def set_playset(names: dict[str, str] | None, mod: str | None) -> None:
    PLAYSET["names"], PLAYSET["mod"] = dict(names or {}), mod


def who(tag: str) -> str:
    """``Russian Republic (RUS)`` from the playset's names, else the tag."""
    from .playset_names import label

    return label(PLAYSET["names"].get(str(tag).upper()), tag)


def game_text() -> str:
    mod = PLAYSET.get("mod")
    return "Hearts of Iron IV 1.20" + (f" with the mod {mod}" if mod else "")


def framing(tag: str, start: str | None = None) -> str:
    """Who the model is (#467): the country, in full control, doing as it pleases. Nothing about
    how to sound or what to tell anyone. The country is named as the playset names it, and the
    mod is said: a tag alone in KaiserreduX is another country than in the base game."""
    return (f"You are {who(tag)} in {game_text()}, {start_text(start)}. You are in full "
            f"control of {tag} and do as you please.")


def others_text(tag: str, player: str, person: bool = True) -> str:
    """The other side of the game, as a fact."""
    if person:
        return f"A person plays {who(player)}."
    return f"No person plays in this game; {who(player)} is played by another LLM, as you are."


def system_prompt(tag: str, player: str, instructions: str | None = None, sheet: str = "", *,
                  person: bool = True, start: str | None = None, brief: str | None = None) -> str:
    """The plan prompt. ``person=False``: no person plays; ``player`` is another LLM-run country
    (a ``--no-person`` run), and the prompt says so (#321). ``start``: the bookmark the game
    starts from, "1936" or "1939" (#327). ``brief``: the person's brief about the country and
    the setup (situation.py), kept in the standing context (#467)."""
    specs = []
    for name in ACTIONS:
        spec = catalog.get(name)
        if spec is not None:
            text = DESCRIPTIONS.get(name, spec.description)
            specs.append(f"- {name}: {text}\n  arguments: {json.dumps(spec.parameters)}")
    from . import baked_effects

    for name, order in baked_effects.ORDERS.items():
        specs.append(f"- {name}: {order.description}\n  arguments: {json.dumps(order.parameters)}")
    from . import hooks

    hooks.load()
    for name, order in hooks.ORDERS.items():
        specs.append(f"- {name}: {order.description}\n  arguments: {json.dumps(order.parameters)}")
    specs.append(f"- {FOCUS_ORDER}: the national focuses you want, in the order you want them, or a goal "
                 "focus to work towards (its prerequisites first); the game's AI then takes these "
                 "over any other it could take, and (live) never one in avoid (a later set_focus_path "
                 'replaces the path).\n  arguments: {"focuses": ["focus ids, in order"], '
                 '"goal": "focus id (optional)", "avoid": ["focus ids (optional)"]}')
    specs.append(f"- {EVENT_ORDER}: how you answer event windows, decided ahead: the option you "
                 "pick in each (a number from 1, or the "
                 "option's name), for country and news events; open the event view to read an "
                 "event's options first. Events you leave out are answered by the game's AI. You "
                 "hear of every event window the moment it is answered."
                 '\n  arguments: {"events": {"event id": "option number or name"}}')
    specs = [playset_text.fit(spec) for spec in specs]
    conditions = "\n".join(f"- {k}: {v}" for k, v in CONDITIONS.items())
    giver = "Instructions from the person, given before the game:" if person else \
        "Instructions given before the game:"
    told = (f"\n\n{giver}\n{instructions.strip()}\n" if instructions and instructions.strip() else "")
    from .situation import brief_block

    briefed = f"\n\n{brief_block(brief)}" if brief_block(brief) else ""
    ref = f"\n\nReference (ids from this game's files):\n{sheet}" if sheet else ""
    from .agent.prompts import LATITUDE

    return f"""{framing(tag, start)} {others_text(tag, player, person)}
{LATITUDE}
The game as it stands decides who leads {tag} and what has happened: the save, the views and the
news show it. An order is done when the game shows it done, not when you wrote it.{told}{briefed}

You act through a plan, and the harness compiles it into the game: rules checked every game hour
in {tag}'s scope. A rule runs its orders the first hour its condition holds. An order the game
refuses that hour (a law short of war support, a decision not yet available) is retried hourly
while the condition holds; once every order has run, the rule is done. A rule with
"every_weeks": N runs again every N weeks while its condition holds. Orders that cost political
power wait until {tag} can pay. The game's AI carries out what you steer and runs what you leave
alone (battle plans, division moves).
What a plan can steer: focus path, research, production (production_target), templates,
construction, laws, advisors, diplomacy, fronts.
A revised plan reaches the running game only when the harness says so (the live channel);
otherwise it runs from the next launch. You may change any part of the plan, your focus path and
your goals included, whenever you like.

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
        sheet: str = "", *, person: bool = True, start: str | None = None,
        brief: str | None = None) -> dict:
    """One model call; the JSON object it answered."""
    from .agent.llm.base import Msg
    from .agent.llm.claude_cli import extract_json

    system = system_prompt(tag, player, instructions, sheet, person=person, start=start,
                           brief=brief)

    def call(text: str):
        prose = getattr(client, "prose", None)
        if prose is not None:
            with prose():
                return client.complete(system, [Msg(role="user", text=text)])
        return client.complete(system, [Msg(role="user", text=text)])

    response = call(request)
    try:
        return extract_json(response.text)
    except ValueError:
        # Live 12-16 a chat answer came back as prose and the person waited a whole extra round:
        # one immediate retry with the answer it gave, asking for the JSON form only.
        again = call(request + "\n\nYour answer was:\n" + response.text[:6000]
                     + "\n\nIt had no JSON object. Reply with only the JSON object asked for.")
        return extract_json(again.text)


#: The model's last plan, kept before compiling so a crash does not lose a paid-for answer.
last_answer: dict = {}


#: The rule id the path chosen before the game goes in as (#467).
OWN_PATH_RULE = "own_path"


def goals_request(tag: str, tree: str, situation: str, world: str | None) -> str:
    """The pre-game goal-setting request (#467): the situation, the world and the focus tree."""
    return (
        f"Before the game starts, decide what {tag} goes for. Read your situation and your focus "
        "tree below, choose the path you take through the tree, and set your own goals for this "
        "game."
        + (f"\n\n{situation}" if situation else "")
        + (f"\n\n{world}" if world else "")
        + (f"\n\n{tree}" if tree else "\n\nThe focus tree could not be read: open the focus view.")
        + "\n\nReply with one JSON object and nothing else: "
        '{"analysis": "what the tree and the situation offer, and why you take this path", '
        '"goals": ["your goals for this game, in the order you mean to reach them, one line '
        'each"], "path": {"focuses": ["focus ids, in the order you will take them"], '
        '"goal": "focus id to work towards (optional)", "avoid": ["focus ids (optional)"]}}')


def set_goals(client, channel, tag: str, player: str, *, world: str | None = None, lookup=None,
              person: bool = True, start: str | None = None, brief: str | None = None,
              log=None) -> dict:
    """The model's own goals and path before the game (#467): ``{"analysis", "goals", "path",
    "left_out"}``. It reads its focus tree (focus_tree) and the brief, or without one the
    situation read from the files (situation.py). Focus ids the tree does not have are left out of
    the path and named in ``left_out``."""
    from . import focus_tree, situation

    index = getattr(channel, "index", None)
    done = situation.start_completed(index, tag, start) if index is not None else []
    try:
        tree = focus_tree.tree_text(index, tag, completed=done)
    except Exception as exc:  # noqa: BLE001 - an odd mod file must not cost the country its plan
        (log or _log)(f"focus tree of {tag} not read: {type(exc).__name__}: {exc}")
        tree = ""
    if brief and brief.strip():
        about = "The brief you were given is above, before the orders: read it first."  # once
    else:
        try:
            about = situation.situation_text(index, tag, start, world_read=bool(world))
        except Exception as exc:  # noqa: BLE001 - the situation is a help
            (log or _log)(f"situation of {tag} not read: {type(exc).__name__}: {exc}")
            about = ""
    request = goals_request(tag, tree, about, world)
    data = ask_looking(client, tag, player, request, None, "", lookup, person=person, start=start,
                       brief=brief, log=log)
    data = data if isinstance(data, dict) else {}
    known = set(index.focuses_for(tag.upper())) if index is not None and hasattr(index, "focuses_for") \
        else None
    raw = data.get("path") if isinstance(data.get("path"), dict) else {}
    left_out: list[str] = []

    def keep(ids) -> list[str]:
        out = []
        for f in ids if isinstance(ids, list) else []:
            if not isinstance(f, str):
                continue
            if known is not None and f not in known:
                left_out.append(f)
            elif f not in out:
                out.append(f)
        return out

    path: dict = {"focuses": [f for f in keep(raw.get("focuses")) if f not in done]}
    goal = raw.get("goal")
    if isinstance(goal, str) and goal:
        if known is None or goal in known:
            path["goal"] = goal
        else:
            left_out.append(goal)
    avoid = keep(raw.get("avoid"))
    if avoid:
        path["avoid"] = avoid
    goals = [str(g) for g in data.get("goals") or [] if str(g).strip()] \
        if isinstance(data.get("goals"), list) else ([str(data["goals"])] if data.get("goals") else [])
    return {"analysis": str(data.get("analysis") or ""), "goals": goals, "path": path,
            "left_out": left_out}


def goals_text(tag: str, chosen: dict) -> str:
    """What the plan request says of the goals the model set itself."""
    path = chosen.get("path") or {}
    goals = chosen.get("goals") or ["(none)"]
    return (f"Before the game you set {tag}'s goals:\n- " + "\n- ".join(goals)
            + f"\nYour path through the focus tree: {json.dumps(path)}"
            + (f"\n(Not in your tree, left out: {', '.join(chosen['left_out'])})"
               if chosen.get("left_out") else "")
            + (f"\nThe harness puts that path in your plan as rule {OWN_PATH_RULE} ({FOCUS_ORDER}, "
               "from the first week). Write the rest of the plan to reach your goals; a rule of "
               f"yours with the id {OWN_PATH_RULE} replaces it." if path.get("focuses") or path.get("goal")
               else f"\nThat path names no focus still to take, so no {FOCUS_ORDER} rule was put in "
                    "your plan: write one yourself if you want one. Write the plan to reach your "
                    "goals."))


def with_goals(plan: dict, chosen: dict | None) -> dict:
    """``plan`` with the goals the model set (``goals``, ``analysis``) and its chosen path as the
    ``own_path`` rule in front, unless the plan has a rule of that id itself."""
    if not chosen or not isinstance(plan, dict):
        return plan
    plan = dict(plan)
    for key in ("goals", "analysis"):
        if chosen.get(key):
            plan[key] = chosen[key]
    rules = [r for r in plan.get("rules") or [] if isinstance(r, dict)]
    path = chosen.get("path") or {}
    if (path.get("focuses") or path.get("goal")) and not any(
            str(r.get("id")) == OWN_PATH_RULE for r in rules):
        rules.insert(0, {"id": OWN_PATH_RULE, "when": {"always": True},
                         "do": [{"name": FOCUS_ORDER, "arguments": path}],
                         "why": "the path chosen before the game"})
    plan["rules"] = rules
    return plan


def make_plan(client, channel, tag: str, player: str, request: str = "",
              retries: int = 1, instructions: str | None = None, world: str | None = None,
              lookup=None, *, person: bool = True, start: str | None = None,
              brief: str | None = None, before_compile=None) -> tuple[dict, Compiled]:
    """Ask for a plan, compile it, and give the model one go at what was refused. With a game in
    progress, ``world`` and ``lookup`` (game_context) let it see the game before it writes.
    ``person=False``: ``player`` is another LLM country, not a person, so a ``say`` to the
    person is refused rather than sent to that country (#321).

    Without ``instructions`` the model first sets its own goals and path (set_goals, #467); the
    plan carries them. ``brief``: the person's brief (situation.py), read before the goals and
    kept in the prompt. ``before_compile``: called once, after the model's plan has arrived and
    before it is compiled (play-ai waits there for the country's read-ahead, #1093)."""
    watch = (player,) if person else ()
    playset_text.use(getattr(getattr(channel, "index", None), "playset", None))
    if not PLAYSET["names"] and PLAYSET["mod"] is None:
        from .playset_names import from_index

        set_playset(*from_index(getattr(channel, "index", None)))
        playset_countries.lexicon()     # a conversion's names are read once here, not in a chat turn
    chosen = None
    if not (instructions and instructions.strip()):
        chosen = set_goals(client, channel, tag, player, world=world, lookup=lookup,
                           person=person, start=start, brief=brief)
        last_answer["goals"] = chosen
    ask_text = ((request or f"Write {tag}'s plan for this game.")
                + (f"\n\n{goals_text(tag, chosen)}" if chosen else "")
                + (f"\n\n{world}" if world else ""))
    sheet = reference(getattr(channel, "index", None), tag, start=start)
    plan = with_goals(ask_looking(client, tag, player, ask_text, instructions, sheet, lookup,
                                  person=person, start=start, brief=brief), chosen)
    last_answer["plan"] = plan
    if before_compile is not None:
        before_compile()
    compiled = compile_plan(plan, tag, channel, watch)
    for _ in range(retries):
        if not compiled.refused:
            break
        fix = (f"{ask_text}\n\nYour plan was:\n{json.dumps(plan)}\n\nThese parts could not be "
               "compiled and were left out:\n- " + "\n- ".join(compiled.refused)
               + "\n\nReply with the whole plan again, fixed.")
        if chosen and any(r.startswith(f"rule {OWN_PATH_RULE}:") for r in compiled.refused):
            # The chosen path itself did not compile: not put back again; the model's fixed plan
            # carries its own set_focus_path if it wants one.
            chosen = {**chosen, "path": {}}
            fix += f" Your {OWN_PATH_RULE} path is not put in again: include a fixed one yourself."
        plan = with_goals(ask(client, tag, player, fix, instructions, sheet, person=person,
                              start=start, brief=brief), chosen)
        last_answer["plan"] = plan
        compiled = compile_plan(plan, tag, channel, watch)
    return plan, compiled


def game_context(user_dir: Path | None, game_dir: Path, index, tag: str, player: str,
                 game_log: Path | None, sight: GameSight | None = None, *, person: bool = True):
    """``(text, lookup)`` for a plan written while a game is in progress: the live picture, the
    world from the newest save, and the views to open; ``(None, None)`` without a save. Pass the
    chat's ``sight`` to read the save once for both (a 74 MB save takes about two minutes)."""
    if user_dir is None:
        return None, None
    if sight is None:
        sight = GameSight.build(user_dir, game_dir, index, tag, player, game_log, person=person)
    if not sight.ready.is_set():
        sight.read_now()
    if sight.watch.text is None:
        return None, None
    # Tier A, then the government and own-country parts of tier B (a plan needs the detail),
    # and where the rest is.
    return sight.plan_world(), sight.lookup


#: Where a bookmark's start save is kept under a country's run dir (start_context): a folder of
#: its own per bookmark, laid out as a user folder, so the sight reads that one file and nothing
#: else.
START_SAVE = "start_{start}/save games/start.hoi4"


def _start_day(start: str | None) -> str:
    year, month, day = START_DATES[str(start or "1936")]
    return f"{year:04d}-{month:02d}-{day:02d}"


def _save_day(path: Path) -> str | None:
    """The day a text save is dated (``1936-01-01``), or None (binary, unreadable, no date)."""
    from .adapters.savegame import save_date
    from .shared_read import read_shared

    try:
        head = read_shared(Path(path), 4096).decode("utf-8", errors="replace")    # #1467
    except OSError:
        return None
    if not head.startswith("HOI4txt"):
        return None
    match = re.search(r'\bdate="?([\d.]+)', head)
    return save_date(match.group(1)) if match else None


def _copy_atomic(src: Path, dst: Path) -> None:
    """``src`` to ``dst`` through a ``.part`` file: a copy cut short never stands as ``dst``."""
    from .shared_read import copy_shared

    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    copy_shared(src, part)                       # a save: never in the game's way (#1554)
    os.replace(part, dst)


def bookmark_save(save_dir: Path | None, start: str | None, keep_dir: Path | None = None
                  ) -> Path | None:
    """A text save dated the bookmark's start day (any hour), or None: the world as the start
    screen shows it, before anything of any game has happened (X2: a human looks at the start
    screen before playing). The newest such save in ``save_dir`` comes first (a newer game
    version or playset writes a newer one) and is copied to ``keep_dir``; the copy kept there by
    an earlier session is used when the save folder has none. A save of any other date is never
    taken: that is another game's progress (#384)."""
    from .adapters.savegame import save_files

    day = _start_day(start)
    kept = Path(keep_dir) / START_SAVE.format(start=str(start or "1936")) if keep_dir else None
    if save_dir is not None and Path(save_dir).is_dir():
        for path, _mtime in save_files(Path(save_dir)):
            if _save_day(path) != day:
                continue
            if kept is None:
                return path
            try:
                _copy_atomic(path, kept)
                return kept
            except OSError:
                return path
    if kept is not None and kept.is_file() and _save_day(kept) == day:
        return kept
    return None


class _NoStartTree:
    """Holds the world-file builder slot of the start save's folder (world_file_view.builder),
    so reading the start save for a plan starts no tree build and no thread of its own."""
    ctx = None
    error = None
    started_at = None
    ready = False

    def __init__(self):
        self.world = types.SimpleNamespace(last=None)

    def start(self):
        return self

    def stop(self) -> None:
        pass


#: The world tree's header line, which the start sight has no tree for.
_TREE_LINE = "- the world file (view world"


def start_context(user_dir: Path | None, game_dir: Path, index, tag: str, player: str,
                  start: str | None, *, keep_dir: Path, person: bool = True):
    """``(text, lookup, save)`` for a new game's plan: the world read from the bookmark's start
    save (:func:`bookmark_save`) through the same sight and views a plan written mid-game gets
    (:func:`game_context`), headed so the model knows nothing has happened yet; ``(None, None,
    None)`` without such a save (the plan is then written from the bookmark alone, as before).

    The save is read from the kept copy's own folder under ``keep_dir`` (touched, so the session
    filter of world.fits takes it as this session's), never from the save folder, where the
    newest save may be another game's. No world tree is built from it (the ``world`` view says
    so), and the intel ledger it publishes is taken back after the read, so the game's own sight
    is never gated by the start day's intel."""
    if user_dir is None:
        return None, None, None
    save = bookmark_save(Path(user_dir) / "save games", start, keep_dir)
    if save is None:
        return None, None, None
    from . import fog

    kept = Path(keep_dir) / START_SAVE.format(start=str(start or "1936"))
    ledger = fog.published(tag)
    try:
        if save != kept:            # the kept copy could not be written: read a fresh one there
            _copy_atomic(save, kept)
        # this session's file for world.fits' session filter: stamped no earlier than the
        # session itself, since the file clock can lag the time.time() it was stamped with
        # (#1628: a touch within one tick of begin_campaign read as a save from before it)
        from . import world as _W

        now = max(time.time(), getattr(_W.CAMPAIGN, "started", 0.0) or 0.0)
        os.utime(kept, (now, now))
        root = kept.parent.parent
        try:
            from . import world_file_view as V

            with V._GUARD:
                V._BUILDERS.setdefault((tag.upper(), (player or "").upper(), str(kept.parent)),
                                       _NoStartTree())
        except ImportError:
            pass
        sight = GameSight.build(root, Path(game_dir), index, tag, player, None, person=person)
        text, lookup = game_context(root, Path(game_dir), index, tag, player, None, sight,
                                    person=person)
    except Exception as exc:  # noqa: BLE001 - the plan is then written from the bookmark alone
        _log(f"start save {save} not read for {tag}: {type(exc).__name__}: {exc}")
        text, lookup = None, None
    finally:
        if ledger is None:
            fog.withdraw(tag)
        else:
            fog.publish(tag, *ledger)
    if not text:
        # an unreadable kept copy must not stand in for a good save next time
        kept.unlink(missing_ok=True)
        return None, None, None
    text = "\n".join(line for line in text.split("\n") if not line.lstrip().startswith(_TREE_LINE))
    head = (f"The game has not started yet. Below is the world on the start day of the "
            f"{start or '1936'} bookmark ({_start_day(start)}), read from a save of that day: what "
            "the start screen shows. Nothing in it has happened in this game; plan from it.")

    def start_lookup(view, ident=None):
        if str(view) == "world":
            return {"view": "world", "error": "the world file is built once the game runs; "
                                              "before the start the other views show the world"}
        return lookup(view, ident)

    return f"{head}\n\n{text}", (start_lookup if lookup is not None else None), save


def focus_view(index, tag: str, run_dir: Path | None = None):
    """``(ident, completed, current) -> dict``: the focus screen for WorldWatch (focus_info.view),
    with the live focus path in force (``steer``, focus_steer.summary)."""
    from . import focus_info, focus_steer

    def view(ident, completed, current=None):
        out = focus_info.view(index, tag, ident, completed, current)
        if "error" not in out:
            out["steer"] = focus_steer.summary(tag, run_dir)
        return out

    return view


def offline_channel(game_dir: Path, tag: str, mod_dirs=()):
    """A console channel that only plans (no driver, nothing sent), for compiling. ``mod_dirs``:
    the playset's mod folders in load order (play-ai passes the person's, wave 3d), so the index,
    and every table built from it, is the merged playset's, not vanilla's."""
    from .adapters.console import ConsoleChannel, ConsoleConfig
    from .config import HarnessConfig

    config = HarnessConfig(game_dir=Path(game_dir), country=tag,
                           mod_dirs=[Path(m) for m in mod_dirs or ()])
    from types import SimpleNamespace

    # No driver sends anything; a few planners ask whether this is a dry run (it is).
    driver = SimpleNamespace(dry_run=True, _sleep=lambda seconds: None)
    index = config.build_index()
    from .modgen import target_tags

    # #703: the install writes the directive blocks for every country tag of this playset
    # (modgen.write_playset_tags), so the plan and the live leaves may name any of them
    return ConsoleChannel(driver, ConsoleConfig(country=tag, target_tags=target_tags(
                              getattr(index, "tags", None) or ())),
                          index=index, sleep=lambda seconds: None)


# --- the chat --------------------------------------------------------------------------


def merge_rules(rules: list, changed: list, drop) -> list:
    """The plan in force with ``changed`` rules put in (same id: in its place; new id: at the
    end) and the ``drop`` ids taken out."""
    gone = {str(d) for d in drop} if isinstance(drop, list) else set()
    news = {str(r.get("id")): r for r in changed if isinstance(r, dict) and r.get("id")}
    from .plan_readback import carry_done

    # #516: a replaced rule keeps what its earlier version put in force (the game still holds it)
    out = [carry_done(r, news.pop(str(r.get("id")))) if str(r.get("id")) in news else r
           for r in rules if isinstance(r, dict) and str(r.get("id")) not in gone]
    out += [r for r in changed if isinstance(r, dict)
            and (not r.get("id") or str(r.get("id")) in news) and str(r.get("id")) not in gone]
    return out


#: Mid-game (#467): the path and the goals are the model's to change at any time.
REPLAN_TEXT = ("You may change your focus path (a new set_focus_path) and your goals whenever "
               "you like. ")


def goals_line(plan: dict) -> str:
    """The goals the plan carries (set before the game, #467), as a prompt line ('' without)."""
    goals = [str(g) for g in plan.get("goals") or []] if isinstance(plan, dict) else []
    return ("Your goals (you set them; change them as you see fit):\n- " + "\n- ".join(goals)
            + "\n\n") if goals else ""


_STAMP = re.compile(r"^\[[^\]]*\]\[(?P<y>\d{4})\.(?P<m>\d{2})\.(?P<d>\d{2})")
_FOCUS = re.compile(r"LLMB\|v\d+\|focus\|tag=(?P<tag>[A-Z0-9]{3})\|id=(?P<id>\S+)")
_RULE = re.compile(r"LLMB\|v\d+\|plan\|tag=(?P<tag>[A-Z0-9]{3})\|rule=(?P<rule>[A-Za-z0-9_]+)$")
#: Not kinds 34/35, the peace conference lines (the peace plugin reports them).
#: ``other`` is optional: the mod logs a capitulation with none (12-18, #371).
_WAR = re.compile(r"LLMB\|v\d+\|evt\|tag=(?P<a>[A-Z0-9]{3})(?:\|other=(?P<b>[A-Z0-9]{3}))?"
                  r"\|kind=(?P<k>\d+)\|")
#: The bridge's evt kinds (mod on_actions; ROOT is ``a``, FROM is ``b``) and how each reads.
#: Live 12-16 every kind read "war: A and B", the daily justification pulse included, and
#: annexations away from the two players were dropped: SOV missed the Baltics changing hands.
#: Kinds not here (22 justifying, 34/35 peace conference, ...) go to the plugins' news parsers.
_WAR_KINDS = {
    "1": "war: {a} declared war on {b}",
    "2": "war: {a} capitulated ({b} on the other side)",
    # on_war_relation_added: ROOT on the attacker's side, FROM on the defender's; not who joined
    # (ENG joining POL's defence logs as GER/ENG). "entered a war against" read as a direction:
    # rehearsal 5 (12-18) had GER say "greece just went to war against us". Neutral wording.
    "21": war_ledger.WAR_SIDES,
    "23": "{a} annexed {b}",
    "24": "{a} became a subject of {b}",
    "25": "{a} joined {b}'s faction",
}
_VOL_BEGIN = re.compile(r"LLMB\|v\d+\|volbegin\|")
_EVENT = re.compile(r"LLMB\|v\d+\|event\|id=(?P<id>[^|]+)\|opt=(?P<n>\d+)\|tag=(?P<tag>[A-Z0-9]{3})")
_VOL = re.compile(r"LLMB\|v\d+\|vol\|from=(?P<a>[A-Z0-9]{3})\|to=(?P<b>[A-Z0-9]{3})\|n=(?P<n>\S+)")
_DIPLO = re.compile(r"LLMB\|v\d+\|diplo\|")
_GOVERNMENT = re.compile(r"LLMB\|v\d+\|evt\|tag=[A-Z0-9]{3}\|kind=38\|")
#: Game days within which the same note again is the same news (DEN's ruling party logged three
#: times one evening; the capitulation window beside the mod's own capitulation line).
SAME_NOTE_DAYS = 3


class GameNews:
    """What happened in the game since the last look, for a player who may want to speak first.

    Reads game.log from where it stopped: rules of the plan that started, the country's focus
    changing, wars involving either player, and the in-game month (a quiet stretch of months is
    news of its own: the player may want to say something anyway)."""

    def __init__(self, log_path: Path | None, tag: str, player: str):
        self.path, self.tag, self.player = log_path, tag.upper(), player.upper()
        self.offset: int | None = None
        self.focus: str | None = None
        self.month: tuple[int, int] | None = None
        self.date: str | None = None
        #: (sender, receiver) -> band, from the weekly volunteer lines; None until the first week.
        self.volunteers: dict[tuple[str, str], str] | None = None
        self._week: dict[tuple[str, str], str] = {}
        self._week_date: str | None = None
        #: event_steer.Events, to name an event and the option taken; None: ids only.
        self.events = None
        #: The raw lines the last read() took (the responder's tail feeds them to the world
        #: tree, the line detectors and the wakes: game.log is read once).
        self.lines: list[str] = []
        #: note text -> the day it was last made (SAME_NOTE_DAYS).
        self._said: dict[str, str] = {}

    def _close_week(self, notes: list[str]) -> None:
        """A week's volunteer lines are complete: report what changed against the week before."""
        if self._week_date is None:
            return
        week, self._week, self._week_date = self._week, {}, None
        if self.volunteers is not None:
            for (a, b), band in week.items():
                was = self.volunteers.get((a, b))
                if was != band:
                    notes.append(f"volunteers: {a} has {band} volunteer division(s) with {b}"
                                 + (f" (was {was})" if was else " (new)"))
            for (a, b) in sorted(self.volunteers.keys() - week.keys()):
                notes.append(f"volunteers: {a} no longer has volunteers with {b}")
        self.volunteers = week

    def read(self) -> list[str]:
        return [text for _date, text in self.read_dated()]

    def read_dated(self) -> list[tuple[str | None, str]]:
        """``read()`` with each note's game date: the stamp of the line it came from (#362: an
        undated note waited months for a speak turn and read as current news)."""
        if self.path is None:
            return []
        try:
            size = Path(self.path).stat().st_size
            if self.offset is None or size < self.offset:      # first look, or a new game.log
                self.offset = size if self.offset is None else 0
            with Path(self.path).open("rb") as handle:
                handle.seek(self.offset)
                chunk = handle.read()
            self.offset += len(chunk)
        except OSError:
            self.lines = []
            return []
        notes: list[str] = []
        dated: list[tuple[str | None, str]] = []
        self.lines = chunk.decode("utf-8", "replace").splitlines()
        for line in self.lines:
            stamp = _STAMP.match(line)
            if stamp:
                self.date = f"{stamp['y']}-{stamp['m']}-{stamp['d']}"
                self.month = (int(stamp["y"]), int(stamp["m"]))
            if m := _RULE.search(line):
                if m["tag"] == self.tag:
                    notes.append(f"your plan's rule '{m['rule']}' started")
            elif m := _FOCUS.search(line):
                if m["tag"] == self.tag and m["id"] != self.focus:
                    if self.focus is not None:
                        notes.append(f"your country moved on to the focus {m['id']}")
                    self.focus = m["id"]
            elif m := _EVENT.search(line):
                # Every event line is a window this country saw (event_steer.py): its own events,
                # and every other country's World News (rehearsal 5 dropped 42 of 200: the USSR
                # occupying eastern Poland, the Vienna Award, the warlords capitulating). A hidden
                # event shows no window (world_news.event_item returns None).
                item = world_news.event_item(m["id"], int(m["n"]), m["tag"], self.tag, self.events,
                                             self.date or "")
                if item is not None:
                    notes.append(item.text)
            elif _DIPLO.search(line) or _GOVERNMENT.search(line):
                # A ruling party changing anywhere (evt 38; logged, read by nothing before) and
                # the mod's diplo lines (docs/llmb-diplo.md).
                if text := world_news.note_text(line, self.tag, self.events):
                    notes.append(text)
            elif _VOL_BEGIN.search(line):
                self._close_week(notes)
                self._week_date, self._week = self.date or "?", {}
            elif m := _VOL.search(line):
                if self._week_date is not None:
                    self._week[(m["a"], m["b"])] = m["n"]
            elif (m := _WAR.search(line)) and m["k"] in _WAR_KINDS and (m["b"] or m["k"] == "2"):
                notes.append(_WAR_KINDS[m["k"]].format(a=m["a"], b=m["b"]) if m["b"]
                             else f"war: {m['a']} capitulated")
            else:
                notes += hooks.notes(line, self.tag)
            if self._week_date is not None and stamp and self.date != self._week_date:
                self._close_week(notes)
            for n in notes[len(dated):]:
                dated.append((self.date, n))
        return self._once(dated)

    def _once(self, dated: list[tuple[str | None, str]]) -> list[tuple[str | None, str]]:
        """The notes not made already within SAME_NOTE_DAYS game days."""
        out = []
        for date, text in dated:
            day = world_news.iso_day(date)
            last = self._said.get(text)
            if last and day and 0 <= world_news._days(last, day) <= SAME_NOTE_DAYS:
                continue
            if day:
                self._said[text] = day
            out.append((date, text))
        if len(self._said) > 2000:
            self._said = dict(list(self._said.items())[-1000:])
        return out


#: News lines put in one prompt: the newest, wars first.
NOTES_SHOWN = 30


#: A war line one actor repeats against many countries on one day (a mass declaration): a
#: declaration, a kind 21 line (WAR_SIDES), or the kind 21 line's older wording.
_WAR_LINE = re.compile(r"^war: (?P<a>[A-Z0-9]{3}) (?:(?P<verb>entered a war against|declared war on) "
                       r"(?P<b>[A-Z0-9]{3})|(?P<sides>and) (?P<b2>[A-Z0-9]{3}) at war "
                       r"\((?P=a) on the attacking side\))$")
#: That many or more such lines from one actor on one date are one event.
COLLAPSE_AT = 3


def _pair(item) -> tuple[str | None, str]:
    if isinstance(item, (tuple, list)) and len(item) == 2:
        return item[0], str(item[1] or "")
    return None, str(item or "")


def collapse_wars(items) -> list:
    """One line for a mass declaration (#362): COLLAPSE_AT or more "war: A entered a war against
    X" (or "declared war on") lines with the same actor and date become "war: A entered wars
    against 22 countries (ENG, FRA, POL, ...)", where the first of them stood. ``items``:
    ``(date, text)`` pairs or strings; the result has the same shape. On 12-18 Italy's and its
    subjects' 88 declarations of one April week filled the speak prompt's 30 news slots."""
    items = list(items or [])
    groups: dict[tuple, list[str]] = {}
    for item in items:
        date, text = _pair(item)
        if m := _WAR_LINE.match(text):
            groups.setdefault((date, m["a"], m["verb"] or m["sides"]), []).append(m["b"] or m["b2"])
    out, done = [], set()
    for item in items:
        date, text = _pair(item)
        m = _WAR_LINE.match(text)
        key = (date, m["a"], m["verb"] or m["sides"]) if m else None
        if key is None or len(groups[key]) < COLLAPSE_AT:
            out.append(item)
            continue
        if key in done:
            continue
        done.add(key)
        others = list(dict.fromkeys(groups[key]))
        shown = ", ".join(others[:4]) + (", ..." if len(others) > 4 else "")
        if m["sides"]:
            line = (f"war: {m['a']} at war with {len(others)} countries ({m['a']} on the "
                    f"attacking side: {shown})")
        else:
            verb = "entered wars against" if m["verb"].startswith("entered") else "declared war on"
            line = f"war: {m['a']} {verb} {len(others)} countries ({shown})"
        out.append((date, line) if isinstance(item, (tuple, list)) else line)
    return out


def dated_text(item, today: str | None = None) -> str:
    """A news line or reason with its game date in front, ``[1940-10-09] war: ...`` (#362), and
    with ``today`` its age too, ``[1940-10-09, 4 weeks ago] war: ...``: rehearsal 5 (12-18) said
    "a couple weeks back" of six weeks when the model had to count from the date itself."""
    date, text = _pair(item)
    # world_news.iso_day reads the mod's [GetDateText] too: taking its numbers in order made
    # " 1:00, 21 September, 1940" read [0001-00-21] (rehearsal 5).
    iso = world_news.iso_day(date)
    if iso:
        age = war_ledger.ago(iso, today)
        return f"[{iso}{', ' + age if age else ''}] {text}"
    return text


def since_you_looked(notes, today: str | None = None) -> str:
    """The news since the last prompt: wars first, then the rest, each newest first, up to
    NOTES_SHOWN (live 12-16 the prompt kept the 30 oldest). ``notes``: strings or ``(date,
    text)`` pairs; a dated one is shown with its date (and its age before ``today``), and a mass
    declaration is one line."""
    if not notes:
        return ""
    notes = collapse_wars(notes)
    wars = [n for n in notes if _pair(n)[1].startswith("war:")][::-1]
    chosen = (wars + [n for n in notes if not _pair(n)[1].startswith("war:")][::-1])[:NOTES_SHOWN]
    more = len(notes) - len(chosen)
    return ("Since you last looked (wars first, newest first): "
            + "; ".join(dated_text(n, today) for n in chosen)
            + (f"; and {more} older" if more else "") + ".")


#: The engine's stamp on a mod line: ``[19:42:06][1940.01.01.01]``.
_LINE_STAMP = re.compile(rb"^\[[^\]]*\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})\.(\d{1,2})\]")


def reload_point(data: bytes, last: tuple | None) -> tuple[int | None, tuple | None]:
    """Where in ``data`` (complete game.log lines) the game went back in time, and the newest
    stamp seen. A mod line stamped before the newest one so far is a saved game being loaded:
    live 12-16 the log ran to 1940-01-10, then went on from 1940-01-01 after a reload, and the
    live lines kept the abandoned timeline's PP and focus. Returns the offset of the last such
    line (None: no reload) and the newest stamp after it."""
    at, pos = None, 0
    for line in data.splitlines(keepends=True):
        if b"LLMB|" in line and (m := _LINE_STAMP.match(line)):
            stamp = tuple(int(x) for x in m.groups())
            if last is not None and stamp < last:
                at, last = pos, stamp
            elif last is None or stamp > last:
                last = stamp
        pos += len(line)
    return at, last


class LiveView:
    """The country's live state from the mod's lines in game.log (adapters/logtail.py: the same
    reader the rival harness plays from), rendered as the rival model's brief: top bar, wars with
    intel, equipment gaps, resources, fronts, and what changed. About a second to read.

    A reload (the log going back in time) starts the reader again from the reload, so the live
    lines are the timeline being played. "Since last turn" lists the newest events first, and an
    event shown once is not shown again; what was in the log before the view opened is not news."""

    def __init__(self, log_path: Path, tag: str):
        self.path, self.tag = Path(log_path), tag.upper()
        self.adapter = self._fresh(0)
        self._lock = threading.Lock()
        self._last: tuple | None = None
        #: Reads that found a reload (the first read counts as one if the log already had any).
        self.reloads = 0
        first = self.state()
        if first is not None:
            self.adapter.acknowledge_events(first.events)

    def _fresh(self, offset: int):
        from .adapters.logtail import LogTailAdapter

        adapter = LogTailAdapter(self.path, country=self.tag)
        adapter._offset = offset
        return adapter

    def _check_reload(self) -> None:
        """Before a poll: if the lines the reader has not read yet go back in time, start a new
        reader at the reload. Lines before it belong to the abandoned timeline."""
        try:
            stat = self.path.stat()
            offset = self.adapter._offset
            if stat.st_size < offset or self.adapter._identity not in (None, (stat.st_dev, stat.st_ino)):
                offset, self._last = 0, None             # a new game.log: the reader starts over
            with self.path.open("rb") as handle:
                handle.seek(offset)
                data = handle.read()
        except OSError:
            return
        data = data[:data.rfind(b"\n") + 1]           # a line still being written waits
        at, self._last = reload_point(data, self._last)
        if at is not None:
            self.reloads += 1
            self.adapter = self._fresh(offset + at)

    def state(self):
        with self._lock:
            self._check_reload()
            try:
                self.adapter.poll()
            except (OSError, FileNotFoundError):
                pass
            try:
                return self.adapter.read_state()
            except (OSError, RuntimeError):     # no log, or no line of this country yet
                return None

    @property
    def date(self) -> str | None:
        """The live in-game date as last read (no new read)."""
        return getattr(self.adapter._state, "date", None) or None

    @property
    def intel(self) -> dict:
        """Intel by tag as the player's ledger has it (fog.intel_for): tag -> {civilian, army,
        navy, air}. Not the mod's raw ``intel`` lines, which carry one set of four numbers for
        every target (fog audit F1); with no save read yet, nothing (every number ???)."""
        from . import fog

        return fog.intel_for(self.tag)

    def text(self, front: bool = True) -> str | None:
        """The live brief; ``front=False`` without the front lines (tier A has its own)."""
        from .observation.render import render_full

        try:
            state = self.state()
            if state is None:
                return None
            shown = list(state.events)
            # Newest first: render_full lists the first few and counts the rest. On a copy: the
            # state is the reader's own, and the watch thread's read resets its events.
            text = render_full(replace(state, events=shown[::-1]), front=front)
        except Exception:  # noqa: BLE001 - the chat must answer without the live picture
            return None
        with self._lock:
            self.adapter.acknowledge_events(shown)
        return text


_FROZEN_AGE = re.compile(r", \d+ days old, so older than the live lines above;")


class OwnView:
    """The country's own picture from the newest save, through the rival harness's observer
    (world.WorldObserver): army, fronts and their history, attack odds, pockets, economy, what its
    intel shows of others, the game AI's intentions, and the events that fired since the last save
    or are about to. ``query`` answers the drill-down views a player opens on screen."""

    def __init__(self, index, tag: str, other: str, live: LiveView | None = None,
                 run_dir: Path | None = None):
        self.index, self.tag, self.other = index, tag.upper(), other.upper()
        self.live, self.run_dir = live, run_dir
        self.observer = None
        self._layer: object = False
        #: ``() -> bool``: whether something else reads the new saves right now (the sight's
        #: watch, while it polls). A look then answers from the picture held and never reads a
        #: save or waits for a read (world.WorldObserver.look, #949).
        self.watching = None
        #: Per thread: ``date``, the save (ISO) the last look of this thread answered from.
        self.took = threading.local()

    @property
    def layer(self):
        if self._layer is False:
            from .mapdata import MapLayer

            try:
                self._layer = MapLayer.load(self.index.playset)
            except Exception:  # noqa: BLE001 - without map files the picture has no states
                self._layer = None
        return self._layer

    def _state(self):
        from .types import GameState

        state = self.live.state() if self.live is not None else None
        if state is None or not getattr(state, "country", None):
            # No live game: the date is not known (the default 1936-01-01 refused every real save).
            state = GameState(country=self.tag, unknown_fields=["date"])
        return state

    def brief(self, path: Path) -> str:
        from . import world as W

        if self.observer is None:
            self.observer = W.WorldObserver(self.tag, Path(path).parent, index=self.index,
                                            layer=self.layer, others=(self.other,),
                                            run_dir=self.run_dir)
            self.observer.state_now = self._state       # #1591: for a read asked for ahead
        lines = self.observer.brief_lines(self._state())
        if self.observer.error:
            lines.append(f"(the save could not be read in full: {self.observer.error})")
        # The age world.py writes is the age at read time, and this text is reused for a month of
        # prompts: GameSight.world() puts the age as of each prompt in front instead.
        text = _FROZEN_AGE.sub(";", "\n".join(lines))
        return "Your own country:\n" + text

    @property
    def events(self):
        """The event screens (event_steer.Events), read from the game files on first use."""
        if getattr(self, "_events", None) is None:
            from .event_steer import Events

            self._events = Events(self.index, self.tag)
        return self._events

    def query(self, view: str, ident: str | None) -> dict:
        if (view or "").lower() == "event":
            out = self.events.view(ident)
            return out if ident else event_summary(out)
        if self.observer is None:
            return {"error": "no save of this campaign has been read yet (the game autosaves "
                             "monthly)"}
        from .world_file import iso

        observer, watching = self.observer, self.watching
        if watching is not None and watching():
            data = observer.look(self._state(), view, ident, 60)
        else:
            data = observer.query(self._state(), view, ident, 60)
        self.took.date = iso(observer.answered_from()) or None
        return data


#: The event screen without an id stays under this.
EVENT_SUMMARY_CHARS = 4000


def event_summary(full: dict) -> dict:
    """The event screen without an id: the id and title of the country's events that can fire
    (hidden ones left out), under EVENT_SUMMARY_CHARS. An id gives the full screen as before."""
    if "error" in full:
        return full
    listed = [re.sub(r" \(\d+ options\)$", "", e) for e in full.get("events") or []
              if not e.endswith("(hidden)") and " (hidden) (" not in e]
    shown, used = [], 0
    for line in listed:
        if used + len(line) + 4 > EVENT_SUMMARY_CHARS - 300:
            break
        shown.append(line)
        used += len(line) + 4
    out = {"view": "event", "id": None, "count": full.get("count", len(listed)), "events": shown,
           "how": "open event with id=<event id> for its options and what each does, or other "
                  "text to search ids and titles"}
    if len(listed) > len(shown):
        out["more"] = f"{len(listed) - len(shown)} more: open event with text from the id to search"
    return out


_HEAD_DATE = re.compile(rb'\bdate="?(\d+\.\d+\.\d+)')


def _save_head_date(path: Path) -> str | None:
    """The in-game date at the head of a plain-text save, without reading the rest."""
    from .adapters import savegame as sg
    from .shared_read import read_shared

    try:
        m = _HEAD_DATE.search(read_shared(Path(path), 4096))        # #1467
    except OSError:
        return None
    return sg.save_date(m.group(1).decode()) if m else None


#: Seconds a chat answer waits for the live reader (never for the save).
LIVE_WAIT_SECONDS = 2.0
#: A "since your last look" diff is cut to this many characters.
DIFF_CHARS = 1500


def _flat_lines(value, prefix: str = "") -> list[str]:
    """A view's result as lines, to compare two looks at it."""
    if isinstance(value, dict):
        out = []
        for k, v in value.items():
            if k in ("since_your_last_look",):
                continue
            out += _flat_lines(v, f"{prefix}{k}: ")
        return out
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            out += _flat_lines(item, prefix)
        return out
    if isinstance(value, str):
        return [f"{prefix}{line}" for line in value.splitlines() if line.strip()] or [prefix.rstrip()]
    return [f"{prefix}{value}"]


def _line_diff(before: list[str], after: list[str], limit: int = DIFF_CHARS) -> tuple[list, list]:
    old, new = set(before), set(after)
    added = [line for line in after if line not in old]
    removed = [line for line in before if line not in new]
    out_a, out_r, used = [], [], 0
    for line in added:
        if used + len(line) > limit:
            out_a.append(f"... {len(added) - len(out_a)} more added")
            break
        out_a.append(line)
        used += len(line)
    for line in removed:
        if used + len(line) > limit:
            out_r.append(f"... {len(removed) - len(out_r)} more removed")
            break
        out_r.append(line)
        used += len(line)
    return out_a, out_r


def live_reader(game_log: Path | None, tag: str):
    """live_front.LiveFrontReader for the game.log, or None (no log, or no such module yet)."""
    if game_log is None:
        return None
    try:
        from .live_front import LiveFrontReader
    except ImportError:
        return None
    try:
        return LiveFrontReader(Path(game_log), tag)
    except Exception:  # noqa: BLE001 - the chat stands on the live brief alone
        return None


class _LiveAdapter:
    """The LiveView as the world tree's log reader: ``read_state`` polls through the view's lock,
    and the view swaps its adapter on a reload, so the tree never holds a stale one."""

    def __init__(self, live: LiveView):
        self.live = live

    def read_state(self):
        state = self.live.state()
        if state is None:
            raise RuntimeError("no line of this country yet")
        return state


def _where(exc: BaseException, frames: int = 3) -> str:
    """``exc`` for ``tree_error``: type, message (cut) and the innermost frames, short enough
    for the 300 characters the responder logs, and the same text for the same failure, so it
    is logged once (#623: a bare "max() iterable argument is empty" named no line)."""
    at = " < ".join(f"{os.path.basename(f.filename)}:{f.lineno} {f.name}"
                    for f in reversed(traceback.extract_tb(exc.__traceback__)[-frames:]))
    return f"{type(exc).__name__}: {str(exc)[:120]} [at {at}]"


def picture_age_line(report, today: str) -> str:
    """#1517: the responder's line for a build whose save sections are more than
    world_file.PICTURE_OLD_DAYS game days older than the game ('' otherwise). W1's SPR built
    seven times from one save over three game weeks and no line said so."""
    from .world_file import PICTURE_OLD_DAYS, days_between

    save = getattr(report, "save_date", "") or ""
    age = days_between(save, today) if save and today else None
    if age is None or age <= PICTURE_OLD_DAYS:
        return ""
    return (f"the picture is {age} game days old: the save sections are from the save of {save}, "
            f"the game is at {today}")


def held_observer(observer, held=None):
    """``observer`` (the OwnView's WorldObserver) for the world tree: unable to read a save (no
    second parse, even when a newer save appears on disk between two builds), but following what
    the observer has read, whoever asked it to (#612: copied only at the end of a watch pass, the
    tree stayed months behind a save the own reader already held). While a read is running the
    last picture stands: a build never waits for it. One copy per tree."""
    import copy

    if held is None or held.__dict__.get("_source") is not observer:
        held = copy.copy(observer)
        held.__dict__["_source"] = observer

        def follow(state, held=held):
            _follow(held)
            return held.world

        held.refresh = follow
    _follow(held)
    return held


def _follow(held) -> None:
    """Copy what the held observer's source has read: the last picture it finished, also while it
    reads the next one.

    #1517: this copied only while the source's read lock was free. Every log pass starts a
    catch-up read of the newer save just before its build, so with saves landing every few game
    days the build always found a read under way and kept its picture: W1's SPR built seven
    times from the save of 07-07 while catch-up reads took 07-21 and 07-27. The source swaps a
    new picture in under its looks' guard (world._Looks) and reads the next save outside it, so a
    copy made as a look sees one whole save, never half of two, and never waits for a parse."""
    source = held.__dict__["_source"]
    looks = source.__dict__.get("_looks")
    guard = looks.look() if looks is not None else contextlib.nullcontext()
    with guard:
        for name in ("world", "_key", "error", "me", "layer", "faction_changes", "ledger",
                     "index", "run_dir"):
            if name in source.__dict__:
                held.__dict__[name] = source.__dict__[name]


#: The tree's views written as files after each save (Track 1 item 9 / Track 2 write_views), so
#: a plain Read reaches them: (view, id).
TREE_VIEWS = (("odds", None), ("focus", None), ("event", None))
#: A save younger than this may still be being written (WorldWatch.check's settle time).
CATCH_UP_SETTLE_S = 5.0
#: Seconds between two map redraws on live control changes (render_set skips unchanged images).
MAP_REDRAW_SECONDS = 30.0
#: The longest a log pass waits for the alerts of its build, which run on a thread of their own (#1642).
ALERTS_WAIT_S = 5.0
#: With this many builds' runs waiting a log pass waits up to ALERTS_ROOM_S for them, so it adds
#: no more; with twice as many the save pass does too (each holds its save's text).
ALERTS_BEHIND = 3
ALERTS_ROOM_S = 60.0


class GameSight:
    """What the model sees of the game, built once for the plan and the chat: the live lines
    (LiveView), the live front and map (live_front.LiveFrontReader, when the mod writes its
    lines), the own country (OwnView) and the save's world (world_public.WorldWatch).

    Two tiers. Tier A (tiers.build_tier_a) goes into every prompt: about a day old, at most 6,000
    characters. Tier B is the save's full picture and every screen, read once per save in the
    background and served from a cache (WorldWatch.cache); a prompt carries only a pointer to it.
    A look at a screen seen before says what changed since (``since_your_last_look``).

    The save is read once: the plan's read is kept for the chat, and the watch thread starts
    after the first read, so the two never parse the same save side by side. Every prompt says
    which save the sections come from and how far behind the live date it is.

    A new save is still read twice, by two different readers: world_public.read (a byte
    tokenizer, the public facts: ~21 s on the 74 MB 1940 save) and world.read_world (block
    extraction for the own country: ~40 s). The world file and the plugin views share these two
    reads (no third parse)."""

    def __init__(self, watch, live: LiveView | None = None, own: OwnView | None = None,
                 front=None):
        self.watch, self.live, self.own = watch, live, own
        #: live_front.LiveFrontReader, or None (no game.log, or the module is not there).
        self.front = front
        #: consumer ("chat", "plan", ...) -> the seq of the last control change it was shown.
        self.cursors: dict[str, int] = {}
        #: (view, id) -> (save key, live seq, hash of its lines, its lines, save date)
        self.last_seen: dict[tuple[str, str | None], tuple] = {}
        #: Every news note tier A was handed, oldest first (the ``news`` view): tier A shows the
        #: newest within its budget and the notes are consumed, so the rest would be lost.
        self.news_log: list[str] = []
        self._seeded: tuple | None = None
        self._front_lock = threading.Lock()
        self._poller: threading.Thread | None = None
        #: Set once the first read of the newest save has finished (or failed, or found none).
        self.ready = threading.Event()
        self._started = False
        #: ``start`` is past its first read and that read's screens; and what the process holds
        #: was set aside from the collector's full passes after the first save read (_settle).
        self._warm = False
        self._settled = False
        #: The fog-correct world tree (world_file.WorldFile, Track 1), built from this sight's
        #: own readers (wire_tree); None until the first save is read.
        self.tree = None
        self._tree_args: dict | None = None
        self._held = None
        #: alerts.Alert of the tree's last build (log pass or save), most severe first.
        self.tree_alerts: list = []
        #: #1642: the alerts no tick has read yet, by ident (``_alerts_out``, ``alerts_read``).
        self._alerts_unread: dict = {}
        self._alerts_lock = threading.Lock()
        self.alerts_kick = None                 # Responder: brings its tick on
        #: ``fn(path)`` after each new save, once the tree is rebuilt from it (the responder's
        #: session.new_month, the factions file).
        self.save_listeners: list = []
        self._maps_at = 0.0
        self.tree_error: str | None = None
        #: The own-country read the log pass started because the watch is behind (#612).
        self._catching: threading.Thread | None = None
        #: #1173: how many of those reads were made, and what the last one says of itself for
        #: the responder's log. A catch-up read takes no save turn (it is the own side alone,
        #: and what keeps the tree off an older save while the watch is busy), so its line
        #: says whose turn it ran beside: a soak then shows how often that was another pass.
        self.catch_ups = 0
        self.caught_up: str | None = None
        #: Seconds of the parts of the last ``_after_save`` (#1173): the tree's rebuild, the
        #: views as files, the factions and names, the responder's own listeners.
        self.save_parts: dict[str, float] = {}

    @classmethod
    def build(cls, user_dir: Path, game_dir: Path, index, tag: str, player: str,
              game_log: Path | None = None, *, tree_dir: Path | None = None,
              run_dir: Path | None = None, maps: bool = False, person: bool = True) -> GameSight:
        """The sight of one AI country. ``tree_dir``: also keep the world tree there (wire_tree),
        built from this sight's readers; ``maps``: and draw its maps/*.png. ``person=False``:
        ``player`` is another LLM country, and the tree says so."""
        from .spirits import Spirits
        from .world_public import WorldWatch

        live = LiveView(game_log, tag) if game_log else None
        own = OwnView(index, tag, player, live, run_dir=run_dir)
        watch = WorldWatch(Path(user_dir) / "save games", Path(game_dir), player, own=own.brief,
                           own_query=own.query, me=tag, focus_view=focus_view(index, tag, run_dir),
                           spirits=Spirits(index), index=index, state=own._state,
                           observer=lambda: own.observer)
        own.watching = lambda: watch.polling    # #949: a new save is then the watch's to read
        sight = cls(watch, live, own, front=live_reader(game_log, tag))
        if getattr(index, "playset", None) is not None:
            try:
                from . import air_navy

                air_navy.bind_index(index)      # live navy/air ops check sea against land
            except Exception:  # noqa: BLE001 - without it those ops refuse, which is safe
                pass
        if tree_dir is not None:
            sight.wire_tree(tree_dir, game_dir=Path(game_dir), index=index, log_path=game_log,
                            save_dir=Path(user_dir) / "save games", run_dir=run_dir, maps=maps,
                            person=person)
        return sight

    # -- the world tree (Track 1) -------------------------------------------------------------

    def wire_tree(self, out_dir: Path, *, game_dir: Path | None = None, index=None,
                  log_path: Path | None = None, save_dir: Path | None = None,
                  run_dir: Path | None = None, maps: bool = False, person: bool = True) -> GameSight:
        """Keep the world tree in ``out_dir`` (world_file.TREE_ROOT) from this sight's readers:
        WorldWatch.check calls on_new_save after its read (the tree parses nothing), and the
        responder's log tail calls on_log_lines."""
        self._tree_args = {"out_dir": Path(out_dir), "game_dir": game_dir, "index": index,
                           "log_path": log_path, "save_dir": save_dir, "run_dir": run_dir,
                           "maps": maps, "person": person}
        listeners = getattr(self.watch, "listeners", None)
        if listeners is not None and self._after_save not in listeners:
            listeners.append(self._after_save)
        # Claim the ``world`` view's builder slot now, before the first watch.check runs the
        # government hooks: world_line would otherwise make a second WorldFile and start its
        # thread (it read the save itself and rebuilt on every log change, 12-17 review).
        me = (getattr(self.watch, "me", None) or "").upper()
        if me:
            self._share_tree_view(me, getattr(self.watch, "other", "") or "")
        return self

    def _make_tree(self):
        args = self._tree_args
        observer = getattr(self.own, "observer", None) if self.own is not None else None
        if args is None or observer is None:
            return None
        self._held = held_observer(observer, self._held)
        if self.tree is None:
            from . import tools
            from .world_file import WorldFile

            playset_text.use(getattr(args["index"], "playset", None))
            me = (getattr(self.watch, "me", None) or observer.me).upper()
            other = getattr(self.watch, "other", "") or ""
            self.tree = WorldFile(args["out_dir"], me, other, save_dir=args["save_dir"],
                                  log_path=args["log_path"], game_dir=args["game_dir"],
                                  index=args["index"], run_dir=args["run_dir"],
                                  fallback=self.lookup, observer=self._held, public=self.watch,
                                  adapter=_LiveAdapter(self.live) if self.live is not None else None,
                                  front=self.front, maps=args["maps"],
                                  layer=getattr(observer, "layer", None),
                                  person=args.get("person", True),
                                  # #1492: the sections first, the pages on their own thread
                                  pages=os.environ.get("HOI4_TREE_PAGES", "after"),
                                  # #1642: the detectors on one thread of their own
                                  alerts=os.environ.get("HOI4_TREE_ALERTS", "after"))
            self.tree.alerts_out = self._alerts_out
            if hasattr(self.watch, "let_go_owed"):
                self.watch.comparing = self.tree.comparing
                self.tree.alerts_idle = self.watch.let_go_owed
            try:
                tools.write_reference(args["out_dir"], me)
            except Exception as exc:  # noqa: BLE001 - the reference files are a help
                self.tree_error = f"reference: {_where(exc)}"
            self._share_tree_view(me, other)
        else:
            self.tree._observer = self._held
        return self.tree

    def _share_tree_view(self, me: str, other: str) -> None:
        """The ``world`` view (world_file_view) serves this tree: no second tree, no second
        builder thread reading what this one already read."""
        try:
            from . import world_file_view as V
        except ImportError:
            return
        save_dir = self._tree_args.get("save_dir") if self._tree_args else None
        if save_dir is None:
            return

        class _Driven(V.Builder):
            def step(self) -> bool:      # GameSight drives the builds
                return False

            def start(self):             # and runs no thread of its own
                return self

        # Before the tree exists (wire_tree) a stand-in that is not ready: the view says the
        # first build is under way and nothing else builds one.
        world = self.tree if self.tree is not None else types.SimpleNamespace(last=None)
        key = (me.upper(), other.upper(), str(Path(save_dir)))
        with V._GUARD:
            old = V._BUILDERS.get(key)
            V._BUILDERS[key] = _Driven(world, Path(save_dir), self._tree_args.get("log_path"))
        if old is not None and type(old).__name__ != "_Driven":
            old.stop()                   # a builder made before this one: its thread ends

    def _after_save(self, path: Path) -> None:
        """WorldWatch read a new save (its thread): the tree from that read, the factions file,
        the views as files, the maps; then the responder's listeners."""
        from . import heavy

        took: dict[str, float] = {}
        at = time.perf_counter()

        def pause() -> float:
            # #1553: inside the watch's pass and its heavy turn, between two parts of this
            # share: the turn goes to whoever waits for it. What that took is a part of its own.
            waited = heavy.pause()
            if waited >= heavy.COUNTED_S:
                took["heavy turn"] = took.get("heavy turn", 0.0) + waited
            return time.perf_counter()

        tree = self._make_tree()
        if tree is not None:
            try:
                tree.on_new_save(path)
                if getattr(tree, "alert_mode", "now") == "now":
                    self.tree_alerts = list(tree.alerts)
                elif tree.alerts_behind()[0] >= 2 * ALERTS_BEHIND:
                    with heavy.away():
                        tree.alerts_done(ALERTS_ROOM_S)
                self._maps_at = time.time()
            except Exception as exc:  # noqa: BLE001 - the chat stands without the tree
                self.tree_error = f"{_where(exc)}"
            took["tree"], at = time.perf_counter() - at, pause()
            try:
                from . import tools

                last = getattr(tree, "last", None)
                tools.write_views(tree.out, self.lookup, list(TREE_VIEWS),
                                  asof=str(getattr(last, "date", "") or ""))
            except Exception as exc:  # noqa: BLE001
                self.tree_error = f"views: {_where(exc)}"
            took["views"], at = time.perf_counter() - at, pause()
        self._write_factions()
        self._write_names()
        took["names"], at = time.perf_counter() - at, pause()
        for listener in list(self.save_listeners):
            try:
                listener(path)
            except Exception as exc:  # noqa: BLE001 - a listener must never cost the read
                self.tree_error = f"listener: {_where(exc)}"
        took["others"] = time.perf_counter() - at
        # #1173: what this share of the watch's pass took, part by part (the save line)
        self.save_parts = {name: round(seconds, 2) for name, seconds in took.items()}
        if getattr(self, "_warm", False):
            self._settle()              # there was no save when the sight started: after this one

    def _settle(self) -> None:
        """Once a started sight has read a save: what its process holds for good (the map, the
        names, the game's catalogues, the sight) goes out of the collector's full passes, which
        stop every thread for as long as they walk it (longlived.settle, #957)."""
        if getattr(self, "_settled", False) or getattr(self.watch, "text", None) is None:
            return
        self._settled = True
        try:
            from . import longlived

            longlived.settle()
        except Exception:  # noqa: BLE001 - the collector stays as it was
            pass

    def _write_names(self) -> None:
        """The names the game shows now (cosmetic tag, ruling ideology, the playset's own), for
        the chat panel (playset_names.CountryNames). A tag with no name of the playset's own is
        left out: the panel shows the tag, never the base game's name for another country."""
        world = getattr(self.watch, "world", None)
        names = getattr(self.watch, "names", None)
        if world is None or names is None or not getattr(world, "countries", None):
            return
        from .playset_names import CountryNames
        from .world_public import display_name

        rows = {}
        for tag in world.countries:
            try:
                shown = display_name(world, names, tag)
            except Exception:  # noqa: BLE001 - one country's name never costs the others
                continue
            if shown and shown != tag and "$" not in shown:
                rows[tag] = shown
        try:
            CountryNames().write(rows)
        except OSError:
            pass

    def _write_factions(self) -> None:
        world = getattr(self.watch, "world", None)
        factions = getattr(world, "factions", None)
        if not factions:
            return
        from .chat import Factions

        out = {}
        for name, _ideology, members in factions:
            ident = re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_") or "faction"
            out[ident] = {"name": str(name), "members": list(members)}
        try:
            Factions().write(out)
        except OSError:
            pass

    def _alerts_out(self, alerts: list) -> None:
        """The alert worker's run is over (#1642, its thread): these stand, and with them what
        an earlier run found that no tick has read yet (``alerts_read``)."""
        with self._alerts_lock:
            stand = {a.ident: a for a in alerts}
            for ident, old in self._alerts_unread.items():
                if ident not in stand or old.severity > stand[ident].severity:
                    stand[ident] = old
            told = {a.ident: a.severity for a in self.tree_alerts}
            self._alerts_unread = dict(stand)
            self.tree_alerts = list(stand.values())
        if self.alerts_kick is not None and any(
                a.severity >= 2 and a.severity > told.get(a.ident, 0) for a in stand.values()):
            self.alerts_kick()                  # the tick reads them now, not a poll later

    def alerts_read(self, alerts: list) -> None:
        """The responder's tick has read ``alerts``: they stand no longer than their condition."""
        with self._alerts_lock:
            for alert in alerts:
                self._alerts_unread.pop(getattr(alert, "ident", None), None)

    def on_log_lines(self, lines: list[str]) -> list:
        """New game.log lines (the responder's tail): the tree's log pass, and the maps again
        when control moved (at most every MAP_REDRAW_SECONDS). Returns the tree's alerts.

        The live front is polled first (seeded from the save, then game.log read on), so the
        pass and its detectors (ctx.live) see the ctl lines in ``lines``: nothing else polls it
        in a responder, and its fronts and map pages stayed 'live none' (12-17 review)."""
        if lines and self.front is not None:
            self.poll_front()
        tree = self.tree
        if tree is None or not lines:
            return list(self.tree_alerts)
        self._catch_up()
        from . import heavy

        after = getattr(tree, "alert_mode", "now") == "after"
        try:
            # #1553: one heavy job of the process at a time. The pass waits here for its turn
            # (the responder's tick does not wait for the pass, #1526).
            with heavy.turn(f"{getattr(tree, 'me', '') or 'the tree'}'s tree log pass"):
                if tree.on_log_lines(lines) is not None and not after:
                    self.tree_alerts = list(tree.alerts)
                moved = any("|ctl|" in line for line in lines)
                if moved and tree.maps and time.time() - self._maps_at >= MAP_REDRAW_SECONDS:
                    self._maps_at = time.time()
                    tree._draw_maps()
            if after:
                # #1642: this pass's alerts are out with it, as a rule in well under a second;
                # a longer run goes on without it and a later tick has them (_alerts_out)
                behind = tree.alerts_behind()[0] >= ALERTS_BEHIND
                tree.alerts_done(ALERTS_ROOM_S if behind else ALERTS_WAIT_S)
        except Exception as exc:  # noqa: BLE001 - a failed pass leaves the last tree
            self.tree_error = f"{_where(exc)}"
        return list(self.tree_alerts)

    def _catch_up(self) -> None:
        """When a newer save is on disk while the watch is busy with an older one (#637), or the
        own picture is more than world_file.STALE_DAYS behind the game, read the newest fitting
        save in a thread of its own (#612: a watch pass of two readers, a tree
        build and the screens outlasts the monthly autosave under a running game, and nothing
        else read a newer save for the tree). The watch's own read of that save then reuses
        this one. A later log pass builds from it (held_observer)."""
        worker = self._catching
        observer = getattr(self.own, "observer", None) if self.own is not None else None
        if observer is None or (worker is not None and worker.is_alive()):
            return
        world = observer.world
        if world is None:
            return
        self._catching = threading.Thread(target=self._read_newer, args=(observer, world),
                                          name="tree-catch-up", daemon=True)
        self._catching.start()

    def _read_newer(self, observer, world) -> None:
        from .world import newest_save
        from .world_file import STALE_DAYS, days_between, iso
        from .world_public import _game_date

        try:
            state = self.own._state()
            date = _game_date(state)
            age = days_between(iso(world.date or ""), iso(date or ""))
            stale = age is not None and age > STALE_DAYS
            # An idle watch takes a new save itself within its poll; a busy one is minutes away.
            reading = getattr(self.watch, "reading", None)
            if not stale and reading is None:
                return
            path = newest_save(observer.save_dir, date, observer.player)
            # None, or the save already held: a refresh would drop the old picture or do nothing.
            if path is None:
                return
            mark = (str(path), path.stat().st_mtime)
            if mark == observer._key:
                return
            # Not the save the watch is parsing now, nor one still being written.
            if not stale and (mark == reading[:2] or time.time() - mark[1] < CATCH_UP_SETTLE_S):
                return
            from . import heavy

            # #1572: not while the reader is at work (the save watch's own read, which takes
            # the newest save itself): this thread would take the heavy turn only to wait.
            # The next log pass looks again
            lock = getattr(observer, "_refresh_lock", None)
            if lock is not None:
                if not lock.acquire(blocking=False):
                    return
                lock.release()
            beside, began = self._turn_holder(), time.monotonic()
            with heavy.turn(f"{getattr(observer, 'me', '') or 'the tree'}'s catch-up read"):
                observer.refresh(state)         # #1553: a heavy job like the others
            self._caught(path, observer, time.monotonic() - began,
                         f"the own picture was {age} game days behind" if stale
                         else "the watch was inside a pass", beside)
        except Exception as exc:  # noqa: BLE001 - the tree keeps the picture it has
            self.tree_error = f"catch-up: {_where(exc)}"

    def _turn_holder(self) -> str:
        """Whose save turn it is at this moment, as the end of the catch-up read's line; ''
        for a responder that takes no turns."""
        path = getattr(getattr(self.watch, "turn", None), "path", None)
        if path is None:
            return ""
        try:
            from .save_turn import whose

            return "; the save turn was " + whose(path)
        except Exception:  # noqa: BLE001 - the read is made whatever its line can say
            return ""

    def _caught(self, path: Path, observer, took: float, why: str, beside: str) -> None:
        """The line of one catch-up read (#1173), for the responder's log (_tree_health)."""
        try:
            self.catch_ups += 1
            date = getattr(observer.world, "date", None)
            self.caught_up = (f"catch-up read {self.catch_ups}: {path.name}"
                              + (f" (save of {date})" if date else "") +
                              f" in {took:.1f} s, own side only, with no save turn ({why}){beside}")
        except Exception:  # noqa: BLE001 - a line, nothing the read depends on
            pass

    def read_now(self) -> bool:
        """Read the newest save now, in this thread."""
        try:
            return self.watch.check(settle_seconds=0)
        finally:
            self.ready.set()

    def start(self) -> GameSight:
        """The first read in a thread (unless done) and its screens, then the watch's polling."""
        if self._started:
            return self
        self._started = True
        from . import save_worker

        # #930: from here on the saves are parsed by a child of this process, so the chat, the
        # looks and the live channel do not share the interpreter lock with a parse
        # (HOI4_SAVE_WORKER=0 keeps them here).
        save_worker.enable()

        def run() -> None:
            if not self.ready.is_set():
                try:
                    if self.read_now():
                        self.watch.prewarm()
                except Exception as exc:  # noqa: BLE001 - the chat answers without the save
                    self.watch.error = f"{type(exc).__name__}: {exc}"
            self._warm = True
            self._settle()
            self.watch.start()

        threading.Thread(target=run, name="first-read", daemon=True).start()
        return self

    def live_text(self) -> str | None:
        return self.live.text() if self.live is not None else None

    def live_date(self) -> str | None:
        front = self._front_snapshot()
        date = getattr(front, "date", None) if front is not None else None
        return date or (self.live.date if self.live is not None else None)

    def reading(self) -> str:
        """What to say while the first read runs, instead of "no save"."""
        from .world_public import newest_save

        path = newest_save(self.watch.save_dir)
        if path is None:
            return "No save of this game has been read yet (the game autosaves monthly)."
        when = _save_head_date(path)
        return (f"The newest save ({path.name}" + (f", {when}" if when else "")
                + ") is being read; it is ready in about 2 minutes.")

    def age_line(self) -> str:
        """Which save the sections come from, against the live date as of this prompt."""
        from . import game_calendar
        from .adapters import savegame as sg

        world, path = getattr(self.watch, "_world", None), getattr(self.watch, "_path", None)
        raw = getattr(world, "date", None)
        saved = sg.save_date(raw) if raw else None
        name = f" ({path.name})" if path is not None else ""
        if not saved:
            return f"Sections below are from the newest save{name}."
        live = self.live.date if self.live is not None else None
        line = f"Sections below are from the save of {saved}{name}"
        try:
            days = game_calendar.days_between(saved, live) if live else None
        except ValueError:
            days = None
        if days is not None and days > 0:
            line += f", {days} days before the live date {live}"
        elif days is not None and days < 0:
            line += (f", {-days} days after the live date {live}: the game was loaded from an "
                     "earlier save, so they can show what has not happened in this game")
        elif days == 0:
            line += ", the live date"
        return line + "."

    def world(self) -> str | None:
        """The save's sections for a prompt, with the age line first; while the first read runs,
        a line saying so; None once a read found no save."""
        text = self.watch.text
        if text is None:
            if self.ready.is_set():
                return None
            return f"({self.reading()} Until then only the live lines above are known.)"
        return self.age_line() + "\n" + text

    # -- the live front (tier A) ---------------------------------------------------------------

    def _seed(self) -> None:
        """Seed the live reader with the map of each new save (its own changes on top)."""
        key = getattr(self.watch, "save_key", None)
        if self.front is None or key is None or key == self._seeded:
            return
        try:
            stamp = getattr(self.watch, "save_stamp", None)
            date = (stamp() if callable(stamp) else None) or self.watch.save_date()
            self.front.seed(self.watch.controllers(), self.watch.owners(), date)
            self._seeded = key
        except Exception:  # noqa: BLE001 - the live lines stand without the save's map
            pass

    def _front_snapshot(self):
        if self.front is None:
            return None
        try:
            return self.front.snapshot()
        except Exception:  # noqa: BLE001 - no poll yet
            return None

    def poll_front(self, wait: float = LIVE_WAIT_SECONDS):
        """The live front after a poll, waiting at most ``wait`` seconds (the first poll of a big
        game.log reads it all); past that, the last poll's picture. Never waits for the save."""
        if self.front is None:
            return None
        # One poll at a time: a prompt that comes while the first (whole-log) read still runs
        # waits on that read instead of queueing another thread behind the reader's lock. The
        # seed runs in the same thread, since it too takes the reader's lock.
        with self._front_lock:
            worker = self._poller
            if worker is None or not worker.is_alive():
                worker = threading.Thread(target=self._poll_once, name="live-front", daemon=True)
                self._poller = worker
                worker.start()
        worker.join(wait)
        return self._front_snapshot()

    def _poll_once(self) -> None:
        try:
            self._seed()
            self.front.poll()
        except Exception:  # noqa: BLE001 - a failed read leaves the last picture
            pass

    def tier_a(self, consumer: str = "chat", notes: list[str] | None = None) -> str:
        """Tier A for one consumer; its cursor moves to the newest control change shown."""
        from .tiers import build_tier_a

        front = self.poll_front()
        self._keep_news(notes)
        live_text = self.live.text(front=False) if self.live is not None else None
        intel = self.live.intel if self.live is not None else None
        text, cursor = build_tier_a(front, live_text, self.watch, self.cursors.get(consumer, 0),
                                    notes, getattr(self.watch, "names", {}), intel=intel,
                                    other=getattr(self.watch, "other", None),
                                    live_date=self.live.date if self.live is not None else None)
        self.cursors[consumer] = cursor
        return text

    def _keep_news(self, notes: list[str] | None) -> None:
        seen = set(self.news_log)
        for note in notes or []:
            if note not in seen:
                self.news_log.append(note)
                seen.add(note)
        del self.news_log[:-NEWS_KEPT]

    def news_view(self, ident: str | None) -> dict:
        """Every news note handed to tier A lately, wars first, each newest first (id=war: the
        war notes only)."""
        notes = list(self.news_log)
        if ident and ident.strip().lower().startswith("war"):
            notes = [n for n in notes if n.startswith("war:")]
        wars = [n for n in notes if n.startswith("war:")][::-1]
        lines = wars + [n for n in notes if not n.startswith("war:")][::-1]
        return {"view": "news", "id": ident,
                "lines": lines or ["no news since the harness started"]}

    def pointer(self) -> str:
        from .tiers import tier_b_pointer

        return tier_b_pointer(self)

    def plan_world(self, notes: list[str] | None = None) -> str:
        """What a planning prompt carries: tier A, tier B's government and own country (a plan
        needs the detail), and the pointer."""
        parts = [self.tier_a("plan", notes)]
        sections = getattr(self.watch, "sections", None) or {}
        if sections:
            parts.append(self.age_line())
            parts += [sections[k] for k in ("government", "own") if sections.get(k)]
        elif (text := self.world()):
            parts.append(text)
        parts.append(self.pointer())
        return "\n\n".join(parts)

    # -- looks (tier B) ----------------------------------------------------------------------

    def everything(self, ident: str | None) -> dict:
        """One section of the save's full picture (no id: what the sections are)."""
        from .tiers import EVERYTHING_IDS

        sections = getattr(self.watch, "sections", None) or {}
        if not sections:
            return {"error": self.reading() if not self.ready.is_set()
                    else "no save has been read yet (the game autosaves monthly)"}
        joined = {
            "government": sections.get("government", ""),
            "own": sections.get("own", ""),
            "map": sections.get("map", ""),
            "elsewhere": "\n".join(sections.get(k, "") for k in ("header", "elsewhere", "governments",
                                                                  "tension") if sections.get(k)),
            "other_player": sections.get("other_player", ""),
            "capitulated": sections.get("capitulated", ""),
        }
        if not ident:
            return {"view": "everything", "from": self.age_line(),
                    "sections": {k: f"{len(joined[k])} chars" for k in EVERYTHING_IDS},
                    "how": "open everything with id=<section>"}
        key = ident.strip().lower()
        if key not in joined:
            return {"error": f"no section {ident!r}: one of {', '.join(EVERYTHING_IDS)}"}
        return {"view": "everything", "id": key, "from": self.age_line(),
                "text": joined[key] or "(nothing in this section)"}

    def map_changes_view(self, ident: str) -> dict:
        """id=since:<seq>: every control change after that seq (since:0, since the save) in full,
        as tier A's map section lists them before its budget cuts them."""
        from .tiers import map_changes, map_lines, net_changes

        front = self.poll_front()
        if front is None:
            return {"error": "no live control lines (no game.log, or the mod is not running)"}
        try:
            cursor = int(ident.split(":", 1)[1] or 0)
        except (IndexError, ValueError):
            return {"error": f"map id={ident!r}: since:<number>, as tier A gives it"}
        labels = getattr(self.watch, "labels", None) or {}
        lines = map_lines(net_changes(map_changes(front, cursor)), front.tag, labels)
        return {"view": "map", "id": ident,
                "as_of": f"live control changes to {front.date or 'the newest line'}"
                         + (" since the save" if not cursor else ""),
                "lines": lines or ["no control changes"]}

    def map_view(self, ident: str | None) -> dict:
        """The political map with live control laid over the save's (id=TAG: that country;
        id=since:<seq>: the control changes after that seq)."""
        from .tiers import _with_live_control
        from .world_public import territory

        if ident and ident.strip().lower().startswith("since"):
            return self.map_changes_view(ident.strip().lower())
        world = getattr(self.watch, "world", None)
        if world is None:
            return {"error": self.reading() if not self.ready.is_set()
                    else "no save has been read yet (the game autosaves monthly)"}
        front = self.poll_front()
        seq = getattr(front, "seq", 0) if front is not None else 0
        key = getattr(self.watch, "save_key", None)
        cache = getattr(self.watch, "cache", None)
        slot = ((ident or "").upper() or None, seq)
        if cache is not None and (hit := cache.get(key, "map", slot)) is not None:
            return hit
        shown = _with_live_control(world, front)
        lines = territory(shown, self.watch.names, self.watch.start_owners, self.watch.labels)
        if ident:
            tag = ident.upper()
            lines = [line for line in lines if f"({tag})" in line or f"({tag}," in line]
        live = getattr(front, "date", None) if front is not None else None
        if front is not None and front.control:
            # The map's own newest date: a ctl line can be newer than this country's last tick
            # (or come before its first one).
            live = max([live or ""] + [c.since for c in front.control.values() if c.since]) or None
        out = {"view": "map", "id": ident,
               "as_of": (f"live control of {live} over the save of {self.watch.save_date()}" if live
                         and front is not None and front.control else
                         f"the save of {self.watch.save_date()} (no live control lines yet)"),
               "lines": lines}
        if cache is not None:
            cache.put(key, "map", slot, out)
        return out

    def _query(self, view: str, ident: str | None) -> dict:
        name = (view or "").lower()
        if name == "everything":
            return self.everything(ident)
        if name == "map":
            return self.map_view(ident)
        if (self.watch.text is None and not self.ready.is_set() and name != "event"):
            return {"error": self.reading()}
        return self.watch.query(view, ident)

    def _stamp(self, view: str) -> tuple:
        seq = 0
        if view == "map":
            front = self._front_snapshot()
            seq = getattr(front, "seq", 0) if front is not None else 0
        return getattr(self.watch, "save_key", None), seq

    def changes(self) -> dict:
        """Every view looked at before whose content has changed since, one line each."""
        lines = []
        for (view, ident), (key, seq, digest, _lines, when) in list(self.last_seen.items()):
            if (key, seq) == self._stamp(view):
                continue
            try:
                now = self._query(view, ident)
            except Exception:  # noqa: BLE001 - a view that fails is left out
                continue
            if not isinstance(now, dict) or "error" in now:
                continue
            after = _flat_lines(now)
            if hashlib.sha1("\n".join(after).encode()).hexdigest() == digest:
                continue
            added, removed = (len(set(after) - set(_lines)), len(set(_lines) - set(after)))
            lines.append(f"{view}" + (f" {ident}" if ident else "")
                         + f": changed since you looked ({when or 'an earlier save'}): "
                         f"{added} lines added, {removed} removed")
        return {"view": "changes", "lines": lines or ["nothing you looked at before has changed"]}

    def lookup(self, view: str, ident: str | None) -> dict:
        """One screen. A screen opened before under an older save (or older live map) says what
        changed since, above the screen as it is now."""
        name = (view or "").lower()
        if name == "changes":
            return self.changes()
        if name == "news":
            return self.news_view(ident)
        took = getattr(self.own, "took", None)
        if took is not None:
            took.date = None
        out = self._query(view, ident)
        if not isinstance(out, dict) or "error" in out:
            return out
        lines = _flat_lines(out)
        digest = hashlib.sha1("\n".join(lines).encode()).hexdigest()
        stamp = self._stamp(name)
        slot = (name, ident or None)
        before = self.last_seen.get(slot)
        if before is not None and before[:2] != stamp and before[2] != digest:
            added, removed = _line_diff(before[3], lines)
            out = {"since_your_last_look": {"from": before[4] or "an earlier save",
                                            "added": added, "removed": removed}, **out}
        saved = self.watch.save_date() if hasattr(self.watch, "save_date") else None
        # The own picture this look answered from, where the own view rendered it now: between
        # the own reader taking a save and the watch publishing it, and while a look answers
        # from the picture held during a read, that is not the watch's save (#949).
        saved = getattr(took, "date", None) or saved
        self.last_seen[slot] = (*stamp, digest, lines, saved)
        if saved and name not in ("event", "map"):
            out = {**out, "save_date": saved}          # every result says which save it is
        error = getattr(self.watch, "error", None)
        if error and name != "event":
            out = {**out, "save_note": f"the newest save could not be read ({error}); this is from "
                                       "the last one that was"}
        return out


#: News notes the ``news`` view keeps.
NEWS_KEPT = 300

#: The screens the model can open before it answers, and how many rounds of looking it gets.
LOOK_VIEWS = (
    "everything (id=government|own|map|elsewhere|other_player|capitulated: one section of the "
    "save's full picture), map (the political map with today's live control; id=TAG: that "
    "country; id=since:N: the control changes tier A cut), news (every news note lately, wars "
    "first; id=war: the war notes only), changes (what changed in every screen you looked at before), "
    "public (no id: how many wars, pacts, guarantees... and the majors' wars, factions and "
    "treaties; id=TAG: every war, pact, guarantee, subject, embargo, volunteer force and faction of "
    "that country), divisions, battles, fronts, odds, pockets, borders, "
    "templates, railway_guns, state (id=state id), country (id=TAG: what your intel knows of its army, "
    "factories and production), faction, diplomacy, politics, economy, research, intel, navy, "
    "air, projects, occupation, supply, commanders (id=TAG where it applies), focus (no id: one "
    "line per focus you can start now; id=focus id: what it gives, its days, what it closes and "
    "leads to; id=all: every focus you can start, in full), event (no id: your country's events by "
    "id and title; id=event id: when it fires and what each option does; other text: your events "
    "whose id or title holds it), spirits "
    "(no id: yours by name with the days left; id=TAG: that country's national spirits and laws "
    "with what each does now and the days left on timed ones; id=idea id: one spirit). A screen "
    "you opened before under an older save starts with since_your_last_look")
LOOK_ROUNDS = 4
LOOKS_PER_ROUND = 6
LOOK_CHARS = 40000


def _look_offer() -> str:
    return ("\n\nBefore you answer you may look at anything in the game, as you would open a "
            'screen: answer {"look": [{"view": "...", "id": "..."}]} instead (up to '
            f"{LOOKS_PER_ROUND} at a time), and you will get what you asked for and be asked "
            f"again. Views: {LOOK_VIEWS}" + _more_views() + ".")


def _more_views() -> str:
    from . import hooks

    more = hooks.view_descriptions()
    return f", {more}" if more else ""


def _log(line: str) -> None:
    print(line, flush=True)


def _look_name(item: dict) -> str:
    return f"{item['view']} {item['id']}" if item.get("id") else str(item["view"])


def shown_looks(seen: list[dict], budget: int = LOOK_CHARS) -> str:
    """What was looked at, each look cut on its own: a big screen no longer pushes the ones
    after it out of the prompt. The budget is shared out evenly, and what a small look leaves
    goes to the bigger ones. Cut looks are named, so the model can ask for a narrower id."""
    parts = [json.dumps(item, default=str) for item in seen]
    room = [0] * len(parts)
    left, order = budget, sorted(range(len(parts)), key=lambda i: len(parts[i]))
    for n, i in enumerate(order):
        room[i] = min(len(parts[i]), left // (len(parts) - n))
        left -= room[i]
    cut = [_look_name(seen[i]) for i in range(len(parts)) if room[i] < len(parts[i])]
    out = "\n".join(p if room[i] >= len(p) else p[:room[i]] + " ...(cut)" for i, p in enumerate(parts))
    if cut:
        out += "\n(Cut to fit: " + ", ".join(cut) + "; ask again with a narrower id to see more.)"
    return out


def _open_looks(looks, lookup, seen: list[dict], log) -> None:
    for item in (looks if isinstance(looks, list) else [looks])[:LOOKS_PER_ROUND]:
        if not isinstance(item, dict):
            continue
        view, ident = str(item.get("view") or ""), item.get("id")
        try:
            result = lookup(view, str(ident) if ident else None)
        except Exception as exc:  # noqa: BLE001 - a view that fails is an answer, not a crash
            result = {"error": f"{type(exc).__name__}: {exc}"}
        error = result.get("error") if isinstance(result, dict) else None
        log(f"look: {view}" + (f" {ident}" if ident else "") + ": "
            + (f"error: {error}" if error else f"{len(json.dumps(result, default=str))} chars"))
        seen.append({"view": view, "id": ident, "result": result})


def ask_looking(client, tag: str, player: str, request: str, instructions: str | None,
                sheet: str, lookup, rounds: int = LOOK_ROUNDS, log=None, *, person: bool = True,
                start: str | None = None, brief: str | None = None) -> dict:
    """``ask``, letting the model open views first (``lookup(view, id) -> dict``) for up to
    ``rounds`` rounds. Without ``lookup`` it is a plain ``ask``. A look asked for in the last
    round is still opened, and the model is asked once more for its answer with it: live 12-16
    a final-round look left the person with "..." for a reply. Each look is logged."""
    if lookup is None:
        return ask(client, tag, player, request, instructions, sheet, person=person, start=start,
                   brief=brief)
    log = log or _log
    seen: list[dict] = []
    data: dict = {}
    for round_number in range(rounds + 2):
        extra = round_number > rounds
        text = request + ("" if extra else _look_offer())
        if seen:
            text += "\n\nWhat you have looked at so far:\n" + shown_looks(seen)
        if round_number == rounds:
            text += "\n\nYou have looked enough: answer now, without \"look\"."
        if extra:
            text += ("\n\nYou asked to look once more; what you asked for is above. This is the "
                     "last call: answer now with the JSON object asked for, without \"look\".")
        data = ask(client, tag, player, text, instructions, sheet, person=person, start=start,
                   brief=brief)
        looks = data.get("look") if isinstance(data, dict) else None
        if not looks or extra:
            return data
        _open_looks(looks, lookup, seen, log)
    return data


def save(run_dir: Path, plan: dict, compiled: Compiled, start: str | None = None) -> Path:
    """Write the plan file. ``start``: the bookmark the plan was written for; None keeps the one
    the file already records (a revision during the game is for the same start)."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / PLAN_FILE
    if start is None:
        start = saved_start(run_dir)
    # whole or not at all (#595: the background plan write and a goals save may overlap)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps({"plan": plan, "rules": compiled.rules,
                               "refused": compiled.refused, "start": str(start or "1936")},
                              indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def saved_start(run_dir: Path) -> str | None:
    """The bookmark the saved plan was written for: "1936" for a plan file from before starts
    were recorded (every plan then was written for 1936), None without a plan file."""
    try:
        data = json.loads((Path(run_dir) / PLAN_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return str(data.get("start") or "1936") if isinstance(data, dict) else None


class PlanUnreadable(RuntimeError):
    """The plan file is there but could not be read (#710): in use by OneDrive or an antivirus,
    or not ours to read. Not "no plan": nobody may write a fresh plan over it."""


def load(run_dir: Path, start: str | None = None, *, tries: int = 3,
         pause_s: float = 0.25) -> dict | None:
    """The saved plan, or None when there is none. With ``start``, a plan written for another
    bookmark is None too: a 1936 opening plan is not kept for a 1939 game. A plan file that
    exists but cannot be read (PermissionError and the like, tried ``tries`` times) raises
    PlanUnreadable: a transient lock on it must not read as "no plan" and be replanned over."""
    path = Path(run_dir) / PLAN_FILE
    for attempt in range(max(1, tries)):
        try:
            text = path.read_text(encoding="utf-8")
            break
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as exc:
            if attempt + 1 >= max(1, tries):
                raise PlanUnreadable(f"{path} could not be read ({type(exc).__name__}: {exc})") from exc
            time.sleep(pause_s)
    try:
        data = json.loads(text)
        plan = data["plan"]
    except (ValueError, KeyError, TypeError):
        return None
    if start is not None and str(data.get("start") or "1936") != str(start):
        return None
    return plan
