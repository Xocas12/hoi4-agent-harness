"""#412 (parity audit wave 1g, rows E1 and W7): steer_air is gone (air_mission is the order for the
region's air weight), and production_target keeps factories on ships by hull or role and on
planes by role, at launch and live (op 21)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import air_navy, baked, control, hooks, live_routes, mb_ops, production, steering, tools
from hoi4_harness.actions import catalog
from hoi4_harness.adapters.console import CONSOLE_ACTIONS, MARKED_ACTIONS, STEER_CALLS
from hoi4_harness.agent.hybrid import DIRECTIVE_ACTIONS
from hoi4_harness.identifiers import IdentifierIndex, Playset

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
needs_game = pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")
MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"

# The shapes of 1.20's ship_hull_*.txt, convoys.txt, plane_airframes.txt and x_plane_airframes.txt.
EQUIPMENT = """equipments = {
	infantry_equipment = { is_archetype = yes is_buildable = no type = infantry }
	infantry_equipment_1 = { archetype = infantry_equipment }
	ship_hull_light = { is_archetype = yes is_buildable = no type = screen_ship }
	ship_hull_light_1 = { archetype = ship_hull_light }
	ship_hull_cruiser = { is_archetype = yes is_buildable = no type = screen_ship }
	ship_hull_cruiser_2 = { archetype = ship_hull_cruiser }
	ship_hull_submarine = { is_archetype = yes is_buildable = no type = submarine }
	ship_hull_submarine_1 = { archetype = ship_hull_submarine }
	convoy = { is_archetype = yes is_buildable = no type = convoy }
	convoy_1 = { archetype = convoy }
	small_plane_airframe = { is_archetype = yes is_buildable = no type = fighter }
	small_plane_airframe_1 = { archetype = small_plane_airframe }
	cv_small_plane_airframe = { is_archetype = yes is_buildable = no type = fighter }
	cv_small_plane_airframe_1 = { archetype = cv_small_plane_airframe }
	transport_plane_equipment = { is_archetype = yes is_buildable = no type = air_transport }
	transport_plane_equipment_1 = { archetype = transport_plane_equipment }
}
duplicate_archetypes = {
	small_plane_cas_airframe = { archetype = small_plane_airframe type = cas }
	cv_small_plane_naval_bomber_airframe = { archetype = cv_small_plane_airframe type = naval_bomber }
}
"""


@pytest.fixture()
def index(tmp_path) -> IdentifierIndex:
    game = tmp_path / "game"
    for folder in ("country_tags", "units/equipment"):
        (game / "common" / folder).mkdir(parents=True)
    (game / "common" / "country_tags" / "t.txt").write_text('GER = "countries/Germany.txt"\n',
                                                            encoding="utf-8")
    (game / "common" / "units" / "equipment" / "a.txt").write_text(EQUIPMENT, encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(game))


def _target(index, equipment, factories=6):
    return production.production_target({"equipment": equipment, "factories": factories}, "GER",
                                        index)


def _plan_file(index, *equipment, factories=6) -> str:
    plan = {"rules": [{"id": "navy_air", "do": [
        {"name": "production_target", "arguments": {"equipment": e, "factories": factories}}
        for e in equipment]}]}
    compiled = baked.compile_plan(plan, "GER", SimpleNamespace(index=index))
    assert compiled.refused == []
    return compiled.files[production.strategy_file("GER")]


# --- steer_air is not an order kind any more ------------------------------------------------------

def test_412_steer_air_is_no_order_kind_anywhere():
    hooks.load()
    assert "steer_air" not in catalog.names()
    assert "steer_air" not in CONSOLE_ACTIONS | MARKED_ACTIONS | STEER_CALLS
    assert "steer_air" not in DIRECTIVE_ACTIONS | control.STEER_ACTIONS
    assert "steer_air" not in baked.ACTIONS
    assert "steer_air" not in tools.kinds(include_refused=True)
    assert "steer_air" not in live_routes.HIDDEN
    assert live_routes.route("steer_air") == live_routes.DEFAULT        # an unknown word now
    for live in (True, False):
        assert "steer_air" not in {s.name for s in tools.order_specs("GER", live=live)}


def test_412_air_mission_keeps_the_region_weight_blocks_steer_air_shared():
    (line,), _cost = baked._order(None, "SOV", {"name": "air_mission", "arguments": {
        "mission": "cas", "region": "33", "level": "much_more"}})
    assert "set_country_flag = llmb_steer_air_importance_33_much_more" in line
    (line,), _cost = baked._order(None, "SOV", {"name": "air_mission", "arguments": {
        "mission": "naval_strike", "region": "9", "level": "avoid"}})
    assert "set_country_flag = llmb_air_avoid_9 " in line
    assert air_navy.air_flag(9, "more") == "llmb_steer_air_importance_9_more"
    text = steering.region_strategies({"9", "33"}, {"9"}, ["GER"])
    for level, value in (("more", 10000), ("much_more", 40000)):
        assert (f"llmb_steer_air_importance_33_{level} = {{" in text
                and f"type = strategic_air_importance id = 33 value = {value}" in text)
    shipped = (MOD / steering.REGIONS_FILE).read_text(encoding="utf-8")
    assert "llmb_steer_air_importance_1_much_more = {" in shipped
    assert "steer_navy / steer_air" not in shipped and "steer_navy / air_mission" in shipped


# --- production_target: ships by hull ---------------------------------------------------------------

@pytest.mark.parametrize("equipment,hull", [("ship_hull_light_1", "ship_hull_light"),
                                            ("ship_hull_light", "ship_hull_light"),
                                            ("ship_hull_cruiser_2", "ship_hull_cruiser"),
                                            ("ship_hull_submarine_1", "ship_hull_submarine")])
def test_412_a_ship_hull_compiles_the_archetype_strategy(index, equipment, hull):
    assert production.target_id(equipment, index) == (hull, production.HULL)
    assert _target(index, equipment) == [f"set_variable = {{ llmb_pt_{hull} = 6 }}"]
    text = _plan_file(index, equipment)
    assert f"type = equipment_production_min_factories_archetype id = {hull} value = 6" in text
    assert f"check_variable = {{ var = llmb_pt_{hull} value = 6 compare = equals }}" in text


# --- production_target: ships, convoys and planes by role ---------------------------------------

@pytest.mark.parametrize("equipment,role", [
    ("screen_ship", "screen_ship"), ("destroyer", "screen_ship"), ("battleship", "capital_ship"),
    ("submarine", "submarine"), ("convoy", "convoy"), ("convoy_1", "convoy"),
    ("fighter", "fighter"), ("small_plane_airframe_1", "fighter"),
    ("small_plane_cas_airframe", "cas"), ("small_plane_cas_airframe_1", "cas"),
    ("close_air_support", "cas"),
    ("cv_small_plane_airframe_1", "cv_fighter"), ("cv_small_plane_naval_bomber_airframe",
                                                  "cv_naval_bomber"),
    ("naval_bomber", "naval_bomber"), ("cv_cas", "cv_cas")])
def test_412_a_ship_or_plane_role_compiles_the_type_strategy(index, equipment, role):
    assert production.target_id(equipment, index) == (role, production.ROLE)
    assert _target(index, equipment, 4) == [f"set_variable = {{ llmb_pt_{role} = 4 }}"]
    text = _plan_file(index, equipment, factories=4)
    assert f"type = equipment_production_min_factories id = {role} value = 4" in text
    assert f"equipment_production_min_factories_archetype id = {role}" not in text


def test_412_land_families_are_unchanged_and_nonsense_is_still_refused(index):
    assert production.target_id("infantry_equipment_1", index) == ("infantry_equipment",
                                                                   production.FAMILY)
    assert production.target_id("transport_plane_equipment_1", index)[1] == production.FAMILY
    with pytest.raises(hooks.OrderError) as err:
        _target(index, "zeppelin_1")
    assert "there is no equipment 'zeppelin_1'" in str(err.value) and "screen_ship" in str(err.value)
    with pytest.raises(hooks.OrderError):
        _target(index, "cruiser")             # light or heavy: the word does not say which


def test_412_the_order_text_offers_hulls_roles_and_dockyards():
    hooks.load()
    order = hooks.ORDERS["production_target"]
    text = order.description + order.parameters["properties"]["equipment"]["description"]
    for word in ("ship_hull_light", "screen_ship", "convoy", "fighter", "cas", "cv_fighter",
                 "dockyards", "unverified live"):
        assert word in text, word
    assert "Ships, planes and convoys are refused" not in text
    assert "dockyards" in order.parameters["properties"]["factories"]["description"]


# --- live: the op 21 table and the band file ---------------------------------------------------------

def test_412_the_live_families_hold_hulls_and_roles_but_no_plane_family(index):
    families = production.live_families(index)
    assert {"infantry_equipment", "transport_plane_equipment", "ship_hull_light",
            "ship_hull_cruiser", "ship_hull_submarine"} <= set(families)
    assert set(production.ROLES) <= set(families)
    assert not {"small_plane_airframe", "cv_small_plane_airframe"} & set(families)
    assert families == sorted(families) and len(families) == len(set(families))


def test_412_a_live_country_gets_role_and_hull_bands(index):
    text = "\n".join(production.band_text(index, "GER", {"rules": []}))
    assert ("llmb_GER_pt_fighter_b6 = {" in text
            and "ai_strategy = { type = equipment_production_min_factories id = fighter value = 6 }"
            in text)
    assert ("ai_strategy = { type = equipment_production_min_factories_archetype "
            "id = ship_hull_light value = 6 }") in text
    assert "check_variable = { llmb_pt_convoy > 9.5 }" in text
    assert "equipment_production_min_factories_archetype id = fighter" not in text


def test_412_a_role_order_normalises_to_its_table_entry(index):
    for said, entry in (("ship_hull_light_1", "ship_hull_light"), ("destroyer", "screen_ship"),
                        ("small_plane_cas_airframe", "cas"), ("infantry_equipment_1",
                                                              "infantry_equipment")):
        out = mb_ops.normalise_order({"name": "production_target",
                                      "arguments": {"equipment": said, "factories": 5}}, index)
        assert out["arguments"]["equipment"] == entry, said
    out = mb_ops.normalise_order({"name": "production_target",
                                  "arguments": {"equipment": "zeppelin_1", "factories": 5}}, index)
    assert out["arguments"]["equipment"] == "zeppelin_1"       # the encode names what is wrong


@needs_game
def test_412_production_target_on_a_hull_and_a_role_encodes_live_on_the_install():
    channel = baked.offline_channel(INSTALL, "GER")
    tables, _domains = mb_ops.live_tables(channel.index, "GER", plan={"rules": [{"id": "open"}]})
    ops = mb_ops.all_ops(lambda tag, order: ("", 0.0))
    tables, table = mb_ops.with_op_tables(tables, ops), mb_ops.op_table(ops)
    families = tables.extra["prod.families"]
    assert {"ship_hull_light", "ship_hull_heavy", "ship_hull_carrier", "screen_ship", "convoy",
            "fighter", "cas", "cv_fighter", "infantry_equipment"} <= set(families)
    assert not {"small_plane_airframe", "medium_plane_airframe"} & set(families)
    assert isinstance(live_routes.route("production_target"), live_routes.Live)
    for said, entry, factories in (("ship_hull_light_2", "ship_hull_light", 10),
                                   ("fighter", "fighter", 20),
                                   ("CAS_equipment_1", "cas", 8),
                                   ("small_plane_cas_airframe_1", "cas", 3)):
        order = mb_ops.normalise_order({"name": "production_target", "arguments": {
            "equipment": said, "factories": factories}}, channel.index)
        name, args = mb_ops.order_to_op(order, table)
        op, numbers = mb_ops.encode_installed(name, args, tables, table)
        assert op == mb_ops.OP_PROD_TARGET and numbers[1] == factories
        assert tables.value("prod.families", numbers[0]) == entry


# --- the production screen: what a person does there, and the route the model has -----------------

def test_412_the_production_view_names_a_route_for_each_screen_action():
    actions = production.SCREEN_ACTIONS
    for key in ("open a line / keep factories on an equipment", "close a line / take factories off",
                "line priority (the arrows)", "factories on one line (+/-)", "ship and plane mix",
                "licensed production"):
        assert key in actions
        assert actions[key].split(":")[0] in ("direct", "AI steering", "none"), key
    assert actions["line priority (the arrows)"].startswith("none")
    assert "production_target" in actions["open a line / keep factories on an equipment"]


@needs_game
def test_412_a_role_and_a_hull_target_posted_live_set_their_variables_in_the_fake_game(tmp_path):
    """op 21 through the generated dispatch: the leaf of a role and of a hull copies the number into
    the variable the band file keys on (the strategies themselves need the real game)."""
    from hoi4_harness.fakememgame import FakeGame
    from memgame_helpers import session, session_ready

    channel = baked.offline_channel(INSTALL, "GER")
    tables, domains = mb_ops.live_tables(channel.index, "GER", plan={"rules": []})
    ops = [op for op in mb_ops.all_ops(mb_ops.baked_body_fn(channel)) if op.op == mb_ops.OP_PROD_TARGET]
    mod = tmp_path / "mod"
    mb_ops.install(mod, ["GER"], tables, ops, domains={"province": domains["province"][:3]})
    texts = [(mod / rel).read_text(encoding="utf-8")
             for rel in (mb_ops.ops_file("GER"), mb_ops.sub_file("GER"), mb_ops.DISPATCH_TAGS_FILE)]
    game = FakeGame(("GER",), seed=5, extra_texts=texts, rate=2.0)
    game.advance(2)
    s = session(game, ("GER",), tmp_path / "run", mod_dir=mod)
    session_ready(game, s)
    ger = game.vm.countries["GER"]
    for family, factories in (("fighter", 20), ("ship_hull_light", 10), ("convoy", 6),
                              ("cv_naval_bomber", 2)):
        ack = s.post("GER", "prod_target", {"family": family, "factories": factories})
        assert getattr(ack, "ok", None) == 1, (family, ack)
        assert game.vm.get(ger, f"llmb_pt_{family}") == factories
    assert game.vm.unknown == [], game.vm.unknown[:5]


def test_412_review_carrier_suicide_planes_and_derived_land_families(index, tmp_path):
    # review of #412: ai_type cv_suicide is its own role, and duplicate_archetypes' land families
    # (medium_tank_destroyer_chassis) get a live table entry and bands like any family
    assert "cv_suicide" in production.ROLES and "cv_interceptor" in production.ROLES
    game = tmp_path / "g2"
    for folder in ("country_tags", "units/equipment"):
        (game / "common" / folder).mkdir(parents=True)
    (game / "common" / "country_tags" / "t.txt").write_text('GER = "countries/Germany.txt"\n',
                                                            encoding="utf-8")
    (game / "common" / "units" / "equipment" / "a.txt").write_text(EQUIPMENT + """
duplicate_archetypes = {
	cv_small_plane_suicide_airframe = { archetype = cv_small_plane_airframe type = suicide }
}
equipments = {
	medium_tank_chassis = { is_archetype = yes is_buildable = no type = armor }
}
duplicate_archetypes = {
	medium_tank_destroyer_chassis = { archetype = medium_tank_chassis type = { armor anti_tank } }
}
""", encoding="utf-8")
    idx = IdentifierIndex.build(Playset.from_paths(game))
    assert production.target_id("cv_small_plane_suicide_airframe", idx) == ("cv_suicide", production.ROLE)
    families = production.live_families(idx)
    assert "medium_tank_destroyer_chassis" in families
    assert "cv_small_plane_suicide_airframe" not in families and "small_plane_cas_airframe" not in families
    text = "\n".join(production.band_text(idx, "GER", {"rules": []}))
    assert ("type = equipment_production_min_factories_archetype id = medium_tank_destroyer_chassis "
            "value = 6") in text
