"""#234 item 5: the front between saves. A state changing hands to or from the player is an event;
losing one of the player's own cores is critical."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness.adapters.logtail import SCHEMA_VERSION, LogTailAdapter

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def test_234_the_mod_hooks_state_control_for_the_player_only():
    text = (MOD / "common" / "on_actions" / "llm_bridge_on_actions.txt").read_text(encoding="utf-8")
    block = text.split("\ton_state_control_changed = {")[1].split("\n\t}\n")[0]
    # Rehearsal 6 (#r6 mod issue): the old controller is an event target, not FROM inside the state.
    assert "FROM = { save_event_target_as = llmb_ctl_old }" in block and "kind=27" in block
    assert "FROM.FROM = { is_core_of = event_target:llmb_ctl_old }" in block
    assert "kind=26|detail=[FROM.FROM.GetName]" in block
    assert "OR = { llm_bridge_is_harness = yes FROM = { llm_bridge_is_harness = yes } }" in block


def test_234_state_lines_read_as_sentences_and_a_lost_core_is_critical(tmp_path):
    def evt(kind, tag, other, name):
        return (f"[00:00:00][1941.6.2.12]: LLMB|v{SCHEMA_VERSION}|evt|tag={tag}|other={other}|"
                f"kind={kind}|detail={name}\n")
    state = (f"[00:00:00][1941.6.1.12]: LLMB|v{SCHEMA_VERSION}|state|date=1941.6.1|tag=GER|"
             "pp=50|stab=80|ws=70|civ=40|mil=50|doc=6|mp=900000\n")
    log = tmp_path / "game.log"
    log.write_text(state + evt(26, "GER", "SOV", "Bialystok") + evt(27, "SOV", "GER", "East Prussia")
                   + state.replace("1941.6.1", "1941.6.3"), encoding="utf-8")
    events = LogTailAdapter(log, poll_seconds=0, country="GER").read_state().events
    by_text = {e.text: e.severity for e in events}
    assert by_text["Bialystok: GER took control from SOV"] == "notable"
    assert by_text["East Prussia: SOV took control from GER (one of your own cores)"] == "critical"
