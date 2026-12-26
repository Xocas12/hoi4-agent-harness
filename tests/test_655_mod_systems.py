"""#655 you/systems.md: what the loaded mods add for the country, in the mods' own words."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import mod_systems
from hoi4_harness.modcontext.catalog import SurfaceCatalog

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
MODS = [HERE / "fixtures" / "minigame_mod", HERE / "fixtures" / "selection_mod"]


@pytest.fixture(scope="module")
def data():
    return mod_systems.systems(SurfaceCatalog.from_paths(GAME, MODS), "SWE")


def test_655_each_mod_system_has_its_name_description_and_counts(data):
    by_id = {s["id"]: s for s in data["systems"]}
    envoy = by_id["SWE_envoy_gui"]
    assert envoy["kind"] == "window" and envoy["label"] == "Envoy"
    assert envoy["description"].startswith("Send an envoy to a country you select on the map.")
    assert "10" in envoy["description"] and "\u00a7" not in envoy["description"]   # colour codes gone
    assert envoy["press"] == 1 and envoy["targeted"] == 1 and envoy["refused"] == 1
    assert "FROM" in envoy["refused_most"]
    reach = by_id["SWE_reach_category"]
    assert reach["kind"] == "decisions" and reach["label"] == "Swedish Reach"
    assert reach["description"] == "Sweden extends its influence over allies and the states it controls."
    assert reach["press"] >= 5 and reach["refused"] >= 3
    investigation = by_id["SWE_investigation_gui"]
    assert investigation["numbers"] >= 2 and investigation["numbers_read"] >= 1
    assert all(s["source"] != "vanilla" for s in data["systems"])       # the mods' systems only


def test_655_the_page_renders_systems_and_new_ideologies(data):
    page = mod_systems.render(data)
    assert page.startswith("# What this playset adds for SWE")
    assert "Mods, in load order: Minigame Test Mod, Selection Test Mod." in page
    assert "### Custom window: Envoy (`SWE_envoy_gui`)" in page
    assert "### Decision category: Swedish Reach (`SWE_reach_category`)" in page
    assert "for a target you name" in page and "the harness cannot press (mostly:" in page
    assert "## Ideologies this playset adds" in page
    assert "- Technocracy (`technocracy`): Rule by engineers and planners." in page


def test_655_a_vanilla_playset_gets_a_one_line_page():
    data = mod_systems.systems(SurfaceCatalog.from_paths(GAME), "SWE")
    assert data["systems"] == [] and data["mods"] == []
    assert "No mods are loaded" in mod_systems.render(data)


def test_655_the_page_is_registered_in_the_world_tree_and_as_a_view():
    from hoi4_harness import hooks, world_file

    assert "mod_systems" in hooks.PLUGINS
    assert world_file._PAGES.get("you/systems.md") is mod_systems.systems_page
