"""The thread guard's helpers (#604), in a module of their own so a test can import them: the
name ``conftest`` is ambiguous on the path (tests/live has one too)."""

from __future__ import annotations

import threading
import time

#: How long, in all, a test's leftover threads get to finish after it ends before they count.
THREAD_GRACE_S = 1.0


class ThreadLeftRunning(UserWarning):
    """A test ended with a harness thread of its own still running (#604)."""


def harness_thread(thread: threading.Thread) -> bool:
    """A thread running harness code: its target (or the object a bound target belongs to, or the
    Thread subclass itself) comes from hoi4_harness."""
    target = getattr(thread, "_target", None)
    owners = [type(thread), target, getattr(target, "__self__", None)]
    owners.append(type(owners[-1]))
    return any((getattr(o, "__module__", None) or "").startswith("hoi4_harness") for o in owners)


def threads_left(before: set, grace_s: float = THREAD_GRACE_S) -> list:
    """The threads started since ``before`` that are still running once ``grace_s`` has passed."""
    left = [t for t in threading.enumerate() if t not in before and t.is_alive()
            and not isinstance(t, threading._DummyThread)]       # a foreign thread; cannot be joined
    deadline = time.monotonic() + grace_s
    for thread in left:
        thread.join(max(0.0, deadline - time.monotonic()))
    return [t for t in left if t.is_alive()]
