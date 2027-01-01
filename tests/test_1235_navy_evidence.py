"""#1235: the P10R3/P10R4 rig runs' gate. Each layout a run flips to confirmed carries the run's
evidence: the save, the unit, and the value a save showed before and after the post, with the
date of each. Move, which no kept save tells apart from the fleet's patrol, stays
static, so the PR turns on only the actions that passed. Air and navy have left
control_profile.UNPROVEN, so a confirmed layout posts at the default profile."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from hoi4_harness import control_profile as CP
from hoi4_harness import deskcmd
from test_1084_airnavy_route import Channel, save

LAYOUTS = Path(__file__).resolve().parents[1] / "src" / "hoi4_harness" / "data" / "cmd_layouts.json"
COMMANDS = json.loads(LAYOUTS.read_text(encoding="utf-8"))["commands"]
P10 = sorted(n for n, c in COMMANDS.items()
             if c.get("status") == "confirmed" and re.search(r"P10R[34] \(#1235", c.get("evidence", "")))
PENDING = ("CNavalMissionMoveCommand",)
DATE = r"1941\.\d+\.\d+\.\d+"


def test_1235_the_flipped_layouts_are_air_or_navy_and_confirmed():
    assert set(P10) == {"CNavalMissionSetRegionsCommand", "CNavalMissionAddRegionCommand",
                        "CNavalMissionRemoveRegionCommand", "CSetFleetHomeBaseCommand",
                        "CStratAirSplitCommand", "CStratAirEnableMissionCommand",
                        "CDeleteAirWingCommand", "CStratAirCancelTransferCommand",
                        # confirmed in P1b, read back again in P10R4
                        "CSetNavyEngagementCommand", "CNavyRepairModeCommand",
                        "CStratAirDayNightCommand", "CStratAirChangeAggressivnessCommand"}
    for name in P10:
        assert COMMANDS[name]["domain"] in ("air", "navy"), name


@pytest.mark.parametrize("name", P10)
def test_1235_each_flip_names_the_save_and_the_values_before_and_after(name):
    evidence = COMMANDS[name]["evidence"]
    assert "TO FILL" not in evidence and "R10_S4c_1941" in evidence, name
    assert re.search(rf"at {DATE} -> .*? at {DATE}", evidence), (
        f"{name}: the evidence must give the value before, at a date, -> the value after, at a date")


@pytest.mark.parametrize("name", PENDING)
def test_1235_an_action_whose_save_is_not_graded_stays_static(name):
    assert COMMANDS[name]["status"] == "static", name
    assert "P10R4" in COMMANDS[name]["evidence"], name


def test_1235_the_split_is_confirmed_but_its_hold_is_not_yet_proven_live():
    assert "not yet proven live" in COMMANDS["CStratAirSplitCommand"]["evidence"]


def test_1235_air_and_navy_left_unproven_and_unproven_is_still_taken():
    assert "air" not in CP.UNPROVEN and "navy" not in CP.UNPROVEN
    assert CP.parse("commander,unproven=navy").unproven == {"navy"}


def test_1235_at_the_default_profile_a_confirmed_fleet_order_posts():
    ch = Channel()
    r = deskcmd.AirNavyRoute("GER", lambda o, rule=None: None, lambda: ch, Path("x"),
                             lambda: {"GER": 5}, None, unproven=())
    texts = iter([save(), save(tf_mission=1)])
    r._save = lambda channel: next(texts)          # noqa: SLF001
    r({"name": "fleet_order", "arguments": {"action": "mission", "task_force": 7156,
                                             "mission": "patrol"}})
    assert ch.recipes, "a confirmed navy layout was not posted at the default profile"
