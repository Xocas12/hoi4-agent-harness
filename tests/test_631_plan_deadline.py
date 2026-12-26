"""#631: a planning turn that reaches its deadline keeps what its answered calls staged, the
tools' reply times are in the ``decided`` mark, and a look waiting on a save read or a tree build
holds the tool server for at most its bound. All with fakes."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

from hoi4_harness import tools
from hoi4_harness.agent.llm.claude_session import Reply
from test_baked_chat import DIRECTIVE, World

RULE = {"id": "barbarossa", "when": {"always": True}, "do": [DIRECTIVE], "why": "war"}


def _marks(responder, kind):
    path = responder.run_dir / "timeline.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
    return [r for r in rows if r.get("kind") == kind]


def _run(tmp_path, monkeypatch, plan):
    world = World(tmp_path, monkeypatch, person="POL", llm=())
    log: list[str] = []
    sov = world.responder("SOV", plan=plan)
    sov._log = log.append
    sov.queue_plan("war")
    return sov, sov.run_pending_job(), log


def test_631_a_rule_staged_before_the_deadline_is_applied_as_partial(tmp_path, monkeypatch):
    def plan(text, session, **_):
        assert not session.host.call("add_rule", RULE).is_error
        return Reply(timed_out=True, elapsed_s=600.0)

    sov, result, log = _run(tmp_path, monkeypatch, plan)
    assert [r["id"] for r in sov.plan["rules"]] == ["barbarossa"]
    assert result.timed_out and result.applied
    assert sov.plan_news[0].endswith("(partial)") and "barbarossa" in " ".join(sov.plan_news)
    assert any("(partial)" in line for line in log)
    assert not any("nothing changed" in line for line in log)
    decided = _marks(sov, "decided")[0]
    assert decided["kept"] == ["barbarossa"] and decided["tool_max"] == "add_rule"
    assert 0 <= decided["tool_max_s"] <= decided["tool_s"]
    assert _marks(sov, "applied")[0]["partial"] is True
    assert sov.plan_host.changes()["rules"] == []                  # not applied a second time
    assert any("reached its deadline" in r for r in sov.held_back)  # the next turn is told


def test_631_a_call_still_running_at_the_deadline_is_waited_for_and_kept(tmp_path, monkeypatch):
    entered = threading.Event()

    def plan(text, session, **_):
        compile_fn = session.host.compile_fn

        def slow(tag, order):
            entered.set()
            time.sleep(0.05)
            return compile_fn(tag, order)

        session.host.compile_fn = slow
        threading.Thread(target=session.host.call, args=("add_rule", RULE), daemon=True).start()
        assert entered.wait(2)
        return Reply(timed_out=True, elapsed_s=600.0)

    sov, _result, _log = _run(tmp_path, monkeypatch, plan)
    assert [r["id"] for r in sov.plan["rules"]] == ["barbarossa"]


def test_631_a_deadline_with_nothing_staged_changes_nothing(tmp_path, monkeypatch):
    def plan(text, session, **_):
        session.host.call("plan", {})
        return Reply(timed_out=True, elapsed_s=600.0)

    sov, result, log = _run(tmp_path, monkeypatch, plan)
    assert sov.plan["rules"] == [] and not result.applied
    assert any("nothing changed" in line for line in log)
    decided = _marks(sov, "decided")[0]
    assert "kept" not in decided and decided["tool_max"] == "plan"


def test_631_a_failed_turn_that_is_not_a_deadline_still_drops_what_it_staged(tmp_path, monkeypatch):
    def plan(text, session, **_):
        session.host.call("add_rule", RULE)
        return Reply(is_error=True, error="the claude session ended")

    sov, _result, _log = _run(tmp_path, monkeypatch, plan)
    assert sov.plan["rules"] == [] and sov.plan_host.changes()["rules"] == []


def _host(look_fn=None, log=None):
    return tools.ToolHost("GER", lambda tag, order: {"accepted": True}, look_fn=look_fn,
                          log=log)


def test_631_the_reply_time_counts_from_the_request_and_is_logged():
    log: list[str] = []
    host = _host(log=log.append)
    server = tools.ToolServer(host)
    try:
        # as call_endpoint sends it, from a request that left 3 s before it was picked up
        server.answer({"token": server.token, "name": "plan", "arguments": {},
                       "sent": time.time() - 3.0})
        tools.call_endpoint(server.endpoint, server.token, {"name": "plan", "arguments": {}})
    finally:
        server.close()
    (first, late), (_second, quick) = host.take_timings()
    assert first == "plan" and late >= 3.0 and 0 <= quick < 3.0
    assert log[0].startswith("tool plan: ok in 3.")
    assert host.take_timings() == []


def test_631_a_slow_save_read_holds_the_tool_server_no_longer_than_the_bound():
    release, reads = threading.Event(), []

    def slow_reader(view, ident):
        reads.append(view)
        release.wait(5)
        return "the save's screen"

    host = _host(look_fn=slow_reader)
    host.look_bound_s = 0.05
    server = tools.ToolServer(host)
    ask = {"name": "look", "arguments": {"view": "state", "id": "97"}}
    try:
        started = time.monotonic()
        first = tools.call_endpoint(server.endpoint, server.token, ask)
        held = time.monotonic() - started
        assert first["is_error"] and "not ready after 0.05 s" in first["text"]
        assert held < 1.0                                       # the read itself waits 5 s
        rule = tools.call_endpoint(server.endpoint, server.token,
                                   {"name": "add_rule", "arguments": RULE})
        assert not rule["is_error"]                             # the server still answers
        release.set()
        host.look_bound_s = 2.0
        again = tools.call_endpoint(server.endpoint, server.token, ask)
    finally:
        release.set()
        server.close()
    assert again == {"text": "the save's screen", "is_error": False}
    assert reads == ["state"]                                   # the same read, not a second one


def test_631_a_tree_build_holding_its_lock_does_not_hold_the_look_past_the_bound():
    build = threading.Lock()

    def tree_lookup(view, ident):
        if build.acquire(timeout=5):          # as WorldFile's reads wait for a build's writes
            build.release()
        return {"view": view, "text": "page"}

    host = _host(look_fn=tree_lookup)
    host.look_bound_s = 0.05
    with build:
        started = time.monotonic()
        outcome = host.call("look", {"view": "file", "id": "INDEX.md"})
        assert time.monotonic() - started < 1.0
    assert outcome.is_error and "building the tree" in outcome.text


def test_631_a_look_that_raises_is_still_answered_and_a_live_look_is_not_moved():
    threads = []

    def look_fn(view, ident):
        threads.append(threading.current_thread())
        if view == "now":
            return "live"
        raise KeyError("no such screen")

    host = _host(look_fn=look_fn)
    failed = host.call("look", {"view": "state", "id": "1"})
    assert failed.is_error and "KeyError" in failed.text
    assert host.call("look", {"view": "now", "id": "front"}).text == "live"
    assert threads[1] is threading.current_thread() and threads[0] is not threads[1]


def test_631_front_intent_does_not_wait_for_a_save_read_past_the_bound(tmp_path, monkeypatch):
    release = threading.Event()

    class SlowReader:
        def picture(self, state):
            release.wait(5)
            return None

    sov = World(tmp_path, monkeypatch, person="POL", llm=()).responder("SOV")
    sov.sight = SimpleNamespace(own=SimpleNamespace(observer=SlowReader(), _state=lambda: None))
    monkeypatch.setattr(tools, "LOOK_BOUND_S", 0.05)
    try:
        started = time.monotonic()
        assert sov._own_divisions() is None
        assert time.monotonic() - started < 1.0
    finally:
        release.set()


def test_631_a_live_looks_fallback_screen_is_bounded_too(tmp_path, monkeypatch):
    release = threading.Event()

    def slow_screen(view, ident):
        release.wait(5)
        return {"view": view}

    sov = World(tmp_path, monkeypatch, person="POL", llm=()).responder("SOV")
    sov._screen_lookup = slow_screen
    sov.plan_host.look_bound_s = 0.05
    try:
        started = time.monotonic()
        out = sov._bounded_screen_lookup("state", "97")
        assert time.monotonic() - started < 1.0 and "not ready" in out["error"]
        release.set()
        sov.plan_host.look_bound_s = 2.0
        assert sov._bounded_screen_lookup("state", "97") == {"view": "state"}
    finally:
        release.set()
