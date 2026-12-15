"""#304: the assist controller orders a sector only with a reason and hands the rest back to the
game's AI; it never holds or reserves of its own accord."""

from __future__ import annotations

from hoi4_harness.micro.assist import FRESH_DAYS, AssistController
from hoi4_harness.micro.interface import Intent, MicroOrder, Observation, SectorState
from hoi4_harness.micro.runtime import build_controller


def sec(state, enemy="FRA", own=0, foe=0, **kw):
    return SectorState(state, enemy, own=own, foe=foe, **kw)


def test_no_hold_and_no_reserve_of_its_own():
    obs = Observation("1937-01-01", [sec(1, own=4, foe=3), sec(2, own=5, foe=5), sec(3, own=2, foe=6),
                                     sec(4, own=6, foe=2, own_low_org=4, rear_state=40)])
    plan = AssistController().plan([], obs)
    assert {o.order for o in plan.values()} <= {"push", "attack"}
    # the weakest sector fit to attack is the main effort; the tired one is left alone
    assert plan[1].order == "attack" and plan[1].reason.startswith("main effort")
    assert 3 not in plan and 4 not in plan and 40 not in plan


def test_poor_odds_leave_the_whole_front_to_the_ai():
    obs = Observation(None, [sec(1, own=3, foe=4), sec(2, own=2, foe=5)])
    assert AssistController().decide([], obs) == []


def test_nobody_seen_is_walked_into_only_on_a_fresh_picture():
    sectors = [sec(1, own=3, foe=0)]
    old = Observation("1937-01-01", list(sectors), age_days=FRESH_DAYS + 20)
    new = Observation("1937-01-01", list(sectors), age_days=3)
    assert AssistController().plan([], old) == {}
    assert AssistController().plan([], new)[1].reason.startswith("nobody seen")


def test_its_stale_orders_are_cleared_but_the_models_are_not():
    obs = Observation(None, [sec(1, own=3, foe=4), sec(2, own=2, foe=5), sec(3, own=1, foe=6)],
                      current={1: "hold", 2: "attack", 3: "hold"})
    # the model's own order on 3 arrives as an intent; 1 and 2 were the controller's
    orders = AssistController().decide([Intent("FRA", 3, "hold", 0.0)], obs)
    assert {(o.state, o.order) for o in orders} == {(1, "clear"), (2, "clear")}
    MicroOrder(1, "clear")      # a valid order


def test_lopsided_sectors_attack_beside_the_main_effort():
    obs = Observation(None, [sec(1, own=10, foe=2), sec(2, own=8, foe=2), sec(3, own=9, foe=2),
                             sec(4, own=3, foe=2)])
    plan = AssistController().plan([], obs)
    assert plan[1].order == "push"
    assert {s for s, o in plan.items() if o.reason.startswith("secondary")} == {2, 3}
    assert 4 not in plan


def test_built_by_name():
    assert build_controller("assist").name == "assist"


def test_outcomes_group_orders_by_the_rule_behind_them():
    from hoi4_harness.micro import dataset as D

    rows = [{"source": "micro", "controller": "rule", "action": "hold", "reason": "hold elsewhere",
             "reward": -1.0, "reward_kind": "sector"},
            {"source": "micro", "controller": "rule", "action": "hold", "reason": "hold elsewhere",
             "reward": 0.5, "reward_kind": "sector"},
            {"source": "micro", "controller": "rule", "action": "push",
             "reason": "closes a pocket of 4: 5 against 2", "reward": None, "reward_kind": "theatre"},
            {"source": "llm", "action": "push", "reward": 3.0}]
    found = {(g["order"], g["rule"]): g for g in D.outcomes(rows)}
    assert found[("hold", "hold elsewhere")]["mean_reward"] == -0.25
    assert found[("hold", "hold elsewhere")]["worse"] == 1
    assert found[("push", "closes a pocket")]["scored"] == 0
    assert len(found) == 2
    assert "| rule | hold | hold elsewhere | 2 | 2 | -0.25 | 1 | 1 |" in D.render_outcomes(D.outcomes(rows))


def test_its_own_recent_orders_stand_while_the_sector_holds():
    # live 12-15 round 1: push 791 one week, clear 791 the next, on weekly pictures
    obs = Observation(None, [sec(1, own=3, foe=3), sec(2, own=6, foe=2)],
                      current={1: "push"}, ours_age={1: 7})
    plan = AssistController().plan([], obs)
    assert plan[1].order == "push" and plan[1].reason.startswith("stands")
    assert plan[2].order == "attack" and plan[2].reason.startswith("secondary")   # no new main effort
    assert AssistController().decide([], obs) == [MicroOrder(2, "attack", plan[2].reason)]
    # once it is old enough, or the sector turns, it is judged afresh
    old = Observation(None, list(obs.sectors), current={1: "push"}, ours_age={1: 30})
    assert AssistController().plan([], old)[1].order == "clear"
    turned = Observation(None, [sec(1, own=1, foe=5), sec(2, own=6, foe=2)],
                         current={1: "push"}, ours_age={1: 7})
    assert AssistController().plan([], turned)[1].order == "clear"
