"""#1318: the doctrine look lists what the doctrine screen shows.

Each grand doctrine and sub-doctrine the country may take, with its experience cost and its
effects in words, each track's mastery rewards with the mastery they need, and the ones held
marked, from the playset's ``common/doctrines``. A doctrine whose ``visible`` rules the country out
(a DLC variant) is not on the screen; another country's screen is refused."""

from __future__ import annotations

import json

import pytest

from hoi4_harness import hooks
from hoi4_harness.dlc import DlcSet
from hoi4_harness.identifiers import IdentifierIndex, Playset

FILES = {
    "common/doctrines/folders/doctrine_folders.txt": (
        'land = { allowed = { always = yes } name = "land_doctrine_folder" }\n'
        'air = { allowed = { always = yes } name = "air_doctrine_folder" }\n'),
    "common/doctrines/tracks/land.txt": (
        "infantry = { name = DOCTRINE_TRACK_INFANTRY mastery = { multiplier = 1 } }\n"
        "armor = { name = DOCTRINE_TRACK_ARMOR mastery = { multiplier = 1 } }\n"),
    "common/doctrines/grand_doctrines/land.txt": """mobile_warfare = {
    folder = land
    name = GRAND_DOCTRINE_MOBILE_WARFARE
    available = { always = yes }
    xp_cost = 100
    xp_type = army
    ai_will_do = { base = 1 modifier = { factor = 95 original_tag = GER } }
    tracks = { infantry armor }
    planning_speed = 0.20
    enable_tactic = tactic_unexpected_thrust
    milestones = {
        {
            org_loss_when_moving = -0.15
            effect = { set_variable = { infantry_milestone_var = 1 } }
        }
        {
            category_army = { breakthrough = 0.15 }
            enable_tactic = tactic_blitz
        }
    }
}
superior_firepower = {
    folder = land
    name = GRAND_DOCTRINE_SUPERIOR_FIREPOWER
    xp_cost = 120
    xp_type = army
    tracks = { infantry armor }
    category_line_artillery = { soft_attack = 0.1 }
    milestones = { { supply_consumption_factor = -0.1 } { } }
}
""",
    "common/doctrines/grand_doctrines/air.txt": """strategic_destruction = {
    folder = air
    name = GRAND_DOCTRINE_STRATEGIC_DESTRUCTION
    xp_cost = 100
    xp_type = air
    tracks = { }
    air_superiority_bonus_in_combat = 0.05
}
""",
    "common/doctrines/subdoctrines/land/infantry.txt": """mobile_infantry = {
    track = infantry
    name = SUBDOCTRINE_MOBILE_INFANTRY
    xp_cost = 50
    xp_type = army
    available = { always = yes }
    category_all_infantry = { breakthrough = 0.1 }
    effect = {
        add_tech_bonus = { bonus = 0.5 uses = 1 category = motorized_equipment }
        hidden_effect = { set_country_flag = secret_doctrine_flag }
    }
    rewards = {
        cavalry_charge = { category_cavalry = { breakthrough = 0.20 } }
        infiltration = { mastery = 150 planning_speed = 0.1 }
    }
}
peoples_war = {
    track = infantry
    name = SUBDOCTRINE_PEOPLES_WAR
    xp_cost = 50
    xp_type = army
    available = { has_government = communism }
    rewards = { first = { army_morale_factor = 0.1 } }
}
""",
    "common/doctrines/subdoctrines/land/armor.txt": """armored_spearhead = {
    track = armor
    name = SUBDOCTRINE_ARMORED_SPEARHEAD
    xp_cost = 100
    xp_type = army
    visible = { has_dlc = "La Resistance" }
    category_tanks = { max_organisation = 5 }
    rewards = { }
}
armored_spearhead_no_lar = {
    track = armor
    name = SUBDOCTRINE_ARMORED_SPEARHEAD
    xp_cost = 100
    xp_type = army
    visible = { NOT = { has_dlc = "La Resistance" } }
    category_tanks = { max_organisation = 3 }
    rewards = { }
}
swedish_armor = {
    track = armor
    name = SUBDOCTRINE_SWEDISH_ARMOR
    xp_cost = 100
    xp_type = army
    available = { original_tag = NOR }
    rewards = { }
}
""",
    "localisation/english/d_l_english.yml": """l_english:
 land_doctrine_folder:0 "Land Doctrine"
 air_doctrine_folder:0 "Air Doctrine"
 DOCTRINE_TRACK_INFANTRY:0 "Infantry"
 DOCTRINE_TRACK_ARMOR:0 "Armor"
 GRAND_DOCTRINE_MOBILE_WARFARE:0 "Mobile Warfare"
 GRAND_DOCTRINE_SUPERIOR_FIREPOWER:0 "Superior Firepower"
 GRAND_DOCTRINE_STRATEGIC_DESTRUCTION:0 "Strategic Destruction"
 SUBDOCTRINE_MOBILE_INFANTRY:0 "Mobile Infantry"
 SUBDOCTRINE_PEOPLES_WAR:0 "People's Militia"
 SUBDOCTRINE_ARMORED_SPEARHEAD:0 "Armored Spearhead"
 SUBDOCTRINE_SWEDISH_ARMOR:0 "Nordic Armor"
 mobile_infantry_cavalry_charge:0 "Modernized Cavalry"
 mobile_infantry_infiltration:0 "Infiltration"
 tactic_unexpected_thrust:0 "Unexpected Thrust"
 tactic_blitz:0 "Blitz"
 MODIFIER_PLANNING_SPEED:0 "Planning Speed"
 MODIFIER_ORG_LOSS_WHEN_MOVING:0 "Org Loss when Moving"
 category_all_infantry:0 "All Infantry"
 category_cavalry:0 "Mounted Infantry"
""",
    "common/defines/00_defines.lua": "NDefines = {\nNDoctrines = {\n"
                                     "\tDEFAULT_REWARD_MASTERY = 120.0,\n}\n}\n",
}

SAVE = """HOI4txt
date="1938.5.1.12"
countries={
\tSWE={
\t\tpolitics={
\t\t}
\t}
\tNOR={
\t}
}
doctrine={
\tcountries={
\t\t{
\t\t}
\t\t{
\t\t\tfolder={
\t\t\t\t{
\t\t\t\t\tgrand_doctrine="mobile_warfare"
\t\t\t\t\tfolder="land"
\t\t\t\t\ttracks={
\t\t\t\t\t\t{
\t\t\t\t\t\t\tsub_doctrine="mobile_infantry"
\t\t\t\t\t\t\tmastery=130
\t\t\t\t\t\t\trewards=1
\t\t\t\t\t\t}
\t\t\t\t\t\t{
\t\t\t\t\t\t\tmastery=0
\t\t\t\t\t\t}
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
"""


@pytest.fixture
def ctx(tmp_path):
    for rel, body in FILES.items():
        path = tmp_path / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    dlc = DlcSet(active=frozenset({"La Resistance"}), source="explicit")
    index = IdentifierIndex(playset=Playset.from_paths(tmp_path / "game", [], dlc))
    save = tmp_path / "SWE_1938_05_01.hoi4"
    save.write_text(SAVE, encoding="utf-8")
    return hooks.ViewContext(index, "SWE", "SWE", save, None)


def ask(ctx, ident):
    hooks.load()
    out = hooks.VIEWS["doctrines"].fn(ctx, ident)
    json.dumps(out)
    return out


def test_1318_the_screen_lists_grand_and_sub_doctrines_with_cost_effects_and_held(ctx):
    out = ask(ctx, None)
    land, air = out["folders"]
    assert (land["name"], land["grand_doctrine"]) == ("Land Doctrine", "Mobile Warfare")
    mobile, firepower = land["grand_doctrines"]
    assert mobile["held"] is True and mobile["cost"] == "100 army experience"
    assert mobile["does"] == "Planning Speed +0.2; tactic Unexpected Thrust"
    assert "held" not in firepower and firepower["cost"] == "120 army experience"
    assert firepower["does"] == "line artillery: soft_attack +0.1"
    infantry, armor = land["tracks"]
    assert (infantry["track"], infantry["sub_doctrine"]) == ("Infantry", "Mobile Infantry")
    assert infantry["sub_doctrines"][0] == ("Mobile Infantry (mobile_infantry): 50 army experience; "
                                            "held, mastery 130, rewards 1 of 2")
    # a condition the files cannot settle is shown in words and said to be unchecked
    assert infantry["sub_doctrines"][1].startswith("People's Militia (peoples_war): 50 army experience; "
                                                   "needs ")
    assert "communism" in infantry["sub_doctrines"][1]
    assert "not checked against you" in infantry["sub_doctrines"][1]
    assert armor["sub_doctrine"] == "empty"
    # air: no grand doctrine held, its grand doctrines with their effects
    assert air["grand_doctrine"] == "none taken"
    assert air["grand_doctrines"][0]["cost"] == "100 air experience"
    assert "ai_will_do" not in json.dumps(out) and "95" not in json.dumps(out)


def test_1318_a_folder_has_milestones_and_each_track_its_rewards_with_mastery(ctx):
    land = ask(ctx, "land")["folder"]
    mobile = land["grand_doctrines"][0]
    # the milestone's variable bookkeeping is no effect a tooltip shows
    assert mobile["milestones"] == {"Infantry": "Org Loss when Moving -0.15",
                                    "Armor": "army: breakthrough +0.15; tactic Blitz"}
    infantry = land["tracks"][0]
    sub = infantry["sub_doctrines"][0]
    assert sub["held"] is True and sub["mastery"] == 130 and sub["rewards_unlocked"] == "1 of 2"
    assert sub["does"].startswith("All Infantry: breakthrough +0.1; ")
    assert "secret_doctrine_flag" not in json.dumps(land)
    assert sub["rewards"] == [
        {"reward": 1, "name": "Modernized Cavalry", "mastery": 120.0,
         "does": "Mounted Infantry: breakthrough +0.2"},
        {"reward": 2, "name": "Infiltration", "mastery": 150.0, "does": "Planning Speed +0.1"}]
    one = ask(ctx, "mobile_infantry")["sub_doctrine"]
    assert one["rewards"] == sub["rewards"]


def test_1318_hidden_variants_and_other_countries_are_not_on_the_screen(ctx):
    armor = ask(ctx, None)["folders"][0]["tracks"][1]["sub_doctrines"]
    # La Resistance is on: the no-LaR variant's visible fails, and the screen lists one spearhead;
    # a doctrine only NOR may take is listed as not available
    assert armor == ["Armored Spearhead (armored_spearhead): 100 army experience",
                     "Nordic Armor (swedish_armor): 100 army experience; not available to you"]
    assert "error" in ask(ctx, "armored_spearhead_no_lar")
    assert "error" in ask(ctx, "NOR")
    assert ask(ctx, "SWE")["view"] == "doctrines"
