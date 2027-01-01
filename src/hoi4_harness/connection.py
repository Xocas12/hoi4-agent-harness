"""Whether each LLM country's game side is running, told to the person in plain words (#1071).

Live 12-27 a KaiserreduX game ran 22 game days with neither LLM connected: the conversion's
replace_path dropped llm_bridge's scripts, no ``LLMB|`` line ever reached game.log, the responders
waited for their first one the whole time, and nothing on screen said so.

A country is connected when the mod writes for it (``LLMB|v5|<kind>|...tag=GER`` in game.log)
and, in a session with the live channel, when that channel is ready (its ``memchannel.jsonl``).
In P0 (12-27) KaiserreduX's RUS had 274 mod lines and its channel never attached: a mod line alone
said nothing was wrong while the LLM could not act. The two failures are told apart:

* no mod line: "connects when the clock runs" while the game date has not moved; once the log's
  date is two or more game days past its first, "the AI mod is not running" (a restart helps);
* mod lines but no channel: nothing alarming during the first locate (it takes minutes in a big
  game); after a failed locate, "its plan runs, its new orders cannot reach the game yet, still
  trying"; after STUCK_AFTER failed locates, "cannot give new orders" and what to do; a channel
  that was ready and is not now, "lost its link, reconnecting". The plan the mod runs is said
  to still run, since it does.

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
#: Loading writes its history lines at 1936.1.1 whatever the save's date, then this marker; a game
#: loaded later in the same log writes it again. Days count from the newest one (#1387).
_HISTORY = re.compile(rb"(?m)^\[[^\]\n]*\]\[[^\]\n]*\]: Executing History from [^\n]*\n")
_LAUNCH = b"[[ Launching SINGLEPLAYER-game ]]"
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
        at = data.rfind(_LAUNCH)
        if at >= 0:
            self.first = self.last = None
        stamps = _STAMP.findall(_HISTORY.sub(b"", data[max(at, 0):]))
        if stamps:
            dates = [game_calendar.iso(int(y), int(m), int(d)) for y, m, d in (stamps[0], stamps[-1])]
            self.first = self.first or dates[0]
            self.last = dates[1]
        self.seen.update(t.decode() for t in _TAGGED.findall(data))
        return self

    def days(self) -> int:
        """Game days from the loaded game's first dated line to its newest (0 without two)."""
        if not self.first or not self.last:
            return 0
        try:
            return max(0, game_calendar.days_between(self.first, self.last))
        except (TypeError, ValueError):
            return 0


#: The live channel's failed locates (backoffs) since it was last ready before the person is told
#: the country cannot give new orders. One locate of a big game takes one to two minutes; the
#: retries back off 10, 20, 40 ... seconds.
STUCK_AFTER = 3
#: A channel in one of these is working; in the others it is on its way or failing.
_UP = ("ready", "paused")
STARTING, TRYING, LOST, STUCK = "starting", "trying", "lost", "stuck"


@dataclass
class ChannelLog:
    """One country's live channel, from ``<session>/<tag>/memchannel.jsonl`` (the responder's
    journal): its newest state, whether it was ever ready, and its failed locates since then.
    ``exists`` False: no journal yet."""

    path: Path
    since: float | None = None
    offset: int = 0
    state: str | None = None
    ready_ever: bool = False
    fails: int = 0
    exists: bool = False
    _tail: bytes = b""

    def poll(self) -> ChannelLog:
        try:
            stat = self.path.stat()
        except OSError:
            return self
        if not self.exists:
            self.exists = True
            if self.since is not None and stat.st_mtime < self.since:
                self.offset = stat.st_size          # the last launch's journal: only what follows
        if stat.st_size < self.offset:
            self.offset, self._tail = 0, b""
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
        for raw in data.splitlines():
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(row, dict):
                continue
            kind = row.get("kind")
            if kind == "ready":
                self.state, self.ready_ever, self.fails = "ready", True, 0
            elif kind == "state" and isinstance(row.get("state"), str):
                self.state = row["state"]
                if self.state in _UP:
                    self.ready_ever, self.fails = True, 0
                elif self.state == "backoff":
                    self.fails += 1
                elif self.state == "waiting" and row.get("was") == "detached" and not self.ready_ever:
                    self.fails = 0                  # a new launch, before any game
        return self


def channel_state(channel: ChannelLog | None) -> str:
    """ONLINE, STARTING (a first locate or its checks, the normal attach), TRYING (failed
    locates, fewer than STUCK_AFTER), LOST (it was ready and is not now) or STUCK."""
    if channel is None:
        return ONLINE                               # no live channel in this session: the mod is all
    if channel.state in _UP:
        return ONLINE
    if channel.fails >= STUCK_AFTER:
        return STUCK
    if channel.ready_ever:
        return LOST
    return TRYING if channel.fails else STARTING


def state(scan: LogScan, tag: str, channel: ChannelLog | None = None) -> str:
    """The country's connection: the mod writing for it (its LLMB lines in game.log), then its
    live channel when the session has one. Connected only when both hold."""
    tag = tag.upper()
    if tag in scan.seen:
        return channel_state(channel)
    days = scan.days()
    if days >= GRACE_DAYS:
        return OFFLINE
    return CONNECTING if days > 0 else WAITING


def _names(tags: list[str], name) -> str:
    shown = [name(t) for t in tags]
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]


def _say(kind: str, who: str, one: bool, scan: LogScan, fails: int) -> str:
    has, it, its = ("has", "it", "its") if one else ("have", "they", "their")
    if kind == OFFLINE:
        return (f"{who} {has} not connected after {scan.days()} game days: the AI mod is not "
                f"running in this game, so {it} cannot see or do anything. Save, quit the game, "
                "and start play-ai again. If it happens again, run `hoi4-harness campaign-check` "
                "and send its output.")
    if kind == STUCK:
        return (f"{who} cannot give new orders: the harness failed {fails} times to reach the "
                f"game. {its.capitalize()} plan still runs in the game. Save, quit the game, and "
                "start play-ai again. If it happens again, run `hoi4-harness campaign-check` and "
                "send its output.")
    if kind == LOST:
        return (f"{who} lost {its} link to the game and the harness is reconnecting. {its.capitalize()} "
                "plan still runs; new orders wait until the link is back.")
    if kind == TRYING:
        return (f"{who}: the AI mod runs and {its} plan runs in the game, but {its} new orders "
                "cannot reach the game yet. The harness is still trying.")
    if kind == STARTING:
        return f"{who}: connecting to the game (the first time takes a few minutes)."
    if kind == CONNECTING:
        return f"{who}: not connected yet; connects within a game day or two of a running clock."
    return f"{who}: connects when the clock runs."


#: Most serious first: one sentence per kind, in this order.
_ORDER = (OFFLINE, STUCK, LOST, TRYING, CONNECTING, WAITING, STARTING)


def message(scan: LogScan, tags, name=lambda t: t, channels: dict | None = None) -> str | None:
    """A line for the person about the LLM countries that cannot act yet, or None when every one
    can. ``name``: tag to the name shown (the panel's). ``channels``: tag to ChannelLog for a
    session with a live channel (None: the mod alone)."""
    tags = [t.upper() for t in tags or []]
    by: dict[str, list[str]] = {}
    for tag in tags:
        channel = channels.get(tag) if channels is not None else None
        by.setdefault(state(scan, tag, channel), []).append(tag)
    parts = []
    for kind in _ORDER:
        group = by.get(kind)
        if group:
            fails = max((channels[t].fails for t in group if channels and channels.get(t)), default=0)
            parts.append(_say(kind, _names(group, name), len(group) == 1, scan, fails))
    return " ".join(parts) or None


def session_log(session_dir: Path | None):
    """``(game.log, the LLM countries, when the session started, whether it runs the live channel)``
    from a play-ai session's ``session.json``; ``(None, [], None, None)`` without one. The live
    channel flag is None for a session written before it was recorded."""
    if session_dir is None:
        return None, [], None, None
    try:
        row = json.loads((Path(session_dir) / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, [], None, None
    if not isinstance(row, dict) or not row.get("user_dir"):
        return None, [], None, None
    started = row.get("started") if isinstance(row.get("started"), (int, float)) else None
    ais = [str(t).upper() for t in row.get("ais") or [] if t]
    live = row.get("live_channel")
    return (Path(row["user_dir"]) / "logs" / "game.log", ais, started,
            live if isinstance(live, bool) else None)


class Watch:
    """The session's connection line, read at most every ``every`` seconds (the panel asks once
    a second; game.log and the channel journals are read only when they grew).

    ``live``: the session runs the live channel (True: a country is connected only once its
    channel is ready), not (False: the mod's lines are enough), or unknown (None: a country's
    channel counts once its journal exists)."""

    def __init__(self, log: Path, tags, since: float | None = None, every: float = 5.0,
                 clock=time.monotonic, session_dir: Path | None = None, live: bool | None = None):
        self.scan = LogScan(Path(log), since)
        self.tags = [t.upper() for t in tags]
        self.every, self.clock = every, clock
        self.live = live
        self.channels = {t: ChannelLog(Path(session_dir) / t.lower() / "memchannel.jsonl", since)
                         for t in self.tags} if session_dir is not None and live is not False else {}
        self._at: float | None = None

    @classmethod
    def for_session(cls, session_dir: Path | None, **kw) -> Watch | None:
        log, ais, started, live = session_log(session_dir)
        if log is None or not ais:
            return None
        return cls(log, ais, started, session_dir=session_dir, live=live, **kw)

    def _channels(self) -> dict | None:
        if not self.channels:
            return None
        if self.live:
            return self.channels
        return {t: c for t, c in self.channels.items() if c.exists}

    def line(self, name=lambda t: t) -> str | None:
        now = self.clock()
        if self._at is None or now - self._at >= self.every:
            self._at = now
            self.scan.poll()
            for channel in self.channels.values():
                channel.poll()
        return message(self.scan, self.tags, name, self._channels())
