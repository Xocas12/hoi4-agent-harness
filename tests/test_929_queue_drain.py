"""#929: in livechecks B2 the standing event answers (#915) waited in the live queue for minutes
and 10 of the 16 events they answered fired first. The queue drained at about 0.25 posts/s per
country although an ack took about 0.2 s: the drainer sat idle between posts, and nothing said
why. Now the queue says where its seconds go, the event answers go ahead of the diplomacy and
production backlog, and the desk's settle listener no longer holds the drainer while the desk
reads a save under its lock.
"""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

from hoi4_harness import decisions, live_queue
from test_477_full_llm_decisions import make_desk


def _steer(n):
    return {"name": "diplomacy_steer", "arguments": {"target": f"T{n:02d}", "action": "accept"}}


def _event(row):
    return {"name": "answer_events", "arguments": {"kind": 2, "row": row, "step": 4}}


def test_929_event_answers_go_ahead_of_the_diplomacy_backlog():
    q = live_queue.LiveQueue("GER", lambda: None)
    for n in range(80):
        q.put_order(_steer(n))
    q.put_order({"name": "production_target", "arguments": {"family": "infantry", "n": 10}})
    q.put_order(_event(9706))
    q.put_probe("cond", {"item": "at_war:yes"}, "cond|at_war:yes", "r1")
    q.put_order(_event(9707))
    q.put_order({"name": "set_front_order", "arguments": {"state": "42", "order": "hold"}})
    names = [(i.order or {}).get("name") or i.op for i in q.pending()]
    assert names[:5] == ["set_front_order", "cond", "answer_events", "answer_events",
                         "diplomacy_steer"]
    rows = [((i.order or {}).get("arguments") or {}).get("row") for i in q.pending()[2:4]]
    assert rows == [9706, 9707]                     # first in, first out among themselves
    assert names[-1] == "production_target"


class _Session:
    def __init__(self):
        self.ok = False
        self.asked = 0

    def ready(self, tag):
        return self.ok

    def status(self, tag):
        self.asked += 1
        return f"locating ({self.asked * 7} s)"

    def deliver_order(self, tag, order, timeout_s=30.0):
        return SimpleNamespace(ok=1)


def test_929_the_drainer_says_where_its_idle_seconds_went(tmp_path):
    now = [100.0]
    session = _Session()

    def settle(item, result):
        now[0] += 3.0                              # a slow listener on the queue's thread
        return True

    q = live_queue.LiveQueue("GER", lambda: session, run_dir=tmp_path, settle=settle,
                             clock=lambda: now[0])
    assert q.step() is False
    q._idle(2.0)                                   # nothing waits: empty, not idle
    q.put_order(_steer(1))
    assert q.step() is False
    q._idle(2.0)
    assert q.step() is False                       # the status counts on: "locating (14 s)"
    q._idle(3.0)
    session.ok = True
    assert q.step() is True
    q.write_stats(force=True)
    got = json.loads((tmp_path / live_queue.STATS_FILE).read_text(encoding="utf-8"))
    assert got["idle_s"] == {"not ready: locating": 5.0}  # one key whatever the seconds
    assert got["empty_s"] == 2.0 and got["posts"] == 1
    assert got["settle_s"] == 3.0 and got["slowest_settle"] == [3.0, "diplomacy_steer"]


def test_929_a_busy_desk_does_not_hold_the_live_queue(tmp_path):
    """The desk reads the production screen and the save's diplomacy answers under its lock (a
    month's questions); the queue's thread must not wait for that to hand over a result."""
    desk, _, _ = make_desk(tmp_path, [], settings="all=game_ai,production=llm")
    desk._waiting["q1"] = ("production", ("infantry_equipment", 10))
    desk.mix["infantry_equipment"] = 10
    release = threading.Event()
    held = threading.Event()

    def busy():
        with desk._lock:
            held.set()
            release.wait(5)

    worker = threading.Thread(target=busy)
    worker.start()
    held.wait(5)
    began = time.monotonic()
    done = threading.Thread(target=desk.settled,
                            args=("q1", SimpleNamespace(channel="plan", ok=False, text="refused")))
    done.start()
    done.join(2)
    took = time.monotonic() - began
    release.set()
    worker.join(5)
    assert not done.is_alive() and took < 1.0
    assert desk.mix == {"infantry_equipment": 10}  # not applied yet: the desk was busy
    desk.feed([])                                  # the desk's own thread hands it over
    assert desk.mix == {} and desk.unsent == {"infantry_equipment": "refused"}


def test_929_a_free_desk_applies_a_result_at_once(tmp_path):
    desk, _, _ = make_desk(tmp_path, [], settings="all=game_ai,production=llm")
    desk._waiting["q1"] = ("production", ("infantry_equipment", 10))
    desk.mix["infantry_equipment"] = 10
    desk.settled("q1", SimpleNamespace(channel="plan", ok=False, text="refused"))
    assert desk.mix == {} and isinstance(desk, decisions.Desk)


def test_929_the_event_share_counts_only_answers_live_before_the_firing(tmp_path):
    """Acceptance (2): an answer still in the live queue when its event fired is the game AI's
    in the #915 share, and the grade says how many were missed that way."""
    from hoi4_harness import rehearsal_grade
    from test_915_standing_event_answers import _grade, _run

    rows = [{"kind": "events", "event": "a.1", "date": "1939-09-01", "llm": 1, "option": 1,
             "what": "a.1: option 1 taken"},
            {"kind": "events", "event": "a.2", "date": "1939-09-02", "llm": None, "option": 2,
             "queued": 1, "what": "a.2: option 2 taken by the game's AI (the LLM's answer 1 was "
                                  "still in the live queue)"},
            {"kind": "events", "event": "a.3", "date": "1939-09-03", "llm": None, "option": 1,
             "what": "a.3: option 1 taken by the game's AI (no answer stood)"}]
    got = _grade(_run(tmp_path, rows))
    assert got.verdict == rehearsal_grade.FAIL and "1 of 3" in got.evidence[0]
    assert "1 fired with the answer still queued" in got.evidence[0]
