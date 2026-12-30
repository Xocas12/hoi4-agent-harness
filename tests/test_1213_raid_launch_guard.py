"""#1213: launch_raid's war check on a live raid. The save writes victim_country only once a raid has
ended, so the victim of a raid still to launch is read from who holds its target; the engine's own
launch only asserts CanLaunch(), so this check is the only one. Plus the rig probe's offline scan
and its hold loop. Nothing here touches a game."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import raid_plan

ROOT = Path(__file__).resolve().parents[1]

#: a facility strike as V1-B's autosave (1941-06-01) writes a prepared raid: no victim_country
RAID = """
raids={
	countries={
		{
			tag="GER"
			raid_instance={
				{
					id={ id=491 type=84 }
					prep_time=2160
					nr_days_launchable=3
					phase="PREPARED"
					type="facility_strike"
					target={
						building={
							template=naval_facility
							location=13070
						}
					}
					unit={
						air_wing={ id=12 type=69 }
					}
					raid_source={
						type=air_base
						province=11548
						tag="GER"
					}
				}
				{
					id={ id=487 type=84 }
					prep_time=1262
					phase="ENDED"
					outcome="CANCELED"
					type="facility_strike"
					target={
						building={
							template=land_facility
							location=9534
						}
					}
					victim_country="FRA"
				}
			}
		}
	}
}
"""

TYPES = {"facility_strike": {"launchable": "has_war_with = FROM", "days_to_prepare": "90"},
         "nuclear_strike": {"launchable": "has_war_with = FROM", "nukes": 1}}
INDEX = SimpleNamespace(states={"126": SimpleNamespace(provinces=["13070", "6488"])})


def _world(enemies=(), states=None, prov_ctl=None, nukes=None) -> raid_plan.World:
    from hoi4_harness import savescan as S

    w = raid_plan.World("GER", enemies=set(enemies), nukes=nukes or {},
                        states=states if states is not None else {126: ("ENG", "ENG")},
                        prov_ctl=prov_ctl or {})
    w.raids = raid_plan.raids_of(S.SaveScan(RAID))
    return w


def test_1213_a_live_raid_carries_its_target_and_preparation():
    w = _world()
    live = next(r for r in w.raids if r.id == 491)
    assert (live.victim, live.province, live.prep_hours, live.days_launchable) == ("", 13070,
                                                                                    2160.0, 3)
    assert raid_plan.victim_of(live, w, INDEX) == "ENG"
    ended = next(r for r in w.raids if r.id == 487)
    assert raid_plan.victim_of(ended, w, INDEX) == "FRA"          # the save's own word wins


def test_1213_launch_refuses_a_prepared_raid_at_peace_with_the_targets_holder():
    with pytest.raises(raid_plan.Refused, match="only at war with ENG"):
        raid_plan.launch({"raid": 491}, _world(enemies={"FRA"}), TYPES, INDEX)


def test_1213_launch_posts_at_war_with_the_targets_holder():
    assert raid_plan.launch({"raid": 491}, _world(enemies={"ENG"}), TYPES, INDEX).id == 491


def test_1213_the_province_controller_is_the_victim_where_it_differs():
    w = _world(enemies={"ENG"}, prov_ctl={13070: "USA"})
    with pytest.raises(raid_plan.Refused, match="only at war with USA"):
        raid_plan.launch({"raid": 491}, w, TYPES, INDEX)


def test_1213_launch_refuses_when_the_targets_holder_cannot_be_read():
    with pytest.raises(raid_plan.Refused, match="cannot be checked"):
        raid_plan.launch({"raid": 491}, _world(enemies={"ENG"}, states={}), TYPES, INDEX)


def test_1213_the_route_passes_its_index_to_the_launch_check():
    text = (ROOT / "src/hoi4_harness/deskcmd.py").read_text(encoding="utf-8")
    assert "raid_plan.launch(args, world, self._types(), self.index)" in text


def test_1213_the_offline_scan_lists_raids_to_launch_bombs_and_bombers():
    w = _world(enemies={"ENG"}, nukes={"nuclear_bomb": 2, "thermonuclear_bomb": None})
    w.wings = {7: raid_plan.Wing(7, "strat_bomber", 100, 125), 8: raid_plan.Wing(8, "cas", 100, 1),
               9: raid_plan.Wing(9, "strat_bomber", 5, 2)}
    orig = raid_plan.world
    raid_plan.world = lambda text, tag: w
    try:
        rows = raid_plan.candidates("", TYPES, INDEX, ["GER"])
    finally:
        raid_plan.world = orig
    assert [r["raid"] for r in rows[0]["raids"]] == [491]
    raid = rows[0]["raids"][0]
    assert (raid["victim"], raid["at_war"], raid["prepared_days"], raid["days_launchable"]) == (
        "ENG", True, 90.0, 3)
    assert rows[0]["nukes"] == {"nuclear_bomb": 2}
    assert rows[0]["strategic_bomber_wings"] == [{"wing": 7, "planes": 100, "state": 125}]


def _probe():
    spec = importlib.util.spec_from_file_location("raidprobe", ROOT / "scripts/raidprobe.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_1213_the_probe_holds_for_the_time_asked_renewing_each_minute(capsys):
    from hoi4_harness import projects_raids

    t = [0.0]
    calls = []

    class Route:
        tag, HOLD_RENEW_S, HOLD_LEASE_S = "GER", 60, 180

        def keep_hold(self):
            calls.append(t[0])
            self.last_hold = {"held": True, "patched": True, "skipped": len(calls) // 2}
            projects_raids.HELD.add("GER")
            return "raid AI held (0 daily runs skipped so far)" if len(calls) == 1 else ""

    def sleep(s):
        t[0] += s

    try:
        assert _probe()._hold(Route(), 150, [], sleep=sleep, clock=lambda: t[0]) == 0
    finally:
        projects_raids.HELD.discard("GER")
    assert calls == [0.0, 60.0, 120.0]
    out = capsys.readouterr().out
    assert "raid AI held" in out and "lapses 180 s" in out
    # the DLL's counters, printed when they change: skipped rises while the AI is held
    assert "skipped=0" in out and "skipped=1" in out and out.count("skipped=1") == 1


def test_1213_a_live_probe_order_needs_the_game_and_scan_does_not(capsys):
    mod = _probe()
    with pytest.raises(SystemExit):
        mod.main(["launch", "raid=1"])
    assert "launch needs --pid" in capsys.readouterr().err
    assert "scan" in mod.__doc__ and "hold" in mod.__doc__
