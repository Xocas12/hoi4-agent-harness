"""The construction, production and MIO screens, and their orders, on a small synthetic game."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, hooks, industry_save, mio, production
from hoi4_harness.event_steer import _Doc
from hoi4_harness.identifiers import Playset, StateInfo

SAVE = """HOI4txt
date="1939.10.1.2"
equipments={
	infantry_equipment_1={
		id={ id=7 type=70 }
		creator="SOV"
	}
	light_tank_chassis_2={
		id={ id=20 type=70 }
		name="BT-7"
		creator="SOV"
	}
	light_tank_chassis_2={
		id={ id=21 type=70 }
		name="BT-7"
		creator="SOV"
	}
	fighter_equipment_1={
		id={ id=30 type=70 }
		name="Bf 109"
		creator="GER"
	}
}
provinces={
	11={
		buildings={
			naval_base={
				level=2
			}
		}
	}
	12={
		controller="GER"
	}
}
states={
	1={
		buildings={
			industrial_complex={
				level=2
			}
			arms_factory={
				level=1
			}
			infrastructure={
				level=3
			}
		}
		owner="SOV"
		state_category=city
		extra_shared_slots=1
	}
	2={
		buildings={
			industrial_complex={
				level=1
			}
		}
		owner="SOV"
		controller="GER"
		state_category=town
	}
	3={
		owner="GER"
		state_category=city
	}
}
countries={
	GER={
		production={
			production_licenses={
				owned_license={
					owner="GER"
					giver="ITA"
					lended_cic=2
					required_cic=2
					equipment={ id=99 type=70 }
				}
			}
		}
	}
	SOV={
		technology={
			technologies={
				construction1={
					level=1
				}
			}
		}
		resources={
			produced={
				steel=40
				oil=10
			}
			imported={
				rubber=5
			}
			exported={
				steel=8
			}
			origin={
				country="SOV"
				state=1
				resources={
					steel=40
				}
			}
		}
		production={
			production_licenses={
				owned_license={
					owner="SOV"
					giver="GER"
					lended_cic=0
					required_cic=1
					equipment={ id=30 type=70 }
				}
			}
			military_lines={
				id={ id=5 type=56 }
				produced=4.5
				active_factories=2
				priority=0
				amount=-1
				speed=10
				cost=4
				requested_factories=3
				equipment_variant_index={ id=20 type=70 }
				factory_efficiencies={
					80.00000 60.00000 10.00000
				}
				resources={
					{
						resource=steel
						amount=2
						need=1
					}
					{
					}
				}
				industrial_manufacturer={ id=44 type=79 }
			}
			general_lines={
				building={
					id={ id=1 type=59 }
					produced=3600
					active_factories=15
					priority=0
					amount=2
					speed=225
					cost=7200
					building={
						template=arms_factory
						location=1
					}
				}
				building={
					id={ id=2 type=59 }
					priority=1
					amount=1
					cost=5000
					building={
						template=naval_base
						location=11
					}
				}
			}
			equipments={
				equipment={
					id={ id=20 type=70 }
					amount=10
				}
				equipment={
					id={ id=21 type=70 }
					amount=5
				}
				equipment={
					id={ id=7 type=70 }
					amount=300
				}
			}
			industrial_organisations={
				SOV_tank_org={
					id={ id=44 type=79 }
					funds=389.5
					size=2
					points=1
					unlocked={
						trait="t_root"
					}
					unlocked={
						trait="t_left"
					}
					allowed_policies={
						mio_policy_a
					}
					flags={
						llmb_pref_t_deep={
							value=1
						}
					}
				}
			}
			policies={
				mio_policy_a={
					cost=25
					cooldown=180
				}
			}
		}
	}
	ITA={
		production={
			production_licenses={
				owned_license={
					owner="ITA"
					giver="SOV"
					lended_cic=1
					required_cic=2
					equipment={ id=20 type=70 }
				}
			}
		}
	}
}
"""

BUILDINGS = """buildings = {
	infrastructure = { base_cost = 6000 level_cap = { state_max = 5 } }
	arms_factory = { base_cost = 7200 level_cap = { shares_slots = yes state_max = 20 } }
	industrial_complex = { base_cost = 10800 level_cap = { shares_slots = yes state_max = 20 } }
	naval_base = { base_cost = 5000 level_cap = { province_max = 10 } }
}
"""

GENERIC = """generic_tank = {
	allowed = { always = yes }
	equipment_type = { mio_cat_eq_all_light_tank }
	trait = {
		token = t_root
		name = t_root
		equipment_bonus = { reliability = 0.05 }
	}
	trait = {
		token = t_left
		any_parent = { t_root }
		mutually_exclusive = { t_right }
		ai_will_do = { base = 2 }
	}
	trait = {
		token = t_right
		any_parent = { t_root }
		mutually_exclusive = { t_left }
	}
	trait = {
		token = t_deep
		all_parents = { t_left t_root }
	}
	trait = {
		token = t_gone
	}
}
"""

SOV_ORG = """SOV_tank_org = {
	include = generic_tank
	visible = {
		IF = { limit = { FROM = { original_tag = SOV } } FROM = { has_completed_focus = SOV_tank_plan } }
		IF = { limit = { FROM = { original_tag = ETH } } FROM = { has_completed_focus = ETH_other } }
	}
	remove_trait = { t_gone }
	override_trait = {
		token = t_right
		equipment_bonus = { armor_value = 0.1 }
	}
	add_trait = {
		token = sov_special
		name = sov_special
		any_parent = { t_deep }
	}
}
"""


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def game(tmp_path):
    root = tmp_path / "game"
    _write(root, "common/buildings/00_buildings.txt", BUILDINGS)
    for category, slots in (("city", 6), ("town", 4)):
        _write(root, f"common/state_category/{category}.txt",
               f"state_categories = {{ {category} = {{ local_building_slots = {slots} }} }}\n")
    _write(root, "common/technologies/industry.txt",
           "technologies = {\n\tconstruction1 = {\n\t\tglobal_building_slots_factor = 0.2\n\t}\n}\n")
    folder = "common/military_industrial_organization/organizations"
    _write(root, f"{folder}/00_generic_organization.txt", GENERIC)
    _write(root, f"{folder}/SOV_organization.txt", SOV_ORG)
    _write(root, "localisation/english/x_l_english.yml",
           'l_english:\n SOV_tank_org: "$tank_works$"\n tank_works: "Tank Works"\n t_root: "Root"\n')
    playset = Playset.from_paths(root)
    states = {"1": StateInfo("1", "S1", "Moskva", "SOV", frozenset({"10", "11"})),
              "2": StateInfo("2", "S2", "Kiev", "SOV", frozenset({"12"})),
              "3": StateInfo("3", "S3", "Berlin", "GER", frozenset())}
    index = SimpleNamespace(playset=playset, states=states, tags={"SOV", "GER", "ITA"})
    save = tmp_path / "save.hoi4"
    save.write_text(SAVE, encoding="utf-8")
    industry_save._CACHE.clear()
    return SimpleNamespace(index=index, save=save, root=root)


def _ctx(game, tag="SOV"):
    return hooks.ViewContext(game.index, tag, "GER", game.save, None)


def test_plugins_are_listed_and_register():
    assert "production" in hooks.PLUGINS and "mio" in hooks.PLUGINS
    hooks.load()
    for name in ("construction", "production", "mio"):
        assert name in hooks.VIEWS
    for name in ("construction_target", "construction_level_target", "prefer_mio_trait",
                 "unlock_mio_trait", "attach_mio_policy"):
        assert name in hooks.ORDERS


def test_the_save_reader_keeps_only_what_the_screens_show():
    industry = industry_save.read(SAVE, "SOV")
    assert industry.date == "1939.10.1.2"
    assert set(industry.states) == {"1", "2"}            # owned or controlled, not GER's state 3
    assert industry.designs["30"] == ("fighter_equipment_1", "Bf 109", "GER")
    assert industry.licences_given == [("ITA", ["20"])]
    assert industry.produced == {"steel": 40.0, "oil": 10.0}
    assert industry.state_resources == {"1": {"steel": 40.0}}
    assert industry.technologies == {"construction1"}
    assert industry.province_buildings == {"11": {"naval_base": 2}}
    assert len(industry_save.every(industry.production, "military_lines")) == 1


def test_construction_view_queue_and_slots(game):
    out = production.construction_view(_ctx(game), None)
    assert out["factories_in_states_you_control"] == {"civilian": 2, "military": 1, "dockyards": 0}
    first, second = out["queue"]
    assert first["building"] == "arms_factory" and first["where"] == "1 Moskva"
    assert first["progress"] == "3600/7200 (50%)" and first["days_left"] == 16 and first["levels"] == 2
    assert second["where"] == "province 11 in 1 Moskva"
    # city: 6 slots x1.2 (construction1) = 7, +1 extra = 8; civ 2 + mil 1 used.
    assert "1 Moskva (city): " in out["states"][0] and "shared slots 3/8, free 5" in out["states"][0]
    assert any("2 Kiev (town, occupied by GER)" in s for s in out["states"])
    assert out["resources"]["imported"] == {"rubber": 5.0}


def test_construction_view_one_state(game):
    out = production.construction_view(_ctx(game), "1")
    assert out["shared_slots"]["free"] == 5
    assert out["buildings"]["arms_factory"] == "1/20"
    assert out["province_buildings"] == {"11": {"naval_base": 2}}
    assert out["resources"] == {"steel": 40.0}
    assert len(out["queued_here"]) == 2
    assert "error" in production.construction_view(_ctx(game), "3")


def test_production_view(game):
    out = production.production_view(_ctx(game), None)
    line, = out["lines"]
    assert line["equipment"] == "light_tank_chassis_2 'BT-7'"
    assert line["factories"] == "2/3" and line["efficiency"] == "70%"
    assert line["output"] == "10.0 IC/day, about 2.50 a day"
    assert line["mio"] == "Tank Works (SOV_tank_org)"
    assert line["resource_shortfall"] == {"steel": 1.0}
    assert out["licences_held"] == [{"from": "GER", "equipment": ["fighter_equipment_1 'Bf 109' by GER"],
                                     "civilian_factories_lent": 0.0, "civilian_factories_needed": 1.0}]
    assert out["licences_given"] == [{"to": "ITA", "equipment": ["light_tank_chassis_2 'BT-7'"]}]
    assert out["stockpile"] == {"infantry_equipment_1": 300, "light_tank_chassis_2 'BT-7'": 15}
    one = production.production_view(_ctx(game), "5")
    assert one["factory_efficiencies"] == [80.0, 60.0] and one["resources_used"] == {"steel": 2.0}
    assert "error" in production.production_view(_ctx(game), "999")


def test_412_the_production_view_says_which_route_each_screen_action_has(game):
    out = production.production_view(_ctx(game), None)
    assert out["your_actions"] == production.SCREEN_ACTIONS
    assert out["your_actions"]["line priority (the arrows)"].startswith("none")


def test_views_without_a_save(game):
    ctx = hooks.ViewContext(game.index, "SOV", "GER", None, None)
    assert "error" in production.construction_view(ctx, None)
    assert "error" in production.production_view(ctx, None)
    assert "error" in mio.mio_view(ctx, None)


def test_construction_orders(game):
    index = game.index
    target = production.construction_target
    assert target({"building": "industrial_complex", "count": 85}, "SOV", index) == \
        ["set_variable = { llmb_bt_industrial_complex = 85 }"]
    assert target({"building": "industrial_complex", "clear": True}, "SOV", index) == \
        ["set_variable = { llmb_bt_industrial_complex = 0 }"]
    with pytest.raises(hooks.OrderError, match="province building"):
        production.construction_target({"building": "naval_base", "count": 3}, "SOV", index)
    with pytest.raises(hooks.OrderError, match="no building"):
        production.construction_target({"building": "castle", "count": 3}, "SOV", index)
    assert production.construction_level_target(
        {"building": "infrastructure", "location": 1, "level": 5}, "SOV", index) == \
        ["set_variable = { llmb_blt_infrastructure_1 = 5 }"]
    with pytest.raises(hooks.OrderError, match="at most 5"):
        production.construction_level_target({"building": "infrastructure", "location": 1, "level": 6},
                                             "SOV", index)
    with pytest.raises(hooks.OrderError, match="no state 77"):
        production.construction_level_target({"building": "infrastructure", "location": 77, "level": 2},
                                             "SOV", index)
    assert production.construction_level_target(
        {"building": "naval_base", "location": 11, "level": 4}, "SOV", index) == \
        ["set_variable = { llmb_blt_naval_base_11 = 4 }"]
    with pytest.raises(hooks.OrderError, match="no province 99999"):
        production.construction_level_target({"building": "naval_base", "location": 99999, "level": 2},
                                             "SOV", index)


PLAN = {"rules": [
    {"id": "build", "do": [
        {"name": "construction_target", "arguments": {"building": "arms_factory", "count": 30}},
        {"name": "construction_level_target",
         "arguments": {"building": "infrastructure", "location": 1, "level": 5}},
        {"name": "prefer_mio_trait", "arguments": {"mio": "SOV_tank_org", "trait": "t_deep"}}]},
    {"id": "later", "when": {"after": "1940.1.1"}, "do": [
        {"name": "construction_target", "arguments": {"building": "arms_factory", "count": 50}},
        {"name": "construction_target", "arguments": {"building": "arms_factory", "clear": True}}]},
]}


def test_the_strategy_file_has_one_gated_block_per_target(game):
    files = production.strategies(game.index, "sov", PLAN, [])
    text = files["common/ai_strategy/llmb_SOV_production.txt"]
    _Doc(text)                                                    # balanced braces
    assert text.count("ai_strategy = {") == 3
    assert ("enable = { check_variable = { var = llmb_bt_arms_factory value = 30 compare = equals } }"
            in text)
    # 30 then 50 for the same building: two blocks, each on only at its own value (the game adds
    # the values of active strategies with the same building, so ">=" would make it 80)
    assert "var = llmb_bt_arms_factory value = 50 compare = equals" in text
    assert "ai_strategy = { type = building_target id = arms_factory value = 50 }" in text
    assert ("ai_strategy = { type = building_level_target id = infrastructure target = 1 value = 5 }"
            in text)
    assert "allowed = { original_tag = SOV }" in text and "abort_when_not_enabled = yes" in text
    assert production.strategies(game.index, "SOV", {"rules": []}, []) == {}


def test_mio_definitions_resolve_includes(game):
    lib = mio.library(game.index)
    tree = lib.tree("SOV_tank_org")
    assert list(tree) == ["t_root", "t_left", "t_right", "t_deep", "sov_special"]   # t_gone removed
    assert tree["t_right"].bonuses == "equipment_bonus: armor_value = 0.1"           # overridden
    assert tree["t_deep"].parents == ["t_left", "t_root"] and tree["t_deep"].needed == 2
    assert lib.equipment("SOV_tank_org") == ["mio_cat_eq_all_light_tank"]
    assert mio.path_to("sov_special", tree) == {"sov_special", "t_deep", "t_left", "t_root"}


def test_mio_view(game):
    out = mio.mio_view(_ctx(game), None)
    row, = out["mios"]
    assert row["name"] == "Tank Works" and row["traits"] == "2 of 5"
    assert row["state"] == "size 2, funds 390, 1 unspent point(s)"
    assert row["lines"] == ["light_tank_chassis_2 'BT-7'"] and row["can_take_now"] == ["t_deep"]
    one = mio.mio_view(_ctx(game), "SOV_tank_org")
    status = {t["token"]: t["status"] for t in one["traits"]}
    assert status == {"t_root": "completed", "t_left": "completed", "t_right": "closed by t_left",
                      "t_deep": "can be taken", "sov_special": "needs 1 of t_deep"}
    assert one["policies"] == [{"id": "mio_policy_a", "political_power": 25.0, "cooldown_days": 180.0}]
    assert one["preferred"] == ["t_deep"] and one["unspent_trait_points"] == 1
    assert "error" in mio.mio_view(_ctx(game), "GER_nothing")


def _on_sov_tank(effect: str) -> str:
    return ("every_military_industrial_organization = { limit = { is_military_industrial_organization = "
            f"SOV_tank_org }} {effect} }}")


def test_prefer_mio_trait_and_the_refusals(game):
    line, = mio.prefer_mio_trait({"mio": "SOV_tank_org", "trait": "t_deep"}, "SOV", game.index)
    # The country's own MIO, guarded as the MIO screen is (visible, available, trait still open).
    assert line.startswith("if = { limit = { any_military_industrial_organization = { "
                           "is_military_industrial_organization = SOV_tank_org is_mio_available = yes "
                           "NOT = { is_mio_trait_completed = t_deep } } } ")
    assert _on_sov_tank("set_mio_flag = { flag = llmb_pref_t_deep value = 1 } "
                        "clr_mio_flag = llmb_live") in line
    assert re.search(r'log = "LLMB\|v5\|click\|e[0-9a-f]{10}" }$', line)
    assert "mio:" not in line
    clear, = mio.prefer_mio_trait({"mio": "SOV_tank_org", "trait": "t_deep", "clear": True}, "SOV",
                                  game.index)
    assert _on_sov_tank("clr_mio_flag = llmb_pref_t_deep clr_mio_flag = llmb_live") in clear
    assert "is_mio_available" not in clear
    with pytest.raises(hooks.OrderError, match="has no trait t_gone"):
        mio.prefer_mio_trait({"mio": "SOV_tank_org", "trait": "t_gone"}, "SOV", game.index)
    with pytest.raises(hooks.OrderError, match="no MIO"):
        mio.prefer_mio_trait({"mio": "GER_x", "trait": "t_deep"}, "SOV", game.index)
    # unlock_mio_trait spends the MIO's own next point: the same flag as prefer, never a free trait.
    unlock, = mio.unlock_mio_trait({"mio": "SOV_tank_org", "trait": "t_deep"}, "SOV", game.index)
    assert "set_mio_flag = { flag = llmb_pref_t_deep value = 1 }" in unlock
    assert "complete_mio_trait" not in unlock
    with pytest.raises(hooks.OrderError, match="has no trait t_gone"):
        mio.unlock_mio_trait({"mio": "SOV_tank_org", "trait": "t_gone"}, "SOV", game.index)
    # This playset has no policy files: no policy table, so no policy order.
    with pytest.raises(hooks.OrderError, match="no MIO policy mio_policy_a"):
        mio.attach_mio_policy({"mio": "SOV_tank_org", "policy": "mio_policy_a"}, "SOV", game.index)


def test_the_patched_organisation_file_weights_every_trait(game):
    files = mio.organisation_files(game.index, "SOV", PLAN, [])
    rel = "common/military_industrial_organization/organizations/SOV_organization.txt"
    assert list(files) == [rel]
    text = files[rel]
    assert text.startswith(hooks.patched_header("mio", "SOV"))
    doc = _Doc(text)
    (a, b), = doc.blocks(0, len(text), "SOV_tank_org")
    overrides = {doc.value(x + 1, y, "token"): text[x:y] for x, y in doc.blocks(a + 1, b, "override_trait")}
    on_path = "modifier = { factor = 10 has_mio_flag = llmb_pref_t_deep }"
    off_path = ("modifier = { factor = 0 has_mio_flag = llmb_pref_t_deep NOT = { "
                "is_mio_trait_completed = t_deep } }")
    # Inherited traits get an override of their own, keeping the game's weight (t_left: base = 2).
    assert on_path in overrides["t_root"] and "base = 1" in overrides["t_root"]
    assert on_path in overrides["t_left"] and "base = 2" in overrides["t_left"]
    assert on_path in overrides["t_deep"]
    # An existing override gets the weight added; the MIO's own trait gets it in its block.
    assert off_path in overrides["t_right"] and "armor_value = 0.1" in overrides["t_right"]
    (x, y), = doc.blocks(a + 1, b, "add_trait")
    assert off_path in text[x:y]
    assert "t_gone" not in "".join(overrides)
    # The included generic MIO's file is not touched.
    assert not any("00_generic" in k for k in files)
    assert mio.organisation_files(game.index, "SOV", {"rules": []}, []) == {}


def test_the_plan_compiles_with_the_plugins(game):
    channel = SimpleNamespace(index=game.index)
    compiled = baked.compile_plan(PLAN, "SOV", channel)
    assert not compiled.refused, compiled.refused
    effects = compiled.files[baked.effects_file("SOV")]
    assert "set_variable = { llmb_bt_arms_factory = 30 }" in effects
    assert "set_mio_flag = { flag = llmb_pref_t_deep value = 1 } clr_mio_flag = llmb_live" in effects
    assert "common/ai_strategy/llmb_SOV_production.txt" in compiled.files
    assert "common/military_industrial_organization/organizations/SOV_organization.txt" in compiled.files
    with pytest.raises(baked.PlanError, match="is not a MIO token"):
        baked._order(channel, "SOV", {"name": "unlock_mio_trait", "arguments": {}})


def test_install_and_uninstall_own_the_files(game, tmp_path):
    channel = SimpleNamespace(index=game.index)
    compiled = baked.compile_plan(PLAN, "SOV", channel)
    mod = tmp_path / "mod"
    baked.install(compiled, mod, "SOV")
    org = mod / "common/military_industrial_organization/organizations/SOV_organization.txt"
    strat = mod / "common/ai_strategy/llmb_SOV_production.txt"
    assert org.exists() and strat.exists()
    assert set(hooks.owned_files(mod, "SOV")) >= {org, strat}
    baked.uninstall(mod, "SOV")
    assert not org.exists() and not strat.exists()


def test_government_lines(game):
    ctx = _ctx(game)
    assert production.industry_line(ctx) == [
        "- industry: 2 civilian, 1 military factories, 0 dockyards; 2 constructions queued, "
        "1 production lines (views: construction, production, mio)"]
    assert mio.mio_line(ctx) == ["- MIOs with unspent trait points: SOV_tank_org (1)"]


def test_a_long_queue_and_many_lines_are_capped(game, monkeypatch):
    monkeypatch.setattr(production, "MAX_QUEUE", 1)
    out = production.construction_view(_ctx(game), None)
    assert len(out["queue"]) == 1 and out["queue_not_shown"].startswith("1 more")
    monkeypatch.setattr(production, "MAX_LINES", 0)
    out = production.production_view(_ctx(game), None)
    assert out["lines"] == [] and out["lines_not_shown"] == 1


def test_a_mio_its_visible_trigger_hides_is_not_shown(game):
    lib = mio.library(game.index)
    assert mio.hidden(lib, "SOV_tank_org", "SOV", [])
    assert not mio.hidden(lib, "SOV_tank_org", "SOV", ["SOV_tank_plan"])
    assert not mio.hidden(lib, "SOV_tank_org", "ITA", [])        # no IF names ITA: visible
    assert not mio.hidden(lib, "SOV_tank_org", "SOV", None)      # no save picture: not judged
    world = SimpleNamespace(countries={"SOV": SimpleNamespace(completed=[])})
    ctx = hooks.ViewContext(game.index, "SOV", "GER", game.save, world)
    assert mio.mio_view(ctx, None)["mios"] == []
    assert "traits" not in mio.mio_view(ctx, "SOV_tank_org")      # no tree of a hidden MIO
    assert mio.mio_line(ctx) == []
    world.countries["SOV"].completed = ["SOV_tank_plan"]
    assert [r["token"] for r in mio.mio_view(ctx, None)["mios"]] == ["SOV_tank_org"]


def test_1143_a12_not_paid_licenses_in_the_games_words(game):
    out = production.production_view(_ctx(game), None)
    assert out["alert_strip"] == [
        "Not Paid Licenses: there are countries not lending civilian factories for licensed "
        "production: ITA (1 of 2 lent)",
        "You are not lending all the civilian factories your licences need: from GER (0 of 1 lent)"]
    # GER: its licence to SOV unpaid; it holds ITA's fully paid (2 of 2)
    assert production.production_view(_ctx(game, "GER"), None)["alert_strip"] == [
        "Not Paid Licenses: there are countries not lending civilian factories for licensed "
        "production: SOV (0 of 1 lent)"]
    # ITA: GER pays its licence in full, so only ITA's own unpaid one
    assert production.production_view(_ctx(game, "ITA"), None)["alert_strip"] == [
        "You are not lending all the civilian factories your licences need: from SOV (1 of 2 lent)"]
    assert production.licence_strip([{"from": "X", "civilian_factories_lent": 2.0,
                                       "civilian_factories_needed": 2.0}], []) == []
