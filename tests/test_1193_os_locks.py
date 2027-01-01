"""#1193: the event-files lock (event_steer._locked) and the save guard's lock are held by the
operating system, as #1189 made the chat and command locks.

Before it, both were lock files judged and taken over: ``_locked`` unlinked any lock older than
300 s (so two waiters could each unlink, and a live holder lost it), and the save guard took over
a lock older than 180 s, live holder or not.

The waiters take the lock and, inside it, make a marker file with O_EXCL: a second holder at the
same moment finds the marker already there and counts an overlap.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
KINDS = {"events": ".llmb_events.lock", "save": ".llmb_save.lock"}

#: ``hold(kind, folder)``: the lock as its own module takes it.
HOLD = r"""
import contextlib, os, sys, time
from pathlib import Path
from hoi4_harness import event_steer, save_guard

@contextlib.contextmanager
def hold(kind, folder):
    if kind == "events":
        with event_steer._locked(folder, wait=40):
            yield
        return
    lock = save_guard._take(folder, 40, time.monotonic, time.sleep)
    assert lock is not None, "never got the save lock"
    try:
        yield
    finally:
        if hasattr(lock, "release"):
            lock.release()
        else:                             # before #1193: the lock's path
            save_guard._unlink(lock)
"""

CHILD = HOLD + r"""
kind, folder, go, inside, log, rounds = sys.argv[1:7]
real_unlink = Path.unlink
def late_unlink(self, *a, **k):          # spreads out the old take-over; an OS lock unlinks nothing
    if self.name.endswith(".lock"):
        import random
        time.sleep(random.uniform(0, 0.2))
    return real_unlink(self, *a, **k)
Path.unlink = late_unlink
real_link, real_rename = os.link, os.rename
def slow_link(src, dst, *a, **k):        # widens the save lock's old put-back gap (as in #1189)
    time.sleep(0.2)
    return real_link(src, dst, *a, **k)
def late_rename(src, dst, *a, **k):      # spreads out its old take-over
    import random
    time.sleep(random.uniform(0, 0.2))
    return real_rename(src, dst, *a, **k)
os.link, os.rename = slow_link, late_rename
while not os.path.exists(go):
    time.sleep(0.002)
for _ in range(int(rounds)):
    with hold(kind, Path(folder)):
        try:
            os.close(os.open(inside, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            mine = True
        except FileExistsError:
            mine = False
            with open(log, "a") as f:
                f.write("overlap\n")
        with open(log, "a") as f:
            f.write("in\n")
        time.sleep(0.05)
        if mine:
            try:
                os.unlink(inside)
            except OSError:
                pass
"""

HOLDER = HOLD + r"""
kind, folder, ready, inside, log, seconds = sys.argv[1:7]
with hold(kind, Path(folder)):
    os.close(os.open(inside, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    Path(ready).write_text("")
    time.sleep(float(seconds))
    try:
        os.unlink(inside)
    except OSError:
        pass
"""


def _spawn(code: str, *args) -> subprocess.Popen:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env.pop("ANTHROPIC_API_KEY", None)
    return subprocess.Popen([sys.executable, "-c", code, *map(str, args)], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _finish(procs):
    for p in procs:
        try:
            _out, err = p.communicate(timeout=90)
        except subprocess.TimeoutExpired:
            p.kill()
            _out, err = p.communicate()
            raise AssertionError(f"a waiter never finished: {err[-2000:]}") from None
        assert p.returncode == 0, err[-2000:]


def _age(path: Path):
    """Older than either old limit (300 s, 180 s)."""
    old = time.time() - 3600
    os.utime(path, (old, old))


def _waiters(tmp_path, kind, n, rounds):
    go, inside, log = tmp_path / "go", tmp_path / "inside", tmp_path / "log.txt"
    procs = [_spawn(CHILD, kind, tmp_path, go, inside, log, rounds) for _ in range(n)]
    time.sleep(3.0)                                   # every child imported and polling for go
    go.write_text("")
    return procs, inside, log


def _check(log: Path, entries: int):
    lines = log.read_text().splitlines()
    assert lines.count("in") == entries
    assert "overlap" not in lines, f"two processes were inside at once: {lines.count('overlap')}"


@pytest.mark.parametrize("kind", KINDS)
def test_1193_processes_behind_a_dead_holders_lock_are_never_two_inside(tmp_path, kind):
    """The holder is a process that has ended; its lock file is left, old."""
    ready, marker = tmp_path / "ready", tmp_path / "holder-inside"
    holder = _spawn(HOLDER, kind, tmp_path, ready, marker, tmp_path / "log.txt", 60)
    deadline = time.monotonic() + 30
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ready.exists(), "the holder never held"
    holder.kill()
    holder.communicate()
    _age(tmp_path / KINDS[kind])
    procs, _inside, log = _waiters(tmp_path, kind, n=6, rounds=3)
    _finish(procs)
    _check(log, 18)


@pytest.mark.parametrize("kind", KINDS)
def test_1193_a_live_holder_older_than_the_old_stale_limit_keeps_the_lock(tmp_path, kind):
    ready, inside = tmp_path / "ready", tmp_path / "inside"
    holder = _spawn(HOLDER, kind, tmp_path, ready, inside, tmp_path / "log.txt", 8)
    deadline = time.monotonic() + 30
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert ready.exists(), "the holder never held"
    _age(tmp_path / KINDS[kind])                      # the file looks old; its holder is alive
    procs, _inside, log = _waiters(tmp_path, kind, n=3, rounds=1)
    _finish(procs + [holder])
    _check(log, 3)
