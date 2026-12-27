"""#829: bombing damage, resources and occupation in any state's live look, and a wake when the
LLM country's own states are bombed."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import alerts as alerts_mod
from hoi4_harness import bomb_alerts
from hoi4_harness.fakememgame import Country, FakeMemory, FakeState, ScriptVM
from hoi4_harness.responder import Responder
from test_496_live_sight import make_game, sight_for

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge" / "common"
BOMBING = (MOD / "scripted_effects" / "llm_bridge_bombing.txt").read_text(encoding="utf-8")
BOMBING_HOOK = (MOD / "on_actions" / "llm_bridge_bombing_on_actions.txt").read_text(encoding="utf-8")
STAMP = "[12:00:00][1941.07.02.12]: "


def _bombed_game(tmp_path):
    g, s = make_game(tmp_path)
    # Moscow (SOV, deep behind the line): 4 of 12 military factories and 2 of 5 infrastructure bombed,
    # 12 steel and 3 tungsten.
    moscow = g.vm.states[300]
    moscow.dynamic.update({"damaged_building_level@arms_factory": 4, "infrastructure_level": 5,
                           "damaged_building_level@infrastructure": 2, "resource@steel": 12,
                           "resource@tungsten": 3})
    # Danzig (state 64): POL's, held by SOV: an occupied state of another country.
    g.vm.states[64] = FakeState(64, "POL", "SOV", cores={"POL"}, neighbors=set(),
                                dynamic={"resistance": 30, "compliance": 8})
    return g, s


def test_829_a_look_at_any_state_answers_its_bombing_damage(tmp_path):
    g, s = _bombed_game(tmp_path)
    out = sight_for(g, s).look("300")
    (row,) = out["states"]
    assert row["owner"] == "SOV" and row["controller"] == "SOV"
    assert row["damaged"] == {"mil": "4 of 12 out of action", "infra": "2 of 5 out of action"}
    assert "bombing" in row["damaged_note"]
    # an undamaged state says nothing about damage
    (minsk,) = sight_for(g, s).look("Minsk")["states"]
    assert "damaged" not in minsk


def test_829_a_look_answers_the_resources_a_state_produces(tmp_path):
    g, s = _bombed_game(tmp_path)
    (row,) = sight_for(g, s).look("300")["states"]
    assert row["resources"] == {"steel": 12, "tungsten": 3}


def test_829_resistance_shows_for_a_state_another_country_occupies(tmp_path):
    g, s = _bombed_game(tmp_path)
    rows = {r["state"]: r for r in sight_for(g, s).look("64, 206, 207")["states"]}
    assert (rows[64]["resistance"], rows[64]["compliance"]) == (30, 8)      # SOV occupies POL's
    assert (rows[207]["resistance"], rows[207]["compliance"]) == (22.5, 12)  # ours, occupied
    assert "resistance" not in rows[206]       # SOV's own state under SOV: no occupation to show


def test_829_the_facets_damage_and_resources_cut_the_answer(tmp_path):
    g, s = _bombed_game(tmp_path)
    (row,) = sight_for(g, s).look("300", facets=["damage", "resources"])["states"]
    assert set(row) == {"state", "name", "damaged", "damaged_note", "resources"}


def _sweep_vm() -> ScriptVM:
    vm = ScriptVM(FakeMemory(seed=3), [BOMBING])
    vm.countries["GER"] = Country("GER", wars={"ENG"})
    # Essen: ours, bombed today, 3 of 10 civilian and 1 of 8 military factories out.
    vm.states[50] = FakeState(50, "GER", "GER", dynamic={
        "days_since_last_strategic_bombing": 0, "industrial_complex_level": 10,
        "damaged_building_level@industrial_complex": 3, "arms_factory_level": 8,
        "damaged_building_level@arms_factory": 1, "infrastructure_level": 6})
    # Bavaria: ours, not bombed for a month.
    vm.states[51] = FakeState(51, "GER", "GER", dynamic={"days_since_last_strategic_bombing": 30,
                                                         "industrial_complex_level": 6})
    # Kent: England's, bombed today by us: not our state.
    vm.states[52] = FakeState(52, "ENG", "ENG", dynamic={"days_since_last_strategic_bombing": 0,
                                                         "damaged_building_level@arms_factory": 2})
    return vm


def test_829_the_daily_sweep_logs_only_our_states_bombed_lately():
    vm = _sweep_vm()
    vm.run("GER", "llm_bridge_bomb_sweep")
    assert vm.unknown == [], vm.unknown[:5]
    lines = [line.split("]: ", 1)[1] for line in vm.log if "LLMB|v5|bomb|" in line]
    assert lines == ["LLMB|v5|bomb|tag=GER|state=50|owner=GER|civ=10|civ_d=3|mil=8|mil_d=1|dock=0|dock_d=0"
                     "|infra=6|infra_d=0|air=0|air_d=0|aa=0|aa_d=0|radar=0|radar_d=0"]


def test_829_the_sweep_runs_daily_for_harness_countries_only():
    assert "on_daily" in BOMBING_HOOK and "llm_bridge_is_harness = yes" in BOMBING_HOOK
    assert "llm_bridge_bomb_sweep = yes" in BOMBING_HOOK


def _line(state: int, civ_d: int, mil_d: int = 0, owner: str = "GER") -> str:
    return (f"{STAMP}LLMB|v5|bomb|tag=GER|state={state}|owner={owner}|civ=10|civ_d={civ_d}|mil=8"
            f"|mil_d={mil_d}|dock=0|dock_d=0|infra=6|infra_d=0|air=0|air_d=0|aa=0|aa_d=0|radar=0|radar_d=0")


def test_829_a_state_whose_damage_rose_wakes_with_its_name_and_what_is_damaged():
    watch = bomb_alerts.BombWatch("GER")
    names = {50: "Westfalen"}.get
    (alert,) = watch.lines([_line(50, 3, 1)], state_name=lambda sid: names(sid, f"state {sid}"))
    assert alert.kind == "bombed" and alert.severity >= alerts_mod.WAKE
    assert alert.text == ("Westfalen (50) was bombed: 3 of 10 civilian factories, 1 of 8 military "
                          "factories damaged and out of action until repaired")
    assert alert.game_date == "1941-07-02"
    # the same damage the next day is no new wake; more damage is
    assert watch.lines([_line(50, 3, 1)]) == []
    (more,) = watch.lines([_line(50, 5, 1)])
    assert "5 of 10 civilian factories" in more.text
    # repairs going on is no wake either, and another country's line is not ours
    assert watch.lines([_line(50, 2, 0)]) == []
    assert watch.lines([_line(50, 9).replace("tag=GER", "tag=ENG")]) == []


def test_829_an_occupied_state_we_hold_says_whose_it_is():
    (alert,) = bomb_alerts.BombWatch("GER").lines([_line(64, 1, owner="POL")])
    assert alert.text.startswith("64 (owned by POL, held by you) was bombed")


def test_829_the_responder_wakes_on_a_bomb_line():
    fake = SimpleNamespace(tag="GER", _date=lambda: "1941-07-02", interest=lambda: {"GER"},
                           _push=lambda *a, **k: None, _log=lambda *a: None,
                           perception=SimpleNamespace(state_name=lambda sid: "Westfalen"))
    found = Responder.line_alerts(fake, [_line(50, 3)])
    bombed = [a for a in found if a.kind == "bombed"]
    assert len(bombed) == 1 and bombed[0].text.startswith("Westfalen (50) was bombed")


def test_829_a_look_answers_every_building_level_of_a_foreign_state(tmp_path):
    """Perception rows D11, D14, E2: every building type the sights line carries reaches the answer."""
    g, s = _bombed_game(tmp_path)
    g.vm.states[300].dynamic.update({
        "infrastructure_level": 5, "building_level@dockyard": 2, "building_level@bunker": 1,
        "building_level@coastal_bunker": 3, "building_level@air_base": 4,
        "building_level@anti_air_building": 2, "building_level@radar_station": 1,
        "building_level@supply_node": 1, "building_level@rail_way": 2, "building_level@naval_base": 6})
    (row,) = sight_for(g, s).look("300")["states"]
    assert row["buildings"] == {"infra": 5, "civ": 9, "mil": 12, "dock": 2, "fort": 1, "cfort": 3,
                                "air": 4, "aa": 2, "radar": 1, "hub": 1, "rail": 2, "port": 6}
