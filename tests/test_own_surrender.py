"""The country's own surrender progress. Live 11-29 Germany went from a stable-looking 59 states
to capitulation in 1942-05 (Treaty of Berlin) and no brief ever showed its own surrender progress:
the war lines gave only the enemies'."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness.adapters.logtail import FIELDS
from hoi4_harness.agent.policy import CampaignPacing, Policy, surrender_crossed
from hoi4_harness.observation.delta import render_delta
from hoi4_harness.observation.render import render_full
from hoi4_harness.types import GameState

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def test_the_mod_logs_it_on_the_state_line_and_the_reader_parses_it():
    text = (MOD / "common" / "scripted_effects" / "llm_bridge_telemetry.txt").read_text(
        encoding="utf-8")
    assert "set_variable = { llmb_surr = surrender_progress }" in text
    assert "|rslots=[?llmb_rslots]|surr=[?llmb_surr]|" in text      # the tooltip fields follow (#453)
    attribute, convert = FIELDS["surr"]
    assert attribute == "surrender_progress" and convert("62.5") == 0.625


def test_the_briefs_show_it_when_there_is_any():
    calm = GameState(date="1942-01-16", country="GER", surrender_progress=0.0)
    bad = GameState(date="1942-04-26", country="GER", surrender_progress=0.62)
    assert "YOUR OWN surrender progress" not in render_delta(calm, calm)
    assert "YOUR OWN surrender progress 62% (100% = you capitulate)" in render_delta(calm, bad)
    assert "YOUR OWN surrender progress 62%" in render_full(bad)
    assert "YOUR OWN surrender progress" not in render_full(GameState(date="1942-01-16"))


def test_crossing_a_mark_wakes_the_model_even_inside_the_gap():
    policy = Policy(campaign=CampaignPacing(wake_gap_days=14))
    before = GameState(surrender_progress=0.4)
    now = GameState(surrender_progress=0.55)
    decision = policy.should_wake(now, 1, before)
    assert decision.wake and decision.urgency == "critical"
    assert "your own surrender progress passed 50% (now 55%" in decision.reason
    assert policy.should_wake(GameState(surrender_progress=0.56), 2, now).wake is False


def test_the_highest_mark_passed_is_named_and_unknown_is_not_a_crossing():
    assert surrender_crossed(GameState(surrender_progress=0.1), GameState(surrender_progress=0.8)) == 0.75
    assert surrender_crossed(GameState(), GameState(surrender_progress=0.8)) is None
    assert surrender_crossed(None, GameState(surrender_progress=0.8)) is None
    assert surrender_crossed(GameState(surrender_progress=0.8), GameState(surrender_progress=0.5)) is None


def test_246_low_war_support_says_the_surrender_limit_is_lower():
    from hoi4_harness.observation.delta import own_surrender_text

    low = GameState(surrender_progress=0.4, war_support=0.3)
    assert "war support 30% is under 50%, which lowers your surrender limit" in own_surrender_text(low)
    high = GameState(surrender_progress=0.4, war_support=0.7)
    assert "surrender limit" not in own_surrender_text(high)
