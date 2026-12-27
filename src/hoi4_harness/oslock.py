"""A lock the operating system holds, on a file that stays where it is (#1173, #1189).

``msvcrt.locking`` on Windows and ``fcntl.flock`` elsewhere. One open handle has the lock at a
time, whichever process or thread opened it, and the system lets it go when that handle is
closed or its process ends, however it ends. So there is no stale lock to judge and nothing to
take over, which is where a lock file that comes and goes can end with two holders (#1189).

The file is never removed, and what is in it is the caller's. On Windows the lock is on one
byte far past the file's end (``LOCK_AT``): nobody else can read a locked byte there, and the
bytes at the file's head stay readable through other handles while the lock is held. Elsewhere
the lock is on the open file as a whole and reading is never stopped by it.

    fd = oslock.open_file(path)
    if oslock.try_lock(fd):
        try:
            ...                      # the one holder
        finally:
            oslock.unlock(fd)
    os.close(fd)

``try_lock`` never waits: a caller that wants to wait looks again after a pause of its own.
A second handle on the same file is refused in the holder's own process too, so threads that
each open the file take turns like processes do. Neither call moves the handle's position:
what the caller writes next lands where it would have without the lock.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

#: The byte that is locked on Windows, far past anything a caller writes at the file's head.
#: The file is never that long: a lock past the end is allowed there.
LOCK_AT = 1 << 30


def open_file(path: Path | str) -> int:
    """A handle on the lock's file, which is made when it is not there. ``os.close`` it when
    done: that lets go of a lock still held on it."""
    return os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0))


def _on_the_lock_byte(fd: int, mode: int) -> None:
    """Windows: ``msvcrt.locking`` works from the handle's position, so go to the lock's byte
    and come back (a write left at ``LOCK_AT`` would make the file a gigabyte long)."""
    import msvcrt

    was = os.lseek(fd, 0, os.SEEK_CUR)
    os.lseek(fd, LOCK_AT, os.SEEK_SET)
    try:
        msvcrt.locking(fd, mode, 1)
    finally:
        os.lseek(fd, was, os.SEEK_SET)


def try_lock(fd: int) -> bool:
    """Take the lock on ``fd`` without waiting. False while another handle has it. An error
    that is not "another has it" is raised: a folder that keeps no locks, a handle that is
    closed."""
    if os.name == "nt":
        import msvcrt

        try:
            _on_the_lock_byte(fd, msvcrt.LK_NBLCK)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EDEADLK):
                return False
            raise
        return True
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def unlock(fd: int) -> None:
    """Let go of the lock on ``fd`` and keep the handle. Closing the handle does the same."""
    if os.name == "nt":
        import msvcrt

        _on_the_lock_byte(fd, msvcrt.LK_UNLCK)
    else:
        import fcntl

        fcntl.flock(fd, fcntl.LOCK_UN)
