"""#1339: the game has no idle operative. The agency's update puts one without a mission on
counter-intelligence at home, so that is what a save shows after mission=none."""

from __future__ import annotations

import pytest

from hoi4_harness import espionage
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
