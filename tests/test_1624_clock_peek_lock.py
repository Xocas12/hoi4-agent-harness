"""#1624: a look and the clock-hold folder's lock.

A look somebody waits for asks the clock whether the game stands under a deciding hold, to let it
run for the look (#545). It asked under the hold folder's lock, and waited for that lock the
lock's own ten seconds: all the time a turn's looks have. In the live run U1599A one look waited
those ten seconds, with no country deciding, and was then answered in 1.1 s without the peek.

* With no country deciding the look takes no folder lock at all.
* With one deciding it waits for the lock three seconds at the most, and says what stopped it.
* Behind another look of its own country that is at the clock it waits no longer either.
* ``keep``, which a look calls every tenth of a second while it waits, half a second.

Nothing here measures how long anything took: the tests read the bound the lock was asked with.
"""

from __future__ import annotations

import os
import threading
import time

from hoi4_harness import clock
from hoi4_harness.clock import Clock, ClockPeek
from test_481_clock_hold import FakeGame as ClockGame
from test_481_clock_hold import Timer, channel
from test_545_sight_during_hold import held_game


def running(tmp_path):
    """A peek on a game that runs: no country is deciding."""
    dll = ClockGame(speed=4)
    game = Clock(channel(dll), clock.HARNESS, sleep=lambda sec: None)
    return ClockPeek(game, "ger-peek", tmp_path / "clock", timer=Timer), dll


def never(self, wait_s=None):
    raise clock.ClockRefused("the test: the folder's lock was asked for")


def bounded(waits):
    """``_locked`` as it is, noting the bound it was asked with; none is a failure."""
    plain = ClockPeek._locked

    def locked(self, wait_s=None):
        assert wait_s is not None, "the look asked for the folder's lock without a bound of its own"
        waits.append(wait_s)
        return plain(self, wait_s)

    return locked


def at_the_clock(peek):
    """Another thread of the process has the peek's own lock until ``leave`` is set."""
    there, leave = threading.Event(), threading.Event()

    def other() -> None:
        with peek._lock:
            there.set()
            leave.wait(20)

    thread = threading.Thread(target=other, daemon=True)
    thread.start()
    assert there.wait(5)
    return leave, thread


def test_1624_the_waits_are_three_seconds_and_half_a_second():
    assert clock.PEEK_LOCK_WAIT_S == 3.0 and clock.KEEP_LOCK_WAIT_S == 0.5
    assert clock.PEEK_LOCK_WAIT_S < clock.cmdchannel.FileLock(os.devnull).wait_s


def test_1624_a_look_takes_no_folder_lock_when_no_country_is_deciding(tmp_path, monkeypatch):
    peek, dll = running(tmp_path)
    monkeypatch.setattr(ClockPeek, "_locked", never)
    assert peek.open("look 206") is False
    assert peek.refused == "", "nothing to run the game for is not a refusal"
    assert dll.posts() == [] and not peek.is_open()


def test_1624_a_hold_that_is_not_deciding_is_no_reason_for_the_lock_either(tmp_path, monkeypatch):
    peek, dll = running(tmp_path)
    folder = tmp_path / "clock"
    folder.mkdir(parents=True, exist_ok=True)
    clock._write_whole(folder / "fra-plan.hold", {"pid": os.getpid(), "t": time.time(),
                                                  "phase": "apply", "name": "fra-plan", "max_s": 90})
    monkeypatch.setattr(ClockPeek, "_locked", never)
    assert peek.open("look 206") is False and peek.refused == ""
    assert dll.posts() == []


def test_1624_with_a_country_deciding_the_look_waits_for_the_folder_lock_three_seconds_at_most(
        tmp_path, monkeypatch):
    w = held_game(tmp_path)
    peek, waits = w.sight.peek, []
    monkeypatch.setattr(clock, "PEEK_LOCK_WAIT_S", 0.3)
    with monkeypatch.context() as patch:
        patch.setattr(ClockPeek, "_locked", bounded(waits))
        with clock._DirLock(tmp_path / "clock" / "lock"):        # a hold of another process begins
            assert peek.open("look 206") is False
        assert len(waits) == 1 and 0.1 <= waits[0] <= 0.301
        assert peek.refused.startswith("the clock could not be run for the look (the clock-hold lock")
        assert w.g.paused and not peek.is_open(), "the game stands as the hold left it"
        assert peek.open("look 206") is True, "with the lock free the same look is given the clock"
        assert len(waits) == 2 and waits[1] <= 0.301
    peek.shut()
    assert w.g.paused


def test_1624_the_look_is_told_what_stopped_it(tmp_path, monkeypatch):
    w = held_game(tmp_path)
    monkeypatch.setattr(clock, "PEEK_LOCK_WAIT_S", 0.2)
    with clock._DirLock(tmp_path / "clock" / "lock"):
        out = w.sight.look("Minsk", peek=True)
    assert out["live"] is False
    assert "game paused" in out["why"] and "the clock-hold lock" in out["why"]
    assert out["as_of"].startswith("nothing"), "no save was given, so the answer is nothing, said so"


def test_1624_a_look_does_not_wait_longer_behind_another_look_at_the_clock(tmp_path, monkeypatch):
    w = held_game(tmp_path)
    peek, got = w.sight.peek, []
    monkeypatch.setattr(clock, "PEEK_LOCK_WAIT_S", 0.2)
    leave, other = at_the_clock(peek)
    opener = threading.Thread(target=lambda: got.append(peek.open("look 206")), daemon=True)
    opener.start()
    opener.join(5.0)
    gave_up, refused = not opener.is_alive(), peek.refused
    leave.set()
    other.join(5)
    opener.join(5)
    assert gave_up, "the look still waited for the other look at the clock"
    assert got == [False]
    assert refused.startswith("the clock was busy with another look of this country for ")
    assert w.g.paused and not peek.is_open()


def test_1624_keep_waits_half_a_second_at_most_for_the_folder_lock(tmp_path, monkeypatch):
    w = held_game(tmp_path)
    peek, waits = w.sight.peek, []
    assert peek.open("look 206") is True
    monkeypatch.setattr(clock, "KEEP_LOCK_WAIT_S", 0.2)
    with monkeypatch.context() as patch:
        patch.setattr(ClockPeek, "_locked", bounded(waits))
        with clock._DirLock(tmp_path / "clock" / "lock"):
            peek.keep()                                          # gives up, and says nothing
        assert waits == [0.2]
        peek.keep()
        assert waits == [0.2, 0.2]
    peek.shut()
    assert w.g.paused


def test_1624_keep_does_not_wait_behind_another_thread_at_the_clock(tmp_path, monkeypatch):
    w = held_game(tmp_path)
    peek = w.sight.peek
    assert peek.open("look 206") is True
    monkeypatch.setattr(clock, "KEEP_LOCK_WAIT_S", 0.1)
    leave, other = at_the_clock(peek)
    keeper = threading.Thread(target=peek.keep, daemon=True)
    keeper.start()
    keeper.join(5.0)
    gave_up = not keeper.is_alive()
    leave.set()
    other.join(5)
    keeper.join(5)
    assert gave_up, "keep still waited for the other thread at the clock"
    peek.shut()
    assert w.g.paused


def test_1624_within_holds_a_lock_only_when_it_can_be_had():
    lock = threading.Lock()
    with clock._within(lock, 0.05) as mine:
        assert mine is True and lock.locked()
        with clock._within(lock, 0.05) as again:                 # a plain lock: not to be had twice
            assert again is False
        assert lock.locked(), "a lock that was not had was let go of"
    assert not lock.locked()
