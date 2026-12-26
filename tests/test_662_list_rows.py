"""#662 Window numbers drawn in a list row: the probe reads each row.

The invented mod in tests/fixtures/row_mod draws three lists in SWE's ledger window: one changes
scope to each row (``global.SWE_partners``), one keeps the country's scope and names the row
``debt``/``slot`` (``SWE_debts``), and one has no array.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import surface_page as page
from hoi4_harness import surface_probe as P
from hoi4_harness.modcontext.catalog import ROW_CAP, SurfaceCatalog

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
MOD = HERE / "fixtures" / "row_mod"
TRUST = "window_var:SWE_ledger_gui.THIS.SWE_trust"
DEBT = "window_var:SWE_ledger_gui.debt"


@pytest.fixture(scope="module")
def cat():
    return SurfaceCatalog.from_paths(GAME, [MOD])


@pytest.fixture(scope="module")
def layout(cat):
    return P.build_layout(cat, "SWE")


@pytest.fixture(autouse=True)
def _clean_states():
    page.reset()
    yield
    page.reset()


def _numbers(cat) -> dict:
    return {it.id: it for it in cat.items("SWE") if it.kind == "window_var"}


def _win(layout, key):
    return next(w for w in layout.windows if w.key == key)


def test_662_a_number_drawn_in_a_list_row_with_an_array_is_readable(cat):
    n = _numbers(cat)
    trust = n["SWE_ledger_gui.THIS.SWE_trust"]
    assert trust.fidelity != "no"
    assert "walks global.SWE_partners" in trust.fidelity_reason
    assert trust.extra["row"] == {"array": "global.SWE_partners", "change_scope": True,
                                  "value": "v", "index": "i"}
    debt = n["SWE_ledger_gui.debt"]
    assert debt.fidelity != "no"
    assert debt.extra["row"]["value"] == "debt" and debt.extra["row"]["index"] == "slot"


def test_662_a_list_row_with_no_array_stays_refused_with_its_reason(cat, layout):
    rumour = _numbers(cat)["SWE_ledger_gui.THIS.SWE_rumour_weight"]
    assert rumour.fidelity == "no"
    assert "list row" in rumour.fidelity_reason and "no walkable array" in rumour.fidelity_reason
    assert not any(w.key.endswith("SWE_rumour_weight") for w in layout.windows)


def test_662_the_probe_walks_the_array_as_the_window_does_and_logs_each_row_up_to_the_cap(cat, layout):
    text = P.probe_script(cat, "SWE", layout)
    trust, debt = _win(layout, TRUST), _win(layout, DEBT)
    scoped = next(line for line in text.splitlines() if f"|w={trust.w}|r=" in line)
    assert "for_each_scope_loop = { array = global.SWE_partners" in scoped
    assert f"check_variable = {{ llmb_spr < {ROW_CAP} }}" in scoped
    # In a row's scope THIS is the row: the tag is written out.
    assert f"tag=SWE|h={layout.playset_hash}|w={trust.w}|r=[?llmb_spr]|v=[?THIS.SWE_trust]" in scoped
    assert "add_to_temp_variable = { llmb_spr = 1 }" in scoped
    plain = next(line for line in text.splitlines() if f"|w={debt.w}|r=" in line)
    assert "for_each_loop = { array = SWE_debts value = debt index = slot" in plain
    assert "|v=[?debt]" in plain
    assert text.count("{") == text.count("}")


def test_662_the_surfaces_page_shows_the_values_by_row(layout):
    trust, debt = _win(layout, TRUST), _win(layout, DEBT)
    lines, _ = P.simulate(layout, {}, windows={trust.w: ["3", "7"], debt.w: ["120"]})
    assert any(f"|w={trust.w}|r=1|v=7" in line for line in lines)
    state = P.SurfaceState("SWE")
    state.feed(lines)
    assert state.windows[trust.w]["rows"] == {0: "3", 1: "7"}
    text = page.render(page.build("SWE", layout, state, {}))
    assert "row 1: 3, row 2: 7" in text
    assert "row 1: 120" in text


def test_662_rows_a_newer_run_did_not_log_are_forgotten(layout):
    trust = _win(layout, TRUST)
    state = P.SurfaceState("SWE")
    first, stored = P.simulate(layout, {}, windows={trust.w: ["3", "7", "9"]}, date="1936.1.1")
    state.feed(first)
    later, _ = P.simulate(layout, {}, windows={trust.w: ["4"]}, date="1936.1.8", full=False,
                          previous=stored)
    state.feed(later)
    assert state.windows[trust.w]["rows"] == {0: "4"}
    # Two runs on the same day: the second still starts the list over.
    again, _ = P.simulate(layout, {}, windows={trust.w: ["5", "6"]}, date="1936.1.8", full=False)
    state.feed(again)
    assert state.windows[trust.w]["rows"] == {0: "5", 1: "6"}
    assert "row 1: 5, row 2: 6" in page.render(page.build("SWE", layout, state, {}))


def test_662_the_cap_holds_in_the_fake_game_and_the_layout_keeps_rows_through_json(layout):
    trust = _win(layout, TRUST)
    lines, _ = P.simulate(layout, {}, windows={trust.w: [str(i) for i in range(ROW_CAP + 5)]})
    assert sum(1 for line in lines if f"|w={trust.w}|r=" in line) == ROW_CAP
    back = P.Layout.from_json(layout.to_json())
    assert _win(back, TRUST).rows == trust.rows and not _win(back, TRUST).change_only
