"""#1378: a quiet network order sends the others on that network home (rig runs P8R, P8MOVE_A), so
the LLM is told before, asked once, and told after; nobody is moved by the harness itself."""

from __future__ import annotations

import pytest

from hoi4_harness import espionage, spy_plan, tools
from test_1075_intelligence_orders import INDEXES, Game, index, op, order, remember, route  # noqa: F401

BUILD, QUIET = ("build_intel_network", "ENG", 2), ("quiet_network", "ENG", 2)
ORDER = "set_operative_mission"


class Rule(Game):
    """The game's own rule after a mission set in a state (0x1287c00)."""

    def do(self, name, v):
        super().do(name, v)
        if name != "CSetOperativeMissionCommand" or v["mission"] not in (1, 2, 5, 8):
            return
        for o in self.agency["ops"]:
            on = o["mission"] and o["mission"][0] in spy_plan.ON_NETWORK and \
                INDEXES[o["mission"][1]] == v["target"]
            if on and o["id"] not in v["operative_id"] and \
                    (o["mission"][0] == "quiet_network") != (v["mission"] == 2):
                o["mission"] = ("counter_intelligence", "GER", None)


def game(tmp_path, *missions):
    return Rule(tmp_path, ops=[op(100 + i, name, mission=m) for i, (name, m) in
                               enumerate(zip(("Anna", "Bruno", "Dora", "Emil"), missions, strict=False))])


@pytest.mark.parametrize("has,mission,why", [
    (BUILD, "quiet_network", "goes to sleep as a whole, and the game sends home your others on it"),
    (QUIET, "build_intel_network", "an active mission is expected to send home your others on it")])
def test_1378_refused_with_the_names_until_it_is_accepted(tmp_path, index, has, mission, why):  # noqa: F811
    g = game(tmp_path, has, None, ("control_trade", "SWE", None))
    r = route(g, index)
    got = r(order(ORDER, operatives=[101], mission=mission, state=2))
    assert not got.ok and not got.pending and not g.posted
    assert why in got.text and "100 " in got.text and "Anna" in got.text and "Dora" not in got.text
    assert "others_go_home: true" in got.text
    # accepted in other words: another shape of the order, and the flag
    got = r(order(ORDER, mission=mission, others_go_home=True, target="ENG", state=2, operatives=[101]))
    assert got.ok and len(g.posted) == 1 and g.posted[0][1]["operative_id"] == [101], got.text
    assert "now at home as well: 100 " in got.text and "Dora" not in got.text


@pytest.mark.parametrize("has,mission,who", [
    (BUILD, "propaganda", [101]),               # an active mission beside active ones
    (BUILD, "quiet_network", [100, 101]),       # everyone on it gets the same order
    (("build_intel_network", "FRA", 6), "quiet_network", [101]),        # another country's network
    (None, "quiet_network", [101])])
def test_1378_an_order_that_sends_nobody_home_is_not_held_up(tmp_path, index, has, mission, who):  # noqa: F811
    g = game(tmp_path, has, None)
    got = route(g, index)(order(ORDER, operatives=who, mission=mission, state=2))
    assert got.ok and "at home as well" not in got.text, got.text


def test_1378_the_llm_is_told_before_it_orders():
    schema = tools.order_schema(ORDER)["properties"]
    assert schema["others_go_home"]["type"] == "boolean"
    assert "sent home" in tools._description(ORDER)
    assert "sent home" in espionage.MISSION_RULES["quiet_network"]
    assert not tools.validate(ORDER, {"operatives": [1], "mission": "quiet_network", "state": 2,
                                      "others_go_home": True})
