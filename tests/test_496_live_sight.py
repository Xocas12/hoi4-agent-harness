"""#496: live sight on demand. The sight ops run in the fake game's VM through the generated
dispatch, the channel keeps their lines, and LiveSight answers with the game hour and fog."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import fog, mb_ops, world_sight
from hoi4_harness.fakememgame import Country, FakeDivision, FakeGame, FakeState
from hoi4_harness.micro import foe_sight
from memgame_helpers import session, session_ready

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
SIGHT = (MOD / "common" / "scripted_effects" / "llm_bridge_sight.txt").read_text(encoding="utf-8")
#: The front and map effects live in other mod files the VM does not run (every_state over the
#: world); stubbed with lines of their shape, so the test checks the op reaches them and the block
#: is read whole.
STUBS = """
llm_bridge_border_count = {
	if = {
		limit = { any_neighbor_state = { is_controlled_by = ROOT } }
		set_temp_variable = { llmb_f_bmax = 2 }
		set_temp_variable = { llmb_f_bsum = 2 }
	}
}
llm_bridge_emit_front = {
	log = "LLMB|v5|div|tag=GER|state=206|ctl=SOV|own=4|own_weak=1|foe=9|foe_weak=2|owner=SOV|core=0|cont=1"
	log = "LLMB|v5|div|tag=GER|state=207|ctl=GER|own=6|own_weak=0|foe=3|foe_weak=0|owner=SOV|core=0|cont=0"
	log = "LLMB|v5|divend|tag=GER|n=2"
}
llm_bridge_emit_owner_sweep_now = {
	log = "LLMB|v5|ownbegin|n=0"
	log = "LLMB|v5|own|state=206|owner=SOV|ctl=SOV"
	log = "LLMB|v5|own|state=207|owner=SOV|ctl=GER"
	log = "LLMB|v5|own|state=64|owner=GER|ctl=GER"
	log = "LLMB|v5|ownend|n=3"
}
"""


class _S:
    def __init__(self, sid, name, provinces):
        self.id, self.key, self.name, self.provinces = sid, f"STATE_{sid}", name, frozenset(provinces)


class Index:
    tags = ("GER", "SOV", "POL", "ENG", "ROM")
    states = {"206": _S("206", "Minsk", {"3409", "6299"}), "207": _S("207", "Vitebsk", {"11370"}),
              "64": _S("64", "Brandenburg", {"6521"}), "300": _S("300", "Moscow", {"6380"})}

    def resolve_state(self, value):
        for s in self.states.values():
            if value.lower() in (s.name.lower(), s.key.lower()):
                return s
        return None


def make_game(tmp_path):
    ops = mb_ops.collect_domain_ops(["world_sight"])
    tables = mb_ops.Tables(tags=Index.tags, states=(64, 206, 207, 300))
    mod = tmp_path / "mod"
    mb_ops.install(mod, ["GER"], tables, ops)
    texts = [(mod / rel).read_text(encoding="utf-8")
             for rel in (mb_ops.ops_file("GER"), mb_ops.sub_file("GER"), mb_ops.DISPATCH_TAGS_FILE)]
    g = FakeGame(("GER",), seed=5, extra_texts=[*texts, SIGHT, STUBS], rate=2.0)
    vm = g.vm
    ger = vm.countries["GER"]
    ger.wars.add("SOV")
    ger.faction = "Axis"
    ger.stats.update({"stability": 0.62, "has_war_support": 0.81, "manpower_k": 410, "num_divisions": 180,
                      "num_of_civilian_factories": 40, "num_of_military_factories": 95,
                      "num_of_naval_factories": 8, "num_owned_states": 70, "num_controlled_states": 120})
    vm.countries["SOV"] = Country("SOV", wars={"GER"}, faction="Comintern",
                                  stats={"stability": 0.7, "has_war_support": 0.9, "manpower_k": 3200,
                                         "num_divisions": 412, "num_of_civilian_factories": 60,
                                         "num_of_military_factories": 140, "num_of_naval_factories": 5,
                                         "num_owned_states": 90, "num_controlled_states": 75,
                                         "surrender_progress": 0.31})
    vm.countries["ROM"] = Country("ROM", faction="Axis")
    vm.countries["POL"] = Country("POL", capitulated=True)
    # Minsk: SOV holds it, GER divisions stand in it (contact), next to GER-held Vitebsk.
    vm.states[206] = FakeState(206, "SOV", "SOV", cores={"SOV"}, neighbors={207, 300}, contested=True,
                               divisions=[FakeDivision("GER", 0.4, 0.2), FakeDivision("GER"),
                                          FakeDivision("ROM"), FakeDivision("SOV", 0.3),
                                          FakeDivision("SOV"), FakeDivision("SOV")],
                               dynamic={"infrastructure_level": 3, "building_level@bunker": 2,
                                        "state_population_k": 1102, "resistance": 40, "compliance": 5})
    vm.states[207] = FakeState(207, "SOV", "GER", cores={"SOV"}, neighbors={206},
                               divisions=[FakeDivision("GER")],
                               dynamic={"infrastructure_level": 2, "resistance": 22.5, "compliance": 12})
    # Moscow: deep behind the line, borders nothing GER or an ally holds, no GER division in it.
    vm.states[300] = FakeState(300, "SOV", "SOV", cores={"SOV"}, neighbors={206},
                               divisions=[FakeDivision("SOV", 0.2) for _ in range(7)],
                               dynamic={"arms_factory_level": 12, "industrial_complex_level": 9})
    g.advance(2)
    s = session(g, ("GER",), tmp_path / "run", mod_dir=mod)
    session_ready(g, s)
    return g, s


@pytest.fixture()
def game(tmp_path):
    return make_game(tmp_path)


def sight_for(g, s, intel=None):
    def post(name, args, timeout_s):
        return s.post("GER", name, args, timeout_s=timeout_s)

    return world_sight.LiveSight("GER", post, s.channels["GER"].sight, index=Index(),
                                 intel=lambda: intel or {}, clock=lambda: g.t + 1000.0)


def test_496_ops_are_one_leaf_each_and_read_the_state_from_its_cell():
    ops = {op.name: op for op in mb_ops.collect_domain_ops(["world_sight"])}
    assert set(ops) == {f"world_sight.{n}" for n in ("states", "country", "front", "map")}
    tables = mb_ops.Tables(tags=Index.tags, states=tuple(range(1, 1082)))
    states = "\n".join(mb_ops.op_tree(ops["world_sight.states"], "GER", tables))
    # no leaf per state: eight scope reads, whatever the state table holds
    assert states.count("var:llmb_mb_a") == 8 and "check_variable = { llmb_mb_a0 = " not in states
    country = "\n".join(mb_ops.op_tree(ops["world_sight.country"], "GER", tables))
    assert country.count("= { llmb_sc = yes }") == len(Index.tags)
    assert all(not mb_ops.route_kinds(op) for op in ops.values())        # looks, not orders


def test_496_a_state_look_answers_with_control_divisions_and_fog(game):
    g, s = game
    out = sight_for(g, s).look("Minsk")
    assert out["source"].startswith("live query") and "game hour 1939." in out["as_of"]
    assert "s ago" in out["as_of"]
    (row,) = out["states"]
    assert (row["state"], row["name"], row["controller"], row["owner"]) == (206, "Minsk", "SOV", "SOV")
    assert row["contested"] is True and row["your_core"] is False
    d = row["divisions"]
    assert (d["yours"], d["yours_weak"], d["yours_low_org"], d["allied"]) == (2, 1, 1, 1)
    # #1150: the mod's live border count (stubbed here: the fake has no provinces) is what the
    # look shows, never the whole state's 3; no contact weak count goes with it
    assert (d["enemy"], d["neutral"]) == ("2 on the border with your lines (live)", "none seen from here")
    assert str(d["enemy_weak"]).startswith("unknown")
    assert row["buildings"] == {"infra": 3, "fort": 2} and row["population_k"] == 1102
    assert "resistance" not in row                     # SOV controls it: not our occupation view
    assert g.vm.unknown == [], g.vm.unknown[:5]


def test_496_enemy_divisions_deep_behind_the_line_are_unseen(game):
    g, s = game
    out = sight_for(g, s).look("300, 207, p3409")
    by = {r["state"]: r for r in out["states"]}
    assert set(by) == {300, 207, 206}
    assert str(by[300]["divisions"]["enemy"]).startswith("unseen")
    assert by[300]["buildings"] == {"civ": 9, "mil": 12}                # buildings are public
    assert by[207]["resistance"] == 22.5 and by[207]["compliance"] == 12  # ours: the occupation view
    assert by[207]["divisions"]["enemy"] == 0


def test_496_facets_cut_the_answer(game):
    g, s = game
    out = sight_for(g, s).look("state 206: control")
    (row,) = out["states"]
    assert set(row) == {"state", "name", "controller", "owner", "your_core", "contested"}
    assert "error" in sight_for(g, s).look("206", facets=["morale"])


def test_496_a_country_look_fogs_foreign_numbers_through_intel(game):
    g, s = game
    low = sight_for(g, s, intel={"SOV": {"civilian": 0.0, "army": 0.0, "navy": 0, "air": 0}}).look("SOV")
    row = low["country"]
    assert row["divisions"] == fog.HIDDEN and row["manpower_k"] == fog.HIDDEN
    assert row["factories"]["military"] == fog.HIDDEN
    assert (row["stability_pct"], row["war_support_pct"], row["surrender_progress_pct"]) == (70, 90, 31)
    assert row["at_war_with_you"] is True and row["enemies"] == ["GER"]
    full = sight_for(g, s, intel={"SOV": {"civilian": 1.0, "army": 1.0, "navy": 1, "air": 1}}).look("SOV")
    assert full["country"]["divisions"] == "412"
    gone = sight_for(g, s).look("ENG")                     # a tag nobody holds in this game
    assert gone["exists"] is False and g.vm.unknown == []
    me = sight_for(g, s).look("me")["country"]
    assert me["divisions"] == 180 and me["at_war_with_you"] is False and "fog" not in me


def test_496_front_and_map_refresh_now(game):
    g, s = game
    front = sight_for(g, s).look("front")
    assert [r["state"] for r in front["front_states"]] == [206, 207] and "complete" not in front
    # #1150: no count is visible for SOV-held Minsk, so no weak count either
    assert front["front_states"][0]["enemy"] == foe_sight.PRESENT
    assert "enemy_weak" not in front["front_states"][0]
    world = sight_for(g, s).look("map")
    assert world["states_on_the_map"] == 3 and world["complete"] is True
    assert world["occupied_involving_you"] == [{"state": 207, "name": "Vitebsk", "owner": "SOV",
                                                "controller": "GER"}]


def test_496_not_ready_falls_back_to_the_screen_with_its_date():
    def post(name, args, timeout_s):
        raise AssertionError("no post while the channel is not ready")

    sight = world_sight.LiveSight("GER", post, lambda seq: None, index=Index(),
                                  why_not=lambda: "the live channel is not ready: locating (12 s)")
    out = sight.look("Minsk", fallback=lambda view, ident: {"view": view, "id": ident,
                                                           "save_date": "1943.10.30"})
    assert out["live"] is False and "locating" in out["why"]
    assert out["screen"] == {"view": "state", "id": "206", "save_date": "1943.10.30"}
    battles = sight.look("battles", fallback=lambda view, ident: {"view": view, "save_date": "1943.10.30"})
    assert battles["live"] is False and battles["as_of"] == "save of 1943.10.30"
    assert "memory route: land battles" in battles["why"] and "memory" not in battles


def test_496_every_checklist_area_has_a_route():
    areas = {s.area for s in world_sight.SCREENS}
    assert areas == set(range(1, 31))
    table = world_sight.coverage_markdown()
    doc = (Path(__file__).resolve().parents[1] / "docs" / "live-sight.md").read_text(encoding="utf-8")
    assert table in doc, "docs/live-sight.md's coverage table is out of date: paste coverage_markdown()"


def test_496_negative_control_without_the_state_effect_the_look_has_no_state(game):
    """The answer comes from the effect run in the state's scope: with it emptied, the same look
    gets no state line (so the tests above do detect a dispatch that never reaches the state)."""
    g, s = game
    assert "var:llmb_mb_a0 = { llm_bridge_sight_state = yes }" in world_sight._states_body("GER", {})
    g.vm.effects["llm_bridge_sight_state"] = []
    assert sight_for(g, s).look("Minsk")["states"] == []
