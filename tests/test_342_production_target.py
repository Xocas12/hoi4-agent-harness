"""#342 (after #330): a plan sets production with production_target, which compiles into the AI's own
min-factories strategy for the equipment's family, and the game's AI keeps it.

set_production can never compile in a plan (it is planned against a state with no factories),
and add_production_line opens a line the AI is free to remove: in the runs measured with
scripts/contested_report.py it removed them within days (CHI 1939: both lines, after 8 and after
1 day). The 12-17 and 12-18 GER responders asked for set_production 20 times and got 0 free
factories each time."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import baked, hooks, production, tools
from hoi4_harness.event_steer import _Doc
from hoi4_harness.identifiers import IdentifierIndex, Playset

EQUIPMENT = """equipments = {
	infantry_equipment = { is_archetype = yes is_buildable = no }
	infantry_equipment_0 = { archetype = infantry_equipment active = yes }
	infantry_equipment_1 = { archetype = infantry_equipment parent = infantry_equipment_0 }
	medium_tank_chassis = { is_archetype = yes is_buildable = no }
	medium_tank_chassis_1 = { archetype = medium_tank_chassis }
	medium_tank_chassis_2 = { archetype = medium_tank_chassis parent = medium_tank_chassis_1 }
}
"""


@pytest.fixture()
def index(tmp_path) -> IdentifierIndex:
    game = tmp_path / "game"
    for folder in ("country_tags", "units/equipment"):
        (game / "common" / folder).mkdir(parents=True)
    (game / "common" / "country_tags" / "t.txt").write_text(
        'GER = "countries/Germany.txt"\nPOL = "countries/Poland.txt"\n', encoding="utf-8")
    (game / "common" / "units" / "equipment" / "e.txt").write_text(EQUIPMENT, encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(game))


def test_342_the_index_knows_each_equipments_family(index):
    assert index.equipment_archetype("medium_tank_chassis_2") == "medium_tank_chassis"
    assert index.equipment_archetype("infantry_equipment_1") == "infantry_equipment"
    assert index.equipment_archetype("infantry_equipment") == "infantry_equipment"
    assert index.equipment_archetype("tank_x") is None


def test_342_production_target_is_offered_to_plans_and_the_responder():
    assert "production_target" in tools.kinds()
    prompt = baked.system_prompt("GER", "POL")
    line = next(s for s in prompt.splitlines() if s.startswith("- production_target:"))
    assert "keeps them there" in line and "add_production_line" in line
    assert "production (production_target)" in prompt
    hooks.load()
    params = hooks.ORDERS["production_target"].parameters
    assert params["required"] == ["equipment"]
    assert params["properties"]["factories"]["maximum"] == production.MAX_FACTORIES


def test_342_production_target_compiles_to_the_ais_min_factories_strategy(index):
    channel = SimpleNamespace(index=index)
    plan = {"rules": [
        {"id": "guns", "do": [
            {"name": "production_target", "arguments": {"equipment": "infantry_equipment_1",
                                                        "factories": 20}},
            {"name": "production_target", "arguments": {"equipment": "medium_tank_chassis_2",
                                                        "factories": 8}}]},
        {"id": "war", "when": {"at_war": True}, "do": [
            {"name": "production_target", "arguments": {"equipment": "infantry_equipment",
                                                        "factories": 35}}]},
        {"id": "peace", "when": {"after": "1946.1.1"}, "do": [
            {"name": "production_target", "arguments": {"equipment": "medium_tank_chassis",
                                                        "clear": True}}]}]}
    compiled = baked.compile_plan(plan, "GER", channel)
    assert compiled.refused == [] and compiled.rules == ["guns", "war", "peace"]
    effects = compiled.files[baked.effects_file("GER")]
    # An equipment and its family are the same target: one variable per family.
    assert "set_variable = { llmb_pt_infantry_equipment = 20 }" in effects
    assert "set_variable = { llmb_pt_infantry_equipment = 35 }" in effects
    assert "set_variable = { llmb_pt_medium_tank_chassis = 8 }" in effects
    assert "set_variable = { llmb_pt_medium_tank_chassis = 0 }" in effects
    text = compiled.files[production.strategy_file("GER")]
    _Doc(text)                                                    # balanced braces
    assert text.count("ai_strategy = {") == 3
    assert ("enable = { check_variable = { var = llmb_pt_infantry_equipment value = 35 "
            "compare = equals } }") in text
    assert ("ai_strategy = { type = equipment_production_min_factories_archetype "
            "id = infantry_equipment value = 20 }") in text
    assert ("ai_strategy = { type = equipment_production_min_factories_archetype "
            "id = medium_tank_chassis value = 8 }") in text
    assert "allowed = { original_tag = GER }" in text


def test_342_a_production_target_the_playset_cannot_place_is_refused(index):
    order = production.production_target
    with pytest.raises(hooks.OrderError, match="no equipment 'tank_x'"):
        order({"equipment": "tank_x", "factories": 5}, "GER", index)
    with pytest.raises(hooks.OrderError, match="from 1 to 300"):
        order({"equipment": "infantry_equipment_1", "factories": 0}, "GER", index)
    with pytest.raises(hooks.OrderError, match="not an equipment id"):
        order({"equipment": "infantry equipment", "factories": 5}, "GER", index)
    with pytest.raises(hooks.OrderError, match="playset's equipment files"):
        order({"equipment": "infantry_equipment_1", "factories": 5}, "GER", SimpleNamespace())


def test_342_set_production_in_a_plan_is_refused_with_what_to_use_instead(index):
    channel = SimpleNamespace(index=index)
    plan = {"rules": [{"id": "guns", "do": [
        {"name": "set_production", "arguments": {"equipment": "infantry_equipment_1", "factories": 40}},
        {"name": "production_target", "arguments": {"equipment": "infantry_equipment_1",
                                                    "factories": 40}}]}]}
    compiled = baked.compile_plan(plan, "GER", channel)
    assert compiled.rules == ["guns"]
    assert len(compiled.refused) == 1 and "use production_target" in compiled.refused[0]
    # The responder's check_order goes through the same compile and gets the same answer.
    result = tools.compile_with_channel(channel)("GER", {
        "name": "set_production", "arguments": {"equipment": "infantry_equipment_2", "factories": 12}})
    assert result["refused"] and "use production_target" in result["reason"]


def test_342_add_production_line_no_longer_says_the_ai_keeps_its_line():
    text = tools._sources()["add_production_line"][0]
    assert "keeps running production around it" not in text
    assert "production_target" in text and "removed" in text
