"""#902: a start save already on or after --end plays nothing and launches no game."""

from __future__ import annotations

import datetime as dt

from hoi4_harness import soak as SK
from test_654_soak import PLAN, make, write_save


def test_902_run_stops_before_spawning_when_the_save_is_past_the_end(tmp_path):
    plan = SK.Plan(**{**PLAN.__dict__, "end_date": "1936-04-01"})
    soak, game, said = make(tmp_path, plan=plan)
    state = soak.run()
    assert game.spawned == []
    assert state["status"] == SK.STOPPED
    assert "1939-08-15" in state["why"] and "1936-04-01" in state["why"]
    assert any("nothing to play" in line for line in said)


def test_902_same_day_counts_as_past(tmp_path):
    plan = SK.Plan(**{**PLAN.__dict__, "end_date": "1939-08-15"})
    soak, game, _said = make(tmp_path, plan=plan)
    assert soak.run()["status"] == SK.STOPPED and game.spawned == []


def test_902_a_save_before_the_end_still_runs(tmp_path):
    soak, game, _said = make(tmp_path)
    assert soak.run()["status"] == SK.DONE and len(game.spawned) == 1


def test_902_plan_says_so(tmp_path, capsys):
    rig = tmp_path / "rig"
    write_save(rig / "user" / "save games" / "S.hoi4", dt.date(1939, 8, 15))
    rc = SK.main(["plan", "--rig", str(rig), "--save", "S.hoi4", "--ai", "GER", "--me", "HAI",
                  "--end", "1936-04-01"])
    err = capsys.readouterr().err
    assert rc == 1 and "1939-08-15" in err and "1936-04-01" in err
    rc = SK.main(["plan", "--rig", str(rig), "--save", "S.hoi4", "--ai", "GER", "--me", "HAI",
                  "--end", "1940-01-01"])
    assert rc == 0 and capsys.readouterr().err == ""
