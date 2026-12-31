"""#1173 (a): the responders of a session read a new save one at a time.

In the V1-B soak every one of four responders read each autosave at once: 47 to 78 s a pass,
on every core, with the game beside them on one. ``save_turn.Turn`` is a lock on a file in the
session's folder, taken through the operating system; ``WorldWatch``'s thread takes it before
it reads a new save and gives it back after the pass and its screens.

What these tests hold it to:

* one holder at a time, among threads and among real processes, and every waiter gets it;
* every wait ends: a holder whose process is gone has let the turn go (no bound to wait for),
  one that is alive and stuck is waited for up to the bound and no longer, one that has had
  the turn too long is not waited for at all, and four waiters behind a stuck holder all read;
* the wait is the watch thread's own: while it waits the watch answers from the picture it
  holds, a responder's tick goes on and a line from the person is answered;
* nothing but the watch's thread takes a turn, a poll with no new save asks for none, and the
  turn is given back whatever the pass does.

None of it is held to how fast this machine is:

* a turn counts its wait on the test's clock (``Clock``), which stands still until the test
  moves it on. "Waited 0.4 s" is what the test made pass, and a wait reaches its bound when
  the test says the bound is over;
* where a test needs a waiter to be waiting before it goes on, it asks the turn (``waiting``:
  it has looked, and the turn was another's);
* where it is about what one poll of the watch does, it makes that poll itself (``_poll``).

Sleeps stood in those places once. On a PC with every core busy a waiter's thread had not
looked yet when the sleep ended, found the turn free afterwards, and the test said "free"
where it wanted "after FRA". And a save put into the folder between a poll's two looks was
read with no turn asked for, which was the watch's fault and not the test's: see
``test_1173_a_save_that_is_there_only_at_a_polls_second_look_waits_for_the_poll_that_asks``.
"""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import fog, oslock, save_turn, world_public
from hoi4_harness.save_turn import Turn
from hoi4_harness.world_public import WorldWatch
from test_world_file import game as world_game
from test_world_file import with_ledger
from test_world_full import full_save

game = world_game  # the fixture, under its own name

SRC = str(Path(save_turn.__file__).resolve().parent.parent)
MADE: list[Turn] = []


class Clock:
    """The seconds a turn counts its wait in. They stand still until the test moves them on:
    ``tick`` does, and ``sleep`` is a waiter's pause that passes them without pausing (for a
    wait that is to reach its bound in the test's own thread)."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def tick(self, seconds: float) -> None:
        self.now += seconds

    def sleep(self, seconds: float) -> None:
        self.now += seconds


CLOCK = Clock()


def everyone_runs(pid: int) -> bool:
    return True


def quick(path, tag, pid, **kw) -> Turn:
    """A turn on the test's clock that looks again every 10 ms. Whatever it still holds when
    its test ends is let go then (``let_go``)."""
    kw.setdefault("alive", everyone_runs)
    kw.setdefault("wait_s", 60.0)
    kw.setdefault("clock", CLOCK)
    turn = Turn(path, tag, pid=pid, poll_s=0.01, **kw)
    MADE.append(turn)
    return turn


def dies(turn: Turn) -> None:
    """The holder's process ends without a word: the system closes its handles, and with them
    the lock goes. Its line stays in the file."""
    fd, turn._fd = turn._fd, None
    os.close(fd)


def wait_for(pred, timeout: float = 60.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return bool(pred())


class Gate:
    """A waiter's pause between two looks that lasts until the test opens it. With it the
    test, and not this machine's speed, decides what the waiter finds when it looks again."""

    def __init__(self) -> None:
        self.open = threading.Event()

    def sleep(self, seconds: float) -> None:
        self.open.wait(120)
        time.sleep(seconds)


def holder_of(path: Path) -> list[str]:
    """The words of the holder's line: its process id, its country, when it took the turn.
    [] when the turn is nobody's."""
    return path.read_text(encoding="ascii").split()


@pytest.fixture
def turn_file(tmp_path):
    return tmp_path / save_turn.FILE


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    """What a save read publishes is process-wide (the ledger, the names): a test's own. And
    the turns are on, whatever this machine's environment says."""
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})
    monkeypatch.delenv(save_turn.WAIT_ENV, raising=False)
    CLOCK.now = 1000.0


@pytest.fixture(autouse=True)
def let_go():
    yield
    while MADE:
        MADE.pop()._release()


# --- the turn itself --------------------------------------------------------------------------------


def test_1173_a_free_turn_is_taken_at_once_and_given_back(turn_file):
    turn = quick(turn_file, "ger", 101)

    taken = turn.take()

    assert taken.held and taken.how == "free" and taken.waited == 0
    assert holder_of(turn_file)[:2] == ["101", "GER"]
    named = save_turn.holder(turn_file)
    assert (named.pid, named.tag) == (101, "GER") and abs(named.since - time.time()) < 30
    assert turn.last is taken
    assert turn.give(taken) is True
    assert holder_of(turn_file) == [] and save_turn.holder(turn_file) is None       # nobody's
    assert turn.give(taken) is True                      # twice is one time too many, and harmless
    again = quick(turn_file, "FRA", 102).take()
    assert again.held and again.how == "free"            # and free for the next one


def test_1173_a_second_responder_waits_for_the_first_and_reads_after_it(turn_file):
    first = quick(turn_file, "GER", 101)
    held = first.take()
    second = quick(turn_file, "FRA", 102)
    out: dict = {}
    thread = threading.Thread(target=lambda: out.update(taken=second.take()), daemon=True)
    thread.start()
    assert wait_for(lambda: second.waiting)              # it has looked: the turn is GER's
    CLOCK.tick(0.4)
    assert thread.is_alive() and not out                 # and it goes on waiting
    assert holder_of(turn_file)[0] == "101"

    first.give(held)
    thread.join(60)

    taken = out["taken"]
    assert taken.held and taken.waited == pytest.approx(0.4) and taken.how == "after GER"
    assert second.waiting is False                       # the wait is over
    assert holder_of(turn_file)[0] == "102"
    second.give(taken)
    assert holder_of(turn_file) == []


def test_1173_a_turn_says_when_it_is_waiting_behind_another(turn_file):
    """``waiting``: the take has looked and the turn was another's. True from that look until
    the take ends, however it ends, and at no other time."""
    first = quick(turn_file, "GER", 101)
    assert first.waiting is False
    held = first.take()
    assert first.waiting is False                        # a free turn is taken without a wait
    second = quick(turn_file, "FRA", 102)
    out: dict = {}
    thread = threading.Thread(target=lambda: out.update(taken=second.take()), daemon=True)
    thread.start()

    assert wait_for(lambda: second.waiting)
    assert not out and first.waiting is False            # the one that waits, not the one that holds

    first.give(held)
    thread.join(60)
    assert out["taken"].held and out["taken"].how == "after GER"
    assert second.waiting is False                       # it has the turn: no longer waiting

    seen: list[bool] = []
    bounded = quick(turn_file, "SOV", 103, wait_s=0.2)
    bounded._sleep = lambda seconds: (seen.append(bounded.waiting), CLOCK.sleep(seconds))
    assert bounded.take().how.startswith("went ahead: FRA still held the turn")
    assert seen and all(seen) and bounded.waiting is False       # while it waited, and not after
    stop = threading.Event()
    stop.set()
    stopped = quick(turn_file, "ENG", 104)
    assert stopped.take(stop).how == "stopped" and stopped.waiting is False
    off = quick(turn_file, "ITA", 105, wait_s=0)
    assert off.take().how == "off" and off.waiting is False
    nowhere = quick(turn_file.parent / "no such folder" / save_turn.FILE, "ROM", 106)
    assert nowhere.take().how.startswith("no turn (") and nowhere.waiting is False


def test_1173_four_waiters_each_get_the_turn_one_at_a_time(turn_file):
    holder = quick(turn_file, "GER", 1)
    first = holder.take()
    seen = {"inside": 0, "most": 0}
    got: list[tuple[str, bool]] = []
    lock = threading.Lock()

    turns = [quick(turn_file, tag, 100 + n) for n, tag in enumerate(("FRA", "SOV", "ENG", "ITA"))]

    def responder(turn: Turn) -> None:
        taken = turn.take()
        with lock:
            seen["inside"] += 1
            seen["most"] = max(seen["most"], seen["inside"])
            got.append((turn.tag, taken.held))
        time.sleep(0.05)                                 # its save pass
        with lock:
            seen["inside"] -= 1
        turn.give(taken)

    threads = [threading.Thread(target=responder, args=(turn,), daemon=True) for turn in turns]
    for thread in threads:
        thread.start()
    assert wait_for(lambda: all(turn.waiting for turn in turns))     # each has looked: GER's
    assert got == []                                     # all four wait while GER reads

    holder.give(first)
    for thread in threads:
        thread.join(60)

    assert not any(t.is_alive() for t in threads)
    assert seen["most"] == 1                             # never two inside a pass
    assert sorted(got) == [("ENG", True), ("FRA", True), ("ITA", True), ("SOV", True)]
    assert holder_of(turn_file) == []


def test_1173_many_waiters_many_times_and_never_two_inside(turn_file):
    """Eight waiters, each for five passes, with no pause between a give and the next take:
    the place where a lock made of files let two in."""
    seen = {"inside": 0, "most": 0, "passes": 0}
    lock = threading.Lock()

    def responder(pid: int, tag: str) -> None:
        turn = quick(turn_file, tag, pid)
        for _ in range(5):
            taken = turn.take()
            assert taken.held
            with lock:
                seen["inside"] += 1
                seen["most"] = max(seen["most"], seen["inside"])
                seen["passes"] += 1
            time.sleep(0.002)
            with lock:
                seen["inside"] -= 1
            turn.give(taken)

    threads = [threading.Thread(target=responder, args=(900 + n, f"T{n}"), daemon=True)
               for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    assert not any(t.is_alive() for t in threads)
    assert seen == {"inside": 0, "most": 1, "passes": 40}
    assert holder_of(turn_file) == [] and turn_file.stat().st_size == save_turn.LINE


WAITER = """
import sys, time
from pathlib import Path
from hoi4_harness.save_turn import Turn

path, tag, marks = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
turn = Turn(path, tag, wait_s=120, poll_s=0.02)
for _ in range(int(sys.argv[4])):
    taken = turn.take()
    with marks.open("a", encoding="utf-8") as out:
        out.write(f"{tag} in {time.time():.6f} {int(taken.held)}\\n")
    time.sleep(float(sys.argv[5]))
    with marks.open("a", encoding="utf-8") as out:
        out.write(f"{tag} out {time.time():.6f} {int(taken.held)}\\n")
    turn.give(taken)
"""


def _child(code: str, *args: str) -> subprocess.Popen:
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(
        [SRC, os.environ.get("PYTHONPATH", "")]).strip(os.pathsep))
    return subprocess.Popen([sys.executable, "-c", code, *args], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def passes_of(marks: Path) -> list[tuple[float, float, str]]:
    """``(in, out, tag)`` of every pass the marks file has, in the order they began; every one
    of them held the turn."""
    rows = [line.split() for line in marks.read_text(encoding="utf-8").splitlines()]
    assert rows and all(row[3] == "1" for row in rows)                  # each one held the turn
    began: dict[str, float] = {}
    out = []
    for tag, what, stamp, _held in rows:
        if what == "in":
            began[tag] = float(stamp)
        else:
            out.append((began.pop(tag), float(stamp), tag))
    assert not began
    return sorted(out)


@pytest.mark.parametrize("times, pass_s", [(1, 0.3), (6, 0.01)])
def test_1173_four_processes_read_one_after_another(turn_file, tmp_path, times, pass_s):
    marks = tmp_path / "marks.txt"
    procs = [_child(WAITER, str(turn_file), tag, str(marks), str(times), str(pass_s))
             for tag in ("GER", "FRA", "SOV", "ENG")]
    try:
        for proc in procs:
            _out, err = proc.communicate(timeout=180)
            assert proc.returncode == 0, err.decode("utf-8", "replace")[-800:]
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()

    passes = passes_of(marks)
    assert len(passes) == 4 * times
    for before, after in zip(passes, passes[1:], strict=False):
        assert before[1] <= after[0], passes                            # no two passes overlap
    assert holder_of(turn_file) == []


def test_1173_a_take_that_was_never_given_back_goes_when_the_next_one_begins(turn_file):
    turn = quick(turn_file, "GER", 101)
    first = turn.take()
    second = turn.take()                                 # the pass before never gave its turn back

    assert second.held and second.waited == 0            # it did not wait for itself
    assert turn.give(first) is True                      # the old take's: nothing of it is left
    other = quick(turn_file, "FRA", 102, wait_s=0.2, sleep=CLOCK.sleep).take()
    assert not other.held                                # the turn is still GER's, by its second take
    assert turn.give(second) is True
    assert quick(turn_file, "FRA", 103).take().held


@pytest.mark.skipif(os.name != "nt", reason="the byte lock of msvcrt.locking is Windows's")
def test_1173_on_windows_the_holders_line_is_read_while_the_turn_is_held(turn_file):
    """A locked byte cannot be read by another handle on Windows, so the lock is on one far
    past the line, and the file never grows to it."""
    turn = quick(turn_file, "GER", 101)
    taken = turn.take()
    raw = turn_file.read_bytes()
    assert len(raw) == save_turn.LINE and raw.startswith(b"101 GER ") and raw.endswith(b"\n")
    with pytest.raises(OSError) as refused:              # the lock itself is the system's
        import msvcrt

        fd = os.open(turn_file, os.O_RDWR | os.O_BINARY)
        try:
            os.lseek(fd, oslock.LOCK_AT, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        finally:
            os.close(fd)
    assert refused.value.errno == errno.EACCES
    turn.give(taken)
    assert turn_file.stat().st_size == save_turn.LINE


def test_1173_the_systems_lock_is_one_handles_at_a_time_and_goes_with_the_handle(turn_file):
    """oslock: a second handle is refused while the first has the lock, in this process as in
    another; unlock frees it, and so does closing the handle without unlocking. The handle's
    position is the caller's: a write after the lock lands at the file's head, not a gigabyte
    in, where the locked byte is on Windows."""
    first, second = oslock.open_file(turn_file), oslock.open_file(turn_file)
    try:
        assert oslock.try_lock(first) is True
        assert oslock.try_lock(second) is False
        assert oslock.try_lock(second) is False          # asking again changes nothing
        assert os.lseek(first, 0, os.SEEK_CUR) == 0 and os.lseek(second, 0, os.SEEK_CUR) == 0
        os.write(first, b"the holder's own bytes")       # what is in the file is the caller's
        assert turn_file.stat().st_size == 22
        assert turn_file.read_bytes() == b"the holder's own bytes"   # readable while it is held

        oslock.unlock(first)
        assert os.lseek(first, 0, os.SEEK_CUR) == 22
        assert oslock.try_lock(second) is True
        assert oslock.try_lock(first) is False
    finally:
        os.close(second)                                 # closed while it holds: the lock goes
    try:
        assert oslock.try_lock(first) is True
        oslock.unlock(first)
    finally:
        os.close(first)
    assert turn_file.read_bytes() == b"the holder's own bytes"   # the file stays, never longer


# --- every wait ends ---------------------------------------------------------------------------------


def test_1173_a_turn_whose_holder_is_gone_is_taken_over_without_the_bound(turn_file):
    dead: set[int] = set()

    def alive(pid: int) -> bool:
        return pid not in dead

    gone = quick(turn_file, "FRA", 201)
    gone.take()
    said: list[str] = []
    waiter = quick(turn_file, "GER", 202, alive=alive, log=said.append)
    out: dict = {}
    thread = threading.Thread(target=lambda: out.update(taken=waiter.take()), daemon=True)
    thread.start()
    assert wait_for(lambda: waiter.waiting)              # it has looked: the turn is FRA's
    CLOCK.tick(0.4)
    assert thread.is_alive() and not out                 # FRA runs: GER waits

    dead.add(201)
    dies(gone)                                           # FRA's process ends, its turn not given back
    thread.join(60)

    taken = out["taken"]
    assert taken.held and taken.waited == pytest.approx(0.4)     # not its bound, which is 60 s
    assert taken.how == "took over from FRA (its process is gone)"
    assert said == ["save turn GER: took over from FRA (its process is gone); waited 0.4 s"]
    assert holder_of(turn_file)[0] == "202"
    assert waiter.give(taken) is True and holder_of(turn_file) == []


HOLDER = """
import sys, time
from pathlib import Path
from hoi4_harness.save_turn import Turn

taken = Turn(Path(sys.argv[1]), "FRA").take()
print("held" if taken.held else "not held", flush=True)
time.sleep(300)
"""


def test_1173_a_holder_process_that_is_killed_frees_the_turn(turn_file):
    """The holder is a real process, and it is the system that lets its lock go: the waiter
    has the turn at its next look, with its bound of 120 s far away, and takes it over.

    The waiter looks again when the test lets it (``Gate``): after the killed process was
    collected, so that what the system says of it is settled, and it is gone. This test let
    the waiter look on its own once, every 20 ms, and asked for these same words. On macOS
    the waiter was there first, twice: the lock of a killed process goes while it is torn
    down, and until its parent (this test) has collected it the system still answers for its
    number. That moment has a test of its own, which holds it open:
    ``test_1272_a_killed_holder_that_is_not_collected_yet_is_taken_over_too``."""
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
        assert thread.is_alive() and not out             # the holder runs: the waiter waits
        assert holder_of(turn_file)[:2] == [str(proc.pid), "FRA"]

        proc.kill()
        proc.wait(30)                                    # dead, and collected
        gate.open.set()                                  # now the waiter looks again
        thread.join(30)

        taken = out["taken"]
        assert taken.held                                # the turn, and not a read at its bound
        assert taken.how == "took over from FRA (its process is gone)"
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


def test_1173_a_holder_that_is_alive_but_stuck_is_waited_for_up_to_the_bound_and_no_longer(turn_file):
    stuck = quick(turn_file, "FRA", 301)
    stuck.take()                                         # alive, and it never gives the turn back
    said: list[str] = []
    waiter = quick(turn_file, "GER", 302, wait_s=0.5, log=said.append, sleep=CLOCK.sleep)

    began = CLOCK.now
    taken = waiter.take()
    took = CLOCK.now - began

    # a look every 10 ms until the bound was over, and not one more
    assert not taken.held and 0.5 <= took < 0.53 and 0.5 <= taken.waited < 0.53
    assert taken.how.startswith("went ahead: FRA still held the turn after")
    assert len(said) == 1 and "went ahead: FRA still held the turn" in said[0]
    assert "read beside it" in said[0]
    assert holder_of(turn_file)[0] == "301"              # the turn is still FRA's
    assert waiter.give(taken) is True                    # nothing of GER's to give back
    assert holder_of(turn_file)[0] == "301"


def test_1173_four_waiters_behind_a_stuck_holder_all_read_after_the_bound(turn_file):
    quick(turn_file, "FRA", 401).take()
    got: list = []

    def responder(pid: int, tag: str) -> None:
        got.append(quick(turn_file, tag, pid, wait_s=0.5, sleep=CLOCK.sleep).take())

    threads = [threading.Thread(target=responder, args=(410 + n, tag), daemon=True)
               for n, tag in enumerate(("GER", "SOV", "ENG", "ITA"))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    assert len(got) == 4                                 # every one of them read
    # each waited its own bound, 0.5 s, and not the 60 s (the four pass one clock between them)
    assert all(not t.held and t.how.startswith("went ahead") and 0.5 <= t.waited < 5 for t in got)
    assert holder_of(turn_file)[0] == "401"


def long_ago(turn_file, pid: int, tag: str) -> None:
    """The holder's line as if it had taken the turn half a minute longer ago than any pass
    is worth (the lock is on another byte: the line can be written beside it)."""
    fd = os.open(turn_file, os.O_RDWR | getattr(os, "O_BINARY", 0))
    try:
        save_turn._write(fd, f"{pid} {tag} {time.time() - save_turn.HOLD_S - 30:.3f}")
    finally:
        os.close(fd)


def test_1173_a_holder_that_has_had_the_turn_too_long_is_not_waited_for(turn_file):
    stuck = quick(turn_file, "FRA", 501)
    first = stuck.take()
    long_ago(turn_file, 501, "FRA")
    said: list[str] = []
    waiter = quick(turn_file, "GER", 502, log=said.append, sleep=CLOCK.sleep)

    taken = waiter.take()

    # the same holder at two looks, 10 ms apart: that is all the wait there is (the bound is 60 s)
    assert not taken.held and taken.waited == pytest.approx(0.01)
    assert taken.how.startswith("went ahead: FRA has had the turn for 1")
    assert len(said) == 1 and said[0].endswith("; this save is read beside it")
    assert holder_of(turn_file)[0] == "501"              # it is still FRA's
    # the stuck one lets go at last: the turns are taken again
    assert stuck.give(first) is True
    again = waiter.take()
    assert again.held and again.how == "free"
    assert waiter.give(again) is True and holder_of(turn_file) == []


def test_1173_four_waiters_behind_a_holder_stuck_for_long_all_read_at_once(turn_file):
    quick(turn_file, "FRA", 551).take()
    long_ago(turn_file, 551, "FRA")
    got: list = []

    def responder(pid: int, tag: str) -> None:
        got.append(quick(turn_file, tag, pid, sleep=CLOCK.sleep).take())

    threads = [threading.Thread(target=responder, args=(560 + n, tag), daemon=True)
               for n, tag in enumerate(("GER", "SOV", "ENG", "ITA"))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)

    assert len(got) == 4
    # two looks each, 10 ms apart on the one clock the four pass: none of them waited its 60 s
    assert all(not t.held and "has had the turn for" in t.how and 0.009 < t.waited < 1 for t in got)


def test_1173_of_several_waiters_only_one_at_a_time_follows_a_dead_holder(turn_file):
    gone = quick(turn_file, "FRA", 601)
    gone.take()
    seen = {"inside": 0, "most": 0, "held": 0}
    how: list[str] = []
    lock = threading.Lock()

    turns = [quick(turn_file, tag, 610 + n, alive=lambda pid: pid != 601)
             for n, tag in enumerate(("GER", "SOV", "ENG", "ITA"))]

    def responder(turn: Turn) -> None:
        taken = turn.take()
        with lock:
            seen["inside"] += 1
            seen["most"] = max(seen["most"], seen["inside"])
            seen["held"] += int(taken.held)
            how.append(taken.how)
        time.sleep(0.05)
        with lock:
            seen["inside"] -= 1
        turn.give(taken)

    threads = [threading.Thread(target=responder, args=(turn,), daemon=True) for turn in turns]
    for thread in threads:
        thread.start()
    assert wait_for(lambda: all(turn.waiting for turn in turns))     # each has looked: FRA's
    assert seen["held"] == 0                             # FRA has the lock: all four wait
    dies(gone)
    for thread in threads:
        thread.join(30)

    assert seen == {"inside": 0, "most": 1, "held": 4}
    assert how[0] == "took over from FRA (its process is gone)"          # the first one after it
    assert all(text.startswith("after ") for text in how[1:])           # the rest, each in its turn
    assert holder_of(turn_file) == []


def test_1173_a_waiter_that_is_stopped_leaves_at_once(turn_file):
    quick(turn_file, "FRA", 701).take()
    stop = threading.Event()
    out: dict = {}
    waiter = quick(turn_file, "GER", 702)
    thread = threading.Thread(target=lambda: out.update(taken=waiter.take(stop)), daemon=True)
    thread.start()
    assert wait_for(lambda: waiter.waiting)              # it has looked: the turn is FRA's
    assert thread.is_alive()

    stop.set()
    thread.join(10)

    assert not thread.is_alive()
    assert not out["taken"].held and out["taken"].how == "stopped"
    assert holder_of(turn_file)[0] == "701"


def test_1173_the_turns_can_be_turned_off_and_the_bound_set(turn_file, monkeypatch):
    assert save_turn.wait_s() == save_turn.WAIT_S == 60.0
    monkeypatch.setenv(save_turn.WAIT_ENV, "12.5")
    assert save_turn.wait_s() == 12.5
    monkeypatch.setenv(save_turn.WAIT_ENV, "not a number")
    assert save_turn.wait_s() == save_turn.WAIT_S
    monkeypatch.setenv(save_turn.WAIT_ENV, "0")
    assert save_turn.wait_s() == 0.0

    taken = Turn(turn_file, "GER").take()                # the bound is the environment's

    assert not taken.held and taken.how == "off" and taken.waited == 0.0
    assert not turn_file.exists()


def test_1173_a_folder_that_is_not_there_costs_the_turn_and_nothing_else(tmp_path):
    said: list[str] = []
    turn = quick(tmp_path / "no such folder" / save_turn.FILE, "GER", 801, log=said.append,
                 sleep=lambda seconds: pytest.fail("it waited for a turn it could not ask for"))

    taken = turn.take()

    assert not taken.held and taken.how.startswith("no turn (") and taken.waited == 0
    assert said and said[0].startswith("save turn GER: no turn (")
    assert turn.give(taken) is True


def test_1173_a_folder_that_keeps_no_locks_costs_the_turn_at_once_and_not_the_bound(turn_file,
                                                                                    monkeypatch):
    """An error that is not "another has it" (a share that has no locks) must not read as a
    holder to wait 60 s for, save after save."""
    def no_locks(fd: int) -> bool:
        raise OSError(errno.ENOLCK, "no locks available")

    said: list[str] = []
    turn = quick(turn_file, "GER", 802, log=said.append,
                 sleep=lambda seconds: pytest.fail("it waited for a holder that is not there"))
    with monkeypatch.context() as patched:
        patched.setattr(save_turn, "_lock", no_locks)

        taken = turn.take()

        assert not taken.held and taken.how.startswith("no turn (OSError")
        assert taken.waited == 0                         # at once: not one pause, let alone the bound
        assert len(said) == 1 and turn._fd is None
    assert quick(turn_file, "GER", 803).take().held      # and the turn itself was never taken


# --- the save watch ---------------------------------------------------------------------------------


def aged(game, seconds: float = 300.0) -> None:
    """The save in the folder was finished long ago (a poll leaves a save alone for 5 s)."""
    path = game["saves"] / "autosave.hoi4"
    then = time.time() - seconds
    os.utime(path, (then, then))


def next_save(game, day: str = "1936.4.1.12", seconds: float = 60.0) -> None:
    """The game finished the next autosave a minute ago: a later date, a later file. It comes
    into the folder whole and already that old (made beside the folder, then moved in), so no
    look of a watch finds it half written, or a moment old and then a minute old."""
    path = game["saves"] / "autosave.hoi4"
    made = game["saves"].parent / "the next save"
    made.write_text(with_ledger(full_save(date=day)), encoding="utf-8")
    then = time.time() - seconds
    os.utime(made, (then, then))
    for _ in range(500):                                 # (Windows: not while a reader has it open)
        try:
            os.replace(made, path)
            return
        except PermissionError:
            time.sleep(0.01)
    os.replace(made, path)


class Polling:
    """A watch's thread, as ``start`` runs it, ended with the test."""

    def __init__(self, watch):
        self.watch = watch
        watch.poll = 0.05
        self.thread = threading.Thread(target=watch._run, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.watch.stop()
        self.thread.join(60)
        assert not self.thread.is_alive()


def read_once(game) -> WorldWatch:
    aged(game)
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0)                 # the first read
    return watch


def test_1173_the_watch_waits_for_its_turn_in_its_own_thread_and_reads_when_it_comes(game, turn_file):
    watch = read_once(game)
    assert not turn_file.exists() and watch.pass_turn is None    # the first read took no turn
    other = quick(turn_file, "FRA", 4242)
    held = other.take()                                  # another responder is reading
    watch.turn = quick(turn_file, "SWE", os.getpid())
    old_text, old_key, old_pass = watch.text, watch.save_key, watch.last_pass
    next_save(game)
    polling = Polling(watch)
    try:
        assert wait_for(lambda: watch.turn.waiting)      # its thread has looked: the turn is FRA's
        CLOCK.tick(0.55)
        # waiting: nothing of the new save is read, and nothing of the watch is held
        assert watch.save_key == old_key and watch.text == old_text
        assert watch.reading is None and watch.polling is True
        assert watch._lock.acquire(timeout=2)
        watch._lock.release()
        assert watch.news() == []
        assert "error" not in watch.query("public", None)        # a look answers from the save held
        assert holder_of(turn_file)[0] == "4242"

        other.give(held)

        assert wait_for(lambda: watch.last_pass != old_pass)     # the pass, to its end
        assert watch.save_key != old_key and watch.last_pass[0].startswith("1936.4.1")
        taken = watch.last_turn
        assert taken.how == "after FRA" and taken.waited == pytest.approx(0.55)
        assert watch.pass_turn is taken                  # the turn the save line gives that pass
        assert wait_for(lambda: holder_of(turn_file) == [])      # given back after the screens
        assert watch.error is None
    finally:
        polling.close()


def test_1173_a_watch_reads_anyway_once_its_wait_is_over(game, turn_file):
    watch = read_once(game)
    quick(turn_file, "FRA", 4242).take()                 # alive, and it never gives the turn back
    said: list[str] = []
    watch.turn = quick(turn_file, "SWE", os.getpid(), wait_s=0.5, log=said.append)
    old_key, old_pass = watch.save_key, watch.last_pass
    next_save(game)
    polling = Polling(watch)
    try:
        assert wait_for(lambda: watch.turn.waiting)
        assert watch.save_key == old_key and watch.last_pass == old_pass    # it waits: no time passed
        CLOCK.tick(0.5)                                  # its bound is over

        assert wait_for(lambda: watch.last_pass != old_pass)
        assert watch.save_key != old_key and watch.last_pass[0].startswith("1936.4.1")
        assert not watch.last_turn.held and watch.last_turn.how.startswith("went ahead: FRA")
        assert watch.last_turn.waited == pytest.approx(0.5)
        assert watch.pass_turn is watch.last_turn        # read beside FRA, and its line says so
        assert said and "went ahead" in said[0]
        assert holder_of(turn_file)[0] == "4242"         # FRA's turn was left alone
    finally:
        polling.close()


def test_1173_a_watch_that_is_stopped_while_it_waits_for_its_turn_reads_no_save(game, turn_file):
    """A responder that is closing must not start a save pass of tens of seconds on its way
    out: the wait ends at once and the save is left unread."""
    watch = read_once(game)
    quick(turn_file, "FRA", 4242).take()                 # another responder is reading, for long
    watch.turn = turn = quick(turn_file, "SWE", os.getpid(), wait_s=600.0)
    old_text, old_key, old_pass = watch.text, watch.save_key, watch.last_pass
    next_save(game)
    polling = Polling(watch)
    try:
        assert wait_for(lambda: turn.waiting)            # the watch's thread is waiting for its turn
        assert watch.last_turn is None and holder_of(turn_file)[0] == "4242"
    finally:
        polling.close()                                  # stop: the thread ends (close holds it to that)
    assert watch.last_turn.how == "stopped" and not watch.last_turn.held
    assert watch.last_turn.waited == 0                   # not one second of its bound had passed
    assert watch.save_key == old_key and watch.text == old_text and watch.reading is None
    assert watch.last_pass == old_pass and watch.pass_turn is None
    assert holder_of(turn_file)[0] == "4242"


class Spy:
    """A turn that counts its asks."""

    def __init__(self):
        self.takes, self.gives = 0, 0

    def take(self, stop=None):
        self.takes += 1
        return save_turn.Taken(True, 0.0, "free", "spy")

    def give(self, taken=None) -> bool:
        self.gives += 1
        return True


def test_1173_only_the_watch_thread_takes_a_turn_and_only_for_a_new_save(game):
    """(Its polls are made here, one by one: what a poll does is not a matter of when.)"""
    aged(game)
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    watch.turn = spy = Spy()

    assert watch.check(settle_seconds=0)                 # the first read, a one-off reader
    assert (spy.takes, spy.gives) == (0, 0) and watch.pass_turn is None

    for _ in range(10):                                  # ten polls, and no new save
        watch._poll()
    assert (spy.takes, spy.gives) == (0, 0)
    key = watch.save_key
    next_save(game)

    watch._poll()

    assert watch.save_key != key and (spy.takes, spy.gives) == (1, 1)
    assert watch.pass_turn is watch.last_turn and watch.last_turn.how == "free"
    for _ in range(10):
        watch._poll()
    assert (spy.takes, spy.gives) == (1, 1)              # once for the new save, and no more
    assert watch.error is None and watch._turn_now is None


def test_1173_the_watchs_thread_makes_those_polls_until_it_is_stopped(game):
    watch = read_once(game)
    watch.turn = spy = Spy()
    polls: list[int] = []
    real_poll = watch._poll
    watch._poll = lambda: (polls.append(len(polls)), real_poll())[1]
    old_pass = watch.last_pass
    next_save(game)
    polling = Polling(watch)
    try:
        assert wait_for(lambda: watch.last_pass != old_pass and spy.gives == 1)
        made = len(polls)
        assert wait_for(lambda: len(polls) >= made + 3)  # it goes on polling,
        assert (spy.takes, spy.gives) == (1, 1)          # and asks for nothing more
    finally:
        polling.close()                                  # stopped: its thread has ended
    assert watch.polling is False


def late_look(watch, monkeypatch) -> list[int]:
    """From here on the first look of the watch's next poll comes a moment too early: by it
    the newest save is not yet one to read (the game finished it 4.99 s ago). Every look after
    it is the watch's own. Returns the looks made."""
    real_due, looks = watch._due, []

    def due(settle_seconds: float = 5.0):
        looks.append(len(looks))
        return None if len(looks) == 1 else real_due(settle_seconds)

    monkeypatch.setattr(watch, "_due", due)
    return looks


def reads_of(watch, spy, monkeypatch) -> list[tuple[int, int]]:
    """The turn's books, ``(takes, gives)``, at each save the watch reads from here on."""
    real_pass, reads = watch._pass, []

    def in_turn(*args, **kwargs):
        reads.append((spy.takes, spy.gives))
        return real_pass(*args, **kwargs)

    monkeypatch.setattr(watch, "_pass", in_turn)
    return reads


def test_1173_a_save_that_is_there_only_at_a_polls_second_look_waits_for_the_poll_that_asks(
        game, monkeypatch):
    """A poll looks at the folder twice: ``_take_turn`` to know whether to ask for the turn,
    then ``check`` to read. A save is one to read once the game finished it 5 s ago, so every
    save crosses that line at some moment, and for some it is the moment between the two
    looks. Such a save was read there and then: with no turn asked for, beside the other
    responders' passes, and in the log under the turn of the save before it. (On macOS CI and
    on a busy PC these tests met it: their save was put in place in two steps, written and
    then made a minute old, and a poll looked once before the second step and once after.)
    Now a poll that asked for no turn reads no save, and the next one asks."""
    watch = read_once(game)
    watch.turn = spy = Spy()
    key, old_pass = watch.save_key, watch.last_pass
    next_save(game)                                      # there, whole, finished a minute ago
    looks = late_look(watch, monkeypatch)
    reads = reads_of(watch, spy, monkeypatch)

    watch._poll()                                        # its own look: nothing yet. check's: a save

    assert len(looks) == 1 and reads == []               # which it leaves: no turn was asked for
    assert watch.save_key == key and watch.last_pass == old_pass
    assert (spy.takes, spy.gives) == (0, 0) and watch.error is None

    watch._poll()                                        # the next poll asks first

    assert reads == [(1, 0)]                             # read, and inside its turn
    assert watch.save_key != key and (spy.takes, spy.gives) == (1, 1)
    assert watch.pass_turn is watch.last_turn and watch.pass_turn is not None
    assert watch.error is None


def test_1173_in_the_watchs_thread_too_no_save_is_read_without_its_turn(game, monkeypatch):
    """The same moment, in the thread the watch runs in."""
    watch = read_once(game)
    watch.turn = spy = Spy()
    old_pass = watch.last_pass
    next_save(game)
    looks = late_look(watch, monkeypatch)
    reads = reads_of(watch, spy, monkeypatch)
    polling = Polling(watch)
    try:
        assert wait_for(lambda: watch.last_pass != old_pass)     # the save is read,
        assert len(looks) >= 2 and reads == [(1, 0)]     # by the poll that asked for the turn
        assert wait_for(lambda: spy.gives == 1) and spy.takes == 1
    finally:
        polling.close()


def test_1173_a_poll_with_no_save_to_read_does_what_it_always_did(game, monkeypatch):
    """What ``check`` does besides reading (a folder with no save of this campaign in it) is
    done by a poll that takes turns as by one that takes none."""
    watch = read_once(game)
    watch.turn = spy = Spy()
    seen: list[bool] = []
    real_check = watch.check

    def check(settle_seconds: float = 5.0, read: bool = True) -> bool:
        seen.append(read)
        return real_check(settle_seconds, read=read)

    monkeypatch.setattr(watch, "check", check)
    (game["saves"] / "autosave.hoi4").unlink()           # the folder is empty now

    watch._poll()

    assert seen == [False] and (spy.takes, spy.gives) == (0, 0)  # asked of check, with no read
    assert watch.error is None
    alone = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    asked: list[tuple] = []
    monkeypatch.setattr(alone, "check", lambda *args, **kwargs: asked.append((args, kwargs)) or False)
    alone._poll()
    assert asked == [((), {})]                           # a watch alone: check is called as it always was


def test_1173_the_turn_a_pass_was_read_in_stays_that_passs_when_the_next_one_is_asked_for(
        game, monkeypatch):
    """The save line is written by the tick, some time after the pass. By then the watch may
    have asked for the next save's turn: the line gives the pass its own."""
    watch = read_once(game)
    watch.turn = Spy()
    next_save(game)
    watch._poll()
    first, done = watch.pass_turn, watch.last_pass
    assert first is watch.last_turn and first.how == "free"

    class Later:
        def take(self, stop=None):
            return save_turn.Taken(True, 31.0, "after FRA", "later")

        def give(self, taken=None) -> bool:
            return True

    watch.turn = Later()
    next_save(game, day="1936.5.1.12", seconds=30.0)
    monkeypatch.setattr(watch, "_pass", lambda *args, **kwargs: False)   # that pass is not done yet

    watch._poll()

    assert watch.last_turn.how == "after FRA"            # asked for, for the save after
    assert watch.pass_turn is first and watch.last_pass == done  # the last pass keeps its own


def test_1173_the_turn_is_given_back_whatever_the_pass_does(game, turn_file, monkeypatch):
    watch = read_once(game)
    watch.turn = quick(turn_file, "SWE", os.getpid())
    next_save(game)
    calls = {"n": 0}

    def broken(settle_seconds: float = 5.0, read: bool = True) -> bool:
        calls["n"] += 1
        assert holder_of(turn_file)[1] == "SWE"          # the pass runs in this watch's turn
        raise RuntimeError("the pass broke")

    monkeypatch.setattr(watch, "check", broken)
    for n in (1, 2, 3):
        watch._poll()
        assert calls["n"] == n and holder_of(turn_file) == []    # given back, each time
        assert watch.error == "RuntimeError: the pass broke"
        assert watch.last_turn.held is False and watch._turn_now is None


def test_1173_a_turn_that_breaks_costs_the_turn_and_the_save_is_read(game):
    watch = read_once(game)
    watch.turn = Spy()
    next_save(game)
    watch._poll()
    assert watch.pass_turn is watch.last_turn and watch.last_turn is not None

    class Broken:
        def take(self, stop=None):
            raise OSError("no such folder")

        def give(self, taken=None):
            raise AssertionError("nothing was taken")

    watch.turn = Broken()
    key = watch.save_key
    next_save(game, day="1936.5.1.12", seconds=30.0)

    watch._poll()

    assert watch.save_key != key and watch.last_pass[0].startswith("1936.5.1")
    assert watch.error is None
    assert watch.last_turn is None and watch.pass_turn is None   # read, and under no turn's name


def test_1173_what_a_poll_would_read_is_told_without_reading_it(game, monkeypatch):
    aged(game)
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    path = game["saves"] / "autosave.hoi4"
    with monkeypatch.context() as patched:
        patched.setattr(world_public, "read", lambda *a, **k: pytest.fail("a save was read"))

        found = watch._due()

        assert found is not None and found[0] == path and found[1][0] == str(path)
        assert watch.save_key is None and watch.reading is None and watch.text is None
        now = time.time()
        os.utime(path, (now, now))
        assert watch._due() is None                      # still being written: not yet
        assert watch._due(settle_seconds=0) is not None
    aged(game)
    assert watch.check(settle_seconds=0)
    assert watch._due() is None                          # read: nothing new


# --- the responder goes on while its watch waits -------------------------------------------------------


def test_1173_while_the_watch_waits_the_tick_goes_on_and_the_person_is_answered(
        game, turn_file, tmp_path, monkeypatch):
    from test_1218_chat_quality import Loop, _answer, _marks, _wait_for
    from test_baked_chat import World

    watch = read_once(game)
    quick(turn_file, "FRA", 4242).take()                 # FRA reads for as long as this test runs
    watch.turn = quick(turn_file, "SWE", os.getpid())    # (its bound is on a clock that stands still)
    old_key = watch.save_key
    next_save(game)
    ticks: list[float] = []
    sight = SimpleNamespace(on_log_lines=lambda lines: ticks.append(time.monotonic()) or [],
                            watch=watch, tree=None, lookup=lambda *a: None)
    w = World(tmp_path / "w", monkeypatch, person="GER", llm=())
    swe = w.responder("SWE", _answer("we stay out of it"), sight=sight)
    polling = Polling(watch)
    loop = Loop(swe)
    try:
        assert wait_for(lambda: watch.turn.waiting)      # the watch is waiting for its turn
        assert watch.save_key == old_key and holder_of(turn_file)[0] == "4242"
        before = len(ticks)
        w.log.post("person", "SWE", "are you with us?")

        assert _wait_for(lambda: _marks(swe, "chat_reply"), 30)
        mark = _marks(swe, "chat_reply")[0]
        assert mark["sent"] == 1
        assert w.lines()[-1] == ("SWE", "person", "we stay out of it")
        assert _wait_for(lambda: len(ticks) >= before + 5, 30)   # and the tick went on ticking
        assert watch.save_key == old_key                 # all of it while the watch still waits
        assert watch.turn.waiting and holder_of(turn_file)[0] == "4242"
    finally:
        loop.close()
        polling.close()
