"""#483: production_target wrote ``equipment_production_min_factories id = support_ship``, which 1.20
rejects (27 ``Malformed token: support_ship`` lines in rehearsal 8's error.log). support_ship is
refused with its reason, support and repair ships are targeted by hull, and every min_factories id
the harness generates is checked against the ids the install takes."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, hooks, production, steering
from hoi4_harness.identifiers import IdentifierIndex, Playset

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
needs_game = pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")

# The shapes of 1.20's support_ships.txt, repair_ships.txt, ship_hull_light.txt, plane_airframes.txt.
EQUIPMENT = """equipments = {
	ship_hull_light = { is_archetype = yes is_buildable = no type = screen_ship }
	ship_hull_light_1 = { archetype = ship_hull_light }
	support_ship_hull = { is_archetype = yes is_buildable = no type = support_ship }
	support_ship_1 = { archetype = support_ship_hull }
	repair_ship_hull = { is_archetype = yes is_buildable = no type = support_ship }
	repair_ship_1 = { archetype = repair_ship_hull }
	small_plane_airframe = { is_archetype = yes is_buildable = no type = fighter }
	small_plane_airframe_1 = { archetype = small_plane_airframe }
	cv_small_plane_airframe = { is_archetype = yes is_buildable = no type = fighter ai_type = cv_fighter }
	infantry_equipment = { is_archetype = yes is_buildable = no type = infantry }
	infantry_equipment_1 = { archetype = infantry_equipment }
}
duplicate_archetypes = {
	small_plane_cas_airframe = { archetype = small_plane_airframe type = cas }
}
"""
SCRIPT_ENUMS = """script_enum_operative_mission_type = { build_intel_network }
script_enum_equipment_category = {
	convoy
	infantry
	screen_ship
	fighter
	cas
	support_ship
	# a comment naming zeppelin
}
"""
EQUIPMENT_DOC = "\t\tai_type = <cv_fighter|cv_interceptor|cv_cas>\n"


def _game(tmp_path) -> Path:
    game = tmp_path / "game"
    for folder in ("country_tags", "units/equipment"):
        (game / "common" / folder).mkdir(parents=True)
    (game / "common" / "country_tags" / "t.txt").write_text('GER = "countries/Germany.txt"\n',
                                                            encoding="utf-8")
    (game / "common" / "units" / "equipment" / "a.txt").write_text(EQUIPMENT, encoding="utf-8")
    (game / "common" / "units" / "equipment" / "_documentation.md").write_text(EQUIPMENT_DOC,
                                                                               encoding="utf-8")
    (game / "common" / "script_enums.txt").write_text(SCRIPT_ENUMS, encoding="utf-8")
    return game


@pytest.fixture()
def game(tmp_path) -> Path:
    return _game(tmp_path)


@pytest.fixture()
def index(game) -> IdentifierIndex:
    return IdentifierIndex.build(Playset.from_paths(game))


def _compile(index, *equipment, factories=4):
    plan = {"rules": [{"id": "navy", "do": [
        {"name": "production_target", "arguments": {"equipment": e, "factories": factories}}
        for e in equipment]}]}
    return baked.compile_plan(plan, "GER", SimpleNamespace(index=index))


def test_483_support_ship_is_refused_with_its_reason(index):
    for said in ("support_ship", "support_ships", "Support_Ship"):
        with pytest.raises(hooks.OrderError) as err:
            production.production_target({"equipment": said, "factories": 3}, "GER", index)
        reason = str(err.value)
        assert "Malformed token" in reason and "support_ship_hull" in reason, said
    assert "support_ship" not in production.ROLES
    compiled = _compile(index, "support_ship")
    assert compiled.refused and "support_ship" in str(compiled.refused)
    assert "id = support_ship " not in "\n".join(compiled.files.values())


def test_483_support_and_repair_ships_are_targeted_by_hull(index):
    for said, hull in (("support_ship_hull", "support_ship_hull"), ("support_ship_1", "support_ship_hull"),
                       ("repair_ship_1", "repair_ship_hull")):
        assert production.target_id(said, index) == (hull, production.HULL)
    compiled = _compile(index, "support_ship_1")
    assert compiled.refused == []
    text = compiled.files[production.strategy_file("GER")]
    assert ("type = equipment_production_min_factories_archetype id = support_ship_hull value = 4"
            in text)


def test_483_the_band_file_has_no_rejected_type_id(index):
    text = "\n".join(production.band_text(index, "GER", {"rules": []}))
    pairs = production.strategy_ids(text)
    type_ids = {i for t, i in pairs if t == production.TYPE_STRATEGY}
    assert "support_ship" not in type_ids and type_ids <= set(production.ROLES)
    assert not type_ids & production.MALFORMED_TYPE_IDS
    assert (production.ARCHETYPE_STRATEGY, "support_ship_hull") in pairs


def test_483_install_ids_are_read_from_the_files(game, index):
    ids = production.install_strategy_ids(game)
    assert ids[production.TYPE_STRATEGY] == {"convoy", "infantry", "screen_ship", "fighter", "cas",
                                             "cv_fighter", "cv_interceptor", "cv_cas"}
    assert ids[production.ARCHETYPE_STRATEGY] == {
        "ship_hull_light", "support_ship_hull", "repair_ship_hull", "small_plane_airframe",
        "cv_small_plane_airframe", "infantry_equipment", "small_plane_cas_airframe"}
    # the check the install test runs, on the fixture: a file still naming support_ship fails it
    bad = "ai_strategy = { type = equipment_production_min_factories id = support_ship value = 1 }"
    assert _unaccepted(bad, ids) == {(production.TYPE_STRATEGY, "support_ship")}


def _unaccepted(text: str, ids: dict[str, set[str]]) -> set[tuple[str, str]]:
    return {(t, i) for t, i in production.strategy_ids(text) if i not in ids[t]}


@needs_game
def test_483_every_generated_min_factories_id_is_one_the_install_takes(tmp_path):
    ids = production.install_strategy_ids(INSTALL)
    types = ids[production.TYPE_STRATEGY]
    assert "support_ship" not in types
    assert {"convoy", "fighter", "cas", "screen_ship", "submarine", "cv_fighter",
            "cv_naval_bomber"} <= types
    assert {"ship_hull_light", "support_ship_hull", "infantry_equipment",
            "medium_tank_destroyer_chassis"} <= ids[production.ARCHETYPE_STRATEGY]
    # the reader agrees with the game's own files: every id vanilla uses with either strategy
    vanilla = "\n".join(p.read_text(encoding="utf-8-sig", errors="replace")
                        for p in sorted((INSTALL / "common" / "ai_strategy").glob("*.txt")))
    vanilla_pairs = production.strategy_ids(" ".join(vanilla.split()))
    assert len(vanilla_pairs) >= 10 and _unaccepted(" ".join(vanilla.split()), ids) == set()

    channel = baked.offline_channel(INSTALL, "GER")
    # the live band file (every family, hull and role) and a launch plan naming every role
    bands = "\n".join(production.band_text(channel.index, "GER", {"rules": []}))
    plan = {"rules": [{"id": "all", "do": [
        {"name": "production_target", "arguments": {"equipment": role, "factories": 3}}
        for role in production.ROLES]}]}
    compiled = baked.compile_plan(plan, "GER", SimpleNamespace(index=channel.index))
    assert compiled.refused == []
    launch = compiled.files[production.strategy_file("GER")]
    generated = production.strategy_ids(bands) | production.strategy_ids(launch)
    assert {i for t, i in generated if t == production.TYPE_STRATEGY} == set(production.ROLES)
    assert _unaccepted(bands, ids) == set() and _unaccepted(launch, ids) == set()
    # steer_production kind=min_factories writes the same type strategy over steering.EQUIPMENT
    assert set(steering.EQUIPMENT) <= types
