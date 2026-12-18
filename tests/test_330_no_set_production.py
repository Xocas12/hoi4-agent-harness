"""#330: baked plans offer add_production_line, which compiles, and not set_production, which a
plan can never compile (it is planned against a state with no factories)."""

from types import SimpleNamespace

from hoi4_harness import baked, tools
from hoi4_harness.adapters.console import ConsoleChannel, ConsoleConfig


def _channel():
    index = SimpleNamespace(tags={"GER", "POL"}, equipment_types=lambda: {"infantry_equipment_1"},
                            equipment_unlock=lambda equipment: (False, ["infantry_weapons1"]))
    driver = SimpleNamespace(dry_run=True, _sleep=lambda seconds: None)
    return ConsoleChannel(driver, ConsoleConfig(country="GER"), index=index, sleep=lambda s: None)


def test_330_set_production_is_not_offered():
    assert "set_production" not in baked.ACTIONS
    assert "set_production" not in tools.kinds()
    assert "- set_production:" not in baked.system_prompt("GER", "POL")


def test_330_add_production_line_is_offered_in_plan_words():
    prompt = baked.system_prompt("GER", "POL")
    line = next(s for s in prompt.splitlines() if s.startswith("- add_production_line:"))
    assert "CONTESTED" not in line and "every_weeks" in line
    assert "add_production_line" in tools.kinds()
    assert "CONTESTED" not in tools._sources()["add_production_line"][0]


def test_330_a_production_rule_compiles_with_nothing_refused():
    plan = {"rules": [{"id": "guns", "when": {"always": True}, "do": [
        {"name": "add_production_line", "arguments": {"equipment": "infantry_equipment_1",
                                                      "factories": 10}}]}]}
    compiled = baked.compile_plan(plan, "GER", _channel())
    assert compiled.rules == ["guns"] and compiled.refused == []
    assert "add_equipment_production" in compiled.files[baked.effects_file("GER")]
    # The order the prompt used to offer: always refused in a plan, which is why it is gone.
    old = {"rules": [{"id": "guns", "do": [{"name": "set_production", "arguments": {
        "equipment": "infantry_equipment_1", "factories": 10}}]}]}
    assert baked.compile_plan(old, "GER", _channel()).rules == []
