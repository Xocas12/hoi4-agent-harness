"""An invented action name that is really an argument value gets the real call named.

Live 11-28 Haiku called declare_war (a value of set_ai_directive's directive and of
diplomacy_act's action) and was told only "No such action 'declare_war'"."""

from hoi4_harness.actions.registry import check
from hoi4_harness.types import ActionCall


def test_183_an_argument_value_used_as_an_action_names_the_offered_calls_that_take_it():
    result = check(ActionCall("declare_war", {"target": "AUS"}),
                   allowed={"set_ai_directive", "advance_time"})
    assert not result.ok and result.error_kind == "invalid_action"
    assert "set_ai_directive(directive=declare_war, ...)" in result.message
    assert "diplomacy_act" not in result.message                  # not offered here


def test_183_a_misspelt_action_still_gets_the_close_names():
    result = check(ActionCall("advance_tim", {}))
    assert "Did you mean: advance_time?" in result.message
