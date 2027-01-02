"""Whose turn it is on a country's live channel (#1624).

A country has one mailbox and the game takes one post from it each game hour. Everything a
responder sends goes through it, one post at a time (``memchannel.Session.lock``): the orders the
live queue's drainer posts, the watch list's looks on their cadence, the poll that follows the
log, and the looks somebody is waiting for, which are the model's own ``look view=now`` and the
looks made for a turn before it starts (prelook.py). That lock was a plain re-entrant one, which
keeps no order at all: whoever woke first had it. In the live run U1599A a look stood behind one
to seven other posts of its own country, three to ten seconds in all, and 47 of 75 turns had their
looks cut at the 10 s cap.

:class:`TurnLock` is that lock with a line. A thread says what it is asking for with one of the
two contexts below, and says nothing when it posts an order:

* a **look** (``with chanturn.look():``) goes ahead of every background post, and of every order
  that asks for the channel after the look began. All the questions of one look, and all the
  looks of one turn, count from that one beginning, and they are answered back to back: when the
  look's thread lets go of the turn and its look is not over, the turn is kept for its next
  question for ``BACK_S``, so that no other post takes the game hour in between.
* an **order** (a thread that says nothing) keeps the place of the moment it asked. Orders are
  served in the order they asked, and a look never goes ahead of an order that asked before the
  look began: a look must not show the game from before an order it may have been made to read
  back.
* a **background** post (``with chanturn.background():`` the watch list, the poll, the queue's
  standing answers and probes) waits for the looks and the orders. Once it has waited ``AGED_S``
  it goes ahead of the orders (never of a look), so a long run of orders does not starve it.

The turn is handed on by the thread that lets go of it, to the first in that order, so a thread
that lets go and asks again at once does not keep the others out. Until the thread it was handed
to has woken, a newcomer that is ahead of it by the rules above takes its place.

The orders that still wait in the live queue are not in this line: its drainer posts one at a
time. What a look does about those is in world_sight.py: it waits a moment for the ones that are
next (``LiveSight._orders_first``) and names the ones the game had not run when it was answered.

The same thread may take the turn again while it has it (``memchannel.Session.post`` does,
inside a look's own hold), and ``acquire(timeout=...)`` and ``with lock:`` work as with
``threading.RLock``.
"""

from __future__ import annotations

import contextlib
import threading
import time

#: The lanes of the line.
LOOK, ORDER, BACKGROUND = "look", "order", "background"
#: A background post that has waited this long goes ahead of the orders in line (a look still
#: goes ahead of it). Two seconds is about two posts at the speed of a four-country war.
AGED_S = 2.0
#: How long the free turn is kept for the next question of a look that has just let go of it.
#: The look's thread needs a few milliseconds to read one answer and ask the next question, and
#: more while the interpreter is busy. A post that waits this long loses little: the game takes
#: one post a game hour, which is 0.75 s at the speed of a four-country war.
BACK_S = 0.1
#: The line's clock. Not ``time.monotonic``: before Python 3.13 that steps 15.6 ms at a time on
#: Windows, and a look and an order within one step would stand in the order they reached the
#: lock instead of the order they began in.
clock = time.perf_counter

_LANE = threading.local()


class _Scope:
    """One look somebody waits for: every question of it, or every look of one turn."""

    __slots__ = ("open", "lock")

    def __init__(self):
        self.open = True
        #: The lock that keeps its turn for this look's next question, when one does.
        self.lock: TurnLock | None = None


def lane() -> tuple[str, float | None]:
    """This thread's lane and, for a look, when it began (``chanturn.clock()``)."""
    now = getattr(_LANE, "now", None)
    return (now[0], now[1]) if now is not None else (ORDER, None)


@contextlib.contextmanager
def look(since: float | None = None):
    """Around a look somebody waits for. ``since``: when it began (``chanturn.clock()``), this
    moment when not given. A look inside a look keeps the first one's beginning, so the
    questions of one look and the looks of one turn stand in line as one."""
    before = getattr(_LANE, "now", None)
    if before is not None and before[0] == LOOK:
        yield
        return
    scope = _Scope()
    _LANE.now = (LOOK, clock() if since is None else float(since), scope)
    try:
        yield
    finally:
        _LANE.now = before
        scope.open = False
        lock = scope.lock
        if lock is not None:
            lock._look_over(scope)


@contextlib.contextmanager
def background():
    """Around a post nobody waits for. Nothing inside a look or another background post."""
    if getattr(_LANE, "now", None) is not None:
        yield
        return
    _LANE.now = (BACKGROUND, None, None)
    try:
        yield
    finally:
        _LANE.now = None


class _Ask:
    """One thread in the line."""

    __slots__ = ("kind", "stamp", "asked", "n", "scope")

    def __init__(self, kind: str, stamp: float, asked: float, n: int, scope: _Scope | None):
        self.kind, self.stamp, self.asked, self.n, self.scope = kind, stamp, asked, n, scope

    def place(self) -> tuple[float, int]:
        return self.stamp, self.n


class TurnLock:
    """The channel's turn: a re-entrant lock whose waiters are served in the module's order."""

    def __init__(self, aged_s: float = AGED_S, back_s: float = BACK_S):
        self.aged_s, self.back_s = aged_s, back_s
        self._cv = threading.Condition(threading.Lock())
        self._owner: int | None = None
        self._depth = 0
        self._line: list[_Ask] = []
        #: The ask the free turn has been handed to and that has not woken to take it yet.
        self._granted: _Ask | None = None
        #: The look the free turn is kept for, when that look began, and until when it is kept.
        self._back: _Scope | None = None
        self._back_stamp = self._back_until = 0.0
        self._n = 0
        #: By lane, since the start: turns taken, the seconds waited for them, the longest wait.
        self.count = {kind: {"turns": 0, "waited_s": 0.0, "longest_s": 0.0}
                      for kind in (LOOK, ORDER, BACKGROUND)}

    # -- the line (all under the condition) ------------------------------------------------------

    def _first(self, line: list[_Ask], now: float) -> _Ask | None:
        """Who of ``line`` is next: the module's three rules."""
        looks = [ask for ask in line if ask.kind == LOOK]
        orders = [ask for ask in line if ask.kind == ORDER]
        order = min(orders, key=_Ask.place) if orders else None
        if looks:
            first = min(looks, key=_Ask.place)
            # never ahead of an order that asked before the look began
            return order if order is not None and order.place() < first.place() else first
        backs = [ask for ask in line if ask.kind == BACKGROUND]
        back = min(backs, key=_Ask.place) if backs else None
        if back is not None and (order is None or now - back.asked >= self.aged_s):
            return back
        return order

    def _kept(self, now: float) -> bool:
        """Whether the free turn is kept for a look's next question now."""
        back = self._back
        if back is None:
            return False
        if back.open and now < self._back_until:
            return True
        self._back = None
        return False

    def _may(self, ask: _Ask) -> bool:
        """Whether ``ask`` takes a turn that is kept for a look: that look's own next question,
        and what is ahead of that look in any case (a look or an order from before it began)."""
        return ask.scope is self._back or (ask.kind != BACKGROUND and ask.stamp < self._back_stamp)

    def _hand_on(self) -> None:
        """The turn is free: it goes to the first in line, who is woken. While it is kept for
        a look, only to who may take it then; the others look again when that time is over."""
        now = clock()
        line = [ask for ask in self._line if self._may(ask)] if self._kept(now) else self._line
        first = self._first(line, now)
        if first is not self._granted:
            self._granted = first
            if first is not None:
                self._cv.notify_all()

    def _take(self, me: int, ask: _Ask, now: float) -> None:
        self._owner, self._depth, self._back = me, 1, None
        waited = max(0.0, now - ask.asked)
        row = self.count[ask.kind]
        row["turns"] += 1
        row["waited_s"] += waited
        row["longest_s"] = max(row["longest_s"], waited)

    def _look_over(self, scope: _Scope) -> None:
        """``scope``'s look is over (``look`` above): a turn kept for it is given on."""
        with self._cv:
            if self._back is scope:
                self._back = None
                if self._owner is None:
                    self._hand_on()

    # -- the lock ----------------------------------------------------------------------------------

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        me = threading.get_ident()
        with self._cv:
            if self._owner == me:
                self._depth += 1
                return True
            kind, stamp, scope = getattr(_LANE, "now", None) or (ORDER, None, None)
            now = clock()
            ask = _Ask(kind, now if stamp is None else min(stamp, now), now, self._n, scope)
            self._n += 1
            if (self._owner is None and self._granted is None and not self._line
                    and (not self._kept(now) or self._may(ask))):
                self._take(me, ask, now)
                return True
            if not blocking:
                return False
            end = None if timeout is None or timeout < 0 else now + timeout
            self._line.append(ask)
            try:
                while True:
                    if self._owner is None:
                        # Free: who is first now. A newcomer that is ahead of the one the turn
                        # was handed to takes its place, and a turn that was kept for a look is
                        # given on once that time is over.
                        self._hand_on()
                    if self._granted is ask:
                        break
                    now = clock()
                    left = None if end is None else end - now
                    if left is not None and left <= 0:
                        return False
                    if self._owner is None and self._granted is None and self._back is not None:
                        kept = max(0.001, self._back_until - now)
                        left = kept if left is None else min(left, kept)
                    self._cv.wait(left)
                self._granted = None
                self._take(me, ask, clock())
                return True
            finally:
                self._line.remove(ask)
                if self._granted is ask:    # it leaves the line with the turn just handed to it
                    self._granted = None
                    if self._owner is None:
                        self._hand_on()

    def release(self) -> None:
        with self._cv:
            if self._owner != threading.get_ident():
                raise RuntimeError("this thread does not have the channel's turn")
            self._depth -= 1
            if self._depth > 0:
                return
            self._owner, self._depth = None, 0
            kind, stamp, scope = getattr(_LANE, "now", None) or (ORDER, None, None)
            if kind == LOOK and scope is not None and scope.open and self.back_s > 0:
                # the look is not over: its next question is a few milliseconds away
                scope.lock = self
                self._back, self._back_stamp = scope, float(stamp)
                self._back_until = clock() + self.back_s
            self._hand_on()
            if self._granted is None and self._line:
                self._cv.notify_all()       # kept for the look: the others wait that time out

    def __enter__(self) -> TurnLock:
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()

    # -- what the metrics are told ---------------------------------------------------------------

    def waiting(self) -> list[str]:
        """The lanes of the threads in line, in the order they will be served."""
        with self._cv:
            line, out, now = list(self._line), [], clock()
            while line:
                ask = self._first(line, now)
                out.append(ask.kind)
                line.remove(ask)
            return out

    def stats(self) -> dict:
        """By lane: turns taken, seconds waited for them in all and the longest, since the start."""
        with self._cv:
            return {kind: {"turns": row["turns"], "waited_s": round(row["waited_s"], 3),
                           "longest_s": round(row["longest_s"], 3)}
                    for kind, row in self.count.items()}
