"""A34 and A35: planes in reserve and air wings with no mission or region wake the model, as the
alert strip's "Available planes in reserves" and "Air wings with no mission or region assigned".
Hand-written saves in the 1.20 layout (top-level ``equipments``, the country's
``production.equipments`` stockpile, ``strategic_air`` wing pools)."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import air_idle_alert as A
from hoi4_harness import alerts


def save(date: str, planes: int, wings: str) -> str:
    return (
        'HOI4txt\nplayer="GER"\n'
        f'date="{date}"\n'
        "equipments={\n"
        "\tinfantry_equipment_1={\n\t\tid={ id=5 type=70 }\n\t}\n"
        "\tsmall_plane_airframe_1={\n\t\tid={ id=9 type=70 }\n\t}\n"
        "}\n"
        "countries={\n"
        "\tGER={\n"
        "\t\tproduction={\n"
        "\t\t\tequipments={\n"
        "\t\t\t\tequipment={\n\t\t\t\t\tid={ id=5 type=70 }\n\t\t\t\t\tamount=4000\n\t\t\t\t}\n"
        f"\t\t\t\tequipment={{\n\t\t\t\t\tid={{ id=9 type=70 }}\n\t\t\t\t\tamount={planes}\n\t\t\t\t}}\n"
        "\t\t\t}\n"
        "\t\t}\n"
        "\t}\n"
        "}\n"
        "strategic_air={\n"
        "\tGER={\n"
        "\t\tair_wing_pool={\n"
        "\t\t\tdefinition=fighter\n"
        "\t\t\tair_base={ id=40 type=65 }\n"
        f"{wings}"
        "\t\t}\n"
        "\t}\n"
        "}\n")


FLYING = ("\t\t\tair_wings={\n\t\t\t\tcount=100\n\t\t\t\tmission={ type=1 active=yes "
          "executing_mission=air_superiority strategic_region=9 }\n\t\t\t\tname=\"JG 1\"\n\t\t\t}\n")
IDLE = ("\t\t\tair_wings={\n\t\t\t\tcount=50\n\t\t\t\tmission={ type=0 active=no }\n"
        "\t\t\t\tname=\"JG 2\"\n\t\t\t}\n")


def ctx(text):
    return SimpleNamespace(tag="GER", save_text=text, index=None)


def test_a34_planes_in_the_stockpile_are_read_and_only_planes():
    assert A.reserve_planes(save("1940.5.1.12", 120, FLYING), "GER") == {"small_plane_airframe_1": 120}
    assert A.reserve_planes(save("1940.5.1.12", 0, FLYING), "GER") == {}


def test_a34_planes_newly_in_reserve_wake_the_model_with_the_strip_words():
    before, after = ctx(save("1940.5.1.12", 0, FLYING)), ctx(save("1940.6.1.12", 120, FLYING))
    got = [a for a in A.detect(before, after) if a.kind == "air_reserve_unused"]
    assert len(got) == 1 and got[0].severity == alerts.WAKE
    line = got[0].line()
    assert "Available planes in reserves" in line and "small_plane_airframe_1" in line
    assert "120" in line and "1940-06-01" in line                       # the save's date
    assert not [a for a in A.detect(after, after) if a.kind == "air_reserve_unused"]


def test_a35_a_wing_with_no_mission_or_region_is_idle():
    idle = A.idle_wings(save("1940.5.1.12", 0, FLYING + IDLE), "GER")
    assert [k[0] for k in idle] == ["JG 2"]


def test_a35_a_wing_newly_idle_wakes_the_model_once():
    before = ctx(save("1940.5.1.12", 0, FLYING))
    after = ctx(save("1940.6.1.12", 0, FLYING + IDLE))
    got = [a for a in A.detect(before, after) if a.kind == "air_wings_unassigned"]
    assert len(got) == 1 and got[0].severity == alerts.WAKE
    line = got[0].line()
    assert "Air wings with no mission or region assigned" in line and "JG 2" in line
    assert "1940-06-01" in line
    assert not [a for a in A.detect(after, after) if a.kind == "air_wings_unassigned"]


def test_a34_a35_the_detector_is_registered_through_the_plugin_list():
    from hoi4_harness import hooks

    assert "air_idle_alert" in hooks.PLUGINS
    names = [name for name, _fn in alerts._detectors]
    assert "air_idle_alert.detect" in names
