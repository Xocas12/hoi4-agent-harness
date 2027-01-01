"""#1475: an LLM country is told once what became of each request it sent. The saves here are small
ones with the entries a 1942 save holds; nothing in this file has run in a game."""

import os
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, deskcmd, sent_requests
from hoi4_harness.baked import Delivery
from hoi4_harness.responder import Responder
from test_502_event_diplomacy_commands import Game as DeskGame
from test_502_event_diplomacy_commands import diplomacy, steer
from test_1401_send_request import Game, _ask, _route

SENT_ON = "1942-09-09"


def _save(date, *, rel="", last="1942.9.10.4", theirs="", waiting="", factions=()):
    """POR sent GER something on 1942-09-09 at 4: its ``last_send_diplomat`` is a day later."""
    asked = (f'\n\t\tincoming_diplomatic_action={{\n\t\t\t0={{\n\t\t\t\tid={{ id=7 type=51 }}\n'
             f'\t\t\t\t{waiting}={{\n'
             '\t\t\t\t\tactor="POR"\n\t\t\t\t\trecipient="GER"\n\t\t\t\t\tdate="1942.9.9.4"\n\t\t\t\t}\n\t\t\t}\n\t\t}'
             if waiting else "")
    sent = f'\n\t\t\t\t\tlast_send_diplomat="{last}"' if last else ""
    blocks = "".join('faction={\n\ttemplate="axis"\n\tmembers={\n\t\t' + " ".join(f'"{t}"' for t in f)
                     + "\n\t}\n}\n"
                     for f in factions)
    return (f'HOI4txt\nplayer="HAI"\ndate="{date}"\n{blocks}countries={{\n'
            f'\tGER={{\n\t\tdiplomacy={{\n\t\t\t{theirs}'
            f'active_relations={{\n\t\t\t\tPOR={{\n\t\t\t\t\tcached_sum=1\n\t\t\t\t}}\n\t\t\t}}\n\t\t}}{asked}\n\t}}\n'
            f'\tPOR={{\n\t\tdiplomacy={{\n\t\t\tactive_relations={{\n\t\t\t\tGER={{{sent}{rel}\n\t\t\t\t}}\n\t\t\t}}'
            '\n\t\t}\n\t}\n}\n')


def _entry(key, first="POR", second="GER"):
    return f'\n\t\t\t\t\t{key}={{\n\t\t\t\t\t\tfirst="{first}"\n\t\t\t\t\t\tsecond="{second}"\n\t\t\t\t\t}}'


def _one(request="docking_rights"):
    return sent_requests.Sent("GER", request, SENT_ON, 0.0)


@pytest.mark.parametrize(("request_", "save", "said"), [
    ("docking_rights", {"rel": _entry("docking_rights")}, "was accepted"),
    ("docking_rights", {"rel": _entry("offer_docking_rights", "GER", "POR")}, "was accepted"),
    ("offer_docking_rights", {"rel": _entry("docking_rights", "GER", "POR")}, "was accepted"),
    ("docking_rights", {"rel": _entry("docking_rights", "GER", "POR")}, "was refused"),   # theirs, not ours
    ("non_aggression_pact", {"rel": _entry("non_aggression_pact", "GER", "POR")}, "was accepted"),
    ("offer_join_faction", {"factions": [("GER", "POR")]}, "was accepted"),
    ("offer_join_faction", {"factions": [("GER", "ITA"), ("POR", "SPR")]}, "was refused"),
    ("docking_rights", {}, "was refused"),
    ("docking_rights", {"factions": [("GER", "POR")]}, "is void: you are in one faction now"),
    ("docking_rights", {"rel": _entry("war_relation")}, "is void: you are at war"),
    ("docking_rights", {"theirs": "capitulated=yes\n\t\t\t"}, "is void: GER has capitulated"),
    ("docking_rights", {"last": "1942.8.30.2"}, "did not go out"),
])
def test_1475_a_save_says_what_became_of_a_request(request_, save, said):
    got = sent_requests.outcome(_save("1942.9.12.2", **save), "POR", _one(request_))
    assert got and said in got and request_ in got and "GER" in got


def test_1475_nothing_is_said_while_it_waits_or_the_save_is_too_early():
    one = _one()
    assert sent_requests.outcome(_save("1942.9.12.2", waiting="docking_rights"), "POR", one) is None
    assert one.seen
    assert sent_requests.outcome(_save("1942.9.9.20"), "POR", _one()) is None
    # written before the request went out: its mark is the one of an older request
    assert sent_requests.outcome(_save("1942.9.10.2", last="1942.8.30.2"), "POR", _one()) is None


def test_1475_after_thirty_days_the_save_cannot_tell_a_refusal_from_a_lapse():
    got = sent_requests.outcome(_save("1942.10.12.2"), "POR", _one())
    assert "refused, or lapsed" in got


@pytest.fixture
def ledger(tmp_path):
    saves, now = tmp_path / "save games", SimpleNamespace(at=time.time())
    saves.mkdir()
    asked = []

    def write(text):
        now.at += 10
        path = saves / "autosave.hoi4"
        path.write_text(text, encoding="utf-8")
        os.utime(path, (now.at, now.at))

    def make(save=None):
        return sent_requests.SentRequests("POR", saves, tmp_path, clock=lambda: now.at,
                                          save=save or (lambda: asked.append(1) or ""))
    return SimpleNamespace(write=write, make=make, asked=asked, now=now)


def test_1475_each_request_is_told_once_and_a_restart_keeps_it(ledger):
    sent = ledger.make()
    sent.tick(SENT_ON)
    sent.note("GER", "docking_rights")
    ledger.write(_save("1942.9.10.2", waiting="docking_rights"))
    assert sent.tick("1942-09-10") == []
    again = ledger.make()                                       # the harness was started again
    ledger.write(_save("1942.9.12.2", rel=_entry("docking_rights")))
    said = again.tick("1942-09-12")
    assert len(said) == 1 and "was accepted" in said[0]
    ledger.write(_save("1942.9.13.2", rel=_entry("docking_rights")))
    assert again.tick("1942-09-13") == [] and ledger.make().rows == []


def test_1475_a_save_older_than_the_request_says_nothing(ledger):
    sent = ledger.make()
    ledger.write(_save("1942.9.12.2"))
    ledger.now.at += 10
    sent.tick(SENT_ON)
    sent.note("GER", "docking_rights")
    assert sent.tick("1942-09-13") == [] and sent.rows


def test_1475_a_save_is_asked_for_after_a_week_without_one(ledger):
    texts = [_save("1942.9.16.2")]
    sent = ledger.make(lambda: ledger.asked.append(1) or texts[0])
    sent.tick(SENT_ON)
    sent.note("GER", "docking_rights")
    assert sent.tick("1942-09-15") == [] and ledger.asked == []
    assert "was refused" in sent.tick("1942-09-16")[0] and ledger.asked == [1]


def test_1475_one_that_waits_asks_for_no_save_until_its_days_are_over(ledger):
    sent = ledger.make()
    sent.tick(SENT_ON)
    sent.note("GER", "docking_rights")
    ledger.write(_save("1942.9.10.2", waiting="docking_rights"))
    for day in ("1942-09-10", "1942-09-25", "1942-10-09"):
        assert sent.tick(day) == []
    assert ledger.asked == []
    sent.tick("1942-10-11")
    assert ledger.asked == [1]


def test_1475_an_earlier_save_loaded_drops_what_was_sent_after_it(ledger):
    sent = ledger.make()
    sent.tick(SENT_ON)
    sent.note("GER", "docking_rights")
    assert sent.tick("1942-08-01") == [] and sent.rows == []


def test_1475_both_routes_write_down_what_the_game_took(tmp_path):
    noted = []
    ledger = SimpleNamespace(note=lambda country, request: noted.append((country, request)))
    route = _route(tmp_path, Game())
    route.ledger = ledger
    assert "told what became of it" in _ask(route).text
    refused = _route(tmp_path, Game(guard=True))
    refused.ledger = ledger
    _ask(refused)
    desk = diplomacy(DeskGame(tmp_path), unproven=False)
    desk.ledger = ledger
    desk(steer("POL", "non_aggression_pact", "send"))
    desk(steer("POL", "non_aggression_pact", "accept"))
    assert noted == [("GER", "military_access"), ("POL", "non_aggression_pact")]


def test_1475_the_session_follows_the_routes_requests_and_the_llm_hears(tmp_path, monkeypatch):
    monkeypatch.setattr(sent_requests, "SENT", {})
    monkeypatch.setattr(cli, "_command_link", lambda *_a: SimpleNamespace(
        channel=lambda: None, dll=tmp_path / "x.dll"))
    args = SimpleNamespace(command_route="diplomacy", game_dir=str(tmp_path))
    delivery = Delivery("GER", None)
    routes = cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, lambda _t: None)
    followed = sent_requests.SENT["GER"]
    assert routes["diplomacy"].ledger is followed
    assert delivery.command_routes[deskcmd.STEER_ORDER] == routes["diplomacy"].carry

    days = []
    monkeypatch.setattr(followed, "tick", lambda day: days.append(day) or ["your request was refused"])
    r = Responder.__new__(Responder)
    r.tag, r._late_news, r._log = "GER", [], lambda _t: None
    r._now_date = lambda: "1942-09-12"
    r.sent_requests_tick().join(5)
    assert days == ["1942-09-12"] and r._late_news == ["your request was refused"]
