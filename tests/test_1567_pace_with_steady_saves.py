"""#1567 with #1572: the pace control's "sections" figure, fed by the steady save.

With nobody playing, the steady save (#1572) asks for one save 41 wall seconds after the last
one was written, and every country's sections are built from the newest save. The pace control
(#1567) reads each seat's sections as the game days between that save and today. Here the two
run together on the made-up game of tests/test_1572_fresh_saves.py: the real steady-save looks
of four responders, the real pacer seat read and the real controller, with the game's date moved
at a given pace. The steady save's gap is in wall seconds and the pace control's limits are in
game days, so the age a speed gives is worked out from its pace (#1579)."""

from __future__ import annotations

import statistics
from types import SimpleNamespace

import pytest

import test_1572_fresh_saves as fresh
from hoi4_harness import pacer
from hoi4_harness import save_guard as G
from hoi4_harness.game_calendar import day_number, from_number
from test_1455_save_sharing import acting
from test_1572_fresh_saves import SEATS, WHY

made = fresh.made                       # the made-up game of #1572, nobody playing

START = day_number("1941-06-01")
#: Seconds from a save's writing to the world tree built from it (a build, U1573A: 0.6 s).
BUILD_S = 1.0
#: Seconds between two looks of the pace control.
TICK_S = 5


def _date(day: float) -> str:
    return from_number(int(day))


def _run(game, pace_days_an_hour: float, seconds: float, steady_s: float | None = None, *,
         speed: int, build_s: float = BUILD_S):
    """``seconds`` of a session at ``pace_days_an_hour``: the four responders look for the
    steady save once a second between them; each second the pacer reads GER's seat. The ages
    of GER's sections, and each tick what the controller would do at ``speed`` (its decisions
    are not carried out: the pace stays)."""
    seats = {tag: G._Process() for tag in SEATS}
    start_t = game.t
    today = lambda: START + (game.t - start_t) * pace_days_an_hour / 3600.0   # noqa: E731
    shots: list[tuple[float, float]] = []       # (asked at, game day of the picture)
    tree = SimpleNamespace(last=SimpleNamespace(save_date=""), last_pages=None)
    r = SimpleNamespace(tag="GER", sight=SimpleNamespace(tree=tree), _plan_ended=None,
                        _job=None, _job_thread=None, at_war=lambda: True,
                        _now_date=lambda: _date(today()))
    seat = pacer.Seat(r)
    controller = pacer.Controller(lambda line: None)
    ages, verdicts, n = [], [], 0

    def post():
        shots.append((game.t, today()))
        return game.post()

    while game.t < start_t + seconds:
        tag = SEATS[n % len(SEATS)]
        n += 1
        if steady_s is None or game.t < start_t + steady_s:
            with acting(seats[tag]):
                G.steady_once(post, WHY.format(tag), clock=game.mono, sleep=game.sleep)
        built = [day for at, day in shots if at + game.write_s + build_s <= game.t]
        if built:
            tree.last.save_date = _date(built[-1])
        if n % len(SEATS) == 0:
            got = seat.read(game.t)
            got["busy"] = True              # at war with a turn lately: the war limits apply
            if "sections" in got["ages"]:
                ages.append(got["ages"]["sections"])
                if len(ages) % TICK_S == 0:
                    controller.ran(TICK_S, pace_days_an_hour * 24 / 3600 * TICK_S)
                    verdicts.append(controller.decide(game.t, speed, 5, [got]))
        game.sleep(1.0 / len(SEATS))
    return ages, verdicts, shots


def test_1579_at_speed_2_the_steady_saves_let_a_war_step_up(made):
    """U1573A's speed 2 ran about 200 game days an hour: 41 s is 2.3 game days, and would be 3.9 at
    speed 3, with a median of 2. The old rule asked every seat to be at 3 or under at once."""
    ages, verdicts, shots = _run(made, 200.0, 600.0, speed=2)
    assert len(shots) >= 12
    gaps = [b[0] - a[0] for a, b in zip(shots, shots[1:], strict=False)]
    assert all(G.EVERY_S <= g - made.write_s < G.EVERY_S + 2.0 for g in gaps), gaps
    assert max(ages[60:]) <= 3
    assert verdicts[-1][0] == 3


@pytest.mark.parametrize("pace", [300.0, 400.0])
def test_1579_at_speed_3_the_steady_saves_alone_keep_the_median_at_3(made, pace):
    """The gap is 3.4 to 5 game days: the oldest picture is over 3, the median is not, and nothing
    slows the game."""
    ages, verdicts, _shots = _run(made, pace, 600.0, speed=3)
    settled = ages[60:]
    assert 3 < max(settled) <= pacer.BEHIND["sections"]
    assert statistics.median(settled) <= pacer.MEDIAN["sections"]
    assert all(speed >= 3 for speed, _why in verdicts)


def test_1579_a_slower_build_puts_the_median_over_3_and_the_game_slows(made):
    """The same with trees built 30 s after the save: nobody passes 7 days, the median is over 3,
    and the game goes to speed 2. Before #1579 it stayed there and failed the run's median."""
    ages, verdicts, _shots = _run(made, 300.0, 600.0, speed=3, build_s=30.0)
    assert statistics.median(ages[60:]) > pacer.MEDIAN["sections"]
    assert max(ages[60:]) <= pacer.BEHIND["sections"]
    assert verdicts[-1][0] == 2 and "at the median" in verdicts[-1][1]


def test_1567_at_the_pace_of_speed_5_the_steady_saves_alone_leave_the_sections_behind(made):
    """At the 636 game days an hour of the war run of 01-02, 41 s is 7.2 game days, and with
    the writing and the build 8: the pace control slows the game."""
    ages, verdicts, _shots = _run(made, 636.0, 600.0, speed=5)
    assert max(ages[60:]) > pacer.BEHIND["sections"]
    assert any(speed < 5 for speed, _why in verdicts)


def test_1567_without_the_steady_save_the_sections_age_until_the_pace_control_slows_the_game(made):
    """The steady save stops after a minute (the last responder closed): the sections age past
    BEHIND and the controller names them."""
    ages, verdicts, shots = _run(made, 340.0, 360.0, steady_s=60.0, speed=3)
    assert shots and all(at < made.t - 290.0 for at, _day in shots)
    assert ages[-1] > pacer.BEHIND["sections"]
    assert verdicts[-1][0] == 2 and "GER's sections" in verdicts[-1][1]
