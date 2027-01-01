"""#1473: the game's AI deploys no wing from the stock of a country whose air the LLM commands.

In EDIT-B3 and EDIT-B4 the game's own air AI deployed every granted airframe before the LLM's
wing_order deploy could (B4: 400 granted, four AI wings of 100 by the first save, the LLM's order
refused with 61 left). The AI filter (#1275) now also lists CDeployAirWingCommand, read by its
country (+0x28): while air is held, the AI's deploys for that country are dropped at its post
(0x2b6be0); the air screen's and ours pass. Nothing here touches a game."""

from __future__ import annotations

import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import airnavy_cmd, cmdchannel
from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
DEPLOY = "CDeployAirWingCommand"


def test_1473_the_layout_lists_the_deploy_class_read_by_its_country():
    k = cmdchannel.load_layouts()["ai_filter"]["classes"][DEPLOY]
    assert (k["vtable_rva"], k["check_rva"], k["units"], k["units_offset"]) == (
        "0x2a1e1c0", "0x11f5a90", "country", "0x28")
    packed = [a for r in cmdchannel.ai_filter_install(allow_static=True) for a in r.args]
    i = packed.index(0x2a1e1c0 | 0x11f5a90 << 32)
    assert packed[i + 1] == 0x28 | 3 << 16


def test_1473_af_own_is_the_countrys_entry_and_no_units_handle():
    assert cmdchannel.af_own(52) == 0xFFFFFFFD | 52 << 32
    assert cmdchannel.af_own(52) != cmdchannel.af_sender(52)
    assert cmdchannel.af_own(52) & 0xFFFFFFFF not in (61, 69)


def test_1473_the_deploy_check_is_the_executables():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    lay = cmdchannel.load_layouts()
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
    k = lay["ai_filter"]["classes"][DEPLOY]
    assert struct.unpack("<Q", at(int(k["vtable_rva"], 16) + 9 * 8, 8))[0] - base == int(k["check_rva"], 16)
    assert at(int(k["check_rva"], 16), 8) == bytes.fromhex(k["check_sig"])
    # the AI's three deploys post through 0x2b6be0 right after building the command
    for build, post in ((0x1143619, 0x114362a), (0x1365269, 0x1365275), (0x1366936, 0x1366947)):
        for site, target in ((build, 0x11d4510), (post, 0x2b6be0)):
            code = at(site, 5)
            assert code[0] == 0xE8 and site + 5 + struct.unpack("<i", code[1:])[0] == target, hex(site)


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1473_the_dll_drops_the_ais_deploy_for_a_held_country_and_passes_the_rest(tmp_path):
    """ai_filter and af_valid compiled against a stand-in engine (tests/data/llmb_cmd_deployhold.c):
    the AI's deploy for country 5 dropped while its list has af_own(5); another country's, one
    with no country, the screen's and ours through; a list without it and a lapsed lease let it go."""
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    install = [r for r in cmdchannel.ai_filter_install(allow_static=True)
               if (0x2a1e1c0 | 0x11f5a90 << 32) in r.args]
    (tmp_path / "install.bin").write_bytes(install[0].pack(1))

    def one(name, recipe):
        (tmp_path / name).write_bytes(recipe.pack(1))
    one("own5.bin", cmdchannel.ai_filter_list(5, [cmdchannel.af_own(5)], 900, 1, allow_static=True)[0])
    one("other.bin", cmdchannel.ai_filter_list(5, [69 | 28 << 32], 900, 2, allow_static=True)[0])
    one("short.bin", cmdchannel.ai_filter_list(5, [cmdchannel.af_own(5)], 1, 3, allow_static=True)[0])
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_deployhold.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "acks.log").read_text().splitlines()
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + "\n".join(lines)
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    assert not acks[1].refused and acks[1].posted
    assert [acks[n].refused for n in (2, 3)] == ["bad ai filter class", "bad ai filter class"]


def _route(filtered, away=""):
    from hoi4_harness import deskcmd

    route = deskcmd.AirNavyRoute("USA", lambda o, r=None: None, lambda: None, Path("x"),
                                 lambda: {"USA": 52}, None, filtered=filtered,
                                 clock=lambda: 0.0, sleep=lambda s: None)
    route.away = away
    return route


def test_1473_with_air_held_the_list_holds_the_countrys_deploys_and_the_llm_is_told():
    route = _route({"air"})
    assert ("deploy", 0) in route.held_units()
    assert cmdchannel.af_own(52) in route.filter_handles()
    words = " ".join(airnavy_cmd.filter_text(route))
    assert "the game's AI deploys none" in words and "wing_order action deploy" in words


def test_1473_navy_only_offline_or_no_filter_leaves_the_ais_deploys_alone():
    for route in (_route({"navy"}), _route({"air"}, away="the LLM is offline"), _route(set())):
        assert ("deploy", 0) not in route.held_units()
        assert all(h & 0xFFFFFFFF != 0xFFFFFFFD for h in route.filter_handles())
