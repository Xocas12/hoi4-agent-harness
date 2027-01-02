"""#1235: a standing order the game moved back names who most likely did it, since nothing the
harness posts changes it: the military minister's AI, or for a task force in port the engine
sending it there to repair or refuel."""

from __future__ import annotations

from hoi4_harness import airnavy_cmd as anc
from test_1084_airnavy_route import save


def _undo(plan, before, after):
    book = anc.Standing()
    w = anc.world(before, "GER")
    book.claim(plan(w), w.hour)
    for c in book.claims.values():
        c.held = True                   # #1568: an undo is of an order once seen in force
    x = anc.world(after, "GER")
    x.hour = w.hour + 200
    due = book.review(x)
    return book, due


def test_1235_a_wing_moved_back_names_the_air_ai():
    book, due = _undo(lambda w: anc.plan_wing({"action": "mission", "wing": 28,
                                               "mission": "interception"}, w),
                      save(mission=4), save(mission=1))
    assert due and due[0].by == "the game's air AI"
    assert "undone by the game's air AI 1 time(s)" in book.text()[0]


def test_1235_a_task_force_in_port_names_the_ai_or_the_engine():
    book, due = _undo(lambda w: anc.plan_fleet({"action": "mission", "task_force": 7156,
                                                "mission": "patrol"}, w),
                      save(tf_mission=1), save(tf_mission=8))
    assert due and due[0].by.startswith("the game's naval AI, or the engine")


def test_1235_several_settings_moved_together_are_the_naval_ai():
    w = anc.world(save(tf_mission=1), "GER")
    c = anc.Claim("task_force", 7156, "x", {}, ("mission", 1), "m", 0)
    assert anc.undone_by(w, c, 2).startswith("the game's naval AI (several")
