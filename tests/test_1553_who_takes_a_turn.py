"""#1553: which work in a responder takes a heavy turn, and what never waits for one.

Through the real code of each job, with the process's turns replaced by ones that write down
who asked (``turns``):

* the watch's save pass, with the tree's build inside it, and its usual screens; the tree's log
  pass; the catch-up read; the pages; the raid warning's read of a save; an order's read of a
  save and its parse; the production route's and the production ledger's reads: each asks;
* a long job hands its turn on between two of its parts (the watch's pass, the pages, the
  alert detectors), and the save worker's answer is waited for without the turn;
* a chat turn, a look, the stop file, an order's post, the leases, the daily raid read and a
  clock hold's begin and end ask for nothing, and are done while another job has the turn for
  as long as the test lasts (``held``).

The turn itself is in tests/test_1553_heavy_turns.py. The last tests here are the lines the
responder writes of it in its log.
"""

from __future__ import annotations

import re
import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import alerts, cli, deskcmd, heavy, prod_ledger, responder, save_worker
from hoi4_harness import world_file as WF
from hoi4_harness import world_public as WP
from hoi4_harness.responder_watch import QUIT_FILE
from hoi4_harness.world_public import WorldWatch
from test_481_clock_hold import FakeGame, hold
from test_502_event_diplomacy_commands import Game as EventGame
from test_502_event_diplomacy_commands import answer, events
from test_502_production_commands import THREE
from test_502_production_commands import Game as ProductionGame
from test_502_production_commands import order as production_order
from test_502_production_commands import route as production_route
from test_612_stale_save_pages import (  # noqa: F401 - own_globals is the autouse fixture
    advance,
    join,
    own_globals,
    wired,
)
from test_1084_airnavy_route import route as airnavy_route
from test_1084_airnavy_route import save as airnavy_save
from test_1218_chat_quality import _answer
from test_1458_lease_thread import LEASES, Keepers, Stuck
from test_1502_raid_sweep import LINE as SWEEP_LINE
from test_1502_raid_sweep import _Chan as SweepChannel
from test_1502_raid_sweep import _route as raid_route
from test_1502_raid_sweep import fresh  # noqa: F401 - the fixture
from test_1526_tick_off_the_pass import tick, world
from test_world_file import game as world_game
from test_world_file import new_save
from test_world_full import full_save

game = world_game  # the fixture, under its own name

SOON_S = 10.0
#: "It did not wait for a turn": an order's read would wait 2 s, any other job 20 s.
AT_ONCE_S = 1.5
LONG_BUILD = "a build that takes minutes"
#: The part of the save line and of the build line that a wait for the turn is counted under.
HEAVY_PART = "heavy turn"


def _until(ready, seconds: float = SOON_S) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if ready():
            return True
        time.sleep(0.005)
    return bool(ready())


class Spy(heavy.Turns):
    """The process's turns, which also write down every ask: (what, first, the thread)."""

    def __init__(self):
        super().__init__()
        self.asked: list[tuple[str, bool, str]] = []

    def take(self, what, *, first=False, wait_s=None):
        self.asked.append((what, first, threading.current_thread().name))
        return super().take(what, first=first, wait_s=wait_s)

    def whats(self) -> list[str]:
        return [what for what, _first, _thread in self.asked]


@pytest.fixture(autouse=True)
def no_slice(monkeypatch):
    """A pause hands the turn on at once here, so a test sees where a job pauses. One test below
    is the slice's through the real wiring; the rest of it is in test_1553_heavy_turns.py."""
    monkeypatch.setattr(heavy, "SLICE_S", 0.0)


@pytest.fixture
def turns(monkeypatch):
    spy = Spy()
    monkeypatch.setattr(heavy, "TURNS", spy)
    return spy


@pytest.fixture
def held(turns):
    """Another job has the process's heavy turn for as long as the test lasts. ``asked()``: who
    asked for a turn since."""
    has, let_go = threading.Event(), threading.Event()

    def keep() -> None:
        with heavy.turn(LONG_BUILD):
            has.set()
            let_go.wait(120)

    keeper = threading.Thread(target=keep, name="a-long-build", daemon=True)
    keeper.start()
    assert has.wait(SOON_S)
    start = len(turns.asked)
    yield SimpleNamespace(asked=lambda: turns.asked[start:])
    assert turns.holder() == LONG_BUILD                     # nobody took it away
    let_go.set()
    keeper.join(SOON_S)


class Waiter(threading.Thread):
    """A job that asks for the turn and gives it straight back; ``ran`` once it had it."""

    def __init__(self, what: str, done: list, *, first: bool = False, work_s: float = 0.0):
        super().__init__(name=f"waiter-{what}", daemon=True)
        self.what, self.done, self.first, self.ran = what, done, first, threading.Event()
        self.work_s = work_s

    def run(self) -> None:
        with heavy.turn(self.what, first=self.first) as turn:
            assert turn.held
            self.done.append(self.what)
            time.sleep(self.work_s)
        self.ran.set()


def _queued(turns: Spy, waiter: Waiter, count: int = 1) -> Waiter:
    waiter.start()
    assert _until(lambda: len(turns._line) >= count), [a.what for a in turns._line]
    return waiter


# --- the jobs that take a turn ---------------------------------------------------------------------


def test_1553_the_watchs_save_pass_takes_a_turn_and_the_tree_builds_inside_it(game, turns):
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    tree = WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                        game_dir=game["root"], layer=game["layer"])
    inside: list[str] = []

    def listener(path) -> None:
        inside.append(turns.holder())
        tree.on_new_save(path)

    watch.listeners.append(listener)
    assert watch.check(settle_seconds=0)
    assert inside == ["SWE's save pass"] and turns.holder() == ""
    assert turns.whats()[0] == "SWE's save pass" and "SWE's tree build" in turns.whats()
    # the build asked inside the pass's turn and had it already: one turn was taken for both
    assert turns.stats()["taken"] == 1
    assert (game["out"] / WF.INDEX).exists()


def test_1553_the_pass_hands_its_turn_on_between_two_of_its_parts(game, turns, monkeypatch):
    done: list[str] = []
    waiters: list[Waiter] = []
    real = WP.read

    def read(path):
        world = real(path)
        done.append("the pass's public parse")
        # an order's read asks while the pass is at work on its first part
        waiters.append(_queued(turns, Waiter("an order's read", done, first=True, work_s=0.2)))
        return world

    monkeypatch.setattr(WP, "read", read)
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    watch.listeners.append(lambda path: done.append("the pass's listeners"))
    assert watch.check(settle_seconds=0)
    # the read ran when that part was done: inside the pass, before its listeners
    assert done == ["the pass's public parse", "an order's read", "the pass's listeners"]
    assert watch.last_parts[HEAVY_PART] >= 0.15             # and the pass says what it waited
    assert turns.stats()["handed"] == 1 and turns.holder() == ""
    waiters[0].join(SOON_S)


def test_1553_inside_its_slice_the_pass_keeps_its_turn_and_an_orders_read_still_goes_first(
        game, turns, monkeypatch):
    monkeypatch.setattr(heavy, "SLICE_S", 60.0)
    done: list[str] = []
    waiters: list[Waiter] = []
    real = WP.read

    def read(path):
        world = real(path)
        done.append("the pass's public parse")
        waiters.append(_queued(turns, Waiter("the ledger's read", done)))
        waiters.append(_queued(turns, Waiter("an order's read", done, first=True), count=2))
        return world

    monkeypatch.setattr(WP, "read", read)
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    watch.listeners.append(lambda path: done.append("the pass's listeners"))
    assert watch.check(settle_seconds=0)
    for waiter in waiters:
        assert waiter.ran.wait(SOON_S)
    # The read for an order was let in at the pass's first pause. The pass came back at the end
    # of the line, behind the ledger's read that stood in it: inside its slice a job does not
    # give way to an ordinary job of its own accord, and it does not jump the line either.
    assert done == ["the pass's public parse", "an order's read", "the ledger's read",
                    "the pass's listeners"]
    assert turns.stats()["handed"] == 1


def test_1553_the_save_workers_answer_is_waited_for_without_the_turn(monkeypatch, turns, tmp_path):
    seen: list[str] = []

    class Child:
        def ask(self, kind, meta, blobs=()):
            seen.append(turns.holder())                     # while the child would be parsing
            return None

        ask_own = ask

    monkeypatch.setattr(save_worker, "_child_for", lambda path: Child())
    monkeypatch.setattr(save_worker, "_failed", lambda child, why=None: None)
    with heavy.turn("SWE's save pass"):
        assert save_worker.public(tmp_path / "autosave.hoi4") is None
        assert save_worker.own(tmp_path / "autosave.hoi4", "SWE") is None
        assert turns.holder() == "SWE's save pass"          # taken again for what comes after
    assert seen == ["", ""]


def test_1553_the_usual_screens_take_a_turn_handed_on_between_two_screens(game, turns, monkeypatch):
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0)
    done: list[str] = []
    waiters: list[Waiter] = []

    def query(view, ident):
        done.append(view)
        if view == "first":                                 # another job asks while it renders
            waiters.append(_queued(turns, Waiter("the log pass", done)))

    monkeypatch.setattr(watch, "query", query)
    assert watch.prewarm((("first", None), ("second", None))) == ["first", "second"]
    assert done == ["first", "the log pass", "second"]
    assert "SWE's usual screens" in turns.whats()
    waiters[0].join(SOON_S)


def test_1553_the_trees_log_pass_takes_a_turn(game, turns):
    sight, _observer, _own = wired(game)
    before = len(turns.asked)
    sight.on_log_lines(advance(game, "1936.03.07"))
    join(sight)
    asked = turns.whats()[before:]
    assert asked[0] == "SWE's tree log pass" and "SWE's tree build" in asked
    assert sight.tree_error is None and turns.holder() == ""


def test_1553_the_catch_up_read_takes_a_turn(game, turns):
    sight, _observer, own = wired(game)
    new_save(game, full_save(), day="1936.6.1.12")
    lines = advance(game, "1936.06.03")
    own.day = "1936-06-03"
    sight.on_log_lines(lines)                               # starts the read
    join(sight)
    assert ("SWE's catch-up read", False, "tree-catch-up") in turns.asked
    assert sight.catch_ups == 1 and turns.holder() == ""


def test_1553_the_pages_take_a_turn_and_hand_it_on_after_each_page(tmp_path, turns, monkeypatch):
    table: dict = {}
    monkeypatch.setattr(WF, "load_pages", lambda: {})
    monkeypatch.setattr(WF, "_PAGES", table)
    done: list[str] = []
    waiters: list[Waiter] = []

    def page(name: str, ask: bool = False):
        def render(ctx):
            done.append(name)
            if ask:                                         # an order's read asks while it renders
                waiters.append(_queued(turns, Waiter("an order's read", done, first=True)))
            return f"# {name}\n{name}\n"
        return render

    table["dlc/a.md"], table["dlc/b.md"], table["dlc/c.md"] = page("a", True), page("b"), page("c")
    tree = WF.WorldFile(tmp_path / "tree", "GER", "HAI", pages="after")
    try:
        tree.refresh()
        assert _until(lambda: len(done) == 4 and (tmp_path / "tree" / "dlc" / "c.md").exists())
        assert done == ["a", "an order's read", "b", "c"]
        assert ("GER's tree pages", False, "world-pages") in turns.asked
        assert "GER's tree build" in turns.whats()
    finally:
        tree.stop()
        for waiter in waiters:
            waiter.join(SOON_S)
        pages = tree._page_thread
        if pages is not None:
            pages.join(SOON_S)


def test_1553_a_build_hands_its_turn_on_after_each_detector_and_each_page(tmp_path, turns,
                                                                         monkeypatch):
    table: dict = {}
    monkeypatch.setattr(WF, "load_pages", lambda: {})
    monkeypatch.setattr(WF, "_PAGES", table)
    done: list[str] = []
    waiters: list[Waiter] = []

    def asking(name: str):
        def work(*_args):
            done.append(name)
            waiters.append(_queued(turns, Waiter(f"a read during {name}", done, first=True)))
            return [] if name.startswith("detector") else f"# {name}\n{name}\n"
        return work

    table["dlc/a.md"], table["dlc/b.md"] = asking("page a"), asking("page b")
    monkeypatch.setattr(alerts, "_detectors", [("one", asking("detector one")),
                                               ("two", asking("detector two"))])
    tree = WF.WorldFile(tmp_path / "tree", "GER", "HAI", pages="now")
    try:
        report = tree.refresh()
        assert done == ["page a", "a read during page a", "page b", "a read during page b",
                        "detector one", "a read during detector one",
                        "detector two", "a read during detector two"]
        # what the build waited for its turn is a part of its own, not its render's
        assert set(report.seconds) >= {"render", "write"}
        assert turns.stats()["handed"] == 4
    finally:
        tree.stop()
        for waiter in waiters:
            waiter.join(SOON_S)


def test_1553_the_alerts_run_as_before_without_a_between():
    calls: list[str] = []
    found = alerts.run(None, SimpleNamespace(date="1936-01-01"), between=lambda: calls.append("x"))
    assert alerts.run(None, SimpleNamespace(date="1936-01-01")) == found
    assert len(calls) == len(alerts.detectors())


def test_1553_the_raid_warnings_read_of_a_save_takes_a_turn(tmp_path, turns, fresh):  # noqa: F811
    folder = tmp_path / "save games"
    folder.mkdir()
    (folder / "autosave.hoi4").write_text('HOI4txt\ndate="1945.7.10.12"\nchecksum="abc"',
                                          encoding="utf-8")
    route = deskcmd.RaidRoute("SPR", lambda o, r=None: None, lambda: None, folder / "autosave.hoi4",
                              lambda: {"SPR": 5}, None, unproven=True)
    found, note = route.read_saves()
    assert found == [] and "incoming raids from the save autosave.hoi4 (1945" in note
    assert turns.asked == [("SPR's raid warning's read of a save", False, "MainThread")]


def test_1553_an_orders_read_of_a_save_and_its_parse_go_to_the_front_of_the_line(tmp_path, turns):
    game_ = EventGame(tmp_path)
    route = events(game_)
    got = route(answer(ace_promoted__1=2, news__270=1))
    assert got.ok and game_.saves == 1
    assert turns.asked == [("GER's read of a save for an order", True, "MainThread"),
                           ("GER's parse of a save for an order", True, "MainThread")]


def test_1553_a_standing_passs_read_waits_like_any_other_job(tmp_path, turns):
    game_ = EventGame(tmp_path)
    route = events(game_)
    route._ask = threading.local()
    route._ask.first = False                                # as AirNavyRoute._read(first=False) sets it
    text = route._save(game_)
    assert text.startswith("HOI4txt")
    assert turns.asked == [("GER's read of a save for a standing pass", False, "MainThread")]
    with deskcmd.parsing("GER", first=False):
        pass
    assert turns.asked[-1] == ("GER's parse of a save for a standing pass", False, "MainThread")


def test_1553_the_wings_reads_say_which_are_an_orders_and_which_the_standing_passs(turns):
    asked: list[bool] = []
    r, _channel = airnavy_route([], [])
    r._save = lambda channel: asked.append(r._ask.first) or airnavy_save()      # noqa: SLF001
    assert r._read(None, None).startswith("HOI4txt")
    assert r._read(None, None, first=False).startswith("HOI4txt")
    assert asked == [True, False] and r._ask.first is True   # an order's, unless it says otherwise


def test_1553_the_production_routes_read_of_a_save_takes_a_turn_at_the_front(tmp_path, turns):
    game_ = ProductionGame(tmp_path, THREE)
    got = production_route(game_, tmp_path)(production_order("infantry_equipment", 6))
    assert got.ok
    assert turns.asked == [("HAI's read of a save for an order", True, "MainThread")]


def test_1553_the_production_ledgers_own_read_of_a_save_takes_a_turn(tmp_path, turns, monkeypatch):
    save = tmp_path / "autosave.hoi4"
    save.write_text('HOI4txt\ndate="1936.1.1.12"\nchecksum="abc"', encoding="utf-8")
    ledger = SimpleNamespace(tag="GER", observe=lambda industry: ["observed"])
    assert prod_ledger.Ledger.observe_file(ledger, save) == ["observed"]
    assert turns.asked == [("GER's production ledger's read of a save", False, "MainThread")]


# --- what never waits for a turn ----------------------------------------------------------------------


def test_1553_a_chat_turn_is_answered_while_another_job_has_the_turn(tmp_path, monkeypatch, held):
    w, r, news, _sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"))
    try:
        w.log.post("person", "SOV", "how is the front?")
        out, took = tick(r, news)
        assert [s.message.to for s in out["chat"].sent] == ["person"]
        assert took < AT_ONCE_S * 4, f"the chat turn took {took:.1f} s"
        assert held.asked() == []
    finally:
        r.close()


def test_1553_a_look_is_answered_while_another_job_has_the_turn(game, turns):
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0)                    # the save is read, with its turn
    has, let_go = threading.Event(), threading.Event()

    def keep() -> None:
        with heavy.turn(LONG_BUILD):
            has.set()
            let_go.wait(120)

    keeper = threading.Thread(target=keep, name="a-long-build", daemon=True)
    keeper.start()
    assert has.wait(SOON_S)
    try:
        before, began = len(turns.asked), time.monotonic()
        got = watch.query("public", None)
        assert got and time.monotonic() - began < AT_ONCE_S
        assert turns.asked[before:] == []
    finally:
        let_go.set()
        keeper.join(SOON_S)


def test_1553_a_stop_takes_hold_while_another_job_has_the_turn(tmp_path, monkeypatch, held):
    _w, r, news, _sight = world(tmp_path, monkeypatch)
    run_dir = tmp_path / "runs" / "sov"
    said: list[str] = []
    result: dict = {}
    loop = threading.Thread(target=lambda: result.update(code=cli._run_responder(
        r, run_dir, said.append, tick_s=0.05)), daemon=True)
    loop.start()
    try:
        assert _until(lambda: run_dir.is_dir())
        time.sleep(0.2)                                     # a few ticks in
        began = time.monotonic()
        (run_dir / QUIT_FILE).write_text("play-ai finish", encoding="utf-8")
        loop.join(SOON_S)
        assert not loop.is_alive() and result["code"] == 0
        assert time.monotonic() - began < AT_ONCE_S * 4
        assert held.asked() == []
    finally:
        loop.join(20)


def test_1553_an_orders_post_is_made_while_another_job_has_the_turn(held):
    r, channel = airnavy_route([], [])
    plan = anc.plan_wing({"action": "mission", "wing": 28, "mission": "interception"},
                         anc.world(airnavy_save(), "GER"))
    began = time.monotonic()
    ack = r._send(channel, plan)                           # the route's post of one command
    assert ack.posted and len(channel.recipes) == 1
    assert time.monotonic() - began < AT_ONCE_S and held.asked() == []


def test_1553_the_leases_are_renewed_while_another_job_has_the_turn(tmp_path, monkeypatch, held):
    monkeypatch.setattr("hoi4_harness.responder.LEASE_BEAT_S", 0.02, raising=False)
    keepers, stuck = Keepers(monkeypatch), Stuck()
    result: dict = {}
    loop = threading.Thread(target=lambda: result.update(code=cli._run_responder(
        stuck, tmp_path, lambda line: None, tick_s=0.01)), daemon=True)
    loop.start()
    try:
        assert stuck.entered.wait(5)
        assert _until(lambda: all(keepers.count(what) >= 3 for what in LEASES), 5.0), keepers.calls
        assert held.asked() == []
    finally:
        stuck.leave.set()
        (tmp_path / QUIT_FILE).write_text("play-ai finish", encoding="utf-8")
        loop.join(5)
    assert not loop.is_alive() and result["code"] == 0


def test_1553_the_daily_raid_read_is_made_while_another_job_has_the_turn(held, fresh):  # noqa: F811
    channel = SweepChannel(SWEEP_LINE)
    began = time.monotonic()
    found, note = raid_route(channel).sweep("1945.07.10.12")
    assert [a.key for a in found] == ["SPR:raid_detected:500", "SPR:raid_detected:504"]
    assert "2 new" in note and len(channel.sent) == 1
    assert time.monotonic() - began < AT_ONCE_S and held.asked() == []


def test_1553_a_hold_begins_and_ends_while_another_job_has_the_turn(tmp_path, held):
    game_ = FakeGame(speed=3)
    h = hold(game_, tmp_path)
    began = time.monotonic()
    assert h.begin("a decision") is True and game_.paused
    h.end()
    assert not game_.paused
    assert time.monotonic() - began < AT_ONCE_S and held.asked() == []


# --- in the log -------------------------------------------------------------------------------------


def _logging(said: list) -> SimpleNamespace:
    """What ``Responder._turns_said`` uses of a responder."""
    return SimpleNamespace(tag="GER", _log=said.append)


def test_1553_a_read_that_went_ahead_without_the_turn_is_in_the_responders_log(held, monkeypatch):
    monkeypatch.setattr(heavy, "FIRST_WAIT_S", 0.1)
    with heavy.turn("GER's read of a save for an order", first=True) as turn:
        assert not turn.held                                # it read all the same, after 0.1 s
    said: list[str] = []
    responder.Responder._turns_said(_logging(said))
    assert len(said) == 3, said           # the turns, then the CPU time
    assert re.match(r"responder GER: heavy turns: GER's read of a save for an order: went ahead after "
                    r"\d+\.\d s beside a build that takes minutes \(its turn for \d+\.\d s\)$", said[0])
    assert said[1].startswith("responder GER: heavy turns since the last line: 1 taken, ")
    assert "1 jobs went ahead without one" in said[1]


def test_1553_the_turns_counts_are_in_the_log_once_a_minute_and_only_when_a_job_waited(turns, monkeypatch):
    said: list[str] = []
    me = _logging(said)
    with heavy.turn("the tree's log pass"):
        pass
    monkeypatch.setattr(responder, "TURNS_SAID_S", 0.0)
    responder.Responder._turns_said(me)
    assert said == []                                       # a turn nobody waited for: no line
    done: list[str] = []
    with heavy.turn("a save pass"):
        _queued(turns, Waiter("the tree's log pass", done))
        assert heavy.pause() >= 0.0 and done == ["the tree's log pass"]
    monkeypatch.setattr(responder, "TURNS_SAID_S", 60.0)
    responder.Responder._turns_said(me)
    assert said == []                                       # within the minute of the last look
    monkeypatch.setattr(responder, "TURNS_SAID_S", 0.0)
    responder.Responder._turns_said(me)
    assert len(said) == 2 and re.match(
        r"responder GER: heavy turns since the last line: 3 taken, \d+ of them waited \d+\.\d s in all "
        r"\(longest \d+\.\d s\), 1 handed on between parts, 0 jobs went ahead without one", said[0])
    responder.Responder._turns_said(me)
    assert len(said) == 2                                   # the counts start again: nothing new


def test_1553_the_tick_writes_the_turns_lines(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(responder.Responder, "_turns_said", lambda self: calls.append(self.tag))
    me = SimpleNamespace(sight=None, _log=lambda line: None, tag="GER")
    responder.Responder._tree_health(me)
    assert calls == ["GER"]
