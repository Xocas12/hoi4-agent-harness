"""#745: the strategy sheet said a late tech is cheaper and the first MIO size-up is 700 funds.

1.20 has an ahead-of-time penalty and no behind-time discount, and the size-up cost is
700 + 100 x (size + 1)^1.8. Where the install is present the defines are read from it.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from hoi4_harness import guidance

GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
DEFINES = GAME / "common" / "defines" / "00_defines.lua"
needs_game = pytest.mark.skipif(not DEFINES.is_file(), reason="needs the 1.20 install")


def _sheet() -> str:
    return guidance.full_guide()


def _define(text: str, name: str) -> float:
    return float(re.search(rf"\b{name}\s*=\s*(-?[\d.]+)", text).group(1))


def test_745_the_sheet_offers_no_discount_for_a_late_tech():
    text = _sheet()
    assert "techs behind it cost less" not in text
    assert "researching it after lowers it" not in text
    assert "A late tech is a bargain" not in text
    assert "no discount" in text


def test_745_the_sheet_gives_the_size_up_formula_from_the_three_defines():
    text = _sheet()
    assert "The first size-up needs 700 funds" not in text
    line = next(row for row in text.splitlines() if row.startswith("- **Growth.**"))
    assert "700 funds plus 100 times (size + one) to the power 1.8" in line
    marked = dict((fact, shown) for shown, fact in guidance.marked_numbers("advanced"))
    assert (marked["FUNDS_FOR_SIZE_UP"], marked["FUNDS_FOR_SIZE_UP_LEVEL_FACTOR"],
            marked["FUNDS_FOR_SIZE_UP_LEVEL_POW"]) == ("700", "100", "1.8")


@needs_game
def test_745_the_size_up_numbers_are_the_installs():
    text = DEFINES.read_text(encoding="utf-8", errors="replace")
    base = _define(text, "FUNDS_FOR_SIZE_UP")
    factor = _define(text, "FUNDS_FOR_SIZE_UP_LEVEL_FACTOR")
    power = _define(text, "FUNDS_FOR_SIZE_UP_LEVEL_POW")
    first = base + factor * 1 ** power
    second = base + factor * 2 ** power
    assert round(first) == 800
    assert round(second, -1) == 1050          # "about 1,050"


@needs_game
def test_745_the_install_has_an_ahead_penalty_and_no_behind_discount():
    text = DEFINES.read_text(encoding="utf-8", errors="replace")
    assert _define(text, "BASE_YEAR_AHEAD_PENALTY_FACTOR") > 0
    behind = {n for n in re.findall(r"\b([A-Z_]*BEHIND[A-Z_]*)\s*=", text)
              if re.search(r"RESEARCH|TECH|YEAR", n)}
    # The only one is an AI research weight, not a cost rule.
    assert behind <= {"RESEARCH_YEARS_BEHIND_FACTOR"}, behind
