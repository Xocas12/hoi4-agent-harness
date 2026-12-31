"""The designs and templates_detail views and the design_equipment / edit_template plan orders
(designs.py, template_designer.py), on an invented playset and a small hand-written save.

The designer files are test_designers.FILES (the shapes of the game's module/chassis/upgrade files);
the units, equipment and division-designer defines below are invented in the shapes of
``common/units/*.txt``, ``common/units/equipment/*.txt`` and ``common/defines``.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, designs, dlc, hooks, template_designer
from hoi4_harness.fakegame import write_demo_playset
from hoi4_harness.identifiers import IdentifierIndex, Playset
from test_designers import FILES, NSB

UNIT_FILES = {
    "common/defines/01_division_designer.lua": """NDefines = { NMilitary = {
	BASE_DIVISION_BRIGADE_GROUP_COST = 20,
	BASE_DIVISION_BRIGADE_CHANGE_COST = 5,
	BASE_DIVISION_SUPPORT_SLOT_COST = 10,
	MAX_DIVISION_BRIGADE_WIDTH = 5,
	MAX_DIVISION_BRIGADE_HEIGHT = 5,
	MAX_DIVISION_SUPPORT_HEIGHT = 5,
} }
""",
    "common/units/demo_units.txt": """sub_units = {
	infantry = {
		group = infantry active = yes combat_width = 2 max_strength = 25 max_organisation = 60
		manpower = 1000 training_time = 90
		need = { infantry_equipment = 100 }
	}
	cyclists = {
		group = infantry active = yes combat_width = 2 max_strength = 25 max_organisation = 60
		manpower = 1000 training_time = 90 maximum_speed = 0.5
		need = { infantry_equipment = 100 }
	}
	artillery_brigade = {
		group = combat_support active = no combat_width = 3 max_strength = 2 max_organisation = 0
		manpower = 500 training_time = 120
		need = { artillery_equipment = 12 }
	}
	demo_armor = {
		group = armor active = yes combat_width = 2 max_strength = 2 max_organisation = 10
		manpower = 500 training_time = 180 breakthrough = 0.5
		need = { demo_tank_chassis = 50 }
	}
	support_artillery = {
		group = support active = yes combat_width = 0 max_strength = 0.2 max_organisation = 0
		manpower = 300 training_time = 120 affects_speed = no
		soft_attack = -0.5 defense = -0.5
		need = { artillery_equipment = 12 }
	}
	engineer = {
		group = support active = yes combat_width = 0 max_strength = 1 max_organisation = 20
		manpower = 300 training_time = 90
		need = { infantry_equipment = 10 }
	}
	anti_tank = {
		group = support active = yes combat_width = 0 max_strength = 1 max_organisation = 0
		need = { anti_tank_equipment = 12 }
	}
	hq_infantry = {
		group = infantry active = yes combat_width = 2 allow_in_non_army_hq = no
		need = { infantry_equipment = 10 }
	}
}
""",
    "common/units/equipment/infantry.txt": """equipments = {
	infantry_equipment = {
		is_archetype = yes is_buildable = no
		maximum_speed = 4 defense = 20 breakthrough = 2 soft_attack = 3 hard_attack = 0.5
		build_cost_ic = 0.5
	}
	infantry_equipment_1 = { year = 1918 archetype = infantry_equipment active = yes }
	infantry_equipment_2 = { year = 1939 archetype = infantry_equipment soft_attack = 6 hard_attack = 1 }
	artillery_equipment = { is_archetype = yes is_buildable = no maximum_speed = 4 build_cost_ic = 3 }
	artillery_equipment_1 = {
		year = 1934 archetype = artillery_equipment soft_attack = 25 hard_attack = 2 defense = 10
		breakthrough = 6
	}
	anti_tank_equipment = { is_archetype = yes soft_attack = 1 hard_attack = 20 }
	anti_tank_equipment_1 = { year = 1936 archetype = anti_tank_equipment }
}
""",
    "common/technologies/demo_units.txt": """technologies = {
	demo_artillery = { enable_subunits = { artillery_brigade } enable_equipments = { artillery_equipment_1 } }
	demo_rifles = { enable_equipments = { infantry_equipment_2 } }
}
""",
}

TECHS = ("demo_chassis_a", "demo_chassis_b", "demo_guns", "demo_engines", "demo_extras", "demo_big_guns",
         "demo_hull_tech", "demo_air_tech", "engine_tech_1", "demo_artillery", "demo_rifles")


def _equipment(entries: list[tuple[str, str]]) -> str:
    return "equipments={\n" + "".join(f"\t{t}={{\n{body}\t}}\n" for t, body in entries) + "}\n"


def save_text(army_xp: float = 40.0) -> str:
    techs = "".join(f"\t\t\t\t{t}={{\n\t\t\t\t\tlevel=1\n\t\t\t\t}}\n" for t in TECHS)
    equipment = _equipment([
        ("infantry_equipment_1", '\t\tid={ id=1 type=70 }\n\t\tcreator="SWE"\n'),
        ("infantry_equipment_2", '\t\tid={ id=2 type=70 }\n\t\tcreator="SWE"\n'),
        ("artillery_equipment_1", '\t\tid={ id=3 type=70 }\n\t\tcreator="SWE"\n'),
        ("anti_tank_equipment_1", '\t\tid={ id=4 type=70 }\n\t\tcreator="GER"\n'),
        ("demo_tank_chassis_1", '\t\tid={ id=10 type=70 }\n\t\tversion=0\n\t\tis_frame=yes\n'
                                '\t\tcreator="SWE"\n\t\tupgrades={\n\t\t\tupgrades={\n\t\t\t}\n\t\t}\n'
                                '\t\tmodules={\n\t\t\tturret_type_slot=turret_one\n'
                                '\t\t\tengine_slot=engine_gas\n\t\t}\n'),
        ("demo_tank_chassis_1", '\t\tid={ id=11 type=70 }\n\t\tname="Strv m/37"\n\t\tversion=1\n'
                                '\t\tparent_id={ id=10 type=70 }\n\t\tis_frame=no\n\t\tcreator="SWE"\n'
                                '\t\tupgrades={\n\t\t\tupgrades={\n\t\t\t\t{ demo_engine_upgrade 2}\n'
                                '\t\t\t}\n\t\t}\n\t\tmodules={\n\t\t\tturret_type_slot=turret_one\n'
                                '\t\t\tgun_slot=gun_big\n\t\t\tengine_slot=engine_gas\n\t\t}\n'),
        ("demo_tank_chassis_1", '\t\tid={ id=12 type=70 }\n\t\tname="Strv m/31"\n\t\tversion=2\n'
                                '\t\tobsolete=yes\n\t\tis_frame=no\n\t\tcreator="SWE"\n'
                                '\t\tmodules={\n\t\t\tturret_type_slot=turret_plain\n'
                                '\t\t\tengine_slot=engine_gas\n\t\t}\n'),
        ("old_car_1", '\t\tid={ id=20 type=70 }\n\t\tname="Pansarbil m/31"\n\t\tversion=1\n'
                      '\t\tcreator="SWE"\n\t\tupgrades={\n\t\t\tupgrades={\n\t\t\t\t{ car_gun_upgrade 2}\n'
                      '\t\t\t}\n\t\t}\n'),
        ("demo_tank_chassis_1", '\t\tid={ id=30 type=70 }\n\t\tname="Foreign"\n\t\tversion=1\n'
                                '\t\tcreator="GER"\n\t\tmodules={\n\t\t\tengine_slot=engine_gas\n\t\t}\n'),
    ])
    templates = (
        "division_templates={\n"
        "\tdivision_template={\n\t\tname=\"Infanteri\"\n\t\tcountry=\"SWE\"\n"
        "\t\tsupport={\n\t\t\tsupport_artillery={ x=0 y=0 }\n\t\t}\n"
        "\t\tregiments={\n" + "".join(f"\t\t\tinfantry={{ x={x} y={y} }}\n"
                                       for x in range(3) for y in range(3)) + "\t\t}\n\t}\n"
        "\tdivision_template={\n\t\tname=\"Pansar\"\n\t\tcountry=\"SWE\"\n"
        "\t\tregiments={\n\t\t\tdemo_armor={ x=0 y=0 }\n\t\t\tdemo_armor={ x=0 y=1 }\n\t\t}\n\t}\n"
        "\tdivision_template={\n\t\tname=\"Livgardet\"\n\t\tcountry=\"SWE\"\n\t\tis_locked=yes\n"
        "\t\tregiments={\n\t\t\tinfantry={ x=0 y=0 }\n\t\t}\n\t}\n"
        "\tdivision_template={\n\t\tname=\"Fremd\"\n\t\tcountry=\"GER\"\n"
        "\t\tregiments={\n\t\t\tinfantry={ x=0 y=0 }\n\t\t}\n\t}\n"
        "}\n")
    country = (
        "countries={\n\tGER={\n\t\tcapital=64\n\t}\n\tSWE={\n\t\tcapital=1\n"
        "\t\ttechnology={\n\t\t\ttechnologies={\n" + techs + "\t\t\t}\n\t\t}\n"
        f"\t\texperience_status={{\n\t\t\tarmy_experience={army_xp}\n\t\t\tnavy_experience=3\n"
        "\t\t\tair_experience=0\n\t\t}\n\t}\n}\n")
    return 'HOI4txt\ndate="1939.1.1.12"\n' + equipment + templates + country


@pytest.fixture
def world(tmp_path, monkeypatch):
    root = write_demo_playset(tmp_path / "playset")
    for relative, text in {**FILES, **UNIT_FILES}.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    old = root / "common/units/equipment/old_car.txt"
    old.write_text("equipments = {\n\told_car = { is_archetype = yes }\n"
                   "\told_car_1 = { archetype = old_car year = 1931 }\n}\n", encoding="utf-8")
    index = IdentifierIndex.build(Playset.from_paths(root, dlc=dlc.explicit([NSB])))
    save = tmp_path / "autosave.hoi4"
    save.write_text(save_text(), encoding="utf-8")
    monkeypatch.setattr(designs, "_SAVES", {})
    monkeypatch.setattr(designs, "_CACHE", {})
    monkeypatch.setattr(designs, "_TEXT", {})
    ctx = hooks.ViewContext(index, "SWE", "GER", save, None)
    return SimpleNamespace(index=index, save=save, ctx=ctx, channel=SimpleNamespace(index=index))


def compile_order(world, name, args):
    lines, cost = baked._order(world.channel, "SWE", {"name": name, "arguments": args})
    assert cost == 0.0
    return " ".join(lines)


# --- registration ---------------------------------------------------------------------------------


def test_the_plugins_are_listed_and_register_their_views_and_orders():
    assert "designs" in hooks.PLUGINS and "template_designer" in hooks.PLUGINS
    hooks.load()
    assert {"designs", "templates_detail"} <= set(hooks.VIEWS)
    assert {"design_equipment", "edit_template"} <= set(hooks.ORDERS)
    # They add to the plan's own orders, they do not shadow one of them.
    assert "edit_template" not in baked.ACTIONS and "design_equipment" not in baked.ACTIONS
    assert "designs (" in baked._look_offer()


# --- the designs view -----------------------------------------------------------------------------


def test_designs_view_lists_own_current_designs_with_stats_and_what_research_unlocked(world):
    out = designs.designs_view(world.ctx, None)
    tank = out["by_designer"]["tank"]
    assert out["experience"] == {"army": 40.0, "navy": 3.0, "air": 0.0}
    assert len(tank["current"]) == 1 and tank["current"][0].startswith("Strv m/37 [demo_tank_chassis_1 v1]")
    assert tank["obsolete_hidden"] == 1 and tank["default_designs"] == ["demo_tank_chassis_1 v0"]
    # GER's design with the same chassis is not ours.
    assert "Foreign" not in str(out)
    assert out["older_style"] == ["Pansarbil m/31 [old_car_1 v1] car_gun_upgrade=2"]
    unlocked = tank["unlocked"]
    assert unlocked["chassis"] == ["demo_tank_chassis_1", "demo_tank_chassis_2"]
    assert "gun_big" in unlocked["modules"]["demo_gun_big"]
    assert "orphan_special" not in str(unlocked)      # no technology unlocks it
    assert out["by_designer"]["ship"]["designer"] != "on"   # Man the Guns is off in this playset
    assert len(str(out)) < 15000


def test_a_design_by_name_shows_its_modules_and_the_designers_sum(world):
    out = designs.designs_view(world.ctx, "strv m/37")
    assert out["type"] == "demo_tank_chassis_1" and out["version"] == 1
    assert out["parent"] == "demo_tank_chassis_1 v0 (default design)"
    stats = out["stats"]
    # chassis maximum_speed 4 + engine_gas 0.5 + 2 upgrade levels x 0.1 = 4.7
    assert stats["maximum_speed"] == pytest.approx(4.7)
    # chassis build_cost_ic 2 + turret_one 1 = 3; hard_attack from gun_big
    assert stats["build_cost_ic"] == 3 and stats["hard_attack"] == 20 and stats["breakthrough"] == 7
    assert "special_slot_1" in out["empty_slots"]
    gun = next(m for m in out["modules"] if m["slot"] == "gun_slot")
    assert gun["module"] == "gun_big"


def test_designs_view_answers_a_module_id_and_an_unknown_one(world):
    assert designs.designs_view(world.ctx, "gun_big")["unlocked"] is True
    assert designs.designs_view(world.ctx, "turret_two")["type"] == "module"
    assert "nearest" in designs.designs_view(world.ctx, "Strv m/38")
    assert designs.designs_view(world.ctx, "Pansarbil m/31")["older_style"] is True


def test_the_older_style_upgrade_is_multiplied_per_level(world):
    chassis = world.index.designers().chassis["demo_tank_chassis_1"]
    effects = {"up": ({"soft_attack": 1}, {"soft_attack": 0.1})}
    got = designs.design_stats(world.index.designers(), chassis, {"gun_slot": "gun_small_1"}, {"up": 2},
                               effects)
    # (gun 4 + 2 x 1) x (1 + 2 x 0.1)
    assert got["soft_attack"] == pytest.approx(7.2)


# --- design_equipment ------------------------------------------------------------------------------


def test_design_equipment_from_a_saved_parent_charges_army_experience_behind_the_games_test(world):
    designs.remember(world.ctx)
    text = compile_order(world, "design_equipment", {
        "kind": "tank", "base": "demo_tank_chassis_1", "name": "Strv m-38", "parent": "Strv m/37",
        "modules": {"engine_slot": "engine_diesel"}})
    assert text.startswith("if = { limit = { has_dlc = \"No Step Back\" has_tech = demo_chassis_a")
    assert "has_tech = demo_engines" in text
    # convert gas -> diesel (related by category): define 3 + diesel's xp_cost 1 = 4
    assert "has_army_experience > 4 }" in text
    assert ('create_equipment_variant = { name = "Strv m-38" type = demo_tank_chassis_1 '
            "parent_version = 1") in text
    assert "modules = { engine_slot = engine_diesel }" in text
    assert "army_experience = -4" in text
    # the marker sits inside the guard: the rule retries until the game lets it through
    assert text.rstrip().endswith('" }') and 'log = "LLMB|v5|click|d' in text
    body, _done = baked._done_flag(text, "llmb_plan_x")
    assert body.index("set_country_flag") > body.index("army_experience = -4")


def test_design_equipment_without_a_save_starts_from_the_chassis_default(world):
    text = compile_order(world, "design_equipment", {
        "kind": "tank", "base": "demo_tank_chassis_1", "name": "Ny", "modules": {"gun_slot": "gun_big"}})
    assert "parent_version" not in text and "army_experience = -" in text
    with pytest.raises(baked.PlanError, match="none has been read"):
        compile_order(world, "design_equipment", {
            "kind": "tank", "base": "demo_tank_chassis_1", "name": "Ny", "parent": "1",
            "modules": {"gun_slot": "gun_big"}})


@pytest.mark.parametrize("args, why", [
    ({"kind": "tank", "base": "demo_tank_chassis", "name": "X", "modules": {"gun_slot": "gun_big"}},
     "archetype"),
    ({"kind": "tank", "base": "demo_tank_chassis_1", "name": "X\"; bad", "modules": {}},
     "name is|no argument may hold"),
    ({"kind": "tank", "base": "demo_tank_chassis_1", "name": "X", "modules": {"gun_slot": "orphan_special"}},
     "does not go in slot"),
    ({"kind": "tank", "base": "demo_tank_chassis_1", "name": "X", "modules": {}}, "unchanged"),
    ({"kind": "ship", "base": "demo_hull_1", "name": "X", "modules": {"fixed_battery_slot": "battery_1"}},
     "Man the Guns"),
])
def test_design_equipment_refuses_what_the_designer_would_not_take(world, args, why):
    designs.remember(world.ctx)
    with pytest.raises(baked.PlanError, match=why):
        compile_order(world, "design_equipment", args)


# --- templates_detail -----------------------------------------------------------------------------


def test_templates_detail_computes_the_designers_numbers(world):
    out = template_designer.templates_view(world.ctx, None)
    assert out["army_experience"] == 40.0
    rows = {r.split(":")[0]: r for r in out["templates"]}
    assert set(rows) == {"Infanteri", "Pansar", "Livgardet (locked)"}
    detail = template_designer.templates_view(world.ctx, "Infanteri")
    totals = detail["totals"]
    # 9 infantry with infantry_equipment_2 (soft 6, defence 20 from the archetype) and support
    # artillery at half soft attack and half defence (artillery_equipment_1: soft 25, def 10)
    assert totals["soft_attack"] == pytest.approx(9 * 6 + 12.5)
    assert totals["defense"] == pytest.approx(9 * 20 + 5)
    assert totals["breakthrough"] == pytest.approx(9 * 2 + 6)
    assert totals["width"] == "18" and totals["hp"] == pytest.approx(225.2)
    assert totals["org"] == pytest.approx(54.0)          # (9 x 60 + 0) / 10
    assert totals["speed"] == 4.0                        # the artillery does not count for speed
    assert totals["cost_ic"] == pytest.approx(9 * 100 * 0.5 + 12 * 3)
    assert detail["per_sub_unit"]["infantry"]["equipment"] == {"infantry_equipment": "infantry_equipment_2"}
    assert detail["columns"] == {"0": ["infantry"] * 3, "1": ["infantry"] * 3, "2": ["infantry"] * 3}


def test_a_tank_battalion_uses_the_newest_current_design(world):
    detail = template_designer.templates_view(world.ctx, "Pansar")
    tank = detail["per_sub_unit"]["demo_armor"]
    assert tank["equipment"] == {"demo_tank_chassis": "Strv m/37"}
    assert tank["breakthrough"] == pytest.approx(7 * 1.5)     # turret 7, battalion +50%
    assert tank["hard"] == 20 and tank["cost_ic"] == 150


def test_templates_detail_offers_only_what_can_be_added(world):
    can = template_designer.templates_view(world.ctx, None)["can_add"]
    assert "artillery_brigade" in can["battalions"] and "infantry" in can["battalions"]
    assert "hq_infantry" not in can["battalions"]              # Army HQ only
    assert "anti_tank" not in can["support"]                   # no anti-tank gun researched
    assert "engineer" in can["support"]


# --- edit_template --------------------------------------------------------------------------------


def test_edit_template_adds_and_charges_the_designers_price(world):
    designs.remember(world.ctx)
    text = compile_order(world, "edit_template", {
        "template": "Infanteri", "add_battalions": [{"type": "infantry", "count": 2},
                                                     {"type": "artillery_brigade", "count": 1}],
        "add_support": ["engineer"]})
    # infantry fills column 0 (rows 3 and 4); the artillery opens column 3: 2x5 + (20 + 5) + 10
    assert ("add_units_to_division_template = { template_name = \"Infanteri\" regiments = { "
            "infantry = 0 infantry = 0 artillery_brigade = 3 } support = { engineer = 0 } }") in text
    assert "army_experience = -45" in text
    assert text.startswith('if = { limit = { has_template = "Infanteri" has_tech = demo_artillery '
                           "has_army_experience > 44.99 }")
    assert 'log = "LLMB|v5|click|d' in text


def test_edit_template_fills_a_column_of_five_then_moves_on(world):
    designs.remember(world.ctx)
    text = compile_order(world, "edit_template", {
        "template": "Infanteri", "add_battalions": [{"type": "infantry", "count": 7}]})
    assert "regiments = { " + "infantry = 0 " * 2 + "infantry = 1 " * 2 + "infantry = 2 " * 2 \
        + "infantry = 3 }" in text
    assert "army_experience = -55" in text                  # 7 x 5 + one new column 20


@pytest.mark.parametrize("args, why", [
    ({"template": "Livgardet", "add_support": ["engineer"]}, "locked"),
    ({"template": "Fremd", "add_support": ["engineer"]}, "no template"),
    ({"template": "Infanteri", "add_support": ["support_artillery"]}, "already has"),
    ({"template": "Infanteri", "add_support": ["anti_tank"]}, "no anti_tank_equipment"),
    ({"template": "Infanteri", "add_battalions": [{"type": "hq_infantry", "count": 1}]}, "Army HQ"),
    ({"template": "Infanteri", "add_battalions": [{"type": "engineer", "count": 1}]}, "not a battalion"),
    ({"template": "Infanteri", "remove_battalions": [{"type": "infantry", "count": 1}]}, "nothing to add"),
    ({"template": "Infanteri", "add_battalions": [{"type": "infantry", "count": 1}],
      "remove_battalions": [{"type": "infantry", "count": 1}]}, "only adds"),
    ({"template": "Infanteri", "add_battalions": [{"type": "cyclists", "count": 17}]}, "no room"),
])
def test_edit_template_refuses_what_a_player_cannot_do(world, args, why):
    designs.remember(world.ctx)
    with pytest.raises(baked.PlanError, match=why):
        compile_order(world, "edit_template", args)


def test_edit_template_needs_a_save(world):
    with pytest.raises(baked.PlanError, match="none has been read yet"):
        compile_order(world, "edit_template", {"template": "Infanteri", "add_support": ["engineer"]})


def test_the_header_hook_remembers_the_save_for_the_orders(world):
    assert designs._note_save(world.ctx) == []
    assert designs._SAVES["SWE"] == Path(world.save)


# --- review fixes ----------------------------------------------------------------------------------


@pytest.mark.parametrize("flag, marked", [("false", False), ("no", False), (False, False), ("", False),
                                          ("true", True), (True, True), ("yes", True)])
def test_obsolete_older_reads_a_written_false_as_false(world, flag, marked):
    designs.remember(world.ctx)
    text = compile_order(world, "design_equipment", {
        "kind": "tank", "base": "demo_tank_chassis_1", "name": "Strv m-38", "parent": "Strv m/37",
        "modules": {"engine_slot": "engine_diesel"}, "obsolete_older": flag})
    assert ("mark_older_equipment_obsolete = yes" in text) is marked


def test_edit_template_refuses_a_name_two_templates_share(world, tmp_path):
    text = save_text().replace('name="Pansar"', 'name="Infanteri"')
    save = tmp_path / "twins.hoi4"
    save.write_text(text, encoding="utf-8")
    designs.remember(hooks.ViewContext(world.index, "SWE", "GER", save, None))
    with pytest.raises(baked.PlanError, match="2 templates named"):
        compile_order(world, "edit_template", {"template": "Infanteri", "add_support": ["engineer"]})


@pytest.mark.parametrize("count", [2.5, True, "x", None])
def test_edit_template_count_is_a_whole_number(world, count):
    designs.remember(world.ctx)
    with pytest.raises(baked.PlanError, match="whole number"):
        compile_order(world, "edit_template", {
            "template": "Infanteri", "add_battalions": [{"type": "infantry", "count": count}]})


def test_edit_template_takes_one_support_company_given_as_a_string(world):
    designs.remember(world.ctx)
    text = compile_order(world, "edit_template", {"template": "Infanteri", "add_support": "engineer"})
    assert "support = { engineer = 0 }" in text and "army_experience = -10" in text


def test_two_countries_read_from_one_save_in_parallel_threads(world):
    from concurrent.futures import ThreadPoolExecutor

    designs.remember(world.ctx)
    designs.remember(hooks.ViewContext(world.index, "GER", "SWE", world.save, None))
    with ThreadPoolExecutor(max_workers=4) as pool:
        got = list(pool.map(designs.own_save, ["SWE", "GER"] * 20))
    assert all(g is not None for g in got)
    assert {g.tag for g in got} == {"SWE", "GER"}
    assert len(designs._TEXT) == 1               # the save was read once, not once per country


def test_the_overview_lists_the_newest_designs_up_to_its_cap(world, monkeypatch):
    monkeypatch.setattr(designs, "MAX_ROWS", 0)
    tank = designs.designs_view(world.ctx, None)["by_designer"]["tank"]
    assert tank["current"] == [] and tank["older_current_not_listed"] == 1
