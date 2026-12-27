"""#1055: the Play window's choices become a ``play-ai`` command line, with the command line's own
defaults, and a session runs in that process."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, control_profile, play_model, play_session

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def no_control_env(monkeypatch):
    for name in ("HOI4_CONTROL", "HOI4_DECISIONS", "HOI4_COMMAND_DLL"):
        monkeypatch.delenv(name, raising=False)


def parsed(choices):
    return cli.build_parser().parse_args(play_model.argv(choices))


def test_1055_two_choices_are_the_command_lines_own_defaults():
    line = play_model.argv(play_model.Choices(me="POL", ais=["GER"]))
    assert line == ["play-ai", "--me", "POL", "--ai", "GER"]
    assert play_model.Choices().problems() == ["Choose your country.",
                                               "Choose at least one country for the AI to play."]
    assert play_model.Choices(me="GER", ais=["GER"]).problems()


def test_1055_the_defaults_shown_are_the_parsers():
    base = play_model.defaults()
    args = cli.build_parser().parse_args(["play-ai"])
    assert (base["model"], base["chat_model"], base["talk"]) == (args.model, args.chat_model, args.talk)
    assert base["levels"] == dict(control_profile.resolve(None, None, None, None).levels)
    assert base["start"] == play_session.DEFAULT_START


def test_1055_the_defaults_follow_the_environment_as_the_command_line_does(monkeypatch):
    monkeypatch.setenv("HOI4_CONTROL", "advisor")
    assert play_model.defaults()["levels"]["focus"] == "ai"


def test_1055_every_choice_reaches_play_ai():
    choices = play_model.Choices(
        me="POL", ais=["GER", "SOV"], start="1939", vanilla=True, new=True, model="opus",
        chat_model="sonnet", role_models={"urgent": "opus"}, levels={"micro": "command", "air": "ai"},
        talk="chatty", pause="off", tell={"GER": "go  east\nslowly", "FRA": "not playing"},
        direct=False, debrief=False, spectate=True, game_dir="C:/g")
    args = parsed(choices)
    assert (args.me, args.ai, args.start, args.new, args.vanilla) == ("POL", "GER,SOV", "1939", True, True)
    assert (args.model, args.chat_model, args.talk, args.pause) == ("opus", "sonnet", "chatty", "off")
    assert args.role_model == ["urgent=opus"] and args.tell == ["GER:go east slowly"]
    assert args.no_command_dll and not args.debrief and args.spectate and args.game_dir == "C:/g"
    profile = control_profile.resolve(args.control, None, None, None)
    base = play_model.defaults()["levels"]
    assert dict(profile.levels) == base | {"micro": "command", "air": "ai"}


def test_1055_a_continued_game_may_load_its_save_and_a_new_one_never():
    on = play_model.Choices(me="POL", ais=["GER"], load_last_save=True)
    assert parsed(on).continue_save == ""
    on.new = True
    assert parsed(on).continue_save is None


def test_1055_every_area_of_the_control_profile_has_plain_words():
    for domain, title, levels in play_model.areas():
        assert title and domain in control_profile.DOMAINS
        assert all(level in play_model.LEVELS for level in levels)


def test_1055_choices_are_remembered_and_a_damaged_file_is_not_fatal(tmp_path):
    path = tmp_path / "w.json"
    play_model.Choices(me="POL", ais=["GER"], new=True, talk="quiet").save(path)
    got = play_model.Choices.load(path)
    assert (got.me, got.ais, got.talk, got.new) == ("POL", ["GER"], "quiet", False)
    path.write_text('{"me": 3, "ais": "GER", "talk": "quiet", "extra": 1}', encoding="utf-8")
    assert play_model.Choices.load(path) == play_model.Choices(talk="quiet")
    path.write_text("[", encoding="utf-8")
    assert play_model.Choices.load(path) == play_model.Choices()


def test_1055_earlier_games_are_the_sessions_play_ai_kept(tmp_path):
    for name in ("play-pol-vs-ger-sov", "play-pol-vs-ger", "not-a-session", "play-ita-vs-fra"):
        (tmp_path / name).mkdir()
        if name != "play-ita-vs-fra":                       # never got as far as a session
            (tmp_path / name / "session.json").write_text("{}", encoding="utf-8")
    games = play_model.earlier_games([tmp_path])
    assert {(g.me, g.ais) for g in games} == {("POL", ("GER", "SOV")), ("POL", ("GER",))}
    assert play_model.same_matchup(games, "POL", ["GER"]) and not play_model.same_matchup(games, "POL", [])


@pytest.mark.parametrize("log, stage", [
    ("", "starting"),
    ("Sessions are kept in X", "reading"),
    ("Sessions are kept in X\nYour game settings are backed up (b1); ...\n", "planning"),
    ("Hearts of Iron IV is starting.\n", "playing"),
    ("Cannot start: Hearts of Iron IV is running: close it first\n", "failed"),
    ("Cannot start the game: no\nYour game settings and mods are back as they were.\n", "failed"),
    ("Hearts of Iron IV is starting.\nYour game settings and mods are back as they were.\n", "done"),
])
def test_1055_progress_is_read_from_what_play_ai_prints(log, stage):
    assert play_model.progress(log).stage == stage


def test_1055_the_stage_markers_are_what_the_session_prints():
    source = "".join((ROOT / "src" / "hoi4_harness" / name).read_text(encoding="utf-8")
                     for name in ("play_session.py", "cli.py"))
    for marker, _stage, _words in play_model.STAGES:
        assert marker in source, marker


def test_1055_play_runs_the_command_line_in_its_own_process(tmp_path):
    seen = {}

    def spawn(argv, **options):
        seen.update(argv=argv, options=options)
        return SimpleNamespace(pid=os.getpid(), poll=lambda: None)

    run = play_model.Run.start(["play-ai", "--me", "POL", "--ai", "GER"], home=tmp_path, spawn=spawn)
    assert seen["argv"][1:4] == ["-m", "hoi4_harness.cli", "play-ai"]
    assert not seen["argv"][0].lower().endswith("pythonw.exe")
    assert seen["options"]["stdin"] == subprocess.DEVNULL and run.log.parent == tmp_path / "logs"
    again = play_model.Run.find(tmp_path)
    assert again is not None and again.pid == run.pid and again.log == run.log


def test_1055_cancel_stops_the_session_and_restores_with_live_setup(tmp_path):
    log = tmp_path / "play.log"
    log.write_text("Your game settings are backed up (20261227-1); the playset is yours\n",
                   encoding="utf-8")
    done = []
    live = SimpleNamespace(restore=lambda user, **kw: done.append(("restore", user, kw["backup_name"])),
                           list_processes=lambda: [], find_user_dir=lambda e: tmp_path)
    run = play_model.Run(41, log)
    words = run.cancel(kill=lambda pid: done.append(("kill", pid)), live=live)
    assert done == [("kill", 41), ("restore", tmp_path, "20261227-1")]
    assert "back as they were" in words


@pytest.mark.skipif(not (sys.platform == "win32" or os.environ.get("DISPLAY")), reason="no display")
def test_1055_the_window_lays_out_at_100_to_200_percent(tmp_path):
    """On Windows the window is drawn on a desktop nobody sees; on Linux CI under Xvfb."""
    done = subprocess.run([sys.executable, str(ROOT / "scripts" / "window_shot.py"), "--out",
                           str(tmp_path), "--scale", "1", "1.5", "2"],
                          capture_output=True, text=True, timeout=300,
                          env=dict(os.environ, HOI4_HARNESS_HOME=str(tmp_path / "home")))
    assert done.returncode == 0, done.stdout + done.stderr
