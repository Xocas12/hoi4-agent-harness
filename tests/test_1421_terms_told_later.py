"""#1421: a request with terms is told at once, and its terms when the save with them has come."""

import threading

import pytest

import test_1294_requests as T
from hoi4_harness import deskcmd, requestcmd


@pytest.fixture
def slow(tmp_path, monkeypatch):
    """``(game, route, let the save come)``: GER is the person; a save takes until it is let go."""
    game, go, texts = T.Game(), threading.Event(), [T.ENTRY]
    r = T.route(tmp_path, game)
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})

    def save(_channel):
        game.saves += 1
        assert go.wait(30)
        if not texts:
            raise requestcmd.NotNow("the game did not write the save", later=True)
        return texts[0]
    monkeypatch.setattr(r, "_save", save)
    r.keep_filter()
    r.watch("1942-02-19")

    def come(text=T.ENTRY):
        texts[:] = [text] if text else []
        go.set()
        r._reading.join(10)
        go.clear()
    yield game, r, come
    go.set()
    if r._reading is not None:
        r._reading.join(10)


def test_1421_the_request_is_told_at_once_and_its_terms_when_the_save_comes(slow):
    game, r, come = slow
    game.sends("ask_for_state_control", 9)
    (told,) = r.watch("1942-02-21")
    assert told.wake and told.urgent and "id 9" in told.text and "terms are being read" in told.text
    assert r.watch("1942-02-21") == []
    come()
    (terms,) = r.watch("1942-02-21")
    assert terms.wake and "terms: state 207" in terms.text and "id 9" in terms.text and terms.key != told.key
    assert r.watch("1942-02-21") == [] and game.saves == 1


def test_1421_nothing_else_about_requests_waits_for_the_save(slow):
    game, r, come = slow
    assert T.order(r, "refuse", request="docking_rights").ok
    game.sends("ask_for_state_control", 9)
    r.watch("1942-02-21")
    game.sends("docking_rights", 10)
    game.sends("military_access", 11)
    said = [n.text for n in r.watch("1942-02-21")]
    assert r._reading.is_alive() and game.answers == [(2, 4713, 10, requestcmd.DECLINE)]
    assert any("as you said ahead" in t for t in said) and any("id 11" in t for t in said)
    assert T.order(r, "refuse", id=9).ok                                # the terms are not waited for
    come()
    assert not any("terms:" in n.text for n in r.watch("1942-02-21"))


def test_1421_an_accept_is_held_until_the_terms_are_told(slow):
    game, r, come = slow
    game.sends("ask_for_state_control", 9)
    assert "ask_for_state_control" in T.order(r, "accept", request="ask_for_state_control").text
    r.watch("1942-02-21")
    for args in ({"id": 9}, {"request": "ask_for_state_control"}):
        got = T.order(r, "accept", **args)
        assert not got.ok and "terms of request 9 are still being read" in got.text
    come()
    assert not T.order(r, "accept", id=9).ok and game.answers == []     # read, and not told yet
    assert "terms: state 207" in r.watch("1942-02-21")[0].text and game.answers == []
    assert T.order(r, "accept", id=9).ok and game.answers == [(2, 4713, 9, requestcmd.ACCEPT)]


def test_1421_a_refusal_goes_through_before_the_terms_are_in(slow):
    game, r, _come = slow
    game.sends("ask_for_state_control", 9)
    r.watch("1942-02-21")
    assert T.order(r, "refuse", id=9).ok and r._reading.is_alive()
    assert game.answers == [(2, 4713, 9, requestcmd.DECLINE)]


def test_1421_an_answer_given_ahead_stays_as_it_was(slow):
    """A yes to a kind with terms is a promise to look; a yes or a no to the others is given at once."""
    game, r, come = slow
    assert T.order(r, "accept", request="ask_for_state_control").ok
    assert T.order(r, "accept", request="docking_rights").ok
    game.sends("ask_for_state_control", 9)
    game.sends("docking_rights", 10)
    said = [n.text for n in r.watch("1942-02-21")]
    assert any("You said yes to this ahead" in t for t in said)
    assert game.answers == [(2, 4713, 10, requestcmd.ACCEPT)] and not T.order(r, "accept", id=9).ok
    come()
    r.watch("1942-02-21")
    assert T.order(r, "accept", id=9).ok and r.intents == {}


def test_1421_terms_that_cannot_be_read_are_said_at_the_last_call(slow):
    game, r, come = slow
    game.sends("ask_for_state_control", 9)
    r.watch("1942-02-21")
    come(None)
    assert r.watch("1942-02-25") == [] and not T.order(r, "accept", id=9).ok
    game.now += requestcmd.SAVE_RETRY_S                                 # another save is asked for
    assert r.watch("1942-02-25") == [] and game.saves == 2
    come(None)
    r._checked = ("1942-03-10", game.now)                               # no comparison is due (#1395)
    (last,) = r.watch("1942-03-11")
    assert last.wake and "terms could not be read" in last.text and "Last call" in last.text
    assert T.order(r, "accept", id=9).ok and game.answers == [(2, 4713, 9, requestcmd.ACCEPT)]


def test_1421_one_sent_while_a_save_is_written_gets_the_next_save(slow):
    game, r, come = slow
    game.sends("ask_for_state_control", 9)
    r.watch("1942-02-21")
    game.sends("give_state_control", 12)
    r.watch("1942-02-21")
    come()
    assert [("id 9" in n.text) for n in r.watch("1942-02-21")] == [True] and r._reading.is_alive()
    come(T.ENTRY.replace("id=9", "id=12").replace("ask_for_state_control", "give_state_control"))
    (terms,) = r.watch("1942-02-21")
    assert "id 12" in terms.text and "state 207" in terms.text and game.saves == 2
