"""The fast perception path: game.log line -> alert in tens of milliseconds, at any game speed.

At speed 5 the game runs 7-16 game hours a wall second (docs/perception.md has the numbers), so
the responder's 2-second tick was 14-32 game hours late before it read a line, and a chat turn
(up to 25 s) held every wake behind it: a lost core state reached the model a game day or more
after it fell. This module is the part that must keep up with the game:

* :class:`LogTail` reads only the bytes game.log grew by since the last read (never a re-scan),
  keeps a line still being written for the next read, starts over on a new or shrunk log, and
  hands on only the mod's lines (``LLMB|v``), as bytes.
* :class:`Perception` classifies one *batch* (everything one read found) at a time, coalesces
  what belongs together (twelve ``ctl`` lines of one encirclement are one alert listing twelve
  states, not twelve wakes), and files every alert into one of three priority **lanes**:
  ``urgent`` (a war on us, a capitulation on our side, a lost core state, a landing or a drop
  on us, a nuke), ``wake`` (other states lost or taken, relations), ``note``. The lanes are
  bounded; an alert that does not fit is dropped *and counted* (``stats.dropped``), and the next
  alert taken says how many went, so nothing is lost silently. Urgent alerts are never dropped:
  past the bound they are merged into one summary alert.
* :class:`Situation` keeps, per reader ("chat", "plan"), what changed since that reader last
  looked, measured in game hours: states lost and taken, wars, capitulations, landings and the
  own top-bar numbers then and now. It is a few hundred characters and is rebuilt on every
  batch, so the model's wake prompt starts from it instead of re-reading the whole tree.
* :class:`TierDiff` sends a persistent model session only the sections of tier A that changed
  since the last prompt it got (the session still holds the rest), and the whole text again
  whenever the session was restarted.

A thread (:meth:`Perception.start`) polls every ``POLL_S`` (25 ms) and sets ``wakeup`` when
something reaches the wake or urgent lane; the responder's consumer thread takes the lanes in
priority order and queues the plan job at once, whatever the chat turn is doing.

Fog: this reads what every player of that country sees: its own exact numbers (the ``state``
and ``army`` lines), map control (``ctl``, the political map), and events that name countries
(``evt``). Of the ``war`` line it reads who the enemy is and whether it shares a front (the war
ledger, war_ledger.py, #371); the enemy division count and the ``intelb`` buckets are foreign
numbers and are never read here; they stay with the tree, which bands them through fog.py. Of the
``div`` lines (the front picture) it reads which states are on the line and who holds them, and
whether an enemy division stands in a state this country controls (#515): units in one's own
territory are always on the map. The enemy counts across the line are not read.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import game_calendar, nuclear
from .alerts import NOTE, URGENT, WAKE, Alert
from .war_ledger import WAR_SIDES, WarLedger
from .world_news import CAPITULATED, WorldNews

#: Seconds between two reads of game.log by the perception thread. One game hour at the fastest
#: speed 5 measured is 62 ms (16 game hours a second), so a read every 25 ms keeps the line ->
#: alert lag well under an hour of game time.
POLL_S = 0.025
#: Wall seconds between two writes of the game date (``date_sink``, game_date.json, #368).
DATE_WRITE_S = 1.0
#: Bytes read per step, so a huge backlog (the first read of a long log) stays bounded in memory.
CHUNK = 4 << 20
#: How much of the log's start identifies it (a new game.log has a different head).
HEAD_BYTES = 256
#: The lanes, most urgent first.
LANES = ("urgent", "wake", "note")
#: How many alerts each lane holds before it drops (and counts) the oldest.
LANE_BOUND = {"urgent": 64, "wake": 256, "note": 256}
#: States named in one coalesced alert; the rest are counted.
STATES_NAMED = 12
#: Changes the situation keeps per reader (the oldest go first, counted).
SITUATION_KEPT = 400

#: evt kinds (adapters/logtail.EVENT_CODES; the mod's llm_bridge_on_actions.txt).
WAR_DECLARED, CAPITULATION, CORE_LOST = "1", "2", "27"
#: How long a kind=27 that ended a batch waits for its ctl line when no new line comes (s).
CORE_HOLD_S = 0.5
ENEMY_LANDING, ENEMY_PARADROP, NUKE = "30", "32", "36"
#: Game days a front-picture alert (#515) is not repeated for the same state or country.
FRONT_QUIET_DAYS = 30
#: Game days a country must be off the line before its return counts as a new front.
FRONT_GONE_DAYS = 90
#: Who enters a war, annexes, puppets, joins a faction (with ``other`` the far side).
RELATION_KINDS = frozenset({"21", "23", "24", "25"})
JUSTIFYING = "22"
#: Game days without a pulse after which a pair's justification is told again (#835).
JUSTIFY_QUIET_DAYS = 30
#: Game days a relation given to or by us (access, lend-lease, a guarantee) must be gone before
#: its return wakes the model again (#844).
RELATION_QUIET_DAYS = 90
#: Requests touching a harness country (#844): a faction offer, a call to arms answered.
FACTION_OFFER, CALL_ANSWERED = "60", "61"
#: How the LLM's country answers another's requests: the game's AI does, and these lean it (#844).
ANSWERS_FOR_YOU = ("your country's AI answers {x}'s requests for you (military access, docking, "
                   "air bases, calls to arms): lean it with set_ai_directive accept_requests or "
                   "refuse_requests, target {x}")
#: Lines for the world feed (world_news.py) and the ledger's wars between others.
_WORLD_KINDS = (b"declare", b"event", b"diplo", b"happen")  # happen: event_lines.py
#: The map's ownership readings and control changes, for the world feed's transfers (#494).
_MAP_KINDS = (b"own", b"ownbegin", b"ownend")
#: The state line's numbers the situation follows (own numbers only: no fog question).
TRACKED = (("pp", "political power", "{:.0f}"), ("stab", "stability", "{:.0f}%"),
           ("ws", "war support", "{:.0f}%"),
           # #517: the top bar's figure (mpf_k, has_manpower) and the pool it is taken from (mp_k)
           ("mpf_k", "manpower (free, as on the top bar)", "{:,.0f}k"),
           ("mp_k", "manpower pool", "{:,.0f}k"), ("cstates", "states controlled", "{:.0f}"),
           # #818: the top bar's nuclear bombs, followed once the country has had one (a 0 in
           # every 1936 situation is noise).
           ("nukes", "nuclear bombs", "{:.0f}"))


def game_hour(stamp: tuple | None) -> int | None:
    """(year, month, day, hour) -> hours since year 1, for differences in game hours."""
    if stamp is None:
        return None
    try:
        return game_calendar.ymd_number(stamp[0], stamp[1], stamp[2]) * 24 + stamp[3]
    except (ValueError, IndexError):
        return None


def stamp_text(stamp: tuple | None) -> str:
    if stamp is None:
        return "?"
    y, m, d, h = stamp
    return f"{y:04d}-{m:02d}-{d:02d} {h:02d}:00"


def _stamp(raw: bytes) -> tuple | None:
    """The engine's ``[HH:MM:SS][Y.M.D.H]`` prefix, read without a regex (this runs per line)."""
    if not raw.startswith(b"["):
        return None
    start = raw.find(b"][", 1)
    end = raw.find(b"]", start + 2) if start > 0 else -1
    if end < 0:
        return None
    parts = raw[start + 2:end].split(b".")
    if len(parts) != 4:
        return None
    try:
        return tuple(int(p) for p in parts)
    except ValueError:
        return None


def _fields(raw: bytes, start: int) -> dict[str, str]:
    out: dict[str, str] = {}
    for chunk in raw[start:].decode("utf-8", "replace").rstrip("\r").split("|"):
        key, sep, value = chunk.partition("=")
        if sep and not value.startswith("["):        # an unexpanded token is unread, never zero
            out[key] = value.strip()
    return out


# --- reading ---------------------------------------------------------------------------------------


def open_shared(path: Path):
    """``path`` opened for reading in binary, unbuffered, never in the writer's way: on Windows
    with FILE_SHARE_READ | WRITE | DELETE, so the game can still truncate, replace or delete its
    log while the handle is held (Python's own open() does not share delete)."""
    if sys.platform != "win32":
        return open(path, "rb", buffering=0)  # noqa: SIM115 - held by LogTail, closed there
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                       wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    generic_read, share_all, open_existing, normal = 0x80000000, 0x7, 3, 0x80
    handle = create(str(path), generic_read, share_all, None, open_existing, normal, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise OSError(ctypes.get_last_error(), "CreateFileW failed", str(path))
    fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    return os.fdopen(fd, "rb", buffering=0)


class LogTail:
    """The mod's lines game.log gained since the last read, as bytes, oldest first.

    Reads only the new bytes; a partial last line waits for the next read; a log that shrank,
    was replaced (another file at the path) or whose head changed (the game restarted) is read
    again from its start. The handle stays open between reads: opening a file another process
    is writing costs about 10 ms on Windows (the virus scanner looks at it again each time),
    reading from a held handle about 0.1 ms. It is opened sharing delete, so it never blocks
    the game (:func:`open_shared`)."""

    def __init__(self, path: Path, from_end: bool = True):
        self.path = Path(path)
        self._fh = None
        self._ident: tuple | None = None
        self._offset = 0
        self._rest = b""
        self._head = b""
        self.bytes_read = 0
        self.lines_read = 0
        self.restarts = 0
        if from_end:
            try:
                self._open()
                self._offset = os.fstat(self._fh.fileno()).st_size
            except OSError:
                self.close()

    def _open(self) -> None:
        self.close()
        self._fh = open_shared(self.path)
        st = os.fstat(self._fh.fileno())
        self._ident = (st.st_dev, st.st_ino)
        self._head = self._fh.read(HEAD_BYTES)

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
        self._fh = None

    def read(self) -> list[bytes]:
        try:
            st = os.stat(self.path)
        except OSError:
            self.close()                  # gone: the next file at the path is a new log
            return []
        try:
            if self._fh is None or (st.st_dev, st.st_ino) != self._ident:
                known = self._fh is not None or bool(self._head)
                self._open()
                if known:                 # another file at the path: a new log, from its start
                    self._offset, self._rest = 0, b""
                    self.restarts += 1
            size = st.st_size
            if size == self._offset:
                return []
            self._fh.seek(0)
            head = self._fh.read(HEAD_BYTES)
            if size < self._offset or (self._head and not head.startswith(self._head)):
                self._offset, self._rest = 0, b""        # truncated or rewritten in place
                self.restarts += 1
            self._head = head
            self._fh.seek(self._offset)
            out: list[bytes] = []
            while self._offset < size:
                data = self._fh.read(min(CHUNK, size - self._offset))
                if not data:
                    break
                self._offset += len(data)
                self.bytes_read += len(data)
                data = self._rest + data
                *lines, self._rest = data.split(b"\n")
                self.lines_read += len(lines)
                out += [line for line in lines if b"LLMB|v" in line]
            return out
        except OSError:
            self.close()
            return []


# --- the lanes ---------------------------------------------------------------------------------------


@dataclass
class Stats:
    batches: int = 0
    lines: int = 0
    alerts: dict = field(default_factory=lambda: dict.fromkeys(LANES, 0))
    dropped: dict = field(default_factory=lambda: dict.fromkeys(LANES, 0))
    merged_urgent: int = 0
    #: Wall seconds spent classifying, and the longest single batch.
    busy_s: float = 0.0
    worst_batch_s: float = 0.0


class Lanes:
    """Three bounded queues, taken most urgent first. Full: the oldest alert of that lane goes
    and is counted; the count is reported with the next take, so a drop is never silent. The
    urgent lane never drops: past its bound the overflow becomes one summary alert."""

    def __init__(self, bound: dict | None = None, stats: Stats | None = None):
        self.bound = dict(bound or LANE_BOUND)
        self.stats = stats or Stats()
        self._q: dict[str, deque] = {lane: deque() for lane in LANES}
        self._unreported = dict.fromkeys(LANES, 0)
        self._lock = threading.Lock()

    def put(self, lane: str, alert: Alert) -> None:
        with self._lock:
            q = self._q[lane]
            self.stats.alerts[lane] += 1
            if len(q) < self.bound[lane]:
                q.append(alert)
                return
            if lane == "urgent":
                last = q[-1]
                self.stats.merged_urgent += 1
                text = last.text if last.key.startswith("merged|") else f"{last.text}; and more"
                q[-1] = Alert(last.kind, URGENT, last.tag, text, alert.game_date,
                              "merged|" + (last.key.split("|", 1)[-1] if last.key.startswith("merged|")
                                           else last.ident), own=last.own or alert.own)
                return
            q.popleft()
            q.append(alert)
            self.stats.dropped[lane] += 1
            self._unreported[lane] += 1

    def take(self, minimum: int = WAKE) -> list[Alert]:
        """Every queued alert at ``minimum`` severity or more, most urgent first; lanes below the
        minimum stay queued. Drops since the last take come first, as a note of their own."""
        with self._lock:
            out: list[Alert] = []
            for lane in LANES:
                q = self._q[lane]
                if q and q[0].severity >= minimum:
                    out += list(q)
                    q.clear()
            lost = {lane: n for lane, n in self._unreported.items() if n}
            self._unreported = dict.fromkeys(LANES, 0)
        if lost:
            text = ("perception dropped " + ", ".join(f"{n} {lane} alert(s)" for lane, n in lost.items())
                    + " (lane full: the game ran faster than they were taken); the situation lists them")
            out.insert(0, Alert("perception_dropped", NOTE, "", text, out[0].game_date if out else "",
                                "perception_dropped"))
        return out

    def pending(self) -> dict[str, int]:
        with self._lock:
            return {lane: len(q) for lane, q in self._q.items()}


# --- the situation since a reader's last look -----------------------------------------------------------


@dataclass
class _Mark:
    hour: int | None
    stamp: tuple | None
    numbers: dict
    n: int


class Situation:
    """What changed since each reader last looked, from the same batches as the alerts."""

    def __init__(self, tag: str):
        self.tag = tag
        self.changes: deque[tuple[int, tuple | None, str, str]] = deque(maxlen=SITUATION_KEPT)
        self._n = 0
        self.stamp: tuple | None = None
        self.numbers: dict[str, float] = {}
        self.marks: dict[str, _Mark] = {}

    def add(self, stamp: tuple | None, kind: str, text: str) -> None:
        self._n += 1
        self.changes.append((self._n, stamp, kind, text))

    def point(self) -> _Mark:
        """Where the situation stands now, to mark as read once the reader has really had it."""
        return _Mark(game_hour(self.stamp), self.stamp, dict(self.numbers), self._n)

    def mark(self, reader: str, at: _Mark | None = None) -> None:
        self.marks[reader] = at if at is not None else self.point()

    def text(self, reader: str, limit: int = 1200) -> str:
        """'Since you last looked (+N game hours)': the changes, then the own numbers that moved.
        '' before the first batch."""
        if self.stamp is None:
            return ""
        mark = self.marks.get(reader)
        since_n = mark.n if mark else 0
        new = [c for c in self.changes if c[0] > since_n]
        oldest = self.changes[0][0] if self.changes else since_n + 1
        lost = max(0, oldest - since_n - 1)
        span = ""
        if mark is not None and mark.hour is not None and game_hour(self.stamp) is not None:
            span = f" (+{game_hour(self.stamp) - mark.hour} game hours since {stamp_text(mark.stamp)})"
        head = f"Situation now {stamp_text(self.stamp)}{span}:"
        lines = []
        order = {"urgent": 0, "wake": 1, "note": 2}
        for _n, stamp, _kind, text in sorted(new, key=lambda c: (order.get(c[2], 3), -c[0])):
            lines.append(f"- [{stamp_text(stamp)}] {text}")
        moved = []
        before = mark.numbers if mark else {}
        for key, label, fmt in TRACKED:
            now = self.numbers.get(key)
            if now is None:
                continue
            was = before.get(key)
            if was is None:
                moved.append(f"{label} {fmt.format(now)}")
            elif abs(now - was) > 1e-9:
                moved.append(f"{label} {fmt.format(was)} -> {fmt.format(now)}")
        if not lines and not moved:
            return head + " nothing changed."
        out = [head]
        used = len(head)
        for n, line in enumerate(lines):
            if used + len(line) + 1 > limit - 160:
                out.append(f"- +{len(lines) - n} more (look changes)")
                break
            out.append(line)
            used += len(line) + 1
        if lost:
            out.append(f"- +{lost} older changes no longer kept")
        if moved:
            out.append("Your numbers: " + "; ".join(moved))
        return "\n".join(out)


# --- tier A, the changed sections only ---------------------------------------------------------------


def _sections(text: str) -> list[tuple[str, str]]:
    """Text cut at its section titles (a line starting '#' or ending ':' with no indent)."""
    out: list[tuple[str, list[str]]] = []
    for line in text.splitlines():
        if line.startswith("#") or (line.endswith(":") and not line.startswith((" ", "-"))) or not out:
            out.append((line.strip("# :") or "top", [line]))
        else:
            out[-1][1].append(line)
    return [(title, "\n".join(body)) for title, body in out]


class TierDiff:
    """Per reader: the tier A text last sent, and the session it went to. ``push`` returns the
    whole text the first time and after the session restarted; otherwise only the sections that
    changed, with one line naming the ones that did not."""

    def __init__(self):
        self._sent: dict[str, tuple[object, dict[str, str]]] = {}
        self.full = 0
        self.diffs = 0
        self.chars_saved = 0
        self._lock = threading.Lock()      # the chat turn and a plan job push from two threads

    def push(self, reader: str, text: str, session_id: object = None) -> str:
        if not text:
            return text
        with self._lock:
            return self._push(reader, text, session_id)

    def _push(self, reader: str, text: str, session_id: object) -> str:
        sections = _sections(text)
        current = dict(sections)
        last = self._sent.get(reader)
        self._sent[reader] = (session_id, current)
        if last is None or session_id is None or last[0] != session_id:
            self.full += 1
            return text
        before = last[1]
        changed = [body for title, body in sections if before.get(title) != body]
        same = [title for title, _ in sections if before.get(title) == current[title]]
        if not changed:
            out = "Tier A: nothing changed since your last prompt (you have it above)."
        else:
            out = ("Tier A, the sections that changed since your last prompt (the others are as "
                   "you have them" + (": " + ", ".join(same[:12]) if same else "") + "):\n"
                   + "\n".join(changed))
        self.diffs += 1
        self.chars_saved += max(0, len(text) - len(out))
        return out

    def forget(self, reader: str | None = None) -> None:
        """The next push to ``reader`` (every reader: None) is the whole text."""
        with self._lock:
            if reader is None:
                self._sent.clear()
            else:
                self._sent.pop(reader, None)

    def rekey(self, reader: str, session_id: object) -> None:
        """The whole text last pushed reached ``session_id`` (a process started by that turn), so
        the next push to the same process can be a diff."""
        with self._lock:
            last = self._sent.get(reader)
            if last is not None and last[0] is None:
                self._sent[reader] = (session_id, last[1])


# --- the classifier ----------------------------------------------------------------------------------


class Perception:
    """One harness country's fast path over game.log (see the module docstring).

    ``interest`` returns the tags whose wars and map changes concern this country (itself, the
    person, the other LLM countries, its faction); it is asked at most every few seconds."""

    def __init__(self, log_path: Path | None, tag: str, *,
                 interest: Callable[[], Iterable[str]] | None = None, from_end: bool = True,
                 bound: dict | None = None, clock: Callable[[], float] = time.monotonic,
                 on_alert: Callable[[list[Alert]], None] | None = None, poll_s: float = POLL_S):
        self.tag = tag.upper()
        self.tail = LogTail(Path(log_path), from_end=from_end) if log_path is not None else None
        self._interest_fn = interest or (lambda: {self.tag})
        self._interest: set[str] = {self.tag}
        self._interest_at = -1e9
        self.clock = clock
        self.stats = Stats()
        self.lanes = Lanes(bound, self.stats)
        self.situation = Situation(self.tag)
        #: Who we are at war with, who capitulated, who joined in (#371): live from this thread,
        #: whatever the tick does, for the prompts' State of the war block.
        self.ledger = WarLedger(self.tag)
        #: What the rest of the world did, as every player sees it (world_news.py): news windows,
        #: faction joins, governments, the ``diplo`` lines; live, for every prompt kind.
        self.world = WorldNews(self.tag)
        self.world.at_war_with = self.ledger.at_war_with      # handovers only at peace (#494)
        #: State id -> its name, for the control alerts (live 1944-02: "i took one state back from
        #: france today, 785", the alert having named Picardy by its id only). None: ids alone.
        self.state_name: Callable[[int], str] | None = None
        #: Where the tail started reading: the lines before it feed the ledger once (backfill).
        self._backfill_to = self.tail._offset if self.tail is not None else 0
        self._shown: dict[str, _Mark] = {}      # per reader: the point its last prompt showed
        self.tier = TierDiff()
        self.on_alert = on_alert
        self.poll_s = poll_s
        #: Set when an alert reaches the wake or urgent lane; ``urgent`` only for the urgent lane.
        self.wakeup = threading.Event()
        self.urgent = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_stamp: tuple | None = None
        #: kind=27 lines that ended a batch with no ctl after them, held for the next batch (the
        #: poll may land between a 27 and its ctl), and when the hold began (``_clock``).
        self._held27: list[tuple] = []
        self._held27_at = 0.0
        #: state -> whether this country controls it, from every ctl line from or to it (#516:
        #: the plan tool flags an order aimed at a state it has lost). A state no line named is
        #: unknown, not held.
        self._control: dict[int, bool] = {}
        self._clock = time.monotonic
        #: ``fn(info)`` after each batch (live_rules.LiveRules.on_batch, #349): ``info`` has the
        #: newest stamp, the own state numbers, the evt kinds and ctl states the batch carried.
        #: Only line kinds this reader already reads (no war or intelb numbers: fog).
        self.listeners: list[Callable[[dict], None]] = []
        #: ``fn(iso_date)``: writes the game date (game_date.json, #368) from this thread, not
        #: the responder's tick, which takes 40-200 s a pass at speed. Called when the newest
        #: stamp's date changes, at most every ``DATE_WRITE_S`` wall seconds; the last date of a
        #: burst is still written on a later poll when the game pauses. A date at most a day
        #: earlier than the one written is the log's own jitter and is skipped; more is a reload.
        self.date_sink: Callable[[str], None] | None = None
        self._date_seen = ""
        self._date_written = ""
        self._date_written_at = -1e9
        #: The front picture (#515): the ``div`` lines of the run in progress, and the last complete
        #: picture, state -> (controller, enemy divisions in it if we control it, else 0). None
        #: until the first complete run, which only sets it (no alert from the first look).
        self._div_rows: list[tuple[int, str, int]] = []
        self._front: dict[int, tuple[str, int]] | None = None
        #: (state or tag) -> the date it was last alerted: one alert per FRONT_QUIET_DAYS, since
        #: a state on the edge of the picture comes and goes (rehearsal 8: 848 three times in
        #: eleven days).
        self._front_said: dict[object, str] = {}
        #: Country -> the last date it held land on the line (front_opened, #515).
        self._front_seen: dict[str, str] = {}
        #: (justifier, target), or a relation line's (k, tag, other) -> the last day it was seen
        #: (#835, #844).
        self._pulse_seen: dict[tuple, str] = {}

    # -- interest -----------------------------------------------------------------------------

    def set_interest(self, fn: Callable[[], Iterable[str]]) -> None:
        self._interest_fn, self._interest_at = fn, -1e9

    def interest(self) -> set[str]:
        now = self.clock()
        if now - self._interest_at > 5.0:
            try:
                self._interest = {t.upper() for t in self._interest_fn() if t} | {self.tag}
            except Exception:  # noqa: BLE001 - a failed lookup keeps the last set
                pass
            self._interest_at = now
        return self._interest

    # -- one batch ------------------------------------------------------------------------------

    def poll(self) -> list[Alert]:
        """Read what game.log gained and classify it; the alerts filed (every lane)."""
        if self.tail is None:
            return []
        restarts = self.tail.restarts
        lines = self.tail.read()
        if self.tail.restarts != restarts:
            self.new_log()
        return self.feed(lines)

    def new_log(self) -> None:
        """game.log was replaced (a new game started): what the old log said is another game's
        (#908: a 1942 game's wars shown in a 1939 game's first chat answer). The war ledger, the
        world news, the map control and the situation start empty; nothing is backfilled."""
        self._backfill_to = 0
        self.ledger.reset()
        self.world.reset()
        self._control.clear()
        self.situation = Situation(self.tag)

    def feed(self, lines: Iterable[bytes | str]) -> list[Alert]:
        """Classify one batch: coalesce, file into the lanes, update the situation."""
        started = time.perf_counter()
        me = self.tag
        interest = self.interest()
        lost: dict[str, list[int]] = {}             # taker -> own states lost (not cores)
        back: dict[str, list[int]] = {}             # taker -> its own states it took back from us
        owners: dict[str, set[str]] = {}            # taker -> the owners of the states in ``lost``
        cores: dict[str, list[str]] = {}            # taker -> core states lost (names)
        # The kind=27 lines and the ctl lines from us, in order: a 27 is a core of ours only when
        # the ctl after it says we own the state (rehearsal 6, see _cores).
        lost_seq: list[tuple] = []
        last27 = False                              # the batch's last LLMB line was a 27 of ours
        carried = 0
        taken: dict[str, list[int]] = {}            # from -> states we took
        near: dict[tuple[str, str], list[int]] = {}  # (from, to) of an interest tag -> states
        held: dict[tuple[str, str], list[int]] = {}  # (from, to) of states we own, others hold
        events: list[tuple[str, Alert]] = []
        evts: set[str] = set()
        ctl_states: list[int] = []
        pictures: list[list[tuple[int, str, int]]] = []   # complete div runs, in order
        stamp = None
        count = 0
        lines = list(lines)
        with self._lock:
            now = self._clock()
            if self._held27:
                # A 27 held from the last batch: its ctl is the first thing this one brings. With
                # nothing new it waits, up to CORE_HOLD_S, then reads as before (a core of ours).
                if lines or now - self._held27_at >= CORE_HOLD_S:
                    lost_seq, self._held27 = self._held27, []
            carried = len(lost_seq)                 # held once already: never held again
            for raw in lines:
                if isinstance(raw, str):
                    raw = raw.encode("utf-8", "replace")
                at = raw.find(b"LLMB|v5|")
                if at < 0:
                    continue
                count += 1
                last27 = False
                line_stamp = _stamp(raw)
                if line_stamp is not None:
                    stamp = line_stamp
                kstart = at + 8
                kend = raw.find(b"|", kstart)
                if kend < 0:
                    continue
                kind = raw[kstart:kend]
                if kind == b"ctl":
                    f = _fields(raw, kend + 1)
                    try:
                        state = int(f.get("state", ""))
                    except ValueError:
                        continue
                    ctl_states.append(state)
                    to, frm = f.get("to", "").upper(), f.get("from", "").upper()
                    owner = f.get("owner", "").upper()
                    self._note_control(state, to, frm)
                    # Every state changing hands goes to the world feed: one won at a peace
                    # conference, and elsewhere a cession, an award or a handover, told from a front
                    # by states moving both ways (rehearsal 7: "nothing says romania lost land"
                    # after the Second Vienna Award).
                    self._world_text(raw)
                    if frm == me:
                        lost_seq.append(("ctl", to, owner))
                        if owner and owner != me and owner == to:
                            back.setdefault(to, []).append(state)
                        else:
                            lost.setdefault(to, []).append(state)
                            owners.setdefault(to, set()).add(owner if owner and owner != me else me)
                    elif to == me:
                        taken.setdefault(frm, []).append(state)
                    elif owner == me:          # ours, held by someone else, changing hands
                        held.setdefault((frm, to), []).append(state)
                    elif {to, frm, owner} & interest:
                        near.setdefault((frm, to), []).append(state)
                elif kind == b"evt":
                    f = _fields(raw, kend + 1)
                    evts.add(f.get("kind", ""))
                    self.ledger.line("evt", f, _iso(line_stamp or stamp or self._last_stamp))
                    self._world_text(raw)
                    if f.get("kind") == CORE_LOST and f.get("other", "").upper() == me:
                        lost_seq.append(("27", f.get("tag", "?").upper(), f.get("detail", "?")))
                        last27 = True
                    elif (got := self._event(f, interest, line_stamp)) is not None:
                        events.append(got)
                elif kind in _WORLD_KINDS:
                    self._world_line(raw, kind, kend, _iso(line_stamp or stamp or self._last_stamp))
                    if kind == b"diplo" and (got := self._granted(_fields(raw, kend + 1),
                                                                  line_stamp or stamp)) is not None:
                        events.append(got)
                elif kind in _MAP_KINDS:
                    self._world_text(raw)       # the map's ownership readings (#494)
                elif kind == b"focus":
                    if raw.find(b"|tag=" + me.encode() + b"|", kend) >= 0:
                        evts.add("focus")
                elif kind == b"div":
                    if _mine(raw, kend, me):
                        f = _fields(raw, kend + 1)
                        try:
                            ctl = f.get("ctl", "").upper()
                            # The enemy count only where we hold the state: on our own map.
                            foe = int(f.get("foe", "0")) if ctl == me else 0
                            self._div_rows.append((int(f["state"]), ctl, foe))
                        except (KeyError, ValueError):
                            pass        # no state id: the line is left out and the run's count will not match
                elif kind in (b"war", b"divend"):
                    if _mine(raw, kend, me):
                        f = _fields(raw, kend + 1)
                        if kind == b"divend":
                            rows, self._div_rows = self._div_rows, []
                            try:
                                n = int(f.get("n", ""))
                            except ValueError:
                                n = -1
                            if 0 <= n <= len(rows):
                                pictures.append(rows[len(rows) - n:])
                        # Who, whether there is a front, and the surrender progress the war
                        # screen shows everyone (#394): never ``divs``.
                        self.ledger.line(kind.decode(), {"tag": f.get("tag", ""),
                                                         "enemy": f.get("enemy", ""),
                                                         "border": f.get("border", ""),
                                                         "surr": f.get("surr")},
                                         _iso(line_stamp or stamp or self._last_stamp))
                elif kind == b"state" or kind == b"army":
                    if not _mine(raw, kend, me):
                        continue
                    f = _fields(raw, kend + 1)
                    if kind == b"state":
                        self.ledger.line("state", {"tag": me, "surr": f.get("surr")},
                                         _iso(line_stamp or stamp or self._last_stamp))
                        if f.get("mpf_over") == "1":
                            f.pop("mpf_k", None)      # past 2,000k: the mod's number is a cap
                            self.situation.numbers.pop("mpf_k", None)
                        for key, _label, _fmt in TRACKED:
                            try:
                                value = float(f[key])
                            except (KeyError, ValueError):
                                continue
                            if key == "nukes" and not value and key not in self.situation.numbers:
                                continue
                            self.situation.numbers[key] = value
                        if "mp_k" not in f and "mp" in f:
                            try:
                                self.situation.numbers["mp_k"] = float(f["mp"]) / 1000
                            except ValueError:
                                pass
            if stamp is not None:
                self._last_stamp = stamp
                self.situation.stamp = stamp
                self._date_seen = _iso(stamp) or self._date_seen
            stamp = stamp or self._last_stamp
            iso = _iso(stamp)
            filed: list[tuple[str, Alert]] = []
            if last27:
                # The batch ended on a 27: its ctl, which says whose state it is, may be in the
                # next poll (review of #400: a split brought back "FRA took Brittany - your core
                # state" and then "FRA got back a state of its own").
                n = len(lost_seq)
                while n > carried and lost_seq[n - 1][0] == "27":
                    n -= 1
                if not self._held27:
                    self._held27_at = now
                self._held27 = self._held27 + lost_seq[n:]
                lost_seq = lost_seq[:n]
            for taker, name in _cores(lost_seq, me):
                cores.setdefault(taker, []).append(name)
            for taker, names in cores.items():
                filed.append(("urgent", Alert(
                    "core_lost", URGENT, me, f"{taker} took {_list(names)} - your core "
                    f"state{'s' if len(names) > 1 else ''}", iso, f"core|{taker}|{','.join(names)}")))
            for taker, states in lost.items():
                many = 's' if len(states) > 1 else ''
                if self.ledger.at_war_with(taker) is False:
                    # Not at war with the taker: a partition, a deal or an event handed them over.
                    # 12-18 "lost 7 states to SOV (yours)" after the Partition of Poland read as a
                    # fight and GER talked of "friction" with its partner (#371).
                    text = (f"handed {len(states)} state{many} to {taker}: {self._names(states)} "
                            "(you are not "
                            "at war with them: a deal, a partition or an event, not a battle)")
                else:
                    foreign = sorted(owners.get(taker, set()) - {me})
                    whose = (f"held, owned by {', '.join(foreign)}" if foreign and me not in owners[taker]
                             else "yours" if not foreign else f"yours and {', '.join(foreign)}'s")
                    text = f"lost {len(states)} state{many} to {taker}: {self._names(states)} ({whose})"
                filed.append(("wake", Alert("control", WAKE, me, text, iso,
                                            f"ctl|{me}|{taker}|{_ids(states)}")))
            for taker, states in back.items():
                many = 's' if len(states) > 1 else ''
                if self.ledger.at_war_with(taker) is False:
                    text = (f"handed {len(states)} state{many} to {taker}: {self._names(states)} "
                            "(you are not "
                            "at war with them: a deal, a partition or an event, not a battle)")
                else:
                    # Rehearsal 6: FRA took back Brittany and Var the day it capitulated; GER was
                    # told they were its own core states and said France took its core territory.
                    some = f"{len(states)} of its own states" if many else "a state of its own"
                    text = f"{taker} got back {some} you held: {self._names(states)} (theirs, not yours)"
                filed.append(("wake", Alert("control", WAKE, me, text, iso,
                                            f"ctl|{me}|{taker}|{_ids(states)}")))
            for frm, states in taken.items():
                filed.append(("wake", Alert(
                    "control", WAKE, me, f"took {len(states)} state{'s' if len(states) > 1 else ''} "
                    f"from {frm}: {self._names(states)}", iso, f"ctl|{frm}|{me}|{_ids(states)}")))
            for (frm, to), states in held.items():
                filed.append(("wake", Alert(
                    "control", WAKE, me, f"{to} took {len(states)} state{'s' if len(states) > 1 else ''} "
                    f"you own from {frm}: {self._names(states)}", iso, f"ctl|{frm}|{to}|{_ids(states)}")))
            for (frm, to), states in near.items():
                many = 's' if len(states) > 1 else ''
                if self.ledger.pair_at_war(frm, to):
                    text = f"{to} took {len(states)} state{many} from {frm}: {self._names(states)}"
                elif not (self._on_our_side(frm) and self._on_our_side(to)):
                    # Neither a war nor two of our own side: the log cannot say which (a war that
                    # began before it, a peace conference), so it says neither (PR #411 review:
                    # JAP and CHI read as "not at war").
                    text = f"{len(states)} state{many} went from {frm} to {to}: {self._names(states)}"
                else:
                    # Rehearsal 7 (12-24): ITA handed BUL four of BUL's own states, two allies of
                    # GER, and GER told the person "they've already taken four states off italy",
                    # then confirmed "bulgaria's been fighting italy". No war, no taking.
                    text = (f"{frm} handed {len(states)} state{many} over to {to}: {self._names(states)} "
                            f"({frm} and {to} are both on your side, not at war: a handover, a deal "
                            "or an award, not a battle)")
                filed.append(("wake", Alert("control", WAKE, me, text, iso,
                                            f"ctl|{frm}|{to}|{_ids(states)}")))
            filed += events
            for rows in pictures:
                filed += self._front_change(rows, iso)
            order = {lane: n for n, lane in enumerate(LANES)}
            filed.sort(key=lambda item: order[item[0]])
            for lane, alert in filed:
                self.lanes.put(lane, alert)
                self.situation.add(stamp, lane, alert.text)
            self.stats.batches += 1
            self.stats.lines += count
            spent = time.perf_counter() - started
            self.stats.busy_s += spent
            self.stats.worst_batch_s = max(self.stats.worst_batch_s, spent)
            # The states we hold with an enemy division in them, as of this batch's newest
            # picture (live_rules' enemy_in_state / enemy_in_own_territory, #515).
            enemy_in = (sorted(s for s, (c, foe) in self._front.items() if c == me and foe)
                        if pictures and self._front is not None else None)
            # The countries holding a state on the line in that picture (live_rules' front_with,
            # #577): every div line not of ours is an enemy-held state bordering ours.
            holders = (sorted({c for c, _foe in self._front.values() if c and c != me})
                       if pictures and self._front is not None else None)
        alerts = [a for _lane, a in filed]
        if self.listeners and count:
            info = {"stamp": stamp, "numbers": dict(self.situation.numbers), "evts": sorted(evts),
                    "ctl": ctl_states}
            if enemy_in is not None:
                info["enemy_in"] = enemy_in
            if holders is not None:
                info["front_holders"] = holders
            for fn in list(self.listeners):
                try:
                    fn(info)
                except Exception:  # noqa: BLE001 - a listener must never stop the reader
                    pass
        self._write_date()
        if any(lane in ("urgent", "wake") for lane, _a in filed):
            if any(lane == "urgent" for lane, _a in filed):
                self.urgent.set()
            self.wakeup.set()
            if self.on_alert is not None:
                try:
                    self.on_alert(alerts)
                except Exception:  # noqa: BLE001 - a consumer must never stop the reader
                    pass
        return alerts

    def _write_date(self) -> None:
        """Hand the newest log date to ``date_sink`` (see its comment in ``__init__``)."""
        date, written = self._date_seen, self._date_written
        if self.date_sink is None or not date or date == written:
            return
        if written and date < written and _days_between(date, written) <= 1:
            return
        now = self.clock()
        if now - self._date_written_at < DATE_WRITE_S:
            return
        self._date_written_at = now
        try:
            ok = self.date_sink(date)
        except Exception:  # noqa: BLE001 - a failed write must not stop the reader
            ok = False
        # A failed write (False, or a raise) is tried again on a later poll, a wall second on:
        # remembering it as written would leave the file stale for as long as the game is paused.
        if ok is not False:
            self._date_written = date

    @property
    def dating(self) -> bool:
        """The reader thread is alive and has written a game date: from then on it keeps the
        file, not the tick (before its first stamp, a paused game at start, the tick does)."""
        return bool(self._date_written) and self._thread is not None and self._thread.is_alive()

    def _front_change(self, rows: list[tuple[int, str, int]], iso: str) -> list[tuple[str, Alert]]:
        """Compare a complete front picture with the last one (#515); the first only sets it.

        * Enemy divisions in a state we control that was on no front at the last picture: urgent.
          Rehearsal 8: the Allies landed at Antwerp (1943-08-31) behind an empty coast and the
          planner heard of it 26 days later, as "BEL got back a state".
        * A country holding land on our line that held none at the last picture: a front opened
          (a landing taking its first state, a new enemy joining the war on our border): wake."""
        me = self.tag
        now = {s: (c, foe) for s, c, foe in rows}
        before, self._front = self._front, now
        if before is None:
            return []
        out: list[tuple[str, Alert]] = []
        contact = [s for s in sorted(now) if now[s][0] == me and now[s][1] and s not in before
                   and self._front_new(s, iso)]
        if contact:
            seen = sum(now[s][1] for s in contact)
            out.append(("urgent", Alert(
                "enemy_contact", URGENT, me,
                f"enemy divisions in {self._names(contact)} ({seen} seen), a state the last front "
                "picture did not show (no division of either side there): a landing, a drop or a "
                "push into an empty sector", iso, f"contact|{_ids(contact)}")))
        # A country holding land on the line that held none there for FRONT_GONE_DAYS. The picture
        # lists only states with a division in them, so a country's presence flickers (rehearsal 8:
        # NOR three times in 1940); a country back after months (BEL at Antwerp in 1943, last seen
        # in 1940) is a new front.
        here = {c for c, _foe in now.values() if c and c != me}
        old = {c for c, _foe in before.values() if c and c != me}
        old |= {t for t, day in self._front_seen.items()
                if iso and day and 0 <= _days_between(day, iso) <= FRONT_GONE_DAYS}
        for tag in here:
            self._front_seen[tag] = iso
        for tag in sorted(here - old):
            if not self._front_new(tag, iso):
                continue
            states = sorted(s for s, (c, _foe) in now.items() if c == tag)
            out.append(("wake", Alert(
                "front_opened", WAKE, me,
                f"a new front: {tag} holds {self._names(states)} on your line, and held nothing "
                f"on it in the last {FRONT_GONE_DAYS} days", iso, f"front|{tag}|{iso}")))
        return out

    def _front_new(self, what: object, iso: str) -> bool:
        """Not alerted in the last FRONT_QUIET_DAYS (and remembered as alerted now)."""
        if not iso:
            return True         # no date yet: nothing to measure the quiet period from
        last = self._front_said.get(what)
        if last and abs(_days_between(last, iso)) < FRONT_QUIET_DAYS:
            return False
        self._front_said[what] = iso
        return True

    def _event(self, f: dict[str, str], interest: set[str], stamp) -> tuple[str, Alert] | None:
        me = self.tag
        a, b, kind = f.get("tag", "").upper(), f.get("other", "").upper(), f.get("kind", "")
        detail = f.get("detail", "")
        iso = _iso(stamp)
        if kind == WAR_DECLARED and (a in interest or b in interest):
            lane = "urgent" if me in (a, b) else "wake"
            return (lane, Alert("relations", URGENT if lane == "urgent" else WAKE, me,
                                f"war: {a} declared war on {b}", iso, f"evt|1|{a}|{b}"))
        # The mod logs a capitulation with no ``other`` (12-18: POL, HOL, BEL, LUX, FRA, NOR), and
        # only one that touches a harness country: an enemy of ours giving in is news (#371).
        if kind == CAPITULATION and (a in interest or b in interest or self.ledger.at_war_with(a)):
            lane = "urgent" if a in interest or me == b else "wake"
            side = f" ({b} on the other side)" if b else (" (at war with you)" if a not in interest else "")
            return (lane, Alert("relations", URGENT if lane == "urgent" else WAKE, me,
                                f"war: {a} capitulated{side}", iso, f"evt|2|{a}|{b}",
                                own=me in (a, b)))
        if kind in (ENEMY_LANDING, ENEMY_PARADROP) and b == me:
            what = "landed by sea" if kind == ENEMY_LANDING else "dropped paratroopers"
            return ("urgent", Alert("landing", URGENT, me, f"{a} {what} in your state {detail}", iso,
                                    f"evt|{kind}|{a}|{detail}"))
        if kind == NUKE:
            # #818: who dropped it on which state, whose it is and what it does; a bomb on us or
            # an ally is urgent, one by an ally or in a war of ours wakes, one between others is a
            # note (#937: heard once, as the world hears it, not a wake for every LLM country).
            drop = nuclear.from_fields(f)
            if drop is None:
                return None
            lane = nuclear.lane(drop, me, interest, self._on_our_side,
                                lambda t: self.ledger.at_war_with(t) is True)
            words = nuclear.text(drop, me)
            own = drop.hits(me)            # #854: a bomb on us, not on an ally or by a friend
            if not drop.targeted():
                # A game started before the new mod line (on_actions load at game start): only
                # the dropper. An enemy's bomb may be on us: urgent; the save names the state.
                enemy = drop.dropper != me and self.ledger.at_war_with(drop.dropper) is True
                lane = ("urgent" if enemy or drop.dropper == me
                        else "wake" if self._on_our_side(drop.dropper) else "note")
                words = nuclear.untargeted_text(drop.dropper, me, enemy)
                own = enemy
            severity = {"urgent": URGENT, "wake": WAKE}.get(lane, NOTE)
            return (lane, Alert("nuke", severity, me, words, iso,
                                f"evt|36|{a}|{drop.state if drop.state is not None else ''}|{stamp}",
                                own=own))
        if kind in RELATION_KINDS and (a in interest or b in interest):
            text = {"21": WAR_SIDES.format(a=a, b=b), "23": f"{a} annexed {b}",
                    "24": f"{a} became a subject of {b}", "25": f"{a} joined {b}'s faction"}[kind]
            return ("wake", Alert("relations", WAKE, me, text, iso, f"evt|{kind}|{a}|{b}"))
        if kind in (FACTION_OFFER, CALL_ANSWERED) and me in (a, b) and a and b and a != b:
            return ("wake", self._request(kind, a, b, iso))
        if kind == JUSTIFYING and a and b and a != b:
            # A pulse, daily while the justification runs: told once per pair, again only after
            # JUSTIFY_QUIET_DAYS without a pulse (a new justification, #835).
            if me in (a, b):
                if not self._pulse_new((a, b), iso, JUSTIFY_QUIET_DAYS):
                    return None
                return ("wake", Alert("relations", WAKE, me, f"{a} is justifying a war goal against {b}",
                                      iso, f"evt|22|{a}|{b}"))
            # A member of our faction justified against (#835, alert faction_generate_wargoal: a
            # human in the faction sees "$COUNTRY is justifying against $TARGET"). The mod logs
            # these for every harness country's faction; ours only, as the lines tell it.
            if self._in_our_faction(b) and not self._in_our_faction(a):
                if not self._pulse_new((a, b), iso, JUSTIFY_QUIET_DAYS):
                    return None
                return ("wake", Alert("relations", WAKE, me,
                                      f"{a} is justifying a war goal against {b}, a member of your "
                                      "faction: a war between them would call your faction in",
                                      iso, f"evt|22|{a}|{b}"))
        return None

    def _request(self, kind: str, a: str, b: str, iso: str) -> Alert:
        """A faction offer (``a`` the leader, ``b`` the invitee) or a call to arms ``b`` answered
        (``a`` the caller), told the way a human hears of it: who asked what of whom, whether it
        was answered, and how the LLM's own answer is given (#844)."""
        me = self.tag
        if kind == FACTION_OFFER:
            joined = self.world._lead(b) == a
            if b == me:
                text = (f"{a} invited you into its faction; your country's AI answered for you and "
                        + ("you joined it (the diplomacy action leave_faction takes you out)"
                           if joined else "you are not in it (yet): a faction_join line follows "
                                          "if it accepts; set_ai_directive ally, target "
                                          f"{a}, leans it towards an alliance"))
            else:
                text = (f"you offered {b} a place in your faction: "
                        + ("it joined" if joined else "no answer yet (a faction_join line follows "
                                                       "if it accepts)"))
            return Alert("request", WAKE, me, text, iso, f"evt|60|{a}|{b}|{'in' if joined else 'offer'}")
        if a == me:
            text = f"{b} answered your call to arms and joined your war"
        else:
            text = (f"{a} called you to arms and you joined its war: "
                    + ANSWERS_FOR_YOU.format(x=a))
        return Alert("request", WAKE, me, text, iso, f"evt|61|{a}|{b}|{iso}")

    def _granted(self, f: dict[str, str], stamp) -> tuple[str, Alert] | None:
        """A ``diplo`` line (the daily relation poll, llm_bridge_world.txt) of something another
        country got from us or gave us: what a human is asked or told in a popup (#844)."""
        me = self.tag
        k, a, b = f.get("k", ""), f.get("tag", "").upper(), f.get("other", "").upper()
        if f.get("on") != "1" or not a or not b or a == b or me not in (a, b):
            return None
        if k == "access" and b == me:
            text = f"{a} got military access through your country: " + ANSWERS_FOR_YOU.format(x=a)
        elif k == "access":
            text = f"{b} gave you military access through its country"
        elif k == "lendlease" and b == me:
            text = f"{a} is sending you lend-lease"
        elif k == "guarantee" and b == me:
            text = f"{a} now guarantees your independence"
        else:
            return None
        # Lend-lease and access come and go with the AI's renewals (rehearsals: JOR to ENG 24
        # times in one game, some a week apart): one wake while the relation keeps coming back.
        iso = _iso(stamp)
        if not self._pulse_new((k, a, b), iso, RELATION_QUIET_DAYS):
            return None
        return ("wake", Alert("request", WAKE, me, text, iso, f"diplo|{k}|{a}|{b}|{iso}"))

    def _pulse_new(self, key: tuple, iso: str, quiet: int = 30) -> bool:
        """The first sight of ``key`` (a justification pulse, a relation line that comes and goes)
        in the last ``quiet`` game days; every sight moves its last-seen day."""
        last = self._pulse_seen.get(key)
        if iso:
            self._pulse_seen[key] = iso
        if not iso or not last:
            return not last
        return abs(_days_between(last, iso)) > quiet

    def _in_our_faction(self, tag: str) -> bool:
        """``tag`` is in the faction we are in (the world feed's faction lines), not us."""
        if not tag or tag == self.tag:
            return False
        try:
            lead = self.world._lead(self.tag)
            return bool(lead) and self.world._lead(tag) == lead
        except (AttributeError, TypeError):
            return False

    # -- consumers ----------------------------------------------------------------------------

    def take(self, minimum: int = WAKE) -> list[Alert]:
        self.wakeup.clear()
        self.urgent.clear()
        return self.lanes.take(minimum)

    def situation_text(self, reader: str) -> str:
        """The situation for ``reader``'s next prompt. What it shows is what ``mark`` marks as
        read: changes filed while the turn runs stay new for the next prompt."""
        with self._lock:
            self._shown[reader] = self.situation.point()
            return self.situation.text(reader)

    def mark(self, reader: str) -> None:
        """``reader``'s turn went through: the situation it was shown is read (nothing after it)."""
        with self._lock:
            self.situation.mark(reader, self._shown.pop(reader, None))

    def war_text(self) -> str:
        """The State of the war block for a prompt (war_ledger.py, #371); '' before any war line."""
        return self.ledger.text()

    def world_text(self, today: str | None = None) -> str:
        """The World news section for a prompt (world_news.py); '' while there is none."""
        return self.world.text(today or max(self.ledger.day, self.world.day) or None)

    def _names(self, states: list) -> str:
        """``_list`` of state ids, each as "Picardy (785)" when the name is known (#495)."""
        name = self.state_name
        if name is None:
            return _list(states)
        out = []
        for sid in states:
            try:
                label = name(int(sid))
            except (TypeError, ValueError):
                label = ""
            out.append(f"{label} ({sid})" if label and not label.startswith("state ") else str(sid))
        return _list(out)

    def _on_our_side(self, tag: str) -> bool:
        """``tag`` is us, fights our enemies, or is in our faction (as the lines told it)."""
        if tag == self.tag or tag in getattr(self.ledger, "allies", {}):
            return True
        try:
            lead = self.world._lead(self.tag)
            return bool(lead) and self.world._lead(tag) == lead
        except (AttributeError, TypeError):
            return False

    def _world_text(self, raw: bytes) -> None:
        try:
            self.world.line(raw.decode("utf-8", "replace").rstrip("\r"))
        except Exception:  # noqa: BLE001 - the news is a help, never a stop for the reader
            pass

    def _world_line(self, raw: bytes, kind: bytes, kend: int, day: str) -> None:
        """A ``declare``, ``event`` or ``diplo`` line: the world feed, and the ledger for a
        declaration (a war between others) or a capitulation window (country_capitulated.0: the
        mod's evt 2 is logged only for a country that touches a harness one; rehearsal 5 missed
        CHI, PRC and four warlords)."""
        self._world_text(raw)
        f = _fields(raw, kend + 1)
        if kind == b"event" and f.get("id") == CAPITULATED and f.get("tag"):
            self.ledger.line("evt", {"tag": f["tag"], "kind": "2"}, day)
        else:
            # A declaration is a war between others; an event or diplo line only moves the
            # ledger's day (the ages it gives, and a reload seen first on such a line).
            self.ledger.line(kind.decode(), f, day)

    def backfill(self) -> int:
        """Feed the ledger the log before where the tail started (a harness started mid-game must
        still know the wars, their start days and the capitulations); the mod lines read."""
        if self.tail is None or self._backfill_to <= 0:
            return 0
        end, self._backfill_to = self._backfill_to, 0
        try:
            fh = open_shared(self.tail.path)
        except OSError:
            return 0
        count, rest, read = 0, b"", 0
        with fh:
            while read < end:
                data = fh.read(min(CHUNK, end - read))
                if not data:
                    break
                read += len(data)
                *lines, rest = (rest + data).split(b"\n")
                for raw in lines:
                    count += self._ledger_line(raw)
        return count

    def _ledger_line(self, raw: bytes) -> int:
        at = raw.find(b"LLMB|v5|")
        if at < 0:
            return 0
        kend = raw.find(b"|", at + 8)
        kind = raw[at + 8:kend]
        if kind in _WORLD_KINDS:
            self._world_line(raw, kind, kend, _iso(_stamp(raw)))
            return 1
        if kind == b"ctl":
            f = _fields(raw, kend + 1)
            try:
                self._note_control(int(f.get("state", "")), f.get("to", "").upper(),
                                   f.get("from", "").upper())
            except ValueError:
                pass
        if kind in _MAP_KINDS or kind == b"ctl":
            # A harness started mid-game still hears of the handovers and map changes before
            # it (#494): the partition of Poland was a ctl line the tail had already passed.
            self._world_text(raw)
            return 1
        if kind not in (b"state", b"war", b"divend", b"evt"):
            return 0
        if kind != b"evt" and not _mine(raw, kend, self.tag):
            return 0
        if kind == b"evt":
            self._world_text(raw)
        f = _fields(raw, kend + 1)
        if kind == b"war":
            f = {"tag": f.get("tag", ""), "enemy": f.get("enemy", ""), "border": f.get("border", ""),
                 "surr": f.get("surr")}           # for the Conditional Surrender lines (#394)
        self.ledger.line(kind.decode(), f, _iso(_stamp(raw)))
        return 1

    def _note_control(self, state: int, to: str, frm: str) -> None:
        if to == self.tag:
            self._control[state] = True
        elif frm == self.tag:
            self._control[state] = False

    def controls(self, state: int) -> bool | None:
        """True: the last ctl line for ``state`` gave it to this country; False: took it from this
        country; None: no line named it (#516)."""
        try:
            return self._control.get(int(state))
        except (TypeError, ValueError):
            return None

    def summary(self) -> dict:
        s = self.stats
        return {"batches": s.batches, "lines": s.lines, "alerts": dict(s.alerts),
                "dropped": dict(s.dropped), "merged_urgent": s.merged_urgent,
                "busy_ms": round(s.busy_s * 1000, 1), "worst_batch_ms": round(s.worst_batch_s * 1000, 2),
                "pending": self.lanes.pending(), "tier_full": self.tier.full, "tier_diffs": self.tier.diffs}

    # -- the thread -----------------------------------------------------------------------------

    def start(self) -> Perception:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name=f"perception-{self.tag}", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2.0)
        if self.tail is not None:
            self.tail.close()

    def _run(self) -> None:
        try:
            self.backfill()
        except Exception:  # noqa: BLE001 - the ledger starts from the live lines instead
            pass
        while not self._stop.is_set():
            try:
                self.poll()
            except Exception:  # noqa: BLE001 - one bad read must not end the fast path
                pass
            self._stop.wait(self.poll_s)


def _iso(stamp: tuple | None) -> str:
    if stamp is None:
        return ""
    try:
        return game_calendar.iso(stamp[0], stamp[1], stamp[2])
    except ValueError:
        return ""


def _days_between(a: str, b: str) -> int:
    try:
        return game_calendar.days_between(a, b)
    except ValueError:
        return 0


def _mine(raw: bytes, kend: int, me: str) -> bool:
    """Whether a mod line's ``tag`` field is ``me`` (``tag=GER|`` or at the line's end)."""
    mark = b"|tag=" + me.encode()
    at = raw.find(mark, kend)
    end = at + len(mark)
    return at >= 0 and raw[end:end + 1] in (b"|", b"", b"\r")


def _ids(states: list) -> str:
    return ",".join(str(s) for s in sorted(set(states), key=str))


def _cores(seq: list[tuple], me: str) -> list[tuple[str, str]]:
    """(taker, state name) of the kind=27 lines that are a core state of ours.

    The mod's kind=27 limit (``FROM.FROM = { is_core_of = FROM }``) fires when the state is a core
    of the NEW controller: every one of rehearsal 6's 22 lines was a country taking back its own
    state (FRA Brittany and Var, D04 Auvergne..., ROM Morava, CRO Serbia), none a GER core. The
    mod prints the state's ctl line right after its 27, with the owner; a 27 whose next ctl to the
    same taker names another owner is not ours. A 27 that ends a batch is held for the next one
    (Perception.feed); a 27 with no ctl after it then keeps the old reading (a core of ours)."""
    out, used = [], set()
    for i, row in enumerate(seq):
        if row[0] != "27":
            continue
        _k, taker, name = row
        owner = ""
        for j in range(i + 1, len(seq)):
            if j not in used and seq[j][0] == "ctl" and seq[j][1] == taker:
                used.add(j)
                owner = seq[j][2]
                break
        if not owner or owner == me:
            out.append((taker, name))
    return out


def _list(items: list) -> str:
    unique = list(dict.fromkeys(items))
    named = ", ".join(str(s) for s in unique[:STATES_NAMED])
    return named + (f" and {len(unique) - STATES_NAMED} more" if len(unique) > STATES_NAMED else "")
