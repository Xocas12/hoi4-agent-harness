"""#1572: a save pass that no job stands behind for 20 s, looks that go first, and a save that
is read when it lands.

In the war run of 01-02 the own-country read took 54 to 124 s at its tail and one tree build
70.5 s, 41 of them in line: the save watch's pass held the own-country reader's lock while the
save worker parsed, with its heavy turn handed on, and the catch-up read took that turn and
then waited for that lock. Each stood until the turn's 20 s bound let one go ahead. Three
looks took over 10 s beside heavy jobs, and a save waited up to 20 s for the watch's poll and
5 s more to be taken for finished before anything read it.

What these tests hold the change to, by the issue's clauses (the saves themselves are in
tests/test_1572_fresh_saves.py):

(d) no thread waits for the own-country reader's lock with the heavy turn in its hand: the
    turn is handed on for the wait, and the catch-up read does not start while that reader is
    at work;
(e) with nobody playing, 16 logical processors and 8192 MB of memory free, the responders
    take no save turn and each reads a new save when it sees it; anywhere else they take
    turns, given on after the two parses where nobody plays and after the whole pass with a
    person;
(f) while a look is being answered no other job is given the heavy turn and a job that pauses
    stands still, for 3 s a look at the most, and a call that takes over 2 s says in the log
    where its seconds went;
(g) the save watch looks for a new save every second and reads one once its stamp has stood
    and the file ends the way a save does.
"""

from __future__ import annotations

import os
import re
import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, heavy, save_turn, start_warmup, tools, world_sight
from hoi4_harness import world as W
from hoi4_harness import world_public as WP
from hoi4_harness.world_public import WorldWatch
from test_612_stale_save_pages import (  # noqa: F401 - own_globals is the autouse fixture
    advance,
    join,
    own_globals,
    wired,
)
from test_1173_save_turn import Spy as TurnSpy
from test_1173_save_turn import next_save, read_once, wait_for
from test_1553_heavy_turns import SOON_S, Job, _until
from test_world_file import game as world_game
from test_world_file import new_save
from test_world_full import full_save

game = world_game  # the fixture, under its own name


class Asked(heavy.Turns):
    """The process's turns, which also write down every ask: (what, first, the thread)."""

    def __init__(self):
        super().__init__()
        self.asked: list[tuple[str, bool, str]] = []

    def take(self, what, *, first=False, wait_s=None):
        self.asked.append((what, first, threading.current_thread().name))
        return super().take(what, first=first, wait_s=wait_s)


@pytest.fixture
def turns(monkeypatch):
    """The process's heavy turns, a test's own, and on whatever this machine's environment says."""
    own = Asked()
    monkeypatch.setattr(heavy, "TURNS", own)
    monkeypatch.delenv(heavy.ENV, raising=False)
    return own


class Watched:
    """A lock that says who asked for it: ``(the thread, whether it would wait)``."""

    def __init__(self, lock=None):
        self.lock = lock if lock is not None else threading.RLock()
        self.asked: list[tuple[str, bool]] = []

    def acquire(self, blocking=True, timeout=-1):
        self.asked.append((threading.current_thread().name, blocking))
        return self.lock.acquire(blocking, timeout)

    def release(self) -> None:
        self.lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()


# --- (d) the reader's lock and the heavy turn ----------------------------------------------------

def test_1572_the_save_pass_and_the_catch_up_read_do_not_wait_for_each_other(turns, monkeypatch):
    monkeypatch.setattr(heavy, "WAIT_S", 3.0)   # the bound each of them stood out: 20 s in a game
    observer = W.WorldObserver.__new__(W.WorldObserver)
    observer._refresh_lock = lock = Watched()
    parsing, parsed, order = threading.Event(), threading.Event(), []

    def refresh(state):                         # the own-country read, as the save watch makes it
        if state == "the pass":
            with heavy.away():                  # the save worker's child parses: the turn goes on
                parsing.set()
                assert parsed.wait(SOON_S * 3)
        order.append((state, turns.holder()))
        return state

    observer._refresh = refresh

    def job(what: str, state: str) -> None:
        with heavy.turn(what):
            assert observer.refresh(state) == state

    the_pass = threading.Thread(target=job, args=("SWE's save pass", "the pass"), name="the-pass",
                                daemon=True)
    catch_up = threading.Thread(target=job, args=("SWE's catch-up read", "the catch-up"),
                                name="catch-up", daemon=True)
    the_pass.start()
    assert parsing.wait(SOON_S)
    catch_up.start()                            # it is given the turn the pass handed on,
    assert _until(lambda: ("catch-up", True) in lock.asked)       # and stands at the reader's lock
    began = time.monotonic()
    parsed.set()                                # the parse is done: the pass wants its turn back
    the_pass.join(SOON_S)
    catch_up.join(SOON_S)
    took = time.monotonic() - began
    assert not the_pass.is_alive() and not catch_up.is_alive()
    # each did its work with the turn in its own hand, and neither went ahead without it
    assert order == [("the pass", "SWE's save pass"), ("the catch-up", "SWE's catch-up read")]
    assert turns.count["ahead"] == 0 and took < 1.5, f"{took:.1f} s; {list(turns._notes)}"
    assert turns.holder() == ""


def test_1572_a_heavy_job_takes_a_free_lock_at_once_and_waits_for_a_held_one_without_its_turn(turns):
    lock = Watched(threading.Lock())
    with heavy.turn("a build"):
        with heavy.locked(lock) as got:
            assert got is lock and turns.holder() == "a build"
    assert lock.asked == [(threading.current_thread().name, False)]
    assert lock.lock.acquire(blocking=False)    # the reader is at work
    inside: list[str] = []

    def job() -> None:
        with heavy.turn("the catch-up read"):
            with heavy.locked(lock):
                inside.append(turns.holder())

    worker = threading.Thread(target=job, name="catch-up", daemon=True)
    worker.start()
    assert _until(lambda: ("catch-up", True) in lock.asked)
    # it waits for the lock, and the turn is there for whoever asks for it
    turn = turns.take("the save pass", wait_s=SOON_S)
    assert turn.held and turn.waited < 1.0 and not inside
    turns.give(turn)
    lock.lock.release()
    worker.join(SOON_S)
    assert inside == ["the catch-up read"] and turns.holder() == "" and turns.count["ahead"] == 0


def test_1572_with_the_turns_off_a_lock_is_simply_waited_for(monkeypatch):
    monkeypatch.setenv(heavy.ENV, "0")
    lock = threading.Lock()
    lock.acquire()
    threading.Timer(0.2, lock.release).start()
    with heavy.locked(lock):
        assert lock.locked()
    assert not lock.locked()


def test_1572_the_catch_up_read_does_not_start_while_the_reader_is_at_work(game, turns):
    sight, observer, own = wired(game)
    new_save(game, full_save(), day="1936.6.1.12")
    lines = advance(game, "1936.06.03")
    own.day = "1936-06-03"
    holding, release = threading.Event(), threading.Event()

    def reading() -> None:                      # the save watch's read of that save, in its parse
        with observer._refresh_lock:
            holding.set()
            release.wait(60)

    reader = threading.Thread(target=reading, daemon=True)
    reader.start()
    try:
        assert holding.wait(SOON_S)
        before = len(turns.asked)
        sight.on_log_lines(lines)
        join(sight)
        # no turn was taken to stand at that lock with: the read was not begun
        assert "SWE's catch-up read" not in [what for what, _first, _thread in turns.asked[before:]]
        assert sight.catch_ups == 0 and sight.tree_error is None
    finally:
        release.set()
        reader.join(SOON_S)
    sight.on_log_lines(advance(game, "1936.06.04"))       # the next log pass looks again
    join(sight)
    assert ("SWE's catch-up read", False, "tree-catch-up") in turns.asked
    assert sight.catch_ups == 1 and turns.holder() == "" and turns.count["ahead"] == 0


# --- (e) the save turn between the session's responders -------------------------------------------

def test_1572_reading_at_once_takes_16_processors_and_8_gb_of_memory_free(monkeypatch):
    assert (save_turn.AT_ONCE_CPUS, save_turn.AT_ONCE_FREE_MB) == (16, 8192)
    assert save_turn.at_once(16, 8192) and save_turn.at_once(32, 40_000)
    assert not save_turn.at_once(8, 40_000) and not save_turn.at_once(16, 8191)
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    monkeypatch.setattr(start_warmup, "free_mb", lambda: 9000)
    assert save_turn.at_once()
    monkeypatch.setattr(start_warmup, "free_mb", lambda: 4000)
    assert not save_turn.at_once()
    monkeypatch.setattr(start_warmup, "free_mb", lambda: None)    # the system does not say
    assert not save_turn.at_once()
    monkeypatch.setattr(start_warmup, "free_mb", lambda: 9000)
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    assert not save_turn.at_once()
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    assert not save_turn.at_once()


def _seat(tmp_path):
    pids = tmp_path / "responders.pid"
    pids.write_text("", encoding="ascii")
    watch = SimpleNamespace(turn=None, give_early=False)
    return SimpleNamespace(pid_files=[pids]), watch, SimpleNamespace(watch=watch)


def test_1572_nobody_playing_no_save_turn_is_taken_where_every_responder_can_read_at_once(
        tmp_path, monkeypatch):
    monkeypatch.delenv(save_turn.WAIT_ENV, raising=False)
    monkeypatch.setattr(save_turn, "at_once", lambda: True)
    args, watch, sight = _seat(tmp_path)
    said: list[str] = []
    cli._save_turn(args, "GER", sight, said.append, at_once=True)
    assert watch.turn is None and watch.give_early is False
    assert len(said) == 1 and said[0].startswith("save turn GER: none taken: nobody plays and this PC")
    assert "over 8192 MB of memory free" in said[0]
    assert "HOI4_SAVE_TURN_WAIT=60 brings the turns back" in said[0]


def test_1572_with_a_person_playing_the_save_turn_is_the_whole_passs_whatever_the_pc(tmp_path,
                                                                                    monkeypatch):
    monkeypatch.delenv(save_turn.WAIT_ENV, raising=False)
    monkeypatch.setattr(save_turn, "at_once", lambda: True)
    args, watch, sight = _seat(tmp_path)
    said: list[str] = []
    cli._save_turn(args, "GER", sight, said.append)               # what a person's session passes
    assert isinstance(watch.turn, save_turn.Turn) and watch.give_early is False and said == []
    cli._save_turn(args, "GER", sight, said.append, at_once=False)
    assert isinstance(watch.turn, save_turn.Turn) and watch.give_early is False and said == []


@pytest.mark.parametrize("wait, can", [("60", True), ("", False), ("0", True)])
def test_1572_nobody_playing_the_turns_that_are_taken_go_on_after_the_parses(tmp_path, monkeypatch,
                                                                            wait, can):
    """``HOI4_SAVE_TURN_WAIT`` set to anything decides; unset, the PC does."""
    monkeypatch.setenv(save_turn.WAIT_ENV, wait)
    monkeypatch.setattr(save_turn, "at_once", lambda: can)
    args, watch, sight = _seat(tmp_path)
    said: list[str] = []
    cli._save_turn(args, "GER", sight, said.append, at_once=True)
    assert isinstance(watch.turn, save_turn.Turn) and watch.give_early is True and said == []


def test_1572_the_save_turn_goes_on_after_the_parses_only_where_the_watch_is_told_to(game):
    watch = read_once(game)
    assert watch.give_early is False            # a watch by itself: the whole pass, as before
    watch.turn = spy = TurnSpy()
    given: list[int] = []
    watch.listeners.append(lambda path: given.append(spy.gives))  # the tree's build, after the parses
    next_save(game)
    watch._poll()
    assert given == [0] and (spy.takes, spy.gives) == (1, 1)      # a person plays: after the pass
    watch.give_early = True                     # nobody plays (cli._save_turn)
    next_save(game, day="1936.5.1.12")
    watch._poll()
    assert given == [0, 2] and (spy.takes, spy.gives) == (2, 2)   # given on before the build, once
    assert watch.error is None and watch._turn_now is None


# --- (f) a look goes first -----------------------------------------------------------------------

def _look(turns: heavy.Turns):
    """A look being answered in a thread of its own: ``(the thread, let it be answered)``."""
    open_, answered = threading.Event(), threading.Event()

    def look() -> None:
        with turns.urgent():
            open_.set()
            answered.wait(SOON_S * 3)

    thread = threading.Thread(target=look, name="a-look", daemon=True)
    thread.start()
    assert open_.wait(SOON_S)
    return thread, answered


def test_1572_no_job_is_given_the_turn_while_a_look_is_answered():
    assert heavy.URGENT_S == 3.0
    turns, order = heavy.Turns(), []
    look, answered = _look(turns)
    job = Job(turns, "a tree build", order)
    job.start()
    assert _until(lambda: len(turns._line) == 1)
    time.sleep(0.3)
    assert not job.answered.is_set() and turns.holder() == ""     # the turn is free, and not given
    answered.set()
    assert job.answered.wait(SOON_S) and job.turn.held and job.turn.waited >= 0.25
    job.end()
    look.join(SOON_S)
    assert turns.count["ahead"] == 0 and turns._looks == {}


def test_1572_a_job_that_pauses_stands_still_until_the_look_is_answered():
    turns = heavy.Turns()
    with turns.turn("a tree build"):
        assert turns.pause() == 0.0             # no look, nobody waiting: on it goes
        look, answered = _look(turns)
        threading.Timer(0.4, answered.set).start()
        stood = turns.pause()
        assert 0.3 <= stood < heavy.URGENT_S and turns.holder() == "a tree build"
        look.join(SOON_S)
        assert turns.pause() == 0.0
    # a job that went ahead without the turn stands still as well
    look, answered = _look(turns)
    threading.Timer(0.4, answered.set).start()
    assert 0.3 <= turns.pause() < heavy.URGENT_S
    look.join(SOON_S)


def test_1572_a_look_holds_the_jobs_for_3_s_at_the_most(monkeypatch):
    monkeypatch.setattr(heavy, "URGENT_S", 0.4)
    turns, order = heavy.Turns(), []
    look, answered = _look(turns)               # a look that is not answered
    try:
        job = Job(turns, "a tree build", order)
        job.start()
        assert job.answered.wait(SOON_S) and job.turn.held and 0.2 <= job.turn.waited < 3.0
        began = time.monotonic()
        assert turns.pause() == 0.0 and time.monotonic() - began < 0.3
        job.end()
    finally:
        answered.set()
        look.join(SOON_S)


def test_1572_the_looks_own_thread_is_given_a_turn_and_a_look_inside_a_look_ends_nothing():
    turns = heavy.Turns()
    with turns.urgent():
        turn = turns.take("the look's own read of a save", wait_s=SOON_S)
        assert turn.held and turn.waited < 1.0
        turns.give(turn)
        assert turns.pause() == 0.0
        with turns.urgent():
            pass
        assert threading.get_ident() in turns._looks              # the outer look is still open
    assert turns._looks == {}


def test_1572_with_the_turns_off_a_look_holds_nothing(monkeypatch):
    monkeypatch.setenv(heavy.ENV, "0")
    with heavy.urgent():
        assert heavy.TURNS._looks == {}


@pytest.mark.parametrize("view, ident", [("now", None), ("state", "55")])
def test_1572_a_look_the_model_makes_is_answered_before_a_heavy_job_goes_on(turns, view, ident):
    order: list[str] = []
    job = Job(turns, "a tree build", order)
    seen: dict = {}

    def look_fn(view, ident):
        job.start()                             # a build asks for the turn, which is free
        assert _until(lambda: len(turns._line) == 1)
        time.sleep(0.3)
        seen["given during the look"] = job.answered.is_set()
        return {"view": view, "id": ident}

    host = tools.ToolHost("SOV", lambda tag, order: {"accepted": True}, look_fn=look_fn)
    out = host.call("look", {"view": view, "id": ident} if ident else {"view": view})
    assert not out.is_error and seen == {"given during the look": False}
    assert job.answered.wait(SOON_S) and job.turn.held          # the look is answered: on it goes
    job.end()
    assert turns._looks == {}


SLOW_LOOK = (r"tool look: where its \d+\.\d\d s went: \d+\.\d\d s before the call was taken up, "
             r"\d+\.\d\d s for the answer, \d+\.\d\d s to write it out")


def test_1572_a_slow_call_says_in_the_log_where_its_seconds_went(turns):
    assert tools.SLOW_TOOL_S == 2.0
    lines: list[str] = []
    host = tools.ToolHost("SOV", lambda tag, order: {"accepted": True},
                          look_fn=lambda view, ident: {"view": view, "state": 55}, log=lines.append)
    host.call("look", {"view": "now"})
    host.call("look", {"view": "state", "id": "55"})
    assert len(lines) == 2 and all(line.startswith("tool look: ok in ") for line in lines)
    lines.clear()
    # the harness was busy for 2.5 s before it took the call up (the MCP process sent it then)
    host.call("look", {"view": "now"}, sent=time.time() - 2.5)
    assert len(lines) == 2 and lines[0].startswith("tool look: ok in ")
    assert re.fullmatch(SLOW_LOOK, lines[1]), lines[1]
    parts = [float(number) for number in re.findall(r"(\d+\.\d\d) s", lines[1])]
    assert parts[0] >= 2.5 and 2.5 <= parts[1] <= parts[0] and parts[2] + parts[3] < 1.0
    lines.clear()
    host.call("look", {"view": "state", "id": "55"}, sent=time.time() - 2.5)
    assert len(lines) == 2 and re.fullmatch(SLOW_LOOK, lines[1]), lines
    lines.clear()
    # a call that is not a look: what it waited before it was taken up
    host.call("plan", {}, sent=time.time() - 2.5)
    assert len(lines) == 2 and re.fullmatch(
        r"tool plan: where its \d+\.\d\d s went: \d+\.\d\d s before the call was taken up", lines[1])


def test_1572_the_seconds_a_look_waited_for_the_game_are_counted_for_its_thread():
    sight = world_sight.LiveSight.__new__(world_sight.LiveSight)

    def answer(short, args, peek=False):
        time.sleep(0.05)
        return "the game's answer"

    sight._ask_or_peek = answer
    world_sight.spent_asking(reset=True)
    assert world_sight.spent_asking() == 0.0
    assert sight.ask("state", {"s0": 55}) == "the game's answer"
    assert sight.ask("state", {"s0": 56}, peek=True) == "the game's answer"
    spent = world_sight.spent_asking()
    assert 0.05 <= spent < 5.0
    theirs: list[float] = []
    other = threading.Thread(target=lambda: theirs.append(world_sight.spent_asking()))
    other.start()
    other.join(SOON_S)
    assert theirs == [0.0]                      # another thread's look has its own count
    assert world_sight.spent_asking(reset=True) == spent and world_sight.spent_asking() == 0.0


# --- (g) a save is read when it lands ------------------------------------------------------------

def test_1572_a_save_ends_whole_with_its_last_brace_or_its_checksum(tmp_path):
    path = tmp_path / "autosave.hoi4"
    for text, whole in (("HOI4txt\ndate=\"1936.1.1.12\"\nstates={\n\t1={ owner=\"FRA\" }\n}\n", True),
                        ("HOI4txt\nstates={\n}\r\n", True),
                        ("HOI4txt\nstates={\n}\nchecksum=\"3f2a91bc04d5e6f7a8b9c0d1e2f3a4b5\"\n", True),
                        ("HOI4txt\nstates={\n\t1={ owner=\"FRA\" }\n\t2={ own", False),
                        ("HOI4txt\nstates={\n}\nchecksum=\"3f2a", False),
                        ("", False)):
        path.write_text(text, encoding="utf-8", newline="")
        assert WP._ends_whole(path) is whole, text[-30:]
    assert WP._ends_whole(tmp_path / "no such save.hoi4") is False


def _mark(path) -> tuple:
    stat = path.stat()
    return (str(path), stat.st_mtime, stat.st_size)


def test_1572_a_save_is_finished_once_its_stamp_has_stood_and_it_ends_whole(game, monkeypatch):
    assert (WP.QUICK_LOOK_S, WP.QUICK_STILL_S) == (1.0, 0.9)
    monkeypatch.setattr(WP, "QUICK_STILL_S", 0.25)
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    path = game["saves"] / "autosave.hoi4"
    whole = path.read_text(encoding="utf-8")
    now = time.time()
    os.utime(path, (now, now))                  # the game finished it this moment
    mark = _mark(path)
    assert watch._settled(mark, 0) is True      # a caller that does not wait for that (the first read)
    assert watch._settled(mark, 5.0) is False   # seen for the first time
    assert watch._settled(mark, 5.0) is False   # and again at once: it has not stood yet
    time.sleep(0.3)
    assert watch._settled(mark, 5.0) is True
    # a stamp that changes is a save still being written: the count starts again
    path.write_text(whole[:len(whole) // 2] + "\n\tflags={ a", encoding="utf-8")
    cut = _mark(path)
    assert cut != mark and watch._settled(cut, 5.0) is False
    time.sleep(0.3)
    assert watch._settled(cut, 5.0) is False    # stood, and not whole: not read
    # as before, a save whose last write is 5 s old is finished whatever its end
    then = time.time() - 6.0
    os.utime(path, (then, then))
    assert watch._settled(_mark(path), 5.0) is True


def test_1572_a_look_at_the_folder_reads_nothing_and_asks_for_no_turn(game, monkeypatch):
    monkeypatch.setattr(WP, "QUICK_STILL_S", 0.25)
    watch = read_once(game)
    watch.turn = spy = TurnSpy()
    key, passes = watch.save_key, watch.last_pass
    assert watch._landed() is False             # the newest file is the save read last
    next_save(game, seconds=0.0)                # the game finishes a save this moment
    assert watch._landed() is False             # first seen
    time.sleep(0.3)
    assert watch._landed() is True              # its stamp stood and it is whole: the next poll reads it
    assert watch.save_key == key and watch.last_pass == passes and (spy.takes, spy.gives) == (0, 0)
    watch._poll()
    assert watch.save_key != key and (spy.takes, spy.gives) == (1, 1)
    assert watch._landed() is False


def test_1572_the_watchs_thread_reads_a_save_soon_after_it_lands_whatever_its_poll(game):
    watch = read_once(game)
    watch.poll = 20.0                           # a responder's poll: the wait between two looks
    old_pass = watch.last_pass
    polls: list[float] = []
    real_poll = watch._poll
    watch._poll = lambda: (polls.append(time.monotonic()), real_poll())[1]
    thread = threading.Thread(target=watch._run, daemon=True)
    thread.start()
    try:
        assert wait_for(lambda: len(polls) == 1, timeout=SOON_S)      # it polled, and waits
        time.sleep(0.2)
        next_save(game, seconds=0.0)            # the game finishes a save this moment
        began = time.monotonic()
        assert wait_for(lambda: watch.last_pass != old_pass, timeout=15.0)
        # two looks a second apart and the pass: not the 20 s of the poll and 5 s to settle
        assert time.monotonic() - began < 10.0 and len(polls) == 2
    finally:
        watch.stop()
        thread.join(60)
    assert not thread.is_alive() and watch.polling is False and watch.error is None
