"""#572: the live benchmark's whole loop against a fake rig (no game, no model, no input)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from hoi4_harness import bench_live as BL
from hoi4_harness import save_prep as SP

ROOT = Path(__file__).resolve().parents[1]


def make_save(path: Path, *, player="HAI", date="1939.8.15.12") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'HOI4txt\nplayer="{player}"\ndate="{date}"\nmultiplayer_random_seed=538179775\n'
        'gameplaysettings={\n\tdifficulty="normal"\n\tironman=0\n\thistorical=1\n}\n'
        'states={\n}\ncountries={\n}\nchecksum="abc"\n', encoding="utf-8")
    return path


class FakeProc:
    def __init__(self, rig):
        self.rig, self.pid, self.code = rig, 9001, None

    def poll(self):
        return self.code if self.code is not None else (0 if self.rig.game_dead else None)

    def terminate(self):
        self.code = -15
        self.rig.terminated += 1

    def kill(self):
        self.terminate()


class FakeRig:
    """A game that advances `days_per_poll` game days per poll while it runs, writes the
    autosave on a DLL save, and dies when killed (or at `die_at`)."""

    def __init__(self, user: Path, *, days_per_poll=30, start=(1939, 8, 15), die_at=None,
                 clock_ok=True, frozen=False, no_pid=False):
        self.user, self.t, self.days = user, 0.0, days_per_poll
        self.y, self.m, self.d = start
        self.running = False
        self.game_dead = False
        self.die_at, self.clock_ok, self.frozen, self.no_pid = die_at, clock_ok, frozen, no_pid
        self.posts: list[list[str]] = []
        self.killed: list[int] = []
        self.terminated = 0
        self.argv: list[str] = []

    def spawn(self, argv, log):
        self.argv = argv
        session = Path(argv[argv.index("--runs") + 1]) / "play-hai-vs-ger"
        if not self.no_pid:
            session.mkdir(parents=True, exist_ok=True)
            (session / "pids.json").write_text(json.dumps([{"pid": 4242, "status": "live"}]),
                                               encoding="utf-8")
        return FakeProc(self)

    def clock(self, *, pid, pids, save, dll, args):
        self.posts.append(list(args))
        if not self.clock_ok:
            return False
        if args[0] == "resume":
            self.running = True
        elif args[0] == "pause":
            self.running = False
        elif args[0] == "save":
            make_save(self.user / "save games" / BL.AUTOSAVE, date=f"{self.y}.{self.m}.{self.d}.12")
        return True

    def alive(self, pid):
        return not self.game_dead

    def kill(self, pid):
        self.killed.append(pid)
        self.game_dead = True

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds
        if self.running and not self.frozen and seconds >= 60:
            self.m += self.days // 30
            while self.m > 12:
                self.m -= 12
                self.y += 1
        if self.die_at is not None and (self.y, self.m) >= self.die_at:
            self.game_dead = True


def fake_score(path: Path, tag: str) -> dict:
    date = SP.header(Path(path).read_text(encoding="utf-8")).get("date", "")
    later = not date.startswith("1939.8")
    return {"date": date, "owned_states": 10 + (5 if later else 0),
            "controlled_states": 10 + (7 if later else 0),
            "divisions": 50, "civ": 30, "mil": 20 + (4 if later else 0), "capitulated": False,
            "enemies": ["POL"] if not later else ["ENG", "FRA"], "own_casualties": 0 if not later else 1000,
            "enemy_casualties": 0 if not later else 5000}


def rig_paths(tmp_path: Path) -> BL.RigPaths:
    user = tmp_path / "rig" / "user"
    make_save(user / "save games" / "start.hoi4")
    (tmp_path / "llmb_cmd.dll").write_bytes(b"MZ")
    return BL.RigPaths(user_dir=user, dll=tmp_path / "llmb_cmd.dll")


SCN = BL.Scenario(key="ger_1939", save="start.hoi4", llm="GER", end_date="1940-06-01", historical=False)
FAST = BL.Timing(gate_s=90, pid_wait_s=60, poll_s=60, stall_s=600, run_cap_s=10_000, exit_wait_s=10)


def run(tmp_path, rig=None, arm="llm", seed=3, scn=SCN):
    paths = rig_paths(tmp_path)
    rig = rig or FakeRig(paths.user_dir)
    (paths.user_dir / "logs").mkdir(parents=True, exist_ok=True)
    (paths.user_dir / "logs" / "game.log").write_text(
        "[10:00:00][1939.10.05.01]: LLMB|v5|evt|tag=POL|kind=2|detail=0\n"
        "[10:00:00][1940.05.30.01]: LLMB|v5|evt|tag=LUX|kind=2|detail=0\n", encoding="utf-8")
    row = BL.run_one(scn, arm, seed, rig=paths, runs_root=tmp_path / "runs", driver=rig, timing=FAST,
                     scorer=fake_score, log=lambda s: None)
    return row, rig, paths


def test_572_one_run_plays_to_the_end_date_and_scores(tmp_path):
    row, rig, paths = run(tmp_path)
    assert row["status"] == "ok" and row["end_save_date"] >= "1940-06-01"
    assert rig.posts[0] == ["resume"] and rig.posts[1] == ["speed", "5"]
    assert rig.posts[-2:] == [["pause"], ["save"]]          # pause, a last autosave, then the kill
    assert rig.killed == [4242]
    start = (tmp_path / "runs" / "ger_1939-llm-s3" / "start.hoi4").read_text(encoding="utf-8")
    assert "multiplayer_random_seed=3" in start and "\thistorical=0" in start
    rows = BL.read_results(tmp_path / "runs")
    assert len(rows) == 1 and rows[0]["enemy_capitulations"] == 1 and rows[0]["wars_won"] == 1


def test_572_play_ai_gets_the_arm_the_save_and_the_harness_clock_and_no_input_route(tmp_path):
    for arm in BL.ARMS:
        _row, rig, _ = run(tmp_path / arm, arm=arm)
        a = rig.argv
        assert a[a.index("--arm") + 1] == arm
        assert a[a.index("--continue-save") + 1] == "BENCH_ger_1939_s3.hoi4"
        assert a[a.index("--clock") + 1] == "harness" and "--command-dll" in a
        assert a[a.index("--me") + 1] == "HAI" and a[a.index("--ai") + 1] == "GER"


def test_572_the_module_has_no_input_path():
    src = (ROOT / "src" / "hoi4_harness" / "bench_live.py").read_text(encoding="utf-8")
    assert not re.search(r"input_driver|pyautogui|keysend|SendInput|\.click\(|press_key|GameRestarter", src)


def test_572_a_game_that_dies_early_is_not_scored(tmp_path):
    paths = rig_paths(tmp_path)
    row, rig, _ = run(tmp_path, rig=FakeRig(paths.user_dir, die_at=(1940, 1)))
    assert row["status"].startswith("the game exited") and "end" not in row
    assert "ger_1939-llm-s3 (the game exited" in BL.report(BL.read_results(tmp_path / "runs"))


def test_572_no_game_pid_ends_the_run(tmp_path):
    paths = rig_paths(tmp_path)
    row, _rig, _ = run(tmp_path, rig=FakeRig(paths.user_dir, no_pid=True))
    assert row["status"] == "no game pid in pids.json"


def test_572_a_dll_that_refuses_the_clock_stops_the_run_and_kills_the_game(tmp_path):
    paths = rig_paths(tmp_path)
    row, rig, _ = run(tmp_path, rig=FakeRig(paths.user_dir, clock_ok=False))
    assert row["status"].startswith("the command DLL") and rig.killed == [4242]


def test_572_a_frozen_date_is_nudged_then_capped(tmp_path):
    paths = rig_paths(tmp_path)
    row, rig, _ = run(tmp_path, rig=FakeRig(paths.user_dir, frozen=True))
    assert row["status"].startswith("wall cap reached") and row["nudges"] >= 1 and rig.killed == [4242]


def test_572_an_old_autosave_is_not_read_as_this_runs_date(tmp_path):
    paths = rig_paths(tmp_path)
    make_save(paths.save_dir / BL.AUTOSAVE, date="1944.1.1.12")     # the last game's
    rig = FakeRig(paths.user_dir)
    row, rig, _ = run(tmp_path, rig=rig)
    assert row["status"] == "ok" and row["end_save_date"] < "1941-01-01"
    assert (tmp_path / "runs" / "ger_1939-llm-s3" / "autosave.before.hoi4").is_file()


def test_572_a_save_whose_seat_is_the_arms_country_is_refused(tmp_path):
    paths = rig_paths(tmp_path)
    make_save(paths.save_dir / "start.hoi4", player="GER")
    with pytest.raises(SP.SaveRefused, match="seat"):
        BL.run_one(SCN, "llm", 1, rig=paths, runs_root=tmp_path / "runs", driver=FakeRig(paths.user_dir),
                   timing=FAST, scorer=fake_score, log=lambda s: None)


def test_572_run_all_skips_what_is_scored_and_orders_seeds_first(tmp_path):
    paths = rig_paths(tmp_path)
    (paths.user_dir / "logs").mkdir(parents=True)
    (paths.user_dir / "logs" / "game.log").write_text("", encoding="utf-8")
    plan = BL.Plan([SCN], arms=("plain", "llm"), seeds=(1, 2))
    seen = []

    class Rig(FakeRig):
        def spawn(self, argv, log):
            seen.append((argv[argv.index("--arm") + 1], argv[argv.index("--continue-save") + 1]))
            self.__init__(paths.user_dir)
            return FakeRig.spawn(self, argv, log)

    BL.run_all(plan, rig=paths, runs_root=tmp_path / "runs", driver=Rig(paths.user_dir), timing=FAST,
               scorer=fake_score, log=lambda s: None)
    assert seen == [("plain", "BENCH_ger_1939_s1.hoi4"), ("llm", "BENCH_ger_1939_s1.hoi4"),
                    ("plain", "BENCH_ger_1939_s2.hoi4"), ("llm", "BENCH_ger_1939_s2.hoi4")]
    seen.clear()
    BL.run_all(plan, rig=paths, runs_root=tmp_path / "runs", driver=Rig(paths.user_dir), timing=FAST,
               scorer=fake_score, log=lambda s: None)
    assert seen == []                                   # every run is scored: nothing to do again


def _row(arm, seed, d_owned, caps=0):
    return {"key": "k", "arm": arm, "seed": seed, "status": "ok", "commit": "abc", "run": f"k-{arm}-{seed}",
            "start": {"owned_states": 10, "controlled_states": 10, "divisions": 1, "mil": 1, "civ": 1,
                      "own_casualties": 0, "enemy_casualties": 0},
            "end": {"owned_states": 10 + d_owned, "controlled_states": 10, "divisions": 1, "mil": 1, "civ": 1,
                    "own_casualties": 0, "enemy_casualties": 0},
            "enemy_capitulations": caps, "own_capitulated": 0, "wars_won": 0}


def test_572_report_shows_mean_sd_range_n_and_the_difference_with_an_interval():
    rows = [_row("plain", 1, 2), _row("plain", 2, 4), _row("plain", 3, 6),
            _row("llm", 1, 10), _row("llm", 2, 12), _row("llm", 3, 14)]
    text = BL.report(rows)
    assert "| owned_states | +12.0, sd 2.0, [+10..+14], n=3 | +4.0, sd 2.0, [+2..+6], n=3 |" in text
    d = BL.difference(BL.stats([10, 12, 14]), BL.stats([2, 4, 6]))
    assert d[0] == pytest.approx(8.0)
    assert d[1] == pytest.approx(8.0 - 2.776 * (8 / 3) ** 0.5, abs=0.01)   # Welch, df = 4
    assert f"+8.0 [{d[1]:+.1f}, {d[2]:+.1f}]" in text


def test_572_one_run_per_arm_gives_no_interval():
    text = BL.report([_row("plain", 1, 2), _row("llm", 1, 10)])
    assert "| owned_states | - |" in text                     # no variance: no difference claimed


def test_572_mixed_commits_are_flagged():
    rows = [_row("plain", 1, 2), _row("llm", 1, 10)]
    rows[1]["commit"] = "def"
    assert "MIXED" in BL.report(rows)


def test_572_capitulations_count_enemies_only(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("x LLMB|v5|evt|tag=POL|kind=2|detail=0\nx LLMB|v5|evt|tag=LUX|kind=2|detail=0\n"
                   "x LLMB|v5|evt|tag=GER|kind=2|detail=0\n", encoding="utf-8")
    got = BL.events_from_log(log, "GER", {"enemies": ["POL"]}, {"enemies": ["FRA"]})
    assert got["enemy_capitulations"] == 1 and got["own_capitulated"] == 1 and got["wars_won"] == 1
    assert BL.events_from_log(tmp_path / "none.log", "GER", {}, {})["enemy_capitulations"] is None


def test_572_the_scenario_file_has_two_scenarios_and_three_arms():
    plan = BL.load_plan()
    assert [s.key for s in plan.scenarios] == ["ger_1939", "sov_1939"] and plan.arms == BL.ARMS
    assert len(plan.seeds) >= 3


def test_572_an_unknown_arm_in_the_scenario_file_is_refused(tmp_path):
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"arms": ["llm", "human"], "scenarios": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="human"):
        BL.load_plan(f)
