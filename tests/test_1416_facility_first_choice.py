"""#1416: with ``aifilter=projects`` the LLM is asked first about an idle special project facility, and
the game's AI gets it when the LLM passes or the limit ends."""

import pytest

import test_1292_projects_screen as screen
import test_1293_project_hold as hold
from hoi4_harness import control_profile, projectcmd
from hoi4_harness.facility_choice import LEAVE

LAND, BUSY = screen.LAND, screen.BUSY
RUNS, HELD, FREE = screen._running(), hold.HELD, {"scientists": 0, "project_start": 0}
NO_LEAD = screen._program(2, 3499, "land_facility", "sp_land_tank")


@pytest.fixture
def rig(tmp_path):
    """``(route, game)``: a country whose land facility was last seen at work on 1939-01-01."""
    def make(first_choice=True, text=None, pool=RUNS):
        game = hold.Game(tmp_path, "")
        route = projectcmd.ProjectRoute("GER", lambda: game, game.autosave, lambda: {"GER": 7},
                                        lambda: screen.DEFS, dlcs=frozenset(), unproven=True,
                                        clock=game.clock, sleep=lambda s: None, save_wait_s=5.0,
                                        first_choice=first_choice)
        assert game.show(route, screen._save(BUSY if text is None else text, pool), "1939.1.1") == []
        return route, game
    return make


def _leave(route, facility=3499):
    return route(hold._order(LEAVE, facility=facility))


def test_1416_off_by_default_and_then_nothing_changes(rig):
    route, game = rig(first_choice=False)
    assert control_profile.parse(None).aifilter == frozenset()
    assert control_profile.parse("commander,aifilter=projects").aifilter == {"projects"}
    assert game.show(route, screen._save(LAND), "1939.1.3") == [] and game.holds == {}
    assert not route.offers(LEAVE) and "not held off" in _leave(route).text


def test_1416_an_idle_facility_wakes_the_llm_once_with_what_it_can_start(rig):
    route, game = rig()
    assert game.holds == HELD and route.offers(LEAVE)
    (told,) = game.show(route, screen._save(LAND), "1939.1.3")
    assert "province 3499 is idle" in told and "sp_land_tank" in told and "1 (skill 2)" in told
    assert "sp_naval_sub" not in told and "until 1939.1.8" in told      # 7 days from 01-01, not from 01-03
    assert game.show(route, screen._save(LAND), "1939.1.4") == [] and game.holds == HELD


def test_1416_the_ai_gets_it_when_the_limit_ends_and_the_hold_comes_back(rig):
    route, game = rig()
    game.show(route, screen._save(LAND), "1939.1.3")
    assert route.keep_hold("1939.1.7") == [] and game.holds == HELD
    (over,) = route.keep_hold("1939.1.8")
    assert "the game's AI gets it now" in over and game.holds == FREE
    assert route.keep_hold("1939.1.9") == [] and game.holds == FREE
    game.show(route, screen._save(BUSY, RUNS), "1939.1.10")             # the AI filled it
    assert game.holds == HELD


def test_1416_seen_late_the_llm_still_has_three_days(rig):
    route, game = rig()
    (told,) = game.show(route, screen._save(LAND), "1939.1.7")
    assert "until 1939.1.10" in told


def test_1416_leave_facility_hands_it_over_at_once(rig):
    route, game = rig()
    game.show(route, screen._save(LAND), "1939.1.3")
    assert not _leave(route, 1).ok
    got = _leave(route)
    assert got.ok and "any other facility of yours" in got.text
    assert route.keep_hold("1939.1.3") == [] and game.holds == FREE
    assert not _leave(route).ok
    assert game.show(route, screen._save(LAND), "1939.1.6") == []       # passed: not asked again
    assert game.holds == HELD                                           # and a release is short


def test_1416_the_llms_start_ends_the_wait_and_keeps_the_hold(rig):
    route, game = rig()
    game.show(route, screen._save(LAND), "1939.1.3")
    assert route(hold._order(projectcmd.ORDER, project="sp_land_tank", scientist=1)).ok
    said = game.show(route, screen._save(BUSY, RUNS), "1939.1.4")
    assert len(said) == 1 and "sp_land_tank runs there" in said[0] and "runs your facilities" not in said[0]
    assert route.keep_hold("1939.1.8") == [] and game.holds == HELD


def test_1416_a_lost_lead_wakes_the_llm_and_goes_back_to_the_ai(rig):
    route, game = rig()
    (told,) = game.show(route, screen._save(NO_LEAD, RUNS), "1939.1.2")
    assert "has no lead any more" in told and "assign_scientist facility 3499" in told
    (over,) = route.keep_hold("1939.1.8")
    assert "the game's AI gets it now" in over and game.holds == FREE


def test_1416_with_no_save_to_tell_it_the_ai_gets_the_facilities(rig, monkeypatch):
    route, game = rig()
    asked = []

    def no_save(_channel):
        asked.append(1)
        raise projectcmd.NotNow("the game did not write the save", later=True)
    monkeypatch.setattr(route, "_save", no_save)
    assert route.keep_hold("1939.1.5") == [] and not asked
    assert route.keep_hold("1939.1.6") == [] and len(asked) == 1 and game.holds == HELD
    assert route.keep_hold("1939.1.7") == [] and len(asked) == 1        # not at every tick
    assert route.keep_hold("1939.1.8") == [] and game.holds == FREE     # 7 days and nobody knows


def test_1416_a_save_is_asked_for_when_the_last_is_five_days_old(rig):
    route, game = rig()
    game.text = screen._save(LAND).replace('date="1939.1.1.1"', 'date="1939.1.6.1"')
    (told,) = route.keep_hold("1939.1.6")
    assert "province 3499 is idle" in told and "until 1939.1.9" in told


def test_1416_nothing_to_start_is_not_asked(rig):
    route, game = rig()
    done = "".join(screen._project(n, i, done=True) for i, n in enumerate(screen.DEFS, 20))
    assert game.show(route, screen._save(LAND, done), "1939.1.3") == [] and not route.choice.idle


def test_1416_a_release_waits_for_the_llms_own_change(rig):
    other = screen._program(6, 42, "land_facility", "sp_land_gun", lead=3)
    route, game = rig(text=BUSY + other)
    game.show(route, screen._save(LAND + other), "1939.1.3")
    assert route(hold._order("remove_scientist", facility=42)).ok and _leave(route).ok
    assert route.keep_hold("1939.1.3") == [] and game.holds == HELD     # the AI would fill 42 too


def test_1416_an_earlier_save_starts_the_account_again(rig):
    route, game = rig()
    game.show(route, screen._save(LAND), "1939.1.20")
    route.reset()
    assert route.choice.idle == {} and route.choice.seen is None
