"""#1487: lend-lease they send, licences, state control, garrison manpower and market access wait for the
LLM like the other requests. Nothing here touches a game."""

import pytest

import test_1294_requests as T
from hoi4_harness import decisions, diplo_live, person_requests, requestcmd
from test_502_event_diplomacy_commands import steer
from test_1477_asked_first import game_and_routes  # noqa: F401 - the fixture

FRA = T.INDEXES["FRA"]
#: ``request -> (the engine's id, whether it has terms to show)``
KINDS = {"lend_lease": (0x314A, True), "request_licensed_production": (0x37BF, True),
         "ask_for_state_control": (0x35D5, True), "give_state_control": (0x35D6, True),
         "request_foreign_manpower": (0x4ABF, True), "market_access_rights": (0x3580, False)}


@pytest.mark.parametrize("kind", KINDS)
def test_1487_it_waits_and_the_llm_is_told_with_its_id(game_and_routes, kind):  # noqa: F811
    game, r, _desk = game_and_routes
    ident, terms = KINDS[kind]
    assert ident in person_requests.HELD_KINDS and person_requests.KINDS[ident] == kind
    game.sends(KINDS[kind][0], 7, sender=FRA)
    news, = r.watch("1942-02-01")
    assert news.wake and not news.urgent and "country FRA id 7" in news.text and game.answers == []
    assert ("terms are being read" in news.text) is terms


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("said", "posted"), [("accept", requestcmd.ACCEPT), ("refuse", requestcmd.DECLINE)])
def test_1487_a_standing_answer_is_given_at_once(game_and_routes, kind, said, posted):  # noqa: F811
    game, r, desk = game_and_routes
    desk.carry(steer("FRA", kind, said), "a_rule")
    game.sends(KINDS[kind][0], 7, sender=FRA)
    assert not any(n.wake for n in r.watch("1942-02-01"))
    assert game.answers == [(2, 4713, 7, posted)]


def test_1487_only_what_nobody_is_asked_about_is_left_to_the_game():
    left = [a for a in decisions.ANSWERABLE if a not in person_requests.ASKED_STEER]
    assert left == ["request_expeditionary_forces"]
    assert person_requests.ASKED_STEER <= set(diplo_live.ANSWERABLE)
