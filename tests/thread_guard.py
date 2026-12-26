"""The thread guard's helpers (#604), in a module of their own so a test can import them: the
name ``conftest`` is ambiguous on the path (tests/live has one too)."""

from __future__ import annotations

import threading
import time

#: How long, in all, a test's leftover threads get to finish after it ends before they count.
THREAD_GRACE_S = 1.0


def _harness(obj, depth: int = 0) -> bool:
    """Whether ``obj`` is harness code: a function or class from hoi4_harness, a bound method of
    a harness object, or a wrapper around one (#686): a ``functools.partial`` (its ``func`` and
    arguments), a closure whose cells hold one (``lambda: fn()`` over a harness object), or a
    function whose code names a harness global."""
    import functools

    if obj is None or depth > 3:
        return False
    if (getattr(obj, "__module__", None) or "").startswith("hoi4_harness"):
        return True
    if (getattr(type(obj), "__module__", None) or "").startswith("hoi4_harness"):
        return True
    owner = getattr(obj, "__self__", None)
    if owner is not None and owner is not obj and _harness(owner, depth + 1):
        return True
    if isinstance(obj, functools.partial):
        return any(_harness(x, depth + 1) for x in (obj.func, *obj.args, *obj.keywords.values()))
    code, cells = getattr(obj, "__code__", None), getattr(obj, "__closure__", None) or ()
    if code is not None:
        for cell in cells:
            try:
                if _harness(cell.cell_contents, depth + 1):
                    return True
            except ValueError:               # an empty cell
                continue
        names = set(code.co_names)
        glob = getattr(obj, "__globals__", {}) or {}
        if any(_harness(glob.get(n), depth + 1) for n in names if n in glob):
            return True
    return False


def harness_thread(thread: threading.Thread) -> bool:
    """A thread running harness code: its target (or the object a bound target belongs to, or the
    Thread subclass itself) comes from hoi4_harness, through a partial, a lambda or a Timer's
    ``function`` too, or its arguments hold a harness callable (#686)."""
    if (getattr(type(thread), "__module__", None) or "").startswith("hoi4_harness"):
        return True
    target = getattr(thread, "_target", None)
    if isinstance(thread, threading.Timer):
        target = thread.function
        extra = (*thread.args, *thread.kwargs.values())
    else:
        extra = (*(getattr(thread, "_args", ()) or ()), *(getattr(thread, "_kwargs", {}) or {}).values())
    return _harness(target) or any(callable(x) and _harness(x) for x in extra)


def threads_left(before: set, grace_s: float = THREAD_GRACE_S) -> list:
    """The threads started since ``before`` that are still running once ``grace_s`` has passed."""
    left = [t for t in threading.enumerate() if t not in before and t.is_alive()
            and not isinstance(t, threading._DummyThread)]       # a foreign thread; cannot be joined
    deadline = time.monotonic() + grace_s
    for thread in left:
        thread.join(max(0.0, deadline - time.monotonic()))
    return [t for t in left if t.is_alive()]


def _names(threads) -> str:
    return ", ".join(f"{t.name} ({getattr(t, 'function', None) or getattr(t, '_target', None)!r})"
                     for t in threads)


def complaint(nodeid: str, left: list) -> str | None:
    """Why the test ``nodeid`` fails for the threads ``left`` running after it, or None. A
    non-daemon thread would hold the process open at exit; a daemon thread running harness code
    runs on into the next tests (#604, #607). Other daemon threads (a library's pool) pass."""
    blocking = [t for t in left if not t.daemon]
    if blocking:
        return (f"{nodeid} left non-daemon threads running: {_names(blocking)}; "
                "stop or join them in the test's teardown")
    harness = [t for t in left if harness_thread(t)]
    if harness:
        return (f"{nodeid} left harness threads running: {_names(harness)}; "
                "stop them in the test's teardown")
    return None
