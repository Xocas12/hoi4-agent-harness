"""#345 (after #342): production_target takes the derived families of ``duplicate_archetypes``
(medium_tank_destroyer_chassis, as vanilla GER.txt does). Its refusal of ship, plane and convoy
families was replaced in #412 by hull and role targets (test_412_production_naval_air.py)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import baked, production
from hoi4_harness.identifiers import IdentifierIndex, Playset

BASE = """equipments = {
	medium_tank_chassis = { is_archetype = yes is_buildable = no type = armor }
	medium_tank_chassis_1 = { archetype = medium_tank_chassis }
	small_plane_airframe = { is_archetype = yes is_buildable = no type = fighter }
	small_plane_airframe_1 = { archetype = small_plane_airframe }
	ship_hull_light = { is_archetype = yes is_buildable = no type = screen_ship }
	ship_hull_light_1 = { archetype = ship_hull_light }
	convoy = { is_archetype = yes is_buildable = no type = convoy }
	convoy_1 = { archetype = convoy }
	transport_plane_equipment = { is_archetype = yes is_buildable = no type = air_transport }
	transport_plane_equipment_1 = { archetype = transport_plane_equipment }
}
"""

# The shape of 1.20's x_tank_chassis.txt / x_plane_airframes.txt.
DERIVED = """duplicate_archetypes = {
	medium_tank_destroyer_chassis = {
		archetype = medium_tank_chassis
		type = { armor anti_tank }
	}
	small_plane_cas_airframe = {
		archetype = small_plane_airframe
		type = cas
	}
}
equipments = {
	medium_tank_destroyer_equipment_1 = { archetype = medium_tank_destroyer_chassis }
	CAS_equipment_1 = { archetype = small_plane_cas_airframe }
}
"""


@pytest.fixture()
def index(tmp_path) -> IdentifierIndex:
    game = tmp_path / "game"
    for folder in ("country_tags", "units/equipment"):
        (game / "common" / folder).mkdir(parents=True)
    (game / "common" / "country_tags" / "t.txt").write_text(
        'GER = "countries/Germany.txt"\nPOL = "countries/Poland.txt"\n', encoding="utf-8")
    (game / "common" / "units" / "equipment" / "a.txt").write_text(BASE, encoding="utf-8")
    (game / "common" / "units" / "equipment" / "x_tank.txt").write_text(DERIVED, encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(game))


def _target(index, equipment, factories=6):
    return production.production_target({"equipment": equipment, "factories": factories}, "GER",
                                         index)


def test_345_a_derived_land_family_is_a_family_and_one_target_with_its_equipment(index):
    assert index.equipment_archetype("medium_tank_destroyer_chassis") == "medium_tank_destroyer_chassis"
    assert _target(index, "medium_tank_destroyer_chassis") == _target(
        index, "medium_tank_destroyer_equipment_1") == [
        "set_variable = { llmb_pt_medium_tank_destroyer_chassis = 6 }"]
    plan = {"rules": [{"id": "td", "do": [
        {"name": "production_target", "arguments": {"equipment": "medium_tank_destroyer_chassis",
                                                    "factories": 6}}]}]}
    compiled = baked.compile_plan(plan, "GER", SimpleNamespace(index=index))
    assert compiled.refused == []
    strategy = compiled.files[production.strategy_file("GER")]
    assert ("type = equipment_production_min_factories_archetype "
            "id = medium_tank_destroyer_chassis value = 6") in strategy


def test_345_a_derived_plane_family_is_known_not_a_nonexistent_equipment(index):
    # #412 reversed the refusal of ship, plane and convoy families: a plane family now names its
    # role (tests/test_412_production_naval_air.py)
    assert index.equipment_archetype("small_plane_cas_airframe") == "small_plane_cas_airframe"
    assert _target(index, "small_plane_cas_airframe") == ["set_variable = { llmb_pt_cas = 6 }"]


def test_345_land_families_and_transport_planes_still_compile(index):
    assert _target(index, "medium_tank_chassis_1") == [
        "set_variable = { llmb_pt_medium_tank_chassis = 6 }"]
    assert _target(index, "transport_plane_equipment_1") == [
        "set_variable = { llmb_pt_transport_plane_equipment = 6 }"]
