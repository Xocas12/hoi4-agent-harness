"""#349 clause 2: a rule with a condition or a repeat takes effect in the running game without a
relaunch: judged by the harness (live_rules) and delivered as ops when it fires."""

from __future__ import annotations

from hoi4_harness import baked, live_rules
from hoi4_harness.perception import Perception, game_hour

ORDER = {"name": "set_ai_posture", "arguments": {"posture": "offensive"}}
STAMP = "[12:00:00][1939.9.1.{h}]"


def state_line(h: int, pp: float, tag: str = "GER") -> str:
    return f"{STAMP.format(h=h)}: LLMB|v5|state|tag={tag}|pp={pp}|stab=60|ws=40"


def judged(r) -> None:
    """One tick of the responder ``r``, and the end of its judge thread's pass (#1521)."""
    r.tick()
    judge = r._judge_thread
    if judge is not None:
        judge.join(10)


class Rig:
    def __init__(self, tmp_path, launched=None):
        if launched is not None:
            live_rules.LiveRules.reset_at_install(tmp_path, launched, "GER")
        self.fired: list[str] = []
        self.probes: list[tuple[str, str]] = []
        self.offs: list[str] = []
        self.rules = live_rules.LiveRules("GER", tmp_path, fire=lambda r: self.fired.append(r["id"]),
                                          probe=lambda item, rid: self.probes.append((item, rid)),
                                          plan_off=self.offs.append)
        self.perception = Perception(None, "GER")
        self.perception.listeners.append(self.rules.on_batch)

    def lines(self, *lines: str) -> None:
        self.perception.feed(list(lines))


def test_349_pp_over_from_the_state_line_fires_the_rule(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.add({"id": "spend", "when": {"pp_over": 150}, "do": [ORDER]})
    rig.lines(state_line(1, 100))
    assert rig.rules.tick() == [] and rig.probes == []
    rig.lines(state_line(2, 151))
    assert rig.rules.tick() == ["spend"] and rig.fired == ["spend"]
    rig.lines(state_line(3, 400))
    assert rig.rules.tick() == []                     # one-shot: fired once


def test_349_a_cond_answer_ok1_fires_and_ok2_does_not(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.add({"id": "war", "when": {"at_war_with": "POL"}, "do": [ORDER]})
    rig.lines(state_line(1, 50))
    rig.rules.tick()
    assert rig.probes == [("at_war_with:POL", "war")] and rig.fired == []
    rig.rules.answer("at_war_with:POL", 2)
    rig.rules.tick()
    assert rig.fired == [] and len(rig.probes) == 1   # a fresh false is not asked again
    rig.lines(f"{STAMP.format(h=5)}: LLMB|v5|evt|tag=GER|other=POL|kind=1|detail=x")
    rig.rules.tick()
    assert len(rig.probes) == 2                       # the evt line made the answer stale
    rig.rules.answer("at_war_with:POL", 1)
    assert rig.rules.tick() == ["war"]


def test_349_only_an_unknown_condition_that_decides_the_result_is_probed(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.add({"id": "a", "when": [{"pp_over": 500}, {"at_war_with": "POL"}], "do": [ORDER]})
    rig.rules.add({"id": "b", "when": {"any": [{"pp_over": 10}, {"exists": "CZE"}]}, "do": [ORDER]})
    rig.rules.add({"id": "c", "when": {"all": [{"pp_over": 10}, {"not": {"exists": "CZE"}}]},
                   "do": [ORDER]})
    rig.lines(state_line(1, 100))
    rig.rules.tick()
    # a: pp_over false decides all; b: pp_over true decides any; c: exists decides
    assert rig.probes == [("exists:CZE", "c")]
    assert rig.fired == ["b"]


def test_349_an_evt_line_brings_a_recheck_within_the_hour_and_the_day_is_a_backstop(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.add({"id": "cap", "when": {"capitulated": "POL"}, "do": [ORDER]})
    rig.lines(state_line(1, 50))
    rig.rules.tick()
    rig.rules.answer("capitulated:POL", 2)
    rig.lines(state_line(2, 50))
    rig.rules.tick()
    assert len(rig.probes) == 1
    rig.lines(f"{STAMP.format(h=3)}: LLMB|v5|evt|tag=POL|other=GER|kind=2|detail=x")
    rig.rules.tick()
    assert len(rig.probes) == 2 and rig.probes[-1][0] == "capitulated:POL"
    rig.rules.answer("capitulated:POL", 2)
    rig.rules.tick()                                  # judged with (an unjudged one never ages)
    assert len(rig.probes) == 2
    rig.lines("[12:00:00][1939.9.2.4]: LLMB|v5|mb|b|tag=GER|b=5")
    rig.rules.tick()
    assert len(rig.probes) == 3                       # 24 game hours later: asked again


def test_349_probes_are_capped_per_game_day(tmp_path):
    rig = Rig(tmp_path)
    for i in range(10):
        rig.rules.add({"id": f"r{i}", "when": {"exists": f"T{i:02d}"}, "do": [ORDER]})
    rig.lines(state_line(1, 50))
    rig.rules.tick()
    assert len(rig.probes) == live_rules.PROBES_PER_DAY


def test_349_every_weeks_repeats_by_game_hours(tmp_path):
    rig = Rig(tmp_path)
    rig.rules.add({"id": "weekly", "when": {"pp_over": 10}, "every_weeks": 1, "do": [ORDER]})
    rig.lines(state_line(1, 50))
    assert rig.rules.tick() == ["weekly"]
    rig.lines("[12:00:00][1939.9.7.24]: LLMB|v5|state|tag=GER|pp=50|stab=60|ws=40")
    assert rig.rules.tick() == []                     # 167 hours: not yet
    rig.lines("[12:00:00][1939.9.8.1]: LLMB|v5|state|tag=GER|pp=50|stab=60|ws=40")
    assert rig.rules.tick() == ["weekly"]
    assert rig.fired == ["weekly", "weekly"]


def test_349_a_launched_rule_is_never_judged_by_the_harness(tmp_path):
    rig = Rig(tmp_path, launched={"rules": [{"id": "opening", "when": {"pp_over": 1}, "do": [ORDER]}]})
    assert rig.rules.is_launched("opening") and not rig.rules.held("opening")
    rig.lines(state_line(1, 500))
    assert rig.rules.tick() == [] and rig.fired == []
    # a later start of the harness (same launch) keeps the record
    again = live_rules.LiveRules("GER", tmp_path, fire=lambda r: None, probe=lambda *a: None)
    assert again.is_launched("opening")


def test_349_dropping_stops_a_held_rule_and_posts_op_26_for_a_launched_one(tmp_path):
    rig = Rig(tmp_path, launched={"rules": [{"id": "opening", "do": [ORDER]}]})
    rig.rules.add({"id": "later", "when": {"pp_over": 100}, "do": [ORDER]})
    assert rig.rules.drop("later") == "held"
    rig.lines(state_line(1, 500))
    assert rig.rules.tick() == []
    version = baked.plan_version({"id": "opening", "do": [ORDER]})
    assert rig.rules.drop("opening") == "launched" and rig.offs == [version]
    assert rig.rules.drop("nothing") == "unknown"


def test_349_compile_plan_emits_the_plan_off_guard():
    from test_baked_plan import FakeChannel

    rule = {"id": "opening", "when": {"at_war": True},
            "do": [{"name": "set_ai_directive", "arguments": {"directive": "protect", "target": "FIN"}}]}
    compiled = baked.compile_plan({"rules": [rule]}, "SOV", FakeChannel())
    text = compiled.files[baked.effects_file("SOV")]
    assert (f"NOT = {{ has_country_flag = llmb_plan_off_{baked.plan_version(rule)} }} "
            "has_war = yes") in text


def test_349_fog_war_intelb_and_foreign_state_lines_leave_the_facts_unchanged(tmp_path):
    rig = Rig(tmp_path)
    rig.lines(state_line(1, 100))
    before = dict(rig.rules.facts)
    rig.lines(f"{STAMP.format(h=1)}: LLMB|v5|war|tag=GER|other=POL|divs=37|pp=999",
              f"{STAMP.format(h=1)}: LLMB|v5|intelb|tag=GER|other=POL|army=3|pp=999",
              state_line(1, 999, tag="POL"))
    assert rig.rules.facts == before
    assert before["pp"] == 100 and before["hour"] == game_hour((1939, 9, 1, 1))


def test_349_the_responder_holds_a_conditional_rule_and_sends_its_orders_when_it_fires(
        tmp_path, monkeypatch):
    from test_349_queue import Sess
    from test_baked_chat import World

    sess = Sess(ready=False)
    w = World(tmp_path, monkeypatch)
    r = w.responder("GER", live=sess)
    r.delivery = d = baked.Delivery("GER", sess, enabled=True, run_dir=tmp_path / "run", queue=True,
                                    start=False)
    r.live = True
    r._wire_live()
    rule = {"id": "spend", "when": {"pp_over": 150}, "do": [ORDER]}
    host = type("H", (), {"changes": lambda self: {"rules": [rule], "drop": [], "say": []},
                          "refused": []})()
    report = r.apply(host, "test")
    assert any(live_rules_text in line for line in report
               for live_rules_text in ("conditional: judged live by the harness",))
    assert r.plan["rules"][0]["live"] is True and r.live_rules.held("spend")
    r.live_rules.on_batch({"stamp": (1939, 9, 1, 3), "numbers": {"pp": 200.0}})
    judged(r)
    assert len(d.queue) == 1                          # its order is queued for the channel
    sess.is_ready = True
    assert d.queue.step() and sess.sent == [ORDER]
    r.apply_live_updates()
    assert r.plan["rules"][0]["delivered"] == "live"  # one-shot: a relaunch does not run it again
