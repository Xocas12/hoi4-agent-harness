"""#246 item 9: air superiority over the regions the player's wings fly in, estimated from
fighters on superiority or interception, shown as the air map's colour only."""

from __future__ import annotations

from hoi4_harness import airsup as AS


def wing(kind, mission, region, planes):
    return {"type": kind, "mission": mission, "region": region, "planes": planes}


AIR = {
    "GER": [wing("fighter", "air_superiority", 7, 100), wing("close air support", "cas", 9, 50),
            wing("fighter", "air_superiority", 130, 380)],
    "ITA": [wing("fighter", "interception", 9, 100)],                   # a faction mate
    "ENG": [wing("fighter", "air_superiority", 7, 900), wing("fighter", "air_superiority", 130, 200),
            wing("fighter", "air_superiority", 55, 999)],              # 55: no German wing there
    "USA": [wing("fighter", "air_superiority", 9, 120)],               # neutral: not counted
}


def test_shares_over_own_mission_regions_only():
    found = dict(AS.estimate(AIR, "GER", {"ITA"}, {"ENG"}))
    assert set(found) == {7, 9, 130}
    assert found[7] == 0.1 and found[9] == 1.0 and round(found[130], 3) == 0.655


def test_bands_follow_the_map_colours():
    assert AS.band(0.1) == "ENEMY's (red)"
    assert AS.band(0.5) == "contested (yellow)"
    assert AS.band(0.66) == "yours (green)"
    assert AS.band(None) == "no fighters either side"


def test_the_line_names_colours_not_counts():
    line = AS.brief_lines(AS.estimate(AIR, "GER", {"ITA"}, {"ENG"}), {7: "Western Europe"})[0]
    assert "Western Europe ENEMY's (red)" in line and "region 130 yours (green)" in line
    assert "900" not in line and "200" not in line


def test_an_overloaded_base_is_flagged():
    rows = [{"air_base": 93, "state": 1, "planes": 150}, {"air_base": 93, "state": 1, "planes": 100},
            {"air_base": 94, "state": 2, "planes": 50}]
    found = AS.overloaded(rows, {93: 200, 94: 200})
    assert found == [(1, 250, 200)]
    line = AS.overload_lines(found, lambda s: f"S{s}")[0]
    assert "S1 250 planes for 200" in line
    assert AS.overloaded(rows, {93: 400}) == []
