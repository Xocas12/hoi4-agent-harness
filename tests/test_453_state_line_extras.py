"""#453 (parity wave 4d: P7, E3): the state line's tooltip numbers, from the mod's telemetry to the
brief."""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import mod_docs
from hoi4_harness.adapters.logtail import LogTailAdapter
from hoi4_harness.observation.render import render_full

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
TELEMETRY = MOD / "common" / "scripted_effects" / "llm_bridge_telemetry.txt"

BASE = ("[12:00:00][1940.6.1.12]: LLMB|v5|state|date=x|tag=GER|pp=120|stab=72|ws=64|civ=40|mil=60|doc=10"
        "|mp=1234000")
EXTRA = "|ppg=1.85|wsb=-3.2|wsc=-0.2|wsv=-1|mpdep_k=45.5|dep_k=2150.5"


def _state(tmp_path, line: str):
    path = tmp_path / "game.log"
    path.write_text(line + "\n", encoding="utf-8")
    adapter = LogTailAdapter(path, country="GER")
    adapter.poll()
    return adapter.read_state()


def _top(state) -> str:
    return next(line for line in render_full(state).splitlines() if line.startswith("political power "))


def test_453_the_state_line_prints_the_six_fields_from_documented_variables():
    text = TELEMETRY.read_text(encoding="utf-8")
    log = re.search(r'log = "(LLMB\|v5\|state\|[^"]*)"', text)[1]
    for field, var in (("ppg", "llmb_ppg"), ("wsb", "llmb_wsb"), ("wsc", "llmb_wsc"), ("wsv", "llmb_wsv"),
                       ("mpdep_k", "llmb_mpdep_k"), ("dep_k", "llmb_dep_k")):
        assert f"|{field}=[?{var}]" in log, field
    for var, source in (("llmb_ppg", "political_power_growth"), ("llmb_wsb", "has_bombing_war_support"),
                        ("llmb_wsc", "has_casualties_war_support"), ("llmb_wsv", "has_convoys_war_support"),
                        ("llmb_mpdep_k", "amount_manpower_in_deployment_queue"),
                        ("llmb_dep_k", "deployed_army_manpower_k")):
        assert f"set_variable = {{ {var} = {source} }}" in text, var
        assert source in mod_docs.load_snapshot(), source
    for var in ("llmb_wsb", "llmb_wsc", "llmb_wsv"):
        assert f"multiply_variable = {{ {var} = 100 }}" in text, var
    # In thousands in the script: a variable tops out near 2.1 million (review of #453).
    assert "divide_variable = { llmb_mpdep_k = 1000 }" in text
    assert "divide_variable" in mod_docs.load_snapshot()
    assert mod_docs.check(MOD).missing == []


def test_453_the_reader_maps_them_to_the_game_state(tmp_path):
    state = _state(tmp_path, BASE + EXTRA)
    assert state.pp_growth == 1.85
    assert (state.ws_bombing, state.ws_casualties, state.ws_convoys) == (-0.032, -0.002, -0.01)
    assert state.manpower_deploying == 45500 and state.army_manpower_k == 2150.5


def test_453_an_older_line_leaves_them_unread_and_an_unexpanded_token_is_unknown(tmp_path):
    old = _state(tmp_path, BASE)
    assert old.pp_growth is None and old.manpower_deploying is None and old.ws_bombing is None
    # #517: an older line has no mpf_k: the figure is the pool, and named so
    assert _top(old) == ("political power 120 | stability 72% | war support 64% | manpower pool "
                         "1,234k (the top bar shows what garrisons and training leave of it)")
    broken = _state(tmp_path, BASE + "|ppg=[?llmb_ppg]|dep_k=2000")
    assert "pp_growth" in broken.unknown_fields
    top = _top(broken)
    assert "gain" not in top and "0.00" not in top
    assert "2,000,000 in the army" in top


def test_453_the_brief_shows_the_gain_the_maluses_and_the_manpower(tmp_path):
    top = _top(_state(tmp_path, BASE + EXTRA))
    assert top == ("political power 120 (gain +1.85/day) | stability 72% | war support 64% "
                   "(lost to bombing -3%, "
                   "convoys sunk -1%) | manpower pool 1,234k (the top bar shows what garrisons "
                   "and training leave of it; 45,500 in training/deployment; 2,150,500 in the army)")
