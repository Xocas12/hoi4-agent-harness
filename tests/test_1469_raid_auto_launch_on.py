"""#1469: set_raid_auto_launch turns auto-launch on (CSetRaidAutoComplete, the screen's toggle)
after it sets the threshold the LLM picks (CSetRaidAutoLaunchOption). EDIT-B3's raids 557 and 559
had only the threshold (auto_launch_option="LOW") and sat prepared 17 days at a 90% chance. The
LLM is told whether a prepared raid will launch by itself, and why one that waits does not."""

from __future__ import annotations

import pytest

from hoi4_harness import cmdchannel, projects_raids, raid_plan
from test_855_raid_alerts import _ctx, _raid, _save
from test_1023_raid_orders import index, order, route  # noqa: F401 - the fixture
from test_1290_raid_risk_auto_launch import SetGame


def test_1469_the_toggle_layout_is_the_screens_command():
    lay = cmdchannel.load_layouts()["commands"]
    cmd = lay["CSetRaidAutoComplete"]
    assert cmd["class"] == "NRaids::NNet::CSetRaidAutoComplete" and cmd["ctor_rva"] == "0x1bccea0"
    assert cmd["size"] == 56 and cmd["status"] == "confirmed"
    assert [a["name"] for a in cmd["args"]] == ["raid", "auto_complete"]
    assert "does not turn auto-launch on" in lay["CSetRaidAutoLaunchOption"]["effect"]


def test_1469_on_posts_the_threshold_then_the_toggle(tmp_path, index):  # noqa: F811
    game = SetGame(tmp_path)
    got = route(game, index)(order("set_raid_auto_launch", raid=500, auto_launch=True,
                                   min_success=60))
    assert got.ok and "above 60%" in got.text, got.text
    assert game.set == [("auto", 500, 3), ("toggle", 500, 1)]


def test_1469_off_posts_only_the_toggle(tmp_path, index):  # noqa: F811
    game = SetGame(tmp_path)
    got = route(game, index)(order("set_raid_auto_launch", raid=500, auto_launch=False))
    assert got.ok and "auto-launch off" in got.text, got.text
    assert game.set == [("toggle", 500, 0)]


@pytest.mark.parametrize("pct", [50, 100, "high", -20])
def test_1469_a_threshold_the_screen_does_not_offer_is_refused(tmp_path, index, pct):  # noqa: F811
    game = SetGame(tmp_path)
    got = route(game, index)(order("set_raid_auto_launch", raid=500, auto_launch=True,
                                   min_success=pct))
    assert not got.ok and "min_success is one of 0, 20, 40, 60 or 80" in got.text
    assert game.set == []


def test_1469_thresholds_read_as_the_screen_does():
    assert [raid_plan.auto_threshold(n) for n in raid_plan.AUTO_OPTIONS] == [0, 20, 40, 60, 80]
    assert raid_plan.auto_threshold('"LOW"') == 20 and raid_plan.auto_threshold(None) is None


def _mine(phase, days=0, auto=""):
    row = _raid(557, "USA", "SPR", phase, typ="nuclear_missile_strike", where="province=3938")
    extra = f"\t\t\t\t\tnr_days_launchable={days}\n" + auto
    return row.replace("\t\t\t\t\tphase=", extra + "\t\t\t\t\tphase=", 1)


OPTION_ONLY = '\t\t\t\t\tauto_launch_option="LOW"\n'
ON_HIGH = '\t\t\t\t\tauto_launch=yes\n\t\t\t\t\tauto_launch_option="HIGH"\n'


def test_1469_the_ready_alert_says_whether_it_launches_by_itself():
    before = _save("1945.8.1.1", {"USA": [_mine("PREPARING", auto=OPTION_ONLY)]})
    after = _save("1945.8.3.1", {"USA": [_mine("PREPARED", 1, OPTION_ONLY)]})
    got = projects_raids.detect_raids(_ctx(before, "USA"), _ctx(after, "USA"))
    ready = [a.text for a in got if a.kind == "raid_ready"]
    assert ready and "auto-launch is off, so it goes only by launch_raid" in ready[0]
    on = _save("1945.8.3.1", {"USA": [_mine("PREPARED", 1, ON_HIGH)]})
    got = projects_raids.detect_raids(_ctx(before, "USA"), _ctx(on, "USA"))
    assert "waits for a success chance above 60%" in [a.text for a in got if a.kind == "raid_ready"][0]


def test_1469_a_raid_prepared_a_week_without_launching_is_reported_once_with_why():
    six = _save("1945.8.9.1", {"USA": [_mine("PREPARED", 6, OPTION_ONLY)]})
    seventeen = _save("1945.8.20.1", {"USA": [_mine("PREPARED", 17, OPTION_ONLY)]})
    got = projects_raids.detect_raids(_ctx(six, "USA"), _ctx(seventeen, "USA"))
    waiting = [a.text for a in got if a.kind == "raid_waiting"]
    assert len(waiting) == 1 and "prepared for 17 days and has not launched" in waiting[0]
    assert "auto-launch is off" in waiting[0] and "launch_raid raid=557" in waiting[0]
    later = seventeen.replace('date="1945.8.20.1"', 'date="1945.8.25.1"').replace(
        "nr_days_launchable=17", "nr_days_launchable=22")
    assert not [a for a in projects_raids.detect_raids(_ctx(seventeen, "USA"), _ctx(later, "USA"))
                if a.kind == "raid_waiting"]


def test_1469_the_raids_view_row_says_it():
    raid = {"phase": "PREPARED", "auto_launch_option": '"LOW"'}
    assert projects_raids.auto_launch_text(raid).startswith("off: it launches only by launch_raid")
    raid["auto_launch"] = "yes"
    assert "above 20%" in projects_raids.auto_launch_text(raid)


def test_1469_auto_launch_is_offered_and_posted_without_unproven(tmp_path, index):  # noqa: F811
    # EDIT-B4 (#1469): raids 557 and 558 launched by themselves once the toggle was on, so the
    # order is the LLM's by default, as the recall became in #1462; only "on" is proven live
    lay = cmdchannel.load_layouts()["commands"]
    for name in ("CSetRaidAutoComplete", "CSetRaidAutoLaunchOption"):
        assert lay[name]["status"] == "confirmed" and "EDIT-B4" in lay[name]["evidence"], name
    assert 'Only "on" is proven' in lay["CSetRaidAutoComplete"]["evidence"]
    game = SetGame(tmp_path)
    r = route(game, index, unproven=False)
    assert r.offers("set_raid_auto_launch")
    got = r(order("set_raid_auto_launch", raid=500, auto_launch=True, min_success=80))
    assert got.ok, got.text
    assert game.set == [("auto", 500, 4), ("toggle", 500, 1)]
