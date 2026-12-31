"""#1232: the diplomacy window's yes and no marks for an AI country read as uncertain."""

import json
import struct

import pytest

from hoi4_harness import answer_ticks as A
from hoi4_harness import cli, play_model, play_session


def _frames(data):
    size, _flags, height, width = struct.unpack_from("<4I", data, 4)
    bits, red, green, blue, alpha = struct.unpack_from("<5I", data, 88)
    assert (data[:4], size, width, height) == (b"DDS ", 124, 72, 21)     # vanilla's own size
    assert (bits, red, green, blue, alpha) == (32, 0xFF0000, 0xFF00, 0xFF, 0xFF000000)
    assert len(data) == 128 + width * height * 4
    rows = [data[128 + y * width * 4:128 + (y + 1) * width * 4] for y in range(height)]
    return [b"".join(row[f * 96:(f + 1) * 96] for row in rows) for f in range(3)]


def test_1232_yes_no_and_human_frames_are_the_same_mark():
    first, second, third = _frames(A.icon())
    assert first == second == third and any(first)


def test_1232_the_line_says_neither_yes_nor_no_and_names_no_llm():
    files = A.files()
    assert set(files) == {A.ICON, *(A.text_file(lang) for lang in A.LANGUAGES)}    # nothing else
    text = files["localisation/english/replace/llm_bridge_ticks_l_english.yml"].decode("utf-8")
    assert text.startswith("\ufeffl_english:\n")
    keys = [line.split(":")[0].strip() for line in text.splitlines()[1:]]
    assert keys == ["REPLY_YES", "REPLY_NO"]
    lines = {line.split(":", 1)[1] for line in text.splitlines()[1:]}
    assert len(lines) == 1                                  # the same for both guesses
    said = lines.pop().lower()
    assert "decide for themselves" in said
    assert not any(word in said for word in ("accept", "llm", "harness", "player"))


def test_1232_the_games_own_marks_come_back(tmp_path):
    A.install(tmp_path)
    assert all((tmp_path / rel).read_bytes() == data for rel, data in A.files().items())
    A.install(tmp_path, "game")
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]
    with pytest.raises(ValueError):
        A.install(tmp_path, "blank")


def _prepared(tmp_path, monkeypatch, **kw):
    """A real prepare, over a playset whose mod ships its own picture."""
    other = tmp_path / "other"
    (other / "gfx" / "interface").mkdir(parents=True)
    (other / A.ICON).write_bytes(b"another mod's picture")
    (other / "descriptor.mod").write_text('name="Other"\n', encoding="utf-8")
    user = tmp_path / "user"
    (user / "mod").mkdir(parents=True)
    (user / "mod" / "ugc_1.mod").write_text(f'name="Other"\npath="{other.as_posix()}"\n',
                                            encoding="utf-8")
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": ["mod/ugc_1.mod"],
                                                    "disabled_dlcs": []}), encoding="utf-8")
    (user / "settings.txt").write_text('language="l_english"\n', encoding="utf-8")
    monkeypatch.setattr(play_session._live_setup(), "list_processes", lambda: [])
    said = []
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path / "game", user_dir=user,
                                   run_root=tmp_path / "runs", out=said.append, **kw)
    session.prepare_playset()
    return user, other, said


def test_1232_play_ai_installs_it_and_its_mod_loads_after_the_others(tmp_path, monkeypatch):
    user, other, said = _prepared(tmp_path, monkeypatch)
    assert (user / "mod" / "llm_bridge" / A.ICON).read_bytes() == A.icon()
    mods = json.loads((user / "dlc_load.json").read_text(encoding="utf-8"))["enabled_mods"]
    assert mods == ["mod/ugc_1.mod", "mod/llm_bridge.mod"]          # the last one's file is used
    assert (other / A.ICON).read_bytes() == b"another mod's picture"
    assert any("question mark" in line for line in said)


def test_1232_play_ai_leaves_the_games_marks_when_asked(tmp_path, monkeypatch):
    user, _other, _said = _prepared(tmp_path, monkeypatch, answer_ticks="game")
    assert not (user / "mod" / "llm_bridge" / A.ICON).exists()


def test_1232_the_setting_is_on_by_default_and_the_window_can_turn_it_off(tmp_path):
    parse = cli.build_parser().parse_args
    on = play_model.Choices(me="POL", ais=["GER"])
    assert on.uncertain_ticks and parse(play_model.argv(on)).answer_ticks == "uncertain"
    off = play_model.Choices(me="POL", ais=["GER"], uncertain_ticks=False)
    assert parse(play_model.argv(off)).answer_ticks == "game"
    off.save(tmp_path / "choices.json")
    assert play_model.Choices.load(tmp_path / "choices.json").uncertain_ticks is False
