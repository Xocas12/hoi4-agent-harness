"""#1618: the one exception to the floor of 130 game days an hour. At the start of a war, and when a
country's sections are about to be over 7 game days old, the game may crawl at speed 1 for a while,
as long as the whole run still averages 150 by projection. No to and fro, every step in the log, and
the share of the time in the totals.
"""

from __future__ import annotations

import json

import pytest

from hoi4_harness import pacer
from test_1567_pace import World
from test_1614_slow_start import Late


class Slowing(Late):
    """A seat whose saves take ``slow_lag`` seconds between ``slow`` and ``until``."""

    slow, until, slow_lag = 0, 0, 0

    def read(self, now):
        on = now - self.born
        keep = self.lag, self.every
        if self.slow <= on < self.until:
            self.lag, self.every = self.slow_lag, self.slow_lag
        try:
            return super().read(now)
        finally:
            self.lag, self.every = keep


def _world(tmp_path, n=1, own_s=0.24, seat=Late, **kw):
    w = World(tmp_path, own_s=own_s, crawls=True)
    for tag in ("GER", "SOV", "ENG", "FRA")[:n]:
        _, p = w.seat(tag, 0)
        p.seat = seat(w, tag, **{"first": 20, "every": 40, "lag": 30, **kw})
    return w


def _runs(w):
    """``[(speed, seconds)]``, one for each stretch."""
    out = []
    for s in w.speeds:
        if out and out[-1][0] == s:
            out[-1][1] += pacer.TICK_S
        else:
            out.append([s, pacer.TICK_S])
    return out


def _average(w):
    return w.game.hours / 24 / (w.t - 1000) * 3600


def _record(w):
    return json.loads((w.folder / pacer.RECORD).read_text(encoding="utf-8"))


def test_1618_a_war_starts_at_speed_1_until_every_country_is_ready(tmp_path):
    w = _world(tmp_path, 4, first=150)
    w.run(140)
    assert set(w.speeds) == {1} and "the start: waiting for" in w.said("game speed 5 to 1")[0]
    w.run(60)
    assert w.game.speed + 1 == 2 and w.said("game speed 1 to 2")[0].endswith("the start is over")
    assert _record(w)["crawled"]["start"] == pytest.approx(150, abs=25)


def test_1618_the_start_goes_to_speed_2_when_the_average_allows_no_more(tmp_path):
    w = _world(tmp_path, first=10 ** 6)
    w.run(590)
    speeds = [s for s, _ in _runs(w)]
    assert speeds == [1, 2]                                 # once, and not back during the start
    assert "the run's average allows no more of it" in w.said("game speed 1 to 2")[0]


def _late_world(tmp_path, slow_lag=170, until=1500):
    w = _world(tmp_path, seat=Slowing)
    seat = w.pacers[0].seat
    seat.slow, seat.until, seat.slow_lag = 900, until, slow_lag
    return w


def test_1618_sections_about_to_be_too_old_are_met_with_speed_1_and_no_to_and_fro(tmp_path):
    w = _late_world(tmp_path)
    w.run(3600)
    said = w.said("2 to 1 (")
    assert said and "GER's sections are expected to be" in said[0] and "(limit 7)" in said[0]
    runs = _runs(w)
    crawls = [i for i, (s, _) in enumerate(runs) if s == 1]
    assert len(crawls) >= 2
    for i in crawls[1:]:                                    # (the first is the start's)
        assert pacer.CRAWL_MIN_S - 5 <= runs[i][1] <= pacer.CRAWL_MAX_S + 5
        assert runs[i - 1][0] >= 2
    for a, b in zip(crawls[1:], crawls[2:], strict=False):
        assert sum(n for _, n in runs[a + 1:b]) >= pacer.CRAWL_REST_S - 5
    assert _average(w) >= 150


def test_1618_where_crawling_does_not_help_the_rests_grow(tmp_path):
    w = _late_world(tmp_path, slow_lag=400, until=10 ** 6)  # late for the whole run
    w.run(3600)
    runs = _runs(w)
    crawls = [i for i, (s, _) in enumerate(runs) if s == 1][1:]
    rests = [sum(n for _, n in runs[a + 1:b]) for a, b in zip(crawls, crawls[1:], strict=False)]
    assert rests and rests[0] >= 355 and all(b >= 1.9 * a for a, b in zip(rests, rests[1:], strict=False))
    assert w.said("the next one comes after 6 minutes at the earliest")
    assert _average(w) >= 150


def test_1618_the_average_counts_wall_time_with_the_holds(tmp_path):
    w = _late_world(tmp_path, until=10 ** 6)
    w.run(890)
    w.game.paused = True                                    # a quarter of an hour of standstill
    w.run(900)
    w.game.paused = False
    w.run(600)
    assert not [line for line in w.said("2 to 1 (") if "expected to be" in line]
    assert w.said("not used: the run would average")


def test_1618_the_share_of_the_time_is_in_the_totals_and_the_rows(tmp_path):
    w = _late_world(tmp_path)
    w.run(3600)
    w.pacers[0].close()
    total = [r for r in w.rows if r.get("step") == "total"][-1]["total"]
    line = [x for x in pacer.totals(total) if "on purpose" in x][0]
    assert line.startswith("under 130 game days an hour on purpose: ") and "at the start" in line
    assert "sections about to be too old" in line
    share = 100 * w.speeds.count(1) / len(w.speeds)
    assert abs(float(line.split(": ")[1].split("%")[0]) - share) <= 2
    steps = [r for r in w.rows if r.get("step") == "set" and 1 in (r["was"], r["speed"])]
    assert steps and all(r["why"] for r in steps)


def test_1618_peace_and_a_country_that_keeps_up_never_see_speed_1(tmp_path):
    w = _world(tmp_path, 2, war=False)
    w.run(1200)
    assert 1 not in w.speeds
    line = [x for x in pacer.totals(_record(w)) if "on purpose" in x]
    assert line == ["under 130 game days an hour on purpose: 0% of the time"]


def test_1618_a_speed_set_by_hand_during_a_crawl_is_left_alone(tmp_path):
    w = _world(tmp_path, first=10 ** 6)
    w.run(60)
    assert w.game.speed + 1 == 1
    w.game.speed = 2
    w.run(300)
    assert w.game.speed + 1 == 3 and len(w.said("by hand")) == 1
