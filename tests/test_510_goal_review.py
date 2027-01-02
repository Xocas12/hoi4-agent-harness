"""#510: the LLM schedules its own goal reviews. The harness schedules none: it only wakes the model
for the review it asked for (after a date, every N game months, on a condition, or now), shows it
its goals, its reasoning, the situation, its focus tree and its note, and records the outcome."""

from __future__ import annotations

import json

from hoi4_harness import baked, debrief, goal_review, tools
from test_467_llm_in_charge import _channel, _index
from test_baked_chat import News, World

ANALYSIS = "Finland is weak and the east branch annexes it."


def _responder(tmp_path, monkeypatch, plan, *, index=None, **kw):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    news = News()
    news.date = "1937-01-01"
    r = w.responder("SWE", plan=plan, news=news, **kw)
    if index is not None:
        r.channel = _channel(index)
    r.plan = {**r.plan, "goals": ["Take Finland"], "analysis": ANALYSIS}
    return w, r, news


def _rows(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _timeline(r, kind=None):
    rows = _rows(r.run_dir / "timeline.jsonl")
    return [x for x in rows if kind is None or x.get("kind") == kind]


def _decisions(r):
    return [x for x in _rows(r.run_dir / "decisions.jsonl") if x.get("kind") == "goals"]


def _keep(text, session, **_):
    return {"rules": [], "summary": "hold", "goals_decision": "keep", "goals_why": "still right"}


# --- (a) the tool ----------------------------------------------------------------------------------


def test_510_a_the_tool_is_offered_in_plan_and_chat_and_says_nothing_runs_unless_scheduled():
    plan = {s.name: s for s in tools.order_specs("SWE")}
    chat = {s.name: s for s in tools.chat_specs("SWE", live=True)}
    for specs in (plan, chat):
        assert "schedule_goal_review" in specs and "drop_goal_review" in specs
    text = plan["schedule_goal_review"].description
    assert "Nothing reviews your goals unless you schedule it" in text
    assert "the harness schedules no review of its own" in text
    props = plan["schedule_goal_review"].parameters["properties"]
    assert {"after", "every_months", "when", "now", "note", "id"} <= set(props)
    assert "goals_decision" in tools.PLAN_SCHEMA["properties"]


def test_510_a_schedule_after_every_months_now_and_drop_through_the_host(tmp_path, monkeypatch):
    _w, r, _news = _responder(tmp_path, monkeypatch, _keep)
    host = r.plan_host
    out = host.call("schedule_goal_review", {"id": "spring", "note": "is Finland still weak?",
                                             "after": "1937.4.1"})
    assert not out.is_error and "1937.4.1" in out.text
    out = host.call("schedule_goal_review", {"id": "yearly", "note": "the big picture",
                                             "every_months": 12})
    assert not out.is_error and "1938.1.1" in out.text
    assert set(r.reviews.scheduled) == {"spring", "yearly"}
    # exactly one trigger; a date must be a date
    assert host.call("schedule_goal_review", {"id": "x", "note": "n"}).is_error
    assert host.call("schedule_goal_review", {"id": "x", "note": "n", "after": "1937.4.1",
                                              "every_months": 3}).is_error
    assert host.call("schedule_goal_review", {"id": "x", "note": "n", "after": "soon"}).is_error
    # a condition needs the live channel (this responder has none)
    bad = host.call("schedule_goal_review", {"id": "x", "note": "n", "when": {"at_war": True}})
    assert bad.is_error and "live channel" in bad.text
    # the chat's host has the same tools
    assert not r.chat_host.call("drop_goal_review", {"id": "spring"}).is_error
    assert set(r.reviews.scheduled) == {"yearly"}
    assert r.plan_host.call("drop_goal_review", {"id": "spring"}).is_error
    # now: a planning turn for it is queued at once
    assert not host.call("schedule_goal_review", {"id": "asap", "note": "war came", "now": True}).is_error
    assert r._job is not None and [x["id"] for x in r._job.reviews] == ["asap"]
    saved = json.loads((r.run_dir / goal_review.REVIEWS_FILE).read_text(encoding="utf-8"))
    assert set(saved["scheduled"]) == {"yearly"}


# --- (b) it wakes only for what was asked, with what it needs ---------------------------------------


def test_510_b_nothing_scheduled_means_no_review_ever(tmp_path, monkeypatch):
    _w, r, news = _responder(tmp_path, monkeypatch, _keep)
    for date in ("1937-06-01", "1938-01-01", "1940-01-01", "1945-01-01"):
        news.date = date
        r.tick()
    assert r._job is None
    assert not _timeline(r, "goal_review_due") and not _decisions(r)
    assert not (r.run_dir / goal_review.REVIEWS_FILE).exists()


def test_510_b_a_due_review_shows_goals_reasoning_situation_tree_and_its_note(tmp_path, monkeypatch):
    index = _index(tmp_path)
    _w, r, news = _responder(tmp_path, monkeypatch, _keep, index=index)
    r.plan_host.call("schedule_goal_review", {"id": "spring", "note": "is Finland still weak?",
                                              "after": "1937.4.1"})
    news.date = "1937-03-30"
    r.tick()
    assert r._job is None                          # not yet
    news.date = "1937-04-02"
    r.tick()
    assert r._job is not None and [x["id"] for x in r._job.reviews] == ["spring"]
    assert "the goal review you scheduled: spring" in r._job.reasons[0]
    r.run_pending_job()
    prompt = r.plan_session.prompts[-1]
    assert prompt.startswith("Planning turn for SWE")       # the situation of a planning turn
    assert "Your note: is Finland still weak?" in prompt
    assert "- Take Finland" in prompt and ANALYSIS in prompt
    assert "Your focus tree:" in prompt and "SWE_march_east" in prompt
    assert "goals_decision" in prompt
    # an after review runs once
    assert "spring" not in r.reviews.scheduled
    news.date = "1937-09-01"
    r.tick()
    assert r._job is None


# --- (c) keep, change, drop; every N months; on a condition -----------------------------------------


def test_510_c_the_answer_keeps_changes_or_drops_the_goals(tmp_path, monkeypatch):
    answers = [{"rules": [], "summary": "s", "goals_decision": "keep", "goals_why": "on track"},
               {"rules": [], "summary": "s", "goals_decision": "change",
                "goals": ["Hold the Aland islands"], "goals_why": "Finland joined the Allies"},
               {"rules": [], "summary": "s", "goals_decision": "drop", "goals": [],
                "goals_why": "no aims left worth having"}]

    def plan(text, session, **_):
        return answers.pop(0)

    _w, r, _news = _responder(tmp_path, monkeypatch, plan)
    for decision in ("keep", "change", "drop"):
        r.plan_host.call("schedule_goal_review", {"id": decision, "note": "look", "now": True})
        r.run_pending_job()
        if decision == "keep":
            assert r.plan["goals"] == ["Take Finland"]
        elif decision == "change":
            assert r.plan["goals"] == ["Hold the Aland islands"]
        else:
            assert r.plan["goals"] == []
    saved = json.loads((r.run_dir / baked.PLAN_FILE).read_text(encoding="utf-8"))
    assert saved["plan"]["goals"] == []
    assert [h["decision"] for h in r.reviews.history] == ["keep", "change", "drop"]
    # the next review shows the reasoning of the earlier ones
    assert "Finland joined the Allies" in r.reviews.history_text()


def test_510_c_every_months_repeats_and_a_planning_turn_without_a_review_is_untouched(
        tmp_path, monkeypatch):
    _w, r, news = _responder(tmp_path, monkeypatch, _keep)
    r.plan_host.call("schedule_goal_review", {"id": "q", "note": "quarterly", "every_months": 3})
    due = []
    for date in ("1937-02-01", "1937-04-01", "1937-05-01", "1937-07-02", "1937-10-01"):
        news.date = date
        r.tick()
        if r._job is not None:
            due.append(date)
            r.run_pending_job()
    assert due == ["1937-04-01", "1937-07-02", "1937-10-01"]
    assert r.reviews.scheduled["q"]["due"] == "1938.1.1"
    # an ordinary planning turn shows no review section
    r.queue_plan("the person asked")
    r.run_pending_job()
    assert "Goal review." not in r.plan_session.prompts[-1]


def test_510_c_a_condition_review_is_judged_by_the_live_rules_and_fires_once(tmp_path, monkeypatch):
    from test_349_live_rules import judged
    from test_349_queue import Sess

    _w, r, news = _responder(tmp_path, monkeypatch, _keep)
    r.delivery = baked.Delivery("SWE", Sess(ready=False), enabled=True, run_dir=tmp_path / "run",
                                queue=True, start=False)
    r.live = True
    r._wire_live()
    out = r.plan_host.call("schedule_goal_review", {"id": "war", "note": "a war changes everything",
                                                    "when": {"stability_over": 50}})
    assert not out.is_error, out.text
    rid = goal_review.RULE_PREFIX + "war"
    assert r.live_rules.held(rid)
    r.live_rules.on_batch({"stamp": (1937, 2, 1, 3), "numbers": {"stab": 40}})
    judged(r)
    assert r._job is None
    r.live_rules.on_batch({"stamp": (1937, 2, 2, 3), "numbers": {"stab": 70}})
    judged(r)
    assert r._job is not None and [x["id"] for x in r._job.reviews] == ["war"]
    assert len(r.delivery.queue) == 0                # it sends no order
    r.run_pending_job()
    r.live_rules.on_batch({"stamp": (1937, 2, 3, 3), "numbers": {"stab": 80}})
    judged(r)
    assert r._job is None and not r.live_rules.held(rid) and "war" not in r.reviews.scheduled
    # a condition outside the vocabulary is refused
    assert r.plan_host.call("schedule_goal_review", {"id": "y", "note": "n",
                                                     "when": {"peace_conference": True}}).is_error


# --- (d) the record ------------------------------------------------------------------------------------


def test_510_d_reviews_go_to_the_timeline_decisions_and_the_debrief(tmp_path, monkeypatch):
    def plan(text, session, **_):
        return {"rules": [], "summary": "s", "goals_decision": "change",
                "goals": ["Neutrality first"], "goals_why": "Germany is too strong"}

    w, r, news = _responder(tmp_path, monkeypatch, plan)
    r.plan_host.call("schedule_goal_review", {"id": "spring", "note": "check the east",
                                              "after": "1937.4.1"})
    news.date = "1937-04-02"
    r.tick()
    r.run_pending_job()
    kinds = [x["kind"] for x in _timeline(r) if x["kind"].startswith("goal")]
    assert kinds == ["goal_review_set", "goal_review_due", "goal_review"]
    outcome = _timeline(r, "goal_review")[0]
    assert outcome["decision"] == "change" and outcome["goals"] == ["Neutrality first"]
    assert outcome["before"] == ["Take Finland"] and outcome["why"] == "Germany is too strong"
    whats = [x["what"] for x in _decisions(r)]
    assert whats[0].startswith("review spring set") and whats[1].startswith("review spring due")
    assert whats[2] == "review spring: change"
    # goals changed in an ordinary planning turn are recorded too
    r.plan_session.script = lambda text, session, **_: {"rules": [], "summary": "s",
                                                         "goals": ["Bofors first"]}
    r.queue_plan("the person asked")
    r.run_pending_job()
    assert _timeline(r, "goals_changed")[-1]["goals"] == ["Bofors first"]
    notes = debrief.collect(w.tmp / "runs", "SWE")
    text = debrief.prompt(notes, "POL")
    assert "## How your goals changed" in text
    assert "scheduled review spring (after): check the east" in text
    assert "review spring: change; goals now: Neutrality first; why: Germany is too strong" in text
    assert "planning turn: change; goals now: Bofors first" in text


# --- review follow-ups -------------------------------------------------------------------------------


def test_510_c_a_review_whose_turn_times_out_is_recorded_and_put_back_once(tmp_path, monkeypatch):
    from hoi4_harness.agent.llm.claude_session import Reply

    _w, r, news = _responder(tmp_path, monkeypatch, lambda text, session, **_: Reply(timed_out=True))
    r.plan_host.call("schedule_goal_review", {"id": "spring", "note": "look", "after": "1937.4.1"})
    news.date = "1937-04-02"
    for _ in range(3):
        r.tick()
        if r._job is not None:
            r.run_pending_job()
    outcomes = _timeline(r, "goal_review")
    assert [o["decision"] for o in outcomes] == ["not answered", "not answered"]
    assert [o["put_back"] for o in outcomes] == [True, False]      # once, not for ever
    assert "spring" not in r.reviews.scheduled
    assert "not answered" in r.reviews.history_text()


def test_510_c_replacing_a_condition_review_drops_its_live_rule_and_ids_are_reserved(
        tmp_path, monkeypatch):
    from test_349_queue import Sess

    _w, r, _news = _responder(tmp_path, monkeypatch, _keep)
    r.delivery = baked.Delivery("SWE", Sess(ready=False), enabled=True, run_dir=tmp_path / "run",
                                queue=True, start=False)
    r.live = True
    r._wire_live()
    r.plan_host.call("schedule_goal_review", {"id": "w", "note": "n", "when": {"stability_over": 50}})
    assert r.live_rules.held(goal_review.RULE_PREFIX + "w")
    r.plan_host.call("schedule_goal_review", {"id": "w", "note": "n", "after": "1938.1.1"})
    assert not r.live_rules.held(goal_review.RULE_PREFIX + "w")
    r.tick()
    assert not r.live_rules.held(goal_review.RULE_PREFIX + "w")
    bad = r.plan_host.call("add_rule", {"id": goal_review.RULE_PREFIX + "w",
                                        "do": [{"name": "set_ai_posture",
                                                "arguments": {"posture": "offensive"}}]})
    assert bad.is_error and "goal_review__" in bad.text


def test_510_c_an_empty_goals_list_in_a_planning_turn_does_not_wipe_and_change_without_goals_is_keep(
        tmp_path, monkeypatch):
    answers = [{"rules": [], "summary": "s", "goals": []},
               {"rules": [], "summary": "s", "goals_decision": "change", "goals": []}]
    _w, r, _news = _responder(tmp_path, monkeypatch, lambda text, session, **_: answers.pop(0))
    r.queue_plan("the person asked")
    r.run_pending_job()
    assert r.plan["goals"] == ["Take Finland"] and not _timeline(r, "goals_changed")
    r.plan_host.call("schedule_goal_review", {"id": "n", "note": "n", "now": True})
    r.run_pending_job()
    assert r.plan["goals"] == ["Take Finland"]
    assert _timeline(r, "goal_review")[-1]["decision"] == "keep"
