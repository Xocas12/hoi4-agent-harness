"""When an LLM country speaks first, and how much it may say unprompted (#323).

Before #323 a country talked only when written to: game events queued plan jobs, the rare speak
turn ran on the reply deadline (25 s) and timed out, and the prompts said a player mostly stays
quiet. In the 12-17 run (GER and POL, four game years) not one chat line was sent.

``Initiative`` is the per-country schedule and budget:

* **Cadence.** A diplomacy check every ``every_days`` game days (the first one ``first_days`` after
  the responder first sees a date), and at once on a key event: a war declared on or by the
  country, a capitulation, a faction or subject change, a peace conference, a big battle won or
  lost (the front detectors: breakthrough, collapse, pocket, enemy offensive, a losing front).
* **Turn budget.** At most ``turns_per_hour`` own-initiative turns per real hour, at least
  ``turn_gap_s`` real seconds apart, so a run of events never eats the subscription.
* **Message budget.** Lines the country starts (a speak turn's, a plan job's, a reply turn's line
  to someone other than who wrote) count; a reply to whoever wrote does not. At most
  ``per_month`` such lines per game month, ``per_turn`` from one turn, and ``gap_s`` real seconds
  between two turns' lines. chat_policy's pair cap and credits still apply on top.

Only lines that were really sent count: ``admit`` picks what the budget allows, the caller sends
those, and ``record`` counts the ones the channel delivered, so a line chat_policy refuses does
not use up the month. The speak thread, the plan-job thread and the chat thread all use one
Initiative: hold ``lock`` across admit, send and record so two of them cannot both pass the gap.

The counts are kept in ``<run_dir>/initiative.json`` (written atomically) so a restarted
responder does not start over. The file carries the campaign it was written for (``campaign``,
from the play session's ``session.json``): a file left by another campaign is ignored (#362).

Key events carry their game date (``key_events_dated``) and age out (``fresh``): on 12-18 Italy's
mass declarations of April waited, undated, behind a shut speak path and reached the model in
October as current news (#362).
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from .chat import _norm
from .chat_policy import _MONTH_START, _game_day  # noqa: F401 - _MONTH_START for the tests

#: Game days between two diplomacy checks, and to the first one.
EVERY_DAYS = 30
FIRST_DAYS = 3
#: Own-initiative turns: per real hour, and the real seconds between two.
TURNS_PER_HOUR = 6
TURN_GAP_S = 90.0
#: Lines a country starts: per game month, from one turn, and real seconds between two turns'.
PER_MONTH = 5
PER_TURN = 2
GAP_S = 60.0
STATE_FILE = "initiative.json"
#: How old (game days, against the log's date now) a key event or a news line may be when a speak
#: turn is offered: older ones are dropped, not held for the next turn (#362).
KEY_MAX_AGE_DAYS = 14
NOTE_MAX_AGE_DAYS = 45

#: Alert kinds (responder wakes, the front detectors) that are news a player talks about.
KEY_ALERT_KINDS = frozenset({
    "relations", "breakthrough", "sector_collapsing", "army_collapsing", "pocket_forming",
    "front_losing", "enemy_offensive"})
#: News lines (baked.GameNews, the hooks' parsers) that are such news.
_KEY_NOTE = re.compile(r"^war:|peace conference|joined .+ faction|annexed|became a subject", re.I)

def game_day(date) -> int | None:
    """A game date ("1939-09-01", "1939.9.1.12") as a day number, or None (chat_policy's)."""
    return _game_day(date)


def game_month(date) -> str:
    parts = re.findall(r"\d+", str(date or ""))
    return f"{int(parts[0])}-{int(parts[1]):02d}" if len(parts) >= 2 else "?"


def _dated(item, default=None) -> tuple[str | None, str]:
    """``(date, text)`` from a news line: a ``(date, text)`` pair, or a bare string (undated)."""
    if isinstance(item, (tuple, list)) and len(item) == 2:
        return (item[0] or default), str(item[1] or "")
    return default, str(item or "")


def key_events_dated(alerts=(), notes=(), date=None) -> list[tuple[str | None, str]]:
    """``(game date, text)`` of the ``alerts`` (woken alerts, dated by their ``game_date``) and
    ``notes`` (news lines: ``(date, text)`` pairs or strings) a player would talk about now.
    ``date``: for an item that carries none (#362)."""
    out: list[tuple[str | None, str]] = []
    seen: set[str] = set()
    for a in alerts:
        if getattr(a, "kind", "") in KEY_ALERT_KINDS and a.text not in seen:
            seen.add(a.text)
            out.append((getattr(a, "game_date", None) or date, a.text))
    for n in notes:
        when, text = _dated(n, date)
        if _KEY_NOTE.search(text) and text not in seen:
            seen.add(text)
            out.append((when, text))
    return out


def key_events(alerts=(), notes=()) -> list[str]:
    """The texts among ``alerts`` (woken alerts) and ``notes`` (news lines) a player would talk
    about now."""
    return [text for _date, text in key_events_dated(alerts, notes)]


def fresh(items, today, max_days: int) -> list:
    """The ``(date, text)`` items at most ``max_days`` game days older than ``today`` (#362).
    An undated item, one dated after ``today`` (the fast path reads the log ahead of the tick),
    or no ``today``: kept."""
    now = game_day(today)
    if now is None:
        return list(items)
    out = []
    for item in items:
        when, _text = _dated(item)
        day = game_day(when)
        if day is None or now - day <= max_days:
            out.append(item)
    return out


class Initiative:
    """``due(date, key) -> reasons | None`` says when to offer a turn to speak first;
    ``admit(messages, date, replies_to)`` keeps what the budget allows."""

    def __init__(self, tag: str, run_dir: Path | str | None = None, *, every_days: int = EVERY_DAYS,
                 first_days: int = FIRST_DAYS, turns_per_hour: int = TURNS_PER_HOUR,
                 turn_gap_s: float = TURN_GAP_S, per_month: int = PER_MONTH, per_turn: int = PER_TURN,
                 gap_s: float = GAP_S, clock=time.time, campaign: str | None = None):
        self.tag = tag.upper()
        self.path = Path(run_dir) / STATE_FILE if run_dir else None
        self.every_days, self.first_days = every_days, first_days
        self.turns_per_hour, self.turn_gap_s = turns_per_hour, turn_gap_s
        self.per_month, self.per_turn, self.gap_s = per_month, per_turn, gap_s
        self.clock = clock
        #: Which campaign the state is for (#362): a state file written for another is ignored.
        self.campaign = campaign
        #: The game day of the last diplomacy check (None: no date seen yet).
        self.checked: int | None = None
        #: Real times of own-initiative turns, and [real time, game month] of lines sent.
        self.turns: list[float] = []
        self.sent: list[list] = []
        #: Held across admit, send and record by whoever sends (several threads share this).
        self.lock = threading.RLock()
        self._load()

    # --- state ---------------------------------------------------------------------------------

    def _load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if self.campaign is not None and data.get("campaign") != self.campaign:
                return              # another campaign's schedule and budget: not this one's
            self.checked = data.get("checked")
            self.turns = [float(t) for t in data.get("turns") or []]
            self.sent = [[float(t), str(m)] for t, m in data.get("sent") or []]
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _save(self) -> None:
        if self.path is None:
            return
        from .world_file import write_atomic

        with self.lock:
            text = json.dumps({"checked": self.checked, "turns": self.turns[-50:],
                               "sent": self.sent[-100:], "campaign": self.campaign})
            try:
                write_atomic(self.path, text)
            except OSError:
                pass

    # --- the cadence -----------------------------------------------------------------------------

    def turn_allowed(self) -> bool:
        now = self.clock()
        recent = [t for t in self.turns if now - t < 3600]
        if len(recent) >= self.turns_per_hour:
            return False
        return not recent or now - max(recent) >= self.turn_gap_s

    def check_due(self, date) -> bool:
        """Whether the regular diplomacy check is due on game ``date``."""
        day = game_day(date)
        if day is None:
            return False
        with self.lock:
            if self.checked is not None and day < self.checked:
                # The date went back: a reload, or a state left by an earlier campaign that got
                # further. Start the schedule and the budget over, rather than speak at once
                # (#362: a stale file fired a turn the moment the game launched).
                self.checked, self.turns, self.sent = None, [], []
            if self.checked is None:
                # The first check comes first_days after the first date seen.
                self.checked = day - self.every_days + self.first_days
                self._save()
            return day - self.checked >= self.every_days

    def due(self, date, key=()) -> list[str] | None:
        """The reasons for an own-initiative turn now, or None. ``key``: key events just seen."""
        key = list(key)
        regular = self.check_due(date)
        if not (key or regular) or not self.turn_allowed() or self.month_left(date) <= 0:
            return None
        reasons = list(key)
        if regular:
            reasons.append(f"it has been a while ({self.every_days} game days or more) since you "
                           "last took stock of your neighbours and rivals: a diplomacy check")
        return reasons

    def mark_turn(self, date) -> None:
        with self.lock:
            self.turns = [t for t in self.turns if self.clock() - t < 3600] + [self.clock()]
            day = game_day(date)
            if day is not None:
                self.checked = day
            self._save()

    # --- the message budget ----------------------------------------------------------------------

    def month_left(self, date) -> int:
        month = game_month(date)
        return self.per_month - sum(1 for _t, m in self.sent if m == month)

    def admit(self, messages, date, replies_to=()) -> tuple[list, list[tuple[str, str, str]]]:
        """``(kept, held)``: the messages the budget lets through now, and ``(to, text, reason)``
        for each one held back. A message to a party in ``replies_to`` is a reply: always kept.
        Addresses are compared the way the channel reads them ("player" is "person"). Nothing is
        counted here: pass what the channel really sent to ``record``."""
        with self.lock:
            kept, refused = [], []
            now = self.clock()
            last = max((t for t, _m in self.sent), default=None)
            if last is not None and now - last < self.gap_s:
                room = 0
                why = f"you spoke on your own {int(now - last)} s ago; give the others a moment"
            else:
                room = min(self.per_turn, self.month_left(date))
                why = (f"you have said enough on your own this game month ({self.per_month} lines)"
                       if self.month_left(date) <= 0 else
                       f"at most {self.per_turn} lines of your own at a time")
            replies = _replies(replies_to)
            for item in messages or []:
                if not isinstance(item, dict):
                    kept.append(item)                  # the channel refuses it with its reason
                    continue
                to = str(item.get("to") or "")
                if _norm(to) in replies:
                    kept.append(item)
                elif room > 0:
                    kept.append(item)
                    room -= 1
                else:
                    refused.append((to, str(item.get("text") or ""), f"not sent: {why}"))
            return kept, refused

    def record(self, sent_to, date, replies_to=()) -> int:
        """Count the lines the channel really sent (``sent_to``: their addressees) that the
        country started, i.e. not to a party in ``replies_to``. Returns how many were counted."""
        with self.lock:
            replies = _replies(replies_to)
            now, month = self.clock(), game_month(date)
            own = [to for to in sent_to if _norm(str(to or "")) not in replies]
            self.sent += [[now, month] for _to in own]
            if own:
                self._save()
            return len(own)


def _replies(replies_to) -> set[str]:
    return {_norm(str(p)) for p in replies_to or ()}
