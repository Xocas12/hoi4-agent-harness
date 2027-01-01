"""#673: the guarantee guard holds the screen's two rules on who may guarantee whom. World tension
at least the guarantor's guarantee_tension (0.25 democratic, 0.4 neutral in 1.20's
00_ideologies.txt, plus its spirits'), and a target of the guarantor's own ruling ideology unless
it can_guarantee_other_ideologies (democracies). The fake game models global.threat,
modifier@<name> and has_government; the playing country stands in for ENG, a neutral and GER."""

from __future__ import annotations

from hoi4_harness import baked, mb_ops, memchannel, policy_effects
from hoi4_harness.fakegame import parse_script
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


def test_673_a_refusal_of_the_live_op_names_the_one_rule_that_failed(tmp_path):
    game, channel, _ = _rig(tmp_path)
    tag = game.country
    ops = mb_ops.core_ops(mb_ops.baked_body_fn(channel))
    op = next(o for o in ops if o.op == 15)
    log = tmp_path / "ops.log"

    def refused(target) -> str:
        """The op's leaf in the fake game, then what the delivery says of its ok=2."""
        before = len(game.guaranteed)
        seen: list[str] = []
        game._log = seen.append
        leaf = mb_ops._leaf(op, tag, {"action": "guarantee", "target": target})
        game._effects(parse_script(leaf), {"country": True})
        assert len(game.guaranteed) == before
        log.write_text("".join(f"[1][1939.9.1.1]: {line}\n" for line in seen), encoding="utf-8")
        delivery = baked.Delivery(tag, None, enabled=True)
        delivery.game_log_of = lambda: log
        order = {"name": "diplomacy_act", "arguments": {"action": "guarantee", "target": target}}
        return delivery._outcome("diplomacy_act", memchannel.Ack(1, 15, (), 2, 0.1, 1), order)[1]

    _as(game, "neutrality", 0.4)
    game.governments.update(POL="neutrality", FIN="fascism")
    game.threat = 0.3
    why = refused("POL")
    assert "guarantee_tension" in why
    assert "can_guarantee" not in why and "political power (" not in why
    game.threat = 0.4
    why = refused("FIN")
    assert "can_guarantee_other_ideologies" in why and "guarantee_tension" not in why
    game.world.state.political_power = 1.0
    why = refused("POL")
    assert "political power" in why and "guarantee_tension" not in why and "can_guar" not in why
