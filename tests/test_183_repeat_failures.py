"""Epic #183, workstream 4: repeated failures are summarised, not re-shown turn after turn.

The 11-22 and 11-27 campaigns re-sent a refused declaration four times and an unverified steer
thirteen times; nothing in the prompt said it had been tried."""

from hoi4_harness.agent.memory import Memory, attempt_key


def test_183_a_second_failure_of_the_same_attempt_is_summarised_with_its_reason():
    m = Memory()
    m.record_result("1940-01-01", "diplomacy_act", {"action": "declare_war", "target": "FRA"},
                    False, "rejected", "no war goal against FRA")
    assert "Tried and did not work" not in m.context_block()           # once is not a pattern
    m.record_result("1940-02-01", "diplomacy_act", {"action": "declare_war", "target": "FRA"},
                    False, "rejected", "no war goal against FRA")
    block = m.context_block()
    assert "Tried and did not work" in block
    assert "diplomacy_act target=FRA: 2 times since 1940-01-01, each rejected" in block
    assert "no war goal against FRA" in block


def test_183_unverified_counts_and_a_success_clears_the_record():
    m = Memory()
    for date in ("1941-01-01", "1941-02-01", "1941-03-01"):
        m.record_result(date, "steer_spending", {"kind": "pp", "id": "decision", "level": "more"},
                        False, "unverified", "sent; the log does not show it")
    assert "steer_spending id=decision kind=pp: 3 times" in m.context_block()
    m.record_result("1941-04-01", "steer_spending", {"kind": "pp", "id": "decision", "level": "less"},
                    True, None, "done")
    assert "Tried and did not work" not in m.context_block()


def test_183_different_targets_are_different_attempts_and_levels_are_not():
    assert attempt_key("x", {"target": "FRA", "level": "more"}) == attempt_key(
        "x", {"target": "FRA", "level": "less"})
    assert attempt_key("x", {"target": "FRA"}) != attempt_key("x", {"target": "POL"})


def test_183_the_record_survives_a_resume(tmp_path):
    m = Memory()
    for date in ("1940-01-01", "1940-02-01"):
        m.record_result(date, "take_decision", {"decision_id": "GER_x"}, False, "rejected", "PP")
    m.save(tmp_path / "memory.json")
    back = Memory.load(tmp_path / "memory.json")
    assert "take_decision decision_id=GER_x: 2 times" in back.context_block()


def test_183_results_that_are_not_failures_are_not_counted():
    m = Memory()
    for _ in range(3):
        m.record_result("1940-01-01", "inspect_world", {"view": "x"}, False, "over_budget", "cap")
    assert m.failures == {}


def test_183_an_unknown_action_counts_and_an_old_failure_expires():
    """Live 11-28: declare_war (not an action) was sent twice and not counted; and a refused
    law stayed in the summary after the AI had taken it."""
    m = Memory()
    for date in ("1938-01-15", "1938-02-28"):
        m.record_result(date, "declare_war", {"target": "AUS"}, False, "invalid_action", "No such")
    assert "declare_war target=AUS: 2 times" in m.context_block()
    m.record_turn("1938-12-01", ["advance_time"])                 # over 180 days later
    assert "Tried and did not work" not in m.context_block()
