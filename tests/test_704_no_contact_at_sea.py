"""#704: a foreign division in a sea province is on transports, and a player does not see the
divisions inside a convoy. It is not a contact and its template is not printed beside the own
divisions. The map is the 4x3 grid of test_world_observation, with provinces 5 and 9 made sea."""

from __future__ import annotations

from hoi4_harness import world as W
from orders_helpers import load_layer, write_grid_game
from test_world_observation import save_text


def _world_with_sea(tmp_path):
    layer = load_layer(write_grid_game(tmp_path / "game"))
    for p in (5, 9):
        layer.provinces[p].kind, layer.provinces[p].terrain = "sea", "ocean"
    folder = tmp_path / "save games"
    folder.mkdir()
    path = folder / "autosave.hoi4"
    path.write_text(save_text(), encoding="utf-8")
    world = W.read_world(path, "SWE", layer=layer)
    # An own division on transports in 9, an enemy Panzer division at sea in 5 beside it.
    swe = next(d for d in world.countries["SWE"].divisions if d.id == "3")
    swe.province, swe.state, swe.terrain = 9, None, "ocean"
    ger = next(d for d in world.countries["GER"].divisions if d.id == "12")
    ger.province, ger.state, ger.terrain = 5, None, "ocean"
    return world, layer


def test_704_an_enemy_division_at_sea_beside_an_own_transport_is_no_contact(tmp_path):
    world, layer = _world_with_sea(tmp_path)
    pic = W.picture(world, "SWE", {}, layer)
    assert 5 in pic.seen                          # the sea province is next to the transport
    assert all(d.province != 5 for divs in pic.contact.values() for d in divs)
    # The land contacts are still there: 7 borders SWE's 6, 12 borders 11.
    assert sorted(d.province for d in pic.contact["GER"]) == [7, 7, 12]


def test_704_the_brief_prints_no_template_of_a_division_at_sea(tmp_path):
    world, layer = _world_with_sea(tmp_path)
    pic = W.picture(world, "SWE", {}, layer)
    at_sea = next(line for line in W.brief_lines(pic, None, layer) if "At sea" in line)
    assert "facing" not in at_sea and "Panzer" not in at_sea, at_sea


def test_704_without_the_map_the_ocean_terrain_marks_a_division_at_sea():
    assert W.at_sea(W.Division("1", "GER", "Panzer", province=5, terrain="ocean"), None)
    assert not W.at_sea(W.Division("1", "GER", "Panzer", province=5, terrain="plains"), None)
