"""#595: where a plan cycle's time goes (the decided/applied marks, cycle_report), the launch files
written off the turn while the game runs, the plan in force sent as a diff to a warm process,
drop_rule with several ids, and the game_clock tool's text."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

from hoi4_harness import baked, cycle_report, tools
from hoi4_harness.agent.llm.claude_session import Reply
from hoi4_harness.responder import Job
from test_baked_chat import DIRECTIVE, AlwaysLive, World

OTHER = {"name": "set_ai_directive", "arguments": {"directive": "protect", "target": "EST"}}


def _timeline(r) -> list[dict]:
    path = r.run_dir / "timeline.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# --- (a) the decided and applied marks ------------------------------------------------------------

def test_595_decided_records_round_trips_tools_first_event_context_and_prompt_size(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)

    def plan(text, session, **_):
        session.host.call("add_rule", {"id": "guard_fin", "do": [DIRECTIVE]})
        return Reply(structured={"rules": [], "summary": "Guard Finland.", "messages": []},
                     turns=3, first_event_s=1.25, context_tokens=51234, elapsed_s=12.0,
                     tool_calls=[("mcp__hoi4__look", {}), ("mcp__hoi4__look", {}),
                                 ("mcp__hoi4__add_rule", {}), ("Read", {})])

    sov = w.responder("SOV", plan=plan, live=AlwaysLive())
    sov.plan_session.starts = 4
    sov.plan_job(Job(reasons=["war declared"]))
    marks = _timeline(sov)
    decided = next(m for m in marks if m["kind"] == "decided")
    assert decided["turns"] == 3 and decided["first_event_s"] == 1.25
    assert decided["context_tokens"] == 51234
    assert decided["tools"] == {"look": 2, "add_rule": 1, "Read": 1}
    assert decided["cold"] is False                                 # no process started for it
    assert decided["prompt_chars"] == len(sov.plan_session.prompts[0])
    applied = next(m for m in marks if m["kind"] == "applied")
    assert isinstance(applied["apply_s"], float) and applied["apply_s"] >= 0
    sov.close()


# --- (b) the report -------------------------------------------------------------------------------

def _row(ts, kind, **kw):
    return json.dumps({"ts": ts, "tag": "GER", "kind": kind, **kw})


TIMELINE = "\n".join([
    _row(0.0, "plan_start"), _row(10.5, "decided", seconds=10.0), _row(27.5, "applied", applied=["x"]),
    _row(100.0, "plan_start"), _row(104.2, "decided", seconds=4.0), _row(104.3, "applied", applied=[]),
    _row(200.0, "plan_start"), _row(240.0, "decided", seconds=39.5), _row(258.0, "applied", applied=["y"]),
])
CHAT_OUT = "\n".join([
    "claude session started (GER plan, sonnet, pid 1)", "tool look: ok: {", "tool add_rule: ok: x",
    "responder GER: plan job: rule x", "responder GER: plan job: no change to the plan",
    "tool look: ok", "tool look: ok", "tool look: ok", "tool look: ok", "tool look: ok",
    "tool look: ok", "tool look: ok", "tool look: ok", "tool drop_rule: ok",
    "claude session started (GER plan, sonnet, pid 2)", "responder GER: plan job: rule y",
])


def test_595_cycle_report_splits_build_model_and_apply(tmp_path, capsys):
    tl = tmp_path / "timeline.jsonl"
    tl.write_text(TIMELINE, encoding="utf-8")
    rows = cycle_report.cycles([json.loads(line) for line in TIMELINE.splitlines()])
    assert [round(r["build"], 2) for r in rows] == [0.5, 0.2, 0.5]
    assert [r["model"] for r in rows] == [10.0, 4.0, 39.5]
    assert [round(r["apply"], 2) for r in rows] == [17.0, 0.1, 18.0]
    assert [r["changed"] for r in rows] == [True, False, True]
    text = cycle_report.report(rows)
    assert "apply, turns that changed the plan: n=2 median=17.5" in text
    assert "apply, turns that changed nothing: n=1 median=0.1" in text


def test_595_cycle_report_pairs_an_older_timeline_with_chat_out():
    rows = cycle_report.cycles([json.loads(line) for line in TIMELINE.splitlines()])
    jobs = cycle_report.chat_out_jobs(CHAT_OUT, "GER")
    assert jobs == [(True, 2), (False, 0), (True, 9)]
    assert cycle_report.pair_jobs(rows, jobs) is None
    assert [(r["cold"], r["tools"]) for r in rows] == jobs
    text = cycle_report.report(rows)
    assert "model, new process: n=2" in text and "new processes per 100 cycles: 66.7" in text
    # one job more than the cycles: the one whose removal pairs best is left out
    rows = cycle_report.cycles([json.loads(line) for line in TIMELINE.splitlines()])
    extra = jobs[:1] + [(False, 30)] + jobs[1:]
    assert cycle_report.pair_jobs(rows, extra) == 1
    assert [r["tools"] for r in rows] == [2, 0, 9]


# --- (c) the launch files off the turn ------------------------------------------------------------

def test_595_a_live_plan_turn_does_not_wait_for_the_launch_files(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    release = threading.Event()
    compiled: list[tuple[str, list]] = []
    real = baked.compile_plan

    def slow_compile(plan, *a, **k):
        compiled.append((threading.current_thread().name, [r.get("id") for r in plan["rules"]]))
        release.wait(5)
        out = real(plan, *a, **k)
        out.refused.append("rule bad_one: a made-up refusal for the test")
        return out

    monkeypatch.setattr(baked, "compile_plan", slow_compile)
    rule = {"id": "guard_fin", "do": [DIRECTIVE]}

    def plan(text, session, **_):
        session.host.call("add_rule", rule)
        return {"rules": [], "summary": "x", "messages": []}

    sov = w.responder("SOV", plan=plan, live=AlwaysLive())
    sov.live = True
    started = time.monotonic()
    sov.plan_job(Job(reasons=["war declared"]))
    assert time.monotonic() - started < 4                 # the turn did not wait for compile
    assert [r["id"] for r in sov.plan["rules"]] == ["guard_fin"]     # the plan in force has it
    release.set()
    assert sov._committer.flush(10)
    assert compiled and all(name != threading.main_thread().name for name, _ids in compiled)
    assert compiled[-1][1] == ["guard_fin"]               # the newest plan is the one written
    saved = json.loads((sov.run_dir / baked.PLAN_FILE).read_text(encoding="utf-8"))
    assert [r["id"] for r in saved["plan"]["rules"]] == ["guard_fin"]
    # what the compile left out reaches the next plan prompt, once
    sov.plan_job(Job(reasons=["again"]))
    assert "bad_one: a made-up refusal" in sov.plan_session.prompts[1]
    sov.close()


def test_595_close_writes_a_plan_still_waiting(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    gate = threading.Event()
    seen: list = []
    real = baked.compile_plan

    def slow(plan, *a, **k):
        gate.wait(5)
        seen.append([r.get("id") for r in plan["rules"]])
        return real(plan, *a, **k)

    monkeypatch.setattr(baked, "compile_plan", slow)
    sov = w.responder("SOV", live=AlwaysLive())
    sov.live = True
    sov._commit_plan({"rules": [{"id": "a", "do": [DIRECTIVE]}], "summary": ""})
    sov._commit_plan({"rules": [{"id": "b", "do": [OTHER]}], "summary": ""})
    gate.set()
    sov.close()
    assert seen[-1] == ["b"] and not sov._committer.pending()


def test_595_without_the_live_channel_the_files_are_written_in_the_turn(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    names: list[str] = []
    real = baked.compile_plan
    monkeypatch.setattr(baked, "compile_plan",
                        lambda plan, *a, **k: (names.append(threading.current_thread().name),
                                               real(plan, *a, **k))[1])
    sov = w.responder("SOV")
    sov._commit_plan({"rules": [{"id": "a", "do": [DIRECTIVE]}], "summary": ""})
    assert names == [threading.current_thread().name]


# --- (d) the plan in force as a diff ----------------------------------------------------------------

def test_595_a_warm_plan_process_gets_only_the_rules_that_changed(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    turn = {"n": 0}

    def plan(text, session, **_):
        turn["n"] += 1
        if turn["n"] == 2:
            session.host.call("add_rule", {"id": "guard_est", "do": [OTHER]})
        return {"rules": [], "summary": "x", "messages": []}

    sov = w.responder("SOV", plan=plan, live=AlwaysLive())
    sov.plan = {"rules": [{"id": "guard_fin", "do": [DIRECTIVE]}], "summary": "x"}
    session = sov.plan_session
    session.alive, session.starts = True, 1
    for reason in ("one", "two", "three"):
        sov.plan_job(Job(reasons=[reason]))
    first, second, third = session.prompts
    assert 'Your plan in force: [{"id": "guard_fin"' in first
    assert "nothing changed since" in second and "guard_fin" not in second.split("Summary:")[0]
    assert "except these changes" in third and '"guard_est"' in third
    assert '"guard_fin"' not in third.split("Summary:")[0]
    # a new process gets the whole list again
    session.starts = 2
    sov.plan_job(Job(reasons=["four"]))
    assert 'Your plan in force: [{"id": "guard_fin"' in session.prompts[3]
    assert '"guard_est"' in session.prompts[3]
    sov.close()


def test_595_a_failed_turn_sends_the_whole_list_next_time(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    turn = {"n": 0}

    def plan(text, session, **_):
        turn["n"] += 1
        if turn["n"] == 2:
            return Reply(timed_out=True)
        return {"rules": [], "summary": "x", "messages": []}

    sov = w.responder("SOV", plan=plan, live=AlwaysLive())
    sov.plan = {"rules": [{"id": "guard_fin", "do": [DIRECTIVE]}], "summary": "x"}
    sov.plan_session.alive, sov.plan_session.starts = True, 1
    for reason in ("one", "two", "three"):
        sov.plan_job(Job(reasons=[reason]))
    assert "nothing changed since" in sov.plan_session.prompts[1]
    assert 'Your plan in force: [{"id": "guard_fin"' in sov.plan_session.prompts[2]
    sov.close()


# --- (e) drop_rule with several ids ---------------------------------------------------------------

def test_595_drop_rule_takes_several_ids_in_one_call():
    host = tools.ToolHost("GER", lambda tag, order: {"accepted": True, "lines": []},
                          plan={"rules": [{"id": "a", "do": []}, {"id": "b", "do": []},
                                          {"id": "c", "do": []}]})
    out = host.call("drop_rule", {"ids": ["a", "c", "zz"]})
    assert not out.is_error and host.dropped == ["a", "c"]
    assert "there is no rule 'zz'" in out.text
    assert host.call("drop_rule", {"id": "b"}).data == {"dropped": "b"}
    assert host.call("drop_rule", {}).is_error


# --- (f) game_clock ---------------------------------------------------------------------------------

def test_595_game_clock_text_states_facts_only():
    text = tools.GAME_CLOCK.description
    for advice in ("quiet year", "battle you want", "use this for"):
        assert advice not in text
    assert "speed 1 while they are delivered" in text and "1 = 0.5" in text


def test_595_the_plan_system_prompt_names_game_clock_when_it_is_offered(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    fake = SimpleNamespace(call=lambda args: (True, ""), close=lambda: None)
    with_clock = w.responder("SOV", clock_tool=fake)
    assert "game_clock pauses the game or sets its speed" in with_clock.plan_session.system
    without = w.responder("SOV")
    assert "game_clock" not in without.plan_session.system
    with_clock.close()
    without.close()


# --- the review of PR #600 ------------------------------------------------------------------------

def test_595_new_goals_while_live_are_the_plan_written_last(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)

    def plan(text, session, **_):
        session.host.call("add_rule", {"id": "guard_fin", "do": [DIRECTIVE]})
        return {"rules": [], "summary": "x", "messages": [],
                "goals": [{"id": "hold_fin", "text": "Keep Finland."}]}

    sov = w.responder("SOV", plan=plan, live=AlwaysLive())
    sov.live = True
    sov.plan_job(Job(reasons=["war declared"]))
    assert sov._committer.flush(30)
    saved = json.loads((sov.run_dir / baked.PLAN_FILE).read_text(encoding="utf-8"))["plan"]
    assert saved.get("goals") == sov.plan.get("goals") and saved["goals"]
    assert [r["id"] for r in saved["rules"]] == ["guard_fin"]
    sov.close()


def test_595_a_plan_submitted_after_close_is_still_written():
    from hoi4_harness.plan_commit import Committer

    written: list = []
    c = Committer(lambda plan: written.append(plan["n"]) or [])
    c.submit({"n": 1})
    assert c.close(10)
    c.submit({"n": 2})                       # e.g. a delivery result after close
    assert written[-1] == 2 and not c.pending()


def test_595_a_failing_write_does_not_wedge_the_writer():
    from hoi4_harness.plan_commit import Committer

    logs: list[str] = []
    c = Committer(lambda plan: (_ for _ in ()).throw(OSError("disk full")), log=logs.append)
    c.submit({"n": 1})
    assert c.flush(10) and not c.pending()
    assert any("disk full" in line for line in logs)


def test_595_a_refusal_shown_to_a_turn_that_failed_is_shown_again(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    turn = {"n": 0}

    def plan(text, session, **_):
        turn["n"] += 1
        return Reply(timed_out=True) if turn["n"] == 1 else {"rules": [], "summary": "x", "messages": []}

    sov = w.responder("SOV", plan=plan, live=AlwaysLive())
    sov._committer._refused.append("rule bad_one: refused for the test")
    for reason in ("one", "two", "three"):
        sov.plan_job(Job(reasons=[reason]))
    first, second, third = sov.plan_session.prompts
    assert "bad_one" in first and "bad_one" in second and "bad_one" not in third
    sov.close()
