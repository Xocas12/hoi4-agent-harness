"""#607: the threads #604's guard still found after its fix. Two tests left one running
(tool-server, live-front); two stop methods returned before their thread ended. The guard now
fails a test that leaves a harness daemon thread running, instead of warning."""

from __future__ import annotations

import threading
import time

import thread_guard
from hoi4_harness import baked, live_queue, tools
from hoi4_harness import perception as P
from hoi4_harness.session_pids import GamePids
from live_front_feed import FedReader
from test_perception import _world
from test_tiers import ME, Watch, public_world


def _host():
    return tools.ToolHost("GER", lambda tag, order: {"accepted": True, "pp_cost": 0, "lines": []})


def _harness_left(before, grace_s=0.0):
    return [t.name for t in thread_guard.threads_left(before, grace_s=grace_s)
            if thread_guard.harness_thread(t)]


def test_607_the_guard_fails_a_test_that_leaves_a_harness_thread_and_not_another(tmp_path):
    before = set(threading.enumerate())
    pids = GamePids(tmp_path / "pids.json", since=0, find=lambda: []).start(every=60)
    stop = threading.Event()
    plain = threading.Thread(target=stop.wait, daemon=True, name="a-library-pool")
    plain.start()
    try:
        left = thread_guard.threads_left(before, grace_s=0.2)
        why = thread_guard.complaint("tests/x.py::t", left)
        assert why is not None and "game-pids" in why and "a-library-pool" not in why
        assert thread_guard.complaint("tests/x.py::t", [plain]) is None
    finally:
        pids.stop()
        stop.set()
        plain.join(5)
    assert thread_guard.complaint("tests/x.py::t", thread_guard.threads_left(before, 0.2)) is None


def test_607_the_guard_flags_a_tool_server_left_open_and_close_ends_it():
    before = set(threading.enumerate())
    server = tools.ToolServer(_host())
    try:
        server.answer({"token": "x", "list": True})
        # test_481's negative test before the fix: the server was never closed
        why = thread_guard.complaint("t", thread_guard.threads_left(before, grace_s=0.2))
        assert why is not None and "tool-server-GER" in why
    finally:
        server.close()
    assert _harness_left(before, grace_s=1.0) == []


def test_607_the_guard_flags_the_live_poll_the_answer_did_not_wait_for(tmp_path):
    reader = FedReader(tmp_path / "game.log", ME)
    reader.seed(Watch(public_world()).controllers(), Watch(public_world()).owners(), "1941-05-01")
    reader.delay = 30.0
    before = set(threading.enumerate())
    sight = baked.GameSight(Watch(public_world()), front=reader)
    try:
        sight.tier_a("chat")
        # test_tiers' two-second test before the fix: the 5 s poll ran on past the test
        why = thread_guard.complaint("t", thread_guard.threads_left(before, grace_s=0.2))
        assert why is not None and "live-front" in why
    finally:
        started = time.monotonic()
        reader.release()
        sight._poller.join(5.0)
    assert not sight._poller.is_alive() and time.monotonic() - started < 2.0


def test_607_live_queue_stop_returns_once_its_thread_has_ended(tmp_path):
    queue = live_queue.LiveQueue("GER", lambda: None, run_dir=tmp_path, idle_s=0.5)
    before = set(threading.enumerate())
    queue.start()
    assert _harness_left(before) == ["live-queue-GER"]
    queue.stop()
    assert _harness_left(before) == []           # no grace: stop waited for it


def test_607_responder_close_returns_once_the_wake_consumer_has_ended(tmp_path, monkeypatch):
    w, news = _world(tmp_path, monkeypatch)
    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")
    before = set(threading.enumerate())
    r = w.responder("SOV", news=news, perception=P.Perception(log, "SOV"))
    r.start_perception()
    try:
        assert "wakes-SOV" in _harness_left(before)
    finally:
        r.close()
    assert "wakes-SOV" not in _harness_left(before)
    assert not r._consumer.is_alive()
