"""law_queue.py: a law refused only for political power is sent the first turn there is enough
(live 12-15: Republican Spain sat on civilian_economy all war in every run)."""

from __future__ import annotations

from types import MethodType, SimpleNamespace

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
        if calls[0].name == "steer_spending":
            return [ActionResult(ok=True, action="steer_spending", message="ok") for _ in calls]
        return [results.pop(0)]

    lines = []
    sup = SimpleNamespace(config=SimpleNamespace(dry_run=False), run_dir=tmp_path,
                          env=SimpleNamespace(act_many=act_many),
                          log=SimpleNamespace(line=lines.append),
                          loop=SimpleNamespace(policy=SimpleNamespace(clock_cap_days=None)))
    for name in ("_hold_pp", "_release_pp"):
        setattr(sup, name, MethodType(getattr(CampaignSupervisor, name), sup))
    return sup, sent, lines


def _laws(sent):
    return [c for c in sent if c.name == "change_law"]


def test_the_runner_sends_it_when_political_power_is_there(tmp_path):
    LQ.queue(tmp_path, "low_economic_mobilisation", 150, "1936-09-10")
    sup, sent, lines = _sup(tmp_path, [ActionResult(ok=True, action="change_law", message="sent")])
    CampaignSupervisor._queued_law(sup, SimpleNamespace(political_power=120, date="1937-01-01"))
    assert _laws(sent) == []
    CampaignSupervisor._queued_law(sup, SimpleNamespace(political_power=151, date="1937-02-01"))
    (law,) = _laws(sent)
    assert law.arguments == {"law": "low_economic_mobilisation"}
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


def test_the_daily_gain_projects_the_day_it_is_affordable(tmp_path):
    LQ.queue(tmp_path, "low_economic_mobilisation", 150, "1937-05-12")
    q = LQ.observe(tmp_path, LQ.load(tmp_path), 100, "1937-06-01")
    assert LQ.days_until(q, 100) is None                  # one reading: no gain known yet
    q = LQ.observe(tmp_path, q, 114, "1937-06-15")         # 1 a day
    assert q["rate"] == 1.0 and LQ.days_until(q, 114) == 36
    q = LQ.observe(tmp_path, q, 2, "1937-06-29")           # the AI spent: the gain stays
    assert q["rate"] == 1.0 and LQ.days_until(q, 2) == 148
    assert LQ.days_until(q, 150) == 0
    assert "about 36 days at the current gain" in LQ.brief_line(q, 114)


def test_round_2_the_ai_is_steered_off_its_spends_while_a_law_waits_and_freed_after(tmp_path):
    """Live 12-15 round 2: queued at 14.9 PP, the AI spent 140 twice and the law never went out."""
    (tmp_path / "steering.json").write_text('{"pp_amount idea": "less"}', encoding="utf-8")
    LQ.queue(tmp_path, "low_economic_mobilisation", 150, "1937-05-12")
    sup, sent, lines = _sup(tmp_path, [ActionResult(ok=True, action="change_law", message="sent")])
    CampaignSupervisor._queued_law(sup, SimpleNamespace(political_power=20, date="1937-05-12"))
    steers = [c.arguments for c in sent if c.name == "steer_spending"]
    assert {"kind": "pp", "id": "political_advisor", "level": "less"} in steers
    assert {"kind": "pp_amount", "id": "idea", "level": "less"} not in steers   # the model's own
    held = LQ.load(tmp_path)["held"]
    assert "pp decision" in held and "pp_amount idea" not in held
    CampaignSupervisor._queued_law(sup, SimpleNamespace(political_power=40, date="1937-05-26"))
    assert len([c for c in sent if c.name == "steer_spending"]) == len(steers)   # once, not again
    sent.clear()
    CampaignSupervisor._queued_law(sup, SimpleNamespace(political_power=150, date="1937-12-01"))
    assert _laws(sent) and LQ.load(tmp_path) is None
    cleared = [c.arguments for c in sent if c.name == "steer_spending"]
    assert {c["level"] for c in cleared} == {"clear"} and len(cleared) == len(held)
    assert {"kind": "pp_amount", "id": "idea", "level": "clear"} not in cleared


def test_round_2_the_clock_stops_the_day_the_law_is_affordable(tmp_path):
    LQ.queue(tmp_path, "low_economic_mobilisation", 150, "1937-05-12")
    sup, _, _ = _sup(tmp_path, [])
    CampaignSupervisor._queued_law(sup, SimpleNamespace(political_power=100, date="1937-06-01"))
    assert sup.loop.policy.clock_cap_days is None
    CampaignSupervisor._queued_law(sup, SimpleNamespace(political_power=135, date="1937-06-15"))
    assert sup.loop.policy.clock_cap_days == 6               # 2.5 a day, 15 to go
    LQ.drop(tmp_path)
    CampaignSupervisor._queued_law(sup, SimpleNamespace(political_power=10, date="1937-06-21"))
    assert sup.loop.policy.clock_cap_days is None


def test_the_loop_honours_the_cap():
    from hoi4_harness.agent.loop import AgentLoop

    policy = SimpleNamespace(campaign=object(), review_days=lambda state: 14, clock_cap_days=3)
    loop = SimpleNamespace(policy=policy, config=SimpleNamespace(days_per_turn=7))
    assert AgentLoop._turn_days(loop, None, 0) == 3
    policy.clock_cap_days = None
    assert AgentLoop._turn_days(loop, None, 0) == 14
