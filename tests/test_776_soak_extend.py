"""#776: a finished soak goes on to a later end date from the autosave its last leg left."""

from __future__ import annotations

from dataclasses import replace

from hoi4_harness import soak as SK
from test_654_soak import FAST, PLAN, make


def test_776_a_finished_run_resumes_to_a_later_end_from_the_autosave_and_keeps_its_plans(tmp_path):
    soak, game, _said = make(tmp_path)
    assert soak.run()["status"] == SK.DONE and len(game.spawned) == 1
    later = replace(PLAN, end_date="1940-09-01")
    again = SK.Soak(later, soak.rig, tmp_path / "out", driver=game, timing=FAST, log=lambda s: None)
    assert again.load() is True
    state = again.run(resume=True)
    assert state["status"] == SK.DONE and [leg["n"] for leg in state["legs"]] == [1, 2]
    first, second = state["legs"]
    assert second["save"] != PLAN.save and second["start_date"] >= "1940-06-01"
    assert second["start_date"] <= first["end_date"] <= second["end_date"]
    assert second["end_date"] >= "1940-09-01"
    assert "--new" not in game.spawned[-1]


def test_776_negative_the_same_or_an_earlier_end_starts_no_game(tmp_path):
    soak, game, _said = make(tmp_path)
    soak.run()
    for end in (PLAN.end_date, "1940-01-01"):
        again = SK.Soak(replace(PLAN, end_date=end), soak.rig, tmp_path / "out", driver=game,
                        timing=FAST, log=lambda s: None)
        assert again.load() is True
        assert again.run(resume=True)["status"] == SK.DONE and len(game.spawned) == 1
