"""The perception-lag budget at the line rate of speed 5 (perception_bench.py; docs/perception.md).

The budget: **line -> alert under one game hour at p90**, at 16 game hours a wall second (the
fastest speed-5 rate on record, the 11-22 run: 1.5 s a game day), so 62.5 ms. Why one game hour:
it is the resolution of the game's own clock, of the mod's hourly reflex chain (the fast path the
mod runs without the model) and of ``on_state_control_changed`` lines; under it the model hears of
a lost state in the same game hour the mod's reflex acts on it. The fast tier (the situation the
wake prompt starts from) is refreshed in the same batch, so it has the same budget. The tree's
INDEX is refreshed on the tick: within TICK_S plus one pass.

Each test runs the old pipeline (the responder of 7c66298: 2 s ticks) on the same replay and
requires it to miss the budget it sets: the negative control in the test itself.
"""

from __future__ import annotations

import os
import sys

import pytest

from hoi4_harness import perception_bench as B
from hoi4_harness.responder import TICK_S

#: The fastest game hours per wall second measured at speed 5 (docs/perception.md).
SPEED5_HPS = 16.0
ONE_GAME_HOUR_MS = 1000.0 / SPEED5_HPS
SECONDS = 4.0

#: The two wall-clock budgets below measure the machine as much as the code. GitHub's macOS
#: runner measured p90 102 ms against the 62.5 ms budget on the first macOS run (#472), with
#: nothing dropped, which reads as a slow shared runner (one run; no other Mac has been
#: measured). They are skipped under GitHub Actions on macOS and only there; the ubuntu jobs
#: still enforce the budget, and so does a run on any other Mac.
shared_mac_runner = pytest.mark.skipif(
    sys.platform == "darwin" and os.environ.get("GITHUB_ACTIONS") == "true",
    reason="a wall-clock budget on GitHub's shared macOS runner measures the runner (#472)")


@pytest.fixture(scope="module")
def runs():
    return {name: B.run(name, SPEED5_HPS, SECONDS, tree=True).table() for name in ("new", "old")}


@shared_mac_runner
def test_line_to_alert_p90_is_under_one_game_hour_at_speed_5(runs):
    new, old = runs["new"], runs["old"]
    assert new["missed"] == 0 and new["line_to_alert"]["n"] >= 12, new
    assert new["line_to_alert"]["p90_ms"] < ONE_GAME_HOUR_MS, new["line_to_alert"]
    # negative control: the 2 s tick of the old responder is many game hours late
    assert old["line_to_alert"]["p90_ms"] > ONE_GAME_HOUR_MS * 4, old["line_to_alert"]


@shared_mac_runner
def test_the_fast_tier_is_refreshed_in_the_same_game_hour(runs):
    new, old = runs["new"], runs["old"]
    assert new["line_to_fast_tier"]["p90_ms"] < ONE_GAME_HOUR_MS, new["line_to_fast_tier"]
    assert old["line_to_fast_tier"] == {}            # the old path had no tier between ticks


def test_the_tree_index_is_refreshed_about_a_tick_sooner(runs):
    """The tree (about 0.1-0.3 s of CPU a pass, growing with the log it keeps) stays on the tick:
    TICK_S (1 s, was 2 s) plus one pass. It is the slow tier; the fast tier above is the one the
    wake prompt starts from."""
    new, old = runs["new"], runs["old"]
    if new["notes"]:
        pytest.skip("; ".join(new["notes"]))
    assert new["line_to_tier_a"]["p90_ms"] < TICK_S * 1000 + 1000, new["line_to_tier_a"]
    assert old["line_to_tier_a"]["p90_ms"] > new["line_to_tier_a"]["p90_ms"], (old, new)


def test_nothing_is_dropped_at_speed_5_and_the_reader_stays_light(runs):
    new = runs["new"]
    assert new["perception"]["dropped"] == {"urgent": 0, "wake": 0, "note": 0}
    assert new["stages_ms"]["classify batch (Perception.feed)"]["p90"] < 5.0
