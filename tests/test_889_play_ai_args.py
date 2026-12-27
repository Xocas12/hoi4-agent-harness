"""#889: play-ai's argument paths refuse with a message: --no-person without --ai, no terminal to
ask in, and --hold-share / --hold-cap out of range."""

import os
from pathlib import Path

import pytest

from hoi4_harness import cli, paths, play_session


@pytest.fixture
def play_ai(tmp_path, monkeypatch):
    for name in ("HOI4_USER_DIR", "HOI4_HARNESS_HOME", "HOI4_TREE_ROOT", "HOI4_RUN_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    game = tmp_path / "game"
    game.mkdir()
    monkeypatch.setattr("hoi4_harness.setup_model.find_install", lambda: game)
    monkeypatch.setattr("hoi4_harness.setup_model.load_countries", lambda game_dir, *_a, **_k: [])
    user = tmp_path / "user"
    user.mkdir()
    monkeypatch.setattr(paths, "find_game_dir", lambda explicit=None: user)
    started = []

    class FakeSession:
        def __init__(self, me, ais, **kw):
            started.append((me, ais))

        def run(self):
            return 0

    monkeypatch.setattr(play_session, "Session", FakeSession)
    saved = dict(os.environ)
    yield (lambda *argv: cli.main(["play-ai", *argv])), started
    os.environ.clear()
    os.environ.update(saved)


def test_889_no_person_without_ai_refuses_without_prompting(play_ai, monkeypatch, capsys):
    run, started = play_ai
    monkeypatch.setattr(play_session, "ask_countries",
                        lambda countries: pytest.fail("the person was asked for a country"))
    assert run("--no-person") == 1
    assert "--no-person needs the LLM countries in --ai" in capsys.readouterr().err
    assert not started


def test_889_a_prompt_at_end_of_input_refuses_with_a_message(play_ai, monkeypatch, capsys):
    run, started = play_ai
    def no_terminal(countries):
        raise EOFError("EOF when reading a line")       # input() with stdin closed

    monkeypatch.setattr(play_session, "ask_countries", no_terminal)
    assert run("--me", "GER") == 1
    err = capsys.readouterr().err
    assert "pass --me and --ai" in err and "Traceback" not in err
    assert not started


@pytest.mark.parametrize("command", ["play-ai", "baked"])
@pytest.mark.parametrize("flag,value", [("--hold-share", "2"), ("--hold-share", "-0.1"),
                                        ("--hold-cap", "0.5"), ("--hold-cap", "5000"),
                                        ("--hold-share", "lots")])
def test_889_hold_values_out_of_range_are_refused_with_the_range(command, flag, value, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.build_parser().parse_args([command, flag, value])
    assert stop.value.code == 2
    err = capsys.readouterr().err
    assert flag in err and ("outside" in err or "not a number" in err)


def test_889_hold_values_in_range_still_start(play_ai):
    run, started = play_ai
    assert run("--me", "POL", "--ai", "GER", "--hold-share", "0.1", "--hold-cap", "30") == 0
    assert started == [("POL", ["GER"])]
