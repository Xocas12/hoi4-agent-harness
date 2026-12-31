"""#1367: a mission in a state goes with the country that controls it, our own for root out
resistance (0x1ac6920, 0x19e2260); an operation refused for a network nobody is on says so."""

from __future__ import annotations

from hoi4_harness import spy_ops, spy_plan
from test_1075_intelligence_orders import Game, index, order, remember, route  # noqa: F401


def test_1367_root_out_resistance_names_the_country_that_controls_the_state(tmp_path, index):  # noqa: F811
    game = Game(tmp_path)
    got = route(game, index)(order("set_operative_mission", operatives=[101],
                                   mission="root_out_resistance", state=6))
    assert got.ok, got.text
    assert (game.posted[0][1]["target"], game.posted[0][1]["state"]) == (1, 6)     # 1 is GER


def test_1367_a_network_nobody_is_on_is_named_as_such():
    """Rig check P8R: 87.75 in 47 states of GER, no operative on it, and the game counts 0."""
    w = spy_plan.World("ENG", networks={"GER": {64: 87.8, 65: 80.0}, "ITA": {2: 75.0}},
                       strength={"GER": 0.0, "ITA": 75.0})
    assert "no operative is on your network there, which stands at 87.8" in spy_ops._unmanned(w, "GER")
    assert spy_ops._unmanned(w, "ITA") == spy_ops._unmanned(w, "FRA") == ""
