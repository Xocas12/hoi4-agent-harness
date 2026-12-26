"""#459: plan orders that skipped what the 1.20 screen charges or requires.

(1) trade_embargo charges 100 political power and needs the target's 30 generated tension, as
the live op does (common/defines/00_defines.lua:270-272); (2) grant_license is the answer to
their requests, never create_production_license unasked (no 1.20 button offers a licence,
diplomacy_l_english.yml:382-401); (3) release_subject is refused (no button frees a subject);
(4) a guarantee costs GUARANTEE_COST for each guarantee held plus this one (00_defines.lua:169,
GUARANTEEE_COST2 diplomacy_l_english.yml:708); (6) a targeted decision's triggers run in the
country's scope with FROM as the target (common/decisions/_documentation.md:31-32).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import baked, baked_effects, diplo_live, policy_effects
from hoi4_harness.identifiers import IdentifierIndex, Playset
from hoi4_harness.modcontext.execute import plan_decision
from test_interaction import _do, _rig

FIX = Path(__file__).parent / "fixtures" / "modctx"


def _plan(name, args, tag="GER"):
    return " ".join(baked_effects.compile_order(name, args, tag, None))


# --- (1) trade_embargo ---------------------------------------------------------------------------


def test_459_plan_embargo_charges_100_pp_and_needs_30_generated_tension():
    line = _plan("trade_embargo", {"target": "FRA"})
    # #674: scaled by the sender's embargo_cost_factor and embargo_threshold_factor
    assert "set_variable = { llmb_em_tn = has_added_tension_amount }" in line
    assert "multiply_variable = { llmb_em_t = 30 }" in line
    assert "multiply_variable = { llmb_em_c = 100 }" in line and "add_political_power = llmb_em_c" in line
    assert "send_embargo = PREV" in line
    # the plan compiles the live op's click (one click, one price)
    assert line == " ".join(diplo_live.plan_lines("trade_embargo", {"target": "FRA"}, "GER"))


def test_459_plan_embargo_lift_stays_free():
    line = _plan("trade_embargo", {"target": "FRA", "lift": True})
    assert "break_embargo = PREV" in line and "is_embargoed_by = GER" in line
    assert "political_power" not in line and "tension" not in line


# --- (2) grant_license -----------------------------------------------------------------------------


def test_459_plan_grant_license_is_the_steered_answer_not_a_licence_given_unasked():
    line = _plan("grant_license", {"target": "ITA", "equipment": "infantry_equipment_1"})
    assert "create_production_license" not in line
    assert line == " ".join(diplo_live.plan_lines("grant_license", {"target": "ITA"}, "GER"))
    assert diplo_live.var("GER", "request_licensed_production") in line
    assert "equipment" not in baked_effects.ORDERS["grant_license"].parameters["required"]


# --- (3) release_subject ---------------------------------------------------------------------------


def test_459_release_subject_is_refused_in_the_plan_with_the_reason():
    assert "release_subject" not in baked_effects.ORDERS
    with pytest.raises(baked.PlanError) as err:
        baked._order(None, "GER", {"name": "release_subject", "arguments": {"target": "SLO"}})
    assert "no 1.20 button frees a subject" in str(err.value)


# --- (4) guarantee ---------------------------------------------------------------------------------


def test_459_guarantee_line_prices_each_guarantee_held_plus_this_one():
    plan = policy_effects.plan_diplomacy("guarantee", "POL", "SWE")
    assert plan.executable and plan.cost == 15
    line = plan.line
    # the price is worked out before the guard, tested in it, and taken inside it
    assert line.index("llm_bridge_guarantee_price = yes") < line.index("limit = {")
    guarded = line.split("limit = {", 1)[1]
    assert "check_variable = { llmb_gq_left > -0.01 }" in guarded
    assert guarded.index("llm_bridge_guarantee_pay = yes") < guarded.index("give_guarantee = POL")
    price = policy_effects.guarantee_effects()["llm_bridge_guarantee_price"]
    assert "every_other_country = { limit = { is_guaranteed_by = PREV } PREV = { add_to_variable" in price
    assert "multiply_variable = { llmb_gq_n = 15 }" in price
    assert "set_variable = { llmb_gq_left = political_power }" in price


def test_459_the_committed_guarantee_effects_are_generated_and_documented():
    from hoi4_harness import mod_docs

    mod = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
    text = (mod / policy_effects.GUARANTEE_FILE).read_text(encoding="utf-8")
    assert text == policy_effects.guarantee_text()
    checker = mod_docs.Checker(mod_docs.load_snapshot(), set())
    checker.file(policy_effects.GUARANTEE_FILE, text)
    assert checker.missing == []


def test_459_guarantee_in_the_game_charges_15_then_30_and_waits_when_short(tmp_path, monkeypatch):
    from hoi4_harness.adapters import mock

    monkeypatch.setattr(mock, "PP_PER_DAY", 0.0)        # only the clicks move political power
    game, channel, _ = _rig(tmp_path, political_power=40.0)
    first = _do(channel, "diplomacy_act", action="guarantee", target="POL")
    assert first.ok and game.guaranteed == {"POL"}
    assert game.world.state.political_power == pytest.approx(25.0)      # 15 for the first
    second = _do(channel, "diplomacy_act", action="guarantee", target="FIN")
    assert not second.ok and game.guaranteed == {"POL"}                  # 30 needed, 25 held
    assert game.world.state.political_power == pytest.approx(25.0)      # nothing taken
    game.world.state.political_power = 30.0
    third = _do(channel, "diplomacy_act", action="guarantee", target="FIN")
    assert third.ok and game.guaranteed == {"POL", "FIN"}
    assert game.world.state.political_power == pytest.approx(0.0)       # 30 for the second
    assert not set(policy_effects.GUARANTEE_VARS) & set(game.variables)


# --- (6) targeted decisions ------------------------------------------------------------------------


def test_459_targeted_decision_runs_in_the_countrys_scope_with_from_as_target():
    index = IdentifierIndex.build(Playset.from_paths(FIX / "game"))
    ctx = index.mod_context()
    plan = plan_decision(ctx.find_decision("swe_from_reader"), "SWE", "FIN")
    assert plan.executable
    assert plan.line == ("eval_effect SWE = { if = { limit = { FIN = { is_ally_with = ROOT } } "
                         "activate_targeted_decision = { target = FIN decision = swe_from_reader } } }")
    aid = plan_decision(ctx.find_decision("swe_aid"), "SWE", "FIN").line
    assert "ROOT = {" not in aid and "FIN = {" not in aid      # no wrapper, no target scope
    assert aid.startswith("eval_effect SWE = { if = { limit = { has_war = no is_ally_with = ROOT")
