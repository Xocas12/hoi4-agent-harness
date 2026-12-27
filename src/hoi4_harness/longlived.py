"""What a responder holds for good, set aside from the collector's full passes (#957).

A responder that has read its first save holds some 400,000 container objects until it ends:
the map, the names, the game's catalogues, the sight. A full pass of Python's garbage collector
walks every one of them, 0.4 s on a 1941 game, two or three times while a new save is read, and
for that long no other thread of the process runs: not the chat, not a look, not the live
channel (replay of live session A, 12-27).

``settle()`` moves what the process holds at that moment to the collector's permanent
generation (gc.freeze). A full pass then walks only what was made since, 0.03 to 0.15 s on the
same replay. Nothing is kept alive by it: an object set aside is still freed when its last
reference goes. Only a reference cycle among the objects set aside that becomes garbage later
is never found; the collection made first takes what is garbage already.
"""

from __future__ import annotations

import gc
import os
import threading

#: ``0`` (or off, no, false) leaves the collector as it is.
ENV = "HOI4_GC_SETTLE"
_OFF = ("0", "off", "no", "false")
_LOCK = threading.Lock()
#: How many objects this process set aside, once it has (None before).
settled: int | None = None


def enabled() -> bool:
    return (os.environ.get(ENV) or "1").strip().lower() not in _OFF


def settle() -> int | None:
    """Set aside what the process holds now, once per process: the number of objects set
    aside, or None when that was done before or is switched off."""
    global settled
    with _LOCK:
        if settled is not None or not enabled():
            return None
        gc.collect()                    # what is garbage now goes first: it would stay for good
        gc.freeze()
        settled = gc.get_freeze_count()
        return settled
