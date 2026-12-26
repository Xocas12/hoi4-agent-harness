"""#652: news that can wait gathers before it gets a planning turn.

The responder is test_baked_chat's World responder; the job loop (``_run_jobs``) is run in the
test's thread, with the responder's clock and its wait replaced by the test's own, so "30 s later"
costs no time.
"""

from __future__ import annotations

import json

from hoi4_harness import alerts
from hoi4_harness import responder as R
from hoi4_harness.responder import GAME_NEWS, Job


class Clock:
    def __init__(self):
        self.t = 5000.0
        self.at: dict[float, list] = {}        # things that happen when the clock reaches a time

    def __call__(self) -> float:
        return self.t

    def wait(self, seconds: float) -> None:
        self.t = round(self.t + seconds, 3)
        for when in sorted(k for k in self.at if k <= self.t):
            for fn in self.at.pop(when):
                fn()


def far(n: int) -> alerts.Alert:
    return alerts.Alert("control", alerts.WAKE, "SOV", f"state {n} went from ENG to ITA", "1940-08-04",
                        f"ctl|{n}|ENG|ITA")


def war() -> alerts.Alert:
    return alerts.Alert("relations", alerts.URGENT, "SOV", "war: GER declared war on SOV", "1941-06-22")


def make(tmp_path, monkeypatch, gather: float):
    from test_baked_chat import World

    w = World(tmp_path, monkeypatch)
    turns: list[list[str]] = []
    clock = Clock()

    def plan(text, session, **_):
        turns.append([line for line in text.splitlines() if line.startswith("- " + GAME_NEWS)
                      or line.startswith("- you asked") or line.startswith("- the goal review")])
        clock.t += 6.0                         # the model's turn
        return {"rules": [], "summary": "s", "messages": []}

    sov = w.responder("SOV", plan=plan)
    sov.plan_gather_s = gather
    sov._mono = clock
    sov._gather_wait = clock.wait
    return sov, clock, turns


def news(sov, n: int) -> None:
    a = far(n)
    sov.queue_plan(GAME_NEWS + a.text, alerts=[a])


def test_652_three_wakes_inside_the_window_are_one_planning_turn(tmp_path, monkeypatch):
    sov, clock, turns = make(tmp_path, monkeypatch, 30.0)
    news(sov, 1)
    sov._run_jobs()                            # the first job of a session starts at once
    assert len(turns) == 1 and sov._plan_ended == clock.t
    ended = clock.t
    news(sov, 2)
    clock.at[ended + 8] = [lambda: news(sov, 3)]
    clock.at[ended + 19] = [lambda: news(sov, 4)]
    sov._run_jobs()
    assert len(turns) == 2                     # one turn for the three
    assert [line.split("state ")[1][0] for line in turns[1]] == ["2", "3", "4"]
    assert clock.t - ended >= 30.0             # and it began when the window had passed
    rows = [json.loads(x) for x in (sov.run_dir / "timeline.jsonl").read_text(encoding="utf-8").splitlines()]
    starts = [r for r in rows if r["kind"] == "plan_start"]
    assert "gathered_s" not in starts[0] and starts[1]["gathered_s"] == 30.0
    sov.close()


def test_652_negative_with_the_default_the_same_three_wakes_are_three_turns(tmp_path, monkeypatch):
    sov, clock, turns = make(tmp_path, monkeypatch, 0.0)
    news(sov, 1)
    sov._run_jobs()
    for n in (2, 3, 4):
        news(sov, n)
        sov._run_jobs()
        clock.wait(8)
    assert len(turns) == 4
    sov.close()


def test_652_an_urgent_alert_a_person_a_review_and_an_asked_turn_do_not_wait(tmp_path, monkeypatch):
    sov, clock, turns = make(tmp_path, monkeypatch, 30.0)
    news(sov, 1)
    sov._run_jobs()
    for queue in (lambda: sov.queue_plan(GAME_NEWS + war().text, alerts=[war()]),
                  lambda: sov.queue_plan(GAME_NEWS + far(7).text, alerts=[far(7)], reply_to=["GER"]),
                  lambda: sov.queue_plan("the goal review you scheduled: after_west",
                                         reviews=[{"id": "after_west"}]),
                  lambda: sov.queue_plan("you asked for a planning turn when you took stock")):
        before = clock.t
        queue()
        sov._run_jobs()
        assert clock.t - before == 6.0         # only the model's turn: no wait before it
    assert len(turns) == 5
    assert R._can_wait(Job(reasons=[GAME_NEWS + "x"], alerts=[far(1)])) is True
    assert R._can_wait(Job(reasons=[GAME_NEWS + "x"], alerts=[far(1), war()])) is False
    assert R._can_wait(Job()) is False
    sov.close()


def test_652_a_job_that_turns_urgent_while_it_gathers_starts_at_once(tmp_path, monkeypatch):
    sov, clock, turns = make(tmp_path, monkeypatch, 30.0)
    news(sov, 1)
    sov._run_jobs()
    ended = clock.t
    news(sov, 2)
    clock.at[ended + 4] = [lambda: sov.queue_plan(GAME_NEWS + war().text, alerts=[war()])]
    sov._run_jobs()
    assert len(turns) == 2 and len(turns[1]) == 2          # both reasons, one turn
    assert 4.0 <= clock.t - ended - 6.0 <= 4.0 + R.GATHER_POLL_S
    sov.close()


def test_652_the_wait_ends_when_the_responder_stops_and_never_starts_under_a_hold(tmp_path, monkeypatch):
    sov, clock, turns = make(tmp_path, monkeypatch, 30.0)
    news(sov, 1)
    sov._run_jobs()
    ended = clock.t
    news(sov, 2)
    clock.at[ended + 3] = [sov._stopping.set]
    assert sov._gather() <= 3.0 + R.GATHER_POLL_S
    sov._stopping.clear()

    class Held:
        holding = True

    sov.clock_hold = Held()                    # the clock stands for this job: no wait on top of it
    assert sov._gather() == 0.0
    sov.clock_hold = None
    sov.close()


def test_652_the_flag_and_the_environment(tmp_path):
    from hoi4_harness import cli

    parser = cli.build_parser()
    assert parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER"]).plan_gather is None
    play = ["play-ai", "--me", "HAI", "--ai", "GER", "--plan-gather", "30"]
    assert parser.parse_args(play).plan_gather == 30.0
    baked = ["baked", "--tag", "GER", "--game-dir", "x", "--plan-gather", "45"]
    assert parser.parse_args(baked).plan_gather == 45.0
    assert R.gather_from_env({}) == 0.0
    assert R.gather_from_env({R.GATHER_ENV: "30"}) == 30.0
    assert R.gather_from_env({R.GATHER_ENV: "soon"}) == 0.0 and R.gather_from_env({R.GATHER_ENV: "-4"}) == 0.0
