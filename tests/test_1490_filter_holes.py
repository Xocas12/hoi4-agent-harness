"""#1490: the two kinds of AI order the unit filter let through, and what it drops with them.

In rig launch U1459 (four LLM countries at war, 114 game days) 60% of the followed wing orders and
57% of the fleet orders were still in force at their last save. The rest were undone by orders
the filter never saw:

- fleet re-forming. The game's AI moved held task forces into other fleets and the reserve with
  commands the class list did not name (create fleet, set fleet, set as reserve, mass move, set
  target, automate home base, repair now);
- the daily theatre update. It builds its wing orders on its own stack and calls their check and
  their execute by address, so nothing is posted and the class's slot is never asked.

The list now names the seven classes, and the DLL answers at the theatre update's four direct
checks for a held wing only. A command the filter drops whole is counted when it also named a
unit the LLM does not hold (``mixed``); the classes whose command is one plain list of units
lose only the held ones (``split``). Nothing here touches a game."""

from __future__ import annotations

import copy
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, cmdmap, deskcmd
from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
SOURCE = ROOT / "mod" / "command_dll" / "llmb_cmd.c"
TF, WING = 61, 69

#: name -> (vtable, check, how its units are read, where)
NAVAL = {
    "CCreateFleetCommand": (0x2a37d38, 0x13f6370, "array", 0x38),
    "CSetFleetCommand": (0x2a37ec8, 0x13f7e90, "array", 0x30),
    "CSetAsReserveFleetCommand": (0x2a38378, 0x13f7c10, "array", 0x30),
    "CNavalMissionMassMoveCommand": (0x2a37a18, 0x13f6740, "array", 0x28),
    "CNavalMissionSetTargetCommand": (0x2a38ff8, 0x13f6f30, "array", 0x28),
    "CAutomateHomebaseForFleetCommand": (0x2a38f30, 0x13f6210, "one", 0x28),
    "CNavyRepairNowCommand": (0x2a370b8, 0x13f7510, "one", 0x28),
}
SPLIT = {"CStratAirSetMissionCommand", "CStratAirEnableMissionCommand", "CNavalMissionSetTypeCommand",
         "CSetNavyEngagementCommand", "CNavyRepairModeCommand", "CNavalMissionMoveCommand"}
#: the theatre update's check calls -> (the command, the check it calls)
SITES = {"0xc4c5e1": ("CStratAirEnableMissionCommand", 0x19dc950),
         "0xc4c68e": ("CStratAirTransferCommand", 0x19dced0),
         "0xc49e97": ("CStratAirEnableMissionCommand", 0x19dc950),
         "0xc4a8f8": ("CStratAirEnableMissionCommand", 0x19dc950)}


def _h(kind: int, uid: int) -> int:
    return kind | uid << 32


def _filter() -> dict:
    return cmdchannel.load_layouts()["ai_filter"]


# --- (a) the class list ------------------------------------------------------------------------


def test_1490_the_list_names_the_seven_fleet_classes_with_the_field_that_holds_their_units():
    classes = _filter()["classes"]
    packed = [a for r in cmdchannel.ai_filter_install(allow_static=True) for a in r.args]
    for name, (vtable, check, units, off) in NAVAL.items():
        k = classes[name]
        assert (int(k["vtable_rva"], 16), int(k["check_rva"], 16), k["units"],
                int(k["units_offset"], 16)) == (vtable, check, units, off), name
        assert len(bytes.fromhex(k["check_sig"])) == 8 and not k.get("split"), name
        i = packed.index(vtable | check << 32)
        assert packed[i + 1] == off | (1 << 16 if units == "one" else 0), name
    assert len(classes) == 27


def test_1490_a_plain_list_class_carries_the_split_flag_and_no_other_does():
    classes = _filter()["classes"]
    assert {n for n, k in classes.items() if k.get("split")} == SPLIT
    packed = [a for r in cmdchannel.ai_filter_install(allow_static=True) for a in r.args]
    for name, k in classes.items():
        i = packed.index(int(k["vtable_rva"], 16) | int(k["check_rva"], 16) << 32)
        assert (packed[i + 1] >> 24) == (cmdchannel.AF_SPLIT if name in SPLIT else 0), name
        if name in SPLIT:
            assert (k["units"], k["units_offset"]) == ("array", "0x28"), name
    # the classes with a second list beside the units, and the ones that re-form, stay whole
    for whole in ("CMergeNaviesCommand", "CNavalMissionMassMoveCommand", "CNavalMissionSetTargetCommand",
                  "CCreateFleetCommand", "CSetFleetCommand", "CSetAsReserveFleetCommand",
                  "CStratAirConsolidateCommand", "CDeleteAirWingCommand"):
        assert whole not in SPLIT and whole in classes
    bad = copy.deepcopy(cmdchannel.load_layouts())
    bad["ai_filter"]["classes"]["CStratAirTransferCommand"]["split"] = True
    with pytest.raises(ValueError, match="split but its units are not a list"):
        cmdchannel.ai_filter_install(layouts=bad, allow_static=True)


# --- (b) the direct checks ---------------------------------------------------------------------


def test_1490_the_direct_recipe_carries_each_site_as_its_class_is_read():
    f = _filter()
    assert set(f["direct"]["sites"]) == set(SITES) and f["direct"]["status"] == "static"
    with pytest.raises(ValueError, match="static, not confirmed"):
        cmdchannel.ai_filter_direct()
    recipes = cmdchannel.ai_filter_direct(allow_static=True)
    assert len(recipes) == 1
    r = recipes[0]
    assert r.flags == cmdchannel.FLAG_AI_FILTER and r.wire == 4 and r.args[0] == cmdchannel.AF_DIRECT
    assert len(r.args) == 9 and len(r.blob) == 64
    for i, (site, (name, check)) in enumerate(SITES.items()):
        k = f["classes"][name]
        assert int(k["check_rva"], 16) == check
        assert r.args[1 + 2 * i] == int(site, 16) | check << 32
        want = 0x28 | (1 << 16 if k["units"] == "one" else 0) | (1 << 24 if k.get("split") else 0)
        assert r.args[2 + 2 * i] == want
        sig = r.blob[16 * i:16 * i + 8]
        assert sig == bytes.fromhex(f["direct"]["sites"][site]["site_sig"])
        # `call rel32` to the check, then `test al, al; je`
        assert sig[0] == 0xE8 and sig[5:] == bytes.fromhex("84c074")
        assert int(site, 16) + 5 + struct.unpack("<i", sig[1:5])[0] == check
        assert r.blob[16 * i + 8:16 * i + 16] == bytes.fromhex(k["check_sig"])
    none = copy.deepcopy(cmdchannel.load_layouts())
    del none["ai_filter"]["direct"]
    assert cmdchannel.ai_filter_direct(layouts=none, allow_static=True) == []
    bad = copy.deepcopy(cmdchannel.load_layouts())
    bad["ai_filter"]["direct"]["sites"]["0xc4c5e1"]["command"] = "CDeployAirWingCommand"
    with pytest.raises(ValueError, match="names no class read by its units"):
        cmdchannel.ai_filter_direct(layouts=bad, allow_static=True)


def test_1490_cmdmap_checks_the_classes_and_the_direct_sites_against_the_executable():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    lay = cmdchannel.load_layouts()
    data = EXE.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if struct.unpack_from("<I", data, pe + 8)[0] != lay["image"]["pe_timestamp"]:
        pytest.skip("another game build")
    only = {"image": lay["image"], "commands": {}, "ai_filter": lay["ai_filter"]}
    assert cmdmap.check_layouts(data, only) == []
    bad = copy.deepcopy(only)
    sites = bad["ai_filter"]["direct"]["sites"]
    bad["ai_filter"]["classes"]["CSetFleetCommand"]["check_rva"] = "0x13f7c10"
    sites["0xc4c5e1"]["site_sig"] = "e86a03d90084c075"                      # not the bytes there
    sites["0xc4c68e"]["command"] = "CStratAirEnableMissionCommand"          # another class's check
    sites["0xc49e97"]["execute_site_rva"] = "0xc49e84"                      # the constructor's call
    got = cmdmap.check_layouts(data, bad)
    assert len(got) == 5, got
    assert "CSetFleetCommand: slot 9" in got[0]
    assert "0xc49e97: 0xc49e84 is not the call of CStratAirEnableMissionCommand's execute" in got[1]
    assert "0xc4c5e1: the call site is not" in got[2]
    assert "0xc4c68e: it does not call CStratAirEnableMissionCommand's check" in got[3]
    assert "0xc4c68e: 0xc4c69c is not the call of CStratAirEnableMissionCommand's execute" in got[4]


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1490_the_dll_holds_a_claimed_wing_at_the_direct_checks_and_lets_the_others_go(tmp_path):
    """ai_filter, af_valid and the direct checks compiled against a stand-in engine
    (tests/data/llmb_cmd_holes.c). The theatre update's order for a held wing is not carried out
    and the wing beside it gets its own; the same lease (it lapses by itself) and the same
    hand-back (a release and an unload write the game's own calls back); a plain list loses only
    its held units; a class that is not split is dropped whole and counted."""
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    for i, recipe in enumerate(cmdchannel.ai_filter_install(allow_static=True)):
        (tmp_path / f"install{i}.bin").write_bytes(recipe.pack(1))
    assert i == 5

    def one(name, recipe):
        (tmp_path / name).write_bytes(recipe.pack(1))
    held = [_h(WING, 28), _h(TF, 585)]
    one("direct.bin", cmdchannel.ai_filter_direct(allow_static=True)[0])
    one("list5.bin", cmdchannel.ai_filter_list(5, held, 900, 1, allow_static=True)[0])
    one("short5.bin", cmdchannel.ai_filter_list(5, held, 1, 2, allow_static=True)[0])
    one("list6.bin", cmdchannel.ai_filter_list(6, [_h(WING, 41)], 900, 1, allow_static=True)[0])
    one("release5.bin", cmdchannel.ai_filter_release(5, allow_static=True))
    one("release6.bin", cmdchannel.ai_filter_release(6, allow_static=True))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_holes.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "acks.log").read_text().splitlines()
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + "\n".join(lines)
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    assert [acks[n].refused for n in range(1, 7)] == [
        "a direct check's call site is not the recipe's (another game build?)",
        "a direct check's call site does not call that check (another game build?)",
        "a command check's first bytes are not the recipe's (another game build?)",
        "bad ai filter site", "bad ai filter site", "bad ai filter class"]
    assert all(not acks[n].refused and acks[n].posted for n in range(7, 20))
    count = {n: cmdchannel.ai_filter_ack(acks[n].line) for n in (8, 10, 11, 15, 19)}
    assert (count[8]["op"], count[8]["sites"], count[8]["armed"]) == (cmdchannel.AF_DIRECT, 2, False)
    # the first list: nothing dropped yet
    assert {k: count[10][k] for k in ("armed", "held", "blocked", "mixed", "split", "direct", "sites")} == {
        "armed": True, "held": 2, "blocked": 0, "mixed": 0, "split": 0, "direct": 0, "sites": 2}
    # after the AI's orders: 3 posted ones dropped (1 of them mixed), 3 cut, 2 dropped directly
    assert {k: count[11][k] for k in ("blocked", "mixed", "split", "direct")} == {
        "blocked": 3, "mixed": 1, "split": 3, "direct": 2}
    assert count[15]["armed"] is False and count[15]["direct"] == 4
    # one line names the classes and sites that dropped or cut: vtable or site = dropped/mixed/cut
    notes = [ln for ln in lines if "|note|filter drops|" in ln]
    assert len(notes) == 1 and notes[0].count("|site 0x") == 2 and "=2/1/0" in notes[0]
    assert sum("is the game's own again" in ln or "are the game's own again" in ln for ln in lines) >= 3


def test_1490_the_functions_the_ai_runs_allocate_log_and_call_nothing_but_the_check():
    src = SOURCE.read_text(encoding="utf-8")
    body = ""
    for fn in ("static int af_named(", "static int af_held(", "static uint64_t af_valid(",
               "static uint64_t af_direct("):
        start = src.index(fn)
        body += src[start:src.index("\n}\n", start)]
    for banned in ("llmb_log", "malloc", "alloc(", "RVA(", "Acquire", "VirtualProtect", "printf",
                   "site_write", "call_write"):
        assert banned not in body, banned
    assert "k->orig(cmd, b, c, d)" in body and "s->target(cmd, b, c, d)" in body
    # the only write to the command is the cut of a split class's list
    assert body.count("a->count = keep;") == 1 and body.count("h[keep] = h[i];") == 1
    assert "if (cut) h[keep] = h[i];" in body and "if (!cut) return AF_MIXED;" in body
    # the direct checks are written under the held calls' lock, and follow the slots
    arm = src[src.index("static void af_sites_arm("):src.index("static void af_arm(")]
    assert "AcquireSRWLockExclusive(&g_call_lock)" in arm and "site_write(s->site, to)" in arm
    assert "af_sites_arm(on);" in src[src.index("static void af_arm("):src.index("static int af_any_held(")]
    assert "#define AIF_CLASSES 48" in src and "AIF_DIRECT = 5" in src


# --- (c) the counts ----------------------------------------------------------------------------


def test_1490_the_ack_carries_the_mixed_split_and_direct_counts():
    line = ("LLMB|v5|dll|ack|seq=9|ctor=0x0|posted=1|guard=0|filter=2|staged=0|classes=27|armed=1"
            "|held=14|blocked=230|mixed=41|split=17|direct=66|sites=4|check=wrapper|lax=1|us=0"
            "|paused=0|speed=5")
    assert cmdchannel.ai_filter_ack(line) == {
        "op": 2, "staged": False, "classes": 27, "armed": True, "held": 14, "blocked": 230,
        "mixed": 41, "split": 17, "direct": 66, "sites": 4}
    ack = cmdchannel.parse_ack(line)
    assert ack is not None and ack.posted and not ack.refused
    # a DLL from before #1490 has no such fields: nothing counted, not an error
    old = line.replace("|mixed=41|split=17|direct=66|sites=4", "")
    assert cmdchannel.ai_filter_ack(old) == {
        "op": 2, "staged": False, "classes": 27, "armed": True, "held": 14, "blocked": 230,
        "mixed": 0, "split": 0, "direct": 0, "sites": 0}
    src = SOURCE.read_text(encoding="utf-8")
    assert '"|armed=%ld|held=%ld|blocked=%ld|mixed=%ld|split=%ld|direct=%ld|sites=%ld|check=%s' in src


# --- the keeper: the sites go with the classes, and (d) the wait is said once -------------------


class _Chan:
    """Acks every post; ``refuse`` names the recipes it refuses and why."""

    def __init__(self, refuse: dict[str, str] | None = None):
        self.posts: list[str] = []
        self.refuse = refuse or {}

    def post_wait(self, recipe, timeout=5.0, **_kw):
        self.posts.append(recipe.name)
        why = self.refuse.get(recipe.name, "")
        line = (f"LLMB|v5|dll|ack|seq={len(self.posts)}|ctor=0x0|posted=1|guard=0"
                f"|filter={recipe.args[0] & 0xFF}|staged=0|classes=27|armed=1|held=1|blocked=9|mixed=3"
                "|split=2|direct=5|sites=4|check=wrapper|lax=1|us=0|paused=0|speed=2")
        return cmdchannel.Ack(len(self.posts), posted=not why, refused=why, line=line)


def _claim(route, ident):
    from hoi4_harness import airnavy_cmd as anc

    route.book.claim(anc.Plan("CStratAirSetMissionCommand", {"wing_id": [ident]}, f"wing {ident}",
                              kind="wing", ids=[ident], check=("mission", 1)), 0)


def _route(chan_box, clock):
    route = deskcmd.AirNavyRoute("USA", lambda o, r=None: None, lambda: chan_box[0], Path("x"),
                                 lambda: {"USA": 52}, None, filtered=("navy", "air"),
                                 clock=lambda: clock[0], sleep=lambda s: None, hold_deploys=False)
    _claim(route, 28)
    return route


def _late(post, name: str, times: int):
    """``post``, but the first ``times`` posts of the recipe ``name`` get no answer in time."""
    left = [times]

    def run(channel, recipe):
        if recipe.name == name and left[0]:
            left[0] -= 1
            raise deskcmd.NotNow("no answer from the command DLL yet", later=True)
        return post(channel, recipe)
    return run


def test_1490_the_keeper_sends_the_direct_checks_once_after_the_classes():
    chan, clock = _Chan(), [0.0]
    route = _route([chan], clock)
    said = route.keep_filter()
    assert "the game's AI may not order: wing 28" in said and "theatre update" not in said
    # (#1625: the naval classes' log is asked for after the install, once a DLL)
    assert chan.posts == ["ai filter install"] * 6 + ["ai filter log"] * 2 + [
        "ai filter direct", "ai filter list"]
    assert route.last_filter["direct"] == 5 and route.last_filter["mixed"] == 3
    clock[0] += route.FILTER_RENEW_S + 1
    assert route.keep_filter() == ""
    assert chan.posts[-2:] == ["ai filter list", "ai filter list"]
    assert chan.posts.count("ai filter direct") == 1


def test_1490_a_dll_that_refuses_the_direct_checks_still_gets_the_list_and_it_is_said_once():
    chan, clock = _Chan({"ai filter direct": "bad ai filter recipe"}), [0.0]
    route = _route([chan], clock)
    said = route.keep_filter()
    assert "the game's AI may not order: wing 28" in said
    assert "the daily theatre update can still order the held wings: bad ai filter recipe" in said
    assert chan.posts[-2:] == ["ai filter direct", "ai filter list"]
    clock[0] += route.FILTER_RENEW_S + 1
    assert route.keep_filter() == "" and chan.posts.count("ai filter direct") == 1
    # a cause that passes is asked again with the next list, and nothing is said of it
    chan2 = _Chan()
    route2 = _route([chan2], clock)
    route2._filter_post = _late(route2._filter_post, "ai filter direct", times=1)
    said = route2.keep_filter()
    assert "the game's AI may not order: wing 28" in said and "theatre update" not in said
    assert chan2.posts == ["ai filter install"] * 6 + ["ai filter log"] * 2 + ["ai filter list"]
    clock[0] += route2.FILTER_RENEW_S + 1
    assert route2.keep_filter() == ""
    assert chan2.posts[-2:] == ["ai filter direct", "ai filter list"]
    clock[0] += route2.FILTER_RENEW_S + 1
    assert route2.keep_filter() == "" and chan2.posts.count("ai filter direct") == 1


def test_1490_not_in_the_game_is_said_once_per_wait():
    box, clock = [None], [0.0]
    route = _route(box, clock)
    first = route.keep_filter()
    assert first.startswith("AI filter not sent: the command DLL is not in the game")
    for _ in range(50):                                 # U1459: 761 such lines before the game was up
        clock[0] += 2
        assert route.keep_filter() == ""
    box[0] = _Chan()
    clock[0] += 2
    assert "the game's AI may not order: wing 28" in route.keep_filter()
    # the game is gone and back: the next wait is said again, once
    box[0] = None
    _claim(route, 29)
    clock[0] += 2
    assert route.keep_filter().startswith("AI filter not sent: the command DLL is not in the game")
    clock[0] += 2
    assert route.keep_filter() == ""
