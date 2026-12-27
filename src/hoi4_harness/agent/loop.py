"""The agent loop.

One iteration is one *decision point*, not one game-day:

    read state -> should this wake the planner?
      no  -> run reflex actions, advance the clock, repeat (free)
      yes -> build an observation, call the model, run its tools, advance

Within a wake, the model gets a small number of tool rounds so it can react to a
rejected action, then the turn ends whether or not it called advance_time. The
harness always takes the clock back.

With ``planner_enabled`` False the wake rule never fires: every turn takes the
reflex path, no model is ever called, and the run is the baseline that scored
runs are reported against.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..actions import catalog, registry
from ..adapters.base import GameLost
from ..adapters.clock import days_between
from ..auto import build_layer
from ..config import HarnessConfig
from ..env import UNCAPPED_ACTIONS, HOI4Env
from ..observation.builder import snapshot as deepcopy_state
from ..observation.tokens import count_tokens
from ..types import ActionCall, ActionResult, GameEvent, GameState
from .advisor import Advisor
from .budget import BudgetGuard
from .errors import classify, describe
from .llm.base import LLMClient, Msg, ToolResult
from .memory import Memory
from .policy import CampaignPacing, Policy
from .prompts import system_for, turn_prompt
from .resume import rebuild


@dataclass
class RunReport:
    turns: int = 0
    planner_calls: int = 0
    reflex_turns: int = 0
    actions_ok: int = 0
    actions_failed: int = 0
    llm_errors: int = 0
    start_date: str = ""
    end_date: str = ""
    spend: dict = field(default_factory=dict)
    transcript_path: str | None = None
    #: Set when the run ended early. A completed run leaves this None, so a
    #: caller can tell "played 200 turns" from "gave up after 3".
    stopped_reason: str | None = None
    resumed_from: str | None = None
    #: True when the run stopped because it reached the date it was given, False
    #: when it ran out of turns first. None when it was bounded by turns alone.
    reached_end_date: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__


class Transcript:
    """Append-only JSONL, one record per event. The eval runner reads these."""

    def __init__(self, path: Path | None, append: bool = False):
        self.path = path
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            if not append:
                path.write_text("", encoding="utf-8")
            elif not path.exists():
                path.touch()
            else:
                # #678: a crash can leave the last line unterminated; the next record starts on
                # a line of its own rather than merging into it.
                size = path.stat().st_size
                with path.open("rb") as handle:
                    handle.seek(max(0, size - 1))
                    unterminated = size > 0 and handle.read(1) != b"\n"
                if unterminated:
                    with path.open("a", encoding="utf-8") as handle:
                        handle.write("\n")

    def write(self, kind: str, **payload) -> None:
        if not self.path:
            return
        record = {"t": round(time.time(), 3), "kind": kind, **payload}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")


class Supervisor:
    """What an unattended run hangs off the loop (campaign/runner.py implements it).

    ``before_turn`` sees each turn's state first and may return a reason to stop the run
    (the game is gone, the end date is reached, a wall-clock limit passed); ``after_turn``
    runs once the turn's clock has moved. Both may raise ``GameLost``, which ends the run
    with that message as the reason and nothing else touched."""

    def before_turn(self, state: GameState) -> str | None:
        return None

    def after_turn(self, state: GameState, *, woke: bool, reason: str, actions: list[str],
                   tokens: int) -> None:
        return None


class AgentLoop:
    def __init__(
        self,
        env: HOI4Env,
        planner: LLMClient | None,
        config: HarnessConfig | None = None,
        memory: Memory | None = None,
        transcript_path: Path | None = None,
        progress: Callable[[str], None] | None = None,
        resume: bool = False,
        supervisor: Supervisor | None = None,
    ):
        self.env = env
        self.config = config or HarnessConfig()
        #: Who runs what (control.py). Old settings are presets; a map the operator wrote also
        #: switches the reflex layer for the script controllers (auto/) and gates the wake rules
        #: on the domains the model owns.
        self.control = self.config.control_map()
        planner_active = self.config.planner_active
        if planner is None and planner_active:
            raise ValueError(
                "planner_enabled is on but no planner was given: pass a client, or set "
                "planner_enabled=False for a reflex-only run"
            )
        self.planner = planner
        #: The cheaper model for routine (scheduled) wakes, when the config names one: critical
        #: and opportunity wakes, a new war and the economy pass go to ``planner`` (step 3 of
        #: the plan: wake more often at war, pay for the strong model only when it matters).
        self.routine_planner = None
        self.memory = memory or Memory()
        self.progress = progress  # optional per-turn line for humans, e.g. to stderr
        self.policy = Policy(
            days_per_turn=self.config.days_per_turn,
            wake_on_no_focus=self.config.wake_on_no_focus,
            wake_on_free_research_slot=self.config.wake_on_free_research_slot,
            reflex_enabled=self.config.reflex_enabled and not self.control.explicit,
            planner_enabled=planner_active,
            wake_on_encirclement=self.config.wake_on_encirclement,
            wake_on_supply_collapse=self.config.wake_on_supply_collapse,
            wake_on_capital_threat=self.config.wake_on_capital_threat,
            wake_on_ally_capitulation=self.config.wake_on_ally_capitulation,
            wake_on_front_quiet=self.config.wake_on_front_quiet,
            wake_on_losing_ground=self.config.wake_on_losing_ground,
            reflex_delegate=self.config.reflex_delegate,
            country=self.config.country or "",
            owned=frozenset(self.control.owned_by("llm")) if self.control.explicit else None,
            steer=self.control.steer == "llm",
            sovereign=self.control.alias == "sovereign",
            front_readings=((lambda st: env.world.front_readings(st) if env.world else {})
                            if self.control.alias == "sovereign" else None),
            hands_on=(frozenset(env.allowed_actions)
                      if self.config.campaign and self.config.campaign_control == "llm" else None),
            campaign=(CampaignPacing(
                peace_days=self.config.campaign_review_peace_days,
                war_days=self.config.campaign_review_war_days,
                min_days=self.config.campaign_review_min_days,
                max_days=self.config.campaign_review_max_days,
                wake_gap_days=self.config.campaign_wake_gap_days)
                if self.config.paced else None),
        )
        self.policy.auto_fronts = (self.control.alias == "sovereign"
                                   and bool(getattr(self.config, "sovereign_auto_fronts", False)))
        self.supervisor = supervisor
        #: The script controllers of a control map, run every turn (None: there are none).
        self.auto = build_layer(self.control, self.config, env) if self.control.explicit else None
        if self.auto:
            env.brief_hooks.append(self.auto.brief_lines)
        #: The days the model's last advance_time asked for (campaign: its next review).
        self._advance_request: int | None = None
        self.system = system_for(self.config, env.index)
        self.budget = BudgetGuard(self.config.budget)
        self.transcript = Transcript(transcript_path, append=resume)
        self.advisor = (
            Advisor(transcript=self.transcript, memory=self.memory) if self.config.advisor else None
        )
        self.report = RunReport(transcript_path=str(transcript_path) if transcript_path else None)
        self.run_dir = transcript_path.parent if transcript_path else None
        self._consecutive_errors = 0
        #: The events this turn answers for: what the wake rule judged, plus
        #: what the brief showed if the planner woke, or nothing if the woken
        #: model never replied. See _acknowledge.
        self._answered: list[GameEvent] = []
        #: One snapshot per turn, for objectives that are about the whole run
        #: rather than where it stopped. Snapshots, not references: adapters
        #: hand back a live GameState that keeps mutating.
        self.history: list[GameState] = []

        if resume and transcript_path:
            self._resume_from(transcript_path)
        # Which world produced this transcript: a run on a total conversion is
        # not comparable to one on the base game, and nothing else records it.
        self.transcript.write("playset", **env.playset)

    def refresh_control(self) -> None:
        """Re-read the control map after the person moved a domain (co-op, coop.py): the wake
        rules, the reflex layer and the system prompt follow it; the tool list already does,
        because ``env.allowed_actions`` reads the map on every call."""
        self.control = self.config.control_map()
        self.policy.owned = (frozenset(self.control.owned_by("llm"))
                             if self.control.explicit else None)
        self.policy.steer = self.control.steer == "llm"
        self.policy.reflex_enabled = self.config.reflex_enabled and not self.control.explicit
        self.system = system_for(self.config, self.env.index)

    def _resume_from(self, transcript_path: Path) -> None:
        """Carry forward what the interrupted run knew.

        Spend is restored too, so a resumed run cannot quietly double its budget
        by forgetting what it already spent. Dollars are re-priced from the
        restored token usage rather than read from a ``run_end`` record: a run
        that crashed or was killed never wrote one, and resuming is mostly for
        exactly those runs.
        """
        state = rebuild(transcript_path)
        if not state.records:
            return
        # The checkpoint is the memory exactly as the model last saw it, saved
        # after every turn; the transcript only approximates it. Rebuild from
        # the transcript only when there is no checkpoint to keep.
        if not (self.memory.journal or self.memory.digest):
            pinned = self.memory.briefing
            self.memory = state.memory
            self.memory.briefing = pinned
        self.report.turns = state.turns
        self.report.planner_calls = state.planner_calls
        self.report.reflex_turns = state.reflex_turns
        self.report.actions_ok = state.actions_ok
        self.report.actions_failed = state.actions_failed
        self.report.llm_errors = state.llm_errors
        self.report.start_date = state.start_date
        self.report.resumed_from = str(transcript_path)
        self.budget.spend.calls = state.planner_calls
        self.budget.spend.usage = state.usage
        self.budget.spend._usd = self.budget.price(state.usage)
        self.env.turn = state.turns
        self.transcript.write("resumed", **{"summary": state.summary(), "records": state.records})

    # --- public --------------------------------------------------------------

    def run(self, turns: int | None = None, until: str | None = None) -> RunReport:
        """Play the run (see ``_run``), then let the planner release what it holds: a
        mailbox planner tells whoever answers it that no more requests are coming."""
        try:
            return self._run(turns, until)
        finally:
            close = getattr(self.planner, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # noqa: BLE001 - closing must never mask the run's own end
                    pass

    def _run(self, turns: int | None = None, until: str | None = None) -> RunReport:
        """Play up to ``turns`` turns, or until the game reaches ``until``.

        With a date, ``turns`` is a backstop: a model that never advances the
        clock still has to stop somewhere, and the report says which bound was
        hit so a run that never finished is not read as one that did.

        ``GameLost`` (the game died, went silent or never came back to the front) ends
        the run with its message as ``stopped_reason``; an unattended run reports that
        rather than a traceback, and the game is left as it is.
        """
        turns = turns if turns is not None else self.config.turns
        if until is not None:
            self.report.reached_end_date = False
        try:
            self._run_turns(turns, until)
        except GameLost as exc:
            self.report.stopped_reason = str(exc)
            self.transcript.write("game_lost", reason=str(exc), date=self.report.end_date)
        self.report.spend = self.budget.summary()
        self.transcript.write("run_end", **self.report.to_dict())
        return self.report

    def _turn_days(self, state: GameState, days_since_planner: int) -> int:
        """Days the clock runs this turn: ``days_per_turn``, or in a campaign what is left
        until the next scheduled review (a critical event still cuts the wait short)."""
        if self.policy.campaign is None:
            days = self.config.days_per_turn
        else:
            days = max(1, self.policy.review_days(state) - days_since_planner)
        # A supervisor may stop the clock sooner (law_queue: the day a waiting law is affordable).
        cap = getattr(self.policy, "clock_cap_days", None)
        return min(days, cap) if cap else days

    def _run_turns(self, turns: int, until: str | None) -> None:
        self.begin()
        for _ in range(turns):
            days = self.decide(until)
            if days is None:
                break
            state = self.env.advance(days)
            if self.complete(state, until):
                break

    # --- a turn in two halves ----------------------------------------------------
    #
    # ``decide`` is everything up to the clock wait and ``complete`` everything after it, so a
    # caller that owns ONE clock for several loops (rival mode with several countries) can run
    # each loop's decision, wait once, and then close every turn. ``_run_turns`` is just the
    # two in a row around ``env.advance``.

    def begin(self, days_since_planner: int | None = None) -> None:
        """Start a run: read the world, and arrange for the first turn to wake the planner
        (or, with ``days_since_planner``, to wake it that many days into its schedule)."""
        state = self.env.read_state()
        if not self.report.start_date:
            self.report.start_date = state.date
        # Wake on the first iteration.
        self._days_since_planner = (
            days_since_planner if days_since_planner is not None
            else self.config.campaign_review_peace_days if self.policy.campaign
            else self.config.days_per_turn)
        self._turn: dict = {}

    def decide(self, until: str | None) -> int | None:
        """One turn up to the clock wait: observe, wake the planner or not, run the queue.

        Returns the days the clock should now run, or None when the run is over (the end date
        reached, a supervisor's stop, a budget stop); ``report`` says which."""
        state = self.env.read_state()
        if until is not None and state.date >= until:
            # Already there (a resumed run that had finished): nothing left to play.
            self.report.reached_end_date = True
            return None
        if self.supervisor is not None:
            stop = self.supervisor.before_turn(state)
            if stop:
                self.report.stopped_reason = stop
                return None
        self._answered = list(state.events)
        turn_date = state.date
        at_war = bool(state.wars)
        self.history.append(deepcopy_state(state))
        previous = self.history[-2] if len(self.history) >= 2 else None
        decision = self.policy.should_wake(state, self._days_since_planner, previous)
        blocked = self.budget.why_blocked()
        downgraded = bool(decision.wake and blocked)

        if blocked and self.config.campaign and self.config.campaign_on_budget == "stop":
            # A campaign out of money stops where it is, the game paused and the run
            # resumable with a bigger budget; "coast" is the other choice.
            self.transcript.write("budget_stop", reason=blocked, date=state.date)
            self.report.stopped_reason = f"budget: {blocked}"
            return None

        if downgraded:
            self.transcript.write("budget_downgrade", reason=blocked, date=state.date)
            decision.wake = False

        auto_actions = self._auto_turn(state)
        if decision.wake:
            # The urgency rides on the loop, not the call: tests and subclasses replace
            # _planner_turn with the one-argument signature.
            self._wake_urgency = decision.urgency
            actions, turn_tokens = self._planner_turn(decision.reason)
            self._days_since_planner = 0
            if self.auto:
                self.auto.mark_wake()
        else:
            actions, turn_tokens = self._reflex_turn(decision.reason)
        actions = auto_actions + actions

        handover = self.env.run_handover()
        if handover is not None:
            self.transcript.write("handover", **handover.to_dict())
            if self.progress:
                self.progress(handover.summary())
        self._acknowledge()
        # The last turn stops on the end date rather than running past it:
        # a scenario is scored on the state at ``until``, not a week later.
        days = self._turn_days(state, self._days_since_planner)
        if until is not None:
            left = days_between(turn_date, until)
            if 0 < left < days:
                days = left
        self._turn = {"date": turn_date, "at_war": at_war, "decision": decision,
                      "downgraded": downgraded, "blocked": blocked, "actions": actions,
                      "tokens": turn_tokens}
        return days

    def complete(self, state: GameState, until: str | None) -> bool:
        """Close the turn ``decide`` opened, now that the clock has run and ``state`` is the
        world after it. True when the run is over."""
        turn = self._turn
        turn_date, decision = turn["date"], turn["decision"]
        # Every turn's days count, the planner's own included. Adding only
        # reflex turns left the turn after each review at 0, so with
        # nothing else waking the planner it reviewed every other turn.
        self._days_since_planner += self._days_elapsed(turn_date, state.date)
        self.report.turns += 1
        self.report.end_date = state.date
        if self.progress:
            if decision.wake:
                marker = f"wake: {decision.reason}"
            elif turn["downgraded"]:
                marker = f"reflex (budget: {turn['blocked']})"
            else:
                marker = "reflex"
            self.progress(self._progress_line(turn_date, marker, turn["actions"], turn["tokens"]))
        self.transcript.write(
            "turn_end", date=state.date, turn=self.report.turns,
            from_date=turn_date, at_war=turn["at_war"], woke=decision.wake,
        )
        self._checkpoint()
        if self.supervisor is not None:
            self.supervisor.after_turn(state, woke=decision.wake, reason=decision.reason,
                                       actions=turn["actions"], tokens=turn["tokens"])

        if self.report.stopped_reason:
            return True
        if until is not None and state.date >= until:
            self.report.reached_end_date = True
            return True
        return False

    # --- one turn ------------------------------------------------------------

    def _days_elapsed(self, before: str, after: str) -> int:
        """Game days one turn ran, read off the calendar.

        Read rather than assumed, so a turn that ran longer than
        ``days_per_turn`` (the model's own advance_time on the mock) or shorter
        (an early return on a critical event) counts as it actually ran. A date
        that cannot be parsed, or that did not move, counts as the days the turn
        asked for: a reader that loses the calendar must not quietly end the
        scheduled review.
        """
        elapsed = days_between(before, after)
        return elapsed if elapsed > 0 else self.config.days_per_turn

    def _auto_turn(self, state: GameState) -> list[str]:
        """Run the script controllers of the control map, every turn whether the model wakes
        or not. Nothing runs in advisor mode: the human owns every action there."""
        if not self.auto or self.advisor:
            return []
        ran = self.auto.run(self.env, state, self.config.objective, self.memory)
        if not ran:
            return []
        self._tally([result for _, result in ran])
        self.transcript.write(
            "auto", date=state.date, actions=[c.to_dict() for c, _ in ran],
            results=[r.to_dict() for _, r in ran])
        return [f"{c.name}{'' if r.ok else ' (rejected)'} [auto]" for c, r in ran]

    def _reflex_turn(self, reason: str) -> tuple[list[str], int]:
        self.report.reflex_turns += 1
        state = self.env.read_state()
        calls = self.policy.reflex_actions(state)
        if self.advisor:
            # Reflex housekeeping would be acting; in advisor mode the human
            # owns every action. The clock still advances in run(), so the
            # turn simply costs nothing.
            calls = []
        if not calls:
            self.transcript.write("skip", date=state.date, reason=reason)
            return [], 0
        results = self.env.act_many(calls, state.date)
        self._tally(results)
        self.transcript.write(
            "reflex",
            date=state.date,
            reason=reason,
            actions=[c.to_dict() for c in calls],
            results=[r.to_dict() for r in results],
        )
        names = [f"{r.action}{'' if r.ok else ' (rejected)'}" for r in results]
        return names, 0

    def _economy_pass_due(self, state) -> bool:
        """Every ``economy_pass_every`` planner wakes, and on the first wake at war after peace:
        the economy pass (guidance/levels/basic.md). Live 11-29 three runs made 87 front calls to 30
        production, 12 template and no research calls; a nudge in memory was not enough."""
        every = int(getattr(self.config, "economy_pass_every", 0) or 0)
        if every <= 0:
            return False
        self._economy_wakes = getattr(self, "_economy_wakes", 0) + 1
        at_war = bool(getattr(state, "wars", None))
        new_war = at_war and not getattr(self, "_economy_was_at_war", False)
        self._economy_was_at_war = at_war
        return new_war or self._economy_wakes % every == 1 or every == 1

    def _client_for(self, urgency: str, economy_pass: bool):
        """The model this wake goes to: the routine one for a scheduled wake without the economy
        pass, the strong one for everything else."""
        if self.routine_planner is not None and urgency == "scheduled" and not economy_pass:
            return self.routine_planner
        return self.planner

    def _planner_turn(self, reason: str) -> tuple[list[str], int]:
        # Not yet the diff baseline: only once the model has replied (below).
        observation = self.env.observe(remember=False)
        # The brief shows the model everything this read returned, which is more
        # than the wake rule saw if the game ran in between (a player-owned
        # clock). Copied now: later reads in the turn replace state.events.
        self._answered += observation.state.events
        # Adapters hand back a live reference to their own GameState, which keeps
        # mutating as this turn's actions run. Capture the date now: journalling
        # with observation.state.date at the end of the turn dated every entry
        # after whatever advance_time the model called, putting the memory a week
        # ahead of the turn it describes.
        turn_date = observation.state.date
        if self.advisor:
            # The menu is not gated on adapter capability: nothing executes, so
            # a read-only adapter that supports nothing is still a fine advisor
            # seat. Both hybrid vocabularies are fair as advice, so only the
            # operator's whitelist narrows the full catalog.
            allowed = set(catalog.names()) - set(self.config.disabled_actions)
            allowed -= catalog.QUERY_ACTIONS - self.env.available_queries
            if self.config.enabled_actions is not None:
                allowed &= set(self.config.enabled_actions)
            tools = registry.tool_specs(allowed)
            self.advisor.begin(date=turn_date, turn=observation.turn, wake_reason=reason)
        else:
            tools = registry.tool_specs(self.env.allowed_actions)
        economy_pass = self._economy_pass_due(observation.state)
        client = self._client_for(getattr(self, "_wake_urgency", "critical"), economy_pass)
        messages: list[Msg] = [
            Msg(
                role="user",
                text=turn_prompt(
                    brief=observation.brief,
                    objective=self.config.objective,
                    memory_block=self.memory.context_block(getattr(self.env, "allowed_actions", None)),
                    wake_reason=reason,
                    turn=self.env.turn,
                    actions_left=self.config.max_actions_per_turn,
                    economy_pass=economy_pass,
                ),
            )
        ]
        brief_tokens, token_method = count_tokens(observation.brief)
        # What the first request of this wake sends, split the way it bills: the
        # prefix (system + tools) is byte-identical across wakes and cacheable,
        # the turn message is not. Counted from the harness's own text, so it
        # holds for any provider -- including the scripted one, which reports no
        # real usage.
        prefix_tokens, _ = count_tokens(
            self.system + json.dumps([t.__dict__ for t in tools], sort_keys=True)
        )
        turn_tokens_sent, _ = count_tokens(messages[0].text)
        self.transcript.write(
            "observe",
            date=turn_date,
            turn=observation.turn,
            is_delta=observation.is_delta,
            brief=observation.brief,
            wake_reason=reason,
            economy_pass=economy_pass,
            # Measured, not estimated afterwards (#14); the method travels with
            # the number because chars/4 and a real tokenizer disagree.
            brief_chars=len(observation.brief),
            brief_tokens=brief_tokens,
            token_method=token_method,
            prompt_prefix_tokens=prefix_tokens,
            prompt_turn_tokens=turn_tokens_sent,
            at_war=bool(observation.state.wars),
        )

        taken: list[str] = []
        turn_tokens = 0
        heard_back = False
        self._advance_request = None
        # The per-turn action cap, counted across every round of this wake. It
        # has to be enforced here: each call goes to env.act on its own, so
        # act_many's cap never sees the planner's calls (#66).
        actions_spent = 0
        for _round in range(self.config.max_tool_rounds_per_turn):
            if not self.budget.allows_call():
                break
            try:
                response = client.complete(self.system, messages, tools)
            except Exception as exc:  # noqa: BLE001 - the provider is not ours
                self._record_llm_failure(exc, turn_date)
                if heard_back:
                    # The model already answered and acted this turn: what it
                    # did stands and is remembered, and reflexes on top would
                    # play the turn twice. The turn ends where the model got to.
                    break
                # The model never answered this turn, so neither did the loop:
                # leave every event queued. A war that woke this turn stays
                # pending, ends the clock wait at once, and wakes the next
                # turn, rather than being acknowledged unseen.
                self._answered = []
                return self._reflex_fallback(f"model call failed: {type(exc).__name__}")
            if not heard_back:
                self.env.builder.remember_last()
            heard_back = True
            self._consecutive_errors = 0
            self.budget.record(response.usage)
            turn_tokens += response.usage.input_tokens + response.usage.output_tokens
            self.report.planner_calls += 1
            self.transcript.write(
                "llm",
                provider=getattr(client, "name", ""),
                model=response.model,
                tier="routine" if client is not self.planner else "strong",
                stop_reason=response.stop_reason,
                text=response.text,
                tool_calls=[c.__dict__ for c in response.tool_calls],
                usage=response.usage.__dict__,
            )

            if self.advisor and response.text:
                self.advisor.prose(response.text)

            if not response.tool_calls:
                break

            messages.append(Msg(role="assistant", text=response.text,
                                tool_calls=response.tool_calls,
                                provider_blocks=response.provider_blocks))

            results: list[ToolResult] = []
            end_turn = False
            round_start = len(taken)
            # A read sent in the same answer as advance_time would end the turn before
            # the player ever saw the result (#128): hold the clock, answer the read.
            asked_to_read = any(c.name in catalog.QUERY_ACTIONS for c in response.tool_calls)
            for call in response.tool_calls:
                # The model's prose for this round is its stated rationale; a
                # human asked to approve an irreversible call gets to see it.
                action = ActionCall(
                    name=call.name,
                    arguments=call.arguments,
                    call_id=call.id,
                    rationale=response.text or None,
                )
                if action.name in catalog.QUERY_ACTIONS:
                    # Reading the playset's files, not acting: answered in every mode,
                    # not counted, not journalled.
                    answer = self.env.act(action, turn_date)
                    results.append(ToolResult(call_id=call.id, name=call.name,
                                              content=answer.as_tool_content(),
                                              is_error=not answer.ok))
                    continue
                if action.name == "advance_time" and asked_to_read:
                    results.append(ToolResult(
                        call_id=call.id, name=call.name, is_error=True,
                        # Name the reads it sent: "list_decisions / describe_action" left
                        # inspect_world out, and Haiku paired it with advance_time five times
                        # in 37 calls (overnight campaign, 2026-11-22).
                        content=("advance_time was not run: this answer also asked to read ("
                                 + ", ".join(sorted({c.name for c in response.tool_calls
                                                     if c.name in catalog.QUERY_ACTIONS}))
                                 + "), and the turn would have ended before you saw the result. "
                                 "The results are above; call advance_time again when you have "
                                 "read them. Next time send reads alone, then act and advance "
                                 "in the answer after.")))
                    continue
                if self.advisor:
                    # Intercepted: recorded, shown to the player, never executed.
                    # note is the one call that is processed (into the journal),
                    # which is what keeps the next wake's advice coherent.
                    results.append(
                        self.advisor.receive(
                            action, date=turn_date,
                            turn=observation.turn, wake_reason=reason,
                        )
                    )
                    taken.append(action.name if action.name == "note" else f"{action.name} (recommended)")
                    if action.name == "advance_time":
                        end_turn = True
                    continue
                if action.name == "note":
                    self.memory.note(
                        turn_date, observation.turn, str(action.arguments.get("text", ""))
                    )
                if action.name in UNCAPPED_ACTIONS:
                    result = self.env.act(action, turn_date)
                elif actions_spent >= self.config.max_actions_per_turn:
                    result = self.env.over_budget(action)
                else:
                    actions_spent += 1
                    result = self.env.act(action, turn_date)
                self._tally([result])
                if action.name not in ("note", "advance_time"):
                    self.memory.record_result(turn_date, action.name, action.arguments or {},
                                              result.ok, result.error_kind, result.message)
                taken.append(f"{action.name}{'' if result.ok else ' (rejected)'}")
                results.append(
                    ToolResult(
                        call_id=call.id,
                        name=call.name,
                        content=result.as_tool_content(),
                        is_error=not result.ok,
                    )
                )
                if action.name == "advance_time":
                    end_turn = True
                    self._advance_request = _days_asked(action.arguments)

            if self.advisor:
                # Nothing executed, so there is no actions record; this is what
                # resume and replay rebuild the advisor's digest from.
                self.transcript.write("advised", taken=taken[round_start:])
            else:
                self.transcript.write("actions", results=[r.__dict__ for r in results])
            if end_turn:
                break
            messages.append(Msg(role="user", tool_results=results))

        self.memory.record_turn(turn_date, taken)
        if self.policy.campaign is not None:
            # The model's advance_time is its own next review, within the campaign's bounds;
            # a turn that did not call it falls back to the peace or war interval.
            asked = self._advance_request
            self.policy.review_override = None if asked is None else self.policy.campaign.clamp(asked)
        return taken, turn_tokens

    def _progress_line(self, date: str, marker: str, actions: list[str], tokens: int) -> str:
        if tokens >= 1000:
            tok = f"{tokens / 1000:.1f}k tok"
        else:
            tok = f"{tokens} tok" if tokens else "-"
        actions_text = ", ".join(actions) or "-"
        if len(actions_text) > 60:
            # A busy turn can list a dozen calls. The point of this line is that
            # a person can read it while the run goes past, so keep it one line
            # wide -- the transcript has the full list.
            actions_text = f"{actions_text[:57]}... ({len(actions)})"
        return f"{date}  {marker:<30} {actions_text:<30}  {tok:<9} ${self.budget.spend.usd:.2f}"

    # --- failure handling ----------------------------------------------------

    def _record_llm_failure(self, exc: BaseException, date: str) -> None:
        """Log the failure and decide whether the run can continue.

        A fatal error will fail identically on every later call, so grinding on
        produces a long transcript of nothing. A transient one is worth riding
        out -- but only so many in a row, since an unrecognised permanent
        failure is classified transient by default.
        """
        kind = classify(exc)
        self.report.llm_errors += 1
        self._consecutive_errors += 1
        self.transcript.write(
            "llm_error", date=date, error_kind=kind, error=describe(exc),
            consecutive=self._consecutive_errors,
        )

        if kind == "fatal":
            self.report.stopped_reason = f"fatal provider error: {describe(exc)}"
        elif self._consecutive_errors >= self.config.max_consecutive_llm_errors:
            self.report.stopped_reason = (
                f"{self._consecutive_errors} consecutive provider errors; "
                f"last was {describe(exc)}"
            )

    def _reflex_fallback(self, reason: str) -> tuple[list[str], int]:
        """Play the turn for free rather than losing it.

        It is a reflex turn like any other: counted as one (resume already
        counted it so, from the transcript), and in advisor mode it acts on
        nothing. The model produced nothing, so the token count is zero
        whatever it cost to find that out.
        """
        return self._reflex_turn(reason)

    def _acknowledge(self) -> None:
        """Mark this turn's events answered, before the clock moves on.

        Only these: an adapter that queues events (the log-tail reader) keeps
        everything else, so a war that lands during the clock wait -- the very
        event that cuts the wait short -- or while the model is thinking is
        still there for the next turn's wake rule and brief. Before the
        advance, not after it: the wait returns at once on a pending critical
        event, which must be news rather than this turn's own. Empty after a
        wake whose model call failed before any reply: see _planner_turn.
        """
        self.env.acknowledge_events(self._answered)
        self._answered = []

    def _checkpoint(self) -> None:
        """Persist memory after every turn, not once at the end.

        Cheap -- the file is small and this runs once per turn, not per tick --
        and it is the difference between losing five hours and losing one turn.
        """
        if not self.run_dir:
            return
        try:
            self.memory.save(self.run_dir / "memory.json")
        except OSError:
            # A checkpoint failure must not end a campaign; the transcript is
            # still the authority and can rebuild this.
            self.transcript.write("checkpoint_failed", path=str(self.run_dir))

    def _tally(self, results: list[ActionResult]) -> None:
        for result in results:
            if result.ok:
                self.report.actions_ok += 1
            else:
                self.report.actions_failed += 1


def _days_asked(arguments: dict) -> int | None:
    try:
        return int(arguments["days"])
    except (KeyError, TypeError, ValueError):
        return None
