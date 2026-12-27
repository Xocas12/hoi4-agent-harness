"""#1080: what v1's unattended night needs on top of #1063."""

from __future__ import annotations

import json
import sys

from hoi4_harness import soak as SK
from test_654_soak import FAST
from test_1063_soak_v1 import _make

NOBODY = dict(save="START.hoi4", ais=["GER"], seat=None, end_date="1940-06-01", name="t", strict=True)


def _defines(folder, name, line):
    lua = folder / "common" / "defines" / name
    lua.parent.mkdir(parents=True)
    lua.write_text(line, encoding="utf-8")


def test_1080_the_end_date_is_the_loaded_defines(tmp_path):
    _defines(tmp_path / "game", "00_defines.lua", 'NDefines = { NGame = {\n END_DATE = "1949.1.1.1",\n} }')
    _defines(tmp_path / "mod", "KR.lua", '-- END_DATE = "1900.1.1"\n'
             'NDefines.NGame.END_DATE = "1959.1.1.1" -- Vanilla is 1949.1.1.1\n')
    assert SK.defines_end_date(tmp_path / "game")[0] == "1949-01-01"
    assert SK.defines_end_date(tmp_path / "game", [tmp_path / "mod"])[0] == "1959-01-01"
    assert SK.defines_end_date(tmp_path / "none") is None


def test_1080_a_no_person_run_names_the_save_seat_and_says_it_stands_idle(tmp_path):
    soak, game, said = _make(tmp_path, plan=SK.Plan(**NOBODY))
    save = game.user / "save games" / "START.hoi4"
    save.write_text('HOI4txt\nplayer="HAI"\ndate="1939.1.1.1"\n', encoding="utf-8")
    assert "HAI STANDS IDLE" in SK.seat_warning(soak.plan, save)
    assert "STANDS IDLE" not in SK.seat_warning(SK.Plan(**{**NOBODY, "ais": ["HAI"]}), save)
    assert SK.seat_warning(SK.Plan(**{**NOBODY, "seat": "HAI"}), save) is None
    state = soak.run()
    assert "HAI STANDS IDLE" in state["seat_warning"]
    assert "HAI STANDS IDLE" in (tmp_path / "out" / SK.REPORT_FILE).read_text(encoding="utf-8")


def test_1080_the_report_can_be_read_while_the_first_leg_runs(tmp_path):
    soak, game, _ = _make(tmp_path, plan=SK.Plan(**NOBODY), person_says=True)
    seen = []
    plain = game.sleep

    def sleep(seconds):
        plain(seconds)
        report = tmp_path / "out" / SK.REPORT_FILE
        if report.is_file():
            seen.append(report.read_text(encoding="utf-8"))

    game.sleep = sleep
    (game.user / "logs").mkdir(exist_ok=True)
    (game.user / "logs" / "game.log").write_text("last line\n", encoding="utf-8")
    soak.run()
    running = [r for r in seen if "Running: leg 1" in r]
    assert running and any("FAIL, nobody stepped in" in r for r in running)
    assert "Running: leg" not in (tmp_path / "out" / SK.REPORT_FILE).read_text(encoding="utf-8")
    assert (tmp_path / "out" / "game-leg1.log").read_text() == "last line\n"


def test_1080_a_country_that_never_wrote_a_timeline_row_is_offline(tmp_path):
    timing = SK.Timing(**{**FAST.__dict__, "offline_s": 100.0})
    rows = [{"leg": 1, "ts": ts, "date": date, "countries": {"GER": {"timeline_age_s": None}}}
            for ts, date in ((0.0, "1936-01-01"), (500.0, "1936-03-01"))]
    verdict = SK.v1_verdict({"legs": []}, rows, tmp_path, timing)
    assert "GER never wrote" in verdict["checks"]["LLM online"]["detail"]
    assert not verdict["checks"]["LLM online"]["ok"]


def test_1080_a_fault_of_the_runner_is_a_failed_run_on_record(tmp_path):
    soak, game, _ = _make(tmp_path, plan=SK.Plan(**NOBODY))

    def spawn(argv, log):
        raise OSError("no more handles")

    game.spawn = spawn
    state = soak.run()
    assert state["status"] == SK.FAILED and "no more handles" in state["why"]
    assert json.loads((tmp_path / "out" / SK.STATE_FILE).read_text())["status"] == SK.FAILED


def test_1080_detach_runs_soak_in_its_own_process_with_its_output_kept(tmp_path):
    child, _free = SK.detach(["report", "--out", str(tmp_path / "run")], tmp_path / "run")
    assert child.wait(timeout=60) == 2          # there is no report yet: soak report says so
    assert "report.md" in (tmp_path / "run" / "soak.out").read_text(encoding="utf-8")


def test_1080_cli_detach_passes_the_run_on_without_itself(tmp_path, monkeypatch, capsys):
    (tmp_path / "user" / "save games").mkdir(parents=True)
    (tmp_path / "user" / "save games" / "S.hoi4").write_text('HOI4txt\nplayer="HAI"\n', encoding="utf-8")
    (tmp_path / "d.dll").write_bytes(b"MZ")
    sent = []

    class Child:
        pid = 42

        def wait(self, timeout):
            raise SK.subprocess.TimeoutExpired("soak", timeout)

    monkeypatch.setattr(SK, "detach", lambda argv, out: (sent.append(argv), (Child(), True))[1])
    # Python 3.10's argparse refuses extra arguments after "--" here, --detach or not
    tail = ["--", "--detach"] if sys.version_info >= (3, 12) else []
    argv = ["run", "--rig", str(tmp_path), "--save", "S.hoi4", "--ai", "GER", "--no-person", "--end",
            "1949-01-01", "--dll", str(tmp_path / "d.dll"), "--detach", *tail]
    assert SK.main(argv) == 0
    assert sent == [[a for a in argv[:len(argv) - len(tail)] if a != "--detach"] + tail]
    out = capsys.readouterr().out
    assert "pid 42" in out and "HAI STANDS IDLE" in out


def test_1080_the_pc_is_asked_not_to_sleep(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(SK, "keep_awake", asked.append)
    soak, _game, _ = _make(tmp_path, plan=SK.Plan(**NOBODY))
    soak.run()
    assert asked == [True, False]


def test_1080_the_v1_proof_runs_play_ais_default_control(tmp_path):
    rig = SK.BL.RigPaths(user_dir=tmp_path / "u", dll=tmp_path / "x.dll")
    strict = SK.play_ai_argv(SK.Plan(**NOBODY), "S.hoi4", rig, tmp_path / "r", first=True)
    soak = SK.play_ai_argv(SK.Plan(**{**NOBODY, "strict": False}), "S.hoi4", rig, tmp_path / "r", first=True)
    assert "--control" not in strict and soak[soak.index("--control") + 1] == SK.BL.PINNED_CONTROL
