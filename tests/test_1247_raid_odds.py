"""#1247: a raid's odds, read with the game's own functions (no command), combined as the game's
outcome roll combines them, and shown as the game's figures. Nothing here touches a game."""

from __future__ import annotations

import copy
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
LINE = ("LLMB|v5|dll|ack|seq=1|ctor=0x0|posted=0|guard=0|odds=1|raid=491|phase=3|level=2"
        "|factors=62001|risk=25000|disaster=5001|critical=10002|check=wrapper|lax=1|us=0"
        "|paused=1|speed=2")


def test_1247_the_query_is_confirmed_read_only_and_names_the_games_functions():
    q = cmdchannel.load_layouts()["queries"]["raid_odds"]
    # #1469: confirmed from EDIT-B4, whose 21 odds answers matched the raids' phases
    assert q["status"] == "confirmed" and q["scale"] == 100000 and "EDIT-B4" in q["evidence"]
    static = copy.deepcopy(cmdchannel.load_layouts())
    static["queries"]["raid_odds"]["status"] = "static"
    with pytest.raises(ValueError, match="static, not confirmed"):
        cmdchannel.raid_odds(491, layouts=static)
    r = cmdchannel.raid_odds(491, allow_static=True)
    assert r.flags == cmdchannel.FLAG_ODDS and r.wire == 4 and r.ctor_rva == 0
    assert r.args == (491, 84, 0x580E30 | 0x228E830 << 32, 0x162E670 | 0x162E1C0 << 32,
                      0x162CE70 | 0x1631100 << 32, 0x98 | 0x9A8 << 16 | 0x40 << 32 | 0x38 << 48)
    assert len(r.blob) == 48
    for bad in (0, -1, 1 << 32):
        with pytest.raises(ValueError, match="not an id"):
            cmdchannel.raid_odds(bad, allow_static=True)


def test_1247_the_functions_and_their_bytes_are_the_executables():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    q = cmdchannel.load_layouts()["queries"]["raid_odds"]
    data = EXE.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if struct.unpack_from("<I", data, pe + 8)[0] != cmdchannel.load_layouts()["image"]["pe_timestamp"]:
        pytest.skip("another game build")
    sections = struct.unpack_from("<H", data, pe + 6)[0]
    optional = struct.unpack_from("<H", data, pe + 20)[0]

    def at(rva: int, n: int) -> bytes:
        for i in range(sections):
            va, vs, ra, rs = struct.unpack_from("<IIII", data, pe + 24 + optional + i * 40 + 12)
            if va <= rva < va + max(vs, rs):
                return data[ra + rva - va:ra + rva - va + n]
        raise AssertionError(hex(rva))
    for name in ("israid", "resolve", "success", "disaster", "critical", "risk"):
        assert at(int(q[f"{name}_rva"], 16), 8) == bytes.fromhex(q[f"{name}_sig"]), name
    # the outcome roll 0x1076220 calls the risk modifier, the factors and the disaster share in
    # that order, each on the raid type + 0x9a8 (the shape the DLL relies on)
    roll = at(0x1076220, 0xC0)
    for callee in (0x1631100, 0x162E670, 0x162E1C0, 0x162CE70):
        assert any(roll[i] == 0xE8 and 0x1076220 + i + 5 + struct.unpack_from("<i", roll, i + 1)[0]
                   == callee for i in range(len(roll) - 5)), hex(callee)
    assert bytes.fromhex("b8a0860100") in roll                   # mov eax, 100000: 1.0


def test_1247_an_answer_becomes_the_four_outcomes_as_the_roll_combines_them():
    got = cmdchannel.raid_odds_ack(LINE)
    assert (got["raid"], got["phase"], got["risk_level"]) == (491, 3, 2)
    # S = clamp(0.62001 + 0.25, 0, 1 - 0.05001) = 0.87002; critical = S * 0.10002
    s = 87002
    crit = s * 10002 // 100000
    assert got["chances"] == {"critical_success": round(crit / 1e5, 4),
                              "success": round((s - crit) / 1e5, 4), "failure": 0.05,
                              "limited_success": round((100000 - s - 5001) / 1e5, 4)}
    assert got["success_or_better"] == 0.87
    assert abs(sum(got["chances"].values()) - 1) < 1e-3
    assert cmdchannel.raid_odds_ack(LINE.replace("odds=1", "odds=0")) is None
    assert cmdchannel.raid_odds_ack("LLMB|v5|dll|ack|seq=1|posted=1") is None


def test_1247_success_is_capped_by_the_disaster_share_and_floored_at_zero():
    hi = cmdchannel.raid_odds_ack(LINE.replace("factors=62001", "factors=99000"))
    assert hi["success_or_better"] == 0.95 and hi["chances"]["limited_success"] == 0
    lo = cmdchannel.raid_odds_ack(LINE.replace("factors=62001", "factors=-90000"))
    assert lo["success_or_better"] == 0 and lo["chances"]["critical_success"] == 0


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1247_the_dll_reads_the_games_figures_and_refuses_what_it_cannot_check(tmp_path):
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    (tmp_path / "odds.bin").write_bytes(cmdchannel.raid_odds(491, allow_static=True).pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_odds.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "acks.log").read_text().splitlines()
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + "\n".join(lines)
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    got = cmdchannel.raid_odds_ack(acks[1].line)
    assert not acks[1].posted and got["raw"] == {"factors": 62000, "risk": 25000,
                                                 "disaster": 5001, "critical": 10002}
    assert (got["raid"], got["phase"], got["risk_level"]) == (491, 3, 2)
    assert [acks[n].refused for n in range(2, 8)] == [
        "an odds function's first bytes are not the recipe's (another game build?)",
        "raid 492 is not a raid in this game", "not on the game's main thread", "no game yet",
        "bad odds recipe", "an odds function is not in the game's code"]


def test_1247_a_dll_from_before_refuses_the_flag():
    src = (ROOT / "mod" / "command_dll" / "llmb_cmd.c").read_text(encoding="utf-8")
    assert "FLAG_ODDS = 8192" in src and "#define KNOWN_FLAGS 0x3ffffu" in src


# --- the harness side: the route's read, the view, the launch answer ------------------------


class _Chan:
    def __init__(self, line="", refused=""):
        self.line, self.refused, self.sent = line, refused, []

    def post_wait(self, recipe, timeout=5.0, **_kw):
        self.sent.append(recipe)
        return cmdchannel.Ack(len(self.sent), posted=False, refused=self.refused, line=self.line)


def _route(chan, unproven=True):
    from hoi4_harness import deskcmd

    return deskcmd.RaidRoute("GER", lambda o, r=None: None, lambda: chan, Path("x"),
                             lambda: {"GER": 5}, None, unproven=unproven,
                             clock=lambda: 0.0, sleep=lambda s: None)


def test_1247_the_route_reads_the_odds_and_says_why_when_it_cannot():
    chan = _Chan(LINE)
    got = _route(chan).odds(491)
    assert got["success_or_better"] == 0.87 and chan.sent[0].flags == cmdchannel.FLAG_ODDS
    assert _route(_Chan(refused="raid 491 is not a raid in this game")).odds(491) == (
        "not available: raid 491 is not a raid in this game")
    # #1469: confirmed, so a game without unproven=raids reads the odds too; a static layout
    # would still say why it does not
    assert _route(_Chan(LINE), unproven=False).odds(491)["success_or_better"] == 0.87
    static = _route(_Chan(LINE), unproven=False)
    static.layouts = copy.deepcopy(cmdchannel.load_layouts())
    static.layouts["queries"]["raid_odds"]["status"] = "static"
    assert "static, not confirmed" in static.odds(491)
    from hoi4_harness import deskcmd
    r = deskcmd.RaidRoute("GER", lambda o, r=None: None, lambda: None, Path("x"),
                          lambda: {"GER": 5}, None, unproven=True)
    assert r.odds(491) == "not available: the command DLL is not in the game"


SAVE = """date="1941.7.20.12"
raids={
	countries={
		{
			tag="GER"
			raid_instance={
				{
					id={ id=491 type=84 }
					prep_time=2160
					phase="PREPARED"
					type="facility_strike"
					target={ building={ template=naval_facility location=13070 } }
				}
				{
					id={ id=487 type=84 }
					phase="ENDED"
					outcome="CANCELED"
					type="facility_strike"
					target={ building={ template=land_facility location=9534 } }
					victim_country="FRA"
				}
			}
		}
	}
}
"""


def test_1247_the_raids_view_shows_the_games_odds_or_says_they_are_not_available():
    from hoi4_harness import projects_raids
    from hoi4_harness import savescan as S

    asked = []
    projects_raids.ODDS.pop("GER", None)
    try:
        view = projects_raids.raids(S.SaveScan(SAVE), None, "GER", None)
        live = next(r for r in view["your_raids"] if r["id"] == 491)
        assert live["odds"] == projects_raids.ODDS_NONE and "never estimated" in live["odds"]
        ended = next(r for r in view["your_raids"] if r["id"] == 487)
        assert "odds" not in ended
        projects_raids.ODDS["GER"] = lambda rid: (asked.append(rid),
                                                  cmdchannel.raid_odds_ack(LINE))[1]
        view = projects_raids.raids(S.SaveScan(SAVE), None, "GER", None)
        live = next(r for r in view["your_raids"] if r["id"] == 491)
        assert asked == [491]
        assert live["odds"]["success_or_better"] == 0.87
        assert "the game's own figures" in live["odds"]["source"]
        assert "not yet compared with the raids screen" in live["odds"]["source"]
        projects_raids.ODDS["GER"] = lambda rid: "not available: no game yet"
        view = projects_raids.raids(S.SaveScan(SAVE), None, "GER", None)
        assert next(r for r in view["your_raids"] if r["id"] == 491)["odds"] == (
            "not available: no game yet")
    finally:
        projects_raids.ODDS.pop("GER", None)


def test_1247_a_launch_answer_names_the_odds_it_was_given_at():
    from hoi4_harness import deskcmd

    text = deskcmd.odds_text(cmdchannel.raid_odds_ack(LINE))
    assert text.startswith("launched at the game's own odds read just before")
    assert "success 78%" in text and "failure 5%" in text
    assert deskcmd.odds_text("not available: no game yet") == (
        "its chances were not available: no game yet")
    src = (ROOT / "src/hoi4_harness/deskcmd.py").read_text(encoding="utf-8")
    assert "note = odds_text(self.odds(raid.id))" in src
    assert "the odds never stop a launch" in src
    assert "projects_raids.ODDS[tag.upper()] = route.odds" in (
        ROOT / "src/hoi4_harness/cli.py").read_text(encoding="utf-8")
