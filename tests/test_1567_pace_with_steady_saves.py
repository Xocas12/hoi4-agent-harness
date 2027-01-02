"""#1567 with #1572: the pace control's "sections" figure, fed by the steady save.

With nobody playing, the steady save (#1572) asks for one save 41 wall seconds after the last
one was written, and every country's sections are built from the newest save. The pace control
(#1567) reads each seat's sections as the game days between that save and today. Here the two
run together on the made-up game of tests/test_1572_fresh_saves.py: the real steady-save looks
of four responders, the real pacer seat read and the real controller, with the game's date moved
at a given pace. What it shows, and #1579 says: the steady save's gap is in wall seconds and the
pace control's limits are in game days, so the pace at which the steady saves alone keep the
sections within KEEPS_UP and BEHIND is fixed by the gap."""

from __future__ import annotations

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


def _date(day: float) -> str:
    return from_number(int(day))


def _run(game, pace_days_an_hour: float, seconds: float, steady_s: float | None = None):
    """``seconds`` of a session at ``pace_days_an_hour``: the four responders look for the
    steady save once a second between them; each second the pacer reads GER's seat. The ages
    of GER's sections, and the controller's verdict each second."""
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
        built = [day for at, day in shots if at + game.write_s + BUILD_S <= game.t]
        if built:
            tree.last.save_date = _date(built[-1])
        if n % len(SEATS) == 0:
            got = seat.read(game.t)
            got["busy"] = True              # at war with a turn lately: the war limits apply
            if "sections" in got["ages"]:
                ages.append(got["ages"]["sections"])
                verdicts.append(controller.look([got]))
        game.sleep(1.0 / len(SEATS))
    return ages, verdicts, shots


def test_1567_at_the_pace_of_speed_2_the_steady_saves_keep_the_sections_fresh(made):
    """U1573A's speed 2 ran about 200 game days an hour: 41 s is 2.3 game days. The sections
    stay within KEEPS_UP, so the pace control may step up from speed 2."""
    ages, verdicts, shots = _run(made, 200.0, 600.0)
    assert len(shots) >= 12
    gaps = [b[0] - a[0] for a, b in zip(shots, shots[1:], strict=False)]
    assert all(G.EVERY_S <= g - made.write_s < G.EVERY_S + 2.0 for g in gaps), gaps
    settled = ages[60:]
    assert max(settled) <= pacer.KEEPS_UP["sections"], max(settled)
    assert all(fine for _behind, fine in verdicts[60:])


@pytest.mark.parametrize("pace", [300.0, 400.0])
def test_1567_a_faster_pace_holds_the_sections_between_keeps_up_and_behind(made, pace):
    """At 300 to 400 game days an hour (speed 2 on a fast PC, speed 3) the gap is 3.4 to 5 game
    days: never behind, so no step down, and never all within KEEPS_UP, so no step up either."""
    ages, verdicts, _shots = _run(made, pace, 600.0)
    settled = ages[60:]
    assert max(settled) > pacer.KEEPS_UP["sections"]
    assert max(settled) <= pacer.BEHIND["sections"]
    assert not any(behind for behind, _fine in verdicts[60:])
    assert not all(fine for _behind, fine in verdicts[60:])


def test_1567_at_the_pace_of_speed_5_the_steady_saves_alone_leave_the_sections_behind(made):
    """At the 636 game days an hour of the war run of 01-02, 41 s is 7.2 game days, and with
    the writing and the build 8: the pace control finds GER behind and slows the game."""
    ages, verdicts, _shots = _run(made, 636.0, 600.0)
    assert max(ages[60:]) > pacer.BEHIND["sections"]
    assert any(behind and behind[0][2] == "sections" for behind, _fine in verdicts[60:])


def test_1567_without_the_steady_save_the_sections_age_until_the_pace_control_slows_the_game(made):
    """The steady save stops after a minute (the last responder closed): the sections age past
    BEHIND and the controller names them."""
    ages, verdicts, shots = _run(made, 200.0, 360.0, steady_s=60.0)
    assert shots and all(at < made.t - 290.0 for at, _day in shots)
    assert ages[-1] > pacer.BEHIND["sections"]
    assert verdicts[-1][0] and verdicts[-1][0][0][2] == "sections"
