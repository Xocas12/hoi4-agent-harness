"""#234 brief hygiene: the defects the 11-29 audit quoted from a late-war brief (section 5.2)."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness.chat import CONTEXT_CHARS, ChatChannel, ChatLog
from hoi4_harness.observation.directives import DirectiveTracker
from hoi4_harness.observation.render import render_full
from hoi4_harness.types import GameState, StateForces


def test_the_headline_leaves_out_what_the_live_telemetry_lacks_instead_of_denying_it():
    state = GameState(date="1940-05-06", country="GER", civilian_factories=60,
                      military_factories=120, dockyards=20,
                      unknown_fields=["fuel", "convoys", "production"])
    text = render_full(state)
    assert "fuel unknown" not in text and "convoys unknown" not in text
    assert "Factories: 60 civ / 120 mil / 20 dockyards" in text
    assert "(not in the live telemetry: fuel, convoys, production; the save-based sections" in text
    assert "not observable with this adapter" not in text


def test_old_quiet_directives_fold_and_gone_targets_are_named():
    tracker = DirectiveTracker()
    tracker.exists = lambda state, tag: tag != "CZE"
    old = GameState(date="1936-01-01", unknown_fields=["fronts", "wars"])
    tracker.raised("avoid_war", "SOV", 150, old)
    tracker.raised("prepare_war", "CZE", 150, old)
    tracker.raised("invade", "POL", 150, GameState(date="1940-04-01", unknown_fields=["fronts", "wars"]))
    lines = tracker.render(GameState(date="1940-05-06", unknown_fields=["fronts", "wars"]))
    assert any(line.startswith("  invade POL, raised 35d ago") for line in lines)
    assert "  standing 180+ days, nothing observable: avoid_war SOV" in lines
    assert ("  aimed at countries that no longer exist (clear_ai_directives removes them): "
            "prepare_war CZE") in lines
    assert not any("raised 1587d ago" in line for line in lines)


def test_old_chat_is_short(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    channel = ChatChannel(log, "GER", tmp_path / "seen.json")
    for n in range(5):
        log.post("GER", "person", f"report {n} " + "x" * 400)
    channel.mark_seen()
    lines = channel.brief_lines()
    assert len(lines) == 1 + 2
    assert all(len(line) <= CONTEXT_CHARS + 2 for line in lines[1:])


def test_the_env_names_the_mods_per_state_lines():
    from hoi4_harness.adapters.mock import MockAdapter
    from hoi4_harness.config import HarnessConfig
    from hoi4_harness.env import HOI4Env

    env = HOI4Env(MockAdapter(country="GER"), HarnessConfig())
    env.index = SimpleNamespace(states={"99": SimpleNamespace(name="Jutland")})
    state = GameState(state_forces=[StateForces(state=99, controller="DEN", own=51, foe=19),
                                    StateForces(state=7, own=1)])
    env._name_states(state)
    assert state.state_forces[0].name == "Jutland (99)"
    assert state.state_forces[1].name is None

