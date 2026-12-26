"""#761: an urgent alert no rule answers gets a short turn of its own, on a fast model in a
started process, and the planner follows in the background.

The game is test_481_clock_hold's FakeGame; the responder is test_baked_chat's World, whose model
sessions are scripts.
"""

from __future__ import annotations

import pytest

from hoi4_harness import alerts, role_models, speed5, urgent_lane
from hoi4_harness.agent.llm.claude_session import Reply
from hoi4_harness.pace import PacedHold
from test_481_clock_hold import FakeGame
from test_647_urgent_hold import paced

WAR = alerts.Alert("relations", alerts.URGENT, "SOV", "war: GER declared war on SOV", "1941-06-22",
                   "evt|1|GER|SOV")
FAR = alerts.Alert("control", alerts.WAKE, "SOV", "state 550 went from ENG to ITA", "1940-08-04",
                   "ctl|550|ENG|ITA")
RULE = {"id": "hold_west", "when": {"always": True},
        "do": [{"name": "set_ai_directive", "arguments": {"directive": "protect", "target": "FIN",
                                                          "weight": 200}}]}




def responder(tmp_path, monkeypatch, game, plan_script, *, lane=True, **pace_kw):
    from test_baked_chat import AlwaysLive, World

    w = World(tmp_path, monkeypatch, person=None, llm=())
    plan_hold = paced(game, tmp_path, **pace_kw)
    urgent_hold = paced(game, tmp_path, **pace_kw) if lane else None
    if urgent_hold is not None:
        urgent_hold.name = "sov-urgent"
    sov = w.responder("SOV", plan=plan_script, live=AlwaysLive(), clock_hold=plan_hold,
                      urgent_hold=urgent_hold)
    if sov.urgent_session is not None:
        sov.urgent_session.host = sov.urgent_host
    return sov


def rows_of(sov) -> list[dict]:
    return speed5.read_jsonl(sov.run_dir / "timeline.jsonl")


# --- (a) the role, and who is asked --------------------------------------------------------------

def test_761_urgent_is_a_role_on_the_chat_model_unless_told_otherwise():
    assert "urgent" in role_models.ROLES
    assert role_models.resolve("urgent", "sonnet", "haiku") == "haiku"
    assert role_models.resolve("urgent", "sonnet", "haiku", role_models.parse("urgent=sonnet")) == "sonnet"


def test_761_the_urgent_session_has_no_file_tools_and_no_thinking(tmp_path):
    from hoi4_harness.responder import default_session_factory

    system = tmp_path / "s.md"
    system.write_text("x", encoding="utf-8")
    make = default_session_factory("haiku", "sonnet")
    s = make("urgent", system, tmp_path, {"type": "object"}, tmp_path / "mcp.json")
    assert s.model == "haiku" and s.tools == [] and s.thinking is False and s.effort == "low"
    assert s.max_turns == urgent_lane.MAX_TURNS and s.mcp_config is not None and s.role == "urgent"
    assert s.allowed_tools == ["mcp__hoi4"]
    plan = make("plan", system, tmp_path, {"type": "object"}, tmp_path / "mcp.json")
    assert plan.model == "sonnet" and plan.thinking is True and plan.tools           # the control


def test_761_an_urgent_alert_is_asked_of_the_urgent_session_under_its_own_hold(tmp_path, monkeypatch):
    game = FakeGame()
    seen: list[tuple[str, bool]] = []

    def script(text, session, **_):
        seen.append((session.role, game.paused))
        return {"rules": [RULE] if session.role == "urgent" else [], "summary": "held the west"}

    sov = responder(tmp_path, monkeypatch, game, script)
    sov.fast_wake([WAR])
    assert game.paused and sov._job is None            # held at once; the plan job is not queued yet
    result = sov.urgent.run_pending()
    assert seen == [("urgent", True)] and not game.paused
    assert any("hold_west" in line and "refused" not in line for line in result.applied)
    rows = rows_of(sov)
    holds = [(r["hold"], r["step"]) for r in rows if r["kind"] == "clock_hold" and r["step"] != "skip"]
    assert holds == [("sov-urgent", "begin"), ("sov-urgent", "adopt"), ("sov-urgent", "apply"),
                     ("sov-urgent", "end")]
    lane_rows = [r["kind"] for r in rows if r.get("lane") == "urgent"]
    assert lane_rows == ["plan_start", "decided", "applied"]
    assert sov.urgent.deadline_s() == pytest.approx(16.0)             # inside the 20 s cap
    assert next(r for r in rows if r["kind"] == "wake")["urgent"] is True
    sov.close()


# --- (b) the prompt ------------------------------------------------------------------------------

def test_761_the_prompt_says_how_long_the_game_stands_and_carries_the_alert_and_the_rules(tmp_path,
                                                                                         monkeypatch):
    sov = responder(tmp_path, monkeypatch, FakeGame(), lambda *a, **k: {"rules": [], "summary": ""},
                    cap_s=12.0)
    sov.plan = {"rules": [RULE], "summary": "hold the line"}
    sov.fast_wake([WAR])
    sov.urgent.run_pending()
    prompt = sov.urgent_session.prompts[0]
    assert prompt.startswith("Urgent turn for SOV") and "stopped for at most 12 seconds" in prompt
    assert "!! war: GER declared war on SOV (1941-06-22)" in prompt
    assert "hold_west" in prompt and "Summary of your plan: hold the line" in prompt
    assert sov.urgent.deadline_s() == pytest.approx(8.0)
    assert "This is an urgent turn" in sov.urgent_session.system
    assert "This is a planning turn" not in sov.urgent_session.system
    sov.close()


def test_761_a_turn_cut_at_its_deadline_applies_what_it_had_staged(tmp_path, monkeypatch):
    def script(text, session, **_):
        if session.role != "urgent":
            return {"rules": [], "summary": ""}
        assert not session.host.call("add_rule", RULE).is_error
        return Reply(timed_out=True, error="timed out", elapsed_s=16.0)

    sov = responder(tmp_path, monkeypatch, FakeGame(), script)
    sov.fast_wake([WAR])
    result = sov.urgent.run_pending()
    assert result.timed_out and any("hold_west" in line and "refused" not in line
                                    for line in result.applied)
    applied = next(r for r in rows_of(sov) if r["kind"] == "applied")
    assert applied["lane"] == "urgent" and applied["partial"] is True
    sov.close()


# --- (c) the planner follows in the background ---------------------------------------------------

def test_761_a_planning_turn_follows_with_the_game_running_and_is_not_gathered(tmp_path, monkeypatch):
    from hoi4_harness.responder import _can_wait, _urgent

    game = FakeGame()
    seen: list[tuple[str, bool]] = []

    def script(text, session, **_):
        seen.append((session.role, game.paused))
        return {"rules": [RULE] if session.role == "urgent" else [], "summary": "s"}

    sov = responder(tmp_path, monkeypatch, game, script)
    sov.plan_gather_s = 30.0
    sov.fast_wake([WAR, FAR])
    sov.urgent.run_pending()
    job = sov._job
    assert job is not None and job.reasons[0].startswith(urgent_lane.FOLLOW_UP)
    assert "Your urgent turn (a short one, on a fast model) did this:" in job.reasons[0]
    assert "hold_west" in job.reasons[0]
    assert not _urgent(job.alerts) and {a.ident for a in job.alerts} == {WAR.ident, FAR.ident}
    assert not _can_wait(job)
    sov.run_pending_job()
    assert seen == [("urgent", True), ("plan", False)]
    assert "after an urgent turn" in sov.plan_session.prompts[-1]
    skips = [r for r in rows_of(sov) if r["kind"] == "clock_hold" and r["step"] == "skip"
             and r["hold"] != "sov-urgent"]
    assert skips and all(r["reason"] == "not urgent" for r in skips)
    sov.close()


def test_761_an_urgent_alert_does_not_wait_for_a_planning_turn_that_is_running(tmp_path, monkeypatch):
    game = FakeGame()
    order: list[str] = []
    holder: dict = {}

    def script(text, session, **_):
        order.append(session.role)
        if session.role == "plan" and len(order) == 1:
            # the war comes while the planner is thinking: the lane answers it before this returns
            holder["sov"].fast_wake([WAR])
            holder["sov"].urgent.run_pending()
        return {"rules": [], "summary": "s"}

    from hoi4_harness.responder import Job

    sov = holder["sov"] = responder(tmp_path, monkeypatch, game, script)
    sov.plan_job(Job(reasons=["something happened in the game: " + FAR.text], alerts=[FAR]))
    assert order == ["plan", "urgent"]
    kinds = [(r["kind"], r.get("lane")) for r in rows_of(sov) if r["kind"] in ("plan_start", "applied")]
    assert kinds == [("plan_start", None), ("plan_start", "urgent"), ("applied", "urgent"),
                     ("applied", None)]
    sov.close()


# --- (d) kept started ----------------------------------------------------------------------------

def test_761_the_urgent_process_is_started_ahead_with_nobody_to_talk_to(tmp_path, monkeypatch):
    sov = responder(tmp_path, monkeypatch, FakeGame(), lambda *a, **k: {"rules": [], "summary": ""})
    warmed: list[str] = []
    for role, session in sov._sessions():
        session.warm = lambda role=role: warmed.append(role)
    assert sov.person is None
    sov.warm()
    assert warmed == ["urgent"]
    assert ("urgent", sov.urgent_session) in sov._sessions()       # a new month rebuilds it too
    sov.warm()
    assert warmed == ["urgent", "urgent"]                          # each tick: started again after a rebuild
    sov.close()


# --- (e) without an urgent hold nothing changes --------------------------------------------------

def test_761_negative_without_the_lane_the_alert_wakes_the_plan_job(tmp_path, monkeypatch):
    game = FakeGame()
    seen: list[str] = []

    def script(text, session, **_):
        seen.append(session.role)
        return {"rules": [], "summary": "s"}

    sov = responder(tmp_path, monkeypatch, game, script, lane=False)
    assert sov.urgent is None and sov.urgent_session is None and sov.urgent_host is None
    assert [role for role, _s in sov._sessions()] == ["chat", "plan", "speak", "quick"]
    sov.fast_wake([WAR])
    assert game.paused and sov._job is not None and sov._job.alerts == [WAR]
    sov.run_pending_job()
    assert seen == ["plan"] and not game.paused
    holds = {r["hold"] for r in rows_of(sov) if r["kind"] == "clock_hold"}
    assert holds == {"sov-plan"} or holds == {"ger-plan"}
    sov.close()


def test_761_the_cli_gives_the_lane_its_hold_only_in_urgent_mode(tmp_path):
    from hoi4_harness import cli
    from test_481_clock_hold import _baked_args

    said: list[str] = []
    held = cli._clock_setup(_baked_args(tmp_path, clock_hold="urgent", hold_cap=None, hold_share=None),
                            "GER", None, tmp_path, tmp_path, said.append)
    assert isinstance(held.urgent, PacedHold) and held.urgent.name == "ger-urgent"
    assert held.urgent.folder == held.plan.folder and held.urgent.pace == held.plan.pace
    for how in ("pause", "slow", "off"):
        other = cli._clock_setup(_baked_args(tmp_path, clock_hold=how), "GER", None, tmp_path, tmp_path,
                                 said.append)
        assert getattr(other, "urgent", None) is None


def test_761_a_refused_rule_is_said_back_once_while_the_game_stands(tmp_path, monkeypatch):
    bad = {"id": "hold_west", "when": {"always": True},
           "do": [{"name": "set_ai_posture", "arguments": {"posture": "defensive", "theater": "GER"}}]}
    asked: list[str] = []

    def script(text, session, **_):
        if session.role != "urgent":
            return {"rules": [], "summary": ""}
        asked.append(text)
        return {"rules": [bad if len(asked) == 1 else RULE], "summary": "held the west"}

    game = FakeGame()
    sov = responder(tmp_path, monkeypatch, game, script)
    sov.fast_wake([WAR])
    result = sov.urgent.run_pending()
    assert len(asked) == 2 and asked[1].startswith("Not staged") and "set_ai_posture" in asked[1]
    assert [r["id"] for r in sov.plan["rules"]] == ["hold_west"]
    assert any("hold_west" in line and "refused" not in line for line in result.applied)
    retry = [r for r in rows_of(sov) if r["kind"] == "decided" and r.get("retry")]
    assert len(retry) == 1 and retry[0]["refused"] == 1 and not game.paused
    sov.close()


def test_761_negative_a_refused_rule_is_not_said_back_with_no_time_left(tmp_path, monkeypatch):
    bad = {"id": "hold_west", "when": {"always": True},
           "do": [{"name": "set_ai_posture", "arguments": {"posture": "defensive", "theater": "GER"}}]}
    asked: list[str] = []

    def script(text, session, **_):
        if session.role == "urgent":
            asked.append(text)
        return {"rules": [bad] if session.role == "urgent" else [], "summary": ""}

    monkeypatch.setattr(urgent_lane, "RETRY_MIN_S", 1000.0)
    sov = responder(tmp_path, monkeypatch, FakeGame(), script)
    sov.fast_wake([WAR])
    sov.urgent.run_pending()
    assert len(asked) == 1 and sov.plan["rules"] == []
    sov.close()
