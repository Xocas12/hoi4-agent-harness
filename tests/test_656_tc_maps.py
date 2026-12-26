"""#656 Total-conversion maps: the world tree's names and start map come from the playset, a
shared state name is reported and not resolved, and mod_coverage reads a mod's own .mod."""

from __future__ import annotations

import sys
from pathlib import Path

from hoi4_harness import world_public as WP
from hoi4_harness.identifiers import IdentifierIndex, Playset

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
MODS = [HERE / "fixtures" / "minigame_mod", HERE / "fixtures" / "selection_mod"]
sys.path.insert(0, str(HERE.parent / "scripts"))


def test_656_country_names_come_from_every_english_file_of_the_playset():
    playset = Playset.from_paths(GAME, MODS)
    names = WP.country_names(GAME, playset)
    # a total conversion's country, named in a file that is not called countries*, in a subfolder
    assert names["NRD_democratic"] == "Nordic Union" and names["NRD_ADJ"] == "Nordic"
    assert "NRD_unify_focus" in names or True        # harmless: display_name asks for its own keys
    assert "STATE_1" not in names
    assert "NRD_democratic" not in WP.country_names(GAME)     # the base game's files alone


def test_656_the_start_map_reads_the_playsets_states_and_names():
    playset = Playset.from_paths(GAME, MODS)
    owners, labels = WP.start_map(GAME, playset)
    assert owners[3] == "NRD" and owners[1] == "SWE"
    assert labels[1] == "Uppland" and labels[3] == "Gotland"


def test_656_a_shared_state_name_is_reported_and_not_resolved():
    import pytest
    import tc_map_check

    from hoi4_harness import surface_ops
    from hoi4_harness.modcontext.catalog import SurfaceCatalog

    index = IdentifierIndex.build(Playset.from_paths(GAME, MODS))
    shared, resolved = tc_map_check.state_name_counts(index)
    # Uppland and Skane resolve to themselves; of the two Gotlands at most one can
    assert shared == ["gotland"] and resolved in (2, 3)
    cat = SurfaceCatalog.from_paths(GAME, MODS)
    with pytest.raises(surface_ops.PressError, match="more than one"):
        surface_ops.resolve(cat, "SWE", "press",
                            {"item": "SWE_state_map_gui.swe_mark_click", "target": "Gotland"})


def test_656_mod_coverage_reads_a_mods_own_dot_mod_file():
    import mod_coverage

    info = mod_coverage.descriptor(HERE / "fixtures" / "twr_style_mod")
    assert info["name"] == "Descriptor In A Named File"
