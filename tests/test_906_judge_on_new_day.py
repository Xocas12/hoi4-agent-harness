"""#906: the live-rule judge ran only in the responder's tick and after a probe's ack. In
livechecks session B1 a long SOV tick (planning turns, desk questions, chat replies) held it up,
so a conditional goal review fired 17 game days after its focus completed."""

from __future__ import annotations

import time

from hoi4_harness import live_rules
from test_349_live_rules import Rig, state_line

STAMP_DAY = "[12:00:00][1939.9.{d}.{h}]"


def day_line(d: int, h: int) -> str:
    return f"{STAMP_DAY.format(d=d, h=h)}: LLMB|v5|state|tag=GER|pp=50|stab=60|ws=40"


def test_906_a_new_game_day_on_the_lines_judges_without_the_tick(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.on_day = rig.rules.tick                  # the responder hands it to its judge thread
    rig.rules.add({"id": "war", "when": {"at_war_with": "POL"}, "do": []})
    rig.lines(day_line(1, 1))                          # the first day seen: nothing judged yet
    assert rig.probes == []
    rig.lines(day_line(2, 1))                          # a new day: judged, so the rule is probed
    assert rig.probes == [("at_war_with:POL", "war")]
    rig.rules.answer("at_war_with:POL", 1)
    rig.lines(day_line(3, 1))
    assert rig.fired == ["war"]


def test_906_judged_once_per_new_day_not_per_batch_or_hour(tmp_path):
    rig = Rig(tmp_path)
    calls = []
    rig.rules.on_day = lambda: calls.append(1)
    for h in range(1, 24):
        rig.lines(state_line(h, 50))                   # one day, 23 batches
    assert calls == []
    rig.lines(day_line(2, 1), day_line(2, 2))
    rig.lines(day_line(2, 5))
    assert calls == [1]
    rig.lines(day_line(1, 3))                          # an earlier stamp (a load) is no new day
    assert calls == [1]


def test_906_the_responder_judges_on_its_judge_thread_when_a_day_passes(tmp_path, monkeypatch):
    from hoi4_harness import baked
    from test_349_queue import Sess
    from test_baked_chat import World

    sess = Sess(ready=True)
    w = World(tmp_path, monkeypatch)
    r = w.responder("GER", live=sess)
    r.delivery = baked.Delivery("GER", sess, enabled=True, run_dir=tmp_path / "run", queue=True,
                                start=False)
    r.live = True
    r._wire_live()
    assert r.live_rules.on_day == r._judge_soon
    judged = []
    monkeypatch.setattr(r.live_rules, "tick", lambda: judged.append(1) or [])
    r.live_rules.on_batch({"stamp": (1939, 9, 1, 3)})
    r.live_rules.on_batch({"stamp": (1939, 9, 2, 3)})  # no tick() called by the test
    for _ in range(100):
        if judged:
            break
        time.sleep(0.02)
    assert judged


def test_906_an_on_day_that_raises_does_not_stop_the_lines(tmp_path):
    logged = []
    rules = live_rules.LiveRules("GER", tmp_path, fire=lambda r: None, probe=lambda *a: None,
                                 log=logged.append)
    rules.on_day = lambda: 1 / 0
    rules.on_batch({"stamp": (1939, 9, 1, 3)})
    rules.on_batch({"stamp": (1939, 9, 2, 3), "numbers": {"pp": 7.0}})
    assert rules.facts["pp"] == 7.0 and any("new day" in m for m in logged)
