"""#675: a tool call the MCP client gave up on is not staged later behind the model's back. A look
does not hold the lock staging needs; a call that reaches the lock after its caller's deadline,
or after the turn it was sent in ended, is not run; and a timed-out client tells the model it is
unknown whether the call was staged."""

from __future__ import annotations

import threading
import time

from hoi4_harness import hoi4_mcp, tools
from test_631_plan_deadline import RULE, _host


def test_675_a_slow_look_then_an_add_rule_stages_one_rule_in_the_turn_that_asked():
    release = threading.Event()

    def slow_reader(view, ident):
        release.wait(3)
        return "the save's screen"

    host = _host(look_fn=slow_reader)
    host.look_bound_s = 5.0
    server = tools.ToolServer(host)
    client = hoi4_mcp.forwarding(server.endpoint, server.token, timeout=1.0)
    looked: dict = {}
    look = threading.Thread(target=lambda: looked.update(
        reply=client.call("look", {"view": "state", "id": "97"})), daemon=True)
    try:
        look.start()
        time.sleep(0.2)                                    # the look is reading the save
        text, is_error = client.call("add_rule", RULE)
        assert not is_error, text                          # not held behind the look
        assert list(host.staged) == ["barbarossa"]         # staged now, in this turn
        release.set()
        look.join(5)
        assert looked["reply"] == ("the save's screen", False)
        assert list(host.staged) == ["barbarossa"]         # once, not again after the look
    finally:
        release.set()
        server.close()


def test_675_a_call_whose_client_gave_up_is_not_staged_and_the_model_is_told_it_is_unknown():
    host = _host()
    server = tools.ToolServer(host)
    client = hoi4_mcp.forwarding(server.endpoint, server.token, timeout=0.5)
    try:
        with host._lock:                                   # a staging call still running
            text, is_error = client.call("add_rule", RULE)
            assert is_error
            assert "unknown whether add_rule was staged" in text and "nothing was staged" not in text
            time.sleep(0.3)
        time.sleep(0.5)                                    # the queued call reaches the lock now
        assert host.staged == {}
        assert any("its caller stopped waiting" in o.text for _, _, o in host.calls)
    finally:
        server.close()


def test_675_a_call_sent_before_the_turn_ended_is_not_staged_in_the_next_turn():
    host = _host()
    replies: list = []
    with host._lock:                                       # queued behind a call of turn 1
        caller = threading.Thread(target=lambda: replies.append(host.call("add_rule", RULE)),
                                  daemon=True)
        caller.start()
        time.sleep(0.2)
        host.reset()                                       # the turn engine ends turn 1
    caller.join(5)
    assert host.staged == {}
    assert replies[0].is_error and "the turn it was sent in has ended" in replies[0].text
    assert not host.call("add_rule", RULE).is_error       # turn 2's own call is staged
    assert list(host.staged) == ["barbarossa"]
