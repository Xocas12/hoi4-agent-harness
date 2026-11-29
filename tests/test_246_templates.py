"""#246 item 12: the country's own templates (battalions, width, divisions on each) and its army,
navy and air experience are read from the save and shown; a big unspent army pool is flagged."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import templates as TP

SAVE = """division_templates={
\tdivision_template={
\t\tid={ id=1 type=52 }
\t\tname="Infanterie-Division"
\t\tcountry="GER"
\t\tregiments={
\t\t\tinfantry={ x=0 y=0 }
\t\t\tinfantry={ x=0 y=1 }
\t\t\tinfantry={ x=0 y=2 }
\t\t\tartillery_brigade={ x=1 y=0 }
\t\t\tanti_tank_brigade={ x=1 y=1 }
\t\t}
\t\tsupport={
\t\t\tengineer={ x=0 y=0 }
\t\t\trecon={ x=0 y=1 }
\t\t}
\t}
\tdivision_template={
\t\tid={ id=2 type=52 }
\t\tname="Old Cavalry"
\t\tobsolete=yes
\t\tcountry="GER"
\t\tregiments={
\t\t\tcavalry={ x=0 y=0 }
\t\t}
\t}
\tdivision_template={
\t\tid={ id=3 type=52 }
\t\tname="Citizen Militia"
\t\tcountry="SWI"
\t\tregiments={
\t\t\tmilitia={ x=0 y=0 }
\t\t}
\t}
}
"""


def test_widths_follow_the_install():
    assert TP.sub_unit_width("infantry") == 2
    assert TP.sub_unit_width("artillery_brigade") == 3
    assert TP.sub_unit_width("mot_anti_air_brigade") == 1
    assert TP.sub_unit_width("medium_armor") == 2


def test_read_own_keeps_to_the_country():
    own = TP.read_own(SAVE, "GER")
    assert [t.name for t in own] == ["Infanterie-Division", "Old Cavalry"]
    inf = own[0]
    assert inf.battalions == {"infantry": 3, "artillery_brigade": 1, "anti_tank_brigade": 1}
    assert inf.support == ["engineer", "recon"]
    assert inf.width == 3 * 2 + 3 + 1 and inf.size == 5
    assert own[1].obsolete


def test_xp_from_experience_status():
    block = {"experience_status": {"army_experience": "61.4", "navy_experience": "3.2",
                                   "air_experience": "18.0"}}
    assert TP.read_xp(block) == {"army": 61.4, "navy": 3.2, "air": 18.0}
    assert TP.read_xp({}) == {}


def test_brief_lines_count_divisions_and_flag_idle_army_xp():
    own = TP.read_own(SAVE, "GER")
    divs = [SimpleNamespace(template="Infanterie-Division")] * 12 + [SimpleNamespace(template="Old Cavalry")]
    TP.count_divisions(own, divs)
    lines = TP.brief_lines(own, {"army": 61.4, "navy": 3.0, "air": 18.0})
    assert lines[0].startswith('  Templates in use: "Infanterie-Division" x12: width 10, 3 infantry')
    assert "Old Cavalry" not in lines[0]           # obsolete: not offered as a template in use
    assert "army 61 is unspent" in lines[1]
    quiet = TP.brief_lines(own, {"army": 12.0})
    assert "unspent" not in quiet[1]


def test_view_lists_every_own_template():
    own = TP.count_divisions(TP.read_own(SAVE, "GER"), [SimpleNamespace(template="Infanterie-Division")])
    data = TP.view(own, {"army": 5.0})
    assert data["count"] == 2 and data["templates"][0]["name"] == "Infanterie-Division"
    assert data["templates"][1]["obsolete"] is True
    assert data["experience"] == {"army": 5.0}
