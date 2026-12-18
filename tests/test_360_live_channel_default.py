"""#360: play-ai turns the live channel on unless --no-live-channel is given."""
from pathlib import Path

from hoi4_harness.cli import build_parser

DOC = Path(__file__).resolve().parents[1] / "docs" / "play-vs-llm.md"


def _play_ai(*extra):
    return build_parser().parse_args(["play-ai", "--me", "POL", "--ai", "GER", *extra])


def test_360_play_ai_has_the_live_channel_on_by_default():
    assert _play_ai().live_channel is True


def test_360_no_live_channel_turns_it_off():
    assert _play_ai("--no-live-channel").live_channel is False


def test_360_live_channel_is_still_accepted():
    assert _play_ai("--live-channel").live_channel is True


def test_360_runbook_says_the_channel_is_the_default_and_how_to_turn_it_off():
    text = DOC.read_text(encoding="utf-8")
    assert "default since #360" in text
    assert "`--no-live-channel`" in text
    assert "give me a moment\" first" not in text
