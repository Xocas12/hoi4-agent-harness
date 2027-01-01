"""#1477: a request that decides about factions, wars, pacts or access is the LLM's to answer, whoever
sends it: its standing answer is given at once, and it is asked when it gave none. Nothing here touches
a game."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import test_1294_requests as T
from hoi4_harness import cli, cmdchannel, decisions, deskcmd, requestcmd, responder
from hoi4_harness.baked import Delivered, Delivery
from test_502_event_diplomacy_commands import steer

FRA = T.INDEXES["FRA"]
KINDS = ("join_faction", "offer_join_faction", "non_aggression_pact", "call_allies", "military_access",
         "docking_rights", "air_base_access", "offer_military_access")


@pytest.fixture
def game_and_routes(tmp_path, monkeypatch):
    game = T.Game()
    r = T.route(tmp_path, game)                             # SOV's; GER is the person
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    monkeypatch.setattr(r, "_save", lambda _channel: T.ENTRY)
    r.keep_filter()
    desk = deskcmd.DiplomacyRoute("SOV", lambda order, rule=None: Delivered("live", True, text="set"),
                                  lambda: None, dict)
    desk.requests, r.ahead = r, getattr(desk, "answer_to", None)
    r.watch("1942-01-30")                                   # the watch ran when they were sent (#1413)
    return game, r, desk


@pytest.mark.parametrize("kind", KINDS)
def test_1477_one_without_a_standing_answer_waits_for_the_llm(game_and_routes, kind):
    game, r, _desk = game_and_routes
    game.sends(kind, 7, sender=FRA)
    news, = r.watch("1942-02-01")
    assert news.wake and not news.urgent
    assert f"FRA sent you a request on the diplomacy screen: {kind}" in news.text
    assert "country FRA id 7" in news.text and game.answers == [] and 7 in r.waiting


@pytest.mark.parametrize(("kind", "said", "posted"), [
    ("offer_join_faction", "refuse", requestcmd.DECLINE), ("join_faction", "accept", requestcmd.ACCEPT),
    ("call_allies", "accept", requestcmd.ACCEPT), ("non_aggression_pact", "accept", requestcmd.ACCEPT)])
def test_1477_a_standing_answer_is_given_at_once_each_time(game_and_routes, kind, said, posted):
    game, r, desk = game_and_routes
    desk.carry(steer("FRA", "alliance" if kind == "join_faction" else kind, said), "a_rule")
    for ident in (7, 8):
        game.sends(kind, ident, sender=FRA)
        news = r.watch("1942-02-01")                        # the end of the one before comes with it
        assert not any(n.wake for n in news) and "as you said ahead" in " ".join(n.text for n in news)
    assert game.answers == [(2, 4713, 7, posted), (2, 4713, 8, posted)]


def test_1477_an_answer_taken_back_or_of_another_game_is_not_given(game_and_routes):
    game, r, desk = game_and_routes
    desk.seeded = {("FRA", "offer_join_faction"): "accept"}.get        # the loaded save's
    assert desk.answer_to("FRA", "offer_join_faction") == "accept"
    desk(steer("FRA", "offer_join_faction", "stop"))
    game.sends("offer_join_faction", 7, sender=FRA)
    assert r.watch("1942-02-01")[0].wake and game.answers == []
    desk.seeded = None
    desk(steer("FRA", "call_allies", "accept"))
    desk.reset()
    assert desk.answer_to("FRA", "call_allies") is None


def test_1477_the_session_joins_the_answers_to_the_hold(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_command_link", lambda *_a: SimpleNamespace(
        channel=lambda: None, dll=tmp_path / "x.dll"))
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {})
    monkeypatch.setattr(deskcmd, "AI_FILTERS", {})
    args = SimpleNamespace(command_route="diplomacy,diplomacy-unproven", game_dir=str(tmp_path))
    routes = cli._command_routes(args, "SOV", Delivery("SOV", None), None, tmp_path, tmp_path,
                                 lambda _t: None, person="GER")
    assert routes["diplomacy"].requests.ahead == routes["diplomacy"].answer_to


@pytest.mark.parametrize("held", [True, False])
def test_1477_the_question_says_what_becomes_of_one_left_out(held):
    asked = []
    desk = SimpleNamespace(
        tag="SOV", diplo={}, _seed_diplomacy=lambda: None, _diplo_countries=lambda: ["FRA"],
        routes={"diplomacy": SimpleNamespace(
            requests=SimpleNamespace(usable_hold=lambda: held), sendable=(), unsendable={})},
        _put=lambda _kind, _key, prompt, _handle: asked.append(prompt))
    decisions.Desk._ask_diplomacy(desk)
    assert ("waits for you and you are asked when it comes" in asked[0]) is held
    assert ("a request you leave out is judged by the game's AI" in asked[0]) is not held
    if held:
        judged = asked[0].split("but the game's AI judges ")[1].split(")")[0].split(", ")
        assert "request_expeditionary_forces" in judged
        assert not {"alliance", *KINDS[1:]} & set(judged)


def test_1477_the_answers_the_loaded_save_holds_count(tmp_path, monkeypatch):
    import hoi4_harness.responder as responder

    class Desk:
        def __init__(self, *_a, **_kw):
            self.diplo = {("FRA", "call_allies"): "refuse"}

        def start(self, _tail):
            return self

    route = deskcmd.DiplomacyRoute("SOV", lambda order: None, lambda: None, dict)
    monkeypatch.setattr(decisions, "Desk", Desk)
    monkeypatch.setattr(decisions, "LogTail", lambda path: None)
    monkeypatch.setattr(cli, "_command_routes", lambda *_a, **_kw: {"diplomacy": route})
    monkeypatch.setattr(responder, "default_session_factory", lambda *a, **k: lambda *a2, **k2: None)
    monkeypatch.delenv("HOI4_DECIDE", raising=False)
    cli._start_decisions(
        SimpleNamespace(decide="all=llm", live_channel=True, chat_model="m", plan_model="m",
                        command_dll=None, command_route=None), "SOV",
        SimpleNamespace(_write_system=lambda kind: "", _world_text=lambda: ""),
        SimpleNamespace(deliver=lambda o: None), SimpleNamespace(index=None),
        SimpleNamespace(watch=SimpleNamespace(focus_state=lambda: None), lookup=None),
        tmp_path, tmp_path, tmp_path / "game.log", [], None, lambda s: None, user=tmp_path)
    assert route.answer_to("FRA", "call_allies") == "refuse"


def test_1477_the_hold_is_on_within_seconds_of_the_game_being_there(tmp_path, monkeypatch):
    game = T.Game()
    r = T.route(tmp_path, game)
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    monkeypatch.setattr(deskcmd, "AI_FILTERS", {"SOV": r})
    answer, loading = game.post_wait, [True]
    monkeypatch.setattr(game, "post_wait", lambda recipe, timeout=5.0, **kw: (
        cmdchannel.Ack(1, posted=False, refused="no game yet") if loading[0]
        else answer(recipe, timeout, **kw)))
    said = []
    me = SimpleNamespace(tag="SOV", _log=said.append)
    for _ in range(3):                                      # the save loads: asked again, said once
        responder.Responder.ai_filter_tick(me).join(5)
        game.now += 10.0                                    # responder.LEASE_BEAT_S
    assert not r.exact and len(said) == 1 and "left to the game's AI: no game yet" in said[0]
    loading[0] = False
    responder.Responder.ai_filter_tick(me).join(5)
    assert r.exact and "does not answer" in said[1]
