"""The vendored NIntel table the suite reads (tests/fixtures/defines/nintel_1_20.json) is the game's.

conftest pins fog to that copy for every test, so the fog tests mean the same on CI (no game) as
here. These tests keep the copy honest: it must build the same rules as the installed defines,
value for value and line for line, and every item fog knows must resolve from it.
"""

import json
from pathlib import Path

import pytest

from hoi4_harness import fog

VENDORED = Path(__file__).parent / "fixtures" / "defines" / "nintel_1_20.json"


def _installed_defines() -> Path | None:
    install = fog._install()
    return install / "common" / "defines" / "00_defines.lua" if install else None


def test_the_vendored_table_has_every_row_fog_knows():
    data = json.loads(VENDORED.read_text(encoding="utf-8"))
    table = fog.from_values(data["values"])
    assert table.error == ""
    assert table.missing == ()
    assert set(table.rules) == set(fog.RANGES) | set(fog.GATES)
    assert table.map_cutoffs


def test_the_suite_reads_the_vendored_table_not_the_install():
    data = json.loads(VENDORED.read_text(encoding="utf-8"))
    assert fog.load().rules == fog.from_values(data["values"]).rules
    assert fog.status() == ""


@pytest.mark.skipif(_installed_defines() is None, reason="no game install")
def test_the_vendored_table_matches_the_installed_defines():
    defines = _installed_defines()
    installed = fog.nintel_values(defines.read_text(encoding="utf-8-sig", errors="replace"))
    data = json.loads(VENDORED.read_text(encoding="utf-8"))
    vendored = {k: (v, line) for k, (v, line) in data["values"].items()}
    assert installed == vendored, "the game's NIntel changed: regenerate nintel_1_20.json"
    real = fog.parse_defines(defines.read_text(encoding="utf-8-sig", errors="replace"))
    assert real.rules == fog.from_values(data["values"]).rules
    assert real.map_cutoffs == fog.from_values(data["values"]).map_cutoffs
