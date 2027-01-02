"""#1502: the command DLL's raid sweep: the raids aimed at the asking country that it has
detected, read on the game's thread with the game's own functions, once a game day, and nothing
about any other raid. The harness side wakes the LLM with each new one, once, shared with the
save-based alert."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cmdchannel, deskcmd, projects_raids
from hoi4_harness.alerts import URGENT
from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]


def test_1502_the_sweep_query_names_the_games_functions_and_is_read_only():
    q = cmdchannel.load_layouts()["queries"]["raid_sweep"]
    # confirmed by the rig's W1b: each day's answer matched that day's save (P4, P5)
    assert q["status"] == "confirmed" and q["detected_offset"] == "0x190"
    assert "0x107b8b8" in q["evidence"] and "0x10728a0" in q["evidence"]
    assert "EDITW1B" in q["evidence"]
    assert cmdchannel.raid_sweep(300, 256, 5).flags == cmdchannel.FLAG_ODDS | cmdchannel.FLAG_REACH
    r = cmdchannel.raid_sweep(300, 256, 5, allow_static=True)
    assert r.flags == cmdchannel.FLAG_ODDS | cmdchannel.FLAG_REACH and len(r.args) == 7
    for bad in ((-1, 10, 5), (300, 0, 5), (300, 257, 5), (300, 10, 0)):
        with pytest.raises(ValueError):
            cmdchannel.raid_sweep(*bad, allow_static=True)
    # W1: first 0 is the window from the game (the DLL's own highest raid id seen)
    assert cmdchannel.raid_sweep(0, 256, 5, allow_static=True).args[0] == 256 << 32


LINE = ("LLMB|v5|dll|ack|seq=1|ctor=0x0|posted=0|guard=0|sweep=1|found=2|raids=500:2:"
        "nuclear_missile_strike:9:3900:0:100:0;504:4:nuclear_missile_strike:9:3904:0:104:4"
        "|check=wrapper|lax=1|us=41|paused=0|speed=2")


def test_1502_the_answer_reads_back():
    got = cmdchannel.raid_sweep_ack(LINE)
    assert [(r["raid"], r["phase"], r["by"], r["province"]) for r in got] == [
        (500, "PREPARING", 9, 3900), (504, "IN_PROGRESS", 9, 3904)]
    assert cmdchannel.raid_sweep_ack(LINE.replace("found=2|raids=500", "found=0|raids=|x=500")) == []
    assert cmdchannel.raid_sweep_ack("LLMB|v5|dll|ack|seq=1|odds=1") is None


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1502_the_dll_names_only_detected_raids_on_the_asker(tmp_path):
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    (tmp_path / "sweep.bin").write_bytes(cmdchannel.raid_sweep(500, 6, 5, allow_static=True).pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_sweep.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "acks.log").read_text().splitlines()
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + "\n".join(lines)
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    got = cmdchannel.raid_sweep_ack(acks[1].line)
    # 560 lies past the window, 55 ids after the last raid in it: the sweep goes on to it (W1)
    assert [(r["raid"], r["phase"], r["type"], r["by"], r["province"]) for r in got] == [
        (500, "PREPARING", "nuclear_missile_strike", 9, 3900),
        (504, "IN_PROGRESS", "nuclear_missile_strike", 9, 3904),
        (560, "PREPARING", "nuclear_missile_strike", 9, 3906)]
    # nothing about the others: not the undetected raid on us, not another country's, no count
    assert "501" not in acks[1].line and "502" not in acks[1].line and "found=3" in acks[1].line
    assert "700" not in acks[1].line
    assert [acks[n].refused for n in range(2, 8)] == [
        "a sweep function's first bytes are not the recipe's (another game build?)",
        "not on the game's main thread", "no game yet", "bad sweep window", "bad sweep recipe",
        "a sweep function is not in the game's code"]
    other = cmdchannel.raid_sweep_ack(acks[8].line)
    assert [r["raid"] for r in other] == [502] and "500" not in acks[8].line
    # W1: the window from the game (first 0): past the save's top while raids turn up
    auto = cmdchannel.raid_sweep_ack(acks[9].line)
    assert [r["raid"] for r in auto] == [500, 504, 560] and "700" not in acks[9].line


class _Chan:
    def __init__(self, line):
        self.line, self.sent = line, []

    def post_wait(self, recipe, s):
        self.sent.append(recipe)
        return SimpleNamespace(line=self.line, refused=None, posted=False)


@pytest.fixture
def fresh(monkeypatch):
    projects_raids.forget_raids()
    monkeypatch.setattr(projects_raids, "TOP_RAID_ID", 480)
    yield
    projects_raids.forget_raids()


def _route(chan):
    return deskcmd.RaidRoute("SPR", lambda o, r=None: None, lambda: chan, Path("x"),
                             lambda: {"SPR": 5, "USA": 9}, None, unproven=True)


def test_1502_once_a_game_day_and_once_per_raid(fresh):
    chan = _Chan(LINE)
    r = _route(chan)
    alerts, note = r.warn("1945.07.10.12")
    assert [a.key for a in alerts] == ["SPR:raid_detected:500", "SPR:raid_detected:504"]
    assert all(a.severity == URGENT for a in alerts) and "USA's nuclear_missile_strike raid 500 on "\
        "province 3900 is being prepared" in alerts[0].text and "has been launched" in alerts[1].text
    assert "2 new" in note and "41 us" in note
    # the log names what the game answered, for the live check's day-by-day comparison (W1 P4)
    assert "answer 500:PREPARING,504:IN_PROGRESS" in note
    first = chan.sent[0]
    # W1: the window comes from the game, not from a save (TOP_RAID_ID is not asked)
    assert first.args[0] == 0 | r.WARN_WINDOW << 32 and first.args[1] >> 32 == 5
    # #1569: 504 is under way, so the same day is read again, and nothing new says nothing
    assert r.warn("1945.07.10.18") == ([], "")
    assert len(chan.sent) == 2
    again, note = r.warn("1945.07.11.01")                 # the next day: read, nothing new
    assert again == [] and len(chan.sent) == 3 and "0 new, answer 500:" in note


def test_1502_a_raid_the_save_said_first_is_not_said_again(fresh):
    projects_raids.DETECT_SAID.add(("SPR", "500"))
    alerts, _note = _route(_Chan(LINE)).warn("1945.07.10.12")
    assert [a.key for a in alerts] == ["SPR:raid_detected:504"]


def test_1502_w1_the_read_runs_before_any_save_has_shown_a_raid(fresh, monkeypatch):
    # W1: TOP_RAID_ID stayed 0 (no save pair compared) and the read was skipped without a word
    monkeypatch.setattr(projects_raids, "TOP_RAID_ID", 0)
    chan = _Chan(LINE)
    alerts, note = _route(chan).warn("1945.07.10.12")
    assert len(chan.sent) == 1 and [a.key for a in alerts] == ["SPR:raid_detected:500",
                                                               "SPR:raid_detected:504"]
    assert "incoming raids read for 1945.07.10" in note


EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))


@pytest.mark.skipif(not EXE.is_file(), reason="needs hoi4.exe 1.20.2.1")
def test_1502_the_offsets_are_the_save_writers_and_the_functions_are_the_games():
    from hoi4_harness import cmdmap

    data = EXE.read_bytes()
    img = cmdmap.read_image(data)
    q = cmdchannel.load_layouts()["queries"]["raid_sweep"]

    def at(rva: int, n: int) -> bytes:
        o = img.off(rva)
        return data[o:o + n]

    for name in ("israid", "resolve", "victim", "symbol_name"):
        assert at(int(q[f"{name}_rva"], 16), 8).hex() == q[f"{name}_sig"], name
    # the writer: movzx r8d, byte [rdi+0x190]; test r8b, r8b; je; mov edx, <detected>
    assert at(0x107B8B8, 8) == bytes.fromhex("440fb687900100" "00")
    assert at(0x107B8C5, 5) == bytes.fromhex("ba064b0000")
    # the victim is written from the game's reading of the target at +0xa0 (0x1078461)
    assert at(0x107845A, 7) == bytes.fromhex("488d8fa0000000")
