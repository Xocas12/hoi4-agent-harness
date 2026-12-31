"""#1381: the team on the command line, its models, the desk's and the front desk's orders through
its gate, and what a save says became of an order."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import cli
from hoi4_harness import role_models as RM
from hoi4_harness.baked import Delivered
from hoi4_harness.micro.tactical import Posted, UnitOrder
from hoi4_harness.team import ledger as L
from hoi4_harness.team import wire
from hoi4_harness.team.hands import LATE_HOURS, Hands, Picture
from hoi4_harness.team.roster import HEAD
from team_world import START, TeamWorld, law, wing


@pytest.fixture
def make(tmp_path, monkeypatch):
    made = []

    def go(scripts=None, **kw):
        made.append(TeamWorld(tmp_path, monkeypatch, scripts, **kw))
        return made[-1]

    yield go
    for t in made:
        t.r.close()


# --- the command line ----------------------------------------------------------------------------

def test_1381_team_is_for_every_country_or_for_the_one_named():
    ais = ["GER", "ITA"]
    assert wire.teams(None, ais) == {}
    assert set(wire.teams(["full"], ais)) == {"GER", "ITA"}
    assert wire.teams(["GER=air,navy"], ais) == {"GER": "air,navy"}
    assert wire.teams(["full", "ITA=none"], ais).keys() == {"GER"}
    assert wire.teams(["war=fronts+air,politics"], ais)["ITA"] == "war=fronts+air,politics"
    with pytest.raises(ValueError, match="not a standard member"):
        wire.teams(["GER=airforce"], ais)


def test_1381_play_ai_passes_the_team_to_that_country_only(tmp_path, monkeypatch):
    from hoi4_harness import play_session

    spawned = []

    class Child:
        pid = 1

        def __init__(self, argv, **kw):
            spawned.append([str(a) for a in argv])

        def poll(self):
            return None

        def terminate(self):
            pass

    monkeypatch.setattr(play_session, "HelperJob", lambda: SimpleNamespace(add=lambda child: True))
    s = play_session.Session("POL", ["GER", "ITA"], game_dir=tmp_path, user_dir=tmp_path,
                             run_root=tmp_path / "runs", spawn=Child, out=lambda line: None,
                             teams={"GER": "air,navy"}, team_args=["--team-turns", "3"])
    s.start_helpers()
    argv = {a[a.index("--tag") + 1]: a for a in spawned if "baked" in a}
    assert argv["GER"][-4:] == ["--team", "air,navy", "--team-turns", "3"]
    assert "--team" not in argv["ITA"] and "--team-turns" not in argv["ITA"]
    args = cli.build_parser().parse_args(argv["GER"][argv["GER"].index("baked"):])
    roster, options = wire.setup(args, "GER", lambda line: None)
    assert roster.names() == ["air", "navy"] and options == {"turns_per_month": 3, "hand_days": 60}


def test_1381_no_team_option_is_no_team_and_a_wrong_one_costs_no_player():
    parser, said = cli.build_parser(), []
    line = ["baked", "--tag", "GER", "--no-person", "--game-dir", "."]
    assert wire.setup(parser.parse_args(line), "GER", said.append) == (None, {}) and said == []
    assert wire.setup(parser.parse_args([*line, "--team", "airforce"]), "GER", said.append) == (None, {})
    assert "one model runs GER" in said[-1]


def test_1381_each_member_has_a_model_and_it_can_be_chosen():
    assert RM.resolve("team_air") == "haiku" and RM.resolve("team_army") == "sonnet"
    chosen = RM.parse("team=opus,team_navy=sonnet")
    assert RM.resolve("team_air", overrides=chosen) == "opus"
    assert RM.resolve("team_navy", overrides=chosen) == "sonnet"
    assert RM.parse(RM.to_text(chosen)) == chosen
    assert RM.resolve("team_head", overrides=chosen) == "sonnet"      # the head is not one of them
    with pytest.raises(RM.RoleModelError):
        RM.parse("squad=opus")


# --- the other two ways an order leaves ----------------------------------------------------------

def test_1381_the_decision_desks_orders_pass_the_gate(make):
    t = make()
    went = []

    def route(order, rule=None):
        went.append(order)
        return Delivered("live", True, text="done")

    route.reset = lambda: went.append("reset")
    desk = SimpleNamespace(settings={"focus": "llm"}, routes={"focus": route, "events": t.r.delivery.deliver})
    t.crew.attach_desk(desk)
    pick = {"name": "pick_focus", "arguments": {"focus": "GER_rhineland"}}
    assert desk.routes["focus"](pick).ok and went == [pick]
    row = t.crew.ledger.rows()[-1]
    assert row["areas"] == ["focus"] and row["state"] == L.POSTED
    # the head runs another member's area: that member's turn may not pick a focus there any more
    turn = t.crew.gate.begin("politics")
    t.crew.act(HEAD, {"do": "take", "area": "focus"})
    with t.crew.gate.acting(turn):
        out = desk.routes["focus"]({"name": "pick_focus", "arguments": {"focus": "GER_other"}})
    assert out.channel == "refused" and went == [pick]
    assert desk.routes["events"] == t.r.delivery.deliver       # that one asks the gate by itself


def test_1381_a_division_ordered_by_a_turn_that_lost_the_front_stays(make):
    t = make()
    moved = []
    post = t.crew._unit_post(lambda unit: moved.append(unit) or Posted(True, text="moves"))
    unit = UnitOrder("77:41", 3452, "move")
    army = t.crew.gate.begin("army")
    with t.crew.gate.acting(army):
        assert post(unit).ok and moved == [unit]
    t.crew.act(HEAD, {"do": "overrule", "to": "army"})
    with t.crew.gate.acting(army):
        out = post(UnitOrder("78:41", 3452, "move"))
    assert not out.ok and out.guard and moved == [unit]


# --- a later save has the last word --------------------------------------------------------------

def post_wing(t, n=7, member="air"):
    with t.crew.gate.acting(t.crew.gate.begin(member)):
        assert t.r.delivery.deliver(wing(n)).ok
    return t.crew.ledger.rows()[-1]["id"]


def test_1381_done_is_said_only_when_a_later_save_shows_it(make, monkeypatch):
    from hoi4_harness.team import hands as H

    t = make()
    good, bad = post_wing(t, 7), post_wing(t, 8)
    pics = [Picture(START + 1), Picture(START + 24), Picture(START + LATE_HOURS)]
    monkeypatch.setattr(H, "stands", lambda order, pic: order["arguments"]["wings"] == [7])
    look = Hands(t.crew, read=lambda *a: pics.pop(0))
    state = t.crew.ledger.get
    look("")                                       # a save an hour later may not have it yet
    assert state(good)["state"] == state(bad)["state"] == L.POSTED
    assert "not seen in a save yet" in " ".join(t.crew.outcomes("air"))
    look("")
    assert (state(good)["state"], state(bad)["state"]) == (L.SHOWN, L.POSTED)
    look("")
    assert state(bad)["state"] == L.NOT_SHOWN
    assert any("the save does not show it" in x for x in t.crew.inbox("air"))
    assert "done, a save shows it" in " ".join(t.crew.outcomes("air"))


def test_1381_an_order_replaced_by_a_later_one_is_not_called_a_failure(make, monkeypatch):
    from hoi4_harness.team import hands as H

    t = make()
    old = post_wing(t)
    with t.crew.gate.acting(t.crew.gate.begin("air")):
        assert t.r.delivery.deliver(wing(7, "air_superiority")).ok
    monkeypatch.setattr(H, "stands", lambda o, pic: o["arguments"]["mission"] == "air_superiority")
    Hands(t.crew, read=lambda *a: Picture(START + LATE_HOURS))("")
    assert t.crew.ledger.get(old)["state"] == L.SUPERSEDED
    assert t.crew.ledger.rows()[-1]["state"] == L.SHOWN


def test_1381_a_save_that_cannot_be_read_proves_nothing(make):
    t = make()
    ident = post_wing(t)
    Hands(t.crew)('date="1939.12.1.1"\nnonsense', START + LATE_HOURS * 2)
    assert t.crew.ledger.get(ident)["state"] == L.POSTED


def test_1381_a_law_is_told_from_the_saves_own_ideas():
    from hoi4_harness.team.hands import stands

    pic = Picture(START, {"law:war_economy": True}, read={"law"})
    assert stands(law("war_economy"), pic) is True and stands(law("free_trade"), pic) is False
    assert stands(law(), Picture(START)) is None


# --- the Play window -----------------------------------------------------------------------------

def test_1381_the_play_window_offers_the_team_and_one_model_stays_the_default():
    from hoi4_harness import play_model

    off = play_model.Choices(me="POL", ais=["GER"])
    assert play_model.argv(off) == ["play-ai", "--me", "POL", "--ai", "GER"]
    on = play_model.argv(play_model.Choices(me="POL", ais=["GER"], team=True, team_turns=12))
    args = cli.build_parser().parse_args(on)
    assert wire.teams(args.team, ["GER"])["GER"] == "army,air,navy,intelligence,politics,economy"
    assert args.team_turns == 12
