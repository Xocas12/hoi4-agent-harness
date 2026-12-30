"""#1173 (b): the save worker's child can run below normal priority, when that is asked for.

The child runs at the responder's priority. ``HOI4_SAVE_WORKER_PRIORITY=below_normal`` starts
it below normal on Windows; the responder keeps its own: it answers the chat. A PC with every
core busy gives a process below normal next to nothing, so an answer that has not come after
``PATIENCE_S`` puts the child back to normal until it has answered.

Nothing here waits on the real clock, or on what the machine gives a process below normal.
The timers of an exchange are the test's (``Timers``): the test says how long an answer took,
and the timers that fall due in that time fire then. A child that only counts as below normal
is started at normal priority, and a real one below normal is lifted before anything waits
for it. The first run of these tests beside a full game is why: with every core busy the real
child got no CPU for the whole patience, and the counts of lifted answers were the machine's.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

import pytest

from hoi4_harness import save_worker
from test_930_save_worker import game as worker_game
from test_930_save_worker import own_globals as worker_globals
from test_930_save_worker import worker as worker_on

game = worker_game              # the fixtures, under their own names
own_globals = worker_globals    # autouse: each test's own save bytes, and its worker ended
worker = worker_on

#: Windows' own numbers for the two priority classes, and the switch as the docs name it: not
#: read from the module, which a test below holds to them.
BELOW, NORMAL = 0x00004000, 0x00000020
PRIORITY_ENV = "HOI4_SAVE_WORKER_PRIORITY"
ASKED = "below_normal"


def priority_of(pid: int) -> int:
    """The priority class Windows has for a process."""
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.GetPriorityClass.restype = wintypes.DWORD
    k.GetPriorityClass.argtypes = (wintypes.HANDLE,)
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = k.OpenProcess(0x1000, False, int(pid))      # PROCESS_QUERY_LIMITED_INFORMATION
    assert handle, ctypes.get_last_error()
    try:
        return int(k.GetPriorityClass(handle))
    finally:
        k.CloseHandle(handle)


class Timer:
    """One timer of an exchange, in the test's hands: it fires when the test's clock says so."""

    def __init__(self, seconds: float, call) -> None:
        self.seconds, self.call = seconds, call
        self.fired = self.cancelled = self.joined = False

    def cancel(self) -> None:
        self.cancelled = True

    def join(self, timeout: float | None = None) -> None:
        self.joined = True


class Timers:
    """The clock of the save worker's exchanges: every timer one sets is kept here, and
    ``elapse(seconds)`` fires, in their order, those of the exchange under way that fall due
    within that much time of its question."""

    def __init__(self) -> None:
        self.made: list[Timer] = []

    def after(self, seconds: float, call) -> Timer:
        self.made.append(Timer(seconds, call))
        return self.made[-1]

    def elapse(self, seconds: float) -> None:
        due = [t for t in self.made if not (t.fired or t.cancelled) and t.seconds <= seconds]
        for timer in sorted(due, key=lambda t: t.seconds):
            timer.fired = True
            timer.call()


@pytest.fixture(autouse=True)
def as_shipped(monkeypatch):
    monkeypatch.delenv(PRIORITY_ENV, raising=False)


@pytest.fixture
def timers(monkeypatch):
    clock = Timers()
    monkeypatch.setattr(save_worker, "_after", clock.after)
    return clock


def answers_after(monkeypatch, timers: Timers, seconds: float) -> None:
    """From here on an answer comes ``seconds`` after its question, by the test's clock."""
    real = save_worker._recv

    def late(stream):
        timers.elapse(seconds)
        return real(stream)

    monkeypatch.setattr(save_worker, "_recv", late)


def flags_of_a_start(monkeypatch, low: bool) -> dict:
    seen: dict = {}

    class Stop(Exception):
        pass

    def popen(argv, **kwargs):
        seen.update(kwargs)
        raise Stop

    with monkeypatch.context() as patched:
        patched.setattr(subprocess, "Popen", popen)
        with pytest.raises(Stop):
            save_worker._spawn(low)
    return seen


def test_1173_the_module_has_windows_own_numbers_and_the_switch_by_its_name():
    assert save_worker.BELOW_NORMAL_PRIORITY_CLASS == BELOW
    assert save_worker.NORMAL_PRIORITY_CLASS == NORMAL
    assert save_worker.PRIORITY_ENV == PRIORITY_ENV
    assert 0 < save_worker.PATIENCE_S <= 10.0            # short: a save's parses are seconds


# --- the switch ----------------------------------------------------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="a priority class is a Windows matter")
def test_1173_the_child_is_below_normal_only_when_that_is_asked_for(monkeypatch):
    assert save_worker._low_priority() is False          # as shipped: the responder's priority
    for word in ("normal", "", "  ", "low", "below", "idle", "high", "1", "on", "yes", "bellow_normal"):
        monkeypatch.setenv(PRIORITY_ENV, word)
        assert save_worker._low_priority() is False, word        # no word is guessed at
    for word in (ASKED, " Below_Normal ", "BELOW_NORMAL", "below-normal", "below normal", "belownormal"):
        monkeypatch.setenv(PRIORITY_ENV, word)
        assert save_worker._low_priority() is True, word

    flags = flags_of_a_start(monkeypatch, low=True)["creationflags"]
    assert flags & BELOW and flags & save_worker.CREATE_NO_WINDOW
    flags = flags_of_a_start(monkeypatch, low=False)["creationflags"]
    assert not flags & BELOW and flags & save_worker.CREATE_NO_WINDOW
    assert flags_of_a_start(monkeypatch, low=False) == flags_of_a_start(monkeypatch, low=False)


def test_1173_the_worker_starts_its_child_as_the_switch_says(game, worker, timers, monkeypatch):
    started: list[bool] = []

    def spawn(low=False):
        started.append(low)
        raise OSError("not in this test")

    monkeypatch.setattr(save_worker, "_spawn", spawn)
    assert worker.public(game["save"]) is None           # no child: the read is the caller's
    assert started and set(started) == {False}           # as shipped
    assert worker.stats()["low"] is False

    del started[:]
    save_worker.close()
    monkeypatch.setattr(save_worker, "_low_priority", lambda: True)
    assert worker.public(game["save"]) is None
    assert started and set(started) == {True}            # asked for: started below normal
    assert worker.stats()["low"] is True


def test_1173_off_windows_the_child_is_started_as_it_always_was(monkeypatch):
    if os.name == "nt":
        pytest.skip("Windows has priority classes")
    monkeypatch.setenv(PRIORITY_ENV, ASKED)
    assert save_worker._low_priority() is False          # asked for, and still not: Windows only
    assert "creationflags" not in flags_of_a_start(monkeypatch, low=True)
    assert "creationflags" not in flags_of_a_start(monkeypatch, low=False)
    assert save_worker._set_priority(object(), BELOW) is False        # never tried


# --- the priority, as Windows has it -----------------------------------------------------------------


def ended(*procs) -> None:
    for proc in procs:
        try:
            proc.kill()
            proc.wait(30)
        finally:
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                stream.close()


@pytest.mark.skipif(os.name != "nt", reason="a priority class is a Windows matter")
def test_1173_a_real_child_has_the_priority_it_is_started_with_and_this_process_keeps_its_own():
    """Read from Windows the moment the child exists: nothing here waits for it to do anything."""
    mine = priority_of(os.getpid())
    low, plain = save_worker._spawn(True), save_worker._spawn(False)
    try:
        assert priority_of(low.pid) == BELOW
        assert priority_of(plain.pid) == mine            # left alone: this process's own
        assert priority_of(os.getpid()) == mine          # the responder's own is not touched

        assert save_worker._set_priority(low, NORMAL) is True
        assert priority_of(low.pid) == NORMAL
        assert save_worker._set_priority(low, BELOW) is True
        assert priority_of(low.pid) == BELOW
        assert priority_of(plain.pid) == mine and priority_of(os.getpid()) == mine
    finally:
        ended(low, plain)


@pytest.mark.skipif(os.name != "nt", reason="a priority class is a Windows matter")
def test_1173_a_child_left_at_normal_runs_at_this_process_priority(game, worker, timers, monkeypatch):
    mine = priority_of(os.getpid())
    for word in (None, "normal"):
        if word is not None:
            monkeypatch.setenv(PRIORITY_ENV, word)
        save_worker.close()

        assert worker.public(game["save"]) is not None

        stats = worker.stats()
        assert stats["low"] is False and stats["hurried"] == 0
        assert priority_of(stats["pid"]) == mine
    assert not any(t.fired for t in timers.made)         # and no timer of its exchanges ran out


@pytest.mark.skipif(os.name != "nt", reason="a priority class is a Windows matter")
def test_1173_a_starved_answer_runs_at_normal_priority_and_goes_back_below_after(
        game, worker, timers, monkeypatch):
    """The real child, below normal, and Windows' own word on it. Every answer here is one that
    has not come after the patience, so the child is lifted before anything waits for it: what
    a PC with every core busy would give it below normal is never asked."""
    monkeypatch.setenv(PRIORITY_ENV, ASKED)
    mine = priority_of(os.getpid())
    procs: list = []
    seen: list[tuple[int, int]] = []
    real_spawn, real_recv = save_worker._spawn, save_worker._recv

    def spawn(low=False):
        procs.append(real_spawn(low))
        return procs[-1]

    def starved(stream):
        pid = procs[-1].pid
        before = priority_of(pid)                        # as it was started, or as it was put back
        timers.elapse(save_worker.PATIENCE_S)            # no answer for the whole patience
        seen.append((before, priority_of(pid)))
        return real_recv(stream)

    monkeypatch.setattr(save_worker, "_spawn", spawn)
    monkeypatch.setattr(save_worker, "_recv", starved)

    assert worker.public(game["save"]) is not None

    stats = worker.stats()
    pid = stats["pid"]
    assert len(procs) == 1 and pid == procs[0].pid and stats["low"] is True
    assert seen == [(BELOW, NORMAL)] * 2                 # its hello and the parse: started below
    assert stats["hurried"] == 2                         # normal, each lifted while awaited
    assert priority_of(pid) == BELOW                     # and put back once the answer was there
    assert priority_of(os.getpid()) == mine              # the responder's own is not touched

    assert worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",)) is not None

    assert seen[2:] and all(pair == (BELOW, NORMAL) for pair in seen[2:])
    assert worker.stats()["hurried"] == len(seen) and worker.stats()["pid"] == pid
    assert priority_of(pid) == BELOW and priority_of(os.getpid()) == mine


# --- when it is lifted and put back (everywhere) -----------------------------------------------------


class Calls(list):
    """The priority calls made, ``(pid, priority)``; ``started`` is what each child was started as."""

    def __init__(self) -> None:
        super().__init__()
        self.started: list[bool] = []


@pytest.fixture
def calls(monkeypatch):
    """A child that counts as below normal, with the call to the OS stood in for. The process
    itself is started at normal priority: what it gets done is then not the scheduler's to say."""
    made = Calls()
    real_spawn = save_worker._spawn

    def spawn(low=False):
        made.started.append(low)
        return real_spawn(False)

    def set_priority(proc, priority):
        made.append((proc.pid, priority))
        return True

    monkeypatch.setattr(save_worker, "_low_priority", lambda: True)
    monkeypatch.setattr(save_worker, "_spawn", spawn)
    monkeypatch.setattr(save_worker, "_set_priority", set_priority)
    return made


def test_1173_an_answer_in_time_leaves_the_priority_alone(game, worker, calls, timers):
    assert worker.public(game["save"]) is not None
    assert worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",)) is not None

    assert calls == [] and calls.started == [True]
    stats = worker.stats()
    assert stats["low"] is True and stats["hurried"] == 0
    # each exchange set its patience beside its timeout, and took both back when the answer came
    waits = [(t.seconds, t.cancelled, t.fired) for t in timers.made]
    assert len(waits) >= 6 and all(cancelled and not fired for _s, cancelled, fired in waits)
    assert {s for s, _c, _f in waits[-2:]} == {save_worker.TIMEOUT_S, save_worker.PATIENCE_S}


def test_1173_an_answer_that_takes_too_long_lifts_the_child_and_puts_it_back(
        game, worker, calls, timers, monkeypatch):
    here = worker.public(game["save"])
    assert here is not None and calls == []
    pid = worker.stats()["pid"]
    monkeypatch.setattr(save_worker, "PATIENCE_S", 0.2)
    answers_after(monkeypatch, timers, 0.8)

    again = worker.public(game["save"])

    assert again is not None and again.date == here.date         # the answer is the answer
    assert calls == [(pid, NORMAL), (pid, BELOW)]
    assert worker.stats()["hurried"] == 1
    assert worker.stats()["fallback"] == 0 and worker.stats()["pid"] == pid
    patience = timers.made[-1]
    assert patience.seconds == 0.2 and patience.fired
    assert patience.cancelled and patience.joined                # a lift under way is waited out
    assert all(t.cancelled for t in timers.made)                 # no timer is left to run on


def test_1173_the_timers_of_an_exchange_end_with_it(game, worker, calls):
    """The real ones: a timer the answer overtook is cancelled, and its thread ends."""
    before = set(threading.enumerate())

    assert worker.public(game["save"]) is not None
    assert worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",)) is not None

    def timers_left() -> list:
        return [t for t in threading.enumerate() if t not in before and t.is_alive()
                and isinstance(t, threading.Timer)]

    end = time.monotonic() + 60                                  # (a cancelled timer ends in a moment)
    while timers_left() and time.monotonic() < end:
        time.sleep(0.02)
    assert not timers_left()                                     # no timer runs on


def test_1173_patience_is_at_most_half_of_what_an_answer_may_take(game, worker, calls, timers,
                                                                  monkeypatch):
    assert worker.public(game["save"]) is not None
    pid = worker.stats()["pid"]
    monkeypatch.setenv(save_worker.TIMEOUT_ENV, "3.0")           # PATIENCE_S is still 10 s
    answers_after(monkeypatch, timers, 2.0)

    assert worker.public(game["save"]) is not None

    assert [t.seconds for t in timers.made[-2:]] == [3.0, 1.5]   # its timeout, and half of it
    assert calls == [(pid, NORMAL), (pid, BELOW)]                # lifted after a second and a half
    assert worker.stats()["hurried"] == 1 and worker.stats()["pid"] == pid


def test_1173_a_child_that_is_given_up_is_not_put_back(game, worker, calls, timers, monkeypatch):
    monkeypatch.setattr(save_worker, "_argv",
                        lambda: [sys.executable, "-c", "import time; time.sleep(120)"])
    monkeypatch.setenv(save_worker.TIMEOUT_ENV, "0.6")
    answers_after(monkeypatch, timers, 0.6)              # nothing comes: both timers run out

    assert worker.public(game["save"]) is None           # no answer: the read is the caller's

    assert "no answer in 0.6 s" in worker.stats()["error"]
    assert calls and calls[0][1] == NORMAL               # lifted first, then given up and ended
    assert worker.stats()["pid"] is None and worker.stats()["hurried"] == 1


def test_1173_a_child_at_normal_priority_is_never_touched(game, worker, timers, monkeypatch):
    made: list = []
    monkeypatch.setattr(save_worker, "_low_priority", lambda: False)
    monkeypatch.setattr(save_worker, "_set_priority", lambda proc, priority: made.append(priority) or True)
    monkeypatch.setattr(save_worker, "PATIENCE_S", 0.1)
    assert worker.public(game["save"]) is not None
    answers_after(monkeypatch, timers, 0.5)

    assert worker.public(game["save"]) is not None

    assert made == [] and worker.stats()["low"] is False and worker.stats()["hurried"] == 0
    assert not any(t.fired for t in timers.made)         # it has no patience to run out


def test_1173_a_priority_that_cannot_be_set_changes_nothing_else(game, worker, calls, timers, monkeypatch):
    monkeypatch.setattr(save_worker, "_set_priority", lambda proc, priority: False)
    monkeypatch.setattr(save_worker, "PATIENCE_S", 0.1)
    assert worker.public(game["save"]) is not None
    answers_after(monkeypatch, timers, 0.5)

    assert worker.public(game["save"]) is not None       # the answer comes all the same

    assert calls == []                                   # (the stand-in that counts was replaced)
    assert worker.stats()["hurried"] == 0 and worker.stats()["fallback"] == 0
