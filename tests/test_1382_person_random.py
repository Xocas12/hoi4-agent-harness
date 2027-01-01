"""#1382: a person taking parts of their country back and handing them over at random moments, also in
the middle of a model's turn, across failures, restarts and earlier saves (fixed seeds). The test
keeps its own book of what the person runs: nothing may reach the game for any of it."""

from __future__ import annotations

import json
import random

import pytest

from hoi4_harness import alerts, memchannel
from hoi4_harness.team import ledger as L
from hoi4_harness.team.gate import kind_areas
from hoi4_harness.team.roster import HEAD, PERSON
from team_world import START, alert, directive
from test_1381_team_random import NEWS, Trouble
from test_1382_your_country import SeatWorld

SPEC = "air=air,navy,politics"
AREAS = {"air": "air", "navy": "navy", "politics": "politics"}


class Hand(Trouble):
    """The same scripted models; the person sometimes acts while one of them is thinking."""

    def __init__(self, t, seed, act):
        super().__init__(t, seed)
        self.act = act

    def __call__(self, name):
        inner = super().__call__(name)

        def script(text, session):
            if not self.calm and self.rng.random() < 0.15:
                self.act()
            return inner(text, session)

        return script


def run(tmp_path, monkeypatch, seed, steps):
    monkeypatch.setattr("os.fsync", lambda fd: None)
    t = SeatWorld(tmp_path, monkeypatch, spec=SPEC, pp=1000)
    rng, mine, wrong, acts = random.Random(7000 + seed), set(), [], []

    def person():
        area = rng.choice(list(AREAS))
        if area in mine:
            mine.discard(area)                  # it starts at once
            t.crew.give(AREAS[area], [area])
            acts.append("give")
        else:
            t.crew.take_back([area])
            mine.add(area)
            acts.append("take")

    answers = [memchannel.Ack(1, 101, (), 1, 0.3, 1)] * 9 + [memchannel.Ack(1, 101, (), 2, 0.3, 1)]

    def arrives(order):
        if set(kind_areas(order["name"], order["arguments"])) & mine:
            wrong.append(order)
        return rng.choice(answers)

    t.game.answer = arrives
    hand = Hand(t, seed, person)
    t.scripts = {n: hand(n) for n in (HEAD, *AREAS)}

    def quietly(fn):
        try:
            fn()
        except OSError:
            pass

    for step in range(steps):
        roll = rng.random()
        if roll < 0.40:
            who = rng.choice(list(AREAS))
            sev = rng.choice([alerts.WAKE, alerts.URGENT])
            quietly(lambda who=who, sev=sev, step=step: t.r.fast_wake(
                [alert(NEWS[who].format(n=step), f"news {step}", sev)]))
        elif roll < 0.55:
            quietly(person)
        elif roll < 0.60 and t.hour > START + 40 * 24:
            quietly(lambda: t.tick(days=-20))
        elif roll < 0.65:
            t.restart()
        elif roll < 0.75:                       # an order with no turn and no rule behind it (#1382)
            t.r.delivery.deliver(rng.choice(hand.orders("air") or [directive()]))
        quietly(lambda: t.tick(days=rng.choice([0, 1, 5, 16]), seconds=rng.choice([1, 40, 700])))
        assert not wrong, f"step {step}: sent for an area the person runs: {wrong}"
        owners = t.crew.state.owners()
        assert {a for a in AREAS if owners[a] == PERSON} == mine, step
        rows = t.crew.ledger.rows()
        assert not [r for r in rows if r["member"] == PERSON]
        spent = sum(r["cost"].get("political_power", 0) for r in rows
                    if r["state"] in L.SPENDS and r["timeline"] == t.crew.state.timeline)
        assert spent <= 1000
    hand.calm = True
    t.game.answer = lambda order: answers[0]
    back = sorted(mine)
    mine.clear()
    for area in back:
        t.crew.give(AREAS[area], [area])
    for _ in range(6):
        for lane in t.crew.lanes.values():
            lane.offer("wake", asked=True)
        t.tick(days=1, seconds=1000)
    open_lanes = {n: lane for n, lane in t.crew.lanes.items() if not lane.closed}
    assert set(open_lanes) == {HEAD, *AREAS}
    assert not any(lane.down or lane.running or lane.fails for lane in open_lanes.values())
    t.r.close()
    return acts


@pytest.mark.parametrize("seed", range(8))
def test_1382_nothing_reaches_the_game_for_what_the_person_runs(tmp_path, monkeypatch, seed):
    run(tmp_path, monkeypatch, seed, 50)


def test_1382_the_random_run_does_take_back_and_refuse(tmp_path, monkeypatch):
    acts = run(tmp_path, monkeypatch, 30, 120)
    path = next(tmp_path.rglob("team.jsonl"))
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    seen = {r["what"] for r in rows} | {r.get("code") for r in rows}
    assert acts.count("take") > 5 and acts.count("give") > 3
    assert {"order", "refused", "rewind", "take_back", "give", "owner"} <= seen
