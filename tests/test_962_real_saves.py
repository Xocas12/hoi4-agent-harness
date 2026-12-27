"""#962 on real saves: the industry of a country read entry by entry is the industry a parse of
the three blocks whole gives, the peace page's facts are the ones the count from character to
character and the patterns' own search gave, and an index and its twin give the lines each
worked out for itself.

test_962_plugin_reads.py holds each to its old result on small texts, on every machine. This
file does it on whole real saves (65 to 79 MB each), which CI does not have. It is skipped
unless a folder of them is named:

    HOI4_REAL_SAVES   a folder with copies of at least six real saves (*.hoi4, as text)

and then run as ``python -m pytest tests/test_962_real_saves.py -q``. About a minute a save.
"""

from __future__ import annotations

import dataclasses
import os
import re
from pathlib import Path

import pytest

from hoi4_harness import industry_save, peace
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex

try:
    import numpy as np
except Exception:  # noqa: BLE001 - numpy is optional; there is then no index and nothing to compare
    np = None

SAVES = os.environ.get("HOI4_REAL_SAVES", "")
TAGS = ("GER", "SOV", "ENG")


def real_saves() -> list[Path]:
    return sorted(Path(SAVES).glob("*.hoi4")) if SAVES and Path(SAVES).is_dir() else []


pytestmark = pytest.mark.skipif(len(real_saves()) < 6 or np is None,
                                reason="needs HOI4_REAL_SAVES (see the module's docstring) and numpy")


@pytest.fixture(autouse=True)
def own_save(monkeypatch):
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    monkeypatch.setattr(sg, "_CUT", None, raising=False)
    monkeypatch.setattr(sg, "_TEXT_MEMO", None)
    saveindex.forget()
    yield
    saveindex.forget()


def both_texts(save: Path) -> dict[str, str]:
    """The readers' text of a save (every CRLF made LF) and the plugin views' (CRLF kept), each
    with the index of its braces, as a responder holds them."""
    data = save.read_bytes()
    views = "".join(piece.decode("utf-8") for piece in saveindex.pieces(data))
    saveindex.adopt(views, data, crlf=False, multibyte=True)
    return {"readers": sg.read_text(save), "views": views}


def whole(text: str, tag: str) -> dict:
    """The three blocks as a parse of each whole gives them: what the read gave before."""
    out: dict = {"designs": {}, "states": {}, "province_buildings": {}}
    block = industry_save.find(text, "equipments", 0)
    for kind, body in industry_save.parse(text, block[0] + 1, block[1]):
        if isinstance(body, list):
            ident = industry_save.ref(industry_save.get(body, "id"))
            if ident:
                out["designs"][ident] = (kind or "", str(industry_save.get(body, "name", "") or ""),
                                         str(industry_save.get(body, "creator", "") or ""))
    block = industry_save.find(text, "states", 0)
    for ident, body in industry_save.parse(text, block[0] + 1, block[1]):
        if not isinstance(body, list):
            continue
        owner = str(industry_save.get(body, "owner", ""))
        controller = str(industry_save.get(body, "controller", "") or owner)
        if tag in (owner, controller):
            out["states"][str(ident)] = body
    block = industry_save.find(text, "provinces", 0)
    for ident, body in industry_save.parse(text, block[0] + 1, block[1]):
        buildings = industry_save.get(body, "buildings")
        if isinstance(buildings, list):
            levels = {k: int(industry_save.num(industry_save.get(v, "level")))
                      for k, v in buildings if isinstance(v, list)}
            if levels:
                out["province_buildings"][str(ident)] = levels
    return out


def same(industry, want: dict) -> bool:
    got = {"designs": industry.designs, "states": industry.states,
           "province_buildings": industry.province_buildings}
    return got == want and all(list(got[name]) == list(want[name]) for name in want)


def stepped(text: str, start: int) -> str:
    """``peace._block`` as it was: a count from character to character."""
    open_at = text.find("{", start)
    depth, i = 0, open_at
    while i < len(text):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[open_at + 1:i]
        i += 1
    return text[open_at + 1:]


def by_pattern(pattern: re.Pattern, begins: str, text: str, start: int = 0):
    return pattern.finditer(text, start)


def test_962_at_least_six_real_saves_are_compared():
    assert len(real_saves()) >= 6


@pytest.mark.parametrize("save", real_saves(), ids=lambda path: path.stem)
def test_962_the_industry_of_a_real_save_is_what_a_parse_of_the_blocks_whole_gives(save, monkeypatch):
    monkeypatch.setattr(industry_save, "_SEEN", {"designs": {}, "buildings": {}})
    for name, text in both_texts(save).items():
        assert saveindex.of(text) is not None, name
        for key in ("equipments", "states", "provinces"):
            block = industry_save.find(text, key, 0)
            assert block is not None and industry_save.entries(text, block), (name, key)
        for tag in TAGS:
            want = whole(text, tag)
            assert want["designs"] and want["province_buildings"], (name, tag)
            first = industry_save.read(text, tag)          # for the first tag of the first text: all new
            assert same(first, want), (name, tag, "first")
            again = industry_save.read(text, tag)          # every design and province seen before
            assert same(again, want), (name, tag, "again")
            assert dataclasses.asdict(first) == dataclasses.asdict(again), (name, tag)
        assert whole(text, "GER")["states"], name


@pytest.mark.parametrize("save", real_saves(), ids=lambda path: path.stem)
def test_962_the_peace_facts_of_a_real_save_are_the_ones_it_read_before(save, monkeypatch):
    for name, text in both_texts(save).items():
        got = peace.read_save(text)
        with monkeypatch.context() as before:
            before.setattr(peace, "_block", stepped)
            before.setattr(peace, "_from", by_pattern)
            want = peace.read_save(text)
        assert dataclasses.asdict(got) == dataclasses.asdict(want), name
        assert [list(part) for part in (got.states, got.cores, got.claims)] \
            == [list(part) for part in (want.states, want.cores, want.claims)], name
        assert got.states and got.cores, name
        wars = [m.end() - 1 for m in re.finditer(r"war_relation=\{", text)]
        found, at = [], text.find(peace._WAR)
        while at >= 0:
            found.append(at + len(peace._WAR) - 1)
            at = text.find(peace._WAR, at + len(peace._WAR))
        assert found == wars, name
        assert len(got.wars) <= len(wars), name


@pytest.mark.parametrize("save", real_saves()[:6], ids=lambda path: path.stem)
def test_962_an_index_and_its_twin_give_the_lines_of_a_real_save(save):
    data = save.read_bytes()
    kept = saveindex.build(data, crlf=False, multibyte=True)       # each of these two works
    made_lf = saveindex.build(data, crlf=True, multibyte=True)     # its lines out alone
    one = saveindex.build(data, crlf=False, multibyte=True)
    two = one.twin(True)
    for number, indent in enumerate(("", "\t", "\t\t", "\t\t\t")):
        (two if number % 2 else one).lines(indent)                  # which of the two works them out
        assert np.array_equal(one.lines(indent), kept.lines(indent)), repr(indent)
        assert np.array_equal(two.lines(indent), made_lf.lines(indent)), repr(indent)
        assert one.lines(indent).size == two.lines(indent).size > 0, repr(indent)
