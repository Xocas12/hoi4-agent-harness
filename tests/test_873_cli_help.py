"""#873: the top-level help leads with play-ai and the commands used around a game, and puts the
key/click-era commands under a fake-game-only heading; calibrate refuses on a real game with a
message, not a traceback."""

from __future__ import annotations

import pytest

from hoi4_harness import cli


def _help(capsys) -> str:
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    return capsys.readouterr().out


def test_873_play_ai_comes_first_and_the_retired_commands_sit_under_fake_game_only(capsys):
    text = _help(capsys)
    lines = [ln.strip() for ln in text.splitlines()]
    commands = [ln.split()[1] for ln in lines if ln.startswith("hoi4-harness ") and len(ln.split()) > 1]
    assert commands[0] == "play-ai"
    for name in ("doctor", "platform", "chat", "clock", "control", "debrief"):
        assert commands.index(name) < commands.index("play"), name     # before the offline loop
    retired = text.index("Fake game only.")
    for line in ("hoi4-harness calibrate", "hoi4-harness check-scripts", "hoi4-harness headless-check",
                 "handover", "play --headless --fake-game"):
        assert text.index(line, text.index("Command line entry point.")) > retired, line
    assert "docs/no-input.md" in text[retired:retired + 200]
    # laid out as written, not reflowed into one paragraph
    assert "\n    hoi4-harness play-ai --me GER --ai SOV --start 1936" in text


@pytest.mark.parametrize("name", ["calibrate", "check-scripts", "headless-check", "handover"])
def test_873_each_retired_subcommand_says_fake_game_only(capsys, name):
    text = _help(capsys)
    lines = text[text.index("positional arguments"):].splitlines()
    at = next(i for i, ln in enumerate(lines) if ln.startswith(f"    {name} "))
    row = [lines[at]]
    for ln in lines[at + 1:]:
        if not ln.startswith(" " * 24):
            break
        row.append(ln)
    assert "fake game only" in " ".join(" ".join(row).split()), row


def test_873_calibrate_refuses_without_a_fake_game(capsys, tmp_path):
    assert cli.main(["calibrate", "--run-dir", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "fake game only" in err and "docs/no-input.md" in err and "--fake-game" in err
    assert not list(tmp_path.iterdir())


def test_873_calibrate_with_no_terminal_says_so_instead_of_a_traceback(capsys, tmp_path, monkeypatch):
    def no_terminal(*_a, **_k):
        raise EOFError("EOF when reading a line")
    monkeypatch.setattr("hoi4_harness.calibration.capture_calibration", no_terminal)
    assert cli.main(["calibrate", "--fake-game", "--run-dir", str(tmp_path)]) == 2
    assert "no terminal" in capsys.readouterr().err


def test_873_play_ai_says_what_game_dir_is(capsys):
    with pytest.raises(SystemExit):
        cli.main(["play-ai", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "--game-dir PATH the Hearts of Iron IV install folder" in text
