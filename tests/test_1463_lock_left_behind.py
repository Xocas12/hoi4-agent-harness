"""#1463: on Windows the save lock was left behind when another saver was looking at it.

Windows does not remove a file that is open. Every saver that waits for the lock reads it to see
whose it is, so the holder's removal could fail without a word, and the lock then stayed, with a
live pid, for the three minutes a lock is believed: nobody could save. Only Windows refuses the
removal, so these run there (the Windows CI job finds this file by its skip)."""

from __future__ import annotations

import sys
import threading

import pytest

from hoi4_harness import save_guard as G
from test_1090_save_guard import _fast, _game, _person_save

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to remove an open file")

LOOK_S = 0.15                   # how long the other saver keeps the lock open


def test_1463_a_lock_another_saver_is_reading_is_still_removed(tmp_path):
    lock = tmp_path / G.LOCK_NAME
    lock.write_text("4711", encoding="utf-8")
    reader = lock.open("rb")                                # a saver looking at whose lock it is
    timer = threading.Timer(LOOK_S, reader.close)
    timer.start()
    try:
        G._unlink(lock)
    finally:
        timer.join()
        reader.close()
    assert not lock.exists()


def test_1463_a_save_leaves_no_lock_while_another_saver_looks_at_it_and_the_next_one_gets_in(tmp_path):
    auto = _person_save(tmp_path)
    lock = auto.parent / G.LOCK_NAME
    looking: list = []

    def another_saver_looks():
        reader = lock.open("rb")
        timer = threading.Timer(LOOK_S, reader.close)
        looking.extend((reader, timer))
        timer.start()

    try:
        saved = G.guarded(_game(auto, then=another_saver_looks), autosave=auto, person=True, **_fast())
    finally:
        looking[1].join()
        looking[0].close()
    assert saved.path.read_bytes() == b"HOI4txt\nthe harness's save\n"
    assert not lock.exists()
    again = G.guarded(_game(auto, b"HOI4txt\nthe next save\n"), autosave=auto, person=True,
                      **_fast())
    assert again.path is not None and again.path.read_bytes() == b"HOI4txt\nthe next save\n"
