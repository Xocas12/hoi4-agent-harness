"""The pace of an unattended game: as fast as its LLM countries keep up with (#1567).

At speed 5 a war year runs at about 640 game days an hour (run U1459T, four LLM countries). Their
pictures of the world were then 17 game days old at the median, and each finished one to four
planning turns a month. In peace, or on a quiet front, the same speed costs nothing. So one
responder of the session, the owner, lowers the game speed while a country is behind and raises it
again, a step at a time, once all keep up. It uses the speed command alone: no pause.

What is measured, per seat (one file each in the clock folder, every TICK_S): the age in game days
of the save its world tree's sections were built from, the same for its pages, and how long a
wanted planning turn has been waiting, from the last one that finished. A seat at war that has had
something to plan for lately is held to BEHIND, and all of those together to MEDIAN; any other
(peace, a quiet front) to the QUIET pair. A seat that is stopped, offline or without a country is
left out, and so is a figure whose source has not moved for STUCK_S: a stuck seat never holds the
game.

When up, in war. A delay is wall seconds, so an age in game days grows with the pace: the game goes
a step faster only when the ages of the last minutes, times the ratio of the two paces, stay within
the same limits (#1579). Asking every seat to be young at the same moment never came true.

The start (#1614). A delay is known only once a save of this game has been read and its pages are
out. So a war begins at the slowest speed of the pacer's own, and the rules above begin once every
country at war has moved on to a newer save and newer pages, both within BEHIND. U1599A ran 90 s
at speed 5 first, 23 game days, and its pictures were old for the next half hour.

How far down. A game hour takes S + w seconds: S is the game's own GAME_SPEED_SECONDS for the
speed, w what this PC needs for the hour in this game, measured while it runs. No speed is chosen
that is predicted to run under FLOOR, or that was seen to lately. In the kept war runs (speed 1: 60
to 70 game days an hour, 2: about 200, 3: 290 to 490, 5: 640 to 720) that makes speed 2 the
lowest; a PC that runs slower than that by itself is not slowed at all.

The crawl (#1618): the one exception to FLOOR. One speed below that (speed 1, about 70 game days an
hour) is used at the start, and in war for a stretch of CRAWL_MAX_S at the longest when a country's
sections are expected to pass BEHIND before its next build is out. Only while the whole run, by
projection, still averages AVERAGE game days an hour in wall time, holds included; when it would
not, the game stays where it is and the log says so. The time spent so is in the totals.

Who else sets the speed. A clock hold puts back the speed it found, so nothing is read or sent
while one stands. A speed asked for with ``hoi4-harness clock speed`` or by an LLM's game_clock is
the new top speed. Any other change of a speed this module set was made in the game by a person:
the speed then stays theirs until ``hoi4-harness clock speed``. With a person at a seat, or a clock
a person owns, no Pacer is made (cli._pacer_setup).
"""

from __future__ import annotations

import json
import os
import re
import statistics
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path

from . import clock as game_clock
from . import lockfile
from .game_calendar import day_number

AUTO, OFF = "auto", "off"
MODES: tuple[str, ...] = (AUTO, OFF)
_WORDS = {"none": OFF, "no": OFF, "false": OFF, "never": OFF, "on": AUTO, "yes": AUTO, "default": AUTO}

TICK_S = 5.0
#: Game days an hour no chosen speed may run under (the v1 limit).
FLOOR = 130.0
#: The game's own NGame.GAME_SPEED_SECONDS: seconds per game hour at speeds 1 to 5, before what
#: the PC needs for the hour.
SPEED_SECONDS = (2.0, 0.5, 0.2, 0.1, 0.0)
#: 3600 seconds an hour over 24 game hours a day.
_DAYS_AN_HOUR = 150.0

MEASURES = ("sections", "pages", "turn")
#: Game days, for the seats at war with something to plan for: past BEHIND one seat slows the game;
#: so does a median over all of them past MEDIAN. Both are the run's own limits (#1579).
BEHIND = {"sections": 7.0, "pages": 30.0, "turn": 15.0}
MEDIAN = {"sections": 3.0, "pages": 10.0}
#: Their ages are judged over this many running seconds, once there are WAR_FULL_S of them.
#: The median has to be over its limit for OVER_S on end: between two saves it moves by a day.
WAR_WINDOW_S, WAR_FULL_S, OVER_S = 150.0, 120.0, 30.0
#: The others: at QUIET_KEEPS_UP or under they let the game go faster.
QUIET_BEHIND = {"sections": 45.0, "pages": 90.0}
QUIET_KEEPS_UP = {"sections": 30.0, "pages": 60.0}
#: A seat at war with nothing to plan for these many game days is on a quiet front.
QUIET_DAYS = 10
#: Running seconds without a newer save, page round or finished turn after which that figure is
#: left out. Twice the longest gap between two saves read in U1459T (270 s): a slow seat is not a
#: stuck one.
STUCK_S = 600.0
#: #1618: what the whole run has to average, in game days an hour of wall time, for a crawl to be
#: allowed: the v1 limit (FLOOR) and a margin. A run shorter than RUN_S is projected to RUN_S.
AVERAGE, RUN_S = 150.0, 3600.0
#: What is left of a speed's own pace over wall time with saves, holds and stutter: in the slowest 10
#: minutes of U1599A 162 game days an hour of 193. A projection must not promise more.
RUNS = 0.82
#: A crawl ends after CRAWL_MAX_S: in U1599A 95 of 100 watch passes took under 180 s, so the next
#: picture is out by then or is not waited for. It lasts CRAWL_MIN_S at least and the next one
#: begins CRAWL_REST_S after it at the earliest, and twice as long (to CRAWL_REST_MAX_S) after each
#: one that ended with a country still late: where crawling does not help, it soon stops.
CRAWL_MAX_S, CRAWL_MIN_S, CRAWL_REST_S, CRAWL_REST_MAX_S = 180.0, 60.0, 180.0, 1440.0
#: Game hours at speed 1 before what this PC needs for one is worked out there.
CRAWL_HOURS = 20
#: It ends early once every country's sections are expected to stay this many game days under BEHIND.
CRAWL_CLEAR = 1.0
#: The longest the start lasts, in running seconds: a country that never gets there is as good as
#: stuck (STUCK_S), and the ordinary rules take over.
OPEN_MAX_S = 600.0
#: Seconds between a step of the pacer's own and a further step down: a slower game shows in the
#: figures only once the next save is read. A speed somebody else set is no step of its own: the
#: figures were bad before it (#1614).
DOWN_WAIT_S = 90.0
#: Seconds all must keep up before a step up (in war: seconds since the last change); doubled, to
#: UP_WAIT_MAX_S, each time a step up had to be taken back within RELAPSE_S.
UP_WAIT_S, UP_WAIT_MAX_S, RELAPSE_S = 60.0, 600.0, 300.0
#: How long the pace seen at a speed is believed over the prediction.
SEEN_S = 600.0
#: The pace is measured over at least this long, and over at most the last WINDOW ticks.
MEASURE_S, WINDOW = 20.0, 12
#: A seat's file, or the owner's mark, older than this is of a responder that is gone.
GONE_S = 30.0
#: Seconds without an answer from the game before the log says so: under load an answer now and
#: then takes longer than the clock waits, and that tick is only left out.
MISSED_S = 30.0
#: Seconds between two lines of totals.
TOTAL_S = 600.0
RECORD = "pace.json"
_STAMP = re.compile(rb"\]\[(\d+)\.(\d+)\.(\d+)\.(\d+)\]")


def word(value) -> str:
    """The mode a word names; ValueError for one that names none."""
    w = str(value if value is not None else AUTO).strip().lower()
    w = _WORDS.get(w, w)
    if w not in MODES:
        raise ValueError(f"pace={value!r}: the pace setting is one of {', '.join(MODES)}")
    return w


def setting(args=None, profile=None) -> str:
    """The session's setting: ``--pace``, then the profile's ``pace``, then ``auto``."""
    for value in (getattr(args, "pace", None), getattr(profile, "pace", None)):
        if value:
            return word(value)
    return AUTO


def describe(mode: str) -> str:
    return f"pace={word(mode)}: " + (
        "with nobody playing a country the harness lowers the game speed while an LLM country is "
        f"behind, under {FLOOR:g} game days an hour only for short stretches, and raises it again; "
        "with a person in the game it never touches the speed" if word(mode) == AUTO
        else "the harness never changes the game speed by itself")


def predicted(speed: int, own_s: float) -> float:
    """Game days an hour at ``speed`` on a PC that needs ``own_s`` seconds for a game hour."""
    return _DAYS_AN_HOUR / max(1e-3, SPEED_SECONDS[speed - 1] + own_s)


# --- what a seat says ----------------------------------------------------------------------------

def _days(earlier, later) -> int | None:
    try:
        return day_number(later) - day_number(earlier)
    except (TypeError, ValueError):
        return None


class Seat:
    """One responder's figures, read from it every tick."""

    def __init__(self, responder):
        self.r = responder
        self._ended = getattr(responder, "_plan_ended", None)
        self._since: str | None = None              # the day the turn wanted now was first wanted,
        self._wanted_day: str | None = None         # and the last day one was wanted

    def _skip(self) -> str:
        if getattr(getattr(self.r, "llm_health", None), "state", "online") == "offline":
            return "its LLM is offline"
        ledger = getattr(getattr(self.r, "perception", None), "ledger", None)
        if self.r.tag in (getattr(ledger, "capitulated", None) or {}):
            return "it has no country of its own (it capitulated)"
        return ""

    def read(self, now: float) -> dict:
        r, today = self.r, self.r._now_date()
        tree = getattr(getattr(r, "sight", None), "tree", None)
        save = str(getattr(getattr(tree, "last", None), "save_date", "") or "")
        page = str((getattr(tree, "last_pages", None) or ("",))[0] or "")
        ended = getattr(r, "_plan_ended", None)
        if ended != self._ended or (_days(self._wanted_day, today) or 0) < 0:
            # a turn finished, or an earlier save was loaded: a turn wanted now waits from today
            self._ended, self._since = ended, None
        thread = getattr(r, "_job_thread", None)
        wanted = getattr(r, "_job", None) is not None or (thread is not None and thread.is_alive())
        self._since = (self._since or today) if wanted else None
        if wanted:
            self._wanted_day = today
        recent = self._wanted_day is not None and abs(_days(self._wanted_day, today) or 0) <= QUIET_DAYS
        ages = {"sections": _days(save, today) if save else None,
                "pages": _days(page, today) if page else None,
                "turn": _days(self._since, today) if wanted else None}
        return {"tag": r.tag, "pid": os.getpid(), "t": now, "date": today,
                "ages": {k: max(0, v) for k, v in ages.items() if v is not None},
                # what has to move for a figure to count: its save, its page round, its turn
                "marks": {"sections": save, "pages": page, "turn": f"{ended} {self._since}"},
                "busy": bool(r.at_war() and recent), "war": bool(r.at_war()), "skip": self._skip()}


# --- the decision --------------------------------------------------------------------------------

class Controller:
    """Which speed the game should run at: no clock, no file, no game. ``now`` is seconds."""

    def __init__(self, log: Callable[[str], None] | None = None):
        self._log = log or (lambda text: None)
        self.own_s: float | None = None             # the PC's seconds for a game hour
        self._seen: dict[int, tuple[float, float]] = {}     # speed -> (pace, when)
        self._runs: deque = deque(maxlen=WINDOW)    # (seconds, game hours) between running ticks
        self._here = (0.0, 0.0)                     # (seconds, game hours) since the last change
        self._changed = float("-inf")
        self._stepped = float("-inf")               # the last change of the pacer's own
        self.opening = False                        # the start of a game: see ``open``
        self._open_from = 0.0                       # its first running second,
        self._first: dict[tuple, str] = {}          # and what each figure's mark was then
        self.crawls = True                          # #1618: may it go one speed under FLOOR at all?
        self.crawl = ""                             # '' or what the crawl now is for: start, war
        self._crawl_from = self._crawl_end = float("-inf")
        self._crawl_rest = CRAWL_REST_S
        self._crept = False                         # the start's own crawl is over: once a game
        self._crawl_no = False                      # "the average does not allow it" was said
        self.run = (0.0, 0.0)                       # wall seconds and game days since the first day
        self._built: dict[str, list] = {}           # tag -> [mark, when it came, the last gaps]
        self._raised = float("-inf")
        self._good: float | None = None
        self._ran_s = 0.0                           # running seconds in all
        self._war: deque = deque()                  # (running second, measure, age) in war
        self._over: float | None = None             # since when the median is over its limit
        self.up_wait = UP_WAIT_S
        self._moved: dict[tuple, list] = {}         # (tag, measure) -> [mark, running seconds]
        self.slow_for = ""                          # who keeps the game from going faster now
        self._out: dict[tuple, str] = {}            # what is left out, and why (said once)

    def ran(self, seconds: float, hours: float) -> None:
        """The game ran ``hours`` in ``seconds``, at one speed and with no hold."""
        self._runs.append((seconds, hours))
        self._here = (self._here[0] + seconds, self._here[1] + hours)
        self._ran_s += seconds
        for row in self._moved.values():
            row[1] += seconds

    def pace(self) -> float | None:
        """Game days an hour at the speed the game has now; None until measured."""
        seconds, hours = sum(s for s, _ in self._runs), sum(h for _, h in self._runs)
        return hours / 24 / seconds * 3600 if seconds >= MEASURE_S and hours > 0 else None

    def open(self) -> None:
        """A game begins: no country's delay is known yet (#1614)."""
        self.opening, self._open_from, self._crept = True, self._ran_s, False
        self._first.clear()

    def _measure(self, speed: int, pace: float) -> None:
        """What this PC needs for a game hour. At speed 1 that is a small part of the two seconds an
        hour takes, and the game's hours are whole: 20 s of it say nothing (0 or 0.5 s), so there
        it is taken over all of the time since the change, once CRAWL_HOURS have gone by (#1618)."""
        if speed == 1:
            seconds, hours = self._here
            if hours < CRAWL_HOURS:
                return
            pace = hours / 24 / seconds * 3600
        self.own_s = max(0.0, _DAYS_AN_HOUR / pace - SPEED_SECONDS[speed - 1])

    def speed_set(self, now: float, up: bool = False, own: bool = False) -> None:
        """The speed is another one from here (``own``: this controller's, else anybody's)."""
        if own:
            self._stepped = now
        self._runs.clear()
        self._here = (0.0, 0.0)
        self._war.clear()
        self._changed, self._good, self._over = now, None, None
        if up:
            self._raised = now

    def expected(self, speed: int, now: float) -> float | None:
        """Game days an hour at ``speed``: as seen there lately, else from what an hour costs. Never
        more than the game's own seconds per hour allow: speed 1 cannot run over 75 (#1583)."""
        pace, at = self._seen.get(speed, (0.0, float("-inf")))
        if now - at <= SEEN_S:
            return min(pace, predicted(speed, 0.0))
        return predicted(speed, self.own_s) if self.own_s is not None else None

    def _counted(self, seat: dict, measure: str) -> bool:
        key, mark = (seat["tag"], measure), str((seat.get("marks") or {}).get(measure, ""))
        row = self._moved.get(key)
        if row is None or row[0] != mark:
            self._moved[key] = [mark, 0.0]
            if self._out.pop(key, None):
                self._log(f"{seat['tag']}'s {_NAMES[measure]} count again: they moved on")
            return True
        if row[1] < STUCK_S:
            return True
        self._leave_out(key, f"{seat['tag']}'s {_NAMES[measure]}",
                        f"not moved on for {STUCK_S / 60:g} minutes")
        return False

    def _leave_out(self, key: tuple, what: str, why: str) -> None:
        if self._out.get(key) != why:
            self._out[key] = why
            self._log(f"{what} left out, so the game does not wait: {why}")

    def look(self, seats: list[dict]) -> tuple[list[tuple], bool]:
        """``(behind, the seats not at war keep up)``: ``behind`` has ``(age / limit, tag, measure,
        age, limit)``, the worst first. The ages of the seats at war go to the window."""
        behind, fine, worst, war = [], True, 1.0, False
        self.slow_for = ""
        for seat in seats:
            key = (seat["tag"], "seat")
            if seat.get("skip"):
                self._leave_out(key, seat["tag"], seat["skip"])
                continue
            self._out.pop(key, None)
            busy = bool(seat.get("busy"))
            war = war or busy
            limits, good = (BEHIND, {**BEHIND, **MEDIAN}) if busy else (QUIET_BEHIND, QUIET_KEEPS_UP)
            for measure, age in (seat.get("ages") or {}).items():
                if not self._counted(seat, measure) or measure not in limits:
                    continue
                if age > limits[measure]:
                    behind.append((age / limits[measure], seat["tag"], measure, age, limits[measure]))
                if busy:
                    self._war.append((self._ran_s, measure, age))
                else:
                    fine = fine and age <= good[measure]
                if age / good[measure] > worst:
                    worst, self.slow_for = age / good[measure], f"{seat['tag']} {_NAMES[measure]}"
        while self._war and (not war or self._ran_s - self._war[0][0] > WAR_WINDOW_S):
            self._war.popleft()
        return sorted(behind, reverse=True), fine

    def _full(self) -> bool:
        return bool(self._war) and self._ran_s - self._war[0][0] >= WAR_FULL_S

    def _ages(self, measure: str) -> list[float]:
        return [age for _, m, age in self._war if m == measure]

    def _late(self) -> tuple[float, str, float]:
        """``(median / limit, measure, median)`` of the measure furthest past its median limit."""
        medians = [(statistics.median(self._ages(m)), m) for m in MEDIAN if self._ages(m)]
        return max(((age / MEDIAN[m], m, age) for age, m in medians), default=(0.0, "", 0.0))

    def _fits_faster(self, ratio: float) -> bool:
        """Would the seats at war stay within the limits in a game ``ratio`` times as fast? A
        delay is wall seconds, so an age in game days grows with the pace. The ages are whole days:
        the median is taken within its day, or its rounding would be multiplied too."""
        medians = {m: statistics.median_grouped(self._ages(m)) for m in MEDIAN if self._ages(m)}
        return (self._full() and all(age * ratio <= MEDIAN[m] for m, age in medians.items())
                and all(age * ratio < BEHIND[m] for _, m, age in self._war))

    def _slowest(self, now: float) -> int | None:
        """The slowest speed that runs at FLOOR or over; while this PC is not measured, the slowest
        that could at all. None: every speed runs under it here."""
        for s in range(1, len(SPEED_SECONDS) + 1):
            pace = self.expected(s, now)
            if (predicted(s, 0.0) if pace is None else pace) >= FLOOR:
                return s
        return None

    def _waiting_for(self, seats: list[dict]) -> str:
        """The start: whose newer save or pages are still to come, '' once all are there."""
        out = []
        for seat in seats:
            if seat.get("skip") or not seat.get("war", seat.get("busy")):
                continue
            for measure in ("sections", "pages"):
                key = (seat["tag"], measure)
                mark = str((seat.get("marks") or {}).get(measure) or "")
                age = (seat.get("ages") or {}).get(measure)
                first = self._first.get(key) or self._first.setdefault(key, mark) or mark
                self._first[key] = first
                if age is None or mark == first or age > BEHIND[measure]:
                    out.append(f"{seat['tag']}'s {_NAMES[measure]}")
        return ", ".join(out)

    # -- the crawl (#1618) --

    def _average(self, now: float, slow: int, low: int, seconds: float) -> float:
        """Game days an hour over the whole run if the next ``seconds`` go at ``slow`` and the rest
        at ``low``."""
        wall, days = self.run
        pace = [predicted(s, 0.0) if self.expected(s, now) is None else self.expected(s, now)
                for s in (slow, low)]
        whole = max(RUN_S, wall + seconds)
        days += RUNS * (pace[0] * seconds + pace[1] * (whole - wall - seconds)) / 3600
        return days / whole * 3600

    def _note_builds(self, now: float, seats: list[dict]) -> None:
        for seat in seats:
            mark, row = str((seat.get("marks") or {}).get("sections") or ""), self._built.get(seat["tag"])
            if row is None:
                self._built[seat["tag"]] = [mark, now, deque(maxlen=5)]
            elif mark != row[0]:
                row[2].append(now - row[1])
                row[0], row[1] = mark, now

    def _will_be(self, now: float, low: int, seats: list[dict]) -> tuple[float, str]:
        """``(game days, tag)``: how old the oldest sections at war will be when their next build is
        out, at speed ``low``; a build later than usual is expected within a tick."""
        pace, worst = self.expected(low, now) or 0.0, (0.0, "")
        for seat in seats:
            age = (seat.get("ages") or {}).get("sections")
            if seat.get("skip") or not seat.get("busy") or age is None \
                    or (seat["tag"], "sections") in self._out:
                continue
            _mark, came, gaps = self._built[seat["tag"]]
            left = max(TICK_S, statistics.median(gaps) - (now - came)) if gaps else TICK_S
            worst = max(worst, (age + pace * left / 3600, seat["tag"]))
        return worst

    def _allowed(self, now: float, slow: int, low: int, seconds: float, why: str) -> bool:
        average = self._average(now, slow, low, seconds)
        if average >= AVERAGE:
            self._crawl_no = False
            return True
        if not self._crawl_no and not self.crawl:           # (at the end of a crawl the step says it)
            self._crawl_no = True
            self._log(f"speed {slow} is wanted ({why}) but not used: the run would average "
                      f"{average:.0f} game days an hour (limit {AVERAGE:g}); it stays at speed {low}")
        return False

    def _crawl(self, now: float, speed: int, top: int, seats: list[dict],
               start: tuple[int, str] | None) -> tuple[int, str] | None:
        """The step into or out of a crawl, or None when there is nothing to say. ``start``: what
        the start's rule says (``_open``), None when it is over."""
        low = self._slowest(now)
        if self.crawl and low is not None and speed >= low:
            self.crawl, self._crawl_end = "", now           # somebody else set the speed
        if not self.crawls or low is None or low < 2 or top < low:
            return (low or speed + 1, "no speed under it is used") if self.crawl else None
        slow = low - 1
        if start is not None:
            if self.crawl:
                return None if self._allowed(now, slow, low, TICK_S, start[1] or "the start") else (
                    low, "the run's average allows no more of it")
            if speed >= low and not self._crept \
                    and self._allowed(now, slow, low, CRAWL_MIN_S, start[1] or "the start"):
                self.crawl = "start"
                return slow, start[1] or "the start"
            return None
        if self.crawl == "start":
            return low, "the start is over"
        age, tag = self._will_be(now, low, seats)
        limit = BEHIND["sections"]
        text = f"{tag}'s sections are expected to be {age:.0f} game days old at speed {low}"
        if self.crawl:
            lasted = now - self._crawl_from
            if lasted >= CRAWL_MIN_S and age <= limit - CRAWL_CLEAR:
                self._crawl_rest = CRAWL_REST_S
                return low, f"no sections are expected to pass {limit - CRAWL_CLEAR:g} game days"
            why = (f"{CRAWL_MAX_S:g} s at speed {slow} are over" if lasted >= CRAWL_MAX_S else
                   "" if self._allowed(now, slow, low, TICK_S, text) else
                   "the run's average allows no more of it")
            if not why:
                return None
            self._crawl_rest = min(CRAWL_REST_MAX_S, 2 * self._crawl_rest)
            return low, f"{why}; the next one comes after {self._crawl_rest / 60:g} minutes at the earliest"
        if age <= limit:
            self._crawl_no = False
            return None
        if speed == low and now - self._crawl_end >= self._crawl_rest \
                and self._allowed(now, slow, low, CRAWL_MAX_S, text):
            self.crawl = "war"
            return slow, f"{text} (limit {limit:g})"
        return None

    def _open(self, now: float, speed: int, seats: list[dict]) -> tuple[int, str] | None:
        """The start's own rule, or None when it is over or has nothing to say."""
        if not self.opening:
            return None
        ran, left = self._ran_s - self._open_from, self._waiting_for(seats)
        if (not left and ran >= MEASURE_S) or ran >= OPEN_MAX_S:
            self.opening = False
            self._log(f"the start is over after {ran:.0f} s: " + (
                f"no longer waiting for {left}" if left else
                "every country at war has read a newer save and has its pages"
                if self._first else "no country is at war"))
            return None
        if not left:
            return None
        low = self._slowest(now)
        if low is not None and speed > low:
            return low, f"the start: waiting for the first newer picture ({left})"
        return speed, ""

    def decide(self, now: float, speed: int, top: int, seats: list[dict]) -> tuple[int, str]:
        """``(speed, why)``: the speed the game should have now; ``why`` is '' for no change."""
        behind, fine = self.look(seats)
        war = any(seat.get("busy") and not seat.get("skip") for seat in seats)
        self._good = (now if self._good is None else self._good) if fine and not war else None
        late = self._late()
        over_now = self._full() and late[0] > 1.0
        self._over = (now if self._over is None else self._over) if over_now else None
        pace = self.pace()
        if pace is not None:
            self._seen[speed] = (pace, now)
            self._measure(speed, pace)
            if speed < top and pace < 0.95 * FLOOR and not self.crawl:
                return speed + 1, (f"at speed {speed} this PC runs {pace:.0f} game days an hour, "
                                   f"under {FLOOR:g}")
        self._note_builds(now, seats)
        start = self._open(now, speed, seats)
        was = self.crawl
        step = self._crawl(now, speed, top, seats, start)
        if step is not None:
            self._crawl_from = self._crawl_from if was else now
            if step[0] > speed:
                self._crept = self._crept or self.crawl == "start"
                self.crawl, self._crawl_end = "", now
            return step
        if self.crawl:
            return speed, ""
        if start is not None:
            return start
        if pace is None:
            return speed, ""
        worst = bool(behind) and now - self._stepped >= DOWN_WAIT_S
        if worst or (self._over is not None and now - self._over >= OVER_S):
            over, why = late[0], _median_text(*late[1:])
            if worst:
                over, why = max(over, behind[0][0]), _behind(*behind[0][1:])
            fits = [s for s in range(1, speed) if self.expected(s, now) >= FLOOR]
            if not fits:
                return speed, ""
            if now - self._raised <= RELAPSE_S:
                self.up_wait = min(UP_WAIT_MAX_S, self.up_wait * 2)
            elif now - self._raised > 2 * UP_WAIT_MAX_S:
                self.up_wait = UP_WAIT_S
            slow_enough = [s for s in fits if self.expected(s, now) <= pace / over]
            return max(slow_enough, default=min(fits)), why
        if speed < top and war:
            # a war in which every figure is left out (stuck) goes faster after the wait alone
            if fine and now - self._changed >= self.up_wait and (
                    not self._war or self._fits_faster(self.expected(speed + 1, now) / pace)):
                return speed + 1, "the ages stay within the limits at that speed too"
        elif speed < top and self._good is not None and now - self._good >= self.up_wait:
            return speed + 1, "every LLM country keeps up"
        return speed, ""


_CRAWLS = {"start": "at the start", "war": "sections about to be too old"}
_NAMES = {"sections": "sections", "pages": "pages", "turn": "planning turns"}


def _behind(tag: str, measure: str, age: float, limit: float) -> str:
    what = {"sections": "sections are from a save {} game days old",
            "pages": "pages are from a save {} game days old",
            "turn": "planning turn has been waiting for {} game days"}[measure]
    return f"{tag}'s {what.format(f'{age:g}')} (limit {limit:g})"


def _median_text(measure: str, age: float) -> str:
    return (f"the {_NAMES[measure]} of the countries at war are {age:g} game days old at the median "
            f"(limit {MEDIAN[measure]:g})") if measure else ""


# --- the totals: what the run report says ---------------------------------------------------------

def _tally(rec: dict, seats: list[dict], speed: int, seconds: float, hours: float) -> None:
    """Count one running tick: seconds and game hours at this speed, and every counted seat's
    ages, as ``{age: ticks}`` (JSON keys are strings)."""
    at = rec.setdefault("speeds", {}).setdefault(str(speed), {"s": 0.0, "h": 0.0, "ages": {}})
    at["s"], at["h"] = round(at["s"] + seconds, 1), at["h"] + hours
    for seat in seats:
        if seat.get("failed"):      # writes of its file that failed, by process: a restart counts anew
            rec.setdefault("unwritten", {})[f"{seat['tag']} {seat.get('pid')}"] = seat["failed"]
        if seat.get("skip"):
            continue
        group = at["ages"].setdefault("war" if seat.get("busy") else "quiet", {})
        for measure, age in (seat.get("ages") or {}).items():
            counts = group.setdefault(measure, {})
            counts[str(age)] = counts.get(str(age), 0) + 1


def _middle(counts: dict) -> tuple[int, int]:
    """``(median, worst)`` of ``{age: ticks}``."""
    rows = sorted((int(k), n) for k, n in counts.items())
    half, seen = sum(n for _, n in rows) / 2, 0
    for age, n in rows:
        seen += n
        if seen >= half:
            return age, rows[-1][0]
    return 0, 0


def totals(rec: dict) -> list[str]:
    """Lines for the log and the run report: the target, the pace, the time slowed with its
    reasons, and the ages at each speed."""
    speeds, slowed = dict(rec.get("speeds") or {}), dict(rec.get("slowed") or {})
    ran = sum(x["s"] for x in speeds.values())
    if not ran:
        return []

    def pace(x: dict) -> float:
        return x["h"] / 24 / x["s"] * 3600 if x["s"] else 0.0

    down = sum(slowed.values())
    out = [f"target: as fast as every LLM country keeps up, at no speed that runs under {FLOOR:g} game "
           f"days an hour but for the stretches named below; the game ran "
           f"{pace({'h': sum(x['h'] for x in speeds.values()), 's': ran}):.0f}"
           f" over {ran / 60:.0f} min (holds and pauses not counted)",
           (f"below the top speed for {down / 60:.1f} min ({100 * down / ran:.0f}%): " + ", ".join(
               f"{k} {v / 60:.1f} min" for k, v in sorted(slowed.items(), key=lambda x: -x[1])))
           if down else "never below the top speed"]
    for speed, x in sorted(speeds.items()):
        ages = "; ".join(
            f"{'at war' if group == 'war' else 'quiet'}: " + ", ".join(
                "{} median {} worst {}".format(
                    {"turn": "turn waiting", "pages": "pages"}.get(m, m), *_middle(counts[m]))
                for m in MEASURES if m in counts)
            for group, counts in sorted(x["ages"].items(), reverse=True) if counts)
        out.append(f"speed {speed}: {x['s'] / 60:.1f} min at {pace(x):.0f} game days an hour"
                   + (f"; ages in game days, {ages}" if ages else ""))
    crawled = dict(rec.get("crawled") or {})
    low = sum(crawled.values())
    out.append(f"under {FLOOR:g} game days an hour on purpose: {100 * low / ran:.0f}% of the time"
               + (f" ({low / 60:.1f} min in {rec.get('crawls') or 0} stretches: " + ", ".join(
                   f"{_CRAWLS[k]} {v / 60:.1f} min" for k, v in sorted(crawled.items())) + ")"
                  if low else ""))
    missed = dict(rec.get("unwritten") or {})
    out.append(f"seat file writes that failed after every retry: {sum(missed.values())}" + (
        " (" + ", ".join(f"{k.split()[0]} {n}" for k, n in sorted(missed.items())) + ")" if missed else ""))
    return out


# --- the record the responders share -------------------------------------------------------------

def _read(path: Path) -> dict:
    try:
        row = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return row if isinstance(row, dict) else {}


def asked(folder: Path, speed: int, *, command: bool = False) -> None:
    """A speed asked for through the harness is the new top speed. ``command``: with
    ``hoi4-harness clock speed``, which also gives back a speed a person had set by hand. Called
    with the clock folder's lock; nothing when no Pacer runs."""
    path = Path(folder) / RECORD
    rec = _read(path)
    if rec.get("top"):
        rec.update(top=speed, speed=speed, sent=None)
        if command:
            rec["hand"] = False
        game_clock._write_whole(path, rec)


class Pacer:
    """One responder's part: it writes its seat's figures, and while it is the owner it keeps the
    speed. ``seat``: something with ``read(now) -> dict`` (:class:`Seat`); ``hours()``: the game's
    hour number now, or None."""

    def __init__(self, clock: game_clock.Clock, folder: Path, tag: str, seat, hours: Callable,
                 *, log=None, mark=None, now: Callable[[], float] = time.time,
                 alive: Callable[[int], bool] = game_clock._pid_alive):
        self.clock, self.folder, self.tag = clock, Path(folder), tag.upper()
        self.seat, self._hours = seat, hours
        self._say, self._mark, self._now, self._alive = log or (lambda text: None), mark, now, alive
        self.me = f"{os.getpid()}-{self.tag}"
        self.controller = Controller(self._log)
        self._last: tuple | None = None             # (time, hour, speed) of the last running tick
        self._at: int | None = None                 # the speed the controller's figures are of
        self._said = ""
        self._missed: float | None = None           # since when the game has not answered
        self._gone: set[str] = set()
        self._failed = 0                            # writes of this seat's file refused to the end
        self._stop = threading.Event()
        self._tick_lock = threading.Lock()

    def _log(self, text: str) -> None:
        self._say(f"pace: {text}")

    def _once(self, text: str) -> None:
        if text != self._said:
            self._said = text
            if text:
                self._log(text)

    def _row(self, step: str, **fields) -> None:
        if self._mark is not None:
            try:
                self._mark("pace", step=step, **fields)
            except Exception:  # noqa: BLE001 - a mark is a note
                pass

    def _path(self) -> Path:
        return self.folder / f"{self.tag.lower()}.seat"

    def _locked(self):
        # a short wait: when a hold is being placed this tick is left out
        return game_clock._DirLock(self.folder / "lock", wait_s=0.5)

    def _seats(self) -> list[dict]:
        out, now, gone = [], self._now(), set()
        for path in sorted(self.folder.glob("*.seat")):
            row = _read(path)
            if not row.get("tag"):
                continue
            if now - float(row.get("t") or 0.0) > GONE_S or not self._alive(int(row.get("pid") or 0)):
                gone.add(row["tag"])
                continue
            out.append(row)
        for tag in sorted(gone - self._gone):
            self._log(f"{tag} left out, so the game does not wait: its responder is gone")
        self._gone = gone
        return out

    def _owner(self, rec: dict) -> bool:
        """Is this the responder that keeps the speed? It takes over from one that is gone."""
        if rec.get("owner") == self.me:
            return True
        if rec.get("owner") and self._now() - float(rec.get("t") or 0.0) <= GONE_S \
                and self._alive(int(rec.get("pid") or 0)):
            return False
        self._last = None
        self._log(f"{self.tag}'s responder keeps the game's speed from here")
        return True

    def tick(self) -> None:
        with self._tick_lock:
            if self._stop.is_set():
                return
            self.folder.mkdir(parents=True, exist_ok=True)
            row = {**self.seat.read(self._now()), "failed": self._failed}
            try:
                game_clock._write_whole(self._path(), row)
            except PermissionError:             # its figures stay those of the last tick (#1579)
                self._failed += 1
            try:
                with self._locked():
                    rec = _read(self.folder / RECORD)
                    if not self._owner(rec):
                        return
                    rec.update(owner=self.me, pid=os.getpid(), t=self._now())
                    try:
                        self._keep(rec)
                    finally:
                        game_clock._write_whole(self.folder / RECORD, rec)
            except game_clock.ClockRefused as exc:
                self._last = None
                if "clock-hold lock" in str(exc):
                    return
                self._missed = self._now() if self._missed is None else self._missed
                if self._now() - self._missed >= MISSED_S:
                    self._once(f"the speed is left alone: {exc}")

    def _held(self) -> bool:
        return bool(_read(self.folder / "state.json")
                    or game_clock.live_holds(self.folder, now=self._now, alive=self._alive))

    def _keep(self, rec: dict) -> None:
        """The owner's tick, with the folder's lock."""
        now = self._now()
        if self._held():
            self._last = None           # the speed is the hold's, and it puts back the one it found
            return
        why = self.clock.why_not()
        if why:
            raise game_clock.ClockRefused(why)
        state, game = self.clock.state(), self.clock.game_id()
        self._once("")
        self._missed = None
        if rec.get("game") != game or not rec.get("top"):       # another game: nothing set in it yet
            rec.update(game=game, top=None, speed=None, hand=False, acted=False, sent=None,
                       opened=False, began=None)
            self.controller.speed_set(now)
            self._last = None
        if state.paused or state.speed is None:
            self._last = None
            return
        if state.speed != rec.get("speed"):
            self._other_speed(rec, state.speed, now)
        elif rec.get("sent"):
            rec.update(sent=None, retried=False)                # the last command took
        if state.speed != self._at:     # also one the record knows: set with the clock command, or
            self.controller.speed_set(now)      # the LLM's tool (``asked``, another process; #1583)
            self._at, self._last = state.speed, None
        if not rec.get("opened"):       # once a game: an owner that takes over does not start again
            rec["opened"] = True
            self.controller.open()
        seats, hour, last = self._seats(), self._hours(), self._last
        self._last = (now, hour, state.speed) if hour is not None else None
        if last is not None and self._last is not None and last[2] == state.speed:
            seconds, hours = now - last[0], hour - last[1]
            if 0 < seconds <= 4 * TICK_S and hours >= 0:
                self.controller.ran(seconds, hours)
                _tally(rec, seats, state.speed, seconds, hours)
                if self.controller.crawl:
                    crawled = rec.setdefault("crawled", {})
                    crawled[self.controller.crawl] = round(
                        crawled.get(self.controller.crawl, 0.0) + seconds, 1)
                if state.speed < rec["top"] and not rec.get("hand"):
                    slowed = rec.setdefault("slowed", {})
                    key = self.controller.slow_for or "nobody now, before a step up"
                    slowed[key] = round(slowed.get(key, 0.0) + seconds, 1)
        if now - float(rec.setdefault("said", now)) >= TOTAL_S:
            rec["said"] = now
            self._total(rec)
        if rec.get("hand"):
            return
        if hour is not None:            # wall time and game days of this game, holds included
            if rec.get("began") is None or hour < rec["began"][1]:
                rec["began"] = [now, hour]
            self.controller.run = (now - rec["began"][0], (hour - rec["began"][1]) / 24)
        speed, reason = self.controller.decide(now, state.speed, rec["top"], seats)
        if speed != state.speed:
            self._set(rec, state.speed, speed, reason)

    def _other_speed(self, rec: dict, speed: int, now: float) -> None:
        """The game has a speed this record does not know."""
        sent = rec.get("sent") or {}
        if speed == sent.get("from") and not rec.get("retried"):
            rec.update(speed=speed, sent=None, retried=True)    # the command did not take: once more
        elif rec.get("acted"):
            if not rec.get("hand"):
                self._log(f"the speed was set to {speed} in the game, by hand: it is left alone from "
                          "here (hoi4-harness clock speed N gives it back)")
                self._row("hand", speed=speed)
            rec.update(speed=speed, hand=True, sent=None)
        else:                                   # nothing was ever set here: the speed to start from
            rec.update(top=speed, speed=speed)
        self.controller.speed_set(now)
        self._last = None

    def _set(self, rec: dict, was: int, speed: int, reason: str) -> None:
        now, pace = self._now(), self.controller.pace()
        target = self.controller.expected(speed, now)
        about = f"about {target:.0f} game days an hour; " if target is not None else ""
        before = f"it ran {pace:.0f}" if pace is not None else "not measured yet"
        # the record before the command: one whose ack is lost may have landed
        rec.update(speed=speed, acted=True, sent={"from": was})
        try:
            self.clock.set_speed(speed)
        except game_clock.ClockRefused as exc:
            if exc.seq is None:
                rec.update(speed=was, sent=None)
            raise
        self.controller.speed_set(now, up=speed > was, own=True)
        if self.controller.crawl:
            rec["crawls"] = (rec.get("crawls") or 0) + 1
        self._at = speed
        self._last = None
        self._log(f"game speed {was} to {speed} ({about}{before}): {reason}")
        self._row("set", was=was, speed=speed, top=rec["top"], why=reason,
                  target=None if target is None else round(target),
                  pace=None if pace is None else round(pace))

    def _total(self, rec: dict) -> None:
        for line in totals(rec):
            self._log(line)
        self._row("total", total={k: rec.get(k) for k in ("speeds", "slowed", "unwritten",
                                                          "crawled", "crawls")})

    def start(self) -> Pacer:
        def run() -> None:
            while not self._stop.wait(TICK_S):
                try:
                    self.tick()
                except Exception as exc:  # noqa: BLE001 - the pace is a help, never a blocker
                    self._once(f"{type(exc).__name__}: {exc}")

        threading.Thread(target=run, daemon=True, name=f"pace-{self.tag}").start()
        return self

    def close(self) -> None:
        """This seat stops: it counts no more, another responder keeps the speed, and the last one
        out puts the top speed back."""
        self._stop.set()
        with self._tick_lock:
            lockfile.remove(self._path())
            try:
                with self._locked():
                    rec = _read(self.folder / RECORD)
                    if rec.get("owner") != self.me:
                        return
                    self._total(rec)
                    rec.update(owner=None, pid=0)
                    try:
                        if not self._seats() and not rec.get("hand") and not self._held() \
                                and (rec.get("speed") or 0) < (rec.get("top") or 0) \
                                and rec.get("game") == self.clock.game_id():
                            self.clock.set_speed(rec["top"])
                            rec["speed"] = rec["top"]
                            self._log(f"no LLM country is left: back to game speed {rec['top']}")
                    finally:
                        game_clock._write_whole(self.folder / RECORD, rec)
            except game_clock.ClockRefused as exc:
                self._log(f"at the end the speed was left as it is: {exc}")


def log_hour(path) -> int | None:
    """The hour number of game.log's newest stamp, read from its end."""
    from .chat import LOG_TAIL_BYTES

    try:
        with Path(path).open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - LOG_TAIL_BYTES))
            y, m, d, h = (int(x) for x in _STAMP.findall(handle.read())[-1])
        return day_number(f"{y:04d}-{m:02d}-{d:02d}") * 24 + h
    except (OSError, TypeError, ValueError, IndexError):
        return None
