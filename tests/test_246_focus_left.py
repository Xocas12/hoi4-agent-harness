"""#246 item 25: days left on the running focus, from the save's focus.progress (days) and the
tree's cost x 7, aged by the save; filled into the state only where the reader left it empty."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import pathchoice as PC
from hoi4_harness.env import HOI4Env
from hoi4_harness.types import GameState

DECISIONS = {"focus_current": "SPR_secure_the_guardia_de_asalto", "focus_progress": 40.0}


def _tree(monkeypatch, cost="10"):
    monkeypatch.setattr(PC, "_tree", lambda index, tag: (
        {"SPR_secure_the_guardia_de_asalto": {"id": "SPR_secure_the_guardia_de_asalto", "cost": cost}}, {}))


def test_days_left_from_cost_progress_and_save_age(monkeypatch):
    _tree(monkeypatch)
    left = PC.focus_days_left(object(), "SPR", DECISIONS, "SPR_secure_the_guardia_de_asalto",
                              "1936-03-16", "1936-03-26")
    assert left == 70 - 40 - 10


def test_no_estimate_for_another_focus_or_no_progress(monkeypatch):
    _tree(monkeypatch)
    assert PC.focus_days_left(object(), "SPR", DECISIONS, "SPR_other", "1936-03-16", "1936-03-16") is None
    assert PC.focus_days_left(object(), "SPR", {"focus_current": "SPR_secure_the_guardia_de_asalto"},
                              "SPR_secure_the_guardia_de_asalto", None, None) is None
    # Never negative: a save older than the focus's remaining time reads 0, not -5.
    assert PC.focus_days_left(object(), "SPR", DECISIONS, "SPR_secure_the_guardia_de_asalto",
                              "1936-03-16", "1936-06-01") == 0


def _env(save_date="1936-03-16"):
    country = SimpleNamespace(decisions=DECISIONS)
    world = SimpleNamespace(full=SimpleNamespace(countries={"SPR": country}), date=save_date)
    return SimpleNamespace(index=object(), world=SimpleNamespace(world=world))


def test_env_fills_and_refreshes_its_own_estimate(monkeypatch):
    _tree(monkeypatch)
    env = _env()
    state = GameState(country="SPR", date="1936-03-20",
                      national_focus="SPR_secure_the_guardia_de_asalto")
    HOI4Env._focus_left(env, state)
    assert state.focus_days_remaining == 26
    state.date = "1936-03-25"                   # the same state object, read again later
    HOI4Env._focus_left(env, state)
    assert state.focus_days_remaining == 21


def test_env_keeps_a_readers_own_number(monkeypatch):
    _tree(monkeypatch)
    env = _env()
    state = GameState(country="SPR", date="1936-03-20",
                      national_focus="SPR_secure_the_guardia_de_asalto", focus_days_remaining=3)
    HOI4Env._focus_left(env, state)
    assert state.focus_days_remaining == 3
