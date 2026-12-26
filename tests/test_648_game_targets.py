"""#648 Targeted decisions whose targets the game computes (target_array, targets_dynamic,
state_target with no list): pressed with a named target that the decision's own offer checks.

selection_mod's SWE_reach_category holds one decision of each kind, plus two that stay refused.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import scope_check as C
from hoi4_harness import surface_ops
from hoi4_harness.modcontext.atlas import Atlas, static_checks
from hoi4_harness.modcontext.catalog import SurfaceCatalog

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
MODS = [HERE / "fixtures" / "minigame_mod", HERE / "fixtures" / "selection_mod"]


@pytest.fixture(scope="module")
def cat():
    return SurfaceCatalog.from_paths(GAME, MODS)


def _item(cat, ident):
    item = cat.item("SWE", ident)
    assert item is not None, ident
    return item


def test_648_a_target_array_decision_tests_the_target_is_in_the_array(cat):
    ally = _item(cat, "SWE_court_ally")
    assert ally.fidelity == "yes" and ally.extra["target_kind"] == "country"
    text = surface_ops.press_script(cat, ally, "SWE", target="GER")
    assert "NOT = { AND = { any_of_scopes = { array = allies tag = GER } } }" in text
    assert "GER = { has_government = democratic }" in text      # FROM written as the target
    assert C.check(f"p = {{ {text} }}", definitions=True) == []


def test_648_a_state_array_decision_tests_the_state_by_its_id(cat):
    garrison = _item(cat, "SWE_garrison_controlled")
    assert garrison.fidelity == "yes" and garrison.extra["target_kind"] == "state"
    text = surface_ops.press_script(cat, garrison, "SWE", target="2")
    assert "any_of_scopes = { array = controlled_states state = 2 }" in text
    assert "tag = 2" not in text and "2 = { exists" not in text
    _item_, target, _r, _t = surface_ops.resolve(cat, "SWE", "press",
                                                 {"item": "SWE_garrison_controlled", "target": "Uppland"})
    assert target == "1"


def test_648_a_dynamic_list_accepts_a_country_made_from_a_listed_tag(cat):
    rally = _item(cat, "SWE_rally_exiles")
    assert rally.fidelity == "yes"
    # a civil-war copy of GER has its own tag: the guard tests original_tag, so resolve lets it by
    _it, target, _r, _t = surface_ops.resolve(cat, "SWE", "press", {"item": "SWE_rally_exiles",
                                                                     "target": "D01"})
    assert target == "D01"
    text = surface_ops.press_script(cat, rally, "SWE", target="D01")
    assert "D01 = { OR = { original_tag = GER } }" in text


def test_648_a_state_targeted_decision_with_no_list_takes_a_named_state(cat):
    fortify = _item(cat, "SWE_fortify_owned")
    assert fortify.fidelity == "yes" and fortify.extra["target_kind"] == "state"
    text = surface_ops.press_script(cat, fortify, "SWE", target="2")
    assert "2 = { is_owned_by = ROOT }" in text                  # state_target = any_owned_state
    assert "2 = { is_coastal = yes }" in text                    # its target_trigger, on the state
    survey = _item(cat, "SWE_survey_any")
    assert survey.fidelity == "yes"
    with pytest.raises(surface_ops.PressError, match="names none"):
        surface_ops.resolve(cat, "SWE", "press", {"item": "SWE_survey_any", "target": "GER"})


def test_648_from_dot_and_dynamic_with_no_list_stay_refused(cat):
    capital = _item(cat, "SWE_capital_of_target")
    assert capital.fidelity == "no" and "FROM.<something>" in capital.fidelity_reason
    loose = _item(cat, "SWE_dynamic_no_list")
    assert loose.fidelity == "no" and "targets_dynamic with no list" in loose.fidelity_reason


def test_648_live_a_country_array_target_goes_through_the_tags_table(cat):
    text, not_live = surface_ops._dispatch(cat, "SWE", ["SWE", "GER"])
    assert "SWE_court_ally" not in not_live and "SWE_fortify_owned" in not_live
    assert "any_of_scopes = { array = allies tag = var:SWE.llmb_sf_target }" in text


def test_648_static_checks_add_no_harness_scope_finding():
    atlas = Atlas(SurfaceCatalog.from_paths(GAME, MODS))
    res = static_checks(atlas, ["SWE"])
    assert res.harness == [] and res.failed == [] and res.unbalanced == []
    assert all(info.get("harness") == [] for info in res.probes.values())
