"""#1553: heavy work in a responder takes turns (heavy.py).

The turn itself: one job at a time in the order they asked, a read for an order at the front,
a long job that hands the turn on between its parts (at once to a read for an order, to any
other job once its slice is over), and every wait that ends (the bound, a holder whose thread
ended, a holder that keeps the turn too long). The jobs that take one, and
the things that never wait for one, are in tests/test_1553_who_takes_a_turn.py.
"""

from __future__ import annotations

import threading
import time

import pytest

from hoi4_harness import heavy

#: The longest a test waits for something that is about to happen.
SOON_S = 10.0


def _until(ready, seconds: float = SOON_S) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if ready():
            return True
        time.sleep(0.005)
    return bool(ready())


class Job(threading.Thread):
    """A thread that asks for the turn, says when it has its answer, and gives the turn back
    when it is told to."""

    def __init__(self, turns: heavy.Turns, what: str, order: list, *, first: bool = False,
                 wait_s: float | None = None):
        super().__init__(name=f"job-{what}", daemon=True)
        self.turns, self.what, self.order = turns, what, order
        self.first, self.wait_s = first, wait_s
        self.answered, self.go = threading.Event(), threading.Event()
        self.turn: heavy.Turn | None = None

    def run(self) -> None:
        self.turn = self.turns.take(self.what, first=self.first, wait_s=self.wait_s)
        self.order.append(self.what)
        self.answered.set()
        self.go.wait(SOON_S * 3)
        self.turns.give(self.turn)

    def end(self) -> None:
        self.go.set()
        self.join(SOON_S)
        assert not self.is_alive()


@pytest.fixture(autouse=True)
def no_slice(monkeypatch):
    """A pause hands the turn on at once in these tests. The slice has tests of its own."""
    monkeypatch.setattr(heavy, "SLICE_S", 0.0)


def _in_line(turns: heavy.Turns, job: Job, count: int) -> None:
    """Start ``job`` and wait until it stands in the line (``count`` jobs in it by then)."""
    job.start()
    assert _until(lambda: len(turns._line) == count), [a.what for a in turns._line]


def test_1553_one_job_at_a_time_in_the_order_they_asked():
    turns, order = heavy.Turns(), []
    a, b, c = (Job(turns, name, order) for name in "abc")
    a.start()
    assert a.answered.wait(SOON_S) and a.turn.held and turns.holder() == "a"
    _in_line(turns, b, 1)
    _in_line(turns, c, 2)
    assert not b.answered.is_set() and not c.answered.is_set()        # one at a time
    a.end()
    assert b.answered.wait(SOON_S) and b.turn.held and not c.answered.is_set()
    assert turns.holder() == "b"
    b.end()
    assert c.answered.wait(SOON_S) and c.turn.held
    c.end()
    assert order == ["a", "b", "c"] and turns.holder() == ""
    got = turns.stats()
    assert got["taken"] == 3 and got["ahead"] == 0 and got["dead"] == 0


def test_1553_a_read_for_an_order_goes_to_the_front_of_the_line():
    turns, order = heavy.Turns(), []
    holder = Job(turns, "a build", order)
    holder.start()
    assert holder.answered.wait(SOON_S)
    page, ledger = Job(turns, "the pages", order), Job(turns, "the ledger", order)
    _in_line(turns, page, 1)
    _in_line(turns, ledger, 2)
    first = Job(turns, "an order's read", order, first=True)
    _in_line(turns, first, 3)
    second = Job(turns, "another order's read", order, first=True)
    _in_line(turns, second, 4)
    # in front of every job that is not for an order, behind the order's read that came before
    assert [a.what for a in turns._line] == ["an order's read", "another order's read",
                                             "the pages", "the ledger"]
    for job in (holder, first, second, page, ledger):
        assert job.answered.wait(SOON_S) and job.turn.held
        job.end()
    assert order == ["a build", "an order's read", "another order's read", "the pages", "the ledger"]


def test_1553_a_read_for_an_order_waits_two_seconds_at_the_most(monkeypatch):
    assert heavy.FIRST_WAIT_S == 2.0 and heavy.WAIT_S == 20.0
    monkeypatch.setattr(heavy, "FIRST_WAIT_S", 0.3)
    monkeypatch.setattr(heavy, "WAIT_S", 30.0)
    turns, order = heavy.Turns(), []
    holder = Job(turns, "a build", order)
    holder.start()
    assert holder.answered.wait(SOON_S)
    began = time.monotonic()
    got = turns.take("an order's read", first=True)         # the bound is the order's, not WAIT_S
    took = time.monotonic() - began
    assert not got.held and 0.25 <= took < 5.0 and got.waited >= 0.25
    assert "went ahead after" in got.how and "a build" in got.how
    turns.give(got)                                         # nothing to give back: the build keeps it
    assert turns.holder() == "a build"
    holder.end()


def test_1553_a_job_that_waited_its_bound_goes_ahead_and_a_note_says_so():
    turns, order = heavy.Turns(), []
    holder = Job(turns, "a build", order)
    holder.start()
    assert holder.answered.wait(SOON_S)
    late = Job(turns, "the pages", order, wait_s=0.2)
    late.start()
    assert late.answered.wait(SOON_S)                       # every wait ends
    assert not late.turn.held and late.turn.waited >= 0.15
    notes = turns.notes()
    assert len(notes) == 1 and notes[0].startswith("the pages: went ahead after ")
    assert "beside a build (its turn for " in notes[0]
    assert turns.notes() == []                              # told once
    assert turns.holder() == "a build" and turns._line == []
    late.end()
    assert turns.holder() == "a build"                      # its give took nothing away
    holder.end()
    got = turns.stats()
    assert got["taken"] == 1 and got["ahead"] == 1
    assert "1 jobs went ahead without one" in heavy.stats_line(got)


def test_1553_a_waiter_that_went_ahead_lets_the_one_behind_it_through():
    turns, order = heavy.Turns(), []
    holder = Job(turns, "a build", order)
    holder.start()
    assert holder.answered.wait(SOON_S)
    short = Job(turns, "short", order, wait_s=0.2)
    _in_line(turns, short, 1)
    patient = Job(turns, "patient", order)
    _in_line(turns, patient, 2)
    assert short.answered.wait(SOON_S) and not short.turn.held       # it left the line
    assert [a.what for a in turns._line] == ["patient"]
    holder.end()
    assert patient.answered.wait(SOON_S) and patient.turn.held
    short.end()
    patient.end()


def test_1553_a_holder_whose_thread_ended_is_passed_over():
    turns = heavy.Turns()
    taken = []
    gone = threading.Thread(target=lambda: taken.append(turns.take("a job that died")), name="gone")
    gone.start()
    gone.join(SOON_S)
    assert taken and taken[0].held and turns.holder() == "a job that died"
    began = time.monotonic()
    got = turns.take("the next job")
    assert got.held and time.monotonic() - began < 2.0       # not after WAIT_S
    assert turns.holder() == "the next job"
    assert any("its thread ended with the turn" in note for note in turns.notes())
    turns.give(got)
    assert turns.stats()["dead"] == 1


def test_1553_a_holder_that_keeps_the_turn_too_long_is_not_waited_for(monkeypatch):
    assert heavy.HOLD_S == 60.0
    monkeypatch.setattr(heavy, "HOLD_S", 0.3)
    turns, order = heavy.Turns(), []
    stuck = Job(turns, "a stuck build", order)
    stuck.start()
    assert stuck.answered.wait(SOON_S)
    time.sleep(0.4)
    began = time.monotonic()
    got = turns.take("the pages")                           # WAIT_S is 20 s: not waited
    assert not got.held and time.monotonic() - began < 2.0
    assert "a stuck build has kept the turn for" in got.how and "is not waited for" in got.how
    assert turns.stats()["stuck"] == 1
    stuck.end()
    after = turns.take("the pages")                         # it let go: the turn is there again
    assert after.held
    turns.give(after)


def test_1553_a_job_at_work_between_its_parts_is_not_taken_for_stuck(monkeypatch):
    monkeypatch.setattr(heavy, "HOLD_S", 0.4)
    turns = heavy.Turns()
    mine = turns.take("a long build")
    for _part in range(4):
        time.sleep(0.15)
        assert turns.pause() == 0.0                         # nobody waits: it keeps the turn
    order: list = []
    waiter = Job(turns, "the pages", order, wait_s=5.0)      # 0.6 s in, the last part 0 s ago
    waiter.start()
    assert not waiter.answered.wait(0.2)                    # it waits: the holder is not stuck
    turns.give(mine)
    assert waiter.answered.wait(SOON_S) and waiter.turn.held
    waiter.end()


def test_1553_a_pause_hands_the_turn_to_who_waits_and_takes_it_again_after():
    turns, order = heavy.Turns(), []
    mine = turns.take("a build")
    assert turns.pause() == 0.0 and turns.holder() == "a build"        # nobody waits
    other = Job(turns, "an order's read", order, first=True)
    _in_line(turns, other, 1)
    back = []
    threading.Timer(0.3, other.go.set).start()              # the read takes 0.3 s, then gives
    waited = turns.pause()
    back.append(turns.holder())
    assert other.answered.is_set() and other.turn.held      # it ran inside the pause
    assert waited >= 0.25 and back == ["a build"]           # and the build has its turn again
    turns.give(mine)
    other.end()
    assert turns.holder() == ""
    got = turns.stats()
    assert got["handed"] == 1 and got["taken"] == 3         # the build twice, the read once


def test_1553_inside_its_slice_a_job_keeps_the_turn_at_a_pause(monkeypatch):
    monkeypatch.setattr(heavy, "SLICE_S", 30.0)
    turns, order = heavy.Turns(), []
    mine = turns.take("a build")
    other = Job(turns, "the tree's log pass", order)
    _in_line(turns, other, 1)
    assert turns.pause() == 0.0 and turns.holder() == "a build"     # a part done, its slice not over
    assert not other.answered.is_set() and turns.count["handed"] == 0
    turns.give(mine)
    assert other.answered.wait(SOON_S) and other.turn.held          # it waited for the job's end
    other.end()


def test_1553_once_its_slice_is_over_a_job_hands_the_turn_on_and_a_new_slice_starts(monkeypatch):
    monkeypatch.setattr(heavy, "SLICE_S", 1.0)
    now = [100.0]
    turns, order = heavy.Turns(clock=lambda: now[0]), []
    mine = turns.take("a build")
    other = Job(turns, "the tree's log pass", order)
    _in_line(turns, other, 1)
    now[0] += 0.9
    assert turns.pause() == 0.0 and not other.answered.is_set()     # 0.9 s with the turn: kept
    now[0] += 0.2
    threading.Timer(0.2, other.go.set).start()
    turns.pause()                                                   # 1.1 s: handed on
    assert other.answered.is_set() and other.turn.held and turns.holder() == "a build"
    other.end()
    third = Job(turns, "the pages", order)
    _in_line(turns, third, 1)
    now[0] += 0.5
    assert turns.pause() == 0.0 and not third.answered.is_set()     # half a second of the new slice
    turns.give(mine)
    assert third.answered.wait(SOON_S)
    third.end()
    assert order == ["the tree's log pass", "the pages"] and turns.count["handed"] == 1


def test_1553_a_read_for_an_order_gets_the_turn_at_the_next_pause_whatever_the_slice(monkeypatch):
    monkeypatch.setattr(heavy, "SLICE_S", 30.0)
    turns, order = heavy.Turns(), []
    mine = turns.take("a build")
    ordinary = Job(turns, "the tree's log pass", order)
    _in_line(turns, ordinary, 1)
    read = Job(turns, "an order's read", order, first=True)
    _in_line(turns, read, 2)
    threading.Timer(0.1, read.go.set).start()
    threading.Timer(0.2, ordinary.go.set).start()
    turns.pause()
    # the read ran inside the pause, and the job that paused came back at the end of the line:
    # behind the ordinary job that stood in it
    assert order == ["an order's read", "the tree's log pass"] and turns.holder() == "a build"
    turns.give(mine)
    read.end()
    ordinary.end()


def test_1553_a_job_that_paused_goes_to_the_end_of_the_line():
    turns, order = heavy.Turns(), []
    mine = turns.take("a build")
    one, two = Job(turns, "one", order), Job(turns, "two", order)
    _in_line(turns, one, 1)
    _in_line(turns, two, 2)

    def after_both() -> None:
        for job in (one, two):
            assert job.answered.wait(SOON_S)
            job.go.set()

    helper = threading.Thread(target=after_both, name="after-both")
    helper.start()
    turns.pause()
    helper.join(SOON_S)
    assert order == ["one", "two"] and turns.holder() == "a build"
    turns.give(mine)
    one.end()
    two.end()


def test_1553_a_turn_lost_at_a_pause_is_not_given_back_in_another_jobs_place(monkeypatch):
    monkeypatch.setattr(heavy, "WAIT_S", 0.3)
    turns, order = heavy.Turns(), []
    mine = turns.take("a build")
    other = Job(turns, "slow pages", order)
    _in_line(turns, other, 1)
    waited = turns.pause()                                  # the pages keep it past the bound
    assert waited >= 0.25 and turns.holder() == "slow pages"
    assert any(note.startswith("a build: went ahead after ") for note in turns.notes())
    assert turns.pause() == 0.0                             # no turn: nothing to hand on
    turns.give(mine)                                        # the build's give is not the pages'
    assert turns.holder() == "slow pages"
    other.end()
    assert turns.holder() == ""


def test_1553_away_lets_another_job_run_during_a_wait_that_computes_nothing():
    turns, order = heavy.Turns(), []
    mine = turns.take("the watch's pass")
    other = Job(turns, "the log pass", order)
    _in_line(turns, other, 1)
    with turns.away():                                      # the worker's child parses meanwhile
        assert other.answered.wait(SOON_S) and other.turn.held
        assert turns.holder() == "the log pass"
        threading.Timer(0.2, other.go.set).start()
    assert turns.holder() == "the watch's pass"             # taken again once the other gave
    turns.give(mine)
    other.end()
    assert turns.holder() == ""


def test_1553_away_without_the_turn_is_nothing():
    turns = heavy.Turns()
    with turns.away():
        assert turns.holder() == ""
    assert turns.stats()["taken"] == 0


def test_1553_a_holder_that_asks_again_has_the_turn_already():
    turns, order = heavy.Turns(), []
    outer = turns.take("the watch's pass")
    inner = turns.take("a tree build")                      # the listener inside the pass
    assert inner.held and inner.waited == 0.0 and turns.holder() == "the watch's pass"
    other = Job(turns, "the pages", order)
    _in_line(turns, other, 1)
    turns.give(inner)
    assert turns.holder() == "the watch's pass" and not other.answered.is_set()
    turns.give(outer)
    assert other.answered.wait(SOON_S) and other.turn.held
    other.end()


def test_1553_a_pause_inside_a_nested_turn_comes_back_at_the_same_depth():
    turns, order = heavy.Turns(), []
    outer = turns.take("the watch's pass")
    inner = turns.take("a tree build")
    other = Job(turns, "an order's read", order, first=True)
    _in_line(turns, other, 1)
    threading.Timer(0.1, other.go.set).start()
    turns.pause()
    assert turns.holder() == "the watch's pass"
    turns.give(inner)
    assert turns.holder() == "the watch's pass"             # one give is not the whole turn
    turns.give(outer)
    assert turns.holder() == ""
    other.end()


def test_1553_the_context_manager_gives_the_turn_back_when_the_job_raises():
    turns = heavy.Turns()
    with pytest.raises(RuntimeError), turns.turn("a build"):
        assert turns.holder() == "a build"
        raise RuntimeError("the build failed")
    assert turns.holder() == ""


def test_1553_turned_off_no_job_waits(monkeypatch):
    held = threading.Event()
    let_go = threading.Event()

    def keep() -> None:
        with heavy.TURNS.turn("a build"):                   # the real turn, held
            held.set()
            let_go.wait(SOON_S)

    keeper = threading.Thread(target=keep, name="keeper")
    keeper.start()
    assert held.wait(SOON_S)
    try:
        monkeypatch.setenv(heavy.ENV, "0")
        assert not heavy.enabled()
        began = time.monotonic()
        with heavy.turn("the pages") as got:
            assert not got.held and got.how == "turns are off"
            assert heavy.pause() == 0.0
            with heavy.away():
                pass
        assert time.monotonic() - began < 1.0
        assert heavy.TURNS.holder() == "a build"
    finally:
        let_go.set()
        keeper.join(SOON_S)
    monkeypatch.setenv(heavy.ENV, "1")
    assert heavy.enabled()
    with heavy.turn("the pages") as got:
        assert got.held


def test_1553_the_log_line_counts_the_turns_and_their_waits():
    turns, order = heavy.Turns(), []
    assert heavy.stats_line(turns.stats()) == ""            # nothing taken: no line
    holder = Job(turns, "a build", order)
    holder.start()
    assert holder.answered.wait(SOON_S)
    waiter = Job(turns, "the pages", order)
    _in_line(turns, waiter, 1)
    time.sleep(0.2)
    holder.end()
    assert waiter.answered.wait(SOON_S)
    waiter.end()
    got = turns.stats()
    assert got["taken"] == 2 and got["waited"] == 1 and 0.15 <= got["waited_s"] < 5.0
    assert got["longest_s"] == got["waited_s"]
    line = heavy.stats_line(got)
    assert line.startswith("heavy turns since the last line: 2 taken, 1 of them waited ")
    assert turns.stats()["taken"] == 0                      # the counts start again
