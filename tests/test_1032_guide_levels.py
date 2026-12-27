"""#1032: the strategy pack is a short index; four levels are read on demand; every number in them is
the verification table's or labelled opinion; DLC advice follows the DLCs the game has."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import guidance, guide_view, settings_model
from hoi4_harness.adapters.mock import MockAdapter
from hoi4_harness.agent.prompts import build_system, system_for
from hoi4_harness.cli import build_parser
from hoi4_harness.config import HarnessConfig
from hoi4_harness.env import HOI4Env
from hoi4_harness.types import ActionCall

ROOT = Path(__file__).resolve().parents[1]
FACTS = json.loads((ROOT / "docs" / "meta-verification-1.20.2.json").read_text(encoding="utf-8"))["facts"]
TAOG, GOTT = "Thunder at Our Gates", "Gotterdammerung"
WORDS = {"half": 0.5}


def _numbers(shown: str) -> set[float]:
    """The values a shown number may stand for in the files: 35% is 35 or 0.35, and a loss is written
    without its sign in a sentence that says it is lost."""
    if shown in WORDS:
        return {WORDS[shown]}
    n = float(re.search(r"\d[\d.]*", shown)[0])
    return {n, n / 100} if "%" in shown else {n}


@pytest.mark.parametrize("level", guidance.LEVELS)
def test_1032_every_number_marked_verified_is_the_tables(level):
    marks = guidance.marked_numbers(level)
    assert marks
    for shown, fact in marks:
        assert fact in FACTS, f"{fact} has no row"
        value = float(FACTS[fact]["value"])
        assert any(abs(abs(value) - n) < 1e-9 for n in _numbers(shown)), (shown, fact, value)
        if shown[0] in "+-":
            assert (value < 0) == (shown[0] == "-"), (shown, fact, value)


@pytest.mark.parametrize("level", guidance.LEVELS)
def test_1032_a_number_that_is_not_marked_is_opinion_with_its_source_or_a_date(level):
    for line in guidance.level_source(level).splitlines():
        bare = re.sub(r"\{\{[^}]*\}\}", "", line)
        if re.search(r"\[opinion: [^\]]{4,}\]", bare):
            continue
        bare = re.sub(r"\(vanilla 1\.20\)|\b1\.\d\d(\.\d)?\b|\b(19[34]|202)\d\b|^\s*\d+\. ", "", bare)
        assert not re.search(r"\d", bare), line


def test_1032_an_opinion_heading_or_word_always_names_its_source():
    for level in guidance.LEVELS:
        for line in guidance.level_source(level).splitlines():
            assert "[opinion]" not in line and "[community]" not in line, line


# --- the index and the prompt -------------------------------------------------------------------


def test_1032_the_prompt_holds_the_index_and_not_the_levels():
    index = guidance.load("strategy")
    assert len(index) < 3200, len(index)
    assert "read_guide" in index and "{{" not in index
    for level in guidance.LEVELS:
        assert f"**{level}**" in index
    prompt = build_system(guidance="rival+strategy")
    assert index in prompt
    for level in guidance.LEVELS:
        body = guidance.sections(level)[0].body
        assert body[:200] not in prompt, level


def test_1032_the_default_level_is_configurable(monkeypatch):
    monkeypatch.setenv("HOI4_GUIDE_LEVEL", "expert")
    assert HarnessConfig.from_env().guide_level == "expert"
    monkeypatch.delenv("HOI4_GUIDE_LEVEL")
    assert HarnessConfig.from_env().guide_level == "intermediate"
    assert build_parser().parse_args(["prompt", "--guide-level", "basic"]).guide_level == "basic"
    assert settings_model.choices_for("guide_level") == guidance.LEVELS
    config = HarnessConfig(guidance="strategy", guide_level="advanced")
    assert "With no level you get `advanced`" in system_for(config)


def _ask(config=None, index=None, **arguments):
    env = HOI4Env(MockAdapter(), config or HarnessConfig())
    env.index = index
    assert "read_guide" in env.allowed_actions
    result = env.query(ActionCall(name="read_guide", arguments=arguments, call_id="1"))
    return result.ok, json.loads(result.message) if result.message.startswith("{") else result.message


def test_1032_read_guide_lists_the_default_level_and_gives_a_section():
    ok, data = _ask(HarnessConfig(guide_level="expert"))
    assert ok and data["level"] == "expert" and "Ending a war" in data["sections"]
    ok, data = _ask(section="energy and coal")
    assert ok and [s["level"] for s in data["sections"]] == ["intermediate"]
    assert "at most 6.6" in data["sections"][0]["text"] and "{{" not in data["sections"][0]["text"]
    ok, data = _ask(section="no such thing")
    assert not ok and "basic: Common mistakes" in data["sections"]


def test_1032_read_guide_says_the_numbers_are_vanillas_in_a_mod():
    index = SimpleNamespace(playset=SimpleNamespace(name="kaiserreich", dlcs=None))
    ok, data = _ask(index=index, level="intermediate", section="Energy and coal")
    assert ok and "mod" in data["note"]
    ok, data = _ask(index=index, level="intermediate", section="Leaders")
    assert ok and "note" not in data


def test_1032_the_play_ai_look_reads_the_same_guide():
    from hoi4_harness import hooks

    hooks.load()
    assert "guide" in hooks.VIEWS
    ctx = SimpleNamespace(index=SimpleNamespace(playset=SimpleNamespace(name="vanilla", dlcs=frozenset())))
    assert guide_view.guide(ctx, "advanced")["level"] == "advanced"
    assert guide_view.guide(ctx, None)["level"] == "intermediate"
    (found,) = guide_view.guide(ctx, "expert:Ending a war")["sections"]
    assert "Work back from surrender" in found["text"]


# --- DLC ----------------------------------------------------------------------------------------


def test_1032_advice_for_a_dlc_the_game_lacks_is_left_out():
    without = guidance.full_guide(dlcs={"No Step Back"})
    assert "headquarters is a unit on the map" not in without and "Dispersed Operations" not in without
    assert "Siege Artillery" not in without
    owned = guidance.full_guide(dlcs={TAOG, GOTT})
    assert "headquarters is a unit on the map" in owned and "Dispersed Operations" in owned
    assert "Siege Artillery" in owned and "[[" not in owned
    unknown = guidance.full_guide()
    assert f"needs the {TAOG} DLC; this run does not know" in unknown and "[[" not in unknown
    assert "Army headquarters" not in guidance.load("strategy", dlcs=set())


def test_1032_every_dlc_mark_names_a_dlc_the_game_tests():
    from hoi4_harness.dlc import KNOWN_DLCS

    names = [n for level in guidance.LEVELS for n in re.findall(r"^\[\[dlc ([^\]]+)\]\]$",
                                                               guidance.level_source(level), re.M)]
    assert names and set(names) <= set(KNOWN_DLCS)


# --- the owner's rules --------------------------------------------------------------------------


def test_1032_the_guide_is_reference_without_persona_console_or_lobby_rules():
    text = guidance.load("strategy") + guidance.full_guide()
    assert "Use it, ignore it or go against it" in text
    for banned in (r"\byou are (a|an|the) ", r"\btilde\b", r"\bthe console\b", r"\blobby\b",
                   r"\banti-cheat\b", r"\bexploits?\b(?! at)"):
        hits = [m[0] for m in re.finditer(rf".{{0,30}}{banned}.{{0,30}}", text, re.I)]
        hits = [h for h in hits if "motorised or mechanised that exploits" not in h.lower()]
        assert hits == [], hits
    expert = guidance.level_text("expert")
    assert "must never be used in a multiplayer game" in expert
