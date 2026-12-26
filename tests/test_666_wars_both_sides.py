"""#666: a country's relations carry every war it is in, whichever block the save writes it in.

A save writes a ``war_relation`` once per pair, in the active_relations of the country listed
``first``. Rehearsal 10's 1941-09-14 save has 24 wars naming GER; GER is ``first`` in four, and
its diplomacy page listed only those four (no Britain, no France).
"""

from __future__ import annotations

from hoi4_harness import world as W
from hoi4_harness import world_full as F


def _war(first, second, first_cas, second_cas, instigator="yes"):
    return (f"\t\t\t\t{second}={{\n\t\t\t\t\tcached_sum=-50\n\t\t\t\t\twar_relation={{\n"
            f"\t\t\t\t\t\tfirst=\"{first}\"\n\t\t\t\t\t\tsecond=\"{second}\"\n"
            f"\t\t\t\t\t\tstart_date=\"1939.9.3.1\"\n\t\t\t\t\t\tfirst_was_instigator={instigator}\n"
            f"\t\t\t\t\t\tfirst_casualties={first_cas}\n\t\t\t\t\t\tsecond_casualties={second_cas}\n"
            "\t\t\t\t\t\twar_score_first_vs_second={\n"
            f"\t\t\t\t\t\t\tfirst=\"{first}\"\n\t\t\t\t\t\t\tsecond=\"{second}\"\n"
            "\t\t\t\t\t\t\tcasualties=12.5\n\t\t\t\t\t\t\tcaptured_provinces={\n1 2 3 \t\t\t\t\t\t\t}\n"
            "\t\t\t\t\t\t}\n"
            "\t\t\t\t\t\twar_score_second_vs_first={\n"
            f"\t\t\t\t\t\t\tfirst=\"{second}\"\n\t\t\t\t\t\t\tsecond=\"{first}\"\n"
            "\t\t\t\t\t\t\tcasualties=40\n\t\t\t\t\t\t}\n"
            "\t\t\t\t\t}\n\t\t\t\t}\n")


def _country(tag, wars=""):
    return (f"\t{tag}={{\n\t\tcapital=1\n\t\tdiplomacy={{\n\t\t\tactive_relations={{\n{wars}"
            "\t\t\t}\n\t\t}\n\t}\n")


def save_text() -> str:
    # GER declared on POL (written in GER's block); ENG's war on GER is written in ENG's block.
    return ('HOI4txt\ndate="1941.9.14.12"\n'
            'states={\n\t1={\n\t\towner="GER"\n\t}\n}\n'
            "countries={\n"
            + _country("GER", _war("GER", "POL", 1000, 9000))
            + _country("ENG", _war("ENG", "GER", 300, 700, instigator="no"))
            + _country("POL") + "}\n")


def test_666_read_wars_gives_each_side_its_own_view_of_one_war():
    wars = F.read_wars(save_text())
    assert set(wars) == {"GER", "POL", "ENG"}
    assert set(wars["GER"]) == {"POL", "ENG"}
    ours = wars["GER"]["ENG"]                       # GER is `second` here
    assert (ours["casualties_ours"], ours["casualties_theirs"]) == (700, 300)
    assert ours["instigator"] is True and wars["ENG"]["GER"]["instigator"] is False
    assert ours["score_ours"] == {"casualties": 40.0}
    assert wars["ENG"]["GER"]["score_ours"] == {"casualties": 12.5}
    assert wars["ENG"]["GER"]["since"] == "1939.9.3.1"


def test_666_the_own_relations_list_a_war_written_in_the_enemys_block(tmp_path):
    path = tmp_path / "save.hoi4"
    path.write_text(save_text(), encoding="utf-8")
    world = W.read_world(path, "GER")
    relations = world.countries["GER"].full.relations
    assert sorted(t for t, r in relations.items() if "war" in r) == ["ENG", "POL"]
    assert relations["ENG"]["war"]["casualties_ours"] == 700
    assert relations["POL"]["war"]["casualties_ours"] == 1000     # the own block's entry is kept
    assert relations["POL"]["opinion"] == -50
    # and the enemy's page has the war too, from its side
    assert world.countries["POL"].full.relations["GER"]["war"]["casualties_ours"] == 9000


def test_666_an_unclosed_block_ends_the_scan_without_an_error():
    assert F.read_wars('x={ war_relation={ first="GER" second="POL" ') == {}
