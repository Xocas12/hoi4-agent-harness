"""#649 Decisions with a variable cost: the guard tests political power against the variable
live (political_power is a country dynamic variable) instead of refusing them."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import scope_check as C
from hoi4_harness import surface_ops, surface_page
from hoi4_harness.modcontext.catalog import SurfaceCatalog

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
MODS = [HERE / "fixtures" / "minigame_mod", HERE / "fixtures" / "selection_mod"]


@pytest.fixture(scope="module")
def cat():
    return SurfaceCatalog.from_paths(GAME, MODS)


def _cost(item):
    return [c for c in item.guard if c.label == "cost"]


@pytest.mark.parametrize("ident, ref", [("SWE_reform_variable", "SWE_reform_cost"),
                                        ("SWE_reform_var_prefix", "SWE_reform_cost"),
                                        ("SWE_reform_default", "SWE_reform_cost?50")])
def test_649_a_variable_cost_is_pressable_and_tested_live(cat, ident, ref):
    item = cat.item("SWE", ident)
    assert item.fidelity == "yes", item.fidelity_reason
    (clause,) = _cost(item)
    assert clause.scope == "ROOT"
    assert clause.script == ("check_variable = { var = political_power value = "
                             f"{ref} compare = greater_than_or_equals }}")
    text = surface_ops.press_script(cat, item, "SWE")
    assert f"NOT = {{ AND = {{ {clause.script} }} }}" in text
    assert "add_political_power" not in text            # activate_decision charges it (#428)
    assert C.check(f"p = {{ {text} }}", definitions=True) == []


def test_649_a_file_constant_cost_is_read_as_its_number(cat):
    item = cat.item("SWE", "SWE_levy_constant")
    assert item.fidelity == "yes" and item.cost.political_power == 35 and item.cost.raw is None
    assert [c.script for c in _cost(item)] == ["has_political_power > 34.99"]


def test_649_other_forms_stay_refused_with_the_reason(cat):
    for ident in ("SWE_reform_maths", "SWE_levy_unknown_constant"):
        item = cat.item("SWE", ident)
        assert item.fidelity == "no" and "script value" in item.fidelity_reason, ident


def test_649_the_surfaces_page_names_the_variable_cost(cat):
    item = cat.item("SWE", "SWE_reform_default")
    assert surface_page._cost_text(item) == "cost SWE_reform_cost?50"
