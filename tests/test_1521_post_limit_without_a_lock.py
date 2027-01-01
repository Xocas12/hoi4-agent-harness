"""#1521: the limit on command posts is counted without a lock between the country processes, so a slow
one holds nobody up, and a post over the limit waits its turn instead of being lost. The processes here
are real; the game is not."""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

from hoi4_harness import cmdchannel, multi_llm
from test_576_several_llm_countries import _channel, _recipe
from test_1459_unit_filter import INTERCEPT, make

ROOT = Path(__file__).resolve().parents[1]
STOPPED_S = 7.0         # longer than the 5 s the processes used to wait for the shared lock

COUNTRY = r'''
import json, sys, time
from pathlib import Path
sys.path[:0] = [sys.argv[1] + "/src", sys.argv[1] + "/tests"]
from hoi4_harness import cmdchannel, multi_llm
from test_576_several_llm_countries import Transport, _recipe

cmdchannel.recipe_version = lambda transport: 99
folder, tag, stopped = Path(sys.argv[2]), sys.argv[3], float(sys.argv[4])
channel = cmdchannel.CommandChannel(Transport(), Path("llmb_cmd.dll"))
channel.open()
channel.gate = multi_llm.CommandGate(folder, tag)
channel.post(_recipe("first"))
(folder / f"ready-{tag}").touch()
while len(list(folder.glob("ready-*"))) < 4:
    time.sleep(0.01)
if stopped:                     # it stands still in the middle of counting its next post
    asked = []
    def clock():
        asked.append(1)
        if len(asked) == 2:
            (folder / "stopped").touch()
            time.sleep(stopped)
        return time.time()
    channel.gate._clock = clock
else:
    while not (folder / "stopped").exists():
        time.sleep(0.01)
start, first, lost, sent = time.monotonic(), 0.0, [], []
for n in range(6):
    for name, flags in ((f"order {n}", 0), (f"filter {n}", cmdchannel.FLAG_AI_FILTER)):
        try:
            channel.post(_recipe(name, flags))
            sent.append(name)
            first = first or time.monotonic() - start
        except cmdchannel.NotReady as exc:
            lost.append(f"{name}: {exc}")
print(json.dumps({"tag": tag, "sent": sent, "lost": lost, "first": first}))
'''


def test_1521_a_country_that_stands_still_holds_up_nobody_and_no_order_is_lost(tmp_path):
    procs = [subprocess.Popen([sys.executable, "-c", COUNTRY, str(ROOT), str(tmp_path), tag, str(s)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for tag, s in (("SOV", STOPPED_S), ("GER", 0), ("ENG", 0), ("FRA", 0))]
    try:
        said = [p.communicate(timeout=90) for p in procs]
    finally:
        for p in procs:
            p.kill()
    assert [p.returncode for p in procs] == [0] * 4, [err[-600:] for _out, err in said]
    got = {r["tag"]: r for r in (json.loads(out) for out, _err in said)}
    assert {t: r["lost"] for t, r in got.items()} == dict.fromkeys(got, [])
    assert all(got[t]["first"] < STOPPED_S - 1 for t in ("GER", "ENG", "FRA"))      # they did not wait for it
    asked = [f"{kind} {n}" for n in range(6) for kind in ("order", "filter")]
    assert all(r["sent"] == asked for r in got.values())                # each in the order it asked


def _until(true, seconds=30.0):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end
        time.sleep(0.001)


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def sleep(self, s):
        self.now += s


def _gate(folder, tag, clock, **kw):
    return multi_llm.CommandGate(folder, tag, clock=clock, sleep=clock.sleep, **kw)


def test_1521_the_limits_still_hold_across_the_countries(tmp_path):
    clock = Clock()
    gates = [_gate(tmp_path, t, clock, per_country=4, per_session=10) for t in ("GER", "SOV", "ENG", "FRA")]
    went = []
    for _ in range(10):
        for gate in gates:
            gate.take()
            went.append((clock.now, gate.tag))
    for at, tag in went:
        window = [t for s, t in went if at - 0.999 < s <= at]
        assert len(window) <= 10 and window.count(tag) <= 4
    assert clock.now < 105                              # 40 posts at 10 a second: no slower than that


def test_1521_a_country_with_no_post_gets_through_a_session_the_others_fill(tmp_path):
    clock = Clock()
    full = _gate(tmp_path, "GER", clock, per_country=100, per_session=3)

    def sleep(s):
        clock.now += s
        full._stamps = [clock.now] * 3                  # the others fill every gap at once
        full._write()
    sleep(0)
    eng = multi_llm.CommandGate(tmp_path, "ENG", per_session=3, clock=clock, sleep=sleep)
    assert multi_llm.FAIR_S <= eng.take("order") < multi_llm.FAIR_S + 0.2


def test_1521_orders_and_upkeep_take_turns_each_in_its_own_order(tmp_path):
    clock = Clock()
    gate = multi_llm.CommandGate(tmp_path, "GER", per_country=1, wait_s=1000, clock=clock,
                                 sleep=lambda s: time.sleep(0.002))
    gate.take("an order")                               # the second is full: the rest wait
    went, threads = [], []

    def post(kind, n):
        gate.take(kind, upkeep=kind == "filter")
        went.append((kind, n))
    for kind in ("filter",) * 4 + ("order",) * 4:
        n = len(threads)
        threads.append(threading.Thread(target=post, args=(kind, n), daemon=True))
        threads[-1].start()
        _until(lambda n=n: sum(map(len, gate._lanes)) == n + 1)
    for n in range(8):
        clock.now += 1.5
        _until(lambda n=n: len(went) == n + 1)
    assert went == [("filter", 0), ("order", 4), ("filter", 1), ("order", 5),
                    ("filter", 2), ("order", 6), ("filter", 3), ("order", 7)]
    for t in threads:
        t.join(10)
    assert not any(gate._lanes)


def test_1521_the_channel_says_which_posts_are_upkeep(tmp_path, monkeypatch):
    monkeypatch.setattr(cmdchannel, "recipe_version", lambda transport: 99)
    channel, asked = _channel(tmp_path, "GER"), []
    channel.gate.take = lambda name, upkeep=False: asked.append((name, upkeep))
    for name, flags in (("CAutosave", 0), ("list", cmdchannel.FLAG_AI_FILTER),
                        ("hold", cmdchannel.FLAG_HOLD), ("calls", cmdchannel.FLAG_CALL_HOLD)):
        channel.post(_recipe(name, flags))
    assert asked == [("CAutosave", False), ("list", True), ("hold", True), ("calls", True)]


def test_1521_an_order_held_back_to_the_end_is_named_with_the_reason(tmp_path):
    """What the route answers is what the LLM's next prompt says of its rule."""
    clock = Clock()
    gate = _gate(tmp_path, "ENG", clock, per_country=0)
    channel = _channel(tmp_path, "ENG")
    channel.gate = gate
    route, _game, _t = make()
    route.channel = lambda: channel
    route._save = lambda ch: route._post(ch, "CAutosave", flag=1)
    got = route(INTERCEPT)
    assert clock.now - 100 >= multi_llm.POST_WAIT_S and not got.ok and got.guard
    assert got.text.startswith("wing_order not posted: CAutosave: NotReady: rate limit: ")
    assert got.text.endswith("CAutosave is held back") and not channel.transport.sent
