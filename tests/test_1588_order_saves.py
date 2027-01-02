"""#1588: fewer saves for the same orders, second part. What #1582 left and the records of the
two war runs U1573A and U1573B showed, clause by clause of the issue:

(a) an order through the mod counts for the reads its delivery can change and for no other
    (an order to units that are there: no read of the lines, of diplomacy, of a request or of
    the agency; ``steer_army``: the lines still; an answer to events: the lines, requests and
    diplomacy still; any other name: every read, as before);
(b) a rebase is put over a save asked for before it: the wing is on its way to the ordered
    base with no mission and no region. A mission, a period, an aggressiveness and a further
    rebase are placed by the save in hand, and a mission so ordered waits for the wing's
    arrival. A region and a cancelled rebase read whether a transfer is under way, which only
    a save asked for after the rebase says. A save asked for after the rebase is read as it
    is. An order sent and not answered marks its units for every order;
(c) an area or a home base marks its fleet and not the task force the order named, and a task
    force's ordered mission is put over a save asked for before it, so a mission and then an
    area are placed by one save;
(d) an order that posts nothing read from the save is placed by a save up to
    ``HOI4_SAVE_PLAIN_DAYS`` (5) game days old, an area or a home base by one up to
    ``HOI4_SAVE_ORDER_DAYS`` (2.5), a deploy and a split by a save of now; a claim's clocks
    start at the game's hour of its post when the session knows it;
(e) with the budget used up a save that can wait comes 90 s after the last;
(f) the steady save says in the log when it starts and stops, when its budget holds it back,
    how often in each five minutes, and when no longer.

The game is the made-up one of tests/test_1455_save_sharing.py with the wings and fleets of
tests/test_1582_order_saves.py. Here it moves a rebased wing as the real game does: the wing
stays in the pool of the base it left, on its way, until the test lets it arrive.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import baked, cli, live_routes, watch
from hoi4_harness import save_guard as G
from test_1455_save_sharing import _made_up, acting, ask
from test_1557_save_gap import Stamped
from test_1572_fresh_saves import SEATS, WHY, Link, _burst, _wait, looks
from test_1582_order_saves import Many, fleet, routed, theirs, wing

#: the state of each air base of the made-up save (a save's transferring_to is a state)
STATE_OF = {4: 64, 9: 65, 15: 66}
BASE_15 = """\tair_base={
\t\tid={ id=15 type=65 }
\t\tstate=66
\t\tcapacity=100
\t\tcountries={
\t\t\tcountry="GER"
\t\t}
\t}
"""
ON_ITS_WAY = "wing 28 is on its way to air base {}, and the game clears a wing's mission and region"


class Moving(Many):
    """Many, in a game that moves a rebased wing as the real one does: it stays in the pool of
    the base it left with the base it goes to (``to``), no mission and no region, until
    :meth:`arrive`, which clears mission and region again. A task force has the mission the
    test or an order gives it (patrol when none). A third air base, 15, is Germany's too."""

    def __init__(self, tmp_path, **kw):
        super().__init__(tmp_path, **kw)
        self.to: dict[int, int] = {}
        self.tf_mission: dict[int, int] = {}

    def picture(self) -> str:
        text = super().picture().replace("\tGER={\n\t\tair_wing_pool",
                                         BASE_15 + "\tGER={\n\t\tair_wing_pool", 1)
        for ident, base in self.to.items():
            name = f'\t\t\t\tname="W {ident}"'
            text = text.replace(name, f"\t\t\t\ttransferring_to={STATE_OF[base]}\n{name}")
        for ident, mission in self.tf_mission.items():
            text = re.sub(rf'(name="TF {ident}".*?mission=\{{\n\t+mission=)\d+', rf"\g<1>{mission}",
                          text, count=1, flags=re.S)
        return text

    def apply(self, command: str, values: dict) -> None:
        if command == "CStratAirTransferCommand":
            self.commands.append((self.t, command))
            self.to[values["wing_id"]] = values["base_id"]
            self.wings[values["wing_id"]].update(mission=0, region=0)
        elif command == "CStratAirCancelTransferCommand":
            self.commands.append((self.t, command))
            self.to.pop(values["wing_id"], None)
        else:
            if command == "CNavalMissionSetTypeCommand":
                for ident in values["tf_id"]:
                    self.tf_mission[ident] = values["mission"]
            super().apply(command, values)

    def arrive(self, ident: int) -> None:
        self.wings[ident].update(base=self.to.pop(ident), mission=0, region=0)


def moving(tmp_path, monkeypatch, **kw):
    rig = _made_up(monkeypatch, Moving(tmp_path, **kw))
    for env in ("HOI4_SAVE_ORDER_DAYS", "HOI4_SAVE_PLAIN_DAYS"):
        monkeypatch.delenv(env, raising=False)
    return rig


@pytest.fixture
def steady(tmp_path, monkeypatch):
    """The made-up game of the steady save's tests (tests/test_1572_fresh_saves.py): nobody
    plays, the autosave's stamps are on the test's clock, and the log is ``steady.lines``."""
    game = _made_up(monkeypatch, Stamped(tmp_path))
    game.lines = []
    monkeypatch.setitem(G._CONFIG, "autosave", game.auto)            # noqa: SLF001
    monkeypatch.setitem(G._CONFIG, "log", game.lines.append)         # noqa: SLF001
    for env in (G.RECENT_ENV, G.RECENT_DAYS_ENV, G.BEAT_ENV):
        monkeypatch.delenv(env, raising=False)
    return game


def shared(saved) -> bool:
    return isinstance(saved.ack, G.Shared)


# --- (a) an order through the mod, by the reads it can change -------------------------------------

TO_UNITS = ("set_front_order", "set_region_order", "air_mission", "naval_mission_priority",
            "naval_invasion_priority", "invasion_sea_control", "navy_reflex", "steer_navy",
            "set_ai_posture")
READS = ("production", "requests", "diplomacy", "intelligence")
ASKS = [(name, ()) for name in TO_UNITS] + [
    ("steer_army", ("production",)),
    ("answer_events", ("production", "requests", "diplomacy")),
    # any other order through the mod: every read asks, as before
    ("production_target", READS), ("steer_production", READS), ("pick_focus", READS),
    ("diplomacy_steer", READS), ("set_ai_directive", READS), ("steer_spending", READS),
    ("?", READS), (None, READS)]


@pytest.mark.parametrize("name, asks", ASKS, ids=[str(name) for name, _asks in ASKS])
def test_1588_an_order_through_the_mod_counts_for_the_reads_it_can_change(steady, name, asks):
    assert G.SHARING == READS
    for kind in READS:
        theirs(steady)
        steady.sleep(1.0)
        before = len(steady.asked)
        G.posted(name)                          # as baked.Delivery.deliver_mod does
        saved = ask(steady, need=G.recent(kind))
        assert shared(saved) is (kind not in asks), (name, kind)
        assert len(steady.asked) == before + (kind in asks)
    # the read before a wing or fleet order takes no save from before any post, as before
    theirs(steady)
    G.posted(name)
    assert not shared(ask(steady, need=G.since_post()))


def test_1588_the_orders_told_apart_are_orders_the_mod_has_a_live_route_for():
    """A name that is misspelt here would count for every read, and say nothing."""
    assert set(G.APART) == {*TO_UNITS, "steer_army", "answer_events"}
    for name, left in G.APART.items():
        assert isinstance(live_routes.route_order(name, {}), live_routes.Live), name
        assert set(left) <= set(G.GROUPS.values()) and left, name
    assert G.APART["steer_army"] == ("diplomacy", "intelligence")
    assert G.APART["answer_events"] == ("intelligence",)


def test_1588_an_answer_to_events_still_counts_for_a_read_of_the_lines(steady):
    """What the chosen option gives when the event fires can be factories, equipment, resources
    or a spirit that changes output. A read of the lines after the answer asks for a save of
    its own; only the agency's read goes on with the save in hand."""
    theirs(steady)
    steady.sleep(1.0)
    G.posted("answer_events")
    before = len(steady.asked)
    assert shared(ask(steady, need=G.recent("intelligence"))) and len(steady.asked) == before
    assert not shared(ask(steady, need=G.recent("production")))
    assert len(steady.asked) == before + 1


def test_1588_the_mods_delivery_tells_the_guard_the_orders_name(steady):
    theirs(steady)
    steady.sleep(1.0)
    baked.Delivery("GER").deliver_mod({"name": "air_mission", "arguments": {}})
    for kind in READS:
        assert shared(ask(steady, need=G.recent(kind))), kind
    assert len(steady.asked) == 1
    baked.Delivery("GER").deliver_mod({"name": "production_target", "arguments": {}})
    assert not shared(ask(steady, need=G.recent("production"))) and len(steady.asked) == 2


def test_1588_a_post_of_a_route_is_the_routes_whatever_its_name(steady):
    theirs(steady)
    steady.sleep(1.0)
    with G.posting("production"):
        G.posted("air_mission")                 # a command of the production route
    assert shared(ask(steady, need=G.recent("intelligence"))) and len(steady.asked) == 1
    assert not shared(ask(steady, need=G.recent("production"))) and len(steady.asked) == 2


def test_1588_a_later_order_of_another_kind_counts_as_before(steady):
    """The newest post a read counts is the newest that could change what it shows."""
    theirs(steady)
    steady.sleep(1.0)
    G.posted("steer_army")                      # production asks; the agency does not
    G.posted("air_mission")                     # neither asks for this one
    assert shared(ask(steady, need=G.recent("intelligence"))) and len(steady.asked) == 1
    assert not shared(ask(steady, need=G.recent("production"))) and len(steady.asked) == 2


# --- (b) a rebase, put over the save in hand ------------------------------------------------------

def test_1588_the_orders_that_read_no_transfer_are_placed_by_the_save_from_before_the_rebase(
        tmp_path, monkeypatch):
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    assert r(wing("rebase", 28, base=9)).ok and len(rig.asked) == 1
    assert r.book.moves[28][0] == 9 and ("transfer", 28) in r._marked()       # noqa: SLF001
    assert ("wing", 28) not in r._marked()                                    # noqa: SLF001
    got = r(wing("mission", 28, mission="interception"))
    assert got.ok and len(rig.asked) == 1, "a save was asked for over the wing's own rebase"
    assert "placed by the save of 1941.6.1.12 (asked for" in got.text
    # the save in hand has the wing at base 4 on interception in region 7; the move is over it
    assert ON_ITS_WAY.format(9) in got.text and "posted again when it has arrived" in got.text
    claim = r.book.claims["wing", 28, "mission"]
    assert claim.waiting == 9 and claim.base == 4
    # no steering for a region the move cleared
    assert rig.mod == []
    for order in (wing("period", 28, period="night"),
                  wing("aggressiveness", 28, level=next(iter(anc.AGGRESSION)))):
        assert r(order).ok and len(rig.asked) == 1, order
    assert [command for _at, command in rig.commands] == [
        "CStratAirTransferCommand", "CStratAirSetMissionCommand", "CStratAirDayNightCommand",
        "CStratAirChangeAggressivnessCommand"]


def test_1588_a_further_rebase_is_placed_by_the_save_in_hand_and_replaces_the_move(tmp_path,
                                                                                    monkeypatch):
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    assert r(wing("rebase", 28, base=9)).ok and len(rig.asked) == 1
    got = r(wing("rebase", 28, base=15))
    assert got.ok and len(rig.asked) == 1 and rig.to == {28: 15}
    assert r.book.moves[28][0] == 15 and list(r.book.moves) == [28]
    got = r(wing("mission", 28, mission="interception"))
    assert got.ok and len(rig.asked) == 1 and ON_ITS_WAY.format(15) in got.text
    assert r.book.claims["wing", 28, "mission"].waiting == 15


def test_1588_a_region_after_a_rebase_is_placed_by_a_save_asked_for_after_it(tmp_path,
                                                                            monkeypatch):
    """Whether the transfer is over, only such a save says: the game took a region 14 to 37
    game hours after the wing's rebase in the two war runs."""
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    assert r(wing("rebase", 28, base=9)).ok
    assert r(wing("mission", 28, mission="interception")).ok and len(rig.asked) == 1
    # still on its way: the save asked for now shows it, and the screen gives it no region
    got = r(wing("region", 28, region=9))
    assert not got.ok and len(rig.asked) == 2, got.text
    assert "wing(s) [28] are on their way to a new base" in got.text
    # by that save alone: the save in hand, with the rebase over it, was not asked first
    assert "before that" not in got.text
    assert rig.asked[-1] > rig.commands[0][0] and len(rig.commands) == 2
    # it has arrived, and the game cleared its mission: the save in hand is from before that,
    # so the order is placed once more by a save of now, and the mission is set again after it
    rig.arrive(28)
    got = r(wing("region", 28, region=9))
    assert got.ok and len(rig.asked) == 3, got.text
    assert "placed by a save asked for just now (before that, the save of" in got.text
    assert "the mission was set again after the region" in got.text
    assert (rig.wings[28]["base"], rig.wings[28]["region"], rig.wings[28]["mission"]) == (9, 9, 4)
    # another wing's region: by the save in hand, as before
    assert r(wing("region", 31, region=9)).ok and len(rig.asked) == 3


def test_1588_a_cancelled_rebase_is_placed_by_a_save_asked_for_after_the_rebase(tmp_path,
                                                                               monkeypatch):
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    assert r(wing("rebase", 28, base=9)).ok and len(rig.asked) == 1
    got = r(wing("cancel_rebase", 28))
    assert got.ok and len(rig.asked) == 2 and rig.to == {}, got.text
    # the move is off: nothing of it is put over a save any more, and the wing is marked
    assert 28 not in r.book.moves and ("wing", 28) in r._marked()            # noqa: SLF001
    assert r.book.claims["wing", 28, "held"].held
    got = r(wing("mission", 28, mission="interception"))
    assert got.ok and len(rig.asked) == 3 and "on its way" not in got.text
    assert r.book.claims["wing", 28, "mission"].waiting is None


def test_1588_a_save_asked_for_after_the_rebase_is_read_as_it_is(tmp_path, monkeypatch):
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    assert r(wing("rebase", 28, base=9)).ok and len(rig.asked) == 1
    rig.arrive(28)
    theirs(rig)                                 # another country's save: the wing has arrived
    got = r(wing("mission", 28, mission="interception"))
    assert got.ok and len(rig.asked) == 2 and "on its way" not in got.text
    claim = r.book.claims["wing", 28, "mission"]
    assert claim.waiting is None and claim.base == 9


def test_1588_a_release_and_a_disband_end_the_move(tmp_path, monkeypatch):
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    assert r(wing("rebase", 28, base=9)).ok and r(wing("rebase", 31, base=9)).ok
    assert sorted(r.book.moves) == [28, 31] and len(rig.asked) == 1
    assert r(wing("release", 28)).ok and sorted(r.book.moves) == [31]
    assert r(wing("disband", 31)).ok and r.book.moves == {} and len(rig.asked) == 1


def test_1588_the_book_keeps_the_newest_rebase_of_a_wing_and_no_more_than_it_needs():
    book = anc.Standing()
    book.MOVES_KEPT = 3
    marks = []
    for ident in (21, 22, 23, 21, 24, 25):
        marks.append(G.now())
        book.claim(anc.Plan("CStratAirTransferCommand", {"wing_id": ident, "base_id": 9}, "",
                            "wing", (ident,), ("base", 9)), 100, None, mark=marks[-1])
    assert list(book.moves) == [21, 24, 25]     # the newest last, 22 and 23 let go
    assert book.moves[21] == (9, marks[3])
    # a rebase with no moment to tell a save by is not kept
    book.claim(anc.Plan("CStratAirTransferCommand", {"wing_id": 25, "base_id": 4}, "", "wing",
                        (25,), ("base", 4)), 100, None)
    assert list(book.moves) == [21, 24]


def test_1588_the_save_as_ordered_has_the_rebase_over_it_only_when_asked_for_before_it(
        tmp_path, monkeypatch):
    rig = moving(tmp_path, monkeypatch)
    text = rig.picture()
    w = anc.world(text, "GER")
    book = anc.Standing()
    assert 15 in w.usable_bases and w.wings[28].transferring is None
    mark = G.now()
    said = book.claim(anc.plan_wing({"action": "rebase", "wing": 28, "base": 9}, w, None, text,
                                    "GER"), w.hour, w, mark=mark)
    assert "the move to another base clears a wing's region" in said
    assert book.moves == {28: (9, mark)}
    assert anc.as_ordered(w, book) is w                         # nothing to tell a save by
    asked: list = []
    assert anc.as_ordered(w, book, lambda m: asked.append(m) or True) is w
    assert asked == [mark]                                      # a save asked for after it
    seen = anc.as_ordered(w, book, lambda m: False)
    x = seen.wings[28]
    assert (x.transferring, x.mission, x.region, x.base, x.period) == (9, 0, 0, 4, 2)
    assert seen.wings[31] is w.wings[31] and w.wings[28].transferring is None  # never changed
    # what is ordered after the move is over it
    book.claim(anc.plan_wing({"action": "mission", "wing": 28, "mission": "interception"}, seen,
                             None, text, "GER"), w.hour, seen, mark=G.now())
    x = anc.as_ordered(w, book, lambda m: False).wings[28]
    assert (x.transferring, x.mission, x.region) == (9, 4, 0)
    assert book.claims["wing", 28, "mission"].waiting == 9
    # and the screen gives a wing on its way no region by that picture (#1585)
    with pytest.raises(anc.Refused, match=r"wing\(s\) \[28\] are on their way to a new base"):
        anc.plan_wing({"action": "region", "wing": 28, "region": 9}, seen, None, text, "GER")


def test_1588_a_mission_given_after_a_rebase_waits_and_is_posted_again_on_arrival(tmp_path,
                                                                                  monkeypatch):
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    assert r(wing("rebase", 28, base=9)).ok
    assert r(wing("mission", 28, mission="interception")).ok and len(rig.asked) == 1
    claim = r.book.claims["wing", 28, "mission"]
    rig.wings[28]["mission"] = 0                # the transfer under way shows no mission
    assert r.book.review(anc.world(rig.picture(), "GER")) == [] and claim.waiting == 9
    assert r.book.ends == dict.fromkeys(anc.ENDS, 0)
    rig.arrive(28)
    assert r.book.review(anc.world(rig.picture(), "GER")) == [claim]
    assert claim.again_why == "wing 28 has arrived at air base 9" and claim.waiting is None
    assert claim.undone == 0 and r.book.ends["undone_by_ai"] == 0


@pytest.mark.parametrize("order, command", [
    (wing("rebase", 28, base=9), "CStratAirTransferCommand"),
    (wing("mission", 28, mission="interception"), "CStratAirSetMissionCommand"),
    (wing("period", 28, period="night"), "CStratAirDayNightCommand"),
], ids=["rebase", "mission", "period"])
def test_1588_an_order_sent_and_not_answered_marks_its_wing_for_every_order(
        tmp_path, monkeypatch, order, command):
    """Nothing is claimed or carried for it, and it may be in force all the same."""
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    theirs(rig)
    rig.sleep(5.0)
    send = r._send                                                    # noqa: SLF001

    def silent(channel, plan):          # the game takes the command; its answer never comes
        ack = send(channel, plan)
        return None if plan.command == command else ack

    r._send = silent                                                  # noqa: SLF001
    got = r(order)
    assert got.pending and not got.ok and len(rig.asked) == 1
    assert ("wing", 28) in r._marked() and r.book.moves == {}         # noqa: SLF001
    assert not any(key[1] == 28 for key in r.book.claims)
    # another wing: by the save in hand
    assert r(wing("aggressiveness", 31, level=next(iter(anc.AGGRESSION)))).ok
    assert len(rig.asked) == 1
    # the wing of the order that was not answered: by a save asked for after it
    got = r(wing("aggressiveness", 28, level=next(iter(anc.AGGRESSION))))
    assert got.ok and len(rig.asked) == 2 and "placed by" not in got.text
    assert rig.asked[-1] > rig.commands[0][0]


UNANSWERED = [
    (anc.Plan("CStratAirSetMissionCommand", {"wing_id": [28, 31], "mission": 4}, "", "wing",
              (28, 31), ("mission", 4)), (("wing", 28), ("wing", 31))),
    (anc.Plan("CStratAirChangeAggressivnessCommand", {"wing_id": 28, "level": 1}, ""),
     (("wing", 28),)),
    (anc.Plan("CStratAirTransferCommand", {"wing_id": 28, "base_id": 9}, "", "wing", (28,),
              ("base", 9)), (("wing", 28),)),
    (anc.Plan("CNavalMissionSetTypeCommand", {"tf_id": [7156], "mission": 1}, "", "task_force",
              (7156,)), (("task_force", 7156),)),
    (anc.Plan("CNavyRepairModeCommand", {"tf_id": [7156], "mode": 1}, ""),
     (("task_force", 7156),)),
    (anc.Plan("CNavalMissionSetRegionsCommand", {"tf_id": 7157, "region": [30]}, "", "task_force",
              (7156,), ("has_region", 30)), (("fleet", 7157),)),
    (anc.Plan("CDeployAirWingCommand", {"base_id": 9, "sub_unit": "fighter"}, "", "wing", (),
              ("deploy", ("fighter", 9, 100))), ()),
    (anc.Plan("", {}, "", "wing", (28,), release=True), (("wing", 28),)),
]


@pytest.mark.parametrize("plan, units", UNANSWERED,
                         ids=[plan.command or "release" for plan, _u in UNANSWERED])
def test_1588_what_an_order_that_was_not_answered_touches(plan, units):
    assert anc.touches(plan, answered=False) == units


def test_1588_a_refused_region_says_what_the_game_refuses_one_for(tmp_path, monkeypatch):
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    theirs(rig)
    rig.sleep(5.0)
    rig.refuse = lambda plan: plan.command == "CStratAirEnableMissionCommand"
    got = r(wing("region", 31, region=9))
    assert not got.ok and got.guard and len(rig.asked) == 1
    assert ("refused by the game's own check; the game gives no reason. It refuses a region for "
            "a wing that is on its way to another base (the air view shows a transfer under "
            "way), and that is not its only cause; it was placed by the save of") in got.text


# --- (c) a fleet's area, and a task force's mission -----------------------------------------------

def test_1588_an_area_marks_its_fleet_and_not_the_task_force(tmp_path, monkeypatch):
    fleets = {7157: {"regions": [], "tfs": [7156, 7160]}}
    rig = moving(tmp_path, monkeypatch, fleets=fleets)
    r = routed(rig)
    assert r(fleet("set_regions", 7156, region=30)).ok and len(rig.asked) == 1
    assert ("fleet", 7157) in r._marked() and ("task_force", 7156) not in r._marked()  # noqa: SLF001
    # the orders of that task force that read nothing of the area: by the save in hand
    for order in (fleet("mission", 7156, mission="patrol"), fleet("engagement", 7156, rule=1),
                  fleet("repair", 7156, mode=2)):
        assert r(order).ok and len(rig.asked) == 1, order
    # its area again: the area is the fleet's, and the save in hand has it without region 30
    got = r(fleet("add_region", 7156, region=44))
    assert got.ok and len(rig.asked) == 2 and rig.fleets[7157]["regions"] == [30, 44]
    # the home base is the fleet's as well
    assert r(fleet("home_base", 7160, province=241)).ok and len(rig.asked) == 3


def test_1588_a_mission_and_then_an_area_for_a_fleet_in_reserve_are_placed_by_one_save(
        tmp_path, monkeypatch):
    """#1585 refuses an area for a task force in reserve and says to give it a mission first.
    The save in hand is from before that mission."""
    rig = moving(tmp_path, monkeypatch)
    rig.tf_mission[7156] = anc.RESERVE
    r = routed(rig)
    theirs(rig)
    rig.sleep(5.0)
    assert r(fleet("mission", 7156, mission="patrol")).ok and rig.tf_mission[7156] == 1
    got = r(fleet("set_regions", 7156, region=30))
    assert got.ok and len(rig.asked) == 1, got.text
    assert "fleet 7157's area (task force 7156) set to region 30" in got.text
    assert "placed by the save of 1941.6.1.12 (asked for" in got.text
    assert rig.fleets[7157]["regions"] == [30]


def test_1588_a_save_asked_for_after_the_mission_that_shows_reserve_still_refuses_the_area(
        tmp_path, monkeypatch):
    rig = moving(tmp_path, monkeypatch)
    rig.tf_mission[7156] = anc.RESERVE
    r = routed(rig)
    assert r(fleet("mission", 7156, mission="patrol")).ok and len(rig.asked) == 1
    rig.tf_mission[7156] = anc.RESERVE          # the game's AI put it back in reserve
    theirs(rig)
    got = r(fleet("set_regions", 7156, region=30))
    assert not got.ok and "task force 7156 is in reserve" in got.text, got.text
    # (once more by a save of now, as every refusal by what another request's save shows)
    assert len(rig.asked) == 3 and rig.fleets[7157]["regions"] == []


def test_1588_a_task_forces_mission_is_put_over_a_save_asked_for_before_it(tmp_path,
                                                                           monkeypatch):
    rig = moving(tmp_path, monkeypatch)
    rig.tf_mission[7156] = anc.RESERVE
    w = anc.world(rig.picture(), "GER")
    assert w.task_forces[7156].mission == anc.RESERVE
    book = anc.Standing()
    mark = G.now()
    book.claim(anc.plan_fleet({"action": "mission", "task_force": 7156, "mission": "patrol"}, w),
               w.hour, w, mark=mark)
    assert anc.as_ordered(w, book) is w and anc.as_ordered(w, book, lambda m: True) is w
    seen = anc.as_ordered(w, book, lambda m: m is not mark)
    assert seen.task_forces[7156].mission == 1 and w.task_forces[7156].mission == anc.RESERVE
    assert seen.wings is w.wings
    # a claim that does not know its post is not put over any save
    book.claims["task_force", 7156, "mission"].after = None
    assert anc.as_ordered(w, book, lambda m: False) is w


# --- (d) the age of the save, by what the order posts ---------------------------------------------

def test_1588_a_save_places_a_plain_order_for_five_game_days_and_an_area_for_two_and_a_half(
        tmp_path, monkeypatch):
    assert (G.PLAIN_DAYS, G.ORDER_DAYS) == (5.0, 2.5)
    rig = moving(tmp_path, monkeypatch)
    monkeypatch.setitem(G._CONFIG, "hour", lambda: rig.hours)         # noqa: SLF001
    r = routed(rig)
    theirs(rig)
    rig.sleep(10.0)
    rig.hours += 24.0 * G.ORDER_DAYS + 1.0      # 2.5 game days and an hour
    for order in (wing("mission", 28, mission="interception"), wing("rebase", 31, base=9),
                  fleet("mission", 7156, mission="patrol"), fleet("engagement", 7156, rule=1)):
        got = r(order)
        assert got.ok and len(rig.asked) == 1 and "placed by the save of" in got.text, order
    # an area names a fleet read from the save: too old for it
    got = r(fleet("add_region", 7156, region=30))
    assert got.ok and len(rig.asked) == 2 and "placed by" not in got.text
    rig.sleep(10.0)
    rig.hours += 24.0 * G.PLAIN_DAYS - 1.0      # an hour less than five game days
    assert r(wing("period", 28, period="night")).ok and len(rig.asked) == 2
    rig.hours += 2.0
    assert r(wing("period", 31, period="night")).ok and len(rig.asked) == 3


def test_1588_the_limit_of_a_plain_order_is_a_setting_read_at_each_order(tmp_path, monkeypatch):
    rig = moving(tmp_path, monkeypatch)
    monkeypatch.setitem(G._CONFIG, "hour", lambda: rig.hours)         # noqa: SLF001
    r = routed(rig)
    theirs(rig)
    rig.hours += 30.0
    monkeypatch.setenv("HOI4_SAVE_PLAIN_DAYS", "1")
    assert G.plain_days() == 1.0
    assert r(wing("mission", 28, mission="interception")).ok and len(rig.asked) == 2
    monkeypatch.setenv("HOI4_SAVE_PLAIN_DAYS", "long")
    assert G.plain_days() == G.PLAIN_DAYS
    assert r._days("air", "mission") == G.PLAIN_DAYS                  # noqa: SLF001
    assert r._days("navy", "mission") == G.PLAIN_DAYS                 # noqa: SLF001
    for action in anc.FLEET_WIDE:
        assert r._days("navy", action) == G.ORDER_DAYS                # noqa: SLF001


def test_1588_a_split_is_placed_by_a_save_of_now_however_its_action_is_written(tmp_path,
                                                                              monkeypatch):
    """The planner reads the action in lower case; the route took 'Split' for an order that
    makes no wing and placed it by the save in hand."""
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    theirs(rig)
    rig.sleep(5.0)
    got = r(wing("Split", 28, planes=40))
    assert got.ok and "placed by" not in got.text, got.text
    # one save to place it by and one after it (the new wing's number)
    assert len(rig.asked) == 3 and rig.asked[1] < rig.commands[0][0] < rig.asked[2]


def test_1588_a_claims_clocks_start_at_the_games_hour_of_its_post(tmp_path, monkeypatch):
    start, saved = anc.an.date_hours("1936.1.1"), anc.an.date_hours("1941.6.1.12")
    # the two counts of the game's hour: the save's, and game.log's since 1936
    assert watch.game_hour("1941.6.1.12") == saved - start
    rig = moving(tmp_path, monkeypatch)
    rig.hours = float(saved - start)
    monkeypatch.setitem(G._CONFIG, "hour", lambda: rig.hours)         # noqa: SLF001
    r = routed(rig)
    theirs(rig)
    rig.sleep(10.0)
    rig.hours += 100.0                          # four game days on: the save still places it
    assert r(wing("mission", 28, mission="interception")).ok and len(rig.asked) == 1
    claim = r.book.claims["wing", 28, "mission"]
    assert claim.since == claim.posted_hour == saved + 100
    # without the game's hour: the hour of the save, as before
    monkeypatch.setitem(G._CONFIG, "hour", None)                      # noqa: SLF001
    assert r(wing("mission", 31, mission="interception")).ok
    assert r.book.claims["wing", 31, "mission"].since == saved
    # an hour that cannot be this game's (another game's log) moves the clocks six days at most
    world = SimpleNamespace(hour=saved)
    monkeypatch.setitem(G._CONFIG, "hour", lambda: saved - start + 24.0 * 400)   # noqa: SLF001
    assert r._hour_posted(world) == saved + 24 * 6                    # noqa: SLF001
    monkeypatch.setitem(G._CONFIG, "hour", lambda: saved - start - 500.0)        # noqa: SLF001
    assert r._hour_posted(world) == saved                             # noqa: SLF001
    assert r._hour_posted(SimpleNamespace(hour=None)) is None         # noqa: SLF001


# --- (e) the slow step -----------------------------------------------------------------------------

def test_1588_with_the_budget_used_up_a_save_that_can_wait_comes_90_s_after_the_last(steady):
    assert G.SLOW_S == 90.0 and G.EVERY_S == 41.0
    seats = {tag: G._Process() for tag in SEATS}                      # noqa: SLF001
    _burst(steady)                              # eight orders' saves, 8 s apart
    last = steady.asked[-1] + steady.write_s
    with acting(seats["GER"]):
        waiting = G.steady_once(steady.post, WHY.format("GER"), clock=steady.mono,
                                sleep=steady.sleep)
    assert waiting.waiting and waiting.why.endswith("comes 90 s after the last")
    who = looks(steady, seats, 200.0)
    assert 90.0 <= who[0][1] - last < 92.0 and 90.0 <= who[1][1] - (who[0][1] + 3.0) < 92.0


# --- (f) what the steady save says -----------------------------------------------------------------

def test_1588_a_save_the_budget_alone_holds_back_says_which_window_is_full(steady):
    seats = {tag: G._Process() for tag in SEATS}                      # noqa: SLF001
    _burst(steady)
    written = steady.written()

    def look():
        with acting(seats["GER"]):
            return G.steady_once(steady.post, WHY.format("GER"), clock=steady.mono,
                                 sleep=steady.sleep)

    early = look()                              # the gap since the last save is not over yet
    assert early.waiting and (early.full, early.due) == ("", 0.0)
    steady.sleep(written + G.EVERY_S + 1.0 - steady.t)
    held = look()                               # it is now, and the budget alone holds it
    assert held.waiting and held.full == "7 were asked for in the last 300 s"
    assert held.due == pytest.approx(written + G.EVERY_S)
    assert look().due == held.due and len(steady.asked) == 8
    # a save that is asked for carries neither
    steady.sleep(60.0)
    asked = look()
    assert not asked.waiting and (asked.full, asked.due) == ("", 0.0) and len(steady.asked) == 9


def test_1588_the_steady_save_says_when_its_budget_holds_it_back_how_often_and_when_no_more(
        monkeypatch):
    monkeypatch.delenv(G.EVERY_ENV, raising=False)
    lines: list[str] = []
    at = [1000.0]
    said = G.Held(say=lines.append, clock=lambda: at[0])
    gap = G.Saved(None, None, "no save was asked for yet: the last one was written less than 41 s "
                              "ago", waiting=True)
    held = G.Saved(None, None, "no save was asked for yet: 7 were asked for in the last 300 s, so "
                               "one that can wait comes 90 s after the last", waiting=True,
                   full="7 were asked for in the last 300 s", due=5000.0)
    for saved in (None, gap, G.Saved(True, None)):
        said.look(saved)
    assert lines == []
    said.look(held)
    assert lines == ["steady save: held back by its budget: 7 were asked for in the last 300 s, "
                     "so it comes when a place is free again, 90 s after the last save at the "
                     "latest, and not 41 s after it"]
    for _ in range(40):                         # the looks of the same save count once
        at[0] += 1.0
        said.look(held)
    for due in (5090.0, 5180.0):                # two more saves the gap made due and it held
        at[0] += 90.0
        said.look(replace(held, due=due))
    assert len(lines) == 1
    at[0] = 1000.0 + G.STEADY_SAY_S
    said.look(gap)
    assert lines[1:] == ["steady save: held back by its budget 3 time(s) in the last 300 s"]
    at[0] += G.STEADY_SAY_S - 1.0
    said.look(None)
    assert len(lines) == 2
    at[0] += 1.0                                # five minutes without one held back
    said.look(None)
    assert lines[2:] == ["steady save: no longer held back by its budget (not once in the last "
                         "300 s)"]
    at[0] += 2 * G.STEADY_SAY_S
    said.look(gap)
    assert len(lines) == 3                      # nothing to say while it is not held
    said.look(replace(held, due=9000.0))
    assert len(lines) == 4 and lines[3].startswith("steady save: held back by its budget: 7 were")


def test_1588_the_steady_saves_own_loop_says_that_its_budget_holds_it_back(tmp_path,
                                                                          monkeypatch):
    """The loop hands each look's answer to what says it. Without that the log has the start
    and the stop of a steady save that never came, and nothing between."""
    lines: list[str] = []
    for key, value in (("autosave", tmp_path / "autosave.hoi4"), ("person", False),
                       ("holds", None), ("hour", None), ("log", lines.append)):
        monkeypatch.setitem(G._CONFIG, key, value)                    # noqa: SLF001
    for env in (G.EVERY_ENV, G.BEAT_ENV):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(G, "STEADY_LOOK_S", 0.0)
    stop, made = threading.Event(), []
    held = G.Saved(None, None, "no save was asked for yet: 7 were asked for in the last 300 s, so "
                               "one that can wait comes 90 s after the last", waiting=True,
                   full="7 were asked for in the last 300 s", due=5000.0)

    def once(post, why, **kw):
        made.append(why)
        if len(made) == 3:
            stop.set()
        return held

    monkeypatch.setattr(G, "steady_once", once)
    G.steady(lambda: None, stop, WHY.format("GER"))
    assert made == [WHY.format("GER")] * 3 and len(lines) == 3, lines
    assert lines[0].startswith("steady save: on for this responder")
    assert lines[1].startswith("steady save: held back by its budget: 7 were asked for in the "
                               "last 300 s, so it comes when a place is free again")
    assert lines[2].startswith("steady save: off for this responder")


def test_1588_the_steady_save_says_when_it_starts_and_when_it_stops(tmp_path, monkeypatch):
    folder = tmp_path / "save games"
    folder.mkdir()
    lines: list[str] = []
    for key, value in (("autosave", folder / "autosave.hoi4"), ("person", False), ("holds", None),
                       ("hour", None), ("log", lines.append)):
        monkeypatch.setitem(G._CONFIG, key, value)                    # noqa: SLF001
    for env in (G.EVERY_ENV, G.BEAT_ENV):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(G, "_ME", G._Process())                       # noqa: SLF001
    monkeypatch.setattr(G, "STEADY_LOOK_S", 0.05)
    link, responder = Link(folder / "autosave.hoi4"), SimpleNamespace()
    cli._steady_save(responder, link, "GER", None)                    # noqa: SLF001
    try:
        assert _wait(lambda: len(lines) == 2)
        assert lines[0] == (
            "steady save: on for this responder (the steady save for every country's sections "
            "(asked for by GER)): 41 s after the last save, whoever asked for that one, and 90 s "
            "after it at the latest while 7 were asked for in the last 300 s or 42 were asked "
            "for in the last 1800 s")
        assert lines[1].startswith("save asked for: the steady save for every country's sections")
    finally:
        responder.steady_save.set()
    assert _wait(lambda: not any(t.name == "save-steady" for t in threading.enumerate()))
    assert lines[2:] == ["steady save: off for this responder, which is closing (the other "
                         "responders' go on)"]


@pytest.mark.parametrize("person, link, env, why", [
    ("GER", True, None, "a person plays a country"),
    (None, False, None, "this session has no command DLL to ask through"),
    (None, True, (G.BEAT_ENV, "off"), f"{G.BEAT_ENV} says off"),
    (None, True, (G.EVERY_ENV, "0"), f"{G.EVERY_ENV} is 0"),
], ids=["a person plays", "no command DLL", "turned off", "no spacing"])
def test_1588_a_responder_that_asks_for_no_steady_save_says_why(tmp_path, monkeypatch, person,
                                                                link, env, why):
    folder = tmp_path / "save games"
    folder.mkdir()
    lines: list[str] = []
    for key, value in (("autosave", folder / "autosave.hoi4"), ("person", person is not None),
                       ("holds", None), ("hour", None), ("log", lines.append)):
        monkeypatch.setitem(G._CONFIG, key, value)                    # noqa: SLF001
    for name in (G.EVERY_ENV, G.BEAT_ENV):
        monkeypatch.delenv(name, raising=False)
    if env:
        monkeypatch.setenv(*env)
    monkeypatch.setattr(G, "STEADY_LOOK_S", 0.05)
    made = Link(folder / "autosave.hoi4")
    responder = SimpleNamespace()
    cli._steady_save(responder, made if link else None, "SOV", person)   # noqa: SLF001
    stop = getattr(responder, "steady_save", None)
    try:
        assert _wait(lambda: len(lines) == 1)
        assert lines == [f"steady save: not asked for by this responder: {why}"]
        time.sleep(0.2)
        assert made.posts == [] and len(lines) == 1
    finally:
        if stop is not None:
            stop.set()
    assert _wait(lambda: not any(t.name == "save-steady" for t in threading.enumerate()))
    assert len(lines) == 1                      # it was never on: nothing to say at the end
