"""The economy pass: required every N planner wakes and on the first wake of a war, in the turn
prompt; the economy check measures the five habits on the save; the strategy sheet teaches both."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import economy_check as EC
from hoi4_harness import guidance
from hoi4_harness.agent.loop import AgentLoop
from hoi4_harness.agent.prompts import ECONOMY_PASS, turn_prompt
from hoi4_harness.types import ProductionLine


def _due(every, wars_by_wake):
    loop = SimpleNamespace(config=SimpleNamespace(economy_pass_every=every))
    return [AgentLoop._economy_pass_due(loop, SimpleNamespace(wars=w)) for w in wars_by_wake]


def test_every_third_wake_and_at_a_new_war():
    assert _due(3, [[], [], [], [], [], [], []]) == [True, False, False, True, False, False, True]
    assert _due(3, [[], [], ["POL"], ["POL"], ["POL"]]) == [True, False, True, True, False]
    assert _due(0, [[], ["POL"]]) == [False, False]


def test_the_prompt_carries_it_only_when_due():
    on = turn_prompt("brief", "", "", "scheduled", 4, 8, economy_pass=True)
    off = turn_prompt("brief", "", "", "scheduled", 5, 8)
    assert ECONOMY_PASS in on and "ECONOMY PASS" not in off
    assert on.index("ECONOMY PASS") < on.index("brief")


def lines(*pairs):
    return [ProductionLine(e, f) for e, f in pairs]


def test_checks_fire_on_clear_misses_only():
    spread = lines(*[(f"eq_{i}", 1) for i in range(7)], ("infantry_equipment_2", 40),
                   ("ship_hull_light_2", 1))
    found = EC.checks(spread, {}, 6, ["civilian_economy"], True, "1939-09-01")
    assert found[0].startswith("production spread thin: 7 of 8 military lines")
    assert "no fighter line while at war" in found[1]
    assert found[2].startswith("6 templates in use")
    assert found[3] == "at war on civilian_economy: raise the economy law"
    good = lines(("infantry_equipment_2", 40), ("small_plane_airframe_1", 12), ("artillery_equipment_2", 8))
    assert EC.checks(good, {}, 2, ["war_economy"], True, "1940-01-01") == []
    assert EC.checks(good, {}, 2, ["civilian_economy"], False, "1938-08-01") == [
        "still on civilian_economy after mid-1938: the switch to military factories is due"]


def test_the_sheet_and_skill_teach_the_habits_and_the_pass():
    text = guidance.skill_text()
    for words in ("# Playing to win: five habits and the economy pass", "One or two good templates",
                  "Production on a few lines", "Fighters for air superiority",
                  "Concentrated pushes and encirclements",
                  "civilian factories early, military factories later",
                  "**The economy pass.**"):
        assert words in text, words
