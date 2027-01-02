"""#1625 (U1599A line 1, TFHOLD3 A4): the DLL did not say which AI naval command the filter passed or
dropped, or what it named, so a held task force changed with the filter armed and no record said
how. Each AI command of a logged class now gives one line in llmb_cmd.log: its class, the verdict,
its units as the AI gave them (read before a cut), and +0x28; at most a set number a minute."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cmdchannel, deskcmd
from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]
TF = 61


def _h(kind, ident):
    return kind | ident << 32


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1625_the_dll_logs_each_ai_command_of_a_logged_class_once_and_within_its_cap(tmp_path):
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    (tmp_path / "install0.bin").write_bytes(cmdchannel.ai_filter_install(allow_static=True)[0].pack(1))
    (tmp_path / "list.bin").write_bytes(
        cmdchannel.ai_filter_list(5, [_h(TF, 585)], 900, 1, allow_static=True)[0].pack(1))
    names = list(cmdchannel.load_layouts()["ai_filter"]["classes"])
    (tmp_path / "log.bin").write_bytes(
        cmdchannel.ai_filter_log(3, classes=names[:2], allow_static=True)[0].pack(1))
    (tmp_path / "log0.bin").write_bytes(
        cmdchannel.ai_filter_log(0, classes=names[:1], allow_static=True)[0].pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_aicmdlog.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "out.log")],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "out.log").read_text().splitlines()
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + "\n".join(lines)
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    assert acks[3].refused == "a class to log is not installed"
    assert not acks[4].refused and not acks[5].refused
    got = [cmdchannel.ai_command_line(x) for x in lines if "|aicmd|" in x]
    cmds = [g for g in got if "verdict" in g]
    assert [(g["verdict"], g["n"], g["units"]) for g in cmds] == [
        ("cut", 2, [(TF, 590), (TF, 585)]),        # as the AI gave it, before the cut
        ("passed", 1, [(TF, 600)]),
        ("dropped", 1, [(TF, 585)]),
        ("passed", 1, [(TF, 600)]), ("passed", 1, [(TF, 600)]), ("passed", 1, [(TF, 600)]),
    ], got
    assert cmds[2]["at28"] == (TF, 585)
    assert {"left_out": 2, "lost": 0, "cap": 3} in got


def test_1625_a_parsed_line_names_the_class_by_its_vtable():
    vt = cmdchannel.load_layouts()["ai_filter"]["classes"]["CCreateFleetCommand"]["vtable_rva"]
    got = cmdchannel.ai_command_line(
        f"LLMB|v5|dll|aicmd|vt={vt}|verdict=passed|n=7|units=61:185,61:1896,61:2591,61:1,61:2,"
        "61:3,...|at28=61:9368|ms=12")
    assert got["class"] == "CCreateFleetCommand" and got["n"] == 7 and got["at28"] == (61, 9368)
    assert got["units"][:3] == [(61, 185), (61, 1896), (61, 2591)] and len(got["units"]) == 6
    assert cmdchannel.ai_command_line("LLMB|v5|dll|ack|seq=1|posted=1") is None


def test_1625_the_route_asks_for_the_naval_log_once_after_the_install_and_lives_without_it():
    recipes = cmdchannel.ai_filter_log(allow_static=True)
    f = cmdchannel.load_layouts()["ai_filter"]["classes"]
    naval = {int(k["vtable_rva"], 16) for n, k in f.items()
             if not n.startswith(("CStratAir", "CDeleteAirWing", "CDeployAirWing"))}
    asked = {a for r in recipes for a in r.args[2:]}
    assert asked == naval and all(r.args[:2] == (cmdchannel.AF_LOG, cmdchannel.AF_LOG_CAP)
                                  for r in recipes)

    class Chan:
        def __init__(self):
            self.sent = []

        def post_wait(self, recipe, s):
            self.sent.append(recipe)
            refused = "bad ai filter recipe" if recipe.args[0] == cmdchannel.AF_LOG else ""
            return SimpleNamespace(refused=refused, posted=not refused,
                                   line="LLMB|v5|dll|ack|seq=1|posted=1|filter=2|armed=1|held=1")

    ch = Chan()
    r = deskcmd.AirNavyRoute("GER", lambda o, rule=None: None, lambda: ch, Path("x"),
                             lambda: {"GER": 5}, None, unproven=("air", "navy"),
                             filtered=("air", "navy"))
    r.held_units = lambda: [("task_force", 585)]
    said = r.keep_filter()
    assert "the DLL does not log the AI's naval commands: bad ai filter recipe" in said
    assert "the game's AI may not order: task force 585" in said
    ops = [x.args[0] & 0xFF for x in ch.sent]
    assert ops.count(cmdchannel.AF_LOG) == 1 and ops[-1] == cmdchannel.AF_LIST
    r._filter_at = -1e9                              # noqa: SLF001 - the lease is due again
    r.keep_filter()
    assert [x.args[0] & 0xFF for x in ch.sent].count(cmdchannel.AF_LOG) == 1   # not again
