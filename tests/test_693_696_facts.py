"""#693, #694, #695, #696: four things the model was told that the 1.20 install contradicts.

Each number is read from the install where it is present, so a patch that changes it fails here.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import battles as B
from hoi4_harness import guidance
from hoi4_harness.world import WorldObserver

GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
needs_game = pytest.mark.skipif(not (GAME / "common" / "defines" / "00_defines.lua").is_file(),
                                reason="needs the 1.20 install")


def _define(name: str) -> float:
    text = (GAME / "common" / "defines" / "00_defines.lua").read_text(encoding="utf-8", errors="replace")
    return float(re.search(rf"\b{name}\s*=\s*(-?[\d.]+)", text).group(1))


# --- #693 ---------------------------------------------------------------------------------------


def _battle(width):
    own = B.Side(countries=["GER"], divisions=4, front=4, width=width)
    other = B.Side(countries=["FRA"], divisions=3, front=3)
    return B.Battle("land", "1", 310, None, "plains", 30, own, other, "attacker", fort=0)


def test_693_the_two_direction_penalty_is_taken_against_the_two_direction_width():
    # plains: 70, +35 per extra direction. 110 wide is 5 over the 105 two directions give.
    (flag,) = B._flags(_battle(110))
    assert "about 5% penalty even from two directions" in flag, flag


def test_693_the_penalty_is_still_capped_at_the_games_maximum():
    (flag,) = B._flags(_battle(200))                      # (200 - 105) / 105 = 90%
    assert "about 33% penalty" in flag, flag


@needs_game
def test_693_the_cap_and_the_plains_width_are_the_installs():
    assert _define("COMBAT_OVER_WIDTH_PENALTY_MAX") == -0.33
    assert B.TERRAIN_WIDTH["plains"] == (70, 35)


# --- #694 ---------------------------------------------------------------------------------------


def _pic(day: str, stock: float, top: float = 763_500):
    own = SimpleNamespace(economy={"fuel": {"stock": stock, "max": top}})
    world = SimpleNamespace(full=SimpleNamespace(countries={"GER": own}))
    return SimpleNamespace(date=day, world=world)


def test_694_a_low_stockpile_that_is_filling_gets_no_performance_warning():
    observer = WorldObserver("GER", None)
    observer.fuel_lines(_pic("1941-01-01", 100_000))
    (line,) = observer.fuel_lines(_pic("1941-03-02", 150_000))     # 20% of capacity, +833 a day
    assert "+833 a day" in line
    assert "performance" not in line and "25%" not in line


def test_694_a_low_stockpile_that_is_draining_says_whose_fuel_the_penalty_is_on():
    observer = WorldObserver("GER", None)
    observer.fuel_lines(_pic("1941-01-01", 300_000))
    (line,) = observer.fuel_lines(_pic("1941-03-02", 150_000))
    assert "empty in about 60 days" in line
    assert "units run down their own fuel and lose performance below 25% of it" in line
    assert "armies lose performance" not in line


def test_694_the_sheet_puts_the_fuel_penalty_on_the_unit():
    sheet = guidance.load("strategy")
    assert "A unit starts losing performance when its own fuel is below 25%" in sheet
    assert "Armies start losing performance below 25% of fuel" not in sheet


# --- #695 ---------------------------------------------------------------------------------------


def test_695_the_sheet_gives_each_factory_kind_its_own_speed():
    sheet = guidance.load("strategy")
    assert ("A powered civilian factory gives 5 (military 4.5, dockyard 2.5), an unpowered one 4 "
            "(3.5, 2.0)") in sheet
    assert "civilian 4.5" not in sheet


def test_695_the_sheet_does_not_say_industrial_infrastructure_adds_energy():
    sheet = guidance.load("strategy")
    assert "add energy" not in sheet
    assert "cuts the energy that state's factories use by 7.5% per infrastructure level" in sheet
    assert "does nothing for energy" in sheet


@needs_game
def test_695_the_factory_speeds_and_the_two_buildings_are_the_installs():
    assert (_define("POWERED_FACTORY_SPEED"), _define("BASE_FACTORY_SPEED")) == (5, 4)
    assert (_define("POWERED_FACTORY_SPEED_MIL"), _define("BASE_FACTORY_SPEED_MIL")) == (4.5, 3.5)
    assert (_define("POWERED_FACTORY_SPEED_NAV"), _define("BASE_FACTORY_SPEED_NAV")) == (2.5, 2.0)
    text = (GAME / "common" / "buildings" / "00_buildings.txt").read_text(encoding="utf-8",
                                                                         errors="replace")
    energy = text[text.index("\tenergy_infrastructure = {"):text.index("\tindustrial_infrastructure = {")]
    industry = text[text.index("\tindustrial_infrastructure = {"):][:600]
    assert "local_factory_energy_consumption_per_infrastructure = -0.075" in energy
    assert "local_resource_gain_efficiency_per_infrastructure = 0.10" in industry
    assert "energy" not in industry.split("state_modifiers")[1]


# --- #696 ---------------------------------------------------------------------------------------

LAWS = {"partial mobilisation": "partial_economic_mobilisation", "war economy": "war_economy",
        "civilian economy": "civilian_economy", "total mobilisation": "tot_economic_mobilisation",
        "limited conscription": "limited_conscription", "extensive conscription": "extensive_conscription"}
_TAKE = re.compile(r"(" + "|".join(LAWS) + r") (?:as soon as|when|once)", re.I)


def _playbooks():
    folder = Path(guidance.__file__).parent / "playbooks"
    return sorted(folder.glob("*.md"))


def test_696_the_german_playbook_names_war_economy_as_the_next_law():
    text = (Path(guidance.__file__).parent / "playbooks" / "GER.md").read_text(encoding="utf-8")
    assert "war economy as soon as" in text
    assert "partial mobilisation as soon as" not in text
    assert "Germany starts on partial mobilisation" in text


@needs_game
def test_696_no_playbook_tells_a_country_to_take_a_law_it_starts_with():
    checked = 0
    for book in _playbooks():
        history = list((GAME / "history" / "countries").glob(f"{book.stem} - *.txt"))
        if not history:
            continue
        start = history[0].read_text(encoding="utf-8", errors="replace")
        for found in _TAKE.finditer(book.read_text(encoding="utf-8")):
            checked += 1
            law = LAWS[found.group(1).lower()]
            # one tab: the 1936 start's own add_ideas block, not a later bookmark's dated block
            assert not re.search(rf"^\t{law}\s*$", start, re.M), (book.name, found.group(0))
    assert checked
