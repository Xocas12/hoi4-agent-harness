"""#1189: the chat lock and the command locks (cmdchannel.FileLock, clock._DirLock) are held by
the operating system, so several waiters behind a stale lock, or behind a holder that ends while
they wait, get in one at a time.

The waiters take the lock and, inside it, make a marker file with O_EXCL: a second holder at the
same moment finds the marker already there and counts an overlap. Before #1189,
``lockfile.take_over`` let a waiter that had moved a fresh lock put it back with a link, leaving
the path empty for that moment. The process waiters spread their takeover renames over 0.2 s and
slow ``os.link`` down, so that moment comes and lasts long enough to hit on most runs (5 of 5 on
the old code, Windows, cmd lock); the OS lock makes no rename or link, so neither changes
anything for it.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from hoi4_harness import chat, clock, cmdchannel, lockfile

SRC = Path(__file__).resolve().parents[1] / "src"
KINDS = ["cmd", "dirlock", "chat"]

MAKE_LOCK = r"""
def make_lock(kind, target, wait, stale):
    from hoi4_harness import chat, clock, cmdchannel
    if kind == "chat":
        return chat.FileLock(Path(target), timeout=wait)
    if kind == "dirlock":
        return clock._DirLock(Path(target), stale_s=stale, wait_s=wait)
    return cmdchannel.FileLock(Path(target), stale_s=stale, wait_s=wait)
"""

CHILD = r"""
import os, random, sys, time
from pathlib import Path

kind, target, go, inside, log, rounds, hold, stale = sys.argv[1:9]
rounds, hold, stale = int(rounds), float(hold), float(stale)

real_link, real_rename = os.link, os.rename
def slow_link(src, dst, *a, **k):        # widens the pre-#1189 put-back gap; unused by an OS lock
    time.sleep(0.2)
    return real_link(src, dst, *a, **k)
def late_rename(src, dst, *a, **k):      # spreads the waiters' takeovers out; unused by an OS lock
    time.sleep(random.uniform(0, 0.2))
    return real_rename(src, dst, *a, **k)
os.link, os.rename = slow_link, late_rename

from hoi4_harness import chat
chat.LOCK_STALE_SECONDS = stale          # the pre-#1189 chat lock's age limit; unused since
""" + MAKE_LOCK + r"""
while not os.path.exists(go):
    time.sleep(0.002)
for _ in range(rounds):
    with make_lock(kind, target, 40, stale):
        try:
            os.close(os.open(inside, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            mine = True
        except FileExistsError:
            mine = False
            with open(log, "a") as f:
                f.write(f"overlap {os.getpid()}\n")
        with open(log, "a") as f:
            f.write(f"in {os.getpid()} {time.time():.3f}\n")
        time.sleep(hold)
        if mine:
            try:
                os.unlink(inside)
            except OSError:
                pass
"""

HOLDER = r"""
import os, sys, time
from pathlib import Path
""" + MAKE_LOCK + r"""
kind, target, ready, inside, hold = sys.argv[1:6]
with make_lock(kind, target, 10, 30.0):
    os.close(os.open(inside, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    Path(ready).write_text(str(os.getpid()))
    time.sleep(float(hold))
    os.unlink(inside)
"""


def _env():
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env.pop("ANTHROPIC_API_KEY", None)
    return env


def _spawn(code: str, *args) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", code, *map(str, args)], env=_env(),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _finish(procs, timeout=90):
    for p in procs:
        try:
            _out, err = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            _out, err = p.communicate()
            raise AssertionError(f"a waiter never finished: {err[-2000:]}") from None
        assert p.returncode == 0, err[-2000:]


def _target(tmp_path: Path, kind: str) -> Path:
    return tmp_path / ("chat.jsonl" if kind == "chat" else "cmd-connect.lock")


def _lock_file(kind: str, target: Path) -> Path:
    return Path(str(target) + ".lock") if kind == "chat" else target


def _make(kind, target, wait=40.0, stale=0.3):
    if kind == "chat":
        return chat.FileLock(target, timeout=wait)
    if kind == "dirlock":
        return clock._DirLock(target, stale_s=stale, wait_s=wait)
    return cmdchannel.FileLock(target, stale_s=stale, wait_s=wait)


def _dead_pid() -> int:
    """The pid of a process that has ended (not reused this soon in practice)."""
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def _plant_dead_owner(kind, target):
    stale = _lock_file(kind, target)
    stale.write_text(f"{_dead_pid()} dead-owner")
    old = time.time() - 120
    os.utime(stale, (old, old))


def _start_holder(tmp_path, kind, target, hold):
    ready, inside = tmp_path / "ready", tmp_path / "holder-inside"     # its own marker
    holder = _spawn(HOLDER, kind, target, ready, inside, hold)
    deadline = time.monotonic() + 30
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    if not ready.exists():
        holder.kill()
        raise AssertionError(f"the holder never held: {holder.communicate()[1][-2000:]}")
    return holder, inside


def _process_waiters(tmp_path, kind, target, n, rounds, hold, stale=0.3):
    go, inside, log = tmp_path / "go", tmp_path / "inside", tmp_path / "log.txt"
    procs = [_spawn(CHILD, kind, target, go, inside, log, rounds, hold, stale) for _ in range(n)]
    time.sleep(1.5)                                   # every child imported and polling for go
    go.write_text("")
    return procs, log


def _entries(log: Path) -> tuple[list[float], list[str]]:
    lines = log.read_text().splitlines() if log.exists() else []
    return ([float(ln.split()[2]) for ln in lines if ln.startswith("in ")],
            [ln for ln in lines if ln.startswith("overlap")])


class _Count:
    """Threads entering a lock: the most inside at once, and when each got in."""

    def __init__(self):
        self.guard, self.inside, self.most, self.times, self.errors = threading.Lock(), 0, 0, [], []

    def run(self, enter, rounds, hold):
        try:
            for _ in range(rounds):
                with enter():
                    with self.guard:
                        self.inside += 1
                        self.most = max(self.most, self.inside)
                        self.times.append(time.time())
                    time.sleep(hold)
                    with self.guard:
                        self.inside -= 1
        except Exception as exc:  # noqa: BLE001
            self.errors.append(exc)

    def threads(self, n, enter, rounds, hold):
        ts = [threading.Thread(target=self.run, args=(enter, rounds, hold)) for _ in range(n)]
        for t in ts:
            t.start()
        return ts


# --- behind a lock left by a dead owner -------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_1189_processes_behind_a_dead_owners_lock_get_in_one_at_a_time(tmp_path, kind):
    target = _target(tmp_path, kind)
    _plant_dead_owner(kind, target)
    procs, log = _process_waiters(tmp_path, kind, target, n=6, rounds=3, hold=0.03)
    _finish(procs)
    entered, overlaps = _entries(log)
    assert len(entered) == 18                         # every waiter got in every round
    assert overlaps == [], f"two processes held the {kind} lock at once: {overlaps}"


@pytest.mark.parametrize("kind", KINDS)
def test_1189_threads_behind_a_dead_owners_lock_get_in_one_at_a_time(tmp_path, kind):
    target = _target(tmp_path, kind)
    _plant_dead_owner(kind, target)
    count = _Count()
    ts = count.threads(8, lambda: _make(kind, target), rounds=5, hold=0.005)
    for t in ts:
        t.join(60)
    assert not count.errors, count.errors
    assert len(count.times) == 40 and count.most == 1


# --- behind a holder that ends while they wait --------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_1189_processes_behind_a_holder_killed_while_they_wait(tmp_path, kind):
    """Four processes wait on a live holder, which is killed: they get in one at a time, the
    first within seconds (not after the old 10 s chat or 30 to 60 s command stale limits)."""
    target = _target(tmp_path, kind)
    holder, inside = _start_holder(tmp_path, kind, target, 120)
    procs, log = _process_waiters(tmp_path, kind, target, n=4, rounds=2, hold=0.03, stale=30.0)
    time.sleep(0.5)
    holder.kill()
    holder.wait(10)
    killed_at = time.time()
    _finish(procs)
    entered, overlaps = _entries(log)
    assert len(entered) == 8
    assert overlaps == [], f"two processes held the {kind} lock at once: {overlaps}"
    assert min(entered) - killed_at < 3.0


@pytest.mark.parametrize("kind", KINDS)
def test_1189_threads_behind_a_holder_process_that_ends_while_they_wait(tmp_path, kind):
    target = _target(tmp_path, kind)
    holder, inside = _start_holder(tmp_path, kind, target, 1.0)
    count = _Count()
    ts = count.threads(6, lambda: _make(kind, target, stale=30.0), rounds=3, hold=0.005)
    _finish([holder])                                 # it lets go and exits on its own
    for t in ts:
        t.join(60)
    assert not count.errors, count.errors
    assert len(count.times) == 18 and count.most == 1
    assert not inside.exists()


# --- otherwise as before --------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", KINDS)
def test_1189_a_live_holder_keeps_the_lock_however_long_it_takes(tmp_path, kind):
    """A live holder slower than the stale limit (a responder stalled under load) is waited for;
    before #1189 the chat lock was broken by age alone, with its holder still writing."""
    target = _target(tmp_path, kind)
    holder, _inside = _start_holder(tmp_path, kind, target, 2.5)
    old = time.time() - 120                           # the lock file looks old, its holder is not
    os.utime(_lock_file(kind, target), (old, old))
    procs, log = _process_waiters(tmp_path, kind, target, n=3, rounds=1, hold=0.02, stale=0.5)
    _finish(procs + [holder])
    entered, overlaps = _entries(log)
    assert len(entered) == 3
    assert overlaps == [], f"a waiter got the {kind} lock beside its live holder: {overlaps}"


def test_1189_a_waiter_that_cannot_have_the_lock_gets_the_same_error_as_before(tmp_path):
    path = tmp_path / "cmd-rate.json.lock"
    with cmdchannel.FileLock(path, wait_s=1):
        with pytest.raises(TimeoutError, match="cmd-rate.json.lock is held by another process"):
            with cmdchannel.FileLock(path, wait_s=0.2):
                pass
        with pytest.raises(clock.ClockRefused, match="the clock-hold lock: "):
            with clock._DirLock(path, wait_s=0.2):
                pass
    target = tmp_path / "chat.jsonl"
    with chat.FileLock(target, timeout=1):
        with pytest.raises(TimeoutError, match=r"chat: .*chat\.jsonl\.lock stayed locked for 0 s"):
            with chat.FileLock(target, timeout=0.2):
                pass


def test_1189_the_lock_file_stays_and_held_reports_a_holder(tmp_path):
    path = tmp_path / "cmd-rate.json.lock"
    assert not lockfile.held(path)
    with cmdchannel.FileLock(path, wait_s=1):
        assert lockfile.held(path)
    assert path.exists() and not lockfile.held(path)
    with chat.FileLock(tmp_path / "chat.jsonl", timeout=1):
        assert lockfile.held(tmp_path / "chat.jsonl.lock")
    assert not lockfile.held(tmp_path / "chat.jsonl.lock")


def test_1189_no_lock_is_taken_over_any_more():
    """Nothing judges or moves a lock file: the step-by-step case of the issue has no take_over
    to run."""
    assert not hasattr(lockfile, "take_over") and not hasattr(lockfile, "judge")
