"""#1256: whether a raid or a plan is in reach, read with the game's own functions (no command):
the path length, the type's max_distance and the unit's range, without the unlimited_ai_range step
the engine gives AI countries. plan_raid refuses a plan out of reach and posts nothing; the raids
view says in reach or not; no answer is "not checked", never "in reach". Nothing here touches a
game."""

from __future__ import annotations

import copy
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, projects_raids
from hoi4_harness import savescan as S
from llmb_cc import require_cc
from test_1023_raid_orders import Game, index, order, route  # noqa: F401 - index is a fixture

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
NUKE = dict(country=5, raid_type="nuclear_strike", target="province", target_id=9904,
            source="air_base", source_province=11751, air_wing=(69, 864))
OUT = ("LLMB|v5|dll|ack|seq=1|ctor=0x0|posted=0|guard=0|reach=1|plan=21|source=0|verdict=range"
       "|length=150000000|pathok=1|maxset=0|max=0|range=120000000|rangeok=1|check=wrapper|lax=1"
       "|us=0|paused=1|speed=2")
IN = OUT.replace("verdict=range", "verdict=in").replace("range=120000000", "range=200000000")


def test_1256_the_query_is_confirmed_read_only_and_names_the_games_functions():
    q = cmdchannel.load_layouts()["queries"]["raid_reach"]
    # #1469: confirmed from EDIT-B4, whose 24 reach answers were read, none refused
    assert q["status"] == "confirmed" and q["pathfinder_sources"] == ["naval_base", "building"]
    assert "EDIT-B4" in q["evidence"]
    static = copy.deepcopy(cmdchannel.load_layouts())
    static["queries"]["raid_reach"]["status"] = "static"
    with pytest.raises(ValueError, match="static, not confirmed"):
        cmdchannel.raid_reach(491, layouts=static)
    r = cmdchannel.raid_reach(491, allow_static=True)
    assert r.flags == cmdchannel.FLAG_REACH and r.wire == 4 and r.ctor_rva == 0
    assert r.args == (491, 84, 0x580E30 | 0x228E830 << 32, 0x1635450 | 0x150A2D0 << 32, 0xC0B990,
                      0xD8 | 0xA0 << 16 | 0xC8 << 32 | 0x98 << 48,
                      0xBC0 | 0xBB8 << 16 | 0x58 << 32 | 0x8 << 48)
    p = cmdchannel.raid_reach_plan(allow_static=True, **NUKE)
    raid = cmdchannel.recipe_for("CCreateRaidCommand", allow_static=True, **NUKE)
    assert p.flags == cmdchannel.FLAG_REACH | cmdchannel.FLAG_RAID and p.args == raid.args
    assert p.blob[:len(raid.blob)] == raid.blob and len(p.blob) == cmdchannel.REACH_TAIL + 40
    assert struct.unpack_from("<IIIHH", p.blob, cmdchannel.REACH_TAIL) == (
        0x1635450, 0x150A2D0, 0xC0B990, 0xBC0, 0xBB8)
    with pytest.raises(ValueError, match="more than 72"):
        cmdchannel.raid_reach_plan(allow_static=True, **{**NUKE, "raid_type": "x" * 80})


def test_1256_the_functions_and_their_bytes_are_the_executables():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    lay = cmdchannel.load_layouts()
    q = lay["queries"]["raid_reach"]
    data = EXE.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if struct.unpack_from("<I", data, pe + 8)[0] != lay["image"]["pe_timestamp"]:
        pytest.skip("another game build")
    sections = struct.unpack_from("<H", data, pe + 6)[0]
    optional = struct.unpack_from("<H", data, pe + 20)[0]

    def at(rva: int, n: int) -> bytes:
        for i in range(sections):
            va, vs, ra, rs = struct.unpack_from("<IIII", data, pe + 24 + optional + i * 40 + 12)
            if va <= rva < va + max(vs, rs):
                return data[ra + rva - va:ra + rva - va + n]
        raise AssertionError(hex(rva))
    for name in ("israid", "resolve", "path", "range", "country"):
        assert at(int(q[f"{name}_rva"], 16), 8) == bytes.fromhex(q[f"{name}_sig"]), name

    def calls(fn: int, n: int) -> set[int]:
        code = at(fn, n)
        return {fn + i + 5 + struct.unpack_from("<i", code, i + 1)[0]
                for i in range(len(code) - 5) if code[i] == 0xE8}
    # the reach test 0x1635340 calls the path length, then the range check, and reads
    # max_distance at +0xbc0/+0xbb8 and unlimited_ai_range at +0xbc8 (the step left out)
    test = at(0x1635340, 0x98)
    assert {0x1635450, 0x150A6D0, 0x749210} <= calls(0x1635340, 0x98)
    for disp in (0xBC0, 0xBB8, 0xBC8):
        assert struct.pack("<I", disp) in test, hex(disp)
    assert 0x150A2D0 in calls(0x150A6D0, 0x20)
    # the daily update cancels on its answer: the raid's source +0xd8 and target +0xa0
    assert 0x1635340 in calls(0x10795F0, 0x20)
    # the path length: straight distance (0xef2920) for most sources, the pathfinder for two
    assert {0xEF2920, 0xEFDB70, 0xEFDBB0} <= calls(0x1635450, 0x400)
    assert 0xAB5E20 in calls(0xEF2920, 0x30)


def test_1256_an_answer_says_in_reach_or_why_not_with_the_numbers():
    got = cmdchannel.raid_reach_ack(OUT)
    assert got["in_reach"] is False and got["verdict"] == "range"
    assert (got["length"], got["unit_range"], got["max_distance"]) == (1500.0, 1200.0, None)
    assert got["why"] == "the path is longer than the unit's range"
    assert cmdchannel.raid_reach_ack(IN)["in_reach"] is True
    cap = cmdchannel.raid_reach_ack(OUT.replace("verdict=range", "verdict=max_distance")
                                    .replace("maxset=0|max=0", "maxset=1|max=2000000"))
    assert cap["max_distance"] == 20.0 and "max_distance" in cap["why"]
    nopath = cmdchannel.raid_reach_ack(OUT.replace("verdict=range", "verdict=no_path")
                                       .replace("pathok=1", "pathok=0"))
    assert nopath["in_reach"] is False and nopath["length"] is None
    un = cmdchannel.raid_reach_ack("LLMB|v5|dll|ack|seq=1|reach=1|raid=491|source=2"
                                   "|unchecked=pathfinder")
    assert un["in_reach"] is None and un["why"].startswith("not checked")
    assert cmdchannel.raid_reach_ack(OUT.replace("verdict=range", "verdict=maybe")) is None
    assert cmdchannel.raid_reach_ack("LLMB|v5|dll|ack|seq=1|posted=1") is None


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1256_the_dll_reads_reach_and_refuses_what_it_cannot_check(tmp_path):
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    (tmp_path / "raid.bin").write_bytes(cmdchannel.raid_reach(491, allow_static=True).pack(1))
    (tmp_path / "plan.bin").write_bytes(cmdchannel.raid_reach_plan(allow_static=True, **NUKE).pack(1))
    (tmp_path / "naval.bin").write_bytes(cmdchannel.raid_reach_plan(
        allow_static=True, **{**NUKE, "source": "naval_base"}).pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_reach.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "acks.log").read_text().splitlines()
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + "\n".join(lines)
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    got = {n: cmdchannel.raid_reach_ack(acks[n].line) for n in range(1, 9)}
    assert all(not acks[n].posted for n in range(1, 9))
    assert [got[n]["verdict"] for n in range(1, 7)] == [
        "range", "in", "max_distance", "no_path", "in", "range"]
    assert (got[1]["length"], got[1]["unit_range"]) == (1500.0, 1200.0)
    assert got[3]["max_distance"] == 1000.0 and got[1]["raid"] == 491
    assert got[5]["plan_target"] == 9904
    assert got[7]["in_reach"] is None and got[8]["in_reach"] is None
    assert [acks[n].refused for n in range(9, 19)] == [
        "a reach function's first bytes are not the recipe's (another game build?)",
        "a reach function's first bytes are not the recipe's (another game build?)",
        "raid 492 is not a raid in this game", "not on the game's main thread", "no game yet",
        "bad reach recipe", "a reach function is not in the game's code",
        "the target province finds nothing in the game", "the country finds nothing in the game",
        "bad reach recipe"]


def test_1256_the_dll_knows_the_flag():
    src = (ROOT / "mod" / "command_dll" / "llmb_cmd.c").read_text(encoding="utf-8")
    assert "FLAG_REACH = 16384" in src and "#define KNOWN_FLAGS 0x1ffffu" in src
    # the unlimited_ai_range step is not taken: the query reads no +0xbc8
    body = src[src.index("static void raid_reach("):src.index("/* r->size must be")]
    assert "bc8" not in body.lower()


# --- the harness side: plan_raid's refusal, its note, the view -------------------------------


class ReachGame(Game):
    def __init__(self, folder, line):
        super().__init__(folder)
        self.line, self.queries = line, []

    def post_wait(self, recipe, timeout=5.0, **kw):
        if recipe.flags & cmdchannel.FLAG_REACH:
            self.queries.append(recipe)
            if self.line is None:
                return None
            return cmdchannel.Ack(len(self.queries), posted=False, line=self.line,
                                  refused="" if self.line.startswith("LLMB") else self.line)
        return super().post_wait(recipe, timeout, **kw)


def test_1256_a_plan_out_of_reach_is_refused_with_the_numbers_and_nothing_posted(tmp_path, index):  # noqa: F811
    game = ReachGame(tmp_path, OUT)
    got = route(game, index)(order("plan_raid", type="nuclear_strike", target_province=21,
                                   air_wing=30))
    assert not got.ok and game.posted == [] and len(game.queries) == 1
    assert "out of reach: the path is longer than the unit's range" in got.text
    assert "path 1500.0 against the unit's range 1200.0" in got.text
    assert projects_raids.REACH_NOTE not in got.text
    q = game.queries[0]
    assert q.flags == cmdchannel.FLAG_REACH | cmdchannel.FLAG_RAID and q.args[2] == 21


def test_1256_a_plan_in_reach_is_posted_and_says_so(tmp_path, index):  # noqa: F811
    game = ReachGame(tmp_path, IN)
    got = route(game, index)(order("plan_raid", type="nuclear_strike", target_province=21,
                                   air_wing=30))
    assert got.ok and [n for n, _r in game.posted] == ["CCreateRaidCommand"]
    assert "in reach, read from the game: path 1500.0 within 2000.0" in got.text


@pytest.mark.parametrize("line", [None, "not on the game's main thread",
                                  "LLMB|v5|dll|ack|seq=1|reach=1|plan=21|source=2"
                                  "|unchecked=pathfinder"])
def test_1256_no_answer_is_not_checked_never_in_reach(tmp_path, index, line):  # noqa: F811
    game = ReachGame(tmp_path, line)
    got = route(game, index)(order("plan_raid", type="nuclear_strike", target_province=21,
                                   air_wing=30))
    assert got.ok and "in reach, read" not in got.text
    assert projects_raids.REACH_NOTE in got.text


SAVE = """date="1941.7.20.12"
raids={
	countries={
		{
			tag="GER"
			raid_instance={
				{
					id={ id=491 type=84 }
					phase="PREPARED"
					type="facility_strike"
					target={ building={ template=naval_facility location=13070 } }
				}
				{
					id={ id=490 type=84 }
					phase="PREPARING"
					type="facility_strike"
					target={ building={ template=naval_facility location=13071 } }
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


def test_1256_the_raids_view_says_in_reach_or_not_checked():
    answers = {491: cmdchannel.raid_reach_ack(OUT.replace("plan=21", "raid=491")),
               490: "not available: no game yet"}
    projects_raids.REACH.pop("GER", None)
    try:
        view = projects_raids.raids(S.SaveScan(SAVE), None, "GER", None)
        assert view["reach"] == projects_raids.REACH_NOTE
        rows = {r["id"]: r for r in view["your_raids"]}
        assert rows[491]["in_reach"].startswith("not checked") and "in_reach" not in rows[487]
        projects_raids.REACH["GER"] = answers.get
        view = projects_raids.raids(S.SaveScan(SAVE), None, "GER", None)
        assert view["reach"] == projects_raids.REACH_READ
        rows = {r["id"]: r for r in view["your_raids"]}
        assert rows[491]["in_reach"].startswith("no: the path is longer than the unit's range")
        assert "cancels it at its next daily update" in rows[491]["in_reach"]
        assert rows[490]["in_reach"] == "not checked: not available: no game yet"
        projects_raids.REACH["GER"] = lambda rid: cmdchannel.raid_reach_ack(IN)
        view = projects_raids.raids(S.SaveScan(SAVE), None, "GER", None)
        assert {r["id"]: r for r in view["your_raids"]}[491]["in_reach"].startswith("yes: path 1500.0")
    finally:
        projects_raids.REACH.pop("GER", None)
    assert projects_raids.REACH_PER_VIEW == 4
    assert "projects_raids.REACH[tag.upper()] = route.reach" in (
        ROOT / "src/hoi4_harness/cli.py").read_text(encoding="utf-8")
