"""#1041: vanilla 1.20.2.1's numbers, opinions and openings reach the model in a vanilla game only. How
far a playset is from vanilla is read from what its mods override, and these tests read the text the
model is given: the prompt, read_guide, look view=guide, the briefing, the skill and the economy check."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import briefing, economy_check, guidance, guide_view, playbook, skills, world
from hoi4_harness.adapters.mock import MockAdapter
from hoi4_harness.agent.prompts import build_system, system_for
from hoi4_harness.config import HarnessConfig
from hoi4_harness.env import HOI4Env
from hoi4_harness.guidance import scope as S
from hoi4_harness.identifiers import Playset
from hoi4_harness.types import ActionCall

WORKSHOP = Path("C:/Program Files (x86)/Steam/steamapps/workshop/content/394360")
GAME = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
#: Facts that are vanilla's and that each pack, level or playbook states somewhere.
VANILLA_FACTS = ("vanilla 1.20.2.1 only", "[opinion", "Grand Battleplan", "Heavy Weapons Compan",
                 "1938", "September", "Playbook", "Civilian Economy", "about twenty", "150+",
                 "compound; military")


def _file(root: Path, name: str, text: str = "x = 1\n") -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def game(tmp_path):
    root = tmp_path / "game"
    for folder in S.WORLD:
        for i in range(4):
            _file(root, f"{folder}/base_{i}.txt")
    _file(root, "history/countries/GER - Germany.txt")
    _file(root, "common/national_focus/germany.txt",
          "focus_tree = { country = { modifier = { tag = GER } } }\n")
    return root


def _mod(tmp_path, game, name, files=(), replace=()):
    root = tmp_path / name
    _file(root, "descriptor.mod", f'name = "{name}"\n' + "".join(f'replace_path = "{r}"\n' for r in replace))
    for file, text in dict(files).items():
        _file(root, file, text)
    return SimpleNamespace(playset=Playset.from_paths(game, [root]))


@pytest.fixture
def conversion(tmp_path, game):
    return _mod(tmp_path, game, "Other World", {"common/doctrines/a.txt": "x", "common/ideas/a.txt": "x"},
                replace=("history/states", "history/countries", "common/national_focus"))


@pytest.fixture
def small(tmp_path, game):
    return _mod(tmp_path, game, "Better Rifles", {"common/units/a.txt": "x", "common/defines/a.lua": "x",
                                                  "gfx/a.txt": "x"})


def _prompt(index, pack="strategy", **config):
    config = HarnessConfig(guidance=pack, country="GER", campaign=True, **config)
    return system_for(config, index)


def _everything(index) -> str:
    """Each text about playing well that a run on this playset can show the model."""
    env = HOI4Env(MockAdapter(), HarnessConfig())
    env.index = index
    out = [_prompt(index, pack) for pack in guidance.available() if pack not in ("none",)]
    for level in guidance.LEVELS:
        listed = json.loads(env.query(ActionCall(name="read_guide", arguments={"level": level},
                                                 call_id="1")).message)
        out += [*listed["sections"], listed.get("note", "")]
        for title in listed["sections"]:
            ctx = SimpleNamespace(index=index)
            out += [s["text"] for s in guide_view.guide(ctx, f"{level}:{title}")["sections"]]
    out.append(briefing.guide_text(index.playset))
    out.append(skills.skills_section(HarnessConfig(guidance="none", skills=["hoi4-strategy"]), index))
    return "\n".join(out)


# --- how far from vanilla -----------------------------------------------------------------------


def test_1041_the_kind_comes_from_what_is_overridden(tmp_path, game, conversion, small):
    assert S.of(None).kind == S.of(Playset.from_paths(game)).kind == "vanilla"
    assert S.of(conversion.playset).kind == "conversion"
    assert S.of(small.playset).kind == "modded"
    # no replace_path, but most of the game's own files overridden: also another world
    over = {f"{folder}/base_{i}.txt": "y" for folder in S.WORLD[:3] for i in range(3)}
    assert S.of(_mod(tmp_path, game, "Overwriter", over).playset).kind == "conversion"
    # one replaced folder is a rework, not a new world
    one = _mod(tmp_path, game, "Trees", replace=("common/national_focus",))
    assert S.of(one.playset).kind == "modded"


def test_1041_the_bridge_mod_alone_is_vanilla(game):
    bridge = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
    assert S.of(Playset.from_paths(game, [bridge])).kind == "vanilla"


@pytest.mark.skipif(not (WORKSHOP / "2076426030").is_dir(), reason="needs KaiserreduX from the Workshop")
def test_1041_kaiserredux_is_a_conversion_and_its_germany_gets_no_opening():
    index = SimpleNamespace(playset=Playset.from_paths(GAME, [WORKSHOP / "2076426030"]))
    assert S.of(index.playset).kind == "conversion"
    text = _everything(index)
    assert [f for f in VANILLA_FACTS if f in text] == []
    assert "Research and doctrines (common/doctrines)" in text


# --- the text the model reads -------------------------------------------------------------------


def test_1041_vanilla_has_the_facts_and_says_they_are_vanillas(game):
    index = SimpleNamespace(playset=Playset.from_paths(game))
    text = _everything(index)
    assert [f for f in VANILLA_FACTS if f not in text] == []
    assert "is for vanilla 1.20.2.1 only" in guidance.load("strategy")
    assert "opening for vanilla 1.20.2.1 only: an opinion" in _prompt(index)
    for level in guidance.LEVELS:
        assert "is for vanilla 1.20.2.1 only" in guidance.skill_files()[f"{level}.md"]


def test_1041_every_verified_number_opinion_and_date_is_in_a_section_marked_vanilla():
    for level in guidance.LEVELS:
        for title, body in guidance._split(guidance.level_source(level))[1]:
            if guidance.VANILLA_MARK in title:
                continue
            body = guidance._only(body, S.Scope("conversion"))
            assert "{{" not in body and "[opinion" not in body, (level, title)
            assert not re.search(r"\d", re.sub(r"(?m)^\d+\. ", "", body)), (level, title)


def test_1041_a_total_conversion_gets_no_vanilla_fact(conversion):
    text = _everything(conversion)
    assert [f for f in VANILLA_FACTS if f in text] == []
    prompt = _prompt(conversion)
    assert "Other World replaces the base game's countries, focus trees and history" in prompt
    assert "How a battle is decided" in prompt                                 # the engine stays
    assert "Research and doctrines (common/doctrines)" in prompt               # what the mod changes goes
    # what it does not change stays
    assert "Division design" in prompt
    assert "Division design" not in prompt.split("Also left out")[1].split("\n")[0]


def test_1041_a_small_mod_gets_the_guide_with_the_folders_it_changes(small):
    prompt = _prompt(small)
    assert "adds Better Rifles, which changes: common/defines, common/units." in prompt
    assert "the playset's files win over anything the guide says" in prompt
    assert "Combat width and planning*" in prompt
    assert "# Playbook: Germany" in prompt
    data = guide_view.guide(SimpleNamespace(index=small), "Combat width")
    assert "Better Rifles" in data["note"] and "70" in data["sections"][0]["text"]


def test_1041_a_small_mod_with_its_own_germany_gets_no_german_opening(tmp_path, game):
    tree = {"common/national_focus/new.txt": "focus_tree = { country = { modifier = { tag = GER } } }"}
    start = {"history/countries/GER - Reich.txt": "x"}
    for name, files in (("Tree", tree), ("Start", start)):
        index = _mod(tmp_path, game, name, files)
        assert "# Playbook" not in _prompt(index)
        assert playbook.holds("FRA", S.of(index.playset))


def test_1041_a_mod_known_only_by_name_gets_no_vanilla_fact():
    text = build_system("strategy", campaign=True, country="GER", playset="Some Mod")
    assert [f for f in VANILLA_FACTS if f in text] == []


# --- the economy check --------------------------------------------------------------------------


def _economy(index, monkeypatch):
    seen = {}
    monkeypatch.setattr(economy_check, "checks", lambda *a, **k: seen.update(k) or [])
    pic = SimpleNamespace(world=None, own=[], me="GER", production=[], industry={}, date="1938-02-01")
    world._economy_lines(pic, ["civilian_economy"], index)
    return seen["conversion"], seen["dated"]


def test_1041_the_brief_judges_the_economy_by_vanillas_calendar_in_vanilla_only(
        monkeypatch, game, conversion, small):
    assert _economy(SimpleNamespace(playset=Playset.from_paths(game)), monkeypatch) == (False, True)
    assert _economy(small, monkeypatch) == (False, True)
    assert _economy(conversion, monkeypatch) == (True, False)


def test_1041_a_conversion_is_not_told_vanillas_economy_advice():
    lines = [SimpleNamespace(equipment="laser_rifle", factories=5)]
    args = (lines, {"mil": 30}, 5, ["civilian_economy"])
    vanilla = economy_check.checks(*args, True, "1939-01-01", stockpile={"laser_rifle": 9000})
    assert any("fighter" in x for x in vanilla) and any("templates" in x for x in vanilla)
    assert any("rifle stockpile" in x for x in vanilla)
    other = economy_check.checks(*args, True, "1939-01-01", stockpile={"laser_rifle": 9000}, conversion=True)
    assert other == ["at war on civilian_economy: raise the economy law"]
    assert economy_check.checks(*args[:2], 1, args[3], False, "1939-01-01", "1938-01-01",
                                conversion=True) == []
