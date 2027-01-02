"""One heavy job at a time in a process (#1553).

A responder computes in several threads: the save watch's pass, the world tree's log pass,
the pages' renders, the catch-up read, the desk's reads of a save for an order, the raid
warning's read. Python lets one thread compute at a time whatever their number, so nothing is
gained by running them at once, and one of them loses badly. A tree build reads and writes
many small files. Each such call lets go of the interpreter, and to get it back the build
stands in line behind every thread that is computing. Threads that only compute keep their
place; the build gives its place up hundreds of times. Measured offline on a save of the war
run's repeat (docs/world-file-design.md, section 8, has the table): a build's sections and
pages take 5.5 and 9.9 s alone; beside three threads that compute without pause the build was
not done after 75 s, and with turns it takes 7.1 and 14.6 s.

So heavy work takes turns. ``with heavy.turn("the tree's log pass"):`` goes around work that
computes for a second or more. One thread of the process has the turn. The others that ask
wait in line, first come first served, with a read made for an order at the front
(``first=True``). A long job calls ``heavy.pause()`` between its parts (a page, a detector):
when somebody waits, the turn goes to the front of the line and the job joins the end. It does
so at once for a read made for an order, and for any other job once it has had the turn for
``SLICE_S``: a job of many short parts is then not the one that gives way every time, and
beside jobs that ask again and again it keeps a share of the time that does not shrink with
the number of its parts. Waiting for something that does not compute here, such as the save
worker's answer or a lock another job holds, is ``with heavy.away():``, and the turn is
handed on for as long as that takes. A job must never wait for a lock with the turn in its
hand (``heavy.locked``): the lock's holder may be waiting for the turn. #1572: the save
watch's pass and the catch-up read did, each for what the other had, until the 20 s bound let
one go ahead; every other job stood those 20 s behind a turn nobody computed under, and a
tree build took 70 s, 41 of them in line.

A look the model makes is answered first (#1572): ``with heavy.urgent():`` around it. While
one is open no job is given the turn, and a job that pauses waits, whether it has the turn or
went ahead without it; each look holds the jobs for ``URGENT_S`` at the most. The looks made
for a turn are answered the same way (#1624, ``heavy.urgent(heavy.FOR_A_TURN)``), and the log's
turns line says how long the jobs stood still for looks since the process began, and how much
of that for a turn's looks (#1630).

A turn is a courtesy between threads that would all compute anyway, so every wait ends
(save_turn.py has the same rule between processes):

* the holder's thread has ended without giving the turn back: it is passed over at the next
  look, ``POLL_S`` later at the most;
* the waiter has waited ``WAIT_S`` (a read for an order: ``FIRST_WAIT_S``): it goes ahead
  beside the holder, and a note says so;
* the holder has kept the turn for longer than ``HOLD_S`` without handing it on: it is stuck,
  or far too slow to wait for, and nobody waits for it until it lets go.

What takes no turn, and so never waits for one: a chat turn, the stop file, an order's post,
the leases, the daily raid read, a clock hold's begin and end.

``HOI4_HEAVY_TURNS=0`` turns the turns off: every job computes when it wants to, as before.
"""

from __future__ import annotations

import contextlib
import os
import threading
import time
from collections import deque
from collections.abc import Callable

#: ``0`` here and no job waits for another.
ENV = "HOI4_HEAVY_TURNS"
#: The longest a job waits for its turn before it goes ahead beside the holder.
WAIT_S = 20.0
#: The same for a read made for an order, which also goes to the front of the line.
FIRST_WAIT_S = 2.0
#: A holder that has kept the turn this long without handing it on is not waited for.
HOLD_S = 60.0
#: A job hands its turn on at a pause once it has had it this long (at once to a read for an
#: order). The longest an ordinary job waits behind a job that pauses is this and one part.
SLICE_S = 1.0
#: How often a waiter looks whether the holder's thread is still there.
POLL_S = 0.25
#: A wait shorter than this is not counted as one.
COUNTED_S = 0.05
#: The longest one look keeps the heavy jobs waiting (``urgent``).
URGENT_S = 3.0
#: Whose look it is, for ``urgent``: one made for a turn (prelook.py). The model's own is ''.
FOR_A_TURN = "turn"


def enabled() -> bool:
    return (os.environ.get(ENV) or "").strip() != "0"


class Turn:
    """What a job got when it asked: the turn (``held``), or leave to go ahead without it
    (``how`` says why). ``waited``: the seconds it stood in line."""

    __slots__ = ("what", "held", "waited", "how")

    def __init__(self, what: str, held: bool, waited: float = 0.0, how: str = ""):
        self.what, self.held, self.waited, self.how = what, held, waited, how


class _Ask:
    """One job in the line."""

    __slots__ = ("thread", "what", "first", "since")

    def __init__(self, thread: threading.Thread, what: str, first: bool, since: float):
        self.thread, self.what, self.first, self.since = thread, what, first, since


_OFF = Turn("", False, 0.0, "turns are off")


class Turns:
    """The turn of one process, and the line for it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._cv = threading.Condition()
        self._holder: threading.Thread | None = None
        self._what = ""
        self._since = 0.0                   # when the holder took the turn, or last kept it
        self._took = 0.0                    # when the holder took the turn (its slice's start)
        self._depth = 0                     # a holder that asks again inside its turn has it
        self._line: list[_Ask] = []
        self._looks: dict[int, float] = {}  # the looks being answered: thread -> since when
        self._looks_of: dict[int, str] = {}  # and whose each is: '' the model's, or FOR_A_TURN
        #: #1630: how long jobs stood still for looks since the process began: how often, the
        #: seconds (of every job that stood, so two that stood at once count twice), and the
        #: seconds by whose look it was. ``stats`` does not start these again, so the last
        #: turns line of a log has the whole run.
        self.stood = {"times": 0, "s": 0.0, "of": {}}
        self._notes: deque[str] = deque(maxlen=40)
        #: #1603: the CPU seconds each job used, by its name, since the last ``cpu``; and the
        #: thread time up to which a job at work is counted: thread -> [name, seconds].
        self._cpu: dict[str, float] = {}
        self._cpu_at: dict[int, list] = {}
        self._cpu_from = (clock(), time.process_time())
        #: Since the last ``stats``: turns taken, those that waited and their seconds, the
        #: longest wait, turns handed on at a pause, jobs that went ahead without the turn,
        #: holders passed over (thread ended) and not waited for (over HOLD_S).
        self.count = self._zero()

    @staticmethod
    def _zero() -> dict:
        return {"taken": 0, "waited": 0, "waited_s": 0.0, "longest_s": 0.0, "handed": 0,
                "ahead": 0, "dead": 0, "stuck": 0}

    # -- the line (all under the condition) ------------------------------------------------------

    def _clear_dead(self) -> None:
        holder = self._holder
        if holder is not None and not holder.is_alive():
            self._notes.append(f"{self._what}: its thread ended with the turn, which is passed on")
            self.count["dead"] += 1
            self._holder, self._depth = None, 0
        while self._line and not self._line[0].thread.is_alive():
            self._line.pop(0)

    def _looking(self, now: float) -> bool:
        """Whether another thread's look is being answered and has not held the jobs for
        ``URGENT_S`` yet."""
        me = threading.get_ident()
        return any(ident != me and now - since < URGENT_S for ident, since in self._looks.items())

    def _whose(self, now: float) -> str | None:
        """Whose look the jobs stand still for at ``now``: of the other threads' looks that
        have not held the jobs for ``URGENT_S`` yet, the one that began first. None when there
        is none, which is when ``_looking`` is false."""
        me = threading.get_ident()
        young = [(since, ident) for ident, since in self._looks.items()
                 if ident != me and now - since < URGENT_S]
        return self._looks_of.get(min(young)[1], "") if young else None

    def _stood(self, whose: str, seconds: float, again: bool) -> None:
        """Count ``seconds`` a job stood still for a look of ``whose`` (#1630). ``again``: more
        of a stand that is counted as one already."""
        self.stood["times"] += not again
        self.stood["s"] += seconds
        self.stood["of"][whose] = self.stood["of"].get(whose, 0.0) + seconds

    def _for_looks(self) -> float:
        """Stand still while a look is answered; the seconds that took (``URGENT_S`` at most)."""
        began = now = self._clock()
        again = False
        while now - began < URGENT_S:
            whose = self._whose(now)
            if whose is None:
                break
            self._cv.wait(min(POLL_S, max(0.001, URGENT_S - (now - began))))
            then, now = now, self._clock()
            self._stood(whose, now - then, again)
            again = True
        return now - began

    def _join(self, what: str, first: bool) -> _Ask:
        ask = _Ask(threading.current_thread(), what, first, self._clock())
        if first:
            # in front of every job that is not for an order, behind the ones that are
            at = next((i for i, other in enumerate(self._line) if not other.first), len(self._line))
            self._line.insert(at, ask)
        else:
            self._line.append(ask)
        return ask

    def _wait(self, ask: _Ask, bound: float) -> tuple[bool, float, str]:
        """``ask`` stands in line until the turn is its own or a wait's end has come:
        ``(has the turn, seconds waited, why not)``."""
        clock, got, again = self._clock, False, False
        try:
            while True:
                self._clear_dead()
                if (self._holder is None and self._line and self._line[0] is ask
                        and not self._looking(clock())):
                    self._line.pop(0)
                    self._holder, self._what, self._since, self._depth = ask.thread, ask.what, clock(), 1
                    self._took = self._since
                    got = True
                    waited = self._since - ask.since
                    self.count["taken"] += 1
                    if waited >= COUNTED_S:
                        self.count["waited"] += 1
                        self.count["waited_s"] += waited
                        self.count["longest_s"] = max(self.count["longest_s"], waited)
                    return True, waited, ""
                now = clock()
                waited = now - ask.since
                if self._holder is not None and now - self._since > HOLD_S:
                    self.count["stuck"] += 1
                    return False, waited, (f"{self._what} has kept the turn for "
                                           f"{now - self._since:.0f} s and is not waited for")
                if waited >= bound:
                    self.count["ahead"] += 1
                    held = (f"{self._what} (its turn for {now - self._since:.1f} s)"
                            if self._holder is not None else "a look being answered"
                            if self._looking(now) else "the jobs in front of it")
                    return False, waited, f"went ahead after {waited:.1f} s beside {held}"
                # #1630: the turn is free and this job is next: what keeps it waiting is a look
                whose = self._whose(now) if self._holder is None and self._line[0] is ask else None
                self._cv.wait(min(POLL_S, max(0.001, bound - waited)))
                if whose is not None:
                    self._stood(whose, clock() - now, again)
                    again = True
        finally:
            if not got:
                with contextlib.suppress(ValueError):
                    self._line.remove(ask)
                self._cv.notify_all()       # whoever stood behind it may be first now

    # -- asking ----------------------------------------------------------------------------------

    def take(self, what: str, *, first: bool = False, wait_s: float | None = None) -> Turn:
        """The turn for ``what``, waited for in line; a ``Turn`` that is not ``held`` when the
        wait ended another way. A holder that asks again has it already."""
        me = threading.current_thread()
        bound = (FIRST_WAIT_S if first else WAIT_S) if wait_s is None else wait_s
        with self._cv:
            if self._holder is me:
                self._depth += 1
                return Turn(what, True)
            got, waited, why = self._wait(self._join(what, first), bound)
            if not got:
                self._notes.append(f"{what}: {why}")
            return Turn(what, got, waited, why)

    def give(self, turn: Turn) -> None:
        """Give ``turn`` back. Nothing for one that was not held, or was lost at a pause."""
        if not turn.held:
            return
        with self._cv:
            if self._holder is not threading.current_thread():
                return
            self._depth -= 1
            if self._depth <= 0:
                self._holder, self._depth = None, 0
                self._cv.notify_all()

    @contextlib.contextmanager
    def turn(self, what: str, *, first: bool = False, wait_s: float | None = None):
        got = self.take(what, first=first, wait_s=wait_s)
        ident = threading.get_ident()
        outer = ident not in self._cpu_at           # a turn inside a turn is part of the same job
        if outer:
            self._cpu_at[ident] = [what, time.thread_time()]
        try:
            yield got
        finally:
            if outer:
                self._used()
                self._cpu_at.pop(ident, None)
            self.give(got)

    def _used(self) -> None:
        """Count this thread's CPU time up to now for the job it is at, if it is at one."""
        at = self._cpu_at.get(threading.get_ident())
        if at is None:
            return
        now = time.thread_time()
        with self._cv:
            self._cpu[at[0]] = self._cpu.get(at[0], 0.0) + now - at[1]
        at[1] = now

    def _again(self, what: str, depth: int) -> float:
        """Under the condition, the turn just let go: back in line for it, at the end."""
        got, waited, why = self._wait(self._join(what, False), WAIT_S)
        if got:
            self._depth = depth
        else:
            self._notes.append(f"{what}: {why}")
        return waited

    def pause(self) -> float:
        """Between two parts of a job: when somebody waits, the turn is handed on and waited for
        again, at the end of the line: at once when a read for an order waits, else once the
        job has had the turn for SLICE_S. The seconds that took; 0 with nobody waiting, inside
        the slice, and for a thread that has no turn. A look being answered is waited for
        first, by a thread that has no turn as well (``urgent``), and those seconds count."""
        self._used()
        with self._cv:
            stood = self._for_looks()
            if self._holder is not threading.current_thread():
                return stood
            self._clear_dead()
            now = self._clock()
            if not self._line:
                self._since = now                   # at work, and nobody is kept waiting
                return stood
            if not self._line[0].first and now - self._took - stood < SLICE_S:
                return stood                        # its slice is not over: the others wait for that
            what, depth = self._what, self._depth
            self._holder, self._depth = None, 0
            self.count["handed"] += 1
            self._cv.notify_all()
            return stood + self._again(what, depth)

    @contextlib.contextmanager
    def away(self):
        """Around a wait for something that does not compute here (another process's answer):
        the turn is handed on for its length and taken again after it."""
        with self._cv:
            mine = self._holder is threading.current_thread()
            if mine:
                what, depth = self._what, self._depth
                self._holder, self._depth = None, 0
                self._cv.notify_all()
        try:
            yield
        finally:
            if mine:
                with self._cv:
                    self._again(what, depth)

    @contextlib.contextmanager
    def urgent(self, whose: str = ""):
        """Around the answer to a look the model made (#1572): until it is given, and for
        ``URGENT_S`` at the most, no other thread is given the turn and a job that pauses
        stands still, so the look computes alone. ``whose``: '' for the model's own look,
        ``FOR_A_TURN`` for one made for a turn (#1624), which is only what ``stood`` counts by.
        """
        ident = threading.get_ident()
        with self._cv:
            mine = ident not in self._looks
            if mine:
                self._looks[ident] = self._clock()
                self._looks_of[ident] = whose
        try:
            yield
        finally:
            if mine:
                with self._cv:
                    self._looks.pop(ident, None)
                    self._looks_of.pop(ident, None)
                    self._cv.notify_all()

    # -- what the log is told --------------------------------------------------------------------

    def holder(self) -> str:
        """What has the turn now; '' when nothing has."""
        with self._cv:
            return self._what if self._holder is not None else ""

    def notes(self) -> list[str]:
        """The waits that ended another way since the last call, oldest first."""
        with self._cv:
            out = list(self._notes)
            self._notes.clear()
        return out

    def stats(self) -> dict:
        """The counts since the last call, which start again; and with them ``stood``, how
        long jobs stood still for looks since the process began (#1630), which does not."""
        with self._cv:
            out, self.count = self.count, self._zero()
            out["stood"] = {**self.stood, "of": dict(self.stood["of"])}
        return out

    def cpu(self) -> dict:
        """Since the last call: ``wall`` and ``process`` (CPU) seconds, and ``jobs``, the CPU
        seconds of each heavy job up to its last pause or its end, with the turn or without."""
        now, used = self._clock(), time.process_time()
        with self._cv:
            jobs, self._cpu = self._cpu, {}
            (since, before), self._cpu_from = self._cpu_from, (now, used)
        return {"wall": now - since, "process": used - before, "jobs": jobs}


#: The process's turns.
TURNS = Turns()


def turn(what: str, *, first: bool = False, wait_s: float | None = None):
    """``with heavy.turn(what):`` around heavy work. ``first``: a read made for an order."""
    if not enabled():
        return contextlib.nullcontext(_OFF)
    return TURNS.turn(what, first=first, wait_s=wait_s)


def pause() -> float:
    """Between two parts of a heavy job (``Turns.pause``)."""
    return TURNS.pause() if enabled() else 0.0


def away():
    """Around a wait that computes nothing here (``Turns.away``)."""
    return TURNS.away() if enabled() else contextlib.nullcontext()


def urgent(whose: str = ""):
    """Around the answer to a look (``Turns.urgent``)."""
    return TURNS.urgent(whose) if enabled() else contextlib.nullcontext()


def locked(lock):
    """``with heavy.locked(lock):`` takes ``lock`` the way a heavy job must (#1572): at once
    when it is free, else with the turn handed on for the wait (``away``), so the lock's
    holder can have the turn it may be waiting for."""
    return _Locked(lock)


class _Locked:
    __slots__ = ("lock",)

    def __init__(self, lock):
        self.lock = lock

    def __enter__(self):
        if not self.lock.acquire(blocking=False):
            with away():
                self.lock.acquire()
        return self.lock

    def __exit__(self, *exc) -> None:
        self.lock.release()


def stats_line(stats: dict | None = None) -> str:
    """One line for the log from ``Turns.stats``; '' when no turn was taken."""
    got = TURNS.stats() if stats is None else stats
    if not got.get("taken") and not got.get("ahead") and not got.get("stuck"):
        return ""
    return (f"heavy turns since the last line: {got['taken']} taken, {got['waited']} of them "
            f"waited {got['waited_s']:.1f} s in all (longest {got['longest_s']:.1f} s), "
            f"{got['handed']} handed on between parts, {got['ahead'] + got['stuck']} jobs went "
            f"ahead without one, {got['dead']} ended threads passed over"
            + stood_words(got.get("stood")))


def stood_words(stood: dict | None) -> str:
    """The end of the turns line (#1630): how long jobs stood still for looks since the process
    began (``Turns.stood``), and how much of that for the looks made for a turn. Said with
    nothing to count as well, so a log without these words is one that cannot say."""
    if not isinstance(stood, dict):
        return ""
    turn = (stood.get("of") or {}).get(FOR_A_TURN, 0.0)
    return (f"; jobs stood still for looks {stood.get('times', 0)} times, "
            f"{stood.get('s', 0.0):.1f} s since the start ({turn:.1f} s of them for a turn's looks)")


def cpu_line(cpu: dict | None = None, most: int = 6) -> str:
    """One line for the log from ``Turns.cpu``: how busy this process was and which jobs used the
    time (#1603). One process computes on one core at the most, so a figure near 100% means that
    its jobs wait for each other, and the rest names what takes no turn (chat, log, orders)."""
    got = TURNS.cpu() if cpu is None else cpu
    if got["wall"] <= 0:
        return ""
    jobs = sorted(got["jobs"].items(), key=lambda row: -row[1])
    rest = max(0.0, got["process"] - sum(got["jobs"].values()))
    parts = [f"{what} {s:.1f} s" for what, s in jobs[:most] if s >= 0.05]
    others = sum(s for _, s in jobs[most:])
    if others >= 0.05:
        parts.append(f"{len(jobs) - most} other jobs {others:.1f} s")
    return (f"CPU since the last line: {got['process']:.1f} s in {got['wall']:.1f} s "
            f"({100 * got['process'] / got['wall']:.0f}% of a core): "
            + ", ".join([*parts, f"without a turn {rest:.1f} s"]))
