"""#722 item 1: a save the observer could not open is read again on the next poll.

``WorldObserver._refresh`` recorded the save's (path, mtime) even when ``read_world`` raised
OSError, so a sharing lock on a fresh autosave left the picture on the old save until the game
wrote the next one. Synthetic save (test_world_file's)."""

from __future__ import annotations

import pytest

from hoi4_harness import fog, world_public
from hoi4_harness import world as W
from hoi4_harness.types import GameState
from test_world_file import game as world_game

game = world_game  # the fixture, under its own name


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})


def flaky(monkeypatch, exc):
    """read_world raises ``exc`` once, then reads; returns the call count."""
    real = W.read_world
    calls = []

    def read(path, *args, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            raise exc
        return real(path, *args, **kwargs)

    monkeypatch.setattr(W, "read_world", read)
    return calls


def test_722_locked_save_is_retried_on_the_next_poll(game, monkeypatch):
    calls = flaky(monkeypatch, PermissionError("[WinError 32] the file is being used"))
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    state = GameState(country="SWE", date="1936-03-05")
    assert observer.refresh(state) is None and observer.error
    world = observer.refresh(state)
    assert len(calls) == 2
    assert world is not None and observer.error is None


def test_722_unreadable_save_is_not_reparsed_every_poll(game, monkeypatch):
    calls = flaky(monkeypatch, ValueError("not a save"))
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    state = GameState(country="SWE", date="1936-03-05")
    observer.refresh(state)
    observer.refresh(state)
    assert len(calls) == 1 and observer.error == "not a save"


def test_722_unexpected_error_raises_once_not_every_poll(game, monkeypatch):
    calls = flaky(monkeypatch, KeyError("boom"))
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    state = GameState(country="SWE", date="1936-03-05")
    with pytest.raises(KeyError):
        observer.refresh(state)
    observer.refresh(state)
    assert len(calls) == 1
