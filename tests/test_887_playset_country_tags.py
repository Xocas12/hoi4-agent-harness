"""#887: play-ai refuses a country the playset does not define, before it backs up anything."""

from __future__ import annotations

import json
from pathlib import Path

from hoi4_harness import play_session
from hoi4_harness.multi_llm import unknown_countries


def _game(root: Path) -> Path:
    tags = root / "game" / "common" / "country_tags"
    tags.mkdir(parents=True)
    (tags / "00_countries.txt").write_text(
        '# vanilla\nGER = "countries/Germany.txt"\nENG = "countries/UK.txt"\n'
        'SOV = "countries/Soviet.txt"\nPOL = "countries/Poland.txt"\n# XXQ = "commented"\n',
        encoding="utf-8")
    return root / "game"


def _user(root: Path, mod: Path | None = None) -> Path:
    user = root / "user"
    (user / "mod").mkdir(parents=True)
    enabled = []
    if mod is not None:
        (user / "mod" / "owb.mod").write_text(f'name="OWB"\npath="{mod.as_posix()}"\n',
                                              encoding="utf-8")
        enabled.append("mod/owb.mod")
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": enabled}), encoding="utf-8")
    return user


def _mod(root: Path) -> Path:
    mod = root / "owb"
    (mod / "common" / "country_tags").mkdir(parents=True)
    (mod / "descriptor.mod").write_text('name="OWB"\n', encoding="utf-8")
    (mod / "common" / "country_tags" / "01_owb.txt").write_text(
        'NCR = "countries/NCR.txt"\n', encoding="utf-8")
    return mod


def _session(root: Path, me, ais, *, mod=None, vanilla=False) -> play_session.Session:
    return play_session.Session(me, ais, game_dir=_game(root), user_dir=_user(root, mod),
                                run_root=root / "runs", launch_game=False, vanilla=vanilla)


def test_887_an_unknown_tag_is_refused_naming_it(tmp_path):
    problems = unknown_countries("GER", ["XXQ"], _session(tmp_path, "GER", ["XXQ"]).country_tags())
    assert len(problems) == 1 and problems[0].startswith("XXQ is not a country of the playset")


def test_887_an_unknown_own_country_is_refused_too(tmp_path):
    tags = _session(tmp_path, "QQQ", ["GER"]).country_tags()
    assert [p.split()[0] for p in unknown_countries("QQQ", ["GER"], tags)] == ["QQQ"]


def test_887_vanilla_tags_start(tmp_path):
    tags = _session(tmp_path, "POL", ["GER", "SOV"]).country_tags()
    assert tags >= {"GER", "ENG", "SOV", "POL"} and "XXQ" not in tags
    assert unknown_countries("POL", ["GER", "SOV"], tags) == []


def test_887_a_mod_only_tag_starts_when_the_playset_loads_the_mod(tmp_path):
    mod = _mod(tmp_path)
    tags = _session(tmp_path, "GER", ["NCR"], mod=mod).country_tags()
    assert "NCR" in tags and unknown_countries("GER", ["NCR"], tags) == []


def test_887_a_mod_only_tag_is_refused_under_vanilla(tmp_path):
    mod = _mod(tmp_path)
    tags = _session(tmp_path, "GER", ["NCR"], mod=mod, vanilla=True).country_tags()
    assert [p.split()[0] for p in unknown_countries("GER", ["NCR"], tags)] == ["NCR"]


def test_887_a_close_tag_is_suggested(tmp_path):
    tags = _session(tmp_path, None, ["GRE"]).country_tags()
    assert "did you mean GER" in unknown_countries(None, ["GRE"], tags)[0]


def test_887_an_unreadable_playset_refuses_nothing(tmp_path):
    assert unknown_countries("GER", ["XXQ"], None) == []


def test_887_play_ai_refuses_naming_the_tag_before_any_backup(tmp_path, monkeypatch):
    session = _session(tmp_path, "GER", ["XXQ"])
    called, said = [], []
    monkeypatch.setattr(session, "prepare_playset", lambda: called.append("prepare"))
    monkeypatch.setattr(session, "out", said.append)
    assert session.run() == 1
    assert any(line.startswith("Cannot start: XXQ is not a country") for line in said)
    assert called == [] and not list((tmp_path / "user").glob("*backup*"))
