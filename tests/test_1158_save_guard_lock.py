"""#1158: the save guard's lock between savers. macOS CI (run 52162932476) caught two saves holding
it at once: the lock was made empty and its pid written after, and a second saver reading it in
that gap parsed pid 0, judged it dead and took it over. Each test here forces one interleaving."""

from __future__ import annotations

import os
import threading
from pathlib import Path

from hoi4_harness import save_guard as G


def _clock():
    t = [0.0]

    def clock():
        t[0] += 1.0
        return t[0]
    return clock


def _no_sleep(_s):
    pass


def test_1158_an_empty_lock_is_being_written_and_is_waited_for_not_taken(tmp_path):
    lock = tmp_path / G.LOCK_NAME
    lock.write_text("", encoding="utf-8")
    assert G._take(tmp_path, 0, _clock(), _no_sleep) is None
    assert lock.exists() and lock.read_text(encoding="utf-8") == ""


def test_1158_a_lock_that_vanishes_while_read_never_removes_the_one_made_meanwhile(
        tmp_path, monkeypatch):
    lock = tmp_path / G.LOCK_NAME
    lock.write_text(str(os.getpid()), encoding="utf-8")
    real_read = Path.read_text
    swapped = []

    def read_text(self, *a, **k):
        if self.name == G.LOCK_NAME and not swapped:
            # the holder lets go and another live saver takes it, between the miss and the read
            swapped.append(True)
            os.remove(self)
            Path(self).write_bytes(str(os.getpid()).encode() + b" ")
            raise FileNotFoundError(str(self))
        return real_read(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)
    assert G._take(tmp_path, 0, _clock(), _no_sleep) is None
    assert swapped and lock.exists()                     # the new holder's lock is still there


def test_1158_a_stale_lock_replaced_before_the_takeover_is_put_back(tmp_path, monkeypatch):
    lock = tmp_path / G.LOCK_NAME
    lock.write_text("999999", encoding="utf-8")
    monkeypatch.setattr(G, "_pid_alive", lambda pid: pid != 999999)
    real_judge = G._judge

    def judge(path):
        judged = real_judge(path)
        if judged is not None:
            # the dead holder's lock is taken over by a live saver before ours moves it
            os.remove(path)
            Path(path).write_text(str(os.getpid()), encoding="utf-8")
        return judged

    monkeypatch.setattr(G, "_judge", judge)
    assert G._take(tmp_path, 0, _clock(), _no_sleep) is None
    assert lock.read_text(encoding="utf-8") == str(os.getpid())
    assert sorted(p.name for p in tmp_path.iterdir()) == [G.LOCK_NAME]


def test_1158_a_dead_holders_lock_is_still_taken_over(tmp_path, monkeypatch):
    lock = tmp_path / G.LOCK_NAME
    lock.write_text("999999", encoding="utf-8")
    monkeypatch.setattr(G, "_pid_alive", lambda pid: pid != 999999)
    assert G._take(tmp_path, 0, _clock(), _no_sleep) == lock
    assert lock.read_text(encoding="utf-8") == str(os.getpid())
    assert sorted(p.name for p in tmp_path.iterdir()) == [G.LOCK_NAME]


def test_1158_the_lock_is_never_seen_without_its_pid_and_a_saver_in_the_gap_waits(
        tmp_path, monkeypatch):
    # where links work the lock appears whole; where they do not, the create-then-write gap is
    # forced open here, and a second saver arriving in it must wait, not take it over
    created = threading.Event()
    go_on = threading.Event()
    real_write = os.write

    def no_links(*_a):
        raise OSError("no hard links on this volume")

    def slow_write(fd, data):
        created.set()
        go_on.wait(10)
        return real_write(fd, data)

    monkeypatch.setattr(G.os, "link", no_links)
    monkeypatch.setattr(G.os, "write", slow_write)
    got = []
    first = threading.Thread(target=lambda: got.append(G._take(tmp_path, 0, _clock(), _no_sleep)))
    first.start()
    assert created.wait(10)
    second = G._take(tmp_path, 0, _clock(), _no_sleep)         # in the gap: the lock is empty
    go_on.set()
    first.join(10)
    assert second is None and got == [tmp_path / G.LOCK_NAME]
    assert (tmp_path / G.LOCK_NAME).read_text(encoding="utf-8") == str(os.getpid())


def test_1158_with_links_the_lock_appears_with_its_pid(tmp_path, monkeypatch):
    seen = []
    real_link = os.link

    def link(src, dst):
        seen.append(Path(src).read_text(encoding="utf-8"))
        return real_link(src, dst)

    monkeypatch.setattr(G.os, "link", link)
    assert G._take(tmp_path, 0, _clock(), _no_sleep) == tmp_path / G.LOCK_NAME
    assert seen == [str(os.getpid())]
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
    assert not (auto.parent / G.LOCK_NAME).exists()
