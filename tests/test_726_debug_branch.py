"""#726 Debug mode as one branch of an OR is not a cheat.

Enclave Reborn Redux shows its judicial circuit decisions under
``OR = { has_completed_focus = enc_east_commonwealth_project is_debug = yes }``: an ordinary
decision a normal game reaches through the focus. Only a guard that requires debug mode (or a
cheat/debug/tool game rule) makes an item a cheat or debug tool.
"""

from __future__ import annotations

import pytest

from hoi4_harness.modcontext import cheats


def _item(*scripts: str, label: str = "visible"):
    clause = [type("C", (), {"label": label, "script": s})() for s in scripts]
    return type("I", (), {"source": "x", "id": "ENC_10th_Judicial_Circuit", "group": "ENC_courts",
                          "window": None, "guard": tuple(clause)})()


@pytest.mark.parametrize("script", [
    "OR = { has_completed_focus = enc_east_commonwealth_project is_debug = yes }",
    "erx_selected = yes OR = { is_debug = yes AND = { has_global_flag = Fox_OTH_ON } }",
    "NOT = { is_debug = yes }",
    "NOR = { is_debug = yes has_war = yes }",
    "count_triggers = { amount = 1 is_debug = yes has_war = no }",
    "if = { limit = { is_debug = yes } has_war = no }",
    "OR = { has_game_rule = { rule = state_transfer_tool_options option = ON } tag = GER }",
])
def test_726_debug_mode_as_one_branch_is_not_refused(script):
    assert cheats.cheat_item(_item(script)) == ""


@pytest.mark.parametrize("script", [
    "is_debug = yes",
    "tag = GER AND = { is_debug = yes }",
    "has_game_rule = { rule = state_transfer_tool_options option = ON }",
    "OR = { tag = GER tag = AUS } is_debug = yes",
    "OR = { is_debug = yes has_game_rule = { rule = swe_sandbox_tools option = ON } }",
])
def test_726_a_guard_that_requires_debug_mode_is_still_refused(script):
    assert cheats.cheat_item(_item(script)) != ""
