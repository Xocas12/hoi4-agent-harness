"""#512: the Linux process list reads /proc without Path.read_text, so a test that counts
Path.read_text calls (test_localisation_cache) never sees a background poll's reads."""

from __future__ import annotations

import threading
from pathlib import Path

from hoi4_harness.plat import process


def _count_own_reads(monkeypatch) -> list:
    """Path.read_text is patched for the whole process; only this thread's calls are counted
    (#604: a game-pids poll left running by an earlier test read pids.json here)."""
    reads, mine, real = [], threading.get_ident(), Path.read_text

    def counting(self, *args, **kwargs):
        if threading.get_ident() == mine:
            reads.append(self.name)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting)
    return reads


def _fake_proc(tmp_path) -> Path:
    proc = tmp_path / "proc"
    (proc / "77").mkdir(parents=True)
    (proc / "stat").write_text("cpu 1 2 3\nbtime 1700000000\n", encoding="utf-8")
    (proc / "77" / "comm").write_text("hoi4\n", encoding="utf-8")
    (proc / "77" / "cmdline").write_bytes(b"/games/hoi4\0-gdpr-compliant\0")
    (proc / "77" / "stat").write_text("77 (hoi4) S 1 " + " ".join(["0"] * 17) + " 500 0 0\n",
                                      encoding="utf-8")
    return proc


def test_512_the_linux_process_list_does_not_call_path_read_text(tmp_path, monkeypatch):
    proc = _fake_proc(tmp_path)
    reads = _count_own_reads(monkeypatch)
    rows = process.linux_games("hoi4", proc=proc, ticks=100)
    assert [row[0] for row in rows] == [77]            # the list still finds the game
    assert reads == []


def test_604_a_read_from_another_thread_during_the_patch_does_not_count(tmp_path, monkeypatch):
    proc = _fake_proc(tmp_path)
    pids = tmp_path / "pids.json"
    pids.write_text("[]", encoding="utf-8")
    reads = _count_own_reads(monkeypatch)
    other = threading.Thread(target=pids.read_text, kwargs={"encoding": "utf-8"})
    other.start()
    other.join(5)
    assert [row[0] for row in process.linux_games("hoi4", proc=proc, ticks=100)] == [77]
    assert reads == []
    pids.read_text(encoding="utf-8")                   # the counter still sees this thread's own
    assert reads == ["pids.json"]
