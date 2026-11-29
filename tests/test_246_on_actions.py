"""#246 item 19: landings, paradrops, peace conferences, nukes, operatives and ruling-party changes
come through as events; a landing or a drop on the player is critical, a nuke anywhere too."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness.adapters.logtail import EVENT_CODES, LogTailAdapter

MOD = (Path(__file__).parent.parent / "mod" / "llm_bridge" / "common" / "on_actions"
       / "llm_bridge_on_actions.txt")


def test_codes_and_severities():
    assert EVENT_CODES["30"] == ("enemy_landing", "critical")
    assert EVENT_CODES["32"] == ("enemy_paradrop", "critical")
    assert EVENT_CODES["36"] == ("nuke_dropped", "critical")
    assert EVENT_CODES["34"][0] == "peace_conference_started"


def test_the_mod_hooks_each_one():
    text = MOD.read_text(encoding="utf-8")
    for hook, kind in (("on_naval_invasion", "30"), ("on_paradrop", "32"),
                       ("on_peaceconference_started", "34"), ("on_peaceconference_ended", "35"),
                       ("on_nuke_drop", "36"), ("on_operative_captured", "37"),
                       ("on_ruling_party_change", "38")):
        block = text.split(f"\t{hook} = {{")[1].split("\n\t}")[0]
        assert f"kind={kind}" in block, hook


def test_an_enemy_landing_reaches_the_player_as_critical(tmp_path):
    log = tmp_path / "game.log"
    log.write_text(
        "[x][1940.6.1.1]: LLMB|v5|state|date=1940.6.1|tag=ENG|pp=10|ai=1\n"
        "[x][1940.6.2.1]: LLMB|v5|evt|tag=GER|other=ENG|kind=30|detail=Kent\n"
        "[x][1940.6.2.1]: LLMB|v5|evt|tag=USA|kind=36|detail=nuke\n", encoding="utf-8")
    reader = LogTailAdapter(log, country="ENG")
    reader.poll()
    kinds = {e.kind: e for e in reader.read_state().events}
    assert kinds["enemy_landing"].severity == "critical"
    assert "nuke_dropped" in kinds                 # a world code: no tag of the player needed
