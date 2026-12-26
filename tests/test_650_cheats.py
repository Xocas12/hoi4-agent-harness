"""#650 Cheat and debug tools: found by one generic rule and refused unless allow_cheats."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness.modcontext import cheats
from hoi4_harness.modcontext.atlas import Atlas, reason_class
from hoi4_harness.modcontext.catalog import SurfaceCatalog

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
MODS = [HERE / "fixtures" / "minigame_mod", HERE / "fixtures" / "selection_mod",
        HERE / "fixtures" / "cheat_mod"]


@pytest.fixture(scope="module")
def cat():
    return SurfaceCatalog.from_paths(GAME, MODS, allow_cheats=False)


def test_650_a_mod_tagged_cheats_or_named_as_one_is_refused_whole(cat):
    item = cat.item("SWE", "SWE_buff_menu_gui.swe_free_pp_click")
    assert item.fidelity == "no" and "cheat or debug tool" in item.fidelity_reason
    assert "tagged Cheats" in item.fidelity_reason and item.action == ""
    assert cheats.cheat_mod("+++Easybuff - TNO")
    assert cheats.cheat_mod("Toolpakt: Toolpack for TNO")
    assert cheats.cheat_mod("The Fire Rises - cheat decision")
    assert cheats.cheat_mod("TNO  Economy System Cheat")
    assert not cheats.cheat_mod("The Fire Rises")
    assert not cheats.cheat_mod("Kaiserreich")


def test_650_items_named_or_guarded_as_debug_are_refused_in_an_ordinary_mod(cat):
    for ident, says in (("SWE_debug_spawn_army", "named as a cheat or debug tool"),
                        ("SWE_named_helper", "says cheat or debug"),
                        ("SWE_dev_shortcut", "is_debug = yes")):
        item = cat.item("SWE", ident)
        assert item.fidelity == "no" and says in item.fidelity_reason, ident
        assert reason_class(item.fidelity_reason, item.kind) == "a cheat or debug tool (refused by default)"


def test_650_words_like_debt_and_debate_and_not_is_debug_are_not_caught(cat):
    for ident in ("SWE_open_debate", "SWE_pay_debt", "SWE_outside_sandbox", "SWE_reform_variable"):
        assert cat.item("SWE", ident).fidelity == "yes", ident
    # "cheat" alone is a real choice in the base game's naval treaty (MTG_cheat_on_treaty)
    item = type("I", (), {"source": "vanilla", "id": "MTG_cheat_on_treaty", "group": "MTG_naval_treaty",
                          "window": None, "guard": ()})()
    assert cheats.cheat_item(item) == ""


def test_650_a_cheat_game_rule_is_caught():
    item = type("I", (), {"source": "x", "id": "a", "group": "b", "window": None, "guard": (
        type("C", (), {"label": "visible", "script":
                       "has_game_rule = { rule = state_transfer_tool_options option = ON }"})(),)})()
    assert "state_transfer_tool_options" in cheats.cheat_item(item)


def test_650_allow_cheats_lifts_the_refusal(monkeypatch):
    allowed = SurfaceCatalog.from_paths(GAME, MODS, allow_cheats=True)
    assert allowed.item("SWE", "SWE_buff_menu_gui.swe_free_pp_click").fidelity == "yes"
    assert allowed.item("SWE", "SWE_debug_spawn_army").fidelity == "yes"
    monkeypatch.setenv("HOI4_ALLOW_CHEATS", "1")
    assert SurfaceCatalog.from_paths(GAME, MODS).allow_cheats is True
    monkeypatch.delenv("HOI4_ALLOW_CHEATS")
    assert SurfaceCatalog.from_paths(GAME, MODS).allow_cheats is False


def test_650_the_atlas_coverage_counts_cheats_as_their_own_class():
    atlas = Atlas(SurfaceCatalog.from_paths(GAME, MODS, allow_cheats=False))
    reasons = dict(atlas.coverage()["reasons"]["decision"])
    assert reasons["a cheat or debug tool (refused by default)"] == 3
