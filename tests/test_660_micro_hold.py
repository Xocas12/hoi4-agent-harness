"""#660: what still stopped front micro after #642 in rehearsal 10.

(a) The game's check refused every CStrategicRedeploymentCommand (its strategic path search found
no route to a target on the front); the controller now asks the division again in a later hour as
a CMoveCommand, its own row, inside the caps. Since #810 it first tries another province of the
state as a redeployment, and marches after tactical.RETARGETS refused provinces. (b) An intent whose queued
steering was replaced by the very same order at the same state (another intent's identical post)
waits for the item that carries it on, instead of going to the mod route. (c) Front orders go
ahead of the other queued orders. Fakes only: the command DLL of test_530, the live queue and
delivery of test_349."""

from __future__ import annotations

import json
from types import SimpleNamespace

from hoi4_harness import front_intent, live_queue
from hoi4_harness.baked import Delivered
from hoi4_harness.micro import tactical
from test_349_queue import DIRECTIVE, Sess, delivery
from test_530_front_intent import (
    MOVE_RVA,
    REDEPLOY_RVA,
    Transport,
    decode,
    div,
    make_desk,
    rows,
)
from test_639_micro_lands import Queue, desk_for, six, units


class NoRail(Transport):
    """A command DLL whose game refuses every strategic redeployment (rehearsal 10: 95 of 95,
    ``posted=0|guard=1``) and takes every CMoveCommand, except for the unit ids in ``guard``."""

    def send(self, message):
        self.sent.append(message)
        got = decode(message)
        refused = got["ctor"] == REDEPLOY_RVA or got["unit_id"] in self.guard
        self._acks.append(f"LLMB|v5|dll|ack|seq={got['seq']}|ctor=0x{got['ctor']:x}|"
                          f"posted={0 if refused else 1}|guard={1 if refused else 0}|us=40")


def sent(t):
    return [(decode(m)["unit_id"], "move" if decode(m)["ctor"] == MOVE_RVA else "redeploy",
             decode(m)["province"]) for m in t.sent]


# --- (a) a refused redeployment is asked again as a march -----------------------------------------

def test_660_a_redeploy_the_guard_refuses_is_retried_as_a_cmove_after_the_retargets(tmp_path):
    t = NoRail()
    desk, _, clock = make_desk(tmp_path, [div(1, 10, org=90)], transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})   # 1 and 3 do not touch
    desk.tick()
    assert sent(t) == [(1, "redeploy", 30)]
    (refused,) = rows(tmp_path, "refused by the game")
    assert refused["command"] == "CStrategicRedeploymentCommand" and refused["division"] == "1:51"
    assert desk.book.at(1).march == ["1:51"] and desk.book.at(1).ordered == []
    desk.tick()
    assert len(t.sent) == 1                          # one order per division per hour: not this hour
    clock["hour"] += 1
    desk.tick()                                      # #810: another province first
    assert sent(t) == [(1, "redeploy", 30), (1, "redeploy", 31)]
    assert "CMoveCommand in a later hour" in rows(tmp_path, "refused by the game")[1]["then"]
    clock["hour"] += 1
    desk.tick()
    assert sent(t) == [(1, "redeploy", 30), (1, "redeploy", 31), (1, "move", 30)]
    (posted,) = rows(tmp_path, "posted")
    assert posted["command"] == "CMoveCommand" and posted["retry"] is True
    assert posted["instead_of"] == "CStrategicRedeploymentCommand" and posted["province"] == 30
    assert "as a march: the game refused strategic redeployments to provinces 30, 31" in posted["reason"]
    intent = desk.book.at(1)
    assert intent.ordered == ["1:51"] and intent.status == "done"
    # kept across a restart
    assert front_intent.Book(tmp_path).at(1).march == ["1:51"]


def test_660_after_the_retargets_the_rest_of_the_intent_goes_as_marches_inside_the_caps(tmp_path):
    t = NoRail()
    divisions = [div(n, 10 + n % 3, org=n) for n in range(1, 16)]
    desk, _, clock = make_desk(tmp_path, divisions, transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 12})
    desk.tick()
    # the strongest is refused as a redeployment; the rest of the pass was aimed there (#810)
    assert sent(t) == [(15, "redeploy", 30)]
    clock["hour"] += 1
    desk.tick()
    assert sent(t)[1:] == [(14, "redeploy", 31)]     # the next strongest, another province
    clock["hour"] += 1
    desk.tick()
    first = sent(t)[2:]
    # two provinces refused: the hour's ten go as marches at once
    assert [k for _, k, _ in first] == ["move"] * tactical.PER_HOUR
    assert len({u for u, _, _ in first}) == len(first)         # one order per division an hour
    clock["hour"] += 1
    desk.tick()
    second = sent(t)[2 + len(first):]
    # the next hour: the two still owed (12 - 10), as marches; the refused ones went behind the
    # divisions not tried yet, as every refused division does
    assert [k for _, k, _ in second] == ["move"] * 2 and not {14, 15} & {u for u, _, _ in second}
    intent = desk.book.at(1)
    assert len(intent.ordered) == 12 and intent.status == "done"
    assert intent.march == ["15:51", "14:51"] and intent.refused_at == [30, 31]
    assert all(r["command"] == "CMoveCommand" and r["instead_of"] == "CStrategicRedeploymentCommand"
               for r in rows(tmp_path, "posted"))


def test_660_a_division_refused_both_ways_is_still_given_up_after_max_tries(tmp_path):
    t = NoRail()
    t.guard = {1}                                    # the game refuses its march as well
    desk, _, clock = make_desk(tmp_path, [div(1, 10)], transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})
    for _ in range(8):
        desk.tick()
        clock["hour"] += 1
    assert sent(t) == [(1, "redeploy", 30), (1, "redeploy", 31)] + \
        [(1, "move", 30)] * (tactical.MAX_TRIES - tactical.RETARGETS)
    done = rows(tmp_path, "done")
    assert len(done) == 1 and done[0]["short"] == 1


def test_660_a_move_between_touching_states_and_an_accepted_redeploy_are_unchanged(tmp_path):
    t = Transport()                                  # the game takes the redeployment
    desk, _, _ = make_desk(tmp_path, [div(1, 10), div(2, 11)], transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 2})
    desk.tick()
    assert {decode(m)["ctor"] for m in t.sent} == {REDEPLOY_RVA}
    assert desk.book.at(1).march == [] and "instead_of" not in rows(tmp_path, "posted")[0]


# --- (b) the same order at the same state from another intent ---------------------------------------

def two_intents(tmp_path, q, t, divisions=None):
    live = divisions or [div(1, 10, org=80), div(2, 11, org=70), div(3, 20, org=60),
                         div(4, 21, org=50)]
    desk, hour = desk_for(tmp_path, live, q, t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})
    desk.call({"action": "move", "state": 2, "to_state": 3, "divisions": 1})
    return desk, hour


def test_660_steering_replaced_by_the_same_order_keeps_waiting_and_goes_out_when_it_lands(tmp_path):
    q, t = Queue(), Transport()
    desk, _ = two_intents(tmp_path, q, t)
    # q1 thin 1, q2 reinforce 3 (i1); q3 thin 2, q4 reinforce 3 (i2): the queue keeps q4 only
    assert [p["item"] for p in desk.book.at(1).posts] == ["q1", "q2"]
    same = ("set_front_order dropped from the live queue: replaced by the same set_front_order "
            "order, still queued (same_as q4)")
    desk.on_settled(SimpleNamespace(id="q2"), Delivered("superseded", True, text=same))
    desk.on_settled(SimpleNamespace(id="q1"), Delivered("live", True, text="ack thin 1"))
    desk.on_settled(SimpleNamespace(id="q3"), Delivered("live", True, text="ack thin 2"))
    assert desk.tick() == [] and units(t) == []
    i1 = desk.book.at(1)
    assert i1.route == "command" and i1.waiting == ["steering"]       # not the mod route
    assert i1.posts[1]["item"] == "q4" and i1.posts[1]["channel"] == "queued"
    assert "queued again by the same order (item q4)" in i1.posts[1]["text"]
    assert "to the mod route" not in [r.get("change") for r in rows(tmp_path, "intent")]
    desk.on_settled(SimpleNamespace(id="q4"), Delivered("live", True, text="ack reinforce 3"))
    desk.tick()
    assert sorted(units(t)) == [1, 3]                # both intents give their unit orders
    assert desk.book.at(1).posts[1]["channel"] == "live"


def test_660_the_survivors_answer_may_come_before_the_drop_that_names_it(tmp_path):
    q, t = Queue(), Transport()
    desk, _ = two_intents(tmp_path, q, t)
    same = "replaced by the same set_front_order order, still queued (same_as q4)"
    for ident in ("q1", "q3", "q4"):
        desk.on_settled(SimpleNamespace(id=ident), Delivered("live", True, text="ack"))
    desk.on_settled(SimpleNamespace(id="q2"), Delivered("superseded", True, text=same))
    desk.tick()
    assert sorted(units(t)) == [1, 3] and desk.book.at(1).posts[1]["channel"] == "live"


def test_660_a_different_order_at_the_state_still_sends_it_to_the_mod_route(tmp_path):
    q, t = Queue(), Transport()
    desk, _ = desk_for(tmp_path, six(), q, t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 3})
    other = ("set_front_order dropped from the live queue: replaced by a later set_front_order "
             "order")
    desk.on_settled(SimpleNamespace(id="q2"), Delivered("superseded", True, text=other))
    desk.tick()
    assert units(t) == [] and desk.book.at(1).route == "mod"


def test_660_the_same_order_is_followed_through_the_real_queue_and_after_a_restart(tmp_path):
    sess = Sess(ready=False)
    d = delivery(tmp_path, sess)
    t = Transport()
    desk, _ = two_intents(tmp_path, SimpleNamespace(deliver=d.deliver), t)
    d.listeners.append(desk.on_settled)
    drop = [r for r in json.loads("[" + ",".join((tmp_path / "deliver.jsonl").read_text()
                                                 .splitlines()) + "]")
            if r.get("channel") == "superseded"]
    assert len(drop) == 1 and live_queue.same_as(drop[0]["why"])     # the queue says "the same"
    assert len(d.queue) == 3                                          # thin 1, thin 2, reinforce 3
    # a restart before the queue drains: a new desk on the same book, its listener registered late
    desk2, _ = desk_for(tmp_path, [div(1, 10, org=80), div(2, 11, org=70), div(3, 20, org=60),
                                   div(4, 21, org=50)], Queue(), t)
    sess.is_ready = True
    while d.queue.step():
        pass
    desk2.tick()
    assert sorted(units(t)) == [1, 3]
    assert desk2.book.at(1).route == "command" and desk2.book.at(2).route == "command"


# --- (c) front orders go ahead of the other queued orders -------------------------------------------

def test_660_a_front_order_goes_ahead_of_the_startup_backlog(tmp_path):
    sess = Sess(ready=False)
    d = delivery(tmp_path, sess)
    for n in range(47):                              # rehearsal 10: ~47 items after the load
        d.deliver({"name": "set_ai_directive", "arguments": {"directive": "invade", "target": f"T{n}"}})
    d.queue.put_probe("cond", {"id": 1}, "probe|1")
    thin = d.deliver({"name": "set_front_order", "arguments": {"state": 91, "order": "thin"}})
    reinforce = d.deliver({"name": "set_front_order", "arguments": {"state": 86, "order": "reinforce"}})
    assert thin.channel == reinforce.channel == "queued"
    names = [(i.order or {}).get("name", i.op) for i in d.queue.pending()]
    # #764: the probe comes after the front orders and before the backlog
    assert names[:3] == ["set_front_order", "set_front_order", "cond"]
    order = [i.order["arguments"].get("order") for i in d.queue.pending()[:2]]
    assert order == ["thin", "reinforce"]            # first in, first out among front orders
    sess.is_ready = True
    d.queue.step()
    d.queue.step()
    assert [o["name"] for o in sess.sent] == ["set_front_order", "set_front_order"]
    # a later front order still goes behind the front orders queued before it
    q = live_queue.LiveQueue("GER", lambda: None)
    q.put_order(DIRECTIVE)
    q.put_order({"name": "set_front_order", "arguments": {"state": 1, "order": "hold"}})
    q.put_order({"name": "set_front_order", "arguments": {"state": 2, "order": "hold"}})
    assert [i.order["arguments"].get("state") for i in q.pending()] == [1, 2, None]


def test_660_same_as_reads_only_the_queues_own_mark():
    assert live_queue.same_as("replaced by the same x order, still queued (same_as ab12)") == "ab12"
    assert live_queue.same_as("replaced by a later set_front_order order") is None
    assert live_queue.same_as("") is None
