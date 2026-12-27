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
    assert "five habits" in guidance.load("strategy").lower()        # the index says where they are
    text = guidance.skill_files()["basic.md"]
    for words in ("## Five habits and the economy pass", "One or two good templates",
                  "Production on a few lines", "Fighters for air superiority",
                  "Concentrated pushes and encirclements",
                  "civilian factories early, military factories later",
                  "**The economy pass.**"):
        assert words in text, words


def test_fighters_wait_for_the_factories_and_rifles_come_first():
    # live 12-15: Republican Spain, 5 military factories, the rifle stockpile at 0
    war = lines(("infantry_equipment_1", 3), ("artillery_equipment_1", 1))
    small = EC.checks(war, {"mil": 5, "civ": 9}, 2, ["war_economy"], True, "1937-01-01",
                      stockpile={"infantry_equipment_1": 0, "support_equipment_1": 120})
    assert not any("fighter" in f for f in small)
    assert small[0].startswith("rifle stockpile nearly empty at war (0 infantry equipment)")
    big = EC.checks(war, {"mil": 30}, 2, ["war_economy"], True, "1940-01-01",
                    stockpile={"infantry_equipment_1": 9000})
    assert big == ["no fighter line while at war: air superiority comes first"]
    # an unread stockpile says nothing either way
    assert EC.checks(war, {"mil": 30}, 2, ["war_economy"], True, "1940-01-01") == big


def test_volunteer_only_at_war_says_manpower_is_used_not_lost():
    found = EC.checks(lines(("infantry_equipment_1", 3)), {"mil": 5}, 2,
                      ["war_economy", "volunteer_only"], True, "1937-01-01")
    assert found and found[-1].startswith("at war on volunteer_only: raise the conscription law")
    assert "used, not lost" in found[-1]
    assert EC.checks(lines(("infantry_equipment_1", 3)), {"mil": 5}, 2,
                     ["civilian_economy", "volunteer_only"], False, "1937-01-01") == []
