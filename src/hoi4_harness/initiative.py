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

A key event about the person's country (``about_person``: a war declared by or on it, or its
capitulation; not the front alerts of that war) has a reserved turn: it skips the month budget and
the gap between turns here, and chat_policy's credits for one line, and it does not age out
until a speak turn has used it. In rehearsal 3 (12-18) GER said nothing on its own at the war on
its neighbour or at that neighbour's capitulation: two own lines had spent the credits, and the
events aged out before the window freed.

The person can ask for quiet: a chat answer's ``quiet_days`` (``set_quiet``) holds back every
own-initiative line and speak turn for that many game days, and for at least QUIET_MIN_WALL_S
real seconds unless the person writes to the country again first (``person_spoke``); replies
still go out, and ``quiet_days`` 0 lifts it. Rehearsal 5 (12-18): GER said "got it, keeping
quiet." and spoke unprompted two real minutes later ("yeah ok i'm back"): at speed the 30 game
days ran out in under a minute. After a quiet the person has not lifted, the first own line may
not announce the return (``RETURN``). ``TALK`` holds the presets of ``play-ai --talk``.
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
#: News lines (baked.GameNews, the hooks' parsers) that are such news. A war between two other
#: countries is one ("war: SOV declared war on FIN", diplomacy_claims), and so are the faction
#: joins the news windows show (world_news.py), guarantees and pacts (the diplo lines).
_KEY_NOTE = re.compile(r"^war:|peace conference|joined .+ faction|a country joined a faction|"
                       r"asked to join your faction|left .+ faction|created a faction|annexed|"
                       r"became a subject|non-aggression pact|guaranteed .+ independence", re.I)
#: The war lines about a country itself: a declaration by or on it, a capitulation. Not "entered a
#: war against", which every subject and ally of a belligerent logs once per enemy.
_OWN_WAR = re.compile(r"^war: \S+ (?:declared war on|capitulated)", re.I)

#: ``play-ai --talk``: how much an LLM country says on its own. ``initiative``: Initiative's
#: keywords, ``policy``: chat_policy.Policy's. "normal" is the defaults.
TALK = {
    "quiet": {"initiative": {"every_days": 60, "per_month": 2, "per_turn": 1},
              "policy": {"daily_credits": 1}},
    "normal": {"initiative": {}, "policy": {}},
    "chatty": {"initiative": {"every_days": 15, "per_month": 10, "per_turn": 3},
               "policy": {"daily_credits": 4}},
}
#: The most game days a chat answer's ``quiet_days`` may ask for.
QUIET_MAX_DAYS = 60
#: However fast the game runs, a quiet the person asked for holds this many real seconds (or until
#: the person writes again): at speed 5 a game month passes in 20 to 40 s (rehearsal 5, 12-18).
QUIET_MIN_WALL_S = 900.0
#: An own line after a quiet that announces the return ("yeah ok i'm back", rehearsal 5): a player
#: who was asked to shut up just talks again when there is something to say, or stays quiet.
#: The quiet has to be ours ("i've been quiet", "we went quiet"), not the front's ("the western
#: front has been quiet for weeks", #389 review).
RETURN = re.compile(
    r"\b(?:i'?m back|i am back|back again|we'?re back|"
    r"(?:i|we)(?:'ve|'m|'re|'d)?(?:\s+(?:have|had|am|are))?\s+(?:been|kept|keeping|stayed|staying|"
    r"went|gone|was|were)\s+(?:\w+\s+)?quiet|for (?:going|being|staying|keeping) (?:so )?quiet|"
    r"my silence|breaking (?:my|the) silence|quiet'?s over|done being quiet|"
    r"(?:you|u) still there|where(?:'d| did) (?:you|u) go)\b", re.I)
#: An own line to the person that checks whether they are still there (rehearsal 6, 12-19, chat
#: id 8, unprompted: "hey, you still there? things went sideways fast."): nobody asked, and a
#: player who has something to say just says it.
CHECK_IN = re.compile(r"\b(?:(?:you|u) still (?:there|around|alive|with me)|where(?:'d| did) (?:you|u) go|"
                      r"anyone (?:there|home))\b", re.I)
#: The person asking for quiet in their own words (rehearsal 6, chat id 4: "gonna focus for a bit,
#: keep it quiet, dont ping me unless its important"). The quick session that answered had no
#: ``quiet_days`` to set, so the harness reads the ask itself (``asked_quiet``).
#: Anchored (PR #401 review): "dont write off france yet", "stop talking about the soviets and tell
#: me about italy", "are you gonna be quiet about your plans?" ask nothing. A ping/message verb needs
#: "me" after it, and a quiet form must not take an "about X" object.
_NOT_ABOUT = r"(?!\s+(?:about|on|over|of|regarding)\b)"
QUIET_ASK = re.compile(
    rf"\b(?:keep (?:it )?quiet{_NOT_ABOUT}|(?:be|stay|go) quiet{_NOT_ABOUT}|"
    r"quiet for a (?:bit|while|sec|minute)|"
    r"(?:do ?n'?t|do not|stop|quit) (?:ping|messag|message|dm|bother|text|spam|talk(?:ing)? to|"
    r"writ(?:e|ing) to)\w* me\b|"
    r"no more (?:pings?|messages?|dms?|texts?|spam)\b(?!\s+(?:about|on|of)\b)|"
    rf"stop (?:talking|messaging|pinging|writing){_NOT_ABOUT}(?=\s*(?:$|[.!?,;]|for a|to me|pls|please))|"
    r"hold off (?:on )?(?:ping|messag|message|dm|text|writ|talk)\w*|hold off (?:for|a (?:bit|sec|while))\b|"
    r"radio silence|leave me alone|shut up for a (?:bit|while)|"
    r"(?:gonna|going to|need to) focus for a (?:bit|while)|going afk|afk for)", re.I)
#: The person lifting a quiet or telling us to talk: never an ask ("no need to keep it quiet
#: anymore", "you can stop being quiet now, dont stay quiet", "talk to me").
QUIET_LIFT = re.compile(
    r"\b(?:no need to (?:keep|stay|be|go)|(?:do ?n'?t|do not|stop|quit|no more) (?:keep(?:ing)?|"
    r"stay(?:ing)?|be(?:ing)?) (?:it |so )?quiet|stop being quiet|quiet'?s over|"
    r"(?:not|no longer) (?:busy|afk)|(?:any ?more|no longer)\b.{0,20}\bquiet|quiet\b.{0,20}\bany ?more|"
    r"talk to me|(?:you can|feel free to|go ahead and) (?:talk|write|ping|message|dm))", re.I)
#: Our own reply that accepts a quiet ("got it, radio silence", "keeping quiet"). It only counts
#: when the person's line is about quiet too (QUIET_CUE): GER's "won't bother you with the
#: details" to "how's the war going?" sets nothing (PR #401 review).
QUIET_ACK = re.compile(
    rf"\b(?:radio silence(?! from)|keeping (?:it )?quiet{_NOT_ABOUT}|"
    rf"(?:i'?ll|will|gonna) (?:be|stay|keep) quiet{_NOT_ABOUT}|"
    r"won'?t (?:bother|ping|message|dm) (?:you|ya|u)\b(?!\s+with)|"
    r"(?:i'?ll|will) leave you (?:to it|be|alone))", re.I)
#: The person's line is about quiet or being left alone, so our yes to it may set the quiet.
QUIET_CUE = re.compile(r"\b(?:quiet|ping\w*|focus\w*|busy|afk|bother\w*|silence|alone|brb|"
                       r"unless (?:it'?s|its) important)\b", re.I)
#: The game days a quiet the harness read from the person's words lasts (QUIET_MIN_WALL_S holds
#: whatever the speed).
QUIET_DEFAULT_DAYS = 30


#: The most real time a quiet asked for in minutes or hours may hold (#423).
QUIET_MAX_WALL_S = 4 * 3600.0
_NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                 "seven": 7, "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20,
                 "thirty": 30, "forty": 40, "forty-five": 45, "sixty": 60, "a few": 3,
                 "a couple": 2, "a couple of": 2, "couple": 2, "couple of": 2, "few": 3}
#: "for 5 minutes", "the next 15 mins", "a couple of hours", "half an hour", "10m".
QUIET_SPAN = re.compile(
    r"\b(?P<half>half an? hour)\b(?!\s+ago)|"
    r"\b(?:(?P<d>\d+(?:\.\d+)?)\s*(?:more\s+)?(?P<du>minutes?|mins?|hours?|hrs?)\b|"
    r"(?P<w>a couple(?: of)?|a few|couple(?: of)?|few|forty-five|an?|one|two|three|four|five|six|"
    r"seven|eight|nine|ten|fifteen|twenty|thirty|forty|sixty)\s+(?:more\s+)?"
    r"(?P<wu>minutes?|mins?|hours?|hrs?)\b)(?!\s+ago)",
    re.I)


def asked_wall_s(asked: str = "") -> float | None:
    """The real time the person's line asks the quiet to hold, in seconds ("hold off for 5
    minutes" -> 300), or None when it names no minutes or hours (#423: rehearsal 8's 5 minutes
    became 0 game days and no quiet at all). At most QUIET_MAX_WALL_S."""
    m = QUIET_SPAN.search(asked or "")
    if m is None:
        return None
    if m.group("half"):
        return 1800.0
    if m.group("d"):
        n, unit = float(m.group("d")), m.group("du").lower()
    else:
        n, unit = float(_NUMBER_WORDS.get(m.group("w").lower(), 0)), m.group("wu").lower()
    if n <= 0:
        return None
    seconds = n * (3600.0 if unit.startswith("h") else 60.0)
    return min(QUIET_MAX_WALL_S, seconds)


def asked_quiet(asked: str = "", answer: str = "") -> bool:
    """Whether the person's line ``asked`` asks for quiet, or our ``answer`` to it accepts one the
    line is about. A question ("can you keep it quiet?" stays an ask) counts too; "is it quiet over
    there?" does not match at all. A line that lifts the quiet ("no need to keep it quiet anymore")
    never counts, and our yes alone sets nothing: the person has to have said something about
    quiet."""
    asked = asked or ""
    if QUIET_LIFT.search(asked):
        return False
    return bool(QUIET_ASK.search(asked)
                or (QUIET_CUE.search(asked) and QUIET_ACK.search(answer or "")))


def talk(level: str | None) -> tuple[dict, dict]:
    """``(initiative keywords, policy keywords)`` for a ``--talk`` level (None: normal)."""
    preset = TALK.get((level or "normal").lower())
    if preset is None:
        raise ValueError(f"unknown talk level {level!r} (one of {', '.join(TALK)})")
    return dict(preset["initiative"]), dict(preset["policy"])


def about_person(text, person) -> bool:
    """Whether key event ``text`` is one that reserves a turn: a war line declaring war by or on
    the person's country ``person``, or its capitulation. Nothing else, however often it names
    the tag: the front alerts of a war on the person (breakthroughs, build-ups, pockets, a sector
    collapsing) come every few game days, and each one reserving a turn would let the country
    talk past every budget for the whole war (PR #382 review)."""
    person = str(person or "").upper()
    text = str(text or "")
    if not person or not re.search(rf"\b{re.escape(person)}\b", text):
        return False
    return bool(_OWN_WAR.match(text))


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


#: War notes that are not kept past NOTE_MAX_AGE_DAYS: every subject and ally of a belligerent
#: logs "entered a war against" once per enemy, and #362 lets that flood age out unread.
_ENTERED = re.compile(r"^war: \S+ entered (?:a war|wars) against", re.I)


def important(text) -> bool:
    """A news line that is a key event (``_KEY_NOTE``): it does not age out unread at
    NOTE_MAX_AGE_DAYS (rehearsal 5: the SOV-FIN war waited behind a shut speak path and went).
    Not the "entered a war against" lines (#362): a declaration says who started a war, those
    lines only who joined one."""
    text = str(text or "")
    return bool(_KEY_NOTE.search(text)) and not _ENTERED.search(text)


def key_events(alerts=(), notes=()) -> list[str]:
    """The texts among ``alerts`` (woken alerts) and ``notes`` (news lines) a player would talk
    about now."""
    return [text for _date, text in key_events_dated(alerts, notes)]


def fresh(items, today, max_days: int, keep=None) -> list:
    """The ``(date, text)`` items at most ``max_days`` game days older than ``today`` (#362).
    An undated item, one dated after ``today`` (the fast path reads the log ahead of the tick),
    no ``today``, or an item whose text ``keep(text)`` holds: kept."""
    now = game_day(today)
    if now is None:
        return list(items)
    out = []
    for item in items:
        when, text = _dated(item)
        day = game_day(when)
        if day is None or now - day <= max_days or (keep is not None and keep(text)):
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
        #: The game day until which the person asked for quiet (None: not asked).
        self.quiet_until: int | None = None
        #: The real time (``clock``) until which that quiet holds whatever the game date.
        self.quiet_wall_until: float | None = None
        #: The game date the person asked for quiet on, until they write again or the first own
        #: line after the quiet goes out (None: no quiet to come back from).
        self.quiet_asked: str | None = None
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
            quiet = data.get("quiet_until")
            self.quiet_until = int(quiet) if quiet is not None else None
            wall = data.get("quiet_wall_until")
            self.quiet_wall_until = float(wall) if wall is not None else None
            self.quiet_asked = data.get("quiet_asked")
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    def _save(self) -> None:
        if self.path is None:
            return
        from .world_file import write_atomic

        with self.lock:
            text = json.dumps({"checked": self.checked, "turns": self.turns[-50:],
                               "sent": self.sent[-100:], "campaign": self.campaign,
                               "quiet_until": self.quiet_until,
                               "quiet_wall_until": self.quiet_wall_until,
                               "quiet_asked": self.quiet_asked})
            try:
                write_atomic(self.path, text)
            except OSError:
                pass

    # --- the cadence -----------------------------------------------------------------------------

    def turn_allowed(self, gap: bool = True) -> bool:
        """Within the turns per hour, and (``gap``) ``turn_gap_s`` after the last turn."""
        now = self.clock()
        recent = [t for t in self.turns if now - t < 3600]
        if len(recent) >= self.turns_per_hour:
            return False
        return not gap or not recent or now - max(recent) >= self.turn_gap_s

    # --- the person's "be quiet" -------------------------------------------------------------------

    def set_quiet(self, date, days, wall_s: float = QUIET_MIN_WALL_S) -> int | None:
        """The person asked for quiet: no speak turn and no own line for ``days`` game days from
        ``date`` (at most QUIET_MAX_DAYS) and at least ``wall_s`` real seconds, whichever ends
        later; 0 ends a quiet asked earlier. Returns the last quiet game day, or None."""
        day = game_day(date)
        try:
            days = max(0, min(QUIET_MAX_DAYS, int(days)))
        except (TypeError, ValueError):
            return self.quiet_until
        with self.lock:
            if not days:
                self.quiet_until = self.quiet_wall_until = self.quiet_asked = None
            else:
                # The wall minimum holds even when the date is unknown or stale (rehearsal 5 set
                # the quiet from 1940-07-01 on a turn of 07-28: a month of it was already gone).
                self.quiet_until = day + days if day is not None else self.quiet_until
                self.quiet_wall_until = self.clock() + wall_s
                self.quiet_asked = str(date or "?")
            self._save()
            return self.quiet_until

    def set_quiet_wall(self, date, wall_s: float) -> float:
        """The person asked for quiet for ``wall_s`` real seconds ("hold off for 5 minutes",
        #423): no speak turn and no own line until then, whatever the game's speed, with no
        game-day part. Returns the real seconds it holds."""
        wall_s = max(0.0, min(QUIET_MAX_WALL_S, float(wall_s)))
        with self.lock:
            self.quiet_until = None
            self.quiet_wall_until = self.clock() + wall_s
            self.quiet_asked = str(date or "?")
            self._save()
        return wall_s

    def person_spoke(self, date) -> None:
        """The person wrote to the country again: the quiet's wall minimum is over (the game
        days they asked for still hold until a ``quiet_days`` 0 lifts them), and so is the care
        about how the first own line after the quiet reads: the person has written since, so
        ``after_quiet`` must not say they have not (#389 review)."""
        with self.lock:
            if self.quiet_wall_until is None and self.quiet_asked is None:
                return
            self.quiet_wall_until = None
            self.quiet_asked = None
            self._save()

    def quiet_left(self, date) -> int:
        """Game days of quiet the person asked for still to run on ``date`` (0: none)."""
        day = game_day(date)
        if self.quiet_until is None or day is None:
            return 0
        return max(0, self.quiet_until - day)

    def quiet_wall_left(self) -> float:
        """Real seconds of the quiet's wall minimum still to run (0: none)."""
        if self.quiet_wall_until is None:
            return 0.0
        return max(0.0, self.quiet_wall_until - self.clock())

    def quiet_reason(self, date) -> str:
        """Why the country is quiet on ``date`` ('' when it is not): the game days the person
        asked for, or the real minutes the quiet holds whatever the game's speed."""
        days, wall = self.quiet_left(date), self.quiet_wall_left()
        if not days and not wall:
            return ""
        if days:
            return f"the person asked for quiet: {days} more game days"
        return f"the person asked for quiet: {max(1, round(wall / 60))} more real minutes"

    def hushed(self, date) -> bool:
        """Whether the person's quiet holds on ``date``."""
        return bool(self.quiet_reason(date))

    def after_quiet(self, date) -> str | None:
        """The date the person asked for quiet on, when that quiet is over but the person has not
        written since and no own line has gone out after it; None otherwise."""
        if self.quiet_asked is None or self.hushed(date):
            return None
        return self.quiet_asked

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
                self.checked, self.turns, self.sent, self.quiet_until = None, [], [], None
                self.quiet_wall_until = self.quiet_asked = None
            if self.checked is None:
                # The first check comes first_days after the first date seen.
                self.checked = day - self.every_days + self.first_days
                self._save()
            return day - self.checked >= self.every_days

    def due(self, date, key=(), reserved: bool = False) -> list[str] | None:
        """The reasons for an own-initiative turn now, or None. ``key``: key events just seen.
        ``reserved``: one of them is about the person's country, so the month budget and the gap
        between turns do not hold it back (the turns per hour still do). While the person asked
        for quiet: None."""
        key = list(key)
        regular = self.check_due(date)
        if not (key or regular):
            return None
        hushed = self.quiet_reason(date)
        if hushed:
            # Rehearsal 6 (12-19): "dont ping me unless its important". A key event about the
            # person's own country (a war on it, its capitulation) is that; nothing else is.
            if not (reserved and key) or not self.turn_allowed(gap=False):
                return None
            return key + [f"{hushed}, unless it is important: this event touches their own "
                          "country, so you may write ONE short line to them about it, or nothing; "
                          "nothing else, and nothing to global"]
        if reserved and key:
            if not self.turn_allowed(gap=False):
                return None
        elif not self.turn_allowed() or self.month_left(date) <= 0:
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

    def admit(self, messages, date, replies_to=(), reserved: bool = False, person: str | None = None
              ) -> tuple[list, list[tuple[str, str, str]]]:
        """``(kept, held)``: the messages the budget lets through now, and ``(to, text, reason)``
        for each one held back. A message to a party in ``replies_to`` is a reply: always kept.
        Addresses are compared the way the channel reads them ("player" is "person"). Nothing is
        counted here: pass what the channel really sent to ``record``. ``reserved``: a turn on a
        key event about the person's country: at least one own line passes the gap and the month
        budget. While the person asked for quiet, only replies pass; after it, an own line that
        announces the return (RETURN) goes back to the model, until the person writes again.
        ``person``: the person's country tag; a line to it is a line to the person."""
        to_person = {"person", *([_norm(person)] if person else [])}
        with self.lock:
            kept, refused = [], []
            now = self.clock()
            last = max((t for t, _m in self.sent), default=None)
            quiet = self.quiet_reason(date)
            back = self.after_quiet(date)
            if quiet:
                # A reserved turn (a key event about the person's own country) may say one line
                # to them: "unless its important" (rehearsal 6). Nothing to anyone else.
                room = 1 if reserved else 0
                why = quiet
            elif reserved:
                room = max(1, min(self.per_turn, self.month_left(date)))
                why = f"at most {room} lines of your own at a time"
            elif last is not None and now - last < self.gap_s:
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
                elif back and RETURN.search(str(item.get("text") or "")):
                    # Not "not sent: ...": the send-back path gives it to the model once to fix.
                    refused.append((to, str(item.get("text") or ""),
                                    f"the person asked you to be quiet on {back} and has not "
                                    "written since: don't announce you're back or mention the "
                                    "quiet; just say what you have to say, or nothing"))
                elif room > 0 and (not quiet or _norm(to) in to_person):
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
            if own and self.after_quiet(date):
                self.quiet_asked = None          # the first own line after the quiet is out
            if own:
                self._save()
            return len(own)


def _replies(replies_to) -> set[str]:
    return {_norm(str(p)) for p in replies_to or ()}
