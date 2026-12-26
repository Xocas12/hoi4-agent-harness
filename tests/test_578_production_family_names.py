"""#578: the decision desk's production orders named ``medium_tank`` and ``light_tank`` in rehearsal 9,
which the op 21 ``prod.families`` table does not hold: each was queued, then dropped by the encode
into the plan channel, and nothing told the model. A family's short name now resolves to the
family (medium_tank -> medium_tank_chassis, artillery -> artillery_equipment); a name that is no
family is refused before it is queued, with the names that work, and the desk's standing mix
leaves out an order that ended in the plan channel and says so in the next question."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, decisions, hooks, mb_ops, production
from hoi4_harness.identifiers import IdentifierIndex, Playset

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
needs_game = pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")

# The shapes of 1.20's tank chassis and land equipment files.
EQUIPMENT = """equipments = {
	infantry_equipment = { is_archetype = yes is_buildable = no type = infantry }
	infantry_equipment_1 = { archetype = infantry_equipment }
	artillery_equipment = { is_archetype = yes is_buildable = no type = artillery }
	artillery_equipment_1 = { archetype = artillery_equipment }
	motorized_equipment = { is_archetype = yes is_buildable = no type = motorized }
	motorized_equipment_1 = { archetype = motorized_equipment }
	light_tank_chassis = { is_archetype = yes is_buildable = no type = armor }
	light_tank_chassis_1 = { archetype = light_tank_chassis }
	medium_tank_chassis = { is_archetype = yes is_buildable = no type = armor }
	medium_tank_chassis_1 = { archetype = medium_tank_chassis }
	small_plane_airframe = { is_archetype = yes is_buildable = no type = fighter }
	small_plane_airframe_1 = { archetype = small_plane_airframe }
}
"""

#: Words in production_target's description that are not equipment names.
NOT_NAMES = {"production_target", "steer_production", "add_production_line", "min_factories"}


@pytest.fixture()
def index(tmp_path) -> IdentifierIndex:
    game = tmp_path / "game"
    for folder in ("country_tags", "units/equipment"):
        (game / "common" / folder).mkdir(parents=True)
    (game / "common" / "country_tags" / "t.txt").write_text('GER = "countries/Germany.txt"\n',
                                                            encoding="utf-8")
    (game / "common" / "units" / "equipment" / "a.txt").write_text(EQUIPMENT, encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(game))


def _rows(run_dir: Path) -> list[dict]:
    path = run_dir / decisions.LOG_FILE
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def _desk(run_dir, index, answers, deliver):
    asked: list[str] = []

    def ask(prompt):
        asked.append(prompt)
        return answers.pop(0) if answers else None

    desk = decisions.Desk("GER", decisions.parse("all=game_ai,production=llm"), ask=ask,
                          deliver=deliver, index=index, look=lambda v, i: {"lines": []},
                          run_dir=run_dir)
    return desk, asked


def _ask(desk) -> None:
    desk._ask_production()
    while desk.step():
        pass


# --- the mapping -----------------------------------------------------------------------------------

def test_578_a_family_short_name_resolves_to_the_family_production_target_sets(index):
    for said, family in (("medium_tank", "medium_tank_chassis"), ("light_tank", "light_tank_chassis"),
                         ("artillery", "artillery_equipment"), ("motorized", "motorized_equipment"),
                         ("Medium_Tank", "medium_tank_chassis"), ("trucks", "motorized_equipment"),
                         ("rifles", "infantry_equipment"), ("medium_tank_chassis_1", "medium_tank_chassis")):
        assert production.target_id(said, index) == (family, production.FAMILY), said
        assert production.family_refusal(said, index) is None, said
    with pytest.raises(hooks.OrderError):
        production.target_id("tank", index)
    refused = production.family_refusal("tank", index)
    assert refused is not None and "medium_tank_chassis" in refused and "artillery_equipment" in refused


def test_578_a_name_that_is_no_family_is_refused_before_it_is_queued(index, tmp_path):
    delivery = baked.Delivery("GER", None, enabled=True, run_dir=tmp_path, queue=True, index=index,
                              start=False)
    got = delivery.deliver({"name": "production_target", "arguments": {"equipment": "tank",
                                                                         "factories": 5}})
    assert got.channel == "plan" and not got.ok
    assert "refused" in got.text and "medium_tank_chassis" in got.text
    assert len(delivery.queue) == 0
    got = delivery.deliver({"name": "production_target", "arguments": {"equipment": "medium_tank",
                                                                         "factories": 5}})
    assert got.channel == "queued" and len(delivery.queue) == 1


# --- the desk ------------------------------------------------------------------------------------

def test_578_the_desk_sends_the_family_and_refuses_a_non_family_with_the_reason(index, tmp_path):
    delivered: list[dict] = []

    def deliver(order):
        delivered.append(order)
        return SimpleNamespace(channel="live", ok=True, text="ok")

    desk, asked = _desk(tmp_path, index, [{"mix": {"medium_tank": 30, "tank": 5, "artillery": 4}},
                                          {"mix": {"medium_tank_chassis": 30,
                                                   "artillery_equipment": 4}}], deliver)
    _ask(desk)
    assert "The names you can use:" in asked[0] and "medium_tank_chassis" in asked[0]
    assert delivered == [
        {"name": "production_target", "arguments": {"equipment": "medium_tank_chassis", "factories": 30}},
        {"name": "production_target", "arguments": {"equipment": "artillery_equipment", "factories": 4}}]
    assert desk.mix == {"medium_tank_chassis": 30, "artillery_equipment": 4}
    refused = [r for r in _rows(tmp_path) if r["kind"] == "production" and r["what"] == "refused"]
    assert len(refused) == 1 and refused[0]["equipment"] == "tank"
    assert "medium_tank_chassis" in refused[0]["why"]
    # the next question says it did not go through, and the same mix sends nothing again
    _ask(desk)
    assert "did not go through" in asked[1] and "tank: refused" in asked[1]
    assert len(delivered) == 2


def test_578_a_queued_order_that_ends_in_the_plan_leaves_the_mix_and_is_reported(index, tmp_path):
    items = iter(["i1", "i2"])

    def deliver(order):
        return baked.Delivered("queued", True, text="production_target queued", item=next(items))

    desk, asked = _desk(tmp_path, index, [{"mix": {"medium_tank_chassis": 30, "infantry_equipment": 10}},
                                          {"mix": {}}], deliver)
    _ask(desk)
    assert desk.mix == {"medium_tank_chassis": 30, "infantry_equipment": 10}
    item = SimpleNamespace(id="i1", order={"name": "production_target", "arguments": {
        "equipment": "medium_tank_chassis", "factories": 30}})
    desk.settled(item, baked.Delivered("plan", True, text="production_target goes into the plan: "
                                                          "the encode refused it"))
    desk.settled(SimpleNamespace(id="i2", order={}), baked.Delivered("live", True, text="ok"))
    assert desk.mix == {"infantry_equipment": 10}
    rows = [r for r in _rows(tmp_path) if r["what"] == "not delivered"]
    assert len(rows) == 1 and "encode refused" in rows[0]["why"]
    _ask(desk)
    assert "did not go through" in asked[1] and "medium_tank_chassis: production_target goes into" \
        in asked[1]
    assert '"medium_tank_chassis": 30' not in asked[1].split("The mix standing now:")[1].split("\n")[0]


def test_578_an_order_settled_before_the_desk_noted_it_still_leaves_the_mix(index, tmp_path):
    desk, _asked = _desk(tmp_path, index, [{"mix": {"light_tank": 3}}], None)

    def deliver(order):
        # the drainer settles the item before the route's result is back at the desk
        desk.settled(SimpleNamespace(id="early", order=order),
                     baked.Delivered("plan", True, text="dropped by the encode"))
        return baked.Delivered("queued", True, text="queued", item="early")

    desk.routes["production"] = deliver
    _ask(desk)
    assert desk.mix == {} and "light_tank_chassis" in desk.unsent


# --- the real install: every name offered encodes into the generated table ---------------------

def _offered_by_schema() -> set[str]:
    hooks.load()
    spec = hooks.ORDERS["production_target"]
    text = spec.description + " " + spec.parameters["properties"]["equipment"]["description"]
    return {t for t in re.findall(r"[A-Za-z][A-Za-z0-9_]*", text)
            if ("_" in t or t in production.ROLES) and t not in NOT_NAMES}


@needs_game
def test_578_every_name_the_desk_and_the_schema_offer_encodes_into_prod_families_on_the_install(tmp_path):
    channel = baked.offline_channel(INSTALL, "GER")
    tables, _domains = mb_ops.live_tables(channel.index, "GER", plan={"rules": [{"id": "open"}]})
    ops = mb_ops.all_ops(lambda tag, order: ("", 0.0))
    tables, table = mb_ops.with_op_tables(tables, ops), mb_ops.op_table(ops)
    families = set(tables.extra["prod.families"])

    desk, asked = _desk(tmp_path, channel.index, [], lambda order: None)
    _ask(desk)
    listed = re.search(r"The names you can use: ([^\n]+)", asked[0])
    assert listed, "the desk's production question lists no names"
    offered = {n.strip() for n in listed.group(1).split(",")}
    assert offered == families
    schema = _offered_by_schema()
    assert {"medium_tank_chassis_2", "cas", "ship_hull_light"} <= schema
    # rehearsal 9's names (#578)
    rehearsal = {"medium_tank", "light_tank", "artillery", "motorized"}
    for said in sorted(offered | schema | rehearsal):
        assert production.family_refusal(said, channel.index) is None, said
        order = mb_ops.normalise_order({"name": "production_target", "arguments": {
            "equipment": said, "factories": 7}}, channel.index)
        name, args = mb_ops.order_to_op(order, table)
        op, numbers = mb_ops.encode_installed(name, args, tables, table)
        assert op == mb_ops.OP_PROD_TARGET and numbers[1] == 7, said
        assert tables.value("prod.families", numbers[0]) in families, said


def test_578_a_mix_entry_with_an_unreadable_count_is_left_standing(index, tmp_path):
    delivered: list[dict] = []

    def deliver(order):
        delivered.append(order)
        return SimpleNamespace(channel="live", ok=True, text="ok")

    desk, _asked = _desk(tmp_path, index, [{"mix": {"medium_tank": "12 factories",
                                                    "infantry_equipment": 10}}], deliver)
    desk.mix = {"medium_tank_chassis": 12}
    _ask(desk)
    assert delivered == [{"name": "production_target", "arguments": {
        "equipment": "infantry_equipment", "factories": 10}}]
    assert desk.mix == {"medium_tank_chassis": 12, "infantry_equipment": 10}


def test_578_the_desk_listens_to_the_delivery_for_queued_orders_text_guard():
    import inspect

    from hoi4_harness import cli

    assert "listeners.append(desk.settled)" in inspect.getsource(cli)
