"""#939: view=state names any state's category, building slots and whether it is a demilitarised
zone, as hovering it shows; the header names the demilitarised zones on the map."""

from __future__ import annotations

import json
from types import SimpleNamespace

from hoi4_harness import hooks
from hoi4_harness import state_facts as SF
from hoi4_harness import world as W

CATEGORIES = "state_categories={\n\tcity = {\n\t\tlocal_building_slots = 6\n\t}\n\tmegalopolis = {\n" \
             "\t\tlocal_building_slots = 12\n\t\tcolor = { 0 0 0 }\n\t}\n}\n"
BUILDINGS = ("buildings = {\n\tarms_factory = {\n\t\tbase_cost = 7200\n\t\tshares_slots = yes\n\t}\n"
             "\tindustrial_complex = {\n\t\tshares_slots = yes\n\t}\n\tair_base = {\n\t\tprovincial = no\n"
             "\t\tmax_level = 10\n\t}\n}\n")


def _state(sid: int, owner: str, category: str, demil: str = "no", extra: int = 0,
           buildings=(("arms_factory", 5), ("industrial_complex", 3), ("air_base", 10))) -> str:
    b = "".join(f"\t\t\t{k}={{\n\t\t\t\tlevel={n}\n\t\t\t\tpartial_health=0\n\t\t\t}}\n"
                for k, n in buildings)
    ex = f"\t\textra_shared_slots={extra}\n" if extra else ""
    return (f"\t{sid}={{\n\t\tbuildings={{\n{b}\t\t}}\n\t\towner=\"{owner}\"\n\t\tresistance={{\n\t\t}}\n"
            f"\t\tdemilitarized={demil}\n\t\tis_border_conflict=no\n\t\tstate_category={category}\n{ex}"
            "\t\tvariables={\n\t\t\trandom={ 1 2 }\n\t\t}\n\t}\n")


def save() -> str:
    states = _state(64, "GER", "megalopolis", extra=2) + _state(42, "GER", "city", demil="yes",
                                                                 buildings=()) + _state(16, "FRA", "city")
    return f'HOI4txt\ndate="1936.3.1.12"\nstates={{\n{states}}}\ncountries={{\n\tGER={{\n\t}}\n}}\n'


def _index(tmp_path):
    cat, bld = tmp_path / "cat.txt", tmp_path / "bld.txt"
    cat.write_text(CATEGORIES, encoding="utf-8")
    bld.write_text(BUILDINGS, encoding="utf-8")
    files = {"common/state_category": [cat], "common/buildings": [bld]}
    return SimpleNamespace(playset=SimpleNamespace(layered=lambda folder, *a: files.get(folder, [])),
                           states={})


def _pic(tmp_path, me="GER"):
    path = tmp_path / "save.hoi4"
    path.write_text(save(), encoding="utf-8")
    world = W.World(date="1936.3.1", path=path, player=None)
    world.states = {64: W.StatePicture(64, "GER"), 42: W.StatePicture(42, "GER"),
                    16: W.StatePicture(16, "FRA")}
    return W.Picture(me=me, date="1936.3.1", own=[], contact={}, foreign={}, borders={}, world=world)


def _text(pic, sid, index) -> str:
    return json.dumps(W.query(pic, "state", str(sid), index), sort_keys=True, ensure_ascii=False)


def test_939_view_state_names_category_slots_and_use_of_a_foreign_state(tmp_path):
    out = _text(_pic(tmp_path), 16, _index(tmp_path))
    assert '"category": "city"' in out
    assert '"base": 6' in out and '"used": 8' in out and '"free_at_base": 0' in out
    assert '"demilitarized_zone": false' in out


def test_939_own_state_counts_extra_slots_and_only_shared_buildings(tmp_path):
    land = W.query(_pic(tmp_path), "state", "64", _index(tmp_path))["land"]
    assert land["category"] == "megalopolis"
    assert land["building_slots"]["base"] == 14 and land["building_slots"]["used"] == 8    # not air_base
    assert land["building_slots"]["free_at_base"] == 6
    assert "12 from the category + 2 added by script" in land["building_slots"]["note"]


def test_939_a_demilitarised_zone_is_on_the_state_view_and_in_the_header(tmp_path):
    pic = _pic(tmp_path, me="FRA")
    assert '"demilitarized_zone": true' in _text(pic, 42, _index(tmp_path))
    hooks.load()
    ctx = hooks.ViewContext(index=_index(tmp_path), tag="FRA", save_path=tmp_path / "save.hoi4")
    lines = SF._government(ctx)
    assert len(lines) == 1 and lines[0].startswith("- demilitarised zones on the map")
    assert "(42)" in lines[0] and "(16)" not in lines[0] and "(64)" not in lines[0]
    assert SF._government in hooks.GOVERNMENT
