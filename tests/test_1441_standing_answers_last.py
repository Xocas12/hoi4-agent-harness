"""#1441: the decision desk's standing answers go behind every other order, and still go out.

tests/data/psend_por_queue.json is POR's queue in the PSEND launch (2027-01-01): 136 diplomacy
steers and the plan's other orders. There the answers went out first, one at a time, and none of
the plan's other orders was posted before the launch closed.
"""

from __future__ import annotations

import json
from pathlib import Path

from hoi4_harness import live_queue, memchannel
from test_349_queue import Sess, delivery

REAL = json.loads((Path(__file__).parent / "data" / "psend_por_queue.json").read_text(encoding="utf-8"))


def _steer(target, answer="accept", action="docking_rights"):
    return {"name": "diplomacy_steer",
            "arguments": {"target": target, "action": action, "answer": answer}}


def _directive(target):
    return {"name": "set_ai_directive", "arguments": {"directive": "befriend", "target": target}}


class Clocked:
    """A channel that takes ``post_s`` seconds a post on a clock of its own."""

    def __init__(self, ready_s=0.0, post_s=1.0):
        self.now, self.ready_s, self.post_s, self.sent = 0.0, ready_s, post_s, []

    def ready(self, tag):
        return self.now >= self.ready_s

    def status(self, tag):
        return "locating"

    def deliver_order(self, tag, order, timeout_s=30.0):
        self.now += self.post_s
        self.sent.append((self.now, order))
        return memchannel.Ack(1, 13, (), 1, self.post_s, 1)


def _replay():
    chan = Clocked(REAL["ready_s"], REAL["post_s"])
    q = live_queue.LiveQueue("POR", lambda: chan, clock=lambda: chan.now)
    rows = list(REAL["rows"])
    while rows or q.items:
        while rows and rows[0][0] <= chan.now:
            _t, name, args, rule = rows.pop(0)
            q.put_order({"name": name, "arguments": args}, rule)
        if not q.step():
            chan.now = max(chan.now + 1.0, min(chan.ready_s, rows[0][0]) if rows else 0.0)
    return chan.sent


def _of(sent, name):
    return [(t, o) for t, o in sent if (o["name"] == "diplomacy_steer") is (name == "steer")]


def _plan_times(sent):
    """When the plan orders of the first turn (queued before the channel was ready) went out."""
    early = [{"name": n, "arguments": a} for t, n, a, _r in REAL["rows"]
             if t <= REAL["ready_s"] and n != "diplomacy_steer"]
    times = [next(t for t, o in sent if o == want) - REAL["ready_s"] for want in early]
    return min(times), max(times)


def test_1441_pors_real_queue_sends_the_plans_orders_first(monkeypatch):
    sent = _replay()
    first, last = _plan_times(sent)
    with monkeypatch.context() as m:
        m.setattr(live_queue, "standing", lambda item: False)       # the order of before
        was = _replay()
    old_first, old_last = _plan_times(was)
    print(f"plan orders of the first turns, seconds after the channel was ready: first {old_first:.0f} "
          f"-> {first:.0f}, last {old_last:.0f} -> {last:.0f}")
    # the pact POR sends was queued before them and keeps its place: the first is the second post
    assert first <= 2 * REAL["post_s"] + 0.01 and last < 120
    assert old_last > 400
    # nothing is lost: every plan order went out, and the last answer about each request
    went = [o for _t, o in sent]
    assert all({"name": n, "arguments": a} in went for _t, n, a, _r in REAL["rows"] if n != "diplomacy_steer")
    final = {}
    for _t, _n, args, _r in [r for r in REAL["rows"] if r[1] == "diplomacy_steer"]:
        final[(args["target"], args["action"])] = args["answer"]
    got = {(o["arguments"]["target"], o["arguments"]["action"]): o["arguments"]["answer"]
           for _t, o in _of(sent, "steer")}
    assert got == final


def test_1441_the_other_orders_keep_their_order():
    chan = Clocked()
    q = live_queue.LiveQueue("GER", lambda: chan, clock=lambda: chan.now)
    for n in range(12):
        q.put_order(_steer(f"A{n:02d}"))
        q.put_order(_directive(f"D{n:02d}"), "plan")
    while q.items:
        q.step()
    assert [o["arguments"]["target"] for _t, o in _of(chan.sent, "plan")] == [f"D{n:02d}" for n in range(12)]
    assert [o["arguments"]["target"] for _t, o in _of(chan.sent, "steer")] == [f"A{n:02d}" for n in range(12)]


def test_1441_standing_answers_are_not_starved_while_other_orders_keep_coming():
    chan = Clocked()
    q = live_queue.LiveQueue("GER", lambda: chan, clock=lambda: chan.now)
    for n in range(20):
        q.put_order(_steer(f"A{n:02d}"))
    for n in range(20 * live_queue.STANDING_EVERY):
        q.put_order(_directive(f"D{n:03d}"), "plan")        # one more for every post
        q.put_order({"name": "set_front_order", "arguments": {"state": str(n)}}, "war")
        q.step()
    at = [i for i, (_t, o) in enumerate(chan.sent) if o["name"] == "diplomacy_steer"]
    assert len(at) == 20
    assert all(b - a == live_queue.STANDING_EVERY for a, b in zip(at, at[1:], strict=False))


def test_1441_only_the_desks_standing_answers_wait(tmp_path):
    d = delivery(tmp_path, Sess(ready=False))
    d.deliver(_steer("POL"))
    d.deliver(_steer("ROM", "send"))
    d.queue.put_order(_steer("HUN"), "answer_hungary")            # a rule of the plan
    d.queue.put_order({"name": "answer_request", "arguments": {"id": 7, "answer": "accept"}})
    with d.urgent_scope():
        d.deliver(_steer("SWE", "refuse"))
    d.deliver(_directive("ITA"))
    order = [(i.order["name"], i.order["arguments"].get("target")) for i in d.queue.pending()]
    assert order == [("diplomacy_steer", "SWE"), ("diplomacy_steer", "ROM"), ("diplomacy_steer", "HUN"),
                     ("answer_request", None), ("set_ai_directive", "ITA"), ("diplomacy_steer", "POL")]


def test_1441_one_answer_waits_for_a_country_and_a_request():
    dropped = []
    q = live_queue.LiveQueue("GER", lambda: None, on_drop=lambda item, why: dropped.append(item.id))
    first = q.put_order(_steer("POL"))
    assert q.put_order(_steer("POL")) is first and dropped == []    # unchanged: keeps its place
    other = q.put_order(_steer("POL", action="military_access"))
    changed = q.put_order(_steer("POL", "refuse"))
    assert dropped == [first.id] and q.pending() == [other, changed]
    # a send goes ahead: the older answer after it would undo it
    sent = q.put_order(_steer("POL", "send"))
    assert dropped == [first.id, changed.id] and q.pending() == [sent, other]


def test_1441_a_queue_kept_on_disk_is_put_in_order_and_a_retry_keeps_the_lanes(tmp_path):
    rows = [live_queue.Item("order", "a", order=_steer("POL")),
            live_queue.Item("order", "b", order=_directive("ITA"), rule="r")]
    (tmp_path / live_queue.QUEUE_FILE).write_text(
        "".join(json.dumps(r.__dict__) + "\n" for r in rows), encoding="utf-8")
    chan = Clocked()
    fail = [True]
    q = live_queue.LiveQueue("GER", lambda: chan, run_dir=tmp_path, clock=lambda: chan.now, retry_s=0.0,
                             settle=lambda item, result: not (live_queue.standing(item) and fail.pop()))
    assert [i.key for i in q.items] == ["b", "a"]
    q.step()
    q.step()                                    # the answer fails once and waits again
    assert [i.key for i in q.items] == ["a"]
    q.put_order(_directive("HUN"), "r")
    q.put_order(_directive("ROM"), "r")
    assert [(i.order["arguments"]["target"]) for i in q.items] == ["HUN", "ROM", "POL"]
