"""#1294: a person's request answered by the popup's own command while the game's AI is held back
for that one request. Nothing here touches a game."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, deskcmd, hooks, person_requests, requestcmd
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


# --- the route: a fake game that holds, reports and answers ----------------------------------------

LAY = cmdchannel.load_layouts()
INDEXES = {"GER": 1, "SOV": 2, "FRA": 3}
#: the entries that hold a kind from anybody (#1329)
KINDS = [cmdchannel.af_kind(k) for k in person_requests.HELD_KINDS]
FACTORY = {int(LAY["commands"][n]["factory_rva"], 16): n for n in (requestcmd.ANSWER, deskcmd.RESPONSE)}


class Game:
    """The DLL's and the engine's side: the filter list, the requests, the answers posted."""

    def __init__(self):
        self.requests_class = True      # the DLL knows operation 4
        self.lists, self.said, self.answers, self.other, self.saves = [], [], [], [], 0
        self.guard = self.deaf = False
        self.now = 0.0

    def class_tests_on(self):
        return True

    def requests(self, country):
        out, self.said = self.said, []
        return [r for r in out if r.to == country]

    def sends(self, kind, ident, sender=1, answer=0):
        self.said.append(cmdchannel.HeldRequest(2, sender, person_requests.RESPONSES.get(kind, kind),
                                                4713, ident, answer))

    def post_wait(self, recipe, timeout=5.0, **_kw):
        if recipe.flags & cmdchannel.FLAG_AI_FILTER:
            if recipe.args[0] == cmdchannel.AF_REQUESTS and not self.requests_class:
                return cmdchannel.Ack(1, posted=False, refused="malformed")
            if recipe.args[0] == cmdchannel.AF_LIST:
                self.lists.append(recipe)
            return cmdchannel.Ack(1, posted=True)
        name = FACTORY.get(recipe.ctor_rva, "other")
        values = {off: v for off, _w, v in cmdchannel._FIELD.iter_unpack(recipe.blob)}
        if name == requestcmd.ANSWER:
            if self.guard:
                return cmdchannel.Ack(1, posted=False)
            self.answers.append((values[0x28], values[0x2C], values[0x30], values[0x34]))
            if not self.deaf:
                self.said.append(cmdchannel.HeldRequest(2, 1, 0, 4713, values[0x30], values[0x34]))
        else:
            self.other.append(name)
        return cmdchannel.Ack(1, posted=True)


def route(tmp_path, game, **kw):
    r = requestcmd.HeldRequestRoute("SOV", lambda: game, lambda: INDEXES, tmp_path,
                                    person=kw.pop("person", "GER"),
                                    autosave=tmp_path / "autosave.hoi4", layouts=kw.pop("layouts", LAY),
                                    unproven=kw.pop("unproven", True), clock=lambda: game.now, **kw)
    return r


@pytest.fixture
def held(tmp_path, monkeypatch):
    game = Game()
    r = route(tmp_path, game)
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    assert "does not answer GER's requests" in r.keep_filter() and r.exact

    def save(_channel):
        game.saves += 1
        return ENTRY
    monkeypatch.setattr(r, "_save", save)
    return game, r


ENTRY = ("HOI4txt\ncountries={\n\tSOV={\n\t\tinstances_counter=1\n\t\tincoming_diplomatic_action={\n"
         "\t\t\t0={\n\t\t\t\tid={\n\t\t\t\t\tid=9\n\t\t\t\t\ttype=4713\n\t\t\t\t}\n"
         "\t\t\t\task_for_state_control={\n\t\t\t\t\tactor=\"GER\"\n\t\t\t\t\trecipient=\"SOV\"\n"
         "\t\t\t\t\tdate=\"1942.2.21.1\"\n\t\t\t\t\tstate=207\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n")


def order(r, answer, **args):
    return r({"name": "answer_request", "arguments": {"country": "GER", "answer": answer, **args}})


def test_1294_the_llm_is_told_and_its_answer_goes_to_that_request_alone(held):
    game, r = held
    r.watch("1942-01-30")                                   # the watch ran when they were sent (#1413)
    game.sends("docking_rights", 7)
    game.sends("docking_rights", 8, sender=3)               # France's: not the person, not ours
    news = r.watch("1942-02-01")
    assert len(news) == 1 and news[0].wake and "docking_rights (they want to use your ports)" in news[0].text
    assert "id 7" in news[0].text and "before 1942-02-26" in news[0].text and game.saves == 0
    assert r.watch("1942-02-02") == [] and game.answers == []       # told once
    got = order(r, "accept", id=7)
    assert got.ok and "accepted, as the popup's button does" in got.text
    assert game.answers == [(2, 4713, 7, requestcmd.ACCEPT)]
    assert set(game.other) == {deskcmd.RESPONSE}            # the clearing at the start, no proposal
    assert "was accepted by your answer" in r.watch("1942-02-02")[0].text and r.waiting == {}
    assert not order(r, "refuse", id=7).ok and not order(r, "refuse", id=8).ok


def test_1294_a_no_ahead_stands_and_a_yes_ahead_is_used_once(held):
    game, r = held
    assert "to nobody else" in order(r, "refuse", request="docking_rights").text
    assert "once" in order(r, "accept", request="military_access").text
    for ident in (11, 12):
        game.sends("docking_rights", ident)
        game.sends("military_access", ident + 10)
        r.watch("1942-02-01")
    assert game.answers == [(2, 4713, 11, 1), (2, 4713, 21, 2), (2, 4713, 12, 1)]
    r.watch("1942-02-01")
    assert list(r.waiting) == [22] and r.waiting[22].told
    assert "other" not in game.other and "months" not in r.intents["docking_rights"]


def test_1294_a_request_with_contents_is_never_accepted_unseen(held):
    game, r = held
    assert "shown the terms" in order(r, "accept", request="ask_for_state_control").text
    game.sends("ask_for_state_control", 9)
    first = r.watch("1942-02-21")[0]                        # at once, and the terms when read (#1421)
    assert first.wake and "You said yes to this ahead" in first.text and "being read" in first.text
    r._reading.join(10)
    news = r.watch("1942-02-21")
    assert game.answers == [] and game.saves == 1 and news[-1].wake and "terms: state 207." in news[-1].text
    assert order(r, "accept", id=9).ok and game.answers == [(2, 4713, 9, 2)] and r.intents == {}
    game.sends(0x7777, 9)                                   # a kind with no name here: the save has it
    r.waiting.clear()
    r.watch("1942-02-21")
    r._reading.join(10)
    assert "ask_for_state_control" in r.watch("1942-02-21")[-1].text


def test_1294_the_person_is_never_left_without_an_answer(held):
    game, r = held
    r.watch("1942-01-30")                                   # the watch ran when it was sent (#1413)
    game.sends("docking_rights", 7)
    r.watch("1942-02-01")
    assert r.watch("1942-02-18") == []
    last = r.watch("1942-02-19")                            # 18 days: said once more, as urgent
    assert last[0].wake and last[0].urgent and "Last call" in last[0].text and "id 7" in last[0].text
    assert r.watch("1942-02-25") == []
    assert "the game's AI answers it now" in r.watch("1942-02-26")[0].text
    r.keep_filter()                                         # the request's own handle lets it through
    assert r._filter_sent == [cmdchannel.af_sender(1), *KINDS, 4713 | 7 << 32]
    # an answer the game's check refuses, and one that settles nothing
    game.guard = True
    game.sends("military_access", 30)
    r.watch("1942-03-01")
    assert "refused by the game's own check" in order(r, "accept", id=30).text
    game.guard, game.deaf = False, True
    assert order(r, "accept", id=30).ok
    game.now += requestcmd.SETTLE_S + 1
    left = r.watch("1942-03-01")
    assert left[0].wake and "still waits after your answer" in left[0].text
    assert 4713 | 30 << 32 in r.request_handles()


def test_1294_without_the_hold_the_older_way_carries_the_answer(tmp_path, monkeypatch):
    game = Game()
    game.requests_class = False
    r = route(tmp_path, game)
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    assert "left to the game's AI" in r.keep_filter() and not r.exact and game.lists == []
    assert r.keep_filter() == ""                            # and it is not asked at every tick
    assert "or anyone" in order(r, "refuse", request="docking_rights").text
    assert not order(r, "accept", id=7).ok and game.answers == []
    # the hold comes on: the automatic answer is taken back and is the person's alone
    game.requests_class, game.now = True, requestcmd.REFUSED_S + 1
    r.keep_filter()
    r.watch("1942-02-01")
    assert r.exact and r.standing == {} and r.intents == {"docking_rights": {"answer": "refuse"}}
    assert requestcmd.HeldRequestRoute(
        "SOV", lambda: game, lambda: INDEXES, tmp_path, person="GER", autosave=tmp_path / "a",
        layouts=LAY, unproven=True).intents == r.intents                    # and is kept over a restart
    game.now += r.FILTER_LEASE_S + 1
    assert not r.exact                                      # a lease nobody renewed is not a hold
    r.reset()
    assert r.intents == {} and r.waiting == {}


def test_1294_one_list_carries_the_units_and_the_person(held):
    game, r = held

    class Units(deskcmd._Filter):
        tag, layouts, ack_s, _units_held = "SOV", LAY, 1.0, True
        channel, _clock = staticmethod(lambda: game), staticmethod(lambda: game.now)
        _index = staticmethod(INDEXES.get)

        def filter_handles(self):
            return [5]

        def held_units(self):
            return [("fleet", 5)]

    keeper = Units()
    said = keeper.keep_filter()
    assert "may not order: fleet 5" in said and "does not answer GER's requests" in said
    assert keeper._filter_sent == [5, cmdchannel.af_sender(1), *KINDS]
    # a DLL that refuses the request class still holds the fleets
    game.requests_class, other = False, Units()
    other.keep_filter()
    assert other._filter_sent == [5] and not r.exact


def test_1294_nothing_is_held_or_posted_without_the_unproven_switch(tmp_path, monkeypatch):
    """While its layouts are only read from the executable."""
    game, lay = Game(), cmdchannel.load_layouts()
    lay["commands"][requestcmd.ANSWER]["status"] = lay["ai_filter"]["requests"]["status"] = "static"
    r = route(tmp_path, game, unproven=False, layouts=lay)
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    assert not r.usable_hold() and r.keep_filter() == "" and game.lists == []


def test_1294_the_order_takes_an_id_or_a_kind(monkeypatch):
    monkeypatch.setattr(person_requests, "ROUTED", {"SOV"})
    monkeypatch.setattr(person_requests, "PERSON", {"SOV": "GER"})
    fn = hooks.ORDERS["answer_request"].fn
    assert fn({"country": "GER", "id": 7, "answer": "accept"}, "SOV", None)[0].startswith("log = ")
    for bad in ({"country": "GER", "answer": "accept"}, {"country": "GER", "id": "x", "answer": "accept"}):
        with pytest.raises(hooks.OrderError):
            fn(bad, "SOV", None)
