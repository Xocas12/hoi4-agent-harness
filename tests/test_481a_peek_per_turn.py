"""#481a: the live looks under one planning turn cannot run the game more than about 19 game
hours in all, however long the turn takes.

Rehearsal 10 S5: one GER turn of 408 s outlasted the peeks' 300 s window, got a second window's
budget, and its five peeks ran the game 27 game hours (the clause allows 24).
"""

from __future__ import annotations

from hoi4_harness import clock
from hoi4_harness.clock import Clock, ClockHold, ClockPeek
from test_481_clock_hold import FakeGame as ClockGame
from test_481_clock_hold import Timer, channel


def _setup(tmp_path, now, **kw):
    game = ClockGame(speed=4)
    c = Clock(channel(game), clock.HARNESS, sleep=lambda s: None)
    wall = lambda: 1.8e9 + now[0]  # noqa: E731 - one clock for both, so two holds differ in t
    peek = ClockPeek(c, "ger-peek", tmp_path / "clock", timer=Timer, mono=lambda: now[0], now=wall, **kw)
    hold = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer, now=wall)
    return game, peek, hold


def _spend(peek, now, seconds):
    assert peek.open("look")
    now[0] += seconds
    peek.shut()


def test_481a_a_long_turn_does_not_get_a_second_windows_peeks(tmp_path):
    now = [0.0]
    game, peek, hold = _setup(tmp_path, now)
    hold.begin("plan")
    _spend(peek, now, 3.0)
    _spend(peek, now, 2.5)
    now[0] += 400.0                                    # the 300 s window has moved on
    assert peek.left_s() == clock.PEEK_BUDGET_S         # the window alone would allow 8 s more
    assert peek.open("look") and Timer.made[-1].seconds == clock.PEEK_TURN_S - 5.5
    now[0] += 0.5
    peek.shut()
    assert peek.open("look") is False and "under this decision" in peek.refused
    assert game.paused


def test_481a_the_turn_budget_is_under_24_game_hours_at_peek_speed():
    # rig and rehearsal 10: speed 3 runs about 3.24 to 3.3 game hours a second
    assert clock.PEEK_TURN_S * 3.3 < 24 - 3


def test_481a_a_new_decision_gets_its_own_turn_budget(tmp_path):
    now = [0.0]
    game, peek, hold = _setup(tmp_path, now, budget_s=100.0)
    hold.begin("plan one")
    _spend(peek, now, clock.PEEK_TURN_S)
    assert peek.open("look") is False
    hold.end()
    now[0] += 1.0
    hold.begin("plan two")
    assert peek.open("look")
    peek.close()
