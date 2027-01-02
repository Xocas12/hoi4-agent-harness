"""#1614: a war begins at the slowest speed of the pacer's own, and goes faster only once every
country at war has read a newer save and has its pages.

Run U1599A was put to speed 5 while it loaded. The pacer waited 90 s before its first step down, and
in them 23 game days went by. The pictures of all four countries were old for the next half hour.
"""

from __future__ import annotations

import pytest

from hoi4_harness import pacer
from hoi4_harness.pacer import Controller
from test_1567_pace import World


class Late:
    """A seat as a real one begins: a first picture of the save the game was loaded from, and the
    next after ``first`` wall seconds; from then on a new one every ``every`` s, ``lag`` s old."""

    def __init__(self, w, tag, first=60, every=30, lag=30, war=True, pages=None):
        self.w, self.tag, self.first, self.every, self.lag, self.war = w, tag, first, every, lag, war
        self.pages, self.born = pages or first, w.t

    def _mark(self, now, first):
        on = now - self.born
        if on < first:
            return 0.0
        seen = self.born + (on - first) // self.every * self.every + first - self.lag
        return [h for t, h in self.w.history if t <= seen or h == 0.0][-1]

    def read(self, now):
        marks = {"sections": self._mark(now, self.first), "pages": self._mark(now, self.pages)}
        ages = {m: int((self.w.game.hours - h) / 24) for m, h in marks.items()}
        return {"tag": self.tag, "pid": 1, "t": now, "busy": self.war, "war": self.war, "skip": "",
                "ages": ages, "marks": {m: str(h) for m, h in marks.items()}}


def _seats(w, **late):
    for tag, kw in late.items():
        _, p = w.seat(tag, 0)
        p.seat = Late(w, tag, **kw)


def _until(w, speed, seconds=1800):
    began = w.t
    while w.game.speed + 1 != speed and w.t - began < seconds:
        w.run(5)
    return w.t - began


def test_1614_a_war_begins_at_speed_2_at_once_and_loses_no_days(tmp_path):
    w = World(tmp_path)                                     # found at speed 5, as U1599A was
    _seats(w, GER={"first": 100}, SOV={"first": 120}, ENG={"first": 110}, FRA={"first": 90})
    worst = 0
    for _ in range(36):                                     # the first three minutes
        w.run(5)
        worst = max(worst, *(a for p in w.pacers for a in p.seat.read(w.t)["ages"].values()))
    assert w.speeds[0] == 2 and set(w.speeds) == {2}
    assert worst <= 8                                       # was 23 and more
    said = w.said("game speed 5 to 2")
    assert len(said) == 1 and "the start: waiting for the first newer picture (" in said[0]


@pytest.mark.parametrize("what", ["first", "pages"])
def test_1614_it_goes_faster_only_once_the_last_country_has_its_picture_and_pages(tmp_path, what):
    w = World(tmp_path)
    fast = {"first": 20, "every": 20, "lag": 8}
    _seats(w, GER=fast, SOV=fast, ENG=fast, FRA={**fast, what: 320})
    w.run(310)
    assert set(w.speeds) == {2} and not w.said("the start is over")
    assert _until(w, 3) <= 200
    over = w.said("the start is over")
    assert len(over) == 1 and "every country at war has read a newer save" in over[0]


def test_1614_a_country_that_never_gets_there_does_not_hold_the_start_for_ever(tmp_path):
    w = World(tmp_path)
    fast = {"first": 20, "every": 20, "lag": 8}
    _seats(w, GER=fast, FRA={"first": 10 ** 6})
    w.run(pacer.OPEN_MAX_S - 30)
    assert set(w.speeds) == {2}
    w.run(90)
    assert "no longer waiting for FRA's sections, FRA's pages" in w.said("the start is over")[0]


def test_1614_peace_starts_at_full_speed(tmp_path):
    w = World(tmp_path)
    _seats(w, GER={"every": 60, "war": False}, SOV={"every": 60, "war": False})
    assert w.run(300) == 5 and not w.game.posts()


def test_1614_a_pc_on_which_speed_2_runs_under_130_is_measured_and_left(tmp_path):
    w = World(tmp_path, own_s=1.79)                         # 84 days an hour at speed 5
    _seats(w, GER={"first": 10 ** 6})
    w.run(180)
    assert w.game.speed + 1 == 5                            # as fast as it goes, as before


def test_1614_a_speed_set_by_command_does_not_put_off_the_first_step_down():
    c = Controller()
    seat = {"tag": "GER", "busy": True, "ages": {"sections": 24}, "marks": {"sections": "a"}}
    c.speed_set(0.0)                                        # by command, or found in the game
    for now in range(5, 200, 5):
        c.ran(5, 5 / 0.24)
        speed, why = c.decide(now, 5, 5, [seat])
        if speed != 5:
            break
    assert speed == 2 and now <= pacer.MEASURE_S + 5 and "GER's sections" in why
    c.speed_set(now, own=True)                              # after a step of its own it waits
    for later in range(now + 5, now + 400, 5):
        c.ran(5, 5 / 0.34)
        if c.decide(later, 4, 5, [{**seat, "marks": {"sections": later}}])[0] != 4:
            break
    assert later - now >= pacer.DOWN_WAIT_S


def test_1614_a_new_owner_does_not_begin_the_start_again(tmp_path):
    w = World(tmp_path)
    fast = {"first": 20, "every": 20, "lag": 2, "war": True}
    _seats(w, GER=fast, SOV=fast)
    assert _until(w, 4) < 1800
    w.dead.add(w.pacers[0])
    w.run(120)
    assert w.said("SOV's responder keeps the game's speed from here")
    assert not [line for line in w.log if "the start: waiting" in line][1:] and w.game.speed + 1 >= 3


def test_1614_another_game_has_its_own_start(tmp_path):
    w = World(tmp_path)
    fast = {"first": 20, "every": 20, "lag": 2}
    _seats(w, GER=fast)
    _until(w, 4)
    w.gid, w.game.speed = 8, 4
    w.run(10)
    assert w.game.speed + 1 == 2
