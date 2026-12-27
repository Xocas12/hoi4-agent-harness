"""#1172: an order the game's guard refuses twice in a row for the same reason is held.

V1-B: ENG's repeating rules eco_early (change_law low_economic_mobilisation, every week) and
conscript (change_law limited_conscription, every 2 weeks) were refused 9 and 8 times (op 11,
ok=2 every time) and posted again each week. The planning turn, which owns the rules, was never
told; the chat saw it only among the last 8 plan facts."""

from __future__ import annotations

from hoi4_harness import baked, plan_readback, tools
from test_349_queue import Sess
from test_516_plan_readback import wired

LAW = {"name": "change_law", "arguments": {"law": "low_economic_mobilisation"}}
CONSCRIPT = {"name": "change_law", "arguments": {"law": "limited_conscription"}}
WHY = "change_law not run: the game's guard said no (political power, or the order's own condition)"
REFUSED = baked.Delivered("plan", False, text=WHY, guard=True)
LIVE = baked.Delivered("live", True, text="delivered live: the game ran it")


def _fire(r, rule, results):
    r._live_updates.append(("fired", rule["id"], dict(rule), results))
    return r.apply_live_updates()


def _setup(tmp_path, monkeypatch, rule):
    r = wired(tmp_path, monkeypatch, Sess(ready=True))
    r.plan = {**r.plan, "rules": [dict(rule)]}
    r.live_rules.add(dict(rule))
    return r


def _rule(r, rid):
    return next(x for x in r.plan["rules"] if x["id"] == rid)


def test_1172_a_repeating_rules_order_refused_twice_for_one_reason_is_held(tmp_path, monkeypatch):
    rule = {"id": "eco_early", "when": {"at_war": False}, "every_weeks": 1, "do": [LAW, CONSCRIPT],
            "live": True}
    r = _setup(tmp_path, monkeypatch, rule)
    first = _fire(r, rule, [REFUSED, LIVE])
    # (b) the first refusal is recorded on the rule; the order stays and will be tried again
    planned = _rule(r, "eco_early")
    assert planned["do"] == [LAW, CONSCRIPT]
    (entry,) = planned["refused"]
    assert entry["arguments"] == LAW["arguments"] and entry["times"] == 1
    assert entry["at"] == "1943.7.23" and entry["why"] == WHY and "held" not in entry
    assert not any("held" in f for f in first)
    assert [o["arguments"]["law"] for o in r.live_rules.rules["eco_early"]["do"]] == [
        "low_economic_mobilisation", "limited_conscription"]

    facts = _fire(r, rule, [REFUSED, LIVE])
    planned = _rule(r, "eco_early")
    # (a) held: out of the rule's orders and out of the live copy the harness judges
    assert planned["do"] == [CONSCRIPT]
    assert r.live_rules.rules["eco_early"]["do"] == [CONSCRIPT]
    # (b) the entry says it is held, how many times and how to try again
    (entry,) = planned["refused"]
    assert entry["times"] == 2 and "give the order again" in entry["held"]
    # (c) the chat prompt's plan facts say it was held, with the reason
    held = [f for f in facts if "held" in f]
    assert held and "low_economic_mobilisation" in held[0] and WHY in held[0]
    assert any("low_economic_mobilisation" in n and "held" in n for n in r.plan_news)


def test_1172_a_rule_left_with_no_orders_leaves_the_live_copy(tmp_path, monkeypatch):
    rule = {"id": "conscript", "when": {"at_war": False}, "every_weeks": 2, "do": [CONSCRIPT],
            "live": True}
    r = _setup(tmp_path, monkeypatch, rule)
    _fire(r, rule, [REFUSED])
    assert "conscript" in r.live_rules.rules
    _fire(r, rule, [REFUSED])
    assert "conscript" not in r.live_rules.rules        # (a) nothing left to post
    assert _rule(r, "conscript")["do"] == []


def test_1172_a_different_reason_starts_the_count_again(tmp_path, monkeypatch):
    rule = {"id": "eco_early", "every_weeks": 1, "do": [LAW], "live": True}
    r = _setup(tmp_path, monkeypatch, rule)
    _fire(r, rule, [REFUSED])
    other = baked.Delivered("plan", False, text="change_law not run: another reason", guard=True)
    _fire(r, rule, [other])
    (entry,) = _rule(r, "eco_early")["refused"]
    assert entry["times"] == 1 and "held" not in entry
    assert _rule(r, "eco_early")["do"] == [LAW]


def test_1172_an_accepted_order_clears_its_refusals(tmp_path, monkeypatch):
    rule = {"id": "eco_early", "every_weeks": 1, "do": [LAW], "live": True}
    r = _setup(tmp_path, monkeypatch, rule)
    _fire(r, rule, [REFUSED])
    assert _rule(r, "eco_early")["refused"][0]["times"] == 1
    _fire(r, rule, [LIVE])                              # (d) the game took it
    assert "refused" not in _rule(r, "eco_early")
    _fire(r, rule, [REFUSED])                           # one refusal again: not held
    assert _rule(r, "eco_early")["refused"][0]["times"] == 1
    assert _rule(r, "eco_early")["do"] == [LAW]
    assert r.live_rules.rules["eco_early"]["do"] == [LAW]


def test_1172_a_one_shot_rule_is_rearmed_once_then_held(tmp_path, monkeypatch):
    rule = {"id": "once", "when": {"at_war": True}, "do": [LAW], "live": True}
    r = _setup(tmp_path, monkeypatch, rule)
    rearmed = []
    real = r.live_rules.rearm
    r.live_rules.rearm = lambda rid, orders: rearmed.append((rid, orders)) or real(rid, orders)
    _fire(r, rule, [REFUSED])
    assert rearmed == [("once", [LAW])]                 # first refusal: tried again later
    assert _rule(r, "once")["refused"][0]["times"] == 1
    facts = _fire(r, rule, [REFUSED])
    assert len(rearmed) == 1                            # (a) held: not re-armed a second time
    assert "once" not in r.live_rules.rules
    assert LAW not in (_rule(r, "once").get("do") or [])
    assert any("held" in f and "low_economic_mobilisation" in f for f in facts)


def test_1172_the_plan_tool_shows_refusals_and_what_is_held():
    rule = {"id": "eco_early", "every_weeks": 1, "do": [LAW, CONSCRIPT]}
    plan_readback.note_refused(rule, CONSCRIPT, WHY, "1936.2.1")
    text = "\n".join(plan_readback.rule_lines(rule))
    assert "refused by the game 1x" in text and "will be tried again" in text
    plan_readback.note_refused(rule, CONSCRIPT, WHY, "1936.2.15")
    text = tools.ToolHost("ENG", lambda tag, p: {}, plan={"rules": [rule]})._plan({}).text
    assert "refused by the game 2x (last 1936.2.15; HELD, not sent again)" in text
    assert "limited_conscription" in text and "guard said no" in text


def test_1172_a_one_shot_order_the_game_takes_clears_its_refusal(tmp_path, monkeypatch):
    rule = {"id": "once", "when": {"at_war": True}, "do": [LAW], "live": True}
    r = _setup(tmp_path, monkeypatch, rule)
    _fire(r, rule, [REFUSED])
    assert _rule(r, "once")["refused"][0]["times"] == 1
    _fire(r, rule, [LIVE])                              # (d) re-armed, fired, the game took it
    assert "refused" not in _rule(r, "once")
    assert _rule(r, "once")["delivered"] == "live"


def test_1172_the_next_planning_turn_hears_of_the_hold_without_any_chat(tmp_path, monkeypatch):
    """All-LLM games have no chat turn: the planner's own prompt must say what is held."""
    from hoi4_harness.responder import Job

    rule = {"id": "conscript", "when": {"at_war": False}, "every_weeks": 2,
            "do": [CONSCRIPT, LAW], "live": True}
    r = _setup(tmp_path, monkeypatch, rule)
    _fire(r, rule, [REFUSED, LIVE])
    r._plan_job(Job(reasons=["a test turn"]))
    prompt = r.plan_session.prompts[-1]
    assert "Held, not sent again" not in prompt               # one refusal: not held yet
    _fire(r, rule, [REFUSED, LIVE])
    r._plan_job(Job(reasons=["a test turn"]))
    prompt = r.plan_session.prompts[-1]
    assert prompt.startswith("Planning turn for GER")
    line = next(x for x in prompt.splitlines() if x.startswith("Held, not sent again"))
    assert "rule conscript: change_law law=limited_conscription (refused 2x, last 1943.7.23" in line
    assert WHY in line and "give the order again" in line
