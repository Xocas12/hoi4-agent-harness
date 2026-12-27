"""#909: baked reads the user folder its --mod-dir is in and the playset session.json recorded,
so a responder started outside play-ai (no HOI4_USER_DIR) does not index another folder's mods."""

from __future__ import annotations

import json
from pathlib import Path

from hoi4_harness import baked, cli, paths
from hoi4_harness.identifiers import IdentifierIndex, Playset


def _layout(tmp_path: Path):
    game = tmp_path / "game"
    (game / "common" / "country_tags").mkdir(parents=True)
    (game / "common" / "country_tags" / "00_countries.txt").write_text(
        'GER = "countries/Germany.txt"\nSOV = "countries/Soviet.txt"\nHAI = "countries/Haiti.txt"\n',
        encoding="utf-8")
    # a mod that replaces the tags without SOV, as KaiserreduX does (RUS instead)
    kx = tmp_path / "workshop" / "kx"
    (kx / "common" / "country_tags").mkdir(parents=True)
    (kx / "common" / "country_tags" / "00_countries.txt").write_text(
        'GER = "countries/Germany.txt"\nRUS = "countries/Russia.txt"\n', encoding="utf-8")
    (kx / "descriptor.mod").write_text('name="KX"\nreplace_path="common/country_tags"\n',
                                       encoding="utf-8")

    def user(name, enabled):
        folder = tmp_path / name
        (folder / "mod" / "llm_bridge").mkdir(parents=True)
        (folder / "mod" / "kx.mod").write_text(f'name="KX"\npath="{kx.as_posix()}"\n', encoding="utf-8")
        (folder / "dlc_load.json").write_text(json.dumps(
            {"enabled_mods": enabled + ["mod/llm_bridge.mod"], "disabled_dlcs": []}), encoding="utf-8")
        return folder

    person = user("documents", ["mod/kx.mod"])        # the person's own playset: KX
    rig = user("rig user", [])                        # the session's game: vanilla
    session = tmp_path / "rig user" / "runs" / "play-hai-vs-ger"
    (session / "ger").mkdir(parents=True)
    (session / "session.json").write_text(json.dumps({"vanilla": True, "mods": []}), encoding="utf-8")
    return game, person, rig, session


def _tags(game, mods):
    return IdentifierIndex.build(Playset.from_paths(game, mods)).tags


def test_909_the_user_folder_is_the_one_the_mod_dir_is_in(tmp_path, monkeypatch, capsys):
    game, person, rig, session = _layout(tmp_path)
    monkeypatch.setenv(paths.USER_DIR_ENV, str(person))      # a hand start with the wrong folder
    assert cli._user_from_mod_dir(rig / "mod" / "llm_bridge") == rig.resolve()
    assert paths.find_game_dir().resolve() == rig.resolve()
    assert "the user folder is" in capsys.readouterr().out
    # play-ai's own start (HOI4_USER_DIR already the rig) says nothing
    cli._user_from_mod_dir(rig / "mod" / "llm_bridge")
    assert capsys.readouterr().out == ""


def test_909_sov_rules_compile_against_the_sessions_playset(tmp_path, monkeypatch):
    game, person, rig, session = _layout(tmp_path)
    monkeypatch.setenv(paths.USER_DIR_ENV, str(person))
    # what the hand start read before: the person's dlc_load.json, KX, no SOV
    assert "SOV" not in _tags(game, cli._playset_mods(person))
    cli._user_from_mod_dir(rig / "mod" / "llm_bridge")
    mods = cli._session_mods(session / "ger", paths.find_game_dir())
    assert mods == []
    tags = _tags(game, mods)
    assert "SOV" in tags
    assert baked.trigger({"at_war_with": "SOV"}, tags) == "has_war_with = SOV"


def test_909_session_mods_are_the_recorded_ones_not_dlc_load_now(tmp_path):
    game, person, rig, session = _layout(tmp_path)
    # the session recorded KX: a later start reads KX even when dlc_load.json now says vanilla
    (session / "session.json").write_text(json.dumps({"mods": ["mod/kx.mod"]}), encoding="utf-8")
    mods = cli._session_mods(session / "ger", rig)
    assert [m.name for m in mods] == ["kx"]
    # no session.json: the folder's dlc_load.json, as before
    assert cli._session_mods(tmp_path / "elsewhere" / "ger", rig) == []
    assert [m.name for m in cli._session_mods(tmp_path / "elsewhere" / "ger", person)] == ["kx"]
