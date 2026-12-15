"""Attack odds on the line: the playset's combat rules, river crossings from rivers.bmp, the odds
per enemy province and state, and the micro controller choosing its sector by them."""

from __future__ import annotations

import struct
from types import SimpleNamespace

import pytest

from hoi4_harness.combat_rules import CombatRules, TerrainRule, read_defines, read_terrain
from hoi4_harness.frontodds import Power, air_factor, approaches, brief_lines, by_sector, fit, verdict, view
from hoi4_harness.identifiers import Playset
from hoi4_harness.mapdata import Bmp24, Province
from hoi4_harness.micro import Observation, RuleController, SectorState, build_observation
from hoi4_harness.rivers import LARGE, NONE, SMALL, Crossings, RiverPicture, classify, count_contacts
from hoi4_harness.world import Division, Intel, query

BASE_DEFINES = """NDefines = {
NGame = {
	COMBAT_STACKING_START = 99, -- not NMilitary: ignored
},
NMilitary = {
	RIVER_CROSSING_PENALTY = -0.3,                 -- small river crossing
	RIVER_CROSSING_PENALTY_LARGE = -0.6,
	BASE_FORT_PENALTY = -0.15,
	COMBAT_STACKING_START = 5,
	COMBAT_STACKING_EXTRA = 3,
	COMBAT_STACKING_PENALTY = -0.02,
	SOMETHING_ELSE = 4,
},
NAir = {
	RIVER_CROSSING_PENALTY = -0.9,
},
}
"""

TERRAIN = """categories = {
	ocean = { naval_terrain = yes combat_width = 1 }
	plains = { combat_width = 70 combat_support_width = 35 }
	forest = {
		movement_cost = 1.5
		combat_width = 60
		combat_support_width = 30
		units = { attack = -0.15 }   # a comment { with braces }
	}
	forest_hills = { combat_width = 82 combat_support_width = 42 units = { attack = -0.25 } }
	major_river = { color = { 50 80 255 } }
}
"""


def test_defines_read_the_military_table_and_overrides_win():
    found = read_defines(BASE_DEFINES)
    assert found["COMBAT_STACKING_START"] == 5 and found["RIVER_CROSSING_PENALTY"] == -0.3
    assert "SOMETHING_ELSE" not in found
    mod = ("NDefines.NMilitary.COMBAT_STACKING_START = 8 -- red dusk\n"
           "NDefines.NMilitary.COMBAT_STACKING_EXTRA = 4\n")
    assert read_defines(mod) == {"COMBAT_STACKING_START": 8, "COMBAT_STACKING_EXTRA": 4}


def test_terrain_keeps_land_terrains_with_a_width():
    found = read_terrain(TERRAIN)
    assert found == {"plains": TerrainRule(0.0, 70, 35), "forest": TerrainRule(-0.15, 60, 30),
                     "forest_hills": TerrainRule(-0.25, 82, 42)}


def test_rules_come_from_the_playset_with_the_mod_layered_on_top(tmp_path):
    game, mod = tmp_path / "game", tmp_path / "mod"
    (game / "common" / "defines").mkdir(parents=True)
    (game / "common" / "terrain").mkdir(parents=True)
    (game / "common" / "defines" / "00_defines.lua").write_text(BASE_DEFINES, encoding="utf-8")
    (game / "common" / "terrain" / "00_terrain.txt").write_text(TERRAIN, encoding="utf-8")
    (mod / "common" / "defines").mkdir(parents=True)
    (mod / "common" / "terrain").mkdir(parents=True)
    (mod / "common" / "defines" / "rd_defines.lua").write_text(
        "NDefines.NMilitary.COMBAT_STACKING_START = 8\n", encoding="utf-8")
    (mod / "common" / "terrain" / "00_terrain.txt").write_text(
        "categories = { plains = { combat_width = 90 combat_support_width = 45 } }", encoding="utf-8")
    vanilla = CombatRules.from_playset(Playset.from_paths(game))
    modded = CombatRules.from_playset(Playset.from_paths(game, [mod]))
    assert vanilla.stack_limit(1) == 5 and modded.stack_limit(1) == 8
    assert vanilla.stack_limit(3) == 11 and modded.stack_limit(3) == 14
    assert vanilla.width_limit("plains", 2) == 105 and modded.width_limit("plains", 2) == 135
    assert "forest" not in modded.terrain           # the mod's file of the same name replaced it


def rules():
    return CombatRules(terrain={"plains": TerrainRule(0.0, 70, 35), "forest": TerrainRule(-0.15, 60, 30)})


def test_the_multiplier_adds_terrain_river_by_divisions_crossing_fort_and_stacking():
    r = rules()
    mult, why = r.attack_multiplier("plains", {1: (4, NONE)})
    assert mult == 1.0 and why == []
    # 4 of 6 divisions cross a small river: 4/6 of -30% = -20%
    mult, why = r.attack_multiplier("forest", {1: (4, SMALL), 2: (2, NONE)})
    assert mult == pytest.approx(1 - 0.15 - 0.20)
    assert why == ["forest -15%", "small river for 4 of 6 -20%"]
    mult, why = r.attack_multiplier("plains", {1: (3, LARGE)}, fort=2)
    assert mult == pytest.approx(1 - 0.6 - 0.3)
    # 9 divisions from one side: 4 past the limit of 5, -2% each
    mult, why = r.attack_multiplier("plains", {1: (9, NONE)})
    assert mult == pytest.approx(0.92) and why == ["stacking 9 > 5 -8%"]
    # a second direction raises the limit to 5 + 3: 8 fit, the same 9 lose 2% instead of 8%
    assert r.attack_multiplier("plains", {1: (5, NONE), 2: (3, NONE)})[0] == 1.0
    assert r.attack_multiplier("plains", {1: (5, NONE), 2: (4, NONE)})[0] == pytest.approx(0.98)
    assert r.attack_multiplier("forest", {1: (20, LARGE)}, fort=5)[0] == 0.05   # floor


# --- rivers ---------------------------------------------------------------------------------------


def bmp24(rows: list[list[int]]) -> bytes:
    h, w = len(rows), len(rows[0])
    stride = (w * 3 + 3) & ~3
    body = b""
    for row in reversed(rows):                      # bottom-up, as BMPs normally are
        line = b"".join(struct.pack("<BBB", c & 255, (c >> 8) & 255, c >> 16) for c in row)
        body += line + b"\0" * (stride - len(line))
    head = struct.pack("<2sIHHI", b"BM", 54 + len(body), 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, 0, len(body), 0, 0, 0, 0)
    return head + info + body


def bmp8(rows: list[list[int]]) -> bytes:
    h, w = len(rows), len(rows[0])
    stride = (w + 3) & ~3
    body = b"".join(bytes(row) + b"\0" * (stride - w) for row in reversed(rows))
    offset = 54 + 256 * 4
    head = struct.pack("<2sIHHI", b"BM", offset + len(body), 0, 0, offset)
    info = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 8, 0, len(body), 0, 0, 256, 0)
    return head + info + b"\0" * 1024 + body


A, B, C, S = 0x010000, 0x020000, 0x030000, 0x0000FF   # three land provinces and a sea


def layer_of(rows):
    pic = Bmp24(bmp24(rows))
    provinces = {1: Province(1, "land", "plains", False, A), 2: Province(2, "land", "forest", False, B),
                 3: Province(3, "land", "plains", False, C), 9: Province(9, "sea", "ocean", True, S)}
    return SimpleNamespace(picture=lambda: pic, provinces=provinces)


def test_a_border_with_enough_river_on_it_is_a_crossing():
    # 1 | 2 down the middle; 2 over 3 along the bottom; the sea at the right edge.
    rows = [[A, A, B, B, S]] * 4 + [[C, C, C, C, S]] * 2
    river = [[255] * 5 for _ in rows]
    for y in range(4):
        river[y][1] = 4          # a small river along the whole 1|2 border, on 1's side
    river[4][2] = 9              # one large-river pixel on 2|3: too little of a long border
    counts = count_contacts(layer_of(rows), RiverPicture(bmp8(river)))
    assert counts[(1, 2)] == [4, 4, 0]
    assert counts[(2, 3)][1] == 1
    assert all(9 not in key for key in counts)       # sea borders are not crossings
    found = classify(counts)
    assert found == {(1, 2): SMALL}
    cr = Crossings(found)
    assert cr.between(2, 1) == SMALL and cr.between(2, 3) == NONE


def test_a_border_mostly_large_river_is_a_large_crossing():
    assert classify({(1, 2): [10, 6, 3], (3, 4): [10, 6, 2], (5, 6): [10, 2, 2]}) == {
        (1, 2): LARGE, (3, 4): SMALL}


def test_a_river_picture_of_another_size_is_refused():
    rows = [[A, B]] * 2
    with pytest.raises(ValueError, match="rivers picture is 3x2"):
        count_contacts(layer_of(rows), RiverPicture(bmp8([[255] * 3] * 2)))


def test_crossings_are_cached(tmp_path, monkeypatch):
    from hoi4_harness import rivers as RV

    game = tmp_path / "game"
    (game / "common").mkdir(parents=True)
    (game / "map").mkdir()
    rows = [[A, B]] * 4
    (game / "map" / "rivers.bmp").write_bytes(bmp8([[4, 255]] * 4))
    layer = layer_of(rows)
    layer.cache_key = "k"
    ps = Playset.from_paths(game)
    first = Crossings.load(layer, ps, cache_dir=tmp_path / "cache")
    assert first.between(1, 2) == SMALL
    monkeypatch.setattr(RV, "count_contacts", lambda *a, **k: pytest.fail("rescanned"))
    assert Crossings.load(layer, ps, cache_dir=tmp_path / "cache").pairs == first.pairs


# --- odds -----------------------------------------------------------------------------------------


def front(crossings=None, forts=None, intel=0.8):
    """Own provinces 10 and 11 face enemy provinces 20 (state 2, forest) and 30 (state 3, plains).
    10 touches 20 and 30; 11 touches 30 only. FRA is known exactly by default (army intel 80%)."""
    provinces = {p: SimpleNamespace(kind="land", terrain=t) for p, t in
                 ((10, "plains"), (11, "plains"), (20, "forest"), (30, "plains"))}
    adjacent = {10: {20, 30, 11}, 11: {10, 30}, 20: {10}, 30: {10, 11}}
    state = {10: 1, 11: 1, 20: 2, 30: 3}
    layer = SimpleNamespace(provinces=provinces, adjacent=adjacent, state_of=state.get)
    holder = {10: "GER", 11: "GER", 20: "FRA", 30: "FRA"}
    world = SimpleNamespace(enemies={"FRA"}, countries={}, forts=forts or {},
                            controller_of=lambda p, _l: holder.get(p))
    own = [Division(f"g{i}", "GER", "inf", 10, state=1, manpower=1.0) for i in range(4)]
    own += [Division(f"h{i}", "GER", "inf", 11, state=1, manpower=0.5) for i in range(2)]
    foe = [Division("f1", "FRA", "inf", 20, state=2, key="f1"),
           Division("f2", "FRA", "inf", 30, state=3, key="f2"),
           Division("f3", "FRA", "inf", 30, state=3, key="f3")]
    pic = SimpleNamespace(world=world, own=own, contact={"FRA": foe}, borders={2: ("FRA", "forest"),
                          3: ("FRA", "plains")}, conditions=[], date="1940-05-10",
                          intel={"FRA": Intel(army=intel)} if intel is not None else {}, engaged=set())
    return pic, layer, Crossings(crossings or {})


def test_odds_per_province_count_the_ground_and_what_fits_the_width():
    pic, layer, cr = front({(10, 30): LARGE})
    found = {a.target: a for a in approaches(pic, layer, rules(), cr)}
    assert set(found) == {20, 30}
    a20 = found[20]
    assert a20.directions == {10: (4, NONE)} and a20.own == 4 and a20.foe == 1
    # a forest battle from one side is 60 wide: three standard divisions fight, the fourth waits
    assert a20.own_fit == 3 and a20.own_power == 3.0 and a20.multiplier == pytest.approx(0.85)
    assert a20.seen == "exact" and a20.foe_power == 1.0
    assert a20.ratio == pytest.approx(3 * 0.85)
    a30 = found[30]
    # 4 from 10 cross the large river, 2 at half strength from 11 do not: -60% x 4/6; plains from
    # two sides is 70 + 35 = 105 wide, so five of the six fight: the four full ones and one half
    assert a30.directions == {10: (4, LARGE), 11: (2, NONE)} and a30.own_power == 4.5
    assert a30.own_fit == 5 and a30.multiplier == pytest.approx(0.6)
    assert a30.ratio == pytest.approx(4.5 * 0.6 / 2)
    assert verdict(a20.ratio) == "strong" and verdict(a30.ratio) == "worth attacking"


def test_power_counts_size_organisation_strength_and_entrenchment():
    pic, layer, cr = front()
    w = pic.world
    w.template_battalions = {("GER", "inf"): {"infantry": 9}, ("FRA", "inf"): {"infantry": 9},
                             ("FRA", "big"): {"infantry": 14}}
    # the best copy of each template sets the 100%: a GER copy at org 60 / strength 100
    best = Division("best", "GER", "inf", 99, organisation=60.0, strength=100.0)
    tired = Division("t", "GER", "inf", 10, organisation=30.0, strength=50.0)
    w.countries = {"GER": SimpleNamespace(divisions=[best, tired]), "FRA": SimpleNamespace(divisions=[])}
    power = Power(w, rules())
    assert power.width(tired) == 18.0                      # 9 infantry x 2
    assert power.of(tired) == pytest.approx(18 / 20 * 0.5 * 0.5)
    dug = Division("d", "FRA", "big", 20, dig_in=10.0)
    assert power.width(dug) == 28.0
    assert power.of(dug, defending=True) == pytest.approx(28 / 20 * 1.2)   # +2% a level
    assert power.of(dug) == pytest.approx(28 / 20)          # entrenchment helps the defender only
    unknown = Division("u", "ITA", "x", 20)
    assert power.width(unknown) == 20.0                     # a template not read counts as standard


def test_fit_keeps_the_strongest_that_fit_and_always_one():
    assert fit([(1.0, 20), (2.0, 20), (0.5, 20)], 40) == (3.0, 2)
    assert fit([(1.0, 60)], 40) == (1.0, 1)
    assert fit([(1.0, 30), (0.9, 30), (0.2, 10)], 40) == (1.2, 2)   # the small one still fits


def test_the_defender_is_known_by_battle_exact_intel_estimate_or_count():
    pic, layer, cr = front(intel=0.8)
    a = next(a for a in approaches(pic, layer, rules(), cr) if a.target == 30)
    assert a.seen == "exact" and a.foe_low == a.foe_high == 2.0
    pic, layer, cr = front(intel=0.3)
    a = next(a for a in approaches(pic, layer, rules(), cr) if a.target == 30)
    assert a.seen == "estimate" and a.foe_low <= 2.0 <= a.foe_high and a.foe_high > a.foe_low
    lo, hi = a.ratio_range
    assert lo < a.ratio < hi
    pic, layer, cr = front(intel=None)
    pic.world.template_battalions = {("FRA", "inf"): {"infantry": 4}}   # small, but unseen
    a = next(a for a in approaches(pic, layer, rules(), cr) if a.target == 30)
    assert a.seen == "count only" and a.foe_power == 2.0      # two fresh standard divisions assumed
    pic.engaged = {"f2", "f3"}                                  # both are fighting own divisions
    a = next(a for a in approaches(pic, layer, rules(), cr) if a.target == 30)
    assert a.seen == "battle" and a.foe_power == pytest.approx(2 * 8 / 20)


def test_an_estimate_does_not_sit_centred_on_the_truth():
    pic, layer, cr = front(intel=0.3)
    mids = []
    for day in range(1, 8):
        pic.date = f"1940-05-0{day}"
        a = next(a for a in approaches(pic, layer, rules(), cr) if a.target == 30)
        mids.append(round(a.foe_power, 3))
    assert len(set(mids)) > 1 and any(m != 2.0 for m in mids)


def test_a_fort_and_an_empty_province():
    pic, layer, cr = front(forts={20: 2})
    pic.contact["FRA"] = [d for d in pic.contact["FRA"] if d.province != 20]
    a20 = next(a for a in approaches(pic, layer, rules(), cr) if a.target == 20)
    assert a20.multiplier == pytest.approx(1 - 0.15 - 0.30) and a20.foe == 0
    assert verdict(a20.ratio) == "empty province: walk in"


def test_brief_and_view_name_the_best_approach_per_state():
    pic, layer, cr = front({(10, 30): LARGE, (11, 30): SMALL})
    sectors = by_sector(approaches(pic, layer, rules(), cr))
    assert set(sectors) == {2, 3} and sectors[3].all_rivers and not sectors[2].all_rivers
    lines = brief_lines(sectors, lambda s: f"S{s}")
    assert lines[0].startswith("  Attack odds")
    assert lines[1] == ("    S2 (FRA): best at province 20 (forest) from 1 direction: 4 divisions "
                        "(power 3.0, 3 fit the width) against 1 (power 1.0, exact): 2.55:1 effective, "
                        "ground x0.85; forest -15% -> strong")
    assert "every approach crosses a river" in lines[2]
    data = view(sectors, lambda s: f"S{s}")
    row = next(s for s in data["sectors"] if s["state"] == 3)
    assert row["every_approach_crosses_a_river"] is True
    assert row["approaches"][0]["directions"] == [
        {"from_province": 10, "divisions": 4, "river": "large"},
        {"from_province": 11, "divisions": 2, "river": "small"}]
    assert row["approaches"][0]["enemy_known_by"] == "exact"


def test_generals_add_their_skill_to_attack_and_defence():
    r = CombatRules(terrain={"plains": TerrainRule(0.0, 70, 35)}, leader_offence={3: 0.075},
                    leader_defence={2: 0.05})
    w = SimpleNamespace(countries={}, template_battalions={})
    power = Power(w, r)
    d = Division("a", "GER", "inf", 1, leader_attack=3, leader_defense=2)
    assert power.of(d) == pytest.approx(1.075)                 # attacking: attack skill
    assert power.of(d, defending=True) == pytest.approx(1.05)  # defending: defence skill
    assert r.offence(4) == pytest.approx(0.1)                  # a level the table lacks: 2.5% a level


def test_air_superiority_cuts_the_side_under_it():
    own, foe, words = air_factor(0.9, -0.35)
    assert own == 1.0 and foe == pytest.approx(1 - 0.35 * 0.8) and "your air 90%" in words
    own, foe, words = air_factor(0.1, -0.35)
    assert own == pytest.approx(1 - 0.35 * 0.8) and foe == 1.0 and "enemy air 90%" in words
    assert air_factor(None, -0.35) == (1.0, 1.0, "") == air_factor(0.5, -0.35)
    pic, layer, cr = front()
    a = next(a for a in approaches(pic, layer, rules(), cr, air={30: 0.1}) if a.target == 30)
    assert a.own_power == pytest.approx(4.5 * 0.72) and "enemy air 90%" in ", ".join(a.reasons)


def test_an_encircled_defender_and_an_encircled_attacker_out_of_supply():
    pic, layer, cr = front()
    a = next(a for a in approaches(pic, layer, rules(), cr, encircled={30}) if a.target == 30)
    assert a.foe_power == pytest.approx(2 * 0.7) and "defender encircled -30%" in a.reasons
    for d in pic.own:
        if d.province == 11:
            d.out_of_supply_days = 3
    a = next(a for a in approaches(pic, layer, rules(), cr, own_encircled={11}) if a.target == 30)
    assert a.own_power == pytest.approx(4.0 + 0.5 * 0.7)      # the half-strength one from 11


def test_inspect_world_view_odds_without_rules_says_so():
    pic, _layer, _cr = front()
    assert "no attack odds" in query(pic, "odds", None)["note"]


# --- the micro controller -------------------------------------------------------------------------


def test_the_baseline_picks_the_sector_the_ground_favours_not_the_one_with_fewer_defenders():
    dry = SectorState(2, "FRA", own=8, foe=4)
    river = SectorState(3, "FRA", own=8, foe=3, attack_mult=0.4, odds_reason="large river for 8 of 8 -60%")
    orders = {o.state: o for o in RuleController().decide([], Observation(None, [dry, river]))}
    assert orders[2].order == "push" and orders[3].order == "hold"
    # without the ground the river sector (8 against 3) would have been the main effort
    plain = SectorState(3, "FRA", own=8, foe=3)
    orders = {o.state: o for o in RuleController().decide([], Observation(None, [dry, plain]))}
    assert orders[3].order == "push"


def test_a_main_effort_across_a_river_is_scaled_down_and_says_why():
    only = SectorState(3, "FRA", own=8, foe=4, attack_mult=0.4, odds_reason="large river for 8 of 8 -60%")
    (order,) = RuleController().decide([], Observation(None, [only]))
    assert order.order == "probe"                        # 8 x 0.4 / 4 = 0.8, not push at 2:1
    assert "attack x0.40 (large river for 8 of 8 -60%)" in order.reason


def test_the_observation_carries_the_best_approach_of_each_state():
    pic, layer, cr = front({(10, 30): LARGE, (11, 30): LARGE})
    odds = by_sector(approaches(pic, layer, rules(), cr))
    pic.world.capitulated = False
    obs = build_observation(pic, None, None, {}, odds)
    by_state = {s.state: s for s in obs.sectors}
    assert by_state[2].attack_mult == pytest.approx(0.85)
    assert by_state[3].attack_mult == pytest.approx(0.4)
    assert "large river" in by_state[3].odds_reason
    assert by_state[2].power_ratio == pytest.approx(2.55)


def test_the_baseline_reads_the_power_ratio_over_the_count():
    # 8 against 3 by count, but the defenders are fresh and dug in and ours are worn: 0.9 by power
    worn = SectorState(3, "FRA", own=8, foe=3, power_ratio=0.9)
    fresh = SectorState(2, "FRA", own=6, foe=4, power_ratio=1.6)
    orders = {o.state: o for o in RuleController().decide([], Observation(None, [worn, fresh]))}
    assert orders[2].order == "attack" and "1.60:1 by power" in orders[2].reason
    assert orders[3].order == "hold"


# --- generals in the save --------------------------------------------------------------------------


def test_an_army_names_its_general_by_the_rank_block_id_not_the_character():
    from hoi4_harness.world import _assign_generals, army_leaders, leader_skills

    save = """character_manager={
	character={
		id={ id=878 type=73 }
		name="CHI_falkenhausen"
		corps_commander={
			id={ id=163 type=4713 }
			skill=4
			traits={ organizer }
			attack_skill=3
			defense_skill=2
		}
	}
	character={
		id={ id=163 type=73 }
		name="SPR_someone_else"
		corps_commander={
			id={ id=9 type=4713 }
			attack_skill=1
			defense_skill=1
		}
	}
}
"""
    skills = leader_skills(save)
    assert skills == {"163": (3, 2), "9": (1, 1)}
    block = {"theatres": {"theatre": {"orders_group": [
        {"leader": {"id": "163", "type": "4713"},
         "member": [{"unit": {"id": "29", "type": "51"}}, {"unit": {"id": "5", "type": "4713"}}]}]}}}
    assert army_leaders(block) == {"29:51": "163", "5:4713": "163"}
    d = Division("29", "CHI", "inf", 1, key="29:51")
    lone = Division("30", "CHI", "inf", 1, key="30:51")
    _assign_generals(block, [d, lone], skills)
    assert (d.leader_attack, d.leader_defense) == (3, 2)
    assert (lone.leader_attack, lone.leader_defense) == (0, 0)
