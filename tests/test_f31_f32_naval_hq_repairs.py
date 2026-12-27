"""F31 and F32: the naval headquarters roster and the naval repair queue as the model is shown them.

F31: view ``naval_headquarters``: where each of our headquarters stands, its admiral, the task forces
it commands and its reach; never another country's roster.
F32: view ``ship_repairs``: each naval base's dockyard repair priority and the ships repairing there.

The save is synthetic, in the layout of the rig's 1.20 autosave of 1944-12
(``countries.<TAG>.naval_headquarter_status.buildings``, ``strategic_navy.naval_base.<province>``,
``units.fleet.task_force``, ``navy_leader.naval_headquarter``; naval_hq.py's docstring)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from hoi4_harness import hooks


def _ship(ident: int, kind: str, strength: float) -> str:
    return (f"\t\t\t\t\tship={{\n\t\t\t\t\t\tid={{ id={ident} type=51 }}\n\t\t\t\t\t\tdefinition={kind}\n"
            f"\t\t\t\t\t\torganisation=40\n\t\t\t\t\t\tstrength={strength}\n\t\t\t\t\t}}\n")


def _country(tag: str, hq: int, province: int, admiral_char: int, ships: str, bases: str) -> str:
    return (f"\t{tag}={{\n\t\tstability=0.5\n"
            "\t\tnaval_headquarter_status={\n\t\t\tbuildings={\n\t\t\t\t{\n"
            f"\t\t\t\t\tid={{ id={hq} type=4713 }}\n\t\t\t\t\tbuilding=naval_headquarters\n"
            f"\t\t\t\t\tprovince={province}\n\t\t\t\t\tnavy_leader_building_module={{\n"
            f"\t\t\t\t\t\tcharacter={{ id={admiral_char} type=73 }}\n\t\t\t\t\t\texperience=0.37285\n"
            "\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n"
            "\t\tstrategic_navy={\n\t\t\tnaval_base={\n" + bases + "\t\t\t}\n\t\t}\n"
            "\t\tunits={\n\t\t\tfleet={\n\t\t\t\tid={ id=19237 type=61 }\n"
            f"\t\t\t\tname=\"{tag} Fleet 1\"\n\t\t\t\ttask_force={{\n\t\t\t\t\tid={{ id=7331 type=61 }}\n"
            f"\t\t\t\t\tname=\"{tag} Task force 6\"\n\t\t\t\t\tlocation={province}\n"
            f"\t\t\t\t\tlogical_country=\"{tag}\"\n" + ships
            + f"\t\t\t\t\tnaval_headquarter={{\n\t\t\t\t\t\t{{ id={hq} type=4713 }}\n\t\t\t\t\t}}\n"
            "\t\t\t\t}\n"
            # a second task force under no headquarters: not on the roster
            "\t\t\t\ttask_force={\n\t\t\t\t\tid={ id=7332 type=61 }\n"
            f"\t\t\t\t\tname=\"{tag} Raiders\"\n\t\t\t\t\tlocation={province}\n"
            f"\t\t\t\t\tlogical_country=\"{tag}\"\n" + _ship(9000 + hq % 100, "submarine", 90)
            + "\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n")


def _admiral(char: int, hq: int, name: str) -> str:
    return (f"\t{char}={{\n\t\tname=\"{name}\"\n\t\tnavy_leader={{\n\t\t\tname=\"{name}\"\n\t\t\tskill=4\n"
            f"\t\t\tnaval_headquarter={{\n\t\t\t\tid={hq}\n\t\t\t\ttype=4713\n\t\t\t}}\n\t\t}}\n\t}}\n")


BASES_GER = ("\t\t\t\t241={\n\t\t\t\t\tships_in_repair={\n\t\t\t\t\t\t{ id=601 type=51 }\n\t\t\t\t\t}\n"
             "\t\t\t\t\tpriority=3\n\t\t\t\t}\n\t\t\t\t6325={\n\t\t\t\t\tpriority=0\n\t\t\t\t}\n"
             "\t\t\t\t6389={\n\t\t\t\t}\n")
SAVE = ('HOI4txt\ndate="1944.12.1.12"\ncountries={\n'
        + _country("GER", 170168, 241, 1856,
                   _ship(601, "light_cruiser", 23.75) + _ship(602, "destroyer", 100), BASES_GER)
        + _country("ENG", 1013, 11374, 1900, _ship(700, "battleship", 55), "\t\t\t\t11374={\n\t\t\t\t}\n")
        + "}\ncharacters={\n" + _admiral(1856, 170168, "Erich Raeder")
        + _admiral(1900, 1013, "James Fownes Somerville") + "}\n")


def _ctx(tmp_path, tag: str = "GER"):
    path = tmp_path / "autosave.hoi4"
    path.write_text(SAVE, encoding="utf-8")
    states = {64: SimpleNamespace(id=64, name="Pommern", provinces=[241, 6389]),
              59: SimpleNamespace(id=59, name="Schleswig-Holstein", provinces=[6325])}
    return hooks.ViewContext(SimpleNamespace(states=states), tag, tag, path, None)


def _ask(ctx, name: str, ident: str | None = None) -> dict:
    hooks.load()
    out = hooks.VIEWS[name].fn(ctx, ident)
    json.dumps(out)                    # what the model is sent
    return out


def test_f31_the_roster_names_where_the_headquarters_stands_its_admiral_and_its_task_forces(tmp_path):
    out = _ask(_ctx(tmp_path), "naval_headquarters")
    assert out["view"] == "naval_headquarters" and out["as_of"] == "1944.12.1.12"
    (hq,) = out["headquarters"]
    assert hq == {"province": 241, "state": "Pommern (64)", "admiral": "Erich Raeder",
                  "task_forces": ["GER Fleet 1 / GER Task force 6"], "admiral_experience": 0.37}
    assert "two steps of strategic regions" in out["reach"]
    assert "Somerville" not in json.dumps(out)          # another country's roster stays off
    assert "Raiders" not in json.dumps(out)             # a task force under no headquarters


def test_f31_another_country_is_refused(tmp_path):
    assert "not on your screens" in _ask(_ctx(tmp_path), "naval_headquarters", "ENG")["error"]


def test_f32_the_repair_queue_lists_each_bases_priority_and_the_ships_repairing(tmp_path):
    out = _ask(_ctx(tmp_path), "ship_repairs")
    assert out["view"] == "ship_repairs" and out["ships_in_repair"] == 1
    assert out["bases_repairing"] == [{
        "province": 241, "state": "Pommern (64)", "priority": "high",
        "ships_in_repair": ["light cruiser of GER Task force 6, strength 23.8"]}]
    assert out["other_bases"] == ["province 6325 (Schleswig-Holstein (59)): never repair",
                                  "province 6389 (Pommern (64)): default (the save does not write it)"]
    assert "battleship" not in json.dumps(out)
    assert "error" in _ask(_ctx(tmp_path), "ship_repairs", "ENG")
