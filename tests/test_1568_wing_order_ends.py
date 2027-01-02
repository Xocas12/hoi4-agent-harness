"""#1568 (U1459T lines 1 to 3): how a wing's standing order ends, each end counted apart.

In U1459T every "undo by the AI" of SOV's wings 409/494 and 712/728/745 was the game's own forced
move: the country lost the air base (its list of users no longer named SOV) and every wing on it
moved, unheld ones too. FRA's 70/71/73/79 and 74 were moved by the LLM's own rebase, which
clears a wing's region and mission, and were then told as undone by the AI. Only FRA 705 was a
change with no explanation. Here: a base the save proves lost ends the order as "base lost"; a
rebase the LLM orders ends the wing's mission and region orders as superseded and says so in the
same answer; an undo with no such explanation is still counted and kept whole."""

import pytest

from hoi4_harness import airnavy_cmd as anc
from test_1084_airnavy_route import save

AIR_SUP = anc.Plan("CStratAirSetMissionCommand", {"wing_type": [1], "wing_id": [28]},
                   "wing(s) [28] on air superiority", "wing", (28,), ("mission", 1))
REGION = anc.Plan("CStratAirEnableMissionCommand", {"wing_type": [1], "wing_id": [28]},
                  "wing(s) [28] to region 7", "wing", (28,), ("region", 7))
REBASE = anc.Plan("CStratAirTransferCommand", {"wing_type": [1], "wing_id": [28], "base_id": 9},
                  "wing 28 rebased to air base 9", "wing", (28,), ("base", 9))


def _moved(text: str, lost: bool) -> str:
    """The same save after wing 28 moved from base 4 to base 9 with its region cleared;
    ``lost``: GER may no longer use base 4 (its users are FRA's)."""
    text = text.replace("\t\t\tair_base={ id=4 type=65 }", "\t\t\tair_base={ id=9 type=65 }")
    text = text.replace("strategic_region=7", "strategic_region=0")
    if lost:
        text = text.replace('id={ id=4 type=65 }\n\t\tstate=64\n\t\tcapacity=200\n\t\tcountries={\n'
                            '\t\t\tcountry="GER"', 'id={ id=4 type=65 }\n\t\tstate=64\n\t\t'
                            'capacity=200\n\t\tcountries={\n\t\t\tcountry="FRA"')
    return text


def _book(*plans):
    first = anc.world(save(date="1941.6.1.12"), "GER")
    assert first.wings[28].base == 4 and 4 in first.usable_bases
    book = anc.Standing()
    for plan in plans:
        book.claim(plan, first.hour, first)
    assert book.review(first) == []                       # in force: nothing to post again
    return book


def test_1568_a_base_the_save_proves_lost_ends_the_order_as_base_lost():
    book = _book(REGION)
    later = anc.world(_moved(save(date="1941.6.20.12"), lost=True), "GER")
    assert 4 not in later.usable_bases and later.wings[28].base == 9
    assert book.review(later) == []                       # not posted again, not an undo
    assert ("wing", 28, "region") not in book.claims
    assert book.ends == {"base_lost": 1, "superseded": 0, "not_taken": 0, "undone_by_ai": 0}
    assert book.unexplained == []
    notes = book.take_notes()
    assert any(n.startswith("base lost: wing 28's air base 4 is no longer yours") and
               "moved it to base 9" in n for n in notes), notes


def test_1568_a_move_off_a_base_still_usable_stays_an_undo_by_the_ai():
    """A wing that moved is not proof: the seat must have lost the use of the base."""
    book = _book(REGION)
    later = anc.world(_moved(save(date="1941.6.20.12"), lost=False), "GER")
    assert 4 in later.usable_bases
    due = book.review(later)
    assert [c.id for c in due] == [28]
    assert book.ends == {"base_lost": 0, "superseded": 0, "not_taken": 0, "undone_by_ai": 1}
    assert book.unexplained[0]["id"] == 28 and book.unexplained[0]["field"] == "region"
    assert book.unexplained[0]["save"] == "region none at base 9"
    assert due[0].now == "region none at base 9"


def test_1568_the_llms_rebase_ends_its_mission_and_region_orders_and_says_so():
    book = _book(AIR_SUP, REGION)
    said = book.claim(REBASE, None, anc.world(save(), "GER"))
    assert "clears a wing's region, and may clear its mission" in said
    assert "wing(s) [28] on air superiority" in said and "wing(s) [28] to region 7" in said
    assert ("wing", 28, "mission") not in book.claims and ("wing", 28, "region") not in book.claims
    assert book.ends["superseded"] == 2
    later = anc.world(_moved(save(date="1941.6.20.12").replace("type=1\n", "type=0\n"),
                             lost=False), "GER")
    assert book.review(later) == [] and book.ends["undone_by_ai"] == 0


def test_1568_a_new_value_for_the_same_field_counts_as_superseded():
    book = _book(REGION)
    other = anc.Plan(REGION.command, REGION.values, "wing(s) [28] to region 8", "wing", (28,),
                     ("region", 8))
    book.claim(other, None, anc.world(save(), "GER"))
    assert book.ends["superseded"] == 1
    assert book.claims["wing", 28, "region"].check == ("region", 8)


def test_1568_the_rebase_answer_tells_the_llm_the_move_clears_its_orders():
    from test_1459_unit_filter import INTERCEPT, make

    r, game, _t = make([save(), save(mission=4), save()], keep_every_s=0)
    assert "it is read back from the next save" in r(INTERCEPT).text
    r.keep()
    got = r({"name": "wing_order", "arguments": {"action": "rebase", "wing": 28, "base": 9}})
    assert got.ok, got.text
    assert "clears a wing's region, and may clear its mission" in got.text
    assert "these standing orders end now: wing(s) [28] on interception" in got.text
    assert ("wing", 28, "mission") not in r.book.claims


def test_1568_an_undo_with_no_explanation_is_logged_whole_and_counted(monkeypatch):
    from test_1459_unit_filter import ordered

    r, game, _t = ordered([save(mission=1)])
    logged = []
    monkeypatch.setattr(r, "_log", logged.append)
    r.keep()
    assert any("undone by the AI with no explanation: wing 28 mission: ordered wing(s) [28] on "
               "interception; the save" in line and "shows mission air superiority" in line
               for line in logged), logged
    assert any("standing order ends: base lost 0, superseded 0, not taken 0, undone by the AI "
               "with no explanation 1" in line for line in logged), logged


def test_1568_the_command_journal_says_what_each_post_carried(tmp_path):
    """U1459T could not tell whether FRA 705's interception was the harness's own post: the
    journal kept the command's name only. Each line now has the fields the post carried."""
    from hoi4_harness import cmdchannel, multi_llm
    from test_576_several_llm_countries import _channel

    ch = _channel(tmp_path, "FRA")
    recipe = cmdchannel.Recipe.from_factory(0x19d7ff0, 0x60, {0x58: (4, 5), 0x5c: (1, 0)})
    recipe = cmdchannel.Recipe(recipe.ctor_rva, recipe.size, recipe.args, recipe.blob,
                               recipe.flags, recipe.appends, name="CStratAirEnableMissionCommand")
    seq = ch.post(recipe)
    direct = cmdchannel.Recipe(0x1000, 0x40, (7, cmdchannel.USER), b"\x01\x02",
                               name="CSetFocusCommand")
    seq2 = ch.post(direct)
    rows = {r["seq"]: r for r in multi_llm.journal(tmp_path)}
    assert rows[seq]["cmd"] == "CStratAirEnableMissionCommand"
    assert rows[seq]["detail"]["fields"] == {"0x58": 5, "0x5c": 0}
    assert rows[seq2]["detail"]["args"] == [7, "user"] and rows[seq2]["detail"]["blob"] == "0102"


def test_1568_a_posts_unit_list_is_in_its_journal_detail():
    from hoi4_harness import cmdchannel

    wing = (705 << 32) | 1
    recipe = cmdchannel.Recipe.from_factory(0x19d7ff0, 0x60, {0x58: (4, 5)},
                                            appends=((0x30, 8, wing),))
    assert cmdchannel.journal_detail(recipe)["fields"] == {"0x58": 5, "+0x30": [wing]}


def test_1568_an_order_refused_for_its_own_words_asks_for_no_new_save(monkeypatch):
    """U1459T: SOV's 'strategic_bomber' asked for a save at every pass and was refused again."""
    from hoi4_harness import save_guard
    from test_1459_unit_filter import make

    r, game, _t = make([save(), save(), save()])
    reads = []
    real = r._save                                            # noqa: SLF001
    r._save = lambda channel: (reads.append(1), real(channel))[1]   # noqa: SLF001
    # the order is placed by a save another request asked for 30 s ago
    monkeypatch.setattr(r, "_taken", lambda: object())
    monkeypatch.setattr(save_guard, "shared_age", lambda taken: 30.0)
    got = r({"name": "wing_order", "arguments": {"action": "mission", "wing": 28,
                                                 "mission": "strategic_bomber"}})
    assert not got.ok and "mission is one of" in got.text, got.text
    assert "a save asked for just now" not in got.text
    assert len(reads) == 1, reads


def _area(tf: int, region: int, fleet: int = 7157) -> anc.Plan:
    return anc.Plan("CNavalMissionSetRegionsCommand", {"tf_id": fleet, "region": [region]},
                    f"fleet {fleet}'s area (task force {tf}) set to region {region}", "task_force",
                    (tf,), ("has_region", region))


def test_1568_an_area_is_the_fleets_so_a_second_task_forces_area_replaces_the_first():
    """U1459T: FRA's 6753 (region 29) and 6759 (region 68), one fleet: the standing pass gave
    each again in turn, undoing the other, until both were dropped."""
    book = anc.Standing()
    w = anc.world(save(), "GER")
    assert book.claim(_area(7156, 29), w.hour, w) == ""
    said = book.claim(_area(7200, 68), w.hour, w)
    assert "an area is the whole fleet's" in said and "task force 7156) set to region 29" in said
    assert ("task_force", 7156, "has_region") not in book.claims
    assert book.claims["task_force", 7200, "has_region"].check == ("has_region", 68)
    assert book.ends["superseded"] == 1
    book.claim(_area(7300, 5, fleet=9999), w.hour, w)         # another fleet: untouched
    assert ("task_force", 7200, "has_region") in book.claims


def test_1568_an_area_for_a_fleet_in_reserve_ends_as_not_taken_not_as_an_undo():
    """U1459T: SOV's 571 and 564 were in reserve; no save ever showed their area."""
    w = anc.world(save(tf_mission=8), "GER")
    book = anc.Standing()
    book.claim(_area(7156, 30), w.hour, w)
    later = anc.world(save(date="1941.6.8.12", tf_mission=8), "GER")
    assert book.review(later) == []
    assert book.ends["not_taken"] == 1 and book.ends["undone_by_ai"] == 0
    assert any(n.startswith("not taken: fleet 7157's area (task force 7156) set to region 30")
               and "in reserve" in n for n in book.take_notes())


def test_1568_an_area_never_shown_on_a_fleet_not_in_reserve_waits_then_ends_as_not_taken():
    w = anc.world(save(tf_mission=1), "GER")
    book = anc.Standing()
    book.claim(_area(7156, 30), w.hour, w)
    later = anc.world(save(date="1941.6.8.12", tf_mission=1), "GER")     # 7 days: not yet
    assert book.review(later) == [] and ("task_force", 7156, "has_region") in book.claims
    assert book.ends == {"base_lost": 0, "superseded": 0, "not_taken": 0, "undone_by_ai": 0}
    last = anc.world(save(date="1941.6.12.12", tf_mission=1), "GER")     # 11 days: not taken
    assert book.review(last) == [] and book.ends["not_taken"] == 1
    assert book.ends["undone_by_ai"] == 0
    assert any(n.startswith("not taken: fleet 7157's area") for n in book.take_notes())


def test_1568_a_wing_order_never_seen_in_force_is_not_an_undo():
    """U1459T: FRA wing 79's mission (04-06) was counted as undone by the AI before any save
    had shown it in force."""
    w = anc.world(save(), "GER")
    book = anc.Standing()
    book.claim(anc.Plan("CStratAirSetMissionCommand", {"wing_type": [1], "wing_id": [28]},
                        "wing(s) [28] on interception", "wing", (28,), ("mission", 4)), w.hour, w)
    later = anc.world(save(date="1941.6.7.12"), "GER")                    # 6 days, not shown
    assert book.review(later) == [] and book.ends["undone_by_ai"] == 0
    assert book.text() == ["wing(s) [28] on interception: not shown yet"]
    gone = anc.world(save(date="1941.6.10.12"), "GER")                    # 9 days
    assert book.review(gone) == [] and book.ends["not_taken"] == 1
    assert not book.claims


def test_1568_an_area_order_for_a_fleet_in_reserve_says_so_before_it_is_posted():
    """#1585 made the warning a refusal: U1573B's SOV 564 was posted twice and never took."""
    with pytest.raises(anc.Refused, match="is in reserve, and a fleet in reserve keeps no "
                                          "mission area"):
        anc.plan_fleet({"action": "set_regions", "task_force": 7156, "region": 30},
                       anc.world(save(tf_mission=8), "GER"))


def test_1568_the_llms_release_of_a_wing_ends_its_orders_as_superseded():
    """U1459T: ENG released wings 24 and 30 (rule release_bombers); their orders ended there."""
    book = _book(AIR_SUP, REGION)
    release = anc.plan_wing({"action": "release", "wing": 28}, anc.world(save(), "GER"))
    assert release.release
    book.claim(release, None, anc.world(save(), "GER"))
    assert not any(k[1] == 28 for k in book.claims)
    assert book.ends["superseded"] == 2


def _on_its_way(text: str) -> str:
    """Wing 28 on its way to air base 9 (state 65)."""
    return text.replace("\t\t\t\tname=\"JG 54\"", "\t\t\t\ttransferring_to=65\n\t\t\t\tname=\"JG 54\"")


def test_1568_an_order_given_on_the_way_waits_and_is_posted_on_arrival():
    """U1459T: FRA wing 300's close air support was given while its rebase was under way, and
    the arrival cleared it: told as undone by the AI."""
    w = anc.world(_on_its_way(save(mission=1)), "GER")
    assert w.wings[28].transferring == 9
    book = anc.Standing()
    said = book.claim(AIR_SUP.__class__("CStratAirSetMissionCommand",
                                        {"wing_type": [1], "wing_id": [28]},
                                        "wing(s) [28] on interception", "wing", (28,),
                                        ("mission", 4)), w.hour, w)
    assert "on its way to air base 9" in said and "posted again when it has arrived" in said
    assert book.text()[0].startswith("wing(s) [28] on interception: waiting: wing 28 is on its way")
    still = anc.world(_on_its_way(save(date="1941.6.20.12", mission=1)), "GER")
    assert book.review(still) == []
    there = anc.world(_moved(save(date="1941.6.25.12", mission=1), lost=False), "GER")
    due = book.review(there)
    assert [c.id for c in due] == [28] and due[0].again_why == "wing 28 has arrived at air base 9"
    assert due[0].undone == 0 and book.ends["undone_by_ai"] == 0
