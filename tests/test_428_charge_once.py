"""#428 (rehearsal 8): a pressed decision was charged its cost twice.

GER pressed war_building_slot (cost 50) at 50.14 political power, the act line said ok=1, and the
next day the country was at -49.15: the press charged ``add_political_power = -50`` and then
``activate_decision`` charged the cost again. The press now charges nothing on top of a decision's
activate effect; the cost clause stays in the guard, so a press the screen would block is refused
before anything is charged. Custom costs (command power, equipment, manpower) are paid by the
decision's own effect, gated by its custom_cost_trigger; a button's click effect pays its own.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import surface_ops
from hoi4_harness.modcontext import execute
from hoi4_harness.modcontext.catalog import SurfaceCatalog

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
FIXTURE_MOD = HERE / "fixtures" / "surface_mod"
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
needs_install = pytest.mark.skipif(not (INSTALL / "common").is_dir(),
                                   reason="needs the HOI4 install (read only)")
_CHARGE = re.compile(r"add_(political_power|command_power|manpower)\s*=\s*-|add_equipment_to_stockpile")


@pytest.fixture(scope="module")
def cat():
    return SurfaceCatalog.from_paths(GAME, [FIXTURE_MOD])


@pytest.fixture(scope="module")
def vanilla():
    if not (INSTALL / "common").is_dir():
        pytest.skip("needs the HOI4 install (read only)")
    return SurfaceCatalog.from_paths(INSTALL)


def _success(script: str) -> str:
    """The else branch: what runs when every guard clause holds."""
    return script[script.rindex("else = {"):]


def _guard(script: str) -> str:
    return script[:script.rindex("else = {")]


def _pp_after(item, script: str, pp: float) -> float | None:
    """Political power after one press, as the game would leave it: None when the guard refuses
    (the cost clause), else ``pp`` minus every charge the press makes and the activate effect's
    own charge of the decision's cost."""
    cost = item.cost.political_power
    if f"has_political_power > {cost - 0.01:g}" in _guard(script) and pp <= cost - 0.01:
        return None
    ok = _success(script)
    charged = sum(float(n) for n in re.findall(r"add_political_power = -([\d.]+)", ok))
    if "activate_decision" in ok or "activate_targeted_decision" in ok:
        charged += cost
    return pp - charged


def test_428_a_decision_press_charges_its_cost_once(cat):
    item = cat.item("FIN", "FIN_hold_a_vote")                       # cost 25
    script = surface_ops.press_script(cat, item, "FIN")
    assert _pp_after(item, script, 25.14) == pytest.approx(0.14)
    assert _pp_after(item, script, 60.0) == pytest.approx(35.0)
    assert "add_political_power" not in script
    assert _success(script).startswith("else = { activate_decision = FIN_hold_a_vote ")


def test_428_a_press_the_screen_would_block_charges_nothing(cat):
    item = cat.item("FIN", "FIN_hold_a_vote")
    script = surface_ops.press_script(cat, item, "FIN")
    assert _pp_after(item, script, 24.5) is None
    # the cost clause runs before the action, so political power never goes below zero
    assert script.index("has_political_power > 24.99") < script.index("activate_decision")


@needs_install
def test_428_war_building_slot_charges_50_once_from_50_14(vanilla):
    """The live case: 50.14 political power, cost 50."""
    item = vanilla.item("GER", "war_building_slot")
    assert item.cost.political_power == 50
    script = surface_ops.press_script(vanilla, item, "GER")
    assert _pp_after(item, script, 50.14) == pytest.approx(0.14)
    assert _pp_after(item, script, 49.0) is None
    live = surface_ops.dispatch_text(vanilla, "GER", ["GER", "SOV"])
    assert "activate_decision = war_building_slot" in live
    assert "add_political_power = -50 activate_decision = war_building_slot" not in live


@needs_install
def test_428_no_decision_press_charges_anything_of_its_own(vanilla):
    """Every pressable vanilla decision of five majors: the press's success branch holds no charge
    of any kind (political power, command power, manpower, equipment) outside the decision's own
    activate effect; a custom cost is gated by its custom_cost_trigger in the guard."""
    seen = {"pp": 0, "custom": 0}
    for tag in ("GER", "SOV", "USA", "JAP", "ENG"):
        for item in vanilla.pressable(tag):
            if item.kind not in surface_ops.GAME_CHARGES:
                continue
            target = None
            if item.kind == "targeted_decision":
                if not item.targets:
                    continue
                target = item.targets[0]
            try:
                script = surface_ops.press_script(vanilla, item, tag, target=target)
            except surface_ops.PressError:
                continue
            ok = _success(script)
            assert not _CHARGE.search(ok.split("activate_", 1)[0]), (tag, item.id)
            assert not _CHARGE.search(ok.split("}", 1)[-1] if "activate_targeted" in ok else
                                      ok.split(f"activate_decision = {item.id}", 1)[-1]), (tag, item.id)
            if item.cost.political_power:
                seen["pp"] += 1
                assert "has_political_power >" in _guard(script), (tag, item.id)
            if item.cost.text:
                seen["custom"] += 1
                assert "custom_cost_trigger" in [c.label for c in item.guard], (tag, item.id)
    assert seen["pp"] > 50 and seen["custom"] > 3, seen


def test_428_a_button_whose_click_pays_is_charged_once_by_its_effect(cat):
    item = cat.item("FIN", "FIN_council_gui.fin_call_session_click")
    script = surface_ops.press_script(cat, item, "FIN")
    assert script.count("add_political_power = -20") == 1


def test_428_the_console_take_charges_once_too(cat):
    """modcontext/execute.py made the same assumption as the press."""
    decision = cat.ctx.decisions()["swe_cheap"]                     # cost 25
    plan = execute.plan_decision(decision, "SWE")
    assert "has_political_power > 24.99" in plan.line
    assert "add_political_power" not in plan.line and "activate_decision = swe_cheap" in plan.line
