"""#307: sovereign mode where the harness, not the model, hands every idle army a front.

The model runs the economy, the game's AI runs the armies (control = "sovereign", human_ai off),
and with ``sovereign_auto_fronts`` an army with divisions and no front gets one each turn at war
without the model spending a call on it. Fake game only: nothing here has been seen live.
"""

from __future__ import annotations

from types import SimpleNamespace

from campaign_helpers import say
from hoi4_harness import auto_fronts as AF
from hoi4_harness import sovereign
from hoi4_harness.types import ArmyGroup, ArmyPlan, War
from test_161_sovereign import Playing, groups_of, holds, records, sovereign_world, wakes
from test_independent_hands import play


def _state(groups, wars, date="1937-01-01"):
    return SimpleNamespace(army_groups=groups, divisions=None, wars=wars, date=date)


def _front(n=3):
    return [ArmyPlan("front", path=[1, 2], assigned=n)]


def test_307_idle_armies_largest_first_go_to_bordering_enemies_heaviest_first():
    groups = [ArmyGroup("1", "Small", members=2), ArmyGroup("2", "Big", members=9),
              ArmyGroup("3", "Busy", members=5, plans=_front()), ArmyGroup("4", "Empty", members=0),
              ArmyGroup("5", "Mid", members=4)]
    wars = [War("D02", enemy_divisions=10), War("D01", enemy_divisions=30),
            War("FAR", enemy_divisions=99, borders=False)]
    assert AF.plan(_state(groups, wars), {}, "1937-01-01") == [
        ("Big", "D01"), ("Mid", "D02"), ("Small", "D01")]


def test_307_a_front_the_model_gave_is_never_touched_and_peace_sends_nothing():
    groups = [ArmyGroup("1", "Busy", members=5, plans=_front())]
    assert AF.plan(_state(groups, [War("D01")]), {}, "1937-01-01") == []
    idle = [ArmyGroup("1", "Idle", members=5)]
    assert AF.plan(_state(idle, []), {}, "1937-01-01") == []
    assert AF.plan(_state(idle, [War("X", borders=False)]), {}, "1937-01-01") == []


def test_307_an_army_still_idle_after_a_try_waits_retry_days(tmp_path):
    idle = [ArmyGroup("1", "Idle", members=5)]
    tried = AF.note({}, [("Idle", "D01")], "1937-01-01")
    AF.save(tmp_path, tried)
    tried = AF.load(tmp_path)
    assert AF.plan(_state(idle, [War("D01")], "1937-01-08"), tried, "1937-01-08") == []
    assert AF.plan(_state(idle, [War("D01")], "1937-01-15"), tried, "1937-01-15") == [("Idle", "D01")]


def test_307_the_brief_says_the_harness_hands_out_fronts():
    state = _state([ArmyGroup("1", "Idle", members=5)], [War("D01")])
    assert not any("Auto fronts" in line for line in sovereign.brief_lines(state))
    assert any("Auto fronts" in line for line in sovereign.brief_lines(state, auto_fronts=True))


def test_307_on_the_fake_both_armies_get_a_front_and_the_model_is_not_woken_for_them(tmp_path):
    world = sovereign_world(tmp_path, sovereign_auto_fronts=True)
    client = Playing([say("nothing for the armies", ("advance_time", {"days": 20, "reason": "x"}))]
                     * 3, nap=20, fake=world.fake)
    play(world, client, until="1936-03-01")
    groups = groups_of(world)
    assert holds(groups["1st Army"]) and holds(groups["2nd Army"]), world.fake.ui_log[-12:]
    assert groups["1st Army"]["execution"] == 1                      # balanced
    assert not any(r.startswith("army without a front") for r in wakes(tmp_path)), wakes(tmp_path)
    sent = [c for rec in records(tmp_path) for c in rec.get("calls", [])
            if c.get("name") == "assign_army_front"]
    assert sent == [], "the model sent no front: the harness did"
    log = (tmp_path / "run" / "campaign.log").read_text(encoding="utf-8")
    assert "auto front: 1st Army vs GER: sent" in log and "auto front: 2nd Army vs GER: sent" in log
    assert "GER: refused" not in log
    assert (tmp_path / "run" / AF.FILE).exists()


def test_307_off_by_default_the_model_is_woken_as_before(tmp_path):
    world = sovereign_world(tmp_path)
    client = Playing([say("wait", ("advance_time", {"days": 20, "reason": "x"}))] * 3, nap=20,
                     fake=world.fake)
    play(world, client, until="1936-02-15")
    assert wakes(tmp_path)[0].startswith("army without a front")
    assert not holds(groups_of(world)["1st Army"])
