"""#1582: a wing or fleet order asks for a save of its own only when its own units changed, and
an order the game refused is not posted a second time unless a newer save can change it.

In the 29-minute trial U1573A, replayed under the rules of #1572, 52 of the 64 saves were the
wing and fleet route's own. 25 were asked for before an order: after a rebase, a fleet's area or
a release, one mark for the whole route made the newest save too old for every later order,
whatever unit it named (one country rebased six wings 7 to 14 s apart, a save each). 15 placed
an order a second time after the game's own check had refused it: 14 of them posted the same
command for the same units again, and the one that did not named a fleet read from the save.

What these tests hold the change to, clause by clause of the issue:

(a) an order is placed by the newest save unless that save was asked for before this route's
    last post that changed a unit the order names and that no claim carries (a wing, a task
    force, and for an area or a home base order the fleet of the named task force);
(b) that save was asked for at most HOI4_SAVE_ORDER_DAYS game days ago by the game's own hour
    as well as at most one gap and 30 s ago; without the game's hour the seconds decide;
(c) an order the game's own check refuses as another request's save placed it is placed a
    second time only when its command carries a value read from the save;
(d) a refusal of the order's own words asks for no newer save;
(e) the next order on a released unit is placed by a later save, and only that unit's.

The game is the made-up one of tests/test_1455_save_sharing.py: a save is the picture of the
moment it was asked for, on clocks the test moves.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import save_guard as G
from test_1084_airnavy_route import save
from test_1455_save_sharing import Rig, _made_up, acting, ask, route

POOL = """\t\tair_wing_pool={{
\t\t\tid={{ id={pool} type=4713 }}
\t\t\tdefinition=fighter
\t\t\tair_base={{ id={base} type=65 }}
\t\t\tair_wings={{
\t\t\t\tid={{ id={id} type=69 }}
\t\t\t\tcount=100
\t\t\t\tmission={{
\t\t\t\t\ttype={mission}
\t\t\t\t\tperiod={period}
\t\t\t\t\tstrategic_region={region}
\t\t\t\t}}
\t\t\t\tname="W {id}"
\t\t\t\tallow_mission_type=2053
\t\t\t}}
\t\t}}
"""
FLEET = """\t\t\tfleet={{
\t\t\t\tid={{ id={id} type=61 }}
\t\t\t\tname="Fleet {id}"
{tfs}\t\t\t\thome_base=241
\t\t\t}}
"""
TASK_FORCE = """\t\t\t\ttask_force={{
\t\t\t\t\tid={{ id={id} type=61 }}
\t\t\t\t\tname="TF {id}"
\t\t\t\t\tlocation=241
\t\t\t\t\tlogical_country="GER"
\t\t\t\t\tmission={{
\t\t\t\t\t\tmission=1
\t\t\t\t\t\taccessible_regions={{ {regions} }}
\t\t\t\t\t\tnavy_engagement_rule=2
\t\t\t\t\t}}
\t\t\t\t\trepair_mode=3
\t\t\t\t}}
"""


class Many(Rig):
    """Germany with the wings and the fleets the test gives it, in a game whose hour the test
    moves. ``refuse``: the plans the game's own check says no to."""

    def __init__(self, tmp_path, wings=(28, 31), fleets=None, **kw):
        super().__init__(tmp_path, **kw)
        self.wings = {i: {"mission": 1, "region": 7, "period": 2, "base": 4} for i in wings}
        #: fleet id -> its area and its task forces
        self.fleets = fleets if fleets is not None else {7157: {"regions": [], "tfs": [7156]}}
        self.hours = 1000.0
        self.refuse = None
        self.refused: list[tuple[str, dict]] = []

    def picture(self) -> str:
        text = save()
        head = text[:text.index("\tGER={\n\t\tair_wing_pool")]
        rest = text[text.index("\tFRA={"):text.index("\ncountries={") + 1]
        pools = "".join(POOL.format(pool=65376 + n, id=i, **w)
                        for n, (i, w) in enumerate(self.wings.items()))
        navy = "".join(FLEET.format(id=f, tfs="".join(
            TASK_FORCE.format(id=t, regions=" ".join(map(str, v["regions"]))) for t in v["tfs"]))
            for f, v in self.fleets.items())
        return (f"{head}\tGER={{\n{pools}\t}}\n{rest}"
                f"countries={{\n\tGER={{\n\t\tnavy={{\n{navy}\t\t}}\n\t}}\n}}\n")

    def apply(self, command: str, values: dict) -> None:
        self.commands.append((self.t, command))
        ids = values.get("wing_id")
        ids = ids if isinstance(ids, list) else [ids]
        if command == "CStratAirSetMissionCommand":
            for i in ids:
                self.wings[i]["mission"] = values["mission"]
        elif command == "CStratAirEnableMissionCommand":
            for i in ids:
                self.wings[i].update(region=values["region"], mission=0)
        elif command == "CStratAirDayNightCommand":
            self.wings[ids[0]]["period"] = values["period"]
        elif command == "CStratAirTransferCommand":
            self.wings[ids[0]]["base"] = values["base_id"]
        elif command == "CNavalMissionSetRegionsCommand":
            self.fleets[values["tf_id"]]["regions"] = list(values["region"])
        elif command == "CNavalMissionAddRegionCommand":
            self.fleets[values["tf_id"]]["regions"].append(values["region"])


def routed(rig, **kw):
    """The route into ``rig``; a plan ``rig.refuse`` picks is refused by the game's own check."""
    r = route(rig, **kw)
    send = r._send                                                    # noqa: SLF001

    def sent(channel, plan):
        if rig.refuse is not None and rig.refuse(plan):
            rig.t += 0.01
            G.posted()                          # a post all the same: the game looked at it
            rig.refused.append((plan.command, dict(plan.values)))
            return SimpleNamespace(posted=False, refused=None, reason="")
        return send(channel, plan)

    r._send = sent                                                    # noqa: SLF001
    return r


def many(tmp_path, monkeypatch, **kw):
    rig = _made_up(monkeypatch, Many(tmp_path, **kw))
    for env in ("HOI4_SAVE_ORDER_DAYS", "HOI4_SAVE_PLAIN_DAYS"):
        monkeypatch.delenv(env, raising=False)
    return rig


def theirs(rig) -> None:
    """Another country's responder asks for a save, which every process may take."""
    with acting(G._Process()):                                        # noqa: SLF001
        ask(rig, why="SOV's read of a save for a decision")


def wing(action: str, ident, **more) -> dict:
    return {"name": "wing_order", "arguments": {"action": action, "wing": ident, **more}}


def fleet(action: str, ident, **more) -> dict:
    return {"name": "fleet_order", "arguments": {"action": action, "task_force": ident, **more}}


# --- (a) only the order's own units ----------------------------------------------------------------

def test_1582_a_rebase_of_one_wing_leaves_the_save_good_for_an_order_on_another(tmp_path,
                                                                                monkeypatch):
    rig = many(tmp_path, monkeypatch)
    r = routed(rig)
    assert r(wing("rebase", 28, base=9)).ok and len(rig.asked) == 1
    got = r(wing("mission", 31, mission="interception"))
    assert got.ok and len(rig.asked) == 1, "a save was asked for over another wing's rebase"
    assert "placed by the save of 1941.6.1.12 (asked for" in got.text
    # the wing that was rebased: whether it is still on its way, only a save from after the
    # rebase says (#1588: a region reads that; the orders that do not are placed by the save
    # in hand, tests/test_1588_order_saves.py)
    moved = rig.t
    got = r(wing("region", 28, region=9))
    assert got.ok and len(rig.asked) == 2 and "placed by" not in got.text
    assert rig.reads[-1] > moved - 1.0 and rig.asked[-1] > rig.commands[0][0]


def test_1582_six_wings_rebased_in_one_turn_are_placed_by_one_save(tmp_path, monkeypatch):
    """U1573A: ENG rebased six wings 7 to 14 s apart, and each rebase asked for a save."""
    rig = many(tmp_path, monkeypatch, wings=(21, 22, 23, 24, 25, 26))
    r = routed(rig)
    said = [r(wing("rebase", i, base=9)) for i in rig.wings]
    assert all(got.ok for got in said) and len(rig.asked) == 1, len(rig.asked)
    assert [command for _at, command in rig.commands] == ["CStratAirTransferCommand"] * 6
    assert all(w["base"] == 9 for w in rig.wings.values())
    # a second rebase of one of them is placed by a save that shows the first
    got = r(wing("rebase", 23, base=4))
    assert got.ok and len(rig.asked) == 2 and rig.wings[23]["base"] == 4


def test_1582_a_fleets_area_makes_the_save_too_old_for_that_fleets_area_orders_only(tmp_path,
                                                                                    monkeypatch):
    fleets = {7157: {"regions": [], "tfs": [7156, 7160]}, 7300: {"regions": [], "tfs": [7301]}}
    rig = many(tmp_path, monkeypatch, fleets=fleets)
    r = routed(rig)
    assert r(fleet("set_regions", 7156, region=30)).ok and len(rig.asked) == 1
    assert rig.fleets[7157]["regions"] == [30]
    # another fleet's area, and a mission for a task force of the same fleet (a mission reads
    # nothing of the area): by the save in hand
    assert r(fleet("add_region", 7301, region=44)).ok and len(rig.asked) == 1
    assert r(fleet("mission", 7160, mission="patrol")).ok and len(rig.asked) == 1
    # the area of the same fleet, by its other task force: the area is the whole fleet's, and
    # the save in hand has it without region 30
    got = r(fleet("add_region", 7160, region=30))
    assert not got.ok and len(rig.asked) == 2, got.text
    assert "region 30 is already in task force 7160's mission area" in got.text
    assert len(rig.commands) == 3


def test_1582_a_task_force_the_save_shows_in_a_fleet_whose_area_was_set_since_is_read_again(
        tmp_path, monkeypatch):
    """The game's AI moves task forces between fleets. The last save read had 7160 in fleet
    7300; the save in hand has it in fleet 7157, whose area this route set after that save was
    asked for."""
    fleets = {7157: {"regions": [], "tfs": [7156]}, 7300: {"regions": [], "tfs": [7160]}}
    rig = many(tmp_path, monkeypatch, fleets=fleets)
    r = routed(rig)
    send = r._send                                                    # noqa: SLF001

    def sent(channel, plan):            # the AI's move, and another country's save, before the ack
        if plan.command == "CNavalMissionSetRegionsCommand" and len(rig.asked) == 1:
            rig.fleets[7157]["tfs"].append(rig.fleets[7300]["tfs"].pop())
            with acting(G._Process()):                                # noqa: SLF001
                ask(rig, wait=False)
        return send(channel, plan)

    r._send = sent                                                    # noqa: SLF001
    assert r(fleet("set_regions", 7156, region=30)).ok and len(rig.asked) == 2
    # the route knows 7160 by the fleet its last save had it in, and marked the fleet it set
    assert r._fleet_of[7160] == 7300 and ("fleet", 7157) in r._marked()   # noqa: SLF001
    rig.sleep(5.0)
    # the area of 7160's fleet: the save in hand shows it in 7157, without the area set since
    got = r(fleet("add_region", 7160, region=30))
    assert len(rig.asked) == 3, "the order was placed by a save from before the fleet's area"
    assert not got.ok and "region 30 is already in task force 7160's mission area" in got.text


# --- (b) the age of the save, in game days too -----------------------------------------------------

def test_1582_a_save_of_more_game_days_than_the_limit_does_not_place_an_order(tmp_path,
                                                                              monkeypatch):
    rig = many(tmp_path, monkeypatch)
    monkeypatch.setitem(G._CONFIG, "hour", lambda: rig.hours)         # noqa: SLF001
    r = routed(rig)
    theirs(rig)
    rig.sleep(20.0)
    # (#1588: a wing's mission posts nothing read from the save, and its limit is PLAIN_DAYS)
    rig.hours += 24.0 * G.PLAIN_DAYS - 1.0      # inside the limit: that save places the order
    got = r(wing("mission", 28, mission="interception"))
    assert got.ok and len(rig.asked) == 1 and "placed by the save of" in got.text
    rig.hours += 2.0                            # the limit and an hour, 20 s on the wall clock
    got = r(wing("mission", 31, mission="interception"))
    assert got.ok and len(rig.asked) == 2 and "placed by" not in got.text
    # the game stands still (a hold): the seconds count as before
    rig.sleep(G.every() + G.FRESH_S - 5.0)
    assert r(wing("period", 28, period="night")).ok and len(rig.asked) == 2
    rig.sleep(10.0)
    assert r(wing("period", 31, period="night")).ok and len(rig.asked) == 3


def test_1582_the_limit_in_game_days_is_a_setting_and_is_read_at_each_order(tmp_path,
                                                                            monkeypatch):
    rig = many(tmp_path, monkeypatch)
    monkeypatch.setitem(G._CONFIG, "hour", lambda: rig.hours)         # noqa: SLF001
    r = routed(rig)
    theirs(rig)
    rig.hours += 24.0
    monkeypatch.setenv("HOI4_SAVE_ORDER_DAYS", "0.5")
    assert G.order_days() == 0.5
    # (#1588: an area names a fleet read from the save, and this limit is its own)
    assert r(fleet("add_region", 7156, region=30)).ok and len(rig.asked) == 2
    monkeypatch.setenv("HOI4_SAVE_ORDER_DAYS", "soon")
    assert G.order_days() == G.ORDER_DAYS


def test_1582_a_save_whose_game_hour_nobody_wrote_down_is_new_enough_for_seconds_only(
        tmp_path, monkeypatch):
    rig = many(tmp_path, monkeypatch)
    r = routed(rig)
    theirs(rig)                                 # asked for while no process knew the game's hour
    monkeypatch.setitem(G._CONFIG, "hour", lambda: rig.hours)         # noqa: SLF001
    rig.sleep(G.RECENT_BLIND_S - 5.0)
    assert r(wing("mission", 28, mission="interception")).ok and len(rig.asked) == 1
    rig.sleep(10.0)
    assert r(wing("mission", 31, mission="interception")).ok and len(rig.asked) == 2


def test_1582_the_need_of_an_order_carries_the_limit_in_game_hours(monkeypatch):
    monkeypatch.setattr(G, "_WALL", lambda: 5000.0)
    monkeypatch.setitem(G._CONFIG, "hour", None)                      # noqa: SLF001
    blind = G.after(None, 71.0, 2.5)
    assert (blind.fresh, blind.hour, blind.blind) == (4929.0, float("-inf"), float("-inf"))
    monkeypatch.setitem(G._CONFIG, "hour", lambda: 900.0)             # noqa: SLF001
    moment = G.Need(7, 4000.0, 300.0)
    need = G.after(moment, 71.0, 2.5)
    assert (need.tick, need.wall, need.mono) == (7, 4000.0, 300.0)
    assert (need.fresh, need.hour, need.blind) == (4929.0, 840.0, 5000.0 - G.RECENT_BLIND_S)
    # with no limit in days given, the seconds alone (every other reader of after())
    assert G.after(moment, 71.0).hour == float("-inf")


# --- (c) a second placement only when a newer save can change the command --------------------------

def test_1582_an_order_the_game_refuses_is_placed_again_only_when_it_names_a_fleet_from_the_save(
        tmp_path, monkeypatch):
    rig = many(tmp_path, monkeypatch)
    r = routed(rig)
    theirs(rig)
    rig.sleep(12.0)
    # a wing's region: the command is the wings and the region the LLM gave, by any save
    rig.refuse = lambda plan: plan.command == "CStratAirEnableMissionCommand"
    got = r(wing("region", 28, region=9))
    assert not got.ok and got.guard and len(rig.asked) == 1, got.text
    assert [command for command, _values in rig.refused] == ["CStratAirEnableMissionCommand"]
    assert re.search(r"refused by the game's own check; the game gives no reason\. It refuses a "
                     r"region for a wing that is on its way to another base \(the air view shows "
                     r"a transfer under way\), and that is not its only cause; it was placed by "
                     r"the save of 1941\.6\.1\.12 \(asked for 1\d s ago\), and a save of now "
                     r"would post the same order", got.text), got.text
    assert "a save asked for just now" not in got.text
    assert ("wing", 28, "region") not in r.book.claims and rig.commands == []
    # a fleet's area: the fleet is read from the save, and the AI has moved the task force
    rig.fleets = {7160: {"regions": [], "tfs": [7156]}}
    rig.refuse = lambda plan: plan.values.get("tf_id") == 7157
    got = r(fleet("set_regions", 7156, region=30))
    assert got.ok and len(rig.asked) == 2 and rig.fleets[7160]["regions"] == [30], got.text
    assert rig.refused[-1] == ("CNavalMissionSetRegionsCommand", {"tf_id": 7157, "region": [30]})
    assert "fleet 7160's area (task force 7156) set to region 30" in got.text
    assert re.search(r"placed by a save asked for just now \(before that, placed by the save "
                     r"of 1941\.6\.1\.12 \(asked for 1\d s ago\), the game's own check refused "
                     r"it\)", got.text), got.text


def test_1582_an_area_order_refused_by_a_save_of_now_too_says_both(tmp_path, monkeypatch):
    rig = many(tmp_path, monkeypatch)
    r = routed(rig)
    theirs(rig)
    rig.refuse = lambda plan: plan.command == "CNavalMissionSetRegionsCommand"
    got = r(fleet("set_regions", 7156, region=30))
    assert not got.ok and got.guard and len(rig.asked) == 2 and len(rig.refused) == 2
    assert "; a save asked for just now did not change that (before that, placed by the save of" \
        in got.text
    assert "would post the same order" not in got.text


@pytest.mark.parametrize("plan, read", [
    (anc.Plan("CStratAirSetMissionCommand", {"wing_id": [28], "mission": 4}, "", "wing", (28,)),
     False),
    (anc.Plan("CStratAirTransferCommand", {"wing_id": 28, "base_id": 9}, "", "wing", (28,)), False),
    (anc.Plan("CDeployAirWingCommand", {"base_id": 9, "sub_unit": "fighter"}, "", "wing", ()),
     False),
    (anc.Plan("CNavalMissionSetTypeCommand", {"tf_id": [7156], "mission": 1}, "", "task_force",
              (7156,)), False),
    (anc.Plan("CNavalMissionMoveCommand", {"tf_id": [7156], "province": 3, "safe": 0}, "",
              "task_force", (7156,)), False),
    (anc.Plan("CNavalMissionSetRegionsCommand", {"tf_id": 7157, "region": [30]}, "", "task_force",
              (7156,)), True),
    (anc.Plan("CNavalMissionAddRegionCommand", {"tf_id": 7157, "region": 30}, "", "task_force",
              (7156,)), True),
    (anc.Plan("CNavalMissionRemoveRegionCommand", {"tf_id": 7157, "region": [30]}, ""), True),
    (anc.Plan("CSetFleetHomeBaseCommand", {"tf_id": 7157, "naval_base": 241, "move": 0}, ""), True),
])
def test_1582_only_the_commands_that_name_a_fleet_carry_a_value_read_from_the_save(plan, read):
    assert anc.from_save(plan) is read


def test_1582_the_planner_reads_the_fleet_and_nothing_else_it_posts_from_the_save():
    """What from_save rests on: two saves that differ in everything a unit order's planner
    reads give the same command and values, but for the fleet of a task force."""
    one = anc.world(save(mission=1, region=7, period=2, tf_mission=1), "GER")
    two = anc.world(save(mission=4, region=9, period=1, tf_mission=2, regions="30 44",
                         date="1941.6.3.12").replace("id=7157 type=61", "id=7999 type=61"), "GER")
    wings = [{"action": "mission", "wing": 28, "mission": "interception"},
             {"action": "region", "wing": 28, "region": 12},
             {"action": "rebase", "wing": 28, "base": 9},
             {"action": "period", "wing": 28, "period": "night"},
             {"action": "aggressiveness", "wing": 28, "level": next(iter(anc.AGGRESSION))},
             {"action": "split", "wing": 28, "planes": 40},
             {"action": "disband", "wing": 28}]
    for args in wings:
        a, b = anc.plan_wing(args, one), anc.plan_wing(args, two)
        assert (a.command, a.values) == (b.command, b.values), args
        assert not anc.from_save(a)
    fleets = [{"action": "mission", "task_force": 7156, "mission": "patrol"},
              {"action": "engagement", "task_force": 7156, "rule": 1},
              {"action": "repair", "task_force": 7156, "mode": 2},
              {"action": "move", "task_force": 7156, "province": 3}]
    for args in fleets:
        a, b = anc.plan_fleet(args, one), anc.plan_fleet(args, two)
        assert (a.command, a.values) == (b.command, b.values), args
        assert not anc.from_save(a)
    for args in ({"action": "set_regions", "task_force": 7156, "region": 50},
                 {"action": "add_region", "task_force": 7156, "region": 50},
                 {"action": "remove_region", "task_force": 7156, "region": 30},
                 {"action": "home_base", "task_force": 7156, "province": 241}):
        b = anc.plan_fleet(args, two)
        assert anc.from_save(b) and b.values["tf_id"] == 7999, args


# --- (d) the order's own words ---------------------------------------------------------------------

OWN_WORDS = [
    (wing("mission", "abc", mission="interception"), "is not an id"),
    ({"name": "wing_order", "arguments": {"action": "mission", "mission": "interception"}},
     "name the wings by id"),
    (wing("region", 28, region="nowhere"), "is not a strategic region id or name"),
    (wing("rebase", 28), "rebase needs base"),
    ({"name": "wing_order", "arguments": {"action": "rebase", "wings": [28, 31], "base": 9}},
     "rebase takes one wing"),
    (wing("period", 28, period="dusk"), "period is one of"),
    (wing("aggressiveness", 28, level="wild"), "level is one of"),
    (fleet("engagement", 7156), "engagement needs rule"),
    (fleet("repair", 7156), "repair needs mode"),
    (fleet("move", 7156), "move needs province"),
    (fleet("home_base", 7156), "home_base needs province"),
    ({"name": "fleet_order", "arguments": {"action": "home_base", "task_forces": [7156, 7160],
                                           "province": 241}}, "home_base takes one task force"),
    (fleet("add_region", 7156, region=7), "region 7 is land"),
    (fleet("move", 7156, province=77), "province 77 is a lake"),
]


@pytest.mark.parametrize("order, why", OWN_WORDS, ids=[why for _order, why in OWN_WORDS])
def test_1582_a_refusal_of_the_orders_own_words_asks_for_no_newer_save(tmp_path, monkeypatch,
                                                                       order, why):
    monkeypatch.setattr(anc.an, "region_map", lambda index: ({}, {7: "Germany"}, {30, 44, 50}))
    monkeypatch.setattr(anc.an, "province_kinds", lambda index: {77: "lake"})
    rig = many(tmp_path, monkeypatch, fleets={7157: {"regions": [], "tfs": [7156, 7160]}})
    r = routed(rig)
    theirs(rig)
    rig.sleep(10.0)
    got = r(order)
    assert not got.ok and why in got.text, got.text
    assert len(rig.asked) == 1, "a save was asked for to place an order its own words refuse"
    assert "a save asked for just now" not in got.text and rig.commands == []


def test_1582_a_refusal_by_what_the_save_shows_is_still_placed_once_more_by_a_save_of_now(
        tmp_path, monkeypatch):
    rig = many(tmp_path, monkeypatch)
    r = routed(rig)
    rig.wings[28]["base"] = 9
    theirs(rig)                                 # the wing is at base 9 in that save
    rig.wings[28]["base"] = 4                   # and has been moved back since
    assert r(wing("rebase", 31, base=9)).ok and len(rig.asked) == 1
    got = r(wing("rebase", 28, base=9))         # another wing's rebase: the save in hand still
    assert got.ok and len(rig.asked) == 2 and rig.wings[28]["base"] == 9
    assert "placed by a save asked for just now (before that, the save of 1941.6.1.12" in got.text


# --- (e) a release, and what a post touches --------------------------------------------------------

def test_1582_a_release_makes_the_save_too_old_for_the_released_unit_only(tmp_path, monkeypatch):
    rig = many(tmp_path, monkeypatch)
    r = routed(rig)
    assert r(wing("mission", 28, mission="interception")).ok and len(rig.asked) == 1
    assert r(wing("release", 28)).ok and r.book.claims == {}
    assert r(wing("mission", 31, mission="interception")).ok and len(rig.asked) == 1
    # the released wing: its claim is gone, so the save from before its mission order is not
    # what the next order reads
    assert r(wing("region", 28, region=9)).ok and len(rig.asked) == 2


RELEASE = anc.Plan("", {}, "", "task_force", (7156, 7160), release=True)
TOUCHED = [
    (anc.Plan("CStratAirSetMissionCommand", {"wing_id": [28, 31], "mission": 4}, "", "wing",
              (28, 31), ("mission", 4)), ()),
    (anc.Plan("CStratAirEnableMissionCommand", {"wing_id": [28], "region": 9}, "", "wing", (28,),
              ("region", 9)), ()),
    (anc.Plan("CStratAirDayNightCommand", {"wing_id": 28, "period": 1}, "", "wing", (28,)), ()),
    (anc.Plan("CStratAirChangeAggressivnessCommand", {"wing_id": 28, "level": 1}, ""), ()),
    (anc.Plan("CNavalMissionSetTypeCommand", {"tf_id": [7156], "mission": 1}, "", "task_force",
              (7156,)), ()),
    (anc.Plan("CSetNavyEngagementCommand", {"tf_id": [7156], "rule": 1}, "", "task_force",
              (7156,)), ()),
    (anc.Plan("CNavyRepairModeCommand", {"tf_id": [7156], "mode": 1}, ""), ()),
    (anc.Plan("CDeployAirWingCommand", {"base_id": 9, "sub_unit": "fighter"}, "", "wing", (),
              ("deploy", ("fighter", 9, 100))), ()),
    # (#1588: a rebase touches the wing's transfer, which a region and a cancel read)
    (anc.Plan("CStratAirTransferCommand", {"wing_id": 28, "base_id": 9}, "", "wing", (28,),
              ("base", 9)), (("transfer", 28),)),
    (anc.Plan("CStratAirCancelTransferCommand", {"wing_id": 28}, "", "wing", (28,), ("held", 4)),
     (("wing", 28),)),
    (anc.Plan("CStratAirSplitCommand", {"wing_id": 28, "split_amount": 40}, "", "wing", (28,),
              ("split", (40, 4))), (("wing", 28),)),
    (anc.Plan("CDeleteAirWingCommand", {"wing_type": [anc.WING_TYPE], "wing_id": [28]}, ""),
     (("wing", 28),)),
    (anc.Plan("CNavalMissionMoveCommand", {"tf_id": [7156, 7160], "province": 3, "safe": 0}, "",
              "task_force", (7156, 7160), ("moving_to", 3)),
     (("task_force", 7156), ("task_force", 7160))),
    # (#1588: an area touches the fleet, and not the task force the order named)
    (anc.Plan("CNavalMissionSetRegionsCommand", {"tf_id": 7157, "region": [30]}, "", "task_force",
              (7156,), ("has_region", 30)), (("fleet", 7157),)),
    (anc.Plan("CNavalMissionAddRegionCommand", {"tf_id": 7157, "region": 30}, "", "task_force",
              (7156,), ("has_region", 30)), (("fleet", 7157),)),
    (anc.Plan("CNavalMissionRemoveRegionCommand", {"tf_id": 7157, "region": [30]}, ""),
     (("fleet", 7157),)),
    (anc.Plan("CSetFleetHomeBaseCommand", {"tf_id": 7157, "naval_base": 241, "move": 0}, ""),
     (("fleet", 7157),)),
    (anc.Plan("", {}, "", "wing", (28, 31), release=True), (("wing", 28), ("wing", 31))),
    (RELEASE, (("task_force", 7156), ("task_force", 7160))),
]


@pytest.mark.parametrize("plan, units", TOUCHED,
                         ids=[plan.command or f"release {plan.kind}" for plan, _u in TOUCHED])
def test_1582_what_a_post_touches_is_its_own_units_and_nothing_for_what_a_claim_carries(plan,
                                                                                       units):
    assert anc.touches(plan) == units


def test_1582_every_command_of_the_planner_is_either_carried_or_touches_a_unit():
    """A command added to the planner later has to say which it is: a command that is neither
    would leave the save in hand good for the unit it changed."""
    w = anc.world(save(tf_mission=1, regions="30"), "GER")
    orders = {
        ("wing_order", "mission"): {"wing": 28, "mission": "interception"},
        ("wing_order", "region"): {"wing": 28, "region": 12},
        ("wing_order", "rebase"): {"wing": 28, "base": 9},
        ("wing_order", "period"): {"wing": 28, "period": "night"},
        ("wing_order", "aggressiveness"): {"wing": 28, "level": next(iter(anc.AGGRESSION))},
        ("wing_order", "split"): {"wing": 28, "planes": 40},
        ("wing_order", "disband"): {"wing": 28},
        ("wing_order", "release"): {"wing": 28},
        ("fleet_order", "mission"): {"task_force": 7156, "mission": "patrol"},
        ("fleet_order", "add_region"): {"task_force": 7156, "region": 50},
        ("fleet_order", "remove_region"): {"task_force": 7156, "region": 30},
        ("fleet_order", "set_regions"): {"task_force": 7156, "region": 50},
        ("fleet_order", "engagement"): {"task_force": 7156, "rule": 1},
        ("fleet_order", "repair"): {"task_force": 7156, "mode": 2},
        ("fleet_order", "home_base"): {"task_force": 7156, "province": 241},
        ("fleet_order", "move"): {"task_force": 7156, "province": 3},
        ("fleet_order", "release"): {"task_force": 7156},
    }
    # a deploy and a cancelled rebase need more of a save than this one has: tested above
    left_out = {("wing_order", "deploy"), ("wing_order", "cancel_rebase")}
    assert set(orders) | left_out == set(anc.ACTION_COMMANDS)
    for (kind, action), args in orders.items():
        plan = (anc.plan_wing if kind == "wing_order" else anc.plan_fleet)(
            {"action": action, **args}, w)
        assert plan.command == anc.ACTION_COMMANDS[(kind, action)]
        assert anc.carried(plan) != bool(anc.touches(plan)), (kind, action)


def test_1582_the_units_an_order_names_are_read_without_refusing_anything():
    assert anc.named({"wings": [28, "31", " 7 "]}, "air") == [28, 31, 7]
    assert anc.named({"wing": 28}, "air") == [28] and anc.named({"wing": "abc"}, "air") == []
    assert anc.named({"task_forces": [7156, None, "x"]}, "navy") == [7156]
    assert anc.named({}, "navy") == [] and anc.named({"task_force": ""}, "navy") == []


# --- a post that may be in force without the answer saying so -------------------------------------

def test_1582_an_order_sent_and_not_answered_keeps_the_save_from_the_next_order_on_its_unit(
        tmp_path, monkeypatch):
    """The command may be in force all the same, and nothing is claimed for it."""
    rig = many(tmp_path, monkeypatch)
    r = routed(rig)
    theirs(rig)
    rig.sleep(5.0)
    send = r._send                                                    # noqa: SLF001

    def silent(channel, plan):          # the game takes the rebase; its answer never comes
        ack = send(channel, plan)
        return None if plan.command == "CStratAirTransferCommand" else ack

    r._send = silent                                                  # noqa: SLF001
    got = r(wing("rebase", 28, base=9))
    assert got.pending and not got.ok and rig.wings[28]["base"] == 9 and len(rig.asked) == 1
    # another wing: by the save in hand
    assert r(wing("mission", 31, mission="interception")).ok and len(rig.asked) == 1
    # the wing of the order that was not answered: by a save asked for after it
    got = r(wing("period", 28, period="night"))
    assert got.ok and len(rig.asked) == 2 and "placed by" not in got.text
    assert rig.asked[-1] > rig.commands[0][0]


def test_1582_an_order_of_which_only_the_first_half_was_posted_marks_its_units(tmp_path,
                                                                               monkeypatch):
    """#1576 posts an order of more units than one command carries in two halves, and the first
    that fails answers for all. The half before it is in force, and (#1585) the answer claims
    it and names the half that was refused."""
    ids = list(range(7201, 7209))
    fleets = {7157: {"regions": [], "tfs": ids}, 7300: {"regions": [], "tfs": [7301]}}
    rig = many(tmp_path, monkeypatch, fleets=fleets)
    r = routed(rig)
    theirs(rig)
    rig.sleep(5.0)
    rig.refuse = lambda plan: plan.values.get("tf_id") == ids[4:]
    got = r({"name": "fleet_order",
             "arguments": {"action": "move", "task_forces": ids, "province": 3}})
    assert got.ok and f"not posted for task force(s) {ids[4:]}" in got.text, got.text
    assert len(rig.asked) == 1, "a move names nothing read from the save: not placed again"
    assert [values["tf_id"] for _command, values in rig.refused] == [ids[4:]]
    assert {("task_force", i) for i in ids} <= set(r._marked())       # noqa: SLF001
    # a task force of another fleet: by the save in hand
    assert r(fleet("mission", 7301, mission="patrol")).ok and len(rig.asked) == 1
    # one of the half that is on its way: by a save asked for after the move
    got = r(fleet("mission", ids[0], mission="patrol"))
    assert got.ok and len(rig.asked) == 2 and "placed by" not in got.text
