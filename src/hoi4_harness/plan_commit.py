"""The plan files for the next launch, written off the plan turn's clock (#595).

While the game runs, a revised plan reaches the game through the live channel (the queue, the
live rules); the compiled plan files (focus trees, event weights, ai_strategy, the live domain
files) are read only at the next launch. Compiling and installing them took 13 to 40 s a turn on
the rehearsal 9 plan (compile 13-17 s, install 16 s, live files 8-9 s, replayed on this PC), and the
plan turn waited for it between ``decided`` and ``applied`` with the game held at speed 1.

:class:`Committer` does that work in its own thread. ``submit(plan)`` returns at once; the newest
plan submitted is the one written (a plan submitted while another is being written replaces any
that waits). ``flush`` waits until nothing is pending (the responder calls it when it closes, so
the next launch reads the last plan). What a compile left out comes back once, from
``take_refused``, for the next turn to report.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable


class Committer:
    """One background writer for one country's plan files. ``work(plan) -> list[str]`` compiles,
    installs and saves ``plan`` and returns what it left out."""

    def __init__(self, work: Callable[[dict], list[str]], *, log: Callable[[str], None] | None = None,
                 name: str = "plan-commit"):
        self._work = work
        self._log = log or (lambda message: None)
        self._name = name
        self._cond = threading.Condition()
        self._pending: dict | None = None
        self._busy = False
        self._refused: list[str] = []
        self._thread: threading.Thread | None = None
        self._closed = False
        #: (wall seconds, plans skipped because a newer one replaced them) of the last write.
        self.last_s: float | None = None
        self.replaced = 0
        self.written = 0

    def submit(self, plan: dict) -> None:
        with self._cond:
            if self._closed:
                # after close nothing runs in the background: written here, as before #595
                self._write_inline(plan)
                return
            if self._pending is not None:
                self.replaced += 1
            self._pending = plan
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True, name=self._name)
                self._thread.start()
            self._cond.notify_all()

    def pending(self) -> bool:
        with self._cond:
            return self._pending is not None or self._busy

    def _run(self) -> None:
        while True:
            with self._cond:
                if self._pending is None:
                    self._thread = None
                    self._cond.notify_all()
                    return
                plan, self._pending = self._pending, None
                self._busy = True
            started = time.monotonic()
            refused: list[str] = []
            try:
                refused = self._call(plan)
            finally:
                with self._cond:
                    self._busy = False
                    self.last_s = time.monotonic() - started
                    self.written += 1
                    self._refused += [r for r in refused if r not in self._refused]
                    self._cond.notify_all()

    def _call(self, plan: dict) -> list[str]:
        try:
            return list(self._work(plan) or [])
        except Exception as exc:  # noqa: BLE001 - a failed write is told, the next one retries
            self._log(f"plan files not written: {type(exc).__name__}: {exc}")
            return []

    def _write_inline(self, plan: dict) -> None:
        """Write ``plan`` in the calling thread; the condition is held on entry and on return."""
        self._busy = True
        self._cond.release()
        try:
            refused = self._call(plan)
        finally:
            self._cond.acquire()
            self._busy = False
            self.written += 1
            self._cond.notify_all()
        self._refused += [r for r in refused if r not in self._refused]

    def flush(self, timeout: float | None = None) -> bool:
        """Wait until every submitted plan is written; False when ``timeout`` ran out first."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while self._pending is not None or self._busy:
                if self._pending is not None and (self._thread is None or not self._thread.is_alive()):
                    # nothing runs it (closed, or the thread died): write it here
                    plan, self._pending = self._pending, None
                    self._write_inline(plan)
                    continue
                left = None if deadline is None else deadline - time.monotonic()
                if left is not None and left <= 0:
                    return False
                self._cond.wait(left)
        return True

    def close(self, timeout: float | None = 300.0) -> bool:
        ok = self.flush(timeout)
        with self._cond:
            self._closed = True
        return ok

    def refused(self) -> list[str]:
        """What compiles left out and no turn has been shown yet (see :meth:`shown`)."""
        with self._cond:
            return list(self._refused)

    def shown(self, refused) -> None:
        """A turn that finished showed ``refused``: they are not shown again."""
        with self._cond:
            self._refused = [r for r in self._refused if r not in set(refused)]
