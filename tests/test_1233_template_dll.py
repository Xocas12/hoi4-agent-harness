"""#1233: division templates in a running game, the DLL's side. A design goes over in a message of its
own (recipe v5); the DLL makes the object the designer's save button posts, from a copy, with the
game's own functions, and watches what the game took for it."""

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
CREATE, UPDATE = "CCreateDivisionTemplateCommand", "CUpdateDivisionTemplateCommand"
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
INF = [("regiments", 0, y, "infantry", "infantry") for y in range(3)]
EDIT = dict(country=5, base=(52, 2), was_name="Infanterie-Division", now_name="Infanterie-Division",
            cells=[*INF, ("regiments", 1, 0, None, "artillery_brigade"),
                   ("support", 0, 0, "engineer", "engineer"),
                   ("regimental_support", 0, 0, None, "at_battery")])
NEW = dict(country=5, now_name="Neu",
           cells=[("regiments", 0, y, None, "infantry") for y in range(3)])


def recipe(name, **values):
    return cmdchannel.recipe_for(name, allow_static=True, **values)


def test_1233_the_layouts_match_the_executable_and_the_check_sees_a_change():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    from hoi4_harness import cmdmap
    data = EXE.read_bytes()
    if cmdmap.read_image(data).timestamp != LAY["image"]["pe_timestamp"]:
        pytest.skip("another hoi4.exe build")
    assert cmdmap.check_layouts(data, LAY) == []
    bad = copy.deepcopy(LAY)
    lay = bad["commands"][UPDATE]
    lay.update(vtable_rva="0x2a33c78", data_vtable_rva="0x29d8938", unit_table_rva="0x33ede60")
    lay["functions"]["cost"]["sig"] = "00" * 8
    lay["functions"]["copy"] = lay["functions"]["new"]
    got = cmdmap.check_layouts(data, bad)
    for word in ("vtable_rva 0x2a33c78", "data_vtable_rva", "unit_table_rva", "cost", "call copy"):
        assert any(word in g for g in got), (word, got)


def test_1233_the_layouts_are_not_posted_unless_static_is_allowed():
    for name in (CREATE, UPDATE):
        assert LAY["commands"][name]["status"] == "static"
        with pytest.raises(ValueError, match="static, not confirmed"):
            cmdchannel.recipe_for(name, **NEW)


def test_1233_a_template_message_and_what_it_refuses_to_carry():
    r = recipe(UPDATE, **EDIT)
    assert (r.wire, len(r.pack(1)), r.edit) == (5, cmdchannel.RECIPE5_BYTES, True)
    for change, why in ((dict(base=None), "names the template"), (dict(now_name=""), "has a name"),
                        (dict(now_name="x" * 64), "at most 63"), (dict(cells=[INF[0]] * 2), "twice"),
                        (dict(base=(52, 0)), "not a template's id"), (dict(country=0), "out of range")):
        with pytest.raises(ValueError, match=why):
            recipe(UPDATE, **{**EDIT, **change})
    with pytest.raises(ValueError, match="do not fit"):
        recipe(CREATE, **{**NEW, "cells": [("regiments", 0, 0, None, "in fantry")]}).pack(1)


class Pipe:
    def __init__(self, version, lines=()):
        self.version, self.lines, self.sent = version, list(lines), []

    def recipe_version(self):
        return self.version

    def signatures_matched(self):
        return True

    def send(self, message):
        self.sent.append(message)

    def acks(self):
        out, self.lines = self.lines, []
        return out


def test_1233_an_older_dll_is_never_sent_a_template():
    pipe = Pipe(4)
    channel = cmdchannel.CommandChannel(pipe, Path("x.dll"))
    channel._injected = True
    with pytest.raises(cmdchannel.NotReady, match="needs v5"):
        channel.post(recipe(CREATE, **NEW))
    assert pipe.sent == []
    pipe.version = 5
    channel.post(recipe(CREATE, **NEW))
    assert len(pipe.sent) == 1


def test_1233_the_log_says_v5_and_what_the_game_took(tmp_path):
    log = tmp_path / "llmb_cmd.log"
    log.write_text("")
    read = cmdchannel.DllLog(log, 9)
    log.write_text("llmb_cmd recipe v5 (pid 9)\n"
                   "LLMB|v5|dll|applied|seq=4|taken=10|full=20|asked=10|type=52|id=7\n"
                   "LLMB|v5|dll|unapplied|seq=5|another game\n")
    assert read.recipe_version() == 5
    channel = cmdchannel.CommandChannel(Pipe(5, read.acks()), tmp_path / "x.dll")
    assert channel.applied(4) == cmdchannel.Applied(4, True, 10, 20, 10, (52, 7))
    assert channel.applied(4) is None and channel.applied(5).why == "another game"


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1233_the_dll_builds_a_template_from_a_copy_and_leaves_nothing_behind(tmp_path):
    """build_template, post_template and template_watch against a stand-in engine: an edit, one from
    nothing and a renamed copy are built by the game's own functions with the base untouched, and
    what the game took is reported once the change shows. Every refusal posts nothing and frees
    what it made. Skipped without the toolchain (LLMB_CC or clang)."""
    from test_502_event_diplomacy_commands import _SIGNATURES
    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    msgs = {"edit.bin": recipe(UPDATE, **EDIT), "create.bin": recipe(CREATE, **NEW),
            "copy.bin": recipe(CREATE, country=5, base=(52, 90), was_name="Neu", now_name="Copy", cells=INF),
            "locked.bin": recipe(UPDATE, country=5, base=(52, 3), was_name="Locked", now_name="Mine",
                                 cells=INF[:1])}
    for name, r in msgs.items():
        (tmp_path / name).write_bytes(r.pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_template.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + run.stderr
    lines = (tmp_path / "acks.log").read_text().splitlines()
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    done = {a.seq: a for a in map(cmdchannel.parse_applied, lines) if a is not None}
    assert (acks[1].posted, acks[1].full, acks[1].asked) == (True, 1000000, 500000)
    assert done[1].ok and abs(done[1].taken - 500000) < 10 and done[1].handle == (52, 2)
    assert done[3].ok and done[3].handle == (52, 90)
    assert not done[5].ok and "did not show" in done[5].why and set(done) == {1, 3, 5}
    want = {2: "still on its way", 4: "changed since the save", 6: "locked", 7: "not enough army experience",
            8: "does not fit the game's grid", 9: "no such template", 10: "no such template",
            11: "first bytes", 12: "unit type finds nothing", 13: "given twice", 14: "out of bounds",
            15: "bad template recipe", 16: "bad template recipe", 17: "nothing changes",
            18: "does not keep this design", 19: "main thread", 20: "no such country",
            21: "bad template recipe", 22: "made another command"}
    for seq, why in want.items():
        assert why in acks[seq].refused, (seq, acks[seq])
    assert (acks[23].posted, acks[23].guard) == (False, True)
