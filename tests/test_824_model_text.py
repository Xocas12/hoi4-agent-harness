"""#824, coverage rows D4 and E5: the text the model is handed for state modifiers.

The look tool answers ``view=state`` with ``json.dumps(data, sort_keys=True, ensure_ascii=False)``
(env.py, ``inspect_world``); these tests read that string, not the dict, and the brief line as the
prompt carries it. Who (the state and the country a scoped modifier works for), what (the
modifier's localised name and its effects), how much (the values) and for how long (days left).
"""

from __future__ import annotations

import json

from hoi4_harness import world as W
from hoi4_harness.types import GameState

from test_824_state_modifiers import _index, _loc, _observer, _pic, save


def _text(pic, sid, index) -> str:
    return json.dumps(W.query(pic, "state", str(sid), index), sort_keys=True, ensure_ascii=False)


def test_824_view_state_text_names_the_modifier_its_effects_scope_and_days(tmp_path, monkeypatch):
    _loc(monkeypatch)
    index = _index(tmp_path)
    pic = _pic(tmp_path, save())
    # D4, an own state: GER's state 64 with its rural modifier and what it does.
    own = _text(pic, 64, index)
    assert '"name": "Densely Populated Rural Area"' in own
    assert "local_non_core_supply_impact_factor = 0.4" in own
    # E5, a foreign state: POL's state 5 with GER's timed, scoped Blitzkrieg, as hovering shows.
    foreign = _text(pic, 5, index)
    assert '"name": "Blitzkrieg"' in foreign
    assert '"days_left": 43' in foreign and '"applies_to": "you"' in foreign
    assert "breakthrough_factor = 0.1" in foreign and "army_armor_attack_factor = 0.15" in foreign
    # A sabotaged French state: the variable lines' current values, the amount a player reads.
    french = _text(pic, 1, index)
    assert '"name": "Sabotaged Resource"' in french and "temporary_state_resource_steel = -12" in french
    assert '"days_left": 117' in french


def test_824_view_state_text_keeps_other_countries_occupation_and_networks_hidden(tmp_path, monkeypatch):
    _loc(monkeypatch)
    index = _index(tmp_path)
    ita = _text(_pic(tmp_path, save(), me="ITA"), 8, index)
    assert "Organized Resistance" not in ita and "Intel Network" not in ita
    assert "occupied_country_tag" not in ita
    ger = _text(_pic(tmp_path, save(), me="GER"), 8, index)
    assert "Organized Resistance" in ger and '"occupied_country_tag": "LUX"' in ger
    assert "Enemy Intel Network" in ger and "max_planning_factor" in ger


def test_824_the_brief_line_names_state_change_and_modifier(tmp_path, monkeypatch):
    _loc(monkeypatch)
    obs = _observer(_index(tmp_path))

    def run(name, text):
        folder = tmp_path / name
        folder.mkdir()
        obs._key = (name,)
        return W.WorldObserver.state_modifier_lines(obs, GameState(country="GER"), _pic(folder, text))

    assert run("a", save(sabotage=False, rural=False)) == []
    (line,) = run("b", save())
    assert line.startswith("  State modifiers since the previous save")
    assert "state 64 (64) gained Densely Populated Rural Area (dense_rural_infrastructure)" in line
    (line,) = run("c", save(rural=False))
    assert "state 64 (64) lost Densely Populated Rural Area (dense_rural_infrastructure)" in line
