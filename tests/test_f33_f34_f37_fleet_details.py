"""F33, F37 and F34: task force orders, ships refitting and the pride of the fleet, as the model is
shown them (views ``task_force_orders`` and ``pride_of_the_fleet``, through hooks.VIEWS).

The save is synthetic, in the layout of the rig's 1.20 autosave of 1944-12 (fleet_details.py's
docstring): ``units.fleet.task_force`` with ``mission.navy_engagement_rule``, a detached task force
``refitting`` with ``refit_equipment_variant`` and the ship's ``refit_production_line``, the
design blocks (``type=70``), the production line (``type=71``) and ``pride_of_the_fleet``."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import hooks


def _ship(ident: int, kind: str, design: int, line: int | None = None) -> str:
    refit = f"\t\t\t\t\t\trefit_production_line={{ id={line} type=71 }}\n" if line else ""
    return (f"\t\t\t\t\tship={{\n\t\t\t\t\t\tid={{ id={ident} type=51 }}\n\t\t\t\t\t\tdefinition={kind}\n"
            "\t\t\t\t\t\tequipment={\n\t\t\t\t\t\t\tequipment={\n"
            f"\t\t\t\t\t\t\t\tid={{ id={design} type=70 }}\n\t\t\t\t\t\t\t\tamount=1\n"
            "\t\t\t\t\t\t\t}\n\t\t\t\t\t\t}\n" + refit + "\t\t\t\t\t}\n")


def _tf(name: str, rule: int, ships: str, extra: str = "") -> str:
    return (f"\t\t\t\ttask_force={{\n\t\t\t\t\tname=\"{name}\"\n\t\t\t\t\tmission={{\n"
            f"\t\t\t\t\t\tmission=0\n\t\t\t\t\t\tnavy_engagement_rule={rule}\n\t\t\t\t\t}}\n"
            "\t\t\t\t\trepair_mode=5\n" + ships + extra + "\t\t\t\t}\n")


def _country(tag: str, fleets: str, pride: str) -> str:
    return (f"\t{tag}={{\n\t\tstability=0.5\n" + pride
            + "\t\tunits={\n\t\t\tfleet={\n\t\t\t\tname=\"" + tag + " Fleet 1\"\n" + fleets
            + "\t\t\t}\n\t\t}\n\t}\n")


DESIGNS = ("\tship_hull_light_2={\n\t\tid={ id=7488 type=70 }\n\t\tname=\"Basic Destroyer\"\n\t}\n"
           "\tship_hull_carrier_1={\n\t\tid={ id=1437 type=70 }\n\t\tname=\"Courageous Class\"\n\t}\n"
           "\tship_hull_light_1={\n\t\tid={ id=7000 type=70 }\n\t\tname=\"Early Destroyer\"\n\t}\n")
LINE = ("\t\t\tline={\n\t\t\t\tid={ id=21 type=71 }\n\t\t\t\tproduced=880.5\n\t\t\t\tactive_factories=1\n"
        "\t\t\t\tcost=1017.5\n\t\t\t}\n")
CAN = _country("CAN",
               _tf("Dominion of Canada Task force 2", 1, _ship(1, "destroyer", 7000))
               + _tf("HMCS St. Laurent - (Detached)", 0, _ship(2, "destroyer", 7000, 21),
                     "\t\t\t\t\tdetached_activity=refitting\n"
                     "\t\t\t\t\trefit_equipment_variant={ id=7488 type=70 }\n"),
               "\t\tpride_of_the_fleet={ id=3 type=51 }\n"
               "\t\tpride_of_the_fleet_date_lost=\"1942.11.24.18\"\n")
CAN = CAN.replace("\t\tunits={\n\t\t\tfleet={\n\t\t\t\tname=\"CAN Fleet 1\"\n",
                  "\t\tunits={\n\t\t\tfleet={\n\t\t\t\tname=\"CAN Fleet 1\"\n"
                  + _tf("Dominion of Canada Task force 1", 4, _ship(3, "carrier", 1437)), 1)
ENG = _country("ENG", _tf("United Kingdom Task force 30", 2, _ship(9, "battleship", 7000)),
               "\t\tpride_of_the_fleet_date_lost=\"1.1.1.1\"\n")
SAVE = ('HOI4txt\ndate="1944.12.1.12"\n' + DESIGNS + "countries={\n" + CAN + ENG + "}\n"
        "production={\n" + LINE + "}\n")


def _ask(tmp_path, view: str, tag: str = "CAN", ident: str | None = None) -> dict:
    path = tmp_path / "autosave.hoi4"
    path.write_text(SAVE, encoding="utf-8")
    hooks.load()
    return hooks.VIEWS[view].fn(hooks.ViewContext(SimpleNamespace(states={}), tag, tag, path, None), ident)


def test_f33_task_forces_show_their_mission_and_engagement_rule(tmp_path):
    out = _ask(tmp_path, "task_force_orders")
    rules = {r["task_force"]: r["engagement_rule"] for r in out["task_forces"]}
    assert rules == {"Dominion of Canada Task force 1": "Always Engage",
                     "Dominion of Canada Task force 2": "Engage At Low Risk"}
    assert all(r["mission"] == "hold" and r["fleet"] == "CAN Fleet 1" for r in out["task_forces"])
    assert "repair rule and the carrier defensive stance are not read" in out["note"]
    assert "United Kingdom" not in str(out)          # another country's task forces are not ours


def test_f37_a_ship_refitting_shows_the_new_design_and_the_progress(tmp_path):
    out = _ask(tmp_path, "task_force_orders")
    assert out["refits"] == [{"ship": "HMCS St. Laurent", "class": "destroyer", "status": "refitting",
                              "new_design": "Basic Destroyer", "progress": "87%"}]


def test_f34_the_pride_of_the_fleet_and_when_the_last_was_lost(tmp_path):
    out = _ask(tmp_path, "pride_of_the_fleet")
    assert out["ship"] == {"class": "carrier", "design": "Courageous Class",
                           "task_force": "Dominion of Canada Task force 1"}
    assert out["last_lost"] == "1942.11.24"
    eng = _ask(tmp_path, "pride_of_the_fleet", "ENG")
    assert eng["ship"] == "none chosen" and eng["last_lost"] is None


def test_f33_f34_another_country_is_refused(tmp_path):
    assert "error" in _ask(tmp_path, "task_force_orders", ident="ENG")
    assert "error" in _ask(tmp_path, "pride_of_the_fleet", ident="ENG")
