"""Taking over a stale lock file in one atomic step (#708).

Two waiters that both judge a lock file stale must not both end up holding the lock. Breaking it
with ``unlink`` and retrying ``O_CREAT | O_EXCL`` lets the slower waiter unlink the fresh lock the
faster one just made. Here a waiter first notes which file it judged (:func:`judge`), then moves
whatever is at the path to a name of its own (a rename: of two waiters only one gets a given
file) and looks at what it moved: the file it judged is removed, and anything else (a fresh lock
made in between) is put back.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import NamedTuple


class Judged(NamedTuple):
    """What a waiter saw of the lock file it judged stale."""
    ino: int
    dev: int
    mtime_ns: int
    size: int
    text: str


def judge(path: Path, older_than: float | None = None, now: float | None = None) -> Judged | None:
    """The lock file as it is now, or None when it cannot be read (gone or going this instant)
    or, with ``older_than``, is not that many seconds old at ``now``. A young lock is only
    stat'ed, never opened: on Windows a reader holding it open would stop its holder's unlink."""
    try:
        st = os.stat(path)
        if older_than is not None and (now if now is not None else time.time()) \
                - st.st_mtime_ns / 1e9 <= older_than:
            return None
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return Judged(st.st_ino, st.st_dev, st.st_mtime_ns, st.st_size, text)


def take_over(path: Path, judged: Judged) -> bool:
    """Remove the lock file at ``path`` if it is still the one ``judged`` saw. True when it was
    removed; False when it was gone, held open, or another file (which is left in place)."""
    path = Path(path)
    grave = path.with_name(f"{path.name}.stale.{os.getpid()}.{os.urandom(6).hex()}")
    try:
        os.rename(path, grave)
    except OSError:
        return False                 # another waiter moved it first, or its holder has it open
    now = judge(grave)
    if now is not None and now == judged:
        try:
            os.unlink(grave)
        except OSError:
            pass
        return True
    # A fresh lock made after the judging: put it back, never over a newer one.
    try:
        os.link(grave, path)
    except FileExistsError:
        pass
    except OSError:
        try:
            os.rename(grave, path)
            return False
        except OSError:
            pass
    try:
        os.unlink(grave)
    except OSError:
        pass
    return False
