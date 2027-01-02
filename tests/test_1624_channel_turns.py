"""#1624: whose turn it is on a country's live channel (chanturn.TurnLock).

In the live run U1599A a look somebody waited for stood behind one to seven other posts of its
own country. The channel's lock now has a line: a look goes ahead of the background posts and
of the orders that ask after it began, never ahead of an order that asked before, and orders
stay in the order they asked.

The threads here ask for a turn that the test holds, one after another, so the line is known;
what is asserted is the order they are served in, never how long anything took.
"""

from __future__ import annotations

import contextlib
import json
import threading
import time

import pytest

from hoi4_harness import chanturn
from hoi4_harness.fakememgame import FakeGame
from memgame_helpers import session


def _until(cond, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.002)
    return bool(cond())


class Line:
    """Threads that ask ``lock`` for the turn in a known order and say when they had it."""

    def __init__(self, lock: chanturn.TurnLock):
        self.lock, self.served, self.threads = lock, [], []

    def ask(self, name: str, lane: str | None = None, since: float | None = None) -> None:
        before = len(self.lock.waiting())

        def run() -> None:
            how = {None: contextlib.nullcontext, "background": chanturn.background,
                   "look": lambda: chanturn.look(since)}[lane]
            with how(), self.lock:
                self.served.append(name)

        thread = threading.Thread(target=run, name=name, daemon=True)
        thread.start()
        self.threads.append(thread)
        assert _until(lambda: len(self.lock.waiting()) == before + 1), f"{name} is not in line"

    def done(self) -> list[str]:
        for thread in self.threads:
            thread.join(10)
            assert not thread.is_alive(), f"{thread.name} never had the turn"
        return self.served


@pytest.fixture
def held():
    """A line behind a turn the test has; ``line.lock.release()`` starts the serving. No
    background post grows old in it, however slowly the test's threads get in line."""
    lock = chanturn.TurnLock(aged_s=3600.0)
    lock.acquire()
    return Line(lock)


def test_1624_a_look_goes_ahead_of_every_background_post_in_line(held):
    held.ask("the poll", "background")
    held.ask("the watch list", "background")
    held.ask("a look", "look")
    assert held.lock.waiting() == ["look", "background", "background"]
    held.lock.release()
    assert held.done() == ["a look", "the poll", "the watch list"]


def test_1624_a_look_does_not_go_ahead_of_an_order_that_asked_before_the_look_began(held):
    held.ask("an order")
    held.ask("a look", "look")
    held.lock.release()
    assert held.done() == ["an order", "a look"]


def test_1624_a_look_goes_ahead_of_an_order_that_asks_after_the_look_began(held):
    began = chanturn.clock()                    # the look began: its question comes later
    held.ask("an order")
    held.ask("the look's question", "look", since=began)
    held.lock.release()
    assert held.done() == ["the look's question", "an order"]


def test_1624_two_orders_are_served_in_the_order_they_asked_whatever_else_is_in_line(held):
    held.ask("order 1 to the unit")
    held.ask("the poll", "background")
    held.ask("order 2 to the unit")
    held.ask("a look", "look")
    held.ask("order 3 to the unit")
    held.lock.release()
    served = held.done()
    assert [name for name in served if name.startswith("order")] == [
        "order 1 to the unit", "order 2 to the unit", "order 3 to the unit"]
    # the look: after the two orders from before it, ahead of the one from after it
    assert served == ["order 1 to the unit", "order 2 to the unit", "a look",
                      "order 3 to the unit", "the poll"]


def test_1624_a_background_post_that_has_waited_goes_ahead_of_the_orders_not_of_a_look():
    line = Line(chanturn.TurnLock(aged_s=0.05))
    line.lock.acquire()
    began = chanturn.clock()
    line.ask("the poll", "background")
    time.sleep(0.08)                            # the poll has waited its 0.05 s
    line.ask("an order")
    line.ask("a look", "look", since=began)
    line.lock.release()
    assert line.done() == ["a look", "the poll", "an order"]


def test_1624_a_background_post_that_has_not_waited_long_stays_behind_the_orders():
    line = Line(chanturn.TurnLock(aged_s=3600.0))
    line.lock.acquire()
    line.ask("the poll", "background")
    line.ask("an order")
    line.lock.release()
    assert line.done() == ["an order", "the poll"]


def _looker(lock, served, go, again_s=0.05, stay=None):
    """A look of two questions: the first is held until ``go``; the second comes ``again_s``
    later (None: it never comes), and the look is over when ``stay`` is set."""

    def run() -> None:
        with chanturn.look():
            with lock:
                served.append("question 1")
                go.wait(10)
            if again_s is not None:
                time.sleep(again_s)
                with lock:
                    served.append("question 2")
            if stay is not None:
                stay.wait(10)

    thread = threading.Thread(target=run, name="a look", daemon=True)
    thread.start()
    assert _until(lambda: served == ["question 1"])
    return thread


def test_1624_the_turn_is_kept_for_the_next_question_of_the_same_look():
    """The questions of one look are answered back to back: the order and the poll that stand
    in line while the first is answered do not take the game hour between the two."""
    line = Line(chanturn.TurnLock(back_s=5.0, aged_s=3600.0))
    go = threading.Event()
    look = _looker(line.lock, line.served, go)
    line.ask("an order")
    line.ask("the poll", "background")
    go.set()
    look.join(10)
    assert line.done() == ["question 1", "question 2", "an order", "the poll"]


def test_1624_a_kept_turn_is_given_on_as_soon_as_the_look_is_over():
    line = Line(chanturn.TurnLock(back_s=3600.0))
    go = threading.Event()
    look = _looker(line.lock, line.served, go, again_s=None)
    line.ask("an order")
    go.set()                                    # the look has its answer and ends
    look.join(10)
    assert line.done() == ["question 1", "an order"]       # not an hour later


def test_1624_a_kept_turn_is_given_on_when_the_look_does_not_come_back():
    """A look that goes on to something else (a save's screen, a wait) keeps nobody out for
    longer than ``back_s``."""
    line = Line(chanturn.TurnLock(back_s=0.1))
    go, stay = threading.Event(), threading.Event()
    look = _looker(line.lock, line.served, go, again_s=None, stay=stay)
    line.ask("an order")
    go.set()
    try:
        assert _until(lambda: "an order" in line.served), "the order was kept out by an idle look"
        assert look.is_alive()                  # the look was still going on
    finally:
        stay.set()
    look.join(10)
    assert line.done() == ["question 1", "an order"]


def test_1624_a_look_that_began_earlier_takes_a_turn_kept_for_a_later_look():
    line = Line(chanturn.TurnLock(back_s=5.0))
    early = chanturn.clock()
    go = threading.Event()
    late = _looker(line.lock, line.served, go)             # began after ``early``
    line.ask("the earlier look", "look", since=early)
    go.set()
    late.join(10)
    assert line.done() == ["question 1", "the earlier look", "question 2"]


def test_1624_the_turn_is_taken_again_by_the_thread_that_has_it_and_let_go_only_by_it():
    lock = chanturn.TurnLock()
    assert lock.acquire() and lock.acquire(timeout=0.01) and lock.acquire(blocking=False)
    errors, took = [], []

    def other() -> None:
        try:
            lock.release()
        except RuntimeError as exc:
            errors.append(str(exc))
        took.append(lock.acquire(blocking=False))

    thread = threading.Thread(target=other)
    thread.start()
    thread.join(10)
    assert errors == ["this thread does not have the channel's turn"] and took == [False]
    for _ in range(3):
        lock.release()
    with pytest.raises(RuntimeError):
        lock.release()
    with lock:                                   # free again
        pass


def test_1624_a_wait_with_a_timeout_gives_up_and_leaves_the_line():
    lock = chanturn.TurnLock()
    lock.acquire()
    got = []
    thread = threading.Thread(target=lambda: got.append(lock.acquire(timeout=0.05)))
    thread.start()
    thread.join(10)
    assert got == [False] and lock.waiting() == []
    lock.release()
    line = Line(lock)
    lock.acquire()
    line.ask("the next")
    lock.release()
    assert line.done() == ["the next"]


def test_1624_a_waiter_that_gave_up_is_not_handed_the_turn(held):
    held.ask("the one that waits")
    gave_up = []
    quitter = threading.Thread(target=lambda: gave_up.append(held.lock.acquire(timeout=0.05)))
    quitter.start()
    quitter.join(10)
    assert gave_up == [False] and held.lock.waiting() == ["order"]
    held.lock.release()
    assert held.done() == ["the one that waits"]


def test_1624_the_lanes_nest_as_one_look():
    assert chanturn.lane() == ("order", None)
    with chanturn.background():
        assert chanturn.lane() == ("background", None)
        with chanturn.background():
            assert chanturn.lane()[0] == "background"
    with chanturn.look(12.5):
        assert chanturn.lane() == ("look", 12.5)
        with chanturn.background():                         # a look's own post is the look's
            assert chanturn.lane() == ("look", 12.5)
        with chanturn.look(99.0):                           # one of a turn's looks
            assert chanturn.lane() == ("look", 12.5)
        assert chanturn.lane() == ("look", 12.5)
    assert chanturn.lane() == ("order", None)
    with chanturn.background(), chanturn.look(3.0):         # a look made from the background
        assert chanturn.lane() == ("look", 3.0)


def test_1624_the_lane_is_the_threads_own():
    seen = []
    with chanturn.look():
        thread = threading.Thread(target=lambda: seen.append(chanturn.lane()[0]))
        thread.start()
        thread.join(10)
    assert seen == ["order"]


def test_1624_the_turns_are_counted_by_lane(held):
    held.ask("the poll", "background")
    held.ask("a look", "look")
    held.ask("an order")
    held.lock.release()
    held.done()
    stats = held.lock.stats()
    assert {lane: row["turns"] for lane, row in stats.items()} == {"look": 1, "order": 2, "background": 1}
    assert all(row["longest_s"] >= 0 and row["waited_s"] >= row["longest_s"] - 1e-6
               for row in stats.values())


def test_1624_a_sessions_lock_is_the_turn_and_its_poll_is_a_background_post(tmp_path):
    game = FakeGame(("SOV",), seed=3)
    live = session(game, run_dir=tmp_path)
    assert isinstance(live.lock, chanturn.TurnLock)
    lanes = []
    channel = live.channels["SOV"]
    poll = channel.poll
    channel.poll = lambda: (lanes.append(chanturn.lane()[0]), poll())[1]
    live.poll()
    assert lanes == ["background"]
    with chanturn.look():
        live.poll()                                        # asked for inside a look: the look's
    assert lanes == ["background", "look"]
    live.write_metrics(force=True)
    metrics = json.loads((tmp_path / "memchannel-metrics.json").read_text(encoding="utf-8"))
    assert set(metrics["turns"]) == {"look", "order", "background"}
    assert metrics["turns"]["background"]["turns"] == 1 and metrics["turns"]["look"]["turns"] == 1
