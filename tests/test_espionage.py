"""Espionage (#14): the agency view from a save, and the orders that steer the agency's AI."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, espionage, hooks

OPERATIONS = """
operation_steal_tech_army = { ### 3/55
	days = 60
	network_strength = 55
	operatives = 3
	visible = { FROM = { exists = yes } }
	equipment = { infantry_equipment = 500 }
	risk_chance = 0.2
}
operation_coup_government = {
	days = 180
	network_strength = 70
	operatives = 2
	available = { FROM = { has_stability < 0.5 } }
	equipment = { infantry_equipment = 12000 }
}
"""

UPGRADES = """
branch_crypto = {
	upgrade_form_department = {
		modifiers_during_progress = { civilian_factory_use = 8 }
		level = { modifier = { decryption_factor = 0.1 } }
	}
	upgrade_crypto_strength = {
		available = { has_done_agency_upgrade = upgrade_form_department }
		modifiers_during_progress = { civilian_factory_use = 5 }
		level = { modifier = { crypto_strength = 1 } }
		level = { modifier = { crypto_strength = 1 } }
	}
}
branch_defense = {
	upgrade_passive_defense = {
		level = { modifier = { intelligence_agency_defense = 1.5 } }
	}
}
"""

SCORERS = """
operative_mission_no_mission_scorer = { targets = { targets = { "GER" } } }
operative_mission_build_intel_network_scorer = {
	targets = {
		target_array = potential_and_current_enemies
		target_array = global.majors
		score = { base = 100 }
	}
}
operative_mission_quiet_network_scorer = {
	targets = {
	}
}
operative_mission_root_out_resistance_scorer = { targets = { targets = { this } } }
operative_mission_counter_intelligence_scorer = {
	targets = { target_array = faction_members targets = { overlord, this } }
}
operative_mission_boost_ideology_scorer = {
	targets = {
		# TODO
	}
}
"""

SAVE = """HOI4txt
date="1939.10.1.2"
countries={
	GER={
		intelligence_agency={
			name="Abwehr"
			is_created=yes
			upgrade="upgrade_crypto_strength"
			upgrade_progress=12
			operative={
				name="GER_fritz_duquesne"
				skill=2
				traits={ operative_tough operative_commando }
				nationalities={ GER HOL }
				mission={ boost_ideology={ target="HOL" state=7 ideology=fascism } }
				state=on_mission
			}
			operative={
				name="Heinz Kister"
				skill=1
				traits={ operative_seducer }
				operation={ id=23690 type=4713 }
				state=on_operation
			}
			upgrades={ upgrade_form_department=1 upgrade_passive_defense=4 }
			cryptology={ targets={
				{ target="SOV" amount=12000 date="1938.11.4.1" }
				{ target="FRA" decryption=yes amount=6000 }
			} }
			recruitment={ recruitable_operatives={
				{ name="GER_nikolaus_ritter" skill=1 traits={ operative_safe_cracker } }
			} }
			defense=4.95
			max_operative_count=7
			usable_operative_slots=3
			elapsed_days_for_next_slot=25
		}
		operations={
			finished={ operation_collaboration_government={ FRA 4 } }
			running={
				operation_collaboration_government={
					id={ id=6079 type=4713 }
					completed=yes
					target="FRA"
					duration=90
				}
				operation_collaboration_government={
					id={ id=23690 type=4713 }
					date="1939.7.20.1"
					duration=90
					target="SOV"
					phases={ infiltration_diplomatic exfiltration_border }
					operative_slots={ { operative={ id=1 } } { operative={ id=2 } } }
					resources={ infantry_equipment=1000 civilian_factories={ amount=14 days=60 } }
				}
			}
		}
		intel={
			intel={ { } { civilian=99 army=99 } { civilian=54.5 army=26.4 navy=76 airforce=25.3 }
				{ civilian=112.5 army=80 } { } }
		}
	}
	SOV={
		intelligence_agency={
			name="NKVD"
			max_operative_count=1
		}
		intel={ intel={ { } { civilian=24.8 army=3 } { civilian=1 } } }
	}
	FRA={
		capital=16
	}
	ITA={
		capital=2
	}
}
strategic_operatives={
	strategic_operative={
		0={ }
		1={
			intel_network={
				target="SOV"
				intel_network={
					state_id={ 219 253 254 }
					strength={ 20 10 0 }
				}
			}
		}
	}
}
"""


def _index(tmp_path):
    files = {}
    for folder, name, text in (("common/operations", "00_operations.txt", OPERATIONS),
                               ("common/intelligence_agency_upgrades", "upgrades.txt", UPGRADES),
                               ("common/scorers/country", "operative_mission_scorer.txt", SCORERS)):
        path = tmp_path / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        files[folder] = [path]
    return SimpleNamespace(playset=SimpleNamespace(layered=lambda folder, *a: files.get(folder, [])),
                           tags={"GER", "SOV", "FRA", "ITA", "POL"})


@pytest.fixture
def index(tmp_path):
    return _index(tmp_path)


@pytest.fixture
def ctx(tmp_path, index):
    save = tmp_path / "autosave.hoi4"
    save.write_text(SAVE, encoding="utf-8")
    espionage._CACHE.clear()
    return hooks.ViewContext(index, "GER", "SOV", save, None)


def _order(index, name, args, tag="SOV"):
    return baked._order(SimpleNamespace(index=index), tag, {"name": name, "arguments": args})


def test_the_plugin_is_listed_and_registers_its_view_and_orders():
    assert "espionage" in hooks.PLUGINS
    hooks.load()
    assert "intelligence_agency" in hooks.VIEWS
    assert {"spy_mission", "spy_operation", "agency_upgrade", "decrypt_cipher",
            "recruit_operative"} <= set(hooks.ORDERS)


def test_catalog_reads_operations_upgrades_and_mission_scorers(index):
    cat = espionage.catalog(index)
    coup = cat.operations["operation_coup_government"]
    assert (coup.days, coup.network_strength, coup.operatives) == (180, 70, 2)
    assert coup.equipment == "infantry_equipment = 12000"
    crypto = cat.upgrades["upgrade_crypto_strength"]
    assert (crypto.branch, crypto.levels, crypto.factories) == ("branch_crypto", 2, "5")
    assert "has_done_agency_upgrade" in crypto.available
    assert cat.missions["quiet_network"] == [] and cat.missions["boost_ideology"] == []
    assert cat.missions["root_out_resistance"] == ["this"]
    assert "no_mission" not in cat.missions


def test_the_overview_shows_own_agency_operations_networks_and_ledger(ctx):
    out = espionage.view(ctx, None)
    assert out["name"] == "Abwehr" and out["founded"] is True and out["date"] == "1939.10.1"
    assert out["upgrading"] == "upgrade_crypto_strength" and out["upgrades_done"] == 5
    # usable_operative_slots is the agency's slots (3), two hold operatives: one is free.
    assert (out["operative_slots"], out["free_slots"], out["days_toward_next_slot"]) == (3, 1, 25)
    fritz, heinz = out["operatives"]
    assert fritz["mission"] == "boost_ideology" and fritz["target"] == "HOL" and fritz["state"] == "7"
    assert fritz["traits"] == ["tough", "commando"]
    assert heinz["status"] == "on operation" and heinz["operation"] == "23690"
    assert out["recruitable"][0]["name"] == "Nikolaus ritter"
    # Decrypted is the amount the game asks (#1334); decryption=yes is only the current target.
    assert {"target": "SOV", "progress": 12000, "needed": 12000, "decrypted": True,
            "decrypted_on": "1938.11.4"} in out["ciphers"]
    assert {"target": "FRA", "progress": 6000, "needed": 12000, "decrypted": False,
            "selected": True} in out["ciphers"]
    # Only the operation still under way; the completed one counts as finished.
    [running] = out["operations_in_progress"]
    assert running["target"] == "SOV" and running["operatives"] == 2
    assert running["cost"]["civilian_factories"] == "14 for 60 days"
    assert out["finished_operations"] == ["Operation collaboration government vs FRA x4"]
    assert out["networks"] == [{"target": "SOV", "strength": 10.0, "nodes_active": 2, "nodes": 3}]
    # Entry i of the ledger is the (i-1)th country of the save; own intel is left out; the
    # other player comes first; the ledger caps at 100%.
    assert out["intel_ledger"][0].startswith("SOV civ 54.5%")
    # A level the save leaves out is 0, as the ledger screen shows it (#1209).
    assert "FRA civ 100% army 80% navy 0% air 0%" in out["intel_ledger"]
    assert not any(line.startswith("GER") for line in out["intel_ledger"])
    assert len(json.dumps(out)) < espionage.VIEW_CHARS


def test_a_country_drill_down_shows_intel_bands_and_what_targets_it(ctx):
    out = espionage.view(ctx, "SOV")
    assert out["intel_percent"]["navy"] == 76.0
    # Each headline by its own defines row (fog.py): factories are exact from 50% civilian.
    assert out["what_you_see"] == {"civilian": "exact", "army": "estimate", "navy": "estimate",
                                   "airforce": "estimate"}
    assert out["network"]["target"] == "SOV"
    assert out["cipher"]["decrypted"] is True
    assert out["operations_in_progress"][0]["operation"] == "operation_collaboration_government"
    fra = espionage.view(ctx, "FRA")
    assert fra["what_you_see"]["civilian"] == "exact"
    assert fra["finished_operations"] == {"Operation collaboration government": 4}
    assert "none" in espionage.view(ctx, "POL")["intel_percent"]


def test_another_countrys_agency_is_never_shown(ctx):
    text = json.dumps(espionage.view(ctx, "SOV"))
    assert "NKVD" not in text


def test_a_country_without_an_agency_reads_not_founded(tmp_path, index):
    save = tmp_path / "s.hoi4"
    save.write_text(SAVE, encoding="utf-8")
    espionage._CACHE.clear()
    ctx = hooks.ViewContext(index, "SOV", "GER", save, None)
    out = espionage.view(ctx, None)
    assert out["founded"] is False and "no agency yet" in out["note"]
    assert espionage.government(ctx) == ["- intelligence agency: not founded yet (view "
                                         "intelligence_agency)"]


def test_catalogue_drill_downs(ctx):
    ops = espionage.view(ctx, "operations")["operations"]
    assert any(o.startswith("operation_coup_government: 2 operative(s), network 70%, 180 days")
               for o in ops)
    coup = espionage.view(ctx, "operation_coup_government")
    assert "has_stability" in coup["available_when"]
    ups = espionage.view(ctx, "upgrades")["upgrades"]
    assert "crypto: upgrade_form_department 1/1, 8 civ factories x30 days" in ups
    assert espionage.view(ctx, "upgrade_crypto_strength")["effects_per_level"] == \
        "crypto_strength = 1 | crypto_strength = 1"
    assert "never runs" in espionage.view(ctx, "missions")["missions"]["quiet_network"]


def test_no_save_is_an_error(index):
    assert "error" in espionage.view(hooks.ViewContext(index, "GER", "SOV", None, None), None)


def test_a_mission_order_sets_a_flag_and_the_mod_file_steers_it(index):
    args = {"mission": "build_intel_network", "target": "GER", "states": [64]}
    lines, cost = _order(index, "spy_mission", args)
    assert cost == 0.0
    assert lines[-1].startswith("set_country_flag = llmb_esp_SOV_miss") and lines[-1].endswith("_more")
    flag = lines[-1].split(" = ")[1]
    plan = {"rules": [{"id": "a", "do": [{"name": "spy_mission", "arguments": args}]}]}
    files = espionage.mod_files(index, "SOV", plan, [])
    text = files["common/ai_strategy/llmb_SOV_espionage.txt"]
    assert f"{flag} = {{" in text and f"has_country_flag = {flag}" in text
    assert "allowed = { tag = SOV }" in text and "abort_when_not_enabled = yes" in text
    assert ("type = operative_mission mission = build_intel_network value = 500 mission_target = GER "
            "state = 64 priority = 100") in text


def test_missions_the_ai_never_runs_and_bad_targets_are_refused(index):
    for mission in ("quiet_network", "boost_ideology"):
        with pytest.raises(baked.PlanError, match="never runs"):
            _order(index, "spy_mission", {"mission": mission, "target": "GER"})
    with pytest.raises(baked.PlanError, match="not an operative mission"):
        _order(index, "spy_mission", {"mission": "assassinate", "target": "GER"})
    with pytest.raises(baked.PlanError, match="own country"):
        _order(index, "spy_mission", {"mission": "build_intel_network", "target": "SOV"})
    with pytest.raises(baked.PlanError, match="no country"):
        _order(index, "spy_mission", {"mission": "build_intel_network", "target": "XXX"})
    with pytest.raises(baked.PlanError, match="only in your own"):
        _order(index, "spy_mission", {"mission": "root_out_resistance", "target": "GER"})
    lines, _ = _order(index, "spy_mission", {"mission": "counter_intelligence"})
    plan = {"rules": [{"do": [{"name": "spy_mission", "arguments": {"mission": "counter_intelligence"}}]}]}
    assert "mission_target = SOV" in espionage.mod_files(index, "SOV", plan, [])[
        "common/ai_strategy/llmb_SOV_espionage.txt"]


def test_an_operation_order_builds_its_network_and_stops_after_times(index):
    args = {"operation": "operation_steal_tech_army", "target": "GER", "times": 2, "level": "much_more"}
    lines, _ = _order(index, "spy_operation", args)
    assert lines[-1].endswith("_much_more")
    text = espionage.mod_files(index, "SOV", {"rules": [{"do": [
        {"name": "spy_operation", "arguments": args}]}]}, [])["common/ai_strategy/llmb_SOV_espionage.txt"]
    assert ("type = operative_operation operation = operation_steal_tech_army value = 1200 "
            "operation_target = GER") in text
    assert "type = operation_equipment_priority value = 100" in text
    assert "mission = build_intel_network value = 1000 mission_target = GER" in text
    assert ("num_finished_operations = { target = GER operation = operation_steal_tech_army "
            "value < 2 }") in text
    with pytest.raises(baked.PlanError, match="no operation"):
        _order(index, "spy_operation", {"operation": "operation_free_factories", "target": "GER"})
    with pytest.raises(baked.PlanError, match="times"):
        _order(index, "spy_operation", {"operation": "operation_steal_tech_army", "target": "GER",
                                        "times": 0})


def test_upgrade_and_decrypt_orders_end_when_the_game_says_done(index):
    up = {"rules": [{"do": [{"name": "agency_upgrade", "arguments": {"upgrade": "upgrade_crypto_strength"}},
                            {"name": "decrypt_cipher", "arguments": {"target": "GER"}}]}]}
    text = espionage.mod_files(index, "SOV", up, [])["common/ai_strategy/llmb_SOV_espionage.txt"]
    assert "type = intelligence_agency_branch_desire_factor id = branch_crypto value = 1000" in text
    assert "type = agency_ai_base_num_factories_factor value = -25" in text
    assert "NOT = { has_done_agency_upgrade = upgrade_crypto_strength }" in text
    assert "type = decrypt_target id = GER value = 200" in text
    assert "NOT = { is_fully_decrypted = GER }" in text
    with pytest.raises(baked.PlanError, match="no agency upgrade"):
        _order(index, "agency_upgrade", {"upgrade": "upgrade_mind_control"})
    act = {"rules": [{"do": [{"name": "decrypt_cipher", "arguments": {"target": "GER", "activate": True}}]}]}
    text = espionage.mod_files(index, "SOV", act, [])["common/ai_strategy/llmb_SOV_espionage.txt"]
    assert "type = activate_crypto id = GER value = 200" in text
    assert "NOT = { is_active_decryption_bonuses_enabled = GER }" in text


def test_stop_clears_every_level_and_writes_no_block(index):
    args = {"mission": "build_intel_network", "target": "GER"}
    more, _ = _order(index, "spy_mission", args)
    stop, _ = _order(index, "spy_mission", {**args, "level": "stop"})
    flag = more[-1].split(" = ")[1]
    assert f"clr_country_flag = {flag}" in stop
    assert not any(line.startswith("set_country_flag") for line in stop)
    plan = {"rules": [{"do": [{"name": "spy_mission", "arguments": {**args, "level": "stop"}}]}]}
    # no plan block; the live table (#413) is written with every plan install
    assert set(espionage.mod_files(index, "SOV", plan, [])) == {espionage.live_file_for("SOV")}


def test_instant_and_free_outcomes_are_refused(index):
    # No order of this module emits an effect: every line is a flag.
    for name, args in (("spy_operation", {"operation": "operation_coup_government", "target": "GER"}),
                       ("agency_upgrade", {"upgrade": "upgrade_passive_defense"}),
                       ("decrypt_cipher", {"target": "GER"})):
        lines, _ = _order(index, name, args)
        assert all(line.split(" = ")[0] in ("set_country_flag", "clr_country_flag") for line in lines)


def test_the_files_are_owned_by_the_country(tmp_path, index):
    plan = {"rules": [{"do": [{"name": "decrypt_cipher", "arguments": {"target": "GER"}}]}]}
    for rel, text in espionage.mod_files(index, "SOV", plan, []).items():
        path = tmp_path / "mod" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    assert [p.name for p in hooks.owned_files(tmp_path / "mod", "SOV")] == [
        "llmb_SOV_espionage.txt", "llmb_SOV_espionage_live.txt"]


def test_two_countries_giving_the_same_order_get_their_own_blocks(index):
    """Every AI country's file is loaded together: a shared block name would let one override the
    other's (and its allowed = { tag } would then shut the other out)."""
    plan = {"rules": [{"do": [{"name": "decrypt_cipher", "arguments": {"target": "FRA"}}]}]}
    sov = espionage.mod_files(index, "SOV", plan, [])["common/ai_strategy/llmb_SOV_espionage.txt"]
    ger = espionage.mod_files(index, "GER", plan, [])["common/ai_strategy/llmb_GER_espionage.txt"]
    names = [{line.split(" = ")[0] for line in text.splitlines() if line.endswith(" = {")}
             for text in (sov, ger)]
    assert names[0] and names[1] and not names[0] & names[1]


def test_malformed_arguments_are_refused_not_written(index):
    """Nothing the model types reaches the mod file unchecked, with or without a playset."""
    for idx in (index, None):
        with pytest.raises(baked.PlanError, match="not a mission id|no argument may hold"):
            _order(idx, "spy_mission", {"mission": "x } ai_strategy = { type = conquer", "target": "GER"})
    with pytest.raises(baked.PlanError, match="times"):
        _order(index, "spy_operation", {"operation": "operation_steal_tech_army", "target": "GER",
                                        "times": True})
    with pytest.raises(baked.PlanError, match="states"):
        _order(index, "spy_mission", {"mission": "build_intel_network", "target": "GER",
                                      "states": [True]})


def test_an_operation_still_preparing_has_no_start(tmp_path, index):
    save = tmp_path / "prep.hoi4"
    save.write_text(SAVE.replace('date="1939.7.20.1"\n', ""), encoding="utf-8")
    espionage._CACHE.clear()
    out = espionage.view(hooks.ViewContext(index, "GER", "SOV", save, None), None)
    [running] = out["operations_in_progress"]
    assert running["status"] == "preparing" and "started" not in running and "days" not in running


def test_recruit_operative_queues_and_recruits_only_into_a_free_slot(index):
    lines, _ = _order(index, "recruit_operative", {"count": 2})
    assert lines == ["add_to_variable = { llmb_spy_recruit = 2 }",
                     "clamp_variable = { var = llmb_spy_recruit min = 0 max = 10 }",
                     "llm_bridge_spy_recruit_tick = yes"]
    # The tick it calls recruits one at a time, and only while the game has a free slot.
    from hoi4_harness import spy_page

    tick = spy_page.mod_texts()["common/scripted_effects/llm_bridge_spy.txt"]
    body = tick[tick.index("llm_bridge_spy_recruit_tick = {"):tick.index("llm_bridge_spy_hourly")]
    assert "num_free_operative_slots > 0" in body and "has_intelligence_agency = yes" in body
    assert "create_operative_leader = { bypass_recruitment = yes }" in body
    assert "subtract_from_variable = { llmb_spy_recruit = 1 }" in body
    assert _order(index, "recruit_operative", {"count": 0})[0] == ["set_variable = { llmb_spy_recruit = 0 }"]
    for bad in ({"count": 11}, {"count": -1}, {"count": "2"}, {"count": True}):
        with pytest.raises(baked.PlanError, match="count"):
            _order(index, "recruit_operative", bad)


def test_a_view_without_another_player_still_opens(ctx):
    ctx.player = None
    assert espionage.view(ctx, None)["name"] == "Abwehr"
