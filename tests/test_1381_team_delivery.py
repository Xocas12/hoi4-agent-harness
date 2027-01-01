"""#1381: the team's gate on the real delivery and live queue, and no change without a team."""

from __future__ import annotations

from hoi4_harness import baked
from hoi4_harness.team import ledger as L
from hoi4_harness.team.roster import PERSON
from test_349_queue import Sess, delivery
from test_1381_team_core import Rig


def steer(who="SOV", action="accept"):
    return {"name": "diplomacy_steer", "arguments": {"target": who, "action": action}}


def gated(tmp_path, ready=True):
    sess = Sess(ready=ready)
    d, a = delivery(tmp_path, sess), Rig(tmp_path / "team")
    d.use_gate(a.gate)
    return d, a, sess


def test_1381_without_a_team_nothing_asks_a_gate(tmp_path):
    d = delivery(tmp_path, Sess(ready=False))
    assert d.gate is None and d.queue.gate is None
    assert d.deliver(steer()).channel == "queued"
    assert not list(tmp_path.glob("team*"))


def test_1381_an_order_through_the_real_queue_is_followed_to_its_end(tmp_path):
    d, a, sess = gated(tmp_path, ready=False)
    with a.gate.acting(a.gate.begin("politics")):
        out = d.deliver(steer(), "r1")
    row = a.ledger.rows()[-1]
    assert out.channel == "queued" and row["state"] == L.QUEUED and row["items"] == [out.item]
    sess.is_ready = True
    assert d.queue.step()
    assert row["state"] == L.POSTED and row["posted_hour"] == a.state.hour


def test_1381_a_refused_order_never_reaches_the_queue_and_leaves_the_rule(tmp_path):
    d, a, _s = gated(tmp_path, ready=False)
    rule = {"id": "r1", "when": {"always": True}, "do": [steer()]}
    with a.gate.acting(a.gate.begin("air")):
        kept, results = baked.deliver_rule(d, rule)
    assert kept is None and results[0].channel == "refused" and "run by politics" in results[0].text
    assert d.queue.pending() == []


def test_1381_the_queue_asks_again_right_before_the_write(tmp_path):
    d, a, sess = gated(tmp_path, ready=False)
    with a.gate.acting(a.gate.begin("politics")):
        d.deliver(steer())
    with a.state.change() as s:
        s.set_owner("diplomacy", PERSON)
    sess.is_ready = True
    assert d.queue.step() and not sess.sent
    row = a.ledger.rows()[-1]
    assert row["state"] == L.CANCELLED and "run by person" in row["why"]


def test_1381_a_gate_that_fails_in_the_queue_stops_the_order(tmp_path):
    d, a, sess = gated(tmp_path, ready=False)
    with a.gate.acting(a.gate.begin("politics")):
        d.deliver(steer())
    a.gate.may_post = lambda item: 1 / 0
    sess.is_ready = True
    assert d.queue.step() and not sess.sent


def test_1381_orders_taken_back_leave_the_queue(tmp_path):
    d, a, _s = gated(tmp_path, ready=False)
    with a.gate.acting(a.gate.begin("politics")):
        d.deliver(steer("SOV"))
        d.deliver(steer("ITA"))
    out = a.gate.withdraw(lambda r: r["order"]["arguments"]["target"] == "SOV", "taken back",
                          cancel=d.queue.cancel)
    assert len(out["cancelled"]) == 1 and len(d.queue.pending()) == 1
    states = {r["order"]["arguments"]["target"]: r["state"] for r in a.ledger.rows()}
    assert states["SOV"] in (L.CANCELLED, L.SUPERSEDED) and states["ITA"] == L.QUEUED


def test_1381_an_order_of_several_posts_is_done_when_all_are(tmp_path):
    d, a, sess = gated(tmp_path, ready=False)

    def two(order, rule):
        d.deliver(steer("SOV"))
        return d.deliver(steer("ITA"))

    d.command_routes["diplomacy_act"] = two
    with a.gate.acting(a.gate.begin("politics")):
        d.deliver({"name": "diplomacy_act", "arguments": {"target": "SOV"}})
    row = a.ledger.rows()[-1]
    assert len(a.ledger.rows()) == 1 and len(row["items"]) == 2
    sess.is_ready = True
    assert d.queue.step() and row["state"] == L.QUEUED
    assert d.queue.step() and row["state"] == L.POSTED and len(sess.sent) == 2
