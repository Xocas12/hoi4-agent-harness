"""#1275: the naval and air AI filter. Slot 9 (the validity check) of the naval and air command
classes is swapped in the command DLL; a call from the AI's post (0x2b6cd1) for a command naming a
unit the LLM holds answers "not valid", and every other call passes through unchanged. Nothing here
touches a game."""

from __future__ import annotations

import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel
from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
TF, WING = 61, 69
_NO_1490 = {"mixed": 0, "split": 0, "direct": 0, "sites": 0}


def _h(kind: int, uid: int) -> int:
    return kind | uid << 32


def test_1275_the_filter_is_static_and_names_every_class_the_go_named():
    f = cmdchannel.load_layouts()["ai_filter"]
    assert (f["status"], f["post_site_rva"], f["post_site_sig"]) == ("static", "0x2b6cd1", "ff504884c0")
    names = set(f["classes"])
    for want in ("CMergeNaviesCommand", "CNavyDetachShipsAndMergeCommand", "CSetFleetHomeBaseCommand",
                 "CNavalMissionMoveCommand", "CNavalMissionSetTypeCommand", "CSetNavyEngagementCommand",
                 "CNavyRepairModeCommand", "CStratAirSetMissionCommand", "CStratAirTransferCommand"):
        assert want in names
    assert len(names) == 27                     # #1473: the deploy class; #1490: seven fleet classes
    with pytest.raises(ValueError, match="static, not confirmed"):
        cmdchannel.ai_filter_install()
    with pytest.raises(ValueError, match="static, not confirmed"):
        cmdchannel.ai_filter_list(5, [], 900, 1)


def test_1275_the_recipes_carry_five_classes_and_fifteen_units_a_message():
    inst = cmdchannel.ai_filter_install(allow_static=True)
    assert [len(r.args) for r in inst] == [12, 12, 12, 12, 12, 6]    # #1490: 27 classes, five a message
    assert all(r.flags == cmdchannel.FLAG_AI_FILTER and r.wire == 4 for r in inst)
    assert inst[0].blob[:5] == bytes.fromhex("ff504884c0") and len(inst[0].blob) == 48
    units = [_h(TF, 585)] + [_h(WING, i) for i in range(1, 21)]
    parts = cmdchannel.ai_filter_list(5, units + [_h(TF, 585)], 900, 3, allow_static=True)
    assert [p.args[2] & 0xFF for p in parts] == [0, 1]
    assert [(p.args[2] >> 8) & 0xFF for p in parts] == [2, 2]
    assert [(p.args[2] >> 16) & 0xFFFF for p in parts] == [15, 6]       # the duplicate dropped
    assert {p.args[2] >> 32 for p in parts} == {3}
    got = b"".join(p.blob for p in parts)
    assert list(struct.unpack(f"<{len(got) // 8}Q", got)) == units
    empty = cmdchannel.ai_filter_list(5, [], 900, 4, allow_static=True)
    assert len(empty) == 1 and empty[0].args[2] == 1 << 8 | 4 << 32 and empty[0].blob == b""
    assert cmdchannel.ai_filter_release(0, allow_static=True).args == (cmdchannel.AF_RELEASE,)
    for bad in ((0, [], 900, 1), (5, [], 86401, 1), (5, [], 900, 0), (5, [0], 900, 1),
                (5, range(1, 514), 900, 1)):
        with pytest.raises(ValueError):
            cmdchannel.ai_filter_list(*bad, allow_static=True)


def test_1275_an_ack_line_reads_back_and_is_not_a_refusal():
    line = ("LLMB|v5|dll|ack|seq=7|ctor=0x0|posted=1|guard=0|filter=2|staged=0|classes=19|armed=1"
            "|held=2|blocked=4|check=wrapper|lax=1|us=0|paused=0|speed=2")
    # A DLL from before #1490 sends no mixed, split, direct or sites count: they read as 0.
    assert cmdchannel.ai_filter_ack(line) == {"op": 2, "staged": False, "classes": 19, "armed": True,
                                              "held": 2, "blocked": 4, **_NO_1490}
    assert cmdchannel.ai_filter_ack(line + "|mixed=3|split=5|direct=7|sites=4") == {
        "op": 2, "staged": False, "classes": 19, "armed": True, "held": 2, "blocked": 4,
        "mixed": 3, "split": 5, "direct": 7, "sites": 4}
    ack = cmdchannel.parse_ack(line)
    assert ack is not None and not ack.refused
    assert cmdchannel.ai_filter_ack("LLMB|v5|dll|ack|seq=4|posted=1") is None


def test_1275_the_post_site_and_the_checks_are_the_executables():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    lay = cmdchannel.load_layouts()
    f = lay["ai_filter"]
    data = EXE.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if struct.unpack_from("<I", data, pe + 8)[0] != lay["image"]["pe_timestamp"]:
        pytest.skip("another game build")
    sections = struct.unpack_from("<H", data, pe + 6)[0]
    optional = struct.unpack_from("<H", data, pe + 20)[0]
    base = struct.unpack_from("<Q", data, pe + 24 + 24)[0]

    def at(rva: int, n: int) -> bytes:
        for i in range(sections):
            va, vs, ra, rs = struct.unpack_from("<IIII", data, pe + 24 + optional + i * 40 + 12)
            if va <= rva < va + max(vs, rs):
                return data[ra + rva - va:ra + rva - va + n]
        raise AssertionError(hex(rva))
    assert at(int(f["post_site_rva"], 16), 5) == bytes.fromhex(f["post_site_sig"])
    for name, k in f["classes"].items():
        slot9 = struct.unpack("<Q", at(int(k["vtable_rva"], 16) + 9 * 8, 8))[0] - base
        assert slot9 == int(k["check_rva"], 16), name
        assert at(slot9, 8) == bytes.fromhex(k["check_sig"]), name


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1275_the_dll_drops_ai_orders_to_held_units_and_passes_everything_else(tmp_path):
    """ai_filter and af_valid compiled against a stand-in engine (tests/data/llmb_cmd_aifilter.c):
    a held unit's AI order dropped, one of several held, an empty list and unheld units through,
    any other caller through with the same arguments and 64-bit return, a two-message list swapped
    whole, renewals with no new table, two countries, release, a lapsed lease, unload, the gates."""
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    (tmp_path / "install0.bin").write_bytes(cmdchannel.ai_filter_install(allow_static=True)[0].pack(1))

    def one(name, recipe):
        (tmp_path / name).write_bytes(recipe.pack(1))
    held = [_h(TF, 585), _h(WING, 28)]
    one("list.bin", cmdchannel.ai_filter_list(5, held, 900, 1, allow_static=True)[0])
    one("short.bin", cmdchannel.ai_filter_list(5, held, 1, 5, allow_static=True)[0])
    one("empty.bin", cmdchannel.ai_filter_list(5, [], 900, 6, allow_static=True)[0])
    one("list7.bin", cmdchannel.ai_filter_list(7, [_h(TF, 590)], 900, 1, allow_static=True)[0])
    big = cmdchannel.ai_filter_list(5, [_h(TF, i) for i in range(100, 120)], 900, 2, allow_static=True)
    one("big0.bin", big[0])
    one("big1.bin", big[1])
    one("release5.bin", cmdchannel.ai_filter_release(5, allow_static=True))
    one("releaseall.bin", cmdchannel.ai_filter_release(0, allow_static=True))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_aifilter.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "acks.log").read_text().splitlines()
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + "\n".join(lines)
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    assert [acks[n].refused for n in (1, 2, 3, 4)] == [
        "no command class is filtered yet",
        "the AI post's call site is not the recipe's (another game build?)",
        "a command check's first bytes are not the recipe's (another game build?)",
        "a command class's slot 9 is not that function (another game build?)"]
    got = {n: cmdchannel.ai_filter_ack(acks[n].line) for n in (5, 7, 8, 9, 16, 17)}
    assert got[5] == {"op": 1, "staged": False, "classes": 3, "armed": False, "held": 0, "blocked": 0,
                      **_NO_1490}
    assert got[7] == {"op": 2, "staged": False, "classes": 3, "armed": True, "held": 2, "blocked": 0,
                      **_NO_1490}
    assert got[8]["staged"] and got[8]["held"] == 2 and got[8]["blocked"] == 4
    assert not got[9]["staged"] and got[9]["held"] == 20
    assert got[16]["armed"] and got[16]["held"] == 0
    assert not got[17]["armed"]
    assert [acks[n].refused for n in (22, 23, 24, 25)] == [
        "not on the game's main thread", "no game yet", "bad ai filter recipe", "bad ai filter recipe"]
    notes = [x.rsplit("(", 1)[1] for x in lines if "|note|" in x and "|filter drops|" not in x]
    assert notes == ["released)", "released)", "unloaded)"]
    # #1490: what was dropped is written once, a class at a time (dropped/mixed/cut).
    drops = [x.split("|filter drops|", 1)[1] for x in lines if "|filter drops|" in x]
    assert [[k.split("=")[1] for k in x.split("|")] for x in drops] == [["3/1/0", "1/0/0", "1/0/0"]]


def test_1275_the_slot_function_allocates_logs_and_calls_nothing_but_the_original():
    src = (ROOT / "mod" / "command_dll" / "llmb_cmd.c").read_text(encoding="utf-8")
    body = ""
    for fn in ("static int af_named(", "static int af_held(", "static uint64_t af_valid("):
        start = src.index(fn)
        body += src[start:src.index("\n}\n", start)]
    for banned in ("llmb_log", "malloc", "alloc(", "RVA(", "Acquire", "VirtualProtect", "printf"):
        assert banned not in body, banned
    assert "k->orig(cmd, b, c, d)" in body


def test_1275_a_dll_from_before_refuses_the_flag():
    src = (ROOT / "mod" / "command_dll" / "llmb_cmd.c").read_text(encoding="utf-8")
    assert "FLAG_AI_FILTER = 32768" in src and "#define KNOWN_FLAGS 0x3ffffu" in src
    assert 'llmb_log("llmb_cmd ai filter (pid %lu)"' in src
    assert cmdchannel.FLAG_AI_FILTER == 32768


# --- the harness side: the list from the claims, renewal, release, the LLM's words ------------


class _Chan:
    def __init__(self, refused=""):
        self.refused, self.sent = refused, []

    def post_wait(self, recipe, timeout=5.0, **_kw):
        self.sent.append(recipe)
        op = recipe.args[0] & 0xFF
        line = (f"LLMB|v5|dll|ack|seq={len(self.sent)}|ctor=0x0|posted=1|guard=0|filter={op}"
                "|staged=0|classes=19|armed=1|held=3|blocked=2|check=wrapper|lax=1|us=0|paused=0|speed=2")
        return cmdchannel.Ack(len(self.sent), posted=not self.refused, refused=self.refused, line=line)


def _claim(route, kind, ident, check=("mission", 1)):
    from hoi4_harness import airnavy_cmd as anc

    key = "tf_id" if kind == "task_force" else "wing_id"
    plan = anc.Plan("CNavalMissionSetTypeCommand" if kind == "task_force" else
                    "CStratAirSetMissionCommand", {key: [ident]}, f"{kind} {ident}", kind=kind,
                    ids=[ident], check=check)
    route.book.claim(plan, 0)


def _route(chan, filtered=("navy", "air"), clock=None):
    from hoi4_harness import airnavy_cmd as anc
    from hoi4_harness import deskcmd

    t = clock or [0.0]
    r = deskcmd.AirNavyRoute("GER", lambda o, r=None: None, lambda: chan, Path("x"),
                             lambda: {"GER": 5}, None, filtered=filtered,
                             clock=lambda: t[0], sleep=lambda s: None,
                             hold_deploys=False)   # the units alone (#1473 has its own)
    r._fleets(anc.World(task_forces={585: anc.TaskForce(585, 77, "a", "f", 0, [], 1, 2, 0, 0),
                                     599: anc.TaskForce(599, 77, "b", "f", 0, [], 1, 2, 0, 0)}))
    return r, t


def _units(recipes):
    out = []
    for r in recipes:
        if r.args[0] & 0xFF == cmdchannel.AF_LIST:
            out += [struct.unpack_from("<Q", r.blob, i)[0] for i in range(0, len(r.blob), 8)]
    return out


def test_1275_the_route_holds_its_claimed_units_and_their_fleet_and_renews_the_lease():
    chan = _Chan()
    r, t = _route(chan)
    assert r.keep_filter() == "" and chan.sent == []                # nothing claimed: nothing sent
    _claim(r, "task_force", 585)
    _claim(r, "task_force", 599)
    _claim(r, "wing", 28)
    said = r.keep_filter()
    assert said == "the game's AI may not order: task force 585, fleet 77, task force 599, wing 28"
    ops = [x.args[0] & 0xFF for x in chan.sent]
    # #1490: the theatre update's direct checks go after the classes, once; #1625: the naval
    # classes' log is asked for between them, once a DLL
    assert ops == [cmdchannel.AF_INSTALL] * 6 + [cmdchannel.AF_LOG] * 2 + [
        cmdchannel.AF_DIRECT, cmdchannel.AF_LIST]
    assert chan.sent[-1].args[:2] == (cmdchannel.AF_LIST | 5 << 16, r.FILTER_LEASE_S)
    assert _units(chan.sent) == [_h(TF, 585), _h(TF, 77), _h(TF, 599), _h(WING, 28)]
    assert r.last_filter["blocked"] == 2
    t[0] = 30.0
    assert r.keep_filter() == "" and len(chan.sent) == 10           # not due, unchanged
    t[0] = 61.0
    assert r.keep_filter() == "" and len(chan.sent) == 11           # renewed, no install again
    assert r.FILTER_LEASE_S >= 3 * r.FILTER_RENEW_S
    # a release order drops the unit from the list at once
    from hoi4_harness import airnavy_cmd as anc
    r.book.claim(anc.Plan("", {}, "", kind="wing", ids=[28], release=True), 0)
    t[0] = 62.0
    assert "wing" not in r.keep_filter() and _units(chan.sent[-1:]) == [_h(TF, 585), _h(TF, 77),
                                                                         _h(TF, 599)]


def test_1275_only_the_filtered_domains_are_held_and_off_outside_the_commander_preset():
    chan = _Chan()
    r, _t = _route(chan, filtered=("navy",))
    _claim(r, "wing", 28)
    _claim(r, "task_force", 585)
    r.keep_filter()
    assert _units(chan.sent) == [_h(TF, 585), _h(TF, 77)]
    chan = _Chan()
    r, _t = _route(chan, filtered=())
    _claim(r, "task_force", 585)
    assert r.keep_filter() == "" and chan.sent == []
    from hoi4_harness import control_profile as CP
    # #1459: the commander preset holds both by itself (tests/test_1459_unit_filter.py)
    assert CP.parse("standard").aifilter == frozenset()
    assert CP.parse("commander,aifilter=navy").aifilter == {"navy"}
    with pytest.raises(CP.ControlError, match="aifilter= takes air, navy"):
        CP.parse("commander,aifilter=focus")


def test_1275_a_dll_loaded_since_gets_the_classes_again_and_release_lets_go():
    chan = _Chan(refused="no command class is filtered yet")
    r, t = _route(chan)
    _claim(r, "task_force", 585)
    r._filter_installed = True                  # installed in a game that is gone
    assert "no command class" in r.keep_filter()
    chan.refused = ""
    t[0] = 1.0
    r.keep_filter()
    # (the refused first pass asked for the direct checks and the list; #1490)
    assert [x.args[0] & 0xFF for x in chan.sent[2:]] == (
        [cmdchannel.AF_INSTALL] * 6 + [cmdchannel.AF_LOG] * 2
        + [cmdchannel.AF_DIRECT, cmdchannel.AF_LIST])
    assert r.release_filter() == "the game's AI has the fleets and wings back"
    assert chan.sent[-1].args == (cmdchannel.AF_RELEASE | 5 << 16,)
    assert r.release_filter() == ""             # nothing held: nothing sent
    assert chan.sent[-1].args == (cmdchannel.AF_RELEASE | 5 << 16,) and len(chan.sent) == 13


def test_1275_the_responder_renews_and_releases_the_filter():
    from types import SimpleNamespace

    from hoi4_harness import deskcmd, responder

    said = []
    me = SimpleNamespace(tag="GER", _log=said.append)
    chan = _Chan()
    r, _t = _route(chan)
    _claim(r, "task_force", 585)
    before = deskcmd.AI_FILTERS.pop("GER", None)
    try:
        assert responder.Responder.ai_filter_tick(me) is None
        deskcmd.AI_FILTERS["GER"] = r
        responder.Responder.ai_filter_tick(me).join(5)
        responder.Responder._release_ai_filter(me)
    finally:
        deskcmd.AI_FILTERS.pop("GER", None)
        if before is not None:
            deskcmd.AI_FILTERS["GER"] = before
    assert said == ["responder GER: the game's AI may not order: task force 585, fleet 77",
                    "responder GER: the game's AI has the fleets and wings back"]


def test_1275_the_llm_is_told_what_it_holds_and_what_the_ai_no_longer_does():
    from hoi4_harness import airnavy_cmd as anc

    r, _t = _route(_Chan())
    assert anc.filter_text(r)[0].endswith("none yet")
    _claim(r, "task_force", 585)
    _claim(r, "wing", 28)
    text = " ".join(anc.filter_text(r))
    assert "task force 585, fleet 77, wing 28" in text
    assert "repair" in text and "home base" in text and "rebase" in text and "release" in text
    r2, _t = _route(_Chan(), filtered=())
    assert anc.filter_text(r2) == []


def test_1275_cmdmap_checks_the_filter_against_the_executable():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    import copy

    from hoi4_harness import cmdmap

    lay = cmdchannel.load_layouts()
    data = EXE.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if struct.unpack_from("<I", data, pe + 8)[0] != lay["image"]["pe_timestamp"]:
        pytest.skip("another game build")
    only = {"image": lay["image"], "commands": {}, "ai_filter": lay["ai_filter"]}
    assert cmdmap.check_layouts(data, only) == []
    bad = copy.deepcopy(only)
    bad["ai_filter"]["classes"]["CMergeNaviesCommand"]["check_rva"] = "0x13f7030"
    bad["ai_filter"]["post_site_sig"] = "ff504884c1"
    got = cmdmap.check_layouts(data, bad)
    assert len(got) == 2 and "call site" in got[0] and "CMergeNaviesCommand: slot 9" in got[1]
