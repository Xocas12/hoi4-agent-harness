"""#708: two waiters behind a stale lock must not both end up holding it.

Since #1189 the locks are held by the operating system and nothing is judged stale or taken over,
so the judging hook of these tests is never called; the races still run, and still allow one
holder at a time. The real-process cases are in test_1189_os_locks."""

from __future__ import annotations

import os
import threading
import time
import types

from hoi4_harness import chat, cmdchannel


def _race(enter, hook_ready=None):
    """Run waiters A and B through ``enter`` (a context manager factory). Both judge the stale
    lock before either acts (the hook's barrier), and B acts 0.3 s late: by then A has broken the
    stale lock and made its own. Returns the most holders seen at once and who got in."""
    inside, most, got, errors = [0], [0], [], []
    guard = threading.Lock()

    def worker():
        try:
            with enter():
                with guard:
                    inside[0] += 1
                    most[0] = max(most[0], inside[0])
                    got.append(threading.current_thread().name)
                time.sleep(0.6)
                with guard:
                    inside[0] -= 1
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, name=n) for n in ("A", "B")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    assert not errors, errors
    return most[0], sorted(got)


def _hook():
    """Called by a waiter right after it judged the lock file: both meet, then B lags."""
    barrier = threading.Barrier(2, timeout=5)
    met = threading.Event()
    seen = set()
    lock = threading.Lock()

    def at_judgement():
        name = threading.current_thread().name
        with lock:
            first = name not in seen
            seen.add(name)
        if not first:
            return
        barrier.wait()
        met.set()
        if name == "B":
            time.sleep(0.3)

    return at_judgement, met


def test_708_cmdchannel_filelock_two_waiters_on_a_stale_lock_one_holds_it(tmp_path):
    path = tmp_path / "cmd-connect.lock"
    path.write_text("4242 dead-owner")
    old = time.time() - 120
    os.utime(path, (old, old))
    at_judgement, met = _hook()

    def alive(pid):
        if pid == 4242:
            at_judgement()
            return False
        return True

    most, got = _race(lambda: cmdchannel.FileLock(path, stale_s=30, wait_s=8, alive=alive), met)
    assert most == 1, "both waiters held the lock at once"
    assert got == ["A", "B"]                     # B waited for A, then had it
    assert not list(tmp_path.glob("*.stale.*"))  # nothing moved aside


def test_708_clock_dirlock_inherits_the_atomic_takeover():
    from hoi4_harness import clock

    assert issubclass(clock._DirLock, cmdchannel.FileLock)
    assert "__enter__" in clock._DirLock.__dict__ and "_owner_gone" not in clock._DirLock.__dict__


def test_708_chat_filelock_two_waiters_on_a_stale_lock_one_holds_it(tmp_path, monkeypatch):
    target = tmp_path / "chat.jsonl"
    lock = tmp_path / "chat.jsonl.lock"
    lock.write_text("99999")
    old = time.time() - 60
    os.utime(lock, (old, old))
    at_judgement, met = _hook()
    real = time

    def fake_time():
        at_judgement()                           # chat reads the clock right after judging
        return real.time()

    shim = types.SimpleNamespace(time=fake_time, sleep=real.sleep, monotonic=real.monotonic)
    monkeypatch.setattr(chat, "time", shim)
    most, got = _race(lambda: chat.FileLock(target, timeout=8), met)
    assert most == 1, "both waiters held the lock at once"
    assert got == ["A", "B"]
    assert not list(tmp_path.glob("*.stale.*"))
