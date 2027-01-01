"""#1058: the air and navy commands a player gives most, as factory-mode layouts read from
hoi4.exe 1.20.2.1. Each writes the fields a received command carries (no live object is
passed), is posted only with the engine's class tests on, and stays ``static`` until a rig
post reads its effect back from a save. Nothing here is posted into a game."""

import copy
import os
import struct
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel

ROOT = Path(__file__).resolve().parents[1]
LAY = cmdchannel.load_layouts()
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))

# name: (factory, ctor, size, {field: offset}, {array: offset})
AIR = {
    "CStratAirSetMissionCommand": ("0x19d8150", "0x19d4c90", 72,
                                   {"mission": 0x40, "enable": 0x44, "clear": 0x45,
                                    "stop_training_at_max_xp": 0x46}, {"wings": 0x28}),
    "CStratAirEnableMissionCommand": ("0x19d7ff0", "0x19d4af0", 96,
                                      {"region": 0x58, "is_ai": 0x5c}, {"wings": 0x28}),
    "CStratAirTransferCommand": ("0x19d8220", "0x19d4f00", 72,
                                 {"wing_type": 0x28, "wing_id": 0x2c, "base_type": 0x30,
                                  "base_id": 0x34, "transfer_to_warehouse": 0x38, "is_ai": 0x39,
                                  "region": 0x3c, "mission": 0x40}, {}),
    "CStratAirCancelTransferCommand": ("0x19d7e70", "0x19d4960", 56,
                                       {"wing_type": 0x28, "wing_id": 0x2c, "is_ai": 0x30}, {}),
    "CStratAirDayNightCommand": ("0x19d7f90", "0x19d4a90", 56,
                                 {"wing_type": 0x28, "wing_id": 0x2c, "period": 0x30}, {}),
    "CStratAirChangeAggressivnessCommand": ("0x19d7ed0", "0x19d49b0", 56,
                                            {"wing_type": 0x28, "wing_id": 0x2c, "level": 0x30}, {}),
    "CStratAirSplitCommand": ("0x19d81c0", "0x19d4ea0", 56,
                              {"wing_type": 0x28, "wing_id": 0x2c, "split_amount": 0x30}, {}),
    "CDeleteAirWingCommand": ("0x19d7820", "0x19d3b10", 72, {"country": 0x40}, {"wings": 0x28}),
}
NAVY = {
    "CNavalMissionSetTypeCommand": ("0x13ec350", "0x13e50c0", 72,
                                    {"mission": 0x40, "stop_training_at_max_xp": 0x44,
                                     "cancel": 0x45}, {"task_forces": 0x28}),
    "CNavalMissionAddRegionCommand": ("0x13ec0c0", "0x13e4340", 56,
                                      {"tf_type": 0x28, "tf_id": 0x2c, "region": 0x30}, {}),
    "CNavalMissionRemoveRegionCommand": ("0x13ec200", "0x13e4850", 72,
                                         {"tf_type": 0x28, "tf_id": 0x2c}, {"regions": 0x30}),
    "CNavalMissionSetRegionsCommand": ("0x13ec270", "0x13e4950", 72,
                                       {"tf_type": 0x28, "tf_id": 0x2c}, {"regions": 0x30}),
    "CSetNavyEngagementCommand": ("0x1403b40", "0x1400360", 72, {"rule": 0x40},
                                  {"task_forces": 0x28}),
    "CNavyRepairModeCommand": ("0x13ec710", "0x13e6860", 80,
                               {"has_mode": 0x40, "mode": 0x44, "has_split": 0x48,
                                "split_unit": 0x49, "cancel_repairs": 0x4a},
                               {"task_forces": 0x28}),
    "CSetFleetHomeBaseCommand": ("0x13ecad0", "0x13e7b80", 56,
                                 {"tf_type": 0x28, "tf_id": 0x2c, "naval_base": 0x30,
                                  "move": 0x34}, {}),
    "CNavalMissionMoveCommand": ("0x13ec190", "0x13e44d0", 72, {"safe": 0x40, "province": 0x44},
                                 {"task_forces": 0x28}),
}
ALL = {**AIR, **NAVY}
# Posted in the P1b rig run (2026-12-27) and read back from a later save.
CONFIRMED = {"CStratAirDayNightCommand", "CStratAirChangeAggressivnessCommand",
             "CStratAirSetMissionCommand", "CStratAirTransferCommand",
             "CNavalMissionSetTypeCommand", "CSetNavyEngagementCommand", "CNavyRepairModeCommand"}
# Confirmed by the P10R3/P10R4 rig runs (#1235, docs/live-check-navy.md), each with the later save's
# before and after values; the three still pending stay static until their saves are graded.
P10N = {"CNavalMissionSetRegionsCommand", "CNavalMissionAddRegionCommand",
        "CNavalMissionRemoveRegionCommand", "CSetFleetHomeBaseCommand", "CStratAirSplitCommand",
        "CStratAirEnableMissionCommand", "CDeleteAirWingCommand", "CStratAirCancelTransferCommand"}
PENDING = {"CNavalMissionMoveCommand"}
CONFIRMED = CONFIRMED | P10N


@pytest.mark.parametrize("name", sorted(ALL))
def test_1058_each_layout_is_a_factory_with_class_tests_and_its_offsets(name):
    factory, ctor, size, fields, arrays = ALL[name]
    cmd = LAY["commands"][name]
    status = "confirmed" if name in CONFIRMED else "static"
    assert (cmd["mode"], cmd["status"], cmd["needs"]) == ("factory", status, "class_tests")
    assert (cmd["factory_rva"], cmd["ctor_rva"], cmd["size"]) == (factory, ctor, size)
    assert {f["name"]: int(f["offset"], 16) for f in cmd["fields"]} == fields
    assert {a["name"]: int(a["offset"], 16) for a in cmd["appends"]} == arrays
    assert cmd["domain"] == ("air" if name in AIR else "navy")
    assert "(#1058)" in cmd["evidence"] and "Write" in cmd["evidence"]


def test_1058_the_layout_check_passes_on_the_executable_and_catches_a_wrong_size():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    from hoi4_harness import cmdmap
    data = EXE.read_bytes()
    if cmdmap.read_image(data).timestamp != LAY["image"]["pe_timestamp"]:
        pytest.skip("another hoi4.exe build")
    mine = {"image": LAY["image"], "commands": {n: LAY["commands"][n] for n in ALL}}
    assert cmdmap.check_layouts(data, mine) == []
    bad = copy.deepcopy(mine)
    bad["commands"]["CStratAirSetMissionCommand"]["size"] = 64
    bad["commands"]["CNavalMissionSetTypeCommand"]["factory_rva"] = "0x13ec270"
    got = cmdmap.check_layouts(data, bad)
    assert any(m.startswith("CStratAirSetMissionCommand: size 64") for m in got)
    assert any(m.startswith("CNavalMissionSetTypeCommand: factory_rva") for m in got)


def _entries(recipe):
    """The factory recipe's (offset, op, value) entries."""
    return [struct.unpack_from("<HBxI", recipe.blob, i) for i in range(0, len(recipe.blob), 8)]


def test_1058_set_mission_writes_the_mask_and_appends_each_wing():
    r = cmdchannel.recipe_for("CStratAirSetMissionCommand", allow_static=True, class_tests=True,
                              wing_type=[69, 69], wing_id=[28, 16], mission=4)
    assert r.ctor_rva == 0x19d8150 and r.size == 72
    assert r.flags & cmdchannel.FLAG_FACTORY and r.flags & cmdchannel.FLAG_CLASS_TESTS
    got = _entries(r)
    assert (0x40, 4, 4) in got and (0x44, 1, 1) in got and (0x45, 1, 1) in got
    appends = [e for e in got if e[1] in (cmdchannel.OP_APPEND8, cmdchannel.OP_HIGH)]
    assert appends == [(0x28, cmdchannel.OP_APPEND8, 69), (0x28, cmdchannel.OP_HIGH, 28),
                       (0x28, cmdchannel.OP_APPEND8, 69), (0x28, cmdchannel.OP_HIGH, 16)]


def test_1058_transfer_and_home_base_carry_the_handles_type_first():
    r = cmdchannel.recipe_for("CStratAirTransferCommand", allow_static=True, class_tests=True,
                              wing_id=28, base_id=4)
    got = _entries(r)
    assert (0x28, 4, 69) in got and (0x2c, 4, 28) in got
    assert (0x30, 4, 65) in got and (0x34, 4, 4) in got
    assert (0x39, 1, 0) in got                    # is_ai: posted as a player
    r = cmdchannel.recipe_for("CSetFleetHomeBaseCommand", allow_static=True, class_tests=True,
                              tf_id=7157, naval_base=241)
    got = _entries(r)
    assert (0x28, 4, 61) in got and (0x2c, 4, 7157) in got and (0x30, 4, 241) in got


def test_1058_region_lists_append_four_byte_ids():
    r = cmdchannel.recipe_for("CNavalMissionRemoveRegionCommand", allow_static=True,
                              class_tests=True, tf_id=7156, region=[11, 12])
    got = _entries(r)
    assert [e for e in got if e[1] == cmdchannel.OP_APPEND4] == \
        [(0x30, cmdchannel.OP_APPEND4, 11), (0x30, cmdchannel.OP_APPEND4, 12)]


@pytest.mark.parametrize("name", sorted(ALL))
def test_1058_each_is_refused_unless_static_is_allowed_and_class_tests_are_on(name):
    if name not in CONFIRMED:
        with pytest.raises(ValueError, match="static, not confirmed"):
            cmdchannel.recipe_for(name)
    with pytest.raises(ValueError, match="class tests on"):
        cmdchannel.recipe_for(name, allow_static=True)


def test_1058_the_doc_names_each_command_and_what_is_unconfirmed():
    text = (ROOT / "docs" / "air-navy-commands.md").read_text(encoding="utf-8")
    for name in ALL:
        assert f"`{name}`" in text, name
    assert "not confirmed" in text and "#1058" in text


def test_1058_p1b_confirms_seven_layouts_and_says_why_two_stay_static():
    for name in CONFIRMED - P10N:
        assert "P1b" in LAY["commands"][name]["evidence"], name
    for name in P10N:
        evidence = LAY["commands"][name]["evidence"]
        assert "(#1235" in evidence and "->" in evidence, name
    for name in PENDING:
        assert LAY["commands"][name]["status"] == "static" and "P10R4" in LAY["commands"][name]["evidence"]
    enable = LAY["commands"]["CStratAirEnableMissionCommand"]
    assert "mission went from 4 to 0" in enable["evidence"]     # P1b's reset stays on record
    add = LAY["commands"]["CNavalMissionAddRegionCommand"]
    assert "posted=0 guard=1" in add["evidence"]      # P1b's refusal stays on record (#1235)
