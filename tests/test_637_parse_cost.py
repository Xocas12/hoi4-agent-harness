"""#637: what a tree build spends reading one save, cut without changing what is read.

Rehearsal 10 leg 2's first build read the 1941-10-02 save after 241 s. Offline on the 75 MB
save of 1941-09-14 a repeat build took 34 s, of which the public parse was a token walk of the
whole save (most of it never looked at) and the own read searched the countries' container
from its start once per country. Synthetic saves here; the real-save numbers are in the PR."""

from __future__ import annotations

import re
import types

import pytest

from hoi4_harness import world_public as WP
from hoi4_harness.adapters import savegame as sg

#: Every block world_public._Reader reads, with blocks around and inside them it never reads
#: (map data, a division's insides, AI plans), strings with braces in them, and deep nesting.
SAVE = b'''HOI4txt
player="GER"
date="1939.9.14.12"
provinces={ 1={ controller="GER" buildings={ fort={ level=1 } } } 2={ owner="POL" } }
ai={ GER={ plans={ a={ b={ c={ d={ e={ x="}" } } } } } } } }
states={
\t64={ owner="GER" controller="GER" manpower_pool={ size=100 } buildings={ x={ level=2 } } }
\t10={ owner="POL" controller="GER" history={ owner="SOV" victory_points={ 1 2 } } }
}
countries={
\tGER={
\t\toriginal_tag="GER" cosmetic_tag="GER_X" capital=64 original_capital=64
\t\tpolitics={ ruling_party=fascism ideas={ "a_idea" b_idea } timed_idea={ idea=t1 days=30 }
\t\t\tparties={ fascism={ popularity=60 owner="nested" } } }
\t\tfocus={ current="GER_focus" progress=10.5 completed="GER_one" completed="GER_two"
\t\t\tpaused={ x=1 } }
\t\tflags={ my_flag={ value=2 date="1939.1.1.1" deep={ value=9 } } }
\t\tdynamic_modifier={ mod={ modifier="dyn_one" value={ 1.5 2.5 } other={ 7 } } }
\t\ttheatres={ theatre={ volunteers_theatre="T1" more={ volunteers_theatre="nope" } } }
\t\tunits={ division={ name="1. Inf" expeditionary_owner="ITA"
\t\t\tstats={ org=10 deep={ expeditionary_owner="nope" } } } division={ name="2. Inf" } }
\t\tvolunteers_sent={ { id=30 type=51 } { id=5 type=51 } }
\t\tvolunteers_transfer={ from="GER" to="SPR" inner={ from="x" to="y" } }
\t\tdiplomacy={ capitulated=no capitulated_date="1939.1.1"
\t\t\tactive_relations={ POL={ cached_sum=-10 truce_until="1940.1.1.1"
\t\t\t\twar_relation={ first="GER" second="POL" start_date="1939.9.1.1" score={ first="Q" } }
\t\t\t\topinion={ modifier="m1" value=-20 date="1940.1.1" do_not_expire=yes }
\t\t\t\ttrade={ first="GER" second="POL" } } }
\t\t\twargoals={ wg={ type="take_state" wargoaldata_recipient="POL" expire="1940.1.1"
\t\t\t\tstates={ 10 11 } other={ 12 } } }
\t\t\tunknown={ x={ y={ capitulated=yes } } } }
\t\tai_area={ GER={ capitulated=yes } }
\t}
\tPOL={ capital=10 politics={ ruling_party=neutrality }
\t\tunits={ division={ name="a" } }
\t\tdiplomacy={ capitulated=yes capitulated_date="1939.10.2.1" } }
}
faction={ name="Axis" ideology=fascism members={ "GER" "ITA" } upgrades={ slots={ { name="x" } } }
\tnested={ members={ "NOPE" } } }
threat={ threat={ threat=0.1 tag="GER" label="Sent volunteers" deep={ tag="X" } }
\tother={ threat={ tag="NO" label="no" } } }
weather={ regions={ 5={ region=5 temperature=12.5 rain_light=yes inner={ snow=yes } } }
\tprovinces={ 7={ province=7 temperature=-1 mud=yes snow=0.5 } }
\tforecast={ 1={ x=1 } } }
equipments={ { id={ id=1 type=2 } name="}{" } }
'''


@pytest.fixture
def counted(monkeypatch):
    calls = {"value": 0, "opened": 0}
    for name in calls:
        real = getattr(WP._Reader, name)

        def wrap(self, *args, _real=real, _name=name):
            calls[_name] += 1
            return _real(self, *args)

        monkeypatch.setattr(WP._Reader, name, wrap)
    return calls


def test_637_the_public_parse_skips_blocks_it_never_reads_and_reads_the_same_world():
    full = WP.parse(SAVE, skip=False)
    fast = WP.parse(SAVE)
    assert fast == full
    ger = fast.countries["GER"]
    assert (ger.divisions, ger.volunteers_sent, ger.focus, ger.completed) == (
        2, 2, "GER_focus", ["GER_one", "GER_two"])
    assert ger.flags == {"my_flag": (2, "1939.1.1.1")} and ger.dynamic == {"dyn_one": [1.5, 2.5]}
    assert ger.ideas == ["a_idea", "b_idea"] and ger.timed == {"t1": 30}
    assert ger.volunteer_theatres == {"T1"} and ger.capitulated is False
    assert fast.countries["POL"].capitulated is True
    assert fast.owners == {64: "GER", 10: "POL"} and fast.controllers == {64: "GER", 10: "GER"}
    assert fast.relations == {("war_relation", "GER", "POL"): "1939.9.1.1"}
    assert fast.expeditionaries == {("ITA", "GER"): 1} and fast.transfers == {("GER", "SPR")}
    assert fast.wargoals == [("GER", "POL", "take_state", 2, "1940.1.1")]
    assert fast.factions == [("Axis", "fascism", ["GER", "ITA"])]
    assert fast.opinions == {("GER", "POL"): -10}
    assert fast.opinion_modifiers == {("GER", "POL"): [("m1", -20.0, "1940.1.1", True)]}
    assert fast.weather_regions == {5: {"weather": ["rain_light"], "temperature": 12.5}}
    assert fast.ground == {7: (-1.0, True, 0.5)}
    assert [t[:2] for t in fast.tension] == [("GER", "Sent volunteers")]


def _values(data: bytes) -> int:
    """The reader calls the full walk makes: every token that is not a brace, ``=`` or a key."""
    out = 0
    for match in WP._TOKEN.finditer(data):
        token = match.group()
        if token not in (b"=", b"{", b"}") and data[match.end():match.end() + 8].lstrip()[:1] != b"=":
            out += 1
    return out


#: The map and a division's insides as a real save has them: many values nothing reads.
BULK = SAVE + b"map={ " + b"{ a=1 b=2 c={ 1 2 3 } } " * 200 + b"}\n"


def test_637_the_public_parse_makes_no_reader_call_inside_a_skipped_block(counted):
    WP.parse(BULK)
    assert _values(BULK) > 1000
    assert counted["value"] == 66, counted                  # the values in the blocks it reads


def test_637_a_save_that_ends_inside_a_skipped_block_still_reads_what_came_before():
    cut = SAVE[:SAVE.index(b"weather=")] + b"junk={ a={ b={ c=1 "
    assert WP.parse(cut) == WP.parse(cut, skip=False)
    assert WP.parse(cut).countries["GER"].divisions == 2


def _countries_text(n: int = 12) -> str:
    rows = "".join(f'\tC{i:02d}={{\n\t\tcapital={i}\n\t\tunits={{ division={{ name="d{i}" }} }}\n\t}}\n'
                   for i in range(n))
    return f'date="1939.9.1.1"\nstates={{\n\t1={{ owner="C00" }}\n}}\ncountries={{\n{rows}}}\nfaction={{ }}\n'


class _Counting:
    """``re`` for savegame, counting the scans made from the countries' container's start."""

    def __init__(self, start: int):
        self.start, self.scans = start, 0

    def compile(self, pattern, flags=0):
        real = re.compile(pattern, flags)
        outer = self

        class Pattern:
            def search(self, text, pos=0, *rest):
                outer.scans += pos == outer.start
                return real.search(text, pos, *rest)

            def finditer(self, text, pos=0, *rest):
                outer.scans += pos == outer.start
                return real.finditer(text, pos, *rest)

            def __getattr__(self, name):
                return getattr(real, name)

        return Pattern()

    def __getattr__(self, name):
        return getattr(re, name)


def test_637_the_countries_container_is_searched_once_per_save_not_once_per_country(monkeypatch):
    text = _countries_text()
    start = text.index("countries={") + len("countries=")
    probe = _Counting(start)
    monkeypatch.setattr(sg, "re", types.SimpleNamespace(compile=probe.compile, M=re.M,
                                                        escape=re.escape, sub=re.sub,
                                                        search=re.search, finditer=re.finditer))
    blocks = [sg.country_block(text, f"C{i:02d}") for i in range(12)]
    assert [b["capital"] for b in blocks] == [str(i) for i in range(12)]
    assert probe.scans <= 1, probe.scans


def test_637_a_country_is_read_the_same_from_the_index_as_by_its_own_search():
    text = _countries_text() + "countries_extra={ }\n"
    for i in range(12):
        tag = f"C{i:02d}"
        assert sg.country_block(text, tag) == sg.parse_clausewitz(
            text[text.index(f"\t{tag}="):]).get(tag)
    assert sg.country_block(text, "ZZZ") is None
    assert sg.country_block(text, "C0") is None


ODD = [
    "a=1 b={ c=2 } b=3 { x=1 } y",
    "a=} b=1",
    "x={ y={ z=1 } } } after=2",
    "k=",
    'q="a \\" b" r={ "s" t }',
    "a={ b=",
    "# comment { \n a={ # x }\n b=1 }",
    "a={ { } { 1 2 } }",
    "",
    "} a=1",
    "a=={ b=1 }",
]


@pytest.mark.parametrize("text", ODD)
def test_637_the_clausewitz_parser_without_recursion_reads_as_the_recursive_one(text):
    import json

    old, new = sg._parse_clausewitz_recursive(text), sg.parse_clausewitz(text)
    assert json.dumps(new) == json.dumps(old)


def test_637_the_index_and_the_brace_scan_step_over_shallow_blocks_with_strings_inside():
    text = ('date="1939.1.1"\nbig={ a={ b={ c={ d={ e="}" } } } } f={ "{" } g={ #x }\n} }\n'
            'next={ 1 2 }\nlast=3\n')
    spans = sg.top_level_spans(text)
    assert sorted(spans) == ["big", "date", "last", "next"]
    big = text.index("big=") + len("big=")
    assert sg._closing_brace(text, big) == text.index("\nnext=")
    assert sg._closing_brace(text, text.index("{ 1 2")) == text.index("\nlast=")
