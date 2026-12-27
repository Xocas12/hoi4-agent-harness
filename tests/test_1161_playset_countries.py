"""#1161: the words that name a country in chat and the countries ranked first are the playset's.
The conversion here is made up (no name of a real mod's), so nothing can lean on a table for one."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    chat_facts,
    decisions,
    live_rules,
    playset_countries,
    playset_text,
    responder,
    war_ledger,
    world_news,
    world_public,
)
from hoi4_harness.guidance import scope as S
from hoi4_harness.identifiers import Playset

COUNTRIES = {
    "MUS": ("red", "Russia", "Russian", "Moscow Commune"),
    "GAU": ("red", None, "French", "French Commune"),
    "NAF": ("blue", None, "French", "French State"),
    "ALB": ("blue", None, "British", "Kingdom of Britain"),
    "TEU": ("blue", None, "German", "German Empire"),
    "NOP": ("red", "Sweden", "Swedish", None),
    "CHA": ("red", None, "Zhili", "Zhili Clique"),
    "CHB": ("red", None, "Fengtian", "Fengtian Clique"),
}
LOC = 'l_english:\n CHA_blue_ADJ:0 "Chinese"\n CHB_blue_ADJ:0 "Chinese"\n GER:0 "Germania"\n'


def _write(root: Path, name: str, text: str) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")


@pytest.fixture
def game(tmp_path):
    root = tmp_path / "game"
    for folder in S.WORLD:
        for i in range(4):
            _write(root, f"{folder}/base_{i}.txt", "x = 1\n")
    _write(root, "common/country_tags/00.txt", 'GER = "a.txt"\nSOV = "b.txt"\n')
    return root


@pytest.fixture
def conversion(tmp_path, game):
    root = tmp_path / "other"
    _write(root, "descriptor.mod", 'name = "Other World"\n' + "".join(
        f'replace_path = "{r}"\n' for r in (*S.WORLD, "common/country_tags")))
    _write(root, "common/country_tags/00.txt", "".join(f'{t} = "{t}.txt"\n' for t in COUNTRIES))
    _write(root, "common/ideologies/a.txt", "ideologies = { red = { } blue = { } }\n")
    loc = LOC
    for n, (tag, (party, name, adj, shown)) in enumerate(COUNTRIES.items(), start=1):
        _write(root, f"history/countries/{tag} - x.txt", f"set_politics = {{ ruling_party = {party} }}\n")
        if tag != "NOP":        # Sweden is not on the map at the start
            _write(root, f"history/states/{n}.txt", f"state = {{ id = {n} history = {{ owner = {tag} }} }}\n")
        loc += f' {tag}:0 "{name}"\n' if name else ""
        loc += f' {tag}_{party}_ADJ:0 "{adj}"\n' + (f' {tag}_{party}:0 "{shown}"\n' if shown else "")
    _write(root, "localisation/english/x_l_english.yml", loc)
    _write(root, "common/bookmarks/a.txt", "bookmarks = { bookmark = { date = 1936.1.1.12 default = yes\n"
           ' "MUS" = { } "GAU" = { } "NAF" = { minor = yes } "---" = { } } }\n')
    playset = Playset.from_paths(game, [root])
    playset_text.use(playset)
    return playset


def _world(majors=(), **parties):
    c = {t: world_public.Country(t, ruling_party=parties.get(t, COUNTRIES[t][0]), major=t in majors)
         for t in COUNTRIES}
    return world_public.PublicWorld(countries=c, owners=dict(enumerate(COUNTRIES, start=1)))


def _tags(text: str) -> list[str]:
    return chat_facts.named_tags(text, "XXX")


def test_1161_a_word_in_chat_means_the_playsets_own_country(conversion):
    for word in ("russia", "the russians", "soviets", "USSR"):
        assert _tags(f"are {word} coming?") == ["MUS"], word
    assert set(_tags("the brits and germany")) == {"ALB", "TEU"}
    assert _tags("MUS or SOV?") == ["MUS"]                     # a tag of vanilla's names nobody
    assert _tags("what is happening in the east") == []


def test_1161_a_word_for_several_countries_lists_them(conversion):
    assert set(_tags("will france fight")) == {"GAU", "NAF"}
    line = playset_countries.several("will france fight russia")
    assert line == '"france" can mean 2 countries here: GAU, NAF.'
    # nobody is called China now: every country that could be, not a pick
    assert set(_tags("and china?")) == {"CHA", "CHB"}
    assert playset_countries.several("hello russia") == ""


def test_1161_the_chat_turn_is_given_the_candidates(conversion):
    r = responder.Responder.__new__(responder.Responder)
    r.tag, r.perception, r._log = "MUS", None, lambda *a: None
    r.world_news, r._now_date = world_news.WorldNews("MUS"), lambda: ""
    asked = r._asked_text([SimpleNamespace(text="how is france?", frm="person")])
    assert '"france" can mean 2 countries here: GAU, NAF.' in asked


def test_1161_a_claim_is_checked_under_the_playsets_tag(conversion):
    facts = "MUS annexed ALB"
    assert not chat_facts.unsupported("the soviets annexed something", facts, "TEU")
    assert chat_facts.unsupported("the germans annexed something", facts, "GAU")


def test_1161_words_follow_the_save(conversion):
    assert _tags("sweden?") == []                              # not on the map yet
    playset_countries.saw(_world(CHB="blue"), {"CHB_blue": "Republic of China", "CHB_blue_ADJ": "Chinese"})
    assert _tags("sweden?") == ["NOP"]
    assert _tags("china?") == ["CHB"]                          # now one country goes by it


def test_1161_the_majors_are_the_saves_else_the_bookmarks(conversion):
    assert playset_countries.majors(war_ledger.MAJORS) == ("MUS", "GAU")
    assert war_ledger._order(["ALB", "GAU", "MUS"]) == ["MUS", "GAU", "ALB"]
    assert live_rules.pair_tags("ALB", sorted(COUNTRIES))[:3] == ["ALB", "MUS", "GAU"]
    playset_countries.saw(_world(majors=("GAU", "TEU")), {})
    assert playset_countries.majors(war_ledger.MAJORS) == ("GAU", "TEU")
    assert world_news._major("TEU") and not world_news._major("MUS")
    # what an install numbers does not move with the save
    assert live_rules.pair_tags("ALB", sorted(COUNTRIES))[:3] == ["ALB", "MUS", "GAU"]


def test_1161_the_save_says_who_is_a_major(tmp_path):
    save = tmp_path / "a.hoi4"
    save.write_bytes(b'HOI4txt\ndate="1936.1.1.12"\ncountries={\n\tMUS={\n\t\tmajor=yes\n\t}\n'
                     b'\tGAU={\n\t\tcapital=3\n\t}\n}\n')
    world = world_public.read(save)
    assert [t for t, c in world.countries.items() if c.major] == ["MUS"]


def test_1161_the_diplomacy_question_starts_with_the_playsets_majors(conversion, monkeypatch):
    from hoi4_harness import diplo_live

    monkeypatch.setattr(diplo_live, "steer_targets", lambda index=None: ("ALB", "TEU", "GAU", "MUS"))
    desk = SimpleNamespace(tag="ALB", others=["TEU"])
    assert decisions.Desk._diplo_countries(desk) == ["TEU", "MUS", "GAU"]


def test_1161_vanilla_and_a_small_mod_keep_the_table(tmp_path, game):
    root = tmp_path / "small"
    _write(root, "descriptor.mod", 'name = "Better Rifles"\n')
    _write(root, "common/units/a.txt", "x = 1\n")
    for playset in (None, Playset.from_paths(game), Playset.from_paths(game, [root])):
        playset_text.use(playset)
        assert playset_countries.lexicon() is None and playset_countries.several("france and china") == ""
        assert _tags("russia, the baltics, the east") == ["EST", "LAT", "LIT", "SOV"]
        assert playset_countries.majors(war_ledger.MAJORS) == war_ledger.MAJORS
    playset_text.use(None)
    playset_countries.saw(_world(majors=("GAU",)), {})
    assert playset_countries.majors(war_ledger.MAJORS) is war_ledger.MAJORS
    assert chat_facts._mentions("x") is chat_facts._MENTIONS
