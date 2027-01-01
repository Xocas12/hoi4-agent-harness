"""#1308: an occupation law override (one occupied country or one state) cannot reach a running
game, so while the live channel is configured it is not offered, and the model is told why."""

from __future__ import annotations

from hoi4_harness import baked, tools

LAW = "martial_law_occupation"


def compile_ok(tag, order):
    return {"accepted": True, "pp_cost": 0.0, "lines": ["x = yes"]}


def host():
    return tools.ToolHost("GER", compile_ok, live=True, channel_on=True)


def test_1308_override_arguments_are_not_offered_while_the_game_runs():
    spec = {s.name: s for s in tools.order_specs("GER", live=True)}["set_occupation_law"]
    assert set(spec.parameters["properties"]) == {"law"}
    assert "no override for one occupied country or one state" in spec.description
    page = tools.orders_text("GER", live=True).split("## set_occupation_law\n")[1].split("\n## ")[0]
    assert "occupied?" not in page and "state?" not in page
    # the launch plan still carries them
    plan = {s.name: s for s in tools.order_specs("GER")}["set_occupation_law"]
    assert {"occupied", "state"} <= set(plan.parameters["properties"])


def test_1308_an_override_is_refused_with_the_reason_and_the_default_is_taken():
    for arg, value in (("occupied", "BEL"), ("state", "34")):
        order = {"name": "set_occupation_law", "arguments": {"law": LAW, arg: value}}
        for out in (host().call("set_occupation_law", order["arguments"]),
                    host().call("add_rule", {"id": "r1", "do": [order]})):
            assert out.is_error, out.text
            assert "cannot reach a running game" in out.text and "default law" in out.text
    assert not host().call("set_occupation_law", {"law": LAW}).is_error


def test_1308_delivery_says_why_instead_of_posting():
    delivery = baked.Delivery("GER", enabled=True)
    said = delivery.deliver({"name": "set_occupation_law",
                             "arguments": {"law": LAW, "occupied": "BEL"}})
    assert "cannot reach a running game" in said.text
