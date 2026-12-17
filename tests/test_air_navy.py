"""Air missions and task forces (#9): the two views and the naval steering orders."""

from __future__ import annotations

import json

import pytest

from hoi4_harness import air_navy, baked, hooks
from hoi4_harness.world_public import PublicWorld

SAVE = """HOI4txt
date="1940.5.1.12"
countries={
\tSOV={
\t\tunits={
\t\t\tfleet={
\t\t\t\tid={ id=1 type=61 }
\t\t\t\tname="Baltic Fleet"
\t\t\t\thome_base=6332
\t\t\t\ttask_force={
\t\t\t\t\tid={ id=10 type=51 }
\t\t\t\t\tname="Strike Group"
\t\t\t\t\tlast_combat_date="1.1.1.1"
\t\t\t\t\tlocation=900
\t\t\t\t\tlogical_country="SOV"
\t\t\t\t\tship={ id={ id=1 type=51 } definition=battleship organisation=50 strength=500 }
\t\t\t\t\tship={ id={ id=2 type=51 } definition=destroyer organisation=30 strength=30 }
\t\t\t\t\tship={ id={ id=3 type=51 } definition=destroyer organisation=40 strength=30 }
\t\t\t\t\tmission={
\t\t\t\t\t\tmission=1
\t\t\t\t\t\taccessible_regions={
\t\t\t\t\t\t\t9
\t\t\t\t\t\t}
\t\t\t\t\t}
\t\t\t\t\tnaval_headquarter={
\t\t\t\t\t\t{ id=77 type=4713 }
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
\tGER={
\t\tunits={
\t\t\tfleet={
\t\t\t\tname="Kriegsmarine"
\t\t\t\ttask_force={
\t\t\t\t\tname="Hochseeflotte"
\t\t\t\t\tlocation=901
\t\t\t\t\tlogical_country="GER"
\t\t\t\t\tship={ definition=heavy_cruiser organisation=40 strength=220 }
\t\t\t\t\tmission={ mission=2 }
\t\t\t\t\tnaval_headquarter={ { id=88 type=4713 } }
\t\t\t\t}
\t\t\t\ttask_force={
\t\t\t\t\tname="U-Boote"
\t\t\t\t\tlocation=902
\t\t\t\t\tlast_combat_date="1.1.1.1"
\t\t\t\t\tlogical_country="GER"
\t\t\t\t\tship={ definition=submarine organisation=40 strength=20 }
\t\t\t\t\tmission={ mission=3 }
\t\t\t\t}
\t\t\t\ttask_force={
\t\t\t\t\tname="Far Away"
\t\t\t\t\tlocation=950
\t\t\t\t\tlogical_country="GER"
\t\t\t\t\tship={ definition=battleship organisation=40 strength=500 }
\t\t\t\t\tmission={ mission=1 }
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
character_manager={
\tcharacter={
\t\ttoken="SOV_nikolai_kuznetsov"
\t\tnavy_leader={
\t\t\tid={ id=5 type=4713 }
\t\t\tname="SOV_nikolai_kuznetsov"
\t\t\tskill=3
\t\t\tnaval_headquarter={ id=77 type=4713 }
\t\t}
\t}
\tcharacter={
\t\tnavy_leader={
\t\t\tname="Erich Raeder"
\t\t\tnaval_headquarter={ id=88 type=4713 }
\t\t}
\t}
}
strategic_air={
\tair_base={
\t\tid={ id=40 type=65 }
\t\tstate=219
\t\tcapacity=200
\t}
\tSOV={
\t\tair_wing_pool={
\t\t\tdefinition=fighter
\t\t\tair_base={ id=40 type=65 }
\t\t\tair_wings={
\t\t\t\tcount=100
\t\t\t\texperience=12.5
\t\t\t\tmission={ type=1 active=yes executing_mission=air_superiority effectiveness=0.8 strategic_region=9 }
\t\t\t\tname="1st Fighter Regiment"
\t\t\t}
\t\t\tair_wings={
\t\t\t\tcount=50
\t\t\t\tmission={ type=0 active=no }
\t\t\t\tname="Reserve Regiment"
\t\t\t}
\t\t}
\t\tair_wing_pool={
\t\t\tdefinition=cas
\t\t\tair_base={ id=40 type=65 }
\t\t\tair_wings={
\t\t\t\tcount=80
\t\t\t\tmission={ type=2 active=no strategic_region=33 }
\t\t\t\tname="Shturmovik Regiment"
\t\t\t}
\t\t\tair_wings={
\t\t\t\tcount=40
\t\t\t\tmission={ type=16384 active=yes executing_mission=recon strategic_region=7 }
\t\t\t\tname="Recon Wing"
\t\t\t}
\t\t}
\t}
\tGER={
\t\tair_wing_pool={
\t\t\tdefinition=fighter
\t\t\tair_wings={
\t\t\t\tcount=300
\t\t\t\tmission={ type=1 active=yes executing_mission=air_superiority strategic_region=9 }
\t\t\t\tname="JG 1"
\t\t\t}
\t\t\tair_wings={
\t\t\t\tcount=777
\t\t\t\tmission={ type=1 active=yes executing_mission=air_superiority strategic_region=55 }
\t\t\t\tname="JG 2"
\t\t\t}
\t\t}
\t}
}
"""

#: province -> region: 900 and 901 in sea region 9, 902 in sea region 7, 950 in region 12.
PROVINCES = {900: 9, 901: 9, 902: 7, 950: 12}
NAMES = {9: "Gulf of Finland", 7: "Baltic Sea", 12: "North Sea", 33: "Karelia"}
SEA = {9, 7, 12}


@pytest.fixture
def ctx(monkeypatch):
    monkeypatch.setattr(air_navy, "region_map", lambda index: (PROVINCES, NAMES, SEA))
    air_navy._CACHE.clear()
    world = PublicWorld(relations={("war_relation", "GER", "SOV"): "1940.1.1"})
    context = hooks.ViewContext(None, "SOV", "GER", None, world)
    context._text = SAVE
    return context


def test_air_mission_mask_follows_the_defines_order():
    assert air_navy.air_mission(0) == "idle"
    assert air_navy.air_mission(1) == "air superiority"
    assert air_navy.air_mission(2) == "close air support"
    assert air_navy.air_mission(16384) == "recon"
    assert air_navy.air_mission(514) == "close air support + logistics strike"
    assert air_navy.naval_mission(8) == "reserve fleet"
    assert air_navy.naval_mission(4) == "convoy escort"


def test_air_view_groups_wings_by_region_with_the_air_colour(ctx):
    out = hooks.VIEWS["air_missions"].fn(ctx, None)
    text = json.dumps(out)
    gulf = next(r for r in out["regions"] if r.startswith("Gulf of Finland (9)"))
    assert "100 fighter air superiority" in gulf and "ENEMY's (red)" in gulf
    karelia = next(r for r in out["regions"] if r.startswith("Karelia (33)"))
    assert "80 CAS close air support (not flying)" in karelia and "not shown" in karelia
    assert out["idle_planes"] == {"fighter": 50}
    assert out["totals"] == {"wings": 4, "planes": 270}
    # the enemy's plane counts never reach the model, and a region it alone flies in is not listed
    assert "300" not in text and "777" not in text and "(55)" not in text and "JG" not in text


def test_air_view_drills_into_a_region_and_a_wing(ctx):
    out = hooks.VIEWS["air_missions"].fn(ctx, "9")
    assert out["region"] == "Gulf of Finland (9)" and "red" in out["air"]
    assert out["wings"] == ["1st Fighter Regiment: 100 fighter, air superiority, 80% efficiency, "
                            "base state 219, xp 12.5"]
    out = hooks.VIEWS["air_missions"].fn(ctx, "shturmovik")
    assert "not flying now" in out["wings"][0]
    assert "error" in hooks.VIEWS["air_missions"].fn(ctx, "99")


def test_task_forces_show_own_fleets_and_enemies_only_where_seen(ctx):
    out = hooks.VIEWS["task_forces"].fn(ctx, None)
    assert out["task_forces"] == [
        "Baltic Fleet / Strike Group: 2 destroyer, 1 battleship; patrol in Gulf of Finland (9); at "
        "Gulf of Finland (9); admiral Nikolai Kuznetsov; org 40"]
    spotted = out["enemy_spotted"]
    # the cruiser shares the Gulf with our ships; the U-boat is in the Baltic where our recon flies,
    # but submarines show only in combat; the battleship is in a region we do not watch
    # Track 9a fog: a force seen only by sharing the region is a "low" spot, so its ship count is a
    # range of the defines' width (at least 3 ships either way) and its composition is unknown
    assert [(x["tag"], x["region"], x["seen"]) for x in spotted] == [
        ("GER", "Gulf of Finland (9)", "in a sea region we search")]
    assert "ships, of them" in spotted[0]["ships"] and "cruiser" not in spotted[0]["ships"]
    text = json.dumps(out)
    assert "Raeder" not in text and "Far Away" not in text and "Hochseeflotte" not in text
    assert len(text) < air_navy.MAX_CHARS


def test_task_forces_drill_down(ctx):
    out = hooks.VIEWS["task_forces"].fn(ctx, "strike")
    assert "home base province 6332" in out["task_forces"][0]
    out = hooks.VIEWS["task_forces"].fn(ctx, "9")
    assert out["region"] == "Gulf of Finland (9) (sea)" and len(out["task_forces"]) == 1
    assert "low spotting" in out["enemy_spotted"][0]["ships"]
    assert "error" in hooks.VIEWS["task_forces"].fn(ctx, "nothing")


def _report(sides: str, shown: str, date: str = "1940.4.30.2", location: int = 902) -> str:
    """A naval_combat_result: ``sides`` is 'TAG:id:sprite[:sunk] ...' split by '|' into
    attacker | defender."""
    def side(spec):
        out = ""
        for item in spec.split():
            tag, sid, sprite, *sunk = item.split(":")
            out += (f"\t\tship={{\n\t\t\tunique_id={{ id={sid} type=51 }}\n\t\t\tcached_info={{\n"
                    f"\t\t\t\tsprite=\"{sprite}\"\n\t\t\t\ttag=\"{tag}\"\n"
                    + ("\t\t\t\tsunk_by=\"X\"\n" if sunk else "") + "\t\t\t}\n\t\t}\n")
        return out
    attacker, defender = sides.split("|")
    return (f"naval_combat_result={{\n\tlocation={location}\n\tdate=\"{date}\"\n"
            f"\tattacker={{\n{side(attacker)}\t}}\n\tdefender={{\n{side(defender)}\t}}\n"
            f"\tshown_to_countries={{\n" + "".join(f'\t\t"{t}"\n' for t in shown.split())
            + "\t}\n}\n")


#: The U-boat with a ship id (the id a battle report's unique_id names).
U_BOAT = 'ship={ id={ id=501 type=51 } definition=submarine organisation=40 strength=20 }'


def _with_report(report: str) -> str:
    """The save with the U-boat's id, its last_combat_date in the battle, and ``report``."""
    return (SAVE.replace("ship={ definition=submarine organisation=40 strength=20 }", U_BOAT)
            .replace('name="U-Boote"\n\t\t\t\t\tlocation=902\n\t\t\t\t\tlast_combat_date="1.1.1.1"',
                     'name="U-Boote"\n\t\t\t\t\tlocation=902\n\t\t\t\t\tlast_combat_date="1940.4.30.2"')
            + report)


def test_a_submarine_in_combat_is_seen(ctx):
    # the report lists our destroyer against the U-boat: the report's ships are what we see
    ctx._text = _with_report(_report("SOV:2:destroyer|GER:501:submarine", "SOV"))
    air_navy._CACHE.clear()
    spotted = hooks.VIEWS["task_forces"].fn(ctx, None)["enemy_spotted"]
    assert {"tag": "GER", "region": "Baltic Sea (7)", "ships": "1 submarine",
            "seen": "in battle 1940.4.30.2"} in spotted


@pytest.mark.parametrize("report", [
    # a battle between others, shown only to them: the U-boat fought, but not us
    _report("ENG:7:destroyer|GER:501:submarine", "ENG"),
    # our battle, but too old (more than COMBAT_SEEN_HOURS before the save's 1940.5.1.12)
    _report("SOV:2:destroyer|GER:501:submarine", "SOV", date="1940.4.20.2"),
    # a report shown to us that does not list this U-boat
    _report("SOV:2:destroyer|GER:999:submarine", "SOV"),
], ids=["others-battle", "too-old", "not-listed"])
def test_a_battle_we_did_not_see_does_not_show_the_enemy(ctx, report):
    """Fog leak (review of Track 9a): an enemy force that fought ANYONE near a ship of ours used
    to show exactly. Only a report that reached us counts, and only the ships it lists."""
    ctx._text = _with_report(report)
    air_navy._CACHE.clear()
    spotted = hooks.VIEWS["task_forces"].fn(ctx, None)["enemy_spotted"]
    assert all(s["region"] != "Baltic Sea (7)" for s in spotted)
    assert "submarine" not in json.dumps(spotted)


def test_a_partner_in_the_battle_shares_the_report(ctx):
    ctx._text = _with_report(_report("ENG:7:destroyer|GER:501:submarine", "ENG"))
    ctx.world = PublicWorld(relations={("war_relation", "GER", "SOV"): "1940.1.1"},
                            factions=[("Allies", "democratic", ["ENG", "SOV"])])
    air_navy._CACHE.clear()
    spotted = hooks.VIEWS["task_forces"].fn(ctx, None)["enemy_spotted"]
    assert {"tag": "GER", "region": "Baltic Sea (7)", "ships": "1 submarine",
            "seen": "in battle 1940.4.30.2"} in spotted


def _order(name, **args):
    return baked._order(None, "SOV", {"name": name, "arguments": args})


def test_naval_orders_compile_to_flags(monkeypatch):
    monkeypatch.setattr(air_navy, "region_map", lambda index: (PROVINCES, NAMES, SEA))
    lines, cost = _order("naval_mission_priority", mission="convoy_escort", level="more")
    assert cost == 0.0
    # Track 9a: the flags switch static blocks (the same for every country), with a marker line
    assert lines == ["clr_country_flag = llmb_navy_mission_convoy_escort_more "
                     "clr_country_flag = llmb_navy_mission_convoy_escort_less "
                     "set_country_flag = llmb_navy_mission_convoy_escort_more "
                     'log = "LLMB|v5|an|order|tag=[THIS.GetTag]|name=naval_mission_priority'
                     '|id=convoy_escort|level=more"']
    lines, _ = _order("naval_mission_priority", mission="patrol", level="clear")
    assert "set_country_flag" not in lines[0]
    lines, _ = _order("naval_invasion_priority", level="much_more")
    assert "set_country_flag = llmb_navy_invfocus_all_much_more " in lines[0]
    lines, _ = _order("naval_invasion_priority", level="less", region="9")
    assert "set_country_flag = llmb_navy_invregion_9_less " in lines[0]
    lines, _ = _order("invasion_sea_control", level="more")
    assert "set_country_flag = llmb_navy_invsea_all_more " in lines[0]


@pytest.mark.parametrize("name,args,why", [
    ("naval_mission_priority", {"mission": "shore_bombardment", "level": "more"}, "mission is one of"),
    ("naval_mission_priority", {"mission": "patrol", "level": "lots"}, "level is one of"),
    ("naval_invasion_priority", {"level": "less"}, "no documented way"),
    ("naval_invasion_priority", {"level": "more", "region": "33"}, "not a sea region"),
    ("naval_invasion_priority", {"level": "more", "region": "Baltic"}, "not a strategic region id"),
    ("invasion_sea_control", {"level": "less"}, "level is one of"),
    ("air_mission", {"mission": "cas", "region": "9"}, "is a sea region"),
    ("air_mission", {"mission": "naval_strike", "region": "33"}, "is land"),
    ("air_mission", {"mission": "paradrop", "region": "33"}, "land operation"),
    ("air_mission", {"mission": "dogfight", "region": "33"}, "mission is one of"),
])
def test_orders_refuse_what_the_game_does_not_offer(monkeypatch, name, args, why):
    monkeypatch.setattr(air_navy, "region_map", lambda index: (PROVINCES, NAMES, SEA))
    with pytest.raises(baked.PlanError, match=why):
        _order(name, **args)


def test_the_plan_writes_one_strategy_block_per_order_used(monkeypatch, tmp_path):
    monkeypatch.setattr(air_navy, "region_map", lambda index: (PROVINCES, NAMES, SEA))
    plan = {"rules": [
        {"id": "opening", "do": [
            {"name": "naval_mission_priority", "arguments": {"mission": "convoy_escort", "level": "more"}},
            {"name": "naval_blockade", "arguments": {"target": "GER", "region": "9", "level": "more"}}]},
        {"id": "war", "when": {"at_war": True}, "do": [
            {"name": "naval_blockade", "arguments": {"target": "GER", "region": "7", "level": "clear"}},
            {"name": "naval_blockade", "arguments": {"target": "GER", "region": "33", "level": "more"}},
            {"name": "naval_mission_priority", "arguments": {"mission": "bogus", "level": "more"}}]}]}
    compiled = baked.compile_plan(plan, "SOV", None)
    path = "common/ai_strategy/llmb_SOV_air_navy.txt"
    text = compiled.files[path]
    # only the blockade is per plan; region 33 is land, region 7 is cleared
    assert text.count("ai_strategy = {") == 1
    assert ("llmb_SOV_navy_blockade_GER_9 = {\n"
            "\tenable = { tag = SOV has_country_flag = llmb_SOV_navy_blockade_GER_9 }\n"
            "\tabort_when_not_enabled = yes\n"
            "\tai_strategy = { type = naval_blockade target_country = GER id = 9 value = 100 }\n"
            "}") in text
    assert text.count("{") == text.count("}")
    assert any("bogus" in r for r in compiled.refused)
    (tmp_path / path).parent.mkdir(parents=True)
    (tmp_path / path).write_text(text)
    assert hooks.owned_files(tmp_path, "SOV") == [tmp_path / path]


def test_a_plan_without_naval_orders_writes_no_file():
    assert air_navy.strategy_file(None, "SOV", {"rules": [{"id": "a", "do": []}]}, []) == {}


def test_executing_mission_uses_the_defines_name(ctx):
    # 1937 saves: executing_mission=cas / naval_bomber, the define's name, not the bit's label
    ctx._text = (SAVE.replace("type=2 active=no strategic_region=33",
                              "type=2 active=yes executing_mission=cas strategic_region=33")
                 .replace("type=16384 active=yes executing_mission=recon strategic_region=7",
                          "type=16 active=yes executing_mission=naval_bomber strategic_region=7"))
    ctx._text = ctx._text.replace("ship={ definition=submarine organisation=40 strength=20 }", U_BOAT)
    ctx._text += _report("SOV:2:destroyer|GER:501:submarine", "SOV")
    air_navy._CACHE.clear()
    out = hooks.VIEWS["air_missions"].fn(ctx, None)
    karelia = next(r for r in out["regions"] if r.startswith("Karelia (33)"))
    assert "80 CAS close air support" in karelia and "cas" not in karelia
    # an active mission without fighters still gets the air map's colour, as in the game
    assert "no fighters either side" in karelia
    # the U-boat in a battle report we got is seen
    spotted = hooks.VIEWS["task_forces"].fn(ctx, None)["enemy_spotted"]
    assert {"tag": "GER", "region": "Baltic Sea (7)", "ships": "1 submarine",
            "seen": "in battle 1940.4.30.2"} in spotted


@pytest.mark.parametrize("view", ["air_missions", "task_forces"])
def test_a_non_ascii_digit_is_a_name_not_a_region(ctx, view):
    out = hooks.VIEWS[view].fn(ctx, "\u00b2")
    assert "error" in out


def test_a_bad_region_does_not_cost_the_other_strategy_blocks(monkeypatch):
    monkeypatch.setattr(air_navy, "region_map", lambda index: (PROVINCES, NAMES, SEA))
    plan = {"rules": [{"id": "a", "do": [
        {"name": "naval_blockade", "arguments": {"target": "GER", "level": "more", "region": "\u00b2"}},
        {"name": "naval_blockade", "arguments": {"target": "GER", "level": "more", "region": "7"}}]}]}
    with pytest.raises(baked.PlanError, match="not a strategic region id"):
        _order("naval_invasion_priority", level="more", region="\u00b2")
    files = air_navy.strategy_file(None, "SOV", plan, [])
    assert "llmb_SOV_navy_blockade_GER_7" in files["common/ai_strategy/llmb_SOV_air_navy.txt"]
