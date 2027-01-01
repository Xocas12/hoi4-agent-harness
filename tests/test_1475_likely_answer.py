"""#1475: before it sends a request an LLM country can read whether the other would agree, and why, as the
diplomacy screen shows a person. Nothing here touches a game."""

import copy
import os
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, cmdchannel, hooks, likely_answer, sent_requests
from hoi4_harness.baked import Delivery
from hoi4_harness.diplo_live import DECISIVE
from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
HEAD = "LLMB|v5|dll|ack|seq=1|ctor=0x0|posted=0|guard=0|answer=1|check=wrapper|lax=1|us=0|paused=0|speed=4"
NO = HEAD + "|can=1|human=0|yes=0|total=-32|need=1|n=3|r0=+18 Opinion|r1=-50 Reluctance|r2=+0 Ideology"
INDEXES = {"POR": 5, "GER": 7}


class Channel:
    def __init__(self, line=NO, refused=""):
        self.line, self.refused, self.sent = line, refused, []

    def post_wait(self, recipe, timeout=5.0, **_kw):
        self.sent.append(recipe)
        return cmdchannel.Ack(1, posted=False, refused=self.refused, line=self.line)


def route(channel, unproven=True):
    return likely_answer.AnswerRoute("POR", lambda order, rule=None: None, lambda: channel, lambda: INDEXES,
                                     unproven=unproven)


def look(monkeypatch, channel, ident):
    monkeypatch.setitem(likely_answer.ASK, "POR", route(channel).ask)
    hooks.load()
    return hooks.VIEWS[likely_answer.VIEW].fn(SimpleNamespace(tag="POR"), ident)


def test_1475_the_view_shows_the_answer_with_each_reason_and_its_number(monkeypatch):
    channel = Channel()
    got = look(monkeypatch, channel, "ger:docking_rights")
    assert got["requests"] == {"docking_rights": {
        "likely": "no", "total": -32, "needs": 1, "reasons": ["+18 Opinion", "-50 Reluctance"]}}
    sent, = channel.sent
    assert sent.flags == cmdchannel.FLAG_ACTION | cmdchannel.FLAG_ANSWER and sent.args[2:4] == (5, 7)
    assert set(look(monkeypatch, Channel(), "GER")["requests"]) == set(likely_answer.KINDS)


@pytest.mark.parametrize(("channel", "said"), [
    (Channel(HEAD + "|can=0|reason=already has docking rights"),
     "cannot be sent now: already has docking rights"),
    (Channel(HEAD + "|can=1|human=1"), "a person plays them and decides"),
    (Channel(refused="not on the game's main thread"), "not available: not on the game's main thread")])
def test_1475_what_the_screen_gives_no_guess_for_is_said(monkeypatch, channel, said):
    assert look(monkeypatch, channel, "GER:docking_rights")["requests"]["docking_rights"] == said


def test_1475_a_country_or_request_that_is_none_is_refused(monkeypatch):
    for ident in (None, "POR", "GERMANY", "GER:tribute"):
        channel = Channel()
        assert "error" in look(monkeypatch, channel, ident) and not channel.sent


def test_1475_another_llms_standing_answer_is_not_shown():
    line = (HEAD + f"|can=1|human=0|yes=1|total={DECISIVE - 32}|need=1|n=2|r0=-32 Reluctance"
            f"|r1=+{DECISIVE} has strategic reasons to accept")
    got = route(Channel(line)).ask("GER", "docking_rights")
    assert got["yes"] is False and got["total"] == -32 and got["reasons"] == [(-32, False, "Reluctance")]


def test_1475_the_query_is_on_by_itself_since_it_answered_live():
    asked = route(Channel(), unproven=False)
    assert asked.ask("GER", "docking_rights")["total"] == -32
    asked.layouts = copy.deepcopy(cmdchannel.load_layouts())
    asked.layouts["queries"]["likely_answer"]["status"] = "static"
    assert "static, not confirmed" in asked.ask("GER", "docking_rights")


def test_1475_it_is_said_to_be_the_game_ais_answer_not_an_llm_countrys(monkeypatch):
    """G3REQ: the query gave -229 for docking in ENG, and ENG's LLM accepted it."""
    note = look(monkeypatch, Channel(), "GER:docking_rights")["note"]
    assert "the game's AI would answer" in note and "an LLM plays decides for itself" in note


def test_1475_a_refusal_is_told_with_the_games_reasons(monkeypatch, tmp_path):
    from test_1475_sent_requests import _save

    monkeypatch.setitem(likely_answer.ASK, "POR", route(Channel()).ask)
    saves = tmp_path / "save games"
    saves.mkdir()
    weighs = "; what the game's AI would weigh now (-32, 1 needed): +18 Opinion; -50 Reluctance"
    for last, save in ((weighs, {}),
                       ("one faction now", {"factions": [("GER", "POR")]})):
        sent = sent_requests.SentRequests("POR", saves, tmp_path, clock=lambda: 0.0)
        sent.why = lambda country, request: likely_answer.why_not("POR", country, request)
        sent.tick("1942-09-09")
        sent.note("GER", "docking_rights")
        (saves / "autosave.hoi4").write_text(_save("1942.9.12.2", **save), encoding="utf-8")
        assert sent.tick("1942-09-12")[0].endswith(last)


def test_1475_the_session_gives_the_view_and_the_refusals_the_query(monkeypatch, tmp_path):
    monkeypatch.setattr(likely_answer, "ASK", {})
    monkeypatch.setattr(sent_requests, "SENT", {})
    monkeypatch.setattr(cli, "_command_link", lambda *_a: SimpleNamespace(
        channel=lambda: None, dll=tmp_path / "x.dll"))
    args = SimpleNamespace(command_route="diplomacy", game_dir=str(tmp_path))
    cli._command_routes(args, "GER", Delivery("GER", None), None, tmp_path, tmp_path, lambda _t: None)
    asked = []
    likely_answer.ASK["GER"] = lambda country, request: asked.append((country, request)) or ""
    assert sent_requests.SENT["GER"].why("POR", "docking_rights") == ""
    assert asked == [("POR", "docking_rights")]


def test_1475_the_functions_and_their_bytes_are_the_executables():
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    q, data = cmdchannel.load_layouts()["queries"]["likely_answer"], EXE.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if struct.unpack_from("<I", data, pe + 8)[0] != cmdchannel.load_layouts()["image"]["pe_timestamp"]:
        pytest.skip("another game build")
    sections, optional = struct.unpack_from("<H", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]

    def at(rva: int, n: int) -> bytes:
        for i in range(sections):
            va, vs, ra, rs = struct.unpack_from("<IIII", data, pe + 24 + optional + i * 40 + 12)
            if va <= rva < va + max(vs, rs):
                return data[ra + rva - va:ra + rva - va + n]
        raise AssertionError(hex(rva))
    for name in ("sum", "clear", "is_ai"):
        assert at(int(q[f"{name}_rva"], 16), 8) == bytes.fromhex(q[f"{name}_sig"]), name
    # the send window calls them in this order: empty the list, is it the AI's, the sum, the tooltip
    window, calls = at(0x1D1E16C, 0x1A0), []
    for i in range(len(window) - 5):
        if window[i] == 0xE8:
            calls.append(0x1D1E16C + i + 5 + struct.unpack_from("<i", window, i + 1)[0])
    wanted = [0xB6E140, 0x1F8860, 0x1197D50, 0x11AB740]
    assert [c for c in calls if c in wanted] == wanted


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1475_the_dll_reads_the_reasons_and_posts_nothing(tmp_path):
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    (tmp_path / "answer.bin").write_bytes(
        cmdchannel.likely_answer("docking_rights", 5, 7, allow_static=True).pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_answer.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "acks.log").read_text(encoding="utf-8").splitlines()
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + "\n".join(lines)
    acks = {a.seq: a for a in map(cmdchannel.parse_ack, lines) if a is not None}
    got = cmdchannel.likely_answer_ack(acks[1].line)
    assert not acks[1].posted and (got["yes"], got["total"], got["need"]) == (False, -32, 1)
    assert got["reasons"] == [(18, False, "Opinion"), (-50, False, "Reluctance of SWE posted=1"),
                              (150, True, "Factor")]
    assert len(cmdchannel.likely_answer_ack(acks[2].line)["reasons"]) == 32
    assert cmdchannel.likely_answer_ack(acks[3].line)["human"]
    assert not cmdchannel.likely_answer_ack(acks[4].line)["can"]
    assert [acks[n].refused for n in range(5, 10)] == [
        "an answer function's first bytes are not the recipe's (another game build?)",
        "not on the game's main thread", "no game yet", "bad answer recipe",
        "an answer function is not in the game's code"]
