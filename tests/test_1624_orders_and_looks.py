"""#1624: looks and orders on one channel. A look somebody waits for goes ahead of the background
posts, and it does not cost the orders their order:

* two orders to the same unit reach the game in the order they were given, with looks and
  background posts going on all the while;
* a look does not go ahead of an order that was at the channel before the look began;
* the front orders (and an urgent turn's orders) given before a look are the live queue's next
  posts, and the look lets them be run first, for two seconds from its beginning at the most;
* whatever was given before a look and had not been run when it was answered is named in the
  answer, so the look is never read as what that order did.

The channel here is a session on the real turn lock (chanturn.TurnLock) whose game takes one
post at a time; the live queue and the sight over it are the real ones. What is asserted is the
order the posts reach the game in and what the answers say, not how long anything took.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import chanturn, live_queue, memchannel, prelook, world_sight

STATES, COUNTRY = world_sight.op_name("states"), world_sight.op_name("country")
_AT = "[00:00:00][1939.09.01.7]: LLMB|v5|"
BLOCKS = {
    STATES: [_AT + "sight|tag=GER|q={q}|k=s",
             _AT + "sights|tag=GER|state=206|ctl=SOV|owner=SOV|core=0|cont=1|vis=1|own=2|own_weak=1|"
                   "own_org=1|ally=1|foe=3|foe_weak=1|other=0|infra=3|civ=0|mil=0|dock=0|fort=2"],
    COUNTRY: [_AT + "sight|tag=GER|q={q}|k=c",
              _AT + "sightc|tag=GER|of=SOV|stab=70|ws=90|mp_k=3200|divs=412|civ=60|mil=140|dock=5|"
                    "owned=90|ctl=75|surr=31|war=1|foe=1|ally=0|capit=0",
              _AT + "sightw|tag=GER|of=SOV|enemy=GER"],
}


def _until(cond, seconds: float = 10.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.002)
    return bool(cond())


class Channel:
    """One country's session: the real turn lock, and a game that takes one post at a time.

    ``seen``: what reached the game, in order, as ``(what, lane)``. ``gate``: cleared, the post
    that has the turn stays in its game hour until it is set again."""

    def __init__(self, hour_s: float = 0.002):
        self.lock = chanturn.TurnLock(aged_s=3600.0, back_s=5.0)
        self.hour_s, self.seq = hour_s, 0
        self.seen: list[tuple[str, str]] = []
        self.ops: dict[int, str] = {}
        self.gate = threading.Event()
        self.gate.set()
        self.channels = {"GER": SimpleNamespace(sight=self.sight)}

    def ready(self, tag=None) -> bool:
        return True

    def status(self, tag) -> str:
        return "ready"

    def post(self, tag, op_name, args, timeout_s=30.0):
        with self.lock:
            self.seq += 1
            self.ops[self.seq] = op_name
            self.seen.append((op_name, chanturn.lane()[0]))
            self.gate.wait(10)
            time.sleep(self.hour_s)
            return memchannel.Ack(self.seq, 1, (), 1, self.hour_s, 1)

    def deliver_order(self, tag, order, timeout_s=30.0):
        args = order.get("arguments") or {}
        return self.post(tag, f"{order['name']} {args.get('n', '')}".strip(), {}, timeout_s)

    def sight(self, seq):
        lines = [line.format(q=seq) for line in BLOCKS.get(self.ops.get(seq), ())]
        return {"q": seq, "lines": lines, "closed": True} if lines else None

    def what(self) -> list[str]:
        return [name for name, _lane in self.seen]


@pytest.fixture
def channel():
    return Channel()


@pytest.fixture
def queue(channel):
    made = live_queue.LiveQueue("GER", lambda: channel, idle_s=0.005, retry_s=0.01)
    yield made
    channel.gate.set()
    made.stop(wait=5.0)


def sight_on(channel, queue=None, why_not=lambda: None, log=None):
    """The responder's sight (world_sight.for_responder) over ``channel`` and ``queue``."""
    delivery = SimpleNamespace(session=channel, queue=queue, why_not_live=why_not,
                               _log=log.append if log is not None else None)
    return world_sight.for_responder("GER", delivery)


def unhurried(sight, seconds: float = 0.005):
    """``sight`` whose thread takes a moment after each answer before it asks again, as a look
    does while the interpreter is busy: time enough for a post that waits to take the turn."""
    post = sight.post

    def slow(name, args, timeout_s):
        try:
            return post(name, args, timeout_s)
        finally:
            time.sleep(seconds)

    sight.post = slow
    return sight


def front(n, state=206) -> dict:
    return {"name": "set_front_order", "arguments": {"state": state, "n": n}}


def build(n) -> dict:
    return {"name": "queue_construction", "arguments": {"n": n}}


STANDING = {"name": "diplomacy_steer", "arguments": {"target": "ITA", "action": "join_faction",
                                                     "answer": "accept"}}

# -- two orders, one unit --------------------------------------------------------------------------


def _busy(channel, sight, stop):
    """A look somebody waits for, the watch list and the poll, again and again until ``stop``."""

    def looks() -> None:
        while not stop.is_set():
            sight.look("206", peek=True)

    def watch() -> None:
        while not stop.is_set():
            sight.look("206")

    def poll() -> None:
        while not stop.is_set():
            with chanturn.background():
                channel.post("GER", "the poll", {})

    threads = [threading.Thread(target=fn, daemon=True) for fn in (looks, watch, poll)]
    for thread in threads:
        thread.start()
    return threads


def test_1624_two_orders_to_the_same_unit_reach_the_game_in_the_order_they_were_given(channel, queue):
    """Thirty orders for one front, one after another, under looks and background posts. A
    later one may replace one that still waits (that is the queue's rule for the same front);
    the game never has an earlier one after a later one, and the last it has is the last
    given."""
    sight, stop = sight_on(channel, queue), threading.Event()
    threads = _busy(channel, sight, stop)
    queue.start()
    try:
        for n in range(30):
            queue.put_order(front(n))
            time.sleep(0.004 if n % 3 else 0.0)
        assert _until(lambda: len(queue) == 0), "the queue did not drain"
    finally:
        stop.set()
        for thread in threads:
            thread.join(10)
    ran = [int(name.split()[1]) for name in channel.what() if name.startswith("set_front_order")]
    assert ran == sorted(ran) and len(set(ran)) == len(ran), ran
    assert ran[-1] == 29
    assert {lane for name, lane in channel.seen if name.startswith("set_front_order")} == {"order"}
    assert {lane for name, lane in channel.seen if name == "the poll"} == {"background"}
    # the look somebody waits for, and the watch list's
    assert {lane for name, lane in channel.seen if name == STATES} == {"look", "background"}


def test_1624_orders_that_add_up_all_reach_the_game_in_the_order_given(channel, queue):
    sight, stop = sight_on(channel, queue), threading.Event()
    threads = _busy(channel, sight, stop)
    queue.start()
    try:
        for n in range(30):
            queue.put_order(build(n))
        assert _until(lambda: len(queue) == 0), "the queue did not drain"
    finally:
        stop.set()
        for thread in threads:
            thread.join(10)
    ran = [int(name.split()[1]) for name in channel.what() if name.startswith("queue_construction")]
    assert ran == list(range(30))


# -- a look and the order it may be made to read back ---------------------------------------------


def test_1624_a_look_somebody_waits_for_is_answered_before_the_background_posts_in_line(channel):
    """The watch list's look and the poll are in line when the model looks. Its look is the
    next post the game takes, and theirs come after it."""
    sight = sight_on(channel)
    channel.gate.clear()

    def poll() -> None:
        with chanturn.background():
            channel.post("GER", "the poll", {})

    threads = [threading.Thread(target=lambda: channel.post("GER", "an order", {}), daemon=True)]
    threads[0].start()
    assert _until(lambda: channel.what() == ["an order"])           # it has the channel
    threads += [threading.Thread(target=lambda: sight.look("206"), daemon=True),
                threading.Thread(target=poll, daemon=True)]
    for thread in threads[1:]:
        thread.start()
    assert _until(lambda: len(channel.lock.waiting()) == 2)
    threads.append(threading.Thread(target=lambda: sight.look("SOV", peek=True), daemon=True))
    threads[-1].start()
    assert _until(lambda: len(channel.lock.waiting()) == 3)
    channel.gate.set()
    for thread in threads:
        thread.join(10)
    assert channel.seen[1] == (COUNTRY, "look"), channel.seen
    assert sorted(channel.seen[2:]) == sorted([(STATES, "background"), ("the poll", "background")])


def test_1624_a_look_does_not_go_ahead_of_an_order_that_was_at_the_channel_before_it(channel, queue):
    """The order asked for the channel while another post had it; the look began after that.
    The order is run first, and the look shows it: nothing is named as on its way."""
    channel.hour_s = 0.05           # the queue has marked the order as run when the look is answered
    channel.gate.clear()
    poll = threading.Thread(target=lambda: channel.post("GER", "a post in its hour", {}), daemon=True)
    poll.start()
    assert _until(lambda: channel.what() == ["a post in its hour"])
    queue.start()
    queue.put_order(build(1))
    assert _until(lambda: channel.lock.waiting() == ["order"]), "the order is not at the channel"
    answers = []
    look = threading.Thread(target=lambda: answers.append(sight_on(channel, queue).look("206", peek=True)),
                            daemon=True)
    look.start()
    assert _until(lambda: channel.lock.waiting() == ["order", "look"])
    channel.gate.set()
    look.join(10)
    poll.join(10)
    assert channel.what() == ["a post in its hour", "queue_construction 1", STATES]
    assert answers and "orders_on_their_way" not in answers[0] and answers[0]["states"]


def test_1624_a_look_lets_a_front_order_given_before_it_be_run_first(channel, queue):
    """The front order still waits in the live queue when the look begins (the drainer has not
    come to it): the look lets it go first, and then shows what it did."""
    queue.put_order(front(1))
    answers = []
    look = threading.Thread(target=lambda: answers.append(sight_on(channel, queue).look("206", peek=True)),
                            daemon=True)
    look.start()
    time.sleep(0.1)
    assert channel.what() == [], "the look did not wait for the front order"
    queue.start()                               # now the queue posts it
    look.join(10)
    assert channel.what() == ["set_front_order 1", STATES]
    assert "orders_on_their_way" not in answers[0]


def test_1624_the_wait_for_front_orders_ends_and_the_look_names_what_had_not_run(channel, queue,
                                                                                    monkeypatch):
    """A front order the game does not take (its queue is stuck behind something): the look is
    not kept for it past its bound, and says that the order is not in what it shows."""
    monkeypatch.setattr(world_sight, "ORDERS_FIRST_S", 0.2)
    queue.put_order(front(7))                   # never posted: the drainer is not running
    world_sight.spent_parts(reset=True)
    out = sight_on(channel, queue).look("206", peek=True)
    assert channel.what() == [STATES]
    note = out["orders_on_their_way"]
    assert note["count"] == 1 and note["orders"] == ["set_front_order"]
    assert "not run by the game" in note["note"] and "nothing in this answer shows" in note["note"]
    assert list(out)[:3] == ["as_of", "source", "orders_on_their_way"], "the note is cut with a long answer"
    assert world_sight.spent_parts()["orders"] >= 0.15


def test_1624_a_look_does_not_wait_for_the_other_orders_and_names_them(channel, queue):
    """Three building orders, a standing answer and a probe wait in the queue. None of them is
    next at the channel for sure, so the look does not wait; it names the three orders, and
    not the standing answer or the probe, which change nothing it shows."""
    for n in range(3):
        queue.put_order(build(n))
    queue.put_order(STANDING)
    queue.put_probe("cond", {"a": 1}, "rule-1")
    world_sight.spent_parts(reset=True)
    out = sight_on(channel, queue).look("206", peek=True)
    assert channel.what() == [STATES]
    assert out["orders_on_their_way"]["count"] == 3
    assert out["orders_on_their_way"]["orders"] == ["queue_construction"] * 3
    assert world_sight.spent_parts().get("orders", 0.0) < 0.1


def test_1624_no_look_waits_for_orders_while_the_channel_takes_no_post(channel, queue):
    """A paused game runs no order: they wait for the channel, the look does not. Its answer is
    the save's then, and still says which orders it cannot show."""
    queue.put_order(front(3))
    why = "the live channel is not ready: game paused"
    sight = sight_on(channel, queue, why_not=lambda: why)
    world_sight.spent_parts(reset=True)
    out = sight.look("206", fallback=lambda view, ident: {"view": view, "state": 206, "held_by": "SOV",
                                                          "save_date": "1939-08-01"}, peek=True)
    assert channel.what() == [] and out["live"] is False and why in out["why"]
    assert world_sight.spent_parts().get("orders", 0.0) < 0.1
    assert out["orders_on_their_way"]["orders"] == ["set_front_order"]


def test_1624_the_orders_named_are_those_not_run_when_the_first_question_was_answered():
    """A look of two questions. An order that the game runs between the two is in the second
    answer and not in the first, so the look still names it."""
    waiting, seq = ["queue_construction"], [0]

    def post(name, args, timeout_s):
        seq[0] += 1
        return memchannel.Ack(seq[0], 1, (), 1, 0.0, 1)

    def block(number):
        waiting.clear()                         # the order ran right after this answer was read
        kind = STATES if number == 1 else COUNTRY
        return {"q": number, "lines": [line.format(q=number) for line in BLOCKS[kind]]}

    sight = world_sight.LiveSight("GER", post, block,
                                  orders=lambda ago, first: [] if first else list(waiting))
    out = sight.look("206, SOV", peek=True)
    assert seq[0] == 2 and not waiting
    assert out["orders_on_their_way"]["orders"] == ["queue_construction"]


def test_1624_a_look_that_is_only_an_error_carries_no_note_and_nothing_is_added_without_orders(channel):
    sight = world_sight.LiveSight("GER", lambda *a: None, lambda seq: None,
                                  orders=lambda ago, first: [] if first else ["queue_construction"])
    assert set(sight.look("no such place anywhere", peek=True)) == {"error"}
    assert "orders_on_their_way" not in sight_on(channel).look("206", peek=True)


# -- what the queue tells a look -------------------------------------------------------------------


def test_1624_the_queue_says_which_orders_given_some_time_ago_the_game_has_not_run():
    now = [100.0]
    queue = live_queue.LiveQueue("GER", lambda: None)
    queue.fine = lambda: now[0]
    queue.put_order(build(1))
    queue.put_order(STANDING)
    queue.put_probe("cond", {"a": 1}, "rule-1")
    now[0] = 105.0
    queue.put_order(front(2))
    queue.put_order(build(3), urgent=True)
    now[0] = 110.0
    queue.put_order(build(4))
    now[0] = 120.0

    def names(since, first=False):
        return [f"{i.order['name']} {i.order['arguments']['n']}"
                for i in queue.given_ago(now[0] - since, first)]

    assert names(99.0) == []
    assert names(100.0) == ["queue_construction 1"]
    # in the order they will be posted: the front order and the urgent one first
    assert names(107.0) == ["set_front_order 2", "queue_construction 3", "queue_construction 1"]
    assert names(107.0, first=True) == ["set_front_order 2", "queue_construction 3"]
    assert len(names(200.0)) == 4 and len(queue.pending()) == 6
    # the same order given again is as old as the first time; another one for the front is new
    queue.put_order(front(2))
    assert names(107.0, first=True) == ["queue_construction 3", "set_front_order 2"]
    queue.put_order(front(5))
    assert names(107.0, first=True) == ["queue_construction 3"]
    assert names(120.0, first=True) == ["queue_construction 3", "set_front_order 5"]
    # the one being posted counts until the game has answered it
    queue.current, queue.items = queue.items[0], queue.items[1:]
    assert names(107.0, first=True) == ["queue_construction 3"]
    queue._answered = True
    assert names(107.0, first=True) == []
    # an item read from the queue's file was given in an earlier run: before any look of this one
    queue._given.clear()
    queue._answered = False
    assert len(names(0.0)) == 4


def test_1624_the_drainer_posts_orders_as_orders_and_the_rest_as_background(channel, queue):
    queue.put_order(build(1))
    queue.put_order(STANDING)
    queue.put_probe("cond", {"a": 1}, "rule-1")
    queue.put_order(front(2))
    queue.start()
    assert _until(lambda: len(queue) == 0)
    assert channel.seen == [("set_front_order 2", "order"), ("cond", "background"),
                            ("queue_construction 1", "order"), ("diplomacy_steer", "background")]


def test_1624_the_answer_of_the_post_in_flight_ends_its_wait(channel, queue):
    """While an order is settled (its ack is in, the model is being told) it has been run: a
    look that begins then neither waits for it nor names it."""
    settling, go = threading.Event(), threading.Event()

    def settle(item, result):
        settling.set()
        go.wait(10)
        return True

    queue.settle = settle
    queue.put_order(front(1))
    queue.start()
    assert settling.wait(10)
    try:
        assert [i.order["name"] for i in queue.pending("order")] == ["set_front_order"]
        assert queue.given_ago(0.0) == []
        out = sight_on(channel, queue).look("206", peek=True)
        assert "orders_on_their_way" not in out
    finally:
        go.set()


# -- a turn's looks --------------------------------------------------------------------------------


def _traffic(channel, queue, stop):
    """Orders coming in one after another and the poll, until ``stop``: a busy channel."""

    def orders() -> None:
        n = 0
        while not stop.is_set():
            queue.put_order(build(n))
            n += 1
            time.sleep(0.003)

    def poll() -> None:
        while not stop.is_set():
            with chanturn.background():
                channel.post("GER", "the poll", {})

    threads = [threading.Thread(target=fn, daemon=True) for fn in (orders, poll)]
    for thread in threads:
        thread.start()
    assert _until(lambda: len(channel.seen) >= 6)
    return threads


def test_1624_the_questions_of_one_look_are_answered_back_to_back(channel, queue):
    """A look of a state and a country is two questions. On a busy channel no order and no
    poll takes the game hour between them."""
    channel.hour_s = 0.01
    sight = unhurried(sight_on(channel, queue))
    queue.start()
    stop = threading.Event()
    threads = _traffic(channel, queue, stop)
    try:
        out = sight.look("206, SOV", peek=True)
    finally:
        stop.set()
        for thread in threads:
            thread.join(10)
    asked = [n for n, (name, lane) in enumerate(channel.seen) if lane == "look"]
    assert [channel.seen[n][0] for n in asked] == [STATES, COUNTRY] and out.get("live", True) is not False
    assert asked[1] == asked[0] + 1, channel.seen[asked[0]:asked[1] + 1]


def test_1624_a_turns_looks_are_answered_back_to_back_and_orders_given_meanwhile_wait(channel, queue):
    """The looks made for a turn are one look on the channel: the orders that come in while
    they are answered, and the watch list and the poll, do not take the game hours between
    their questions."""
    channel.hour_s = 0.01
    sight = unhurried(sight_on(channel, queue))
    queue.start()
    stop = threading.Event()
    looks = prelook.TurnLooks(sight, "GER")
    threads = _traffic(channel, queue, stop)
    try:
        looks._before_capped([206], ["SOV", "POL", "ROM"])
    finally:
        stop.set()
        for thread in threads:
            thread.join(10)
    asked = [n for n, (name, lane) in enumerate(channel.seen) if lane == "look"]
    assert len(asked) == 4 and not looks.misses, looks.misses
    between = channel.seen[asked[0]:asked[-1] + 1]
    assert [lane for _name, lane in between] == ["look"] * 4, between
    assert [look.live for look in looks.looks] == [True] * 4
