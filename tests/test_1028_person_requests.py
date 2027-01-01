"""#1028, #1042: a person's request is answered as the LLM chose, by the diplomacy screen's own
commands: a yes to access, docking, air bases, a pact or a faction place is the matching proposal
sent from the LLM's side; every other answer is the country's automatic response to that kind,
which the engine reads when the request is executed. Offered at ``diplomacy=command`` and posted
only where the layouts are allowed. The game here is a fake that keeps the settings the posted
recipes make; nothing in this file has run in a game."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cmdchannel, cmdmap, decisions, deskcmd, hooks, live_routes, person_requests
from hoi4_harness import control_profile as CP
from hoi4_harness.baked import Delivery
from test_baked_chat import World

LAY = cmdchannel.load_layouts()
EXE = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV/hoi4.exe")
ACTION, RESPONSE = deskcmd.ACTION, deskcmd.RESPONSE
ACTION_CTOR = int(LAY["commands"][ACTION]["ctor_rva"], 16)
FACTORY = int(LAY["commands"][RESPONSE]["factory_rva"], 16)
OFFERS = {int(v["ctor_rva"], 16): k for k, v in LAY["commands"][ACTION]["actions"].items()}
KINDS = {v: k for k, v in person_requests.RESPONSES.items()}
INDEXES = {"GER": 1, "SOV": 2, "FRA": 3}


class Game:
    """The engine's side: proposals sent, and SOV's automatic responses by request kind."""

    def __init__(self):
        self.sent, self.auto, self.guard, self.refuse = [], {"military_access": True}, False, ""

    def post_wait(self, recipe, timeout=5.0, **_kw):
        if self.refuse:
            return cmdchannel.Ack(1, posted=False, refused=self.refuse)
        if self.guard:
            return cmdchannel.Ack(1, posted=False)
        if recipe.ctor_rva == ACTION_CTOR:
            assert recipe.flags & cmdchannel.FLAG_ACTION
            self.sent.append((OFFERS[recipe.args[0]], recipe.args[2], recipe.args[3]))
        else:
            values = fields(recipe)
            assert values[0x28] == INDEXES["SOV"]
            kind = values[0x2C]
            hit = ([k for k in list(self.auto) if k not in person_requests.NOT_LISTED]
                   if kind == person_requests.ALL else [KINDS[kind]])
            for name in hit:
                if values[0x31]:
                    self.auto[name] = bool(values[0x30])
                else:
                    self.auto.pop(name, None)
        return cmdchannel.Ack(1, posted=True)


def fields(recipe) -> dict[int, int]:
    want = cmdchannel.recipe_for(RESPONSE, allow_static=True, country=1, request=2, accept=1, set=1)
    assert recipe.ctor_rva == want.ctor_rva == FACTORY and recipe.size == want.size == 0x38
    return {off: value for off, _width, value in cmdchannel._FIELD.iter_unpack(recipe.blob)}


def route(tmp_path, game, **kw):
    kw.setdefault("unproven", True)
    return deskcmd.RequestRoute("SOV", lambda: game, lambda: INDEXES, tmp_path, layouts=LAY,
                                clock=lambda: 0.0, **kw)


def ask(r, request, answer, country="GER"):
    return r({"name": "answer_request", "arguments": {"country": country, "request": request,
                                                      "answer": answer}})


# --- the layouts ------------------------------------------------------------------------------


def test_1028_the_layouts_are_confirmed_and_match_the_executable():
    assert LAY["commands"][RESPONSE]["status"] == "confirmed"
    assert set(person_requests.COUNTER.values()) <= set(cmdchannel.actions())
    cmdchannel.recipe_for(RESPONSE, country=1, request=2, accept=1, set=1)     # posts as it is
    if EXE.exists():
        assert cmdmap.check_layouts(EXE.read_bytes(), LAY) == []


# --- the answers ------------------------------------------------------------------------------


@pytest.mark.parametrize("request_, offer", sorted(person_requests.COUNTER.items()))
def test_1028_a_yes_sends_the_matching_proposal_to_that_country_alone(tmp_path, request_, offer):
    game = Game()
    got = ask(route(tmp_path, game), request_, "accept")
    assert got.ok and "once they accept it" in got.text
    assert game.sent == [(offer, INDEXES["SOV"], INDEXES["GER"])] and game.auto == {}


@pytest.mark.parametrize("request_", sorted(set(person_requests.REQUESTS) - set(person_requests.COUNTER)))
def test_1028_a_yes_with_no_proposal_is_the_automatic_response_for_a_while(tmp_path, request_):
    game = Game()
    r = route(tmp_path, game)
    got = ask(r, request_, "accept")
    assert got.ok and "or anyone" in got.text and game.sent == []
    assert game.auto == {request_: True}
    for _ in range(person_requests.ACCEPT_MONTHS - 1):
        assert r.retry() == [] and game.auto == {request_: True}
    assert r.retry() == [f"the automatic yes to {request_} (for GER) has ended"]
    assert game.auto == {} and r.standing == {}


@pytest.mark.parametrize("request_", sorted(person_requests.REQUESTS))
def test_1028_a_no_stands_until_it_is_changed(tmp_path, request_):
    game = Game()
    r = route(tmp_path, game)
    assert ask(r, request_, "refuse").ok and game.auto == {request_: False}
    for _ in range(24):
        r.retry()
    assert game.auto == {request_: False}
    assert ask(r, request_, "stop").ok and game.auto == {}


def test_1028_a_later_yes_takes_the_no_back_first(tmp_path):
    game = Game()
    r = route(tmp_path, game)
    ask(r, "docking_rights", "refuse")
    ask(r, "docking_rights", "accept")
    assert game.auto == {} and game.sent == [("offer_docking_rights", 2, 1)]


def test_1028_what_an_earlier_run_left_in_the_save_is_cleared_once(tmp_path):
    game = Game()
    game.auto = {"military_access": True, "join_faction": False}    # all, and the two all skips
    r = route(tmp_path, game)
    assert r.retry() == [] and game.auto == {}
    ask(r, "call_allies", "refuse")
    # a restart in the same run knows what stands
    again = route(tmp_path, game)
    again.retry()
    assert game.auto == {"call_allies": False} and again.standing["call_allies"]["country"] == "GER"


def test_1028_another_timeline_starts_clean(tmp_path):
    game = Game()
    r = route(tmp_path, game)
    ask(r, "call_allies", "accept")
    desk_route = deskcmd.DiplomacyRoute("SOV", None, lambda: game, lambda: INDEXES)
    desk_route.requests = r
    desk_route.reset()
    game.auto = {"lend_lease": True}                       # what the loaded save held
    assert desk_route.retry() == [] and game.auto == {} and r.standing == {}


def test_1028_the_games_refusal_is_said_and_nothing_is_kept(tmp_path):
    game = Game()
    r = route(tmp_path, game)
    r.retry()
    game.guard = True
    for request_, answer in (("military_access", "accept"), ("call_allies", "refuse")):
        got = ask(r, request_, answer)
        assert not got.ok and "refused by the game's own check" in got.text
    assert r.standing == {} == json.loads((tmp_path / "request_answers.json").read_text())["standing"]


def test_1028_an_answer_lost_on_the_way_is_still_taken_back(tmp_path):
    game = Game()
    now = [0.0]
    r = deskcmd.RequestRoute("SOV", lambda: game, lambda: INDEXES, tmp_path, layouts=LAY,
                             unproven=True, clock=lambda: now[0])
    r.retry()
    real, game.post_wait = game.post_wait, lambda recipe, timeout=5.0: (real(recipe), None)[1]
    got = ask(r, "call_allies", "accept")
    assert not got.ok and "no answer from the command DLL" in got.text
    assert game.auto == {"call_allies": True}
    game.post_wait, now[0] = real, 1000.0
    for _ in range(person_requests.ACCEPT_MONTHS):
        r.retry()
    assert game.auto == {}


def test_1028_static_layouts_post_nothing_without_unproven(tmp_path):
    game = Game()
    r = route(tmp_path, game, unproven=False)
    r.layouts = {**LAY, "commands": {**LAY["commands"], RESPONSE: {
        **LAY["commands"][RESPONSE], "status": "static"}}}      # another build: only read
    got = ask(r, "military_access", "accept")
    assert not got.ok and "switched off in this setup" in got.text and "own reasons" in got.text
    r.retry()
    assert game.sent == [] and game.auto == {"military_access": True}


# --- what the model is offered and told ---------------------------------------------------------


@pytest.fixture
def clean(monkeypatch):
    monkeypatch.setattr(person_requests, "ROUTED", set())
    monkeypatch.setattr(person_requests, "PERSON", {})
    monkeypatch.setattr(live_routes, "_COMMAND", set())


def test_1028_the_order_needs_the_route_and_names_the_person(clean):
    fn = hooks.ORDERS["answer_request"].fn
    args = {"country": "GER", "request": "military_access", "answer": "accept"}
    with pytest.raises(hooks.OrderError, match="promise nothing"):
        fn(args, "SOV", None)
    person_requests.ROUTED.add("SOV")
    person_requests.PERSON["SOV"] = "GER"
    assert fn(args, "SOV", None)[0].startswith('log = "LLMB|v5|click|')
    with pytest.raises(hooks.OrderError, match="diplomacy_steer"):
        fn({**args, "country": "FRA"}, "SOV", None)
    with pytest.raises(hooks.OrderError, match="request is one of"):
        fn({**args, "request": "peace_proposal"}, "SOV", None)
    assert "answer_request" in CP.parse("commander").offered_kinds()
    assert "answer_request" not in CP.parse("standard").offered_kinds()


@pytest.mark.parametrize("word, routed", [("diplomacy-unproven", True), ("diplomacy", True),
                                          ("events", False)])
def test_1028_the_cli_wires_the_route_only_where_it_can_post(tmp_path, monkeypatch, clean, word, routed):
    from hoi4_harness import cli

    link = SimpleNamespace(channel=lambda: None, dll=Path("x.dll"))
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: link)
    delivery = Delivery("SOV", None, enabled=False, queue=False)
    args = SimpleNamespace(command_route=word, game_dir=str(tmp_path))
    got = cli._command_routes(args, "SOV", delivery, None, tmp_path, tmp_path, lambda s: None,
                              person="GER")
    assert ("answer_request" in delivery.command_routes) is routed
    assert (getattr(got["diplomacy"], "requests", None) is not None) is routed
    assert live_routes.is_live("answer_request") is routed
    assert person_requests.PERSON == ({"SOV": "GER"} if routed else {})


def test_1028_the_chat_knows_which_promises_it_can_keep(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=("SOV",))
    can = "A yes or a no you can keep ahead of time, for the person alone: military access"
    cannot = "never promise that a request of theirs will be accepted or refused"
    allowed = w.responder("GER", profile=CP.parse("commander"), command_dll=True)
    for session in (allowed.chat_session, allowed.quick_session, allowed.plan_session):
        assert can in session.system and cannot not in session.system
    for profile, dll in (("commander", False), ("commander", None), ("standard", True)):
        r = w.responder("SOV", profile=CP.parse(profile), command_dll=dll)
        assert cannot in r.chat_session.system and can not in r.chat_session.system, (profile, dll)


def test_1042_no_standing_value_answers_a_person_and_the_desk_says_what_does():
    for requests, said in ((None, "your AI answers it on its own reasons"),
                           (object(), "the answer_request order answers it")):
        desk = decisions.Desk.__new__(decisions.Desk)
        prompts = []
        desk.__dict__.update(tag="SOV", diplo={},
                             routes={"diplomacy": SimpleNamespace(requests=requests, sendable=())},
                             _seed_diplomacy=lambda: None, _diplo_countries=lambda: ["GER"],
                             _put=lambda kind, key, prompt, handle, sink=prompts: sink.append(prompt))
        desk._ask_diplomacy()
        assert f"A human-played country is not covered: {said}" in prompts[0]


def test_1028_the_probe_reads_what_a_save_holds_between_the_two():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "requestprobe", Path(__file__).resolve().parents[1] / "scripts" / "requestprobe.py")
    probe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(probe)
    text = ('HOI4txt\nplayer="GER"\ndate="1936.2.1.1"\ncountries={\n\tSOV={\n\t\tdiplomacy={\n'
            "\t\t\tdiplo_action_acceptance={\n\t\t\t\tmilitary_access=no\n\t\t\t}\n\t\t}\n\t}\n}\n")
    got = probe.show(text, "SOV", "GER")
    assert got["date"] == "1936.2.1.1" and got["waiting"] == [] == got["access"]
    assert "military_access=no" in got["automatic_responses"]
    assert probe.show(text.replace("diplo_action", "x"), "SOV", "GER")["automatic_responses"] is None
