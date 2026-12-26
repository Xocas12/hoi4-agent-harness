"""#246 item 1: energy and coal (1.17+) in the tools and the guidance."""

from hoi4_harness import guidance, steering
from hoi4_harness.actions.catalog import BUILDINGS
from hoi4_harness.adapters.console import BUILDING_IDS


def test_246_energy_buildings_and_coal_are_known():
    for building in ("energy_infrastructure", "industrial_infrastructure"):
        assert building in BUILDINGS and BUILDING_IDS[building] == building
        assert building in steering.BUILDINGS
    assert "coal" in steering.RESOURCES


def test_246_the_sheet_explains_energy():
    sheet = guidance.load("strategy")
    vanilla = sheet.split("# Part 2: vanilla 1.20")[1]
    assert "**Energy [files] (1.17+).**" in vanilla
    assert "A powered civilian factory gives 5 (military 4.5, dockyard 2.5), an unpowered one 4" in vanilla
    assert "chromium or coal" in sheet
