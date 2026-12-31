"""#1272: a save turn that was not given back is taken over, and the take says so.

A holder that gives the turn back clears its line before it lets the lock go, and a process
that is killed cannot. ``save_turn`` read that mark and then asked the system whether the
line's process still runs, and took a yes for a hand-over: "after FRA". The system says yes
for a process that is dead and not collected yet (POSIX, until its parent has waited for it)
and for a number that is another process's by now. macOS showed the first in CI, twice, in
``test_1173_a_holder_process_that_is_killed_frees_the_turn``.

Nothing but the words depends on which it was: a responder reads the save itself whatever its
take says, and nothing a holder read is passed on through the turn (#1272 lists every use).
So what is held to here is that the words are true:

* a line left under a free lock is a takeover whatever the system says of its process, and
  the answer only picks the words;
* "after X" is said only of a turn that X gave back;
* a give that cannot clear its line says so in its own log;
* the moment macOS showed is held open with a real process (POSIX); with the process
  collected first the words are the old ones (test_1173_save_turn.py, on every system);
* the catch-up read's line does not call the turn a country's when its process is gone.

And one of #1268: ``Turn.waiting`` was set before the waiter had read whose line was on the
turn. A holder that gave the turn back in between was "another country" to the waiter, where
a test that had waited for the flag wanted the holder's name. That order is forced here.

None of it is held to how fast this machine is: the waits are on the test's clock, and where
a real process is killed the waiter looks again when the test lets it (``Gate``).
"""

from __future__ import annotations

import errno
import os
import threading

import pytest

import test_1173_save_turn as base
from hoi4_harness import oslock, save_turn
from hoi4_harness.save_turn import Turn
from test_1173_save_turn import CLOCK, HOLDER, MADE, Gate, _child, dies, holder_of, quick, wait_for

turn_file = base.turn_file              # the fixtures of the turn's own tests, under their names
own_globals = base.own_globals
let_go = base.let_go


def asked(dead: set[int], questions: list[int]):
    """What the system says of a process: gone when the test says so. Every question is kept."""

    def alive(pid: int) -> bool:
        questions.append(pid)
        return pid not in dead

    return alive


# --- a line left under a free lock ------------------------------------------------------------------


def test_1272_a_line_left_on_a_free_turn_is_a_takeover_whatever_the_system_says_of_its_process(
        turn_file):
    gone = quick(turn_file, "FRA", 201)
    gone.take()
    said: list[str] = []
    waiter = quick(turn_file, "GER", 202, log=said.append)       # the system: everyone runs
    out: dict = {}
    thread = threading.Thread(target=lambda: out.update(taken=waiter.take()), daemon=True)
    thread.start()
    assert wait_for(lambda: waiter.waiting)              # it has looked: the turn is FRA's
    CLOCK.tick(0.4)
    assert thread.is_alive() and not out                 # FRA has the lock: GER waits

    dies(gone)                                           # killed inside its pass; its number still answers
    thread.join(60)

    taken = out["taken"]
    assert taken.held and taken.waited == pytest.approx(0.4)     # not its bound, which is 60 s
    assert taken.how == "took over from FRA (the turn was not given back)"       # never "after FRA"
    assert said == ["save turn GER: took over from FRA (the turn was not given back); waited 0.4 s"]
    assert holder_of(turn_file)[0] == "202"
    assert waiter.give(taken) is True and holder_of(turn_file) == []


def test_1272_a_take_that_never_waited_tells_a_turn_not_given_back_from_a_free_one(turn_file):
    dead: set[int] = set()
    questions: list[int] = []
    said: list[str] = []

    def turn(tag: str, pid: int) -> Turn:
        return quick(turn_file, tag, pid, alive=asked(dead, questions), log=said.append)

    first = turn("SOV", 301)
    assert first.take().how == "free" and said == []     # nobody's before it: no line, no word
    dies(first)                                          # SOV ends inside its pass

    second = turn("ENG", 302)
    taken = second.take()                                # the lock is free, and SOV's line is on it
    assert taken.held and taken.waited == 0 and second.waiting is False
    assert taken.how == "took over from SOV (the turn was not given back)"
    assert questions == [301]
    dead.add(302)
    dies(second)                                         # ENG ends too, and the system knows it

    third = turn("ITA", 303)
    assert third.take().how == "took over from ENG (its process is gone)"
    assert questions == [301, 302]
    dies(third)                                          # its handle goes, in this very process

    again = third.take()                                 # its own line: the system is not asked
    assert again.how == "took over from ITA (the turn was not given back)"
    assert questions == [301, 302]
    assert said == ["save turn ENG: took over from SOV (the turn was not given back); waited 0.0 s",
                    "save turn ITA: took over from ENG (its process is gone); waited 0.0 s",
                    "save turn ITA: took over from ITA (the turn was not given back); waited 0.0 s"]

    assert third.give(again) is True and holder_of(turn_file) == []
    assert turn("JAP", 304).take().how == "free"         # given back: free, and nothing to say
    assert len(said) == 3 and questions == [301, 302]


def test_1272_a_question_to_the_system_that_breaks_costs_the_words_and_not_the_turn(turn_file):
    gone = quick(turn_file, "FRA", 351)
    gone.take()
    dies(gone)

    def broken(pid: int) -> bool:
        raise RuntimeError("no such question")

    turn = quick(turn_file, "GER", 352, alive=broken)
    taken = turn.take()
    assert taken.held and taken.how == "took over from FRA (the turn was not given back)"
    assert holder_of(turn_file)[0] == "352"
    assert turn.give(taken) is True and holder_of(turn_file) == []


def test_1272_after_is_said_only_of_a_turn_that_was_given_back(turn_file):
    dead: set[int] = set()
    said: list[str] = []
    first = quick(turn_file, "GER", 401)
    held = first.take()
    waiter = quick(turn_file, "FRA", 402, alive=lambda pid: pid not in dead, log=said.append)
    out: dict = {}
    thread = threading.Thread(target=lambda: out.update(taken=waiter.take()), daemon=True)
    thread.start()
    assert wait_for(lambda: waiter.waiting)              # it has looked, and read GER's line

    dead.add(401)                                        # GER's process will be gone by the take,
    first.give(held)                                     # but it gave the turn back first: no line
    thread.join(60)

    assert out["taken"].held and out["taken"].how == "after GER"
    assert said == []                                    # a hand-over: nothing to say of it


def test_1272_a_waiter_is_waiting_only_once_it_has_read_whose_line_is_on_the_turn(turn_file,
                                                                                   monkeypatch):
    """#1268, with the order forced. The waiter finds the lock taken; before it has read the
    line, the holder gives the turn back. It never saw whose turn it was, and says "after
    another country", which is true. ``waiting`` was True by then, so a test that waited for
    the flag and then let the holder go could meet this order (macOS did, once) and read
    "another country" where it wanted "FRA". The flag is set after the line was read now: a
    waiter that is ``waiting`` knows whom it waits behind, if the line could be read at all."""
    first = quick(turn_file, "FRA", 501)
    held = first.take()
    waiter = quick(turn_file, "SWE", 502, sleep=CLOCK.sleep)
    flag: list[bool] = []
    read = save_turn._read

    def read_after_the_give(fd):
        if not flag:                                     # the waiter's first look: the lock was FRA's
            flag.append(waiter.waiting)
            first.give(held)                             # ... and FRA is done before its line is read
        return read(fd)

    monkeypatch.setattr(save_turn, "_read", read_after_the_give)
    taken = waiter.take()                                # in this thread: its pauses are the clock's
    monkeypatch.setattr(save_turn, "_read", read)

    assert flag == [False]                               # not waiting yet: it had not read the line
    assert taken.held and taken.how == "after another country"
    assert taken.waited == pytest.approx(0.01)           # one pause of its own
    assert waiter.waiting is False and holder_of(turn_file)[0] == "502"


def test_1272_a_give_that_cannot_clear_its_line_says_so_and_the_next_take_is_a_takeover(
        turn_file, monkeypatch):
    said: list[str] = []
    first = quick(turn_file, "GER", 601, log=said.append)
    held = first.take()
    write = save_turn._write

    def no_clearing(fd, text):
        if not text:
            raise OSError(errno.EIO, "the disk says no")
        write(fd, text)

    monkeypatch.setattr(save_turn, "_write", no_clearing)
    assert first.give(held) is True                      # given back all the same: the lock is free
    assert said == ["save turn GER: its line could not be cleared as it gave the turn back (OSError)"]
    assert holder_of(turn_file)[:2] == ["601", "GER"]    # its line, still there

    other = quick(turn_file, "FRA", 602, log=said.append)
    taken = other.take()
    assert taken.held and taken.how == "took over from GER (the turn was not given back)"
    assert said[1:] == ["save turn FRA: took over from GER (the turn was not given back); waited 0.0 s"]
    monkeypatch.setattr(save_turn, "_write", write)
    assert other.give(taken) is True and holder_of(turn_file) == []


# --- a real process, killed -----------------------------------------------------------------------


@pytest.mark.skipif(os.name == "nt", reason="Windows keeps no dead process whose number still answers")
def test_1272_a_killed_holder_that_is_not_collected_yet_is_taken_over_too(turn_file):
    """What macOS showed in CI, held open. The lock of a killed process goes while it is torn
    down, and until its parent has collected it the system still answers for its number. A
    waiter that looked in that moment said "after FRA", as if FRA had handed the turn over.

    Here the holder is killed and not collected, the test sees its lock go, and only then lets
    the waiter look. The take is a takeover all the same, by the line that was left; that the
    process still answers picks the words."""
    from hoi4_harness.clock import _pid_alive

    proc = _child(HOLDER, str(turn_file))
    out: dict = {}
    said: list[str] = []
    gate = Gate()
    thread = None
    try:
        assert proc.stdout.readline().strip() == b"held"
        waiter = Turn(turn_file, "GER", wait_s=120, poll_s=0.02, sleep=gate.sleep, log=said.append)
        MADE.append(waiter)
        thread = threading.Thread(target=lambda: out.update(taken=waiter.take()), daemon=True)
        thread.start()
        assert wait_for(lambda: waiter.waiting)          # it has looked: the turn is the child's
        assert holder_of(turn_file)[:2] == [str(proc.pid), "FRA"]

        proc.kill()                                      # killed, and nobody collects it
        probe = oslock.open_file(turn_file)
        try:
            assert wait_for(lambda: oslock.try_lock(probe))      # its lock is gone: it is dead
            oslock.unlock(probe)
        finally:
            os.close(probe)
        assert proc.returncode is None and _pid_alive(proc.pid)  # and its number still answers
        assert holder_of(turn_file)[:2] == [str(proc.pid), "FRA"]        # its line is where it left it
        gate.open.set()                                  # now the waiter looks again
        thread.join(30)

        taken = out["taken"]
        assert taken.held
        assert taken.how == "took over from FRA (the turn was not given back)"   # it said "after FRA"
        assert said == [f"save turn GER: {taken.how}; waited {taken.waited:.1f} s"]
        assert holder_of(turn_file)[0] == str(os.getpid())
        waiter.give(taken)
        assert holder_of(turn_file) == []
    finally:
        gate.open.set()
        if proc.poll() is None:
            proc.kill()
        proc.communicate()
        if thread is not None:
            thread.join(30)


# --- the catch-up read's line -----------------------------------------------------------------------


def test_1272_whose_turn_the_file_says_it_is_for_a_line_of_the_log(turn_file):
    def runs(pid: int) -> bool:
        return pid != 702

    def broken(pid: int) -> bool:
        raise RuntimeError("no such question")

    assert save_turn.whose(turn_file, alive=runs) == "nobody's"          # no file yet
    mine = quick(turn_file, "SWE", os.getpid())
    held = mine.take()
    assert save_turn.whose(turn_file, alive=runs) == "its own"
    mine.give(held)
    assert save_turn.whose(turn_file, alive=runs) == "nobody's"          # given back: no line

    other = quick(turn_file, "FRA", 701)
    other.take()
    assert save_turn.whose(turn_file, alive=runs) == "FRA's"
    dies(other)                                          # read without the lock: while FRA's number
    assert save_turn.whose(turn_file, alive=runs) == "FRA's"             # answers, its line stands

    gone = quick(turn_file, "ITA", 702)
    gone.take()
    dies(gone)                                           # ITA's process is gone, its line is left
    assert (save_turn.whose(turn_file, alive=runs)
            == "nobody's (ITA's process is gone and its line is still there)")
    assert save_turn.whose(turn_file, alive=broken) == "ITA's"           # not known: the line stands
