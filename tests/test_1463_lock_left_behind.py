"""#1463: on Windows the save lock was left behind when another saver was looking at it.

Windows does not remove a file that is open, and a waiting saver held the lock's file open to see
whose it was. Since #1193 the operating system holds the lock and the file is never removed: what
stays to check is that a save lets go of it while another saver has the file open."""

from __future__ import annotations

import sys
import threading

import pytest

from hoi4_harness import lockfile
from hoi4_harness import save_guard as G
from test_1090_save_guard import _fast, _game, _person_save

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="the case of #1463 is Windows'")

LOOK_S = 0.15                   # how long the other saver keeps the lock open


def test_1463_a_save_lets_go_of_the_lock_while_another_saver_looks_at_it_and_the_next_one_gets_in(tmp_path):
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
    assert not lockfile.held(lock)
    again = G.guarded(_game(auto, b"HOI4txt\nthe next save\n"), autosave=auto, person=True,
                      **_fast())
    assert again.path is not None and again.path.read_bytes() == b"HOI4txt\nthe next save\n"
