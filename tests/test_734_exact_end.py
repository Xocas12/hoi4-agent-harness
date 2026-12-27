"""#734: the bench runs stopped 0 to 9 game days past their end date (1942-10-19 in the ger_1942
round; plain ran 6 days longer than micro on seed 6), and the front loses ground every day, so
the end date itself is part of the noise. Inside the end window the run now watches game.log's
newest stamped hour, slows to speed 1 two days before the end and pauses on the end date. Each
row records which rule ended it. Fakes only: the rig of test_572, with a game.log it writes."""

from __future__ import annotations

from hoi4_harness import bench_live as BL
from test_572_bench_live import FAST, FakeRig, run


class LoggingRig(FakeRig):
    """test_572's fake game, which also writes a stamped game.log line for every game hour it
    plays, and runs at a thirtieth of its speed at speed 1."""

    def sleep(self, seconds):
        self.t += seconds
        if self.pending:
            self.pending += seconds
            if self.pending > 4:
                self.pending = False
                self._write()
        if self.running and not self.frozen and not self.game_dead:
            rate = 1 if self.speed >= 5 else (1 / 30 if self.speed == 1 else 1 / 3)
            self.day += seconds / 60 * self.days * rate
            d = self.date()
            hour = int((self.day % 1) * 24) + 1
            with open(self.user / "logs" / "game.log", "a", encoding="utf-8") as fh:
                fh.write(f"[12:00:00][{d.year}.{d.month}.{d.day}.{hour}] tick\n")


def test_734_the_run_pauses_on_the_end_date_itself(tmp_path):
    row, rig, _ = run(tmp_path, rig=LoggingRig(tmp_path, days_per_min=240), timing=FAST)
    assert row["status"] == "ok" and row["end_rule"] == "exact"
    assert row["overshoot_days"] == 0 and row["end_save_date"] == "1940-06-01"
    assert ["speed", "1"] in rig.posts
    assert rig.posts[-2:] == [["pause"], ["save"]]


def test_734_without_the_rule_the_same_game_overshoots_and_the_row_says_poll(tmp_path):
    off = BL.Timing(**{**FAST.__dict__, "exact_end": False})
    row, rig, _ = run(tmp_path, rig=LoggingRig(tmp_path, days_per_min=240), timing=off)
    assert row["end_rule"] == "poll" and row["overshoot_days"] > 0
    assert ["speed", "1"] not in rig.posts


def test_734_a_game_log_without_stamps_keeps_the_old_timing(tmp_path):
    # test_572's fake writes no log lines: the run still ends, by the polls, as before
    row, rig, _ = run(tmp_path, rig=FakeRig(tmp_path), timing=FAST)
    assert row["status"] == "ok" and row["end_save_date"] >= "1940-06-01"
    assert ["speed", "1"] not in rig.posts


def test_734_watch_log_reports_reached_ran_out_and_no_log():
    class Clock:
        t = 0.0

        def sleep(self, s):
            self.t += s

    hours = iter([10, 20, 30])
    assert BL.watch_log(Clock(), None, 5.0, 25, 1.0, read=lambda _p: next(hours)) is True
    assert BL.watch_log(Clock(), None, 2.0, 99, 1.0, read=lambda _p: 10) is False
    assert BL.watch_log(Clock(), None, 2.0, 99, 1.0, read=lambda _p: None) is None


def test_734_a_rerun_writes_a_new_start_save_not_into_a_hard_link(tmp_path):
    import os

    other = tmp_path / "other-arm-start.hoi4"
    other.write_text("the other arm's start", encoding="utf-8")
    run_dir = tmp_path / "runs" / "ger_1939-llm-s3"
    run_dir.mkdir(parents=True)
    os.link(other, run_dir / "start.hoi4")          # the disk guard's one copy per seed
    row, _rig, _ = run(tmp_path, rig=LoggingRig(tmp_path, days_per_min=240), timing=FAST)
    assert row["status"] == "ok"
    assert other.read_text(encoding="utf-8") == "the other arm's start"
    assert (run_dir / "start.hoi4").read_text(encoding="utf-8") != "the other arm's start"
