"""Track 8: every front lever, end to end offline: the postures the mod ships, the sector batch the
model gives in one call, the live-channel ops, the reflex blocks, and the audit of what cannot be
reached."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import front_model as FM
from hoi4_harness import front_orders as FO
from hoi4_harness.modcontext.script import parse

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def _blocks(text: str) -> dict:
    return {node[0]: node[2] for node in parse(text) if isinstance(node[2], list)}


def test_every_posture_has_a_block_with_the_documented_execution_type():
    text = (MOD / FO.FILE).read_text(encoding="utf-8")
    assert text == FO.strategies()
    blocks = _blocks(text)
    want = {"push": "rush", "exploit": "rush_weak", "attack": "balanced", "careful": "careful",
            "probe": "careful", "hold": "careful"}
    for order, pace in want.items():
        body = blocks[f"llmb_front_{order}"]
        controls = [v for k, _, v in body if k == "ai_strategy"
                    and ("type", "=", "front_control") in v]
        assert len(controls) == 1, order
        assert ("execution_type", "=", pace) in controls[0], order
    # careful keeps the offensive on without pokes; hold switches it off
    careful = [v for k, _, v in blocks["llmb_front_careful"] if k == "ai_strategy"][0]
    assert ("execute_order", "=", "yes") in careful and ("manual_attack", "=", "no") in careful
    hold = [v for k, _, v in blocks["llmb_front_hold"] if k == "ai_strategy"][0]
    assert ("execute_order", "=", "no") in hold


def test_reflex_blocks_sit_below_model_orders_and_only_steer_their_own_side():
    text = FO.strategies()
    assert "llmb_front_reflex = {" in text and "llmb_front_retake = {" in text
    assert f"priority = {FO.REFLEX_PRIORITY}" in text and FO.REFLEX_PRIORITY < FO.PRIORITY
    # the reflex flag is on an own state: its controller must be at war with the front's enemy
    assert "has_state_flag = llmb_front_reflex CONTROLLER = { has_war_with = FROM }" in text
    # the retake flag is on the enemy's state
    assert "has_state_flag = llmb_front_retake is_controlled_by = FROM" in text
    # a model order never clears the timed reflex flags
    assert "llmb_front_reflex" not in FO.effect(5, "clear")


def test_an_order_with_a_tag_logs_a_forder_line_with_no_token_to_expand():
    body = FO.effect(42, "exploit", "SOV")
    assert body.startswith("42 = { clr_state_flag = llmb_front_push")
    assert "set_state_flag = llmb_front_exploit }" in body
    assert body.endswith('log = "LLMB|v5|forder|tag=SOV|state=42|order=exploit"')
    assert "[" not in body


def _sector(key="GER:R1", own=(1, 2), foe=(10, 11, 12), best=None):
    return FM.Sector(key, "GER", "Belarus", 1, list(own), list(foe), odds_state=best)


def test_a_sector_posture_flags_the_right_side_and_the_best_approach_first():
    sec = _sector(best=12)
    assert FO.sector_states(sec, "push") == [12, 10, 11]
    assert FO.sector_states(sec, "hold") == [1, 2, 10, 11, 12]
    assert FO.sector_states(sec, "reserve") == [1]
    assert FO.sector_states(sec, "clear") == [1, 2, 10, 11, 12]
    with pytest.raises(ValueError, match="not a sector posture"):
        FO.sector_states(sec, "blitz")


def test_one_call_sets_every_sector_and_names_valid_keys_on_a_typo():
    model = FM.FrontModel("SOV", "1941-06-30", None, None)
    model.fronts["GER"] = FM.Front("GER", [_sector("GER:R1"), _sector("GER:R2", (3,), (13,))])
    pairs = FO.sector_orders(model, {"GER:R1": "hold", "GER:R2": "exploit"})
    assert dict(pairs) == {1: "hold", 2: "hold", 10: "hold", 11: "hold", 12: "hold", 13: "exploit"}
    script = FO.sector_effects(model, {"GER:R2": "exploit"}, "SOV")
    assert script.count("set_state_flag = llmb_front_exploit") == 1 and "forder|tag=SOV|state=13" in script
    with pytest.raises(ValueError, match="sectors: GER:R1, GER:R2"):
        FO.sector_orders(model, {"GER:R9": "push"})


def test_live_ops_carry_only_integers_and_emit_the_same_script_as_the_inbox():
    ops = {op.name: op for op in FO.LIVE_OPS}
    assert set(ops) == {"front_order", "sector_order"}
    assert ops["front_order"].effect_body("SOV", {"state": 7, "order": "hold"}) == FO.effect(7, "hold", "SOV")
    many = ops["sector_order"].effect_body("SOV", {"states": [1, 2, 3, 4, 5, 6, 7], "order": "push"})
    assert many.count("set_state_flag = llmb_front_push") == FO.SECTOR_STATES
    with pytest.raises(ValueError):
        ops["front_order"].effect_body("SOV", {"state": 7, "order": "teleport"})
    schema = ops["front_order"].args_schema
    assert schema["properties"]["state"]["type"] == "integer"
    assert set(schema["properties"]["order"]["enum"]) == {*FO.ALL_ORDERS, "clear"}


def test_the_lever_audit_names_a_reason_for_each_unreachable_lever():
    reach = {lever["reach"] for lever in FO.LEVERS}
    assert reach <= {"script", "click", "none"}
    for lever in FO.LEVERS:
        if lever["reach"] == "none":
            assert len(lever["why"]) > 40, lever["lever"]
        else:
            assert lever.get("how") and lever.get("evidence"), lever["lever"]
    text = FO.cannot_do_text()
    assert "retreat" in text and "paradrop" in text and "assign_army_front" in text


@pytest.mark.skipif(not INSTALL.exists(), reason="HOI4 1.20 install not on this machine")
def test_every_cited_ai_strategy_line_is_where_the_audit_says():
    doc = (INSTALL / "common/ai_strategy/_documentation.md").read_text(encoding="utf-8").splitlines()
    assert "execution_type" in doc[296 - 1] and "rush_weak" in doc[296 - 1]
    assert "execute_order" in doc[297 - 1] and "manual_attack" in doc[298 - 1]
    assert doc[261 - 1].startswith("### `force_concentration_target_weight`")
    assert "ordertype" in doc[295 - 1]
    assert doc[317 - 1].startswith("### `front_unit_request`")
    assert doc[348 - 1].startswith("### `put_unit_buffers`")
    assert "state_trigger" in doc[291 - 1] and "FROM scope is enemy country" in doc[291 - 1]


def test_the_one_call_tool_compiles_or_refuses_with_the_valid_choices():
    model = FM.FrontModel("SOV", "1941-06-30", None, None)
    model.fronts["GER"] = FM.Front("GER", [_sector("GER:R1")])
    ok = FO.compile_sector_postures("SOV", model, {"GER:R1": "careful"})
    assert ok["accepted"] and ok["pp_cost"] == 0 and ok["lines"] == ["GER:R1: careful"]
    assert ok["effect"].count("set_state_flag = llmb_front_careful") == 5
    assert "forder|tag=SOV" in ok["effect"]
    assert FO.compile_sector_postures("SOV", model, {"GER:R1": "charge"})["refused"]
    assert "sectors: GER:R1" in FO.compile_sector_postures("SOV", model, {"X": "hold"})["reason"]
    schema = FO.SECTOR_TOOL["parameters"]["properties"]["postures"]["additionalProperties"]
    assert schema["enum"] == list(FO.SECTOR_POSTURES)
    assert FO.ORDER_ENUM == ["push", "exploit", "attack", "careful", "probe", "hold", "reserve",
                             "invade", "clear"]
