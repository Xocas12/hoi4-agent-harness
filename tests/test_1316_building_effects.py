"""#1316: the construction look says what one level of a building gives and what it costs.

The construction screen's tooltip for a building gives its description, its modifiers per level,
the resources it extracts and its cost; the look reads them from the playset's common/buildings
and localisation, and adds the country's live construction speed when the modifier line is in."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hoi4_harness import country_screens, hooks
from hoi4_harness.identifiers import Playset

BUILDINGS = """buildings = {
\tsynthetic_refinery = {
\t\tshow_on_map = 1
\t\tbase_cost = 14500
\t\ticon_frame = 10
\t\tlocal_resources_rubber = 1
\t\trefinery = yes
\t\tvalue = 5
\t\tcountry_modifiers = { modifiers = { fuel_gain_from_states = 2.0 } }
\t\tlevel_cap = { shares_slots = yes state_max = 3 }
\t}
\tfuel_silo = {
\t\tbase_cost = 5000
\t\tper_level_extra_cost = -500
\t\tcountry_modifiers = { modifiers = { max_fuel_building = 100.0 } }
\t\tlevel_cap = { shares_slots = yes }
\t}
\tnaval_base = {
\t\tbase_cost = 5000
\t\tper_level_extra_cost = 1000
\t\tstate_modifiers = { local_supply = 0.5 }
\t\tlevel_cap = { province_max = 10 }
\t}
}
"""

LOC = """l_english:
 synthetic_refinery: "Synthetic Refinery"
 synthetic_refinery_desc: "Turns coal into fuel and rubber."
 fuel_silo: "Fuel Silo"
 naval_base: "Naval Base"
 rubber: "Rubber"
 MODIFIER_FUEL_GAIN_FROM_STATES: "Fuel gain from refineries"
 MODIFIER_LOCAL_SUPPLY: "Local Supply"
"""


@pytest.fixture
def ctx(tmp_path):
    game = tmp_path / "game"
    for rel, body in (("common/buildings/00_buildings.txt", BUILDINGS),
                      ("localisation/english/b_l_english.yml", "\ufeff" + LOC)):
        (game / rel).parent.mkdir(parents=True, exist_ok=True)
        (game / rel).write_text(body, encoding="utf-8")
    index = SimpleNamespace(playset=Playset.from_paths(game), tags={"GER"})
    country_screens.reset()
    return hooks.ViewContext(index, "GER", "GER", None, None)


def ask(ctx, ident):
    hooks.load()
    out = hooks.VIEWS["construction"].fn(ctx, ident)
    json.dumps(out)
    return out


def test_1316_a_building_says_what_a_level_gives_and_costs(ctx):
    out = ask(ctx, "synthetic_refinery")
    assert out["name"] == "Synthetic Refinery"
    assert out["description"] == "Turns coal into fuel and rubber."
    assert out["each_level_gives"] == ["for the country: Fuel gain from refineries +2",
                                       "extracts 1 Rubber"]
    assert out["cost"] == "14500 production points a level"
    assert out["max_level"] == "3 per state"
    assert out["uses"] == "one shared building slot of its state a level"
    assert "your_construction_speed" not in out          # no live line yet: nothing invented


def test_1316_extra_costs_and_province_buildings(ctx):
    silo = ask(ctx, "fuel_silo")
    assert silo["cost"] == "5000 production points a level, -500 for each level already built"
    assert silo["each_level_gives"] == ["for the country: max_fuel_building +100"]
    base = ask(ctx, "naval_base")
    assert base["max_level"] == "10 per province"
    assert base["each_level_gives"] == ["in its state: Local Supply +0.5"]
    assert base["cost"].endswith("+1000 for each level already built")


def test_1316_the_countrys_construction_speed_from_the_live_line(ctx):
    live = country_screens.screens_for("GER")
    live.modifiers = {"economy": {"production_speed_buildings_factor": 0.15}}
    live.runs = 1
    out = ask(ctx, "fuel_silo")
    assert out["your_construction_speed"].startswith("+0.15 (Construction Speed")
    country_screens.reset()
