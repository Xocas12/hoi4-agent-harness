"""#1022: the raid commands. ``CCreateRaidCommand`` plans a raid as the raids screen does; its
constructor takes the raid type and live target and source objects, so the DLL builds it in a
raid mode that finds them in the game. ``CExecuteRaidCommand`` launches a raid and
``CCancelRaidCommand`` cancels one; both take only the raid's handle. The layouts are read from
the executable and ``static``: nothing here is posted into a game."""

import copy
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel
from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]
LAY = cmdchannel.load_layouts()
CREATE, LAUNCH, CANCEL = "CCreateRaidCommand", "CExecuteRaidCommand", "CCancelRaidCommand"
RISK, AUTO = "CSetRaidRiskLevelCommand", "CSetRaidAutoLaunchOption"
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
NUKE = dict(country=5, raid_type="nuclear_strike", target="province", target_id=9904,
            source="air_base", source_province=11751, air_wing=(69, 864))


def test_1022_the_raid_layouts_carry_their_evidence():
    create = LAY["commands"][CREATE]
    assert (create["status"], create["mode"], create["ctor_rva"], create["size"]) == \
        ("confirmed", "raid", "0x1bccbf0", 176)
    assert create["class"] == "NRaids::NNet::CCreateRaidCommand"
    assert [f["offset"] for f in create["fields"]] == \
        ["0x28", "0x30", "0x38", "0x60", "0x98", "0xa8", "0xac"]
    assert create["resolve"]["type_table_rva"] == "0x33eddc8"
    assert "not posted (#1022)" in create["evidence"] and "0x1bceb30" in create["evidence"]
    for name, ctor, size, status in ((LAUNCH, "0x1bcccd0", 48, "confirmed"),
                                     (CANCEL, "0x1bccb10", 48, "confirmed"),
                                     (RISK, "0x1bcd080", 56, "static"),
                                     (AUTO, "0x1bccf90", 56, "confirmed")):
        cmd = LAY["commands"][name]
        assert (cmd["status"], cmd["ctor_rva"], cmd["size"]) == (status, ctor, size), name
        assert cmd["args"][0]["struct"] == "<8xII" and "Not posted (#1022)" in cmd["evidence"]
    assert "does not compare the raid's owner" in LAY["commands"][CANCEL]["evidence"]


def test_1022_the_layout_check_reads_the_raid_lookups_off_the_executable():
    """The check finds the raid type table and lookup in the class's Read slot, the building
    descriptor's constructor by its shape, the state array's offsets; negative control: each
    one changed is reported."""
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    from hoi4_harness import cmdmap
    data = EXE.read_bytes()
    if cmdmap.read_image(data).timestamp != LAY["image"]["pe_timestamp"]:
        pytest.skip("another hoi4.exe build")
    assert cmdmap.check_layouts(data, LAY) == []
    bad = copy.deepcopy(LAY)
    res = bad["commands"][CREATE]["resolve"]
    res.update(type_table_rva="0x33eddd0", type_lookup_rva="0xaf2530",
               building_init_rva="0x1463d90", building_resolve_rva="0x1463ec0",
               state_array_offset="0x2d0", target_province_slot=2)
    bad["commands"][LAUNCH]["ctor_rva"] = "0x1bccb10"
    got = cmdmap.check_layouts(data, bad)
    assert len(got) == 7, got
    for word in ("type_table_rva", "type_lookup_rva", "building_init_rva", "building_resolve_rva",
                 "0x2d0", "target_province_slot", "does not build the class"):
        assert any(word in g for g in got), (word, got)


def test_1022_recipe_for_builds_the_raid_recipes_and_refuses_them_unless_static_is_allowed():
    for name, values in ((RISK, dict(raid_type=84, raid_id=442)),):
        with pytest.raises(ValueError, match="static, not confirmed"):
            cmdchannel.recipe_for(name, **values)
    r = cmdchannel.recipe_for(CREATE, allow_static=True, **NUKE)
    assert r.flags == cmdchannel.FLAG_RAID and r.wire == 4 and len(r.args) == 12
    assert r.args[2:7] == (9904, 11751, 0, 0, 69 | 864 << 32)
    assert r.blob == b"nuclear_strike\0\0\0"
    c = cmdchannel.recipe_for(CANCEL, allow_static=True, raid_type=84, raid_id=442)
    assert c.wire == 2 and c.ctor_rva == 0x1bccb10 and c.blob[8:16] == (84).to_bytes(4, "little") \
        + (442).to_bytes(4, "little")


@pytest.mark.parametrize("change,why", [
    (dict(raid_type="nuclear strike"), "not a game id"),
    (dict(target="army"), "target 'army' is not one of"),
    (dict(source="harbour"), "source 'harbour' is not one of"),
    (dict(target="building"), "needs target_template"),
    (dict(target="leader"), "needs leader"),
    (dict(source="carrier"), "needs ship"),
    (dict(source="building"), "needs source_template"),
    (dict(army=(51, 3)), "one unit"),
    (dict(air_wing=(69, 0)), "out of range"),
    (dict(target_id=0), "target_id 0 is out of range"),
    (dict(country=0), "country 0 is out of range"),
])
def test_1022_a_raid_recipe_refuses_what_the_dll_could_not_build(change, why):
    with pytest.raises(ValueError, match=why):
        cmdchannel.recipe_for(CREATE, allow_static=True, **{**NUKE, **change})


def _sig():
    from test_502_event_diplomacy_commands import _SIGNATURES
    return _SIGNATURES


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1022_the_dll_builds_a_raid_from_names_and_numbers_and_refuses_what_it_cannot_find(tmp_path):
    """post_command and build_raid compiled against a stand-in engine, fed the bytes
    ``recipe_for`` packs from the layout: a nuclear strike on a province from an air base, a
    facility strike on a building, a raid on a state from a carrier, and a land raid from a
    supply node with an army; each built by the constructor with the objects found, the
    province getter's target slot for a target and its source slot for a source. Negatives, in
    the same program, each refused by name with nothing allocated or built: no such raid type,
    target province, source province, building or state; a carrier with no ship; an air base
    with no province (the engine's check would read through it); two units; an unknown source
    kind; the wrong count; a table in .text; a building with no template; two builders; not v4;
    not the main thread. Skipped without the toolchain (LLMB_CC or clang)."""
    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_sig(), encoding="utf-8")
    msgs = {
        "nuke.bin": NUKE,
        "facility.bin": dict(country=5, raid_type="facility_strike", target="building",
                             target_id=13070, target_template="naval_facility", source="air_base",
                             source_province=11751, air_wing=(69, 30)),
        "carrier.bin": dict(country=5, raid_type="facility_strike", target="state", target_id=126,
                            source="carrier", ship=(51, 2657), air_wing=(69, 416)),
        "land.bin": dict(country=5, raid_type="nuclear_strike", target="province", target_id=9904,
                         source="building", source_province=4174, source_template="supply_node",
                         source_tag=7, army=(4713, 56764), auto_launch=1),
    }
    for name, values in msgs.items():
        (tmp_path / name).write_bytes(cmdchannel.recipe_for(CREATE, allow_static=True,
                                                            **values).pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_raid.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0 and run.stdout.strip() == "ok 7", run.stdout + run.stderr
    lines = (tmp_path / "acks.log").read_text().splitlines()
    acks = {a.seq: a for a in (cmdchannel.parse_ack(line) for line in lines) if a is not None}
    assert all((acks[n].posted, acks[n].check) == (True, "wrapper") for n in (1, 2, 3, 4))
    assert [acks[n].refused for n in range(5, 20)] == [
        "the raid type finds nothing in the game",
        "the target province finds nothing in the game",
        "the source province finds nothing in the game",
        "the target building finds nothing in the game",
        "the target state finds nothing in the game",
        "the raid source has no province or ship",
        "the raid source has no province or ship",
        "a raid takes one unit",
        "bad raid recipe",
        "a raid recipe has twelve arguments",
        "bad raid recipe",
        "a building target or source, and only that, names its template",
        "one of event, action, named or raid, and not a factory",
        acks[18].refused,
        "not on the game's main thread"]
    assert "malformed recipe" in acks[18].refused
    assert (acks[20].posted, acks[20].guard) == (False, True)


def test_1022_the_dll_says_it_has_the_raid_mode():
    src = (ROOT / "mod" / "command_dll" / "llmb_cmd.c").read_text(encoding="utf-8")
    assert 'llmb_log("llmb_cmd raids (pid %lu)"' in src
    known = re.search(r"#define KNOWN_FLAGS (0x[0-9a-f]+)u", src)
    assert "FLAG_RAID = 512" in src and known and int(known.group(1), 16) & 0x3FF == 0x3FF
    assert cmdchannel.FLAG_RAID == 512
