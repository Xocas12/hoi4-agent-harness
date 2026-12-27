"""#734: bench-live's front micro arms, front measures, seed-paired report and shared-rig gate.
Fake rig of test_572 (no game, no model, no input)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import bench_live as BL
from test_572_bench_live import FAST, SCN, FakeRig, fake_score, make_save, rig_paths

TOLD = BL.Scenario(key="ger_1939", save="start.hoi4", llm="GER", end_date="1940-06-01",
                   historical=False, tell="Your job is the fronts.")


def run(tmp_path, arm, *, rig=None, scn=TOLD, timing=FAST):
    paths = rig_paths(tmp_path)
    rig = rig or FakeRig(paths.user_dir)
    rig.user = paths.user_dir
    logs: list[str] = []
    row = BL.run_one(scn, arm, 1, rig=paths, runs_root=tmp_path / "runs", driver=rig, timing=timing,
                     scorer=fake_score, log=logs.append)
    return row, rig, paths, logs


# --- (a) the arms ---------------------------------------------------------------------------------

def test_734_micro_and_steer_are_the_model_with_only_the_fronts_and_the_same_instructions(tmp_path):
    seen = {}
    for arm in ("micro", "steer", "plain"):
        row, rig, _, _ = run(tmp_path / arm, arm)
        assert row["status"] == "ok"
        seen[arm] = rig.argv
    a = seen["micro"]
    assert a[a.index("--arm") + 1] == "llm"
    assert a[a.index("--control") + 1] == "general,strategy=ai,micro=command"
    assert a[a.index("--tell") + 1] == "GER:Your job is the fronts."
    b = seen["steer"]
    assert b[b.index("--arm") + 1] == "llm" and b[b.index("--control") + 1] == "general,strategy=ai"
    assert b[b.index("--tell") + 1] == a[a.index("--tell") + 1]
    c = seen["plain"]
    # #1046: an arm without a profile names play-ai's old default, not the new one
    assert c[c.index("--arm") + 1] == "plain" and "--tell" not in c
    assert c[c.index("--control") + 1] == BL.PINNED_CONTROL == "commander"


def test_734_the_micro_scenario_file_loads_with_its_three_arms():
    plan = BL.load_plan(Path(BL.__file__).parent / "data" / "bench_micro.json")
    assert plan.arms == ("micro", "steer", "plain")
    assert all(s.tell and s.llm == "GER" for s in plan.scenarios)


# --- (b) the front measures -----------------------------------------------------------------------

def test_734_casualties_count_only_what_fell_during_the_run(tmp_path):
    start = make_save(tmp_path / "start.hoi4", wars=[("GER", "SOV", 900, 4000)])
    mid = make_save(tmp_path / "mid.hoi4", wars=[("GER", "SOV", 1300, 5100), ("GER", "ENG", 50, 10)])
    end = make_save(tmp_path / "end.hoi4", wars=[("GER", "SOV", 1500, 6000), ("GER", "ENG", 70, 30)])
    wars = BL.WarTracker("GER")
    wars.baseline(start)
    for save in (start, mid, end):
        wars.update(save)
    got = BL.outcome("GER", {}, {"enemies": ["SOV", "ENG"]}, wars)
    assert got["own_casualties"] == 600 + 70 and got["enemy_casualties"] == 2000 + 30
    assert got["casualty_ratio"] == round(2030 / 670, 3)
    none = BL.WarTracker("GER")
    assert BL.outcome("GER", {}, {}, none)["casualty_ratio"] is None


def test_734_pockets_are_read_every_n_game_days_and_at_the_end_with_their_highest():
    reads = []

    def fake(path, tag, layer):
        reads.append(path.name)
        return {"a": (0, 2), "b": (3, 9), "c": (1, 4), "end": (1, 5)}[path.name]

    tr = BL.FrontTracker("GER", every_days=15, read=fake, layer=object())
    tr.update(Path("a"), "1942-07-19")
    tr.update(Path("x"), "1942-07-25")                  # 6 days on: not read
    tr.update(Path("b"), "1942-08-03")
    tr.update(Path("c"), "1942-08-20")
    tr.update(Path("end"), "1942-08-22", force=True)
    assert reads == ["a", "b", "c", "end"]
    assert tr.result() == {"own_cut_off": 1, "enemy_cut_off": 5, "own_cut_off_max": 3,
                           "enemy_cut_off_max": 9, "front_reads": 4}
    bad = BL.FrontTracker("GER", read=fake, layer=None, game_dir=None)
    bad.update(Path("a"), "1942-07-19")
    assert bad.result() == {"front_note": "no map: the install was not named or could not be read"}


def test_734_ground_is_counted_by_province(monkeypatch, tmp_path):
    import hoi4_harness.world as W

    class World:
        date, enemies = "1942.7.19.0", {"SOV"}
        states = {1: SimpleNamespace(owner="GER", controller=None)}
        countries = {"GER": SimpleNamespace(divisions=[1, 2], capitulated=False)}

        def factories(self, tag):
            return {"civ": 1, "mil": 2}

        def controller_of(self, p, layer):
            return "GER" if p in (10, 11) else "SOV"

    layer = SimpleNamespace(provinces={10: SimpleNamespace(kind="land"), 11: SimpleNamespace(kind="land"),
                                       12: SimpleNamespace(kind="land"), 13: SimpleNamespace(kind="sea")})
    monkeypatch.setattr(W, "read_world", lambda path, tag, layer=None: World())
    got = BL.score_save(tmp_path / "x.hoi4", "GER", layer=layer)
    assert got["controlled_provinces"] == 2 and got["controlled_states"] == 1
    assert "controlled_provinces" not in BL.score_save(tmp_path / "x.hoi4", "GER")
    assert "controlled_provinces" in BL.DELTA_METRICS
    assert {"casualty_ratio", "own_cut_off", "enemy_cut_off_max"} <= set(BL.END_METRICS)


# --- (c) the seed-paired report -------------------------------------------------------------------

def _row(arm, seed, provinces):
    return {"key": "ger_1942", "arm": arm, "seed": seed, "status": "ok", "commit": "abc",
            "run": f"ger_1942-{arm}-s{seed}", "start": {"controlled_provinces": 100},
            "end": {"controlled_provinces": provinces}}


def test_734_the_report_pairs_the_arms_seed_by_seed():
    rows = [_row("micro", 1, 110), _row("steer", 1, 104), _row("plain", 1, 100),
            _row("micro", 2, 103), _row("steer", 2, 105), _row("plain", 2, 101),
            _row("micro", 3, 108), _row("steer", 3, 100), _row("plain", 3, 99)]
    diffs, st = BL.paired(rows, "micro", "steer", "controlled_provinces")
    assert diffs == [6.0, -2.0, 8.0] and st.n == 3
    text = BL.report(rows)
    assert "Paired by seed" in text and "| micro - steer | micro - plain | steer - plain |" in text
    line = [x for x in text.splitlines() if x.startswith("| controlled_provinces |")][-1]
    assert "+4.0 [" in line and "(n=3, 2/0/1)" in line
    # the arms are listed in the per-arm table too
    assert "| metric | plain | micro | steer |" in text


# --- (d) the shared-rig gate ----------------------------------------------------------------------

class SharedRig(FakeRig):
    """A rig where another session's game runs for ``busy_polls`` looks."""

    def __init__(self, user, busy_polls):
        super().__init__(user)
        self.busy_polls, self.looks = busy_polls, 0

    def games(self):
        self.looks += 1
        if self.busy_polls is None or self.looks <= self.busy_polls:
            return [5150]
        return [4242] if self.argv else []


def test_734_a_run_waits_for_another_sessions_game_and_never_touches_its_autosave(tmp_path):
    paths = rig_paths(tmp_path)
    auto = paths.user_dir / "save games" / BL.AUTOSAVE
    make_save(auto, date="1944.1.1.1")
    rig = SharedRig(paths.user_dir, busy_polls=None)
    timing = BL.Timing(**{**FAST.__dict__, "rig_wait_s": 300, "rig_poll_s": 60})
    row, rig, _, logs = run(tmp_path, "micro", rig=rig, timing=timing)
    assert row["status"].startswith("the rig was busy") and rig.argv == []
    assert auto.read_text(encoding="utf-8").count('date="1944.1.1.1"') == 1   # left where it was
    assert any("did not start is running (pid 5150)" in line for line in logs)
    paths2 = rig_paths(tmp_path / "b")
    rig2 = SharedRig(paths2.user_dir, busy_polls=2)
    row2, rig2, _, _ = run(tmp_path / "b", "micro", rig=rig2, timing=timing)
    assert row2["status"] == "ok" and rig2.argv
    assert rig2.looks >= 4                               # waited, then looked again before launching


def test_734_a_game_that_appears_right_before_the_launch_stops_the_run(tmp_path):
    paths = rig_paths(tmp_path)

    class Late(SharedRig):
        def games(self):
            self.looks += 1
            return [] if self.looks == 1 else [6160]

    rig = Late(paths.user_dir, busy_polls=0)
    row, rig, _, _ = run(tmp_path, "steer", rig=rig)
    assert row["status"].startswith("the rig was busy at launch") and rig.argv == []


def test_734_the_old_arms_are_unchanged(tmp_path):
    row, rig, _, _ = run(tmp_path, "llm", scn=SCN)
    a = rig.argv
    assert row["status"] == "ok" and a[a.index("--arm") + 1] == "llm"
    assert a[a.index("--control") + 1] == "commander"     # #1046: the old default, named


def test_734_the_first_resume_is_asked_again_while_the_save_loads(tmp_path):
    paths = rig_paths(tmp_path)

    class Loading(FakeRig):
        """The DLL refuses the clock for the first three asks (the 1942 save still loading)."""

        def __init__(self, user):
            super().__init__(user)
            self.refusals = 3

        def clock(self, *, session, dll, user_dir, args):
            if args[0] == "resume" and self.refusals:
                self.refusals -= 1
                self.posts.append(list(args))
                return False
            return super().clock(session=session, dll=dll, user_dir=user_dir, args=args)

    row, rig, _, _ = run(tmp_path, "micro", rig=Loading(paths.user_dir))
    assert row["status"] == "ok" and row["clock_retries"] == 3 and rig.killed == [4242]
    never = BL.Timing(**{**FAST.__dict__, "clock_wait_s": 60})
    paths2 = rig_paths(tmp_path / "b")
    row2, rig2, _, _ = run(tmp_path / "b", "micro", rig=FakeRig(paths2.user_dir, clock_ok=False),
                           timing=never)
    assert row2["status"].startswith("the command DLL did not take") and rig2.killed == [4242]


def test_734_a_retried_run_does_not_read_the_last_attempts_game_pid(tmp_path):
    import json

    session = tmp_path / "runs" / "ger_1939-micro-s1" / "session" / "play-hai-vs-ger"
    session.mkdir(parents=True)
    (session / "pids.json").write_text(json.dumps([{"pid": 1111, "status": "live"}]), encoding="utf-8")
    row, rig, _, _ = run(tmp_path, "micro")
    assert row["status"] == "ok" and row["game_pid"] == 4242 and rig.killed == [4242]
    assert list((tmp_path / "runs" / "ger_1939-micro-s1").glob("pids.before-*.json"))


def test_734_the_rig_lock_is_taken_for_one_arm_and_dropped_after_the_tidy_up(tmp_path):
    paths = rig_paths(tmp_path)
    lock = BL.lock_path(paths)
    rig = FakeRig(paths.user_dir)
    seen = {}

    real_spawn = rig.spawn

    def spawn(argv, log):
        seen["during"] = lock.read_text(encoding="utf-8")
        return real_spawn(argv, log)

    rig.spawn = spawn
    row = BL.run_one(TOLD, "micro", 1, rig=paths, runs_root=tmp_path / "runs", driver=rig, timing=FAST,
                     scorer=fake_score, log=lambda s: None, lock=True)
    assert row["status"] == "ok" and seen["during"].startswith("micro ") and not lock.exists()


def test_734_a_held_lock_is_waited_for_and_nothing_is_touched(tmp_path):
    paths = rig_paths(tmp_path)
    lock = BL.lock_path(paths)
    lock.write_text("focus 2026-12-26T18:00 play-ai 1\n", encoding="utf-8")
    auto = paths.user_dir / "save games" / BL.AUTOSAVE
    make_save(auto, date="1944.1.1.1")
    rig = FakeRig(paths.user_dir)
    timing = BL.Timing(**{**FAST.__dict__, "rig_wait_s": 120, "rig_poll_s": 60})
    logs = []
    row = BL.run_one(TOLD, "micro", 1, rig=paths, runs_root=tmp_path / "runs", driver=rig, timing=timing,
                     scorer=fake_score, log=logs.append, lock=True)
    assert row["status"] == "the rig lock was held by another session" and rig.argv == []
    assert lock.read_text(encoding="utf-8").startswith("focus") and auto.is_file()
    assert any("the rig is locked (focus" in line for line in logs)


def test_734_the_lock_stays_free_between_arms_so_a_waiting_session_gets_a_turn(tmp_path):
    from test_572_bench_live import _Fresh

    paths = rig_paths(tmp_path)
    lock = BL.lock_path(paths)

    class Peer(_Fresh):
        """Another session that polls for the lock and takes it for two of its own polls."""
        took, held = 0, 0

        def sleep(self, seconds):
            if self.held:
                self.held -= 1
                if not self.held:
                    lock.unlink()
            elif self.seen and not self.took and not lock.exists():
                lock.write_text("focus 2026-12-26T20:00 play-ai 9\n", encoding="utf-8")
                type(self).took, self.held = 1, 2
            super().sleep(seconds)

    plan = BL.Plan([TOLD], arms=("micro", "plain"), seeds=(1,))
    rig = Peer(paths)
    logs = []
    rows = BL.run_all(plan, rig=paths, runs_root=tmp_path / "runs", driver=rig, timing=FAST,
                      scorer=fake_score, log=logs.append, lock=True)
    assert [r["status"] for r in rows] == ["ok", "ok"] and Peer.took == 1
    assert any("the rig is locked (focus" in line for line in logs)
    assert not lock.exists()


def test_734_a_casualty_ratio_is_reported_with_two_decimals():
    rows = [{"key": "ger_1942", "arm": arm, "seed": seed, "status": "ok", "commit": "abc",
             "run": f"ger_1942-{arm}-s{seed}", "start": {}, "end": {}, "casualty_ratio": ratio}
            for arm, seed, ratio in (("micro", 1, 0.94), ("plain", 1, 0.81),
                                     ("micro", 2, 0.90), ("plain", 2, 0.85))]
    text = BL.report(rows)
    lines = [x for x in text.splitlines() if x.startswith("| casualty_ratio |")]
    assert lines and "+0.92, sd 0.03, [+0.9..+0.9], n=2" in lines[0], lines
    assert "+0.09 [" in lines[-1] and "(n=2, 2/0/0)" in lines[-1], lines


def test_734_a_fast_arm_stops_within_a_few_days_of_the_end_date(tmp_path):
    # The plain arm runs fastest (no model). Here it keeps 30 game days a minute near the end, so
    # a fixed 15 s poll is 7 days; the polls are shortened from the pace measured.
    def overshoot(sub, **kw):
        timing = BL.Timing(**{**FAST.__dict__, "near_speed": 5, "near_days": 45, **kw})
        paths = rig_paths(tmp_path / sub)
        rig = FakeRig(paths.user_dir, days_per_min=30)
        rig.user = paths.user_dir
        row = BL.run_one(SCN, "plain", 1, rig=paths, runs_root=tmp_path / sub / "runs", driver=rig,
                         timing=timing, scorer=fake_score, log=lambda s: None)
        assert row["status"] == "ok"
        return row["overshoot_days"]

    paced = overshoot("paced")
    fixed = overshoot("fixed", min_poll_s=15.0)     # no shortening: the old 15 s polls
    assert 0 <= paced <= 5 and fixed > paced, (paced, fixed)
