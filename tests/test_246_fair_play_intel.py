"""#246 items 2-4: the model sees foreign numbers only as the game's intel would show them.

The maintainer's rule (11-29): no more than a human player sees without debug mode."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness import intel as I
from hoi4_harness.observation.render import war_lines
from hoi4_harness.types import War

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def test_246_the_game_bands():
    assert I.band(None) == I.band(0.04) == "unknown"
    assert I.band(0.05) == I.band(0.69) == "estimate"
    assert I.band(0.70) == "exact"
    assert I.band(0.75, "navy") == "estimate" and I.band(0.80, "navy") == "exact"


def test_246_a_range_contains_the_truth_and_narrows_with_intel():
    for value in (0.05, 0.12, 0.3, 0.5, 0.69):
        text = I.shown(140, value, f"ENG|army|{value}")
        low, high = (int(x) for x in text.split("-"))
        assert low <= 140 <= high
    wide = I.shown(140, 0.12, "ENG|army|a").split("-")
    narrow = I.shown(140, 0.6, "ENG|army|a").split("-")
    assert int(wide[1]) - int(wide[0]) > int(narrow[1]) - int(narrow[0])
    assert int(wide[1]) - int(wide[0]) >= 0.6 * 2 * 140 * 0.7    # at least +-60% wide at 12%
    assert I.shown(140, 0.72, "x") == "140" and I.shown(140, None, "x") == "unknown"
    assert I.shown(140, 0.3, "same") == I.shown(140, 0.3, "same")      # two looks agree


def test_246_war_lines_show_enemy_divisions_by_intel():
    wars = [War(against="ENG", since="1939-09-03", enemy_divisions=131, borders=True),
            War(against="POL", since="1939-09-01", enemy_divisions=40, borders=True)]
    lines = war_lines(wars, {"ENG": {"army": 0.12}, "POL": {"army": 0.9}}, "1939-10-01")
    eng = next(line for line in lines if "ENG" in line)
    pol = next(line for line in lines if "POL" in line)
    assert "enemy divisions 131 (by your intel)" not in eng and "(by your intel)" in eng
    assert "enemy divisions 40 (by your intel)" in pol
    blind = war_lines([wars[0]], {}, "1939-10-01")[0]
    assert "enemy divisions unknown (by your intel)" in blind


def test_246_the_mod_counts_enemy_divisions_only_across_our_border():
    text = (MOD / "common" / "scripted_effects" / "llm_bridge_divisions.txt").read_text(
        encoding="utf-8")
    block = text.split("every_state = {")[1].split("set_temp_variable")[0]
    border = ("CONTROLLER = { has_war_with = ROOT }\n\t\t\t\t\t\t"
              "any_neighbor_state = { is_controlled_by = ROOT }")
    assert border in block
    assert "limit = { unit_strength < 0.5 check_variable = { llmb_own > 0 } }" in text
