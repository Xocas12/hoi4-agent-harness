"""#1288: an operation in preparation is aimed at another state, and starts by itself or repeats, by
the operations screen's own commands, with the checks prepare_operation makes; and the operations'
equipment priority."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

import test_1075_intelligence_orders as base
from hoi4_harness import cmdchannel, live_routes, spy_ops, spy_view, tools
from test_1075_intelligence_orders import LAY, Game, ctx, index, order, remember, route  # noqa: F401

MOVE, AUTO, REPEAT = ("CSetOperationTargetCommand", "CSetOperationAutoCommenceCommand",
                      "CSetOperationAutoRepeatCommand")
PRIORITY = "CSetCountryOperationsPriorityCommand"
#: GER's operation in SLO, aimed at state 8; states 10 and 11 of SLO are made below
AIMED = {"kind": "operation_contacts", "id": 500, "done": 10, "started": False, "target": "SLO",
         "slots": [100], "province": 81}
STARTED = {**AIMED, "started": True}
WHOLE = {**AIMED, "kind": "operation_infiltrate", "target": "ENG", "id": 501, "province": 0}


@pytest.fixture(autouse=True)
def states(monkeypatch, index):  # noqa: F811
    held = {**base.STATES, 8: ("SLO", "", (81,), 20, True), 10: ("SLO", "", (102, 101), 1, True),
            11: ("SLO", "", (111,), 1, False)}
    monkeypatch.setattr(base, "STATES", held)
    for s in (10, 11):
        monkeypatch.setitem(index.states, str(s), SimpleNamespace(
            name=f"STATE_{s}", provinces=[str(p) for p in held[s][2]]))
    plain = base._operations_text

    def operations(a):
        out = plain(a)
        for o in a["running"]:
            extra = "".join(f"\t\t\t\t\t{line}\n" for line, on in (
                (f"target_provinces={o.get('province')}", o.get("province")),
                ("auto_commence=yes", o.get("auto")), ("repeat=yes", o.get("repeat"))) if on)
            at = out.index("\t\t\t\t\toperative_slots={", out.index(f"id={o['id']} "))
            out = out[:at] + extra + out[at:]
        return out.replace("\t\t\tpriority=1\n", f"\t\t\tpriority={a.get('priority', 1)}\n")
    monkeypatch.setattr(base, "_operations_text", operations)


class Desk(Game):
    def do(self, name, v):
        if name == PRIORITY:
            self.agency["priority"] = v["priority"]
        elif name in (MOVE, AUTO, REPEAT):
            op = next(o for o in self.agency["running"] if o["id"] == v["operation_id"])
            op.update({"province": v["province"]} if name == MOVE else
                      {"auto" if name == AUTO else "repeat": bool(v["on"])})
        else:
            super().do(name, v)


def change(tmp_path, index, running, deaf=False, **args):  # noqa: F811
    game = Desk(tmp_path, running=[dict(running)])
    game.deaf = deaf
    return route(game, index)(order("change_operation", **args)), game


def test_1288_an_operation_is_aimed_at_another_state(tmp_path, index):  # noqa: F811
    got, game = change(tmp_path, index, AIMED, operation=500, change="move", state=10)
    assert got.ok and "aimed at state 10" in got.text, got.text
    assert game.posted == [(MOVE, {"country": 1, "operation_type": 4713, "operation_id": 500,
                                   "province": 102})]            # #1326: its most valuable one
    (tmp_path / "b").mkdir()
    got, game = change(tmp_path / "b", index, AIMED, deaf=True, operation=500, change="move", state=10)
    assert game.posted and not got.ok and got.pending and "aimed at state 8" in got.text


@pytest.mark.parametrize("what,command", [("auto_launch", AUTO), ("repeat", REPEAT)])
def test_1288_it_starts_by_itself_or_repeats(tmp_path, index, what, command):  # noqa: F811
    got, game = change(tmp_path, index, AIMED, operation=500, change=what, on=True)
    assert got.ok and f"{what} on" in got.text, got.text
    assert game.posted == [(command, {"country": 1, "operation_type": 4713, "operation_id": 500,
                                      "on": 1})]
    (tmp_path / "b").mkdir()
    got, _game = change(tmp_path / "b", index, AIMED, deaf=True, operation=500, change=what, on=True)
    assert not got.ok and got.pending and f"{what} off" in got.text


@pytest.mark.parametrize("running,args,why", [
    (AIMED, dict(operation=7, change="move", state=10), "7 is not an operation of yours"),
    (AIMED, dict(operation=500, change="move", state=8), "aims at state 8 already"),
    (AIMED, dict(operation=500, change="move", state=11), "has no resistance"),
    (AIMED, dict(operation=500, change="move", state=2), "controlled by ENG, not SLO"),
    (AIMED, dict(operation=500, change="move"), "need to select a target state"),
    (WHOLE, dict(operation=501, change="move", state=2), "no target state to change"),
    (STARTED, dict(operation=500, change="move", state=10), "has started already"),
    (STARTED, dict(operation=500, change="auto_launch", on=True), "has started already"),
    (AIMED, dict(operation=500, change="auto_launch"), "needs on: true or false"),
    (AIMED, dict(operation=500, change="repeat", on=False), "repeat off already"),
    (AIMED, dict(operation=500, change="crew"), "change is one of")])
def test_1288_refused_where_the_screen_would(tmp_path, index, running, args, why):  # noqa: F811
    got, game = change(tmp_path, index, running, **args)
    assert not got.ok and why in got.text, got.text
    assert not game.posted


def test_1288_repeat_may_change_after_the_start(tmp_path, index):  # noqa: F811
    got, _game = change(tmp_path, index, STARTED, operation=500, change="repeat", on=True)
    assert got.ok and "repeat on" in got.text


def test_1288_the_equipment_priority(tmp_path, index):  # noqa: F811
    game = Desk(tmp_path)
    r = route(game, index)
    got = r(order("run_agency", action="operations_priority", priority="high"))
    assert got.ok and "priority is high" in got.text
    assert game.posted == [(PRIORITY, {"country": 1, "priority": 2})]
    for value, why in (("high", "high already"), ("x", "priority is one of")):
        assert why in r(order("run_agency", action="operations_priority", priority=value)).text
    assert len(game.posted) == 1


def test_1288_each_change_is_offered_by_its_own_layout(tmp_path, index):  # noqa: F811
    lay = copy.deepcopy(LAY)
    for entry in (*lay["commands"].values(), lay["ai_modules"]["intelligence"]):
        entry["status"] = "confirmed"
    for name in (MOVE, AUTO, REPEAT):
        lay["commands"][name]["status"] = "static"
    game = Desk(tmp_path, running=[dict(AIMED)])
    r = route(game, index, unproven=False, layouts=lay)
    assert r.change_orders() == () and not r.offers("change_operation") and r.offers("crew_operation")
    got = r(order("change_operation", operation=500, change="move", state=10))
    assert not got.ok and "switched off in this setup" in got.text and not game.posted
    lay["commands"][MOVE]["status"] = "confirmed"
    assert r.change_orders() == ("move",) and r.offers("change_operation")

    def offered():
        return tools.order_schema("change_operation")["properties"]["change"]["enum"]
    assert offered() == []
    live_routes.open_values("change_operation", "change", r.change_orders())
    assert offered() == ["move"]
    assert route(game, index, unproven=True).change_orders() == spy_ops.CHANGES


def test_1288_the_view_says_where_it_aims_and_the_priority(index):  # noqa: F811
    seen = spy_view.overview(ctx(index, running=[{**AIMED, "repeat": True}], priority=2))
    assert seen["operations_equipment_priority"] == "high"
    (one,) = seen["your_operations"]
    assert one["repeats"] is True and one["aims_at"][0].startswith("8 ")


def test_1288_the_move_carries_a_plain_province():
    r = cmdchannel.recipe_for(MOVE, allow_static=True, class_tests=True, country=5,
                              operation_type=4713, operation_id=49552, province=11666)
    assert not r.flags & cmdchannel.FLAG_OBJECTS and (11666).to_bytes(4, "little") in r.pack(1)
