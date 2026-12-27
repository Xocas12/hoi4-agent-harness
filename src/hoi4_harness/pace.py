"""Holding the clock only where it pays: the hold of a game that runs at speed 5 (#647).

At speed 5 one wall second is about ten game hours (docs/speed5.md). ``--clock-hold pause`` holds
the game for every planning turn and every desk question; in rehearsal 10 S1 that was 85.5% of
the wall time, most of it for news that changed nothing in the plan (a state changing hands in
East Africa), and for desk questions that are asked a whole focus ahead. ``--clock-hold urgent``
is :class:`PacedHold` instead:

* the clock is held only for a planning turn that an urgent alert woke (``alerts.URGENT``: war
  declared on or by the country, a capitulation on its side, a landing, a core state lost, enemy
  divisions in an empty sector). Every other turn, and every desk question, is answered with the
  game running, and writes a ``clock_hold`` row with ``step: skip`` to the timeline;
* a hold lasts at most ``cap_s`` seconds. The turn it was for goes on with the game running: its
  orders are applied as any turn's, and its ``applying()`` and ``end()`` no longer touch the clock
  (unless an urgent trigger has held it again since: then it keeps that hold for the queued turn);
* holds stop while the budget is spent (:class:`HoldBudget`): at most ``share`` of the wall time
  plus one burst, counted across the session's processes in the hold folder.

The model's own pause (``game_clock``, clock.ClockTool) is its choice: it is a hold of another
name, never capped or skipped here.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import clock as game_clock

#: The ``--clock-hold`` value that asks for a PacedHold.
URGENT_MODE = "urgent"
#: The one that asks for a PacedHold holding only for the country's own emergencies (#854).
OWN_MODE = "own"
#: The hold words that make a PacedHold.
PACED_MODES = (URGENT_MODE, OWN_MODE)
#: Seconds one hold may last, and the share of wall time all holds together may take.
CAP_S, SHARE = 20.0, 0.05
#: What the budget starts with and never grows past: three holds of the cap.
BURST_S = 60.0
#: A hold that could last less than this is not worth its two posts.
MIN_HOLD_S = 2.0
CAP_ENV, SHARE_ENV = "HOI4_HOLD_CAP_S", "HOI4_HOLD_SHARE"
BUDGET_FILE = "budget.json"


@dataclass(frozen=True)
class Pace:
    cap_s: float = CAP_S
    share: float = SHARE
    burst_s: float = BURST_S

    def text(self) -> str:
        return (f"held only for urgent wakes, at most {self.cap_s:g} s a hold and "
                f"{100 * self.share:g}% of the wall time")


def from_env(environ=None) -> Pace:
    """The pace from ``HOI4_HOLD_CAP_S`` and ``HOI4_HOLD_SHARE`` (what play-ai's ``--hold-cap`` and
    ``--hold-share`` set for its responders); a value that is not a number in range is ignored."""
    env = os.environ if environ is None else environ

    def number(name: str, default: float, low: float, high: float) -> float:
        try:
            value = float(env.get(name, ""))
        except (TypeError, ValueError):
            return default
        return value if low <= value <= high else default

    return Pace(cap_s=number(CAP_ENV, CAP_S, 1.0, game_clock.MAX_HOLD_S),
                share=number(SHARE_ENV, SHARE, 0.0, 1.0))


class HoldBudget:
    """Seconds of hold left, as a bucket in the hold folder: it starts full (``burst_s``), fills at
    ``share`` seconds per wall second and never past ``burst_s``; a hold spends what it lasted.

    The file is read and written whole under the caller's folder lock, so the countries of one
    game (each its own process) spend from one budget, and a session started again goes on with
    what the last one left."""

    def __init__(self, folder: Path, pace: Pace, now: Callable[[], float] = time.time):
        self.path, self.pace, self._now = Path(folder) / BUDGET_FILE, pace, now

    def _read(self) -> tuple[float, float]:
        now = self._now()
        try:
            row = json.loads(self.path.read_text(encoding="utf-8"))
            left, at = float(row["left"]), float(row["t"])
        except (OSError, ValueError, KeyError, TypeError):
            return self.pace.burst_s, now
        left = min(self.pace.burst_s, left + self.pace.share * max(0.0, now - at))
        return left, now

    def left(self) -> float:
        return self._read()[0]

    def spend(self, seconds: float) -> float:
        left, now = self._read()
        left -= max(0.0, seconds)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        game_clock._write_whole(self.path, {"left": round(left, 3), "t": now})
        return left


class PacedHold(game_clock.ClockHold):
    """A ClockHold that holds only for urgent decisions, for at most ``pace.cap_s`` seconds, while
    the budget lasts (module docstring). ``begin`` takes ``urgent``; a caller that does not say
    (the decision desk) is not urgent.

    One decision at a time is made under a hold of one name (the plan job's thread); ``early``
    calls come from the threads that see a trigger. ``_loose`` says the decision being made now
    holds nothing (it was not urgent, the budget was spent, or the cap ended its hold): its
    ``applying()`` and ``end()`` then touch nothing. An urgent trigger seen meanwhile holds the
    clock at once, and that decision carries the hold to the queued one as a ClockHold does: the
    game runs for its orders and stands again when it ends."""

    #: What a caller checks before it passes ``urgent`` (a plain ClockHold takes no such word).
    paced = True

    def __init__(self, clock, name: str, folder: Path, *, pace: Pace | None = None,
                 scope: str = URGENT_MODE, **kw):
        kw.setdefault("mode", game_clock.PAUSE)
        self.pace = pace or Pace()
        #: ``urgent``: any urgent alert holds; ``own``: only one about the country itself (#854)
        self.scope = scope
        super().__init__(clock, name, folder, max_s=self.pace.cap_s, **kw)
        self.budget = HoldBudget(self.folder, self.pace, now=self._now)
        self._paced_began = 0.0
        self._loose = False
        self._overdue_now = False
        self.skipped = 0

    # --- begin: only what is urgent, only while the budget lasts ----------------------------

    def _skip(self, why: str, reason: str, early: bool) -> bool:
        self.skipped += 1
        self._mark("clock_hold", step="skip", why=why[:160], reason=reason, early=bool(early))
        return False

    def _take(self, why: str, early: bool) -> bool:
        """Hold now if the budget allows: one cap for the hold, from here."""
        if self.clock.why_not():
            return False
        try:
            with self._locked():
                left = self.budget.left()
        except game_clock.ClockRefused:
            left = 0.0
        if left < MIN_HOLD_S:
            return self._skip(why, "budget", early)
        self.max_s = min(self.pace.cap_s, left)
        self._paced_began = self._mono()
        held = super().begin(why, early=early)
        if not held:
            self._paced_began = 0.0
        return held

    def begin(self, why: str = "", *, early: bool = False, urgent: bool | None = None) -> bool:
        with self._lock:
            if early:
                if self.holding:
                    # kept for the queued decision only when that one is urgent
                    return super().begin(why, early=True) if urgent else False
                if not urgent:
                    return self._skip(why, "not urgent", True)
                loose = self._loose
                held = self._take(why, True)
                if held and loose:
                    # a decision that holds nothing is being made: it takes this hold over, so
                    # its orders get a running game and its end keeps the clock for the next one
                    self._early, self._carry, self._loose = False, why or "another decision is queued", False
                return held
            self._loose = False                # a new decision: the last one's calls are over
            if self.holding:
                return super().begin(why)      # takes an early hold over, whatever woke the turn
            held = self._take(why, False) if urgent else self._skip(why, "not urgent", False)
            self._loose = not held
            return held

    def _start_timer(self, seconds: float) -> None:
        # one cap for the whole hold: an early hold taken over, or one kept for a queued
        # decision, does not start a new one
        spent = self._mono() - self._paced_began if self._paced_began else 0.0
        super()._start_timer(max(0.05, min(seconds, self.max_s - spent)))

    # --- the end: spend what it lasted --------------------------------------------------------

    def applying(self) -> None:
        with self._lock:
            if not self._loose:
                super().applying()

    def end(self) -> None:
        with self._lock:
            if self._loose and not self._overdue_now:
                self._loose = False            # the end of a decision that holds nothing
                return
            was = self.holding
            super().end()
            if was and not self.holding and self._paced_began:
                lasted, self._paced_began = self._mono() - self._paced_began, 0.0
                try:
                    with self._locked():
                        self.budget.spend(lasted)
                except game_clock.ClockRefused:
                    pass

    def _overdue(self, generation: int | None = None) -> None:
        with self._lock:
            if not self.holding or (generation is not None and generation != self._generation):
                return
            deciding = not self._early         # a decision is being made under this hold
            self._overdue_now = True
            try:
                super()._overdue(generation)
            finally:
                self._overdue_now = False
            if deciding and not self.holding:
                self._loose = True             # it goes on with the game running

    def close(self) -> None:
        with self._lock:
            self._loose = False
        super().close()

    def drop_early(self) -> None:
        with self._lock:
            loose, self._loose = self._loose, False
            try:
                super().drop_early()
            finally:
                self._loose = loose


def urgent_for(hold, alerts) -> bool:
    """Do these alerts hold this hold (#854)? Any urgent alert (severity 3), or under
    ``pause=own`` (a PacedHold of scope ``own``) only one about the country itself
    (``Alert.own``): an ally's nuke still wakes its urgent turn, with the game running."""
    from . import alerts as alerts_mod

    urgent = [a for a in alerts or () if getattr(a, "severity", 0) >= alerts_mod.URGENT]
    if getattr(hold, "scope", URGENT_MODE) == OWN_MODE:
        urgent = [a for a in urgent if getattr(a, "own", True)]
    return bool(urgent)


def begin(hold, why: str, *, early: bool = False, urgent: bool = False) -> bool:
    """``hold.begin`` for any hold: ``urgent`` goes only to one that is paced."""
    if getattr(hold, "paced", False):
        return hold.begin(why, early=early, urgent=urgent)
    return hold.begin(why, early=True) if early else hold.begin(why)
