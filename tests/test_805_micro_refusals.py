"""#805: the game's check refused about half the marches of the live micro runs (34 of 70 on
ger_1942-micro-s6). Of the five refusals whose same-hour save the rig kept (probe805, saves
within 4 game hours of the refusal), two were of retreating divisions and two were marches into
a province of a state the enemy had taken since the order was planned. A player can do neither:
a retreating division takes no orders, and a march does not go into an enemy-held province
beyond the line. So the controller leaves retreating divisions out until a save shows them
standing, sends no order into a province the save shows another country controlling, and the
model's intent listing says how many orders the game refused. Fakes only: the layer, transport
and desk of test_530, the hand-written save of test_840."""

from __future__ import annotations

from hoi4_harness.micro import own_units, tactical
from test_530_front_intent import Layer, Transport, decode, div
from test_733_micro_hold import desk_with, hour_of
from test_775_micro_retreat import Falling
from test_840_foe_sight import SAVE


def _intent(source, divisions=1, to_state=2):
    intent = type("I", (), {})()
    intent.action, intent.state, intent.to_state, intent.divisions = "move", 1, to_state, divisions
    intent.source, intent.ordered, intent.tries, intent.id, intent.march = list(source), [], {}, "i1", []
    return intent


def test_805_a_the_plan_leaves_retreating_divisions_out():
    divs = [div(1, 10, org=90), div(2, 10, org=10)]
    orders, why = tactical.plan(_intent(["1:51", "2:51"], divisions=2), divs, Layer(),
                                retreating={"1:51"})
    assert [o.division for o in orders] == ["2:51"] and why is None


def test_805_b_with_only_retreating_divisions_left_nothing_is_sent_and_the_reason_says_so():
    divs = [div(1, 10, org=90)]
    orders, why = tactical.plan(_intent(["1:51"]), divs, Layer(), retreating={"1:51"})
    assert orders == [] and "retreating" in why and why != tactical.DONE


def test_805_c_no_order_goes_into_a_province_another_country_controls():
    # nobody stands in state 2: the usual pick is its lowest land province, 20, which SOV holds
    divs = [div(1, 10)]
    orders, _ = tactical.plan(_intent(["1:51"]), divs, Layer())
    assert [o.province for o in orders] == [20]
    orders, _ = tactical.plan(_intent(["1:51"]), divs, Layer(), others={20})
    assert [o.province for o in orders] == [21]
    # a redeployment (state 3 does not touch state 1) avoids it too
    orders, _ = tactical.plan(_intent(["1:51"], to_state=3), divs, Layer(), others={30})
    assert [(o.province, o.kind) for o in orders] == [(31, tactical.REDEPLOY)]


def test_805_d_a_state_the_enemy_holds_whole_gets_no_march_and_the_reason_names_the_attack():
    orders, why = tactical.plan(_intent(["1:51"]), [div(1, 10)], Layer(), others={20, 21, 22})
    assert orders == [] and "held by another country" in why and "attack" in why


def test_805_e_the_source_reads_the_provinces_another_country_controls(tmp_path):
    assert own_units.others_of(SAVE, "ger", Layer()) == frozenset({20, 21, 22, 30, 31, 32})
    folder = tmp_path / "save games"
    folder.mkdir()
    (folder / "autosave.hoi4").write_bytes(SAVE)
    src = own_units.Source(folder, "GER", layer=Layer(), now=lambda: hour_of("1942.7.19.9"),
                           settle_s=0, bound_s=30.0)
    src()
    assert src.others == frozenset({20, 21, 22, 30, 31, 32})


def test_805_f_live_the_controller_skips_retreating_divisions_and_the_listing_counts_refusals(tmp_path):
    t = Transport()
    start = "1942.7.19.0"
    pic = Falling([div(1, 10, org=90), div(2, 10, org=80), div(3, 10, org=50)], start,
                  retreating={"1:51"})
    pic.others = frozenset({20})
    desk, clock = desk_with(tmp_path, pic, t)
    clock["hour"] = hour_of(start)
    t.guard = {3}                                   # the game refuses division 3's order
    desk.call({"action": "move", "state": 1, "to_state": 2, "divisions": 2})
    desk.tick()
    sent = [(decode(m)["unit_id"], decode(m)["province"]) for m in t.sent]
    assert sorted(u for u, _ in sent) == [2, 3]      # never the retreating division 1
    assert all(p != 20 for _, p in sent)             # never the province SOV holds
    assert "1 order(s) refused by the game" in desk.listing()
