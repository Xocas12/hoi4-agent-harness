"""Parity wave 4e (#447): opinion modifiers, tension thresholds, trains, weather, aces, railway
guns. Read-only: the public world (world_public), the full reader (world_full), and the views
and pages of world_extras_view.

The public world is the GER 1936 fixture save (tests/fixtures/ger_1936_01_01.hoi4) with
blocks in the layout a 1.20 save writes them in (read on 1.20 saves of 1940-12, 1942-09 and
1947-07, 12-25) spliced in. The full reader's blocks go into test_world_full's synthetic save."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import test_world_full as TWF
from hoi4_harness import hooks
from hoi4_harness import world as W
from hoi4_harness import world_extras_view as X
from hoi4_harness import world_public as WP
from hoi4_harness.identifiers import IdentifierIndex, Playset
from test_world_full import Anon, Items, ask, inline, ref, world_of

FIXTURE = Path(__file__).parent / "fixtures" / "ger_1936_01_01.hoi4"

GER_RELATIONS = """\t\tdiplomacy={
\t\t\tactive_relations={
\t\t\t\tENG={
\t\t\t\t\topinion={
\t\t\t\t\t\tmodifier=anti_comintern_pact_opinion
\t\t\t\t\t\tdate="1936.12.29.1"
\t\t\t\t\t\tvalue=25
\t\t\t\t\t\tdo_not_expire=yes
\t\t\t\t\t}
\t\t\t\t\tcached_sum=-20
\t\t\t\t}
\t\t\t\tFRA={
\t\t\t\t\tcached_sum=7
\t\t\t\t}
\t\t\t}
\t\t}
"""
ENG_RELATIONS = """\t\tdiplomacy={
\t\t\tactive_relations={
\t\t\t\tGER={
\t\t\t\t\topinion={
\t\t\t\t\t\tmodifier=embargoed_us
\t\t\t\t\t\tdate="1935.4.28.2"
\t\t\t\t\t\tvalue=-50
\t\t\t\t\t\tdo_not_expire=yes
\t\t\t\t\t}
\t\t\t\t\topinion={
\t\t\t\t\t\tmodifier=strengthened_relations
\t\t\t\t\t\tdate="1937.5.15.2"
\t\t\t\t\t\tvalue=35
\t\t\t\t\t}
\t\t\t\t\tcached_sum=-45
\t\t\t\t}
\t\t\t\tFRA={
\t\t\t\t\topinion={
\t\t\t\t\t\tmodifier=entente_cordiale_secret
\t\t\t\t\t\tdate="1936.1.1.1"
\t\t\t\t\t\tvalue=77
\t\t\t\t\t\tdo_not_expire=yes
\t\t\t\t\t}
\t\t\t\t\tcached_sum=83
\t\t\t\t}
\t\t\t}
\t\t}
"""
WEATHER = """weather={
\tprovinces={
\t\t"0"={
\t\t\tprovince=0
\t\t\ttemperature=0
\t\t}
\t\t"1"={
\t\t\tprovince=1
\t\t\ttemperature=-8.10843
\t\t\twater=49.52529
\t\t\tsnow=10.39812
\t\t\ttemperature_offset=1.57838
\t\t}
\t\t"2"={
\t\t\tprovince=2
\t\t\ttemperature=13.22942
\t\t\tmud=yes
\t\t\twater=10.50127
\t\t}
\t\t"3"={
\t\t\tprovince=3
\t\t\ttemperature=20.5
\t\t\tcustom_modifiers={
\t\t\t\tthe_great_wall=-1
\t\t\t}
\t\t}
\t}
\tregions={
\t\t"0"={
\t\t\tregion=0
\t\t\ttemperature=0
\t\t}
\t\t"1"={
\t\t\tregion=1
\t\t\tblizzard=yes
\t\t\ttemperature=-12.4
\t\t\tnext_weather_change="1936.1.3.11"
\t\t}
\t\t"2"={
\t\t\tregion=2
\t\t\train_heavy=yes
\t\t\ttemperature=13.48818
\t\t\tnext_weather_change="1936.1.2.11"
\t\t\tactive_modifiers={
\t\t\t\t1
\t\t\t}
\t\t}
\t\t"3"={
\t\t\tregion=3
\t\t\ttemperature=21
\t\t\tnext_weather_change="1936.1.5.1"
\t\t}
\t}
\tseed=12
}
threat={
\tthreat={
\t\tthreat=30
\t\tfinal_threat=30
\t\ttag="GER"
\t\tdate="1936.1.1.1"
\t\tlabel="Remilitarised"
\t}
}
"""

FILES = {
    "common/ideologies/00_ideologies.txt": """ideologies = {
\tdemocratic = {
\t\ttypes = { conservatism = { } }
\t\tmodifiers = {
\t\t\tgenerate_wargoal_tension = 1.00
\t\t\tjoin_faction_tension = 0.80
\t\t\tlend_lease_tension = 0.50
\t\t\tsend_volunteers_tension = 0.50
\t\t\tguarantee_tension = 0.25
\t\t\tcivilian_intel_to_others = 20.0
\t\t}
\t}
\tfascism = {
\t\tmodifiers = {
\t\t\thidden_modifier = { join_faction_tension = -0.1 }
\t\t\tlend_lease_tension = 0.50 # a comment = 9
\t\t}
\t}
}
""",
    "common/ideas/00_test.txt": """ideas = {
\tcountry = {
\t\tsour_loser = {
\t\t\tmodifier = { guarantee_tension = 0.4 stability_factor = -0.1 }
\t\t}
\t}
}
""",
    "map/strategicregions/1-cold.txt": 'strategic_region = { id = 1 name = "STRATEGICREGION_1" '
                                        'provinces = { 1 2 } }\n',
    "map/strategicregions/2-wet.txt": 'strategic_region = { id = 2 name = "STRATEGICREGION_2" '
                                      'provinces = { 3 } }\n',
    "map/strategicregions/3-dry.txt": 'strategic_region = { id = 3 name = "STRATEGICREGION_3" '
                                      'provinces = { 4 } }\n',
    "localisation/english/regions_l_english.yml": 'l_english:\n STRATEGICREGION_1:0 "North Cape"\n',
}


def public_save() -> bytes:
    text = FIXTURE.read_text(encoding="utf-8")
    text = text.replace("countries={\n\tENG={\n", "countries={\n\tENG={\n" + ENG_RELATIONS, 1)
    text = text.replace("\tGER={\n\t\ttechnology={", "\tGER={\n" + GER_RELATIONS + "\t\ttechnology={", 1)
    assert GER_RELATIONS in text and ENG_RELATIONS in text
    # the fixture keeps only German states: ENG and FRA each get one, so both are alive
    text = text.replace("\nstates={\n", '\nstates={\n\t900={\n\t\towner="ENG"\n\t}\n'
                        '\t901={\n\t\towner="FRA"\n\t}\n', 1)
    return (text.rstrip("\n") + "\n" + WEATHER).encode("utf-8")


@pytest.fixture
def index(tmp_path):
    for rel, body in FILES.items():
        path = tmp_path / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    return IdentifierIndex(playset=Playset.from_paths(tmp_path / "game"))


@pytest.fixture
def public():
    return WP.parse(public_save())


def ctx(index, world, tag="GER"):
    return hooks.ViewContext(index, tag, "ENG", None, world)


# --- (1) opinions -------------------------------------------------------------------------------


def test_447_opinions_between_you_and_each_country_with_their_modifiers(index, public):
    assert public.opinions[("ENG", "GER")] == -45 and public.opinions[("GER", "ENG")] == -20
    out = X.opinions_view(ctx(index, public), None)
    eng = out["countries"]["ENG"]
    assert eng["their_opinion_of_you"] == -45 and eng["your_opinion_of_them"] == -20
    # permanent, and a timed one with the day it runs out (after the save's date, 1936.1.1)
    assert eng["why_theirs"] == [{"modifier": "embargoed_us", "value": -50.0, "permanent": True},
                                 {"modifier": "strengthened_relations", "value": 35.0,
                                  "expires": "1937.5.15"}]
    assert eng["why_yours"] == [{"modifier": "anti_comintern_pact_opinion", "value": 25.0,
                                 "permanent": True}]
    one = X.opinions_view(ctx(index, public), "eng")
    assert one["country"] == "ENG" and one["their_opinion_of_you"] == -45


def test_447_two_other_countries_opinions_of_each_other_are_never_shown(index, public):
    assert public.opinions[("ENG", "FRA")] == 83          # in the save
    for ident in (None, "FRA", "ENG"):
        text = json.dumps(X.opinions_view(ctx(index, public), ident))
        assert "entente_cordiale_secret" not in text and "83" not in text and "77" not in text
    fra = X.opinions_view(ctx(index, public), "FRA")
    assert fra == {"view": "opinions", "country": "FRA", "your_opinion_of_them": 7}
    # FRA's own block holds an old-style opinion=10 under GER: not a cached_sum, not an opinion row
    assert ("FRA", "GER") not in public.opinions


# --- (2) tension thresholds ------------------------------------------------------------------------


def test_447_tension_thresholds_per_ideology_and_yours_with_your_spirits(index, public):
    rules = WP.ideology_tension(index)
    assert rules["democratic"] == {"generate_wargoal_tension": 1.0, "join_faction_tension": 0.8,
                                   "lend_lease_tension": 0.5, "send_volunteers_tension": 0.5,
                                   "guarantee_tension": 0.25}
    assert rules["fascism"] == {"join_faction_tension": -0.1, "lend_lease_tension": 0.5}
    out = X.tension_view(ctx(index, public), None)
    assert out["world_tension_percent"] == 30.0
    you = out["you"]
    assert you["ruling_ideology"] == "fascism"
    acts = you["actions"]
    # fascism: lend-lease 50% (closed at 30%), join a faction 0% (the -10% floors at 0)
    assert acts["send lend-lease"] == {"needs": "50%", "open_now": False}
    assert acts["join a faction"] == {"needs": "0%", "open_now": True}
    # the GER fixture holds the idea sour_loser, whose guarantee_tension +0.4 is added
    assert acts["guarantee independence"] == {"needs": "40%", "open_now": False,
                                              "from_spirits_and_laws": {"sour_loser": "+40%"}}
    assert out["by_ideology"]["democratic"]["guarantee independence"] == "25%"
    assert X.tension_view(ctx(index, public), "democratic")["needs"]["join a faction"] == "80%"
    assert "error" in X.tension_view(ctx(index, public), "monarchism")


# --- (4) weather -------------------------------------------------------------------------------------


def test_447_weather_by_region_with_mud_snow_and_one_province(index, public):
    assert public.weather_regions[1] == {"weather": ["blizzard"], "temperature": -12.4}
    assert 0 not in public.weather_regions and 0 not in public.ground     # the save's sentinel
    assert public.ground[1] == (-8.1, False, 10.4) and public.ground[2] == (13.2, True, 0.0)
    out = X.weather_view(ctx(index, public), None)
    assert out["regions_by_weather"] == {"blizzard": 1, "heavy rain": 1, "clear": 1}
    assert out["provinces_in_mud"] == 1 and out["provinces_under_snow"] == 1
    cold = out["regions_not_clear"][0]
    assert cold["name"] == "North Cape" and cold["weather"] == ["blizzard"]
    assert cold["provinces_in_mud"] == 1 and cold["provinces_under_snow"] == 1
    assert [r["region"] for r in out["regions_not_clear"]] == [1, 2]       # region 3 is clear and dry
    wet = X.weather_view(ctx(index, public), "2")
    assert wet["weather"] == ["heavy rain"] and wet["temperature_c"] == 13.5
    assert X.weather_view(ctx(index, public), "north cape")["region"] == 1
    one = X.weather_view(ctx(index, public), "p2")
    assert (one["mud"], one["snow_cover"], one["region"]["region"]) == (True, 0.0, 1)
    assert "error" in X.weather_view(ctx(index, public), "p99")


def test_1528_region_names_are_not_another_indexes_at_the_same_address(tmp_path, index, public, monkeypatch):
    """A collected index's address is given to the next one: every cache here that keys on id()
    sees the same number for both (forced, as the allocator cannot be)."""
    from hoi4_harness import air_navy, airsup, savescan

    for module in (airsup, air_navy, savescan):
        monkeypatch.setattr(module, "id", lambda _: 1528, raising=False)
    (tmp_path / "bare" / "common").mkdir(parents=True)
    bare = IdentifierIndex(playset=Playset.from_paths(tmp_path / "bare"))
    assert airsup.region_names(bare) == {} and air_navy.region_map(bare) == ({}, {}, set())
    cold = X.weather_view(ctx(index, public), None)["regions_not_clear"][0]
    assert cold["name"] == "North Cape"
    assert air_navy.region_map(index)[1][1] == "North Cape"

# --- (3) trains, (5) aces, (6) railway guns: the full reader ------------------------------------------


_SWE, _GER = TWF.swe_block, TWF.ger_block


def _swe():
    block = _SWE()
    block["production"]["equipments"]["equipment"] += [{"id": inline(7), "amount": 38},
                                                       {"id": inline(8), "amount": 4}]
    block["ace"] = [
        {"id": inline(5292, 4713), "modifier": '"fighter_good"', "name": '"Hermann"',
         "surname": '"Kohlmann"', "callsign": '"Pritzl"', "portrait": 159, "alive": "no",
         "handled": "yes", "kill_type": 1, "killer_country": '"SOV"'},
        {"id": inline(14663, 4713), "modifier": '"support_genius"', "name": '"Hans"',
         "surname": '"Rudel"', "callsign": '"Adler"', "portrait": 63}]
    block["units"]["railway_gun"] = [
        {"definition": "railway_gun", "equipment": inline(8), "railway_gun_name": {"type": 0},
         "strength": 2000, "manpower": 1000, "army": inline(29594, 53), "id": inline(1, 74),
         "name": '"1o Cannone da 381/40"', "location": 6},
        {"definition": "railway_gun", "equipment": inline(8), "strength": 1500, "manpower": 1000,
         "id": inline(2, 74), "name": '"2o Cannone"', "path": Items([5, 9]), "location": 1}]
    return block


def _ger():
    block = _GER()
    block["production"]["equipments"]["equipment"] = [{"id": inline(5), "amount": 1234},
                                                      {"id": inline(7), "amount": 99}]
    block["ace"] = [{"id": inline(9, 4713), "modifier": '"fighter_genius"', "name": '"Werner"',
                     "surname": '"Secret"', "callsign": '"Vati"'}]
    block["units"]["railway_gun"] = [
        {"strength": 2000, "manpower": 1000, "id": inline(3, 74), "name": '"Dora"', "location": 7},
        {"strength": 2000, "manpower": 1000, "id": inline(4, 74), "name": '"Gustav"', "location": 12}]
    return block


EQUIPMENTS = ("equipments={\n\tinfantry_equipment_1={\n\t\tid={ id=5 type=70 }\n\t}\n"
              "\tartillery_equipment_1={\n\t\tid={ id=6 type=70 }\n\t}\n}\n")
MORE = EQUIPMENTS[:-2] + ("\ttrain_equipment_1={\n\t\tid={ id=7 type=70 }\n\t}\n"
                          "\trailway_gun_equipment_1={\n\t\tid={ id=8 type=70 }\n\t}\n}\n")


@pytest.fixture
def full(tmp_path, monkeypatch):
    monkeypatch.setattr(TWF, "swe_block", _swe)
    monkeypatch.setattr(TWF, "ger_block", _ger)
    text = TWF.full_save()
    assert EQUIPMENTS in text
    folder = tmp_path / "save games"
    folder.mkdir()
    path = folder / "autosave.hoi4"
    path.write_text(text.replace(EQUIPMENTS, MORE, 1), encoding="utf-8")
    return path


@pytest.fixture
def grid(tmp_path):
    return TWF.load_layer(TWF.write_grid_game(tmp_path / "game"))


def test_447_supply_lists_your_trains_by_type_and_never_anothers(full, grid):
    world = world_of(full, grid)
    supply = ask(world, grid, "supply")
    assert supply["system"]["trains_in_stock"] == 38
    assert supply["system"]["trains_by_type"] == {"train_equipment_1": 38}
    assert supply["system"]["trains_lost_recent"] == 1
    # railway guns are not trains
    assert "railway_gun_equipment_1" not in supply["system"]["trains_by_type"]
    # GER's 99 trains: the supply view has no other-country form, and GER's is never in SWE's
    assert "99" not in json.dumps(supply["system"])


def test_447_air_lists_your_living_aces_and_counts_the_lost(full, grid):
    world = world_of(full, grid)
    air = ask(world, grid, "air")
    assert air["aces"] == {"alive": [{"name": "Hans Rudel", "callsign": "Adler",
                                      "kind": "support (close air support, tactical or naval bomber)",
                                      "grade": "genius"}], "lost": 1}
    other = ask(world, grid, "air", "GER", TWF.EXACT)
    assert "aces" not in other and "Vati" not in json.dumps(other)


def test_447_railway_guns_yours_in_full_anothers_only_where_you_see(full, grid):
    world = world_of(full, grid)
    own = ask(world, grid, "railway_guns")
    assert own["count"] == 2
    first, second = own["railway_guns"]
    assert (first["name"], first["province"], first["state"], first["strength"], first["max_strength"],
            first["army_id"], first["moving"]) == (
        "1o Cannone da 381/40", 6, 11, 2000.0, 2000, "29594", False)
    assert second["moving"] is True and second["army_id"] is None
    pic = W.picture(world, "SWE", {}, grid)
    assert 7 in pic.seen and 12 not in pic.seen
    ger = ask(world, grid, "railway_guns", "GER")
    assert ger["seen"] == [{"name": "Dora", "province": 7, "state": 12}]
    assert "Gustav" not in json.dumps(ger)
    # an ally's guns are on the map wherever they stand, still without strength or army
    from hoi4_harness import world_full as F

    allied = F.view_railway_guns(world.full, "SWE", "GER", pic.seen, 60, {"GER"})
    assert [g["name"] for g in allied["seen"]] == ["Dora", "Gustav"]
    assert "strength" not in json.dumps(allied["seen"])
    assert "railway_guns" in __import__("hoi4_harness.baked", fromlist=["LOOK_VIEWS"]).LOOK_VIEWS


# --- (7) pages and registration ----------------------------------------------------------------------


def test_447_views_are_plugins_and_the_world_tree_has_their_pages(index, public):
    assert "world_extras_view" in hooks.PLUGINS
    hooks.load()
    assert {"opinions", "tension", "weather"} <= set(hooks.VIEWS)
    from hoi4_harness import world_file as WF

    assert "world_extras_view" in WF.PAGE_MODULES
    WF.load_pages()
    assert {"world/opinions.md", "world/tension-rules.md", "world/weather.md"} <= set(WF._PAGES)
    page_ctx = type("PageCtx", (), {"tag": "GER", "index": index, "public": public, "save_text": "x",
                                    "player": "ENG", "observer": None, "save_path": None})()
    weather = X.PAGES["world/weather.md"](page_ctx)
    assert weather.startswith("# Weather") and "North Cape" in weather and "blizzard" in weather
    opinions = X.PAGES["world/opinions.md"](page_ctx)
    assert "embargoed_us" in opinions and "entente_cordiale_secret" not in opinions
    assert "40%" in X.PAGES["world/tension-rules.md"](page_ctx)


def test_447_without_a_public_world_the_views_say_so(index):
    for fn in (X.opinions_view, X.tension_view, X.weather_view):
        assert "error" in fn(ctx(index, None), None)


def test_447_the_air_view_of_a_save_without_aces_is_unchanged(tmp_path, grid):
    folder = tmp_path / "plain"
    folder.mkdir()
    path = folder / "autosave.hoi4"
    path.write_text(TWF.full_save(), encoding="utf-8")
    air = ask(world_of(path, grid), grid, "air")
    assert "aces" not in air
    assert ref(1) == {"id": 1, "type": 70} and Anon is not None    # helpers shared with test_world_full
