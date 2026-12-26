"""#764: after a load 64 to 100 orders wait in the live queue and go out one a game hour; a
condition probe and an urgent turn's order go ahead of that backlog, and a probe asked again
while the same probe waits keeps its place.

Rehearsal 10 S5: 87 cond probes were each dropped as "replaced by a later cond order" before
any was posted; speed-5 soak ger-1939b: the first probe was acked 205 s into the leg, after
Poland had capitulated.
"""

from __future__ import annotations

from hoi4_harness import live_queue
from test_349_queue import Sess, delivery


def _steer(n):
    return {"name": "diplomacy_steer", "arguments": {"target": f"T{n:02d}", "action": "accept"}}


def _names(d):
    return [(i.kind, (i.order or {}).get("name") or i.op) for i in d.queue.pending()]


def test_764_a_probe_goes_ahead_of_the_startup_backlog(tmp_path):
    d = delivery(tmp_path, Sess(ready=False))
    for n in range(80):
        d.deliver(_steer(n))
    d.probe("cond", {"item": "capitulated:POL"}, "cond|capitulated:POL", "after_poland")
    assert _names(d)[0] == ("probe", "cond")


def test_764_an_urgent_turns_order_goes_ahead_of_probes_and_the_backlog(tmp_path):
    d = delivery(tmp_path, Sess(ready=False))
    for n in range(80):
        d.deliver(_steer(n))
    d.probe("cond", {"item": "at_war:yes"}, "cond|at_war:yes", "r1")
    with d.urgent_scope():
        d.deliver({"name": "set_ai_directive", "arguments": {"directive": "invade", "target": "DEN"}})
    d.deliver({"name": "set_ai_directive", "arguments": {"directive": "invade", "target": "NOR"}})
    names = _names(d)
    assert names[0] == ("order", "set_ai_directive") and names[1] == ("probe", "cond")
    assert d.queue.pending()[0].urgent and not d.queue.pending()[-1].urgent
    assert names[-1] == ("order", "set_ai_directive")             # outside the scope: the back


def test_764_a_probe_asked_again_keeps_its_place(tmp_path):
    dropped = []
    q = live_queue.LiveQueue("GER", lambda: None, on_drop=lambda item, why: dropped.append(why))
    first = q.put_probe("cond", {"item": "capitulated:POL"}, "cond|capitulated:POL", "r")
    q.put_probe("cond", {"item": "at_war:yes"}, "cond|at_war:yes", "r2")
    again = q.put_probe("cond", {"item": "capitulated:POL"}, "cond|capitulated:POL", "r")
    assert again is first and q.pending()[0] is first and dropped == []


def test_764_front_orders_still_lead_and_orders_keep_their_order(tmp_path):
    d = delivery(tmp_path, Sess(ready=False))
    d.deliver(_steer(1))
    d.deliver(_steer(2))
    d.deliver({"name": "set_front_order", "arguments": {"state": "42", "order": "hold"}})
    targets = [((i.order or {}).get("arguments") or {}).get("target") for i in d.queue.pending()]
    assert _names(d)[0] == ("order", "set_front_order") and targets[1:] == ["T01", "T02"]
