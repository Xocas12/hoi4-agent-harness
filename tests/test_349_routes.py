"""#349 clause 1: every order kind the model can choose either has a live op the mod runs, or is
hidden with its reason (live_routes); and the orders of the 12-18 run encode for their ops."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import baked, live_routes, mb_ops, memchannel, tools

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
needs_game = pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")


def fake_body(tag, order):
    return f'log = "{tag} {order["name"]}"', 0.0


def test_349_every_kind_is_live_with_an_installed_op_or_hidden_with_a_reason():
    installed = {op.name for op in mb_ops.all_ops(fake_body)}
    for kind in tools.kinds():
        found = live_routes.route(kind)
        if isinstance(found, live_routes.Live):
            assert found.op in installed, (kind, found.op)
        else:
            assert isinstance(found, live_routes.Hidden) and len(found.reason) > 10, kind
    # the kinds of the 12-18 run all have a live op now
    for kind in ("air_mission", "set_front_order", "steer_production", "set_ai_directive",
                 "queue_province_building", "production_target", "set_region_order",
                 "naval_invasion_priority", "construction_target"):
        assert live_routes.is_live(kind), kind
    assert live_routes.route("a_kind_added_tomorrow") == live_routes.DEFAULT
    # a domain op names the order it carries (mb_ops.order_to_op's fallback for an installed op)
    orders = {op.name: op.order for op in mb_ops.all_ops(fake_body)}
    assert orders["air_navy.an_air_mission"] == "air_mission"


@pytest.fixture(scope="module")
def ger():
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    channel = baked.offline_channel(INSTALL, "GER")
    tables, _domains = mb_ops.live_tables(channel.index, "GER", plan={"rules": [{"id": "open"}]})
    ops = mb_ops.all_ops(fake_body)
    return channel.index, mb_ops.with_op_tables(tables, ops), mb_ops.op_table(ops)


def encode(ger, order):
    index, tables, table = ger
    name, args = mb_ops.order_to_op(mb_ops.normalise_order(order, index), table)
    return name, mb_ops.encode_installed(name, args, tables, table)


@needs_game
def test_349_a_state_name_and_exploit_encode_for_the_front_order(ger):
    name, (op, numbers) = encode(ger, {"name": "set_front_order",
                                       "arguments": {"state": "Moselland", "order": "exploit"}})
    assert name == "front_order" and op == 13 and numbers[0] == 42
    assert ger[1].value("front_orders", numbers[1]) == "exploit"
    for state, ident in (("Brabant", 35), ("Baden", 978), ("Danzig", 85)):
        _n, (_op, numbers) = encode(ger, {"name": "set_front_order",
                                          "arguments": {"state": state, "order": "careful"}})
        assert numbers[0] == ident


@needs_game
def test_349_steer_production_infantry_and_min_factories_encode(ger):
    tables = ger[1]
    for kind in ("equipment", "min_factories"):
        for ident in ("infantry", "infantry_equipment_1"):
            name, (op, numbers) = encode(ger, {"name": "steer_production",
                                               "arguments": {"kind": kind, "id": ident,
                                                             "level": "much_more"}})
            assert name == "steer" and op == mb_ops.OP_STEER
            assert tables.value("steer.pairs", numbers[0]) == f"production.{kind}:infantry"
    _n, (_op, numbers) = encode(ger, {"name": "steer_production",
                                      "arguments": {"kind": "military_share", "level": "more"}})
    assert tables.value("steer.pairs", numbers[0]) == "production.military_share:-"
    _n, (_op, numbers) = encode(ger, {"name": "steer_market",
                                      "arguments": {"kind": "buy_from", "id": "sov", "level": "more"}})
    assert tables.value("steer.pairs", numbers[0]) == "market.buy_from:SOV"


@needs_game
def test_349_air_mission_encodes_with_a_region_name_and_with_an_id(ger):
    index = ger[0]
    _prov, names, _sea = __import__("hoi4_harness.air_navy", fromlist=["x"]).region_map(index)
    label = names[1]
    for region in (label, 1, "1"):
        name, (op, numbers) = encode(ger, {"name": "air_mission", "arguments": {
            "mission": "air_superiority", "region": region, "level": "much_more"}})
        assert name == "air_navy.an_air_mission" and op >= mb_ops.FIRST_DOMAIN_OP
        slots = {a[0]: i for i, a in enumerate(ger[2][name]["args"])}
        assert numbers[slots["region"]] == 1


@needs_game
def test_349_naval_invasion_priority_without_a_region_encodes_region_as_zero(ger):
    name, (_op, numbers) = encode(ger, {"name": "naval_invasion_priority", "arguments": {"level": "more"}})
    slots = {a[0]: i for i, a in enumerate(ger[2][name]["args"])}
    assert numbers[slots["region"]] == 0 and numbers[slots["level"]] > 0


@needs_game
def test_349_a_directive_drops_its_weight_and_takes_a_lower_case_target(ger):
    name, (op, numbers) = encode(ger, {"name": "set_ai_directive", "arguments": {
        "directive": "avoid_war", "target": "sov", "weight": 500}})
    assert name == "ai_directive" and op == mb_ops.OP_DIRECTIVE
    assert ger[1].value("ai.targets", numbers[1]) == "SOV"
    assert ger[1].value("ai.directives", numbers[0]) == "avoid_war"


@needs_game
def test_349_production_and_construction_targets_carry_their_number(ger):
    name, (op, numbers) = encode(ger, {"name": "production_target", "arguments": {
        "equipment": "infantry_equipment_1", "factories": 45}})
    assert op == mb_ops.OP_PROD_TARGET and numbers[1] == 45
    assert ger[1].value("prod.families", numbers[0]) == "infantry_equipment"
    _n, (op, numbers) = encode(ger, {"name": "construction_target", "arguments": {
        "building": "synthetic_refinery", "clear": True}})
    assert op == mb_ops.OP_BUILD_TARGET and numbers[1] == 0


@needs_game
def test_349_domain_ops_are_reachable_from_delivery_deliver(tmp_path):
    """air_mission through Delivery.deliver -> Session -> the generated dispatch in the fake game."""
    from hoi4_harness import air_navy
    from hoi4_harness.fakememgame import FakeGame
    from memgame_helpers import session, session_ready

    channel = baked.offline_channel(INSTALL, "GER")
    air_navy.bind_index(channel.index)
    tables = mb_ops.Tables(tags=("GER", "POL"), regions=(1, 2, 29), sea_regions=(29,))
    ops = [op for op in mb_ops.all_ops(fake_body) if op.name in (
        "air_navy.an_air_mission", "air_navy.an_naval_invasion_priority")]
    mod = tmp_path / "mod"
    mb_ops.install(mod, ["GER"], tables, ops)
    extra = [(mod / rel).read_text(encoding="utf-8")
             for rel in (mb_ops.ops_file("GER"), mb_ops.DISPATCH_TAGS_FILE)]
    game = FakeGame(("GER",), seed=7, extra_texts=extra, rate=2.0)
    game.advance(2)
    s = session(game, ("GER",), tmp_path / "run", mod_dir=mod)
    session_ready(game, s)
    d = baked.Delivery("GER", s, enabled=True, run_dir=tmp_path / "run", index=channel.index)
    out = d.deliver({"name": "air_mission", "arguments": {"mission": "air_superiority",
                                                          "region": "Southern England",
                                                          "level": "much_more"}})
    assert out.channel == "live", out.text
    assert "llmb_steer_air_importance_1_much_more" in game.vm.countries["GER"].flags
    out = d.deliver({"name": "naval_invasion_priority", "arguments": {"level": "more"}})
    assert out.channel == "live", out.text
    assert "llmb_navy_invfocus_all_more" in game.vm.countries["GER"].flags
    assert any("mb|ack|tag=GER|" in line and "|ok=1" in line for line in game.vm.log)
    assert game.vm.unknown == []
    assert isinstance(s.deliver_order("GER", {"name": "hire_advisor", "arguments": {}}),
                      memchannel.NotReady)
