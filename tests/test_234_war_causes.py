"""#234 item 4: why a war started. Live 11-29 wars arrived as "at war with CHL" with no cause,
and Germany's AI declared on the USSR with no warning."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness.adapters.logtail import SCHEMA_VERSION, LogTailAdapter
from hoi4_harness.world import _war_cause_lines

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def evt(tag: str, other: str, kind: int, day: int = 2) -> str:
    return (f"[00:00:00][1939.9.{day}.12]: LLMB|v{SCHEMA_VERSION}|evt|tag={tag}|other={other}|"
            f"kind={kind}|detail=0\n")


def state_line(day: int) -> str:
    return (f"[00:00:00][1939.9.{day}.12]: LLMB|v{SCHEMA_VERSION}|state|date=1939.9.{day}|"
            "tag=GER|pp=50|stab=80|ws=70|civ=40|mil=50|doc=6|mp=900000\n")


def test_234_the_mod_hooks_the_world_changing_on_actions():
    text = (MOD / "common" / "on_actions" / "llm_bridge_on_actions.txt").read_text(encoding="utf-8")
    for hook, kind in (("on_war_relation_added", 21), ("on_justifying_wargoal_pulse", 22),
                       ("on_annex", 23), ("on_puppet", 24), ("on_join_faction", 25)):
        block = text.split(f"\t{hook} = {{")[1].split("\n\t}\n")[0]
        assert f"llmb_event_kind = {kind}" in block and "llm_bridge_emit_war = yes" in block
    joined = text.split("\ton_war_relation_added = {")[1].split("\n\t}\n")[0]
    assert "any_enemy_country = { llm_bridge_is_harness = yes }" in joined


def test_234_world_events_read_as_sentences_and_pass_the_player_filter(tmp_path):
    log = tmp_path / "game.log"
    log.write_text(state_line(1) + evt("ENG", "CZE", 21) + evt("GER", "SOV", 22)
                   + evt("GER", "SOV", 22, 3) + evt("SOV", "EST", 23) + evt("SLO", "GER", 24)
                   + evt("HUN", "GER", 25) + state_line(3), encoding="utf-8")
    adapter = LogTailAdapter(log, poll_seconds=0, country="GER")
    state = adapter.read_state()
    texts = [e.text for e in state.events]
    assert "ENG entered the war against CZE" in texts           # neither side is GER
    assert texts.count("GER is justifying a war goal against SOV") == 1   # the pulse, once
    assert "SOV annexed EST" in texts
    assert "SLO became a puppet of GER" in texts
    assert "HUN joined GER's faction" in texts


def test_234_the_brief_says_why_each_enemy_fights():
    enemies = {"ENG", "CAN", "FRA", "POL", "D01"}
    countries = {
        "FRA": SimpleNamespace(relations={"POL": {"guarantee": {"direction": "to"}}}),
        "ENG": SimpleNamespace(relations={}), "CAN": SimpleNamespace(relations={}),
        "POL": SimpleNamespace(relations={}), "D01": SimpleNamespace(relations={}),
    }
    faction = {"template": "allies", "leader": "ENG", "members": ["ENG", "CAN", "FRA"]}
    full = SimpleNamespace(countries=countries,
                           faction_of=lambda tag: faction if tag in faction["members"] else None)
    world = SimpleNamespace(full=full, enemies=enemies, dynamic={"D01": "SPR"})
    line = _war_cause_lines(SimpleNamespace(me="GER", world=world))[0]
    assert line.startswith("  Why they fight you (from the save): ")
    assert "CAN, ENG: in the faction allies (leader ENG)" in line
    assert "FRA: guarantees POL" in line
    assert "D01: civil-war side of SPR" in line
    assert "POL" not in line.split("guarantees POL")[1]                 # POL has no cause shown


def test_234_no_enemies_no_line():
    world = SimpleNamespace(full=SimpleNamespace(countries={}), enemies=set(), dynamic={})
    assert _war_cause_lines(SimpleNamespace(me="GER", world=world)) == []
