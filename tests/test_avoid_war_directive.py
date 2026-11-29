"""avoid_war: the model's veto on a war the game's AI would start. Live 11-29 Germany's AI
declared war on the USSR in 1939-09 while at war with Poland and Britain."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness import modgen
from hoi4_harness.actions.catalog import ACTIONS, AI_DIRECTIVES

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def test_avoid_war_is_a_directive_the_model_can_name():
    assert "avoid_war" in AI_DIRECTIVES
    spec = next(a for a in ACTIONS if a.name == "set_ai_directive")
    assert "avoid_war (the veto" in spec.description


def test_avoid_war_weighs_declaring_and_justifying_down_and_strong_mode_never_flips_it():
    text = (MOD / "common" / "ai_strategy" / "llm_bridge_targets.txt").read_text(encoding="utf-8")
    block = text.split("llmb_avoid_war_SOV = {")[1].split("}\n\n")[0]
    assert 'type = declare_war id = "SOV" value = -2000' in block
    assert 'type = prepare_for_war id = "SOV" value = -2000' in block
    strong = text.split("llmb_avoid_war_SOV_strong = {")[1].split("}\n\n")[0]
    assert 'type = declare_war id = "SOV" value = -10000' in strong
    # a positive directive still gets the positive boost
    invade = text.split("llmb_invade_SOV_strong = {")[1].split("}\n\n")[0]
    assert 'value = 10000' in invade and "-10000" not in invade


def test_the_installed_mod_carries_it_for_every_tag():
    assert dict(modgen.STRATEGIES["avoid_war"]) == {"declare_war": -2000, "prepare_for_war": -2000}
