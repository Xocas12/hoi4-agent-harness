"""Step 3: routine (scheduled) wakes go to the cheaper model when one is configured; critical and
opportunity wakes, a new war and the economy pass go to the strong one."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness.agent.loop import AgentLoop
from hoi4_harness.config import HarnessConfig


def _loop(routine):
    return SimpleNamespace(planner="strong", routine_planner=routine)


def test_routine_only_for_plain_scheduled_wakes():
    loop = _loop("cheap")
    assert AgentLoop._client_for(loop, "scheduled", False) == "cheap"
    assert AgentLoop._client_for(loop, "scheduled", True) == "strong"       # economy pass
    assert AgentLoop._client_for(loop, "critical", False) == "strong"
    assert AgentLoop._client_for(loop, "opportunity", False) == "strong"


def test_off_by_default():
    assert HarnessConfig().routine_planner.provider == ""
    assert AgentLoop._client_for(_loop(None), "scheduled", False) == "strong"
