"""#1474: a request a plan rule or a chat turn sends is posted as the diplomacy screen's command,
not only leaned towards. Nothing here touches a game."""

import copy
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, deskcmd
from hoi4_harness.baked import Delivered, Delivery
from hoi4_harness.prodcmd import NotNow
from hoi4_harness.responder import Responder
from test_502_event_diplomacy_commands import GER, LAY, POL, Game, diplomacy, steer

PACT = steer("POL", "non_aggression_pact", "send")


def _delivery(route):
    """A Delivery whose mod route takes everything, with the routes cli gives it."""
    delivery = Delivery("GER", None)
    delivery.command_routes[deskcmd.STEER_ORDER] = route.carry
    return delivery


@pytest.fixture
def sent(tmp_path):
    game, leans = Game(tmp_path), []

    def mod(order, rule=None):
        leans.append((order, rule))
        return Delivered("live", True, text="steered")
    route = diplomacy(game, unproven=False, mod=mod)
    return game, route, _delivery(route), leans


def test_1474_a_rules_send_is_posted_and_the_reply_says_it_was_sent(sent):
    game, _route, delivery, leans = sent
    got = delivery.deliver(PACT, "pact_poland")
    assert [(p[0], p[3], p[4]) for p in game.posted] == [("action", GER, POL)]
    assert got.ok and "sent to POL now" in got.text
    assert leans == [(PACT, "pact_poland")]                 # one lean, and no second round
    delivery.deliver(PACT)                                  # a chat turn's has no rule
    assert len(game.posted) == 2


def test_1474_an_answer_stays_the_mods(sent):
    game, _route, delivery, leans = sent
    said = steer("POL", "non_aggression_pact", "refuse")
    assert delivery.deliver(said, "r").text == "steered"
    assert game.posted == [] and leans == [(said, "r")]


def test_1474_a_repeat_is_not_sent_while_one_waits(sent):
    game, route, delivery, leans = sent
    asked = []
    route.waits = lambda target, action: asked.append((target, action)) or "your request still waits"
    got = delivery.deliver(PACT, "r")
    assert asked == [("POL", "non_aggression_pact")] and game.posted == [] and leans == []
    assert not got.ok and got.guard and "not sent: your request still waits" in got.text

    def unread(_target, _action):
        raise NotNow("no save")
    route.waits = unread                                    # the game's own check still decides
    assert delivery.deliver(PACT, "r").ok and len(game.posted) == 1


def test_1474_what_cannot_be_posted_is_said_to_be_only_a_lean(sent):
    game, route, delivery, _leans = sent
    route.layouts = copy.deepcopy(LAY)
    route.layouts["commands"][deskcmd.ACTION]["actions"]["offer_join_faction"].update(
        status="static", off="not seen live")
    for action in ("improve_relation", "offer_join_faction"):
        got = delivery.deliver(steer("POL", action, "send"), "r")
        assert got.ok and "nothing was sent to POL" in got.text, action
    assert game.posted == []


def test_1474_the_session_hands_rules_to_the_route(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_command_link", lambda *_a: SimpleNamespace(
        channel=lambda: None, dll=tmp_path / "x.dll"))
    delivery = Delivery("GER", None)
    args = SimpleNamespace(command_route="diplomacy", game_dir=str(tmp_path))
    routes = cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, lambda _t: None)
    assert delivery.command_routes[deskcmd.STEER_ORDER] == routes["diplomacy"].carry
    assert routes["diplomacy"].mod == delivery.deliver_mod  # not deliver, which would come back here
    assert routes["diplomacy"].waits is not None


# --- a launch plan's rules -------------------------------------------------------------------------

ASK = {"name": "send_request", "arguments": {"country": "POL", "request": "docking_rights"}}
RULES = [{"id": "pacts", "do": [PACT, ASK, {"name": "set_law", "arguments": {}},
                                steer("POL", "military_access", "refuse")]},
         {"id": "later", "do": [PACT]}]


def _line(tag, rest):
    return f"[16:49:11][1942.09.07.06]: LLMB|v5|plan|tag={tag}|rule={rest}\n"


class _Launched(Responder):
    def __init__(self, deliver, routed=True):               # only what the launch requests need
        self.tag, self.plan, self._late_news = "GER", {"rules": RULES}, []
        self._log = lambda _text: None
        self.delivery = SimpleNamespace(
            deliver=deliver, command_routes={deskcmd.STEER_ORDER: None} if routed else {})


def test_1474_a_launch_rule_that_fires_sends_its_requests():
    given = []

    def deliver(order, rule):
        given.append((order, rule))
        return Delivered("live", True, text=f"{order['name']} sent")
    r = _Launched(deliver)
    assert r.launch_sends_tick() is None
    r.launch_sends_tick([_line("GER", "pacts"), _line("GER", "pacts|done"), _line("POL", "later"),
                         _line("GER", "pacts_f784f7|off")]).join(5)
    assert [o for o, _rule in given] == [PACT, ASK, RULES[0]["do"][3]]      # the law is the mod's
    assert {rule for _o, rule in given} == {"pacts"}
    assert r._late_news[:2] == ["rule pacts: diplomacy_steer sent", "rule pacts: send_request sent"]
    assert r.launch_sends_tick() in (None, r._launch_sends_thread)
    assert _Launched(deliver, routed=False).launch_sends() is None


def test_1474_one_that_cannot_go_yet_is_tried_again_and_a_refusal_is_not():
    from hoi4_harness import launch_sends

    now, answers = [0.0], [Delivered("live", False, text="no DLL yet"),
                           Delivered("live", False, guard=True, text="the game refused it")]
    sends = launch_sends.LaunchSends("GER", lambda order, rule: answers.pop(0), lambda: RULES,
                                     clock=lambda: now[0])
    sends.see([_line("GER", "later")])
    assert sends.tick() == [] and not sends.due()
    now[0] += launch_sends.RETRY_S
    assert sends.tick() == ["rule later: the game refused it"] and sends.waiting == []
    answers[:] = [Delivered("live", False, text="no DLL")] * launch_sends.TRIES
    sends.see([_line("GER", "later")])
    told = []
    for _ in range(launch_sends.TRIES):
        told += sends.tick()
        now[0] += launch_sends.RETRY_S
    assert told == ["rule later: no DLL"] and sends.waiting == []
