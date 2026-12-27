"""#1063: the soak runner for v1's full games: playset, --no-person, strict grading, monitoring."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from hoi4_harness import soak as SK
from test_654_soak import FAST, PLAN, Game, make


class Watched(Game):
    """The fake rig, plus the two seams the watch reads: memory and free disk space. The session
    folder follows play-ai's name for the matchup (``none`` with --no-person)."""

    def __init__(self, user, *, free_gb=50.0, mem=(2000, 40), timeline=True, person_says=False, **kw):
        super().__init__(user, **kw)
        self.free_gb, self.mem, self.timeline, self.person_says = free_gb, mem, timeline, person_says

    def spawn(self, argv, log):
        proc = super().spawn(argv, log)
        from hoi4_harness.play_session import matchup_name

        me = argv[argv.index("--me") + 1] if "--me" in argv else None
        real = Path(argv[argv.index("--runs") + 1]) / matchup_name(me, ["GER"])
        if real != self.session and self.session.exists():
            real.mkdir(parents=True, exist_ok=True)
            for name in ("pids.json", "game_date.json"):
                if (self.session / name).exists():
                    (self.session / name).replace(real / name)
        self.session = real
        return proc

    def sleep(self, seconds):
        super().sleep(seconds)
        if self.session is None or self.dead:
            return
        ger = self.session / "ger"
        ger.mkdir(parents=True, exist_ok=True)
        if self.timeline:
            with (ger / "timeline.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"ts": time.time(), "date": self.date().isoformat()}) + "\n")
        if self.person_says and not (self.session / "chat.jsonl").exists():
            (self.session / "chat.jsonl").write_text(
                json.dumps({"from": "person", "to": "GER", "text": "hi"}) + "\n", encoding="utf-8")

    def memory(self, pid):
        return {"private_mb": self.mem[0] + int(self.day * self.mem[1] / 30), "ws_mb": 1500}

    def disk_free(self):
        return self.free_gb * 2**30


def _make(tmp_path, plan=PLAN, timing=FAST, **kw):
    soak, game, said = make(tmp_path, plan=plan, timing=timing)
    watched = Watched(game.user, **kw)
    soak.driver = watched
    return soak, watched, said


def test_1063_no_person_and_playset_change_play_ais_command_line(tmp_path):
    rig = SK.BL.RigPaths(user_dir=tmp_path / "u", dll=tmp_path / "x.dll")
    plan = SK.Plan(save="S.hoi4", ais=["GER", "SOV"], seat=None, end_date="1949-01-01",
                   vanilla=False)
    argv = SK.play_ai_argv(plan, "S.hoi4", rig, tmp_path / "runs", first=True)
    assert "--no-person" in argv and "--me" not in argv and "--vanilla" not in argv
    argv = SK.play_ai_argv(PLAN, "S.hoi4", rig, tmp_path / "runs", first=True)
    assert "--vanilla" in argv and argv[argv.index("--me") + 1] == "HAI"


def test_1063_a_clean_run_passes_the_v1_criteria(tmp_path):
    plan = SK.Plan(save="START.hoi4", ais=["GER"], seat=None, end_date="1940-06-01", name="t", strict=True)
    soak, game, _ = _make(tmp_path, plan=plan)
    state = soak.run()
    assert state["status"] == SK.DONE and state["verdict"]["pass"], state["verdict"]
    assert "--no-person" in game.spawned[0]
    rows = [json.loads(x) for x in (tmp_path / "out" / SK.WATCH_FILE).read_text().splitlines()]
    assert rows and {"game", "disk_free_gb", "countries", "acks", "chat"} <= set(rows[-1])
    assert set(rows[-1]["countries"]["GER"]) == {"ready", "queued", "chat_out_kb", "timeline_age_s"}
    report = (tmp_path / "out" / SK.REPORT_FILE).read_text(encoding="utf-8")
    assert "## v1 criteria: PASS" in report
    assert "Game memory (private): " in report and "MB a game year" in report
    assert "nobody in a seat" in report and "graded against the v1 criteria" in report


def test_1063_strict_a_restart_from_the_autosave_fails_no_crash_even_at_the_end_date(tmp_path):
    plan = SK.Plan(save="START.hoi4", ais=["GER"], seat="HAI", end_date="1940-06-01", name="t", strict=True)
    soak, _game, _ = _make(tmp_path, plan=plan, crash_at=[100])
    state = soak.run()
    assert [leg["why"].split(" at ")[0] for leg in state["legs"]] == ["the game exited", "end date"]
    assert state["status"] == SK.FAILED and "no crash" in state["why"]
    checks = state["verdict"]["checks"]
    assert not checks["no crash"]["ok"] and checks["end date"]["ok"]
    assert "## v1 criteria: FAIL" in (tmp_path / "out" / SK.REPORT_FILE).read_text(encoding="utf-8")


def test_1063_without_strict_the_verdict_is_written_but_the_status_is_as_before(tmp_path):
    soak, _game, _ = _make(tmp_path, crash_at=[100])
    state = soak.run()
    assert state["status"] == SK.DONE and not state["verdict"]["pass"]


def test_1063_a_person_in_the_chat_and_a_silent_country_fail_their_criteria(tmp_path):
    plan = SK.Plan(save="START.hoi4", ais=["GER"], seat=None, end_date="1940-06-01", name="t", strict=True)
    timing = SK.Timing(**{**FAST.__dict__, "offline_s": -1.0})       # any age counts as silent
    soak, _game, _ = _make(tmp_path, plan=plan, timing=timing, person_says=True)
    state = soak.run()
    checks = state["verdict"]["checks"]
    assert not checks["nobody stepped in"]["ok"] and "1 chat line(s) from a person" in checks[
        "nobody stepped in"]["detail"]
    assert not checks["LLM online"]["ok"] and "GER" in checks["LLM online"]["detail"]
    assert state["status"] == SK.FAILED


def test_1063_a_responder_that_ended_is_an_llm_offline(tmp_path):
    (tmp_path / "play-ai-leg1.out").write_text(
        "GER's chat responder exited (exit code 3). Restarting it in 5 s\n", encoding="utf-8")
    verdict = SK.v1_verdict({"legs": [{"why": "end date", "end_date": "1949-01-01"}]}, [], tmp_path,
                            SK.Timing())
    assert not verdict["checks"]["LLM online"]["ok"]
    assert "chat responder exited" in verdict["checks"]["LLM online"]["detail"]


def test_1063_the_disk_under_the_floor_ends_the_run_with_the_game_saved(tmp_path):
    soak, game, _ = _make(tmp_path, free_gb=5.0)
    state = soak.run()
    assert state["status"] == SK.STOPPED and "under 10" in state["why"]
    assert ["pause"] in game.posts and ["save"] in game.posts and game.killed


def test_1063_acks_count_posts_guards_skips_and_refusals_not_state_reads(tmp_path):
    log = tmp_path / "llmb_cmd.log"
    log.write_text("old|dll|ack|seq=1|posted=1|guard=0|\n", encoding="utf-8")
    acks = SK.AckCount(log)
    with log.open("a", encoding="utf-8") as fh:
        fh.write("LLMB|v5|dll|ack|seq=2|ctor=0x1|posted=1|guard=0|us=3\n"
                 "LLMB|v5|dll|ack|seq=3|ctor=0x1|posted=0|guard=1|us=3\n"
                 "LLMB|v5|dll|ack|seq=4|ctor=0x1|posted=0|guard=0|skip=1|us=0\n"
                 "LLMB|v5|dll|ack|seq=5|ctor=0x0|posted=0|guard=0|state=1|check=wrapper|paused=0\n"
                 "LLMB|v5|dll|refused|seq=6|no game yet\n"
                 "LLMB|v5|dll|ack|seq=7|ctor=0x1|posted=1")     # half a line: not yet
    assert acks.read() == {"posted": 1, "guard": 1, "skipped": 1, "refused": 1}


@pytest.mark.parametrize("argv, error", [
    (["run", "--save", "S", "--ai", "GER", "--end", "1949-01-01"], "--me (or --no-person)"),
    (["run", "--save", "S", "--ai", "GER", "--end", "1949-01-01", "--me", "HAI", "--no-person"],
     "one or the other"),
])
def test_1063_the_cli_needs_a_seat_or_no_person(argv, error, capsys):
    with pytest.raises(SystemExit):
        SK.main(argv)
    assert error in capsys.readouterr().err


def test_1063_playset_refuses_a_launcher_with_no_mod(tmp_path, capsys, monkeypatch):
    user = tmp_path / "user"
    (user / "save games").mkdir(parents=True)
    (user / "save games" / "S.hoi4").write_text("HOI4txt\n", encoding="utf-8")
    dll = tmp_path / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")
    import hoi4_harness.playset_files as PF

    monkeypatch.setattr(PF, "enabled_mod_dirs", lambda u: ([], []))
    with pytest.raises(SystemExit):
        SK.main(["run", "--rig", str(tmp_path), "--save", "S.hoi4", "--ai", "GER", "--no-person",
                 "--end", "1949-01-01", "--dll", str(dll), "--playset"])
    assert "enables no mod" in capsys.readouterr().err
    monkeypatch.setattr(PF, "enabled_mod_dirs", lambda u: (["mod/ugc_2076426030.mod"], []))
    assert SK.main(["plan", "--rig", str(tmp_path), "--save", "S.hoi4", "--ai", "GER", "--no-person",
                    "--end", "1949-01-01", "--playset"]) == 0
    out = capsys.readouterr().out
    assert "--vanilla" not in out and "the launcher's mods: mod/ugc_2076426030.mod" in out


def test_1063_the_criteria_are_written_down():
    assert set(SK.V1_CRITERIA) == {"no crash", "end date", "LLM online", "nobody stepped in", "disk"}
    assert "any restart" in SK.V1_CRITERIA["no crash"]
