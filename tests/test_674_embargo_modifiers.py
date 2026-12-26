"""#674: the embargo's price and tension threshold are the screen's for the sender: the base
defines (EMBARGO_COST 100, EMBARGO_THREAT_THRESHOLD 30) scaled in script by the sender's
embargo_cost_factor and embargo_threshold_factor. A tiny evaluator runs the compiled variable
arithmetic for a democratic sender (-0.5 and -0.5) and a fascist one (cost +1)."""

from __future__ import annotations

import re

from hoi4_harness import diplo_live


def _run(me: str, target_tension: float, pp: float, mods: dict[str, float]) -> dict:
    """Evaluate the set/add/multiply/subtract_from_variable chain of embargo_before, then the
    guard's two check_variables, for one sender and one target."""
    text = diplo_live.embargo_before(me)
    scopes = {"T": {}, me: {}}
    reads = {"has_added_tension_amount": target_tension, "political_power": pp,
             **{f"modifier@{k}": v for k, v in mods.items()}}
    scope = "T"
    for m in re.finditer(r"(\w+) = \{ (\S+) = (\S+) \}|(\w+) = \{|\}", text):
        if m.group(4):
            scope = m.group(4)
            continue
        if m.group(0) == "}":
            scope = "T"
            continue
        verb, var, raw = m.groups()[:3]
        if "." in raw:
            owner, name = raw.split(".")
            value = scopes[owner][name]
        else:
            value = reads.get(raw, scopes[scope].get(raw))
            value = float(raw) if value is None else value
        held = scopes[scope].get(var, 0.0)
        scopes[scope][var] = {"set_variable": value, "add_to_variable": held + value,
                              "multiply_variable": held * value,
                              "subtract_from_variable": held - value}[verb]
    tn, t, c, left = diplo_live.EMBARGO_VARS
    return {"price": scopes[me][c], "threshold": scopes[me][t],
            "allowed": scopes["T"][tn] > -0.001 and scopes[me][left] > -0.01}


DEMOCRATIC = {"embargo_cost_factor": -0.5, "embargo_threshold_factor": -0.5}
FASCIST = {"embargo_cost_factor": 1.0, "embargo_threshold_factor": 0.0}


def test_674_a_democratic_sender_pays_50_and_needs_15_tension():
    got = _run("ENG", target_tension=20, pp=60, mods=DEMOCRATIC)
    assert (got["price"], got["threshold"], got["allowed"]) == (50.0, 15.0, True)
    assert not _run("ENG", target_tension=10, pp=60, mods=DEMOCRATIC)["allowed"]


def test_674_a_fascist_sender_pays_200():
    got = _run("GER", target_tension=40, pp=150, mods=FASCIST)
    assert (got["price"], got["threshold"], got["allowed"]) == (200.0, 30.0, False)
    assert _run("GER", target_tension=40, pp=200, mods=FASCIST)["allowed"]


def test_674_the_guard_and_the_charge_read_the_worked_out_price():
    guard, effect, _mark = diplo_live.embargo_inner("GER", lift=False)
    assert "check_variable = { llmb_em_tn > -0.001 }" in guard
    assert "GER = { check_variable = { llmb_em_left > -0.01 } }" in guard
    assert "add_political_power = llmb_em_c" in effect and "-100" not in effect
    line = " ".join(diplo_live.plan_lines("trade_embargo", {"target": "FRA"}, "GER"))
    assert line.index(diplo_live.embargo_before("GER")) < line.index("send_embargo")
    body = diplo_live.live_body("trade_embargo", 0)("GER", {"target": "FRA"})
    assert body.index("llmb_em_tn = has_added_tension_amount") < body.index("send_embargo")
