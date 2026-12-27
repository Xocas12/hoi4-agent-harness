"""A21 (#1121): a war goal of ours becoming available reaches the model as the alert strip's
"Available war goal", woken through Responder.line_alerts, the live path; another country's line
says nothing. The mod keeps the targets a harness country justifies against and logs ``wgr`` once,
the day it holds a war goal against one it is not at war with."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import alerts as A
from hoi4_harness import mod_docs
from hoi4_harness.responder import Responder

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_wargoal_ready_on_actions.txt"
HEAD = "[12:00:00][1939.8.20.12]: LLMB|v5|"


def _owner(tag: str = "GER"):
    return SimpleNamespace(tag=tag, _date=lambda: "1939-08-01", interest=lambda: {tag},
                           _push=lambda *a, **k: None, _log=lambda *a: None)


def _alerts(owner, lines):
    return [a for a in Responder.line_alerts(owner, list(lines)) if a.kind == "available_wargoal"]


def test_a21_the_mod_keeps_justified_targets_and_logs_a_held_war_goal_once():
    text = ON_ACTIONS.read_text(encoding="utf-8")
    pulse = text[text.index("on_justifying_wargoal_pulse = {"):text.index("on_daily = {")]
    assert "llm_bridge_is_harness = yes" in pulse
    assert "add_to_array = { llmb_wg_pending = FROM }" in pulse
    daily = text[text.index("on_daily = {"):]
    assert "check_variable = { llmb_wg_pending^num > 0 }" in daily
    assert "limit = { ROOT = { has_wargoal_against = PREV } }" in daily
    assert "limit = { ROOT = { NOT = { has_war_with = PREV } } }" in daily
    assert 'log = "LLMB|v5|wgr|tag=[ROOT.GetTag]|other=[THIS.GetTag]|name=[THIS.GetName]"' in daily
    # a target leaves the array once it is held, so the line is written once
    assert "ROOT = { remove_from_array = { llmb_wg_pending = PREV } }" in daily
    assert mod_docs.check(MOD).missing == []


def test_a21_our_war_goal_available_wakes_with_the_strip_text():
    (alert,) = _alerts(_owner("GER"), [HEAD + "wgr|tag=GER|other=POL|name=Poland"])
    assert alert.severity == A.WAKE and alert.tag == "GER" and alert.game_date == "1939-08-20"
    assert alert.text == ("Alert strip: Available war goal: Poland (POL). Our justification is complete "
                          "and we hold a war goal we have not used; its type and expiry are on the "
                          "strip's tooltip, and in view=claims from the next save.")


def test_a21_another_countrys_war_goal_says_nothing():
    assert _alerts(_owner("ENG"), [HEAD + "wgr|tag=GER|other=POL|name=Poland"]) == []
