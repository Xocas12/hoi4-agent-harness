"""#487: an advisor's hire guard and charge use the price the screen shows: the base cost times
one plus the slot's cost factor (``<IdeaGroup>_cost_factor``, read as ``modifier@<slot>_cost_factor``),
not the nominal cost. Run in the fake game's script VM over the same generator the committed mod
file comes from."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness import policy_effects
from hoi4_harness import politics_live as P
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def _vm(cost: float = 150, slot: str = "political_advisor") -> tuple[ScriptVM, Country]:
    """A VM with the slot's price effect, the pay effect and one hire effect built as mod_texts
    builds every hire."""
    refused, guard, body = policy_effects.advisor_guard("XXX_minister", "XXX_minister", cost, {},
                                                        with_allowed=False, slot=slot)
    assert not refused
    before = policy_effects.advisor_price(slot, cost)[0]
    lines = P._answering("hire_minister", guard, body, before, policy_effects.advisor_clear())
    for name, effect in policy_effects.advisor_price_effects([slot]).items():
        lines += [f"{name} = {{", f"\t{effect}", "}", ""]
    vm = ScriptVM(FakeMemory(), ["\n".join(lines)])
    country = vm.countries["XXX"] = Country("XXX")
    return vm, country


def _hire(vm: ScriptVM, country: Country) -> int:
    vm.run("XXX", "hire_minister")
    assert vm.unknown == []
    return int(vm.get(country, "llmb_mb_ok"))


def test_487_a_150_pp_advisor_at_minus_50_percent_is_hired_for_75_pp():
    vm, xxx = _vm(150)
    xxx.modifiers["political_advisor_cost_factor"] = -0.5
    xxx.pp = 75
    assert _hire(vm, xxx) == 1
    assert "XXX_minister" in xxx.advisors
    assert abs(xxx.pp) < 1e-6                       # 75 spent, not 150


def test_487_short_of_the_reduced_price_nothing_is_hired_or_spent():
    vm, xxx = _vm(150)
    xxx.modifiers["political_advisor_cost_factor"] = -0.5
    xxx.pp = 74
    assert _hire(vm, xxx) == 2
    assert not xxx.advisors and xxx.pp == 74


def test_487_without_a_modifier_the_base_cost_is_charged_and_a_raised_cost_needs_more():
    vm, xxx = _vm(150)
    xxx.pp = 150
    assert _hire(vm, xxx) == 1 and abs(xxx.pp) < 1e-6
    vm, xxx = _vm(150)
    xxx.modifiers["political_advisor_cost_factor"] = 0.2           # 180
    xxx.pp = 179
    assert _hire(vm, xxx) == 2 and xxx.pp == 179
    xxx.pp = 200
    assert _hire(vm, xxx) == 1 and abs(xxx.pp - 20) < 1e-6


def test_487_a_factor_below_minus_100_percent_makes_the_hire_free_not_a_gain():
    vm, xxx = _vm(100, slot="army_chief")
    xxx.modifiers["army_chief_cost_factor"] = -1.5
    xxx.pp = 10
    assert _hire(vm, xxx) == 1 and abs(xxx.pp - 10) < 1e-6


def test_487_the_price_variables_are_cleared_taken_or_refused():
    vm, xxx = _vm(150)
    xxx.pp = 1
    assert _hire(vm, xxx) == 2
    assert all(vm.get(xxx, v) == 0 for v in policy_effects.ADVISOR_VARS)


def test_487_every_committed_hire_is_priced_by_its_slot_and_none_tests_the_nominal_cost():
    text = (MOD / P.EFFECTS_FILE).read_text(encoding="utf-8")
    blocks = text.split("\nllm_bridge_pl_hire_")[1:]
    assert len(blocks) > 3000
    heads = [b.split("\n}\n", 1)[0] for b in blocks]
    priced = [h for h in heads if "llm_bridge_pl_price_" in h]
    assert len(priced) > 3000
    # the rest cost nothing: no charge at all
    assert not any("political_power" in h for h in heads if h not in priced)
    assert not any("has_political_power" in b.split("\n}\n", 1)[0] for b in blocks)
    for slot in ("political_advisor", "high_command", "army_chief", "navy_chief", "air_chief", "theorist"):
        assert f"\n{policy_effects.advisor_price_effect(slot)} = {{" in text, slot
        assert f"modifier@{slot}_cost_factor" in text
    assert f"\n{policy_effects.ADVISOR_PAY} = {{" in text


def test_487_the_plan_route_prices_by_the_slot_too():
    plan = policy_effects.plan_advisor("minister", "XXX_minister", "XXX_minister", 150, {}, "XXX",
                                       console=False, slot="political_advisor")
    assert plan.executable
    # written out: the plan's line may run where the politics file is not loaded
    assert "set_variable = { llmb_adv_c = 150 } set_variable = { llmb_adv_f = " \
           "modifier@political_advisor_cost_factor }" in plan.line
    assert "check_variable = { llmb_adv_left > -0.01 }" in plan.line
    assert "has_political_power" not in plan.line
    assert not any("cost modifiers" in u for u in plan.unchecked)
    nominal = policy_effects.plan_advisor("minister", "XXX_minister", "XXX_minister", 150, {}, "XXX",
                                          console=False)
    assert "has_political_power > 149.99" in nominal.line       # no slot: as before, and said
    assert any("cost modifiers" in u for u in nominal.unchecked)
