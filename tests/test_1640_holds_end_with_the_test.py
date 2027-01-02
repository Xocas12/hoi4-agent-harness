"""#1640: a hold that a test leaves open is not a hold of the process for the next test.

clock.holding_here() looks at every hold the process has made, and save_guard asks for no save
that can wait while one of them holds the clock (#1557). A test's held game never ends its hold
(test_545_sight_during_hold.held_game), and the tests' timer keeps the hold alive
(test_481_clock_hold.Timer.made). So from the first such test on, the standing pass of every
later test was told ``a hold has the game paused for a decision`` and asked for no save: four
tests of #1634 passed alone and failed after tests/test_1624_clock_peek_lock.py.

tests/conftest.py gives every test a set of holds of its own. Here a hold is left open in the
two ways a test can find one: made before the test began (a module's fixture), and made by the
test that ran before it.
"""

from __future__ import annotations

import pytest

from hoi4_harness import clock
from hoi4_harness import save_guard as G
from test_545_sight_during_hold import held_game
from test_1455_save_sharing import MISSION, Rig, _made_up, route

#: the held games that the tests here left open, for the tests that run after them
LEFT: list = []


@pytest.fixture(scope="module")
def left_open(tmp_path_factory):
    """A held game whose hold is never ended, there before a test starts."""
    w = held_game(tmp_path_factory.mktemp("held"))
    assert w.hold.holding
    return w


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return _made_up(monkeypatch, Rig(tmp_path))         # (no folder of other countries' holds)


def test_1640_a_hold_made_before_the_test_is_not_a_hold_of_the_process_in_it(left_open, rig):
    assert left_open.hold.holding, "the hold is still open"
    assert not clock.holding_here(), "a hold left open before this test counts in it"
    assert not G._paused()


def test_1640_a_hold_made_in_a_test_counts_in_that_test(tmp_path, rig):
    w = held_game(tmp_path)                             # begins a hold and never ends it
    LEFT.append(w)
    assert w.hold.holding and clock.holding_here() and G._paused()


def test_1640_the_hold_the_test_before_left_open_is_not_this_tests(rig):
    if not LEFT:
        pytest.skip("runs after the test that leaves its hold open")
    assert LEFT[0].hold.holding, "the hold is still open"
    assert not clock.holding_here(), "the hold of the test before this one counts in this one"
    assert not G._paused()


def test_1640_a_standing_pass_asks_for_its_save_whatever_hold_was_left_open(left_open, rig):
    """What failed in the suite: the standing pass of a test that ran after a held game."""
    assert left_open.hold.holding
    r = route(rig)
    assert r(MISSION).ok and len(rig.asked) == 1
    lines = r.keep()
    assert len(rig.asked) == 2, f"the standing pass asked for no save: {lines}"
    assert not any("a hold has the game paused" in line for line in lines)
