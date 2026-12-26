"""#663: with more enemies than the reader's cap, the enemy that matters is still read.

The save reader parses MAX_COUNTRIES countries besides the reader's own. Enemies used to go in
alphabetical order, so with 24 enemies (rehearsal 10, GER on 1941-09-14) the cut fell after OMA
and the Soviet Union was never read: the front pages said "enemy seen 0" on the eastern front.

The map is the 4x3 grid of orders_helpers (states are columns: 10, 11 Swedish; 12, 13 held by the
enemy written last in the alphabet).
"""

from __future__ import annotations

import pytest

from hoi4_harness import world as W
from orders_helpers import load_layer, write_grid_game

SMALL = [f"A{c}{d}" for c in "AB" for d in "ABCDEFGHIJ"]          # 20 enemies with no land at all
BIG = "ZZZ"                                                       # the neighbour, last by name


def _division(ident, province, template):
    return (f"\t\t\tdivision={{\n\t\t\t\tid={{ id={ident} type=51 }}\n\t\t\t\tlocation={province}\n"
            f"\t\t\t\tdivision_template_id={{ id={template} type=52 }}\n"
            f"\t\t\t\torganisation=50\n\t\t\t\tstrength=200\n\t\t\t}}\n")


def _war(first, second):
    return (f"\t\t\t\t{second}={{\n\t\t\t\t\twar_relation={{\n\t\t\t\t\t\tfirst=\"{first}\"\n"
            f"\t\t\t\t\t\tsecond=\"{second}\"\n\t\t\t\t\t\tstart_date=\"1939.9.1.1\"\n"
            f"\t\t\t\t\t}}\n\t\t\t\t}}\n")


def save_text() -> str:
    owners = {10: "SWE", 11: "SWE", 12: BIG, 13: BIG}
    states = "".join(f"\t{sid}={{\n\t\towner=\"{owner}\"\n\t}}\n" for sid, owner in owners.items())
    wars = "".join(_war("SWE", tag) for tag in (*SMALL, BIG))
    swe = ("\tSWE={\n\t\tcapital=10\n"
           f"\t\tdiplomacy={{\n\t\t\tactive_relations={{\n{wars}\t\t\t}}\n\t\t}}\n"
           f"\t\tunits={{\n{_division(1, 6, 1)}\t\t}}\n\t}}\n")
    others = "".join(f"\t{tag}={{\n\t\tcapital=1\n\t}}\n" for tag in SMALL)
    units = _division(10, 7, 2) + _division(11, 8, 2)
    big = f"\t{BIG}={{\n\t\tcapital=12\n\t\tunits={{\n{units}\t\t}}\n\t}}\n"
    return (
        'HOI4txt\ndate="1941.9.14.12"\n'
        "equipments={\n\tinfantry_equipment_1={\n\t\tid={ id=5 type=70 }\n\t}\n}\n"
        f"states={{\n{states}}}\n"
        "division_templates={\n"
        + "".join(f'\tdivision_template={{\n\t\tid={{ id={i} type=52 }}\n\t\tname="{n}"\n'
                  f'\t\tcountry="{c}"\n\t}}\n'
                  for i, n, c in ((1, "Infantry", "SWE"), (2, "Strelkovaya", BIG)))
        + "}\ncountries={\n" + swe + others + big + "}\n")


@pytest.fixture
def grid(tmp_path):
    return load_layer(write_grid_game(tmp_path / "game"))


def _read(tmp_path, grid, **kw):
    path = tmp_path / "save.hoi4"
    path.write_text(save_text(), encoding="utf-8")
    return W.read_world(path, "SWE", layer=grid, **kw)


def test_663_the_enemy_on_the_border_is_read_when_enemies_exceed_the_cap(tmp_path, grid):
    assert len(SMALL) + 1 > W.MAX_COUNTRIES                      # the cap does cut this save
    world = _read(tmp_path, grid)
    assert world.enemies == {*SMALL, BIG}
    assert BIG in world.countries, sorted(world.countries)
    assert len(world.countries[BIG].divisions) == 2
    assert len(world.countries) == W.MAX_COUNTRIES + 1           # still capped


def test_663_the_live_callers_alphabetical_war_list_does_not_push_it_out(tmp_path, grid):
    # live, `also` is the log's war list, sorted by tag: it named the 16 small ones first
    world = _read(tmp_path, grid, also=tuple(sorted((*SMALL, BIG))))
    assert BIG in world.countries, sorted(world.countries)


def test_663_without_a_map_the_enemy_holding_the_most_states_is_read_first(tmp_path):
    path = tmp_path / "save.hoi4"
    path.write_text(save_text(), encoding="utf-8")
    world = W.read_world(path, "SWE")
    assert BIG in world.countries, sorted(world.countries)


def test_663_the_person_and_the_reader_always_come_first():
    wanted = W._rank_wanted("GER", "HAI", ["AAA", "SOV", "GER", "AAA"], ["FRA", "SOV"], ["ITA", "SOV"], {})
    assert wanted == ["GER", "HAI", "SOV", "AAA", "FRA", "ITA"]
