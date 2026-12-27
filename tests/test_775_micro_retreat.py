"""#775: the game's check refused 48 marches in the live bench run, following the division and not
the destination. A retreating division cannot be given orders, and the save marks it
(``retreat=yes``). The units read takes it, a move orders retreating divisions last, the hold
leaves a retreating stray for its next look, and every order row says when its division was
retreating. Fakes only: the layer, transport and desk of test_530."""

from __future__ import annotations

from hoi4_harness.micro import own_units, tactical
from test_530_front_intent import Transport, decode, div, rows
from test_639_micro_lands import save_text
from test_733_micro_hold import Picture, desk_with, given, hour_of


class Falling(Picture):
    def __init__(self, divisions, date, retreating=(), **kw):
        super().__init__(divisions, date, **kw)
        self.retreating = frozenset(retreating)


def test_775_the_units_read_takes_a_retreating_division():
    text = save_text("1942.7.19.0", {"GER": [(1, 51, 10, 50.0), (2, 51, 11, 40.0)]})
    text = text.replace("\t\t\t\tlocation=11\n", "\t\t\t\tlocation=11\n\t\t\t\tretreat=yes\n", 1)
    units = own_units.units_of(text.encode(), "GER")
    assert [(u.key, u.retreating) for u in units] == [("1:51", False), ("2:51", True)]


def test_775_the_source_keeps_the_retreating_divisions_of_its_save(tmp_path):
    text = save_text("1942.7.19.0", {"GER": [(1, 51, 10, 50.0), (2, 51, 11, 40.0)]})
    text = text.replace("\t\t\t\tlocation=11\n", "\t\t\t\tlocation=11\n\t\t\t\tretreat=yes\n", 1)
    folder = tmp_path / "save games"
    folder.mkdir()
    (folder / "autosave.hoi4").write_bytes(text.encode())
    src = own_units.Source(folder, "GER", layer=None, now=lambda: hour_of("1942.7.19.0"), settle_s=0,
                            bound_s=30.0)
    src()
    assert src.retreating == frozenset({"2:51"})


def test_775_a_move_orders_the_standing_divisions_and_leaves_the_retreating_ones(tmp_path):
    # #805 changed this: a retreating division is no longer ordered last, it is left out
    # four divisions at state 1; the two with the most organisation are retreating
    t = Transport()
    start = "1942.7.19.0"
    pic = Falling([div(1, 10, org=90), div(2, 10, org=80), div(3, 10, org=50), div(4, 10, org=40)],
                  start, retreating={"1:51", "2:51"})
    desk, clock = desk_with(tmp_path, pic, t)
    clock["hour"] = hour_of(start)
    desk.call({"action": "move", "state": 1, "to_state": 2, "divisions": 3})
    desk.tick()
    sent = [decode(m)["unit_id"] for m in t.sent]
    assert sorted(sent) == [3, 4]                             # only the standing ones
    posted = {r["division"]: r for r in rows(tmp_path, "posted")}
    assert "retreating" not in posted["3:51"] and "retreating" not in posted["4:51"]


def test_775_the_plan_leaves_retreating_divisions_out_even_when_alone():
    # #805 changed this: alone, a retreating division waits for a save that shows it standing
    from test_530_front_intent import Layer

    intent = type("I", (), {})()
    intent.action, intent.state, intent.to_state, intent.divisions = "move", 1, 2, 1
    intent.source, intent.ordered, intent.tries, intent.id, intent.march = ["1:51", "2:51"], [], {}, "i1", []
    divs = [div(1, 10, org=90), div(2, 10, org=10)]
    orders, _ = tactical.plan(intent, divs, Layer(), retreating={"1:51"})
    assert [o.division for o in orders] == ["2:51"]
    orders, _ = tactical.plan(intent, divs, Layer())
    assert [o.division for o in orders] == ["1:51"]
    intent.source = ["1:51"]
    orders, why = tactical.plan(intent, divs, Layer(), retreating={"1:51"})
    assert orders == [] and "retreating" in why


def test_775_the_hold_leaves_a_retreating_stray_for_its_next_look(tmp_path):
    desk, clock, pic, t = given(tmp_path)
    # two days on: all three back at the source, 2 of them retreating
    falling = Falling([div(1, 10), div(2, 10), div(3, 10)], "1942.7.21.0",
                      retreating={"2:51", "3:51"})
    desk.controller.divisions = falling
    clock["hour"] = hour_of("1942.7.21.1")
    desk.tick()
    assert [r["division"] for r in rows(tmp_path, "re-ordered")] == ["1:51"]
    # all retreating at the next look: none ordered, and the held row counts them
    falling.divisions, falling.date = [div(1, 20), div(2, 10), div(3, 10)], "1942.7.23.6"
    clock["hour"] = hour_of("1942.7.23.6")
    desk.tick()
    assert len(rows(tmp_path, "re-ordered")) == 1
    held = rows(tmp_path, "held")
    assert held and held[-1]["retreating"] == 2
    # standing again two days later: ordered back
    falling.retreating, falling.date = frozenset(), "1942.7.25.12"
    clock["hour"] = hour_of("1942.7.25.12")
    desk.tick()
    assert sorted(r["division"] for r in rows(tmp_path, "re-ordered")) == ["1:51", "2:51", "3:51"]


def test_775_a_division_on_the_rails_is_marked_on_its_order_rows(tmp_path):
    text = save_text("1942.7.19.0", {"GER": [(1, 51, 10, 50.0), (2, 51, 11, 40.0)]})
    rails = "\t\t\t\tlocation=10\n\t\t\t\tstrategic_redeployment=yes\n"
    text = text.replace("\t\t\t\tlocation=10\n", rails, 1)
    units = own_units.units_of(text.encode(), "GER")
    assert [(u.key, u.redeploying) for u in units] == [("1:51", True), ("2:51", False)]
    t = Transport()
    pic = Falling([div(1, 10, org=90), div(2, 10, org=80)], "1942.7.19.0")
    pic.redeploying = frozenset({"1:51"})
    desk, clock = desk_with(tmp_path, pic, t)
    clock["hour"] = hour_of("1942.7.19.0")
    desk.call({"action": "move", "state": 1, "to_state": 2, "divisions": 2})
    desk.tick()
    posted = {r["division"]: r for r in rows(tmp_path, "posted")}
    assert posted["1:51"].get("redeploying") is True and "redeploying" not in posted["2:51"]
