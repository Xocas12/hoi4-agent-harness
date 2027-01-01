"""#1290: the risk dial and the auto-launch toggle of a planned raid, posted as the raids screen's
own commands (CSetRaidRiskLevelCommand 0x1bcd080, CSetRaidAutoLaunchOption 0x1bccf90), on the
#1023 fixture save and fake DLL."""

from __future__ import annotations

import pytest

from hoi4_harness import cmdchannel, deskcmd, hooks, live_routes, projects_raids, raid_plan
from test_1023_raid_orders import Game, index, order, route  # noqa: F401 - the fixture

RISK, AUTO, TOGGLE = 0x1bcd080, 0x1bccf90, 0x1bccea0      # #1469: the toggle too


class SetGame(Game):
    """The #1023 fake DLL, which also takes the two setters and keeps what they set."""

    def __init__(self, folder):
        super().__init__(folder)
        self.set: list[tuple[str, int, int]] = []

    def post_wait(self, recipe, timeout=5.0, **kw):
        if recipe.ctor_rva in (RISK, AUTO, TOGGLE):
            name = {RISK: "risk", AUTO: "auto", TOGGLE: "toggle"}[recipe.ctor_rva]
            self.posted.append((name, recipe))
            self.set.append((name, int.from_bytes(recipe.blob[12:16], "little"), recipe.args[1]))
            return cmdchannel.Ack(1, posted=True, check="wrapper")
        return super().post_wait(recipe, timeout, **kw)


def test_1290_risk_and_auto_launch_post_the_screens_commands(tmp_path, index):  # noqa: F811
    game = SetGame(tmp_path)
    r = route(game, index)
    got = r(order("set_raid_risk", raid=501, risk_level=2))
    assert got.ok, got.text
    assert "raid 501 (facility_strike on province 22) to risk high" in got.text
    got = r(order("set_raid_auto_launch", raid=500, auto_launch=True))
    assert got.ok and "to auto-launch on" in got.text, got.text
    # #1469: the threshold (default 40%: option 2), then the toggle on
    assert game.set == [("risk", 501, 2), ("auto", 500, 2), ("toggle", 500, 1)]
    _name, recipe = game.posted[-1]
    assert recipe.size == 56 and recipe.blob[8:12] == (raid_plan.RAID_TYPE).to_bytes(4, "little")


@pytest.mark.parametrize("name,args,why", [
    ("set_raid_risk", {"raid": 600, "risk_level": 1}, "ENG's, not yours"),
    ("set_raid_risk", {"raid": 502, "risk_level": 1}, "raid 502 is ended"),
    ("set_raid_risk", {"raid": 501, "risk_level": 3}, "not 0 \\(low\\), 1 \\(medium\\) or 2"),
    ("set_raid_risk", {"raid": 501}, "needs risk_level"),
    ("set_raid_auto_launch", {"raid": 501, "auto_launch": "maybe"}, "needs auto_launch"),
    ("set_raid_auto_launch", {"raid": 502, "auto_launch": False}, "raid 502 is ended"),
])
def test_1290_refused_with_the_reason_and_nothing_posted(tmp_path, index, name, args, why):  # noqa: F811
    game = SetGame(tmp_path)
    got = route(game, index)(order(name, **args))
    assert not got.ok
    import re
    assert re.search(why, got.text), got.text
    assert game.set == []


def test_1290_offered_only_where_the_layout_can_post(tmp_path, index):  # noqa: F811
    game = SetGame(tmp_path)
    assert route(game, index, unproven=True).offers("set_raid_risk")
    lay = cmdchannel.load_layouts()
    confirmed = {**lay, "commands": {**lay["commands"], **{
        n: {**lay["commands"][n], "status": "confirmed"}
        for n in (deskcmd.RAID_CREATE, deskcmd.RAID_LAUNCH, deskcmd.RAID_CANCEL)}}}
    r = route(game, index, unproven=False)
    r.layouts = confirmed
    # #1469: the auto-launch commands are confirmed from EDIT-B3/B4; the risk dial's is not
    assert r.offers("launch_raid") and not r.offers("set_raid_risk")
    assert r.offers("set_raid_auto_launch")


def test_1290_the_orders_are_listed_and_checked_before_the_route(index, monkeypatch):  # noqa: F811
    monkeypatch.setattr(projects_raids, "ROUTED", {"GER"})
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    orders = projects_raids.raid_orders("GER")
    assert "risk dial" in orders["set_raid_risk"] and "auto-launch" in orders["set_raid_auto_launch"]
    assert hooks.ORDERS["set_raid_risk"].fn({"raid": 501, "risk_level": 2}, "GER", index)
    with pytest.raises(hooks.OrderError, match="risk_level 0, 1 or 2"):
        hooks.ORDERS["set_raid_risk"].fn({"raid": 501, "risk_level": 5}, "GER", index)
    with pytest.raises(hooks.OrderError, match="true or false"):
        hooks.ORDERS["set_raid_auto_launch"].fn({"raid": 501, "auto_launch": "yes"}, "GER", index)
    assert "set_raid_risk" in deskcmd.RAID_ORDERS and "set_raid_auto_launch" in raid_plan.ORDERS
