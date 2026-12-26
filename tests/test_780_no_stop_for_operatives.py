"""#780: under a paced hold an alert of a kind no stop can help (an operative captured) holds
nothing and is news like any other."""

from __future__ import annotations

import pytest

from hoi4_harness import alerts, reflexes, speed5
from hoi4_harness.clock import ClockHold
from test_481_clock_hold import FakeGame
from test_647_urgent_hold import paced
from test_760_reflex_answers import CONTACT, CORE, LANDING, WAR_ON_US, _responder

CAUGHT = alerts.Alert("spy_own_caught", alerts.URGENT, "GER", "ENG captured one of your operatives",
                      "1941-06-28", "spy|own_caught|ENG|1941.6.28")


def _rows(ger):
    return speed5.read_jsonl(ger.run_dir / "timeline.jsonl")


def test_780_an_operative_captured_does_not_stop_the_game_under_a_paced_hold(tmp_path, monkeypatch):
    from hoi4_harness.responder import _can_wait

    game = FakeGame()
    ger = _responder(tmp_path, monkeypatch, [], paced(game, tmp_path))
    ger.plan_gather_s = 30.0
    ger.fast_wake([CAUGHT])
    assert not game.paused and game.posts() == []
    wake = next(r for r in _rows(ger) if r["kind"] == "wake")
    assert wake["urgent"] is False and not [r for r in _rows(ger) if r["kind"] == "reflex"]
    job = ger._job
    assert job is not None and [a.severity for a in job.alerts] == [alerts.WAKE]
    assert _can_wait(job)                                    # news like any other: it gathers
    assert not isinstance(job.alerts[0], reflexes.Answered)
    ger.close()


@pytest.mark.parametrize("alert", [WAR_ON_US, LANDING, CORE, CONTACT])
def test_780_the_alerts_a_stop_can_help_still_hold(tmp_path, monkeypatch, alert):
    game = FakeGame()
    ger = _responder(tmp_path, monkeypatch, [], paced(game, tmp_path))
    ger.fast_wake([alert, CAUGHT])
    assert game.paused
    assert next(r for r in _rows(ger) if r["kind"] == "wake")["urgent"] is True
    ger.close()


def test_780_a_plain_hold_is_what_it_was(tmp_path, monkeypatch):
    game = FakeGame()
    ger = _responder(tmp_path, monkeypatch, [], paced(game, tmp_path, cls=ClockHold))
    ger.fast_wake([CAUGHT])
    assert game.paused and ger._job.alerts == [CAUGHT]
    ger.close()


def test_780_calm_lowers_only_urgent_alerts_of_those_kinds():
    low = alerts.Alert("spy_spotted", alerts.WAKE, "GER", "spotted", "1941-06-28", "k")
    out = reflexes.calm([CAUGHT, WAR_ON_US, low])
    assert [a.severity for a in out] == [alerts.WAKE, alerts.URGENT, alerts.WAKE]
    assert out[1] is WAR_ON_US and out[2] is low and out[0].text == CAUGHT.text
