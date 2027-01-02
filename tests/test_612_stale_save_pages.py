"""#612: the world tree's save pages stayed on an old save while newer autosaves were written.

Rehearsal 10 S1 (12-26): ``you/research.md`` said ``as of 1939-10-01`` with the game in 1940-04.
The tree's observer was a copy of the own-country reader, renewed only when a whole save-watch
pass ended, so a save the reader had already parsed did not reach the log builds, and nothing
else read one while the watch was behind. Synthetic save and log (test_world_file's)."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, fog, world_public
from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness.responder import Responder
from hoi4_harness.types import GameState
from hoi4_harness.world_public import WorldWatch
from test_world_file import game as world_game
from test_world_file import log_lines, new_save, read
from test_world_full import full_save


def state(day):
    return GameState(country="SWE", date=day)


game = world_game  # the fixture, under its own name


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    """The intel ledger and the country names a save read publishes are process-wide: a test's
    own, so none reaches the tests after it."""
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})


@pytest.fixture
def reads(monkeypatch):
    """The dates of the saves the own-country reader parsed."""
    seen: list[str] = []
    real = W.read_world

    def counted(path, *args, **kwargs):
        world = real(path, *args, **kwargs)
        seen.append(world.date)
        return world

    monkeypatch.setattr(W, "read_world", counted)
    return seen


def wired(game):
    """A sight whose own reader has read the March save, and the tree built from its copy."""
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    observer.refresh(state("1936-03-05"))
    own = SimpleNamespace(observer=observer, day="1936-03-05")
    own._state = lambda: state(own.day)
    sight = baked.GameSight(SimpleNamespace(), None, own)
    sight._held = baked.held_observer(observer)
    sight.tree = WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                              game_dir=game["root"], layer=game["layer"], observer=sight._held)
    sight.tree.refresh()
    return sight, observer, own


def advance(game, day):
    """The log moves on to ``day``; returns its new lines."""
    lines = log_lines(day)
    with game["log"].open("a", encoding="utf-8") as handle:
        handle.write(lines)
    return lines.splitlines()


def join(sight):
    if getattr(sight, "_catching", None) is not None:
        sight._catching.join(60)


def test_612_a_save_the_own_reader_read_reaches_the_next_log_build_without_a_parse(game, reads):
    sight, observer, own = wired(game)
    assert "as of 1936-03-01" in read(game, "you/politics.md")
    new_save(game, full_save())                                   # the April autosave
    lines = advance(game, "1936.04.03")
    own.day = "1936-04-03"
    observer.refresh(own._state())                                # a look, a front order
    sight.on_log_lines(lines)
    join(sight)
    assert "source: save | as of 1936-04-01" in read(game, "you/politics.md")
    assert reads == ["1936-03-01", "1936-04-01"]


def test_612_a_build_does_not_wait_for_a_read_in_progress(game):
    sight, observer, own = wired(game)
    held, old = sight._held, sight._held.world
    holding, release = threading.Event(), threading.Event()

    def reading():
        # A read holds the lock for its parse; the new picture goes in at its end, under the
        # looks' guard (world.WorldObserver._refresh). #1517: the build copies the picture held
        # meanwhile instead of skipping the copy, so a read under way costs it nothing.
        with observer._refresh_lock:
            holding.set()
            release.wait(30)

    worker = threading.Thread(target=reading)
    worker.start()
    try:
        assert holding.wait(5)
        got: list = []
        build = threading.Thread(target=lambda: got.append(held.refresh(own._state())), daemon=True)
        build.start()
        build.join(5)
        assert got == [old]
    finally:
        release.set()
        worker.join(5)


def test_612_a_picture_more_than_45_days_behind_is_read_without_a_watch_pass(game, reads):
    sight, observer, own = wired(game)
    new_save(game, full_save(), day="1936.6.1.12")
    lines = advance(game, "1936.06.03")
    own.day = "1936-06-03"
    sight.on_log_lines(lines)                                     # starts the read
    join(sight)
    assert reads == ["1936-03-01", "1936-06-01"]
    sight.on_log_lines(advance(game, "1936.06.04"))               # builds from it
    join(sight)
    assert "source: save | as of 1936-06-01" in read(game, "you/politics.md")
    assert reads == ["1936-03-01", "1936-06-01"]


def test_612_no_read_while_the_picture_is_fresh_or_no_save_fits(game, reads):
    sight, observer, own = wired(game)
    new_save(game, full_save())                                   # April: 33 days behind
    own.day = "1936-04-03"
    sight.on_log_lines(advance(game, "1936.04.03"))
    join(sight)
    assert reads == ["1936-03-01"]
    own.day = "1936-09-01"                                        # April no longer fits
    sight.on_log_lines(advance(game, "1936.09.01"))
    join(sight)
    assert reads == ["1936-03-01"]
    assert observer.world is not None                             # and the old picture stands


def test_612_the_watch_records_each_finished_pass(game):
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0)
    day, seconds = watch.last_pass
    assert day.startswith("1936.3.1") and seconds >= 0


def test_612_the_responder_logs_the_watch_pass_and_its_errors_once():
    said: list[str] = []
    watch = SimpleNamespace(last_pass=("1936.4.1.12", 118.4), error="KeyError: 'x'",
                            listener_error="OSError: full")
    me = SimpleNamespace(tag="SWE", _log=said.append, _now_date=lambda: "1936-04-03",
                         sight=SimpleNamespace(tree=None, tree_error=None, watch=watch))
    Responder._tree_health(me)
    Responder._tree_health(me)
    assert said == [
        "responder SWE: world tree: save of 1936.4.1.12 read and built by the watch in 118.4 s",
        "responder SWE: world tree: save watch: KeyError: 'x'; save listener: OSError: full"]
