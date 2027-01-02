"""#1467: a late harness save made the game's rename fail (errno 13), the person's autosave was set
aside, and the request probe's gate refused the game afterwards.

The game writes a save to ``autosave_temp.hoi4``, removes ``autosave.hoi4`` and renames the
temporary file over it. A request watcher (requestcmd._newer_save) took the newest ``.hoi4`` in
the folder, which while a save is written is the temporary file, and read it whole with Python's
own open(), which on Windows does not share delete: the rename failed, ``autosave.hoi4`` was
already gone, and the guard set the person's copy aside.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from hoi4_harness import fresh_save, shared_read
from hoi4_harness import save_guard as G

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "hoi4_harness"
OLD_NS = 1_600_000_000_000_000_000
PERSON = b"HOI4txt\nthe person's own autosave\n"


def _person_save(tmp_path):
    folder = tmp_path / "save games"
    folder.mkdir()
    auto = folder / "autosave.hoi4"
    auto.write_bytes(PERSON)
    os.utime(auto, ns=(OLD_NS, OLD_NS))
    return auto


# --- the handle in the game's way -------------------------------------------------------------------

def test_1467_the_file_being_written_is_never_the_newest_save():
    """The request watcher and the channel gates took ``autosave_temp.hoi4`` for the newest save."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        (folder / "autosave.hoi4").write_bytes(PERSON)
        os.utime(folder / "autosave.hoi4", ns=(OLD_NS, OLD_NS))
        (folder / "autosave_temp.hoi4").write_bytes(b"HOI4txt\ndate=\"1945.6.21.14\"\nhalf")
        assert fresh_save.newest_save(folder) == folder / "autosave.hoi4"


def test_1467_the_gate_save_pickers_skip_the_file_being_written():
    """responder, cli and clock each picked the newest ``*.hoi4`` by mtime, temporary file too."""
    for name in ("responder.py", "cli.py", "clock.py"):
        text = (SRC / name).read_text(encoding="utf-8")
        assert 'glob("*.hoi4"), key=lambda p: p.stat().st_mtime)' not in text, name
    own = (SRC / "micro" / "own_units.py").read_text(encoding="utf-8")
    assert 'endswith("_temp")' in own


def test_1467_the_request_watcher_reads_through_a_shared_handle():
    watcher = (SRC / "requestcmd.py").read_text(encoding="utf-8")
    assert "fresh_save.read_newer(" in watcher[watcher.index("def _newer_save"):watcher.index("def _missed")]
    text = (SRC / "fresh_save.py").read_text(encoding="utf-8")
    body = text[text.index("def read_newer"):text.index("class FreshSave")]
    # #1553: the text every reader of that save shares, which is read through the shared opener
    # (the test below, and tests/test_1554_shared_save_reads.py at the reader's own call)
    assert "read_text(" not in body and "loose_text(path)" in body


def test_1467_every_save_reader_opens_through_the_shared_opener(tmp_path, monkeypatch):
    from hoi4_harness import memchannel, world
    from hoi4_harness.adapters import savegame
    from hoi4_harness.micro import own_units

    save = tmp_path / "some.hoi4"
    save.write_bytes(b"HOI4txt\ndate=\"1945.6.21.14\"\nplayer=\"USA\"\n")
    opened = []
    real = shared_read.open_shared

    def opener(path):
        opened.append(Path(path).name)
        return real(path)

    monkeypatch.setattr(shared_read, "open_shared", opener)
    readers = {
        "save_bytes": lambda: savegame.save_bytes(save),
        "loose_text": lambda: savegame.loose_text(save),
        "opened_text": lambda: savegame.opened_text(save),
        "world._head": lambda: world._head(save),
        "save_is_ironman": lambda: memchannel.save_is_ironman(save),
        "file_date": lambda: fresh_save.file_date(save),
        "read_units": lambda: own_units.read_units(save, "USA"),
    }
    for name, read in readers.items():
        opened.clear()
        savegame._SAVE_BYTES = None
        try:
            read()
        except Exception:  # noqa: BLE001 - a reader may refuse this small file; it opened it first
            pass
        assert opened, f"{name} opened the save without sharing delete"


def test_1467_the_guard_copies_through_a_shared_handle(tmp_path, monkeypatch):
    auto = _person_save(tmp_path)
    copied = []
    real = G.copy_shared
    monkeypatch.setattr(G, "copy_shared", lambda s, d: copied.append(Path(s).name) or real(s, d))

    def post():
        auto.write_bytes(b"HOI4txt\nthe harness's save\n")
        return True

    G.guarded(post, autosave=auto, person=True, wait_s=5, sleep=lambda s: None)
    assert "autosave.hoi4" in copied


@pytest.mark.skipif(sys.platform != "win32", reason="the lock is Windows' own")
def test_1467_windows_a_plain_open_blocks_the_games_rename_and_a_shared_one_does_not(tmp_path):
    """The errno 13 itself: the game's removal and rename, made while a reader holds the files."""
    folder = tmp_path / "save games"
    folder.mkdir()
    auto, temp = folder / "autosave.hoi4", folder / "autosave_temp.hoi4"

    def game_renames():
        if auto.exists():
            os.remove(auto)
        os.rename(temp, auto)

    # the harness's old read: open() without FILE_SHARE_DELETE on the temporary file
    auto.write_bytes(PERSON)
    temp.write_bytes(b"HOI4txt\nthe new save\n")
    with open(temp, "rb") as held:
        with pytest.raises(PermissionError):
            game_renames()
        held.read()
    assert not auto.exists() and temp.exists()      # as live: the autosave gone, the save not in place

    # through the shared opener, the game's removal and rename go through, and the read goes on
    auto.write_bytes(PERSON)
    with shared_read.open_shared(temp) as held_temp, shared_read.open_shared(auto) as held_auto:
        game_renames()
        assert held_temp.read() == b"HOI4txt\nthe new save\n"
        assert held_auto.read() == PERSON
    assert auto.read_bytes() == b"HOI4txt\nthe new save\n" and not temp.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="the lock is Windows' own")
def test_1467_windows_the_guards_copy_does_not_block_the_games_rename(tmp_path, monkeypatch):
    auto = _person_save(tmp_path)
    temp = auto.with_name("autosave_temp.hoi4")
    temp.write_bytes(b"HOI4txt\nthe game's new save\n")
    real = shared_read.open_shared
    renamed = []

    def opener(path):
        fh = real(path)
        if Path(path) == auto and not renamed:
            os.remove(auto)                      # the game renames while the guard copies
            os.rename(temp, auto)
            renamed.append(True)
        return fh

    monkeypatch.setattr(shared_read, "open_shared", opener)
    G._copy(auto, auto.with_name("copy.hoi4"), lambda s: None)
    assert renamed and auto.read_bytes() == b"HOI4txt\nthe game's new save\n"
    assert auto.with_name("copy.hoi4").read_bytes() == PERSON


# --- the person's autosave goes back ----------------------------------------------------------------

def _held_record(auto, posted):
    copy, record = G._held(auto)
    copy.write_bytes(auto.read_bytes())
    st = auto.stat()
    record.write_text(json.dumps({"had": True, "mtime_ns": OLD_NS, "before": [st.st_mtime_ns, st.st_size],
                                  "posted": posted, "ours": None}), encoding="utf-8")
    return copy, record


@pytest.mark.parametrize("when", ["at once", "at the next start"])
def test_1467_an_autosave_gone_after_a_late_save_is_put_back(tmp_path, when):
    auto = _person_save(tmp_path)
    copy, record = _held_record(auto, time.time() - (0 if when == "at once" else 3 * G.LATE_S))
    os.remove(auto)                              # removed by the game; its rename failed
    out = G.recover(auto, sleep=lambda s: None)
    assert out.startswith("put back")
    assert auto.read_bytes() == PERSON and auto.stat().st_mtime_ns == OLD_NS
    assert not copy.exists() and not record.exists()
    assert not list(auto.parent.glob("autosave_before_harness_*"))


def test_1467_a_save_not_provably_ours_is_moved_aside_and_the_persons_goes_back(tmp_path):
    auto = _person_save(tmp_path)
    copy, record = _held_record(auto, 0)          # no time of the post: nothing is provably ours
    auto.write_bytes(b"HOI4txt\nsome later save\n")
    out = G.recover(auto, sleep=lambda s: None)
    assert out.startswith("put back; the autosave found is kept as autosave_after_harness_")
    assert auto.read_bytes() == PERSON and auto.stat().st_mtime_ns == OLD_NS
    (aside,) = auto.parent.glob("autosave_after_harness_*.hoi4")
    assert aside.read_bytes() == b"HOI4txt\nsome later save\n"
    assert not list(auto.parent.glob("autosave_before_harness_*"))


def _late_threads(before):
    return [t for t in set(threading.enumerate()) - before if t.name == "save-guard-late"]


@pytest.mark.parametrize("then", ["the late save lands", "the autosave is removed"])
def test_1467_a_late_save_is_settled_without_another_save(tmp_path, then):
    """Before, a late save was settled only by the next harness save, the session's end or the next
    start: until then the person's autosave could stay aside or gone."""
    auto = _person_save(tmp_path)
    before = set(threading.enumerate())
    saved = G.guarded(lambda: True, autosave=auto, person=True, wait_s=1, sleep=lambda s: None)
    assert saved.path is None
    watchers = _late_threads(before)
    assert len(watchers) == 1
    if then == "the late save lands":
        auto.write_bytes(b"HOI4txt\nthe harness's late save\n")
    else:
        os.remove(auto)
    watchers[0].join(60)
    assert not watchers[0].is_alive()
    assert auto.read_bytes() == PERSON and auto.stat().st_mtime_ns == OLD_NS
    copy, record = G._held(auto)
    assert not copy.exists() and not record.exists()
    if then == "the late save lands":
        assert (auto.parent / G.KEEP_NAME).read_bytes() == b"HOI4txt\nthe harness's late save\n"


# --- the gate uses the launch's start save -------------------------------------------------------

def _requestprobe():
    spec = importlib.util.spec_from_file_location("requestprobe_1467", ROOT / "scripts" / "requestprobe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_1467_the_probe_gate_reads_the_save_the_game_was_started_on(tmp_path):
    probe = _requestprobe()
    user = tmp_path / "user"
    (user / "save games").mkdir(parents=True)
    start = user / "save games" / "EDITB3_START.hoi4"
    start.write_bytes(b"HOI4txt\n")
    run = tmp_path / "run"
    run.mkdir()
    (run / "session.json").write_text(json.dumps({"continue_save": "EDITB3_START.hoi4"}), encoding="utf-8")
    # no autosave.hoi4 at all, as after the late saves of B3
    assert probe.gate_save(user, run / "pids.json") == start
    assert probe.gate_save(user, run / "pids.json", tmp_path / "given.hoi4") == tmp_path / "given.hoi4"
    (run / "session.json").write_text("{}", encoding="utf-8")
    assert probe.gate_save(user, run / "pids.json") == user / "save games" / "autosave.hoi4"
