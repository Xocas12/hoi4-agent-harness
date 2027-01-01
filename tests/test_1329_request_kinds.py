"""#1329: the kinds of request no order answers are held for the LLM whoever sends them, and every
other one stays with the game's AI. Nothing here touches a game."""

from __future__ import annotations

import subprocess
import sys

import pytest

import test_1294_requests as T
from hoi4_harness import alerts, cmdchannel, deskcmd, hooks, pausing, person_requests, requestcmd
from hoi4_harness.responder import Responder
from llmb_cc import require_cc

FRA, GER = T.INDEXES["FRA"], T.INDEXES["GER"]


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_1329_the_dll_holds_a_kind_for_the_lists_own_country_alone(tmp_path):
    from test_502_event_diplomacy_commands import _SIGNATURES

    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    person, kind, one = cmdchannel.af_sender(9), cmdchannel.af_kind(0x3AFA), 77 | 1 << 32

    def entries(generation, seconds, *handles):
        return cmdchannel.ai_filter_list(5, handles, seconds, generation, allow_static=True)[0]

    for name, recipe in (
            ("install.bin", cmdchannel.ai_filter_requests(allow_static=True)),
            ("hold.bin", entries(1, 900, person)), ("letgo.bin", entries(2, 900, person, one)),
            ("short.bin", entries(3, 1, person)), ("kind.bin", entries(4, 900, kind)),
            ("both.bin", entries(5, 900, person, kind)), ("kindgo.bin", entries(6, 900, kind, one))):
        (tmp_path / name).write_bytes(recipe.pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(T.ROOT / "tests" / "data" / "llmb_cmd_requests.c"), "-o", str(exe),
         "-I", str(T.ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log"), "kinds"],
                         capture_output=True, text=True, timeout=60)
    lines = (tmp_path / "acks.log").read_text().splitlines()
    assert run.returncode == 0 and run.stdout.startswith("ok "), run.stdout + "\n".join(lines)
    said = [r for r in map(cmdchannel.parse_request, lines) if r is not None]
    # the other sender's request is reported with its sender, and country 7's never
    assert {(r.sender, r.id) for r in said} == {(9, 1), (8, 2)} and {r.to for r in said} == {5}


@pytest.fixture
def alone(tmp_path, monkeypatch):
    """SOV in a game nobody plays."""
    game = T.Game()
    r = T.route(tmp_path, game, person=None)
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    monkeypatch.setattr(r, "_save", lambda _channel: setattr(game, "saves", game.saves + 1) or T.ENTRY)
    r.keep_filter()
    return game, r


def order(r, country, answer, ident):
    return r({"name": "answer_request", "arguments": {"country": country, "answer": answer, "id": ident}})


def test_1329_only_the_kinds_without_an_order_are_held(alone):
    game, r = alone
    assert r.exact and r._filter_sent == T.KINDS            # no sender: nobody plays
    names = {person_requests.KINDS[k] for k in person_requests.HELD_KINDS}
    assert names == {"offer_docking_rights", "offer_air_base_access", "incoming_lend_lease",
                     *person_requests.OTHERS}
    # what diplomacy_steer answers stays with the game's AI
    assert not names & {"military_access", "docking_rights", "air_base_access", "offer_military_access",
                        "non_aggression_pact", "join_faction", "offer_join_faction", "call_allies",
                        "lend_lease", "request_licensed_production", "ask_for_state_control",
                        "give_state_control", "market_access_rights"}


def test_1329_another_countrys_request_is_told_and_answered_by_its_id(alone):
    game, r = alone
    game.sends("offer_docking_rights", 7, sender=FRA)
    game.sends("incoming_lend_lease", 9, sender=GER)
    news, = r.watch("1942-02-01")                           # said together, and not as urgent
    assert news.wake and not news.urgent
    assert "FRA sent you a request" in news.text and "country FRA id 7" in news.text
    assert "country GER id 9" in news.text
    r._reading.join(10)
    terms = r.watch("1942-02-01")[-1]
    assert "terms: state 207" in terms.text and not terms.urgent and game.saves == 1
    assert "the person" not in news.text
    assert not order(r, "GER", "accept", 7).ok              # not Germany's
    assert order(r, "FRA", "accept", 7).ok and order(r, "GER", "refuse", 9).ok
    assert game.answers == [(2, 4713, 7, requestcmd.ACCEPT), (2, 4713, 9, requestcmd.DECLINE)]
    game.said = [cmdchannel.HeldRequest(2, FRA, 0, 4713, 7, 2), cmdchannel.HeldRequest(2, GER, 0, 4713, 9, 1)]
    assert [n.text.split(" (")[0] for n in r.watch("1942-02-01")] == [
        "FRA's offer_docking_rights", "GER's incoming_lend_lease"]
    assert r.waiting == {}


def test_1329_a_persons_request_of_a_held_kind_gets_one_answer(tmp_path, monkeypatch):
    game = T.Game()
    r = T.route(tmp_path, game)                             # GER is the person
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    r.keep_filter()
    assert r._filter_sent == [cmdchannel.af_sender(GER), *T.KINDS]
    r.watch("1942-01-30")                                   # the watch ran when they were sent (#1413)
    game.sends("offer_docking_rights", 7)
    game.sends("offer_docking_rights", 7)                   # reported again after a renewal
    game.sends("offer_docking_rights", 8, sender=FRA)
    news = r.watch("1942-02-01")
    assert [(n.urgent, "the person" in n.text) for n in news] == [(True, True), (False, False)]
    # an answer given ahead to the person is not one to France
    assert T.order(r, "refuse", request="offer_docking_rights").ok
    r.watch("1942-02-02")
    assert game.answers == [(2, 4713, 7, requestcmd.DECLINE)] and list(r.waiting) == [8]


def test_1329_the_llm_is_told_when_the_games_ai_answered_instead(alone):
    game, r = alone
    r.watch("1942-01-30")                                   # the watch ran when it was sent (#1413)
    game.sends("offer_docking_rights", 7, sender=FRA)
    r.watch("1942-02-01")
    assert r.watch("1942-02-18") == []
    last, = r.watch("1942-02-21")
    assert last.wake and last.urgent and "FRA's offer_docking_rights" in last.text
    assert r.watch("1942-02-25") == []
    gone, = r.watch("1942-02-26")
    assert "FRA's offer_docking_rights waited 25 days for you: the game's AI answers it now" in gone.text
    r.keep_filter()
    assert r._filter_sent == [*T.KINDS, 4713 | 7 << 32]     # let through by its own handle
    # the harness was away and the game's AI answered under it
    game.sends("offer_docking_rights", 8, sender=FRA)
    r.watch("1942-03-01")
    game.sends("offer_docking_rights", 8, sender=FRA, answer=2)
    assert "was accepted by the game" in r.watch("1942-03-01")[0].text


def test_1329_the_last_call_comes_before_the_request_is_let_go(alone):
    """A turn that took the whole window: at speed 5 the days pass between two looks."""
    game, r = alone
    game.sends("offer_docking_rights", 7, sender=FRA)
    r.watch("1942-02-01")
    last, = r.watch("1942-02-26")
    assert last.urgent and "within 3 days" in last.text and 7 in r.waiting
    assert r.watch("1942-02-26") == []                      # the clock stands: it is not let go
    assert order(r, "FRA", "accept", 7).ok
    game.sends("offer_docking_rights", 8, sender=FRA)
    r.watch("1942-03-01")
    assert "the game's AI answers it now" in r.watch("1942-03-29")[0].text     # 28 days: too late


class _Hold:
    paced, mark_fn, scope = True, None, "urgent"

    def __init__(self):
        self.began = []

    def begin(self, why, early=False, urgent=False):
        self.began.append((why, urgent))
        return True


@pytest.mark.parametrize("person", [False, True])
def test_1329_the_last_call_holds_the_clock_only_when_nobody_plays(alone, monkeypatch, person):
    game, r = alone
    mode = pausing.hold_mode("auto", person)
    assert mode == ("off" if person else "urgent")
    hold = None if mode == "off" else _Hold()
    woke = []

    class Bare(Responder):
        def __init__(self):                                 # only what request_tick needs
            self.tag, self._late_news, self.clock_hold = "SOV", [], hold
            self.urgent, self.urgent_hold = None, None
            self._log = lambda _text: None

        day = ""

        def _now_date(self):
            return self.day

        def _log_hour(self):
            return ""

        def fast_wake(self, given):
            woke.extend(given)
            self._hold_early("asked", urgent=self._holds_for(given))

    me = Bare()
    game.sends("offer_docking_rights", 7, sender=FRA)
    for day in ("1942-02-01", "1942-02-20"):
        me.day = day
        me.request_tick().join(10)
    assert [a.severity for a in woke] == [alerts.WAKE, alerts.URGENT]
    assert "Last call" in woke[1].text
    if person:
        assert hold is None
    else:
        assert [urgent for _why, urgent in hold.began] == [False, True]


def test_1329_the_order_takes_another_countrys_id_and_no_answer_ahead(monkeypatch):
    monkeypatch.setattr(person_requests, "ROUTED", {"SOV"})
    monkeypatch.setattr(person_requests, "PERSON", {"SOV": "GER"})
    fn = hooks.ORDERS["answer_request"].fn
    assert fn({"country": "FRA", "id": 7, "answer": "accept"}, "SOV", None)[0].startswith("log = ")
    with pytest.raises(hooks.OrderError, match="diplomacy_steer"):
        fn({"country": "FRA", "request": "offer_docking_rights", "answer": "accept"}, "SOV", None)
