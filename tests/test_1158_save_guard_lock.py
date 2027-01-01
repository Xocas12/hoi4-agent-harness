"""#1158: the save guard's lock between savers. macOS CI (run 52162932476) caught two saves holding
it at once: the lock was made empty and its pid written after, and a second saver reading it in
between took it for stale. Since #1193 the operating system holds the lock, so its content says
nothing; and the held-copy record is written whole."""

from __future__ import annotations

import os
import threading
from pathlib import Path

from hoi4_harness import lockfile
from hoi4_harness import save_guard as G


def _clock():
    t = [0.0]

    def clock():
        t[0] += 1.0
        return t[0]
    return clock


def _no_sleep(_s):
    pass


def test_1158_a_lock_file_left_with_any_content_does_not_block_a_saver(tmp_path):
    """Before #1193 the file's pid and age said whether to wait; now only the system's lock does."""
    for left in ("", "999999", str(os.getpid())):
        (tmp_path / G.LOCK_NAME).write_text(left, encoding="utf-8")
        lock = G._take(tmp_path, 0, _clock(), _no_sleep)
        assert lock is not None, left
        lock.release()


def test_1158_a_second_saver_waits_for_the_first(tmp_path):
    first = G._take(tmp_path, 0, _clock(), _no_sleep)
    assert first is not None and G._take(tmp_path, 0, _clock(), _no_sleep) is None
    first.release()
    second = G._take(tmp_path, 0, _clock(), _no_sleep)
    assert second is not None
    second.release()
    assert sorted(p.name for p in tmp_path.iterdir()) == [G.LOCK_NAME]


OLD_NS = 1_600_000_000_000_000_000


def _person(tmp_path):
    folder = tmp_path / "save games"
    folder.mkdir()
    auto = folder / "autosave.hoi4"
    auto.write_bytes(b"HOI4txt\nthe person's own autosave\n")
    os.utime(auto, ns=(OLD_NS, OLD_NS))
    return auto


def test_1158_the_record_is_never_written_in_place(tmp_path, monkeypatch):
    auto = _person(tmp_path)
    real_write = Path.write_text
    targets = []

    def write_text(self, *a, **k):
        targets.append(self.name)
        return real_write(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", write_text)

    def post():
        auto.write_bytes(b"HOI4txt\nthe harness's save\n")
        return True

    saved = G.guarded(post, autosave=auto, person=True, wait_s=5, sleep=lambda s: None)
    assert saved.path is not None
    record = G._held(auto)[1].name
    assert record + ".tmp" in targets and record not in targets   # whole, by replace


def test_1158_a_half_written_record_is_held_unknown_and_the_copy_goes_back(tmp_path):
    auto = _person(tmp_path)
    copy, record = G._held(auto)
    copy.write_bytes(auto.read_bytes())
    auto.write_bytes(b"HOI4txt\nsomeone's save\n")
    record.write_text('{"had": tr', encoding="utf-8")                  # cut off mid-write
    assert G._read_record(record, lambda s: None) is G.UNREADABLE
    out = G._settle(auto, lambda s: None)
    # #1467: the person's copy goes back; the unknown save is not written over but moved aside
    assert out.startswith("put back; the autosave found is kept as autosave_after_harness_")
    kept = [p for p in auto.parent.iterdir() if p.name.startswith("autosave_after_harness_")]
    assert [p.read_bytes() for p in kept] == [b"HOI4txt\nsomeone's save\n"]
    assert auto.read_bytes() == b"HOI4txt\nthe person's own autosave\n"


def test_1158_a_copy_that_cannot_be_settled_is_never_written_over(tmp_path, monkeypatch):
    auto = _person(tmp_path)
    copy, record = G._held(auto)
    copy.write_bytes(b"HOI4txt\nthe person's older autosave\n")
    record.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(G, "_put_back", lambda *a: "kept at the copy")     # cannot move it
    posted = []
    saved = G.guarded(lambda: posted.append(1) or True, autosave=auto, person=True, wait_s=5,
                      sleep=lambda s: None)
    assert posted == [] and saved.path is None and "could not be settled" in saved.why
    assert copy.read_bytes() == b"HOI4txt\nthe person's older autosave\n"
    assert not lockfile.held(auto.parent / G.LOCK_NAME)
