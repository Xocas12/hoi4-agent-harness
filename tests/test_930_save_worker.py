"""#930: the save's two parses run in a child of the responder, not in its interpreter.

A responder parsed every new save where its chat thread, its looks and the live channel run:
the public world (world_public.read) and the own country (world.read_world), five to six
seconds of CPU on a 75 MB 1941 save, once a game month. ``save_worker`` gives both to a child
process and takes back what they return, with the save's bytes and the index of its braces.

What these tests hold it to:

* the child's answers are the read's own, field by field, and neither parse runs here;
* the text the own world points into is this process's text of the same bytes, the bytes are
  not read from the file a second time, and the index is not built a second time;
* a watch and an observer publish the same with the worker as without;
* every way the child can fail leaves the read where it was: not started, died, late, a save
  it cannot read (the caller's own read raises the error it always raised);
* the switch, the size limit, no window, and the child ending when its pipe closes.

The save is test_world_full's with a block of filler behind it, so that it is big enough to be
indexed (saveindex.MIN_SIZE); the map is the grid game's. Each test that starts a child ends it.
"""

from __future__ import annotations

import dataclasses
import io
import os
import pickle
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from hoi4_harness import fog, save_worker, world_public
from hoi4_harness import world as W
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex
from hoi4_harness.types import GameState
from hoi4_harness.world_public import WorldWatch
from orders_helpers import load_layer, write_grid_game
from test_world_file import with_ledger
from test_world_full import full_save

try:
    import numpy as np
except Exception:  # noqa: BLE001 - numpy is optional; the index tests skip without it
    np = None

FILLER_LINES = 40000


def big_save(date: str = "1936.3.1.12") -> bytes:
    """The synthetic save with 1.2 MB of filler in a block of its own at the end: every reader
    passes over it, and the save is long enough to have an index."""
    filler = "".join(f'\tk{n:06d}={{ a={n} b="x{n}" }}\n' for n in range(FILLER_LINES))
    text = with_ledger(full_save(date=date)) + "filler_block={\n" + filler + "}\n"
    return text.replace("\n", "\r\n").encode("utf-8")


@pytest.fixture
def game(tmp_path):
    root = tmp_path / "game"
    layer = load_layer(write_grid_game(root))
    saves = tmp_path / "save games"
    saves.mkdir()
    path = saves / "autosave.hoi4"
    path.write_bytes(big_save())
    return {"root": root, "layer": layer, "saves": saves, "save": path}


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    """What a read leaves behind is process-wide (the bytes, the text, the index, the ledger,
    the names): a test's own. And the worker ends with the test that used it."""
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    monkeypatch.setattr(sg, "_CUT", None, raising=False)
    monkeypatch.setattr(sg, "_TEXT_MEMO", None)
    monkeypatch.delenv(save_worker.ENV, raising=False)
    saveindex.forget()
    yield
    save_worker.enable(False)
    save_worker.close()
    saveindex.forget()


@pytest.fixture
def worker(monkeypatch):
    """The worker on, for a save of any size."""
    monkeypatch.setattr(save_worker, "MIN_BYTES", 0)
    save_worker.enable()
    return save_worker


def fresh() -> None:
    """Forget the save this process holds, as a process that never read it."""
    sg.forget()
    saveindex.forget()


def diff(a, b, where="", out=None, seen=None):
    """Where two parsed objects differ, field by field (``seconds``, how long the read took,
    is left out). Dicts and lists in order; a set by its members."""
    out = [] if out is None else out
    seen = set() if seen is None else seen
    if a is b or len(out) > 20:
        return out
    if type(a) is not type(b):
        out.append(f"{where}: {type(a).__name__} against {type(b).__name__}")
        return out
    if isinstance(a, (str, bytes, int, float, bool, type(None), Path)):
        if a != b and not (isinstance(a, float) and a != a and b != b):
            out.append(f"{where}: {str(a)[:60]!r} against {str(b)[:60]!r}")
        return out
    if (id(a), id(b)) in seen:
        return out
    seen.add((id(a), id(b)))
    if np is not None and isinstance(a, np.ndarray):
        if a.dtype != b.dtype or not np.array_equal(a, b):
            out.append(f"{where}: arrays differ")
    elif isinstance(a, dict):
        if list(a) != list(b):
            out.append(f"{where}: keys differ or are in another order")
        else:
            for key in a:
                diff(a[key], b[key], f"{where}[{key!r}]", out, seen)
    elif isinstance(a, (list, tuple)):
        if len(a) != len(b):
            out.append(f"{where}: {len(a)} entries against {len(b)}")
        else:
            for n, (x, y) in enumerate(zip(a, b, strict=True)):
                diff(x, y, f"{where}[{n}]", out, seen)
    elif isinstance(a, (set, frozenset)):
        if a != b:
            out.append(f"{where}: sets differ")
    elif dataclasses.is_dataclass(a) or hasattr(a, "__dict__"):
        # (#1648: what an own world was read from goes with it: no part of the answer)
        mine, theirs = ({name: value for name, value in vars(thing).items()
                         if name not in ("_save_bytes", "_save_mark")} for thing in (a, b))
        if list(mine) != list(theirs):
            out.append(f"{where}: attributes differ")
        else:
            for name in mine:
                if name != "seconds":
                    diff(mine[name], theirs[name], f"{where}.{name}", out, seen)
    elif a != b:
        out.append(f"{where}: values differ")
    return out


def read_here(game, me="SWE", also=("GER",)):
    """The two reads as this process makes them: (public world, its bytes, own world)."""
    world_public._KEEP_BYTES.on = True
    try:
        public = world_public.read(game["save"])
    finally:
        world_public._KEEP_BYTES.on = False
    data = public.__dict__.pop("_bytes")
    own = W.read_world(game["save"], me, layer=game["layer"], also=also, division_names=None)
    return public, data, own


def counted(monkeypatch, owner, name) -> list:
    """Count the calls of ``owner.name`` made in this process."""
    calls: list = []
    real = getattr(owner, name)

    def run(*args, **kwargs):
        calls.append(args[:1])
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, run)
    return calls


# --- the answers ---------------------------------------------------------------------------------


def test_930_the_child_gives_what_the_read_here_gives_and_neither_parse_runs_here(
        game, worker, monkeypatch):
    public_here, data_here, own_here = read_here(game)
    fresh()
    parses = counted(monkeypatch, world_public, "parse")
    reads = counted(monkeypatch, W, "read_world")

    public = worker.public(game["save"])
    own = worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",), division_names=None)

    assert public is not None and own is not None, worker.stats()
    assert public.__dict__.pop("_bytes") == data_here       # the bytes ride along, as here
    assert diff(public, public_here, "public") == []
    assert diff(own, own_here, "own") == []
    assert own.countries and own.full is not None and own.full.chars is not None
    assert parses == [] and reads == []
    stats = worker.stats()
    assert (stats["public"], stats["own"], stats["fallback"], stats["starts"]) == (1, 1, 0, 1)
    assert stats["pid"] and stats["pid"] != os.getpid()


def test_930_the_books_say_what_the_last_answer_of_each_kind_cost(game, worker):
    assert worker.stats()["last"] == {}
    assert worker.public(game["save"]) is not None
    assert worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",)) is not None
    last = worker.stats()["last"]
    assert set(last) == {"public", "own"}
    for row in last.values():
        assert set(row) == {"wait", "child", "child_cpu", "take"}
        assert all(isinstance(value, float) and value >= 0 for value in row.values()), row
        assert row["child"] <= row["wait"] + 0.05       # the child's clock runs inside the wait
    last["own"]["wait"] = -1.0                          # a copy: the books stay the worker's
    assert worker.stats()["last"]["own"]["wait"] >= 0


def test_930_the_own_world_points_into_this_process_text_and_the_file_is_not_read_again(
        game, worker):
    public = worker.public(game["save"])
    own = worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",), division_names=None)
    assert public is not None and own is not None, worker.stats()
    disk = sg.DISK_READS

    text = sg.read_text(game["save"])

    assert sg.DISK_READS == disk                     # the bytes the child read are held here
    assert own.full.chars.text is text               # one text object, as after a read here
    assert sg.held_bytes()[1] is public.__dict__["_bytes"]
    # and what the readers look up in that text is what they find after a read here
    assert own.full.chars.get(2020) and own.full.chars.get(2020) == read_here(game)[2].full.chars.get(2020)


@pytest.mark.skipif(np is None, reason="the save index needs numpy")
def test_930_the_index_of_the_braces_comes_with_the_answer_and_is_not_built_again(game, worker):
    assert len(game["save"].read_bytes()) > saveindex.MIN_SIZE
    built = saveindex.BUILDS

    public = worker.public(game["save"])
    assert public is not None, worker.stats()
    text = sg.read_text(game["save"])
    index = saveindex.of(text)

    assert index is not None and saveindex.BUILDS == built      # no pass over the save here
    kept_text = public.__dict__["_bytes"].decode("utf-8")       # the text the views decode
    saveindex.adopt(kept_text, public.__dict__["_bytes"], crlf=False, multibyte=True)
    twin = saveindex.of(kept_text)
    assert twin is not None and saveindex.BUILDS == built
    fresh()
    here = saveindex.of(sg.read_text(game["save"]))
    assert saveindex.BUILDS == built + 1
    for name in saveindex._PARTS:
        assert np.array_equal(getattr(index, name), getattr(here, name)), name
    assert (index.crlf, index.multibyte, index.count) == (here.crlf, here.multibyte, here.count)
    # the readers that go by the index answer the same from the one that was sent
    spans_here = sg.top_level_spans(sg.read_text(game["save"]))
    fresh()
    assert worker.public(game["save"]) is not None
    assert sg.top_level_spans(sg.read_text(game["save"])) == spans_here


@pytest.mark.skipif(np is None, reason="the save index needs numpy")
def test_930_an_index_built_elsewhere_is_taken_only_for_bytes_it_fits(game, monkeypatch):
    monkeypatch.setattr(saveindex, "MIN_SIZE", 1024)     # so that the fit decides, not the size
    data = game["save"].read_bytes()
    built = saveindex.build(data, crlf=True, multibyte=True)
    parts = pickle.loads(pickle.dumps(saveindex.export(built), protocol=pickle.HIGHEST_PROTOCOL))
    copy = bytes(bytearray(data))                    # the same bytes, another object
    count = saveindex.BUILDS

    taken = saveindex.install(copy, parts)

    assert taken is not None and taken.origin is copy and saveindex.BUILDS == count
    assert saveindex.of_bytes(copy) is taken
    assert saveindex.install(copy[: len(copy) // 2], parts) is None       # not these bytes
    broken = dict(parts, mate=parts["mate"][:-1])
    assert saveindex.install(bytes(bytearray(data)), broken) is None


def test_930_a_cut_short_error_can_be_sent_from_one_process_to_another():
    error = pickle.loads(pickle.dumps(sg.SaveCutShort("autosave.hoi4", "it stops inside 2 open blocks")))
    assert isinstance(error, sg.SaveCutShort) and isinstance(error, OSError)
    assert (error.name, error.why) == ("autosave.hoi4", "it stops inside 2 open blocks")
    assert str(error) == "autosave.hoi4 is cut short: it stops inside 2 open blocks"


def test_930_a_message_is_read_back_whole_or_not_at_all():
    stream = io.BytesIO()
    save_worker._send(stream, "ok", {"key": ("a", 1)}, [b"first", b"", b"third" * 1000])
    whole = stream.getvalue()
    assert save_worker._recv(io.BytesIO(whole)) == ("ok", {"key": ("a", 1)}, [b"first", b"", b"third" * 1000])
    for cut in (0, 3, 20, len(whole) - 1):
        assert save_worker._recv(io.BytesIO(whole[:cut])) is None


# --- a watch and an observer --------------------------------------------------------------------


def state():
    return GameState(country="SWE", date="1936-03-05")


def watched(game):
    """One pass of a watch and an observer over the save, as a responder's sight makes it:
    (the watch, the observer, the own world)."""
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"], others=("GER",))

    def own(_path):
        return "Your own country:\n" + "\n".join(observer.brief_lines(state()))

    watch = WorldWatch(game["saves"], game["root"], "GER", own=own, me="SWE", state=state,
                       observer=lambda: observer)
    assert watch.check(settle_seconds=0) is True, watch.error
    return watch, observer, observer.world


def test_930_a_watch_and_an_observer_publish_the_same_with_the_worker_as_without(
        game, worker, monkeypatch):
    worker.enable(False)
    watch_here, observer_here, own_here = watched(game)
    fresh()
    monkeypatch.setattr(fog, "_published", {})
    worker.enable()
    parses = counted(monkeypatch, world_public, "parse")
    reads = counted(monkeypatch, W, "read_world")

    watch, observer, own = watched(game)

    assert parses == [] and reads == [], worker.stats()
    assert worker.stats()["public"] == 1 and worker.stats()["own"] == 1
    assert watch.text == watch_here.text and watch.sections == watch_here.sections
    assert watch.save_key == watch_here.save_key
    assert diff(watch.world, watch_here.world, "public") == []
    assert diff(own, own_here, "own") == []
    assert diff(observer.ledger, observer_here.ledger, "ledger") == []
    assert watch.save_text() == watch_here.save_text()
    assert observer.query(state(), "economy", None) == observer_here.query(state(), "economy", None)


# --- every failure leaves the read where it was ---------------------------------------------------


def test_930_a_child_that_cannot_be_started_leaves_the_read_here(game, worker, monkeypatch):
    monkeypatch.setattr(save_worker, "_argv", lambda: [str(game["root"] / "no-such-python"), "-m", "x"])
    reads = counted(monkeypatch, W, "read_world")

    assert worker.public(game["save"]) is None
    watch, observer, own = watched(game)

    assert own is not None and len(reads) == 1 and watch.text
    stats = worker.stats()
    assert stats["public"] == stats["own"] == 0 and stats["fallback"] >= 2
    assert "not started" in stats["error"]
    for _ in range(save_worker.MAX_STARTS + 1):
        worker.public(game["save"])
    assert worker.stats()["starts"] == save_worker.MAX_STARTS       # and then it stops trying


def test_930_a_child_that_dies_in_the_middle_of_an_answer_leaves_the_read_here_and_is_replaced(
        game, worker, monkeypatch):
    assert worker.public(game["save"]) is not None
    first = worker.stats()["pid"]
    real_send = save_worker._send

    def killing(stream, kind, meta, blobs=()):
        if kind == "own":
            save_worker._CHILD.proc.kill()           # this test's own child
            save_worker._CHILD.proc.wait(timeout=30)
        return real_send(stream, kind, meta, blobs)

    monkeypatch.setattr(save_worker, "_send", killing)
    reads = counted(monkeypatch, W, "read_world")
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"], others=("GER",))

    world = observer.refresh(state())

    assert world is not None and len(reads) == 1 and observer.error is None
    assert worker.stats()["fallback"] == 1 and worker.stats()["pid"] is None
    monkeypatch.setattr(save_worker, "_send", real_send)
    fresh()
    again = worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",), division_names=None)
    assert again is not None and diff(again, world, "own") == []
    assert worker.stats()["starts"] == 2 and worker.stats()["pid"] not in (None, first)


def test_930_a_child_that_does_not_answer_in_time_is_given_up(game, worker, monkeypatch):
    monkeypatch.setattr(save_worker, "_argv",
                        lambda: [sys.executable, "-c", "import time; time.sleep(120)"])
    monkeypatch.setenv(save_worker.TIMEOUT_ENV, "0.5")
    started = time.monotonic()

    assert worker.public(game["save"]) is None

    assert time.monotonic() - started < 60
    assert "no answer in 0.5 s" in worker.stats()["error"]
    assert worker.stats()["pid"] is None             # it was ended, not left sleeping


def test_930_a_cut_save_is_refused_with_the_error_the_read_here_gives(game, worker):
    whole = game["save"].read_bytes()
    part = whole[: len(whole) * 6 // 10]
    assert part.count(b"{") > part.count(b"}")
    game["save"].write_bytes(part)
    worker.enable(False)
    watch_here = WorldWatch(game["saves"], game["root"], "GER", me="SWE", state=state)
    assert watch_here.check(settle_seconds=0) is False
    observer_here = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    assert observer_here.refresh(state()) is None
    fresh()
    worker.enable()

    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE", state=state)
    assert watch.check(settle_seconds=0) is False
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    assert observer.refresh(state()) is None

    assert watch.error == watch_here.error and "cut short" in watch.error
    assert observer.error == observer_here.error and "cut short" in observer.error
    stats = worker.stats()
    assert stats["fallback"] == 2 and stats["public"] == stats["own"] == 0
    assert stats["pid"] is not None                  # the child said so and goes on


def test_930_a_binary_save_and_one_that_cannot_be_opened_are_refused_as_they_are_here(game, worker):
    binary = game["saves"] / "binary.hoi4"
    binary.write_bytes(b"HOI4bin" + bytes(4096))
    shut = game["saves"] / "shut.hoi4"
    shut.mkdir()                                     # opening it fails, as a file the game holds
    for path in (binary, shut):
        said = []
        for read in (lambda p=path: world_public.read(p),
                     lambda p=path: W.read_world(p, "SWE", layer=game["layer"])):
            with pytest.raises((OSError, ValueError, world_public.SaveUnreadable)) as caught:
                read()
            said.append(f"{type(caught.value).__name__}: {caught.value}")
            fresh()
        assert worker.public(path) is None
        assert worker.stats()["error"] == said[0]    # the child's words are the read's own
        assert worker.own(path, "SWE", layer=game["layer"]) is None
        assert worker.stats()["error"] == said[1]
    stats = worker.stats()
    assert stats["fallback"] == 4 and stats["public"] == stats["own"] == 0
    assert stats["starts"] == 1 and stats["pid"] is not None     # one child, and it goes on


@pytest.mark.skipif(os.name != "nt", reason="a sharing lock is a Windows matter")
def test_930_a_save_the_game_still_holds_is_refused_as_it_is_here_and_read_once_it_is_let_go(
        game, worker):
    """The game writes the autosave with no sharing: until it lets go, nobody can open it. The
    child cannot either; the observer has what it had before and reads on its next poll."""
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                     ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                     ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    # GENERIC_READ, share with nobody, OPEN_EXISTING
    handle = kernel32.CreateFileW(str(game["save"]), 0x80000000, 0, None, 3, 0, None)
    assert handle not in (None, ctypes.c_void_p(-1).value), ctypes.get_last_error()
    try:
        with pytest.raises(OSError) as caught:
            world_public.read(game["save"])
        said = f"{type(caught.value).__name__}: {caught.value}"
        assert worker.public(game["save"]) is None
        assert worker.stats()["error"] == said       # the child could not open it either
        observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
        assert observer.refresh(state()) is None     # no picture while the game holds the file
        worker.enable(False)
        here = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
        assert here.refresh(state()) is None and here.error == observer.error
        worker.enable()
    finally:
        kernel32.CloseHandle(handle)
    world = observer.refresh(state())                # the next poll: the game has let go
    assert world is not None and observer.error is None
    assert worker.stats()["own"] == 1 and worker.stats()["starts"] == 1


def test_930_the_switch_the_size_and_a_reader_that_never_turned_it_on_keep_the_read_here(
        game, monkeypatch):
    spawned = counted(monkeypatch, save_worker, "_spawn")
    assert save_worker.public(game["save"]) is None              # nothing turned it on
    monkeypatch.setattr(save_worker, "MIN_BYTES", 0)
    save_worker.enable()
    for off in ("0", "off", "No"):
        monkeypatch.setenv(save_worker.ENV, off)
        assert save_worker.enabled() is False
        assert save_worker.public(game["save"]) is None
        assert save_worker.own(game["save"], "SWE", layer=game["layer"]) is None
    monkeypatch.delenv(save_worker.ENV)
    monkeypatch.setattr(save_worker, "MIN_BYTES", 4 << 20)       # the real limit: a small save
    assert save_worker.enabled() is True
    assert save_worker.public(game["save"]) is None
    assert save_worker.public(game["saves"] / "no-such-save.hoi4") is None
    assert spawned == [] and save_worker.stats()["starts"] == 0


def test_930_the_sight_turns_the_worker_on_when_it_starts():
    from hoi4_harness import baked

    class Watch:
        text = error = None

        def check(self, settle_seconds=5.0):
            return False

        def start(self):
            return self

    assert save_worker.enabled() is False
    sight = baked.GameSight(Watch())
    sight.start()
    assert sight.ready.wait(30)
    assert save_worker.enabled() is True


# --- the child itself -----------------------------------------------------------------------------


def test_930_the_child_is_asked_with_the_parents_code_and_reads_nothing_but_its_pipe(monkeypatch):
    seen: dict = {}

    class Stop(Exception):
        pass

    def popen(argv, **kwargs):
        seen["argv"], seen["kwargs"] = argv, kwargs
        raise Stop

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setenv("PYTHONPATH", "elsewhere")
    with pytest.raises(Stop):
        save_worker._spawn()
    assert seen["argv"] == [sys.executable, "-m", "hoi4_harness.save_worker"]
    env = seen["kwargs"]["env"]
    src = str(Path(save_worker.__file__).resolve().parent.parent)
    assert env["PYTHONPATH"].split(os.pathsep) == [src, "elsewhere"]
    assert env[save_worker.ENV] == "0"               # the child never starts a child
    assert seen["kwargs"]["stdin"] == seen["kwargs"]["stdout"] == subprocess.PIPE


@pytest.mark.skipif(os.name != "nt", reason="a console window is a Windows matter")
def test_930_the_child_opens_no_window(monkeypatch):
    seen: dict = {}

    class Stop(Exception):
        pass

    def popen(argv, **kwargs):
        seen.update(kwargs)
        raise Stop

    monkeypatch.setattr(subprocess, "Popen", popen)
    with pytest.raises(Stop):
        save_worker._spawn()
    assert seen["creationflags"] & 0x08000000        # CREATE_NO_WINDOW


def test_930_the_child_ends_when_its_pipe_closes(game, worker):
    assert worker.public(game["save"]) is not None
    proc = save_worker._CHILD.proc
    assert proc.poll() is None

    proc.stdin.close()                               # what the end of its parent does

    assert proc.wait(timeout=60) == 0
    worker.close()
    orphan = save_worker._spawn()                    # and one that was never asked anything
    try:
        orphan.stdin.close()
        assert orphan.wait(timeout=60) == 0
    finally:
        for stream in (orphan.stdout, orphan.stderr):
            stream.close()


def test_930_the_child_keeps_the_save_between_its_two_reads_and_lets_go_of_it_after(game):
    """_serve, run here on a pair of pipes: the first of a save's two reads leaves the save's
    bytes for the second (one read of the file for the two, in either order), and after the
    second one's answer the child holds no bytes, no text and no index of the save. A question
    it does not know gets an error for an answer, and the end of the questions ends it."""
    ask_r, ask_w = os.pipe()
    answer_r, answer_w = os.pipe()
    asks, answers = os.fdopen(ask_w, "wb"), os.fdopen(answer_r, "rb")
    served = threading.Thread(
        target=save_worker._serve, args=(os.fdopen(ask_r, "rb"), os.fdopen(answer_w, "wb")),
        daemon=True)
    served.start()
    try:
        save_worker._send(asks, "public", {"path": str(game["save"]), "have": None})
        kind, meta, blobs = save_worker._recv(answers)
        assert kind == "ok" and meta["data"] is True and blobs[1] == game["save"].read_bytes()
        assert sg.held_bytes() is not None           # held for the own read that follows
        disk = sg.DISK_READS
        context = pickle.dumps((game["layer"], None), protocol=pickle.HIGHEST_PROTOCOL)
        save_worker._send(asks, "context", {"number": 1}, [context])
        assert save_worker._recv(answers)[0] == "ok"
        save_worker._send(asks, "own", {"path": str(game["save"]), "me": "SWE", "also": ("GER",),
                                        "context": 1, "have": meta["key"]})
        kind, meta, blobs = save_worker._recv(answers)
        assert kind == "ok" and meta["data"] is False and len(blobs) == 1     # the asker has them
        assert sg.DISK_READS == disk                 # the own read took the bytes that were held
        save_worker._send(asks, "no such question", {})
        assert save_worker._recv(answers)[0] == "error"          # and it still answers
        # the trim comes after the second answer and before the next question is read
        assert sg.held_bytes() is None and sg.held_text() is None
        assert saveindex._HELD == [] and saveindex._BYTES == []
        # the other order: the own read first, which keeps the save for the public read
        save_worker._send(asks, "own", {"path": str(game["save"]), "me": "SWE", "also": ("GER",),
                                        "context": 1, "have": None})
        kind, meta, blobs = save_worker._recv(answers)
        assert kind == "ok" and meta["data"] is True and sg.DISK_READS == disk + 1
        save_worker._send(asks, "hello", {})
        assert save_worker._recv(answers)[0] == "ok"
        assert sg.held_bytes() is not None           # still held: the public read is to come
        save_worker._send(asks, "public", {"path": str(game["save"]), "have": meta["key"]})
        kind, meta, blobs = save_worker._recv(answers)
        assert kind == "ok" and meta["data"] is False and sg.DISK_READS == disk + 1
        save_worker._send(asks, "hello", {})
        assert save_worker._recv(answers)[0] == "ok"
        assert sg.held_bytes() is None and sg.held_text() is None
    finally:
        asks.close()                                 # the end of the questions ends it
        served.join(30)
        answers.close()
    assert not served.is_alive()
