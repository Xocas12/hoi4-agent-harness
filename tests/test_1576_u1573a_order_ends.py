"""#1576 (U1573A): four faults of the standing orders found in the trial on #1573.

SOV's task force 571 went from fleet 89 to fleet 9314 and was put in reserve; its area order,
which names the fleet, was posted again to fleet 89 and told as standing. ENG's wing 23 was sent
to base 164 and arrived at base 13, which was taken as the rebase arriving. ENG's raf_west2 gave
12 wings one mission and the recipe could not carry them, so the order was lost. A "not taken"
was told once per wing of one order."""

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import cmdchannel
from test_1084_airnavy_route import save
from test_1568_wing_order_ends import _area, _moved, _on_its_way


def _in_force(text: str) -> anc.World:
    return anc.world(text, "GER")


def test_1576_an_area_whose_task_force_moved_to_another_fleet_ends_as_the_ais_undo():
    w = _in_force(save(tf_mission=1, regions="30"))
    book = anc.Standing()
    book.claim(_area(7156, 30), w.hour, w)
    assert book.review(w) == [] and book.claims["task_force", 7156, "has_region"].held
    moved = save(date="1941.6.8.12", tf_mission=1).replace("id={ id=7157 type=61 }",
                                                           "id={ id=9314 type=61 }")
    later = _in_force(moved)
    assert later.task_forces[7156].fleet == 9314
    assert book.review(later) == []                       # not posted again to fleet 7157
    assert ("task_force", 7156, "has_region") not in book.claims
    assert book.ends["undone_by_ai"] == 1
    assert book.unexplained[-1]["save"] == "task force 7156 in fleet 9314"
    notes = book.take_notes()
    assert any(n.startswith("undone by the AI: task force 7156 is now in fleet 9314, not fleet "
                            "7157") for n in notes), notes


def test_1576_an_area_seen_in_force_then_put_in_reserve_ends_and_is_not_posted_again():
    w = _in_force(save(tf_mission=1, regions="30"))
    book = anc.Standing()
    book.claim(_area(7156, 30), w.hour, w)
    assert book.review(w) == []
    later = _in_force(save(date="1941.6.8.12", tf_mission=8))
    assert book.review(later) == [] and not book.claims
    assert book.ends["undone_by_ai"] == 1
    assert any(n.startswith("undone by the AI: task force 7156 was put in reserve")
               for n in book.take_notes())


def test_1576_a_wing_that_arrives_at_another_base_than_ordered_is_the_ais_move():
    w = _in_force(_on_its_way(save(mission=1)))
    book = anc.Standing()
    book.claim(anc.Plan("CStratAirSetMissionCommand", {"wing_type": [1], "wing_id": [28]},
                        "wing(s) [28] on interception", "wing", (28,), ("mission", 4)), w.hour, w)
    assert book.claims["wing", 28, "mission"].waiting == 9
    # the save shows wing 28 on base 4 (where it was), not on base 9
    there = _in_force(save(date="1941.6.25.12", mission=1))
    assert there.wings[28].base == 4 and there.wings[28].transferring is None
    assert book.review(there) == []
    assert not book.claims and book.ends["undone_by_ai"] == 1
    assert any(n.startswith("undone by the AI: wing 28 was sent to air base 9 but the save shows "
                            "it at base 4") for n in book.take_notes())
    # arrival at the ordered base is still posted again, as before
    book2 = anc.Standing()
    book2.claim(anc.Plan("CStratAirSetMissionCommand", {"wing_type": [1], "wing_id": [28]},
                         "wing(s) [28] on interception", "wing", (28,), ("mission", 4)), w.hour, w)
    arrived = _in_force(_moved(save(date="1941.6.25.12", mission=1), lost=False))
    assert [c.again_why for c in book2.review(arrived)] == ["wing 28 has arrived at air base 9"]


def test_1576_not_taken_is_one_note_per_order_naming_each_unit():
    w = _in_force(save())
    book = anc.Standing()
    ids = (28,)
    plan = anc.Plan("CStratAirSetMissionCommand", {"wing_type": [1], "wing_id": list(ids)},
                    "wing(s) [28, 29] on interception", "wing", ids, ("mission", 4))
    book.claim(plan, w.hour, w)
    # a second claim of the same order for a wing the fixture lacks stands in for the rest
    c = book.claims["wing", 28, "mission"]
    book.claims["wing", 29, "mission"] = anc.Claim(**{**c.__dict__, "id": 28})
    gone = _in_force(save(date="1941.6.10.12"))
    assert book.review(gone) == []
    assert book.ends["not_taken"] == 2
    notes = [n for n in book.take_notes() if n.startswith("not taken")]
    assert len(notes) == 1, notes
    assert notes[0].count("wing 28 mission") == 2


def test_1576_a_long_unit_order_is_posted_in_parts_and_reaches_the_game():
    from test_1459_unit_filter import make

    r, game, _t = make([save()])
    ids = list(range(100, 112))                            # ENG's raf_west2: 12 wings
    plan = anc.Plan("CStratAirSetMissionCommand", {"wing_type": [1] * 12, "wing_id": ids,
                                                   "mission": 1},
                    "wing(s) on air superiority", "wing", tuple(ids), ("mission", 1))
    ack = r._send(game, plan)                              # noqa: SLF001
    assert ack.posted and not ack.refused
    sent = game.commands()
    assert len(sent) >= 2
    got = sorted(h >> 32 for s in sent for h in cmdchannel.journal_detail(s)["fields"]["+0x28"])
    assert got == ids


def test_1576_no_message_says_an_order_posted_again_stands():
    from test_1459_unit_filter import ordered

    r, _game, _t = ordered([save(mission=1)])
    lines = r.keep()
    assert lines and all("and stands" not in x and "it stands" not in x for x in lines), lines
    assert "the next save shows whether it holds" in lines[0]
    assert all("it stands" not in x for x in r.book.text())
