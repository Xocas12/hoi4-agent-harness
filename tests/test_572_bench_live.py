"""#572: the live benchmark's whole loop against a fake rig (no game, no model, no input)."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from hoi4_harness import bench_live as BL
from hoi4_harness import save_prep as SP

ROOT = Path(__file__).resolve().parents[1]


def make_save(path: Path, *, player="HAI", date="1939.8.15.12", wars=()) -> Path:
    """A text save; ``wars``: (first, second, first_casualties, second_casualties)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    rel = "".join(f'war_relation={{\n\tfirst="{a}"\n\tsecond="{b}"\n\tfirst_casualties={x}\n'
                  f'\tsecond_casualties={y}\n}}\n' for a, b, x, y in wars)
    path.write_text(
        f'HOI4txt\nplayer="{player}"\ndate="{date}"\nmultiplayer_random_seed=538179775\n'
        'gameplaysettings={\n\tdifficulty="normal"\n\tironman=0\n\thistorical=1\n}\n'
        f'states={{\n}}\ncountries={{\n}}\n{rel}checksum="abc"\n', encoding="utf-8")
    return path


class FakeProc:
    def __init__(self, rig):
        self.rig, self.pid, self.code = rig, 9001, None

    def poll(self):
        if self.code is not None:
            return self.code
        return 0 if (self.rig.game_dead and not self.rig.play_ai_hangs) else None

    def terminate(self):
        self.code = -15
        self.rig.terminated += 1

    def kill(self):
        self.terminate()


class FakeRig:
    """A game that advances `days_per_min` game days per minute of fake time while it runs at
    speed 5 (a third of that below), writes the autosave after a DLL save (late when
    `late_write`), and dies when killed (or at `die_at`). The war with POL ends in 1939-10."""

    def __init__(self, user: Path, *, days_per_min=30, die_at=None, clock_ok=True, frozen=False,
                 no_pid=False, late_write=False, play_ai_hangs=False):
        self.user, self.t = user, 0.0
        self.day = 0.0                    # game days since 1939-08-15
        self.days, self.speed = days_per_min, 5
        self.running = False
        self.game_dead = False
        self.die_at, self.clock_ok, self.frozen, self.no_pid = die_at, clock_ok, frozen, no_pid
        self.late_write, self.pending, self.play_ai_hangs = late_write, False, play_ai_hangs
        self.posts: list[list[str]] = []
        self.killed: list[int] = []
        self.terminated = 0
        self.argv: list[str] = []

    def date(self):
        import datetime as dt

        return dt.date(1939, 8, 15) + dt.timedelta(days=int(self.day))

    def spawn(self, argv, log):
        self.argv = argv
        session = Path(argv[argv.index("--runs") + 1]) / "play-hai-vs-ger"
        if not self.no_pid:
            session.mkdir(parents=True, exist_ok=True)
            (session / "pids.json").write_text(json.dumps([{"pid": 4242, "status": "live"}]),
                                               encoding="utf-8")
        return FakeProc(self)

    def _write(self):
        d = self.date()
        wars = [("GER", "POL", 900, 4000)] if (1939, 9) <= (d.year, d.month) < (1939, 10) else []
        wars += [("GER", "FRA", 300, 200)] if (d.year, d.month) >= (1940, 1) else []
        path = make_save(self.user / "save games" / BL.AUTOSAVE, date=f"{d.year}.{d.month}.{d.day}.12",
                         wars=wars)
        # Stamped with the fake clock: real writes a few ms apart can share a file time on
        # Windows, which fresh_save reads as no new save (#734).
        self.writes = getattr(self, "writes", 0) + 1
        ns = 1_800_000_000_000_000_000 + self.writes * 1_000_000_000
        os.utime(path, ns=(ns, ns))

    def clock(self, *, session, dll, user_dir, args):
        self.posts.append(list(args))
        if not self.clock_ok:
            return False
        if args[0] == "resume":
            self.running = True
        elif args[0] == "pause":
            self.running = False
        elif args[0] == "speed":
            self.speed = int(args[1])
        elif args[0] == "save":
            if self.late_write:
                self.pending = 0.001
            else:
                self._write()
        return True

    def alive(self, pid):
        return not self.game_dead

    def games_since(self, wall):
        return [777] if self.no_pid else []

    def kill(self, pid):
        self.killed.append(pid)
        self.game_dead = True

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds
        if self.pending:
            self.pending += seconds        # the game writes the file a few seconds after the ack
            if self.pending > 4:
                self.pending = False
                self._write()
        if self.running and not self.frozen and not self.game_dead:
            self.day += seconds / 60 * self.days * (1 if self.speed >= 5 else 1 / 3)
        if self.die_at is not None and (self.date().year, self.date().month) >= self.die_at:
            self.game_dead = True


def fake_score(path: Path, tag: str, also=()) -> dict:
    text = Path(path).read_text(encoding="utf-8")
    date = SP.header(text).get("date", "")
    later = not date.startswith("1939.8")
    at_war = sorted(set(re.findall(r'second="(\w+)"', text)))
    return {"date": date, "owned_states": 10 + (5 if later else 0),
            "controlled_states": 10 + (7 if later else 0),
            "divisions": 50, "civ": 30, "mil": 20 + (4 if later else 0), "capitulated": False,
            "enemies": at_war,
            "fought": {t: ("gone" if t == "POL" else "standing") for t in also}}


def rig_paths(tmp_path: Path) -> BL.RigPaths:
    user = tmp_path / "rig" / "user"
    make_save(user / "save games" / "start.hoi4")
    (tmp_path / "llmb_cmd.dll").write_bytes(b"MZ")
    (user / "logs").mkdir(parents=True, exist_ok=True)
    (user / "logs" / "game.log").write_text("", encoding="utf-8")
    return BL.RigPaths(user_dir=user, dll=tmp_path / "llmb_cmd.dll")


SCN = BL.Scenario(key="ger_1939", save="start.hoi4", llm="GER", end_date="1940-06-01", historical=False)
FAST = BL.Timing(gate_s=90, pid_wait_s=60, poll_s=60, stall_s=600, run_cap_s=40_000, exit_wait_s=10)


def run(tmp_path, rig=None, arm="llm", seed=3, scn=SCN, timing=FAST):
    paths = rig_paths(tmp_path)
    rig = rig or FakeRig(paths.user_dir)
    rig.user = paths.user_dir
    row = BL.run_one(scn, arm, seed, rig=paths, runs_root=tmp_path / "runs", driver=rig, timing=timing,
                     scorer=fake_score, log=lambda s: None)
    return row, rig, paths


def test_572_one_run_plays_to_the_end_date_and_scores(tmp_path):
    row, rig, paths = run(tmp_path)
    assert row["status"] == "ok" and row["end_save_date"] >= "1940-06-01"
    assert rig.posts[0] == ["resume"] and rig.posts[1] == ["speed", "5"]
    assert ["speed", "3"] in rig.posts                       # slowed near the end
    assert rig.posts[-2:] == [["pause"], ["save"]]          # pause, a last autosave, then the kill
    assert rig.killed == [4242]
    start = (tmp_path / "runs" / "ger_1939-llm-s3" / "start.hoi4").read_text(encoding="utf-8")
    assert "multiplayer_random_seed=3" in start and "\thistorical=0" in start
    assert len(BL.read_results(tmp_path / "runs")) == 1


def test_572_the_run_stops_within_a_few_days_of_the_end_date(tmp_path):
    row, _rig, _ = run(tmp_path / "slowed")
    assert 0 <= row["overshoot_days"] <= 7
    unslowed = BL.Timing(**{**FAST.__dict__, "near_days": 0})   # one 60 s poll is 30 game days
    row2, _rig, _ = run(tmp_path / "unslowed", timing=unslowed)
    assert row2["overshoot_days"] > row["overshoot_days"]


def test_572_a_late_autosave_is_waited_for_not_read_stale(tmp_path):
    paths = rig_paths(tmp_path)
    row, rig, _ = run(tmp_path, rig=FakeRig(paths.user_dir, late_write=True))
    assert row["status"] == "ok" and row["end_save_date"] >= "1940-06-01"
    assert "end_save_note" not in row                         # the paused save itself was copied
    assert 0 <= row["overshoot_days"] <= 7                    # each poll read that poll's save


def test_572_war_outcomes_come_from_the_saves_not_the_log(tmp_path):
    row, _rig, _ = run(tmp_path)                              # game.log is empty, as in the plain arm
    assert row["enemies_fought"] == ["FRA", "POL"]
    assert row["enemy_capitulations"] == 1 and row["capitulated_enemies"] == ["POL"]
    assert row["wars_won"] == 1                               # POL gone and no longer at war
    assert row["own_casualties"] == 1200 and row["enemy_casualties"] == 4200   # POL's war kept


def test_572_play_ai_gets_the_arm_the_save_and_the_harness_clock(tmp_path):
    for arm in BL.ARMS:
        _row, rig, _ = run(tmp_path / arm, arm=arm)
        a = rig.argv
        assert a[a.index("--arm") + 1] == arm
        assert a[a.index("--continue-save") + 1] == "BENCH_ger_1939_s3.hoi4"
        assert a[a.index("--clock") + 1] == "harness" and "--command-dll" in a
        assert a[a.index("--me") + 1] == "HAI" and a[a.index("--ai") + 1] == "GER"
        assert Path(a[a.index("--runs") + 1]).is_absolute()


def test_572_the_module_has_no_input_path():
    src = (ROOT / "src" / "hoi4_harness" / "bench_live.py").read_text(encoding="utf-8")
    assert not re.search(r"input_driver|pyautogui|keysend|SendInput|\.click\(|press_key|GameRestarter", src)


def test_572_real_rig_reads_the_process_list_as_pid_and_time(monkeypatch):
    from hoi4_harness import session_pids

    monkeypatch.setattr(session_pids, "list_processes", lambda *a, **k: [(4242, 100.0), (5, 50.0)])
    rig = BL.RealRig()
    assert rig.alive(4242) and not rig.alive(1)
    assert rig.games_since(90.0) == [4242]


def test_572_a_game_that_dies_early_is_not_scored(tmp_path):
    paths = rig_paths(tmp_path)
    row, rig, _ = run(tmp_path, rig=FakeRig(paths.user_dir, die_at=(1940, 1)))
    assert row["status"].startswith("the game exited") and "end" not in row
    assert "ger_1939-llm-s3 (the game exited" in BL.report(BL.read_results(tmp_path / "runs"))


def test_572_no_game_pid_ends_the_run_and_kills_a_stray_game(tmp_path):
    paths = rig_paths(tmp_path)
    row, rig, _ = run(tmp_path, rig=FakeRig(paths.user_dir, no_pid=True))
    assert row["status"] == "no game pid in pids.json" and rig.killed == [777]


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
    row, rig, _ = run(tmp_path, rig=FakeRig(paths.user_dir))
    assert row["status"] == "ok" and row["end_save_date"] < "1941-01-01"
    assert (tmp_path / "runs" / "ger_1939-llm-s3" / "autosave.before.hoi4").is_file()


def test_572_a_save_whose_seat_is_the_arms_country_is_a_row_not_a_crash(tmp_path):
    paths = rig_paths(tmp_path)
    make_save(paths.save_dir / "start.hoi4", player="GER")
    row = BL.run_one(SCN, "llm", 1, rig=paths, runs_root=tmp_path / "runs", driver=FakeRig(paths.user_dir),
                     timing=FAST, scorer=fake_score, log=lambda s: None)
    assert row["status"].startswith("start save:") and "seat" in row["status"]


class _Fresh(FakeRig):
    """A new game for each run."""

    def __init__(self, paths, **kw):
        super().__init__(paths.user_dir, **kw)
        self.paths, self.kw, self.seen = paths, kw, []

    def spawn(self, argv, log):
        seen = self.seen
        FakeRig.__init__(self, self.paths.user_dir, **self.kw)
        self.paths, self.seen = self.paths, seen
        seen.append((argv[argv.index("--arm") + 1], argv[argv.index("--continue-save") + 1]))
        return FakeRig.spawn(self, argv, log)


def test_572_a_scorer_error_is_a_row_and_the_night_goes_on(tmp_path):
    paths = rig_paths(tmp_path)

    def broken(path, tag, also=()):
        raise ValueError("binary save")

    plan = BL.Plan([SCN], arms=("plain", "llm"), seeds=(1,))
    rows = BL.run_all(plan, rig=paths, runs_root=tmp_path / "runs", driver=_Fresh(paths), timing=FAST,
                      scorer=broken, log=lambda s: None)
    assert [r["status"] for r in rows] == ["scoring failed: ValueError: binary save"] * 2


def test_572_a_play_ai_that_does_not_exit_stops_the_night(tmp_path):
    paths = rig_paths(tmp_path)
    plan = BL.Plan([SCN], arms=("plain", "llm"), seeds=(1, 2))
    rig = _Fresh(paths, play_ai_hangs=True)
    rows = BL.run_all(plan, rig=paths, runs_root=tmp_path / "runs", driver=rig, timing=FAST,
                      scorer=fake_score, log=lambda s: None)
    assert len(rig.seen) == 1 and rows[-1]["status"].startswith("stopped:") and rig.terminated == 1


def test_572_run_all_skips_what_is_scored_and_orders_seeds_first(tmp_path):
    paths = rig_paths(tmp_path)
    plan = BL.Plan([SCN], arms=("plain", "llm"), seeds=(1, 2))
    rig = _Fresh(paths)
    BL.run_all(plan, rig=paths, runs_root=tmp_path / "runs", driver=rig, timing=FAST,
               scorer=fake_score, log=lambda s: None)
    assert rig.seen == [("plain", "BENCH_ger_1939_s1.hoi4"), ("llm", "BENCH_ger_1939_s1.hoi4"),
                        ("plain", "BENCH_ger_1939_s2.hoi4"), ("llm", "BENCH_ger_1939_s2.hoi4")]
    rig.seen.clear()
    BL.run_all(plan, rig=paths, runs_root=tmp_path / "runs", driver=rig, timing=FAST,
               scorer=fake_score, log=lambda s: None)
    assert rig.seen == []                                   # every run is scored: nothing to do again


def _row(arm, seed, d_owned, caps=0):
    return {"key": "k", "arm": arm, "seed": seed, "status": "ok", "commit": "abc", "run": f"k-{arm}-{seed}",
            "start": {"owned_states": 10, "controlled_states": 10, "divisions": 1, "mil": 1, "civ": 1},
            "end": {"owned_states": 10 + d_owned, "controlled_states": 10, "divisions": 1, "mil": 1,
                    "civ": 1},
            "enemy_capitulations": caps, "own_capitulated": 0, "wars_won": 0, "own_casualties": 0,
            "enemy_casualties": 0}


def test_572_report_shows_mean_sd_range_n_and_the_difference_with_an_interval():
    rows = [_row("plain", 1, 2), _row("plain", 2, 4), _row("plain", 3, 6),
            _row("llm", 1, 10), _row("llm", 2, 12), _row("llm", 3, 14)]
    text = BL.report(rows)
    assert "| owned_states | +12.0, sd 2.0, [+10..+14], n=3 | +4.0, sd 2.0, [+2..+6], n=3 |" in text
    d = BL.difference(BL.stats([10, 12, 14]), BL.stats([2, 4, 6]))
    assert d[0] == pytest.approx(8.0)
    assert d[1] == pytest.approx(8.0 - 2.776 * (8 / 3) ** 0.5, abs=0.01)   # Welch, df = 4
    assert f"+8.0 [{d[1]:+.1f}, {d[2]:+.1f}]" in text


def test_572_a_fractional_df_takes_the_wider_quantile():
    assert BL.t95(4.1) == 2.776 and BL.t95(11.5) == 2.201 and BL.t95(35) == 2.042


def test_572_one_run_per_arm_or_no_spread_gives_no_interval():
    text = BL.report([_row("plain", 1, 2), _row("llm", 1, 10)])
    assert "| owned_states | - |" in text                     # no variance: no difference claimed
    assert BL.difference(BL.stats([3, 3]), BL.stats([1, 1])) is None


def test_572_mixed_commits_are_flagged():
    rows = [_row("plain", 1, 2), _row("llm", 1, 10)]
    rows[1]["commit"] = "def"
    assert "MIXED" in BL.report(rows)


def test_572_war_tracker_keeps_a_war_that_ended(tmp_path):
    w = BL.WarTracker("GER")
    w.update(make_save(tmp_path / "a.hoi4", wars=[("GER", "POL", 100, 900)]))
    w.update(make_save(tmp_path / "b.hoi4", wars=[("POL", "GER", 1000, 150)]))   # either side first
    w.update(make_save(tmp_path / "c.hoi4", wars=[("GER", "POL", 50, 500)]))   # a lower reading
    w.update(make_save(tmp_path / "d.hoi4"))
    assert w.ever == {"POL"} and w.casualties["POL"] == (150, 1000) and w.last == set()


def test_572_the_scenario_file_has_two_scenarios_and_three_arms():
    plan = BL.load_plan()
    assert [s.key for s in plan.scenarios] == ["ger_1939", "sov_1939"] and plan.arms == BL.ARMS
    assert len(plan.seeds) >= 3


def test_572_an_unknown_arm_in_the_scenario_file_is_refused(tmp_path):
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"arms": ["llm", "human"], "scenarios": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="human"):
        BL.load_plan(f)


def test_572_fresh_save_returns_only_once_the_new_file_is_there(tmp_path):
    paths = rig_paths(tmp_path)
    rig = FakeRig(paths.user_dir, late_write=True)
    rig._write()                                              # an older autosave, 1939-08-15
    rig.day = 100                                             # the game is now at 1939-11-23
    clock = dict(session=tmp_path / "run", dll=tmp_path / "d.dll", user_dir=paths.user_dir)
    assert BL.fresh_save(rig, clock, paths.save_dir / BL.AUTOSAVE, wait_s=30)
    assert BL._date_of(paths.save_dir / BL.AUTOSAVE) == "1939-11-23"
    rig.clock_ok = False
    assert not BL.fresh_save(rig, clock, paths.save_dir / BL.AUTOSAVE, wait_s=30)


def test_572_fought_countries_are_read_from_their_own_blocks_past_any_cap():
    tags = [f"T{i:02d}" for i in range(25)]                  # more than read_world's 16
    cap = "\t\t\tcapitulated=yes\n"
    body = "".join(f"\t{t}={{\n\t\tdiplomacy={{\n{cap if t == 'T03' else ''}\t\t}}\n\t}}\n" for t in tags)
    text = f'HOI4txt\ndate="1940.1.1.1"\ncountries={{\n{body}}}\n'
    owned = {t: 1 for t in tags if t != "T05"}
    got = BL.fought_status(text, owned, tags + ["ZZZ"])
    assert got["T03"] == "capitulated" and got["T05"] == "gone" and got["T24"] == "standing"
    assert got["ZZZ"] == "gone"                               # owns nothing: no state, no country
    assert sum(v == "standing" for v in got.values()) == 23


def test_572_a_stop_is_listed_once_and_not_counted_as_a_run(tmp_path):
    paths = rig_paths(tmp_path)
    plan = BL.Plan([SCN], arms=("plain",), seeds=(1, 2))
    BL.run_all(plan, rig=paths, runs_root=tmp_path / "runs", driver=_Fresh(paths, play_ai_hangs=True),
               timing=FAST, scorer=fake_score, log=lambda s: None)
    text = BL.report(BL.read_results(tmp_path / "runs"))
    assert "1 scored run(s) of 1;" in text and "STOPPED after ger_1939-plain-s1" in text


def test_572_a_bug_in_a_run_is_not_hidden_behind_the_stop(tmp_path):
    paths = rig_paths(tmp_path)
    rig = FakeRig(paths.user_dir, play_ai_hangs=True)

    def bad_clock(**kw):
        raise RuntimeError("a bug")

    rig.clock = bad_clock
    with pytest.raises(RuntimeError, match="a bug"):
        BL.run_one(SCN, "plain", 1, rig=paths, runs_root=tmp_path / "runs", driver=rig, timing=FAST,
                   scorer=fake_score, log=lambda s: None)


def test_572_the_real_clock_is_hoi4_harness_clock_on_the_session(monkeypatch, tmp_path):
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(BL.subprocess, "run", run)
    assert BL.RealRig().clock(session=tmp_path / "s", dll=tmp_path / "d.dll", user_dir=tmp_path / "u",
                              args=["speed", "3"])
    cmd = seen[0]
    assert cmd[1:6] == ["-m", "hoi4_harness.cli", "clock", "speed", "3"]
    assert cmd[cmd.index("--run") + 1] == str(tmp_path / "s")


def test_572_hoi4_harness_bench_live_reaches_the_module(capsys, tmp_path):
    from hoi4_harness import cli

    code = cli.main(["bench-live", "report", "--runs", str(tmp_path)])
    assert code == 0 and "# Live benchmark" in capsys.readouterr().out
