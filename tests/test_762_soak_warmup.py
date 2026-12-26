"""#762: a soak leg runs at speed 1 until the live channels are ready, and samples its pace.

The rig is test_654_soak's Game; here it also runs slower at speed 1, writes the live channel's
``ready`` row some seconds after the game first runs, and has CPU counters.
"""

from __future__ import annotations

import dataclasses
import json

from hoi4_harness import soak as SK
from hoi4_harness import speed5
from test_654_soak import FAST, PLAN, Game, make

WARM = dataclasses.replace(FAST, warm_s=240.0, warm_poll_s=5.0)


class ChannelGame(Game):
    """A game whose live channel is ready ``ready_after`` seconds after it first runs, with
    ``queued`` orders waiting until ``queue_out`` seconds; speed 1 is a tenth of speed 5."""

    def __init__(self, *a, ready_after=100.0, queued=0, queue_out=0.0, others=2.0, **kw):
        super().__init__(*a, **kw)
        self.full, self.ready_after, self.queued, self.queue_out = self.rate, ready_after, queued, queue_out
        self.ran_at: float | None = None
        self.speeds: list[tuple[str, float]] = []           # (speed asked, the game day it was asked at)
        self.game_cpu = self.busy_cpu = 0.0
        self.others = others
        self.ready_rows = 0

    def spawn(self, argv, log):
        proc = super().spawn(argv, log)
        self.ran_at = None
        return proc

    def clock(self, *, session, dll, user_dir, args):
        ok = super().clock(session=session, dll=dll, user_dir=user_dir, args=args)
        if ok and args[0] == "speed":
            self.rate = self.full * (0.1 if args[1] == "1" else 1.0)
            self.speeds.append((args[1], self.day))
        if ok and args[0] == "resume" and self.running and self.ran_at is None:
            self.ran_at = self.t
        return ok

    def sleep(self, seconds):
        super().sleep(seconds)
        if self.running and not self.dead:
            self.game_cpu += 0.9 * seconds
            self.busy_cpu += (0.9 + self.others) * seconds
        if self.session is None or self.ran_at is None or self.ready_after is None:
            return
        folder = self.session / "ger"
        folder.mkdir(parents=True, exist_ok=True)
        since = self.t - self.ran_at
        if since >= self.ready_after and self.ready_rows < len(self.spawned):
            self.ready_rows += 1
            with (folder / "memchannel.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"kind": "ready", "tag": "GER"}) + "\n")
        waiting = self.queued if since < self.queue_out else 0
        (folder / "live_queue.jsonl").write_text(
            "".join(json.dumps({"id": i}) + "\n" for i in range(waiting)), encoding="utf-8")

    def cpu(self, pid):
        return self.game_cpu, self.busy_cpu, 16


def warm_soak(tmp_path, timing=WARM, **kw):
    import test_654_soak as T

    real = T.Game
    T.Game = ChannelGame                 # make() builds the rig's game from the module's class
    try:
        return make(tmp_path, timing=timing, **kw)
    finally:
        T.Game = real


# --- (a) speed 1 until the channel is ready ------------------------------------------------------

def test_762_a_leg_runs_at_speed_1_until_the_live_channel_is_ready(tmp_path):
    soak, game, said = warm_soak(tmp_path, ready_after=100.0)
    state = soak.run()
    assert state["status"] == SK.DONE
    leg = state["legs"][0]
    assert game.posts[:2] == [["resume"], ["speed", "1"]]
    assert [s for s, _day in game.speeds] == ["1", "5"]
    assert 100 <= leg["warm_s"] <= 110 and leg["warm_why"] == "every live channel ready"
    # the game days that passed before the channel was ready: a tenth of what speed 5 would run
    assert game.speeds[1][1] <= 100 / 60 * 30 * 0.1 + 1
    assert any("speed 5 after" in line and "every live channel ready" in line for line in said)
    assert "leg 1 1" in soak.report() and "(every live channel ready)" in soak.report()


def test_762_negative_without_a_warm_up_the_leg_is_at_speed_5_at_once(tmp_path):
    soak, game, _said = warm_soak(tmp_path, timing=FAST, ready_after=100.0)
    state = soak.run()
    assert game.posts[:2] == [["resume"], ["speed", "5"]]
    assert "warm_s" not in state["legs"][0] and [s for s, _d in game.speeds] == ["5"]


def test_762_orders_still_queued_do_not_keep_it_at_speed_1_and_the_bound_ends_the_wait(tmp_path):
    # an order goes out per game hour at any speed: waiting for the queue at speed 1 buys nothing
    soak, game, _said = warm_soak(tmp_path, ready_after=20.0, queued=40, queue_out=90.0)
    leg = soak.run()["legs"][0]
    assert 20 <= leg["warm_s"] <= 30 and leg["warm_why"] == "every live channel ready"
    assert leg["warm_queue"] == 40
    # a channel that never comes: the bound, and the run goes on at the plan's speed
    soak, game, _said = warm_soak(tmp_path / "never", ready_after=None)
    state = soak.run()
    leg = state["legs"][0]
    assert leg["warm_s"] == 240.0 and leg["warm_why"] == "the bound"
    assert state["status"] == SK.DONE and [s for s, _d in game.speeds] == ["1", "5"]


def test_762_a_second_leg_waits_for_its_own_ready_row_not_the_first_legs(tmp_path):
    soak, game, _said = warm_soak(tmp_path, crash_at=[100], ready_after=60.0)
    state = soak.run()
    assert [leg["why"].split(" at ")[0] for leg in state["legs"]] == ["the game exited", "end date"]
    assert all(60 <= leg["warm_s"] <= 70 for leg in state["legs"])
    assert speed5.read_jsonl(soak.session / "ger" / "memchannel.jsonl") == [
        {"kind": "ready", "tag": "GER"}, {"kind": "ready", "tag": "GER"}]


# --- (b) the rate samples ------------------------------------------------------------------------

def test_762_every_poll_writes_a_rate_sample_and_the_report_says_what_the_game_had(tmp_path):
    soak, game, _said = warm_soak(tmp_path, ready_after=30.0, others=3.0)
    soak.run()
    rows = speed5.read_jsonl(tmp_path / "out" / SK.RATE_FILE)
    assert len(rows) > 20 and {"ts", "leg", "date", "game_cpu_s", "busy_cpu_s", "cores"} <= set(rows[-1])
    assert any(r.get("warm") for r in rows) and not rows[-1].get("warm")
    got = SK.rate_summary(rows)
    assert got["game_cores"] == 0.9 and got["other_cores"] == 3.0 and got["cores"] == 16
    assert got["days_per_s"] == 0.5                                # 30 game days a minute
    report = soak.report()
    assert "0.5 game days a wall second; the game used 0.9 of a core, every other process 3 cores of 16" \
        in report


def test_762_the_summary_leaves_out_the_warm_up_and_samples_where_the_date_stood():
    rows = [{"ts": 0, "leg": 1, "date": "1939-08-15", "game_cpu_s": 0.0, "busy_cpu_s": 0.0, "warm": True},
            {"ts": 20, "leg": 1, "date": "1939-08-16", "game_cpu_s": 18.0, "busy_cpu_s": 40.0},
            {"ts": 40, "leg": 1, "date": "1939-08-26", "game_cpu_s": 36.0, "busy_cpu_s": 80.0},
            {"ts": 60, "leg": 1, "date": "1939-08-26", "game_cpu_s": 36.0, "busy_cpu_s": 100.0},   # held
            {"ts": 80, "leg": 2, "date": "1939-09-05", "game_cpu_s": 0.0, "busy_cpu_s": 120.0}]
    got = SK.rate_summary(rows)
    assert got["samples"] == 1 and got["wall_s"] == 20 and got["days_per_s"] == 0.5
    assert got["game_cores"] == 0.9 and got["other_cores"] == 1.1
    assert SK.rate_summary([]) == {} and SK.rate_summary(rows[:1]) == {}


def test_762_cpu_times_reads_this_process_or_says_it_cannot():
    import os
    import sys

    game, busy, cores = SK.cpu_times(os.getpid())
    assert cores >= 1
    if sys.platform == "win32":
        assert game is not None and game >= 0 and busy is not None and busy > 0
    else:
        assert game is None and busy is None


def test_762_the_command_line_warms_up_by_default(tmp_path, monkeypatch):
    seen = {}

    class Stub:
        def __init__(self, plan, rig, out, timing=None, **_):
            seen["timing"] = timing

        def run(self, resume=False):
            return {"status": SK.DONE}

    user = tmp_path / "user" / "save games"
    user.mkdir(parents=True)
    (user / "S.hoi4").write_text("x", encoding="utf-8")
    (tmp_path / "d.dll").write_bytes(b"MZ")
    monkeypatch.setattr(SK, "Soak", Stub)
    (tmp_path / "o").mkdir()
    (tmp_path / "o" / SK.REPORT_FILE).write_text("r", encoding="utf-8")
    base = ["run", "--rig", str(tmp_path), "--out", str(tmp_path / "o"), "--save", "S.hoi4", "--ai", "GER",
            "--me", "HAI", "--end", "1940-01-01", "--dll", str(tmp_path / "d.dll")]
    assert SK.main(base) == 0 and seen["timing"].warm_s == 240.0
    assert SK.main(base + ["--warm-up", "0"]) == 0 and seen["timing"].warm_s == 0.0
    assert PLAN.speed == 5
