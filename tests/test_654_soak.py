"""#654: a game played from a save to an end date in as many legs as it takes, on a fake rig.

``Game`` is the whole machine as the soak's ``Rig`` seams see it: play-ai as a child that
records the game's pid, a game that advances while it runs and writes its date where the
responders do (the session's game_date.json), a monthly autosave, and the process list.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
from pathlib import Path

import pytest

from hoi4_harness import bench_live as BL
from hoi4_harness import soak as SK

ROOT = Path(__file__).resolve().parents[1]
START = dt.date(1939, 8, 15)


def write_save(path: Path, day: dt.date) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'HOI4txt\nplayer="HAI"\ndate="{day.year}.{day.month}.{day.day}.12"\n', encoding="utf-8")


class Proc:
    def __init__(self, game):
        self.game, self.code = game, None

    def poll(self):
        if self.code is None and self.game.dead and not self.game.play_ai_hangs:
            self.code = 0                       # play-ai tidies up once its game is gone
        if self.code is None and self.game.play_ai_dies_at and self.game.day >= self.game.play_ai_dies_at:
            self.code, self.game.play_ai_dies_at = 1, None     # once
        return self.code

    def terminate(self):
        self.game.terminated += 1
        self.code = -1

    def kill(self):
        self.terminate()


class Game:
    def __init__(self, user: Path, *, days_per_min=30.0, crash_at=(), freeze_at=(), stranger_at=None,
                 no_pid=False, clock_ok=True, play_ai_hangs=False, play_ai_dies_at=None,
                 stranger_before=False, comes_up_paused=False, loading_asks=0, stale_date=None):
        self.user, self.t = user, 0.0
        self.day = 0.0                          # game days since START
        self.rate = days_per_min
        self.crash_at, self.freeze_at = sorted(crash_at), sorted(freeze_at)
        self.stranger_at, self.stranger_before = stranger_at, stranger_before
        self.no_pid, self.clock_ok = no_pid, clock_ok
        self.play_ai_hangs, self.play_ai_dies_at = play_ai_hangs, play_ai_dies_at
        self.comes_up_paused = comes_up_paused
        self.loading_asks, self.stale_date = loading_asks, stale_date
        self.running = self.frozen = False
        self.dead = True
        self.pid = 4000
        self.session: Path | None = None
        self.spawned: list[list[str]] = []
        self.posts: list[list[str]] = []
        self.killed: list[int] = []
        self.terminated = 0
        self.saved_month = None

    def date(self) -> dt.date:
        # the game's own calendar (#706): no 29 February, as the reader counts
        from hoi4_harness import game_calendar

        return dt.date.fromisoformat(game_calendar.add_days(START.isoformat(), int(self.day)))

    # --- the Rig seams ------------------------------------------------------------------------
    def spawn(self, argv, log):
        self.spawned.append(list(argv))
        self.session = Path(argv[argv.index("--runs") + 1]) / "play-hai-vs-ger"
        save = self.user / "save games" / argv[argv.index("--continue-save") + 1]
        m = re.search(r'date="(\d+)\.(\d+)\.(\d+)', save.read_text(encoding="utf-8"))
        from hoi4_harness import game_calendar

        self.day = float(game_calendar.days_between(START.isoformat(),
                                                    f"{m[1]}-{int(m[2]):02d}-{int(m[3]):02d}"))
        self.dead = self.no_pid
        self.running = self.frozen = False
        if not self.no_pid:
            self.pid += 1
            self.session.mkdir(parents=True, exist_ok=True)
            (self.session / "pids.json").write_text(json.dumps([{"pid": self.pid, "status": "live"}]),
                                                    encoding="utf-8")
            if self.stale_date:                 # play-ai's first write, from the last game's log
                (self.session / "game_date.json").write_text(
                    json.dumps({"date": self.stale_date, "ts": time.time() - 5.0}), encoding="utf-8")
        return Proc(self)

    def clock(self, *, session, dll, user_dir, args):
        self.posts.append(list(args))
        if not self.clock_ok or self.dead:
            return False
        if self.loading_asks > 0:               # the save is still loading: no game state yet
            self.loading_asks -= 1
            return False
        if args[0] == "resume":
            if self.comes_up_paused and self.posts.count(["resume"]) < 2:
                return True                     # the first resume came before the load was done
            self.running = True
        elif args[0] == "pause":
            self.running = False
        elif args[0] == "save":
            write_save(self.user / "save games" / BL.AUTOSAVE, self.date())
        return True

    def alive(self, pid):
        return pid == self.pid and not self.dead

    def games_since(self, wall):
        mine = [] if self.dead else [self.pid]
        if self.stranger_before or (self.stranger_at is not None and self.day >= self.stranger_at):
            return mine + [9999]
        return mine

    def kill(self, pid):
        self.killed.append(pid)
        if pid == self.pid:
            self.dead = True

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds
        if not self.running or self.frozen or self.dead:
            return
        self.day += seconds / 60 * self.rate
        if self.freeze_at and self.day >= self.freeze_at[0]:
            self.day = float(self.freeze_at.pop(0))
            self.frozen = True
        if self.crash_at and self.day >= self.crash_at[0]:
            self.day = float(self.crash_at.pop(0))
            self.dead = True
        day = self.date()
        if (day.year, day.month) != self.saved_month:       # the game's own monthly autosave
            self.saved_month = (day.year, day.month)
            write_save(self.user / "save games" / BL.AUTOSAVE, day.replace(day=1))
        if self.session is not None and not self.dead:
            (self.session / "game_date.json").write_text(
                json.dumps({"date": day.isoformat(), "ts": time.time()}), encoding="utf-8")


PLAN = SK.Plan(save="START.hoi4", ais=["GER"], seat="HAI", end_date="1940-06-01", name="t")
FAST = SK.Timing(gate_s=90, pid_wait_s=60, poll_s=20, stall_s=300, save_wait_s=10, exit_wait_s=20)


def make(tmp_path, plan=PLAN, timing=FAST, **kw):
    user = tmp_path / "rig" / "user"
    write_save(user / "save games" / "START.hoi4", START)
    (user / "logs").mkdir(parents=True)
    (user / "logs" / "game.log").write_text("log\n", encoding="utf-8")
    (tmp_path / "llmb_cmd.dll").write_bytes(b"MZ")
    game = Game(user, **kw)
    said: list[str] = []
    soak = SK.Soak(plan, BL.RigPaths(user_dir=user, dll=tmp_path / "llmb_cmd.dll"), tmp_path / "out",
                   driver=game, timing=timing, log=said.append)
    return soak, game, said


def test_654_one_leg_to_the_end_date_with_the_speed_5_way_of_holding(tmp_path):
    soak, game, _said = make(tmp_path)
    state = soak.run()
    assert state["status"] == SK.DONE and len(state["legs"]) == 1
    leg = state["legs"][0]
    assert leg["why"] == "end date" and leg["start_date"] == "1939-08-15" and leg["end_date"] >= "1940-06-01"
    argv = game.spawned[0]
    for a, b in (("--continue-save", "START.hoi4"), ("--clock", "harness"), ("--clock-hold", "urgent"),
                 ("--plan-gather", "30"), ("--me", "HAI"), ("--ai", "GER")):
        assert argv[argv.index(a) + 1] == b
    assert "--new" in argv and "--hook-docs" in argv
    assert game.posts[:2] == [["resume"], ["speed", "5"]]
    assert game.posts[-2:] == [["pause"], ["save"]]            # one save, at the end
    assert game.posts.count(["save"]) == 1                     # the date was never read by a forced save
    assert game.killed == [leg["game_pid"]] and game.terminated == 0
    assert (tmp_path / "out" / "end.hoi4").is_file() and (tmp_path / "out" / "game.log").is_file()


def test_654_a_game_that_exits_is_started_again_from_the_autosave(tmp_path):
    soak, game, said = make(tmp_path, crash_at=[100, 200])
    state = soak.run()
    assert state["status"] == SK.DONE
    assert [leg["why"].split(" at ")[0] for leg in state["legs"]] == ["the game exited", "the game exited",
                                                                      "end date"]
    assert [leg["save"] for leg in state["legs"]] == ["START.hoi4", "SOAK_t_leg2.hoi4", "SOAK_t_leg3.hoi4"]
    # each later leg starts from the month's autosave, not from the start again
    assert state["legs"][1]["start_date"] == "1939-11-01" and state["legs"][2]["start_date"] == "1940-03-01"
    # the same session folder: only the first leg plans afresh
    assert ["--new" in argv for argv in game.spawned] == [True, False, False]
    assert len({argv[argv.index("--runs") + 1] for argv in game.spawned}) == 1
    assert game.killed == [state["legs"][2]["game_pid"]]       # the dead games were not killed again


def test_654_negative_one_leg_alone_does_not_reach_the_end_date(tmp_path):
    soak, game, _said = make(tmp_path, crash_at=[100], timing=SK.Timing(
        gate_s=90, pid_wait_s=60, poll_s=20, stall_s=300, save_wait_s=10, exit_wait_s=20, max_legs=1))
    state = soak.run()
    assert state["status"] == SK.STOPPED and state["why"] == "1 legs played"
    assert state["legs"][0]["end_date"] < "1940-06-01"


def test_654_legs_that_gain_nothing_stop_the_run(tmp_path):
    soak, game, _said = make(tmp_path, crash_at=[10, 10, 10, 10])
    # the autosave is the month's first day: every later leg starts there again and dies where
    # the first one did
    state = soak.run()
    assert state["status"] == SK.STOPPED and "2 legs in a row gained no game day" in state["why"]
    assert len(state["legs"]) == 4 and len(game.spawned) == 4
    assert len({leg["end_date"] for leg in state["legs"][1:]}) == 1    # the last three ended on one day


def test_654_a_date_that_stands_gets_one_resume_then_the_game_is_ended_and_restarted(tmp_path):
    soak, game, _said = make(tmp_path, freeze_at=[120])
    state = soak.run()
    assert state["status"] == SK.DONE and len(state["legs"]) == 2
    first = state["legs"][0]
    assert first["nudges"] == 1 and "the date stood at 1939-12-13 for 600 s" in first["why"]
    assert game.killed[0] == first["game_pid"]                 # ended by its pid, nothing else
    assert state["legs"][1]["start_date"] == "1939-12-01"


def test_654_a_load_that_came_up_paused_is_resumed_not_restarted(tmp_path):
    soak, game, _said = make(tmp_path, comes_up_paused=True)
    state = soak.run()
    assert state["status"] == SK.DONE and len(state["legs"]) == 1
    assert state["legs"][0]["nudges"] == 1


def test_654_it_does_not_start_while_another_game_runs(tmp_path):
    soak, game, _said = make(tmp_path, stranger_before=True)
    state = soak.run()
    assert state["status"] == SK.STOPPED and "another game is running (pid 9999)" in state["why"]
    assert game.spawned == [] and game.killed == [] and game.posts == []


def test_654_a_game_it_did_not_start_stops_the_run_and_only_its_own_game_is_ended(tmp_path):
    soak, game, _said = make(tmp_path, stranger_at=90)
    state = soak.run()
    leg = state["legs"][0]
    assert state["status"] == SK.STOPPED and "another game started (pid 9999)" in state["why"]
    assert game.posts[-2:] == [["pause"], ["save"]]            # ours is put away first
    assert game.killed == [leg["game_pid"]] and 9999 not in game.killed
    assert len(game.spawned) == 1                              # and nothing is started after it


def test_654_play_ai_dying_ends_the_leg_and_its_game(tmp_path):
    soak, game, _said = make(tmp_path, play_ai_dies_at=100)
    state = soak.run()
    first = state["legs"][0]
    assert first["why"].startswith("play-ai exited at ") and game.killed[0] == first["game_pid"]
    assert state["status"] == SK.DONE and len(state["legs"]) == 2


@pytest.mark.parametrize("kw, why", [({"no_pid": True, "play_ai_hangs": True}, "no game pid in pids.json"),
                                     ({"clock_ok": False}, "the command DLL did not take resume/speed")])
def test_654_a_leg_that_cannot_start_stops_the_run(tmp_path, kw, why):
    soak, game, _said = make(tmp_path, **kw)
    state = soak.run()
    assert state["status"] == SK.STOPPED and state["why"] == why and len(state["legs"]) == 1


def test_654_the_record_and_resume(tmp_path):
    soak, game, _said = make(tmp_path, crash_at=[100], timing=SK.Timing(
        gate_s=90, pid_wait_s=60, poll_s=20, stall_s=300, save_wait_s=10, exit_wait_s=20, max_legs=1))
    soak.run()
    saved = json.loads((tmp_path / "out" / SK.STATE_FILE).read_text(encoding="utf-8"))
    assert saved["status"] == SK.STOPPED and len(saved["legs"]) == 1
    keys = {"n", "save", "start_date", "end_date", "why", "wall_s", "nudges", "game_pid"}
    assert keys <= set(saved["legs"][0])
    again = SK.Soak(PLAN, soak.rig, tmp_path / "out", driver=game, timing=FAST, log=lambda s: None)
    assert again.load() is True
    state = again.run(resume=True)
    assert state["status"] == SK.DONE and [leg["n"] for leg in state["legs"]] == [1, 2]
    assert "--new" not in game.spawned[-1]                     # the session's plans are kept
    assert again.run(resume=True)["status"] == SK.DONE and len(game.spawned) == 2   # done stays done


def test_654_the_report_lists_the_legs_and_the_speed_5_figures(tmp_path):
    soak, game, _said = make(tmp_path, crash_at=[100])
    tag = tmp_path / "out" / "session" / "play-hai-vs-ger" / "ger"
    tag.mkdir(parents=True)
    rows = [{"ts": 1000.0, "kind": "wake", "hour": "1939.08.15.01"},
            {"ts": 1100.0, "kind": "clock_hold", "hold": "ger-plan", "step": "begin", "why": "war"},
            {"ts": 1110.0, "kind": "clock_hold", "hold": "ger-plan", "step": "end"},
            {"ts": 1500.0, "kind": "wake", "hour": "1939.08.25.01"}]
    (tag / "timeline.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    soak.run()
    text = (tmp_path / "out" / SK.REPORT_FILE).read_text(encoding="utf-8")
    assert "Status: done (reached" in text and "in 2 leg(s))" in text
    assert re.search(r"\| 1 \| START.hoi4 \| 1939-08-15 \| 1939-11-1\d \| 9\d \|", text)
    assert "| 2 | SOAK_t_leg2.hoi4 | 1939-11-01 |" in text
    assert "## Speed 5" in text and "held by the harness: 1 holds" in text and "target: met" in text


def test_654_the_command_line(tmp_path, capsys):
    from hoi4_harness import cli

    rig = tmp_path / "rig"
    write_save(rig / "user" / "save games" / "START.hoi4", START)
    common = ["--rig", str(rig), "--save", "START.hoi4", "--ai", "ger", "--me", "hai", "--end", "1948-01-01"]
    assert cli.main(["soak", "plan", *common]) == 0
    out = capsys.readouterr().out
    assert "play-ai --me HAI --ai GER --clock harness --clock-hold urgent" in out
    assert "--continue-save START.hoi4" in out and "--plan-gather 30" in out and "--new" in out
    with pytest.raises(SystemExit):
        SK.main(["run", *common])                              # no --dll
    with pytest.raises(SystemExit):
        SK.main(["plan", "--rig", str(rig), "--save", "START.hoi4", "--ai", "GER", "--me", "HAI",
                 "--end", "soon"])
    assert SK.main(["report", "--rig", str(rig)]) == 2


def test_654_the_module_has_no_input_path_and_kills_only_by_pid():
    src = (ROOT / "src" / "hoi4_harness" / "soak.py").read_text(encoding="utf-8")
    assert not re.search(r"input_driver|pyautogui|keysend|SendInput|\.click\(|press_key|GameRestarter", src)
    assert "taskkill" not in src and "/IM" not in src


def test_729_a_save_that_is_still_loading_is_asked_again_until_it_takes_the_clock(tmp_path):
    soak, game, _said = make(tmp_path, loading_asks=3)
    state = soak.run()
    leg = state["legs"][0]
    assert state["status"] == SK.DONE and len(state["legs"]) == 1 and leg["why"] == "end date"
    assert leg["clock_retries"] == 3 and game.posts[:4] == [["resume"]] * 4
    assert game.killed == [leg["game_pid"]]


def test_729_a_clock_that_never_answers_stops_the_run_after_the_load_wait(tmp_path):
    soak, game, _said = make(tmp_path, clock_ok=False)
    state = soak.run()
    leg = state["legs"][0]
    assert state["status"] == SK.STOPPED and leg["why"] == "the command DLL did not take resume/speed"
    assert leg["clock_retries"] >= 600 / 15 - 1 and game.killed == [leg["game_pid"]]


def test_729_a_date_the_last_game_left_is_not_read_as_this_legs(tmp_path):
    # play-ai writes game_date.json from the old log before its game opens it: 1942, in a 1939 leg
    soak, game, _said = make(tmp_path, stale_date="1942-08-03")
    state = soak.run()
    leg = state["legs"][0]
    assert state["status"] == SK.DONE and leg["why"] == "end date"
    assert "1940-06-01" <= leg["end_date"] < "1940-08-01", leg
    assert game.date() >= dt.date(1940, 6, 1)          # the game really got there


def test_729_read_date_takes_a_row_with_no_stamp_and_refuses_an_older_one(tmp_path):
    row = {"date": "1940-01-02", "ts": 100.0}
    (tmp_path / "game_date.json").write_text(json.dumps(row), encoding="utf-8")
    assert SK.read_date(tmp_path) == "1940-01-02" and SK.read_date(tmp_path, 99.0) == "1940-01-02"
    assert SK.read_date(tmp_path, 101.0) is None
    (tmp_path / "game_date.json").write_text(json.dumps({"date": "1940-01-02"}), encoding="utf-8")
    assert SK.read_date(tmp_path, 101.0) == "1940-01-02"
