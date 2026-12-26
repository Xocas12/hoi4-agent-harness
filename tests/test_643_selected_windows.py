"""#643 Windows drawn for a selected state or country: pressed with a named target.

minigame_mod's SWE_state_map_gui (selected_state_context) and selection_mod's envoy window
(selected_country_context), a button that reads FROM and a map icon with mapicon_targets.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import surface_ops, surface_page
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


def test_643_a_selected_state_button_is_pressable_with_a_target_and_its_guard_runs_there(cat):
    mark = _item(cat, "SWE_state_map_gui.swe_mark_click")
    assert mark.fidelity == "yes" and mark.args == ("target",)
    assert mark.extra["target_kind"] == "state"
    assert {c.label: c.scope for c in mark.guard} == {"window.visible": "target",
                                                       "click_enabled": "target"}
    text = surface_ops.press_script(cat, mark, "SWE", target="2")
    # window visible and click_enabled run in the state's scope; ROOT inside stays the player
    assert "NOT = { 2 = { is_capital = no ROOT = { original_tag = SWE } } }" in text
    assert "NOT = { 2 = { NOT = { has_state_flag = SWE_marked } } }" in text
    assert "else = { 2 = { set_state_flag = SWE_marked }" in text
    assert "ROOT = { original_tag = SWE }" in text          # not rewritten to the state
    assert "$TARGET$" not in text


def test_643_a_selected_country_button_is_pressable_with_a_tag(cat):
    envoy = _item(cat, "SWE_envoy_gui.swe_send_envoy_click")
    assert envoy.fidelity == "yes" and envoy.extra["target_kind"] == "country"
    text = surface_ops.press_script(cat, envoy, "SWE", target="GER")
    assert "NOT = { GER = { NOT = { tag = ROOT } ROOT = { original_tag = SWE } } }" in text
    assert "GER = { add_opinion_modifier = { target = ROOT modifier = SWE_envoy } " \
           "ROOT = { add_political_power = -10 } }" in text


def test_643_a_state_named_by_name_resolves_and_wrong_targets_are_refused(cat):
    item, target, _row, _times = surface_ops.resolve(
        cat, "SWE", "press", {"item": "SWE_state_map_gui.swe_mark_click", "target": "Skane"})
    assert target == "2"
    for bad, says in (("Narnia", "names none"), ("GER", "names none"), ("99", "no state 99")):
        with pytest.raises(surface_ops.PressError, match=says):
            surface_ops.resolve(cat, "SWE", "press",
                                {"item": "SWE_state_map_gui.swe_mark_click", "target": bad})
    with pytest.raises(surface_ops.PressError, match="targeted: name a target"):
        surface_ops.resolve(cat, "SWE", "press", {"item": "SWE_state_map_gui.swe_mark_click"})
    with pytest.raises(surface_ops.PressError, match="give its tag"):
        surface_ops.resolve(cat, "SWE", "press",
                            {"item": "SWE_envoy_gui.swe_send_envoy_click", "target": "1"})


def test_643_from_readers_and_mapicon_targets_stay_refused_with_a_reason(cat):
    recall = _item(cat, "SWE_envoy_gui.swe_recall_click")
    assert recall.fidelity == "no" and "FROM" in recall.fidelity_reason
    depot = _item(cat, "SWE_depot_icons.swe_depot_click")
    assert depot.fidelity == "no" and "mapicon_targets" in depot.fidelity_reason


def test_643_live_a_country_target_goes_through_the_tags_table_a_state_target_is_plan_only(cat):
    text, not_live = surface_ops._dispatch(cat, "SWE", ["SWE", "GER"])
    assert "SWE_state_map_gui.swe_mark_click" in not_live
    assert "SWE_envoy_gui.swe_send_envoy_click" not in not_live
    assert "var:llmb_sf_target = { add_opinion_modifier" in text


def test_643_the_surfaces_page_lists_them_with_how_to_name_the_target(cat):
    items = {it.key: it for it in cat.items("SWE")}
    rows = surface_page.selection_rows(items)
    ids = {r["id"]: r["target"] for r in rows}
    assert ids["SWE_state_map_gui.swe_mark_click"] == "state"
    assert ids["SWE_envoy_gui.swe_send_envoy_click"] == "country"
    assert "SWE_envoy_gui.swe_recall_click" not in ids        # refused: not offered
    page = surface_page.render({"tag": "SWE", "probed": True, "screens": {}, "selection": rows})
    assert "## Windows drawn for a selected state or country" in page
    assert "[target: a state]" in page and "`target=`" in page


def test_643_static_checks_add_no_harness_scope_finding():
    atlas = Atlas(SurfaceCatalog.from_paths(GAME, MODS))
    res = static_checks(atlas, [])
    assert res.harness == [] and res.failed == [] and res.unbalanced == []
    assert res.pressed >= 2
