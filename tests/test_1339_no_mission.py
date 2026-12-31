"""#1339: the game has no idle operative. The agency's update puts one without a mission on
counter-intelligence at home, so that is what a save shows after mission=none."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import espionage, spy_plan
from test_1073_spy_live_check import live  # noqa: F401
from test_1075_intelligence_orders import Game, index, order, remember, route  # noqa: F401


class Agency(Game):
    """The fake game with the agency's update: a free operative goes where ``to`` says."""
    to = ("counter_intelligence", "GER", None)

    def do(self, name, v):
        super().do(name, v)
        for one in self.agency["ops"]:
            if one["state"] == "on_mission" and not one["mission"]:
                one["mission"] = self.to


@pytest.mark.parametrize("to,ok", [(Agency.to, True), (("counter_intelligence", "ITA", None), False),
                                   (("control_trade", "SWE", None), False)])
def test_1339_counter_intelligence_at_home_is_what_none_gives(tmp_path, index, to, ok):  # noqa: F811
    game = Agency(tmp_path)
    game.to = to
    got = route(game, index)(order("set_operative_mission", operatives=[100], mission="none"))
    assert game.posted[0][1]["mission"] == 0
    assert got.ok is ok, got.text
    assert to[0] in got.text and ("sent, not confirmed" in got.text) is not ok


def test_1339_the_tool_says_where_a_free_operative_goes():
    text = open(espionage.__file__, encoding="utf-8").read()
    assert "none leaves them idle" not in text and "counter-intelligence at home" in text


def _one(status, mission="none", target=""):
    return spy_plan.Operative(id=1020, type=1, name="Ute", status=status, mission=mission, target=target)


@pytest.mark.parametrize("status", sorted(spy_plan.BUSY))
def test_1339_an_operative_without_a_mission_is_free_only_when_in_play(status):
    assert spy_plan.at_home(_one("on_mission"), "GER")
    assert not spy_plan.at_home(_one(status), "GER")


class Held:
    """The rig session as ``handed_back`` sees it: after the release the operative is ``then``."""
    date, tags = "1941.12.1.2", ("GER",)

    def __init__(self, now, then):
        self.now, self.then, self.held = now, then, True

    def side(self, tag):
        one = self.now if self.held else self.then
        return SimpleNamespace(w=SimpleNamespace(operatives={one.id: one}))

    def order(self, tag, name, **args):
        return False, "Ute is on an operation"

    def hold(self, days):
        self.held = False

    def wait(self, days, until=lambda: False):
        return until()


HOME = _one("on_mission", "counter_intelligence", "GER")


@pytest.mark.parametrize("now,then,ok,says", [
    (HOME, _one("on_operation"), True, "gave it work"),
    (HOME, _one("on_mission", "control_trade", "SWE"), True, "control_trade"),
    (HOME, HOME, False, "no work after 20 days"),
    (HOME, _one("on_capture"), False, "captured"),
    (_one("on_operation"), HOME, False, "on an operation")])
def test_1339_the_rig_check_reads_the_operation_too(live, now, then, ok, says):  # noqa: F811
    got, text = live.handed_back(Held(now, then), "GER", 1020, 30)()
    assert got is ok and says in text, text
