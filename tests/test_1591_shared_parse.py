"""#1591: one public parse of a save for a session's responders, the own half at the same time,
and the detectors' readings of the save's text made by the save worker."""

from __future__ import annotations

import os
import pickle
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, oslock, readings, save_turn, save_worker, shared_parse, world_public
from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.types import GameState
from test_930_save_worker import big_save, diff, fresh, own_globals, read_here, worker  # noqa: F401
from test_930_save_worker import game as _game  # noqa: F401

KEY = ("autosave.hoi4", 1, 2, b"head", b"tail")


@pytest.fixture
def session(_game, worker, tmp_path, monkeypatch):  # noqa: F811
    """A responder whose own reader has read once, in a session that shares its public parse."""
    folder = tmp_path / "session"
    folder.mkdir()
    monkeypatch.setattr(save_worker, "SHARED", dict.fromkeys(save_worker.SHARED, 0))
    worker.share(folder)
    readings.forget()
    yield {**_game, "folder": folder}
    worker.share(None)
    readings.forget()


def asked_before(game) -> None:
    """What the first save leaves: the worker knows what its responder's own read wants."""
    assert save_worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",)) is not None
    save_worker._OWN_OF = None                              # of the save before, not of this one


def mark_of(path) -> tuple:
    stat = path.stat()
    return (str(path), stat.st_mtime, stat.st_size)


def own_watch(session) -> tuple:
    """A watch and its observer, as GameSight puts them together, after their first save."""
    observer = W.WorldObserver("SWE", session["saves"], layer=session["layer"], others=("GER",))
    state = GameState(country="SWE", unknown_fields=["date"])
    observer.state_now = lambda: state
    watch = world_public.WorldWatch(session["saves"], session["root"], "GER", me="SWE",
                                    own=lambda _path: "\n".join(observer.brief_lines(state)),
                                    observer=lambda: observer)
    assert watch.check(settle_seconds=0)
    return watch, observer, state


def no_parse_here(monkeypatch) -> None:
    def no(*_args, **_kwargs):
        raise AssertionError("a save was parsed in the responder")

    monkeypatch.setattr(W, "read_world", no)
    monkeypatch.setattr(world_public, "parse", no)


def test_1591_the_shared_parse_and_the_own_half_are_what_the_reads_here_give(session, monkeypatch):
    public_here, data_here, own_here = read_here(session)
    asked_before(session)
    fresh()
    no_parse_here(monkeypatch)
    for answer in ("made", "taken"):                        # the first responder, then another
        public = save_worker.public(session["save"])
        assert public.__dict__.pop("_shared") == mark_of(session["save"])
        assert public.__dict__.pop("_bytes") == data_here
        assert diff(public, public_here, "public") == []
        own = save_worker.own(session["save"], "SWE", layer=session["layer"], also=("GER",))
        assert diff(own, own_here, "own") == []
        assert save_worker.SHARED[answer] == 1, save_worker.stats()
        fresh()
    assert save_worker.SHARED["ahead"] == 2 and save_worker.SHARED["alone"] == 0
    assert save_worker.stats()["fallback"] == 0
    assert save_worker._HELPER.counts["public"] == 0 and save_worker._HELPER.starts == 1


def test_1591_a_pass_builds_the_save_it_began_with_and_the_next_one_the_newer(session, monkeypatch):
    """The next save lands while both halves are on their way: sections, own half, ledger and the
    tree's public half are all of the first, and nothing is parsed twice."""
    saves = session["saves"]
    observer = W.WorldObserver("SWE", saves, layer=session["layer"], others=("GER",))
    state = GameState(country="SWE", unknown_fields=["date"])
    tree = WF.WorldFile(session["folder"] / "tree", "SWE", "GER", save_dir=saves, observer=observer)
    watch = world_public.WorldWatch(saves, session["root"], "GER", me="SWE",
                                    own=lambda _path: "\n".join(observer.brief_lines(state)),
                                    observer=lambda: observer)
    tree._public_src = watch
    built = []

    def listener(_path):
        src = tree.read()
        built.append((src.public.date, src.pic.date, observer.ledger["GER"].civilian, tree._save_key[1]))

    watch.listeners.append(listener)
    assert watch.check(settle_seconds=0)                    # nothing shared yet: as ever
    no_parse_here(monkeypatch)
    session["save"].write_bytes(big_save("1936.4.1.12").replace(b"civilian=50", b"civilian=40"))
    real, landed = shared_parse.take, []

    def take(*args, **kwargs):
        got = real(*args, **kwargs)
        if not landed:
            landed.append(True)
            save_worker._AHEAD.thread.join()
            session["save"].write_bytes(big_save("1936.5.1.12").replace(b"civilian=50", b"civilian=30"))
            sg.opened_text(session["save"])                 # an order's read takes it
        return got

    monkeypatch.setattr(shared_parse, "take", take)
    assert watch.check(settle_seconds=0) and watch.check(settle_seconds=0)
    assert watch.listener_error is None
    assert [(a[:9], b[:9], c) for a, b, c, _ in built] == [
        ("1936.3.1.", "1936-03-0", 0.5), ("1936.4.1.", "1936-04-0", 0.4), ("1936.5.1.", "1936-05-0", 0.3)]
    assert len({at for *_, at in built}) == 3
    assert save_worker.SHARED["ahead"] == 2, save_worker.stats()
    assert getattr(W.PASS, "mark", None) is None


def test_1591_a_war_that_began_since_the_save_before_costs_no_second_parse(session, monkeypatch):
    """The own half is asked for with the countries at war when the pass begins, and a war that
    begins while it is read is the next save's."""
    saves, wars = session["saves"], []
    observer = W.WorldObserver("SWE", saves, layer=session["layer"], others=("GER",))

    def state():
        return GameState(country="SWE", unknown_fields=["date"],
                         wars=[SimpleNamespace(against=tag) for tag in wars])

    observer.state_now = state
    watch = world_public.WorldWatch(saves, session["root"], "GER", me="SWE",
                                    own=lambda _path: "\n".join(observer.brief_lines(state())),
                                    observer=lambda: observer)
    assert watch.check(settle_seconds=0)
    no_parse_here(monkeypatch)
    asked = []
    real = save_worker._Ahead

    def ahead(child, held, mark, wanted, path, now=False):
        asked.append(wanted[2])
        got = real(child, held, mark, wanted, path, now)
        wars.append("DEN")                                  # declared while the save is read
        return got

    monkeypatch.setattr(save_worker, "_Ahead", ahead)
    wars.append("NOR")                                      # declared since the save before
    before, shared = save_worker.stats()["own"], save_worker.SHARED["ahead"]
    session["save"].write_bytes(big_save("1936.4.1.12"))
    assert watch.check(settle_seconds=0)
    assert asked[-1] == ("NOR", "GER") and observer.world.date.startswith("1936-04")
    assert save_worker.SHARED["ahead"] == shared + 1, save_worker.stats()
    assert save_worker.stats()["own"] == before + 1         # the save's own half, parsed once


def test_1591_a_save_the_catch_up_read_first_is_not_asked_for_again(session, monkeypatch):
    """GameSight's catch-up read is often at a save before the watch's pass: the worker parses
    the own half for it once, and makes the detectors' readings all the same."""
    watch, observer, state = own_watch(session)
    no_parse_here(monkeypatch)
    sent, asked = [], []
    monkeypatch.setattr(save_worker, "_send_for_readings", lambda *args: sent.append(args))
    monkeypatch.setattr(save_worker, "_Ahead", lambda *args: asked.append(args))
    session["save"].write_bytes(big_save("1936.4.1.12"))
    before = save_worker.stats()["own"]
    assert observer.refresh(state).date == "1936-04-01"
    assert watch.check(settle_seconds=0)
    assert not asked and save_worker.stats()["own"] == before + 1
    assert [args[2] for args in sent] == [mark_of(session["save"])] == [watch._seen]


def test_1591_a_save_written_while_the_pass_waits_is_built_once_under_its_own_mark(session, monkeypatch):
    watch, observer, _state = own_watch(session)
    no_parse_here(monkeypatch)
    real, calls = watch._older, []

    def older(path, mark, world=None):
        if not calls:                                       # the turn has come; the game wrote on
            session["save"].write_bytes(big_save("1936.5.1.12") + b" ")
        calls.append(mark)
        return real(path, mark, world) if world is not None else real(path, mark)

    monkeypatch.setattr(watch, "_older", older)
    session["save"].write_bytes(big_save("1936.4.1.12"))
    ahead = save_worker.SHARED["ahead"]
    assert watch.check(settle_seconds=0)
    assert calls[0] != mark_of(session["save"]) == watch._seen
    assert observer.world.date == "1936-05-01" and save_worker.SHARED["ahead"] == ahead + 1
    assert not watch.check(settle_seconds=0)                # nothing left to build


def test_1591_a_save_gone_before_the_child_opened_it_is_read_the_old_way(session, monkeypatch):
    observer = W.WorldObserver("SWE", session["saves"], layer=session["layer"], others=("GER",))
    state = GameState(country="SWE", unknown_fields=["date"])
    asked_before(session)
    fresh()
    real = sg._file_bytes

    def raced(path):
        got = real(path)
        session["save"].write_bytes(big_save("1936.5.1.12"))
        return got

    monkeypatch.setattr(sg, "_file_bytes", raced)
    world = save_worker._public_shared(save_worker._child_for(session["save"]), session["save"])
    monkeypatch.setattr(sg, "_file_bytes", real)
    assert world is None and save_worker.SHARED["alone"] == 1
    assert observer.refresh(state).date == "1936-05-01"


@pytest.mark.parametrize("held", [True, False])
def test_1591_a_responder_that_hangs_is_not_waited_for_and_one_that_died_is_replaced(tmp_path, held):
    now = [0.0]
    fd = oslock.open_file(tmp_path / shared_parse.LOCK)
    assert oslock.try_lock(fd)
    made = []

    def sleep(seconds):
        now[0] += seconds
        if not held and now[0] > 2 and not made:
            oslock.unlock(fd)                               # what the system does for the dead

    def make():
        made.append(now[0])
        return b"parse"

    got = shared_parse.take(tmp_path, KEY, make, ready=True, clock=lambda: now[0], sleep=sleep)
    if held:
        assert got is None and not made and 20 <= now[0] < 21
        oslock.unlock(fd)
    else:
        assert got == (b"parse", "made") and made[0] < 2.2
    os.close(fd)


def test_1591_a_parse_is_taken_only_whole_and_only_of_this_version(tmp_path):
    assert shared_parse.take(tmp_path, KEY, lambda: b"one", ready=True) == (b"one", "made")
    assert shared_parse.take(tmp_path, KEY, lambda: b"two", ready=False) == (b"one", "taken")
    other = (*KEY[:1], 9, *KEY[2:])
    assert shared_parse.take(tmp_path, other, lambda: b"two", ready=True) == (b"two", "made")
    path = tmp_path / shared_parse.name_of(KEY)
    path.write_bytes(path.read_bytes()[:-1])
    assert shared_parse.take(tmp_path, KEY, lambda: b"three", ready=True) == (b"three", "made")
    assert shared_parse.take(tmp_path, (*KEY[:1], 7, *KEY[2:]), lambda: None, ready=True) is None
    shared_parse.take(tmp_path, (*KEY[:1], 8, *KEY[2:]), lambda: b"four", ready=True)
    assert len(list(tmp_path.glob(shared_parse.PREFIX + "*"))) == shared_parse.KEPT


@pytest.mark.parametrize("text_first", [True, False])
def test_1591_the_readings_made_by_the_worker_are_the_detectors_own(session, monkeypatch, text_first):
    """Of the text the detectors read, which has the game's CRLFs, whichever comes first: that
    text here or the worker's answer."""
    asked_before(session)
    fresh()
    sent = []
    monkeypatch.setattr(save_worker, "_send_for_readings", lambda *args: sent.append(args))
    observer = W.WorldObserver("SWE", session["saves"], layer=session["layer"], others=("GER",))
    state = GameState(country="SWE", unknown_fields=["date"])
    watch = world_public.WorldWatch(session["saves"], session["root"], "GER", me="SWE",
                                    own=lambda _path: "\n".join(observer.brief_lines(state)),
                                    observer=lambda: observer)
    assert watch.check(settle_seconds=0)
    (child, key, mark, me), = sent
    if text_first:
        watch.save_text()
    else:
        readings.forget()
        watch._decoded = None
    got = child.ask("readings", {"key": key, "me": me, "last": True})
    assert got[0]["held"]
    readings.take(mark, pickle.loads(got[1][0]))
    text = watch.save_text()
    assert "\r\n" in text
    here = readings.of_text(text, "SWE")
    assert len(here) == 8

    def no():
        raise AssertionError("read again")

    for (name, values), answer in here.items():
        assert readings.kept(text, name, no, *values) == answer


def test_1591_nothing_is_shared_unless_the_session_says_so(_game, worker, tmp_path):  # noqa: F811
    assert save_worker._SHARE is None
    asked_before(_game)
    fresh()
    public = worker.public(_game["save"])
    assert "_shared" not in public.__dict__ and save_worker._HELPER is None


@pytest.mark.parametrize("nobody_plays", [True, False])
def test_1591_only_a_game_nobody_plays_on_a_pc_that_reads_at_once_shares(
        tmp_path, monkeypatch, nobody_plays):
    monkeypatch.delenv(save_turn.WAIT_ENV, raising=False)
    monkeypatch.setattr(save_turn, "at_once", lambda *_a: True)
    args = SimpleNamespace(pid_files=[str(tmp_path / "pids.json")])

    def started() -> object:
        save_worker.share(None)
        cli._save_turn(args, "SWE", SimpleNamespace(watch=SimpleNamespace()), lambda _line: None,
                       at_once=nobody_plays)
        found = save_worker._SHARE
        save_worker.share(None)
        sg.keep_one()                   # #1592: it is asked for there too, and stays in the process
        return found

    assert started() == (tmp_path if nobody_plays else None)
    monkeypatch.setenv("HOI4_SHARED_PARSE", "0")
    assert started() is None
    monkeypatch.delenv("HOI4_SHARED_PARSE")
    monkeypatch.setattr(save_turn, "at_once", lambda *_a: False)        # fewer cores, less memory
    assert started() is None
