"""#1094: the second slice of air and navy layouts (merge task forces, move ships, admirals,
reinforcement, merge wings): static, factory mode, class tests only. Nothing is posted here."""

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

# name: (factory, size, {field: offset}, {array: offset}, domain)
SLICE = {
    "CMergeNaviesCommand": ("0x1403780", 72, {"merge_to_first": 0x40}, {"task_forces": 0x28},
                            "navy"),
    "CNavyDetachShipsAndMergeCommand": ("0x13ec5b0", 72, {"tf_type": 0x40, "tf_id": 0x44},
                                        {"ships": 0x28}, "navy"),
    "CSetFleetLeaderCommand": ("0x18d8f70", 56, {"leader_type": 0x28, "leader_id": 0x2c,
                                                 "fleet_type": 0x30, "fleet_id": 0x34}, {}, "navy"),
    "CAssignAdmiralToNavyHeadquarter": ("0x18d7b30", 56, {"hq_type": 0x28, "hq_id": 0x2c,
                                                          "leader_type": 0x30, "leader_id": 0x34},
                                        {}, "navy"),
    "CSetTaskForceAutoReinforcementCommand": ("0x13ece10", 72, {"auto_reinforcement": 0x40},
                                              {"task_forces": 0x28}, "navy"),
    "CStratAirConsolidateCommand": ("0x19d7f30", 64, {}, {"wings": 0x28}, "air"),
    "CSetWingReinforcementPriorityCommand": ("0x19d7e10", 56, {"wing_type": 0x28, "wing_id": 0x2c,
                                                               "priority": 0x30}, {}, "air"),
    "CSetWingReinforcementPreferenceCommand": ("0x19d7db0", 72, {"setting": 0x40},
                                               {"wings": 0x28}, "air"),
}


@pytest.mark.parametrize("name", sorted(SLICE))
def test_1094_each_layout_is_static_factory_class_tests_with_its_offsets(name):
    factory, size, fields, arrays, domain = SLICE[name]
    cmd = LAY["commands"][name]
    assert (cmd["mode"], cmd["status"], cmd["needs"], cmd["domain"]) == \
        ("factory", "static", "class_tests", domain)
    assert (cmd["factory_rva"], cmd["size"]) == (factory, size)
    assert {f["name"]: int(f["offset"], 16) for f in cmd["fields"]} == fields
    assert {a["name"]: int(a["offset"], 16) for a in cmd["appends"]} == arrays
    assert "(#1094)" in cmd["evidence"]


def test_1094_the_layout_check_passes_on_the_executable_and_catches_a_wrong_size():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    from hoi4_harness import cmdmap
    data = EXE.read_bytes()
    if cmdmap.read_image(data).timestamp != LAY["image"]["pe_timestamp"]:
        pytest.skip("another hoi4.exe build")
    mine = {"image": LAY["image"], "commands": {n: LAY["commands"][n] for n in SLICE}}
    assert cmdmap.check_layouts(data, mine) == []
    bad = copy.deepcopy(mine)
    bad["commands"]["CMergeNaviesCommand"]["size"] = 80
    assert any(m.startswith("CMergeNaviesCommand: size 80") for m in cmdmap.check_layouts(data, bad))


def test_1094_recipes_carry_handles_type_first_and_the_lists():
    r = cmdchannel.recipe_for("CMergeNaviesCommand", allow_static=True, class_tests=True,
                              tf_type=[61, 61], tf_id=[7156, 9397])
    got = [struct.unpack_from("<HBxI", r.blob, i) for i in range(0, len(r.blob), 8)]
    assert (0x40, 1, 1) in got
    assert [e for e in got if e[1] == cmdchannel.OP_HIGH] == \
        [(0x28, cmdchannel.OP_HIGH, 7156), (0x28, cmdchannel.OP_HIGH, 9397)]
    r = cmdchannel.recipe_for("CAssignAdmiralToNavyHeadquarter", allow_static=True,
                              class_tests=True, hq_id=1012, leader_type=1, leader_id=5)
    got = [struct.unpack_from("<HBxI", r.blob, i) for i in range(0, len(r.blob), 8)]
    assert (0x28, 4, 4713) in got and (0x2c, 4, 1012) in got and (0x34, 4, 5) in got
    with pytest.raises(ValueError, match="needs leader_type"):
        cmdchannel.recipe_for("CSetFleetLeaderCommand", allow_static=True, class_tests=True,
                              leader_id=5, fleet_id=7157)


@pytest.mark.parametrize("name", sorted(SLICE))
def test_1094_each_is_refused_unless_static_is_allowed_and_class_tests_are_on(name):
    with pytest.raises(ValueError, match="static, not confirmed"):
        cmdchannel.recipe_for(name)
    with pytest.raises(ValueError, match="class tests on"):
        cmdchannel.recipe_for(name, allow_static=True)


def test_1094_the_doc_names_each_command_and_what_is_unconfirmed():
    text = (ROOT / "docs" / "air-navy-commands.md").read_text(encoding="utf-8")
    part = text.split("## Slice 2 (#1094)", 1)[1].split("## Not in this slice", 1)[0]
    for name in SLICE:
        assert f"`{name}`" in part, name
    assert "Not confirmed" in part
