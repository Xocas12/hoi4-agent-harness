"""law_queue.py: a law refused only for political power is sent the first turn there is enough
(live 12-15: Republican Spain sat on civilian_economy all war in every run)."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import law_queue as LQ
from hoi4_harness.campaign.runner import CampaignSupervisor
from hoi4_harness.types import ActionResult


def test_queue_due_and_brief(tmp_path):
    assert LQ.load(tmp_path) is None and LQ.brief_line(None, 10) is None
    LQ.queue(tmp_path, "low_economic_mobilisation", 150, "1936-09-10")
    q = LQ.load(tmp_path)
    assert q == {"law": "low_economic_mobilisation", "cost": 150, "since": "1936-09-10"}
    assert not LQ.due(q, 149.9) and LQ.due(q, 150) and not LQ.due(q, None)
    line = LQ.brief_line(q, 31)
    assert "Queued law: low_economic_mobilisation" in line and "(now 31)" in line
    LQ.drop(tmp_path)
    assert LQ.load(tmp_path) is None


def _sup(tmp_path, results):
    sent = []

    def act_many(calls, date, auto=False):
        sent.extend(calls)
        return [results.pop(0)]

    lines = []
    return SimpleNamespace(config=SimpleNamespace(dry_run=False), run_dir=tmp_path,
                           env=SimpleNamespace(act_many=act_many),
                           log=SimpleNamespace(line=lines.append)), sent, lines


def test_the_runner_sends_it_when_political_power_is_there(tmp_path):
    LQ.queue(tmp_path, "low_economic_mobilisation", 150, "1936-09-10")
    sup, sent, lines = _sup(tmp_path, [ActionResult(ok=True, action="change_law", message="sent")])
    CampaignSupervisor._queued_law(sup, SimpleNamespace(political_power=120, date="1937-01-01"))
    assert sent == []
    CampaignSupervisor._queued_law(sup, SimpleNamespace(political_power=151, date="1937-02-01"))
    assert sent[0].name == "change_law" and sent[0].arguments == {"law": "low_economic_mobilisation"}
    assert LQ.load(tmp_path) is None and "sent at 151" in lines[-1]


def test_another_refusal_drops_it_and_a_power_refusal_keeps_it(tmp_path):
    LQ.queue(tmp_path, "war_economy", 150, None)
    sup, _, lines = _sup(tmp_path, [
        ActionResult(ok=False, action="change_law",
                     message="war_economy costs 150 political power, 149 held"),
        ActionResult(ok=False, action="change_law", message="war_economy needs war support above 50%")])
    state = SimpleNamespace(political_power=150, date="1937-02-01")
    CampaignSupervisor._queued_law(sup, state)
    assert LQ.load(tmp_path) is not None
    CampaignSupervisor._queued_law(sup, state)
    assert LQ.load(tmp_path) is None and "dropped: war_economy needs war support" in lines[-1]
