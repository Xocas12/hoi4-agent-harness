"""#246 item 26: a campaign's system prompt names the mechanics no tool reaches, worded for who
does them in this run (the game's AI under game_ai, nobody in independent mode)."""

from __future__ import annotations

from hoi4_harness.actions.catalog import ACTIONS
from hoi4_harness.agent.prompts import build_system


def test_game_ai_campaign_says_the_ai_does_them():
    text = build_system(guidance=None, campaign=True, campaign_control="game_ai")
    assert "Out of reach of your tools:" in text and "nuclear bombs" in text
    assert "the game's AI does them for your country" in text


def test_independent_campaign_says_nobody_does():
    text = build_system(guidance=None, campaign=True, campaign_control="llm")
    assert "Out of reach in this run:" in text and "nobody does them for you" in text


def test_not_outside_a_campaign():
    assert "Out of reach" not in build_system(guidance=None)


def test_no_tool_for_what_it_calls_out_of_reach():
    names = {spec.name for spec in ACTIONS}
    for word in ("nuke", "nuclear", "missile", "project", "mio", "general", "peace", "raid_"):
        assert not [n for n in names if word in n], word
