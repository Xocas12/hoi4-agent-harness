"""#878: a harness-owned clock with no command DLL is said out loud, before the countries plan."""

import os
from pathlib import Path

import pytest

from hoi4_harness import cli, cmdchannel, paths, play_session

NOBODY = "Nobody holds the game clock"


@pytest.fixture
def run_play_ai(tmp_path, monkeypatch, capsys):
    for name in ("HOI4_USER_DIR", "HOI4_HARNESS_HOME", "HOI4_TREE_ROOT", "HOI4_RUN_DIR",
                 "HOI4_CLOCK_OWNER", "HOI4_CONTROL", "HOI4_DECISIONS", cmdchannel.ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    game = tmp_path / "game"
    game.mkdir()
    monkeypatch.setattr("hoi4_harness.setup_model.find_install", lambda: game)
    real = tmp_path / "user"
    real.mkdir()
    monkeypatch.setattr(paths, "find_game_dir", lambda explicit=None: real)
    seen = {}

    class FakeSession:
        def __init__(self, me, ais, **kw):
            seen.update(kw)
            print("SESSION STARTS")             # the countries plan from here

        def run(self):
            return 0

    monkeypatch.setattr(play_session, "Session", FakeSession)
    saved = dict(os.environ)

    def run(*argv):
        seen.clear()
        assert cli.main(["play-ai", *argv]) == 0
        return capsys.readouterr().out, dict(seen)

    yield run, tmp_path
    os.environ.clear()
    os.environ.update(saved)


def test_878_explicit_harness_clock_without_dll_names_the_missing_flag(run_play_ai):
    run, _ = run_play_ai
    # #1046: the DLL is on by default on Windows; "without a DLL" is said
    out, seen = run("--me", "GER", "--ai", "SOV", "--clock", "harness", "--no-command-dll")
    assert seen["clock_owner"] == "harness" and seen["command_dll"] is None
    line = next(x for x in out.splitlines() if x.startswith(NOBODY))
    assert "(--clock harness)" in line and "needs --command-dll" in line
    assert out.index(NOBODY) < out.index("SESSION STARTS")


def test_878_no_person_without_dll_says_nobody_holds_the_clock(run_play_ai):
    run, _ = run_play_ai
    out, seen = run("--no-person", "--ai", "GER,SOV", "--no-command-dll")
    assert seen["clock_owner"] == "harness" and seen["command_dll"] is None
    line = next(x for x in out.splitlines() if x.startswith(NOBODY))
    assert "(--clock harness)" not in line and "needs --command-dll" in line


def test_878_with_a_dll_the_clock_lines_are_as_before(run_play_ai):
    run, tmp = run_play_ai
    dll = tmp / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")
    out, _ = run("--no-person", "--ai", "GER", "--command-dll", str(dll), "--clock-hold", "pause")
    assert NOBODY not in out
    assert "The game clock is the harness's" in out and "it is held (pause)" in out
    out, _ = run("--me", "GER", "--ai", "SOV", "--command-dll", str(dll))
    assert NOBODY not in out
    assert "The game clock is yours" in out
