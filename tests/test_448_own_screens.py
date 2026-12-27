"""Parity wave 4c (#448): your own screens as read-only plugin views. The army panel (armies), recruit
and deploy (training), the officer corps (officers) and the research tree with your bonuses (tech).

The save is the SWE 1937 fixture (tests/fixtures/swe_1937_04_23.hoi4) with blocks in the layout a
1.20 save writes them in (read on 1.20 saves of 1942-09 and 1947-07, 12-25) spliced in: theatres,
a deployment conveyor, the character list, two railway guns and research bonuses. The playset is
synthetic: a technology tree, leader trait costs and localisation."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hoi4_harness import hooks
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.identifiers import IdentifierIndex, Playset

FIXTURE = Path(__file__).parent / "fixtures" / "swe_1937_04_23.hoi4"

THEATRES = """\t\ttheatres={
\t\t\ttheatre={
\t\t\t\tfront={
\t\t\t\t\tid={ id=77 type=66 }
\t\t\t\t\tdirty=no
\t\t\t\t\tprovinces={
\t\t\t\t\t\t100 101 102
\t\t\t\t\t}
\t\t\t\t\tenemies={
\t\t\t\t\t\t"GER"
\t\t\t\t\t}
\t\t\t\t}
\t\t\t\tfield_marshal_group={
\t\t\t\t\torders_group={ id=11 type=53 }
\t\t\t\t\torders_group={ id=13 type=53 }
\t\t\t\t\tid={ id=10 type=53 }
\t\t\t\t\tname="Army Group North"
\t\t\t\t\torder_instance={
\t\t\t\t\t\ttype=1
\t\t\t\t\t\tpath={ 300 301 302 303 }
\t\t\t\t\t\tinstance_id=9
\t\t\t\t\t\tscheduled_member={ id=604 type=51 }
\t\t\t\t\t\torder_children=19
\t\t\t\t\t}
\t\t\t\t\torder_instance={
\t\t\t\t\t\ttype=2
\t\t\t\t\t\tpath={ 303 }
\t\t\t\t\t\tinstance_id=19
\t\t\t\t\t\tvirtual_creator=18
\t\t\t\t\t\toperation="o_fall_braun"
\t\t\t\t\t\tscheduled_member={ id=604 type=51 }
\t\t\t\t\t}
\t\t\t\t\tleader={ id=900 type=4713 }
\t\t\t\t\texecution_type=0
\t\t\t\t\tfield_marshal_group=yes
\t\t\t\t}
\t\t\t\torders_group={
\t\t\t\t\tid={ id=11 type=53 }
\t\t\t\t\tname="1st Army"
\t\t\t\t\torder_instance={
\t\t\t\t\t\ttype=2
\t\t\t\t\t\tpath={ 100 101 102 }
\t\t\t\t\t\troot_front={ id=77 type=66 }
\t\t\t\t\t\tpostfix="o_strat_offensive_default"
\t\t\t\t\t\tinstance_id=5
\t\t\t\t\t\tscheduled_member={ id=604 type=51 }
\t\t\t\t\t\tscheduled_member={ id=605 type=51 }
\t\t\t\t\t}
\t\t\t\t\tfallback={
\t\t\t\t\t\ttype=2
\t\t\t\t\t\tpath={ 200 201 }
\t\t\t\t\t\tinstance_id=6
\t\t\t\t\t\tfallback=yes
\t\t\t\t\t}
\t\t\t\t\tvirtual_fallback={
\t\t\t\t\t\ttype=2
\t\t\t\t\t\tpath={ 200 201 }
\t\t\t\t\t\tinstance_id=7
\t\t\t\t\t\tvirtual_order=yes
\t\t\t\t\t}
\t\t\t\t\tleader={ id=901 type=4713 }
\t\t\t\t\tmember={
\t\t\t\t\t\tunit={ id=604 type=51 }
\t\t\t\t\t}
\t\t\t\t\tmember={
\t\t\t\t\t\tunit={ id=605 type=51 }
\t\t\t\t\t}
\t\t\t\t\tmember={
\t\t\t\t\t\trequest={ id=1 type=51 }
\t\t\t\t\t}
\t\t\t\t\texecution_type=2
\t\t\t\t}
\t\t\t\torders_group={
\t\t\t\t\tid={ id=12 type=53 }
\t\t\t\t\tname="Home Guard"
\t\t\t\t\torder_instance={
\t\t\t\t\t\ttype=5
\t\t\t\t\t\tstates={ 138 139 }
\t\t\t\t\t\tinstance_id=8
\t\t\t\t\t\tscheduled_member={ id=606 type=51 }
\t\t\t\t\t}
\t\t\t\t\tmember={
\t\t\t\t\t\tunit={ id=606 type=51 }
\t\t\t\t\t}
\t\t\t\t\texecution_type=1
\t\t\t\t}
\t\t\t\torders_group={
\t\t\t\t\tid={ id=13 type=53 }
\t\t\t\t\tname="2nd Army"
\t\t\t\t\texecution_type=1
\t\t\t\t}
\t\t\t\ttheater_group={
\t\t\t\t\tid={ id=41 type=68 }
\t\t\t\t\tpriority=1
\t\t\t\t\tname="Swedish Theater 1"
\t\t\t\t\torders_group={ id=10 type=53 }
\t\t\t\t\torders_group={ id=11 type=53 }
\t\t\t\t\torders_group={ id=12 type=53 }
\t\t\t\t}
\t\t\t}
\t\t}
"""


def status(ident: int, leader: str = "yes") -> str:
    return (f"\t\t\tcharacter_status={{\n\t\t\t\tcharacter={{ id={ident} type=73 }}\n"
            f"\t\t\t\tcountry_leader=no\n\t\t\t\tadvisor=no\n\t\t\t\tunit_leader={leader}\n"
            f"\t\t\t\tscientist=no\n\t\t\t}}\n")


CHARACTERS = ("\t\tcharacters={\n" + status(500) + status(501) + status(502) + status(503)
              + status(504, leader="no") + "\t\t}\n")

CONVEYOR = """\t\t\tmilitary_deployment_conveyor={
\t\t\t\tid={ id=514 type=64 }
\t\t\t\tdivision_template_id={ id=21 type=52 }
\t\t\t\tname="Infanteridivision"
\t\t\t\tamount=3
\t\t\t\tlocation=375
\t\t\t\tpriority=2
\t\t\t\trole=infantry
\t\t\t\tclosed=no
\t\t\t\tmilitary_deployment_line={
\t\t\t\t\tid={ id=8346 type=63 }
\t\t\t\t\tamount=1
\t\t\t\t\tmilitary_deployment={
\t\t\t\t\t\ttraining=0.25
\t\t\t\t\t\tmax_training=0.2
\t\t\t\t\t\tarmy_manpower_value={
\t\t\t\t\t\t\tvalue={ tag="SWE" value=6000 }
\t\t\t\t\t\t}
\t\t\t\t\t\tarmy_manpower_need={
\t\t\t\t\t\t\tvalue={ tag="SWE" value=10000 }
\t\t\t\t\t\t}
\t\t\t\t\t\tequipment={
\t\t\t\t\t\t\tequipment={
\t\t\t\t\t\t\t\tid={ id=1326 type=70 }
\t\t\t\t\t\t\t\tamount=75
\t\t\t\t\t\t\t}
\t\t\t\t\t\t\tallow_zero_entries=no
\t\t\t\t\t\t}
\t\t\t\t\t\tmax_manpower=10000
\t\t\t\t\t}
\t\t\t\t}
\t\t\t\tmilitary_deployment_line={
\t\t\t\t\tid={ id=8347 type=63 }
\t\t\t\t\tamount=1
\t\t\t\t\tmilitary_deployment={
\t\t\t\t\t\ttraining=0.5
\t\t\t\t\t\tarmy_manpower_value={
\t\t\t\t\t\t\tvalue={ tag="SWE" value=10000 }
\t\t\t\t\t\t}
\t\t\t\t\t\tarmy_manpower_need={
\t\t\t\t\t\t\tvalue={ tag="SWE" value=10000 }
\t\t\t\t\t\t}
\t\t\t\t\t\tequipment={
\t\t\t\t\t\t\tequipment={
\t\t\t\t\t\t\t\tid={ id=1326 type=70 }
\t\t\t\t\t\t\t\tamount=200
\t\t\t\t\t\t\t}
\t\t\t\t\t\t\tallow_zero_entries=no
\t\t\t\t\t\t}
\t\t\t\t\t\tmax_manpower=10000
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
"""

GUNS = """\t\t\trailway_gun={
\t\t\t\tname="Bofors Kanon 1"
\t\t\t\tlocation=100
\t\t\t\tstrength=1800
\t\t\t\tmanpower=300
\t\t\t\tarmy={ id=11 type=53 }
\t\t\t\tid={ id=950 type=51 }
\t\t\t\tdefinition=railway_gun
\t\t\t}
\t\t\trailway_gun={
\t\t\t\tname="Bofors Kanon 2"
\t\t\t\tlocation=375
\t\t\t\tstrength=2000
\t\t\t\tmanpower=300
\t\t\t\tid={ id=951 type=51 }
\t\t\t\tdefinition=railway_gun
\t\t\t}
"""

BONUSES = """\t\t\tlimited_use_bonus={
\t\t\t\tbonus=0.5
\t\t\t\tuses=2
\t\t\t\tid=1
\t\t\t\tname="SWE_arms_programme"
\t\t\t\tcategory=infantry_weapons
\t\t\t\tahead_reduction=1
\t\t\t}
\t\t\tlimited_use_bonus={
\t\t\t\tbonus=1
\t\t\t\tid=2
\t\t\t\tname="SWE_industry_drive"
\t\t\t\tcategory=industry
\t\t\t\tcategory=electronics
\t\t\t}
\t\t\tlimited_use_bonus={
\t\t\t\tbonus=0.3
\t\t\t\tclaim=1
\t\t\t\tid=4
\t\t\t\tname="SWE_rifle_trials"
\t\t\t\tcategory=infantry_weapons
\t\t\t}
\t\t\tlimited_use_bonus={
\t\t\t\tbonus=0.25
\t\t\t\tid=3
\t\t\t\tname="SWE_rifle_trials"
\t\t\t\ttechnology=improved_infantry_weapons
\t\t\t}
"""


def leader(ident: int, token: str, rank: str, leader_id: int, skill: int, traits: str,
           progress: str = "", extra: str = "") -> str:
    body = (f"\t\tcharacter={{\n\t\t\tid={{ id={ident} type=73 }}\n\t\t\ttoken=\"{token}\"\n"
            f"\t\t\tname=\"{token}\"\n\t\t\tcountry=\"SWE\"\n\t\t\tgender=male\n"
            f"\t\t\t{rank}={{\n\t\t\t\tid={{ id={leader_id} type=4713 }}\n\t\t\t\tname=\"{token}\"\n"
            f"\t\t\t\tfemale=no\n\t\t\t\tskill={skill}\n\t\t\t\ttraits={{ {traits} }}\n")
    if progress:
        body += "\t\t\t\tin_progress={\n" + progress + "\t\t\t\t}\n"
    body += (f"\t\t\t\tattack_skill={skill}\n\t\t\t\tdefense_skill=2\n\t\t\t\tplanning_skill=3\n"
             f"\t\t\t\tlogistics_skill=1\n{extra}\t\t\t\tpreferred_tactic=0\n\t\t\t}}\n\t\t}}\n")
    return body


CHARACTER_MANAGER = ("character_manager={\n\tcharacters={\n"
                     + leader(500, "SWE_olof_thornell", "field_marshal", 900, 4, "organizer",
                              "\t\t\t\t\tskilled_staffer=0\n\t\t\t\t\torganizer=650\n"
                              "\t\t\t\t\ttrickster=40\n\t\t\t\t\tlogistics_wizard=900\n"
                              "\t\t\t\t\tinfantry_leader=60\n\t\t\t\t\tcommando=5\n",
                              "\t\t\t\texperience=12.5\n")
                     + leader(501, "SWE_archibald_douglas", "corps_commander", 901, 3, "infantry_officer",
                              "\t\t\t\t\tinfantry_leader=300\n")
                     + leader(502, "SWE_ivar_holmquist", "corps_commander", 902, 2, "")
                     + leader(503, "SWE_fabian_tamm", "navy_leader", 903, 3, "")
                     + leader(504, "SWE_per_albin_hansson", "corps_commander", 904, 1, "")
                     + "\t}\n}\n")

FILES = {
    "common/technologies/infantry.txt": """@1918 = 1918
technologies = {
\tinfantry_weapons = {
\t\tstart_year = @1918
\t\tresearch_cost = 1
\t\tfolder = { name = infantry_folder position = { x = 0 y = 0 } }
\t\tpath = { leads_to_tech = infantry_weapons1 research_cost_coeff = 1 }
\t\tcategories = { infantry_weapons }
\t}
\tinfantry_weapons1 = {
\t\tstart_year = 1936
\t\tresearch_cost = 1.5
\t\tfolder = { name = infantry_folder position = { x = 0 y = 2 } }
\t\tpath = { leads_to_tech = infantry_weapons2 research_cost_coeff = 1 }
\t\tcategories = { infantry_weapons }
\t}
\tinfantry_weapons2 = {
\t\tstart_year = 1939
\t\tresearch_cost = 1.5
\t\tfolder = { name = infantry_folder position = { x = 0 y = 4 } }
\t\tpath = { leads_to_tech = improved_infantry_weapons research_cost_coeff = 1 }
\t\tcategories = { infantry_weapons }
\t}
\timproved_infantry_weapons = {
\t\tstart_year = 1940
\t\tresearch_cost = 2
\t\tfolder = { name = infantry_folder position = { x = 0 y = 6 } }
\t\tcategories = { infantry_weapons }
\t}
\ttech_engineers = {
\t\tstart_year = 1936
\t\tresearch_cost = 1
\t\tfolder = { name = support_folder position = { x = 0 y = 0 } }
\t\txor = { tech_mountaineers }
\t\tcategories = { support_tech }
\t}
\ttech_mountaineers = {
\t\tstart_year = 1936
\t\tresearch_cost = 1
\t\tfolder = { name = support_folder position = { x = 2 y = 0 } }
\t\tfolder = { name = infantry_folder position = { x = 4 y = 0 } }
\t\txor = { tech_engineers } # the alternative
\t\tcategories = { support_tech }
\t}
}
""",
    "common/unit_leader/00_traits.txt": """leader_traits = {
\torganizer = {
\t\ttype = land
\t\tcost = 1000
\t}
\tlogistics_wizard = {
\t\ttype = land
\t\tcost = 1000
\t}
\tinfantry_leader = {
\t\ttype = land
\t\tcost = 600
\t}
}
""",
    "localisation/english/test_l_english.yml": """l_english:
 SWE_olof_thornell:0 "Olof Thörnell"
 SWE_archibald_douglas:0 "Archibald Douglas"
 SWE_ivar_holmquist:0 "Ivar Holmquist"
 SWE_fabian_tamm:0 "Fabian Tamm"
 organizer:0 "Organizer"
 logistics_wizard:0 "Logistics Wizard"
 infantry_leader:0 "Infantry Leader"
 SWE_arms_programme:0 "Arms Programme"
 SWE_industry_drive:0 "Industry Drive"
 SWE_rifle_trials:0 "Rifle Trials"
""",
}


def save_text() -> str:
    text = FIXTURE.read_text(encoding="utf-8")
    for old, new in (
        ("\t\tcommand_power=38.24\n", THEATRES + CHARACTERS + "\t\tcommand_power=38.24\n"),
        ("\t\tdeployment={\n\t\t\tinitial_carrier",
         "\t\tdeployment={\n" + CONVEYOR + "\t\t\tinitial_carrier"),
        ("\t\tunits={\n\t\t\tdivision={", "\t\tunits={\n" + GUNS + "\t\t\tdivision={"),
        ("\t\t\tnext_bonus_id=1\n", BONUSES + "\t\t\tnext_bonus_id=5\n"),
        ("\t\t\t\t\tresearch_points=17.6605\n",
         "\t\t\t\t\tresearch_points=17.6605\n\t\t\t\t\tbonus=0.3\n"
         "\t\t\t\t\tlimited_use_bonus={\n\t\t\t\t\t\t4 \n\t\t\t\t\t}\n"),
    ):
        assert text.count(old) == 1, old
        text = text.replace(old, new, 1)
    return text.rstrip("\n") + "\n" + CHARACTER_MANAGER


@pytest.fixture
def index(tmp_path):
    for rel, body in FILES.items():
        path = tmp_path / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    return IdentifierIndex(playset=Playset.from_paths(tmp_path / "game"))


@pytest.fixture
def ctx(tmp_path, index):
    path = tmp_path / "SWE_1937_04_23.hoi4"
    path.write_text(save_text(), encoding="utf-8")
    return hooks.ViewContext(index, "SWE", "SWE", path, None)


def ask(ctx, name: str, ident: str | None = None) -> dict:
    hooks.load()
    out = hooks.VIEWS[name].fn(ctx, ident)
    json.dumps(out)                    # what the model is sent
    return out


# --- (1) armies ---------------------------------------------------------------------------------


def test_448_armies_with_commander_divisions_army_group_and_orders(ctx):
    out = ask(ctx, "armies")
    assert out["theaters"] == [{"theater": "Swedish Theater 1",
                                "holds": ["Army Group North", "1st Army", "Home Guard"]}]
    group = out["army_groups"][0]
    assert group["name"] == "Army Group North" and group["armies"] == ["1st Army", "2nd Army"]
    assert group["commander"] == {"name": "Olof Thörnell", "rank": "field marshal", "skill": 4}
    assert group["executes"] == "careful"
    # type=1 is the arrow; the type=2 order its order_children names is the arrow's end
    assert group["plans"] == [{"order": "offensive", "divisions_assigned": 1, "provinces": 4,
                               "from_to": [300, 303], "target_line": [303]}]
    first, guard, second = out["armies"]
    assert second["orders"] == "no plan of its own: it carries out its army group's plans"
    assert first["name"] == "1st Army" and first["army_group"] == "Army Group North"
    assert first["commander"] == {"name": "Archibald Douglas", "rank": "general", "skill": 3}
    assert first["divisions"] == 2           # the reinforcement request is not a division
    assert first["executes"] == "rush"
    front, fallback = first["orders"]        # the virtual fallback is the game's bookkeeping
    # the AI's postfix o_strat_offensive_* on a front line does not make it an offensive
    assert front == {"order": "front", "divisions_assigned": 2, "provinces": 3, "from_to": [100, 102],
                     "against": ["GER"]}
    assert fallback["order"] == "fallback" and fallback["from_to"] == [200, 201]
    assert first["railway_guns"] == ["Bofors Kanon 1"]
    assert guard["commander"] is None and guard["army_group"] is None
    assert guard["orders"] == [{"order": "garrison", "divisions_assigned": 1, "states": [138, 139]}]
    assert guard["executes"] == "balanced"
    assert out["railway_guns_unassigned"] == ["Bofors Kanon 2"]
    assert out["divisions_in_armies"] == 3
    one = ask(ctx, "armies", "home guard")
    assert one["army"]["name"] == "Home Guard"


# --- (2) training -------------------------------------------------------------------------------


def manpower_by_parsing(text: str, tag: str) -> int:
    """Independent of training_view: parse the whole states block and sum the owner's pools."""
    start = text.index("\nstates={") + 1
    end = sg.matching_brace(text, start + len("states="))
    states = sg.parse_clausewitz(text[start + len("states={"):end - 1])
    return round(sum(float(s["manpower_pool"]["available"]) for s in states.values()
                     if isinstance(s, dict) and s.get("owner") == tag and "manpower_pool" in s))


def test_448_training_lines_with_progress_manpower_equipment_and_totals(ctx):
    out = ask(ctx, "training")
    row = out["queue"][0]
    assert {k: row[k] for k in ("template", "role", "priority", "location_province", "queued", "closed")} == {
        "template": "Infanteridivision", "role": "infantry", "priority": 2, "location_province": 375,
        "queued": 3, "closed": False}
    assert row["in_training"] == [
        {"divisions": 1, "training_percent": 25, "manpower": 6000, "manpower_needed": 10000,
         "equipment": {"infantry_equipment_1": 75}},
        {"divisions": 1, "training_percent": 50, "manpower": 10000, "manpower_needed": 10000,
         "equipment": {"infantry_equipment_1": 200}}]
    assert out["divisions_in_training"] == 2
    assert out["manpower_in_training"] == 16000 and out["manpower_needed_in_training"] == 20000
    expected = manpower_by_parsing(Path(ctx.save_path).read_text(encoding="utf-8"), "SWE")
    assert expected > 0 and out["manpower_available"] == expected


# --- (3) officers -------------------------------------------------------------------------------


def test_448_officers_with_trait_xp_against_cost_commands_unassigned_and_command_power(ctx):
    out = ask(ctx, "officers")
    assert out["command_power"] == 38.2
    assert out["by_rank"] == {"field marshal": 1, "general": 2, "admiral": 1}
    fm, douglas, holmquist, tamm = out["commanders"]
    assert fm["name"] == "Olof Thörnell" and fm["rank"] == "field marshal" and fm["skill"] == 4
    assert {fm[k] for k in ("attack", "defense", "planning", "logistics")} == {4, 2, 3, 1}
    assert fm["traits"] == ["Organizer"] and fm["experience"] == 12.5
    assert fm["traits_in_progress"] == [
        {"trait": "Logistics Wizard", "id": "logistics_wizard", "xp": 900.0, "of": 1000.0, "percent": 90},
        {"trait": "Organizer", "id": "organizer", "xp": 650.0, "of": 1000.0, "percent": 65},
        {"trait": "Infantry Leader", "id": "infantry_leader", "xp": 60.0, "of": 600.0, "percent": 10},
        {"trait": "trickster", "id": "trickster", "xp": 40.0},
        {"trait": "commando", "id": "commando", "xp": 5.0}]          # every trait, not the first 3
    assert fm["commands"] == ["Army Group North (army group)"]
    assert douglas["commands"] == ["1st Army (army)"]
    assert douglas["traits_in_progress"] == [
        {"trait": "Infantry Leader", "id": "infantry_leader", "xp": 300.0, "of": 600.0, "percent": 50}]
    assert holmquist["commands"] == [] and tamm["rank"] == "admiral"
    assert out["unassigned"] == ["Ivar Holmquist"]     # admirals are on the navy screen
    names = [o["name"] for o in out["commanders"]]
    assert not any("hansson" in n.lower() for n in names)   # not a unit leader of SWE


# --- (4) tech -----------------------------------------------------------------------------------


def test_448_tech_bonuses_and_researched_per_folder(ctx):
    out = ask(ctx, "tech")
    assert out["research_bonuses"] == [
        {"from": "Arms Programme", "percent": 50, "uses": 2, "categories": ["infantry_weapons"],
         "years_ahead_reduction": 1.0},
        {"from": "Industry Drive", "percent": 100, "uses": 1, "categories": ["industry", "electronics"]},
        {"from": "Rifle Trials", "percent": 30, "uses": 1, "applied_to": "infantry_weapons2",
         "categories": ["infantry_weapons"]},
        {"from": "Rifle Trials", "percent": 25, "uses": 1, "technologies": ["improved_infantry_weapons"]}]
    assert out["researching"] == ["infantry_weapons2"]
    assert out["researched_by_folder"] == {"infantry_folder": "2 of 5", "support_folder": "1 of 2"}
    assert ask(ctx, "tech", "SWE")["research_bonuses"] == out["research_bonuses"]   # your own tag


def test_448_tech_one_technology_and_one_folder(ctx):
    two = ask(ctx, "tech", "infantry_weapons2")
    assert {k: two[k] for k in ("year", "cost", "folder", "prerequisites", "leads_to", "state",
                                "years_ahead")} == {
        "year": 1939, "cost": 1.5, "folder": "infantry_folder", "prerequisites": ["infantry_weapons1"],
        "leads_to": ["improved_infantry_weapons"], "state": "researching", "years_ahead": 1.69}
    assert [(b["from"], b["percent"]) for b in two["bonuses_that_apply"]] == [
        ("Arms Programme", 50), ("Rifle Trials", 30)]        # its own claim applies to it
    improved = ask(ctx, "tech", "improved_infantry_weapons")
    assert improved["state"].startswith("locked") and improved["years_ahead"] == 2.69
    assert [(b["from"], b["percent"]) for b in improved["bonuses_that_apply"]] == [
        ("Arms Programme", 50), ("Rifle Trials", 25)]        # not the one taken by infantry_weapons2
    assert ask(ctx, "tech", "infantry_weapons")["year"] == 1918          # @1918 resolved
    mountain = ask(ctx, "tech", "tech_mountaineers")
    assert mountain["excludes"] == ["tech_engineers"] and mountain["state"].startswith("excluded")
    assert mountain["folder"] == "support_folder" and mountain["also_in_folders"] == ["infantry_folder"]
    folder = ask(ctx, "tech", "infantry_folder")
    assert folder["technologies"] == [
        {"technology": "infantry_weapons", "year": 1918, "state": "researched"},
        {"technology": "infantry_weapons1", "year": 1936, "state": "researched"},
        {"technology": "tech_mountaineers", "year": 1936, "state": "excluded by an alternative you took"},
        {"technology": "infantry_weapons2", "year": 1939, "state": "researching"},
        {"technology": "improved_infantry_weapons", "year": 1940,
         "state": "locked: research a prerequisite first"}]


# --- (5) another country ------------------------------------------------------------------------


def test_448_each_view_refuses_another_country_and_says_why(ctx):
    for name in ("armies", "training", "officers", "tech"):
        out = ask(ctx, name, "GER")
        assert set(out) == {"error"}, name
        assert "another country" in out["error"] and "screen" in out["error"], name
    assert ask(ctx, "armies", "SWE")["armies"]                   # your own tag is your screen
    for name in ("training", "officers"):
        assert "not a country" in ask(ctx, name, "Infantry")["error"], name
    assert "error" in ask(ctx, "armies", "9th Army") and "no army" in ask(ctx, "armies", "9th Army")["error"]


# --- (6) pages and registration ----------------------------------------------------------------


def test_448_views_are_plugins_and_the_world_tree_has_their_pages(ctx):
    mods = ("armies_view", "training_view", "officer_view", "tech_view")
    assert set(mods) <= set(hooks.PLUGINS)
    hooks.load()
    assert {"armies", "training", "officers", "tech"} <= set(hooks.VIEWS)
    from hoi4_harness import world_file as WF

    assert set(mods) <= set(WF.PAGE_MODULES)
    WF.load_pages()
    pages = {"you/armies.md": "1st Army", "you/training.md": "Infanteridivision",
             "you/officers.md": "Olof Thörnell", "you/tech.md": "Arms Programme"}
    assert set(pages) <= set(WF._PAGES)
    for path, needle in pages.items():
        page = WF._PAGES[path](ctx)
        assert page.startswith("# ") and "SWE" in page.splitlines()[0], path
        assert needle in page, path


def test_448_a_save_without_these_blocks_says_so_instead_of_failing(tmp_path, index):
    path = tmp_path / "plain.hoi4"
    path.write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    plain = hooks.ViewContext(index, "SWE", "SWE", path, None)
    assert ask(plain, "armies")["armies"] == [] and "no theatres" in ask(plain, "armies")["note"]
    assert ask(plain, "training")["queue"] == []
    assert ask(plain, "officers")["commanders"] == []
    assert ask(plain, "tech")["research_bonuses"] == []
    empty = hooks.ViewContext(index, "SWE", "SWE", None, None)
    assert all("error" in ask(empty, n) for n in ("armies", "training", "officers", "tech"))
