"""#1120: the raid AI hold. The one call that runs a country's raid AI (0x11536ab -> 0x1b0f360)
is pointed at the command DLL for a held country only; the original call comes back on release,
when the lease lapses and on unload; a byte mismatch patches nothing. Nothing here touches a game."""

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


def test_1120_the_call_hold_is_static_and_names_the_call_and_its_bytes():
    hold = cmdchannel.load_layouts()["call_holds"]["raids"]
    assert (hold["site_rva"], hold["target_rva"], hold["target_sig"], hold["tag_offset"],
            hold["status"]) == ("0x11536ab", "0x1b0f360", "4c8bdc574883ec50", "0x8", "confirmed")
    r = cmdchannel.call_hold("raids", 5, 900, allow_static=True)
    assert r.flags == cmdchannel.FLAG_CALL_HOLD and r.wire == 4
    assert r.args == (5, 900, 0x11536AB | 0x1B0F360 << 32, 8)
    assert r.blob == bytes.fromhex("4c8bdc574883ec50")
    for bad in ((0, 900), (2048, 900), (5, 86401), (5, -1)):
        with pytest.raises(ValueError, match="out of range"):
            cmdchannel.call_hold("raids", *bad, allow_static=True)
    with pytest.raises(ValueError, match="no call hold"):
        cmdchannel.call_hold("navy", 5, 900, allow_static=True)


@pytest.mark.parametrize("what", ["raids", "scientists", "project_start"])
def test_1120_1293_the_call_site_and_its_bytes_are_the_executables(what):
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    hold = cmdchannel.load_layouts()["call_holds"][what]
    data = EXE.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    sections = struct.unpack_from("<H", data, pe + 6)[0]
    optional = struct.unpack_from("<H", data, pe + 20)[0]
    stamp = struct.unpack_from("<I", data, pe + 8)[0]
    if stamp != cmdchannel.load_layouts()["image"]["pe_timestamp"]:
        pytest.skip("another game build")

    def at(rva: int, n: int) -> bytes:
        for i in range(sections):
            va, vs, ra, rs = struct.unpack_from("<IIII", data, pe + 24 + optional + i * 40 + 12)
            if va <= rva < va + max(vs, rs):
                return data[ra + rva - va:ra + rva - va + n]
        raise AssertionError(hex(rva))
    site, target = int(hold["site_rva"], 16), int(hold["target_rva"], 16)
    call = at(site, 5)
    assert call[0] == 0xE8 and site + 5 + struct.unpack_from("<i", call, 1)[0] == target
    assert ((site + 1) % 4 == 0) == (what == "raids")     # the others: written with every thread still
    assert at(target, 8) == bytes.fromhex(hold["target_sig"])


def test_1120_an_ack_line_reads_back():
    line = ("LLMB|v5|dll|ack|seq=4|ctor=0x0|posted=1|guard=0|callhold=1|patched=1|skipped=3"
            "|check=wrapper|lax=1|us=0|paused=0|speed=2")
    assert cmdchannel.call_hold_ack(line) == {"held": True, "patched": True, "skipped": 3}
    assert cmdchannel.call_hold_ack("LLMB|v5|dll|ack|seq=4|posted=1") is None


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1120_the_dll_holds_one_country_and_gives_the_call_back(tmp_path):
    """hold_call compiled against a stand-in engine (tests/data/llmb_cmd_callhold.c): the held
    country skipped, another unaffected, a byte mismatch refused with nothing patched, the call
    written back on release, on a lapsed lease and on unload, and the gates."""
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    for name, seconds in (("hold.bin", 900), ("release.bin", 0), ("short.bin", 1)):
        (tmp_path / name).write_bytes(
            cmdchannel.call_hold("raids", 5, seconds, allow_static=True).pack(1))
    for name, what in (("sci.bin", "scientists"), ("start.bin", "project_start")):       # #1293
        (tmp_path / name).write_bytes(cmdchannel.call_hold(what, 5, 900, allow_static=True).pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_callhold.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "acks.log").read_text().splitlines()
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + "\n".join(lines)
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    assert [acks[n].refused for n in (1, 2, 3)] == [
        "the called function's first bytes are not the recipe's (another game build?)",
        "the call site does not call that function (another game build?)",
        "the call site is not a call (another game build?)"]
    held = {n: cmdchannel.call_hold_ack(acks[n].line) for n in (4, 5, 6, 7, 8)}
    assert held[4] == {"held": True, "patched": True, "skipped": 0}
    assert held[5] == {"held": True, "patched": True, "skipped": 2}
    assert held[6] == {"held": False, "patched": False, "skipped": 3}
    assert held[7]["held"] and held[8]["held"]
    assert [acks[n].refused for n in (9, 10, 11)] == [
        "not on the game's main thread", "no game yet", "bad call hold recipe"]
    notes = [x for x in lines if "|note|" in x]
    whys = [n.rsplit("(", 1)[1] for n in notes]
    assert whys[:3] == ["released)", "every hold lapsed)", "unloaded)"]
    # #1293: one note per release, from whichever thread wrote the call back first
    assert len(whys) == 105 and whys[-1] == "unloaded)" and "unloaded)" not in whys[3:-1]
    assert acks[12].posted and acks[13].posted
    assert acks[15].refused == "too many calls are held already"


def test_1120_a_dll_from_before_refuses_the_flag():
    src = (ROOT / "mod" / "command_dll" / "llmb_cmd.c").read_text(encoding="utf-8")
    assert "FLAG_CALL_HOLD = 4096" in src and "#define KNOWN_FLAGS 0x3ffffu" in src
    assert 'llmb_log("llmb_cmd raid ai hold (pid %lu)"' in src


# --- the harness side: renewal, the view's words, the wake, the plan's note -------------------


class _Chan:
    def __init__(self, line="", refused=""):
        self.line, self.refused, self.sent = line, refused, []

    def post_wait(self, recipe, timeout=5.0, **_kw):
        self.sent.append(recipe)
        return cmdchannel.Ack(len(self.sent), posted=not self.refused, refused=self.refused,
                              line=self.line)


HELD_LINE = ("LLMB|v5|dll|ack|seq=1|ctor=0x0|posted=1|guard=0|callhold=1|patched=1|skipped=0"
             "|check=wrapper|lax=1|us=0|paused=0|speed=2")


def _route(chan, unproven=True, clock=None):
    from hoi4_harness import deskcmd

    t = clock or [0.0]
    return deskcmd.RaidRoute("GER", lambda o, r=None: None, lambda: chan, Path("x"),
                             lambda: {"GER": 5}, None, unproven=unproven,
                             clock=lambda: t[0], sleep=lambda s: None), t


def test_1120_the_route_renews_the_hold_once_a_minute_and_marks_the_country_held():
    from hoi4_harness import projects_raids

    projects_raids.HELD.discard("GER")
    chan = _Chan(HELD_LINE)
    r, t = _route(chan)
    assert r.keep_hold().startswith("raid AI held")
    assert "GER" in projects_raids.HELD
    sent = chan.sent[0]
    assert sent.flags == cmdchannel.FLAG_CALL_HOLD and sent.args[:2] == (5, r.HOLD_LEASE_S)
    t[0] = 30.0
    assert r.keep_hold() == "" and len(chan.sent) == 1          # not due yet
    t[0] = 61.0
    assert r.keep_hold() == "" and len(chan.sent) == 2          # renewed, still held
    assert r.HOLD_LEASE_S > 2 * r.HOLD_RENEW_S
    assert "is held for your country" in projects_raids.ai_side("GER")
    projects_raids.HELD.discard("GER")


def test_1120_a_refused_or_static_hold_leaves_the_country_unheld():
    from hoi4_harness import projects_raids

    projects_raids.HELD.add("GER")
    r, _t = _route(_Chan(refused="the call site does not call that function (another game build?)"))
    assert "refused" in r.keep_hold() and "GER" not in projects_raids.HELD
    import json

    static = json.loads(json.dumps(cmdchannel.load_layouts()))
    static["call_holds"]["raids"]["status"] = "static"                  # as before #1218
    r, _t = _route(_Chan(HELD_LINE), unproven=False)
    r.layouts = static
    assert "not confirmed" in r.keep_hold() and "GER" not in projects_raids.HELD
    assert "still runs for your country" in projects_raids.ai_side("GER")


def test_1120_the_responder_renews_only_a_held_country():
    from types import SimpleNamespace

    from hoi4_harness import deskcmd, responder

    said, calls = [], []
    me = SimpleNamespace(tag="GER", _log=said.append)
    before = deskcmd.RAID_HOLDS.pop("GER", None)      # another test's cli may have put one
    try:
        assert responder.Responder.raid_hold_tick(me) is None
        deskcmd.RAID_HOLDS["GER"] = lambda: calls.append(1) or "raid AI held (0 daily runs skipped so far)"
        thread = responder.Responder.raid_hold_tick(me)
        thread.join(5)
    finally:
        deskcmd.RAID_HOLDS.pop("GER", None)
        if before is not None:
            deskcmd.RAID_HOLDS["GER"] = before
    assert calls == [1] and said == ["responder GER: raid AI held (0 daily runs skipped so far)"]


def _row(phase, victim="ENG"):
    return {"by": "GER", "victim": victim, "type": "facility_strike", "phase": phase,
            "outcome": "", "detected": False, "target": "naval_facility at province 13070"}


def test_1120_a_prepared_raid_wakes_the_llm_with_when_it_would_expire():
    from hoi4_harness import projects_raids as pr

    pr.HELD.add("GER")
    try:
        got = pr.raid_alerts({"510": _row("PREPARING")}, {"510": _row("PREPARED")}, "GER", "1941.5.13")
    finally:
        pr.HELD.discard("GER")
    assert [a.kind for a in got] == ["raid_ready"]
    assert "launch_raid raid=510" in got[0].text and "does not expire" in got[0].text
    assert "about 1941.7.12" in got[0].text
    again = pr.raid_alerts({"510": _row("PREPARED")}, {"510": _row("PREPARED")}, "GER", "1941.5.20")
    assert again == []
    free = pr.raid_alerts({"510": _row("PREPARING")}, {"510": _row("PREPARED")}, "GER", "1941.12.10")
    assert "may launch it" in free[0].text and "about 1942.2.8" in free[0].text


def test_1120_plan_says_launch_needs_a_war_when_there_is_none():
    from hoi4_harness import raid_plan

    d = {"launchable": "has_war_with = FROM"}
    w = raid_plan.World("GER", enemies={"ENG"})
    assert "needs a war with SOV" in raid_plan.launch_note(d, "SOV", w)
    assert raid_plan.launch_note(d, "ENG", w) == ""
    assert raid_plan.launch_note({"launchable": ""}, "SOV", w) == ""
