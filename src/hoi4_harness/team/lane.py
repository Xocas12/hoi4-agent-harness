"""One member's turns (docs/team-play.md, "Who is woken" and "When a part fails").

A member has one model session, one tool host and one job at a time. News joins the job that waits;
when the job may start is :meth:`Lane.due`. A turn runs on its own thread, so nobody waits for a
member. A turn past its deadline and :data:`HANG_S` is given up: its right to order is taken, its
process ended and a new session made; whatever it still answers is thrown away.
"""

from __future__ import annotations

import contextlib
import threading
import time
from dataclasses import dataclass, field

DEADLINE_S = 90.0
#: The session's own deadline did not end the call by then: it hangs.
HANG_S = 30.0
#: Pauses before the same work is tried again.
RETRY_S = 30.0
RETRY_MAX_S = 900.0
#: This many failures in a row: the head covers.
DOWN_AFTER = 2
#: Game days between two ordinary turns, at war and in peace; days without any before one look.
GAP_DAYS, GAP_DAYS_PEACE = 14, 30
QUIET_DAYS, QUIET_DAYS_PEACE = 90, 180
#: The gap in wall seconds while the game hour is not known.
GAP_WALL_S = 600.0
REASONS = 8
AGAIN = ("Your answer could not be used: {why}. Reply once more with the JSON object the schema asks "
         "for and nothing else.")


@dataclass
class Job:
    id: str
    reasons: list[str] = field(default_factory=list)
    alerts: list = field(default_factory=list)
    #: The person's lines this job answers.
    lines: list[str] = field(default_factory=list)
    asked: bool = False
    urgent: bool = False
    tries: int = 0

    def join(self, other: Job) -> None:
        self.reasons += [r for r in other.reasons if r not in self.reasons]
        del self.reasons[REASONS:]
        self.alerts = sorted(self.alerts + other.alerts, key=lambda a: -a.severity)[:20]
        self.lines += other.lines
        self.asked, self.urgent = self.asked or other.asked, self.urgent or other.urgent
        self.tries = max(self.tries, other.tries)


class Lane:
    """``make() -> (session, host, close)`` builds the member's session and tool host."""

    def __init__(self, crew, name: str, make, *, deadline_s: float = DEADLINE_S,
                 clock=time.monotonic):
        self.crew, self.name, self._make, self.clock = crew, name, make, clock
        self.deadline_s = deadline_s
        self.role = f"team_{name}"
        self.lock = threading.RLock()
        self.job: Job | None = None
        self.running: Job | None = None
        #: When the model was asked (None: it is not being waited for).
        self.asked_at: float | None = None
        self.turn = None
        self.fails = 0
        self.down = False
        self.retry_at = float("-inf")
        self.closed = False
        self.turns = 0
        self._numbers = 0
        self._gen = 0
        self._stale = False
        self._thread: threading.Thread | None = None
        self._last_wall = float("-inf")
        self.session, self.host, self._close = make()

    # --- work for it -----------------------------------------------------------------------------

    def offer(self, reason: str, alerts=(), *, asked: bool = False, urgent: bool = False,
              line: str | None = None) -> None:
        with self.lock:
            if self.closed:
                return
            self._numbers += 1
            new = Job(f"{self.name}-{int(self.crew.wall())}-{self._numbers}",
                      [reason] if reason else [], list(alerts), [line] if line else [],
                      asked or bool(line), urgent)
            if self.job is None:
                self.job = new
            else:
                self.job.join(new)
        self.poll()

    def due(self) -> bool:
        """May the waiting job start now?"""
        job, crew = self.job, self.crew
        if job is None or self.running is not None or self.closed or self.clock() < self.retry_at \
                or not crew.may_call():
            return False
        if job.asked or job.urgent:
            return True
        hour, last = crew.hour(), crew.last_turn(self.name)
        if hour is None:
            return self.clock() - self._last_wall >= GAP_WALL_S
        gap = GAP_DAYS if crew.at_war() else GAP_DAYS_PEACE
        return (last is None or hour - last >= gap * 24) and crew.month_open()

    def poll(self) -> None:
        with self.lock:
            if not self.due():
                return
            job, self.job = self.job, None
            self.running, gen = job, self._gen
        if self.crew.threaded:
            self._thread = threading.Thread(target=self._run, args=(job, gen), daemon=True,
                                            name=f"team-{self.crew.tag}-{self.name}")
            self._thread.start()
        else:
            self._run(job, gen)

    def quiet_look(self) -> None:
        """A long time without news: one look at the area."""
        hour, last = self.crew.hour(), self.crew.last_seen(self.name)
        if self.job is not None or self.running is not None or hour is None or last is None:
            return
        days = QUIET_DAYS if self.crew.at_war() else QUIET_DAYS_PEACE
        if hour - last >= days * 24:
            self.offer(f"nothing has needed you for {(hour - last) // 24} days: a look at your area")

    # --- a turn ----------------------------------------------------------------------------------

    def _run(self, job: Job, gen: int) -> None:
        crew, failed = self.crew, ""
        if self._stale:
            self.rebuild()
        try:
            with contextlib.nullcontext() if job.urgent else crew.slot():
                failed = self._turn(job, gen)
        except Exception as exc:  # noqa: BLE001 - one member's crash is its own
            failed = f"{type(exc).__name__}: {exc}"
        with self.lock:
            if gen != self._gen:
                return                        # given up meanwhile: another turn has its place
            self.running, self.asked_at, self.turn = None, None, None
            self.host.team.turn = None
            self._last_wall = self.clock()
        self.host.reset()
        if failed:
            self._failed(job, failed)
        self.poll()

    def _ask(self, prompt: str, gen: int):
        self.asked_at = self.clock()
        try:
            return self.session.ask(prompt, (), deadline_s=self.deadline_s)
        finally:
            if gen == self._gen:
                self.asked_at = None

    def _turn(self, job: Job, gen: int) -> str:
        """Run ``job``. Returns what went wrong ('' when it was answered)."""
        from ..responder import _parse_answer, _Staged

        crew, r, role = self.crew, self.crew.r, self.role
        job.tries += 1
        self.turns += 1
        turn = crew.gate.begin(self.name, job=job.id)
        self.turn = self.host.team.turn = turn
        crew.mark("plan_start", self.name, urgent=job.urgent, reasons=[x[:160] for x in job.reasons[:4]],
                  alerts=[getattr(a, "ident", "") for a in job.alerts[:12]])
        crew.turn_began(self.name, job)
        began = time.monotonic()
        try:
            with self._session_turn():
                sid = r._session_id(role)
                tree = r._tree_text(role)
                rules_text = r._rules_diff.push(role, crew.rules_for(self.name), sid)
                prompt, shown = crew.member_prompt(self.name, job, rules_text, tree)
                reply = self._ask(prompt, gen)
        except BaseException:
            r._tier_after(role, None, failed=True)
            r._rules_diff.forget(role)
            raise
        if gen != self._gen or turn.ended:
            return ""
        r._tier_after(role, reply)
        r._rules_after(role, sid, reply)
        timed_out = bool(getattr(reply, "timed_out", False))
        error = bool(getattr(reply, "is_error", False))
        r.turns.append({"role": role, "prompt": prompt, "reasons": list(job.reasons),
                        "timed_out": timed_out})
        answer = None
        if not timed_out and not error:
            answer = _parse_answer(reply)
            if not _usable(answer):
                reply = self._ask(AGAIN.format(why="it is not the JSON object"), gen)
                if gen != self._gen or turn.ended:
                    return ""
                answer = _parse_answer(reply)
        crew.mark("decided", self.name, timed_out=timed_out, error=error,
                  usable=_usable(answer), seconds=getattr(reply, "elapsed_s", None),
                  wait_s=round(time.monotonic() - began, 3))
        if not _usable(answer):
            changes, refused = self.host.settled_changes()
            if timed_out and (changes["rules"] or changes["drop"]):
                # what it had staged by its deadline was checked whole: it stands (#631)
                applied = crew.apply(_Staged(self.host, changes, refused), f"{self.name} turn", turn)
                crew.turn_done(self.name, job, None, applied, shown)
                return ""
            return (getattr(reply, "error", "") or ("it ran out of time" if timed_out
                                                    else "it gave no usable answer"))
        crew.answered(self.name, turn)
        crew.actions(self.name, answer.get("team"), turn)
        self.host.stage(answer)
        applied = crew.apply(_Staged(self.host, self.host.changes(), list(self.host.refused)),
                             f"{self.name} turn", turn)
        r._mark_read(role)
        crew.turn_done(self.name, job, answer, applied, shown)
        if turn.timeline != crew.state.timeline:
            self.offer("an earlier save was loaded while you were deciding: none of it was done",
                       asked=True)
        return ""

    def _session_turn(self):
        turn = getattr(type(self.session), "turn", None)
        return contextlib.nullcontext() if turn is None else self.session.turn()

    # --- when it fails ---------------------------------------------------------------------------

    def _failed(self, job: Job, why: str) -> None:
        self.crew.writing(self.name, job, False)
        if self.crew.offline():                     # every model is out: not this member's fault
            with self.lock:
                self._again(job)
            return
        with self.lock:
            self.fails += 1
            self.retry_at = self.clock() + min(RETRY_S * 2 ** (self.fails - 1), RETRY_MAX_S)
            self._again(job)
        self.crew.failed(self.name, why, self.fails)

    def _again(self, job: Job) -> None:
        if self.job is not None:
            job.join(self.job)
        self.job = job

    def watch(self) -> None:
        """Called by the tick: a call that never came back is given up."""
        with self.lock:
            since, job = self.asked_at, self.running
            if since is None or job is None or self.clock() - since <= self.deadline_s + HANG_S:
                return
            self._gen += 1
            if self.turn is not None:
                self.turn.ended = True
            self.running, self.asked_at, self.turn = None, None, None
        self.rebuild()
        self._failed(job, "it did not come back")

    def rebuild(self) -> None:
        """A new session and tool host; the old ones are closed out of the way."""
        close = self._close
        self._stale = False
        self.session, self.host, self._close = self._make()
        if self.crew.threaded:
            threading.Thread(target=close, daemon=True, name=f"team-close-{self.name}").start()
        else:
            close()

    def renew(self) -> None:
        """Its areas changed: the next turn starts with a session that is told so."""
        self._stale = True

    def stop(self) -> threading.Thread | None:
        """Its areas were taken back (or the session ends): the turn in progress ends, nothing more
        starts. Returns the thread that closes the model's process."""
        with self.lock:
            self.closed = True
            self._gen += 1
            self.job = self.running = self.asked_at = None
            if self.turn is not None:
                self.turn.ended = True
        if not self.crew.threaded:
            self._close()
            return None
        thread = threading.Thread(target=self._close, daemon=True, name=f"team-close-{self.name}")
        thread.start()
        return thread


def _usable(answer) -> bool:
    return isinstance(answer, dict) and any(k in answer for k in ("rules", "summary", "team", "messages"))
