"""#1630: how long the heavy jobs stood still for looks, in the log.

A look somebody waits for is answered first (#1572 for the model's own, #1624 for the looks
made for a turn): while it is answered, three seconds a look at the most, no heavy job of the
process is given its turn and one that pauses stands still. The builds are heavy jobs, so a
run must be able to say what that cost them:

* every second a job stood still for a look is counted, at a pause and in line for a turn
  that is free, with whose look it was (the model's own, or one made for a turn);
* a wait for another job's turn is not such a second;
* the counts are since the process began, and the log's turns line ends with them, in words a
  run's grade does not take for a look that missed or was cut;
* a turn's looks say that they are a turn's.
"""

from __future__ import annotations

import re
import threading
import time

import pytest

from hoi4_harness import heavy, prelook, tools
from test_1553_heavy_turns import SOON_S, Job, _until

#: The lines a run's grade counts as looks that missed or were cut.
GRADED = re.compile(r"look.*(missed|unread|cap)|(missed|unread).*look", re.I)
STOOD = re.compile(r"; jobs stood still for looks (\d+) times, (\d+\.\d) s since the start "
                   r"\((\d+\.\d) s of them for a turn's looks\)$")


@pytest.fixture(autouse=True)
def turns_on(monkeypatch):
    monkeypatch.delenv(heavy.ENV, raising=False)


def look(turns: heavy.Turns, whose: str = "", answered_after: float | None = None):
    """A look being answered in a thread of its own: ``(the thread, let it be answered)``.
    The thread's ``ended`` is when it was."""
    open_, answered = threading.Event(), threading.Event()

    def run() -> None:
        with turns.urgent(whose):
            open_.set()
            answered.wait(SOON_S * 3)
        thread.ended = time.monotonic()

    thread = threading.Thread(target=run, name="a-look", daemon=True)
    thread.start()
    assert open_.wait(SOON_S)
    if answered_after is not None:
        threading.Timer(answered_after, answered.set).start()
    return thread, answered


def test_1630_a_job_that_pauses_during_a_look_is_counted_with_whose_look_it_was():
    turns = heavy.Turns()
    assert turns.stood == {"times": 0, "s": 0.0, "of": {}}
    with turns.turn("a tree build"):
        assert turns.pause() == 0.0 and turns.stood["times"] == 0     # no look: nothing to count
        thread, _ = look(turns, heavy.FOR_A_TURN, answered_after=0.4)
        first = turns.pause()
        thread.join(SOON_S)
        assert 0.3 <= first < heavy.URGENT_S
        assert turns.stood["times"] == 1 and turns.stood["s"] == pytest.approx(first, abs=0.02)
        assert turns.stood["of"] == {heavy.FOR_A_TURN: pytest.approx(first, abs=0.02)}
        thread, _ = look(turns, answered_after=0.3)                    # the model's own look
        second = turns.pause()
        thread.join(SOON_S)
    assert 0.2 <= second < heavy.URGENT_S
    assert turns.stood["times"] == 2 and turns.stood["s"] == pytest.approx(first + second, abs=0.04)
    assert turns.stood["of"] == {heavy.FOR_A_TURN: pytest.approx(first, abs=0.02),
                                 "": pytest.approx(second, abs=0.02)}


def test_1630_a_job_kept_from_a_free_turn_by_a_look_is_counted_too():
    turns, order = heavy.Turns(), []
    thread, answered = look(turns, heavy.FOR_A_TURN)
    job = Job(turns, "a tree build", order)
    job.start()
    assert _until(lambda: len(turns._line) == 1)
    time.sleep(0.4)
    assert not job.answered.is_set() and turns.holder() == ""      # free, and kept from the job
    answered.set()
    assert job.answered.wait(SOON_S) and job.turn.held
    job.end()
    thread.join(SOON_S)
    assert turns.stood["times"] == 1, turns.stood
    assert 0.25 <= turns.stood["s"] <= job.turn.waited + 0.02
    assert turns.stood["of"] == {heavy.FOR_A_TURN: turns.stood["s"]}


def test_1630_a_wait_for_another_jobs_turn_is_not_a_stand_for_a_look():
    turns, order = heavy.Turns(), []
    holder = Job(turns, "a save pass", order)
    holder.start()
    assert holder.answered.wait(SOON_S)
    thread, answered = look(turns)                       # a look is answered all the while
    waiter = Job(turns, "a tree build", order)
    waiter.start()
    assert _until(lambda: len(turns._line) == 1)
    time.sleep(0.3)
    answered.set()
    thread.join(SOON_S)
    assert turns.stood == {"times": 0, "s": 0.0, "of": {}}, "it waited for the save pass's turn"
    holder.end()
    assert waiter.answered.wait(SOON_S)
    waiter.end()
    assert turns.stood["times"] == 0


def test_1630_two_looks_at_once_are_counted_for_the_one_that_began_first():
    turns = heavy.Turns()
    with turns.turn("a tree build"):
        model, _ = look(turns, answered_after=0.4)
        time.sleep(0.05)
        turn, _ = look(turns, heavy.FOR_A_TURN, answered_after=1.0)
        began = time.monotonic()
        stood = turns.pause()
        model.join(SOON_S)
        turn.join(SOON_S)
    assert 0.8 <= stood < heavy.URGENT_S and turns.stood["times"] == 1
    own, for_turn = turns.stood["of"][""], turns.stood["of"][heavy.FOR_A_TURN]
    # until the model's look was answered the job stood for that one, then for the turn's
    assert own == pytest.approx(model.ended - began, abs=0.15) and for_turn >= 0.2, turns.stood
    assert own + for_turn == pytest.approx(stood, abs=0.02)


def test_1630_the_counts_are_since_the_start_and_the_turns_line_ends_with_them():
    turns = heavy.Turns()
    with turns.turn("a tree build"):
        thread, _ = look(turns, heavy.FOR_A_TURN, answered_after=0.3)
        stood = turns.pause()
        thread.join(SOON_S)
    got = turns.stats()
    assert got["stood"]["times"] == 1 and got["stood"]["s"] == pytest.approx(stood, abs=0.02)
    again = turns.stats()
    assert again["taken"] == 0 and again["stood"] == got["stood"], "the seconds started again"
    got["stood"]["of"]["x"] = 1.0
    assert "x" not in turns.stood["of"], "the counts handed out are the turns' own"
    line = heavy.stats_line({**heavy.Turns._zero(), "taken": 1, "stood": again["stood"]})
    said = STOOD.search(line)
    assert line.startswith("heavy turns since the last line: 1 taken, ") and said, line
    counted = again["stood"]
    assert (int(said.group(1)), said.group(2), said.group(3)) == (
        1, f"{counted['s']:.1f}", f"{counted['of'][heavy.FOR_A_TURN]:.1f}")
    assert not GRADED.search(line), "a run's grade would take the line for a look that missed"


def test_1630_the_turns_line_says_it_when_no_job_stood_still_as_well():
    turns = heavy.Turns()
    with turns.turn("a tree build"):
        pass
    line = heavy.stats_line(turns.stats())
    assert line.endswith("; jobs stood still for looks 0 times, 0.0 s since the start "
                         "(0.0 s of them for a turn's looks)"), line
    assert heavy.stats_line(heavy.Turns().stats()) == ""          # no turn taken: no line, as before
    assert heavy.stats_line({**heavy.Turns._zero(), "taken": 2}).endswith("0 ended threads passed over")


class Sight:
    """A sight that notes whose look the heavy jobs are told it is."""

    peek = None

    def __init__(self):
        self.whose: list = []

    def look(self, ident, fallback=None, peek=False):
        self.whose.append(heavy.TURNS._looks_of.get(threading.get_ident()))
        return {"country": {"tag": ident}, "as_of": "game hour 1944.03.02.5 (live query, 0.4 s ago)"}


def test_1630_a_turns_looks_say_that_they_are_a_turns_and_the_models_own_do_not():
    sight = Sight()
    prelook.TurnLooks(sight, "GER")._before_capped([], ["FRA", "ENG"])
    assert sight.whose == [heavy.FOR_A_TURN, heavy.FOR_A_TURN]
    seen: list = []

    def look_fn(view, ident):
        seen.append(heavy.TURNS._looks_of.get(threading.get_ident()))
        return {"view": view, "id": ident}

    host = tools.ToolHost("SOV", lambda tag, order: {"accepted": True}, look_fn=look_fn)
    assert not host.call("look", {"view": "now", "id": "GER"}).is_error
    assert seen == [""] and heavy.TURNS._looks_of == {}
