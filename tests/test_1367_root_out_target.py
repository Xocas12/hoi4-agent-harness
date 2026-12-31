"""#1367: a mission in a state goes with the country that controls it, our own for root out
resistance (0x1ac6920, 0x19e2260); an operation refused for a network nobody is on says so."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import spy_ops, spy_plan
from test_1073_spy_live_check import live  # noqa: F401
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


class Loaded:
    """The rig session over one hour: what the operative does before it and after it."""
    report = {"steps": {}, "notes": []}

    def __init__(self, *does):
        self.does, self.date, self.kept, self.asked = list(does), "1942.1.17.12", [], []

    def side(self, tag):
        one = spy_plan.Operative(8846, 4713, "Ann", 1, (), "on_mission", *self.does[0])
        return SimpleNamespace(w=SimpleNamespace(operatives={8846: one}))

    def wait(self, days, until=None):
        self.date = "1942.1.17.13"
        del self.does[:-1]
        return until is None or until()

    def keep(self, name):
        self.kept.append(name)

    save = write = lambda self: None

    def hold(self, seconds=0):
        self.asked.append((set(self.tags), seconds))

    def say(self, line):
        pass

    def trial(self, name, tag, run):
        self.said = run()[1]


NET, HOME = ("build_intel_network", "GER", 55), ("counter_intelligence", "ENG")


@pytest.mark.parametrize("after,ok,says", [(NET, True, "every mission stands"),
                                           (HOME, False, "8846 build_intel_network in state 55 (GER) "
                                                         "-> counter_intelligence (ENG)")])
def test_1367_the_first_hour_names_who_lost_a_mission(live, after, ok, says):  # noqa: F811
    s = Loaded(NET, after)
    got, text = live.first_hour(s, "ENG")()
    assert got is ok and says in text and s.kept == ["HOUR1"]


@pytest.mark.parametrize("after,ok", [(NET, True), (HOME, False)])
def test_1367_one_operative_moves_and_the_others_are_looked_at(live, monkeypatch, after, ok):  # noqa: F811
    s = Loaded(NET, after)
    monkeypatch.setattr(live, "doing", lambda *a, **k: True)

    def order(tag, name, **args):
        s.wait(1)
        return True, "posted"
    s.order = order
    got, text = live.moved_alone(s, "ENG", 10572, "ENG_MOVED", "quiet_network", 6)()
    assert got is ok and ("8846" in text) is (not ok) and s.kept == ["ENG_MOVED"]


def test_1367_the_control_holds_nobody_and_keeps_the_save_it_loaded(live):  # noqa: F811
    s = Loaded(NET, HOME)
    assert live.run(s, live.load) == 0
    assert s.kept == ["LOADED", "START", "HOUR1", "END"]
    assert all(not tags for tags, _ in s.asked) and "counter_intelligence" in s.said
