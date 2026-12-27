"""Check the 1.20.2.1 research claims and the guidance numbers against the installed game (#1031).

    python scripts/meta_verification.py            # compare the committed table with the install
    python scripts/meta_verification.py --write    # rebuild docs/meta-verification-1.20.2.{json,md}

Two tables live here. ``FACTS`` says where a value stands in the install: a file, then the text to
find in order (each step is searched below the step before), and the value is what follows ``=`` on
the last line found. A name in capitals needs no entry: it is a define, read from
``common/defines/00_defines.lua`` (``NSection.NAME`` when two sections use the name). ``CLAIMS``
holds what the report said, a verdict, and the facts it rests on; ``id=value`` is what the report
claims the value is, so a "confirmed" whose value differs, or a "wrong" whose values all agree, is
refused.

The level files (src/hoi4_harness/guidance/levels) mark a verified number ``{{35%|fact_id}}``; every
marked id gets a row, and tests compare the number with the row. The install is only read.
"""

# ruff: noqa: E501

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
JSON_PATH = ROOT / "docs" / "meta-verification-1.20.2.json"
MD_PATH = ROOT / "docs" / "meta-verification-1.20.2.md"
DEFINES = "common/defines/00_defines.lua"
VERDICTS = ("confirmed", "wrong", "not in the files", "opinion")

ECO, MAN = "common/ideas/_economic.txt", "common/ideas/_manpower.txt"
MODS = "common/modifiers/00_static_modifiers.txt"
TERRAIN = "common/terrain/00_terrain.txt"
GRAND = "common/doctrines/grand_doctrines/"
SUB = "common/doctrines/subdoctrines/"
TRACK = "common/doctrines/tracks/"
FIRE = "common/units/fire_support.txt"
SPAA, TD = "common/units/sp_anti-air_brigade.txt", "common/units/tank_destroyer_brigade.txt"
HQ = "common/units/hq_support.txt"
INF, ART = "common/units/infantry.txt", "common/units/artillery_brigade.txt"
LOC = "localisation/english/"
PLANE = "common/units/equipment/modules/00_plane_modules.txt"


def _laws() -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for short, block in (("undisturbed", "undisturbed_isolation"), ("isolation", "isolation"),
                         ("civilian", "civilian_economy"), ("low", "low_economic_mobilisation"),
                         ("partial", "partial_economic_mobilisation"), ("war", "war_economy"),
                         ("total", "tot_economic_mobilisation")):
        out[f"goods_{short}"] = (ECO, f"\t\t{block} = {{", "consumer_goods_expected_value")
    for short, block in (("civilian", "civilian_economy"), ("low", "low_economic_mobilisation"),
                         ("war", "war_economy"), ("total", "tot_economic_mobilisation")):
        out[f"energy_{short}"] = (ECO, f"\t\t{block} = {{", "factory_energy_consumption")
    for short, block in (("low", "low_economic_mobilisation"), ("partial", "partial_economic_mobilisation"),
                         ("war", "war_economy"), ("total", "tot_economic_mobilisation")):
        out[f"support_{short}"] = (ECO, f"\t\t{block} = {{", "has_war_support >")
    out["total_conscription"] = (ECO, "\t\ttot_economic_mobilisation = {", "\t\t\t\tconscription = ")
    out["law_cost"] = (ECO, "\t\tcivilian_economy = {", "\t\t\tcost = ")
    for short, block in (("free", "free_trade"), ("focus", "export_focus"), ("limited", "limited_exports"),
                         ("closed", "closed_economy")):
        out[f"export_{short}"] = (ECO, f"\t\t{block} = {{", "min_export")
        if short != "closed":
            out[f"trade_output_{short}"] = (ECO, f"\t\t{block} = {{", "industrial_capacity_factory")
            out[f"trade_build_{short}"] = (ECO, f"\t\t{block} = {{", "\tproduction_speed_buildings_factor")
            out[f"trade_research_{short}"] = (ECO, f"\t\t{block} = {{", "\tresearch_speed_factor")
    for short, block in (("volunteer", "volunteer_only"), ("limited", "limited_conscription"),
                         ("extensive", "extensive_conscription"), ("service", "service_by_requirement"),
                         ("adults", "all_adults_serve"), ("barrel", "scraping_the_barrel")):
        out[f"draft_{short}"] = (MAN, f"\t\t{block} = {{", "\t\t\t\tconscription = ")
        if short in ("service", "adults", "barrel"):
            out[f"draft_output_{short}"] = (MAN, f"\t\t{block} = {{", "industrial_capacity_factory")
    return out


def _doctrine() -> dict[str, tuple[str, ...]]:
    land, sea, air = (f"{GRAND}{b}_grand_doctrines.txt" for b in ("land", "sea", "air"))
    inf, arm, sup, ops = (f"{SUB}land/{t}_subdoctrines.txt"
                          for t in ("infantry", "armor", "combat_support", "operations"))
    sf = f"{SUB}special_forces/special_forces_subdoctrines.txt"
    del sea, air
    return {
        "gbp_planning": (land, "\ngrand_battleplan = {", "max_planning = "),
        "gbp_command": (land, "\ngrand_battleplan = {", "command_power_gain = "),
        "gbp_tactic": (land, "\ngrand_battleplan = {", "enable_tactic = "),
        "gbp_max_command": (land, "\ngrand_battleplan = {", "max_command_power = "),
        "mw_planning_speed": (land, "new_mobile_warfare = {", "planning_speed = "),
        "sfp_line": (land, "\nsuperior_firepower = {", "category_line_artillery = {", "soft_attack = "),
        "sfp_support": (land, "\nsuperior_firepower = {", "category_support_artillery = {", "soft_attack = "),
        "ma_grace": (land, "\nmass_assault = {", "no_supply_grace = "),
        "ma_out_of_supply": (land, "\nmass_assault = {", "out_of_supply_factor = "),
        "grand_cost": (land, "\ngrand_battleplan = {", "xp_cost = "),
        "sub_cost": (inf, "\nlarge_unit_tactics = {", "xp_cost = "),
        "sub_cost_militia": (inf, "\npeoples_war = {", "xp_cost = "),
        "lut_first": (inf, "\nlarge_unit_tactics = {", "dig_in_speed_factor = "),
        "lut_width": (inf, "\nlarge_unit_tactics = {", "combat_width = "),
        "fc_width": (sup, "\nfire_concentration = {", "artillery_brigade = {", "combat_width = "),
        "siege_gate": (sup, "\nsiege_artillery = {", "is_special_project_completed = "),
        "helicopter_gate": (sup, "\nair_cavalry = {", "is_special_project_completed = "),
        "ga_planning": (ops, "\ngrand_assault = {", "max_planning = "),
        "ga_breakthrough": (ops, "\ngrand_assault = {", "breakthrough = "),
        "ga_soft": (ops, "\ngrand_assault = {", "soft_attack = "),
        "inf_planning": (ops, "\ninfiltration_tactics = {", "max_planning = "),
        "last_stand_conscription": (ops, "\nlast_stand = {", "\n    conscription = "),
        "dispersed_dlc": (ops, "\ndispersed_operations = {", "has_dlc = "),
        "commandos_dlc": (inf, "\ncommandos = {", "has_dlc = "),
        "tdf_dlc": (arm, "\ntank_destroyer_force = {", "has_dlc = "),
        "peoples_war_gate": (inf, "\npeoples_war = {", "has_government = "),
        "sf_quantity": (f"{GRAND}special_forces_grand_doctrines.txt", "\nspecial_forces_quantity = "),
        "sf_quality": (f"{GRAND}special_forces_grand_doctrines.txt", "\nspecial_forces_quality = "),
        "sf_cost": (sf, "xp_cost = "),
        "sf_mastery": (sf, "\t\t\tmastery = "),
        "sf_width": (sf, "combat_width = "),
        "mastery_infantry": (f"{TRACK}land_doctrine_tracks.txt", "\ninfantry = {", "multiplier"),
        "mastery_support": (f"{TRACK}land_doctrine_tracks.txt", "\ncombat_support = {", "multiplier"),
        "mastery_armor": (f"{TRACK}land_doctrine_tracks.txt", "\narmor = {", "multiplier"),
        "mastery_operations": (f"{TRACK}land_doctrine_tracks.txt", "\noperations = {", "multiplier"),
    }


FACTS: dict[str, tuple[str, ...]] = {
    **_laws(), **_doctrine(),
    "stab_output_good": (MODS, "stability_good_modifier = {", "industrial_capacity_factory"),
    "stab_goods_good": (MODS, "stability_good_modifier = {", "consumer_goods_factor"),
    "stab_pp_good": (MODS, "stability_good_modifier = {", "political_power_factor"),
    "stab_output_bad": (MODS, "stability_bad_modifier = {", "industrial_capacity_factory"),
    "stab_pp_bad": (MODS, "stability_bad_modifier = {", "political_power_factor"),
    "ws_mobilization_bad": (MODS, "war_support_bad_modifier = {", "mobilization_speed"),
    "ws_command_bad": (MODS, "war_support_bad_modifier = {", "command_power_gain_mult"),
    "ws_surrender_bad": (MODS, "war_support_bad_modifier = {", "surrender_limit"),
    **{f"width_{t}": (TERRAIN, f"\t{t} = {{", "\n\t\tcombat_width = ")
       for t in ("plains", "hills", "desert", "forest", "jungle", "mountain", "marsh", "urban")},
    "width_plains_extra": (TERRAIN, "\tplains = {", "combat_support_width = "),
    "width_infantry": (INF, "\tinfantry = {", "combat_width = "),
    "width_artillery": (ART, "\tartillery_brigade = {", "combat_width = "),
    "width_medium_armor": ("common/units/medium_armor.txt", "\tmedium_armor = {", "combat_width = "),
    "support_artillery_penalty": ("common/units/artillery.txt", "soft_attack = "),
    "hwc_name": (LOC + "unit_l_english.yml", " fire_support: "),
    "hwc_org": (FIRE, "\tfire_support = {", "max_organisation = "),
    "hwc_strength": (FIRE, "\tfire_support = {", "max_strength = "),
    "hwc_soft": (FIRE, "\tfire_support = {", "\t\tsoft_attack = "),
    "hwc_guns": (FIRE, "\tfire_support = {", "infantry_equipment = "),
    "hwc_support": (FIRE, "\tfire_support = {", "support_equipment = "),
    "hwc_width": (FIRE, "\tfire_support = {", "combat_width = "),
    "ig_soft": (FIRE, "\tfield_guns = {", "\t\tsoft_attack = "),
    "ig_guns": (FIRE, "\tfield_guns = {", "artillery_equipment = "),
    "aab_guns": (FIRE, "\tanti_air_battery = {", "anti_air_equipment = "),
    "atb_guns": (FIRE, "\tanti_tank_battery = {", "anti_tank_equipment = "),
    "spaa_need": (SPAA, "\tlight_sp_anti_air_support = {", "need = {", "_chassis = "),
    "spaa_strength": (SPAA, "\tlight_sp_anti_air_support = {", "max_strength = "),
    "td_need": (TD, "\tlight_tank_destroyer_support = {", "need = {", "_chassis = "),
    "td_strength": (TD, "\tlight_tank_destroyer_support = {", "max_strength = "),
    "td_defense": (TD, "\tlight_tank_destroyer_support = {", "\t\tdefense = "),
    "td_breakthrough": (TD, "\tlight_tank_destroyer_support = {", "\t\tbreakthrough = "),
    "tech_hwc": ("common/technologies/infantry.txt", "\tsupport_weapons = {", "\t\t\tfire_support"),
    "tech_ig": ("common/technologies/artillery.txt", "\tgw_artillery = {", "\t\t\tfield_guns"),
    "tech_aab": ("common/technologies/artillery.txt", "\tinterwar_antiair = {", "enable_subunits", "anti_air_battery"),
    "tech_atb": ("common/technologies/artillery.txt", "\tinterwar_antitank = {", "anti_tank_battery"),
    "tech_rocket": ("common/technologies/artillery.txt", "\trocket_artillery = {", "rocket_battery"),
    "hq_dlc": (HQ, "required_dlc = "),
    "captain_dlc": (LOC + "subscription_l_english.yml", " DLC_DESCRIPTION_dlc052:"),
    "ger_economy_1936": ("history/countries/GER - Germany.txt", "partial_economic_mobilisation"),
    "ger_grand_1936": ("history/countries/GER - Germany.txt", "new_mobile_warfare"),
    "fra_stronghold": ("history/countries/FRA - France.txt", "sp_land_stronghold_network"),
    "fra_stronghold_dlc": ("history/countries/FRA - France.txt", "sp_naval_cruiser_submarine", "has_dlc = "),
    "fra_mastery": ("common/ideas/france.txt", "FRA_victors_of_wwi = {", "land_mastery_gain_factor = "),
    "sov_mastery": ("history/countries/SOV - Soviet union.txt", "set_variable = { SOV_the_red_army_mastery_loss_factor = "),
    "blitz2_breakthrough": ("common/dynamic_modifiers/wuw_dynamic_modifiers.txt",
                            "GER_blitzkrieg_modifier_lvl_2 = {", "\tbreakthrough_factor = "),
    "blitz2_ground": ("common/dynamic_modifiers/wuw_dynamic_modifiers.txt",
                      "GER_blitzkrieg_modifier_lvl_2 = {", "\tground_attack_factor = "),
    "natural_harbor": ("common/strategic_locations/strategic_locations.txt", "natural_harbor = {",
                       "naval_base = "),
    "rom_cooperation": ("common/decisions/ROM.txt", "political_power_cost = 0.25"),
    "swi_gold_goods": ("common/dynamic_modifiers/bba_dynamic_modifiers.txt",
                       "SWI_gold_trade_with_switzerland = {", "consumer_goods_factor = "),
    "strike_force_engage": (LOC + "core_l_english.yml", "SHIP_ENGAGEMENT_BUTTON_DISABLED_STRIKE_FORCE:"),
    "cost_force_attack": ("common/abilities/generic_leader_abilities.txt", "\tforce_attack = {", "\tcost = "),
    "cost_last_stand": ("common/abilities/generic_leader_abilities.txt", "\tlast_stand = {", "\tcost = "),
    "cost_staff_plan": ("common/abilities/generic_leader_abilities.txt", "\tstaff_office_plan = {", "\tcost = "),
    "raids_dlc": ("common/raids/categories/raid_categories.txt", "has_dlc = "),
    "auto_import": (LOC + "trade_l_english.yml", " TRADE_AUTO_IMPORT_DESC:"),
    "auto_accept": (LOC + "diplomacy_l_english.yml", " DIPLOMACY_CLICK_TO_AUTO_ACCEPT:"),
    "recall_volunteers": (LOC + "diplomacy_l_english.yml", " DIPLOMACY_RECALL_VOLUNTEERS_ACTION_DESC:"),
    "saved_fleets": (LOC + "unit_l_english.yml", " SAVE_TASK_FORCE_COMPOSITION_TEMPLATE:"),
    "turret_lmg": (PLANE, "\tlmg_defense_turret = {", "air_attack = "),
    "turret_cannon": (PLANE, "\tcannon_defense_turret = {", "air_attack = "),
    "toa_desc": (LOC + "subscription_l_english.yml", " DLC_DESCRIPTION_dlc040:"),
    "goe_desc": (LOC + "subscription_l_english.yml", " DLC_DESCRIPTION_dlc046:"),
    "wtt_desc": (LOC + "subscription_l_english.yml", " DLC_DESCRIPTION_dlc022:"),
    "mtg_shipped": ("integrated_dlc/dlc023_man_the_guns/dlc023.dlc", "name"),
    "wtt_shipped": ("integrated_dlc/dlc022_waking_the_tiger/dlc022.dlc", "name"),
    "tactic_loc": (LOC + "tactics_l_english.yml", " tactic_planned_attack:"),
    "commandos_loc": (LOC + "doctrines_l_english.yml", " SUBDOCTRINE_COMMANDOS:"),
    "last_stand_loc": (LOC + "doctrines_l_english.yml", " SUBDOCTRINE_LAST_STAND:"),
    "key_government": ("interface/topbar.gui", '"player_flag"', "shortcut = "),
    "key_decisions": ("interface/topbar.gui", '"decisionview_button"', "shortcut = "),
    "key_agency": ("interface/topbar.gui", '"intel_agency_button"', "shortcut = "),
    "key_diplomacy": ("interface/topbar.gui", '"diplomacy_button"', "shortcut = "),
    "key_officers": ("interface/topbar.gui", '"officer_corp_button"', "shortcut = "),
    "key_factions": ("interface/topbar.gui", '"faction_button"', "shortcut = "),
    "energy_infra": ("common/buildings/00_buildings.txt", "\tenergy_infrastructure = {",
                     "local_factory_energy_consumption_per_infrastructure"),
}


def _count(folder: str, pattern: str, files: str = "*.txt") -> int:
    return sum(len(re.findall(pattern, _text(str(p.relative_to(GAME)).replace("\\", "/")), re.M))
               for p in sorted((GAME / folder).glob(files)))


def _italy() -> int:
    total = 0
    for path in sorted((GAME / "history/states").glob("*.txt")):
        text = re.sub(r"#[^\n]*", "", _text(f"history/states/{path.name}"))
        owner = re.search(r"\bowner\s*=\s*(\w+)", text)
        if owner is None or owner[1] != "ITA":
            continue
        text = re.sub(r"\d{4}\.\d+\.\d+\s*=\s*\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}", "", text)
        total += sum(int(n) for n in re.findall(
            r"\b(?:industrial_complex|arms_factory|dockyard)\s*=\s*(\d+)", text))
    return total


#: Facts that are a count over a folder rather than one line.
COUNTS = {
    "count_italy": ("history/states", _italy),
    "count_goals": ("common/factions/goals", lambda: _count(
        "common/factions/goals", r"^\w+ *= *\{", "faction_goals_*.txt")),
    "count_rules": ("common/factions/rules", lambda: _count("common/factions/rules", r"^\w+ *= *\{")),
    "count_regimental": ("common/units", lambda: _count(
        "common/units", r"^\s*category_regimental_support_battalions\b")),
    "count_sf_width": (f"{SUB}special_forces/special_forces_subdoctrines.txt", lambda: len(re.findall(
        r"combat_width = ", _text(f"{SUB}special_forces/special_forces_subdoctrines.txt")))),
    "count_hq": (HQ, lambda: len(re.findall(r"required_dlc", _text(HQ)))),
}

O, C, W, N = "opinion", "confirmed", "wrong", "not in the files"  # noqa: E741
#: (topic, what the report says in our words, verdict, facts "id" or "id=claimed", note)
CLAIMS: tuple[tuple[str, str, str, str, str], ...] = (
    # economy
    ("economy", "Powered factories make 5 / 4.5 / 2.5 (civilian, military, dockyard)", C,
     "POWERED_FACTORY_SPEED=5 POWERED_FACTORY_SPEED_MIL=4.5 POWERED_FACTORY_SPEED_NAV=2.5", ""),
    ("economy", "Unpowered factories make 4 / 3.5 / 2", C,
     "BASE_FACTORY_SPEED=4 BASE_FACTORY_SPEED_MIL=3.5 BASE_FACTORY_SPEED_NAV=2", ""),
    ("economy", "A factory's energy use is capped at 6.6", C, "ENERGY_COST_CAP=6.6", ""),
    ("economy", "Coal gives the energy", C, "RESOURCE_TO_ENERGY_COEFFICIENT BASE_COUNTRY_ENERGY_PRODUCTION",
     "energy per coal, and a flat base"),
    ("economy", "Germany starts 1936 on partial mobilisation (against a guide that says civilian economy)", C,
     "ger_economy_1936=partial_economic_mobilisation", ""),
    ("economy", "Lines should not be switched between designs often: it costs efficiency", C,
     "BASE_FACTORY_EFFICIENCY_VARIANT_CHANGE_FACTOR BASE_FACTORY_EFFICIENCY_PARENT_CHANGE_FACTOR",
     "efficiency kept, in percent: a variant change is cheap, a new model is not"),
    ("economy", "Civilian factories until January 1938, then military ones", O, "", "stratemgames, grandstrategy-hub"),
    ("economy", "Germany can reach 180 factories by September 1939", O, "", "stratemgames, one test"),
    ("economy", "Convert 40 to 50% of civilian factories in 1939 with a large conversion bonus", O, "",
     "stratemgames, one source; not repeated in the guidance"),
    ("economy", "Swiss gold trade no longer gives efficiency or research", C, "swi_gold_goods",
     "the modifier holds consumer goods, building speed and the resource penalty only"),
    ("economy", "Automated trade spends a factory budget by resource priority", C, "auto_import",
     "the game calls it Automatic Importing"),
    ("economy", "Incoming trade requests can be accepted automatically", C, "auto_accept",
     "whether it is on by default is not in the files"),
    # doctrine
    ("doctrine", "Grand Battleplan gives +10% maximum planning", C, "gbp_planning=0.1", ""),
    ("doctrine", "Grand Battleplan gives +0.25 command power a day", C, "gbp_command=0.25", ""),
    ("doctrine", "Grand Battleplan unlocks the Well-Planned Attack tactic", C,
     "gbp_tactic=tactic_planned_attack tactic_loc", ""),
    ("doctrine", "Grand Battleplan is the best offensive choice for every country", O, "", "guides-factory"),
    ("doctrine", "Mass Assault gives 48 hours more supply grace", C, "ma_grace=48", ""),
    ("doctrine", "Monthly mastery is capped at 40", C, "MAX_MONTHLY_MASTERY_GAIN=40", ""),
    ("doctrine", "Up to 200 mastery can be banked", C, "MASTERY_BANK_MAX=200 MASTERY_BANK_CONVERSION_RATE",
     "the report leaves out that only a quarter of what a full or empty track earns is banked"),
    ("doctrine", "Track multipliers: infantry 1, artillery 8, armour 10, operations 0.7", C,
     "mastery_infantry=1 mastery_support=8 mastery_armor=10 mastery_operations=0.7", ""),
    ("doctrine", "A special forces track is five rewards of 60 mastery", C, "sf_mastery=60 sf_cost",
     "five rewards a track; the second value is the experience to pick one"),
    ("doctrine", "Special forces have one grand doctrine", W, "sf_quantity sf_quality", "there are two"),
    ("doctrine", "Large Unit Tactics' first reward is +15% entrenchment", W, "lut_first",
     "it is digging-in speed, not entrenchment"),
    ("doctrine", "Large Unit Tactics' second reward cuts infantry width by 0.2", C, "lut_width=-0.2", ""),
    ("doctrine", "Cold Weather Specialists is the only width cut for special forces", C, "count_sf_width=1 sf_width",
     "one combat_width line in the special forces file"),
    ("doctrine", "Siege Artillery needs the super-heavy howitzer project", C, "siege_gate", ""),
    ("doctrine", "Air Cavalry needs the helicopter project", C, "helicopter_gate", ""),
    ("doctrine", "People's Militia needs a communist government", C, "peoples_war_gate=communism", ""),
    ("doctrine", "Individual Excellence and Desperate Defense are subdoctrines", C, "commandos_loc last_stand_loc",
     "an older test in this repository said they did not exist"),
    ("doctrine", "Dispersed Operations comes with Thunder at Our Gates", C,
     "dispersed_dlc", "it is hidden without it"),
    ("doctrine", "Grand Assault is the best operations pick", O, "ga_planning ga_breakthrough ga_soft",
     "guides-factory; the values are the files'"),
    ("doctrine", "Doctrine sharing in a faction is unlocked with initiative", C,
     "FACTION_DOCTRINE_SHARING_UNLOCK_COST=1", ""),
    ("doctrine", "Swapping the grand doctrine wipes subdoctrines and mastery", N, "", "engine behaviour"),
    ("doctrine", "Germany starts on Mobile Warfare", C, "ger_grand_1936=new_mobile_warfare", ""),
    ("doctrine", "Blitzkrieg level 2 is +5% breakthrough and +10% ground attack", C,
     "blitz2_breakthrough=0.05 blitz2_ground=0.1", ""),
    ("doctrine", "The Soviet Union starts with 15% less land mastery", C, "sov_mastery=-0.15", ""),
    ("doctrine", "France's Victors of the Great War costs mastery", C, "fra_mastery", ""),
    # division design
    ("divisions", "There are twelve regimental support companies", W, "count_regimental=12",
     "heavy weapons (foot and motorised), infantry "
     "guns, rocket battery, anti-air and anti-tank battery, four self-propelled anti-air and four tank "
     "destroyer companies"),
    ("divisions", "Regimental support is free, not tied to a DLC", C, "tech_hwc tech_ig",
     "no has_dlc or required_dlc on any of the fourteen"),
    ("divisions", "Heavy Weapons Company: 30 organisation, 0.6 strength", C, "hwc_org=30 hwc_strength=0.6 hwc_name", ""),
    ("divisions", "Tank destroyer and self-propelled anti-air companies need 15 vehicles and have 0.1 strength", C,
     "td_need=15 td_strength=0.1 spaa_need=15 spaa_strength=0.1", ""),
    ("divisions", "Tank destroyer company: -33% defence", C, "td_defense=-0.33 td_breakthrough", ""),
    ("divisions", "Support artillery has a 50% soft attack penalty", C, "support_artillery_penalty=-0.5", ""),
    ("divisions", "Support and regimental companies add no width", C, "hwc_width=0", ""),
    ("divisions", "Line infantry at 18 to 20 width, attack infantry near 25, armour 24 to 36", O, "",
     "hoi4meta, after-strategy, guides-factory; the terrain widths are in the values below"),
    ("divisions", "Two or three Heavy Weapons Companies in an infantry division", O, "", "guides-factory, hoi4meta"),
    ("divisions", "Tank destroyer and self-propelled anti-air companies are not worth it", O, "", "guides-factory"),
    # army HQ
    ("army HQ", "Army HQs belong to Thunder at Our Gates", C, "hq_dlc count_hq",
     "every HQ unit carries the same gate"),
    ("army HQ", "Ship captains' medals belong to Thunder at Our Gates", C, "captain_dlc", ""),
    ("army HQ", "Without a deployed HQ planning is capped at 80%", C, "PLANNING_CAP_NO_HQ_SCALING=0.8",
     "whether the cap also applies in a game without the DLC is not in the files"),
    ("army HQ", "The AI disbands all HQs after three generals are captured", W, "MAX_CAPTURED_GENERALS_TO_STOP_HQ_DEPLOY",
     "it stops deploying new ones; the define says nothing about those already out"),
    ("army HQ", "The AI withdraws an HQ after 7 days with no order", C, "ARMY_LEADER_ASSIGN_WITHDRAW_DAYS=7", ""),
    ("army HQ", "Command power for abilities scales with the battalions affected", N,
     "cost_force_attack cost_last_stand cost_staff_plan",
     "the ability files hold a small cost factor; how it is multiplied is in the engine"),
    # naval
    ("navy", "Control of a sea region needs a dominance ratio of 60%", C, "DOMINANCE_CONTROLLED_THRESHOLD_RATIO=0.6", ""),
    ("navy", "Dominance adds 10% to a sinking ship's recovery chance", C, "NAVAL_DOMINANCE_SHIP_RECOVERY_CHANCE=0.1", ""),
    ("navy", "The minimum hit chance is 0.5%", C, "COMBAT_MIN_HIT_CHANCE=0.005", ""),
    ("navy", "Submarines hide again after 8 hours and stay revealed for 12", C,
     "SUBMARINE_HIDE_TIMEOUT=8 SUBMARINE_REVEALED_TIMEOUT=12", ""),
    ("navy", "The submarine reveal multiplier is 0.065", C, "SUBMARINE_REVEAL_DETECTION_MULTIPLIER=0.065", ""),
    ("navy", "Shore bombardment takes at most 33% from the defender", C, "SHORE_BOMBARDMENT_CAP=0.33", ""),
    ("navy", "Invasions are capped per plan, not by a global division count", C,
     "NAVAL_INVASION_PLAN_CAP BASE_NAVAL_INVASION_DIVISION_CAP NAVAL_INVASION_PREPARE_DAYS",
     "base values; technology raises them"),
    ("navy", "A strike force cannot be set to not engage (called unconfirmed)", C, "strike_force_engage",
     "the button's own tooltip says so"),
    ("navy", "Carrier stances decide how many planes defend the fleet", C, "CARRIER_PERCENTAGE_DEFEND", ""),
    ("navy", "Four destroyers for each cruiser", O, "SCREEN_RATIO_FOR_FULL_SCREENING_FOR_CAPITALS",
     "MachiavellianStrategist through guides-factory; the files give full screening at three screens per capital"),
    ("navy", "Many cheap hulls beat a small fleet of good ones", O, "", "MachiavellianStrategist"),
    ("navy", "Submarines are only a distraction", O, "", "MachiavellianStrategist"),
    ("navy", "A sunk ship gives war score by its cost", C, "WAR_SCORE_GAIN_FOR_SUNK_SHIP_PRODUCTION_COST_FACTOR", ""),
    ("navy", "A natural harbour adds two naval base levels to the limit", C, "natural_harbor=2", ""),
    # air
    ("air", "Night air detection is cut by half", C, "DETECT_CHANCE_FROM_NIGHT=-0.5", ""),
    ("air", "Close air support does very little at night", C, "CAS_NIGHT_ATTACK_FACTOR=0.1", ""),
    ("air", "Ace bonuses scale with 100 over wing size, up to 200%", C, "ACE_WING_SIZE=100 ACE_WING_SIZE_MAX_BONUS=2", ""),
    ("air", "Wings on one mission in a region are pooled, so wing size does not matter", N, "", "engine behaviour"),
    ("air", "A base 25% over capacity halves efficiency and 50% over grounds it", N, "CAPACITY_PENALTY",
     "the only number is a penalty scale; the thresholds are not stated"),
    ("air", "Strategic bombers can now hit fighters", N, "turret_lmg turret_cannon",
     "defence turrets carry air attack; the mission rule is in the engine"),
    ("air", "Escorts matter less for strategic bombers since 1.20.2", O, "", "a guess in the report; no source tested it"),
    ("air", "Fighters before close air support", O, "", "widely agreed"),
    # supply, planning
    ("supply", "Troops carry 72 hours of supply", C, "SUPPLY_GRACE=72", ""),
    ("supply", "Hold a pocket for about three days and it starves", O, "MAX_OUT_OF_SUPPLY_DAYS",
     "one source. The penalty only begins then and grows for the days shown, so a pocket weakens over weeks"),
    ("planning", "Planning is the reward for waiting before an attack", C, "PLANNING_MAX PLANNING_GAIN PLANNING_DECAY", ""),
    ("volunteers", "Volunteers can be recalled", C, "recall_volunteers VOLUNTEERS_RECALL_DAYS_PER_UNIT RECALL_VOLUNTEERS_AFTER_ARRIVAL_COOLDOWN", ""),
    # factions
    ("factions", "Changing a rule or replacing a goal costs initiative", C,
     "FACTION_INITIATIVE_CHANGE_RULE_COST REPLACING_UNFINISHED_FACTION_GOAL_COST", ""),
    ("factions", "Over 150 goals and over 60 rules", C, "count_goals count_rules", ""),
    # countries
    ("countries", "France starts with the Stronghold Network project", C, "fra_stronghold fra_stronghold_dlc",
     "only with Gotterdammerung"),
    ("countries", "Romania's cooperation costs 0.25 political power a day for each partner", C, "rom_cooperation", ""),
    ("countries", "Italy starts with 56 factories", C, "count_italy=56", "civilian, military and dockyards"),
    ("countries", "Country openers, focus orders and multiplayer roles", O, "", "one source each; not used"),
    # raids and DLC
    ("DLC", "Raids belong to Gotterdammerung", C, "raids_dlc",
     "this repository's prompt called them a By Blood Alone mechanic"),
    ("DLC", "Trial of Allegiance brought Balkan and balance-of-power mechanics", W, "toa_desc", "it is South America"),
    ("DLC", "Graveyard of Empires: Afghanistan and Iran", C, "goe_desc", ""),
    ("DLC", "Decisions and command power arrived with Waking the Tiger", N, "wtt_desc",
     "history; neither is gated on it now"),
    ("DLC", "Man the Guns and Waking the Tiger are not in this game (this repository's own checklist, not the "
     "report)", W, "mtg_shipped wtt_shipped",
     "the game ships them, with Together for Victory and Death or Dishonor, under integrated_dlc"),
    ("interface", "Fleet compositions can be saved", C, "saved_fleets", ""),
    # patch history
    ("history", "Release dates, checksums, and what each patch changed from what", N, "",
     "the install holds the present state only"),
    ("history", "Force Attack and faction rejoin exploits were fixed", N, "", "not used: the guidance advises no exploit"),
    ("AI", "The AI rarely motorises hubs, brings too little piercing and reacts late to encirclement", O, "",
     "stratemgames, guides-factory"),
    ("AI", "The British AI bombs Germany from May 1940", N, "", "patch note; the strategy file has no such date"),
    ("multiplayer", "Lobby rules, roles and the network check", O, "", "not used: the harness is single player only"),
)

OPEN_QUESTIONS: tuple[tuple[str, str], ...] = (
    ("Powered factory output and the energy cap", "5, 4.5 and 2.5 powered, 4, 3.5 and 2 unpowered; the cap is 6.6 per "
     "factory (`POWERED_FACTORY_SPEED*`, `BASE_FACTORY_SPEED*`, `ENERGY_COST_CAP`)."),
    ("Germany's starting economy law and consumer goods per law", "Partial mobilisation. Undisturbed isolation 50%, "
     "isolation 40%, civilian 35%, low 30%, partial 25%, war 20%, total 15%."),
    ("Strike force engagement options", "Do not engage is disabled for strike forces; the tooltip says a strike force "
     "must always be ready to engage."),
    ("Air pooling and overstacking", "Pooling is not in the files. Neither are the 25% and 50% thresholds: the files "
     "give 200 planes per base level and a penalty scale."),
    ("How many regimental companies, and which technology", "Fourteen, not twelve. Support weapons unlock heavy "
     "weapons, Great War artillery the infantry guns, rocket artillery the rocket battery, interwar anti-air and "
     "anti-tank their batteries; the tracked ones come with their vehicles."),
    ("Mastery multipliers, cap and bank", "Infantry 1, combat support 8, armour 10, operations 0.7; 40 a month; bank "
     "200, filled at a quarter of what overflows."),
    ("Hotkeys", "Q government, Shift+Q decisions, Ctrl+Q factions, W research, Shift+W agency, E diplomacy, Shift+E "
     "officer corps, R trade, T construction, Y production, U recruitment, I logistics, O army, P navy, L air "
     "(`interface/topbar.gui`, `common/../keybinds`). The harness sends no keys."),
    ("Are tank destroyer and anti-air companies still worth nothing", "Not a file question. They have 0.1 strength, no "
     "organisation and need 15 vehicles; heavy weapons add 30 organisation and 0.6 strength."),
    ("Faction initiative costs and goals", "Rule change 1, replacing an unfinished goal 1, doctrine sharing 1, a theatre "
     "1; 156 goals and 63 rules."),
    ("Does unescorted strategic bombing work now", "Not in the files: the turrets' air attack is there, the outcome "
     "needs a test in the game."),
)


class Missing(LookupError):
    """A fact's text is not in the install."""


_CACHE: dict[str, str] = {}


def _text(rel: str) -> str:
    if rel not in _CACHE:
        path = GAME / rel
        if not path.is_file():
            raise Missing(f"no file {rel}")
        _CACHE[rel] = path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
    return _CACHE[rel]


def _value(line: str) -> str:
    line = re.split(r"--|(?<!\S)#", line, maxsplit=1)[0].strip().rstrip(",")
    inner = re.match(r"^\w+ = \{ (\w+ = [^{}]+)\}$", line)
    if inner:
        line = inner[1].strip()
    quoted = re.search(r':\d*\s*"(.*)"$', line)
    if quoted:
        text = re.sub(r"§.", "", quoted[1])
        return text if len(text) <= 90 else text[:87] + "..."
    m = re.match(r"^[\w.\- ]+?\s*[=<>]\s*(.+)$", line)
    return (m[1] if m else line).strip().strip('"').replace("}", "").strip().strip('"')


def lookup(fact: str) -> dict:
    """``{file, line, value}`` of a fact in the install."""
    if fact in COUNTS:
        rel, count = COUNTS[fact]
        return {"file": rel, "line": 0, "value": str(count())}
    if fact in FACTS:
        rel, *steps = FACTS[fact]
        text = "\n" + _text(rel)
    else:
        section, _, name = fact.rpartition(".")
        rel, text = DEFINES, "\n" + _text(DEFINES)
        found = re.search(rf"^\s*{re.escape(name)}\s*=", text[text.index(f"\n{section} = {{") if section else 0:],
                          re.M)
        if not found:
            raise Missing(f"no define {fact}")
        steps = ([f"\n{section} = {{"] if section else []) + [found[0].lstrip("\n")]
    at = 0
    for step in steps:
        found = text.find(step, at)
        if found < 0:
            raise Missing(f"{fact}: {step!r} not found in {rel}")
        at = found + len(step)
    start = text.rfind("\n", 0, at - (1 if steps[-1].endswith("\n") else 0)) + 1
    line = text[start:text.find("\n", at)]
    value = _value(line)
    if value.startswith("{"):
        value = " ".join(value.split())
    return {"file": rel, "line": text.count("\n", 0, start), "value": value}


def same(claimed: str, value: str) -> bool:
    try:
        return abs(float(claimed) - float(value)) < 1e-9
    except ValueError:
        return claimed.lower() == value.lower()


def marked_ids() -> list[str]:
    from hoi4_harness import guidance

    return sorted({fact for _shown, fact in guidance.marked_numbers()})


def build() -> dict:
    """Both tables read from the install; raises when a verdict does not follow from the files."""
    ids: dict[str, None] = dict.fromkeys(marked_ids())
    claims, problems = [], []
    for n, (topic, claim, verdict, facts, note) in enumerate(CLAIMS, 1):
        agree = []
        names = []
        for item in facts.split():
            fact, _, claimed = item.partition("=")
            ids.setdefault(fact)
            names.append(fact)
            if claimed:
                agree.append(same(claimed, lookup(fact)["value"]))
        if verdict not in VERDICTS:
            problems.append(f"claim {n}: no verdict {verdict!r}")
        if verdict == C and (not names or not all(agree)):
            problems.append(f"claim {n} ({claim}): confirmed, but the files disagree or none is named")
        if verdict == W and agree and all(agree):
            problems.append(f"claim {n} ({claim}): called wrong, but the files agree")
        claims.append({"n": n, "topic": topic, "claim": claim, "verdict": verdict, "facts": names,
                       "note": note})
    if problems:
        raise SystemExit("\n".join(problems))
    return {"game": "1.20.2.1", "facts": {i: lookup(i) for i in sorted(ids)}, "claims": claims}


def markdown(data: dict) -> str:
    facts = data["facts"]
    tally = {v: sum(c["verdict"] == v for c in data["claims"]) for v in VERDICTS}

    def where(fact: str) -> str:
        at = facts[fact]
        return f"`{at['file']}:{at['line']}`" if at["line"] else f"`{at['file']}` (counted)"

    def cell(text: str) -> str:
        return text.replace("|", "\\|")

    out = [
        "# The 1.20.2.1 research claims, checked against the game files", "",
        "<!-- GENERATED by scripts/meta_verification.py --write from the install. Edit the tables there. -->",
        "", "A research report from December 2026 gathered patch notes and guide sites. It is not in the "
        "repository. This page takes its checkable claims one at a time and says what the installed "
        "files (1.20.2.1) hold. Where the files settle a claim, the files win.", "",
        "- **confirmed**: the files hold it. **wrong**: the files hold something else.",
        "- **not in the files**: nothing in the install settles it (patch history, engine behaviour).",
        "- **opinion**: advice. The guidance may quote it, labelled with its source, never as a fact.", "",
        "Verdicts: " + ", ".join(f"{tally[v]} {v}" for v in VERDICTS) + f" ({len(data['claims'])} claims).",
        "", "Rebuild with `python scripts/meta_verification.py --write`; without `--write` it compares "
        "this page with the install. It refuses a verdict the files contradict.", "",
        "## Claims", "", "| # | Topic | Claim | Verdict | File and line | Real value and note |",
        "|---|---|---|---|---|---|"]
    for c in data["claims"]:
        values = "; ".join(f"{f} = {facts[f]['value']}" for f in c["facts"])
        note = ". ".join(p for p in (values, c["note"]) if p)
        out.append(f"| {c['n']} | {c['topic']} | {cell(c['claim'])} | {c['verdict']} | "
                   f"{'<br>'.join(dict.fromkeys(where(f) for f in c['facts'])) or 'none'} | {cell(note)} |")
    out += ["", "## The report's ten open questions", "", "| # | Question | Answer |", "|---|---|---|"]
    out += [f"| {i} | {cell(q)} | {cell(a)} |" for i, (q, a) in enumerate(OPEN_QUESTIONS, 1)]
    out += ["", "## Every value used", "",
            "The ids are the marks in `src/hoi4_harness/guidance/levels/*.md` (`{{shown|id}}`). A name in "
            "capitals is a define.", "", "| Id | Value | File and line |", "|---|---|---|"]
    out += [f"| `{i}` | {cell(f['value'])} | {where(i)} |" for i, f in facts.items()]
    return "\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    data = build()
    text = json.dumps(data, indent=1, ensure_ascii=False) + "\n"
    if "--write" in argv:
        JSON_PATH.write_text(text, encoding="utf-8", newline="\n")
        MD_PATH.write_text(markdown(data), encoding="utf-8", newline="\n")
        print(f"wrote {len(data['claims'])} claims and {len(data['facts'])} facts")
        return 0
    if JSON_PATH.read_text(encoding="utf-8") != text or MD_PATH.read_text(encoding="utf-8") != markdown(data):
        print("the committed table differs from the install: run with --write and read the diff")
        return 1
    print("the committed table matches the install")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
