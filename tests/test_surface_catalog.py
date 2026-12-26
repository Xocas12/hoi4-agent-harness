"""#414 The surface catalog (wave 3a): every decision, custom-window button, focus-inlay button,
scripted diplomatic action, continuous focus, balance-of-power range and window number a country
has, with its guard verbatim, cost, reach and fidelity verdict.

Two sources: the invented mod in tests/fixtures/surface_mod (on the small fixture game, so these
run in CI) and the real HOI4 1.20 install, read only (skipped where it is absent).
"""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import pytest

from hoi4_harness.modcontext import catalog as C
from hoi4_harness.modcontext.catalog import SurfaceCatalog, SurfaceItem

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
MOD = HERE / "fixtures" / "surface_mod"
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
MOD_NAME = "Surface Test Mod"


@pytest.fixture(scope="module")
def cat():
    return SurfaceCatalog.from_paths(GAME, [MOD])


def _by_id(cat, tag):
    return {it.id: it for it in cat.items(tag)}


# --- the frozen record -----------------------------------------------------------------------------


def test_414_item_record_and_api_are_frozen():
    fields = [f.name for f in dataclasses.fields(SurfaceItem)]
    assert fields == [
        "kind", "id", "tag", "group", "label", "description", "group_label", "source", "file",
        "guard", "action", "effect", "cost", "reach", "reach_detail", "fidelity",
        "fidelity_reason", "needs_allow_global", "stripped", "args", "targets", "row_array",
        "ai_hook", "ai_disabled", "window", "element", "gui_file", "extra"]
    assert [f.name for f in dataclasses.fields(C.Clause)] == ["label", "script", "readable", "scope"]
    assert [f.name for f in dataclasses.fields(C.Cost)] == [
        "political_power", "command_power", "daily_political_power", "paid_by_effect", "raw",
        "text", "unchecked"]
    assert C.KINDS == ("decision", "targeted_decision", "gui_button", "inlay_button",
                       "scripted_diplo", "continuous_focus", "bop_range", "window_var")
    assert C.FIDELITY == ("yes", "steered", "no") and C.REACH == ("own", "targets_other", "global")
    for name in ("items", "item", "pressable", "groups", "counts", "definitions", "to_json",
                 "dumps", "playset_hash", "from_paths"):
        assert hasattr(SurfaceCatalog, name), name
    doc = (HERE.parent / "docs" / "surface-catalog.md").read_text(encoding="utf-8")
    for name in fields:
        assert f"`{name}`" in doc, name


# --- the mod fixture: the generic path -------------------------------------------------------------


def test_414_a_mod_category_drawn_by_a_scripted_gui_gives_pressable_buttons(cat):
    items = _by_id(cat, "FIN")
    session = items["FIN_council_gui.fin_call_session_click"]
    assert session.kind == "gui_button" and session.source == MOD_NAME
    assert session.fidelity == "yes" and session.pressable
    assert [(c.label, c.script) for c in session.guard] == [
        ("category.allowed", "original_tag = FIN"),
        ("window.visible", "has_country_flag = FIN_council_open"),
        ("element.visible", "NOT = { has_country_flag = FIN_session_running }"),
        ("click_enabled", "has_political_power > 20")]
    assert session.action.startswith("add_political_power = -20 set_country_flag = FIN_session_running")
    assert session.cost.paid_by_effect == ("political power",)
    assert session.ai_hook == "ai_weights" and session.window == "FIN_council_window"
    assert session.element == "fin_call_session" and session.gui_file == "fin_council.gui"
    assert session.file == "common/scripted_guis/fin_council_gui.txt"


def test_414_global_reach_is_refused_unless_allow_global(cat):
    world = _by_id(cat, "FIN")["FIN_council_gui.fin_end_the_world_click"]
    assert world.fidelity == "no" and world.needs_allow_global and world.reach == "global"
    assert "set_global_flag" in world.fidelity_reason and world.action == ""
    loose = SurfaceCatalog(cat.ctx, allow_global=True)
    assert loose.item("FIN", world.id).fidelity == "yes"


def test_414_a_list_row_button_needs_a_row_and_names_its_array(cat):
    pick = _by_id(cat, "FIN")["FIN_council_gui.fin_member_pick_click"]
    assert pick.args == ("row",) and pick.row_array == "FIN_council_members"
    assert pick.fidelity == "yes" and "row's scope" in pick.fidelity_reason
    assert [c.scope for c in pick.guard if c.label == "click_enabled"] == ["row"]


def test_414_decisions_keep_guards_cost_and_targeted_from(cat):
    items = _by_id(cat, "FIN")
    vote = items["FIN_hold_a_vote"]
    assert vote.kind == "decision" and vote.fidelity == "yes" and vote.label == "Hold a Vote"
    assert vote.cost.political_power == 25
    assert [c.label for c in vote.guard] == ["category.allowed", "available", "cost", "not_active"]
    assert vote.action == "activate_decision = FIN_hold_a_vote"
    assert vote.window == "FIN_council_window" and vote.group_label == "The Council"
    court = items["FIN_court_a_neighbour"]
    assert court.kind == "targeted_decision" and court.args == ("target",)
    assert court.fidelity == "yes" and court.reach == "targets_other"
    scripts = {c.label: c.script for c in court.guard}
    assert scripts["target_trigger"] == "$TARGET$ = { is_neighbor_of = ROOT }"
    assert scripts["available"] == "$TARGET$ = { has_government = democratic }"
    labels = [c.label for c in court.guard]
    assert "not_active" not in labels         # has_decision is country-wide: one target would block all
    assert ("target_exists", "exists = yes", "target") in [(c.label, c.script, c.scope) for c in court.guard]
    listed = items["FIN_court_a_listed_one"]
    assert [(c.script, c.scope) for c in listed.guard if c.label == "target_in_list"] == [
        ("OR = { tag = SWE tag = GER }", "target")]
    assert court.action == ("activate_targeted_decision = { target = $TARGET$ "
                            "decision = FIN_court_a_neighbour }")
    priced = items["FIN_priced_by_script"]
    # a variable cost is tested live against political_power since #649
    assert priced.fidelity == "yes" and priced.cost.raw == "FIN_vote_cost" and priced.pressable
    assert ("cost", "check_variable = { var = political_power value = FIN_vote_cost "
                    "compare = greater_than_or_equals }") in [(c.label, c.script) for c in priced.guard]


def test_414_review_once_only_from_var_and_neighbour_reach(cat):
    items = _by_id(cat, "FIN")
    once = items["FIN_once_only"]
    assert once.fidelity == "steered" and "fire_only_once" in once.fidelity_reason
    from_var = items["FIN_reads_from_var"]
    assert from_var.fidelity == "no" and "FROM" in from_var.fidelity_reason
    charm = items["FIN_council_gui.fin_charm_neighbours_click"]
    assert charm.fidelity == "no" and charm.needs_allow_global
    assert "every_neighbor_country" in charm.reach_detail


def test_414_inlay_buttons_are_guarded_by_the_tree_they_sit_on(cat):
    items = _by_id(cat, "FIN")
    push = items["fin_reform_inlay.fin_push_reform"]
    assert push.kind == "inlay_button" and push.fidelity == "yes" and push.ai_hook is None
    assert [(c.label, c.script) for c in push.guard] == [
        ("focus_tree", "has_focus_tree = fin_council_tree"),
        ("inlay.visible", "has_country_flag = FIN_reform_started"),
        ("available", "has_political_power > 49")]
    assert push.cost.paid_by_effect == ("political power",)
    assert "no AI hook" in push.fidelity_reason
    everyone = items["fin_reform_inlay.fin_reform_for_everyone"]
    assert everyone.fidelity == "no" and everyone.needs_allow_global


def test_414_diplomatic_actions_and_continuous_focuses_are_steered(cat):
    items = _by_id(cat, "FIN")
    seat = items["fin_offer_council_seat"]
    assert seat.kind == "scripted_diplo" and seat.fidelity == "steered" and seat.action == ""
    assert seat.ai_hook == "ai_desire" and seat.args == ("target",)
    assert {c.scope for c in seat.guard} == {"target"}
    assert seat.cost.political_power == 50 and seat.extra["requires_acceptance"] is True
    assert "no effect sends a diplomatic request" in seat.fidelity_reason
    cont = items["FIN_council_continuous"]
    assert cont.kind == "continuous_focus" and cont.fidelity == "steered"
    assert cont.cost.daily_political_power == 2 and cont.group == "fin_palette"
    assert cont.effect == "set_country_flag = FIN_continuous_on"


def test_414_bop_ranges_and_window_numbers_are_read_kinds(cat):
    items = _by_id(cat, "FIN")
    far = items["FIN_council_balance.FIN_council_right_far"]
    assert far.kind == "bop_range" and not far.pressable
    assert far.extra["min"] == 0.1 and far.extra["max"] == 1 and far.extra["side"] == "FIN_council_right"
    numbers = {it.id: it for it in items.values() if it.kind == "window_var"}
    assert numbers["FIN_council_gui.FIN_council_support"].extra["via"] == "loc"
    assert numbers["FIN_council_gui.FIN_council_support"].extra["loc_key"] == "FIN_council_support_text"
    assert numbers["FIN_council_gui.FIN_council_seats"].fidelity == "yes"
    assert numbers["FIN_council_gui.FIN_council_mood_frame"].extra["via"] == "property.frame"
    assert numbers["fin_reform_inlay.FIN_reform_progress"].extra["via"] == "progressbar"
    assert numbers["category:FIN_council_category.FIN_council_mood"].extra["via"] == "category_loc"
    row = numbers["FIN_council_gui.THIS.FIN_loyalty"]
    # read row by row from the list's array since #662
    assert row.fidelity == "steered" and "list row" in row.fidelity_reason
    assert row.extra["row"]["array"] == "FIN_council_members"
    # GetName in a tooltip only names the row: not a number.
    assert not any("GetName" in i for i in numbers)


def test_414_other_countries_do_not_get_the_mods_items(cat):
    ger = cat.items("GER")
    assert not any(it.source == MOD_NAME and it.kind != "scripted_diplo" for it in ger)
    assert cat.item("GER", "FIN_hold_a_vote") is None


def test_414_row_order_is_stable_and_json_is_stamped(cat):
    first = [it.key for it in cat.items("FIN")]
    again = SurfaceCatalog.from_paths(GAME, [MOD])
    assert [it.key for it in again.items("FIN")] == first
    data = json.loads(cat.dumps("FIN"))
    assert data["version"] == C.CATALOG_VERSION and data["tag"] == "FIN"
    assert data["playset_hash"] == cat.playset_hash and len(cat.playset_hash) == 16
    assert len({it["key"] for it in data["items"]}) == len(data["items"])
    counts = cat.counts("FIN")
    assert counts["gui_button"] == {"total": 4, "yes": 2, "steered": 0, "no": 2}


def test_414_the_hash_changes_with_the_mods_and_their_files(tmp_path):
    vanilla = C.playset_hash(SurfaceCatalog.from_paths(GAME).playset)
    copy = tmp_path / "surface_mod"
    shutil.copytree(MOD, copy)
    before = SurfaceCatalog.from_paths(GAME, [copy]).playset_hash
    assert before != vanilla
    path = copy / "common" / "scripted_guis" / "fin_council_gui.txt"
    path.write_text(path.read_text(encoding="utf-8").replace("> 20", "> 21"), encoding="utf-8")
    assert SurfaceCatalog.from_paths(GAME, [copy]).playset_hash != before


def test_414_a_later_mod_overrides_an_earlier_one(tmp_path):
    later = tmp_path / "later"
    (later / "common" / "scripted_guis").mkdir(parents=True)
    (later / "descriptor.mod").write_text('name="Later Mod"\n', encoding="utf-8")
    text = (MOD / "common" / "scripted_guis" / "fin_council_gui.txt").read_text(encoding="utf-8")
    (later / "common" / "scripted_guis" / "fin_council_gui.txt").write_text(
        text.replace("has_political_power > 20", "has_political_power > 99"), encoding="utf-8")
    cat = SurfaceCatalog.from_paths(GAME, [MOD, later])
    session = cat.item("FIN", "FIN_council_gui.fin_call_session_click")
    assert session.source == "Later Mod"
    assert session.guard[-1].script == "has_political_power > 99"


# --- the real install (read only) ------------------------------------------------------------------

needs_install = pytest.mark.skipif(not (INSTALL / "common").is_dir(),
                                   reason="needs the HOI4 install (read only)")


@pytest.fixture(scope="module")
def vanilla():
    return SurfaceCatalog.from_paths(INSTALL)


@needs_install
def test_414_vanilla_definitions(vanilla):
    d = vanilla.definitions()
    assert d["scripted_gui"] == 20 and d["gui_button"] == 3
    assert d["inlay_window"] == 6 and d["inlay_button"] == 16
    assert d["scripted_diplo"] == 0                  # vanilla ships only the commented template
    assert d["continuous_focus"] == 14
    assert d["bop_range"] == 115
    assert d["decision"] > 2500 and d["targeted_decision"] > 600 and d["mission"] > 300


@needs_install
def test_414_rom_diplomacy_is_steered_with_is_ai_stripped(vanilla):
    buttons = {it.id.split(".")[1]: it for it in vanilla.items("ROM") if it.kind == "gui_button"}
    assert set(buttons) == {"rom_diplomacy_partner_flag_icon_click", "rom_relation_background_click",
                            "rom_relation_background_active_click"}
    for it in buttons.values():
        assert it.fidelity == "steered" and it.stripped == ("is_ai = no",)
        assert it.ai_disabled and "ai_enabled = no" in it.fidelity_reason
        assert it.args == ("row",) and it.row_array == "global.rom_diplomacy_partners"
        assert it.gui_file == "ROM_diplomacy.gui" and it.window == "ROM_diplomacy_ui_container"
        assert not any("is_ai" in c.script for c in it.guard)
        assert it.guard[0].script == 'original_tag = ROM has_dlc = "To The Bitter End"'
    start = buttons["rom_relation_background_click"]
    assert start.action == "ROM_diplo_start_improving_tier = yes"
    assert [c.label for c in start.guard][-2:] == ["element.visible", "click_enabled"]
    assert "ROM_current_improving_countries < 5" in start.guard[-1].script
    assert vanilla.items("GER") and not any(it.kind == "gui_button" for it in vanilla.items("GER"))


@needs_install
@pytest.mark.parametrize("tag,inlay,count", [
    ("JAP", "jap_imperial_influence_inlay_window", 8),
    ("CZE", "cze_industry_focus_inlay_window", 5),
    ("AST", "ast_right_vs_left_campaign_inlay_window", 3)])
def test_414_vanilla_inlays_are_pressable_with_their_own_triggers(vanilla, tag, inlay, count):
    buttons = [it for it in vanilla.items(tag) if it.kind == "inlay_button"]
    assert len(buttons) == count and {it.group for it in buttons} == {inlay}
    for it in buttons:
        assert it.fidelity == "yes" and it.guard[0].label == "focus_tree"
        assert it.guard[0].script.startswith(("has_focus_tree", "OR = { has_focus_tree"))
        assert it.action and it.effect
    if tag == "JAP":
        approve = vanilla.item("JAP", f"{inlay}.army_faction_stamp_of_approval")
        assert "has_political_power > 74" in approve.guard[-1].script
        assert approve.cost.paid_by_effect == ("political power",)


@needs_install
def test_414_vanilla_window_numbers_include_the_congress(vanilla):
    usa = {it.id for it in vanilla.items("USA") if it.kind == "window_var"}
    assert {"usa_congress_decision_ui.USA.senators_support",
            "usa_congress_decision_ui.USA.representatives_total",
            "usa_congress_decision_ui.current_senate_icon_frame"} <= usa
    sov = vanilla.item("SOV", "sov_paranoia_system_ui.SOV_paranoia_main_paranoiameter")
    assert sov is not None and sov.fidelity == "yes"


@needs_install
def test_414_a_mod_on_the_install_overrides_vanilla_and_adds_its_items(vanilla):
    modded = SurfaceCatalog.from_paths(INSTALL, [MOD])
    rom = [it for it in modded.items("ROM") if it.kind == "gui_button"]
    assert [(it.id, it.source, it.fidelity) for it in rom] == [
        ("ROM_diplomacy_ui_container.rom_mod_only_click", MOD_NAME, "yes")]
    fin = _by_id(modded, "FIN")
    assert fin["FIN_council_gui.fin_call_session_click"].fidelity == "yes"
    assert fin["fin_reform_inlay.fin_push_reform"].fidelity == "yes"
    assert modded.playset_hash != vanilla.playset_hash
