"""#749: six engine rules in the strategy sheet that the 1.20 install contradicts.

Where the install is present, the defines and script folders the corrected sentences rest on are
read from it, so a patch that changes them fails here.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from hoi4_harness import guidance

GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
DEFINES = GAME / "common" / "defines" / "00_defines.lua"
needs_game = pytest.mark.skipif(not DEFINES.is_file(), reason="needs the 1.20 install")


def _sheet() -> str:
    return guidance.load("strategy")


def _line(start: str) -> str:
    return next(row for row in _sheet().splitlines() if row.startswith(start))


def _define(name: str) -> float:
    text = DEFINES.read_text(encoding="utf-8", errors="replace")
    return float(re.search(rf"\b{name}\s*=\s*(-?[\d.]+)", text).group(1))


def test_749_war_support_does_not_gate_declarations():
    line = _line("- **War support**")
    assert "war declarations" not in line
    assert "does not gate declaring war" in line


def test_749_enemy_water_does_not_close_a_convoy_route():
    line = _line("**Convoys and supply by sea.**")
    assert "is blocked" not in line
    assert "is not closed" in line


def test_749_command_power_is_not_spent_on_assigning_leaders():
    line = _line("- **Command power**")
    assert "assign leaders" not in line
    for word in ("recruit", "promote", "traits", "abilities"):
        assert word in line, word


def test_749_planning_is_lost_by_moving_or_fighting_not_by_changing_the_plan():
    line = _line("- **Plans**")
    assert "loses it when changed" not in line
    assert "while they move or fight" in line and "manual orders" in line


def test_749_a_civil_war_ends_by_capitulation():
    line = _line("- **Civil wars**")
    assert "capital's states" not in line
    assert "capitulates" in line


def test_749_peace_has_no_capital_claim_and_no_white_peace_button():
    line = _line("- **Peace.**")
    assert "took the capital has a strong claim" not in line
    assert "white peace if nobody wants more" not in line
    assert "conditional surrender" in line and "no white-peace button" in line


@needs_game
def test_749_the_command_power_and_planning_numbers_are_the_installs():
    assert _define("PROMOTE_LEADER_CP_COST") > 0
    assert _define("UNIT_LEADER_ASSIGN_TRAIT_COST") > 0
    assert _define("PREFERRED_TACTIC_COMMAND_POWER_COST") > 0
    assert _define("PLANNING_DECAY") < _define("PLAYER_ORDER_PLANNING_DECAY")
    assert _define("BASE_PEACE_TAKE_UNCONTROLLED_STATE_FACTOR") > 1


@needs_game
def test_749_no_war_goal_or_diplomatic_action_reads_war_support():
    for folder in ("wargoals", "scripted_diplomatic_actions"):
        for path in (GAME / "common" / folder).glob("*.txt"):
            assert "war_support" not in path.read_text(encoding="utf-8-sig", errors="replace"), path
