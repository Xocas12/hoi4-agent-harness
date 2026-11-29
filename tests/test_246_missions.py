"""#246 item 27: a mission about to time out wakes the model (once), and running missions are in
the brief with the days left counted from the game's date, not the save's."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import missions as MI
from hoi4_harness.campaign.progress import ProgressTracker
from hoi4_harness.campaign.runner import CampaignLog, CampaignSupervisor
from hoi4_harness.config import HarnessConfig
from hoi4_harness.types import GameState
from hoi4_harness.world_full import read_decisions

BLOCK = {"decision_status": {"active_timed_decision": [
    {"decision": "GER_mefo_bills_mission", "days": "96", "state": "active"},
    {"decision": "SOV_the_stalin_constitution_mission", "days": "0", "state": "re_enable_cooldown"},
    {"decision": "GER_some_timed_decision", "days": "5", "state": "active"},
]}}


def test_running_keeps_active_missions_and_ages_them_by_the_save():
    decisions = read_decisions(BLOCK)
    assert MI.running(decisions, "1937-03-01", "1937-03-11") == [("GER_mefo_bills_mission", 86)]


def test_alerts_once_per_mission_under_the_warning():
    seen: set[str] = set()
    assert MI.alerts([("GER_mefo_bills_mission", 30)], "1937-01-01", seen) == []
    first = MI.alerts([("GER_mefo_bills_mission", 12)], "1937-01-19", seen)
    assert len(first) == 1 and first[0].severity == "critical" and "12 days" in first[0].text
    assert MI.alerts([("GER_mefo_bills_mission", 5)], "1937-01-26", seen) == []


def test_brief_line():
    assert MI.brief_lines([]) == []
    line = MI.brief_lines([("GER_mefo_bills_mission", 9), ("X_mission", -2)])[0]
    assert "GER_mefo_bills_mission 9 days left" in line and "X_mission EXPIRED" in line


def _sup(tmp_path, decisions, save_date):
    full = SimpleNamespace(countries={"GER": SimpleNamespace(decisions=decisions)})
    world = SimpleNamespace(world=SimpleNamespace(full=full, date=save_date))
    reader = SimpleNamespace(country="GER", _pending=[])
    env = SimpleNamespace(world=world, adapter=SimpleNamespace(reader=reader))
    sup = CampaignSupervisor(HarnessConfig(country="GER", dry_run=False), env=env,
                             tracker=ProgressTracker(), log=CampaignLog(None), run_dir=tmp_path)
    return sup, reader


def test_the_runner_queues_one_critical_event_and_the_brief_line(tmp_path):
    sup, reader = _sup(tmp_path, read_decisions(BLOCK), "1937-03-01")
    state = GameState(country="GER", date="1937-05-25")       # 96 - 85 = 11 days left
    sup._mission_alerts(state)
    assert [e.kind for e in state.events] == ["mission_expiring"]
    assert reader._pending == state.events                     # the brief's re-read shows it
    again = GameState(country="GER", date="1937-05-26")
    sup._mission_alerts(again)
    assert again.events == []
    assert "10 days left" in sup.mission_brief_lines(again)[0]
