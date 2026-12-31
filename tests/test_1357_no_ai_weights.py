"""#1357: what the model is told never points it at the game AI's weights.

A person sees no ai_chance, ai_will_do or ai_weights on any screen, so the action list, the system
prompt and the guidance do not offer them either. Texts about an order that steers the AI stay."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness.actions.catalog import ACTIONS
from hoi4_harness.agent import prompts

GUIDANCE = Path(prompts.__file__).resolve().parents[1] / "guidance" / "levels" / "advanced.md"
WORDS = ("AI weighs", "AI's own weigh", "AI's weights", "ai_weights", "Weigh what the game's AI")


def _description(name: str) -> str:
    return next(a.description for a in ACTIONS if a.name == name)


def test_1357_list_gui_buttons_offers_no_ai_weight():
    text = _description("list_gui_buttons")
    assert "weigh" not in text.lower()


def test_1357_the_prompt_and_the_guidance_point_at_no_ai_weight():
    source = Path(prompts.__file__).read_text(encoding="utf-8")       # every prompt template
    for text in (prompts.SYSTEM, source, GUIDANCE.read_text(encoding="utf-8")):
        assert not any(w in text for w in WORDS)
