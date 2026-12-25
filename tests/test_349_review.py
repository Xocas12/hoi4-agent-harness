"""#349, the PR #353 review: building ids of the live targets, the province building's ack, a
launched rule replaced by an always-rule, the plan_off flag of an older version, a fired live rule
whose order the game refused, orders that add up in the queue, and the region steers."""

from __future__ import annotations

import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, live_queue, live_routes, live_rules, mb_ops, production, tools

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
FACTORIES = {"rules": [{"id": "industry", "do": [
    {"name": "construction_target", "arguments": {"building": "industrial_complex", "count": 40}},
    {"name": "construction_target", "arguments": {"building": "arms_factory", "count": 33}}]}]}


def fake_index():
    return SimpleNamespace(tags=["GER", "POL", "SOV"], technologies={}, states={})


# --- 1. the bands and op 22 name the buildings by their common/buildings ids -----------------------

def test_349_live_bands_and_op_22_use_the_real_building_ids(monkeypatch):
    monkeypatch.setattr(production, "LIVE_TAGS", {"GER"})
    index = fake_index()
    text = production.strategies(index, "GER", FACTORIES, [])[production.strategy_file("GER")]
    # the launch plan's own targets are kept (exact bands) ...
    assert "type = building_target id = industrial_complex value = 40" in text
    assert "type = building_target id = arms_factory value = 33" in text
    # ... and no band names a building the game does not have
    for abstract in ("civilian_factory", "military_factory", "anti_air ", "radar ", "fortification"):
        assert f"id = {abstract}" not in text, abstract
    tables, _ = mb_ops.live_tables(index, "GER", plan=FACTORIES)
    assert tables.number("build.buildings", "industrial_complex") >= 1
    assert tables.number("build.buildings", "arms_factory") >= 1
    assert set(tables.table("build.buildings")) == set(production.live_buildings(index, FACTORIES))


def test_349_with_the_install_every_band_building_is_a_state_building_of_the_game(monkeypatch):
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    from hoi4_harness import industry_files

    channel = baked.offline_channel(INSTALL, "GER")
    known = industry_files.buildings(channel.index)
    names = production.live_buildings(channel.index, FACTORIES)
    assert {"industrial_complex", "arms_factory", "anti_air_building", "radar_station"} <= set(names)
    assert all(n in known and not known[n].provincial for n in names), names


# --- 2. op 24's ok cell is the country's, not the state's ----------------------------------------

def _scopes_before(body: str, end: int) -> list[str]:
    stack: list[str] = []
    for m in re.finditer(r"([^\s{}=]+)\s*=\s*\{|\{|\}", body[:end]):
        if m.group(0) == "}":
            stack.pop()
        else:
            stack.append(m.group(1) or "")
    return stack


def test_349_province_building_sets_the_country_ok_cell_inside_the_state_scope():
    scoped = ('56 = { if = { limit = { is_owned_by = GER free_building_slots = { building = bunker '
              'province = 241 size > 0 include_constructions = yes } } add_building_construction = '
              '{ type = bunker level = 1 province = 241 instant_build = no } '
              'log = "LLMB|v5|click|q8c386c94d3" } }')
    op = next(o for o in mb_ops._core_ops() if o.name == "province_building")
    op = mb_ops.LiveOp(op.name, op.args_schema, lambda tag, args: scoped, op.op, op.repeat, op.order)
    leaf = mb_ops._leaf(op, "GER", {"province": 241, "building": "fortification", "count": 2})
    ran = f"llmb_mb_ok = {mb_ops.OK_RAN}"
    assert ran in leaf
    for m in re.finditer(re.escape(ran), leaf):
        stack = _scopes_before(leaf, m.start())
        moved = [k for k in stack if k not in ("if", "else", "else_if", "for_loop_effect",
                                               "set_variable", "hidden_effect")]
        # the last scope change before the set is back to the country
        assert moved and moved[-1] == "GER", (stack, leaf)


# --- 3. an always-rule that replaces a launched rule switches the launched one off ---------------

def _responder(tmp_path, monkeypatch, launched_plan):
    from hoi4_harness.responder import Responder

    monkeypatch.setattr(baked, "install", lambda *a, **k: [])
    monkeypatch.setattr(baked, "write_live_files", lambda *a, **k: [])
    monkeypatch.setattr(baked, "compile_plan", lambda plan, *a, **k: SimpleNamespace(refused=[]))
    monkeypatch.setattr(baked, "save", lambda *a, **k: None)
    r = Responder.__new__(Responder)
    r.tag, r.run_dir, r.mod_dir, r.live = "GER", tmp_path, tmp_path / "mod", True
    r.delivery = baked.Delivery("GER", None, enabled=True, run_dir=tmp_path)
    r.plan = launched_plan
    r._plan_lock = threading.Lock()
    r._live_lock = threading.Lock()
    r._live_updates = []
    r.plan_news = []
    r.channel, r.person, r.news = None, None, None
    r.policy = SimpleNamespace(record_act=lambda *a, **k: None)
    r.feed = SimpleNamespace(push=lambda *a, **k: None)
    r.offs = []
    live_rules.LiveRules.reset_at_install(tmp_path, launched_plan, "GER")
    r.live_rules = live_rules.LiveRules("GER", tmp_path, fire=lambda rule: None,
                                        probe=lambda item, rid: None, plan_off=r.offs.append)
    return r


WEST = {"id": "west", "when": {"at_war_with": "FRA"},
        "do": [{"name": "set_ai_directive", "arguments": {"directive": "invade", "target": "FRA"}}]}


def test_349_an_always_rule_replacing_a_launched_rule_posts_op_26(tmp_path, monkeypatch):
    from hoi4_harness.responder import Responder

    r = _responder(tmp_path, monkeypatch, {"rules": [WEST], "says": []})
    new = {"id": "west", "do": [{"name": "set_ai_directive",
                                 "arguments": {"directive": "invade", "target": "POL"}}]}
    host = SimpleNamespace(changes=lambda: {"rules": [new], "drop": [], "say": []}, refused=[])
    report = Responder.apply(r, host, "test")
    assert r.offs == [baked.plan_version(WEST)], (r.offs, report)
    assert any("launch plan's version is switched off" in line for line in report)
    assert not r.live_rules.is_launched("west")


# --- 4. the plan_off flag of one version never stops a later version ------------------------------

def test_349_the_plan_off_flag_of_a_launched_version_does_not_stop_a_later_version():
    from test_baked_plan import FakeChannel

    old = {"id": "opening", "when": {"at_war": True},
           "do": [{"name": "set_ai_directive", "arguments": {"directive": "protect", "target": "FIN"}}]}
    new = {**old, "do": [{"name": "set_ai_directive",
                          "arguments": {"directive": "protect", "target": "EST"}}]}
    tables, _ = mb_ops.live_tables(fake_index(), "SOV", plan={"rules": [old]})
    entry = tables.table("plan_rules")[0]
    body = mb_ops._plan_off_body("SOV", {"rule": entry})
    flag = re.search(r"set_country_flag = (\S+)", body).group(1)
    launched = baked.compile_plan({"rules": [old]}, "SOV", FakeChannel()).files[baked.effects_file("SOV")]
    later = baked.compile_plan({"rules": [new]}, "SOV", FakeChannel()).files[baked.effects_file("SOV")]
    assert f"has_country_flag = {flag} " in launched           # op 26 stops the launched version
    assert f"has_country_flag = {flag} " not in later          # and nothing else


# --- 6. a fired live rule whose order the game refused keeps it -----------------------------------

ANNEX = {"id": "annex", "when": {"at_war_with": "POL"}, "live": True,
         "do": [{"name": "diplomacy_act", "arguments": {"action": "guarantee", "target": "DEN"}}]}


def test_349_a_guard_refusal_of_a_fired_live_rule_keeps_the_order_and_rearms(tmp_path, monkeypatch):
    from hoi4_harness.responder import Responder

    r = _responder(tmp_path, monkeypatch, {"rules": [ANNEX], "says": []})
    live_rules.LiveRules.reset_at_install(tmp_path, {"rules": []}, "GER")
    r.live_rules = live_rules.LiveRules("GER", tmp_path, fire=lambda rule: None, probe=lambda *a: None)
    r.live_rules.add({k: v for k, v in ANNEX.items() if k != "live"})
    r.live_rules.facts["hour"] = 100
    r.live_rules.state["annex"]["fired"] = True
    committed = []
    monkeypatch.setattr(Responder, "_commit_plan", lambda self, plan: committed.append(plan) or [])
    refused = baked.Delivery._plan("diplomacy_act", "the game's guard said no")
    from dataclasses import replace

    r._live_updates.append(("fired", "annex", ANNEX, [replace(refused, guard=True)]))
    Responder.apply_live_updates(r)
    rule = committed[-1]["rules"][0]
    assert rule.get("delivered") != "live" and rule["do"] == ANNEX["do"]
    st = r.live_rules.state["annex"]
    assert st["fired"] is False and st["not_before"] == 100 + live_rules.RETRY_HOURS
    # not again before RETRY_HOURS, then again once the condition holds
    r.live_rules.facts["hour"] = 110
    assert r.live_rules.tick() == []


def test_349_a_fired_live_rule_with_a_queued_order_is_settled_later(tmp_path, monkeypatch):
    from hoi4_harness.responder import Responder

    r = _responder(tmp_path, monkeypatch, {"rules": [ANNEX], "says": []})
    committed = []
    monkeypatch.setattr(Responder, "_commit_plan", lambda self, plan: committed.append(plan) or
                        setattr(self, "plan", plan) or [])
    queued = baked.Delivered("queued", True, text="queued", item="it1")
    r._live_updates.append(("fired", "annex", ANNEX, [queued]))
    Responder.apply_live_updates(r)
    rule = committed[-1]["rules"][0]
    assert rule.get("delivered") != "live" and rule["do"][0]["queued"] == "it1"
    refused = baked.Delivery._plan("diplomacy_act", "the game did not know the op")
    r._live_updates.append(("settled", "it1", "annex", refused))
    Responder.apply_live_updates(r)
    rule = committed[-1]["rules"][0]
    assert rule.get("delivered") != "live" and rule["do"] == ANNEX["do"]      # a plan order now


# --- 8. orders that add up are never replaced in the queue ----------------------------------------

def test_349_the_queue_keeps_directives_and_orders_that_add_up(tmp_path):
    q = live_queue.LiveQueue("GER", lambda: None, run_dir=tmp_path)
    q.put_order({"name": "set_ai_directive", "arguments": {"directive": "prepare_war", "target": "POL"}})
    q.put_order({"name": "set_ai_directive", "arguments": {"directive": "invade", "target": "POL"}})
    build = {"name": "queue_construction", "arguments": {"state": "64", "building": "military_factory",
                                                         "count": 1}}
    q.put_order(build)
    q.put_order(dict(build))
    assert len(q.items) == 4
    # a later order of the same kind on the same thing still replaces
    q.put_order({"name": "set_front_order", "arguments": {"state": "42", "order": "hold"}})
    q.put_order({"name": "set_front_order", "arguments": {"state": "42", "order": "push"}})
    assert len(q.items) == 5


# --- 9. region steers are not promised live ------------------------------------------------------

def test_349_region_steers_are_refused_while_live_with_the_live_alternative():
    host = tools.ToolHost("GER", lambda tag, order: {"accepted": True, "pp_cost": 0.0, "lines": ["x"]},
                          live=True, channel_on=True)
    out = host.call("steer_navy", {"kind": "dominance", "id": "12", "level": "more"})
    assert out.is_error and "set_region_order" in out.text
    assert not live_routes.is_live("steer_air")
    assert "steer_air" not in {s.name for s in tools.order_specs("GER", live=True)}
    raiding = live_routes.route_order("steer_navy", {"kind": "raiding", "id": "ENG", "level": "more"})
    assert isinstance(raiding, live_routes.Live)
    # delivery does not promise it live either: it says why, at once
    out = baked.Delivery("GER", None, enabled=True).deliver(
        {"name": "steer_navy", "arguments": {"kind": "dominance", "id": "12", "level": "more"}})
    assert out.channel == "plan" and "set_region_order" in out.text
