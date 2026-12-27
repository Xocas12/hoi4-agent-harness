"""#1159: what play-ai tells the model in a game that is not vanilla. Each test reads the finished
texts (every role's system prompt, the planning prompt, the tools, the reference files), once per
playset: vanilla, a total conversion, a mod that adds to vanilla."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    baked,
    guide_view,
    playset_text,
    policy_effects,
    responder,
    tools,
    world_file,
    world_news,
)
from hoi4_harness.guidance import scope as S
from hoi4_harness.identifiers import Playset

WORKSHOP = Path("C:/Program Files (x86)/Steam/steamapps/workshop/content/394360")
GAME = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
ROLES = ("chat", "quick", "speak", "urgent", "plan")
#: Words of the vanilla facts that reached a KaiserreduX country.
VANILLA_FACTS = ("Ethiopia", "a democracy pays", "half for a democracy", "a fascist country", "e.g. SOV",
                 "as they happened in history", "checked numbers", "players' opinions", "Sudetenland",
                 "for a neutral country", "democracies in vanilla")


def _file(root: Path, name: str, text: str = "x = 1\n") -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def game(tmp_path):
    root = tmp_path / "game"
    for folder in S.WORLD:
        for i in range(4):
            _file(root, f"{folder}/base_{i}.txt")
    _file(root, "common/country_tags/00.txt", 'GER = "a.txt"\nSOV = "b.txt"\nFRA = "c.txt"\n')
    _file(root, "common/defines/00_defines.lua", "NDefines = { NDiplomacy = {\n EMBARGO_COST = 100, -- once\n"
          " EMBARGO_THREAT_THRESHOLD = 30,\n BASE_IMPROVE_RELATION_COST = 10,\n"
          " BASE_CONDITIONAL_PEACE_MONTHS = 3,\n"
          " BASE_CONDITIONAL_PEACE_WARESCORE_RATIO = 0.5,\n} }\n")
    _file(root, "history/countries/FRA - France.txt", "set_politics = { ruling_party = democratic }\n")
    return root


def _mod(tmp_path, game, name, files=(), replace=()):
    root = tmp_path / name
    _file(root, "descriptor.mod", f'name = "{name}"\n' + "".join(f'replace_path = "{r}"\n' for r in replace))
    for file, text in dict(files).items():
        _file(root, file, text)
    return Playset.from_paths(game, [root])


@pytest.fixture
def conversion(tmp_path, game):
    return _mod(tmp_path, game, "Other World", {
        "common/country_tags/00.txt": 'GER = "a.txt"\nRUS = "b.txt"\nFRA = "c.txt"\n',
        "common/bookmarks/a.txt": "bookmarks = { bookmark = { date = 1933.3.4.12 default = yes } }\n",
        "common/defines/z.lua": "NDefines.NDiplomacy.EMBARGO_COST = 50 -- Vanilla is 100\n",
        "history/countries/FRA - Commune.txt": "set_politics = { ruling_party = syndicalist }\n"},
        replace=("history/states", "history/countries", "common/national_focus", "common/country_tags"))


@pytest.fixture
def small(tmp_path, game):
    return _mod(tmp_path, game, "Better Rifles", {"common/units/a.txt": "x"})


def _responder(playset):
    r = responder.Responder.__new__(responder.Responder)
    r.tag, r.person, r.llm_tags, r.live, r.instructions, r.brief = "FRA", "GER", [], True, None, None
    r.channel, r.news, r.sight = SimpleNamespace(index=SimpleNamespace(playset=playset)), None, None
    r._log = lambda *a: None
    return r


def _texts(playset, tmp_path) -> dict[str, str]:
    """Each static text a play-ai country is given, by name."""
    playset_text.use(playset)
    r = _responder(playset)
    out = {f"system {role}": r.system_text(role) for role in ROLES}
    out |= {f"plan {start}": baked.system_prompt("FRA", "GER", start=start) for start in baked.STARTS}
    for live in (True, False):
        specs = tools.order_specs("FRA", live=live, clock=True) + tools.chat_specs("FRA", live=live)
        out[f"tools live={live}"] = json.dumps(tools.to_mcp(specs), ensure_ascii=False)
    for path in tools.write_reference(tmp_path / "tree", "FRA", live=True):
        out[path.name] = path.read_text(encoding="utf-8")
    out["looks"] = baked._look_offer()
    out["index"] = _index(tmp_path)
    out["guarantee"] = policy_effects.guarantee_refused()
    out["guide"] = json.dumps(guide_view.guide(SimpleNamespace(index=r.channel.index), "basic"))
    return out


def _index(tmp_path) -> str:
    """The world folder's INDEX.md, which every prompt carries, built before any save."""
    for name in ("saves", "game"):
        (tmp_path / name).mkdir(exist_ok=True)
    (tmp_path / "game.log").write_text("", encoding="utf-8")
    world = world_file.WorldFile(tmp_path / "world", "FRA", "GER", save_dir=tmp_path / "saves",
                                 log_path=tmp_path / "game.log", game_dir=tmp_path / "game")
    world.refresh()
    return (tmp_path / "world" / "INDEX.md").read_text(encoding="utf-8")


def _found(texts: dict[str, str]) -> set[str]:
    return {fact for fact in VANILLA_FACTS for text in texts.values() if fact in text}


def test_1159_a_conversion_is_told_none_of_the_vanilla_facts(conversion, tmp_path):
    texts = _texts(conversion, tmp_path)
    assert {name: [f for f in VANILLA_FACTS if f in text] for name, text in texts.items()
            if any(f in text for f in VANILLA_FACTS)} == {}
    # what the engine and the order do is still said
    assert "limited peace conference. The one shortcut" in texts["system chat"]
    assert "This order takes 100 political power" in texts["orders.md"]
    assert "3 months" in texts["system chat"] and "at least 50%" in texts["system chat"]


def test_1159_a_conversion_is_told_nothing_more_about_how_to_play(conversion, tmp_path):
    vanilla, other = _texts(None, tmp_path), _texts(conversion, tmp_path)
    for name in vanilla:
        if name != "guide":
            assert len(other[name]) <= len(vanilla[name]) + len(" with the mod Other World"), name
    assert "do not" not in other["guide"]


def test_1159_vanilla_texts_are_byte_identical(game, tmp_path, monkeypatch):
    playset = Playset.from_paths(game)
    fitted = _texts(playset, tmp_path)
    assert _found(fitted) == set(VANILLA_FACTS)      # the list above names words that are really said
    monkeypatch.setattr(playset_text.Fitter, "text", lambda self, text: text)
    monkeypatch.setattr(playset_text.Fitter, "schema", lambda self, node: node)
    assert _texts(playset, tmp_path) == fitted
    monkeypatch.undo()
    playset_text.use(playset)
    text = "(Italy's war on Ethiopia can)"
    assert playset_text.fit(text) is text


def test_1159_a_small_mod_keeps_them_marked_as_the_base_games(small, tmp_path):
    texts = _texts(small, tmp_path)
    assert "(in the base game, Italy's war on Ethiopia can)" in texts["system chat"]
    assert "in the base game a democracy pays 50" in texts["orders.md"]
    assert "in the base game half for a democracy" in texts["orders.md"]
    assert "in the base game e.g. 25% for a democracy" in texts["guarantee"]
    assert "The base game sets up the historical situation" in texts["plan 1939"]
    assert "vanilla's checked numbers" in texts["system plan"]
    assert "e.g. SOV" in texts["plan 1936"]          # the tag exists in this playset


def test_1159_the_playsets_own_numbers_replace_vanillas(tmp_path, game):
    mod = _mod(tmp_path, game, "Costs", {"common/defines/z.lua":
               "NDefines.NDiplomacy.BASE_IMPROVE_RELATION_COST = 25\n"
               "NDefines.NDiplomacy.BASE_CONDITIONAL_PEACE_MONTHS = 6 -- Vanilla is 3\n"
               "NDefines.NDiplomacy.EMBARGO_COST = 50\n"
               "-- NDefines.NDiplomacy.BASE_SEND_ATTACHE_COST = 7\n"})
    texts = _texts(mod, tmp_path)
    assert "improve relations (25 political power" in texts["orders.md"]
    assert "send an attache (100 political power" in texts["orders.md"]
    assert "at least 6 months" in texts["system chat"]
    assert "a democracy pays" not in texts["orders.md"]     # built on a price this mod changed


def test_1159_the_start_is_the_conversions_own_bookmark(conversion, small):
    playset_text.use(conversion)
    assert baked.start_text("1936") == "starting 4 March 1933"
    playset_text.use(small)
    assert baked.start_text("1936") == baked.STARTS["1936"]
    with pytest.raises(ValueError):
        baked.start_text("1941")


def test_1159_names_before_a_save_use_the_playsets_own_history(conversion, game):
    raw = {"FRA_democratic": "French Republic", "FRA_syndicalist": "Commune of France"}
    for playset, name in ((conversion, "Commune of France"), (Playset.from_paths(game), "French Republic")):
        playset_text.use(playset)
        r = _responder(playset)
        r.sight = SimpleNamespace(tree=SimpleNamespace(_public=None, _names=raw, game_dir=game))
        assert r._tag_names()["FRA"] == name


def test_1159_a_conversions_news_id_is_not_read_as_vanillas(conversion):
    def item():
        return world_news.event_item("news.239", 1, "FRA", "FRA", day="1936-05-01")

    assert "joined" in item().text
    playset_text.use(conversion)
    assert item() is None or "SOV" not in item().text


def test_1159_the_persons_own_words_are_not_changed(conversion):
    playset_text.use(conversion)
    r = _responder(conversion)
    r.instructions = "Copy the 1935 trick (Italy's war on Ethiopia can)"
    assert r.instructions in r.system_text("plan")


def test_1159_every_replaced_sentence_is_still_said_in_vanilla(tmp_path):
    said = "\n".join([*_texts(None, tmp_path).values(), "\n".join(baked_descriptions())])
    said = said.replace('\\"', '"')
    assert [f.old for f in playset_text.FACTS if f.old not in said] == []
    assert [w for _n, v, w in playset_text.NUMBERS if w.format(v) not in said] == []


def baked_descriptions():
    return [tools._description(kind, live) for kind in tools.kinds(True) for live in (True, False)]


@pytest.mark.skipif(not (WORKSHOP / "2076426030").is_dir(), reason="needs KaiserreduX from the Workshop")
def test_1159_kaiserredux(tmp_path):
    playset = Playset.from_paths(GAME, [WORKSHOP / "2076426030"])
    texts = _texts(playset, tmp_path)
    assert _found(texts) == set()
    fitter = playset_text.current()
    assert fitter.conversion and fitter.changed == {"EMBARGO_COST": "50", "EMBARGO_THREAT_THRESHOLD": "-1"}
    assert baked.start_text("1936") == "starting 1 January 1936"
    base = set(re.findall(r"^\s*([A-Z][A-Z0-9]{2})\s*=", "".join(
        p.read_text(encoding="utf-8-sig") for p in (GAME / "common/country_tags").glob("*.txt")), re.M))
    named = {t for text in texts.values() for t in re.findall(r"(?<!\w)[A-Z][A-Z0-9]{2}(?!\w)", text)}
    assert named & (base - fitter.tags) == set()     # no tag the mod does not have
