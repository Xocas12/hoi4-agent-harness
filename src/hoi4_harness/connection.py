"""Whether each LLM country's game side is running, told to the person in plain words (#1071).

Live 12-27 a KaiserreduX game ran 22 game days with neither LLM connected: the conversion's
replace_path dropped llm_bridge's scripts, no ``LLMB|`` line ever reached game.log, the responders
waited for their first one the whole time, and nothing on screen said so.

A country is connected once game.log holds a mod line about it (``LLMB|v5|<kind>|...tag=GER``).
Until then:

* while the game date has not moved (the clock paused at the start, or no dated line yet):
  "connects when the clock runs";
* once the log's game date is two or more days past its first: a plain warning with what to do.

Nothing here says a country is online before its line is in the log. The game rewrites game.log
at every launch, so a log last written before the session started is the last game's and counts
for nothing; a log that shrank is a new game and is read again from its start.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import game_calendar

#: Game days without a line from a country before the person is told it is not connected.
GRACE_DAYS = 2
#: Bytes read from game.log per poll at most: a long log is caught up over a few polls.
CHUNK = 4 * 1024 * 1024
_STAMP = re.compile(rb"(?m)^\[[^\]\n]*\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})")
_TAGGED = re.compile(rb"LLMB\|v\d+\|\w+\|[^\r\n]*?\btag=([A-Z][A-Z0-9]{2})\b")

WAITING, CONNECTING, OFFLINE, ONLINE = "waiting", "connecting", "offline", "online"


@dataclass
class LogScan:
    """What game.log has said so far: the first and newest game dates, and the countries with a
    mod line. Read incrementally; :meth:`poll` returns quickly once caught up."""

    path: Path
    since: float | None = None            # wall time: a log last written before it is not this game's
    offset: int = 0
    first: str | None = None
    last: str | None = None
    seen: set[str] = field(default_factory=set)
    _tail: bytes = b""

    def _reset(self) -> None:
        self.offset, self.first, self.last, self.seen, self._tail = 0, None, None, set(), b""

    def poll(self) -> LogScan:
        try:
            stat = self.path.stat()
        except OSError:
            self._reset()
            return self
        if self.since is not None and stat.st_mtime < self.since:
            self._reset()                 # the last game's log: nothing in it is this game's
            return self
        if stat.st_size < self.offset:
            self._reset()                 # a new game rewrote it
        if stat.st_size == self.offset:
            return self
        try:
            with self.path.open("rb") as handle:
                handle.seek(self.offset)
                data = handle.read(CHUNK)
        except OSError:
            return self
        self.offset += len(data)
        data = self._tail + data
        cut = data.rfind(b"\n") + 1
        data, self._tail = data[:cut], data[cut:]
        stamps = _STAMP.findall(data)
        if stamps:
            dates = [game_calendar.iso(int(y), int(m), int(d)) for y, m, d in (stamps[0], stamps[-1])]
            self.first = self.first or dates[0]
            self.last = dates[1]
        self.seen.update(t.decode() for t in _TAGGED.findall(data))
        return self

    def days(self) -> int:
        """Game days from the log's first dated line to its newest (0 without two of them)."""
        if not self.first or not self.last:
            return 0
        try:
            return max(0, game_calendar.days_between(self.first, self.last))
        except (TypeError, ValueError):
            return 0


def state(scan: LogScan, tag: str) -> str:
    tag = tag.upper()
    if tag in scan.seen:
        return ONLINE
    days = scan.days()
    if days >= GRACE_DAYS:
        return OFFLINE
    return CONNECTING if days > 0 else WAITING


def _names(tags: list[str], name) -> str:
    shown = [name(t) for t in tags]
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]


def message(scan: LogScan, tags, name=lambda t: t) -> str | None:
    """One line for the person about the LLM countries that are not connected, or None when all
    are (or there are none). ``name``: tag to the name shown (the panel's)."""
    tags = [t.upper() for t in tags or []]
    by = {}
    for tag in tags:
        by.setdefault(state(scan, tag), []).append(tag)
    if by.get(OFFLINE):
        off = by[OFFLINE]
        who = _names(off, name)
        one = len(off) == 1
        return (f"{who} {'has' if one else 'have'} not connected after {scan.days()} game days: "
                f"the AI mod is not running in this game, so {'it' if one else 'they'} cannot see "
                "or do anything. Save, quit the game, and start play-ai again. If it happens "
                "again, run `hoi4-harness campaign-check` and send its output.")
    waiting = by.get(WAITING, []) + by.get(CONNECTING, [])
    if waiting:
        who = _names(waiting, name)
        if by.get(CONNECTING):
            return f"{who}: not connected yet; connects within a game day or two of a running clock."
        return f"{who}: connects when the clock runs."
    return None


def session_log(session_dir: Path | None) -> tuple[Path | None, list[str], float | None]:
    """``(game.log, the LLM countries, when the session started)`` from a play-ai session's
    ``session.json``; ``(None, [], None)`` without one."""
    if session_dir is None:
        return None, [], None
    try:
        row = json.loads((Path(session_dir) / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, [], None
    if not isinstance(row, dict) or not row.get("user_dir"):
        return None, [], None
    started = row.get("started") if isinstance(row.get("started"), (int, float)) else None
    ais = [str(t).upper() for t in row.get("ais") or [] if t]
    return Path(row["user_dir"]) / "logs" / "game.log", ais, started


class Watch:
    """The session's connection line, read at most every ``every`` seconds (the panel asks once
    a second; game.log is read only when it grew)."""

    def __init__(self, log: Path, tags, since: float | None = None, every: float = 5.0,
                 clock=time.monotonic):
        self.scan = LogScan(Path(log), since)
        self.tags = [t.upper() for t in tags]
        self.every, self.clock = every, clock
        self._at: float | None = None

    @classmethod
    def for_session(cls, session_dir: Path | None, **kw) -> Watch | None:
        log, ais, started = session_log(session_dir)
        return cls(log, ais, started, **kw) if log is not None and ais else None

    def line(self, name=lambda t: t) -> str | None:
        now = self.clock()
        if self._at is None or now - self._at >= self.every:
            self._at = now
            self.scan.poll()
        return message(self.scan, self.tags, name)
