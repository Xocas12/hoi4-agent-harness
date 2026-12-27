"""#949: a look of the own country does not wait for the read of a new save, nor start one.

Live sessions B1 and B2 (12-27): a fifth of GER's looks took 5 s or more and five took 20 s or
more. ``WorldObserver.refresh`` holds one lock for as long as a save's parse, and every look of
the own country went through it: a look that came while the watch read the month's autosave
waited for the parse, and one that came after the game wrote a save and before the watch read
it parsed the save in its own thread. With a watch polling, a look now answers from the picture
held (``WorldObserver.look``), and the watch reads the new save as before.

Synthetic save and map (test_world_file's)."""

from __future__ import annotations

import copy
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, fog, frontreport, world_public
from hoi4_harness import world as W
from hoi4_harness.types import GameState
from test_world_file import game as world_game
from test_world_file import new_save
from test_world_full import full_save

game = world_game  # the fixture, under its own name

MARCH, APRIL = "1936-03-01", "1936-04-01"


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    """The intel ledger and the country names a save read publishes are process-wide: a test's
    own, so none reaches the tests after it."""
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})


def state(day):
    return GameState(country="SWE", date=day)


class Reads:
    """read_world, counted, and held at will: ``hold()`` makes the next read wait inside the
    parse until ``release()``; ``entered`` is set when a read is in there."""

    def __init__(self, monkeypatch):
        self.real = W.read_world
        self.dates: list[str] = []
        self.calls = 0
        self.entered, self._go = threading.Event(), threading.Event()
        self._go.set()
        monkeypatch.setattr(W, "read_world", self)

    def hold(self):
        self.entered.clear()
        self._go.clear()

    def release(self):
        self._go.set()

    def __call__(self, path, *args, **kwargs):
        self.calls += 1
        self.entered.set()
        assert self._go.wait(60), "the test never let the read go on"
        world = self.real(path, *args, **kwargs)
        self.dates.append(world.date)
        return world


def watched(game, day="1936-03-05", watching=True):
    """An own view whose observer has read the March save, with a watch polling (or not)."""
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    assert observer.refresh(state(day)).date == MARCH
    own = baked.OwnView(None, "SWE", "GER")
    own.observer = observer
    own.day = day
    own._state = lambda: state(own.day)
    own.watching = (lambda: True) if watching else None
    return own, observer


def in_thread(fn, *args):
    """``fn(*args)`` in a thread; ``box`` gets its result or what it raised."""
    box: dict = {}

    def run():
        try:
            box["result"] = fn(*args)
        except BaseException as exc:  # noqa: BLE001 - shown by the test
            box["error"] = exc

    thread = threading.Thread(target=run)
    thread.start()
    return thread, box


def done(thread, box, seconds=30):
    thread.join(seconds)
    assert not thread.is_alive(), "still waiting"
    assert "error" not in box, box.get("error")
    return box["result"]


def look(own, view, ident=None):
    """One look of the own country: ``(its answer, the save it says it is from)``. The save is
    kept per thread, so both are taken in the thread that looks."""
    answer = own.query(view, ident)
    return answer, getattr(getattr(own, "took", None), "date", None)


# --- a look during a read -------------------------------------------------------------------------


def test_949_a_look_during_the_read_of_a_new_save_answers_from_the_picture_held(game, monkeypatch):
    own, observer = watched(game)
    reads = Reads(monkeypatch)
    new_save(game, full_save())                                   # the April autosave
    own.day = "1936-04-03"
    reads.hold()
    reader, read_box = in_thread(observer.refresh, own._state())  # the watch's own read
    assert reads.entered.wait(30)
    try:
        looking, box = in_thread(look, own, "politics")
        answer, saved = done(looking, box, 20)                    # it did not wait for the parse
        assert "error" not in answer and answer["parties"]
        assert saved == MARCH                                     # and says which save it is from
        assert reads.calls == 1 and reader.is_alive()             # the reader's, still in the parse
    finally:
        reads.release()
    assert done(reader, read_box).date == APRIL
    assert look(own, "politics")[1] == APRIL                      # the next look: the new save
    assert observer.answered_from() == APRIL
    assert reads.dates == [APRIL]                                 # read once, by the reader


def test_949_every_view_a_look_opens_comes_from_the_picture_held_during_a_read(game, monkeypatch):
    own, observer = watched(game)
    views = ("politics", "economy", "divisions", "fronts", "diplomacy", "research", "battles")
    before = {view: own.query(view, None) for view in views}
    reads = Reads(monkeypatch)
    new_save(game, full_save())
    reads.hold()
    reader, read_box = in_thread(observer.refresh, own._state())
    assert reads.entered.wait(30)
    try:
        for view in views:
            looking, box = in_thread(look, own, view)
            assert done(looking, box, 20) == (before[view], MARCH), view   # as before the save came
    finally:
        reads.release()
    done(reader, read_box)


# --- a look before the watch's read -----------------------------------------------------------------


def test_949_a_look_before_the_watch_read_the_new_save_starts_no_read(game, monkeypatch):
    own, observer = watched(game)
    reads = Reads(monkeypatch)
    new_save(game, full_save())                                   # written; the watch has not polled
    own.day = "1936-04-03"
    answer, saved = look(own, "politics")
    assert "error" not in answer and saved == MARCH
    assert reads.calls == 0                                       # the look parsed nothing
    assert observer.refresh(own._state()).date == APRIL           # the watch's pass reads it
    assert look(own, "politics")[1] == APRIL and reads.dates == [APRIL]


# --- without a watch --------------------------------------------------------------------------------


@pytest.mark.parametrize("watching", [None, lambda: False])
def test_949_an_observer_without_a_running_watch_reads_the_new_save_in_the_look(game, monkeypatch,
                                                                                 watching):
    own, observer = watched(game, watching=False)
    own.watching = watching
    reads = Reads(monkeypatch)
    new_save(game, full_save())
    own.day = "1936-04-03"
    answer, _ = look(own, "politics")
    assert "error" not in answer and observer.world.date == APRIL
    assert reads.dates == [APRIL]                                 # as before: nobody else would


def test_949_the_watch_says_when_it_polls_and_the_sight_hands_that_to_the_own_view(game, tmp_path):
    sight = baked.GameSight.build(tmp_path / "user", game["root"], SimpleNamespace(playset=None),
                                  "SWE", "GER", None)
    watch = sight.watch
    assert watch.polling is False and sight.own.watching() is False   # read_now alone: as before
    watch.poll = 0.05
    watch.start()
    try:
        deadline = time.time() + 20
        while not watch.polling and time.time() < deadline:
            time.sleep(0.01)
        assert watch.polling is True and sight.own.watching() is True
    finally:
        watch.stop()
    deadline = time.time() + 20
    while watch.polling and time.time() < deadline:
        time.sleep(0.01)
    assert watch.polling is False and sight.own.watching() is False


# --- what still goes the old way ---------------------------------------------------------------------


def test_949_a_picture_that_no_longer_fits_the_campaign_is_dropped_on_the_first_look(game):
    own, observer = watched(game)
    own.day = "1936-01-10"                        # the log moved back before the save read
    answer, saved = look(own, "politics")
    assert set(answer) == {"error"} and "no text save of this campaign" in answer["error"]
    assert observer.world is None and saved is None and fog.published("SWE") is None


def test_949_a_save_that_fits_is_read_by_the_look_that_dropped_the_picture(game, monkeypatch):
    """The game was loaded from an earlier save while the watch sleeps: the picture held is
    another moment's, so the look reads the save that fits, as it did before."""
    own, observer = watched(game)
    saves: Path = game["saves"]
    later = saves / "later.hoi4"
    later.write_bytes((saves / "autosave.hoi4").read_bytes().replace(b'date="1936.3.1.12"',
                                                                    b'date="1936.9.1.12"'))
    assert observer.refresh(state("1936-09-03")).date == "1936-09-01"
    reads = Reads(monkeypatch)
    later.unlink()
    own.day = "1936-03-05"                        # back in March: September does not fit
    answer, _ = look(own, "politics")
    assert "error" not in answer and observer.world.date == MARCH
    assert reads.dates == [MARCH]


def test_949_a_look_tries_again_a_save_the_last_read_could_not_open(game, monkeypatch):
    """#722 stands: a sharing lock on the fresh autosave is tried again by the next look."""
    own, observer = watched(game)
    real = W.read_world
    calls = []

    def read(path, *args, **kwargs):
        calls.append(path)
        if len(calls) == 1:
            raise PermissionError("[WinError 32] the file is being used")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(W, "read_world", read)
    new_save(game, full_save())
    own.day = "1936-04-03"
    assert observer.refresh(own._state()).date == MARCH and observer.error     # the watch's try
    assert "error" not in look(own, "politics")[0]
    assert len(calls) == 2 and observer.error is None and observer.world.date == APRIL


def test_949_before_the_first_picture_a_look_reads_as_before(game, monkeypatch):
    reads = Reads(monkeypatch)
    own = baked.OwnView(None, "SWE", "GER")
    own.observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    own._state = lambda: state("1936-03-05")
    own.watching = lambda: True
    answer, _ = look(own, "politics")
    assert "error" not in answer and own.observer.world.date == MARCH and reads.dates == [MARCH]


# --- the moment the new picture goes in --------------------------------------------------------------


def test_949_the_new_picture_goes_in_whole_and_no_look_runs_across_it(game, monkeypatch):
    own, observer = watched(game)
    in_look, let_look = threading.Event(), threading.Event()
    real_query = W.query

    def slow_query(pic, *args, **kwargs):          # a look, part way through its screen
        in_look.set()
        assert let_look.wait(60)
        return real_query(pic, *args, **kwargs)

    monkeypatch.setattr(W, "query", slow_query)
    parsed = threading.Event()
    real_read = W.read_world

    def read(path, *args, **kwargs):
        world = real_read(path, *args, **kwargs)
        parsed.set()
        return world

    monkeypatch.setattr(W, "read_world", read)
    looking, box = in_thread(look, own, "politics")
    assert in_look.wait(30)
    new_save(game, full_save())
    own.day = "1936-04-03"
    reader, read_box = in_thread(observer.refresh, own._state())
    assert parsed.wait(30)
    time.sleep(0.3)                                 # the parse is done; the look is not
    key = observer._key
    assert observer.world.date == MARCH and observer.history.last_date == MARCH
    assert fog.published("SWE")[1] == MARCH and reader.is_alive()
    let_look.set()
    answer, saved = done(looking, box)
    assert "error" not in answer and saved == MARCH
    assert done(reader, read_box).date == APRIL     # then all of it at once
    assert observer.history.last_date == APRIL and fog.published("SWE")[1] == APRIL
    assert observer._key != key


def test_949_a_look_that_comes_while_the_picture_goes_in_gets_the_new_one(game, monkeypatch):
    own, observer = watched(game)
    in_swap, let_swap = threading.Event(), threading.Event()
    real_record = observer._record_fronts

    def record(world):                              # part way through putting the picture in
        in_swap.set()
        assert let_swap.wait(60)
        return real_record(world)

    monkeypatch.setattr(observer, "_record_fronts", record)
    new_save(game, full_save())
    own.day = "1936-04-03"
    reader, read_box = in_thread(observer.refresh, own._state())
    assert in_swap.wait(30)
    looking, box = in_thread(look, own, "politics")
    looking.join(0.5)
    assert looking.is_alive()                       # it waits for the whole picture, not half
    let_swap.set()
    done(reader, read_box)
    answer, _ = done(looking, box)
    assert "error" not in answer and answer == look(own, "politics")[0]      # April's screen
    assert observer.world.date == APRIL


def test_949_the_picture_does_not_wait_for_a_look_past_its_patience(game, monkeypatch):
    monkeypatch.setattr(W, "SWAP_PATIENCE_S", 0.3, raising=False)
    own, observer = watched(game)
    in_look, let_look = threading.Event(), threading.Event()
    real_query = W.query

    def stuck_query(pic, *args, **kwargs):
        in_look.set()
        assert let_look.wait(60)
        return real_query(pic, *args, **kwargs)

    monkeypatch.setattr(W, "query", stuck_query)
    looking, box = in_thread(look, own, "politics")
    assert in_look.wait(30)
    try:
        new_save(game, full_save())
        own.day = "1936-04-03"
        reader, read_box = in_thread(observer.refresh, own._state())
        assert done(reader, read_box, 30).date == APRIL          # a look that hangs costs 0.3 s
    finally:
        let_look.set()
    done(looking, box)


def test_949_looks_run_side_by_side(game, monkeypatch):
    own, observer = watched(game)
    inside, both, go = [], threading.Event(), threading.Event()
    real_query = W.query

    def query(pic, *args, **kwargs):
        inside.append(threading.get_ident())
        if len(inside) == 2:
            both.set()
        assert go.wait(60)
        return real_query(pic, *args, **kwargs)

    monkeypatch.setattr(W, "query", query)
    first, box1 = in_thread(look, own, "politics")
    second, box2 = in_thread(look, own, "divisions")
    try:
        assert both.wait(30)                        # neither waits for the other
    finally:
        go.set()
    assert "error" not in done(first, box1)[0] and "error" not in done(second, box2)[0]


# --- the front history under a reader -------------------------------------------------------------


def test_949_the_front_history_a_reader_holds_is_not_changed_by_the_next_save(game):
    own, observer = watched(game)
    history = observer.history
    assert history.last_date == MARCH
    held = (history.snapshots, history.since, history.closed, history.open)
    as_it_was = copy.deepcopy(held)
    new_save(game, full_save())
    assert observer.refresh(state("1936-04-03")).date == APRIL
    assert history.last_date == APRIL and len(history.snapshots) == 2
    assert held == as_it_was                        # the lists and dicts a reader had in hand
    assert history.snapshots is not held[0] and history.since is not held[1]
    assert history.closed is not held[2]
    # and what the history keeps is what it kept before: the province lists on the newest only
    assert all("taken" not in f and "lost_set" not in f
               for f in history.snapshots[0]["fronts"].values())


def test_949_a_history_with_more_snapshots_than_it_keeps_drops_the_oldest(monkeypatch):
    history = frontreport.FrontHistory()
    monkeypatch.setattr(frontreport, "KEEP_SNAPSHOTS", 3)
    days = ["1936.1.1.12", "1936.2.1.12", "1936.3.1.12", "1936.4.1.12", "1936.5.1.12"]
    for day in days:
        world = SimpleNamespace(date=day, enemies=set(), controllers={}, countries={}, battles=[],
                                divisions=[], full=None)
        monkeypatch.setattr("hoi4_harness.battles.resolve", lambda *a, **k: [])
        assert history.record(world, "SWE", None) is True
    assert [s["date"] for s in history.snapshots] == days[-3:]


# --- the result names its save ---------------------------------------------------------------------


def sight_for(own, saved):
    watch = SimpleNamespace(text="x", error=None, save_key=("save", 1.0, 2), query=own.query,
                            save_date=lambda: saved, listeners=[])
    return baked.GameSight(watch, None, own)


def test_949_a_looks_result_names_the_save_of_the_picture_it_answered_from(game, monkeypatch):
    own, observer = watched(game)
    reads = Reads(monkeypatch)
    new_save(game, full_save())
    own.day = "1936-04-03"
    sight = sight_for(own, MARCH)
    reads.hold()
    reader, read_box = in_thread(observer.refresh, own._state())
    assert reads.entered.wait(30)
    try:
        assert sight.lookup("politics", None)["save_date"] == MARCH
    finally:
        reads.release()
    done(reader, read_box)
    # the own reader has the April save; the watch has not published it yet (its header and
    # the tree come first): the screen is April's and says so
    assert sight.lookup("politics", None)["save_date"] == APRIL


def test_949_a_view_that_is_not_the_own_countrys_keeps_the_watchs_save_date(game):
    own, observer = watched(game)
    own.query("politics", None)                     # an own look before, in this thread
    watch = SimpleNamespace(text="x", error=None, save_key=("save", 1.0, 2), listeners=[],
                            query=lambda view, ident: {"view": view, "facts": []},
                            save_date=lambda: APRIL)
    sight = baked.GameSight(watch, None, own)
    assert sight.lookup("public", None)["save_date"] == APRIL
