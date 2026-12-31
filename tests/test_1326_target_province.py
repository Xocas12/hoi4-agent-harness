"""#1326: an operation against a state names the province the game's AI does, the state's most
valuable one the target holds. 19 of the 22 AI picks in the rig's saves are that one; the engine
takes the state from whichever province is named."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import spy_ops, spy_plan
from test_1073_spy_live_check import live  # noqa: F401

INDEX = SimpleNamespace(states={"6": SimpleNamespace(provinces=["61", "62", "63"])})
SAVE = """HOI4txt
date="1941.7.1.1"
countries={
	GER={
		capital=1
	}
}
states={
	6={
		owner="FRA"
		controller="GER"
	}
}
provinces={
	61={
		controller="GER"
	}
	62={
		controller="GER"
		victory_points=10.0
	}
	63={
		victory_points=30.0
	}
}
"""


def pick(text: str, target: str = "GER") -> int:
    return spy_ops._province(6, target, spy_ops.Shape("state"), spy_plan.world(text, "ENG"), INDEX)


def test_1326_the_most_valuable_province_the_target_holds():
    assert pick(SAVE) == 62                      # not 61, the lowest; 63 is still its owner's
    assert pick(SAVE.replace("\t63={\n", '\t63={\n\t\tcontroller="GER"\n')) == 63


def test_1326_a_state_worth_nothing_gives_its_lowest_held_one():
    bare = SAVE.replace("\t\tvictory_points=10.0\n", "").replace("\t\tvictory_points=30.0\n", "")
    assert pick(bare) == 61
    assert pick(bare.replace('\t61={\n\t\tcontroller="GER"\n', "\t61={\n")) == 62


class Clock:
    """A game whose operation 7 is, day by day, what ``days`` lists."""

    def __init__(self, days):
        self.days, self.at = days, 0

    @property
    def date(self):
        return f"1942.1.{self.at + 1}"

    def side(self, tag):
        op = self.days[min(self.at, len(self.days) - 1)]
        return SimpleNamespace(b=SimpleNamespace(ops={7: op} if op else {}))

    def wait(self, days, until=None):
        for _ in range(days):
            if until is not None and until():
                return True
            self.at += 1
        return until is None or bool(until())


def op(started=False, province=62):
    return spy_ops.Op(7, 4713, "operation_contacts", "GER", started, provinces=(province,))


@pytest.mark.parametrize("days,ok", [
    ([op(), op(), op(True)], True),
    ([op()], False),                                            # it never leaves preparation
    ([op(), None], False),                                      # the game dropped it
    ([op(), op(True), None], False),                            # it started and was dropped
    ([op(), op(True, 61)], False)])                             # aimed at another province
def test_1326_the_rig_step_passes_on_a_started_operation_that_goes_on(live, days, ok):  # noqa: F811
    got, says = live.runs(Clock(days), "ENG", 7, 20)()
    assert got is ok, says
