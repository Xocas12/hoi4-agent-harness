"""#1048: country names (and colours) come from the session's playset, never from the base game
for a tag a mod points at another country.

Live 12-27 in KaiserreduX the chat panel called Russia "Reichskommissariat Nordamerika": the base
game's name for the tag RUS, which KaiserreduX gives to Russia. These tests build a small mod that
does the same (RUS pointed at another country file under replace_path, names only in ideology
forms) and check every place a person or the LLM reads a country name; the last test reads the
installed KaiserreduX when this PC has it (skipped elsewhere, CI included).
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import pytest

from hoi4_harness import baked, playset_names, setup_model, world_public
from hoi4_harness.identifiers import Mod, Playset

VANILLA_RUS = "Reichskommissariat Nordamerika"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _game(root: Path) -> Path:
    game = root / "game"
    _write(game / "common/country_tags/00_countries.txt",
           'RUS = "countries/Reichskommisariat Nordamerika.txt"\n'
           'GER = "countries/Germany.txt"\nFRA = "countries/France.txt"\n')
    _write(game / "common/countries/colors.txt",
           "RUS = { color = rgb { 10 20 30 } }\nGER = { color = rgb { 60 60 60 } }\n"
           "FRA = { color = rgb { 0 0 200 } }\n")
    _write(game / "localisation/english/countries_l_english.yml",
           f'\ufeffl_english:\n RUS:0 "{VANILLA_RUS}"\n RUS_fascism:0 "{VANILLA_RUS}"\n'
           ' RUS_ADJ:0 "American"\n GER:0 "German Reich"\n FRA:0 "France"\n')
    _write(game / "history/countries/GER - Germany.txt", "capital = 64\nset_politics = {\n"
           "\truling_party = fascism\n}\n")
    return game


def _mod(root: Path, own_names: bool = True) -> Path:
    mod = root / "mod"
    _write(mod / "descriptor.mod",
           'name="SynthRedux"\nreplace_path="common/country_tags"\n'
           'replace_path="history/countries"\n')
    _write(mod / "common/country_tags/00_countries.txt",
           'RUS = "countries/EastEur.txt"\nGER = "countries/Germany.txt"\n'
           'FRA = "countries/France.txt"\nNEW = "countries/New.txt"\n')
    _write(mod / "common/countries/kx_colors.txt", "RUS = { color = rgb { 200 0 0 } }\n")
    lines = ['\ufeffl_english:', ' FRA_syndicalist:0 "Commune of France"', ' NEW:0 "Newland"']
    if own_names:
        lines.append(' RUS_totalist:0 "Russian Republic"')
    _write(mod / "localisation/english/synth_l_english.yml", "\n".join(lines) + "\n")
    _write(mod / "history/countries/RUS - Russia.txt", "set_politics = { ruling_party = totalist }\n")
    _write(mod / "history/countries/FRA - France.txt",
           "# ruling_party = commented\nset_politics = { ruling_party = syndicalist }\n")
    return mod


@pytest.fixture
def playset(tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "home"))
    world_public._PLAYSET_LOC.clear()
    game, mod = _game(tmp_path), _mod(tmp_path)
    yield Playset(game_dir=game, mods=[Mod.load(mod)])
    world_public._PLAYSET_LOC.clear()


def test_1048_a_tag_the_mod_points_elsewhere_never_keeps_the_base_games_name(playset):
    assert world_public.redefined_tags(playset) == {"RUS"}
    names = world_public.country_names(playset.game_dir, playset)
    assert VANILLA_RUS not in names.values()
    assert names.get("RUS_totalist") == "Russian Republic"
    assert names.get("GER") == "German Reich"          # a tag the mod keeps keeps its name


def test_1048_names_are_the_start_ideologys_form(playset):
    out = playset_names.compute(playset)
    assert out["RUS"] == "Russian Republic"
    assert out["FRA"] == "Commune of France"
    assert out["NEW"] == "Newland"
    assert "GER" not in out or out["GER"] == "German Reich"


def test_1048_a_reused_tag_with_no_name_of_the_mods_own_shows_the_tag(tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "home"))
    world_public._PLAYSET_LOC.clear()
    ps = Playset(game_dir=_game(tmp_path), mods=[Mod.load(_mod(tmp_path, own_names=False))])
    out = playset_names.compute(ps)
    world_public._PLAYSET_LOC.clear()
    assert "RUS" not in out
    assert playset_names.label(out.get("RUS"), "RUS") == "RUS"
    assert dict(setup_model.load_countries(ps.game_dir, ps))["RUS"] == "RUS"


def test_1048_colours_are_the_playsets(playset):
    colours = playset_names.colours(playset)
    assert colours["RUS"] == "#c80000"                 # the mod's kx_colors.txt over colors.txt
    assert colours["FRA"] == "#0000c8"


def test_1048_play_ai_and_the_setup_window_list_the_playsets_names(playset, tmp_path):
    # the setup window reads the cache only: before it exists, the base list less the reused tag
    waiting = dict(setup_model.load_countries(playset.game_dir, playset, cached_only=True))
    assert waiting["RUS"] == "RUS" and VANILLA_RUS not in waiting.values()
    listed = dict(setup_model.load_countries(playset.game_dir, playset))   # play-ai: reads them
    assert listed["RUS"] == "Russian Republic" and listed["FRA"] == "Commune of France"
    assert (tmp_path / "home" / playset_names.CACHE_NAME).is_file()
    cached = dict(setup_model.load_countries(playset.game_dir, playset, cached_only=True))
    assert cached["RUS"] == "Russian Republic"


def test_1048_a_session_reads_the_mods_its_session_file_recorded(playset, tmp_path):
    user = tmp_path / "user"
    _write(user / "mod" / "synth.mod", f'name="SynthRedux"\npath="{playset.mods[0].path.as_posix()}"\n')
    session = tmp_path / "session"
    _write(session / "session.json", json.dumps({"mods": ["mod/synth.mod"], "user_dir": str(user)}))
    from hoi4_harness import chat_gui

    names, colours = chat_gui.playset_names_and_colours(playset.game_dir, session)
    assert names["RUS"] == "Russian Republic" and colours["RUS"] == "#c80000"


def test_1048_the_panel_shows_the_games_current_name_first(tmp_path):
    from hoi4_harness.chat import ChatLog
    from hoi4_harness.chat_gui import ChatModel
    from hoi4_harness.players import PlayersRegistry

    log = ChatLog(tmp_path / "chat.jsonl")
    model = ChatModel(log, PlayersRegistry(tmp_path / "players.json"), ["GER"],
                      {"RUS": "Russian Republic"})
    assert model.name("RUS") == "Russian Republic"
    playset_names.CountryNames(tmp_path / playset_names.LIVE_NAME).write({"RUS": "Russian Empire"})
    assert model.name("RUS") == "Russian Empire"
    assert model.name("ITA") == "ITA"


def test_1048_the_panel_opens_without_waiting_for_the_names(tmp_path, monkeypatch):
    from hoi4_harness import chat_gui

    release = threading.Event()

    def slow(game_dir, session_dir=None):
        release.wait(10)
        return {"RUS": "Russian Republic"}, {"RUS": "#c80000"}

    monkeypatch.setattr(chat_gui, "playset_names_and_colours", slow)
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "home"))
    started = time.monotonic()
    model = chat_gui.default_model(tmp_path / "chat.jsonl", me="GER", ais=["RUS"],
                                   background=True)
    assert time.monotonic() - started < 5
    assert model.name("RUS") == "RUS"
    release.set()
    for _ in range(100):
        if model.names:
            break
        time.sleep(0.05)
    assert model.name("RUS") == "Russian Republic" and model.colours["RUS"] == "#c80000"


@pytest.fixture
def prompt_playset():
    before = dict(baked.PLAYSET)
    baked.set_playset({"RUS": "Russian Republic", "GER": "German Empire"}, "SynthRedux")
    yield
    baked.PLAYSET.clear()
    baked.PLAYSET.update(before)


def test_1048_the_plan_prompt_names_countries_and_the_mod(prompt_playset):
    text = baked.framing("RUS")
    assert text.startswith("You are Russian Republic (RUS) in Hearts of Iron IV 1.20 with the mod "
                           "SynthRedux")
    assert "A person plays German Empire (GER)." == baked.others_text("RUS", "GER")
    assert "German Empire (GER)" in baked.others_text("RUS", "GER", person=False)


def test_1048_the_chat_prompt_names_countries_and_the_mod(prompt_playset):
    from hoi4_harness.responder import Responder

    r = object.__new__(Responder)
    r._tag_names = lambda: {"GER": "German Empire"}
    assert r._who("RUS") == "Russian Republic (RUS)"
    assert r._who("GER") == "German Empire (GER)"
    assert r._who("ITA") == "ITA"
    assert r._game_text() == "Hearts of Iron IV 1.20 with the mod SynthRedux"


def _kaiserredux() -> Path | None:
    from hoi4_harness.setup_model import find_install

    game = find_install()
    if game is None:
        return None
    for folder in (game.parent.parent / "workshop/content/394360/2076426030",):
        if (folder / "descriptor.mod").is_file():
            return folder
    return None


@pytest.mark.skipif(os.environ.get("CI") == "true" or _kaiserredux() is None,
                    reason="needs the installed game and KaiserreduX")
def test_1048_installed_kaiserredux(tmp_path):
    from hoi4_harness.setup_model import find_install

    world_public._PLAYSET_LOC.clear()
    ps = Playset(game_dir=find_install(), mods=[Mod.load(_kaiserredux())])
    out = playset_names.names(ps, tmp_path)
    world_public._PLAYSET_LOC.clear()
    assert "RUS" in world_public.redefined_tags(ps)
    assert out["RUS"] == "Russian Republic"
    assert out["FRA"] == "Commune of France"
    assert VANILLA_RUS not in out.values()
    assert playset_names.colours(ps).get("RUS")
