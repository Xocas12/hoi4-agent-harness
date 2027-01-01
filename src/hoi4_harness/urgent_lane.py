"""The urgent lane: a short turn on a fast model for an alert that cannot wait (#761).

Under ``--clock-hold urgent`` (pace.PacedHold, #647) the clock is held for an urgent alert for at
most the cap (20 s). A planning turn does not fit in that: in the first live soak the urgent turn
took 27.7 s (ten model steps, five of them looks) and the planner's turns 14 to 100 s. And a plan
job is one thread: an urgent alert that came while a background turn was being made waited for it,
and for the gather after it; the median urgent wake of that run was answered 1,875 game hours
later (docs/speed5.md).

So an urgent alert no rule answers (reflexes.py) gets a turn of its own kind, in its own thread,
on its own model process and its own tool host, whatever the planner is doing:

* the session is role ``urgent`` (role_models.py; the chat model unless ``--role-model urgent=``
  says otherwise), without extended thinking, kept started (``Responder.warm``) so the turn never
  waits for a process;
* the prompt carries what a planning turn would look up: the alerts, the state of the war with
  the front lines, the rules in force. It says for how long the clock stands and asks only for
  what cannot wait;
* the turn's deadline is inside the hold's cap: at the deadline what it staged is applied (the
  calls that were answered, as for a planning turn at its deadline, #631);
* the clock hold is the lane's own (``<tag>-urgent``), on the same budget as every other hold of
  the session;
* afterwards the planner gets the same news as a background turn, told what the urgent turn
  did. It is not urgent and holds nothing.

Rows in the timeline: ``plan_start``, ``decided`` and ``applied`` with ``lane: "urgent"``.
"""

from __future__ import annotations

import contextlib
import threading
import time
from dataclasses import dataclass, field

from . import pace, plan_readback

ROLE = "urgent"
#: Model steps an urgent turn may take (a tool call is a step; the answer is one).
MAX_TURNS = 6
#: Seconds of the hold's cap kept for the orders to go out after the model answered.
APPLY_MARGIN_S = 4.0
#: The shortest deadline an urgent turn is given, whatever the cap.
MIN_DEADLINE_S = 6.0
#: How a planning turn's reason starts when it follows an urgent turn. It does not start as game
#: news does (responder.GAME_NEWS), so it is not gathered (#652): the world just changed.
FOLLOW_UP = "after an urgent turn: "
#: A refused rule is said back once if the turn's deadline still has this long.
RETRY_MIN_S = 5.0

SYSTEM = (
    "\n\nThis is an urgent turn. Something just happened that your rules do not answer, and the "
    "game is stopped for you for a few seconds only; when they are over it runs on at full speed "
    "whether you have answered or not. The prompt has what you need: the alerts, the state of "
    "the war with your front lines, and your rules in force. Do not read files. Stage only what "
    "cannot wait a few game days (a posture or an order for the front that is hit, an emergency "
    "in production or the laws), with add_rule or in the answer's rules, in as few tool calls as "
    "you can: every call costs you two seconds of the stop. A full planning turn follows in the "
    "background and can do the rest. Reply with the JSON object the schema asks for: rules "
    "(added or changed only), drop, and summary (one sentence on what you just did; your plan's "
    "summary is kept).")


@dataclass
class UrgentJob:
    reasons: list[str] = field(default_factory=list)
    alerts: list = field(default_factory=list)


class Lane:
    """The urgent turns of one responder. ``offer`` queues one (alerts that come while one is
    being made join the next); the thread ``urgent-<TAG>`` makes them, or ``run_pending`` does in
    the caller's thread (``threaded=False``, the tests)."""

    def __init__(self, responder, session, host, hold):
        self.r, self.session, self.host, self.hold = responder, session, host, hold
        self._lock = threading.Lock()
        self._job: UrgentJob | None = None
        self._thread: threading.Thread | None = None
        self.turns = 0

    def offer(self, reason: str, alerts) -> None:
        with self._lock:
            if self._job is None:
                self._job = UrgentJob()
            if reason not in self._job.reasons and len(self._job.reasons) < 6:
                self._job.reasons.append(reason)
            self._job.alerts = sorted(self._job.alerts + list(alerts), key=lambda a: -a.severity)[:20]
            running = self._thread is not None and self._thread.is_alive()
        if self.r.threaded and not running:
            self._thread = threading.Thread(target=self._run, daemon=True, name=f"urgent-{self.r.tag}")
            self._thread.start()

    def _take(self) -> UrgentJob | None:
        with self._lock:
            job, self._job = self._job, None
            return job

    def _run(self) -> None:
        while True:
            job = self._take()
            if job is None:
                return
            try:
                self.turn(job)
            except Exception as exc:  # noqa: BLE001 - a failed urgent turn must not end the lane
                self.r._log(f"responder {self.r.tag}: urgent turn failed: {type(exc).__name__}: {exc}")
                self._follow_up(job, ["the urgent turn failed; nothing changed"])

    def run_pending(self):
        job = self._take()
        return self.turn(job) if job is not None else None

    def wait(self, timeout: float = 30.0) -> None:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    # --- one turn -----------------------------------------------------------------------------

    def deadline_s(self) -> float:
        cap = getattr(getattr(self.hold, "pace", None), "cap_s", pace.CAP_S)
        return max(MIN_DEADLINE_S, cap - APPLY_MARGIN_S)

    @staticmethod
    def retry_prompt(wrong: list[str], left_s: float) -> str:
        return ("Not staged, nothing of it is in force:\n- " + "\n- ".join(w[:400] for w in wrong[:4])
                + f"\nThe game stands for {left_s:.0f} more seconds. Send the corrected rule once "
                  "more in the answer's rules (only what was refused), or leave rules empty if "
                  "it can wait for the planning turn.")

    def turn(self, job: UrgentJob):
        hold = self.hold
        if hold is not None:
            if hold.mark_fn is None:
                hold.mark_fn = self.r.mark
            # under pause=own an ally's emergency gets its turn with the game running (#854)
            pace.begin(hold, "; ".join(job.reasons[:2])[:160],
                       urgent=pace.urgent_for(hold, job.alerts) if job.alerts else True)
        try:
            return self._turn(job)
        finally:
            if hold is not None:
                hold.end()

    def prompt(self, job: UrgentJob, date: str | None, tree: str, rules_text: str) -> str:
        r = self.r
        cap = getattr(getattr(self.hold, "pace", None), "cap_s", pace.CAP_S)
        stood = (f"The game is stopped for at most {cap:g} seconds from the alert; then it runs on."
                 if self.hold is None or getattr(self.hold, "holding", True) else
                 "The game is running: this game's pause setting does not stop it for this alert, "
                 f"so answer within {cap:g} seconds.")
        return (
            f"Urgent turn for {r.tag} ({date or r._date() or 'date unknown'}). {stood} "
            "What happened:\n- "
            + "\n- ".join(job.reasons)
            + "\n\nAlerts (most severe first):\n- " + "\n- ".join(a.line() for a in job.alerts[:12])
            + "\n\n" + rules_text
            + f"\nSummary of your plan: {r.plan.get('summary', '')}"
            + ("\n\n" + tree if tree else "")
            + "\n\nStage what cannot wait and reply with the JSON object. If your rules already "
              "do what is needed, reply with rules [] at once.")

    def _turn(self, job: UrgentJob):
        from .responder import TurnResult, _parse_answer, _Staged, _tool_times, _turn_measures

        r, host = self.r, self.host
        result = TurnResult()
        self.turns += 1
        began = time.monotonic()
        crew = getattr(r, "crew", None)          # with a team it acts for the alerts' owners
        turn = crew.begin_urgent(job.alerts) if crew is not None else None
        hour, date = r._hold_hour(), r._now_date()
        r.mark("plan_start", lane=ROLE, urgent=True, reasons=[x[:160] for x in job.reasons[:4]],
               alerts=[getattr(a, "ident", "") for a in job.alerts[:12]], hour=hour)
        rules = plan_readback.prompt_rules(r.plan.get("rules") or [])
        try:
            with r._turn_lock(ROLE):
                tree = r._tree_text(ROLE)
                sid = r._session_id(ROLE)
                rules_text = r._rules_diff.push(ROLE, rules, sid)
                starts = getattr(self.session, "starts", None)
                prompt = self.prompt(job, date, tree, rules_text)
                host.take_timings()
                wait_s = time.monotonic() - began
                reply = self.session.ask(prompt, (), deadline_s=self.deadline_s())
        except BaseException:
            r._tier_after(ROLE, None, failed=True)
            r._rules_diff.forget(ROLE)
            raise
        r._tier_after(ROLE, reply)
        r._rules_after(ROLE, sid, reply)
        timed_out = bool(getattr(reply, "timed_out", False))
        failed = bool(getattr(reply, "is_error", False))
        r.mark("decided", lane=ROLE, timed_out=timed_out, error=failed,
               seconds=getattr(reply, "elapsed_s", None), wait_s=round(wait_s, 3),
               **_turn_measures(reply, prompt, rules_text, starts, self.session),
               **_tool_times(host.take_timings()))
        r.turns.append({"role": ROLE, "prompt": prompt, "reasons": list(job.reasons),
                        "timed_out": timed_out})
        staged = host
        if timed_out or failed:
            result.timed_out = timed_out
            result.error = getattr(reply, "error", "") or ("timed out" if timed_out else "error")
            changes, refused = host.settled_changes()
            staged = _Staged(host, changes, refused)
        else:
            outcomes = host.stage(_parse_answer(reply) or {"rules": []})
            wrong = [o.text for o in outcomes if o.is_error]
            left = self.deadline_s() - (time.monotonic() - began)
            if wrong and left >= RETRY_MIN_S:
                # a rule written from memory with the wrong arguments: said back once, while the
                # game still stands, so the stop is not spent on nothing
                again = self.session.ask(self.retry_prompt(wrong, left), (), deadline_s=left)
                r._tier_after(ROLE, again)
                bad = bool(getattr(again, "timed_out", False) or getattr(again, "is_error", False))
                r.mark("decided", lane=ROLE, retry=True, timed_out=bad, refused=len(wrong),
                       seconds=getattr(again, "elapsed_s", None))
                if not bad:
                    host.stage(_parse_answer(again) or {"rules": []})
        if self.hold is not None:
            self.hold.applying()           # the mod reads its orders on the game's hourly tick
        started = time.monotonic()
        try:
            # its orders go ahead of the live queue's backlog (#764)
            scope = getattr(getattr(r, "delivery", None), "urgent_scope", None)
            with (scope() if callable(scope) else contextlib.nullcontext()), (
                    crew.gate.acting(turn) if crew is not None else contextlib.nullcontext()):
                result.applied = r.apply(staged, "urgent turn")
        finally:
            host.reset()
        r.mark("applied", lane=ROLE, applied=[str(a)[:160] for a in (result.applied or [])][:12],
               apply_s=round(time.monotonic() - started, 3),
               **({"partial": True} if timed_out or failed else {}))
        r._mark_read(ROLE)
        facts = list(result.applied) or [
            "the urgent turn did not finish; nothing changed" if timed_out or failed else
            "the urgent turn changed nothing"]
        r._log(f"responder {r.tag}: urgent turn: " + "; ".join(dict.fromkeys(facts)))
        self._follow_up(job, facts)
        return result

    def _follow_up(self, job: UrgentJob, facts: list[str]) -> None:
        """The planner's turn after an urgent one: the same alerts, no longer urgent (they hold
        nothing), and what the urgent turn did."""
        import dataclasses

        from . import alerts as alerts_mod

        calm = [dataclasses.replace(a, severity=min(a.severity, alerts_mod.WAKE)) for a in job.alerts]
        did = "; ".join(dict.fromkeys(str(f) for f in facts))[:600]
        self.r.queue_plan(FOLLOW_UP + "; ".join(job.reasons)[:400]
                          + f". Your urgent turn (a short one, on a fast model) did this: {did}. "
                            "Check it and do the rest.", alerts=calm)
