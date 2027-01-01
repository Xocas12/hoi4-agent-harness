"""#1302: when the game's own check refuses a command we post, the ack carries the game's reason
and the LLM's refusal shows it. The DLL passes the validity slot a string made and freed the way
the game's command runner does (0x22d0f1a in 1.20.2.1), on its own session posts only."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, cmdmap
from llmb_cc import require_cc
from test_542_validity_wrapper import _SIGNATURES, _WRAPPER

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
_REASON = ("void t_delete(void *, unsigned long long);\n#define LLMB_HAVE_REASON 1\n"
           "#define LLMB_OPERATOR_DELETE_RVA ((uintptr_t)&t_delete)\n"
           "static const unsigned char LLMB_OPERATOR_DELETE_SIG[] = {0};\n")


def _host(cc: str, folder: Path, signatures: str, expected: int):
    folder.mkdir()
    (folder / "signatures.h").write_text(signatures, encoding="utf-8")
    exe = folder / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(folder),
         f"-DHAVE_REASON_EXPECTED={expected}",
         str(ROOT / "tests" / "data" / "llmb_cmd_reason.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(folder / "acks.log")], capture_output=True, text=True,
                         timeout=60)
    acks = [cmdchannel.parse_ack(line) for line in
            (folder / "acks.log").read_text(encoding="latin-1").splitlines()]
    return run, [a for a in acks if a is not None]


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1302_the_ack_carries_the_game_s_reason_and_the_string_is_freed_as_the_game_frees_it(
        tmp_path):
    run, acks = _host(require_cc(), tmp_path / "r", _SIGNATURES + _WRAPPER + _REASON, 1)
    assert run.returncode == 0 and run.stdout.startswith("ok 5 allocs 5"), run.stdout + run.stderr
    got = {a.seq: (a.posted, a.guard, a.reason) for a in acks}
    assert got[1] == (False, True, "#~ too far")
    assert got[2] == (False, True, "#~ none of the navies were able to move to the target")
    assert got[3] == (False, True, "")                               # the game gave none
    assert got[4][2].startswith("#~ long:xxx") and len(got[4][2]) == 240   # bounded
    assert got[5][2] == "#~ bad split line end"           # colour codes, pipe, CR LF and tab
    assert got[6] == (True, False, "")                    # posted: no reason in the ack
    # a control byte marks a colour code: dropped with its letter; a newline is still a space
    assert got[7][2] == "#~ -1 Argentinean opinion of Colombia next"


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1302_without_the_operator_delete_no_string_is_passed(tmp_path):
    """An image where the delete is not found: the slot gets no string, as before, and the ack's
    reason is empty."""
    run, acks = _host(require_cc(), tmp_path / "n", _SIGNATURES + _WRAPPER, 0)
    assert run.returncode == 0 and run.stdout.startswith("ok 5 allocs 0"), run.stdout + run.stderr
    assert [a.reason for a in acks] == [""] * 7
    assert [a.guard for a in acks] == [True] * 5 + [False, True]


def test_1302_old_and_new_acks_parse_both_ways():
    old = "LLMB|v5|dll|ack|seq=7|ctor=0x1|posted=0|guard=1|check=wrapper|lax=1|us=5|paused=1|speed=2"
    new = old + "|reason=#~ invalid target province"
    assert cmdchannel.parse_ack(old).reason == ""
    a = cmdchannel.parse_ack(new)
    assert a.guard and a.reason == "#~ invalid target province" and a.speed == 2
    # an older harness's reading: the fields it knows, the same as before
    keep = ("seq", "posted", "guard", "check", "lax", "paused", "speed")
    assert all(getattr(a, k) == getattr(cmdchannel.parse_ack(old), k) for k in keep)
    assert cmdchannel.said(a) == " (the game says: invalid target province)"
    assert cmdchannel.said(cmdchannel.parse_ack(old)) == ""


def test_1302_the_llm_reads_the_reason_in_a_refusal():
    from hoi4_harness import deskcmd

    ack = cmdchannel.parse_ack("LLMB|v5|dll|ack|seq=1|ctor=0x1|posted=0|guard=1|check=wrapper"
                               "|reason=#~ SCIENTIST_LACKING_SKILL")
    route = object.__new__(deskcmd.RequestRoute)
    route._post = lambda channel, name, **values: ack
    with pytest.raises(deskcmd.Refused, match=r"the game says: SCIENTIST_LACKING_SKILL"):
        route._carry(None, "x")


@pytest.mark.skipif(not EXE.is_file(), reason="needs the 1.20 hoi4.exe")
def test_1302_the_game_s_string_and_delete_are_found_in_the_executable():
    found = cmdmap.reason_string(EXE.read_bytes())
    assert found is not None
    assert found["site"] == 0x22d0f1a and found["delete_rva"] == 0x25aa738
    assert found["delete_prologue"].startswith("e9")      # the sized delete's thunk
