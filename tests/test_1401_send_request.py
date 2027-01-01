"""#1401: a directive that leans the game's AI towards asking sent nothing in a live game, so the
LLM's country can send the request itself. The game here is a fake; nothing in this file has run
in a game."""

from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, cmdchannel, deskcmd, hooks, live_routes, person_requests, send_request, tools
from hoi4_harness import control_profile as CP
from hoi4_harness.actions import catalog
from hoi4_harness.baked import Delivery

LAY = cmdchannel.load_layouts()
ACTIONS = LAY["commands"][deskcmd.ACTION]["actions"]
CTORS = {int(v["ctor_rva"], 16): k for k, v in ACTIONS.items()}
INDEXES = {"SWE": 1, "GER": 2, "ITA": 3}


def _save(now="1942.8.2.9", last="", waiting=""):
    """A text save in which SWE last wrote to GER at ``last`` and a request waits with GER."""
    sent = f'\n\t\t\t\t\tlast_send_diplomat="{last}"' if last else ""
    asked = (f"\n\t\tincoming_diplomatic_action={{\n"
             f"\t\t\t0={{\n\t\t\t\tid={{\n\t\t\t\t\tid=7\n\t\t\t\t\ttype=51\n"
             f'\t\t\t\t}}\n\t\t\t\t{waiting}={{\n\t\t\t\t\tactor="SWE"\n\t\t\t\t\trecipient="GER"\n'
             '\t\t\t\t\tdate="1942.8.1.2"\n\t\t\t\t}\n\t\t\t}\n\t\t}') if waiting else ""
    return (f'HOI4txt\nplayer="ITA"\ndate="{now}"\ncountries={{\n\tSWE={{\n\t\tdiplomacy={{\n\t\t\t'
            f"active_relations={{\n\t\t\t\tGER={{\n\t\t\t\t\tcached_sum=1{sent}\n\t\t\t\t}}\n\t\t\t}}"
            f"\n\t\t}}\n\t}}\n\tGER={{\n\t\tpolitics={{\n\t\t}}{asked}\n\t}}\n}}\n")


class Game:
    def __init__(self, guard=False, refuse=""):
        self.sent, self.guard, self.refuse = [], guard, refuse

    def post_wait(self, recipe, timeout=5.0, **_kw):
        if self.refuse:
            return cmdchannel.Ack(1, posted=False, refused=self.refuse)
        if self.guard:
            return cmdchannel.Ack(1, posted=False, guard=True)
        self.sent.append((CTORS[recipe.args[0]], recipe.args[2], recipe.args[3]))
        return cmdchannel.Ack(1, posted=True)


def _route(tmp_path, game, save=None, unproven=True, layouts=LAY):
    r = send_request.SendRoute("SWE", lambda: game, tmp_path / "autosave.hoi4", lambda: INDEXES,
                               unproven=unproven, layouts=layouts)
    r._save = lambda channel: save or _save()
    return r


def _ask(r, request="military_access", country="GER"):
    return r({"name": "send_request", "arguments": {"country": country, "request": request}})


@pytest.mark.parametrize("request_", sorted(send_request.KINDS))
def test_1401_a_request_is_sent_by_the_screens_command(tmp_path, request_):
    game = Game()
    got = _ask(_route(tmp_path, game), request_)
    assert got.ok and "sent; GER decides" in got.text
    assert game.sent == [(request_, INDEXES["SWE"], INDEXES["GER"])]


@pytest.mark.parametrize(("save", "why"), [
    (_save(waiting="military_access"), "still waits for GER's answer"),
    (_save(last="1942.8.2.20"), "within the last day; the next one may go from 1942.8.2.20"),
])
def test_1401_what_the_screen_would_not_send_is_refused_with_the_reason(tmp_path, save, why):
    game = Game()
    got = _ask(_route(tmp_path, game, save))
    assert not got.ok and why in got.text and game.sent == []


def test_1401_an_older_request_or_one_of_another_kind_does_not_stop_it(tmp_path):
    game = Game()
    assert _ask(_route(tmp_path, game, _save(last="1942.8.2.9", waiting="docking_rights"))).ok
    assert len(game.sent) == 1


def test_1401_the_games_own_refusal_is_not_reported_as_sent(tmp_path):
    for game, why in ((Game(guard=True), "refused by the game's own check"),
                      (Game(refuse="stopped"), "not sent (stopped)")):
        got = _ask(_route(tmp_path, game))
        assert not got.ok and why in got.text


def test_1401_bad_arguments_post_nothing(tmp_path):
    game = Game()
    r = _route(tmp_path, game)
    assert not _ask(r, country="SWE").ok and not _ask(r, country="nobody").ok
    assert not _ask(r, "call_allies").ok and game.sent == []


def test_1401_a_kind_is_offered_by_its_own_proof(tmp_path):
    """Unseen kinds stay out without unproven=, whatever the command itself is proven by."""
    lay = copy.deepcopy(LAY)
    lay["commands"][deskcmd.ACTION]["status"] = lay["commands"][deskcmd.SAVE]["status"] = "confirmed"
    actions = lay["commands"][deskcmd.ACTION]["actions"]
    for k in send_request.KINDS:
        actions[k]["status"] = "static"
    game = Game()
    r = _route(tmp_path, game, unproven=False, layouts=lay)
    assert not r.offers("send_request") and not _ask(r).ok and game.sent == []
    actions["military_access"]["status"] = "confirmed"
    assert r.offers("send_request")
    assert set(r.withheld("send_request")["request"]) == set(send_request.KINDS) - {"military_access"}
    assert _ask(r).ok and not _ask(r, "docking_rights").ok
    assert [s[0] for s in game.sent] == ["military_access"]
    # the yes by offer (#1028) falls back to the automatic response while its offer is unproven
    auto = []
    answer = deskcmd.RequestRoute("SWE", lambda: game, lambda: INDEXES, tmp_path, layouts=lay)
    answer._carry = lambda channel, name, **values: auto.append(name)
    answer._answer(game, "accept", "docking_rights", "GER", INDEXES["GER"])
    assert set(auto) == {deskcmd.RESPONSE}


@pytest.mark.parametrize(("word", "routed"), [("diplomacy-unproven", True), ("focus", False)])
def test_1401_the_order_reaches_the_game_only_through_its_route(tmp_path, monkeypatch, word, routed):
    for holder, name, value in ((live_routes, "_COMMAND", set()), (live_routes, "_REPLACED", {}),
                                (send_request, "ROUTED", set()), (person_requests, "ROUTED", set()),
                                (person_requests, "PERSON", {}), (deskcmd, "REQUEST_HOLDS", {})):
        monkeypatch.setattr(holder, name, value)
    link = SimpleNamespace(channel=lambda: None, dll=Path("x.dll"))
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: link)
    delivery = Delivery("SWE", None, enabled=False, queue=False)
    cli._command_routes(SimpleNamespace(command_route=word, game_dir=str(tmp_path)), "SWE", delivery,
                        None, tmp_path, tmp_path, lambda s: None)
    assert ("send_request" in delivery.command_routes) is routed
    assert live_routes.is_live("send_request") is routed
    args = {"country": "GER", "request": "military_access"}
    if routed:
        assert send_request.send_request(args, "SWE", None)[0].startswith('log = "LLMB|')
    else:
        with pytest.raises(hooks.OrderError, match="no such route"):
            send_request.send_request(args, "SWE", None)


def test_1401_the_order_belongs_to_diplomacy_at_command():
    assert "send_request" in tools.kinds()
    assert "send_request" in CP.DOMAINS["diplomacy"].kinds[CP.COMMAND]


def test_1401_the_directive_does_not_promise_a_request():
    text = catalog.BY_NAME["set_ai_directive"].description
    assert "maybe never" in text and "nothing tells you that it did not" in text
