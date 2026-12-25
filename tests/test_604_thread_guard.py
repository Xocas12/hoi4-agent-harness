"""#604: a thread a test starts ends with the test. The conftest guard (helpers in
tests/thread_guard.py) finds the ones that do not; the game-pids poll that test_327/test_329
left running is stopped in their teardown."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import thread_guard
from hoi4_harness import play_session
from hoi4_harness.session_pids import GamePids


def test_604_the_guard_tells_a_harness_thread_from_another(tmp_path):
    pids = GamePids(tmp_path / "pids.json", since=0, find=lambda: []).start(every=60)
    try:
        assert thread_guard.harness_thread(pids._thread)
    finally:
        pids.stop()
    stop = threading.Event()
    plain = threading.Thread(target=stop.wait, daemon=True)
    plain.start()
    try:
        assert not thread_guard.harness_thread(plain)
    finally:
        stop.set()
        plain.join(5)


def test_604_threads_left_names_a_running_thread_and_not_a_finished_one():
    before = set(threading.enumerate())
    stop = threading.Event()
    running = threading.Thread(target=stop.wait, daemon=True)
    done = threading.Thread(target=lambda: None, daemon=True)
    running.start()
    done.start()
    try:
        assert thread_guard.threads_left(before, grace_s=0.2) == [running]
    finally:
        stop.set()
        running.join(5)
    assert thread_guard.threads_left(before, grace_s=0.2) == []


def test_604_a_launched_session_leaves_no_pids_poll_once_stopped(tmp_path):
    before = set(threading.enumerate())
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=tmp_path / "runs", out=lambda line: None,
                                   spawn=lambda argv, **kw: SimpleNamespace(poll=lambda: None,
                                                                            terminate=lambda: None),
                                   running=lambda: False, launch_game=False, find_games=lambda: [])
    session.start_helpers()
    try:
        session.launch()
        assert [t.name for t in thread_guard.threads_left(before, grace_s=0.2)
                if thread_guard.harness_thread(t)] == ["game-pids"]
    finally:
        session.game_pids.stop()
    assert thread_guard.threads_left(before, grace_s=0.2) == []
