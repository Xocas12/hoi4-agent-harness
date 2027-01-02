"""#1624: one post of a look, from the question to its answer.

* The question and the read of its answer are one hold of the channel. They were two: after
  its question a look stood in line again to read the answer the game had already given, and
  in the live run U1599A it twice waited 4 s there and then gave the save's picture, saying the
  answer's lines "were not in the log". A look that could not have the channel now says that.
* The ten writes of a post do not let go of the interpreter between them: the memory calls of
  a few bytes keep it (Windows), and the post's journal rows are one write.
* A slow look says in the log where its seconds went.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import sys
import threading
import time

import pytest

from hoi4_harness import chanturn, memchannel, world_sight
from hoi4_harness.fakememgame import FakeGame
from memgame_helpers import session, session_ready
from test_1624_orders_and_looks import BLOCKS, STATES, Channel, _until, sight_on, unhurried

#: The lines a run's grade counts as looks that missed or were cut.
GRADED = re.compile(r"look.*(missed|unread|cap)|(missed|unread).*look", re.I)


class Counted(chanturn.TurnLock):
    """The turn lock, counting each time a thread takes the turn it did not have."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.taken: list[str] = []

    def acquire(self, blocking=True, timeout=-1):
        had = self._owner == threading.get_ident()
        got = super().acquire(blocking, timeout)
        if got and not had:
            self.taken.append(threading.current_thread().name)
        return got


# -- the question and its answer -------------------------------------------------------------------


def test_1624_the_question_and_the_read_of_its_answer_are_one_hold_of_the_channel():
    channel = Channel()
    channel.lock = Counted()
    out = sight_on(channel).look("206", peek=True)
    assert out["states"] and out.get("live", True) is not False
    assert channel.lock.taken == ["MainThread"], "the look stood in line a second time for its answer"


def test_1624_a_post_that_takes_the_channel_after_the_question_does_not_cost_the_look_its_answer(
        monkeypatch):
    """An order is in line while the look's question is in its game hour, has the channel next
    and keeps it. The look has its answer all the same: it read it before it let go. (The turn
    is not kept for the look here, as when its thread is slow to come back for it.)"""
    monkeypatch.setattr(world_sight, "LOCK_WAIT_S", 0.3)
    channel = Channel()
    channel.lock = chanturn.TurnLock(aged_s=3600.0, back_s=0.0)
    channel.gate.clear()
    answers, has_it, done = [], threading.Event(), threading.Event()

    def order() -> None:
        with channel.lock:
            has_it.set()
            done.wait(10)

    sight = unhurried(sight_on(channel), 0.05)
    look = threading.Thread(target=lambda: answers.append(sight.look("206", peek=True)), daemon=True)
    look.start()
    assert _until(lambda: channel.what() == [STATES])           # the question is in its hour
    other = threading.Thread(target=order, daemon=True)
    other.start()
    assert _until(lambda: channel.lock.waiting() == ["order"])
    channel.gate.set()
    try:
        assert has_it.wait(10)
        look.join(10)
        assert not look.is_alive() and not done.is_set()
        assert answers[0].get("live", True) is not False and answers[0]["states"], answers[0]
    finally:
        done.set()
        other.join(10)


def test_1624_a_look_whose_answer_could_not_be_read_says_the_channel_was_busy(monkeypatch):
    """The true reason, whichever it is: the channel was busy, or the log did not have the
    lines. They were both reported as the second."""
    ack = memchannel.Ack(1, 1, (), 1, 0.0, 1)
    busy = world_sight.LiveSight("GER", lambda *a: ack, lambda seq: {"why": "the channel was busy (test)"})
    out = busy.look("206", peek=True)
    assert out["live"] is False and "the channel was busy (test)" in out["why"]
    assert "not in the log" not in out["why"]
    gone = world_sight.LiveSight("GER", lambda *a: ack, lambda seq: None)
    assert "the game answered but its lines were not in the log" in gone.look("206", peek=True)["why"]
    # the responder's own read of an answer it did not keep: bounded, and it says what stopped it
    monkeypatch.setattr(world_sight, "LOCK_WAIT_S", 0.1)
    channel = Channel()
    sight = sight_on(channel)
    held, done = threading.Event(), threading.Event()

    def holder() -> None:
        with channel.lock:
            held.set()
            done.wait(10)

    thread = threading.Thread(target=holder, daemon=True)
    thread.start()
    assert held.wait(10)
    try:
        why = sight.block(99)["why"]
        assert "the game answered, but the live channel was busy with another post" in why
        out = sight.look("206", peek=True)
        assert out["live"] is False and "the live channel was busy with another post" in out["why"]
    finally:
        done.set()
        thread.join(10)


def test_1624_the_answer_kept_for_a_thread_is_its_own_questions():
    """Each thread reads the answer to its own question, and only once."""
    channel = Channel()
    sight = sight_on(channel)
    got = sight.post(STATES, {}, 5.0)
    theirs = []
    other = threading.Thread(target=lambda: theirs.append(sight.block(got.seq)))
    other.start()
    other.join(10)
    mine = sight.block(got.seq)
    assert mine["lines"] == [line.format(q=got.seq) for line in BLOCKS[STATES]]
    assert theirs[0]["lines"] == mine["lines"]                  # read from the channel, under its lock
    assert channel.what() == [STATES]


# -- where a slow look's seconds went ---------------------------------------------------------------


def test_1624_a_slow_look_says_in_the_log_where_its_seconds_went(monkeypatch):
    log: list[str] = []
    channel = Channel()
    sight = sight_on(channel, log=log)
    sight.look("206", peek=True)
    assert log == [], "a quick look is not logged"
    monkeypatch.setattr(world_sight, "SLOW_LOOK_S", 0.0)
    world_sight.spent_parts(reset=True)
    sight.look("206", peek=True)
    assert len(log) == 1 and log[0].startswith("look now: where its ")
    for words in ("in line for the channel", "to write the questions and read the answers",
                  "for the game to answer", "for the clock", "for the save's screens",
                  "for earlier front orders to be run", "besides"):
        assert words in log[0], words
    assert not GRADED.search(log[0]), "the grade would count this line as a look that was cut"
    parts = world_sight.spent_parts()
    assert parts["post"] >= parts["game"] > 0 and parts["line"] >= 0


def test_1624_where_line_adds_up():
    line = world_sight.where_line(10.0, {"line": 3.0, "post": 4.0, "game": 1.5, "clock": 1.0,
                                         "save": 0.5, "orders": 0.25})
    assert line == ("look now: where its 10.00 s went: 3.00 s in line for the channel, 2.50 s to "
                    "write the questions and read the answers, 1.50 s for the game to answer, "
                    "1.00 s for the clock, 0.50 s for the save's screens, 0.25 s for earlier front "
                    "orders to be run, 1.25 s besides")
    assert not GRADED.search(line)


def test_1624_a_threads_seconds_can_be_counted_into_a_dict_another_thread_reads():
    parts: dict = {}
    channel = Channel()
    sight = sight_on(channel)
    world_sight.spent_parts(reset=True)

    def looks() -> None:
        world_sight.count_into(parts)
        sight.look("206", peek=True)

    thread = threading.Thread(target=looks)
    thread.start()
    thread.join(10)
    assert parts["post"] > 0 and world_sight.spent_parts() == {}


# -- a post's writes keep the interpreter -----------------------------------------------------------


def test_1624_the_journal_rows_of_a_posts_writes_are_one_write(tmp_path, monkeypatch):
    """Ten cells are written for a post and each has its journal row. The rows go out in one
    write after the last cell, not one open-write-close between each two cells."""
    game = FakeGame(("SOV",), seed=3)
    live = session(game, run_dir=tmp_path)
    session_ready(game, live)
    channel = live.channels["SOV"]
    journal = tmp_path / "memchannel.jsonl"
    before = len(journal.read_text(encoding="utf-8").splitlines())
    opened: list[int] = []
    real = open

    def counting(path, *args, **kw):
        if os.fspath(path) == os.fspath(journal):
            opened.append(len(journal.read_text(encoding="utf-8").splitlines()) if journal.exists() else 0)
        return real(path, *args, **kw)

    monkeypatch.setattr(memchannel, "open", counting, raising=False)
    got = channel.post(5, [1, 2, 3])
    assert type(got).__name__ == "Ack"
    rows = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()[before:]]
    kinds = [row["kind"] for row in rows]
    assert kinds == ["write"] * 10 + ["post", "ack"]
    assert all("t" in row and row["tag"] == "SOV" for row in rows)
    # one write for the ten cells and the post's row, one for the ack
    assert opened == [before, before + 11], opened


def test_1624_the_journal_is_written_again_after_its_folder_was_removed(tmp_path):
    game = FakeGame(("SOV",), seed=3)
    run = tmp_path / "run"
    live = session(game, run_dir=run)
    channel = live.channels["SOV"]
    channel._note("state", was="a", state="b")
    journal = run / "memchannel.jsonl"
    assert journal.exists()
    shutil.rmtree(run)
    channel._note("state", was="b", state="c")
    rows = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    assert [row["state"] for row in rows] == ["c"]


def test_1624_a_row_another_thread_notes_during_a_posts_writes_is_written_at_once(tmp_path):
    """Only the rows of the thread that posts are held back. The locator notes from a thread of
    its own: its row is neither held for the post nor lost with it."""
    game = FakeGame(("SOV",), seed=3)
    live = session(game, run_dir=tmp_path)
    session_ready(game, live)
    channel = live.channels["SOV"]
    journal = tmp_path / "memchannel.jsonl"
    before = len(journal.read_text(encoding="utf-8").splitlines())

    def kinds() -> list[str]:
        return [json.loads(line)["kind"]
                for line in journal.read_text(encoding="utf-8").splitlines()[before:]]

    put, during = channel._put, []

    def putting(name, value):
        held = put(name, value)
        if not during:
            other = threading.Thread(target=channel._note, args=("locate",), kwargs={"by": "the locator"})
            other.start()
            other.join(10)
            during.append(kinds())
        return held

    channel._put = putting
    assert type(channel.post(5, [1, 2, 3])).__name__ == "Ack"
    assert during == [["locate"]], "the other thread's row waited for the post, or the post's did not"
    assert kinds() == ["locate"] + ["write"] * 10 + ["post", "ack"]


@pytest.mark.skipif(sys.platform != "win32", reason="the live channel's memory calls are Windows calls")
def test_1624_the_memory_calls_of_a_post_keep_the_interpreter():
    """Another thread computes all the while. The small reads and writes of a post (a 40-byte
    guard, 8 bytes written, 8 read back) do not hand it the interpreter; reads as large as a
    scan's do, which is what shows that this test would see it."""
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        pytest.skip("32-bit Python: the calls let go of the interpreter as before")
    large = 8 << 20
    buf = ctypes.create_string_buffer(large)
    address = ctypes.addressof(buf)
    proc = memchannel.WinProcess.open(os.getpid())
    turns, stop = [0], threading.Event()

    def compute() -> None:
        while not stop.is_set():
            turns[0] += 1

    thread = threading.Thread(target=compute, daemon=True)
    thread.start()
    assert _until(lambda: turns[0] > 0)
    interval = sys.getswitchinterval()
    sys.setswitchinterval(0.5)          # whoever has the interpreter keeps it until it lets go
    try:
        time.sleep(0.01)                # ... from the next time this thread has it
        at = turns[0]
        calls = 0
        for n in range(1000):
            proc.write(address, n.to_bytes(8, "little"))
            back = proc.read(address, 8)
            guard = proc.read(address, 40)
            calls += 3
            if turns[0] != at or back != n.to_bytes(8, "little") or len(guard) != 40:
                break
        kept = turns[0] == at
        over = proc.read(address, memchannel.WinProcess.QUICK_BYTES + 1)    # the other binding
        for _ in range(20):             # megabytes: time enough for the other thread to wake
            big = proc.read(address, large)
            if turns[0] != at:
                break
        seen = turns[0] != at
    finally:
        sys.setswitchinterval(interval)
        stop.set()
        thread.join(10)
        memchannel.close_process(proc)
    assert calls == 3000 and kept, f"the other thread had the interpreter after {calls} small calls"
    assert len(over) == memchannel.WinProcess.QUICK_BYTES + 1 and len(big) == large
    assert seen, "the other thread never ran: this test would not see a call that lets go"
