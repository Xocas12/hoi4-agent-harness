"""#1517: the world tree stayed on one save for weeks while newer saves were read.

W1 (livechecks/EDITW1, 2027-01-01): SPR's builds 1 to 7 all said "save of 1945-07-07" while
catch-up reads took 07-21 and 07-27, and the watch published the start save of 07-04 after the
builds held 07-07. U1459R: GER's builds 2 and 3 kept 03-31 after a catch-up read 04-04.

The tree's observer is a copy of the own reader's (baked.held_observer) that copied it only
while nobody was reading: every log pass starts a catch-up read of the newer save just before
its build, so with saves landing every few game days the build always found a read under way
and kept the picture it had. Synthetic saves and log (test_world_file's), the real sight, tree
and observer.
"""

from __future__ import annotations

import os
import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, fog, world_public
from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness.types import GameState
from test_612_stale_save_pages import advance, wired
from test_world_file import game as world_game
from test_world_file import with_ledger
from test_world_full import full_save

game = world_game  # the fixture, under its own name


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})


def land(game, day: str, name: str = "autosave.hoi4", age: float = 30.0) -> None:
    """The game wrote a save dated ``day`` (1936.M.D.H), finished ``age`` seconds ago; each
    later call is written later (a newer modification time)."""
    path = game["saves"] / name
    path.write_text(with_ledger(full_save(date=day)), encoding="utf-8")
    land.clock = max(getattr(land, "clock", 0.0) + 1.0, time.time() - age)
    os.utime(path, (land.clock, land.clock))


class SlowReads:
    """The own reader's parse of a save, held until the test lets it go: the catch-up read of
    the newest save is under way, as it was in W1, when the build after it reads the picture."""

    def __init__(self, monkeypatch):
        self.started, self.go = threading.Event(), threading.Event()
        self.dates: list[str] = []
        real = W.read_world

        def read(path, *args, **kwargs):
            world = real(path, *args, **kwargs)
            if threading.current_thread().name == "tree-catch-up":
                self.started.set()
                self.go.wait(30)
            self.dates.append(world.date)
            return world

        monkeypatch.setattr(W, "read_world", read)


def test_1517_a_catch_up_read_reaches_the_build_while_newer_saves_keep_landing(game, monkeypatch):
    # #1553: a log pass and a catch-up read take turns now, so the one is not under way inside
    # the other. It still can be when a wait for the turn ends without it (heavy.WAIT_S), and
    # that is the shape this test makes: the turns are off for it.
    monkeypatch.setenv("HOI4_HEAVY_TURNS", "0")
    sight, observer, own = wired(game)
    sight.watch = SimpleNamespace(reading=("elsewhere", 0.0, 0))    # the watch inside a pass
    slow = SlowReads(monkeypatch)
    real_catch_up = sight._catch_up

    def catch_up():
        real_catch_up()
        assert slow.started.wait(10), "no catch-up read started"   # a read holds the reader

    monkeypatch.setattr(sight, "_catch_up", catch_up)
    held_dates = []
    for month in (4, 5, 6, 7):
        land(game, f"1936.{month}.1.12")
        own.day = f"1936-{month:02d}-03"
        slow.started.clear()
        slow.go.clear()
        sight.on_log_lines(advance(game, f"1936.{month:02d}.03"))   # a log pass: catch-up, build
        held_dates.append(sight.tree.last.save_date)
        slow.go.set()
        sight._catching.join(30)
    # Each build has the save the catch-up read before it, never more than one save behind. The
    # lock test kept 1936-03-01 in all four (the W1 shape: seven builds on one save).
    assert held_dates == ["1936-03-01", "1936-04-01", "1936-05-01", "1936-06-01"]


def test_1517_an_older_save_never_replaces_the_picture_the_reader_holds(game):
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    land(game, "1936.5.1.12")
    assert observer.refresh(GameState(country="SWE", date="1936-05-03")).date == "1936-05-01"
    # The game then writes an older save last (W1: the start save, 07-04, read after 07-07).
    land(game, "1936.4.1.12", name="older.hoi4")
    assert observer.refresh(GameState(country="SWE", date="1936-05-04")).date == "1936-05-01"
    # A reload of that older save is the one case it goes back: the game's own date went back.
    assert observer.refresh(GameState(country="SWE", date="1936-04-02")).date == "1936-04-01"


def test_1517_a_watch_pass_never_publishes_a_save_older_than_the_builds_hold(game, monkeypatch):
    land(game, "1936.5.1.12")
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    day = {"date": "1936-05-03"}
    observer.refresh(GameState(country="SWE", date=day["date"]))
    watch = world_public.WorldWatch(game["saves"], game["root"], "GER", me="SWE",
                                    state=lambda: GameState(country="SWE", date=day["date"]),
                                    observer=lambda: observer)
    monkeypatch.setattr(world_public, "newest_save", lambda *a, **k: game["saves"] / "older.hoi4")
    land(game, "1936.4.1.12", name="older.hoi4")            # the pass's save, older than May
    watch.check(settle_seconds=0)
    assert getattr(watch.world, "date", None) != "1936.4.1.12"
    assert watch.world is None or str(watch.world.date).startswith("1936.5")
    assert "older than" in (watch.error or "")


def test_1517_a_build_on_a_picture_more_than_ten_days_old_says_so_once(game):
    sight, observer, own = wired(game)
    tree = sight.tree
    tree.today = "1936-03-20"
    page = tree.file("you/politics.md")
    assert "19 game days" in page["stale"] and page["text"].startswith("AS OF 1936-03-01")
    tree.today = "1936-03-09"
    assert not tree.file("you/politics.md").get("stale")                  # within ten days
    assert WF.PICTURE_OLD_DAYS == 10
    assert baked.picture_age_line(tree.last, "1936-03-20") == (
        "the picture is 19 game days old: the save sections are from the save of 1936-03-01, "
        "the game is at 1936-03-20")
    assert baked.picture_age_line(tree.last, "1936-03-09") == ""


def test_1517_the_responder_logs_an_old_picture_once_per_save():
    from hoi4_harness.responder import Responder

    def report(gen, save):
        return WF.Report(generation=gen, date="1936-04-03", save_date=save, seconds={"log": 0.0})

    said: list[str] = []
    tree = SimpleNamespace(last=report(1, "1936-03-01"), error=None)
    me = SimpleNamespace(tag="SPR", _log=said.append, _now_date=lambda: "1936-04-03",
                         sight=SimpleNamespace(tree=tree, tree_error=None, watch=None))
    Responder._tree_health(me)
    tree.last = report(2, "1936-03-01")                      # the next build, the same save
    Responder._tree_health(me)
    old = [line for line in said if "game days old" in line]
    assert old == ["responder SPR: world tree: the picture is 33 game days old: the save "
                   "sections are from the save of 1936-03-01, the game is at 1936-04-03"]
    tree.last = report(3, "1936-03-25")                      # a newer save, nine days old
    Responder._tree_health(me)
    assert len([line for line in said if "game days old" in line]) == 1
