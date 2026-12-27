"""#647: ``--clock-hold urgent`` holds the clock only for an urgent wake, for at most the cap,
while the budget lasts; the desk never holds.

The game is test_481_clock_hold's FakeGame (the DLL and the game behind it); timers fire only
when a test says so, and the monotonic clock is the test's own.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hoi4_harness import alerts, clock, pace, pausing
from hoi4_harness.clock import Clock, ClockHold, ClockTool
from hoi4_harness.pace import HoldBudget, Pace, PacedHold
from test_481_clock_hold import FakeGame, Timer, _baked_args, channel


class Mono:
    def __init__(self):
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def paced(game, tmp_path, *, marks=None, mono=None, wall=None, cls=PacedHold, **pace_kw):
    Timer.made.clear()
    kw = {"timer": Timer, "mono": mono or Mono(), "now": wall or (mono or Mono()),
          "mark": (lambda kind, **f: marks.append(f)) if marks is not None else None}
    held_by = Clock(channel(game), clock.HARNESS)
    if cls is ClockHold:
        return ClockHold(held_by, "ger-plan", tmp_path / "clock", **kw)
    return PacedHold(held_by, "ger-plan", tmp_path / "clock", pace=Pace(**pace_kw), **kw)


def steps(marks) -> list[str]:
    return [m["step"] for m in marks]


# --- (a) only an urgent wake holds ---------------------------------------------------------------

def test_647_a_turn_that_is_not_urgent_runs_with_the_game_running(tmp_path):
    game, marks = FakeGame(), []
    h = paced(game, tmp_path, marks=marks)
    assert pace.begin(h, "a state changed hands in Africa", early=True, urgent=False) is False
    assert pace.begin(h, "a state changed hands in Africa", urgent=False) is False
    assert not game.paused and game.run(10) > 0
    h.applying()
    h.end()
    assert game.posts() == []                                  # no command reached the game
    assert steps(marks) == ["skip", "skip"]
    assert marks[0]["reason"] == "not urgent" and marks[0]["hold"] == "ger-plan"


def test_647_negative_a_plain_hold_pauses_for_the_same_turn(tmp_path):
    game = FakeGame()
    h = paced(game, tmp_path, cls=ClockHold)
    assert pace.begin(h, "a state changed hands in Africa", urgent=False) is True
    assert game.paused


def test_647_an_urgent_wake_pauses_and_the_turn_ends_it(tmp_path):
    game, marks, mono = FakeGame(speed=4), [], Mono()
    h = paced(game, tmp_path, marks=marks, mono=mono)
    assert pace.begin(h, "war: POL declared war on GER", early=True, urgent=True) is True
    assert game.paused
    assert pace.begin(h, "war: POL declared war on GER", urgent=True) is True       # the plan job
    mono.t += 6
    h.applying()
    assert not game.paused and game.speed == 0                 # orders go out at the slowest speed
    mono.t += 1
    h.end()
    assert not game.paused and game.speed == 4
    assert steps(marks) == ["begin", "adopt", "apply", "end"]
    assert h.budget.left() == pytest.approx(pace.BURST_S - 7, abs=0.01)


def test_647_severity_three_is_what_urgent_means_to_the_responder():
    from hoi4_harness.responder import _urgent

    war = alerts.Alert("relations", alerts.URGENT, "GER", "war: POL declared war on GER", "1939-09-01")
    far = alerts.Alert("control", alerts.WAKE, "GER", "state 550 went from ENG to ITA", "1940-08-04")
    assert _urgent([far, war]) is True
    assert _urgent([far]) is False and _urgent([]) is False and _urgent(None) is False


def test_647_a_plan_job_holds_for_an_urgent_alert_only(tmp_path, monkeypatch):
    from hoi4_harness.responder import Job
    from test_baked_chat import AlwaysLive, World

    w = World(tmp_path, monkeypatch)
    game, marks = FakeGame(), []
    h = paced(game, tmp_path, marks=marks)
    seen: list[bool] = []

    def plan(text, session, **_):
        seen.append(game.paused)
        return {"rules": [], "summary": "s", "messages": []}

    sov = w.responder("SOV", plan=plan, live=AlwaysLive(), clock_hold=h)
    far = alerts.Alert("control", alerts.WAKE, "SOV", "state 550 went from ENG to ITA", "1940-08-04")
    war = alerts.Alert("relations", alerts.URGENT, "SOV", "war: GER declared war on SOV", "1941-06-22")
    sov.plan_job(Job(reasons=["something happened in the game: " + far.text], alerts=[far]))
    sov.plan_job(Job(reasons=["the goal review you scheduled"], reviews=[]))
    assert seen == [False, False] and game.posts() == []
    sov.plan_job(Job(reasons=["something happened in the game: " + war.text], alerts=[far, war]))
    assert seen == [False, False, True] and not game.paused
    holds = [(m["step"], m.get("reason")) for m in marks]
    assert holds == [("skip", "not urgent"), ("skip", "not urgent"), ("begin", None), ("apply", None),
                     ("end", None)]
    sov.close()


def test_647_the_early_hold_of_a_wake_is_urgent_only_for_an_urgent_alert(tmp_path, monkeypatch):
    from test_baked_chat import World

    w = World(tmp_path, monkeypatch)
    game = FakeGame()
    sov = w.responder("SOV", clock_hold=paced(game, tmp_path))
    sov._hold_early("something happened in the game: a state changed hands", urgent=False)
    assert not game.paused
    sov._hold_early("something happened in the game: war", urgent=True)
    assert game.paused
    sov.close()
    assert not game.paused


def test_647_the_desk_gets_no_hold_and_the_tool_still_works(tmp_path, monkeypatch):
    from hoi4_harness import cli

    said: list[str] = []
    args = _baked_args(tmp_path, clock_hold="urgent", hold_cap=12.0, hold_share=None)
    held = cli._clock_setup(args, "GER", None, tmp_path, tmp_path, said.append)
    assert isinstance(held.plan, PacedHold) and held.plan.pace == Pace(cap_s=12.0)
    assert held.desk(lambda *a, **k: None) is None             # desk questions never hold
    assert isinstance(held.tool, ClockTool) and held.peek is not None
    assert any("held only for urgent wakes, at most 12 s a hold and 5% of the wall time" in s for s in said)
    # the other ways to hold are what they were
    for how, plan_cls in (("pause", ClockHold), ("slow", ClockHold)):
        other = cli._clock_setup(_baked_args(tmp_path, clock_hold=how), "GER", None, tmp_path, tmp_path,
                                 said.append)
        assert type(other.plan) is plan_cls and type(other.desk()) is ClockHold
    off = cli._clock_setup(_baked_args(tmp_path, clock_hold="off"), "GER", None, tmp_path, tmp_path,
                           said.append)
    assert off.plan is None and off.desk() is None


def test_647_the_models_own_pause_is_not_paced(tmp_path):
    game = FakeGame()
    tool = ClockTool(Clock(channel(game), clock.HARNESS), "GER", tmp_path / "clock")
    h = paced(game, tmp_path)
    assert pace.begin(h, "news", urgent=False) is False
    ok, text = tool.call({"action": "pause", "seconds": 120})
    assert ok and game.paused and "paused" in text
    h.applying()
    h.end()                                                    # the turn's end is not the tool's
    assert game.paused
    ok, _text = tool.call({"action": "resume"})
    assert ok and not game.paused


def test_647_the_flags_parse_and_default_to_urgent_since_the_live_soak_passed():
    from hoi4_harness import cli

    parser = cli.build_parser()
    args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER"])
    # #854: no flag is pause=auto, which is urgent in a run with nobody at the game
    assert (args.clock_hold, args.pause, args.hold_cap, args.hold_share) == (None, None, None, None)
    assert pausing.hold_mode(pausing.setting(args), person=False) == "urgent"
    assert parser.parse_args(["baked", "--tag", "GER", "--game-dir", "x"]).clock_hold is None
    args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--clock-hold", "pause"])
    assert args.clock_hold == "pause"                      # still there to be asked for
    args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--clock-hold", "urgent",
                              "--hold-cap", "15", "--hold-share", "0.03"])
    assert (args.clock_hold, args.hold_cap, args.hold_share) == ("urgent", 15.0, 0.03)
    args = parser.parse_args(["baked", "--tag", "GER", "--game-dir", "x", "--clock-hold", "urgent"])
    assert args.clock_hold == "urgent"
    assert pace.from_env({}) == Pace()
    assert pace.from_env({pace.CAP_ENV: "8", pace.SHARE_ENV: "0.1"}) == Pace(cap_s=8.0, share=0.1)
    assert pace.from_env({pace.CAP_ENV: "soon", pace.SHARE_ENV: "7"}) == Pace()      # ignored


# --- (b) the cap ---------------------------------------------------------------------------------

def test_647_a_hold_ends_at_the_cap_and_the_turn_goes_on_unheld(tmp_path):
    game, marks, mono, said = FakeGame(speed=4), [], Mono(), []
    h = paced(game, tmp_path, marks=marks, mono=mono)
    h._log = said.append
    assert pace.begin(h, "war", urgent=True) is True
    assert Timer.made[-1].seconds == pytest.approx(20.0)
    mono.t += 20
    Timer.made[-1].fn()                                        # the cap: the model is still thinking
    assert not game.paused and game.speed == 4 and not h.holding
    assert any("letting the clock go" in line for line in said)
    posts = len(game.posts())
    h.applying()                                               # the turn's orders go out later
    h.end()
    assert len(game.posts()) == posts and not game.paused and game.speed == 4
    assert steps(marks) == ["begin", "end"]
    assert h.budget.left() == pytest.approx(pace.BURST_S - 20, abs=0.01)


def test_647_negative_a_plain_hold_is_held_for_fifteen_minutes(tmp_path):
    game = FakeGame()
    h = paced(game, tmp_path, cls=ClockHold)
    h.begin("war")
    assert Timer.made[-1].seconds == clock.MAX_HOLD_S


def test_647_the_cap_counts_from_the_early_hold_not_from_the_turn(tmp_path):
    game, mono = FakeGame(), Mono()
    h = paced(game, tmp_path, mono=mono)
    pace.begin(h, "war", early=True, urgent=True)
    mono.t += 8                                                # the turn waited behind another
    pace.begin(h, "war", urgent=True)
    assert Timer.made[-1].seconds == pytest.approx(12.0)


def test_647_a_lapsed_turn_carries_a_newer_urgent_hold_instead_of_ending_it(tmp_path):
    game, marks, mono = FakeGame(speed=4), [], Mono()
    h = paced(game, tmp_path, marks=marks, mono=mono)
    pace.begin(h, "war", urgent=True)                          # turn A
    mono.t += 20
    Timer.made[-1].fn()                                        # A's hold lapses; A still thinks
    mono.t += 5
    assert pace.begin(h, "a landing", early=True, urgent=True) is True          # B's trigger
    assert game.paused
    h.applying()                                               # A's orders need the hourly tick
    assert not game.paused and game.speed == 0
    h.end()                                                    # A ends: the clock is kept for B
    assert game.paused and h.holding
    assert pace.begin(h, "a landing", urgent=True) is True     # B takes it over
    h.applying()
    h.end()
    assert not game.paused and game.speed == 4 and not h.holding
    assert steps(marks) == ["begin", "end", "begin", "apply", "carry", "adopt", "apply", "end"]


def test_647_a_turn_that_holds_nothing_does_not_end_an_urgent_hold_begun_since(tmp_path):
    game = FakeGame()
    h = paced(game, tmp_path)
    assert pace.begin(h, "news", urgent=False) is False        # turn N runs unheld
    assert pace.begin(h, "war", early=True, urgent=True) is True
    assert pace.begin(h, "more news", early=True, urgent=False) is False        # nothing kept for it
    h.applying()
    h.end()                                                    # N ends: the hold stands for the war
    assert game.paused and h.holding
    pace.begin(h, "war", urgent=True)
    h.end()
    assert not game.paused


# --- (c) the budget ------------------------------------------------------------------------------

def test_647_the_budget_fills_at_the_share_and_never_past_the_burst(tmp_path):
    wall = Mono()
    b = HoldBudget(tmp_path, Pace(share=0.05, burst_s=60.0), now=wall)
    assert b.left() == 60.0
    assert b.spend(50.0) == pytest.approx(10.0)
    wall.t += 100
    assert b.left() == pytest.approx(15.0)                     # 5% of 100 s
    wall.t += 10_000
    assert b.left() == 60.0
    other = HoldBudget(tmp_path, Pace(share=0.05, burst_s=60.0), now=wall)      # another process
    other.spend(20.0)
    assert b.left() == pytest.approx(40.0)


def test_647_an_urgent_wake_with_no_budget_left_is_skipped(tmp_path):
    game, marks, mono = FakeGame(), [], Mono()
    h = paced(game, tmp_path, marks=marks, mono=mono, wall=mono, burst_s=59.0)
    for _ in range(3):                                         # three holds to the cap: 59 + 3 - 60 left
        assert pace.begin(h, "war", urgent=True) is True
        mono.t += 20
        Timer.made[-1].fn()
        h.end()
    posts = len(game.posts())
    mono.t += 10                                               # 1.5 s left: under the minimum
    assert pace.begin(h, "a landing", urgent=True) is False
    assert not game.paused and len(game.posts()) == posts
    assert marks[-1]["step"] == "skip" and marks[-1]["reason"] == "budget"
    mono.t += 200                                              # 10 s came back
    assert pace.begin(h, "a landing", urgent=True) is True
    assert Timer.made[-1].seconds == pytest.approx(11.5, abs=0.1)              # what is left, not the cap


def test_647_holds_stay_within_the_share_plus_one_burst_over_a_long_run(tmp_path):
    game, mono = FakeGame(), Mono()
    h = paced(game, tmp_path, mono=mono, wall=mono)
    start, held = mono.t, 0.0
    for _ in range(400):                                       # an urgent wake every 30 s for 200 minutes
        if pace.begin(h, "war", urgent=True):
            lasted = Timer.made[-1].seconds
            mono.t += lasted
            held += lasted
            Timer.made[-1].fn()
            h.end()
            mono.t += 30 - lasted
        else:
            mono.t += 30
    wall = mono.t - start
    assert held <= 0.05 * wall + pace.BURST_S + 1e-6
    assert held >= 0.04 * wall                                 # and the budget is used, not wasted


# --- (f) the grader ------------------------------------------------------------------------------

def test_647_the_grader_does_not_fail_481a_for_a_session_that_runs_unheld(tmp_path):
    import shutil
    from pathlib import Path

    from hoi4_harness import rehearsal_grade as RG

    fix = Path(__file__).parent / "fixtures" / "r9_grade"
    shutil.copytree(fix, tmp_path / "r9")
    rig = lambda ts: __import__("time").gmtime(ts + 3600)      # noqa: E731 - the rig's local time
    run = RG.Run(tmp_path / "r9" / "run", localtime=rig)
    assert {r.clause: r.verdict for r in RG.grade(run, ["#481a"])} == {"#481a": RG.FAIL}
    path = tmp_path / "r9" / "run" / "session.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "clock_hold": "urgent"}),
                    encoding="utf-8")
    got = RG.grade(RG.Run(tmp_path / "r9" / "run", localtime=rig), ["#481a"])[0]
    assert got.verdict == RG.NOT_EXERCISED and "--clock-hold urgent" in got.evidence[0]


def test_647_the_session_records_how_it_holds():
    import inspect

    from hoi4_harness import play_session

    assert '"clock_hold": self.clock_hold' in inspect.getsource(play_session.Session)
    assert SimpleNamespace  # the helper import above is used by _baked_args


def test_647_the_speed_5_report_counts_the_turns_made_with_the_game_running():
    from hoi4_harness import speed5

    rows = [{"ts": 10.0, "kind": "wake", "hour": "1939.09.01.00"},
            {"ts": 11.0, "kind": "clock_hold", "hold": "ger-plan", "step": "skip", "reason": "not urgent",
             "early": True},
            {"ts": 12.0, "kind": "clock_hold", "hold": "ger-plan", "step": "skip", "reason": "not urgent",
             "early": False},
            {"ts": 50.0, "kind": "clock_hold", "hold": "ger-plan", "step": "skip", "reason": "budget",
             "early": False},
            {"ts": 100.0, "kind": "wake", "hour": "1939.09.02.00"}]
    m = speed5.measure(rows)
    assert m["unheld"] == {"not urgent": 1, "budget": 1} and m["holds"] == 0 and m["held_share"] == 0.0
    assert "planning turns made with the game running: 2 (budget 1, not urgent 1)" in speed5.text({"GER": m})


def test_647_a_benchmark_keeps_the_plain_pause_its_arms_were_always_compared_under():
    import inspect

    from hoi4_harness import bench_live

    src = inspect.getsource(bench_live)
    assert '"--clock-hold", "pause"' in src


def test_647_a_setup_with_no_flag_holds_the_paced_way(tmp_path, monkeypatch):
    from hoi4_harness import cli

    held = cli._clock_setup(_baked_args(tmp_path), "GER", None, tmp_path, tmp_path, lambda s: None)
    assert isinstance(held.plan, PacedHold) and held.plan.paced
    plain = cli._clock_setup(_baked_args(tmp_path, clock_hold="pause"), "GER", None, tmp_path, tmp_path,
                             lambda s: None)
    assert not isinstance(plain.plan, PacedHold)            # the control: asked for, it is plain


def test_647_a_paced_hold_gathers_as_the_passing_soak_did_unless_told_otherwise():
    from hoi4_harness import cli
    from hoi4_harness import responder as R

    assert cli._plan_gather(None, {}, True) == R.PACED_GATHER_S == 30.0
    assert cli._plan_gather(None, {}, False) == 0.0                    # a plain hold: as before
    assert cli._plan_gather(0.0, {}, True) == 0.0                      # asked for none
    assert cli._plan_gather(None, {R.GATHER_ENV: "12"}, True) == 12.0
    assert cli._plan_gather(None, {R.GATHER_ENV: "0"}, True) == 0.0
    assert cli._plan_gather(45, {R.GATHER_ENV: "12"}, False) == 45.0
