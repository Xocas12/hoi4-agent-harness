"""#1294: a person's request answered by the popup's own command while the game's AI is held back
for that one request. Nothing here touches a game."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel
from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1294_the_dll_holds_the_answer_to_one_sender_and_says_so(tmp_path):
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    person, one = cmdchannel.af_sender(9), 77 | 1 << 32
    for name, recipe in (
            ("install.bin", cmdchannel.ai_filter_requests(allow_static=True)),
            ("hold.bin", cmdchannel.ai_filter_list(5, [person], 900, 1, allow_static=True)[0]),
            ("letgo.bin", cmdchannel.ai_filter_list(5, [person, one], 900, 2, allow_static=True)[0]),
            ("short.bin", cmdchannel.ai_filter_list(5, [person], 1, 3, allow_static=True)[0])):
        (tmp_path / name).write_bytes(recipe.pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_requests.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "acks.log").read_text().splitlines()
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + "\n".join(lines)
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    assert all("another game build" in acks[n].refused for n in (1, 2)) and acks[3].posted
    said = [r for r in map(cmdchannel.parse_request, lines) if r is not None]
    docking = cmdchannel.HeldRequest(5, 9, 0x3AFA, 77, 1)
    assert {(r.to, r.sender, r.kind, r.type, r.id) for r in said} == {(5, 9, 0x3AFA, 77, 1)}
    assert said[0] == docking
    # waiting (once, however often the AI asks), again after the renewal, accepted; waiting, gone
    assert [r.answer for r in said] == [0, 0, 2, 0, -1]
