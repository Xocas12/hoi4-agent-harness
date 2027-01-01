"""The order tools (tools.py): validation, specs, the host's in-loop compile and staging."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from hoi4_harness import tools

GAME = Path(os.environ.get("HOI4_GAME_DIR",
                           "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV"))

#: Wrong shapes a model sent or could send (research scratch probe.py/probe2.py), per kind.
WRONG = [
    ("design_division_template", {"name": "T", "battalions": {"infantry": 9}}, "battalions"),
    ("design_division_template", {"name": "T", "battalions": ["infantry"]}, "battalions[0]"),
    ("steer_research", {"technology": "x", "level": "more"}, "level"),
    ("steer_production", {"kind": "x", "level": "more"}, "kind"),
    ("set_front_order", {"state": "219", "order": "charge"}, "order"),
    ("add_production_line", {"equipment": "x", "factories": 500}, "factories"),
    ("add_production_line", {"equipment": "x", "factories": "many"}, "factories"),
    ("queue_province_building", {"building": "naval_base", "province": 0}, "province"),
    ("change_law", {"law": "war_economy", "extra": 1}, "extra"),
    ("peace_aims", {}, "arguments"),
    ("set_focus_path", {"focuses": []}, "focuses"),
    ("answer_events", {"events": {}}, "events"),
    ("faction_initiative_priority", {"spend_on": "program", "value": 1000}, "value"),
    ("naval_mission_priority", {"mission": "patrol", "level": "much_more"}, "level"),
    ("edit_template", {"template": "x", "add_battalions": [{"type": "infantry"}]},
     "add_battalions[0].count"),
    ("dismantle_faction", {}, "confirm"),
    ("dismantle_faction", {"confirm": False}, "confirm"),
]


def test_there_are_80_kinds_and_every_one_is_a_tool():
    # 53 + Track 9a's coast_defense, naval_blockade, navy_reflex + Track 9b's
    # prefer_special_project + wave 1d's prefer_prototype_option. air_mission (9a) and
    # recruit_operative, unlock_mio_trait, attach_mio_policy (9b) left CANNOT_DO when they became
    # real orders.
    # set_production left (#330): a plan can never compile it; add_production_line stays, and
    # production_target (#342) is how a plan sets production. set_faction_rule (#420) is new.
    # #428: press, and click_gui_button (its alias) as a plan order kind; #419
    # prefer_prototype_option: 61.
    # #418: diplomacy_steer, recall_attache, revoke_guarantee (diplo_live): 64; steer_air left
    # (#412, it duplicated air_mission): 63. #459: release_subject left (no 1.20 button frees a
    # subject; baked.INSTEAD refuses it): 62. #641: steer_doctrine: 63. #1023: plan_raid,
    # launch_raid, cancel_raid: 66. #1020: start_special_project: 67.
    # #1028: answer_request: 68. #1089: set_research: 69. #1075: run_agency, hire_operative,
    # dismiss_operative, set_operative_mission, run_decryption: 74.
    # #1076: prepare_operation, crew_operation, launch_operation, cancel_operation: 78.
    # #1084: wing_order, fleet_order: 80.
    # #1164: set_idea_slot, clear_idea_slot, check_office_slot (a mod's idea-held offices): 83.
    # #1233: set_template: 84. #1288: change_operation: 85.
    # #1292: assign_scientist, remove_scientist, cancel_special_project, recruit_scientist,
    # dismantle_facility: 90. #1290: set_raid_risk, set_raid_auto_launch: 92.
    # #1244: trade_resource: 93. #1328: share_facility, lend_scientist, recall_scientist: 96.
    # #1348: set_line_factories, move_line, close_line: 99. #1401: send_request: 100.
    # #1416: leave_facility: 101.
    assert len(tools.kinds(include_refused=True)) == 101
    assert tools.CANNOT_DO == ()
    offered = {s.name for s in tools.order_specs("SOV")}
    for kind in tools.CANNOT_DO:
        assert kind not in offered
        assert kind in tools.cannot_do_text()
    assert set(tools.kinds()) <= offered
    assert {"add_rule", "drop_rule", "plan", "look", "say", "check_order"} <= offered


@pytest.mark.parametrize("kind", tools.kinds(include_refused=True))
def test_empty_arguments_get_a_reason_with_the_shape(kind):
    errors = tools.validate(kind, {})
    text = " ".join(errors)
    assert "KeyError" not in text and "bad arguments" not in text
    if kind in ("clear_ai_directives", "recruit_operative"):     # every argument has a default
        assert errors == []
    elif kind in tools.CANNOT_DO:
        assert "cannot be ordered" in text
    else:
        assert errors, f"{kind} {{}} passed validation"
        assert errors[-1].startswith(f"expected: {kind} {{"), errors


@pytest.mark.parametrize("kind,args,path", WRONG)
def test_wrong_shapes_name_the_path(kind, args, path):
    errors = tools.validate(kind, args)
    assert errors, f"{kind} {args} passed"
    assert any(e.startswith(path) for e in errors), errors


def test_not_an_object_and_unknown_kinds():
    assert "expected an object" in tools.validate("change_law", ["war_economy"])[0]
    msg = tools.validate("change_laws", {"law": "x"})[0]
    assert "not an order kind" in msg and "change_law" in msg


def test_declare_war_is_not_a_diplomacy_act():
    assert "declare_war" not in tools.order_schema("diplomacy_act")["properties"]["action"]["enum"]
    msg = tools.validate("diplomacy_act", {"action": "declare_war", "target": "GER"})[0]
    assert "justify_war_goal" in msg
    assert tools.validate("diplomacy_act", {"action": "justify_war_goal", "target": "GER"}) == []


def test_every_spec_is_a_valid_json_schema():
    import jsonschema  # a dev dependency: a skip here hid a broken spec on CI
    for spec in tools.order_specs("SOV"):
        jsonschema.Draft202012Validator.check_schema(spec.parameters)
        assert spec.parameters.get("type") == "object"
        assert isinstance(spec.parameters.get("required"), list), spec.name
    for schema in (tools.CHAT_SCHEMA, tools.PLAN_SCHEMA, tools.RULE_SCHEMA):
        jsonschema.Draft202012Validator.check_schema(schema)


def test_the_checker_agrees_with_jsonschema():
    import jsonschema  # a dev dependency: a skip here hid a broken spec on CI
    cases = [(k, {}) for k in tools.kinds()] + [(k, a) for k, a, _ in WRONG] + [
        ("change_law", {"law": "war_economy"}),
        ("design_division_template", {"name": "T", "battalions": [{"type": "infantry", "count": 9}]}),
        ("peace_aims", {"take_states": [1, "2"]}),
        ("answer_events", {"events": {"poland.1": 1}}),
        ("dismantle_faction", {"confirm": True}),
    ]
    for kind, args in cases:
        ours = tools.check(args, tools.order_schema(kind))
        theirs = list(jsonschema.Draft202012Validator(tools.order_schema(kind)).iter_errors(args))
        assert bool(ours) == bool(theirs), (kind, args, ours, [e.message for e in theirs])


def test_coerce_fixes_harmless_mismatches_only():
    schema = tools.order_schema("set_front_order")
    assert tools.coerce({"state": 219, "order": "push"}, schema) == {"state": "219", "order": "push"}
    prod = tools.order_schema("add_production_line")
    assert tools.coerce({"equipment": "x", "factories": "5"}, prod)["factories"] == 5
    assert tools.coerce({"equipment": "x", "factories": "five"}, prod)["factories"] == "five"


# --- the host ---------------------------------------------------------------------------------


def fake_compile(tag, order):
    name, args = order["name"], order["arguments"]
    if name == "change_law":
        if args["law"] == "nonsense_law":
            return {"refused": True, "reason": "there is no law 'nonsense_law' in this playset"}
        return {"accepted": True, "pp_cost": 150.0, "lines": ["add_ideas = war_economy"]}
    return {"accepted": True, "pp_cost": 0, "lines": ["x = y"]}


def host(**kw):
    plan = {"rules": [{"id": "open", "when": {"always": True},
                       "do": [{"name": "change_law", "arguments": {"law": "war_economy"}}]}]}
    return tools.ToolHost("sov", fake_compile, plan=plan, **kw)


def test_order_tool_validates_before_compiling():
    called = []
    h = tools.ToolHost("SOV", lambda t, o: called.append(o) or {"accepted": True})
    out = h.call("steer_research", {})
    assert out.is_error and "technology: missing" in out.text and "expected:" in out.text
    assert called == []
    out = h.call("set_front_order", {"state": 219, "order": "push"})
    assert not out.is_error
    assert called[-1]["arguments"]["state"] == "219"


def test_order_tool_says_when_it_takes_effect():
    out = host().call("change_law", {"law": "war_economy"})
    assert not out.is_error
    assert "150 political power" in out.text and "not staged" in out.text
    assert "takes effect at next launch, rule checked hourly" in out.text
    live = host(live=lambda: True).call("change_law", {"law": "war_economy"})
    assert "takes effect within a second or two" in live.text


def test_compile_refusal_comes_back_in_the_loop():
    out = host().call("change_law", {"law": "nonsense_law"})
    assert out.is_error and "no law 'nonsense_law'" in out.text


def test_add_rule_stages_only_when_every_order_compiles():
    h = host()
    bad = h.call("add_rule", {"id": "laws", "do": [
        {"name": "change_law", "arguments": {"law": "war_economy"}},
        {"name": "change_law", "arguments": {"law": "nonsense_law"}},
        {"name": "steer_research", "arguments": {"technology": "x"}}]})
    assert bad.is_error and "nothing was staged" in bad.text
    assert "do[1]" in bad.text and "do[2]" in bad.text and "level: missing" in bad.text
    assert h.changes()["rules"] == []
    good = h.call("add_rule", {"id": "laws", "when": {"at_war": True}, "every_weeks": 4,
                               "do": [{"name": "change_law", "arguments": {"law": "war_economy"}}]})
    assert not good.is_error and "staged" in good.text and "not done yet" in good.text
    assert h.changes()["rules"][0]["id"] == "laws"


def test_add_rule_stages_whole_weeks_and_the_checked_arguments():
    h = host()
    out = h.call("add_rule", {"id": "w", "every_weeks": 2.0, "do": [
        {"name": "set_front_order", "arguments": {"state": 219, "order": "hold"}}]})
    assert not out.is_error
    rule = h.changes()["rules"][0]
    assert rule["every_weeks"] == 2 and isinstance(rule["every_weeks"], int)
    assert rule["do"] == [{"name": "set_front_order", "arguments": {"state": "219", "order": "hold"}}]


def test_stage_runs_structured_rules_through_add_rule():
    h = host()
    outcomes = h.stage({"messages": [], "wants_plan_change": False, "rules": [
        {"id": "x", "do": [{"name": "dismantle_faction", "arguments": {}}]},
        {"id": "ok", "do": [{"name": "change_law", "arguments": {"law": "war_economy"}}]}],
        "drop": ["open"]})
    assert [o.is_error for o in outcomes] == [True, False, False]
    assert "confirm" in outcomes[0].text
    changes = h.changes()
    assert [r["id"] for r in changes["rules"]] == ["ok"] and changes["drop"] == ["open"]
    assert any("rule x" in r for r in h.refused)
    assert h.stage({"rules": [{"id": "bad id!", "do": []}]})[0].is_error
    assert [r["id"] for r in h.changes()["rules"]] == ["ok"]


def test_add_rule_checks_the_condition_and_the_shape():
    h = host()
    out = h.call("add_rule", {"id": "x", "when": {"raining": True},
                              "do": [{"name": "clear_ai_directives"}]})
    assert out.is_error and "unknown condition" in out.text
    out = h.call("add_rule", {"id": "bad id!", "do": []})
    assert out.is_error and "add_rule refused" in out.text and "expected" in out.text.lower()


def test_drop_rule_and_plan():
    h = host()
    assert h.call("drop_rule", {"id": "nope"}).is_error
    assert not h.call("drop_rule", {"id": "open"}).is_error
    assert h.changes()["drop"] == ["open"]
    h.call("add_rule", {"id": "more", "do": [{"name": "clear_ai_directives"}]})
    text = h.call("plan", {}).text
    assert "open (DROPPED this turn)" in text and "Staged this turn" in text and "more" in text
    h.reset()
    assert h.changes() == {"rules": [], "drop": [], "say": []}


def test_cannot_do_kinds_refuse_with_the_reference(monkeypatch):
    # No kind is left in CANNOT_DO after Tracks 9a/9b; the mechanism still has to hold for one.
    monkeypatch.setattr(tools, "CANNOT_DO", ("air_mission",))
    out = host().call("air_mission", {"mission": "cas"})
    assert out.is_error and "cannot be ordered" in out.text and "cannot_do.md" in out.text


def test_air_mission_is_an_order_tool_now():
    assert "air_mission" in {s.name for s in tools.order_specs("SOV")}
    assert not any("cannot be ordered" in m for m in tools.validate("air_mission", {}))


def test_cannot_do_lists_the_front_levers_no_effect_reaches():
    from hoi4_harness import front_orders

    text = tools.cannot_do_text()
    assert front_orders.cannot_do_text().strip().splitlines()[0] in text


def test_a_crashing_compiler_is_a_refusal():
    def boom(tag, order):
        raise KeyError("level")
    out = tools.ToolHost("SOV", boom).call("change_law", {"law": "x"})
    assert out.is_error and "refused" in out.text


def test_look_and_say_without_hosts_refuse():
    h = host()
    assert h.call("look", {"view": "odds"}).is_error
    assert h.call("say", {"id": "s1", "to": "GER", "text": "hi"}).is_error
    h2 = host(look_fn=lambda v, i: {"view": v, "id": i}, say_fn=lambda t, r: {"accepted": True})
    assert json.loads(h2.call("look", {"view": "odds", "id": "1"}).text) == {"view": "odds", "id": "1"}
    assert not h2.call("say", {"id": "s1", "to": "GER", "text": "hi"}).is_error
    assert h2.changes()["say"][0]["id"] == "s1"


# --- files and the socket ---------------------------------------------------------------------


def test_reference_and_view_files(tmp_path):
    paths = tools.write_reference(tmp_path, "sov")
    assert {p.name for p in paths} == {"cannot_do.md", "orders.md", "conditions.md"}
    orders = (tmp_path / "reference" / "orders.md").read_text(encoding="utf-8")
    assert "## change_law" in orders and "## air_mission" in orders
    views = tools.write_views(tmp_path, lambda v, i: {"view": v} if v != "bad" else 1 / 0,
                              [("odds", None), ("focus", "SOV_five_year_plan"), ("bad", None)])
    assert (tmp_path / "views" / "odds.md").exists()
    assert (tmp_path / "views" / "focus" / "SOV_five_year_plan.md").exists()
    assert "ZeroDivisionError" in views[2].read_text(encoding="utf-8")


def test_tool_server_round_trip_and_token(tmp_path):
    server = tools.ToolServer(host())
    try:
        reply = tools.call_endpoint(server.endpoint, server.token,
                                    {"name": "change_law", "arguments": {"law": "war_economy"}})
        assert not reply["is_error"] and "150" in reply["text"]
        assert tools.call_endpoint(server.endpoint, "wrong", {"name": "plan"})["is_error"]
        listed = tools.call_endpoint(server.endpoint, server.token, {"list": True})["tools"]
        assert "change_law" in {t["name"] for t in listed}
        config = json.loads(tools.make_mcp_config(tmp_path, "sov", server).read_text())
        hoi4 = config["mcpServers"]["hoi4"]
        assert hoi4["env"]["HOI4_MCP_TOKEN"] == server.token
        assert server.endpoint in hoi4["args"] and "SOV" in hoi4["args"]
        if os.name == "nt":
            assert hoi4["command"].lower().endswith("pythonw.exe")
    finally:
        server.close()


# --- against the real playset (read-only) -----------------------------------------------------


@pytest.fixture(scope="module")
def real_host():
    if not (GAME / "common").is_dir():
        pytest.skip("no HOI4 install")
    from hoi4_harness import baked

    channel = baked.offline_channel(GAME, "SOV")
    return tools.ToolHost("SOV", tools.compile_with_channel(channel))


def test_staged_rules_compile_in_the_real_plan(real_host):
    """What add_rule calls staged, compile_plan accepts; a structured dismantle without confirm
    is refused by stage() before it can reach compile_plan."""
    from hoi4_harness import baked

    real_host.reset()
    out = real_host.call("add_rule", {"id": "w", "every_weeks": 2.0, "do": [
        {"name": "set_front_order", "arguments": {"state": 219, "order": "hold"}}]})
    assert not out.is_error
    staged = real_host.stage({"rules": [{"id": "x", "do": [{"name": "dismantle_faction",
                                                             "arguments": {}}]}]})
    assert staged[0].is_error
    channel = baked.offline_channel(GAME, "SOV")
    compiled = baked.compile_plan(real_host.changes(), "SOV", channel)
    assert compiled.refused == []
    assert "dismantle_faction" not in json.dumps(real_host.changes())
    real_host.reset()


def test_no_keyerror_refusal_on_any_kind(real_host):
    """Every kind with {} and every wrong shape goes through the real compiler path: no refusal
    is a KeyError or 'bad arguments' message (research: 22 kinds gave bad arguments ('level'))."""
    cases = [(k, {}) for k in tools.kinds(include_refused=True)] + [(k, a) for k, a, _ in WRONG]
    for kind, args in cases:
        out = real_host.call(kind, args)
        assert "bad arguments" not in out.text and "KeyError" not in out.text, (kind, out.text)


def test_real_values_compile_or_refuse_with_reasons(real_host):
    out = real_host.call("change_law", {"law": "war_economy"})
    # Accepted at its price, or (a playset whose law guard quotes a DLC name) refused with why.
    assert ("150 political power" in out.text) if not out.is_error else "war_economy" in out.text
    out = real_host.call("change_law", {"law": "nonsense_law"})
    assert out.is_error and "nonsense_law" in out.text
    out = real_host.call("set_front_order", {"state": 219, "order": "hold"})
    assert "bad arguments" not in out.text
