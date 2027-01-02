"""#357: in a war, op 25's answers went stale before tick() judged them, so no rule whose
condition the game answers ever fired (the 2026-12-18 rehearsal: norway_finish_push and
sea_lion_prep, answered true, re-probed for months)."""

from __future__ import annotations

import io
import threading
from types import SimpleNamespace

from hoi4_harness import baked, cli, live_rules
from hoi4_harness.perception import Perception

ORDER = {"name": "set_ai_posture", "arguments": {"posture": "offensive"}}
STAMP = "[12:00:00][1940.10.1.{h}]"


def state_line(h: int) -> str:
    return f"{STAMP.format(h=h)}: LLMB|v5|state|tag=GER|pp=50|stab=60|ws=40"


def evt_line(h: int, kind: int = 21) -> str:
    # evt 21 (a country enters a war) fires for many tags in a world war
    return f"{STAMP.format(h=h)}: LLMB|v5|evt|tag=ITA|other=ENG|kind={kind}|detail=x"


class Rig:
    def __init__(self, tmp_path):
        self.fired: list[str] = []
        self.probes: list[tuple[str, str]] = []
        self.rules = live_rules.LiveRules("GER", tmp_path, fire=lambda r: self.fired.append(r["id"]),
                                          probe=lambda item, rid: self.probes.append((item, rid)))
        self.perception = Perception(None, "GER")
        self.perception.listeners.append(self.rules.on_batch)

    def lines(self, *lines: str) -> None:
        self.perception.feed(list(lines))


def test_357_an_answer_followed_by_a_relevant_evt_before_the_tick_still_fires_the_rule(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.add({"id": "norway_finish_push", "when": {"at_war_with": "NOR"}, "do": [ORDER]})
    rig.lines(state_line(1))
    rig.rules.tick()
    assert rig.probes == [("at_war_with:NOR", "norway_finish_push")]
    rig.rules.answer("at_war_with:NOR", 1)          # true, at game hour 1
    rig.lines(evt_line(3))                          # a war event 2 game hours later, before the tick
    assert rig.rules.tick() == ["norway_finish_push"]
    assert rig.fired == ["norway_finish_push"]


def test_357_two_rules_in_a_war_both_fire_on_their_first_true_answers(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.add({"id": "norway_finish_push", "when": {"at_war_with": "NOR"}, "do": [ORDER]})
    rig.rules.add({"id": "sea_lion_prep", "when": {"at_war_with": "ENG"}, "do": [ORDER]})
    rig.lines(state_line(1))
    rig.rules.tick()
    assert sorted(i for i, _ in rig.probes) == ["at_war_with:ENG", "at_war_with:NOR"]
    rig.rules.answer("at_war_with:NOR", 1)
    rig.lines(evt_line(2))
    rig.rules.answer("at_war_with:ENG", 1)
    rig.lines(evt_line(4), evt_line(6, kind=23))
    assert sorted(rig.rules.tick()) == ["norway_finish_push", "sea_lion_prep"]
    assert len(rig.probes) == 2                     # not asked again


def test_357_an_answer_judged_once_still_goes_stale_on_a_later_relevant_evt(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.add({"id": "cap", "when": {"capitulated": "NOR"}, "do": [ORDER]})
    rig.lines(state_line(1))
    rig.rules.tick()
    rig.rules.answer("capitulated:NOR", 2)          # false
    rig.lines(evt_line(2))
    assert rig.rules.tick() == [] and len(rig.probes) == 1   # judged with the false answer
    assert "capitulated:NOR" not in rig.rules.unjudged
    rig.lines(evt_line(3, kind=2))
    rig.rules.tick()
    assert len(rig.probes) == 2                     # judged once: the newer evt made it stale


def test_357_a_judged_answer_still_expires_after_recheck_hours(tmp_path):
    # an unjudged one no longer does (#349 at speed, test_349_live_rules_at_speed.py); once a
    # pass has judged with it, RECHECK_HOURS bounds it as before
    rig = Rig(tmp_path)
    rig.rules.add({"id": "war", "when": {"capitulated": "ENG"}, "do": [ORDER]})
    rig.lines(state_line(1))
    rig.rules.tick()
    rig.rules.answer("capitulated:ENG", 2)
    assert rig.rules.tick() == [] and len(rig.probes) == 1
    assert live_rules.RECHECK_HOURS == 24
    rig.lines("[12:00:00][1940.10.2.1]: LLMB|v5|state|tag=GER|pp=50|stab=60|ws=40")  # 24 h later
    assert rig.rules.tick() == []                   # too old to act on: asked again
    assert len(rig.probes) == 2


def test_357_a_probe_is_saved_so_the_state_file_shows_probed_at(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.add({"id": "war", "when": {"at_war_with": "ENG"}, "do": [ORDER]})
    rig.lines(state_line(1))
    rig.rules.tick()
    again = live_rules.LiveRules("GER", tmp_path, fire=lambda r: None, probe=lambda i, r: None)
    assert again.state["war"]["probed_at"] is not None


def test_357_the_probes_per_day_budget_rotates_across_rules(tmp_path):
    rig = Rig(tmp_path)
    n = live_rules.PROBES_PER_DAY + 2
    for i in range(n):
        rig.rules.add({"id": f"r{i}", "when": {"exists": f"T{i:02d}"}, "do": [ORDER]})
    rig.lines(state_line(1))
    rig.rules.tick()
    for i in range(live_rules.PROBES_PER_DAY):
        rig.rules.answer(f"exists:T{i:02d}", 2)
    rig.lines("[12:00:00][1940.10.2.1]: LLMB|v5|state|tag=GER|pp=50|stab=60|ws=40")
    rig.rules.tick()
    asked = {rid for _, rid in rig.probes}
    assert asked == {f"r{i}" for i in range(n)}     # the two left out on day one go first on day two


def test_357_a_probe_ack_kicks_the_responder_and_fires_off_the_ack_thread(tmp_path, monkeypatch):
    from test_349_queue import Sess
    from test_baked_chat import World

    sess = Sess(ready=False)
    w = World(tmp_path, monkeypatch)
    r = w.responder("GER", live=sess)
    r.delivery = d = baked.Delivery("GER", sess, enabled=True, run_dir=tmp_path / "run", queue=True,
                                    start=False)
    r.live = True
    r._wire_live()
    sent_from: list[str] = []
    deliver = d.deliver

    def spy(order, rid=None):
        sent_from.append(threading.current_thread().name)
        return deliver(order, rid)

    d.deliver = spy
    r.live_rules.add({"id": "sea_lion_prep", "when": {"at_war_with": "ENG"}, "do": [ORDER]})
    r.live_rules.on_batch({"stamp": (1940, 10, 1, 1)})
    r.live_rules.tick()
    r.kick.clear()
    queued = len(d.queue)                           # the op 25 probe itself
    item = SimpleNamespace(op="cond", args={"item": "at_war_with:ENG"}, rule="sea_lion_prep")
    r._on_probe(item, SimpleNamespace(ok=1))
    assert r.kick.is_set()                          # the loop ticks at once, not after TICK_S
    judge = r._judge_thread
    if judge is not None:
        judge.join(5)
    assert len(d.queue) == queued + 1               # fired by the judge thread, no tick needed
    assert sent_from == ["live-rules-GER"]          # not on the ack thread (the caller here)
    r.live_rules.on_batch({"stamp": (1940, 10, 1, 4), "evts": ["21"]})
    from test_349_live_rules import judged
    judged(r)
    assert len(d.queue) == queued + 1               # and only once


def test_357_say_writes_each_line_whole_from_many_threads():
    class Slow(io.StringIO):
        def write(self, text):                      # widen the gap between two writes
            for ch in text:
                super().write(ch)
                if ch == "\n":
                    threading.Event().wait(0.0005)
            return len(text)

    out = Slow()
    lines = [f"thread {t} line {i} " + "x" * 40 for t in range(6) for i in range(30)]

    def run(t):
        for i in range(30):
            cli.say_line(f"thread {t} line {i} " + "x" * 40, out)

    threads = [threading.Thread(target=run, args=(t,)) for t in range(6)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    got = out.getvalue().split("\n")
    assert got[-1] == "" and sorted(got[:-1]) == sorted(lines)


def test_357_a_rule_with_two_game_conditions_fires_when_evts_come_between_its_answers(tmp_path):
    # the first answer must not be spent while the rule still waits for the second: in a war an
    # evt line comes between every two answers, and the rule would re-ask one or the other forever
    rig = Rig(tmp_path)
    rig.rules.add({"id": "both", "when": {"all": [{"at_war_with": "ENG"}, {"at_war_with": "NOR"}]},
                   "do": [ORDER]})
    rig.lines(state_line(1))
    rig.rules.tick()
    first = rig.probes[-1][0]
    rig.rules.answer(first, 1)
    rig.lines(state_line(2))
    assert rig.rules.tick() == []                   # the other one is asked now
    second = rig.probes[-1][0]
    assert second != first
    rig.rules.answer(second, 1)
    rig.lines(evt_line(3))                          # a war event between the two answers' use
    assert rig.rules.tick() == ["both"]
    assert len(rig.probes) == 2
