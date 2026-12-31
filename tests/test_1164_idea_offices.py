"""#1164: offices held by ideas (a conversion mod's ministers, chiefs of staff, manufacturers).

The fixture (tests/fixtures/office_mod) names nothing the way KaiserreduX does: its categories are
``cabinet``, ``general_staff``, ``makers``, ``paid_exit``, so the module can only find them by
their properties (slot entries, no law, not hidden, no type, cost, removal_cost).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import control_profile as CP
from hoi4_harness import idea_slots as I
from hoi4_harness import picks, politics_live
from hoi4_harness.identifiers import Mod, Playset
from hoi4_harness.modcontext import script as S

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
KX = Path(os.environ.get("HOI4_KX_DIR") or
          "C:/Program Files (x86)/Steam/steamapps/workshop/content/394360/2076426030")


@pytest.fixture
def index():
    return SimpleNamespace(playset=Playset(FIX / "kx_playset" / "game", [Mod.load(FIX / "office_mod")]))


def _one_if(line: str):
    """The line's top-level nodes: the price worked out (advisor_price's set-up, whose own ``if``
    only floors the factor), then the one ``if`` that guards every change."""
    nodes = S.parse(line)
    *before, last = nodes
    assert last[0] == "if", line
    assert {n[0] for n in before} <= {"set_variable", "add_to_variable", "multiply_variable",
                                      "subtract_from_variable", "if"}, before
    assert all("idea" not in S.inline([n]) and "political_power =" not in S.inline([n])
               for n in before if n[0] == "if")
    return last[2]


def test_1164_categories_are_found_by_their_properties(index):
    found = I.slots(index)
    assert {"hidden_slot", "national_spirit"}.isdisjoint(found)
    offices = I.offices(index)
    assert {o.slot for o in offices.values()} == {"head_of_government", "staff_head", "tank_maker",
                                                  "treasurer"}
    assert found["person_of_influence"].count == 2
    assert (found["staff_head"].cost, found["staff_head"].removal_cost) == (150, 0)
    assert found["head_of_government"].removal_cost == -1
    assert "volunteer_only_fx" not in offices          # a law group is no office
    assert offices["GER_tanks_a"].cost == 120          # the idea's own cost wins
    assert offices["GER_tanks_b"].cost == 100          # else its category's


def test_1164_ministers_are_view_only_with_reason_party_and_what_sets_them(index):
    offices = I.offices(index)
    for minister in ("GER_chancellor_tot", "FRA_premier_pau"):
        assert offices[minister].fixed, minister
    assert not offices["GER_staff_new"].fixed
    assert I.ideology(index, offices["GER_chancellor_tot"]) == "totalist"
    assert I.set_by(index)["GER_chancellor_tot"] == ["a national focus", "an event"]
    with pytest.raises(I.OfficeError, match="always = no"):
        I.set_lines(index, "GER", "GER_chancellor_tot")
    with pytest.raises(I.OfficeError, match="removal_cost -1"):
        I.clear_lines(index, "GER", "GER_chancellor_tot")
    row: dict = {}
    picks._office_row(index, "GER_chancellor_tot", row)
    assert row["pick"].startswith("not on the screen")
    assert row["party"] == "totalist"
    assert row["set_by"] == "a national focus, an event"
    staff: dict = {}
    picks._office_row(index, "GER_staff_new", staff)
    assert staff == {"dismiss_cost": 0}
    kinds = {(p.kind, p.id) for p in picks.catalog(index)}
    assert ("i", "GER_chancellor_tot") in kinds and ("i", "GER_staff_new") in kinds


def test_1164_a_replace_is_one_guarded_effect_that_charges_once(index):
    [line] = I.set_lines(index, "GER", "GER_staff_new")
    block = _one_if(line)
    limit = S.inline(S.block(block, "limit"))
    # the idea's own allowed, visible (FROM read as the country) and available
    assert "tag = GER" in limit
    assert "ROOT = { NOT = { has_country_flag = no_staff } }" in limit
    assert "has_war = no" in limit
    # every holder's allowed_to_remove, and the screen's price (base times the slot's factor)
    assert "llmb_GER_office_can_free_staff_head = yes" in limit
    assert "modifier@staff_head_cost_factor" in line
    assert "check_variable = { llmb_adv_left > -0.01 }" in limit
    effects = [n[0] for n in block if n[0] != "limit"]
    # emptied and filled inside the same if, after its guard; charged exactly once
    assert effects.index("llmb_GER_office_free_staff_head") < effects.index("add_ideas")
    assert line.count("add_political_power") == 1
    assert "remove_ideas" not in line.split("limit", 1)[0]
    texts = I.mod_texts(index, "GER")
    free = texts[I.effects_file("GER")]
    assert "remove_ideas = GER_staff_old" in free and "FRA_staff" not in free
    trig = texts[I.triggers_file("GER")]
    assert ("OR = { NOT = { has_idea = GER_staff_old } AND = { has_country_flag = may_retire } }"
            in trig)


def test_1164_slots_with_several_places_and_paid_exits(index):
    [free] = I.set_lines(index, "GER", "GER_tanks_a")
    limit = S.inline(S.block(_one_if(free), "limit"))
    assert re.search(r"count_triggers = \{ amount = 2 has_idea = GER_tanks_b has_idea = GER_tanks_c", limit)
    assert "remove_ideas" not in free
    [swap] = I.set_lines(index, "GER", "GER_tanks_a", replace="GER_tanks_b")
    block = _one_if(swap)
    assert "has_idea = GER_tanks_b" in S.inline(S.block(block, "limit"))
    assert [n[0] for n in block if n[0] != "limit"][:2] == ["remove_ideas", "add_ideas"]
    with pytest.raises(I.OfficeError):
        I.set_lines(index, "GER", "GER_tanks_a", replace="FRA_staff")
    # a holder with a removal cost: the slot must be empty first, nothing is removed
    [paid] = I.set_lines(index, "GER", "GER_treasurer_a")
    assert "NOT = { has_idea = GER_treasurer_b }" in paid and "remove_ideas" not in paid
    [clear] = I.clear_lines(index, "GER", "GER_treasurer_b")
    assert "has_political_power > 24.99" in clear and "add_political_power = -25" in clear
    [clear0] = I.clear_lines(index, "GER", "GER_staff_old")
    assert "has_country_flag = may_retire" in clear0 and "add_political_power" not in clear0


def test_1164_refusals(index):
    with pytest.raises(I.OfficeError, match="PREV"):
        I.set_lines(index, "GER", "staff_prev")
    with pytest.raises(I.OfficeError, match="allowed"):
        I.set_lines(index, "GER", "FRA_staff")
    with pytest.raises(I.OfficeError, match="no office"):
        I.set_lines(index, "GER", "nobody")


def test_1164_live_ops_offer_only_pickable_offices(index):
    op = I.OfficeOp("set_idea_slot")
    politics_live.bind_index(index)
    try:
        enum = op.args_schema["idea"]["enum"]
        assert "GER_staff_new" in enum and "GER_chancellor_tot" not in enum
        assert "add_ideas = GER_staff_new" in op.effect_body("GER", {"idea": "GER_staff_new"})
        with pytest.raises(ValueError):
            op.effect_body("GER", {"idea": "FRA_staff"})
        politics_live.bind_index(SimpleNamespace(playset=Playset(FIX / "kx_playset" / "game", [])))
        with pytest.raises(TypeError):
            op.args_schema    # noqa: B018 - no offices: the op stays plan-only
    finally:
        politics_live.bind_index(None)
    for kind in ("set_idea_slot", "clear_idea_slot"):
        assert CP.Profile.kind_domains(kind) == ["politics"]


@pytest.mark.skipif(not (GAME / "common" / "idea_tags").is_dir(), reason="needs the 1.20 install")
def test_1164_vanilla_has_no_offices():
    vanilla = SimpleNamespace(playset=Playset(GAME, []))
    assert I.slots(vanilla) == {} and I.offices(vanilla) == {}
    assert I.mod_texts(vanilla, "GER") == {}
    assert picks._offices(vanilla) == []


@pytest.mark.skipif(not (KX / "common" / "idea_tags").is_dir(), reason="needs KaiserreduX")
def test_1164_kaiserredux_chiefs_and_manufacturers_are_offices():
    kx = SimpleNamespace(playset=Playset(GAME, [Mod.load(KX)]))
    found = I.slots(kx)
    for slot in ("head_of_government", "chief_of_staff", "tank_manufacturer"):
        assert slot in found, slot
    offices = I.offices(kx)
    fixed = [o for o in offices.values() if o.fixed]
    assert len(fixed) > 1000 and {o.slot for o in fixed} >= {"head_of_government", "person_of_influence"}
    staff = [o for o in offices.values() if o.slot == "chief_of_staff" and not o.fixed
             and S.tag_truth(o.conditions["allowed"], "GER") is True]
    assert staff
    [line] = I.set_lines(kx, "GER", staff[0].id)
    assert "llmb_GER_office_can_free_chief_of_staff = yes" in line


def test_1164_the_daily_pass_logs_only_holders_and_slots_are_read_on_demand(index):
    """V1-B: the daily pass must stay small, so an office adds one has_idea test and a line only
    when held; who else a slot offers is a check the LLM asks for, one slot at a time."""
    minister = next(p for p in picks.catalog(index) if p.kind == "i" and p.id == "GER_chancellor_tot")
    text = "\n".join(picks._probe(minister))
    # held or not, nothing else tested (#1211 prints the line only when that changes)
    assert text.count("has_idea") == 1 and "|s=2" in text and "|s=1" not in text and "|s=0" not in text
    texts = I.mod_texts(index, "GER")[I.effects_file("GER")]
    assert "llmb_GER_office_check_staff_head = {" in texts
    assert "llmb_GER_office_check_head_of_government" not in texts      # nothing to pick there
    assert I.check_lines(index, "GER", "staff_head") == ["llmb_GER_office_check_staff_head = yes"]
    with pytest.raises(I.OfficeError):
        I.check_lines(index, "GER", "head_of_government")
    I.reset()
    try:
        stamp = "[12:00:00][1936.01.02.12][effectimplementation.cpp:1]"
        lines = [f"{stamp} LLMB|v5|office|tag=GER|slot=staff_head|id=GER_staff_new|s=1",
                 f"{stamp} LLMB|v5|office|tag=GER|slot=staff_head|id=GER_staff_old|s=2",
                 f"{stamp} LLMB|v5|officeend|tag=GER|slot=staff_head|n=3"]
        for line in lines:
            I.news(line, "GER")
        assert I.checks_for("GER") == {}                                 # n=3 but 2 lines: dropped
        for line in lines[:2] + [lines[2].replace("n=3", "n=2")]:
            I.news(line, "GER")
        assert I.checks_for("GER") == {"staff_head": ("1936-01-02", {"GER_staff_new": 1,
                                                                    "GER_staff_old": 2})}
        groups = {"office": {"staff_head": [{"id": "GER_staff_old", "state": "held"}]}}
        probe = SimpleNamespace(affordable=lambda pick: True)
        picks._office_checks(index, "GER", groups, probe)
        rows = groups["office"]["staff_head"]
        assert [r["id"] for r in rows] == ["GER_staff_old", "GER_staff_new"]
        assert rows[1]["state"] == "can take" and rows[1]["checked"] == "1936-01-02"
        assert any("check_office_slot slot=tank_maker" in r.get("note", "")
                   for r in groups["office"]["tank_maker"])
    finally:
        I.reset()
    politics_live.bind_index(index)
    try:
        assert I.OfficeOp("check_office_slot").args_schema["slot"]["enum"] == [
            "staff_head", "tank_maker", "treasurer"]
    finally:
        politics_live.bind_index(None)
