"""#760: an urgent alert a rule of the plan answers holds nothing, and the planner sees which
alerts have nothing staged.

The game is test_481_clock_hold's FakeGame; the responder is test_baked_chat's World.
"""

from __future__ import annotations

from hoi4_harness import alerts, pace, reflexes, speed5
from hoi4_harness.clock import ClockHold
from test_481_clock_hold import FakeGame
from test_647_urgent_hold import paced

WAR_1939 = {"id": "war_1939", "when": {"at_war_with": "POL"},
            "do": [{"name": "set_ai_posture", "arguments": {"posture": "offensive", "theater": "POL"}}]}
DECLARE = {"id": "declare_poland", "when": {"all": [{"after": "1939.8.31"}, {"exists": "POL"}]},
           "do": [{"name": "set_ai_directive", "arguments": {"directive": "declare_war", "target": "POL",
                                                              "weight": 500}}]}
GUARD = {"id": "home_guard", "when": {"enemy_in_own_territory": True}, "every_weeks": 2,
         "do": [{"name": "set_ai_posture", "arguments": {"posture": "defensive", "theater": "ENG"}}]}
AFTER = {"id": "after_poland", "when": {"all": [{"capitulated": "POL"}, {"not": {"at_war_with": "FRA"}}]},
         "do": [{"name": "set_ai_posture", "arguments": {"posture": "defensive", "theater": "FRA"}}]}


def alert(kind: str, text: str, key: str, severity: int = alerts.URGENT):
    return alerts.Alert(kind, severity, "GER", text, "1939-09-01", key)


OWN_WAR = alert("relations", "war: GER declared war on POL", "evt|1|GER|POL")
WAR_ON_US = alert("relations", "war: POL declared war on GER", "evt|1|POL|GER")
FRA_WAR = alert("relations", "war: FRA declared war on GER", "evt|1|FRA|GER")
LANDING = alert("landing", "ENG landed by sea in your state 56", "evt|30|ENG|56")
CONTACT = alert("enemy_contact", "enemy divisions in Nowogrodek (95)", "contact|95")
CORE = alert("core_lost", "SOV took Ostpreussen - your core state", "core|SOV|Ostpreussen")
POL_FELL = alert("relations", "war: POL capitulated (GER on the other side)", "evt|2|POL|GER")
FAR = alert("control", "state 550 went from ENG to ITA", "ctl|550|ENG|ITA", alerts.WAKE)


# --- (a) which rules answer which alert ----------------------------------------------------------

def test_760_a_war_is_answered_by_the_rule_that_waits_on_it_and_by_the_rule_that_declared_it():
    assert reflexes.answers([DECLARE, WAR_1939], OWN_WAR, "GER") == ["declare_poland", "war_1939"]
    assert reflexes.answers([DECLARE, WAR_1939], WAR_ON_US, "GER") == ["war_1939"]
    # a war someone else declares on the country is not the doing of its own declare rule
    assert reflexes.answers([DECLARE], WAR_ON_US, "GER") == []
    assert reflexes.answers([DECLARE, WAR_1939], FRA_WAR, "GER") == []


def test_760_the_other_urgent_alerts_and_what_does_not_count():
    assert reflexes.answers([GUARD], LANDING, "GER") == ["home_guard"]
    assert reflexes.answers([GUARD], CONTACT, "GER") == ["home_guard"]
    in_state = {"id": "hold_95", "when": {"enemy_in_state": 95}, "do": GUARD["do"]}
    assert reflexes.answers([in_state], CONTACT, "GER") == ["hold_95"]
    assert reflexes.answers([in_state], LANDING, "GER") == []             # another state
    assert reflexes.answers([GUARD], CORE, "GER") == []
    core = {"id": "retake", "when": {"core_enemy_held": True}, "do": GUARD["do"]}
    assert reflexes.answers([core], CORE, "GER") == ["retake"]
    assert reflexes.answers([AFTER], POL_FELL, "GER") == ["after_poland"]
    # a condition under ``not`` waits for the opposite; a rule with no orders does nothing
    assert reflexes.answers([AFTER], FRA_WAR, "GER") == []
    assert reflexes.answers([{**WAR_1939, "do": []}], OWN_WAR, "GER") == []
    # a rule that fired and does not repeat cannot fire again; one that repeats can
    assert reflexes.answers([WAR_1939], OWN_WAR, "GER", fired=["war_1939"]) == []
    assert reflexes.answers([GUARD], LANDING, "GER", fired=["home_guard"]) == ["home_guard"]
    assert reflexes.answers([WAR_1939], FAR, "GER") == []


def test_760_mark_lowers_only_the_urgent_alerts_a_rule_answers():
    got = reflexes.mark([FAR, OWN_WAR, FRA_WAR], [WAR_1939], "GER")
    assert got[0] is FAR and got[2] is FRA_WAR
    assert isinstance(got[1], reflexes.Answered) and got[1].severity == alerts.WAKE
    assert got[1].rules == ("war_1939",) and got[1].ident == OWN_WAR.ident
    assert "your rule war_1939 answers this with no turn" in got[1].text
    assert reflexes.answered(got) == [got[1]]


# --- (b) under a paced hold it holds nothing -----------------------------------------------------

def _responder(tmp_path, monkeypatch, rules, hold):
    from test_baked_chat import World

    w = World(tmp_path, monkeypatch, person=None, llm=())
    ger = w.responder("GER", clock_hold=hold)
    ger.plan = {"rules": rules, "summary": "s"}
    return ger


def test_760_an_alert_a_rule_answers_does_not_stop_the_game_and_its_turn_is_not_gathered(tmp_path,
                                                                                         monkeypatch):
    from hoi4_harness.responder import _can_wait

    game = FakeGame()
    ger = _responder(tmp_path, monkeypatch, [DECLARE, WAR_1939], paced(game, tmp_path))
    ger.plan_gather_s = 30.0
    ger.fast_wake([OWN_WAR])
    assert not game.paused and game.posts() == []
    rows = speed5.read_jsonl(ger.run_dir / "timeline.jsonl")
    wake = next(r for r in rows if r["kind"] == "wake")
    assert wake["urgent"] is False and wake["idents"] == ["evt|1|GER|POL"]
    reflex = next(r for r in rows if r["kind"] == "reflex")
    assert reflex["rules"] == ["declare_poland", "war_1939"] and reflex["ident"] == "evt|1|GER|POL"
    assert ger._job is not None and not _can_wait(ger._job)       # the world changed: no gather
    assert isinstance(ger._job.alerts[0], reflexes.Answered)
    assert speed5.measure(rows)["reflex_wakes"] == 1               # (d)
    assert "answered with no hold: 1" in speed5.text({"GER": speed5.measure(rows)})
    ger.close()


def test_760_negative_the_same_alert_stops_the_game_when_no_rule_answers_it(tmp_path, monkeypatch):
    game = FakeGame()
    ger = _responder(tmp_path, monkeypatch, [GUARD], paced(game, tmp_path))
    ger.fast_wake([OWN_WAR])
    assert game.paused
    rows = speed5.read_jsonl(ger.run_dir / "timeline.jsonl")
    assert next(r for r in rows if r["kind"] == "wake")["urgent"] is True
    assert not [r for r in rows if r["kind"] == "reflex"]
    ger.close()


def test_760_the_tick_path_marks_them_too(tmp_path, monkeypatch):
    game = FakeGame()
    ger = _responder(tmp_path, monkeypatch, [WAR_1939], paced(game, tmp_path))
    monkeypatch.setattr(ger, "line_alerts", lambda lines: [WAR_ON_US])
    ger.tick()
    assert not game.paused
    rows = speed5.read_jsonl(ger.run_dir / "timeline.jsonl")
    assert [r["rules"] for r in rows if r["kind"] == "reflex"] == [["war_1939"]]
    ger.close()


# --- (c) the planner sees what is staged ---------------------------------------------------------

def test_760_the_planning_prompt_lists_the_reflexes_under_a_paced_hold(tmp_path, monkeypatch):
    from hoi4_harness.responder import Job

    ger = _responder(tmp_path, monkeypatch, [DECLARE, WAR_1939, AFTER], paced(FakeGame(), tmp_path))
    ger.plan_job(Job(reasons=["something happened in the game: news"]))
    prompt = ger.plan_session.prompts[-1]
    assert "- war with POL: war_1939 (you declare it: declare_poland)" in prompt
    assert "- POL capitulates: after_poland" in prompt
    assert "- enemy divisions on your land (a landing, a drop, a breakthrough): nothing staged" in prompt
    assert "- a core state lost: nothing staged" in prompt
    assert "stops it for at most 20 s" in prompt
    ger.close()


def test_760_coverage_names_a_war_the_plan_declares_with_no_rule_waiting_on_it():
    text = reflexes.coverage([DECLARE, GUARD], "GER", 20.0)
    assert "- war with POL: you declare it (declare_poland), and no rule waits on at_war_with POL" in text
    assert "a breakthrough): home_guard" in text


# --- (e) a plain hold is what it was -------------------------------------------------------------

def test_760_a_plain_hold_pauses_for_the_alert_and_its_prompt_has_no_reflex_section(tmp_path, monkeypatch):
    from hoi4_harness.responder import Job

    game = FakeGame()
    ger = _responder(tmp_path, monkeypatch, [DECLARE, WAR_1939], paced(game, tmp_path, cls=ClockHold))
    ger.fast_wake([OWN_WAR])
    assert game.paused
    rows = speed5.read_jsonl(ger.run_dir / "timeline.jsonl")
    assert not [r for r in rows if r["kind"] == "reflex"]
    assert ger._job.alerts == [OWN_WAR]
    ger.plan_job(Job(reasons=["something happened in the game: news"]))
    assert "Reflexes:" not in ger.plan_session.prompts[-1]
    ger.close()
    assert pace.URGENT_MODE == "urgent"
