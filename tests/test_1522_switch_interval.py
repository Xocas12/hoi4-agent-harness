"""#1522: the thread switch interval of a responder's process.

In the war run's repeat each responder burnt 3 to 4.5 cores in one Python process and the game
got one core instead of two. ``clock.quick_threads`` had set 0.5 ms for the life of the process
(#481, #567), and on Windows the interpreter waits for its lock in whole milliseconds: under
1 ms the wait is 0, so every waiting thread spins. The rule now: 1 ms for the process, with
Windows' 1 ms timer asked for, and 0.5 ms only while a hold is being placed or lifted, for
half a second at the most: the same calls also wait for a late ack (10 s) and try a refused
release again (39 s in that run), and the spin must not be back for those seconds.

The game is ``FakeGame`` of test_481_clock_hold (the DLL's side of the command channel)."""

from __future__ import annotations

import sys
import threading
import time

import pytest

from hoi4_harness import clock
from test_481_clock_hold import FakeGame, Timer, _baked_args, hold

#: The longest one block keeps the short interval, as the module has it (read at import).
REAL_MAX_S = getattr(clock, "PLACING_MAX_S", None)


@pytest.fixture(autouse=True)
def _interval_back(monkeypatch):
    was = sys.getswitchinterval()
    monkeypatch.setattr(clock, "_timer_asked", False, raising=False)    # no test asks this process's timer
    # a block here is as long as the test takes: none is counted out by a slow runner
    monkeypatch.setattr(clock, "PLACING_MAX_S", 600.0, raising=False)
    yield
    sys.setswitchinterval(was)


def _until(cond, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return bool(cond())


def _back() -> bool:
    return sys.getswitchinterval() == pytest.approx(clock.SWITCH_S)


def _watched(game: FakeGame) -> list[float]:
    """The switch interval in force each time a command reaches the game."""
    seen: list[float] = []
    send = game.send

    def sending(message: bytes) -> None:
        seen.append(sys.getswitchinterval())
        send(message)

    game.send = sending
    return seen


def test_1522_a_responder_runs_at_one_millisecond_and_never_below_a_whole_one():
    sys.setswitchinterval(0.005)
    assert clock.quick_threads() == pytest.approx(0.001)
    # under 1 ms Windows waits 0 ms for the interpreter lock: every waiting thread spins
    assert clock.SWITCH_S >= 0.001
    sys.setswitchinterval(0.0001)
    assert clock.quick_threads() == pytest.approx(0.0001)          # never lengthened


def test_1522_the_fine_timer_is_asked_for_once_on_windows_and_never_elsewhere(monkeypatch):
    import ctypes

    calls: list = []

    class Winmm:
        answer = 0

        def timeBeginPeriod(self, ms):                   # noqa: N802 - the Windows name
            calls.append(ms)
            return self.answer

    def win_dll(name):
        calls.append(name)
        return Winmm()

    monkeypatch.setattr(ctypes, "WinDLL", win_dll, raising=False)
    monkeypatch.setattr(clock, "_timer_asked", None)
    monkeypatch.setattr(sys, "platform", "linux")
    assert clock.fine_timer() is False
    clock.quick_threads()
    assert calls == []                                    # nothing to ask outside Windows
    monkeypatch.setattr(clock, "_timer_asked", None)
    monkeypatch.setattr(sys, "platform", "win32")
    assert clock.fine_timer() is True and calls == ["winmm", 1]
    clock.quick_threads()
    clock.quick_threads()
    assert calls == ["winmm", 1]                          # once a process
    monkeypatch.setattr(clock, "_timer_asked", None)
    monkeypatch.setattr(Winmm, "answer", 97)              # TIMERR_NOCANDO
    assert clock.fine_timer() is False

    def no_dll(name):
        raise OSError("no winmm here")

    monkeypatch.setattr(clock, "_timer_asked", None)
    monkeypatch.setattr(ctypes, "WinDLL", no_dll, raising=False)
    assert clock.fine_timer() is False                    # the interval is set all the same
    sys.setswitchinterval(0.005)
    assert clock.quick_threads() == pytest.approx(clock.SWITCH_S)


def test_1522_the_interval_is_short_only_while_a_hold_is_placed_or_lifted(tmp_path):
    sys.setswitchinterval(clock.SWITCH_S)
    game = FakeGame(paused=False, speed=4)
    seen = _watched(game)
    h = hold(game, tmp_path)
    assert h.begin("a decision") is True and game.paused
    assert seen and all(x == pytest.approx(clock.PLACING_S) for x in seen)
    assert sys.getswitchinterval() == pytest.approx(clock.SWITCH_S)     # the hold stands: back
    del seen[:]
    h.end()
    assert not game.paused
    assert seen and all(x == pytest.approx(clock.PLACING_S) for x in seen)
    assert sys.getswitchinterval() == pytest.approx(clock.SWITCH_S)


def test_1522_a_process_that_never_set_the_interval_gets_its_own_back(tmp_path):
    sys.setswitchinterval(0.005)
    game = FakeGame(paused=False, speed=4)
    seen = _watched(game)
    h = hold(game, tmp_path)
    assert h.begin("a decision") is True
    h.end()
    assert seen and all(x == pytest.approx(clock.PLACING_S) for x in seen)
    assert sys.getswitchinterval() == pytest.approx(0.005)
    sys.setswitchinterval(0.0002)                       # shorter already: left alone
    assert h.begin("another") is True
    h.end()
    assert sys.getswitchinterval() == pytest.approx(0.0002)


def test_1522_two_holds_placed_at_once_both_get_it_and_the_last_one_out_puts_it_back():
    sys.setswitchinterval(clock.SWITCH_S)
    inside, leave, out = threading.Event(), threading.Event(), threading.Event()

    def other():
        with clock.placing():
            inside.set()
            leave.wait(10)
        out.set()

    thread = threading.Thread(target=other, daemon=True)
    thread.start()
    assert inside.wait(10)
    with clock.placing():
        with clock.placing():                           # a begin that calls another placed step
            assert sys.getswitchinterval() == pytest.approx(clock.PLACING_S)
        assert sys.getswitchinterval() == pytest.approx(clock.PLACING_S)
    assert sys.getswitchinterval() == pytest.approx(clock.PLACING_S)    # the other is still inside
    leave.set()
    assert out.wait(10)
    thread.join(10)
    assert sys.getswitchinterval() == pytest.approx(clock.SWITCH_S)


def test_1522_the_interval_is_back_when_a_hold_is_refused_raises_is_abandoned_or_expires(tmp_path):
    sys.setswitchinterval(clock.SWITCH_S)
    game = FakeGame(paused=False, speed=4)
    h = hold(game, tmp_path)
    game.matched = False                                # refused: the DLL is not ready
    assert h.begin("x") is False
    assert sys.getswitchinterval() == pytest.approx(clock.SWITCH_S)
    game.matched = True

    def boom():
        assert sys.getswitchinterval() == pytest.approx(clock.PLACING_S)
        raise RuntimeError("a bug inside begin")

    h._others = boom
    with pytest.raises(RuntimeError):
        h.begin("x")
    assert sys.getswitchinterval() == pytest.approx(clock.SWITCH_S)
    del h._others
    assert h.begin("x") is True and game.paused
    h.abandon()                                         # a person took the clock: no command
    assert not h.holding and sys.getswitchinterval() == pytest.approx(clock.SWITCH_S)

    # a hold nobody ends: its own watchdog lets the clock go, and the interval is back after it
    late = FakeGame(paused=False, speed=4)
    Timer.made.clear()
    stuck = hold(late, tmp_path / "late")
    assert stuck.begin("the model never came back") is True and late.paused
    seen = _watched(late)
    Timer.made[-1].fn()
    assert not stuck.holding and not late.paused
    assert seen and all(x == pytest.approx(clock.PLACING_S) for x in seen)
    assert sys.getswitchinterval() == pytest.approx(clock.SWITCH_S)


def test_1522_a_block_keeps_the_short_interval_for_half_a_second_at_the_most(monkeypatch):
    assert REAL_MAX_S == 0.5
    monkeypatch.setattr(clock, "PLACING_MAX_S", 0.05, raising=False)
    sys.setswitchinterval(clock.SWITCH_S)
    with clock.placing():
        assert sys.getswitchinterval() == pytest.approx(clock.PLACING_S)
        assert _until(_back, 3.0), "still at the short interval, inside a block that waits"
        with clock.placing():                           # a block that begins now has its own time
            assert sys.getswitchinterval() == pytest.approx(clock.PLACING_S)
        assert _back()
    assert _back()                                      # its end does not count it out twice
    with clock.placing():                               # and the count is whole for the next one
        assert sys.getswitchinterval() == pytest.approx(clock.PLACING_S)
    assert _back()


def test_1522_a_hold_that_waits_inside_begin_does_not_keep_the_short_interval(tmp_path, monkeypatch):
    """begin waits up to 10 s for a late ack and end tries a refused release again. Here begin
    is held up where it reads the other holds, for as long as the interval stays short."""
    monkeypatch.setattr(clock, "PLACING_MAX_S", 0.05, raising=False)
    sys.setswitchinterval(clock.SWITCH_S)
    game = FakeGame(paused=False, speed=4)
    h = hold(game, tmp_path)
    real, seen = h._others, []

    def waits():
        seen.append(sys.getswitchinterval())
        seen.append(_until(_back, 3.0))
        return real()

    h._others = waits
    assert h.begin("a decision") is True and game.paused
    assert seen[0] == pytest.approx(clock.PLACING_S) and seen[1] is True, seen[:2]
    assert _back()
    del h._others
    h.end()
    assert not game.paused and _back()


def test_1522_two_blocks_one_over_its_time_the_other_not_stay_short_until_the_second_is_out(
        monkeypatch):
    sys.setswitchinterval(clock.SWITCH_S)
    inside, leave, out = threading.Event(), threading.Event(), threading.Event()

    def other():
        with clock.placing():                           # this one has all the time it wants
            inside.set()
            leave.wait(10)
        out.set()

    thread = threading.Thread(target=other, daemon=True)
    thread.start()
    assert inside.wait(10)
    monkeypatch.setattr(clock, "PLACING_MAX_S", 0.05, raising=False)
    with clock.placing() as block:
        del block
        time.sleep(0.3)                                 # this one is counted out meanwhile
        assert sys.getswitchinterval() == pytest.approx(clock.PLACING_S)   # the other is inside
    assert sys.getswitchinterval() == pytest.approx(clock.PLACING_S)
    leave.set()
    assert out.wait(10)
    thread.join(10)
    assert _back()


def test_1522_every_responder_sets_the_interval_whoever_owns_the_clock(tmp_path, monkeypatch):
    from hoi4_harness import cli

    called: list[int] = []
    monkeypatch.setattr(clock, "quick_threads", lambda: called.append(1))
    monkeypatch.setattr(clock, "threads_line", lambda: "threads: said")
    said: list[str] = []
    kinds = ((dict(clock_hold="pause"), None), (dict(clock_hold="slow"), None),
             (dict(clock_hold="urgent"), None), (dict(clock_hold="off"), None),
             (dict(clock_hold="pause"), "HAI"))
    for n, (kw, person) in enumerate(kinds, 1):
        cli._clock_setup(_baked_args(tmp_path, **kw), "GER", person, tmp_path, tmp_path, said.append)
        assert len(called) == n, kw
    args = _baked_args(tmp_path, clock_hold="pause")
    args.command_dll = None                             # no command DLL at all
    cli._clock_setup(args, "GER", None, tmp_path, tmp_path, said.append)
    assert len(called) == len(kinds) + 1 and said.count("threads: said") == len(called)


def test_1522_the_log_says_what_a_one_millisecond_wait_takes_here(monkeypatch):
    sys.setswitchinterval(0.001)
    monkeypatch.setattr(clock, "timed_wait_ms", lambda rounds=5: 1.62)
    assert clock.threads_line() == "threads: switch interval 1 ms; a 1 ms wait takes 1.6 ms here"
    monkeypatch.setattr(clock, "timed_wait_ms", lambda rounds=5: 15.63)
    line = clock.threads_line()
    assert "a 1 ms wait takes 15.6 ms here (the 1 ms timer is not in force" in line
    monkeypatch.undo()
    assert 0.9 <= clock.timed_wait_ms(3) < 200          # a real wait: never shorter than asked
