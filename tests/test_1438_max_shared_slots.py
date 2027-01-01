"""#1438: a state's shared slots never exceed the game's MAX_SHARED_SLOTS (25 in 1.20). EDIT-B1:
378 California on EDIT_A_END read "metropolis; shared slots 25/31, free 6" (10 for a metropolis,
x2 building-slot factor, +11 extra_shared_slots; used 9 military + 6 civilian + 10 dockyards),
and the game refused a reactor there with "slot": its free_building_slots was 0."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import industry_files as files
from hoi4_harness import industry_save, production
from test_production import SAVE, _ctx, game  # noqa: F401 - the fixture


def test_1438_californias_numbers_make_a_full_state():
    total = files.shared_slots(10, 1.0, 11, files.max_shared_slots(None))
    assert total == 25 and total - (9 + 6 + 10) == 0
    assert files.shared_slots(10, 1.0, 11) == 31          # without the cap, the old reading


def test_1438_the_cap_is_read_from_the_defines_a_mod_winning(tmp_path):
    base, mod = tmp_path / "00_defines.lua", tmp_path / "zz_mod.lua"
    base.write_text("NDefines.NBuildings = {\n\tMAX_SHARED_SLOTS = 25,\t-- Max slots\n}\n", encoding="utf-8")
    mod.write_text("NDefines.NBuildings.MAX_SHARED_SLOTS = 40\n", encoding="utf-8")
    index = SimpleNamespace(playset=SimpleNamespace(layered=lambda folder, pattern: [base, mod]))
    assert files.max_shared_slots(index) == 40
    assert files.max_shared_slots(SimpleNamespace()) == files.MAX_SHARED_SLOTS == 25


def test_1438_the_construction_view_caps_a_state_with_many_extra_slots(game):  # noqa: F811
    # Moskva: city 6 x1.2 = 7, +30 extra = 37, capped at 25; 3 used
    anchor = "\t\textra_shared_slots=1\n"
    assert SAVE.count(anchor) == 1
    game.save.write_text(SAVE.replace(anchor, "\t\textra_shared_slots=30\n"), encoding="utf-8")
    industry_save._CACHE.clear()
    out = production.construction_view(_ctx(game), None)
    moskva = next(s for s in out["states"] if s.startswith("1 Moskva"))
    assert "shared slots 3/25, free 22" in moskva
    one = production.construction_view(_ctx(game), "1")
    assert one["shared_slots"]["total"] == 25 and "at most 25" in one["shared_slots"]["from"]
