"""#1173 (b): the save worker child runs below normal priority; the responder does not.

Four responders' save workers parsed each autosave beside the running game and took the cores
it wanted (V1-B). The child is started below normal priority on Windows. The responder keeps
its own: it answers the chat. A PC with every core busy gives a process below normal next to
nothing, so an answer that has not come after ``PATIENCE_S`` puts the child back to normal
until it has answered.

The priority itself is Windows' (the first tests, which read it back from the OS); what
decides when it is lifted and put back runs everywhere, with the call to the OS stood in for.
"""

from __future__ import annotations

import os
import subprocess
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


@pytest.fixture(autouse=True)
def as_shipped(monkeypatch):
    monkeypatch.delenv(PRIORITY_ENV, raising=False)


def flags_of_a_start(monkeypatch) -> dict:
    seen: dict = {}

    class Stop(Exception):
        pass

    def popen(argv, **kwargs):
        seen.update(kwargs)
        raise Stop

    with monkeypatch.context() as patched:
        patched.setattr(subprocess, "Popen", popen)
        with pytest.raises(Stop):
            save_worker._spawn()
    return seen


def test_1173_the_module_has_windows_own_numbers_and_the_switch_by_its_name():
    assert save_worker.BELOW_NORMAL_PRIORITY_CLASS == BELOW
    assert save_worker.NORMAL_PRIORITY_CLASS == NORMAL
    assert save_worker.PRIORITY_ENV == PRIORITY_ENV
    assert 0 < save_worker.PATIENCE_S <= 10.0            # short: a save's parses are seconds


# --- the priority, as Windows has it -----------------------------------------------------------------


@pytest.mark.skipif(os.name != "nt", reason="a priority class is a Windows matter")
def test_1173_the_child_is_started_below_normal_priority_unless_told_otherwise(monkeypatch):
    flags = flags_of_a_start(monkeypatch)["creationflags"]
    assert flags & BELOW and flags & save_worker.CREATE_NO_WINDOW
    assert save_worker._low_priority() is True

    monkeypatch.setenv(save_worker.PRIORITY_ENV, "normal")
    flags = flags_of_a_start(monkeypatch)["creationflags"]
    assert not flags & BELOW and flags & save_worker.CREATE_NO_WINDOW
    assert save_worker._low_priority() is False

    monkeypatch.setenv(save_worker.PRIORITY_ENV, " Normal ")
    assert not flags_of_a_start(monkeypatch)["creationflags"] & BELOW


@pytest.mark.skipif(os.name != "nt", reason="a priority class is a Windows matter")
def test_1173_a_real_child_runs_below_normal_and_this_process_keeps_its_priority(game, worker):
    mine = priority_of(os.getpid())

    assert worker.public(game["save"]) is not None

    stats = worker.stats()
    assert stats["low"] is True and stats["hurried"] == 0
    assert priority_of(stats["pid"]) == BELOW
    assert priority_of(os.getpid()) == mine              # the responder's own is not touched
    assert worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",)) is not None
    assert priority_of(stats["pid"]) == BELOW and priority_of(os.getpid()) == mine


@pytest.mark.skipif(os.name != "nt", reason="a priority class is a Windows matter")
def test_1173_a_child_left_at_normal_runs_at_this_process_priority(game, worker, monkeypatch):
    monkeypatch.setenv(save_worker.PRIORITY_ENV, "normal")
    mine = priority_of(os.getpid())

    assert worker.public(game["save"]) is not None

    stats = worker.stats()
    assert stats["low"] is False
    assert priority_of(stats["pid"]) == mine


@pytest.mark.skipif(os.name != "nt", reason="a priority class is a Windows matter")
def test_1173_a_starved_answer_runs_at_normal_priority_and_goes_back_below_after(
        game, worker, monkeypatch):
    assert worker.public(game["save"]) is not None       # the child is there, below normal
    pid = worker.stats()["pid"]
    assert priority_of(pid) == BELOW
    during: list[int] = []
    real = save_worker._recv

    def late(stream):
        time.sleep(1.0)                                  # as if the child got no CPU for a while
        during.append(priority_of(pid))
        return real(stream)

    monkeypatch.setattr(save_worker, "PATIENCE_S", 0.2)
    monkeypatch.setattr(save_worker, "_recv", late)

    assert worker.public(game["save"]) is not None

    assert during == [NORMAL]                            # lifted while the answer was awaited
    assert priority_of(pid) == BELOW                     # and put back once it was there
    assert worker.stats()["hurried"] == 1 and worker.stats()["pid"] == pid


def test_1173_off_windows_the_child_is_started_as_it_always_was(monkeypatch):
    if os.name == "nt":
        pytest.skip("Windows starts it below normal")
    assert "creationflags" not in flags_of_a_start(monkeypatch)
    assert save_worker._low_priority() is False
    assert save_worker._set_priority(object(), BELOW) is False        # never tried


# --- when it is lifted and put back (everywhere) -----------------------------------------------------


@pytest.fixture
def calls(monkeypatch):
    """A child that counts as below normal, with the OS call stood in for."""
    made: list[tuple[int, int]] = []

    def set_priority(proc, priority):
        made.append((proc.pid, priority))
        return True

    monkeypatch.setattr(save_worker, "_low_priority", lambda: True)
    monkeypatch.setattr(save_worker, "_set_priority", set_priority)
    return made


def slow_answers(monkeypatch, seconds: float) -> None:
    real = save_worker._recv

    def late(stream):
        time.sleep(seconds)
        return real(stream)

    monkeypatch.setattr(save_worker, "_recv", late)


def test_1173_an_answer_in_time_leaves_the_priority_alone(game, worker, calls):
    assert worker.public(game["save"]) is not None
    assert worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",)) is not None

    assert calls == []
    stats = worker.stats()
    assert stats["low"] is True and stats["hurried"] == 0


def test_1173_an_answer_that_takes_too_long_lifts_the_child_and_puts_it_back(
        game, worker, calls, monkeypatch):
    here = worker.public(game["save"])
    assert here is not None and calls == []
    pid = worker.stats()["pid"]
    monkeypatch.setattr(save_worker, "PATIENCE_S", 0.2)
    slow_answers(monkeypatch, 0.8)
    before = set(threading.enumerate())

    again = worker.public(game["save"])

    assert again is not None and again.date == here.date         # the answer is the answer
    assert calls == [(pid, NORMAL), (pid, BELOW)]
    assert worker.stats()["hurried"] == 1
    assert worker.stats()["fallback"] == 0 and worker.stats()["pid"] == pid

    def timers() -> list:
        return [t for t in threading.enumerate() if t not in before and t.is_alive()
                and isinstance(t, threading.Timer)]

    end = time.monotonic() + 10                                  # (a cancelled timer ends in a moment)
    while timers() and time.monotonic() < end:
        time.sleep(0.02)
    assert not timers()                                          # no timer runs on


def test_1173_patience_is_at_most_half_of_what_an_answer_may_take(game, worker, calls, monkeypatch):
    assert worker.public(game["save"]) is not None
    pid = worker.stats()["pid"]
    monkeypatch.setenv(save_worker.TIMEOUT_ENV, "3.0")           # PATIENCE_S is still 10 s
    slow_answers(monkeypatch, 2.0)

    assert worker.public(game["save"]) is not None

    assert calls == [(pid, NORMAL), (pid, BELOW)]                # lifted after a second and a half


def test_1173_a_child_that_is_given_up_is_not_put_back(game, worker, calls, monkeypatch):
    import sys

    monkeypatch.setattr(save_worker, "_argv",
                        lambda: [sys.executable, "-c", "import time; time.sleep(120)"])
    monkeypatch.setenv(save_worker.TIMEOUT_ENV, "0.6")

    assert worker.public(game["save"]) is None           # no answer: the read is the caller's

    assert "no answer in 0.6 s" in worker.stats()["error"]
    assert calls and calls[0][1] == NORMAL               # lifted first, then given up and ended
    assert worker.stats()["pid"] is None and worker.stats()["hurried"] == 1


def test_1173_a_child_at_normal_priority_is_never_touched(game, worker, monkeypatch):
    made: list = []
    monkeypatch.setattr(save_worker, "_low_priority", lambda: False)
    monkeypatch.setattr(save_worker, "_set_priority", lambda proc, priority: made.append(priority) or True)
    monkeypatch.setattr(save_worker, "PATIENCE_S", 0.1)
    assert worker.public(game["save"]) is not None
    slow_answers(monkeypatch, 0.5)

    assert worker.public(game["save"]) is not None

    assert made == [] and worker.stats()["low"] is False and worker.stats()["hurried"] == 0


def test_1173_a_priority_that_cannot_be_set_changes_nothing_else(game, worker, monkeypatch):
    monkeypatch.setattr(save_worker, "_low_priority", lambda: True)
    monkeypatch.setattr(save_worker, "_set_priority", lambda proc, priority: False)
    monkeypatch.setattr(save_worker, "PATIENCE_S", 0.1)
    assert worker.public(game["save"]) is not None
    slow_answers(monkeypatch, 0.5)

    assert worker.public(game["save"]) is not None       # the answer comes all the same

    assert worker.stats()["hurried"] == 0 and worker.stats()["fallback"] == 0
