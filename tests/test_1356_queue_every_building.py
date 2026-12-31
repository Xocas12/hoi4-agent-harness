"""#1356: queue_construction and queue_province_building take every building a person can queue on
the construction screen, under the screen's own checks, while the game runs; advice names only
orders that work live."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import construction_rules as cr
from hoi4_harness.actions import catalog
from hoi4_harness.adapters.console import BUILDING_IDS, construction_names, province_names

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
SRC = Path(__file__).resolve().parents[1] / "src" / "hoi4_harness"

BUILDINGS_TXT = """buildings = {
\tarms_factory = { base_cost = 7200 level_cap = { shares_slots = yes } }
\tnuclear_reactor = {
\t\thide_if_missing_tech = yes
\t\tbase_cost = 30000
\t\tlevel_cap = { state_max = 1 shares_slots = yes group_by = reactors }
\t}
\trocket_site = { base_cost = 6400 disabled_in_dmz = yes level_cap = { state_max = 3 shares_slots = yes } }
\tnaval_base = { base_cost = 5000 only_costal = yes level_cap = { province_max = 10 } }
\tnaval_supply_hub = {
\t\tbase_cost = 12500 only_costal = yes disabled_in_dmz = yes
\t\tbuilding_prerequisite = { building_dependency = { building = naval_base level = 8 } }
\t\tlevel_cap = { province_max = 1 }
\t}
\tmega_gun_emplacement = { dlc_allowed = { has_dlc = Gotterdammerung } base_cost = 20000
\t\tlevel_cap = { state_max = 1 shares_slots = yes } }
\tdam = { base_cost = 20000 is_buildable = no level_cap = { province_max = 1 } }
\trail_way = { base_cost = 170 level_cap = { province_max = 1 } }
}
"""
TECH_TXT = """technologies = {
\tnuclear_reactor = { enable_building = { building = nuclear_reactor level = 1 } }
\texperimental_rockets = { enable_building = { building = rocket_site level = 3 } }
}
"""
PROJECT_TXT = """sp_nuclear_reactor = {
\tproject_output = { country_effects = { set_technology = { nuclear_reactor = 1 popup = no } } }
}
"""


class _Playset:
    def __init__(self, root: Path):
        self.root = root

    def layered(self, folder: str):
        return sorted((self.root / folder).glob("*.txt"))


@pytest.fixture
def index(tmp_path):
    for folder, text in (("common/buildings", BUILDINGS_TXT),
                         ("common/technologies", TECH_TXT),
                         ("common/special_projects/projects", PROJECT_TXT)):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "x.txt").write_text(text, encoding="utf-8")
    return SimpleNamespace(playset=_Playset(tmp_path))


def test_1356_the_rules_come_from_the_loaded_files(index):
    rules = cr.rules(index)
    reactor = rules["nuclear_reactor"]
    assert not reactor.provincial and reactor.techs == ("nuclear_reactor",)
    assert reactor.projects == {"nuclear_reactor": ("sp_nuclear_reactor",)}
    assert rules["rocket_site"].dmz and rules["naval_supply_hub"].prerequisite == ("naval_base", 8)
    assert rules["mega_gun_emplacement"].dlc == "has_dlc = Gotterdammerung"
    assert cr.state_buildings(index) == ["arms_factory", "nuclear_reactor", "rocket_site",
                                         "mega_gun_emplacement"]
    assert "dam" not in cr.province_buildings(index)


def test_1356_each_screen_check_is_its_own_logged_clause_and_the_build_is_never_instant(index):
    rule = cr.rules(index)["nuclear_reactor"]
    body = cr.guarded_build(rule, "USA")
    labels = [label for label, _ in cr.clauses(rule, "USA")]
    assert labels == ["owner", "control", "tech", "slot"]
    for label in labels:
        assert f'log = "LLMB|v5|build|USA|nuclear_reactor|{label}"' in body
    assert "USA = { has_tech = nuclear_reactor }" in body
    assert ("free_building_slots = { building = nuclear_reactor size > 0 "
            "include_constructions = yes }") in body
    assert body.endswith("else = { add_building_construction = { type = nuclear_reactor level = 1 "
                         "instant_build = no } }")
    hub_rule = cr.rules(index)["naval_supply_hub"]
    hub = cr.guarded_build(hub_rule, "USA", 3878, ' log = "m"')
    assert [k for k, _ in cr.clauses(hub_rule, "USA", 3878)] == [
        "owner", "control", "dmz", "coast", "prerequisite", "slot"]
    assert "building = naval_base level > 7" in hub
    assert "province = 3878 instant_build = no } log" in hub


def test_1356_a_failed_clause_reaches_the_model_naming_it(index):
    cr.bind(index)
    note = cr.news("[x] LLMB|v5|build|USA|nuclear_reactor|tech", "USA")
    assert note == ("the construction screen refused nuclear_reactor: it needs the technology "
                    "nuclear_reactor (from the special project sp_nuclear_reactor)")
    assert "no free slot" in cr.news("LLMB|v5|build|USA|rocket_site|slot", "USA")
    assert "level 8 naval_base" in cr.news("LLMB|v5|build|USA|naval_supply_hub|prerequisite",
                                           "USA")
    assert cr.news("LLMB|v5|build|GER|rocket_site|slot", "USA") is None


def test_1356_the_news_parser_is_registered():
    from hoi4_harness import hooks

    hooks.load()
    assert any(getattr(fn, "__module__", "") == cr.__name__ for fn in hooks.NEWS)


def test_1356_the_names_offered_are_the_harness_ones_then_the_playset_ones(index):
    assert construction_names(index)[:len(BUILDING_IDS)] == list(BUILDING_IDS)
    assert "nuclear_reactor" in construction_names(index)
    assert "rocket_site" in construction_names(index) and "dam" not in construction_names(index)
    assert "naval_supply_hub" in province_names(index) and "rail_way" not in province_names(index)


VANILLA_STATE = ["stronghold_network", "fuel_silo", "mega_gun_emplacement", "rocket_site",
                 "nuclear_reactor", "nuclear_reactor_heavy_water", "commercial_nuclear_reactor"]
VANILLA_PROVINCE = ["naval_supply_hub", "naval_headquarters", "naval_facility",
                    "nuclear_facility", "air_facility", "land_facility"]


def test_1356_the_order_schemas_take_the_new_buildings_and_keep_the_old_numbers():
    assert catalog.BUILDINGS[:11] == ["civilian_factory", "military_factory", "dockyard",
                                      "infrastructure", "air_base", "anti_air", "radar",
                                      "fortification", "synthetic_refinery",
                                      "energy_infrastructure", "industrial_infrastructure"]
    assert catalog.BUILDINGS[11:] == VANILLA_STATE
    assert catalog.PROVINCE_BUILDINGS[4:] == VANILLA_PROVINCE
    spec = catalog.get("queue_construction")
    assert "sp_nuclear_reactor" in spec.description and "runs" in spec.description


@pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")
def test_1356_every_vanilla_building_a_person_queues_compiles_through_the_order():
    from hoi4_harness import baked, mb_ops

    channel = baked.offline_channel(INSTALL, "USA")
    index = channel.index
    states = cr.state_buildings(index)
    assert set(VANILLA_STATE) <= set(states)
    assert set(VANILLA_PROVINCE) <= set(cr.province_buildings(index))
    taken = set(BUILDING_IDS.values())
    for building in [b for b in states if b not in taken] + list(BUILDING_IDS):
        got = baked.compile_order("USA", {"name": "queue_construction", "arguments": {
            "building": building, "state": "358", "count": 1}}, channel)
        assert got.get("accepted"), (building, got)
        line = got["lines"][0]
        assert "instant_build = no" in line and '|slot"' in line, building
    # a coastal province that is its state's first, so the naval buildings and the one-per-state
    # facilities all take it
    coastal = cr.coastal_provinces(index)
    first = next(min(int(p) for p in s.provinces) for s in index.states.values()
                 if s.provinces and min(int(p) for p in s.provinces) in coastal)
    for building in VANILLA_PROVINCE:
        got = baked.compile_order("USA", {"name": "queue_province_building", "arguments": {
            "building": building, "province": first, "count": 1}}, channel)
        assert got.get("accepted"), (building, got)
    reactor = baked.compile_order("USA", {"name": "queue_construction", "arguments": {
        "building": "nuclear_reactor_heavy_water", "state": "358"}}, channel)["lines"][0]
    assert "USA = { has_tech = nuclear_reactor_heavy_water }" in reactor
    tables = mb_ops.Tables.from_index(index)
    assert list(tables.buildings[:len(catalog.BUILDINGS)]) == list(catalog.BUILDINGS)


@pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")
def test_1356_the_province_table_holds_only_what_the_screen_offers_there():
    """The live table writes one leaf per province and building: a coastal-only building is
    refused (no leaf) in a province without a coast, and a one-per-state facility is queued in
    its state's first province only, so the table stays near its old size (#1363 measured SOV's
    op 24 at 11.08 MB with every province, 5.06 MB like this, 4.89 MB before #1356)."""
    from hoi4_harness import baked

    channel = baked.offline_channel(INSTALL, "USA")
    index = channel.index
    coastal = cr.coastal_provinces(index)
    assert coastal and len(coastal) < 4000          # 2362 coastal land provinces in 1.20

    def order(building, province):
        return baked.compile_order("USA", {"name": "queue_province_building", "arguments": {
            "building": building, "province": province, "count": 1}}, channel)

    state = next(s for s in index.states.values()
                 if len(s.provinces) > 1 and not set(map(int, s.provinces)) & coastal)
    inland = sorted(int(p) for p in state.provinces)
    got = order("naval_base", inland[0])
    assert not got.get("accepted") and "coastal province" in str(got), got
    assert order("bunker", inland[1]).get("accepted")
    got = order("air_facility", inland[1])
    assert not got.get("accepted") and f"province {inland[0]}" in str(got), got
    line = order("air_facility", inland[0])["lines"][0]
    assert "instant_build = no" in line and '|slot"' in line
    # a province known coastal from the map needs no coast clause in the effect
    port = next(p for p in sorted(coastal))
    holder = next(s for s in index.states.values() if str(port) in s.provinces)
    assert holder is not None
    assert '|coast"' not in order("naval_base", port)["lines"][0]


# --- advice names only orders that work while the game runs ----------------------------------

#: A sentence that sends the model to an order: "use X", "with X", "Build one with X", "order X".
_ADVICE = r"\b(?:use|using|with|through|order|try|call)\s+`?{name}\b"
#: Words that say the order waits for the next launch, which makes naming it honest.
_HONEST = re.compile(r"next launch|before launch|launch plan|plan install|at launch|not live",
                     re.I)


def _hidden_live() -> list[str]:
    from hoi4_harness import hooks, live_routes

    hooks.load()
    return sorted(k for k, v in live_routes.routes().items()
                  if isinstance(v, live_routes.Hidden) and "command" not in v.reason)


def advice_naming_hidden(root: Path, hidden: list[str]) -> list[str]:
    found = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            text = node.value
            if _HONEST.search(text):
                continue
            for name in hidden:
                if re.search(_ADVICE.format(name=re.escape(name)), text):
                    found.append(f"{path.name}:{node.lineno} {name}: {text[:120]!r}")
    return found


def test_1356_construction_level_target_is_hidden_live_and_in_the_checked_set():
    assert "construction_level_target" in _hidden_live()


def test_1356_no_advice_sends_the_model_to_an_order_hidden_while_the_game_runs():
    assert advice_naming_hidden(SRC, _hidden_live()) == []


def test_1356_the_advice_check_catches_one(tmp_path):
    (tmp_path / "x.py").write_text('HOW = "Build one with construction_level_target (level 1)"\n'
                                   'OK = "construction_level_target goes in at the next launch"\n',
                                   encoding="utf-8")
    assert len(advice_naming_hidden(tmp_path, ["construction_level_target"])) == 1
