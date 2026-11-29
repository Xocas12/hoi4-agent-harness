"""Step 5: the overnight loop resumes after recoverable stops, waits for an idle PC, relaunches
the game on the run's newest save when none runs, and ends on a final stop."""

from __future__ import annotations

import json

from hoi4_harness import night as NT


def _night(tmp_path, **kw):
    run = tmp_path / "run"
    saves = tmp_path / "saves"
    run.mkdir()
    saves.mkdir()
    (saves / "GER_1940_01_01_01.hoi4").write_text("x", encoding="utf-8")
    (run / "harness_saves.json").write_text(json.dumps({"saves": [{"name": "GER_1940_01_01_01.hoi4"}]}),
                                            encoding="utf-8")
    return NT.Night(tmp_path / "p.json", run, saves, max_rounds=kw.get("rounds", 5), idle_needed=300)


def _seams(night, outcomes, idle=1000.0, running=True):
    calls, relaunched, slept = [], [], []

    def run(cmd):
        calls.append(cmd)
        st = outcomes[len(calls) - 1]
        (night.run_dir / "campaign_state.json").write_text(json.dumps(st), encoding="utf-8")
        return 0

    idle_values = iter(idle) if isinstance(idle, list) else None
    seams = NT.Seams(run=run, idle_seconds=(lambda: next(idle_values)) if idle_values else (lambda: idle),
                     game_running=lambda: running, relaunch=relaunched.append,
                     sleep=slept.append, log=lambda _t: None)
    return seams, calls, relaunched, slept


def test_resumes_until_the_end_date(tmp_path):
    night = _night(tmp_path)
    seams, calls, relaunched, _ = _seams(night, [
        {"stopped_reason": "HOI4 holds 48 GB of private memory"},
        {"stopped_reason": "the game's process is gone (GameLost)"},
        {"reached_end_date": True}])
    assert night.go(seams) == "done: reached the end date"
    assert "--resume" not in calls[0] and "--resume" in calls[1] and "--resume" in calls[2]
    assert relaunched == []


def test_a_final_stop_ends_the_night(tmp_path):
    night = _night(tmp_path)
    seams, calls, _, _ = _seams(night, [{"stopped_reason": "budget: 120 calls used"}])
    assert night.go(seams).startswith("final: budget") and len(calls) == 1


def test_waits_for_idle_and_relaunches_when_no_game(tmp_path):
    night = _night(tmp_path)
    seams, calls, relaunched, slept = _seams(
        night, [{"stopped_reason": "a person used the keyboard"}, {"reached_end_date": True}],
        idle=[10.0, 100.0, 400.0], running=False)
    assert night.go(seams) == "done: reached the end date"
    assert slept == [60.0, 60.0]
    assert relaunched[0].name == "GER_1940_01_01_01.hoi4"


def test_gives_up_after_the_rounds(tmp_path):
    night = _night(tmp_path, rounds=2)
    seams, calls, _, _ = _seams(night, [{"stopped_reason": "x"}, {"stopped_reason": "y"}])
    assert night.go(seams) == "stopped: 2 rounds used" and len(calls) == 2
