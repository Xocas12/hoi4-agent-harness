"""Pockets and encirclements (pockets.py): divisions cut off from every capital and port, the
smallest set of provinces that would cut more off, and the micro controller closing a pocket."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import pockets as PK
from hoi4_harness.micro import Observation, RuleController, SectorState
from hoi4_harness.world import Division, query

#   enemy:  1 - 2 (capital state) - 3 - 4 - 5          own: 10 - 11, both next to 3
#                            |                         11 also next to 6
#                            6 - 7
#   own province 20 sits inside enemy land, between 6 and 7, held by the player.
ADJ = {1: {2}, 2: {1, 3}, 3: {2, 4, 6, 10, 11}, 4: {3, 5}, 5: {4}, 6: {3, 7, 11, 20}, 7: {6, 20},
       10: {3, 11}, 11: {10, 3, 6}, 20: {6, 7}}
STATE = {1: 1, 2: 1, 3: 3, 4: 4, 5: 4, 6: 6, 7: 6, 10: 10, 11: 10, 20: 20}
HOLDER = {p: "FRA" for p in (1, 2, 3, 4, 5, 6, 7)} | {10: "GER", 11: "GER", 20: "GER"}


def setup(ports=None, foe_at=(4, 5, 3), own_at=(10, 10, 11, 20), oos=None):
    states = {}
    for p, s in STATE.items():
        states.setdefault(s, SimpleNamespace(provinces=[])).provinces.append(p)
    layer = SimpleNamespace(provinces={p: SimpleNamespace(kind="land") for p in ADJ}, adjacent=ADJ,
                            straits={}, states=states, state_of=STATE.get)
    world = SimpleNamespace(
        enemies={"FRA"}, capital=10, ports=ports or {},
        countries={"FRA": SimpleNamespace(capital=1, capitulated=False),
                   "GER": SimpleNamespace(capital=10, capitulated=False)},
        controller_of=lambda p, _l: HOLDER.get(p))
    own = [Division(f"g{i}", "GER", "inf", p, state=STATE[p],
                    out_of_supply_days=(oos or {}).get(p)) for i, p in enumerate(own_at)]
    foe = [Division(f"f{i}", "FRA", "inf", p, state=STATE[p]) for i, p in enumerate(foe_at)]
    pic = SimpleNamespace(world=world, me="GER", own=own, contact={"FRA": foe}, date="1940-05-10")
    return pic, layer


def test_taking_one_province_cuts_off_the_divisions_behind_it():
    pic, layer = setup()
    enc = PK.read(pic, layer)
    assert enc.enemy_pockets == []                     # all of FRA still reaches its capital
    (cut,) = enc.cuts
    assert cut.provinces == (3,) and cut.trapped == 2 and cut.pocket_states == [4]
    assert cut.defenders == 1                          # the division standing on the cut
    assert enc.cut_gain(3) == 2 and enc.cut_gain(4) == 0


def test_a_port_behind_the_line_feeds_the_pocket_so_the_cut_must_take_it_too():
    pic, layer = setup(ports={5: 1})
    (cut,) = PK.read(pic, layer).cuts
    assert cut.provinces == (3, 5) and cut.trapped == 1      # the one in 4; 5 is taken


def test_the_capital_is_never_part_of_a_cut():
    # taking 2, the capital state's neck, would cut off all three divisions, but a country that
    # loses its capital moves it: the search must not offer that
    pic, layer = setup()
    assert all(not {1, 2} & set(c.provinces) for c in PK.read(pic, layer).cuts)


def test_divisions_already_cut_off_are_a_pocket_not_a_cut():
    pic, layer = setup()
    HOLD = dict(HOLDER)
    HOLD[3] = "GER"                                    # province 3 already taken
    pic.world.controller_of = lambda p, _l: HOLD.get(p)
    enc = PK.read(pic, layer)
    (pocket,) = enc.enemy_pockets
    assert pocket.provinces == {4, 5} and pocket.divisions == 2 and pocket.states == [4]
    assert enc.cuts == []


def test_own_divisions_cut_off_are_named_with_their_days_out_of_supply():
    pic, layer = setup(oos={20: 4})
    (pocket,) = PK.read(pic, layer).own_pockets
    assert pocket.provinces == {20} and pocket.divisions == 1 and pocket.out_of_supply_days == 4


def test_an_ally_holding_the_way_home_is_not_a_pocket():
    pic, layer = setup()
    HOLD = dict(HOLDER)
    HOLD[6] = "ITA"
    pic.world.controller_of = lambda p, _l: HOLD.get(p)
    assert PK.read(pic, layer, friends={"ITA"}).own_pockets == []
    assert len(PK.read(pic, layer).own_pockets) == 1   # without the ally, 20 is cut off


def test_a_two_province_cut_when_no_single_one_does():
    # the capital reaches 3 and 8, and both reach 4: one division in 4 is cut off only by taking
    # 3 and 8 together
    pic, layer = setup(foe_at=(4,))
    adj = {k: set(v) for k, v in ADJ.items()}
    adj[2] = {1, 3}
    adj[1] = {2, 8}
    adj[4] = {3, 5, 8}
    adj[8] = {1, 4, 11}
    adj[11] = adj[11] | {8}
    layer.adjacent = adj
    layer.provinces[8] = SimpleNamespace(kind="land")
    holder = {**HOLDER, 8: "FRA"}
    pic.world.controller_of = lambda p, _l: holder.get(p)
    (cut,) = PK.read(pic, layer).cuts
    assert cut.provinces == (3, 8) and cut.trapped == 1 and cut.pocket_states == [4]


def test_brief_and_view():
    pic, layer = setup(oos={20: 4})
    enc = PK.read(pic, layer)
    lines = PK.brief_lines(enc, lambda s: f"S{s}")
    assert lines[0].startswith("  Encirclement: taking province 3 (S3) would cut off 2 enemy "
                               "divisions in S4 from every capital and port; 1 defends the cut.")
    assert "YOUR divisions cut off: 1 in S20" in lines[-1] and "4 days" in lines[-1]
    data = query(pic, "pockets", None, encirclement=enc)
    assert data["cuts"][0]["would_trap"] == 2 and data["own_pockets"][0]["out_of_supply_days"] == 4
    assert "no map" in query(pic, "pockets", None)["note"]


def test_the_controller_closes_a_pocket_before_taking_easier_ground():
    easy = SectorState(2, "FRA", own=6, foe=3)
    neck = SectorState(3, "FRA", own=5, foe=5, cut_gain=4)
    orders = {o.state: o for o in RuleController().decide([], Observation(None, [easy, neck]))}
    assert orders[3].order == "push" and "closes a pocket of 4" in orders[3].reason
    assert orders[2].order == "hold"
    # at bad odds the pocket waits: 2 against 5 is below the cut ratio
    weak = SectorState(3, "FRA", own=2, foe=5, cut_gain=4)
    orders = {o.state: o for o in RuleController().decide([], Observation(None, [easy, weak]))}
    assert orders[2].order == "push" and orders[3].order == "hold"
