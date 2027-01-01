"""Faction detail, game rules, leader, special projects, raids and nukes views, and the two AI
weight orders (raid_priority, faction_initiative_priority). Small synthetic game files and save,
laid out as the 1.20 install and a 1.20 autosave lay them out."""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, faction_detail, game_rules_info, hooks, leader_info, projects_raids
from hoi4_harness import savescan as S
from hoi4_harness.identifiers import IdentifierIndex, Playset

FILES = {
    "common/game_rules/00_game_rules.txt": """
allow_access = {
\tname = "RULE_ALLOW_MILITARY_ACCESS"
\tgroup = "RULE_GROUP_GENERAL_FOREIGN_POLICY"
\tdefault = { name = "FREE" text = "RULE_OPTION_FREE" desc = "RULE_ACCESS_FREE_DESC" }
\toption = { name = "BLOCKED" text = "RULE_OPTION_BLOCKED" desc = "RULE_ACCESS_BLOCKED_DESC" }
}
allow_coups = {
\tname = "RULE_ALLOW_COUPS"
\toption = { name = "FREE" text = "RULE_OPTION_FREE" desc = "x" }
\toption = { name = "BLOCKED" text = "RULE_OPTION_BLOCKED" desc = "y" }
}
GER_ai_behavior = {
\tname = "GER_AI_BEHAVIOR"
\tgroup = "RULE_GROUP_AI_BEHAVIOR"
\tdefault = { name = DEFAULT text = "RULE_OPTION_DEFAULT" desc = "RULE_OPTION_DEFAULT_AI_DESC" }
\toption = { name = FASCIST text = "RULE_OPTION_FASCIST" desc = "RULE_FASCIST_GER_DESC" }
}
SOV_ai_behavior = {
\tname = "SOV_AI_BEHAVIOR"
\tgroup = "RULE_GROUP_AI_BEHAVIOR"
\tdefault = { name = DEFAULT text = "RULE_OPTION_DEFAULT" desc = "RULE_OPTION_DEFAULT_AI_DESC" }
}
""",
    "common/country_leader/00_traits.txt": """
@tier2_cp_cap_increase = 20
leader_traits = {
\tGER_fuhrer = {
\t\trandom = no
\t\tsprite = 3
\t\tpolitical_power_factor = 0.25
\t\tai_desired_divisions_factor = 0.20
\t\tcustom_modifier_tooltip = FUHRER_TT
\t\thidden_modifier = { army_advisor_cost_factor = -0.15 }
\t\tai_will_do = { factor = 1 }
\t}
\tarmy_chief_offensive_2 = {
\t\tarmy_attack_factor = 0.1
\t\tcommand_cap_increase = @tier2_cp_cap_increase
\t}
\treich_architect = {
\t\tproduction_speed_buildings_factor = 0.1
\t\tequipment_bonus = { armor = { maximum_speed = 0.1 } }
\t}
\tduce = { stability_factor = 0.1 }
}
""",
    "common/factions/goals/goals.txt": """
faction_manifest_conquest = { name = conquest_name is_manifest = yes }
faction_goal_undo_versailles = {
\tname = undo_versailles_name
\tdescription = undo_versailles_desc
\tcategory = medium_term
\tcompleted = { controls_state = 28 }
\tcomplete_effect = { add_faction_power_projection = 100 }
}
faction_goal_one_germany = { name = one_germany_name category = short_term completed = { always = no } }
""",
    "common/factions/templates/axis.txt": "faction_template_axis = { name = Axis }\n",
    "common/special_projects/projects/nuclear.txt": """
sp_nuclear_reactor = {
\tspecialization = specialization_nuclear
\tcomplexity = sp_complexity.large
\tprototype_time = sp_time.prototype.long
\tavailable = { FROM = { has_tech = atomic_research } }
\tresource_cost = { resources = { steel=6 } }
\tproject_output = { country_effects = { set_technology = { nuclear_reactor = 1 } } }
}
sp_nuclear_bomb = {
\tspecialization = specialization_nuclear
\tcomplexity = sp_complexity.large
\tspecial_project_parent = { sp_nuclear_reactor }
\tproject_output = { country_effects = { add_nuclear_bombs = 1
\t\thidden_effect = { set_country_flag = secret_bomb_flag } } }
}
sp_land_flamethrower_tank = { specialization = specialization_land }
""",
    "common/raids/raids.txt": """
types = {
\tfacility_strike = {
\t\tdays_to_prepare = 90
\t\tcategory = air_raids
\t\tcommand_power = 25
\t\tallowed = { has_dlc = "Gotterdammerung" }
\t\tunit_requirements = { equipment = { type = { strategic_bomber } amount = { min = 70 } } }
\t\tlaunchable = { has_war_with = FROM }
\t}
\tGER_kremlin_bombing = {
\t\tdays_to_prepare = 30
\t\tcategory = air_raids
\t\tcommand_power = 15
\t\tallowed = { original_tag = GER }
\t}
\tCHI_great_wall_raid_land = {
\t\tcategory = land_infiltration_raids
\t\tcommand_power = 15
\t\tallowed = { is_literally_china = yes has_dlc = "No Compromise, No Surrender" }
\t}
\tJAP_pearl_harbor_strike = {
\t\tcategory = air_raids
\t\tcommand_power = 30
\t\tallowed = { original_tag = JAP }
\t}
\tnuclear_strike = {
\t\tdays_to_prepare = 30
\t\tcategory = nuclear_raids
\t\tcommand_power = 20
\t\tessential_equipment = { nukes = 1 }
\t\tlaunchable = { has_war_with = FROM }
\t}
}
""",
    "common/scripted_triggers/CHI_scripted_triggers.txt": """
is_literally_china = {
\tOR = {
\t\toriginal_tag = CHI
\t\toriginal_tag = PRC
\t}
}
""",
    "common/raids/categories/cats.txt": """
categories = {
\tair_raids = { intel_source = air }
\tnuclear_raids = { intel_source = air available = { is_special_project_completed = sp:sp_nuclear_bomb } }
}
""",
    "common/buildings/00_buildings.txt": """
buildings = {
\tarms_factory = { base_cost = 7200 }
\tnuclear_reactor = {
\t\tnuclear_reactor = yes
\t\tcountry_modifiers = { modifiers = { nuclear_production_factor = 3 } }
\t}
}
""",
    "localisation/english/misc_l_english.yml": """l_english:
 RULE_ALLOW_MILITARY_ACCESS: "Military Access"
 RULE_ALLOW_COUPS: "Coups"
 RULE_OPTION_FREE: "Free"
 RULE_OPTION_BLOCKED: "Blocked"
 RULE_ACCESS_BLOCKED_DESC: "Nobody can ask for military access."
 GER_AI_BEHAVIOR: "@GER Germany"
 SOV_AI_BEHAVIOR: "Soviet Union"
 RULE_OPTION_DEFAULT: "Default"
 RULE_OPTION_FASCIST: "Fascist"
 RULE_FASCIST_GER_DESC: "The German AI will remain §Yfascist§!."
 GER_adolf_hitler: "Adolf Hitler"
 GER_albert_speer: "Albert Speer"
 GER_ludwig_beck: "Ludwig Beck"
 ITA_mussolini: "Benito Mussolini"
 nazism: "Nazism"
 fascism: "Fascist"
 GER_fuhrer: "$GER_der_fuhrer$"
 GER_der_fuhrer: "Der Fuhrer"
 FUHRER_TT: "Military advisors cost 15% less"
 army_chief_offensive_2: "Army Offense (Expert)"
 Axis: "Axis"
 conquest_name: "Conquest and Domination"
 undo_versailles_name: "Avenge the Versailles Treaty"
 undo_versailles_desc: "Undo the Diktat."
 one_germany_name: "Unite the German States"
 joining_rule_non_communist: "Non-Communists Only"
 sp_nuclear_reactor: "Nuclear Reactor"
 sp_nuclear_bomb: "Nuclear Fission Bomb Project"
 sp_land_flamethrower_tank: "Flamethrower Tank"
 nuclear_facility: "Nuclear Research Facility"
 raid_type_facility_strike: "Facility Strike"
 raid_type_nuclear_strike: "Nuclear Strike"
""",
}

SAVE = """HOI4txt
date="1939.10.1.2"
gameplaysettings={
\tdifficulty="normal"
\tironman=0
\thistorical=0
}
game_rules={
\tGER_ai_behavior="FASCIST"
\tallow_coups="BLOCKED"
}
states={
\t64={
\t\tbuildings={
\t\t\tnuclear_reactor={
\t\t\t\tlevel=1
\t\t\t}
\t\t}
\t\towner="GER"
\t}
\t2={
\t\tbuildings={
\t\t\tnuclear_reactor={
\t\t\t\tlevel=1
\t\t\t}
\t\t}
\t\towner="ITA"
\t}
}
equipments={
}
character_manager={
\tcharacter={
\t\tid={ id=1800 type=73 }
\t\ttoken="GER_adolf_hitler"
\t\tname="GER_adolf_hitler"
\t\tcountry_leaders={
\t\t\tcountry_leader={
\t\t\t\tideology=nazism
\t\t\t\ttraits={ GER_fuhrer }
\t\t\t}
\t\t}
\t}
\tcharacter={
\t\tid={ id=1886 type=73 }
\t\ttoken="GER_albert_speer"
\t\tname="GER_albert_speer"
\t\tadvisors={
\t\t\tadvisor={
\t\t\t\tslot="political_advisor"
\t\t\t\tidea_token="speer"
\t\t\t\tpolitical_power=150
\t\t\t\ttraits={
"reich_architect"
\t\t\t\t}
\t\t\t}
\t\t}
\t}
\tcharacter={
\t\tid={ id=1865 type=73 }
\t\ttoken="GER_ludwig_beck"
\t\tname="GER_ludwig_beck"
\t\tadvisors={
\t\t\tadvisor={
\t\t\t\tslot="army_chief"
\t\t\t\tpolitical_power=100
\t\t\t\ttraits={
"army_chief_offensive_2"
\t\t\t\t}
\t\t\t}
\t\t}
\t}
\tcharacter={
\t\tid={ id=1923 type=73 }
\t\ttoken="GER_karl_becker"
\t\tscientist={
\t\t\ttraits={ scientist_trait_fast_learner }
\t\t\tskills={ specialization_nuclear={ level=4 } }
\t\t}
\t}
\tcharacter={
\t\tid={ id=2000 type=73 }
\t\ttoken="ITA_mussolini"
\t\tname="ITA_mussolini"
\t\tcountry_leaders={
\t\t\tcountry_leader={
\t\t\t\tideology=fascism_ideology
\t\t\t\ttraits={ duce }
\t\t\t}
\t\t}
\t}
}
raids={
\ttargets={
\t}
\tcountries={
\t\t{
\t\t\tpriority=1
\t\t}
\t\t{
\t\t\ttag="GER"
\t\t\traid_instance={
\t\t\t\t{
\t\t\t\t\tphase="PREPARING"
\t\t\t\t\ttype="facility_strike"
\t\t\t\t\ttarget={
\t\t\t\t\t\tbuilding={
\t\t\t\t\t\t\ttemplate=naval_facility
\t\t\t\t\t\t\tlocation=6
\t\t\t\t\t\t}
\t\t\t\t\t}
\t\t\t\t\tvictim_country="ENG"
\t\t\t\t}
\t\t\t}
\t\t}
\t\t{
\t\t\ttag="ENG"
\t\t\traid_instance={
\t\t\t\t{
\t\t\t\t\tphase="ENDED"
\t\t\t\t\toutcome="CANCELED"
\t\t\t\t\ttype="facility_strike"
\t\t\t\t\ttarget={
\t\t\t\t\t\tbuilding={
\t\t\t\t\t\t\ttemplate=land_facility
\t\t\t\t\t\t\tlocation=9534
\t\t\t\t\t\t}
\t\t\t\t\t}
\t\t\t\t\traid_source={
\t\t\t\t\t\ttype=air_base
\t\t\t\t\t\tprovince=13070
\t\t\t\t\t}
\t\t\t\t\tdetected=yes
\t\t\t\t\tvictim_country="GER"
\t\t\t\t}
\t\t\t\t{
\t\t\t\t\tphase="PREPARING"
\t\t\t\t\ttype="facility_strike"
\t\t\t\t\tdetected=no
\t\t\t\t\tvictim_country="GER"
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
faction_system={
\tcountries={
4 {
\t\t\tindex=1
\t\t\tdata={
\t\t\t\tinfluence_status={
5 {
\t\t\t\t\t\tindex=0
\t\t\t\t\t\tdata=345.2
\t\t\t\t\t}
{
\t\t\t\t\t\tindex=2
\t\t\t\t\t\tdata=1600
\t\t\t\t\t}
{
\t\t\t\t\t\tindex=3
\t\t\t\t\t\tdata=-3.4
\t\t\t\t\t}
{
\t\t\t\t\t\tindex=4
\t\t\t\t\t\tdata=200
\t\t\t\t\t}
\t\t\t\t}
\t\t\t\tinitiative=7.35
\t\t\t\tcontribution=-3.4
\t\t\t}
\t\t}
{
\t\t\tindex=3
\t\t\tdata={
\t\t\t\tinfluence_status={
5 {
\t\t\t\t\t\tindex=1
\t\t\t\t\t\tdata=100
\t\t\t\t\t}
{
\t\t\t\t\t\tindex=2
\t\t\t\t\t\tdata=620
\t\t\t\t\t}
\t\t\t\t}
\t\t\t\tinitiative=0.39
\t\t\t}
\t\t}
\t}
}
countries={
\tGER={
\t\tprogram_status={
\t\t\tproject_pool={
\t\t\t\tproject={
\t\t\t\t\tsp_nuclear_reactor={
\t\t\t\t\t\tprogress={
\t\t\t\t\t\t\tcurrent_state=0
\t\t\t\t\t\t\tprototype_state={
\t\t\t\t\t\t\t\tproject_progress=24
\t\t\t\t\t\t\t\titerations=2
\t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t\thistory={
\t\t\t\t\t\t\t{
\t\t\t\t\t\t\t\toption=sp_reward_option_a
\t\t\t\t\t\t\t\tprototype_reward=sp_nuclear_minor_progress_generic_reward
\t\t\t\t\t\t\t}
\t\t\t\t\t\t\t{
\t\t\t\t\t\t\t\toption=undefined
\t\t\t\t\t\t\t\tprototype_reward=undefined
\t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t\tstart=yes
\t\t\t\t\t\tcompleted=no
\t\t\t\t\t}
\t\t\t\t\tsp_nuclear_bomb={
\t\t\t\t\t\tstart=no
\t\t\t\t\t\tcompleted=no
\t\t\t\t\t}
\t\t\t\t\tsp_land_flamethrower_tank={
\t\t\t\t\t\tstart=yes
\t\t\t\t\t\tcompleted=yes
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\tprogram={
\t\t\t\tprovince=3684
\t\t\t\tproject=sp_nuclear_reactor
\t\t\t\tscientist={
\t\t\t\t\tscientist={ id=1923 type=73 }
\t\t\t\t}
\t\t\t\tbuilding="nuclear_facility"
\t\t\t\tunread_prototype_rewards=1
\t\t\t}
\t\t\tbreakthrough={
\t\t\t\tspecialization_nuclear=7401
\t\t\t}
\t\t}
\t\tcharacters={
\t\t\tcharacter_status={
\t\t\t\tcharacter={ id=1800 type=73 }
\t\t\t}
\t\t\tappointed_advisors={
\t\t\t\t{
\t\t\t\t\tslot="political_advisor"
\t\t\t\t\tcharacter={ id=1886 type=73 }
\t\t\t\t}
\t\t\t\t{
\t\t\t\t\tslot="army_chief"
\t\t\t\t\tcharacter={ id=1865 type=73 }
\t\t\t\t}
\t\t\t}
\t\t}
\t\tpolitics={
\t\t\tparties={
\t\t\t\tfascism={
\t\t\t\t\tpopularity=71.2
\t\t\t\t\tcountry_leader={
{
\t\t\t\t\t\t\tideology="nazism"
\t\t\t\t\t\t\tcharacter={ id=1800 type=73 }
\t\t\t\t\t\t}
 \t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\truling_party=fascism
\t\t}
\t\tnukes={
\t\t\t{
\t\t\t\tamount=2003
\t\t\t\tnukes_ready=1
\t\t\t}
\t\t\t{
\t\t\t\tamount=0
\t\t\t\tnukes_ready=0
\t\t\t}
\t\t\tdate="1939.9.21.1"
\t\t}
\t\tvariables={
\t\t\tllmb_nukes=2
\t\t}
\t}
\tENG={
\t\tcapital=126
\t}
\tITA={
\t\tpolitics={
\t\t\tparties={
\t\t\t\tfascism={
\t\t\t\t\tcountry_leader={
{
\t\t\t\t\t\t\tideology="fascism_ideology"
\t\t\t\t\t\t\tcharacter={ id=2000 type=73 }
\t\t\t\t\t\t}
 \t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\truling_party=fascism
\t\t}
\t\tnukes={
\t\t\t{
\t\t\t\tamount=9
\t\t\t\tnukes_ready=9
\t\t\t}
\t\t}
\t}
}
faction={
\tideology=fascism
\tmembers={
\t\t"GER"
\t\t"ITA"
\t}
\ttemplate="faction_template_axis"
\trule_status={
\t\trules={
\t\t\tjoining_rule_non_communist
\t\t}
\t}
\tgoal_status={
\t\tmanifest=faction_manifest_conquest
\t\tgoals={
\t\t\t{
\t\t\t\tgoal=faction_manifest_conquest
\t\t\t\tstatus=active
\t\t\t}
\t\t\t{
\t\t\t\tgoal=faction_goal_undo_versailles
\t\t\t\tstatus=active
\t\t\t}
\t\t}
\t\tcompleted_goals={
\t\t\tfaction_goal_one_germany
\t\t}
\t}
\tpower_projection_from_effects=550
}
faction={
\tideology=communism
\tmembers={
\t\t"ENG"
\t}
\ttemplate="faction_template_comintern"
}
"""


@pytest.fixture
def index(tmp_path):
    for rel, text in FILES.items():
        path = tmp_path / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    return IdentifierIndex(playset=Playset.from_paths(tmp_path / "game"))


def ctx(index, tag="GER", crlf=False):
    text = SAVE.replace("\n", "\r\n") if crlf else SAVE
    return hooks.ViewContext(index, tag, "SOV", None, None, _text=text)


def test_the_plugins_are_listed_and_register_their_views_and_orders():
    for name in ("faction_detail", "game_rules_info", "leader_info", "projects_raids"):
        assert name in hooks.PLUGINS
    hooks.load()
    assert {"faction_detail", "rules", "leader", "special_projects", "raids", "nukes"} <= set(hooks.VIEWS)
    assert {"raid_priority", "faction_initiative_priority"} <= set(hooks.ORDERS)


def test_the_scan_finds_countries_in_order_and_reads_a_crlf_save(index):
    scan = S.of(ctx(index, crlf=True))
    assert scan.order() == ["GER", "ENG", "ITA"]
    assert scan.tag_of(1) == "GER" and scan.tag_of(3) == "ITA" and scan.tag_of(0) is None
    assert scan.country("GER", "politics")["ruling_party"] == "fascism"
    assert scan.country("ENG", "politics") is None
    assert scan.characters().get(1800)["token"] == "GER_adolf_hitler"


def test_rules_in_plain_words(index):
    out = game_rules_info.rules_view(ctx(index), None)
    changed = {c["id"]: c for c in out["changed_from_default"]}
    assert changed["GER_ai_behavior"]["option"] == "Fascist"
    assert changed["GER_ai_behavior"]["rule"] == "Germany"
    assert changed["GER_ai_behavior"]["what"] == "The German AI will remain fascist."
    assert changed["allow_coups"]["default"] == "Free"   # no default block: the first option
    assert "Military Access: Free" in out["at_default"]
    assert out["ai_behaviour_at_default"].endswith("Soviet Union")
    assert out["historical_focus"] is False and out["difficulty"] == "normal"
    one = game_rules_info.rules_view(ctx(index), "ger_ai_behavior")
    assert [o["id"] for o in one["options"] if o.get("this_game")] == ["FASCIST"]
    assert [o["id"] for o in one["options"] if o.get("default")] == ["DEFAULT"]


def test_leader_traits_advisors_and_high_command(index):
    out = leader_info.leader_view(ctx(index), None)
    assert out["leader"] == "Adolf Hitler" and out["ideology"] == "Nazism"
    fuhrer = out["traits"][0]
    assert fuhrer["trait"] == "Der Fuhrer"                      # $GER_der_fuhrer$ followed
    assert "political_power_factor +0.25" in fuhrer["effects"]          # #1314: in words
    assert "ai_desired" not in fuhrer["effects"] and "army_advisor_cost" not in fuhrer["effects"]
    assert "Military advisors cost 15% less" in fuhrer["effects"]
    assert [a["name"] for a in out["advisors"]] == ["Albert Speer"]
    assert out["advisors"][0]["hire_cost_pp"] == 150
    assert "armor: maximum_speed +0.1" in out["advisors"][0]["traits"][0]["effects"]   # #1314
    chief = out["high_command"][0]
    assert chief["slot"] == "army chief" and chief["name"] == "Ludwig Beck"
    assert "command_cap_increase +20" in chief["traits"][0]["effects"]    # @variable resolved
    other = leader_info.leader_view(ctx(index), "ita")
    assert other["leader"] == "Benito Mussolini" and "advisors" not in other
    assert other["traits"][0]["effects"] == "stability_factor +0.1"
    assert leader_info.leader_view(ctx(index), "army_chief_offensive_2")["trait"] == "Army Offense (Expert)"


def test_faction_influence_for_a_member_and_not_for_others(index):
    out = faction_detail.faction_detail_view(ctx(index), None)
    assert out["faction"] == "Axis" and out["leader"] == "GER"
    assert out["manifest"]["name"] == "Conquest and Domination"
    assert out["goals"] == [{"id": "faction_goal_undo_versailles", "name": "Avenge the Versailles Treaty",
                             "category": "medium_term", "status": "active"}]
    assert out["completed_goals"] == ["Unite the German States"]
    assert out["rules"] == ["Non-Communists Only"]
    ger, ita = out["influence"]
    assert ger["sources"] == {"war score": 345.2, "industrial capacity": 1600.0, "contribution": -3.4,
                              "faction leader default": 200.0}
    assert ger["influence"] == 2141.8 and ita["influence"] == 720.0
    assert ger["share_pct"] == round(100 * 2141.8 / 2861.8, 1) and ger["rank"] == 1
    assert ita["sources"]["events and effects"] == 100.0 and ita["initiative"] == 0.39
    assert out["you"]["lead"] and out["you"]["take_lead_needs_share_pct"] == 40
    # ENG's faction: members and goals, but no influence from outside it
    eng = faction_detail.faction_detail_view(ctx(index), "ENG")
    assert eng["members"] == ["ENG"] and "influence" not in eng and "not a member" in eng["note"]
    goal = faction_detail.faction_detail_view(ctx(index), "faction_goal_undo_versailles")
    assert goal["done_when"] == "controls_state = 28"
    assert "add_faction_power_projection = 100" in goal["on_complete"]


def test_special_projects_own_only_with_progress_and_waiting_reward(index):
    out = projects_raids.special_projects_view(ctx(index), None)
    fac = out["facilities"][0]
    assert fac["facility"] == "Nuclear Research Facility" and fac["project"] == "Nuclear Reactor"
    assert fac["scientist"]["skills"] == {"nuclear": 4} and fac["unread_rewards"] == 1
    active = out["in_progress"][0]
    assert active["name"] == "Nuclear Reactor" and active["progress_pct"] == 24
    assert active["reward_choice_waiting"] is True
    assert active["rewards_rolled"] == ["sp_nuclear_minor_progress_generic_reward"]
    assert out["completed"] == ["Flamethrower Tank"]
    assert out["not_started_ids"] == {"nuclear": ["sp_nuclear_bomb"]}
    assert out["breakthrough_points"] == {"nuclear": 0.74}
    one = projects_raids.special_projects_view(ctx(index), "sp_nuclear_bomb")
    assert one["needs_first"] == ["Nuclear Reactor"] and one["status"] == "not started"
    assert "add_nuclear_bombs = 1" in one["output"]
    # ITA's own view reads ITA's block (none), never GER's
    assert projects_raids.special_projects_view(ctx(index, "ITA"), None)["projects"] is None


def test_raids_own_detected_against_and_types_for_this_country(index):
    out = projects_raids.raids_view(ctx(index), None)
    assert out["your_raids"] == [{"type": "facility_strike", "phase": "PREPARING",
                                  "target": "naval_facility at province 6", "victim": "ENG",
                                  # #1469: every live raid says whether it goes by itself
                                  "auto_launch": "off: it launches only by launch_raid "
                                                 "(set_raid_auto_launch turns it on, with the "
                                                 "success chance to wait for)"}]
    against = out["detected_raids_against_you"]
    assert len(against) == 1 and against[0]["by"] == "ENG" and against[0]["outcome"] == "CANCELED"
    ids = [r["id"] for r in out["raid_types"]]
    assert "GER_kremlin_bombing" in ids and "JAP_pearl_harbor_strike" not in ids
    assert "CHI_great_wall_raid_land" not in ids      # is_literally_china, a scripted trigger
    strike = next(r for r in out["raid_types"] if r["id"] == "facility_strike")
    assert strike["command_power"] == 25 and strike["days_to_prepare"] == 90
    assert "strategic_bomber" in strike["needs"] and strike["name"] == "Facility Strike"
    one = projects_raids.raids_view(ctx(index), "nuclear_strike")
    assert one["launch_needs"] == "has_war_with = FROM"
    assert "sp_nuclear_bomb" in one["available_when"] and one["detected_by"] == "air intel"


def test_nukes_held_reactors_owned_and_projects(index):
    out = projects_raids.nukes_view(ctx(index), None)
    # #1332: amount is 1000 x bombs + progress (2003: 2 bombs), cross-checked with llmb_nukes
    assert out["bombs"]["nuclear_bomb"] == {"bombs": 2, "save_nukes_ready": 1,
                                            "production_progress": "3.0 of 1000 toward the next "
                                                                   "bomb (0%)"}
    # #1448: the second block is the thermonuclear count, no longer only inferred
    assert out["bombs"]["thermonuclear_bomb"]["bombs"] == 0
    assert "inferred_bombs" not in out["bombs"]["thermonuclear_bomb"]
    assert out["reactors"] == [{"building": "nuclear_reactor", "state": 64, "level": 1}]
    assert "nuclear_production_factor = 3" in out["reactor_effects"]["nuclear_reactor"]
    assert out["projects"]["sp_nuclear_reactor"]["status"] == "in progress"
    assert [s["id"] for s in out["strikes"]] == ["nuclear_strike"]
    assert out["orders"]["launch_nuke"].startswith("refused")


def test_raid_priority_compiles_a_guarded_ai_weight_and_refuses_bad_input():
    lines = projects_raids.raid_priority({"target": "eng", "value": 200}, "GER", None)
    assert len(lines) == 1
    assert lines[0].startswith("if = { limit = { country_exists = ENG } add_ai_strategy = { type = "
                               "raid_target_country id = ENG value = 200 } ")
    assert baked._MARKER.search(lines[0])          # the done-flag goes inside the guard
    for bad in ({"target": "GER", "value": 50}, {"target": "england", "value": 50},
                {"target": "ENG", "value": 900}, {"target": "ENG", "value": "lots"}):
        with pytest.raises(hooks.OrderError):
            projects_raids.raid_priority(bad, "GER", None)
    with pytest.raises(hooks.OrderError, match="no country"):
        projects_raids.raid_priority({"target": "XYZ", "value": 5}, "GER", SimpleNamespace(tags={"ENG"}))


def test_faction_initiative_priority_through_the_plan_compiler():
    hooks.load()
    lines, cost = baked._order(None, "GER", {"name": "faction_initiative_priority",
                                             "arguments": {"spend_on": "program", "value": 10}})
    assert cost == 0.0
    assert re.match(r"if = \{ limit = \{ is_in_faction = yes \} add_ai_strategy = \{ type = "
                    r"spent_faction_initiative_priority id = program value = 10 \} log = ", lines[0])
    with pytest.raises(baked.PlanError, match="spend_on is one of"):
        baked._order(None, "GER", {"name": "faction_initiative_priority",
                                   "arguments": {"spend_on": "rules", "value": 10}})
    body, _ = baked._done_flag(lines[0], "llmb_x")
    assert body.index("set_country_flag = llmb_x") > body.index("is_in_faction")


def test_views_without_a_save_say_so(index):
    empty = hooks.ViewContext(index, "GER", "SOV", None, None, _text="")
    for fn in (projects_raids.raids_view, projects_raids.nukes_view, projects_raids.special_projects_view,
               leader_info.leader_view, faction_detail.faction_detail_view, game_rules_info.rules_view):
        assert "error" in fn(empty, None)


def test_raid_types_behind_a_scripted_trigger_go_to_the_countries_it_names(index):
    china = {r["id"] for r in projects_raids.raids_view(ctx(index, "CHI"), None)["raid_types"]}
    assert "CHI_great_wall_raid_land" in china and "GER_kremlin_bombing" not in china


def test_hidden_blocks_are_cut_from_script_text():
    text = "a = 1 hidden_effect = { b = { c = 2 } } d = 3 # x {\n e = 4"
    assert S.visible(text) == "a = 1  d = 3 \n e = 4"


def test_project_output_leaves_out_its_hidden_effect(index):
    one = projects_raids.special_projects_view(ctx(index), "sp_nuclear_bomb")
    assert "add_nuclear_bombs = 1" in one["output"]
    assert "secret_bomb_flag" not in one["output"] and "hidden_effect" not in one["output"]


def test_ai_weights_are_whole_numbers():
    line = projects_raids.raid_priority({"target": "ENG", "value": 0.00001}, "GER", None)[0]
    assert "value = 0 }" in line and "e-" not in line
    line = faction_detail.faction_initiative_priority({"spend_on": "program", "value": 7.6}, "GER", None)[0]
    assert "value = 8 }" in line
