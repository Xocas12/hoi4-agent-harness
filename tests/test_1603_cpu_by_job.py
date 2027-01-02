"""#1603: the log says how much CPU time a responder used and which heavy jobs used it.

In run U1599A everything ENG's process did took two to four times as long as the other seats'
and no record could say what filled it.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from hoi4_harness import heavy
from hoi4_harness.responder import Responder


def _burn(seconds):
    end = time.thread_time() + seconds
    while time.thread_time() < end:
        pass


def test_1603_each_job_has_its_own_cpu_seconds_and_the_rest_is_named():
    turns = heavy.Turns()
    with turns.turn("the save pass"):
        _burn(0.2)
        with turns.turn("a part of it"):                    # inside its turn: the same job
            _burn(0.1)
        time.sleep(0.3)                                     # a wait is no CPU time
    with turns.turn("the pages"):
        _burn(0.1)
    _burn(0.15)                                             # with no turn
    got = turns.cpu()
    assert set(got["jobs"]) == {"the save pass", "the pages"}
    assert 0.25 <= got["jobs"]["the save pass"] <= 0.45
    assert 0.05 <= got["jobs"]["the pages"] <= 0.25
    assert got["wall"] >= 0.8 and got["process"] >= 0.5
    line = heavy.cpu_line(got)
    assert line.startswith("CPU since the last line: ") and "% of a core): the save pass " in line
    assert line.index("the save pass") < line.index("the pages") < line.index("without a turn ")
    assert turns.cpu()["jobs"] == {}                        # the counts start again


def test_1603_a_long_job_is_counted_at_its_pauses_and_not_twice():
    turns, paused, go = heavy.Turns(), threading.Event(), threading.Event()

    def job():
        with turns.turn("a long job"):
            _burn(0.2)
            turns.pause()
            paused.set()
            go.wait(20)
            _burn(0.1)

    thread = threading.Thread(target=job, daemon=True)
    thread.start()
    assert paused.wait(20)
    first = turns.cpu()["jobs"]["a long job"]
    go.set()
    thread.join(20)
    second = turns.cpu()["jobs"]["a long job"]
    assert 0.15 <= first <= 0.35 and 0.05 <= second <= 0.25


def test_1603_a_job_that_went_ahead_without_the_turn_is_counted_too():
    turns, held, go = heavy.Turns(), threading.Event(), threading.Event()

    def keeper():
        with turns.turn("a build"):
            held.set()
            go.wait(20)

    thread = threading.Thread(target=keeper, daemon=True)
    thread.start()
    assert held.wait(20)
    with turns.turn("an order's read", wait_s=0.1) as got:
        assert not got.held
        _burn(0.1)
    go.set()
    thread.join(20)
    assert turns.cpu()["jobs"]["an order's read"] >= 0.05


def test_1603_the_responder_writes_the_line_beside_the_turns(monkeypatch):
    turns, said = heavy.Turns(), []
    monkeypatch.setattr(heavy, "TURNS", turns)
    turns.count.update(taken=2, waited=1, waited_s=1.0, longest_s=1.0)
    with turns.turn("GER's save pass"):
        _burn(0.1)
    Responder._turns_said(SimpleNamespace(tag="GER", _log=said.append))
    assert len(said) == 2 and "heavy turns since the last line" in said[0]
    assert said[1].startswith("responder GER: CPU since the last line: ") and "GER's save pass" in said[1]
