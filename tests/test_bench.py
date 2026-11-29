"""The benchmark: scenarios, the arm profiles, a run with a fake game, and the report."""

from __future__ import annotations

import json
import os

from hoi4_harness import bench as BN


def test_add_months_and_profiles():
    assert BN.add_months("1939-08-24", 6) == "1940-02-24"
    assert BN.add_months("1936-11-30", 3) == "1937-02-28"
    scn = BN.Scenario("k", "X.hoi4", "ger", 6)
    model = BN.profile_for({"planner": {"model": "sonnet"}}, scn, "model", "1939-08-24")
    ai = BN.profile_for({"planner": {"model": "sonnet"}}, scn, "ai", "1939-08-24")
    assert model["country"] == "GER" and model["campaign_until"] == "1940-02-24"
    assert "planner_enabled" not in model and ai["planner_enabled"] is False
    assert ai["campaign_rebrief"] == [] and model["campaign_save_months"] == 1


def test_prepare_makes_the_save_the_newest(tmp_path):
    (tmp_path / "GER_1939_08_24_04.hoi4").write_text("x", encoding="utf-8")
    other = tmp_path / "LATER.hoi4"
    other.write_text("y", encoding="utf-8")
    os.utime(other, (2_000_000_000, 2_000_000_000))
    out = BN.prepare(BN.Scenario("poland", "GER_1939_08_24_04.hoi4", "GER", 6), tmp_path,
                     clock=lambda: 2_100_000_000)
    assert out.name == "BENCH_poland.hoi4" and out.stat().st_mtime == 2_100_000_000


def test_run_one_loads_plays_and_scores(tmp_path):
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "GER_1939_08_24_04.hoi4").write_text("start", encoding="utf-8")
    runs = tmp_path / "runs"
    loaded, commands = [], []

    def fake_run(cmd):
        commands.append(cmd)
        run_dir = cmd[cmd.index("--run-dir") + 1]
        (saves / "GER_1940_02_20_01.hoi4").write_text("end", encoding="utf-8")
        (BN.Path(run_dir) / "harness_saves.json").write_text(
            json.dumps({"saves": [{"name": "GER_1940_02_20_01.hoi4"}]}), encoding="utf-8")
        return 0

    def fake_score(path, tag):
        start = path.read_text(encoding="utf-8") == "start"
        return {"date": "1939-08-24" if start else "1940-02-20", "controlled_states": 40 if start else 55,
                "owned_states": 40 if start else 47, "divisions": 100 if start else 120,
                "mil": 60, "civ": 90, "capitulated": False}

    scn = BN.Scenario("poland", "GER_1939_08_24_04.hoi4", "GER", 6)
    row = BN.run_one(scn, "ai", 1, base={}, save_dir=saves, game_dir=None, runs_root=runs,
                     load_game=loaded.append, run=fake_run, scorer=fake_score, log=lambda _t: None)
    assert loaded[0].name == "BENCH_poland.hoi4"
    profile = json.loads((runs / "poland-ai-1" / "profile.json").read_text(encoding="utf-8"))
    assert profile["planner_enabled"] is False and profile["campaign_until"] == "1940-02-24"
    assert "--live" in commands[0]
    assert row["end"]["controlled_states"] == 55
    table = BN.report(BN.read_results(runs))
    assert "| ai | 1 | +15.0 | +7.0 | +20.0 | +0.0 | +0.0 | 0/1 |" in table
