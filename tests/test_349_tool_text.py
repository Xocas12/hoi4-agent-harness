"""#349 clause 1, the tool side: while the live channel is configured, the model is told when each
order takes effect in the running game, and the kinds that cannot go live are not offered (their
reasons are in the tool text)."""

from __future__ import annotations

from hoi4_harness import live_routes, tools


def compile_ok(tag, order):
    return {"accepted": True, "pp_cost": 0.0, "lines": ["x = yes"]}


def host(ready=False, check=None):
    return tools.ToolHost("GER", compile_ok, live=ready, channel_on=True, rule_check=check)


AIR = {"mission": "air_superiority", "region": 2, "level": "more"}


def test_349_timing_text_per_kind_and_state():
    queued = host(ready=False).call("air_mission", AIR)
    assert not queued.is_error and live_routes.QUEUED_TEXT in queued.text
    live = host(ready=True).call("air_mission", AIR)
    assert live_routes.LIVE_TEXT in live.text and "next launch" not in live.text
    staged = host(ready=True).call("add_rule", {"id": "r1", "do": [{"name": "air_mission",
                                                                    "arguments": AIR}]})
    assert live_routes.LIVE_TEXT in staged.text
    rule = host(ready=True).call("add_rule", {"id": "r2", "when": {"pp_over": 100},
                                              "do": [{"name": "air_mission", "arguments": AIR}]})
    assert live_routes.CONDITIONAL_TEXT in rule.text
    dropped = host(ready=True)
    dropped.plan_in_force = {"rules": [{"id": "r9", "do": []}]}
    assert "dropped now (live); what it already did stays" in dropped.call("drop_rule", {"id": "r9"}).text
    # without the live channel: the launch, as before
    off = tools.ToolHost("GER", compile_ok).call("air_mission", AIR)
    assert "next launch" in off.text


def test_349_hidden_kinds_are_out_of_the_enum_and_listed_with_their_reasons():
    hidden = live_routes.hidden(tools.kinds())
    assert "design_division_template" in hidden and "set_ai_directive" not in hidden
    specs = {s.name: s for s in tools.order_specs("GER", live=True)}
    assert not set(hidden) & set(specs)
    assert "set_ai_directive" in specs and "air_mission" in specs
    add_rule = specs["add_rule"]
    names = add_rule.parameters["properties"]["do"]["items"]["properties"]["name"]["enum"]
    assert not set(hidden) & set(names) and "steer_production" in names
    assert "Not available while the game runs: " in add_rule.description
    for kind, reason in hidden.items():
        assert f"{kind} ({reason})" in add_rule.description
    # the chat's add_rule says the same
    chat = {s.name: s for s in tools.chat_specs("GER", live=True)}
    assert "design_division_template (" in chat["add_rule"].description
    # and a hidden kind is refused with its reason, not staged for a launch that does not come
    out = host(ready=True).call("add_rule", {"id": "r1", "do": [{"name": "design_division_template",
                                                                 "arguments": {}}]})
    assert out.is_error and "not available while the game runs" in out.text
    # without the live channel every kind is offered, as before
    assert set(hidden) <= {s.name for s in tools.order_specs("GER")}


def test_349_live_descriptions_name_what_the_live_op_does():
    specs = {s.name: s for s in tools.order_specs("GER", live=True)}
    assert "exploit" in specs["set_front_order"].description
    assert "careful" in specs["set_front_order"].description
    assert "archetype" in specs["steer_production"].description
    assert "weight is ignored" in specs["set_ai_directive"].description


def test_349_a_condition_the_live_channel_cannot_check_is_refused_at_add_time():
    from hoi4_harness import live_rules

    h = host(ready=True, check=lambda rule: live_rules.refusal(rule, None))
    out = h.call("add_rule", {"id": "r1", "when": {"surrender_over": 0.35},
                              "do": [{"name": "air_mission", "arguments": AIR}]})
    assert out.is_error and "steps of 0.1" in out.text
    ok = h.call("add_rule", {"id": "r2", "when": {"any": [{"at_war_with": "POL"}, {"pp_over": 150}]},
                             "do": [{"name": "air_mission", "arguments": AIR}]})
    assert not ok.is_error


def test_349_a_production_target_says_the_band_it_is_held_at():
    out = host(ready=True).call("production_target", {"equipment": "infantry_equipment_1",
                                                      "factories": 45})
    assert "held at 40 (asked 45)" in out.text
    exact = host(ready=True).call("production_target", {"equipment": "infantry_equipment_1",
                                                        "factories": 40})
    assert "held at" not in exact.text
