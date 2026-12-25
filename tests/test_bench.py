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
    base = {"micro_controller": "rule", "micro_support": True}
    assert BN.profile_for(base, scn, "ai", "1939-08-24")["micro_controller"] == "off"
    assert BN.profile_for(base, scn, "ai", "1939-08-24")["micro_support"] is False
    assert BN.profile_for(base, scn, "model", "1939-08-24")["micro_controller"] == "rule"


def test_a_war_is_won_when_every_enemy_is_gone_and_we_stand():
    assert BN.won_wars({"start": {"enemies": 1}, "end": {"enemies": 0, "capitulated": False}})
    assert not BN.won_wars({"start": {"enemies": 1}, "end": {"enemies": 1, "capitulated": False}})
    assert not BN.won_wars({"start": {"enemies": 1}, "end": {"enemies": 0, "capitulated": True}})
    assert not BN.won_wars({"start": {"enemies": 0}, "end": {"enemies": 0, "capitulated": False}})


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


def test_a_binary_start_save_is_scored_from_the_runs_first_save(tmp_path):
    """Live 11-30: CHI_1938_07_25_14.hoi4 is binary and the bench died scoring it."""
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "CHI_1938_07_25_14.hoi4").write_text("binary", encoding="utf-8")
    runs = tmp_path / "runs"

    def fake_run(cmd):
        run_dir = BN.Path(cmd[cmd.index("--run-dir") + 1])
        for name, text in (("CHI_1938_07_25_02.hoi4", "first"), ("CHI_1939_04_20_02.hoi4", "end")):
            (saves / name).write_text(text, encoding="utf-8")
        (run_dir / "harness_saves.json").write_text(json.dumps({"saves": [
            {"name": "CHI_1938_07_25_02.hoi4"}, {"name": "CHI_1939_04_20_02.hoi4"}]}), encoding="utf-8")
        return 0

    def fake_score(path, tag):
        text = path.read_text(encoding="utf-8")
        if text == "binary":
            raise ValueError(f"{path.name} is a binary save: set save_as_binary=no in settings.txt")
        first = text == "first"
        return {"date": "1938-07-25" if first else "1939-04-20", "controlled_states": 30 if first else 26,
                "owned_states": 33, "divisions": 90 if first else 80, "mil": 10, "civ": 40,
                "capitulated": False}

    scn = BN.Scenario("chi", "CHI_1938_07_25_14.hoi4", "CHI", 9)
    row = BN.run_one(scn, "ai", 1, base={}, save_dir=saves, game_dir=None, runs_root=runs,
                     load_game=lambda _p: None, run=fake_run, scorer=fake_score, log=lambda _t: None)
    profile = json.loads((runs / "chi-ai-1" / "profile.json").read_text(encoding="utf-8"))
    assert profile["start_date"] == "1938-07-25" and profile["campaign_until"] == "1939-04-25"
    assert row["start"]["controlled_states"] == 30 and row["end"]["controlled_states"] == 26
    assert "| ai | 1 | -4.0 |" in BN.report(BN.read_results(runs))


def test_named_arms_goal_and_scenario_profile():
    base = {"micro_controller": "assist", "micro_support": True,
            "bench_arms": {"model-nosupport": {"micro_support": False},
                           "model-opus": {"planner": {"provider": "claude-cli", "model": "opus"}}}}
    scn = BN.Scenario("spr", "S.hoi4", "spr", 15, goal="Win the civil war",
                      profile={"guidance": "strategy"})
    assert BN.arm_names(base) == ("ai", "model", "model-nosupport", "model-opus", "sovereign")
    nos = BN.profile_for(base, scn, "model-nosupport", "1936-09-03")
    assert nos["micro_support"] is False and nos["micro_controller"] == "assist"
    assert "bench_arms" not in nos and nos["objective"] == "Win the civil war"
    assert nos["guidance"] == "strategy"
    assert BN.profile_for(base, scn, "model-opus", "1936-09-03")["planner"]["model"] == "opus"
    assert BN.profile_for(base, scn, "model", "1936-09-03")["micro_support"] is True
    import pytest

    with pytest.raises(ValueError):
        BN.profile_for(base, scn, "model-haiku", "1936-09-03")


def test_every_run_starts_from_the_kept_copy_of_the_start_save(tmp_path):
    # live 12-15: each run's opening save had the scenario save's name and wrote over it
    saves, runs = tmp_path / "saves", tmp_path / "runs"
    saves.mkdir()
    (saves / "SPR_1936_09_03_16.hoi4").write_text("start", encoding="utf-8")
    scn = BN.Scenario("spr", "SPR_1936_09_03_16.hoi4", "SPR", 15)
    said = []
    kept = BN.pristine(scn, saves, runs, said.append)
    (saves / "SPR_1936_09_03_16.hoi4").write_text("a run's save", encoding="utf-8")
    again = BN.pristine(scn, saves, runs, said.append)
    assert kept == again and again.read_text(encoding="utf-8") == "start"
    assert "has changed since the bench kept it" in said[-1]
    out = BN.prepare(scn, saves, source=again)
    assert out.read_text(encoding="utf-8") == "start"


def test_a_profile_with_bench_arms_builds_a_config():
    # live 12-15: `hoi4-harness bench` died on "Unknown configuration key 'bench_arms'"
    from hoi4_harness.config import HarnessConfig

    base = {"micro_controller": "assist", "bench_arms": {"model-nosupport": {"micro_support": False}}}
    config = HarnessConfig.from_env().merge(BN.config_keys(base))
    assert config.micro_controller == "assist"


def test_307_the_sovereign_arm_is_built_in_and_resolves_to_sovereign_mode():
    """#307: --arms ai,model,sovereign with the bench's own base profile, no profile entry."""
    from pathlib import Path

    from hoi4_harness.config import HarnessConfig

    base = json.loads((Path(__file__).parent.parent / "bench" / "profile.json").read_text(encoding="utf-8"))
    scn = BN.Scenario("spr-1936", "S.hoi4", "SPR", 15)
    assert "sovereign" in BN.arm_names(base)
    prof = BN.profile_for(base, scn, "sovereign", "1936-09-03")
    assert prof["control"] == "sovereign" and prof["sovereign_auto_fronts"] is True
    assert prof["campaign_contested_production"] is False and prof["micro_controller"] == "off"
    cfg = HarnessConfig().merge(BN.config_keys(prof))
    cmap = cfg.control_map()
    assert cmap.alias == "sovereign" and not cmap.human_ai
    # a profile's own entry of the same name wins
    mine = {**base, "bench_arms": {"sovereign": {"control": "economy"}}}
    assert BN.profile_for(mine, scn, "sovereign", "1936-09-03")["control"] == "economy"
