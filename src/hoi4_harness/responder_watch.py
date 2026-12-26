"""The responders' watchdog: play-ai notices an AI country's chat responder that exits, says so in
its console with the exit code and the responder's last lines, and starts it again with the same
command line and environment, after a backoff and at most MAX_RESTARTS times in a row. Only when it
gives up does the chat panel get a line, in the alert strip (chat.AlertFeed), as a status line:
never a chat message from the country.

Rehearsal 8 (12-25): GER's responder was stopped by hand and nothing noticed; a crash would have
left the chat silent with nothing said anywhere.

A deliberate stop is not restarted: write the file STOP_FILE (``responder.stop``) into the
country's run folder (``<matchup>/<tag>/responder.stop``) before stopping the process, as the
scope probe in docs/live-channel.md does. play-ai deletes the file when it starts the responders.

A worker is anything with ``poll() -> exit code or None while it runs``: a ``subprocess.Popen``
(what play-ai starts) or a ThreadWorker (a responder run on a thread in this process)."""

from __future__ import annotations

import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

#: The file that marks a responder's stop as deliberate (in its run folder).
STOP_FILE = "responder.stop"
#: The file play-ai's finish() writes to ask a responder to stop by itself (#679): its tick loop
#: sees it within half a second and runs close() (the clock hold released) before it exits.
QUIT_FILE = "responder.quit"
#: Seconds before restart 1, 2 and 3; after the last one fails, the watchdog gives up.
BACKOFF_S = (5.0, 30.0, 120.0)
MAX_RESTARTS = len(BACKOFF_S)
#: A restarted responder that has run this long has its restart count reset.
STABLE_S = 1800.0
#: The responder's lines shown when it exits.
TAIL_LINES = 8


class Worker(Protocol):
    def poll(self) -> int | None: ...


class ThreadWorker:
    """A responder run on a thread of this process, with Popen's ``poll``: None while it runs,
    then its exit code (the target's int return, SystemExit's code, 1 on an exception, else 0).
    ``error`` holds the traceback of an exception, for the exit report."""

    def __init__(self, target: Callable[[], object], name: str = "responder"):
        self.returncode: int | None = None
        self.error = ""
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(target,), name=name, daemon=True)
        self._thread.start()

    def _run(self, target: Callable[[], object]) -> None:
        code = 0
        try:
            result = target()
            code = result if isinstance(result, int) and not isinstance(result, bool) else 0
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        except BaseException:  # noqa: BLE001 - a crash is an exit code here, like a process's
            self.error = traceback.format_exc()
            code = 1
        self.returncode = code
        self._done.set()

    def poll(self) -> int | None:
        return self.returncode if self._done.is_set() else None

    def tail(self, lines: int = TAIL_LINES) -> str:
        return "\n".join(self.error.strip().splitlines()[-lines:])


@dataclass
class Watched:
    tag: str
    worker: Worker
    start: Callable[[], Worker]
    stop_file: Path
    tail: Callable[[], str]
    where: str = ""
    started_at: float = 0.0
    restarts: int = 0
    due: float | None = None
    done: bool = False
    last_code: object = None


class ResponderWatch:
    """``check()`` once per poll of play-ai's wait loop. ``out``: the play-ai console. ``alerts``:
    the session's chat.AlertFeed (the panel's alert strip), told only when a responder cannot be
    restarted."""

    def __init__(self, out: Callable[[str], None], clock: Callable[[], float], alerts=None,
                 backoff: tuple[float, ...] = BACKOFF_S, stable_s: float = STABLE_S):
        self.out, self.clock, self.alerts = out, clock, alerts
        self.backoff, self.stable_s = tuple(backoff), stable_s
        self.watched: dict[str, Watched] = {}

    def add(self, tag: str, worker: Worker, start: Callable[[], Worker], stop_file: Path,
            tail: Callable[[], str] = lambda: "", where: str = "") -> Watched:
        item = Watched(tag, worker, start, Path(stop_file), tail, where, started_at=self.clock())
        self.watched[tag] = item
        return item

    def _deliberate(self, item: Watched, code) -> bool:
        if not item.stop_file.exists():
            return False
        self.out(f"{item.tag}'s chat responder stopped (exit code {code}); {item.stop_file} marks "
                 "the stop as deliberate, so it is not restarted.")
        item.done = True
        return True

    def check(self) -> None:
        now = self.clock()
        for item in self.watched.values():
            if item.done:
                continue
            if item.due is not None:
                if now >= item.due and not self._deliberate(item, item.last_code):
                    self._restart(item, now)
                continue
            code = item.worker.poll()
            if code is None:
                if item.restarts and now - item.started_at >= self.stable_s:
                    item.restarts = 0
                continue
            if self._deliberate(item, code):
                continue
            self._exited(item, code, now, self._tail(item))

    def _tail(self, item: Watched) -> str:
        try:
            text = item.tail() or ""
        except Exception as exc:  # noqa: BLE001 - the report goes out without the lines
            text = f"(could not read its output: {exc})"
        lines = text.strip().splitlines()[-TAIL_LINES:]
        return "\n".join(lines) or "(no output)"

    def _exited(self, item: Watched, code, now: float, tail: str) -> None:
        item.last_code = code
        where = f" ({item.where})" if item.where else ""
        if item.restarts >= len(self.backoff):
            self._give_up(item, code, tail, where)
            return
        delay = self.backoff[item.restarts]
        item.due = now + delay
        self.out(f"{item.tag}'s chat responder exited (exit code {code}). Restarting it in "
                 f"{delay:.0f} s (restart {item.restarts + 1} of {len(self.backoff)}). "
                 f"Its last lines{where}:\n{tail}")

    def _restart(self, item: Watched, now: float) -> None:
        item.due = None
        item.restarts += 1
        try:
            item.worker = item.start()
        except Exception as exc:  # noqa: BLE001 - a failed start counts as an exit
            self._exited(item, f"none: it could not be started: {type(exc).__name__}: {exc}", now,
                         "(no output)")
            return
        item.started_at = now
        self.out(f"{item.tag}'s chat responder restarted (restart {item.restarts} of "
                 f"{len(self.backoff)}).")

    def _give_up(self, item: Watched, code, tail: str, where: str) -> None:
        item.done = True
        self.out(f"{item.tag}'s chat responder exited (exit code {code}) and was restarted "
                 f"{item.restarts} times; it is not restarted again, and {item.tag} will not answer "
                 f"the chat. Its last lines{where}:\n{tail}")
        if self.alerts is None:
            return
        try:
            self.alerts.push(item.tag, "responder", f"{item.tag}'s chat responder stopped and could "
                             f"not be restarted: {item.tag} will not answer the chat.",
                             severity="warn", audience="person", key=f"responder-down-{item.tag}")
        except Exception as exc:  # noqa: BLE001 - the console line above already said it
            self.out(f"(the chat panel could not be told: {exc})")
