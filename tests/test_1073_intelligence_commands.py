"""#1073: the intelligence screen's commands. Their layouts are read from the executable and
``static``; some carry pointers to game objects (a state, a province, an agency upgrade, an
ideology group), which the DLL finds by id or name before it builds the command. #1074: the DLL
holds the game's own espionage AI for one country. Nothing here is posted into a game."""

import copy
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel
from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]
LAY = cmdchannel.load_layouts()
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
MISSION, UPGRADE = "CSetOperativeMissionCommand", "CIntelligenceAgencyQueueUpgradeCommand"
CREATE_OP = "CCreateOperationCommand"
NAMES = ("CIntelligenceAgencyCreationCommand", "CIntelligenceAgencyCancelCreationCommand", UPGRADE,
         "CIntelligenceAgencyUpgradeCommand", "CIntelligenceAgencyCancelUpgradeCommand",
         "CRecruitOperativeCommand", "CDismissOperativeCommand", MISSION, "CStartStopDecryptionCommand",
         "CActivateActiveDecryptionBonuses", "CBecomeSpyMasterCommand", CREATE_OP,
         "CReserveOperativeForOperationCommand", "CLaunchOperationCommand", "CDeleteOperationCommand",
         "CSetOperationAutoCommenceCommand", "CSetOperationAutoRepeatCommand",
         "CSetCountryOperationsPriorityCommand")
#: the later ones, each with its issue
POST = "NFactions::CUpdateIntelligenceAdvisorSlotCommand"
LATER = {"CSetOperationTargetCommand": "#1288",
         "NFactions::CRemoveIntelligenceAdvisorFromSlotCommand": "#1300",
         "NFactions::CUpdateIntelligenceAdvisorSlotCommand": "#1287"}
NETWORK = dict(country=5, mission=1, target=9, state=282, operative_type=[4713, 4713],
               operative_id=[7372, 7373])


def recipe(name, **values):
    return cmdchannel.recipe_for(name, allow_static=True, class_tests=True, **values)


def _image():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    from hoi4_harness import cmdmap
    data = EXE.read_bytes()
    if cmdmap.read_image(data).timestamp != LAY["image"]["pe_timestamp"]:
        pytest.skip("another hoi4.exe build")
    return cmdmap, data


#: Laid out, and not run in a game.
STATIC = {"CIntelligenceAgencyUpgradeCommand"}


SPY_MASTER = "CBecomeSpyMasterCommand"


def test_1237_the_spy_master_seat_is_decided_by_p8b():
    """Its status follows what P8b showed, and the evidence says which."""
    cmd = LAY["commands"][SPY_MASTER]
    assert "TO FILL" not in cmd["evidence"], "P8b has not decided become_spy_master yet"
    passed = "P8b passed" in cmd["evidence"]
    assert passed or "P8b did not pass" in cmd["evidence"]
    assert cmd["status"] == ("confirmed" if passed else "static")


def test_1073_the_layouts_need_the_class_tests_and_say_what_proved_them():
    for name in (*NAMES, *LATER):
        cmd = LAY["commands"][name]
        assert (cmd["mode"], cmd["needs"]) == ("factory", "class_tests"), name
        assert cmd["status"] == ("static" if name in STATIC else "confirmed"), name
        if name != SPY_MASTER:
            assert "TO FILL" not in cmd["evidence"], f"{name}: no rig run is named as its proof yet"
        assert ("rig run" in cmd["evidence"].lower()) is (name not in STATIC), name
        assert ("not posted" in cmd["effect"]) is (name in STATIC), name
        if name in STATIC:
            with pytest.raises(ValueError, match="static, not confirmed"):
                cmdchannel.recipe_for(name, class_tests=True)
    assert LAY["ai_modules"]["intelligence"]["status"] == "confirmed"


def test_1073_the_layout_check_reads_objects_and_modules_off_the_executable():
    """Negative control: each address or offset changed is reported."""
    cmdmap, data = _image()
    assert cmdmap.check_layouts(data, LAY) == []
    bad = copy.deepcopy(LAY)
    cmds = bad["commands"]
    cmds[UPGRADE]["objects"][0].update(getter_rva="0x3b7180", find_rva="0x66c6b0")
    cmds[MISSION]["objects"][0]["count_offset"] = "0x2d8"
    cmds[MISSION]["objects"][1]["table_rva"] = "0x33edd00"
    cmds[MISSION]["factory_rva"] = "0x1ac1260"
    cmds[CREATE_OP]["objects"][1]["slot"] = 1
    cmds[POST]["objects"][0].update(politics_offset="0xff8", idea_offset="0x18", check_rva="0x1178710")
    bad["ai_modules"]["intelligence"]["slots"][0]["calls"] = "0x1164750"
    bad["ai_modules"]["intelligence"]["slots"][2]["vtable_rva"] = "0x2a33900"
    got = cmdmap.check_layouts(data, bad)
    for word in ("getter_rva 0x3b7180", "find_rva 0x66c6b0", "game+0x2d8", "[0x33edd00]",
                 "does not build the class", "slot 1 is not the province getter",
                 "does not read +0xff8", "does not read +0x18", "does not ask 0x1178710 that way",
                 "COperativesAi slot 14: does not hold",
                 "CCryptologyAI slot 14: vtable"):
        assert any(word in g for g in got), (word, got)


def test_1073_a_mission_carries_its_operatives_and_finds_its_state():
    r = recipe(MISSION, **NETWORK)
    assert r.wire == 4 and r.ctor_rva == 0x1ac1230 and r.size == 104
    assert r.flags == cmdchannel.FLAG_FACTORY | cmdchannel.FLAG_OBJECTS | cmdchannel.FLAG_CLASS_TESTS
    assert r.args[0] == len(r.blob) // 8 == 7        # three fields, two handles of two entries
    # country-only missions carry no object; the factory leaves the pointers empty
    plain = recipe(MISSION, country=5, mission=3, target=5, operative_type=4713, operative_id=7372)
    assert not plain.args and not plain.flags & cmdchannel.FLAG_OBJECTS


@pytest.mark.parametrize("name,values,why", [
    (UPGRADE, dict(country=5), "needs upgrade"),
    (UPGRADE, dict(country=5, upgrade="a b"), "not a game id"),
    (MISSION, {**NETWORK, "state": 0}, "state 0 is out of range"),
    (CREATE_OP, dict(country=5, target=9), "needs operation"),
    (MISSION, {**NETWORK, "mission": 5, "ideology": "i" * 80}, "more than 120"),
])
def test_1073_an_object_recipe_refuses_what_the_dll_could_not_build(name, values, why):
    with pytest.raises(ValueError, match=why):
        recipe(name, **values)


def test_1074_a_hold_names_the_modules_and_is_confirmed():
    r = cmdchannel.hold("intelligence", 5, 900)
    assert r.flags == cmdchannel.FLAG_HOLD and r.wire == 4 and len(r.args) == 3 + 8
    assert {a >> 32 for a in r.args[3:]} == {14, 15}
    for bad in ((0, 900), (5000, 900), (5, -1), (5, 10 ** 6)):
        with pytest.raises(ValueError, match="out of range"):
            cmdchannel.hold("intelligence", *bad, allow_static=True)
    with pytest.raises(ValueError, match="no AI modules known"):
        cmdchannel.hold("weather", 5, 900, allow_static=True)


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1073_1074_the_dll_finds_the_objects_and_holds_one_country(tmp_path):
    """post_command compiled against a stand-in engine (tests/data/llmb_cmd_objects.c), fed the
    bytes the layouts give: the objects found and written, the missing ones refused by name with
    nothing built; a hold stops one country's modules only, ends by itself and can be let go."""
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    msgs = {
        "network.bin": recipe(MISSION, **NETWORK),
        "ideology.bin": recipe(MISSION, **{**NETWORK, "mission": 5}, ideology="democratic"),
        "counter.bin": recipe(MISSION, country=5, mission=3, target=5, operative_type=4713,
                              operative_id=7372),
        "upgrade.bin": recipe(UPGRADE, country=5, upgrade="upgrade_passive_defense"),
        "operation.bin": recipe(CREATE_OP, country=5, target=9, operation="operation_steal_tech",
                                province=9904),
        "hold.bin": cmdchannel.hold("intelligence", 5, 900, allow_static=True),
        "advisor.bin": recipe(POST, country=5, post=3, advisor="GER_wilhelm_canaris"),
        "foreign.bin": recipe(POST, country=5, post=3, advisor="eng_alan_turing"),
        "seat.bin": recipe(POST, country=5, post=3),
        "release.bin": cmdchannel.hold("intelligence", 5, 0, allow_static=True),
        # #1447: the one layout with a resolve slot
        "deploy.bin": recipe("CDeployAirWingCommand", country=5, base_id=412, sub_unit="nuclear_missile"),
        "deploy_other.bin": recipe("CDeployAirWingCommand", country=5, base_id=412, sub_unit="democratic"),
    }
    for name, r in msgs.items():
        (tmp_path / name).write_bytes(r.pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_objects.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "acks.log").read_text().splitlines()
    assert run.returncode == 0, run.stdout + run.stderr + "\n".join(lines)
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    assert all(acks[n].posted and acks[n].check == "wrapper" for n in (1, 2, 4, 5))
    assert [acks[n].refused for n in range(6, 16)] == [
        "the state finds nothing in the game",
        "the state finds nothing in the game",
        "the province finds nothing in the game",
        "a name finds nothing in the game",
        "a name finds nothing in the game",
        "an object's name is not in the recipe",
        "an object's field is out of bounds",
        "an object recipe has one to three objects",
        "one of event, action, named or raid, and not a factory",
        "bad object"]
    assert acks[30].posted and [acks[n].refused for n in range(31, 40)] == [     # #1300
        "the country has no such advisor",
        "two of the country's advisors have that name",
        "the country has no such advisor",
        "the game does not offer that advisor now",
        "the country's advisors could not be read",
        "the country's advisors could not be read",
        "the country finds nothing in the game",
        "an object's name is not in the recipe",
        "bad object"]
    assert [(acks[n].posted, acks[n].held, acks[n].skipped) for n in (20, 21, 22, 23)] == [
        (True, 2, 0), (True, 2, 2), (True, 0, 2), (True, 2, 2)]
    assert acks[40].posted and acks[40].check == "wrapper"                           # #1447
    assert [acks[n].refused for n in range(41, 48)] == [
        "the game finds no such unit type",
        "the game finds no such unit type",
        "the resolve slot's first bytes do not match",
        "the resolve slot is not the command's",
        "a resolve goes only with objects",
        "the game finds no such unit type",
        "bad resolve"]
    assert [acks[n].refused for n in range(24, 30)] == [
        "bad module slot", "bad module slot", "bad hold recipe",
        "the module slot is not a function of the game", "not on the game's main thread",
        "class tests are off on this thread"]


def test_1073_a_dll_from_before_refuses_the_new_flags():
    src = (ROOT / "mod" / "command_dll" / "llmb_cmd.c").read_text(encoding="utf-8")
    assert "FLAG_OBJECTS = 1024" in src and "FLAG_HOLD = 2048" in src
    # 4096 hold, 8192 odds, 16384 reach, 32768 ai filter, 65536 resolve (#1447)
    assert "#define KNOWN_FLAGS 0x3ffffu" in src
    assert 'llmb_log("llmb_cmd object fields (pid %lu)"' in src
    assert 'llmb_log("llmb_cmd ai holds (pid %lu)"' in src
    assert (cmdchannel.FLAG_OBJECTS, cmdchannel.FLAG_HOLD) == (1024, 2048)
