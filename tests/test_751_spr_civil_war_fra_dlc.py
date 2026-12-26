"""#751: the Spain playbook gave the civil war a fixed date, and strategy.md gave France a
DLC-gated special project unconditionally. Where the install is present the two conditions are
read from it."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from hoi4_harness import guidance

GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
needs_game = pytest.mark.skipif(not (GAME / "events" / "Spain.txt").is_file(),
                                reason="needs the 1.20 install")
PLAYBOOK = Path(guidance.__file__).parent / "playbooks" / "SPR.md"


def test_751_the_spain_playbook_gives_no_fixed_date():
    text = PLAYBOOK.read_text(encoding="utf-8")
    assert "starts in July 1936" not in text
    assert "not on a fixed date" in text and "La Resistance" in text


def test_751_the_french_project_is_tied_to_gotterdammerung():
    line = next(row for row in guidance.load("strategy").splitlines() if row.startswith("- **1.20 "))
    assert "Stronghold Network" in line and "Gotterdammerung" in line


@needs_game
def test_751_the_two_conditions_are_the_installs():
    spain = (GAME / "events" / "Spain.txt").read_text(encoding="utf-8-sig", errors="replace")
    first = spain[spain.index("id = spain.1\n"):][:2000]
    assert 'NOT = { has_dlc = "La Resistance" }' in first
    assert re.search(r"mean_time_to_happen\s*=\s*\{\s*days\s*=\s*\d+", first)
    france = (GAME / "history" / "countries" / "FRA - France.txt").read_text(encoding="utf-8-sig",
                                                                              errors="replace")
    at = france.index("sp_land_stronghold_network")
    assert 'has_dlc = "Gotterdammerung"' in france[max(0, at - 300):at]
