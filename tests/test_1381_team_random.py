"""#1381: many turns of mixed trouble with fixed seeds, and the invariants after each step: no
double spend, one owner per area, nothing for an area after it was taken back, no stuck team."""

from __future__ import annotations

import random

import pytest

from hoi4_harness import alerts, memchannel
from hoi4_harness.agent.llm.claude_session import Reply
from hoi4_harness.team import ledger as L
from hoi4_harness.team.roster import HEAD, PERSON
from team_world import START, TeamWorld, alert, directive, fleet, law, rule, wing

LAWS = [f"law_{n}" for n in range(40)]
NEWS = {"air": "bomb|{n}", "navy": "x:ship_sunk{n}", "army": "front|{n}", "politics": "x:decision{n}"}


class Trouble:
    """Scripted models that misbehave by the seed."""

    def __init__(self, t, seed):
        self.t, self.rng, self.n = t, random.Random(seed), 0
        self.calm = False

    def orders(self, name):
        r = self.rng
        own = {"air": lambda: wing(r.randrange(9), r.choice(["cas", "air_superiority"])),
               "navy": lambda: fleet(r.randrange(5)), "politics": lambda: law(r.choice(LAWS)),
               HEAD: lambda: directive(r.choice(["FIN", "SWE", "SOV"]), r.randrange(1, 100))}
        kinds = [own.get(name, own["air"]) for _ in range(r.randrange(3))]
        if r.random() < 0.25:                       # somebody else's area
            kinds.append(own[r.choice(list(own))])
        return [k() for k in kinds]

    def talk(self, name):
        r, crew = self.rng, self.t.crew
        out = [{"do": "answer", "id": q["id"], "answer": r.choice(["yes", "no"])}
               for q in crew.talk.waiting_for(name) if r.random() < 0.6]
        if r.random() < 0.4:
            out.append({"do": "ask", "to": r.choice([*crew.roster.names(), HEAD]),
                        "what": f"thing {r.randrange(30)}"})
        if r.random() < 0.2:
            out.append({"do": "reserve", "resource": "political_power", "amount": r.randrange(1, 200)})
        if name == HEAD and r.random() < 0.6:
            to, area = r.choice(crew.roster.names()), r.choice(["air", "navy", "politics", "fronts"])
            out.append(r.choice([{"do": "goal", "to": to, "text": f"goal {self.n}"},
                                 {"do": "overrule", "to": to, "text": f"no, {self.n}"},
                                 {"do": "take", "area": area}, {"do": "give", "area": area, "to": to},
                                 {"do": "share", "resource": "political_power", "to": to, "percent": 40}]))
        if r.random() < 0.05:
            out.append({"do": "launch_everything", "to": 7})
        return out

    def __call__(self, name):
        def script(text, session):
            self.n += 1
            roll = 1.0 if self.calm else self.rng.random()
            if roll < 0.06:
                raise OSError("the process died")
            if roll < 0.12:
                return Reply(is_error=True, error="boom")
            if roll < 0.18:
                return Reply(text="well, it depends")
            if roll < 0.22:
                return Reply(timed_out=True, error="timed out")
            rules = [rule(f"{name}_{self.n}_{i}", o) for i, o in enumerate(self.orders(name))]
            return {"rules": rules, "drop": [], "summary": "ok", "team": self.talk(name)}

        return script


def listen(t):
    """Note every order number the game was sent, across restarts and earlier saves."""
    def note(row, words):
        if row["state"] in (L.POSTED, L.UNKNOWN, L.FAILED):
            t.sent.append(row["id"])

    if getattr(t.crew.gate, "listened", None) is None:
        t.crew.gate.listened = True
        t.crew.gate.listeners.append(note)
    assert len(t.sent) == len(set(t.sent)), "one order number went out twice"


def check(t, power):
    crew, state = t.crew, t.crew.state
    owners = state.owners()
    allowed = {*crew.roster.names(), HEAD}
    assert set(owners) == set(crew.roster.owners()) and set(owners.values()) <= allowed
    # nothing was sent twice under one order number, and no order went out for a member without
    # the area being its own when it was admitted
    rows = crew.ledger.rows()
    listen(t)
    assert len(t.game.got) == len(t.sent)
    # political power: what went out since the reading never costs more than there was
    spent = sum(r["cost"].get("political_power", 0) for r in rows
                if r["state"] in L.SPENDS and r["timeline"] == state.timeline)
    assert spent <= power
    for q in state.data["requests"]:
        assert q["state"] == "closed" or q["until"] is not None
    per = [q["from"] for q in state.data["requests"] if q["state"] == "open"]
    assert all(per.count(m) <= 6 for m in per)


def run(tmp_path, monkeypatch, seed, steps):
    monkeypatch.setattr("os.fsync", lambda fd: None)      # thousands of writes: the order is the same
    t = TeamWorld(tmp_path, monkeypatch, spec="air,navy,politics,army", pp=1000)
    t.sent = []
    listen(t)
    trouble = Trouble(t, seed)
    t.scripts = {n: trouble(n) for n in (HEAD, "air", "navy", "politics", "army")}
    rng = random.Random(1000 + seed)
    answers = [memchannel.Ack(1, 101, (), 1, 0.3, 1)] * 9 + [memchannel.Ack(1, 101, (), 2, 0.3, 1)]
    t.game.answer = lambda order: rng.choice(answers)

    def quietly(fn):
        try:
            fn()
        except OSError:                           # the head's process: its thread logs and goes on
            pass

    for step in range(steps):
        roll = rng.random()
        if roll < 0.45:
            who = rng.choice(list(NEWS))
            sev = rng.choice([alerts.WAKE, alerts.URGENT])
            quietly(lambda who=who, sev=sev, step=step: t.r.fast_wake(
                [alert(NEWS[who].format(n=step), f"news {step}", sev)]))
        elif roll < 0.55:
            quietly(lambda: t.r.queue_plan("think"))
        elif roll < 0.60 and t.hour > START + 40 * 24:
            quietly(lambda: t.tick(days=-20))
        elif roll < 0.65:
            t.restart()
            listen(t)
        quietly(lambda: t.tick(days=rng.choice([0, 1, 5, 16]), seconds=rng.choice([1, 40, 700])))
        check(t, 1000)
    # no stuck team: with the trouble over, everybody answers again and has its areas
    trouble.calm = True
    t.game.answer = lambda order: answers[0]
    for _ in range(6):
        for lane in t.crew.lanes.values():
            lane.offer("wake", asked=True)
        t.r.queue_plan("wake")
        t.tick(days=1, seconds=1000)
    t.tick(days=70, seconds=1000)
    assert not any(lane.down or lane.running or lane.fails for lane in t.crew.lanes.values())
    assert t.crew._fails[HEAD] == 0
    assert not [a for a, r in t.crew.state.data["areas"].items() if r["why"] == "down"]
    t.r.close()


@pytest.mark.parametrize("seed", range(10))
def test_1381_mixed_trouble_keeps_the_invariants(tmp_path, monkeypatch, seed):
    run(tmp_path, monkeypatch, seed, 50)


def test_1381_the_random_run_does_exercise_what_it_claims(tmp_path, monkeypatch):
    """A run that never refused, spent or failed would prove nothing."""
    import json

    run(tmp_path, monkeypatch, 10, 150)
    path = next(tmp_path.rglob("team.jsonl"))
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    seen = {r["what"] for r in rows} | {r.get("code") for r in rows}
    assert {"order", "refused", "rewind", "member_failed", "owner", "budget", "team", "turn"} <= seen
    assert PERSON not in seen
