"""#673: the guarantee guard holds the screen's two rules on who may guarantee whom. World tension
at least the guarantor's guarantee_tension (0.25 democratic, 0.4 neutral in 1.20's
00_ideologies.txt, plus its spirits'), and a target of the guarantor's own ruling ideology unless
it can_guarantee_other_ideologies (democracies). The fake game models global.threat,
modifier@<name> and has_government; the playing country stands in for ENG, a neutral and GER."""

from __future__ import annotations

from hoi4_harness import baked, memchannel, policy_effects
from test_interaction import _do, _rig


def _as(game, ideology: str, tension: float, other: bool = False):
    game.governments[game.country] = ideology
    game.modifiers.update(guarantee_tension=tension,
                          can_guarantee_other_ideologies=1.0 if other else 0.0)


def test_673_the_guard_reads_tension_and_ideology_and_the_price_effect_fills_them():
    line = policy_effects.plan_diplomacy("guarantee", "POL", "ENG").line
    guarded = line.split("limit = {", 1)[1]
    assert "check_variable = { llmb_gq_tn > -0.001 }" in guarded
    assert "OR = { check_variable = { llmb_gq_oi > 0 } has_government = POL }" in guarded
    price = policy_effects.guarantee_effects()[policy_effects.GUARANTEE_PRICE]
    assert "set_variable = { llmb_gq_tn = global.threat }" in price
    assert "subtract_from_variable = { llmb_gq_tn = modifier@guarantee_tension }" in price
    assert "set_variable = { llmb_gq_oi = modifier@can_guarantee_other_ideologies }" in price


def test_673_eng_a_democracy_at_0_percent_tension_is_refused_and_at_25_guarantees(tmp_path):
    game, channel, _ = _rig(tmp_path)
    _as(game, "democratic", 0.25, other=True)
    game.governments["POL"] = "neutrality"
    game.threat = 0.0
    assert not _do(channel, "diplomacy_act", action="guarantee", target="POL").ok
    assert game.guaranteed == set()
    game.threat = 0.25
    assert _do(channel, "diplomacy_act", action="guarantee", target="POL").ok
    assert game.guaranteed == {"POL"}                      # another ideology: a democracy may


def test_673_a_neutral_country_at_30_percent_is_refused_and_at_40_guarantees(tmp_path):
    game, channel, _ = _rig(tmp_path)
    _as(game, "neutrality", 0.4)
    game.threat = 0.3
    assert not _do(channel, "diplomacy_act", action="guarantee", target="POL").ok
    game.threat = 0.4
    assert _do(channel, "diplomacy_act", action="guarantee", target="POL").ok


def test_673_ger_fascist_cannot_guarantee_a_democracy_but_can_a_fascist_country(tmp_path):
    game, channel, _ = _rig(tmp_path)
    _as(game, "fascism", 0.0)
    game.threat = 1.0
    game.governments.update(POL="democratic", FIN="fascism")
    assert not _do(channel, "diplomacy_act", action="guarantee", target="POL").ok
    assert _do(channel, "diplomacy_act", action="guarantee", target="FIN").ok
    assert game.guaranteed == {"FIN"}
    assert not set(policy_effects.GUARANTEE_RULE_VARS) & set(game.variables)   # paid: cleared


def test_673_a_live_guard_refusal_of_a_guarantee_names_the_rules():
    order = {"name": "diplomacy_act", "arguments": {"action": "guarantee", "target": "POL"}}
    delivery = baked.Delivery("ENG", None, enabled=True)
    out, why, final = delivery._outcome("diplomacy_act", memchannel.Ack(1, 15, (), 2, 0.1, 1), order)
    assert final and out.guard
    assert "guarantee_tension" in why and "can_guarantee_other_ideologies" in why
