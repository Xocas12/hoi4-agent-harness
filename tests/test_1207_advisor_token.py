"""#1207 hire_advisor by an advisor's idea token reaches the live table as its character id.

The picks alert names advisors by idea token; the live table holds character ids. The fixture
playset has SWE_minister with the token SWE_minister_adv."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import mb_ops
from hoi4_harness.identifiers import IdentifierIndex, Playset

GAME = Path(__file__).parent / "fixtures" / "modctx" / "game"


@pytest.fixture(scope="module")
def index() -> IdentifierIndex:
    return IdentifierIndex.build(Playset.from_paths(GAME))


def _norm(index, name, advisor, **more):
    order = {"name": name, "arguments": {"advisor_id": advisor, **more}}
    return mb_ops.normalise_order(order, index)["arguments"]


@pytest.mark.parametrize("name", ["hire_advisor", "fire_advisor"])
def test_1207_an_idea_token_becomes_its_character(index, name):
    assert _norm(index, name, "SWE_minister_adv")["advisor_id"] == "SWE_minister"


def test_1207_the_character_encodes_against_the_live_table(index):
    tables = mb_ops.Tables.from_json('{"tags": [], "technologies": [], "laws": [], "equipment": [], '
                                     '"buildings": [], "diplomacy": [], "research_levels": [], '
                                     '"steer_levels": [], "front_orders": [], "states": [], '
                                     '"regions": [], "sea_regions": [], "provinces": [], "extra": '
                                     '{"politics_live.hire_advisor.advisor_id": '
                                     '["GER_minister", "SWE_minister"]}}')
    args = _norm(index, "hire_advisor", "SWE_minister_adv")
    assert tables.number("politics_live.hire_advisor.advisor_id", args["advisor_id"]) == 2


def test_1207_a_character_or_unknown_name_passes_through(index):
    assert _norm(index, "hire_advisor", "SWE_minister")["advisor_id"] == "SWE_minister"
    assert _norm(index, "hire_advisor", "nobody_at_all")["advisor_id"] == "nobody_at_all"
    assert _norm(index, "hire_advisor", "SWE_minister_adv", slot="political_advisor")["slot"] \
        == "political_advisor"


def test_1207_other_orders_and_no_index_are_untouched(index):
    order = {"name": "take_decision", "arguments": {"advisor_id": "SWE_minister_adv"}}
    assert mb_ops.normalise_order(order, index)["arguments"]["advisor_id"] == "SWE_minister_adv"
    assert _norm(None, "hire_advisor", "SWE_minister_adv")["advisor_id"] == "SWE_minister_adv"
