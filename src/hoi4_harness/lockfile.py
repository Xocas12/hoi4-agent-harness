"""Waiting for a cross-process lock that the operating system holds (#1189).

The lock itself is oslock's (#1173): ``msvcrt.locking`` on Windows, ``fcntl.flock`` elsewhere, on
a file that is never removed. The system lets it go when its holder closes the file or its
process ends, however it ends, so there is no stale lock to judge and nothing to take over.

This replaces the lock files of #708, made with ``O_CREAT | O_EXCL`` and taken over by a rename
once judged stale. With three or more waiters behind one stale lock, a waiter that had moved a
fresh lock and was putting it back left the path empty for a moment, and a third waiter got in
beside the fresh lock's holder: two holders (#1189).

A lock file left by an older version (a pid and a nonce in it) is simply opened and locked. An
older responder beside a newer one in the same session is not a supported case: the two kinds
of lock do not exclude each other.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path

from . import oslock


class Held:
    """A lock this process holds; ``release()`` lets it go (closing the handle)."""

    def __init__(self, fd: int):
        self._fd: int | None = fd

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        try:
            oslock.unlock(fd)
        except OSError:
            pass                          # closing the handle lets go of it anyway
        finally:
            os.close(fd)


def _try(path: Path) -> Held | None:
    try:
        fd = oslock.open_file(path)
    except PermissionError:
        return None                       # Windows: the file is being replaced this instant
    try:
        if oslock.try_lock(fd):
            return Held(fd)
    except BaseException:
        os.close(fd)
        raise
    os.close(fd)
    return None


def acquire(path: Path, wait_s: float, *, poll: Callable[[float], float] | None = None,
            sleep: Callable[[float], None] = time.sleep,
            clock: Callable[[], float] = time.monotonic) -> Held | None:
    """Hold the lock on ``path``, waiting up to ``wait_s`` seconds; None when it stayed held.
    ``poll(delay)`` gives the next pause between tries (default: 1 ms, doubling up to 50 ms)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = clock() + wait_s
    delay = 0.001
    while True:
        got = _try(path)
        if got is not None:
            return got
        if clock() >= deadline:
            return None
        sleep(delay)
        delay = poll(delay) if poll is not None else min(delay * 2, 0.05)


def remove(path: Path, wait_s: float = 2.0) -> bool:
    """Delete a file other processes read (a mark, a lock file that comes and goes); True when it
    is gone. Windows refuses while one of them has it open, so it is tried again for ``wait_s``:
    deleted once with the error dropped, such a file stood for 20 minutes (#1575)."""
    deadline = time.monotonic() + wait_s
    while True:
        try:
            Path(path).unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)


def held(path: Path) -> bool:
    """Whether some handle holds the lock on ``path`` now, this process's own included."""
    if not Path(path).exists():
        return False
    got = _try(Path(path))
    if got is None:
        return True
    got.release()
    return False
