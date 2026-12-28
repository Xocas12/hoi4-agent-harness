"""#1235: the P10N rig run's gate. Each layout the run flips to confirmed carries the run's
evidence, and a missing pass cannot merge by accident: "TO FILL" fails here until it is replaced
by what the later save showed. A layout whose step failed goes back to static (and drops the
suffix), so the PR can turn on only the actions that passed. Air and navy have left
control_profile.UNPROVEN, so a confirmed layout posts at the default profile."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hoi4_harness import control_profile as CP
from hoi4_harness import deskcmd
from test_1084_airnavy_route import Channel, save

LAYOUTS = Path(__file__).resolve().parents[1] / "src" / "hoi4_harness" / "data" / "cmd_layouts.json"
COMMANDS = json.loads(LAYOUTS.read_text(encoding="utf-8"))["commands"]
P10N = sorted(n for n, c in COMMANDS.items() if "P10 rig run (#1235" in c.get("evidence", ""))


def test_1235_the_flipped_layouts_are_air_or_navy_and_confirmed():
    assert P10N, "no layout carries the P10N evidence"
    for name in P10N:
        assert COMMANDS[name]["status"] == "confirmed", name
        assert COMMANDS[name]["domain"] in ("air", "navy"), name


@pytest.mark.parametrize("name", P10N)
def test_1235_each_flip_rests_on_a_later_save_not_to_fill(name):
    evidence = COMMANDS[name]["evidence"]
    assert "TO FILL" not in evidence, (
        f"{name}: the P10N evidence is not filled in; write what the later save showed, or put "
        "the layout back to static")


def test_1235_air_and_navy_left_unproven_and_unproven_is_still_taken():
    assert "air" not in CP.UNPROVEN and "navy" not in CP.UNPROVEN
    assert CP.parse("commander,unproven=navy").unproven == {"navy"}


def test_1235_at_the_default_profile_a_confirmed_fleet_order_posts():
    ch = Channel()
    r = deskcmd.AirNavyRoute("GER", lambda o, rule=None: None, lambda: ch, Path("x"),
                             lambda: {"GER": 5}, None, unproven=())
    texts = iter([save(), save(tf_mission=1)])
    r._save = lambda channel: next(texts)          # noqa: SLF001
    r({"name": "fleet_order", "arguments": {"action": "mission", "task_force": 7156,
                                             "mission": "patrol"}})
    assert ch.recipes, "a confirmed navy layout was not posted at the default profile"
