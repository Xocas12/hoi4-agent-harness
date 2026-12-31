"""#1315: the technology look says what a technology does and what it unlocks.

The research screen's tooltip lists a technology's modifiers, its bonuses to unit types and what it
unlocks; the production screen gives an equipment's stats. The look reads them from the playset's
files (a mod's technology file wins, as in the game), with base stats for non-modular equipment,
labelled as base stats."""

from __future__ import annotations

import json

import pytest

import test_448_own_screens as T448
from hoi4_harness import hooks
from hoi4_harness.identifiers import IdentifierIndex, Playset

TECHS = """@speed = 0.2
technologies = {
\tinfantry_weapons1 = {
\t\tenable_equipments = { infantry_equipment_1 }
\t\tenable_subunits = { fire_support }
\t\tstart_year = 1936
\t\tresearch_cost = 1.5
\t\tfolder = { name = infantry_folder position = { x = 0 y = 2 } }
\t\tpath = { leads_to_tech = infantry_weapons2 research_cost_coeff = 1 }
\t\tcategories = { infantry_weapons }
\t\tai_will_do = { base = 2 modifier = { factor = 10 original_tag = CHI } }
\t}
\tinfantry_weapons2 = {
\t\tcategory_light_infantry = { soft_attack = 0.05 }
\t\tinfantry = { defense = 0.1 }
\t\tproduction_factory_max_efficiency_factor = 0.1
\t\tequipment_conversion_speed = @speed
\t\tenable_building = { building = synthetic_refinery level = 3 }
\t\ton_research_complete = { add_political_power = 25 hidden_effect = { set_country_flag = secret_done } }
\t\tstart_year = 1939
\t\tresearch_cost = 1.5
\t\tfolder = { name = infantry_folder position = { x = 0 y = 4 } }
\t\tcategories = { infantry_weapons }
\t}
}
"""

EQUIPMENT = """equipments = {
\tinfantry_equipment = {
\t\tyear = 1918
\t\tis_archetype = yes
\t\tpicture = archetype_infantry_equipment
\t\treliability = 0.9
\t\tdefense = 20
\t\tsoft_attack = 3
\t\tbuild_cost_ic = 0.43
\t}
\tinfantry_equipment_1 = {
\t\tyear = 1936
\t\tarchetype = infantry_equipment
\t\tpriority = 10
\t\tdefense = 22
\t\tsoft_attack = 6
\t\tbuild_cost_ic = 0.5
\t}
}
"""

LOC = """l_english:
 infantry_equipment_1: "Infantry Equipment I"
 fire_support: "Heavy Weapons Company"
 synthetic_refinery: "Synthetic Refinery"
 MODIFIER_PRODUCTION_FACTORY_MAX_EFFICIENCY_FACTOR: "Production Efficiency Cap"
 MODIFIER_EQUIPMENT_CONVERSION_SPEED: "Equipment Conversion Speed"
 category_light_infantry: "Leg Infantry"
 infantry: "Infantry"
"""


@pytest.fixture
def ctx(tmp_path):
    for rel, body in T448.FILES.items():
        path = tmp_path / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    mod = tmp_path / "mod"
    for rel, body in (("common/technologies/infantry.txt", TECHS),
                      ("common/units/equipment/infantry.txt", EQUIPMENT),
                      ("localisation/english/tech_l_english.yml", LOC)):
        path = mod / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    (mod / "descriptor.mod").write_text('name="Tech Mod"\n', encoding="utf-8")
    index = IdentifierIndex(playset=Playset.from_paths(tmp_path / "game", [mod]))
    save = tmp_path / "SWE_1937_04_23.hoi4"
    save.write_text(T448.save_text(), encoding="utf-8")
    return hooks.ViewContext(index, "SWE", "SWE", save, None)


def ask(ctx, ident):
    hooks.load()
    out = hooks.VIEWS["tech"].fn(ctx, ident)
    json.dumps(out)
    return out


def test_1315_a_technology_says_what_it_does_in_the_playsets_words(ctx):
    two = ask(ctx, "infantry_weapons2")
    does = two["does"]
    assert "Leg Infantry: soft_attack +0.05" in does
    assert "Infantry: defense +0.1" in does
    assert "Production Efficiency Cap +0.1" in does
    assert "Equipment Conversion Speed +0.2" in does          # @speed resolved
    assert "political power +25" in does                     # on_research_complete
    assert "secret_done" not in json.dumps(two)               # hidden_effect stays hidden
    assert two["unlocks"]["buildings"] == ["Synthetic Refinery (level 3)"]
    assert "ai_will_do" not in json.dumps(ask(ctx, "infantry_weapons1"))


def test_1315_unlocked_equipment_comes_with_its_base_stats_labelled(ctx):
    one = ask(ctx, "infantry_weapons1")
    (equipment,) = one["unlocks"]["equipment"]
    assert equipment.startswith("Infantry Equipment I (infantry_equipment_1): base stats ")
    # its own lines over its archetype's, and not the bookkeeping lines (priority, year)
    assert "defense 22" in equipment and "soft_attack 6" in equipment and "reliability 0.9" in equipment
    assert "priority" not in equipment and "year" not in equipment
    assert one["unlocks"]["sub_units"] == ["Heavy Weapons Company (fire_support)"]


def test_1315_the_folder_and_no_id_looks_do_not_grow(ctx):
    folder = ask(ctx, "infantry_folder")
    assert all(set(row) == {"technology", "year", "state"} for row in folder["technologies"])
    assert "does" not in json.dumps(ask(ctx, None))
