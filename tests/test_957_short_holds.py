"""#957: a save read stops every other thread of the responder for 0.2 to 1.1 s at a time.

Two changes, both without a change to what is read:

* a started sight sets what its process holds after the first save read aside from the
  collector's full passes (longlived.settle, gc.freeze), once per process;
* the save's text is decoded, and the marks of its index are made, a few megabytes at a time
  (saveindex.pieces), so the interpreter lock is let go between the pieces.
"""

from __future__ import annotations

import gc
import time
import weakref
from pathlib import Path

import pytest

from hoi4_harness import baked
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex

try:
    from hoi4_harness import longlived
except ImportError:  # the code before #957: the tests below then say what it does not do
    longlived = None

try:
    import numpy as np
except Exception:  # noqa: BLE001 - numpy is optional; the index tests skip without it
    np = None

SWITCH = "HOI4_GC_SETTLE"


@pytest.fixture
def collector(monkeypatch):
    """The settling switched on, as in a responder, and undone when the test ends. Gives the
    number of objects the collector had set aside before (an interpreter starts with some)."""
    monkeypatch.delenv(SWITCH, raising=False)
    if longlived is not None:
        monkeypatch.setattr(longlived, "settled", None)
    before = gc.get_freeze_count()
    yield before
    gc.unfreeze()


@pytest.fixture(autouse=True)
def own_save(monkeypatch):
    """What a read leaves behind is process-wide: a test's own."""
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    monkeypatch.setattr(sg, "_CUT", None, raising=False)
    monkeypatch.setattr(sg, "_TEXT_MEMO", None)
    saveindex.forget()
    yield
    saveindex.forget()


class Watch:
    """A watch that reads a save when there is one, and notes what the collector had set
    aside when the sight asked it for the screens and for its polling."""

    def __init__(self, save: bool = True):
        self.text = self.error = None
        self.save = save
        self.asked: list[tuple[str, int]] = []

    def check(self, settle_seconds=5.0):
        if self.save:
            self.text = "the world"
        return bool(self.save)

    def prewarm(self):
        self.asked.append(("screens", gc.get_freeze_count()))
        return []

    def start(self):
        self.asked.append(("polling", gc.get_freeze_count()))
        return self


def started(watch: Watch) -> baked.GameSight:
    sight = baked.GameSight(watch)
    sight.start()
    until = time.monotonic() + 30
    while not any(what == "polling" for what, _ in watch.asked):
        assert time.monotonic() < until, "the sight never started its watch"
        time.sleep(0.01)
    return sight


def held(thing) -> bool:
    """Whether the collector's passes still walk ``thing`` (gc.get_objects leaves out what was
    set aside)."""
    return any(obj is thing for obj in gc.get_objects())


class Thing:
    pass


# --- the settling ----------------------------------------------------------------------------------


def test_957_a_started_sight_sets_what_it_holds_aside_after_its_first_read_and_its_screens(collector):
    kept = [Thing()]
    watch = Watch()
    started(watch)
    asked = dict(watch.asked)
    assert asked["screens"] == collector         # not before the screens were made
    assert asked["polling"] > collector          # and before the watch polls for the next save
    assert not held(kept)                        # what was held then is out of the passes


def test_957_it_is_done_once_per_process(collector):
    started(Watch())
    assert gc.get_freeze_count() > collector
    later = [Thing()]
    again = started(Watch())                     # a second sight in the same process
    again._after_save(Path("autosave.hoi4"))     # and a later save
    assert held(later)


def test_957_the_switch_leaves_the_collector_as_it_is(collector, monkeypatch):
    for off in ("0", "off", "No"):
        monkeypatch.setenv(SWITCH, off)
        sight = started(Watch())
        sight._after_save(Path("autosave.hoi4"))
        assert gc.get_freeze_count() == collector


def test_957_with_no_save_at_the_start_it_is_done_after_the_first_save_read(collector):
    watch = Watch(save=False)
    sight = started(watch)
    assert dict(watch.asked)["polling"] == collector == gc.get_freeze_count()   # nothing read yet
    watch.text = "the world"                     # the watch read the first save ...
    sight._after_save(Path("autosave.hoi4"))     # ... and told the sight
    assert gc.get_freeze_count() > collector


def test_957_a_sight_that_was_never_started_leaves_the_collector_as_it_is(collector):
    watch = Watch()
    sight = baked.GameSight(watch)
    assert sight.read_now() is True              # a one-off reader: the plan's read, a script
    sight._after_save(Path("autosave.hoi4"))
    assert gc.get_freeze_count() == collector


def test_957_an_object_set_aside_is_still_freed_when_its_last_reference_goes(collector):
    thing = Thing()
    ref = weakref.ref(thing)
    started(Watch())
    count = gc.get_freeze_count()
    assert not held(thing)                       # it is among what was set aside
    del thing
    assert ref() is None                         # no collector needed for that
    assert gc.get_freeze_count() < count         # and it is gone from what was set aside
    ring = Thing()                               # and garbage made afterwards is found as before
    ring.me = ring
    ref = weakref.ref(ring)
    del ring
    gc.collect()
    assert ref() is None


def test_957_settle_says_how_many_objects_it_set_aside_and_does_it_once(collector, monkeypatch):
    count = longlived.settle()
    assert count > collector and count == longlived.settled
    assert longlived.settle() is None
    monkeypatch.setattr(longlived, "settled", None)
    monkeypatch.setenv(SWITCH, "0")
    assert longlived.enabled() is False and longlived.settle() is None and longlived.settled is None


# --- the pieces -------------------------------------------------------------------------------------

#: Lines with what a cut must not split: CRLF pairs, a lone CR, sequences of two, three and four
#: bytes at a line's end and start, an empty line, a long line.
LINES = [
    "date=1936.1.1.12\r\n", "name=\"Divisi\u00f3n Azul\"\r\n", "\u00f6\n", "plain=1\n", "\r\n",
    "lone=cr\rstill the same line\r\n", "euro=\u20ac\n", "\u20ac\r\n", "far=\U00010348\r\n", "\U00010348\n",
    "long=" + "x" * 300 + "\r\n", "last line without an end",
]


def save_bytes(repeat: int = 40) -> bytes:
    return "".join(LINES[:-1] * repeat + LINES[-1:]).encode("utf-8")


def test_957_the_pieces_are_the_data_cut_after_line_feeds():
    data = save_bytes()
    longest = max(len(line) for line in data.split(b"\n")) + 1
    for size in (1, 2, 7, 64, 1000, len(data) - 1, len(data), len(data) + 1, None):
        parts = list(saveindex.pieces(data, size))
        assert b"".join(parts) == data
        assert all(part.endswith(b"\n") for part in parts[:-1])
        assert all(part for part in parts)
        if size is not None:
            assert all(len(part) < size + longest for part in parts)
    assert list(saveindex.pieces(b"")) == []
    assert list(saveindex.pieces(b"no line feed at all", 4)) == [b"no line feed at all"]


@pytest.mark.parametrize("size", [1, 3, 64, 4096, 4 << 20])
def test_957_a_utf8_save_with_crlf_and_lf_reads_as_the_same_text(tmp_path, monkeypatch, size):
    data = save_bytes()
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(data)
    monkeypatch.setattr(saveindex, "PIECE", size, raising=False)
    assert sg.read_text(path) == data.replace(b"\r\n", b"\n").decode("utf-8")


@pytest.mark.parametrize("size", [1, 3, 64, 4096, 4 << 20])
def test_957_a_single_byte_save_reads_as_the_same_text(tmp_path, monkeypatch, size):
    # a live Spanish save had "Divisi\xf3n" in a single byte; 0x81 and 0x9d are no cp1252 letters
    data = (b'name="Divisi\xf3n Azul"\r\nodd=\x81\x9d\r\n\xe9\n' * 60) + b"end=yes\r\n"
    with pytest.raises(UnicodeDecodeError):
        data.decode("utf-8")
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(data)
    monkeypatch.setattr(saveindex, "PIECE", size, raising=False)
    assert sg.read_text(path) == data.replace(b"\r\n", b"\n").decode("cp1252", errors="replace")


@pytest.mark.parametrize("size", [1, 3, 64, 4096, 4 << 20])
def test_957_a_save_that_is_utf8_but_for_one_byte_is_read_whole_in_the_single_byte_way(
        tmp_path, monkeypatch, size):
    data = save_bytes(4) + b"\r\nbad=\xf3\r\n" + save_bytes(4)       # the pieces before it decode
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(data)
    monkeypatch.setattr(saveindex, "PIECE", size, raising=False)
    assert sg.read_text(path) == data.replace(b"\r\n", b"\n").decode("cp1252", errors="replace")


@pytest.mark.parametrize("size", [1, 5, 64, 4096])
def test_957_the_plugin_views_text_is_the_same_text(monkeypatch, size):
    from hoi4_harness.world_public import WorldWatch

    monkeypatch.setattr(saveindex, "PIECE", size, raising=False)
    for data in (save_bytes(), save_bytes(3) + b"\r\nbad=\xf3\xe2\x82\r\n\xe2\x82" + save_bytes(3)):
        watch = WorldWatch.__new__(WorldWatch)
        import threading

        watch._lock = threading.Lock()
        watch._data, watch._decoded, watch._path = (("key", 1.0, len(data)), data), None, None
        try:
            want = data.decode("utf-8")
        except UnicodeDecodeError:
            want = data.decode("utf-8", errors="replace")
        assert watch.save_text() == want


INDEXED = (b'a={\r\n\tb="x{y}" c={ d=1 }\r\n}\r\nname="Divisi\xc3\xb3n"\n' * 400) + b"e={ f={ } }\n"


@pytest.mark.skipif(np is None, reason="the save index needs numpy")
@pytest.mark.parametrize("size", [1, 101, 4096])
def test_957_the_index_made_a_piece_at_a_time_is_the_same_index(monkeypatch, size):
    whole = saveindex.build(INDEXED, crlf=True, multibyte=True)
    monkeypatch.setattr(saveindex, "PIECE", size, raising=False)
    made = saveindex.build(INDEXED, crlf=True, multibyte=True)
    assert whole is not None and made is not None
    for name, part in saveindex.export(whole).items():
        other = saveindex.export(made)[name]
        assert np.array_equal(part, other) if hasattr(part, "shape") else part == other, name


@pytest.mark.skipif(np is None, reason="the save index needs numpy")
def test_957_the_two_indexes_of_a_save_do_not_hold_each_other():
    """A save has two texts (CRLF kept for the plugin views, CRLF made LF for the readers) and
    an index for each, one made from the other. Holding each other they were a ring that
    only a full pass of the collector frees, and the ring of the save a responder settles on
    would never be freed: the save's bytes and the arrays, 184 MB on a 1941 save."""
    data = bytes(INDEXED)
    first = saveindex.build(data, crlf=True, multibyte=True)
    second = first.twin(False)
    assert second is not first and second.twin(True) is first and first.twin(False) is second
    arrays = [weakref.ref(first.pos), weakref.ref(second.pos), weakref.ref(first.source)]
    was = gc.isenabled()
    gc.disable()
    try:
        del first, second
        assert [ref() is None for ref in arrays] == [True, True, True]      # freed with no collector
    finally:
        if was:
            gc.enable()


@pytest.mark.skipif(np is None, reason="the save index needs numpy")
def test_957_an_index_whose_maker_is_gone_makes_the_other_one_again():
    data = bytes(INDEXED)
    first = saveindex.build(data, crlf=True, multibyte=True)
    want = {name: np.array(part) if hasattr(part, "shape") else part
            for name, part in saveindex.export(first).items()}
    second = first.twin(False)
    del first
    again = second.twin(True)
    assert again.twin(False) is second
    for name, part in saveindex.export(again).items():
        assert np.array_equal(part, want[name]) if hasattr(part, "shape") else part == want[name], name


@pytest.mark.skipif(np is None, reason="the save index needs numpy")
def test_957_no_call_runs_over_more_of_the_save_than_a_piece(tmp_path, monkeypatch):
    """The decode and the marks, counted: what each is handed is no longer than a piece and the
    line it ends in."""
    from hoi4_harness.world_public import WorldWatch

    data = save_bytes(60) + INDEXED
    longest = max(len(line) for line in data.split(b"\n")) + 1
    monkeypatch.setattr(saveindex, "PIECE", 512, raising=False)
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(data)
    decoded: list[int] = []
    pieces = saveindex.pieces

    def counted(*args, **kwargs):
        for piece in pieces(*args, **kwargs):
            decoded.append(len(piece))
            yield piece

    monkeypatch.setattr(saveindex, "pieces", counted)
    assert sg.read_text(path) == data.replace(b"\r\n", b"\n").decode("utf-8")
    assert len(decoded) > 20 and max(decoded) < 512 + longest and sum(decoded) == len(data)
    decoded.clear()
    import threading

    watch = WorldWatch.__new__(WorldWatch)
    watch._lock = threading.Lock()
    watch._data, watch._decoded, watch._path = (("key", 1.0, len(data)), data), None, None
    assert watch.save_text() == data.decode("utf-8")
    assert len(decoded) > 20 and max(decoded) < 512 + longest and sum(decoded) == len(data)
    marked: list[int] = []
    frombuffer = np.frombuffer

    def measured(buffer, *args, **kwargs):
        if isinstance(buffer, bytes) and kwargs.get("dtype") is np.bool_:
            marked.append(len(buffer))
        return frombuffer(buffer, *args, **kwargs)

    monkeypatch.setattr(saveindex.np, "frombuffer", measured)
    table = saveindex._TABLES[True]
    assert np.array_equal(saveindex._marks(data, table), frombuffer(data.translate(table), dtype=np.bool_))
    marked.clear()
    assert saveindex.build(data, crlf=True, multibyte=True) is not None
    assert len(marked) > 20 and max(marked) <= 512 and sum(marked) == len(data)
