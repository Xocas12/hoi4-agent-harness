"""#1557: with nobody playing, a save that nothing waits for urgently keeps its distance, and a
wing or fleet order does not wait for a save that is due later.

In the war run's repeat (four LLM countries, nobody playing, 30 minutes) the harness asked the
game for 68 saves, each a stop of about 8 s: 30 to read a wing or fleet order back, 6 to read the
units before one, 12 for the standing orders' check. One order took 60 to 100 s from its first
save to the end of its read-back, all of it in the responder's tick.

What these tests hold the change to, clause by clause of the issue:

(a) a request that can wait asks no sooner than ``HOI4_SAVE_EVERY_S`` after the last save, whoever
    asked for that one and also when the game wrote it by itself, and two processes that wait at
    the same time are served by one save;
(b) an order is never held back for that: it is placed by the newest save when that one was
    asked for after the route's last order that changes what a later order reads and no longer
    ago than one gap and 30 s, the answer names the save's date, and in any other case a save is
    asked for at once; an order refused as such a save placed it (by what the save shows, or by
    the game's own check) is placed once more, by a save asked for at once, and the answer says
    so (#1582: after the game's own check only when the command carries a value read from the
    save, and the mark is each unit's own: tests/test_1582_order_saves.py);
(c) the claim and the AI filter's list do not wait for a save, and the save after a deploy is
    asked for at once as before;
(d) any other order is read back by the standing pass from the next save asked for after its
    post; the LLM is told when that save does not show it, and no standing order is judged, or
    posted again, by a save asked for before its last post;
(e) a pass that waits for its save holds no lock and keeps neither the tick nor a chat turn
    (the real responder, with a save that does not come);
(f) no save is asked for by a request that can wait while a hold has the game paused;
(g) every save asked for, and every request served by another's, is in the log with its purpose.

The game is the made-up one of tests/test_1455_save_sharing.py: a save is the picture of the
moment it was asked for, written ``write_s`` seconds later, on clocks the test moves.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import deskcmd, heavy, responder
from hoi4_harness import save_guard as G
from test_1084_airnavy_route import save
from test_1455_save_sharing import (
    MISSION,
    NIGHT,
    REGION,
    STAY,
    Game,
    Rig,
    _made_up,
    acting,
    ask,
    asked_of,
    route,
)
from test_1503_deployed_wing_held import SHOWN, TAC, _Index
from test_1503_deployed_wing_held import save as usa_save
from test_baked_chat import World

REBASE = {"name": "wing_order", "arguments": {"action": "rebase", "wing": 28, "base": 9}}
AREA = {"name": "fleet_order", "arguments": {"action": "set_regions", "task_force": 7156,
                                             "region": 30}}
MORE = {"name": "fleet_order", "arguments": {"action": "add_region", "task_force": 7156,
                                             "region": 44}}
WAITS = "waiting for the next save is not a failure"


class Stamped(Game):
    """The made-up game with the autosave's stamp on the test's own wall clock. (In the game of
    tests/test_1455_save_sharing.py the stamps are years ahead of that clock, which the gap
    takes for stamps that say nothing.)"""

    def _write(self, text: str) -> None:
        self.writes += 1
        self.auto.write_text(text, encoding="utf-8")
        ns = int(self.t * 1e9)
        os.utime(self.auto, ns=(ns, ns))

    def written(self) -> float:
        return os.stat(self.auto).st_mtime


class Dated(Rig):
    """Germany's wing 28, in a game whose date the test moves."""

    date = "1941.6.1.12"

    def picture(self) -> str:
        return save(date=self.date, mission=self.mission, region=self.region, period=self.period)


class Moved(Rig):
    """Germany's wing 28, at the air base the test puts it on."""

    base = 4

    def picture(self) -> str:
        return super().picture().replace("\t\t\tair_base={ id=4 type=65 }",
                                         f"\t\t\tair_base={{ id={self.base} type=65 }}")


class Picky(Rig):
    """A game whose own check refuses the next ``refusals`` orders."""

    refusals = 0
    _refused = False
    tf_mission = 8

    def picture(self) -> str:
        return super().picture().replace("\t\t\t\t\t\tmission=8\n",
                                         f"\t\t\t\t\t\tmission={self.tf_mission}\n")

    def post_wait(self, recipe, seconds):
        self._refused = recipe.name != "CAutosave" and self.refusals > 0
        if not self._refused:
            return super().post_wait(recipe, seconds)
        self.refusals -= 1
        self.t += 0.01
        G.posted()
        return SimpleNamespace(posted=False, refused=None, reason="#~ the wing is in combat")

    def apply(self, command: str, values: dict) -> None:
        if not self._refused:
            super().apply(command, values)


class Depot(Game):
    """The USA's air base 283 and its bombers in stock (tests/test_1503_deployed_wing_held.py),
    and the command channel into that game: a deploy shows as wing 1290 in the next save."""

    deployed = False

    def picture(self) -> str:
        if self.deployed:
            return usa_save("1945.6.21.15", SHOWN, 1287)
        return usa_save("1945.6.21.12")

    def class_tests_on(self):
        return True

    def post_wait(self, recipe, seconds):
        if recipe.name == "CAutosave":
            self.post()
        else:
            self.t += 0.01
            G.posted()
            self.deployed = self.deployed or recipe.name == "CDeployAirWingCommand"
        return SimpleNamespace(posted=True, refused=None)


@pytest.fixture
def game(tmp_path, monkeypatch):
    return _made_up(monkeypatch, Stamped(tmp_path))


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return _made_up(monkeypatch, Rig(tmp_path))


@pytest.fixture
def bombers():
    ix = _Index()
    anc._AIR_UNITS[id(ix)] = {                                       # noqa: SLF001
        "tac_bomber": anc.AirUnit("tac_bomber", "tac_bomber", {"tac_bomber_equipment": 1}, 100)}
    yield ix
    anc._AIR_UNITS.pop(id(ix), None)                                 # noqa: SLF001


# --- (a) the gap ---------------------------------------------------------------------------------

def test_1557_a_request_that_can_wait_asks_one_gap_after_the_last_save_of_any_process(game):
    with acting(G._Process()):
        ask(game)                               # another country's, for a decision: at once
    written = game.written()
    game.sleep(10.0)
    saved = ask(game, spaced=True, wait_s=90.0)
    assert saved.path == game.auto and len(game.asked) == 2
    # 60 s until #1572, which keeps one save coming at this distance for every country's sections
    assert G.EVERY_S == 41.0 and G.EVERY_S <= game.asked[1] - written < G.EVERY_S + 1.0


def test_1557_the_gap_is_read_at_each_request_and_20_s_is_the_control(game, monkeypatch):
    ask(game)
    written = game.written()
    monkeypatch.setenv("HOI4_SAVE_EVERY_S", "20")
    assert G.every() == 20.0
    ask(game, spaced=True)
    assert 20.0 <= game.asked[1] - written < 21.0
    written = game.written()
    monkeypatch.setenv("HOI4_SAVE_EVERY_S", "45")
    ask(game, spaced=True)
    assert 45.0 <= game.asked[2] - written < 46.0


def test_1557_a_save_the_game_wrote_by_itself_restarts_the_gap(game):
    ask(game)
    game.sleep(40.0)
    game._write(game.picture())                 # the game's own autosave: nobody asked for it
    own = game.written()
    assert own == pytest.approx(game.t)
    saved = ask(game, spaced=True, wait_s=90.0)
    assert saved.path == game.auto and len(game.asked) == 2
    assert G.EVERY_S <= game.asked[1] - own < G.EVERY_S + 1.0


def test_1557_a_wall_clock_set_back_does_not_hold_a_save_off(game):
    ask(game)
    game.t -= 3600.0                            # an hour back: the last save is from "the future"
    game.free = 0.0                             # (the made-up game's own writing goes back with it)
    start = game.t
    saved = ask(game, spaced=True, wait_s=30.0)
    assert saved.path == game.auto and len(game.asked) == 2 and game.asked[1] - start < 1.0


def test_1557_two_processes_that_wait_at_the_same_time_are_served_by_one_save(game):
    ask(game)
    first, second, got = G._Process(), G._Process(), {}

    def theirs():                               # it begins to wait while the first one waits
        with acting(second):
            got["second"] = ask(game, spaced=True, wait_s=90.0)

    game.todo.append((game.t + 5.0, theirs))
    with acting(first):
        got["first"] = ask(game, spaced=True, wait_s=90.0)
    assert len(game.asked) == 2, "each of the two that waited asked for a save of its own"
    assert got["first"].path == got["second"].path == game.auto
    assert asked_of(got["first"]) == pytest.approx(game.asked[1])
    # one of them asked for it, the other was served by that one
    assert [isinstance(got[k].ack, G.Shared) for k in ("first", "second")] == [True, False]


def test_1557_a_request_that_waits_for_the_gap_holds_no_lock_and_keeps_no_other_from_asking(game):
    ask(game)
    seen = {}

    def meanwhile():
        seen["lock"] = (game.folder / G.LOCK_NAME).exists()
        with acting(G._Process()):
            seen["urgent"] = ask(game, why="SOV's read of a save for a decision")

    start = game.t
    game.todo.append((start + 5.0, meanwhile))
    saved = ask(game, spaced=True, wait_s=90.0)
    assert seen["lock"] is False
    assert seen["urgent"].path == game.auto and not isinstance(seen["urgent"].ack, G.Shared)
    # the urgent one did not wait for the gap, and the waiting one was served by it
    assert start + 5.0 < game.asked[1] < start + 6.0 and len(game.asked) == 2
    assert isinstance(saved.ack, G.Shared) and asked_of(saved) == pytest.approx(game.asked[1])
    assert not (game.folder / G.LOCK_NAME).exists()


# --- (f) a hold ----------------------------------------------------------------------------------

def _hold(folder, name: str, phase: str) -> None:
    (folder / f"{name}.hold").write_text(json.dumps(
        {"pid": os.getpid(), "t": time.time(), "phase": phase, "max_s": 600.0}), encoding="utf-8")


def test_1557_no_save_is_asked_for_while_another_country_has_the_game_paused_to_decide(
        game, tmp_path, monkeypatch):
    holds = tmp_path / "clock"
    holds.mkdir()
    monkeypatch.setitem(G._CONFIG, "holds", holds)
    _hold(holds, "sov-plan", "think")
    start = game.t
    waiting = ask(game, spaced=True, wait_s=10.0, why="GER's standing orders' check")
    assert waiting.waiting and waiting.ack is None and waiting.path is None and game.asked == []
    assert waiting.why == "no save was asked for yet: a hold has the game paused for a decision"
    assert 10.0 <= game.t - start < 11.0
    # a request that cannot wait is asked for at once all the same: the game waits for it
    assert ask(game, why="SOV's read before a wing order").path == game.auto and len(game.asked) == 1
    game.sleep(G.EVERY_S + 1.0)
    _hold(holds, "sov-plan", "apply")           # its orders go out: the game runs again
    assert ask(game, spaced=True, wait_s=10.0).path == game.auto and len(game.asked) == 2


def test_1557_a_request_that_waited_for_a_hold_asks_as_soon_as_the_hold_ends(game, tmp_path,
                                                                            monkeypatch):
    holds = tmp_path / "clock"
    holds.mkdir()
    monkeypatch.setitem(G._CONFIG, "holds", holds)
    _hold(holds, "eng-plan", "think")
    start = game.t
    game.todo.append((start + 7.0, (holds / "eng-plan.hold").unlink))
    saved = ask(game, spaced=True, wait_s=60.0)
    assert saved.path == game.auto and 7.0 <= game.asked[0] - start < 8.0


# --- (g) the log ---------------------------------------------------------------------------------

def test_1557_every_save_asked_for_and_every_one_shared_is_in_the_log_with_its_purpose(game,
                                                                                       monkeypatch):
    lines: list[str] = []
    monkeypatch.setitem(G._CONFIG, "log", lines.append)
    moment = G.now()
    ask(game, why="GER's read before a wing order")
    with acting(G._Process()):
        ask(game, need=G.Need(0, float("-inf"), float("-inf")), why="SOV's standing orders' check",
            spaced=True)
    ask(game, need=moment, wait=False, why="GER's quick look")
    ask(game, spaced=True, wait_s=90.0, why="GER's read-back of 2 wing or fleet orders")
    assert lines[0] == "save asked for: GER's read before a wing order (at once; the first in this folder)"
    assert re.fullmatch(r"save shared: SOV's standing orders' check takes the one asked for \d+ s ago "
                        r"for GER's read before a wing order", lines[1])
    assert lines[2] == ("save shared: GER's quick look takes the one on its way, asked for GER's "
                        "read before a wing order")
    assert re.fullmatch(r"save asked for: GER's read-back of 2 wing or fleet orders \(it could wait, "
                        r"and did for (3\d|4[01]) s; the last one was written 41 s ago\)", lines[3])
    assert len(lines) == 4 and len(game.asked) == 2


def test_1557_a_line_for_the_log_that_fails_never_loses_the_save(game, monkeypatch):
    def broken(line):
        raise OSError("the log's disk is full")

    monkeypatch.setitem(G._CONFIG, "log", broken)
    assert ask(game, why="GER's read before a wing order").path == game.auto


def test_1557_the_route_says_what_each_of_its_saves_is_for(rig, monkeypatch):
    lines: list[str] = []
    monkeypatch.setitem(G._CONFIG, "log", lines.append)
    r = route(rig)
    assert r(MISSION).ok and r(REGION).ok and len(r.keep()) == 2
    assert [re.sub(r"\d+ s ago", "N s ago", line.split(" (")[0]) for line in lines] == [
        "save asked for: GER's read before a wing order",
        "save shared: GER's read before a wing order takes the one asked for N s ago for GER's read "
        "before a wing order",
        "save asked for: GER's read-back of 2 wing or fleet orders"]


# --- (b) an order is never held back -------------------------------------------------------------

def test_1557_an_order_is_placed_by_the_newest_save_and_the_answer_names_its_date(rig):
    r = route(rig)
    with acting(G._Process()):
        ask(rig, why="SOV's read of a save for a decision")      # another country's, a while ago
    rig.sleep(G.EVERY_S + G.FRESH_S - 10.0)                      # within one gap and FRESH_S
    start = rig.t
    got = r(MISSION)
    assert got.ok and len(rig.asked) == 1 and rig.t - start < 2.0
    assert re.search(r"placed by the save of 1941\.6\.1\.12 \(asked for 6\d s ago\)", got.text)
    assert rig.mission == 4 and WAITS in got.text


def test_1557_a_save_older_than_one_gap_and_30_s_does_not_place_an_order(rig):
    r = route(rig)
    with acting(G._Process()):
        ask(rig)
    rig.sleep(G.every() + G.FRESH_S + 1.0)
    got = r(MISSION)
    assert got.ok and len(rig.asked) == 2 and "placed by" not in got.text
    assert rig.reads[-1] == pytest.approx(rig.asked[-1])


def test_1557_an_order_that_needs_a_save_of_its_own_asks_at_once_whatever_the_gap(rig):
    r = route(rig)
    assert r(MISSION).ok                        # the first save
    assert r(REBASE).ok and len(rig.asked) == 1     # placed by it; where the wing is now, a later one says
    moved, start = rig.t, rig.t
    # #1588: a region reads whether the wing is still on its way, which only a save asked for
    # after the rebase says (a period is placed by the save in hand, with the rebase over it)
    got = r(REGION)
    assert got.ok and len(rig.asked) == 2 and "placed by" not in got.text
    assert rig.asked[1] - rig.asked[0] < 10.0 < G.every()       # seconds after the last save
    assert rig.t - start < 2 * rig.write_s                      # the wait is that save's writing
    assert rig.reads[-1] > moved


def test_1557_after_a_release_the_next_order_is_placed_by_a_later_save(rig):
    r = route(rig)
    assert r(MISSION).ok and len(rig.asked) == 1
    released = r({"name": "wing_order", "arguments": {"action": "release", "wing": 28}})
    # the wing is the game's AI's again: its claim ends, and nothing is read back for it
    assert released.ok and r.book.claims == {} and not r._backs() and not r.wants_pass()
    assert r(REGION).ok and len(rig.asked) == 2, "the order was placed by the save from before the release"


def test_1557_the_orders_of_one_answer_are_posted_by_one_save_and_claimed_at_once(rig):
    r, start = route(rig, filtered=("air",), hold_deploys=False), rig.t
    said = [r(order) for order in (MISSION, REGION, NIGHT)]
    posts = [at for at, _command in rig.commands]
    assert all(got.ok and WAITS in got.text for got in said) and len(rig.asked) == 1
    assert posts[-1] - posts[0] < 2.0 and rig.t - start < 2 * rig.write_s
    # (c) claimed and on the AI filter's list from the post: no save was read for that
    assert sorted(key[2] for key in r.book.claims) == ["mission", "period", "region"]
    assert r.held_units() == [("wing", 28)] and r.filter_handles() == [anc.WING_TYPE | 28 << 32]
    assert r.wants_pass()
    # (d) one save reads all three back, a gap after the last one
    lines = r.keep()
    assert len(rig.asked) == 2 and rig.asked[1] - rig.asked[0] >= G.every()
    assert len(lines) == 3 and all("the save of 1941.6.1.12 shows it" in line for line in lines)
    assert r.take_news() == [] and len(rig.commands) == len(posts)
    assert (rig.mission, rig.region) == (4, 9) and rig.period != 2


def test_1557_an_order_an_older_save_does_not_allow_is_placed_once_more_by_a_save_of_now(
        tmp_path, monkeypatch):
    rig = _made_up(monkeypatch, Moved(tmp_path))
    r = route(rig)
    rig.base = 9
    with acting(G._Process()):
        ask(rig)                                # another country's save: the wing is at base 9
    rig.sleep(40.0)
    rig.base = 4                                # it has been moved back since
    got = r(REBASE)                             # to base 9, where the older save still has it
    assert got.ok and len(rig.asked) == 2 and len(rig.commands) == 1
    assert re.search(r"placed by a save asked for just now \(before that, the save of 1941\.6\.1\.12 "
                     r"\(asked for 4\d s ago\) did not allow it: .*already at air base 9", got.text)


def test_1557_an_order_a_save_of_now_does_not_allow_either_is_refused_and_says_both(rig):
    r = route(rig)
    with acting(G._Process()):
        ask(rig)
    got = r(STAY)                               # to base 4, where it is
    assert not got.ok and len(rig.asked) == 2 and rig.commands == []
    assert got.text.startswith("wing_order refused: ") and got.text.count("already at air base 4") == 2
    assert " (by a save asked for just now; before that, the save of 1941.6.1.12 (asked for " in got.text
    # placed by a save it asked for itself, an order is refused as before: one save, one reason
    rig.sleep(G.every() + G.FRESH_S + 1.0)
    got = r(STAY)
    assert not got.ok and len(rig.asked) == 3 and "before that" not in got.text
    assert got.text.count("already at air base 4") == 1


def test_1557_an_order_the_game_refuses_as_an_older_save_placed_it_is_placed_once_more(
        tmp_path, monkeypatch):
    """#1582: the order is a fleet's area, whose command names the fleet the save has the task
    force in. A command that carries nothing read from the save is the same by any save and is
    not posted a second time (tests/test_1582_order_saves.py)."""
    rig = _made_up(monkeypatch, Picky(tmp_path))
    rig.tf_mission = 1                  # on patrol: an area for a fleet in reserve is refused (#1585)
    r = route(rig)
    with acting(G._Process()):
        ask(rig)
    rig.sleep(30.0)
    rig.refusals = 1
    got = r(AREA)
    assert got.ok and len(rig.asked) == 2 and rig.refusals == 0
    assert [command for _at, command in rig.commands] == ["CNavalMissionSetRegionsCommand"]
    assert re.search(r"placed by a save asked for just now \(before that, placed by the save of "
                     r"1941\.6\.1\.12 \(asked for 3\d s ago\), the game's own check refused it "
                     r"\(the game says: the wing is in combat\)\)", got.text)
    assert r.book.claims["task_force", 7156, "has_region"].check == ("has_region", 30)
    # refused both times: said as refused, and nothing is claimed
    with acting(G._Process()):
        ask(rig)
    rig.refusals = 2
    got = r(MORE)
    assert not got.ok and got.guard and len(rig.asked) == 4 and len(rig.commands) == 1
    assert "refused by the game's own check (the game says: the wing is in combat)" in got.text
    assert "; a save asked for just now did not change that (before that, placed by the save of" in got.text
    assert r.book.claims["task_force", 7156, "has_region"].check == ("has_region", 30)
    # placed by a save it asked for itself, it is refused as before: not tried twice
    rig.sleep(G.every() + G.FRESH_S + 1.0)
    rig.refusals = 1
    got = r(MORE)
    assert not got.ok and len(rig.asked) == 5 and "before that" not in got.text and rig.refusals == 0


def test_1557_the_llm_s_orders_are_put_over_the_save_an_order_is_placed_by():
    text = save(mission=1, region=7, period=2)
    w = anc.world(text, "GER")
    book = anc.Standing()
    assert anc.as_ordered(w, book) is w
    plans = [anc.plan_wing(order["arguments"], w, None, text, "GER") for order in (MISSION, REGION, NIGHT)]
    for plan in plans:
        book.claim(plan, w.hour, w)
    x = anc.as_ordered(w, book).wings[28]
    assert (x.mission, x.region, x.period) == (4, 9, plans[2].check[1])
    assert (w.wings[28].mission, w.wings[28].region, w.wings[28].period) == (1, 7, 2)   # never changed
    assert all(anc.carried(plan) for plan in plans)
    assert not anc.carried(anc.plan_wing(REBASE["arguments"], w, None, text, "GER"))


# --- (c) a deploy --------------------------------------------------------------------------------

def test_1557_the_save_after_a_deploy_is_asked_for_at_once_and_the_new_wing_is_held(
        tmp_path, monkeypatch, bombers):
    depot = _made_up(monkeypatch, Depot(tmp_path))
    r = deskcmd.AirNavyRoute("USA", lambda order, rule=None: SimpleNamespace(ok=True), lambda: depot,
                             depot.auto, lambda: {"USA": 52}, bombers, unproven=("air", "navy"),
                             filtered=("air", "navy"), hold_deploys=False, clock=depot.mono,
                             sleep=depot.sleep)
    with acting(G._Process()):
        ask(depot)                              # another country's save, seconds ago
    start = depot.t
    got = r(TAC)
    # the save before a deploy is its own too, whatever the newest one's age: the wing it
    # makes is told from the others by what that save shows
    assert got.ok and "placed by" not in got.text
    assert "the next save shows it as wing 1290, held from the game's AI" in got.text
    assert len(depot.asked) == 3 and depot.asked[2] - depot.asked[0] < 20.0 < G.every()
    assert depot.t - start < 3 * depot.write_s
    assert r.held_units() == [("wing", 1290)]


def test_1557_a_split_is_placed_by_a_save_of_its_own_whatever_the_newest_ones_age(rig):
    r = route(rig)
    with acting(G._Process()):
        ask(rig)                                # another country's save, seconds ago
    assert r(MISSION).ok and len(rig.asked) == 1    # a plain order is placed by that save
    got = r({"name": "wing_order", "arguments": {"action": "split", "wing": 28, "planes": 10}})
    assert got.ok and "placed by" not in got.text
    # one save before the split and one after it, each asked for at once
    assert len(rig.asked) == 3 and rig.asked[2] - rig.asked[0] < 20.0 < G.every()
    assert [c for _t, c in rig.commands][-1] == "CStratAirSplitCommand"


# --- (d) the read-back ---------------------------------------------------------------------------

def test_1557_the_llm_is_told_when_the_next_save_does_not_show_the_order(rig):
    r = route(rig)
    rig.apply = lambda command, values: rig.commands.append((rig.t, command))    # the game drops it
    got = r(NIGHT)
    assert got.ok and WAITS in got.text and r.take_news() == []
    lines = r.keep()
    assert len(lines) == 1 and lines[0].startswith("wing_order ")
    assert "the save of 1941.6.1.12 does not show it yet for 1 of 1" in lines[0]
    assert r.take_news() == [lines[0][0].upper() + lines[0][1:]]
    # told once, and not posted again by the pass that read it back: the order may still take
    assert len(rig.commands) == 1 and r.keep() == [] and r.take_news() == []


def test_1557_an_order_read_back_once_is_not_read_back_again(rig):
    r = route(rig, keep_every_s=0)
    assert r(MISSION).ok
    assert len(r.keep()) == 1 and len(rig.asked) == 2
    assert not r._backs()
    # the next pass is the review alone: a save newer than the one it looked at, a gap later
    assert r.keep() == [] and len(rig.asked) == 3 and rig.asked[2] - rig.asked[1] >= G.every()


def test_1557_a_pass_whose_save_is_not_due_within_its_wait_says_so_and_loses_nothing(rig):
    r = route(rig, save_wait_s=10.0)
    assert r(MISSION).ok
    start = rig.t
    lines = r.keep()
    assert len(lines) == 1 and lines[0].startswith("standing orders wait for the next save (no save was")
    assert len(rig.asked) == 1 and len(r._backs()) == 1 and 10.0 <= rig.t - start < 11.0
    # the route takes orders meanwhile as before: nothing was put off
    assert r(REGION).ok and len(rig.asked) == 1
    rig.sleep(G.every())
    assert len(r.keep()) == 2 and len(rig.asked) == 2 and not r._backs()


def test_1557_an_order_that_leaves_no_standing_order_brings_the_pass_on_for_its_read_back(
        rig, monkeypatch):
    # a rebase is a transfer under way, not a standing order: nothing is claimed, and the
    # responder starts the pass for the read-back alone
    r = route(rig)
    assert r(REBASE).ok and not r.book.claims and len(r._backs()) == 1
    monkeypatch.setitem(anc.BOOKS, "GER", r)
    said: list[str] = []
    me = SimpleNamespace(tag="GER", _log=said.append, plan_news=[], _standing_note=said.append)
    thread = responder.Responder.standing_tick(me)
    assert thread is not None and thread.name == "standing-GER"
    thread.join(30)
    assert not thread.is_alive() and not r._backs() and len(rig.asked) == 2
    # the made-up game moves no wing: the LLM is told what the save asked for after it shows
    assert len(me.plan_news) == 1 and me.plan_news[0].startswith("standing orders: Wing_order wing 28 ")
    assert me.plan_news[0].endswith(" shows no transfer to air base 9 under way")
    assert said[-1] == me.plan_news[0][len("standing orders: "):]
    assert responder.Responder.standing_tick(me) is None        # nothing left to come for


def test_1557_a_review_does_not_judge_a_claim_its_save_cannot_show_yet():
    text = save(mission=1)
    w = anc.world(text, "GER")
    plan = anc.plan_wing(MISSION["arguments"], w, None, text, "GER")
    book = anc.Standing()
    book.claim(plan, w.hour - 200, w, mark="after the post")
    claim = book.claims[("wing", 28, "mission")]
    assert claim.after == "after the post" and book.posted_after(plan) == ["after the post"]
    assert book.review(w, served=lambda c: False) == []
    assert claim.undone == 0 and claim.held is None
    claim.held = True                   # #1568: an undo is of an order once seen in force
    assert book.review(w, served=lambda c: True) == [claim] and claim.undone == 1
    book.posted("wing", [28], "mission", "posted again")
    assert claim.after == "posted again"


def test_1557_a_standing_order_is_not_posted_again_by_a_save_asked_for_before_its_last_post(
        tmp_path, monkeypatch):
    rig = _made_up(monkeypatch, Dated(tmp_path))
    r = route(rig, keep_every_s=0)
    assert r(MISSION).ok and len(r.keep()) == 1                  # posted, read back, in force
    claim = r.book.claims[("wing", 28, "mission")]
    assert claim.held is True
    rig.mission = 1                                              # the game's AI changes it back
    claim.posted_hour -= 200                                     # more than an AI cycle ago
    other, send = G._Process(), r._send

    def sent(channel, plan):
        # another country's save, a month on, asked for just before the pass posts the order again
        rig.date = "1941.7.1.12"
        with acting(other):
            ask(rig, wait=False)
        return send(channel, plan)

    r._send = sent
    lines = r.keep()
    assert len(lines) == 1 and "It was posted again (undo 1 of 3)" in lines[0] and rig.mission == 4
    r._send = send
    posts, saves = len(rig.commands), len(rig.asked)
    # that save is the newest now and the last review has not looked at it. It shows the mission
    # as the AI left it, a month after the order: it was asked for before the order was posted
    # again, so it says nothing of it
    assert r.keep() == [] and len(rig.asked) == saves
    assert len(rig.commands) == posts and claim.undone == 1 and len(r.take_news()) == 1
    # the next save, asked for after it, shows the order in force
    assert r.keep() == [] and len(rig.asked) == saves + 1 and claim.held is True
    assert len(rig.commands) == posts and r.take_news() == []


def test_1557_a_repeat_is_answered_in_force_only_by_a_save_asked_for_after_the_order(rig):
    r = route(rig)
    assert r(MISSION).ok and len(rig.commands) == 1
    again = r(MISSION)                          # the save from before the order cannot say
    assert again.ok and WAITS in again.text and len(rig.commands) == 2 and len(rig.asked) == 1
    assert len(r.keep()) == 2 and len(rig.asked) == 2
    third = r(MISSION)
    assert third.ok and len(rig.commands) == 2 and len(rig.asked) == 2
    assert re.search(r"already in force \(it is your standing order and the save of 1941\.6\.1\.12 "
                     r"\(asked for \d+ s ago\) shows it\), so nothing was sent", third.text)


# --- (e) the tick and the chat -------------------------------------------------------------------

def test_1557_a_pass_that_waits_for_its_save_keeps_neither_the_tick_nor_a_chat_turn(tmp_path,
                                                                                   monkeypatch):
    rig = _made_up(monkeypatch, Rig(tmp_path))
    r = route(rig)
    assert r(NIGHT).ok and len(rig.asked) == 1  # posted: its read-back waits for the next save
    gate, parked = threading.Event(), threading.Event()

    def wait(seconds):                          # the pass's own wait: real, until the test lets go
        parked.set()
        gate.wait(60.0)
        rig.sleep(seconds)

    r._sleep = wait
    monkeypatch.setitem(anc.BOOKS, "GER", r)
    w = World(tmp_path, monkeypatch, person="SOV", llm=("GER",))
    said: list[str] = []

    def chat(text, session, **_):
        return {"messages": [{"to": "SOV", "text": "We hold the line in Poland."}],
                "wants_plan_change": False}

    ger = w.responder("GER", chat, log=said.append)
    thread = None
    try:
        began = time.monotonic()
        ger.tick()
        assert time.monotonic() - began < 15.0, "the tick waited for the standing pass's save"
        thread = ger._standing_thread
        assert thread is not None and parked.wait(15.0) and thread.is_alive()
        assert thread.name == "standing-GER" and thread is not threading.current_thread()
        # it waits for the gap: no lock, no heavy turn, nothing asked for
        assert not (rig.folder / G.LOCK_NAME).exists() and heavy.TURNS.holder() == ""
        assert len(rig.asked) == 1
        w.log.post("SOV", "GER", "Where do you stand on Poland?")
        began = time.monotonic()
        result = ger.tick()["chat"]
        assert [s.message.to for s in result.sent] == ["SOV"]
        assert time.monotonic() - began < 15.0 and thread.is_alive() and len(rig.asked) == 1
    finally:
        gate.set()
        if thread is not None:
            thread.join(60)
    assert not thread.is_alive() and len(rig.asked) == 2 and not r._backs()
    assert any("standing orders: wing_order" in line and "shows it" in line for line in said)
