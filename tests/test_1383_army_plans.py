"""#1383: a model given a person's armies starts, stops and paces the plans the person drew, by the army
card's own commands. The game is a fake that takes each recipe as the DLL would and writes the save in
the shape of the 1.20.2.1 ones; that the game does the same is the live check's to say."""

from __future__ import annotations

import copy
import itertools
import os
import struct
from types import SimpleNamespace

import pytest

from hoi4_harness import alerts, cmdchannel, control_profile, live_routes, plancmd
from hoi4_harness.deskcmd import Refused
from hoi4_harness.team import ledger as L
from hoi4_harness.team import seat, wire
from hoi4_harness.team.gate import kind_areas, objects_of
from hoi4_harness.team.hands import picture, stands
from team_world import alert, rule
from test_1382_your_country import answer, greeted, make  # noqa: F401 - a fixture

LAY = cmdchannel.load_layouts()
RVA = {int(LAY["commands"][n]["ctor_rva"], 16): n for n in (plancmd.EXECUTE, plancmd.PACE)}


def world():
    """Armies: a front with its offensive line (11), a garrison (12), nothing drawn (13); a field
    marshal's group over 11 and 14."""
    return {11: {"name": "Army 1", "pace": 1, "plans": {30: False, 33: False}},
            12: {"name": "Coast", "pace": 0, "plans": {}, "garrison": 51},
            13: {"name": "Army 3", "pace": 1, "plans": {}},
            14: {"name": "Army 4", "pace": 1, "plans": {40: False}},
            90: {"name": "Army Group 1", "pace": 1, "plans": {}, "over": (11, 14)}}


def save_text(armies, tag="GER", day=1):
    def instance(ident, on, kind=2):
        return (f"order_instance={{\n type={kind}\n instance_id={ident}\n"
                + (" can_execute=1\n" if on else "")
                + " scheduled_member={ id=500 type=51 }\n scheduled_member={ id=501 type=51 }\n}\n")

    body = ""
    for ident, a in armies.items():
        key = "field_marshal_group" if "over" in a else "orders_group"
        body += f"{key}={{\n" + "".join(f"orders_group={{ id={n} type=53 }}\n" for n in a.get("over", ()))
        body += f'id={{ id={ident} type=53 }}\nname="{a["name"]}"\nexecution_type={a["pace"]}\n'
        if "garrison" in a:
            body += instance(a["garrison"], False, 5)
        body += "".join(instance(i, on) for i, on in a["plans"].items()) + "}\n"
    return (f'HOI4txt\ndate="1941.5.{day}.12"\ncountries={{\n\t{tag}={{\n\t\ttheatres={{\n'
            f"theatre={{\nid={{ id=1 type=67 }}\n{body}}}\n\t\t}}\n\t}}\n}}\n")


class Game:
    """The DLL's side."""

    def __init__(self, folder):
        self.autosave, self.armies = folder / "autosave.hoi4", world()
        self.posted, self.stamp = [], 1_700_000_000
        self.guard = self.deaf = False
        self.wrapper = True

    def class_tests_on(self, *_a, **_kw):
        return self.wrapper

    def post_wait(self, recipe, timeout=5.0, **_kw):
        name = RVA.get(recipe.ctor_rva)
        if name is None:
            self.stamp += 10
            self.autosave.write_text(save_text(self.armies), encoding="utf-8")
            os.utime(self.autosave, (self.stamp, self.stamp))
            return cmdchannel.Ack(1, posted=True)
        assert recipe.flags & cmdchannel.FLAG_CLASS_TESTS
        kind, ident = struct.unpack_from("<II", recipe.blob, 8)
        values = (name, kind, ident, *recipe.args[1:])
        self.posted.append(values)
        if self.guard:
            return cmdchannel.Ack(1, guard=True, check="wrapper")
        if not self.deaf:
            self.do(*values)
        return cmdchannel.Ack(1, posted=True, check="wrapper")

    def do(self, name, _kind, ident, *args):
        """As the execute functions were read (0x18de790, 0x18d4050)."""
        army = self.armies[ident]
        if name == plancmd.PACE:
            army["pace"] = args[0]
            return
        instance, on, below = args[1], bool(args[1]), args[2]
        assert args[0] == 0 and instance in (0, 1)
        for a in [army, *(self.armies[n] for n in (army.get("over", ()) if below else ()))]:
            a["plans"] = dict.fromkeys(a["plans"], on)


@pytest.fixture
def game(tmp_path):
    return Game(tmp_path)


def route(game, **kw):
    now = itertools.count(0, 0.25)
    options = {"unproven": True, "clock": lambda: next(now), "sleep": lambda s: None, **kw}
    return plancmd.PlanRoute("GER", lambda: game, game.autosave, lambda: {"GER": 1}, **options)


def order(army, do):
    return {"name": "army_plan", "arguments": {"army": army, "do": do}}


# --- the order -----------------------------------------------------------------------------------

def test_1383_start_stop_and_pace_reach_the_army_the_save_names(game):
    r = route(game)
    out = r(order("Army 1", "start"))
    assert out.ok and "the next save shows it" in out.text
    assert game.posted == [(plancmd.EXECUTE, 53, 11, 0, 1, 0)]
    assert r(order("11", "rush")).ok and game.armies[11]["pace"] == 2
    assert r(order("11", "stop")).ok and not any(game.armies[11]["plans"].values())
    assert game.posted[1:] == [(plancmd.PACE, 53, 11, 2), (plancmd.EXECUTE, 53, 11, 0, 0, 0)]


def test_1383_a_field_marshals_group_takes_its_armies_with_it(game):
    out = route(game)(order("90", "start"))
    assert out.ok and "with its 2 armies" in out.text
    assert game.posted == [(plancmd.EXECUTE, 53, 90, 0, 1, 1)]
    assert all(game.armies[11]["plans"].values()) and all(game.armies[14]["plans"].values())


@pytest.mark.parametrize("army, do, why", [
    ("13", "start", "no battle plan drawn"), ("12", "start", "no battle plan drawn"),
    ("11", "stop", "not carrying out a plan"), ("11", "balanced", "balanced already"),
    ("77", "start", "there is no such army"), ("11", "retreat", "do is one of"),
    ("90", "rush", "one by one"),
])
def test_1383_what_the_card_would_not_do_is_refused_with_the_reason(game, army, do, why):
    out = route(game)(order(army, do))
    assert not out.ok and why in out.text and game.posted == []


def test_1383_a_plan_drawn_for_the_field_marshals_group_is_pointed_at(game):
    game.armies[11]["plans"], game.armies[90]["plans"] = {}, {60: False}
    assert "its field marshal's, Army Group 1 (90)" in route(game)(order("11", "start")).text


def test_1383_a_name_two_armies_have_is_not_guessed():
    a = plancmd.Army(1, 53, "North", 1, (plancmd.Plan(5, 2, False),))
    b = plancmd.Army(2, 53, "north", 1, ())
    with pytest.raises(Refused, match="several armies have that name"):
        plancmd.find([a, b], "North")
    assert plancmd.find([a, b], 2) is b


def test_1383_the_game_taking_it_is_not_it_being_done(game):
    game.deaf = True
    out = route(game)(order("11", "start"))
    assert not out.ok and out.pending and "does not show it" in out.text


def test_1383_nothing_is_posted_without_the_class_tests_or_past_the_games_own_no(game):
    game.wrapper = False
    assert "#542" in route(game)(order("11", "start")).text and game.posted == []
    game.wrapper, game.guard = True, True
    out = route(game)(order("11", "start"))
    assert not out.ok and not out.pending and "the game's own check" in out.text


# --- the gate ------------------------------------------------------------------------------------

def test_1383_closed_until_proven_or_opened_for_a_test(game):
    shut = route(game, unproven=False)
    assert not shut.usable() and not shut(order("11", "start")).ok and game.posted == []
    proven = copy.deepcopy(LAY)
    for name in (plancmd.EXECUTE, plancmd.PACE):
        proven["commands"][name]["status"] = "confirmed"
    assert route(game, unproven=False, layouts=proven).usable()


def _args(spec, delegate="army"):
    args = SimpleNamespace(delegate=delegate, clock="harness")
    wire.take_seat(args, control_profile.resolve(spec, None, None, None, environ={}))
    return args


def _routes(monkeypatch, args):
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    monkeypatch.setattr(plancmd, "ROUTES", {})
    said, delivery = [], SimpleNamespace(command_routes={})
    wire.plan_route(args, "GER", delivery, SimpleNamespace(channel=lambda: None), "x", dict, said.append)
    return delivery.command_routes, " ".join(said)


def test_1383_only_a_persons_armies_get_it_and_only_when_named(monkeypatch):
    routes, said = _routes(monkeypatch, _args("commander"))
    assert routes == {} and "has not been proven" in said
    routes, _ = _routes(monkeypatch, _args("commander,unproven=fronts"))
    assert set(routes) == {"army_plan"} and "army_plan" in live_routes._COMMAND
    ai = SimpleNamespace(delegate=None, _profile=control_profile.parse("commander,unproven=fronts"))
    assert _routes(monkeypatch, ai) == ({}, "")                     # an AI country: nothing added


def test_1383_the_area_says_what_is_open():
    plain = seat.profile_for(control_profile.parse("commander"))
    asked = seat.profile_for(control_profile.parse("commander,unproven=fronts"))
    assert "stay yours" in seat.area("fronts", plain).why
    got = seat.area("fronts", asked)
    assert got.ok and "start, stop and pace" in got.why and "being tested" in got.why


def test_1383_it_belongs_to_the_army_area_and_names_its_army():
    assert kind_areas("army_plan", {"army": "11"}) == ("micro",)
    assert objects_of(order("Army 1", "start")) == ("army:army 1",)
    assert seat.kind_refusal("army_plan") is None


# --- what later saves show -----------------------------------------------------------------------

def test_1383_a_later_save_settles_it():
    have = world()
    pic = picture(save_text(have), "GER", {"fronts"})
    assert stands(order("Army 1", "start"), pic) is False and stands(order("11", "stop"), pic) is True
    have[11].update(plans={30: True, 33: True, 41: False}, pace=2)      # a line drawn since
    pic = picture(save_text(have, day=9), "GER", {"fronts"})
    assert stands(order("Army 1", "start"), pic) is True and stands(order("11", "rush"), pic) is True
    assert stands(order("77", "start"), pic) is None


@pytest.mark.parametrize("change, theirs", [
    ({"plans": {30: False, 33: False}}, True),              # the person stopped it
    ({"pace": 2}, True),
    ({"plans": {33: True}}, False),                         # one line was reached: nobody's order
    ({"plans": {30: True, 33: True, 44: False}}, False),    # one more drawn
])
def test_1383_an_army_the_person_touched_is_left_alone(make, change, theirs):  # noqa: F811
    from hoi4_harness.team.hands import Hands

    t = greeted(make({}, spec="army"))
    have = world()
    have[11]["plans"] = {30: True, 33: True}
    look = Hands(t.crew, days=60)
    look(save_text(have, day=1))
    have[11].update(change)
    look(save_text(have, day=5))
    held = t.crew.state.data["held"]
    assert ("army:11" in held) is theirs and ("army:army 1" in held) is theirs
    with t.crew.gate.acting(t.crew.gate.begin("army")):
        out = t.r.delivery.deliver(order("Army 1", "start"))
    assert ("changed, not by you" in out.text) is theirs


def test_1383_the_model_sees_where_the_plans_stand(monkeypatch):
    ctx = SimpleNamespace(tag="GER", text=lambda: save_text(world()))
    monkeypatch.setattr(plancmd, "ROUTES", {})
    assert plancmd.army_plans(ctx) == []                            # no route: no line, for anybody
    plancmd.ROUTES["GER"] = object()
    line = plancmd.army_plans(ctx)[0]
    assert "11 Army 1: plan drawn, not started, balanced" in line and "13 Army 3: no plan drawn" in line


def test_1383_the_army_model_starts_the_plan_and_loses_the_right_with_the_area(make, game):  # noqa: F811
    t = greeted(make({"army": lambda text, s: answer(rule("go", order("11", "start")))}, spec="army"))
    t.r.delivery.command_routes["army_plan"] = route(game)
    front = alert("front|6", "they are weak at Lodz", alerts.URGENT, "front")
    t.r.fast_wake([front])
    assert t.asked == ["army"] and game.armies[11]["plans"] == {30: True, 33: True}
    row = t.crew.ledger.rows()[-1]
    assert (row["member"], row["areas"], row["state"]) == ("army", ["micro"], L.POSTED)
    t.write("army", "take it back")
    assert not t.r.delivery.deliver(order("11", "stop")).ok and len(game.posted) == 1
