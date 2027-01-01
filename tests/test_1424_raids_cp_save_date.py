"""#1424: the raids page and plan_raid say which save their command power comes from (EDIT-A: the
page said 17.4, the 01-04 save's value, under "as of 1945-01-26", when the game had 29.0)."""

from __future__ import annotations

from hoi4_harness import projects_raids, raid_plan
from test_1023_raid_orders import ctx, index  # noqa: F401 - the fixture


def test_1424_the_raids_page_names_the_save_its_command_power_comes_from(index):  # noqa: F811
    out = projects_raids.raids_view(ctx(index), None)
    assert out["command_power"] == 60.5
    assert "save of 1942.7.1" in out["command_power_from"]
    assert "grows every day" in out["command_power_from"]
    one = projects_raids.raids_view(ctx(index), "nuclear_strike")
    assert "save of 1942.7.1" in one["command_power"]["from"]


def test_1424_the_command_power_refusal_names_the_save_and_says_it_may_be_more_now():
    w = raid_plan.World("USA", command_power=17.4, date="1945.1.4.11")
    types = {"oilfield_raid": {"command_power": 20}}
    try:
        raid_plan.plan({"type": "oilfield_raid"}, w, types, None, {}, lambda t: 1)
    except raid_plan.Refused as exc:
        text = str(exc)
    else:
        raise AssertionError("not refused")
    assert "takes 20 command power and you have 17.4" in text
    assert "save of 1945.1.4.11" in text and "may have more now" in text
