"""#349 clause 3: orders made while the live channel is still locating are queued and delivered
once it is ready, instead of falling back to the plan for good (live_queue, baked.Delivery)."""

from __future__ import annotations

import json
import threading
import time

from hoi4_harness import baked, live_queue, memchannel

FRONT = {"name": "set_front_order", "arguments": {"state": "42", "order": "hold"}}
DIRECTIVE = {"name": "set_ai_directive", "arguments": {"directive": "invade", "target": "DEN"}}


class Sess:
    """A memchannel.Session stand-in: ready or locating, and what it was asked to post."""

    def __init__(self, ready=False, result=None):
        self.is_ready = ready
        self.sent: list = []
        self.result = result or (lambda order: memchannel.Ack(1, 13, (), 1, 0.4, 1))
        self.block: threading.Event | None = None

    def ready(self, tag):
        return self.is_ready

    def status(self, tag):
        return "ready" if self.is_ready else "locating (12 s)"

    def deliver_order(self, tag, order, timeout_s=30.0):
        if self.block is not None:
            self.block.wait(10)
        self.sent.append(order)
        return self.result(order)

    def post(self, tag, op, args, timeout_s=30.0):
        self.sent.append((op, args))
        return memchannel.Ack(1, 25, (), 1, 0.3, 1)


def delivery(tmp_path, sess, **kw):
    kw.setdefault("start", False)
    return baked.Delivery("GER", sess, enabled=True, run_dir=tmp_path, queue=True, **kw)


def rows(tmp_path):
    return [json.loads(line) for line in (tmp_path / baked.DELIVER_LOG).read_text(encoding="utf-8")
            .splitlines()]


def test_349_a_locating_session_queues_the_order_and_marks_it_queued_in_the_plan(tmp_path):
    sess = Sess(ready=False)
    d = delivery(tmp_path, sess)
    rule = {"id": "opening", "do": [FRONT, DIRECTIVE]}
    kept, results = baked.deliver_rule(d, rule)
    assert [r.channel for r in results] == ["queued", "queued"]
    assert "goes live when the channel is ready (the live channel is not ready: locating" \
        in results[0].text
    # still in the plan (a relaunch runs it), marked with its queue item
    assert kept["queued"] is True and kept.get("delivered") is None
    assert [o["queued"] for o in kept["do"]] == [r.item for r in results]
    assert sess.sent == [] and len(d.queue) == 2
    assert [r["channel"] for r in rows(tmp_path)] == ["queued", "queued"]


def test_349_on_ready_the_drainer_delivers_in_order_and_logs_each_step(tmp_path):
    sess = Sess(ready=False)
    d = delivery(tmp_path, sess)
    settled = []
    d.listeners.append(lambda item, out: settled.append((item.order["name"], out.channel)))
    d.deliver(FRONT, "a")
    d.deliver(DIRECTIVE, "b")
    assert d.queue.step() is False                 # not ready: nothing posted
    sess.is_ready = True
    assert d.queue.step() and d.queue.step()
    assert [o["name"] for o in sess.sent] == ["set_front_order", "set_ai_directive"]
    assert settled == [("set_front_order", "live"), ("set_ai_directive", "live")]
    channels = [r["channel"] for r in rows(tmp_path)]
    assert channels.count("queued") == 2 and channels.count("dequeued") == 2
    assert channels.count("live") == 2
    dequeued = [r for r in rows(tmp_path) if r["channel"] == "dequeued"]
    assert all("wait_s" in r and r["rule"] in ("a", "b") for r in dequeued)
    assert len(d.queue) == 0


def test_349_the_responder_marks_a_queued_order_delivered_live_when_it_lands(tmp_path, monkeypatch):
    from test_baked_chat import World

    sess = Sess(ready=False)
    w = World(tmp_path, monkeypatch)
    r = w.responder("GER", live=sess)
    r.delivery = d = delivery(tmp_path / "run", sess)
    r.live = True
    r._wire_live()
    rule = {"id": "opening", "when": {"always": True}, "do": [FRONT]}
    host = type("H", (), {"changes": lambda self: {"rules": [rule], "drop": [], "say": []},
                          "refused": []})()
    report = r.apply(host, "test")
    assert any("queued" in line for line in report)
    (planned,) = r.plan["rules"]
    assert planned["queued"] is True and planned["do"][0]["queued"]
    sess.is_ready = True
    assert d.queue.step()
    facts = r.apply_live_updates()
    (planned,) = r.plan["rules"]
    assert planned["delivered"] == "live" and "queued" not in planned
    assert any("delivered live" in f for f in facts)
    r._committer.flush(30)                  # the launch files are written off the turn (#595)
    saved = baked.load(r.run_dir)
    assert saved["rules"][0]["delivered"] == "live"


def test_349_a_later_order_for_the_same_target_replaces_the_waiting_one(tmp_path):
    sess = Sess(ready=False)
    d = delivery(tmp_path, sess)
    dropped = []
    d.listeners.append(lambda item, out: dropped.append(out.channel))
    first = d.deliver(FRONT)
    d.deliver(DIRECTIVE)
    later = d.deliver({"name": "set_front_order", "arguments": {"state": "42", "order": "push"}})
    assert first.item != later.item and dropped == ["superseded"]
    # the front order goes ahead of the directive queued before it (#660)
    assert [i.order["arguments"].get("order") or i.order["name"] for i in d.queue.pending()] == \
        ["push", "set_ai_directive"]
    other = d.deliver({"name": "set_front_order", "arguments": {"state": "64", "order": "push"}})
    assert len(d.queue) == 3 and other.channel == "queued"


def test_349_the_queue_survives_a_harness_restart(tmp_path):
    sess = Sess(ready=False)
    delivery(tmp_path, sess).deliver(FRONT, "opening")
    again = delivery(tmp_path, sess)
    (item,) = again.queue.pending()
    assert item.order == FRONT and item.rule == "opening"
    sess.is_ready = True
    assert again.queue.step() and sess.sent == [FRONT]
    # a fresh launch clears it: the plan the game read carries the order
    delivery(tmp_path, Sess()).deliver(DIRECTIVE)
    live_queue.clear(tmp_path)
    assert len(delivery(tmp_path, Sess()).queue) == 0


def test_349_a_permanent_reason_does_not_queue(tmp_path):
    sess = Sess(ready=False)
    d = delivery(tmp_path, sess)
    hidden = d.deliver({"name": "design_division_template", "arguments": {}})
    assert hidden.channel == "plan" and "no live route" in hidden.text and len(d.queue) == 0
    # an order the installed tables cannot carry is refused at the post: not retried, plan order
    sess.result = lambda order: memchannel.NotReady("'Atlantis' is not a state id", transient=False)
    out = d.deliver(FRONT)
    assert out.channel == "queued"
    settled = []
    d.listeners.append(lambda item, o: settled.append(o))
    sess.is_ready = True
    assert d.queue.step()
    assert settled[0].channel == "plan" and "not a state id" in settled[0].text
    assert len(d.queue) == 0
    # a transient one is retried, never sent to the plan
    sess.result = lambda order: memchannel.NotReady("game paused")
    d.deliver(DIRECTIVE)
    d.queue.retry_s = 0.0
    assert d.queue.step() and len(d.queue) == 1 and len(settled) == 1


def test_349_apply_never_waits_thirty_seconds_for_an_ack(tmp_path):
    sess = Sess(ready=True)
    sess.block = threading.Event()                 # the game takes its time to ack
    d = delivery(tmp_path, sess, start=True, quick_s=0.3)
    try:
        started = time.monotonic()
        out = d.deliver(FRONT)
        took = time.monotonic() - started
        assert out.channel == "queued" and took < 2.0
    finally:
        sess.block.set()
        d.close()
    # ready and the ack is quick: the reply is the live result itself
    fast = delivery(tmp_path / "fast", Sess(ready=True), start=True, quick_s=5.0)
    try:
        assert fast.deliver(DIRECTIVE).channel == "live"
    finally:
        fast.close()
