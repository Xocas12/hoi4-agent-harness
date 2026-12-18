"""Who the country is at war with, who has capitulated and who joined in, read live from game.log.

Rehearsal 2 (12-18): GER told the person "britain hasn't jumped in yet", "mopping up poland" a week
after Poland capitulated, and "france is getting crushed" at 0% French surrender. No chat or quick
prompt carried a summary of the war: ENG sat in a folded line past the INDEX's "Now" cut, every
reader dropped the mod's capitulation line (it has no ``other=``), and the INDEX itself was frozen
for 40-60 game days while the tick stalled. The model filled the gap from history.

:class:`WarLedger` is fed by the perception thread (perception.py), which keeps up with the game
whatever the tick does, and :func:`block` renders it as a short "State of the war" section for the
chat, quick, speak and plan prompts. The world file's INDEX renders the same block from the log
reader's GameState (:func:`from_state`).

Rehearsal 5 (12-18) put two more things in it. How each war began, from the ``evt`` lines: kind 1
(on_declare_war) names the declarer, kind 21 (on_war_relation_added: ROOT the attacker's side,
FROM the defender's) only the sides, not who joined. GER told its faction "greece just went to war
against us" when Italy had declared on Greece and GER came in on Italy's side. And each date's
age against the ledger's day ("since 1941-05-26, 6 weeks ago"): GER called six weeks "a couple
weeks back" and two months "a few weeks back".

Fog: it reads the ``war`` lines' ``tag``, ``enemy``, ``border`` and ``surr`` only (never ``divs``:
the enemy's exact division count), and ``evt`` lines, which name countries. Capitulations are
news to everyone in HoI4, and the mod only logs those that touch a harness country. ``surr`` (the
enemy's surrender progress) and the state line's own ``surr`` feed only the Conditional Surrender
lines (surrender.py, #394): the war screen shows every participant's surrender progress to every
player (waroverview_l_english.yml ``SURRENDER``).
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import date as _date

from . import surrender

#: Listed first in a list of countries, so ENG never hides among thirteen dominions.
MAJORS = ("ENG", "FRA", "SOV", "USA", "GER", "ITA", "JAP")
#: Names in one list before the rest are counted.
NAMED = 16
#: Map changes elsewhere (annexations, subjects, faction joins) kept, newest last.
WORLD_KEPT = 5
#: The block's title. No date in it: the prompt says today's date, and a stable title lets the
#: tier A diff resend the block only when something in it changed.
SECTION = "## State of the war"
TITLE = SECTION + " (live from the game log)"
#: A line dated more than this many days before the newest one read is a save loaded (the log's
#: own jitter is at most a day, perception._write_date). What happened after the loaded day is
#: another timeline and is dropped: a capitulation, a war, an entry or an annexation.
RELOAD_DAYS = 1
#: A war first seen at most this many days after a complete tick without it began then (the
#: mod ticks daily); after a longer gap (a later save loaded, the harness started mid-war) the
#: day it began is not known (#394).
START_GAP_DAYS = 2
#: The rule every prompt that carries the block gives the model (#371). The last sentence is for
#: third parties: rehearsals 2 and 3 both had GER say the Soviets were annexing the Baltics, a
#: 1940 fact of history that no line of either game showed.
RULE = ("Anyone not named here is not at war with you. What you know from history is not this game: "
        "say only what this shows, or hedge. What other countries did to each other (annexations, "
        "pacts, ultimatums, wars between them) you know only from the Lately elsewhere line and the "
        "news: if it is not there, you have not seen it, so say you don't know or haven't heard. "
        "Who started a war is what its line here says (you declared, they declared, which side "
        "attacks); where it says nothing, don't say who started it. Say how long ago something "
        "was from the age given beside its date.")
#: How many fronts the progress lines name, and the title they go under. They come from the front
#: history the observer keeps from the saves (frontreport.py): the provinces of the enemy's land we
#: hold and of ours it holds, so our own map, never an enemy number.
FRONTS_NAMED = 4
FRONTS_TITLE = "- How your fronts moved (your own map, from the saves up to {day}; not live):"
#: A front history whose newest save is this many days before the ledger's day is not shown: the
#: game autosaves monthly, so older than that is another session's file or a stalled observer.
FRONTS_MAX_AGE_DAYS = 62


def _order(tags) -> list[str]:
    tags = sorted(set(tags))
    return [t for t in MAJORS if t in tags] + [t for t in tags if t not in MAJORS]


def _names(tags) -> str:
    tags = _order(tags)
    out = ", ".join(tags[:NAMED])
    return out + (f" and {len(tags) - NAMED} more" if len(tags) > NAMED else "")


#: The kind 21 news line (baked.GameNews, perception): the two sides of a war and which one attacks;
#: who declared or who joined is not in the mod's line, so it is not said.
WAR_SIDES = "war: {a} and {b} at war ({a} on the attacking side)"
#: How a war of ours began, from the evt line that put the enemy on the list (``WarLedger.how``).
#: Kind 21 names the sides only: the country that joined may be either one (ENG joined POL's
#: defence and is logged as GER attacking ENG), so it says which side attacks, never who joined.
HOW = {
    ("1", "us"): "you declared war on them",
    ("1", "them"): "they declared war on you",
    ("21", "us"): "your side is the attacker",
    ("21", "them"): "their side is the attacker, you defend",
}


def ago(day: str | None, today: str | None) -> str:
    """How long before ``today`` game ``day`` was, in the words a player uses: "today", "3 days
    ago", "6 weeks ago", "2 months ago"; '' when either date is unknown or ``day`` is later."""
    if not day or not today:
        return ""
    try:
        n = (_date.fromisoformat(str(today)[:10]) - _date.fromisoformat(str(day)[:10])).days
    except ValueError:
        return ""
    if n < 0:
        return ""
    if n == 0:
        return "today"
    if n < 14:
        return f"{n} day{'s' if n > 1 else ''} ago"
    if n < 60:
        return f"{round(n / 7)} weeks ago"
    months = round(n / 30.44)
    if months < 24:
        return f"{months} months ago"
    return f"{round(n / 365.25)} years ago"


def with_age(day: str, today: str | None) -> str:
    """``1941-05-26`` or ``1941-05-26, 6 weeks ago``."""
    age = ago(day, today)
    return f"{day}, {age}" if age else day


def _by_since(tags, since: dict[str, str], today: str | None = None,
              how: dict[str, str] | None = None) -> str:
    """``ENG, AST, CAN (since 1939-09-03); DEN (since 1940-01-28)``: one group per start date
    (and per way the war began, ``how``), each date with its age before ``today`` when given."""
    groups: dict[tuple[str, str], list[str]] = {}
    for tag in tags:
        groups.setdefault((since.get(tag) or "", (how or {}).get(tag, "")), []).append(tag)
    parts = []
    for day, began in sorted(groups, key=lambda k: (k[0] == "", k)):
        names = _names(groups[(day, began)])
        what = f"since {with_age(day, today)}" if day else "start not in the log"
        # ", " not "; ": chat_facts reads a "; " as the end of one event.
        parts.append(f"{names} ({what}{', ' + began if began else ''})")
    return "; ".join(parts)


def block(me: str, *, enemies: dict[str, bool | None], since: dict[str, str],
          capitulated: dict[str, str], allies: dict[str, str] | None = None,
          world: list[tuple[str, str]] | None = None, complete: bool = True,
          title: str = TITLE, today: str | None = None,
          how: dict[str, str] | None = None) -> list[str]:
    """The State of the war lines.

    ``enemies``: tag -> shares a front (border) with us, None unknown. ``since``: tag -> the day
    the war began. ``capitulated``: tag -> the day it capitulated (any country; ``me`` for our
    own). ``allies``: tag -> the day it entered the war against one of our enemies. ``world``:
    (day, text) of map changes elsewhere. ``complete``: a whole day of war lines has been read,
    so a country not listed is really not at war with us. ``today``: each date gets its age
    before it. ``how``: tag -> how that war began (HOW)."""
    me = me.upper()
    lines = [title]
    beaten = {t: d for t, d in capitulated.items() if t != me}
    fighting = {t: b for t, b in enemies.items() if t not in beaten and t != me}
    if me in capitulated:
        lines.append(f"- YOU capitulated on {with_age(capitulated[me], today)}")
    if not fighting and not any(t in enemies for t in beaten):
        lines.append("- At peace: at war with nobody" if complete
                     else "- No war seen in the log yet (no complete day of telemetry read)")
    else:
        lines.append(f"- At war with {len(fighting)}" + ("" if complete else " (so far: a day "
                                                          "of telemetry is not complete yet)"))
        front = [t for t, b in fighting.items() if b]
        rest = [t for t in fighting if t not in front]
        if front:
            lines.append("  - front: " + _by_since(front, since, today, how))
        if rest:
            lines.append(("  - no front: " if front else "  - ") + _by_since(rest, since, today, how))
    if beaten:
        ours = {t: d for t, d in beaten.items() if t in enemies or t in since}
        friends = {t: d for t, d in beaten.items() if t not in ours and t in (allies or {})}
        other = {t: d for t, d in beaten.items() if t not in ours and t not in friends}
        for label, group in (("Capitulated to your side (beaten, no longer fighting)", ours),
                             ("Capitulated on your side", friends), ("Capitulated elsewhere", other)):
            if group:
                lines.append(f"- {label}: " + ", ".join(
                    f"{t} {with_age(group[t], today)}" for t in sorted(group, key=lambda t: (group[t], t))))
    side = {t: d for t, d in (allies or {}).items() if t not in enemies and t != me}
    if side and fighting:
        lines.append("- Also fighting your enemies: " + _by_since(list(side), side, today))
    if world:
        lines.append("- Lately elsewhere: " + "; ".join(f"{with_age(day, today)} {text}"
                                                       for day, text in world[-WORLD_KEPT:]))
    lines.append(RULE if complete else RULE.split(". ", 1)[1])
    return lines


@dataclass
class _Tick:
    day: str
    enemies: dict[str, bool | None] = field(default_factory=dict)


class WarLedger:
    """The live war picture of one country, from the lines the perception thread reads.

    The mod prints, every telemetry tick, a ``state`` line, then one ``war`` line per enemy, then
    the ``div`` lines and always a ``divend``: a tick that reached its ``divend`` (or the next
    ``state``) is complete, and its war lines are every war. A declaration (evt 1) or an entry
    (evt 21) naming us puts the enemy on the list at once, a day before its war line."""

    def __init__(self, tag: str):
        self.tag = tag.upper()
        #: The last complete tick's enemies (tag -> front), None before the first one.
        self.enemies: dict[str, bool | None] | None = None
        self.since: dict[str, str] = {}
        self.capitulated: dict[str, str] = {}
        self.allies: dict[str, str] = {}
        self.world: deque[tuple[str, str]] = deque(maxlen=WORLD_KEPT)
        self.day = ""
        #: The last tick was closed by its ``divend``: its war lines were every war. A tick cut
        #: short by the next ``state`` line (an older mod, a torn read) is used but not trusted to
        #: say who we are *not* at war with.
        self.complete = False
        self._open: _Tick | None = None
        #: Enemies named by an evt (1, 21) -> the day, until a tick that began after it closes.
        self._declared: dict[str, str] = {}
        #: Enemy -> how the war began (a HOW value), from the first evt 1 or 21 naming us both.
        self.how: dict[str, str] = {}
        #: Surrender progress (0-1): our own from the state line, each enemy's from its war line;
        #: and the person's tag (cli.py sets it), for the Conditional Surrender lines (#394).
        self.own_surr: float | None = None
        self.enemy_surr: dict[str, float | None] = {}
        self.person: str | None = None
        #: Enemy -> the day the war with it began, only where the log showed it begin: a
        #: declaration or an entry (evt 1, 21), or a war line soon after a complete tick without
        #: it. ``since`` is the day the ledger first saw the war, which after a save loaded
        #: mid-war is not its start (#394).
        self.began: dict[str, str] = {}
        #: The day of the last complete tick (its ``divend``): "" until one, and after a reload.
        self._full_day = ""
        self._lock = threading.Lock()

    # -- feeding ------------------------------------------------------------------------------

    def line(self, kind: str, f: dict[str, str], day: str) -> None:
        """One mod line: ``kind`` (state, war, divend, evt, ...) and its fields, on game ``day``."""
        with self._lock:
            if day:
                if self.day and _days(day, self.day) > RELOAD_DAYS:
                    self._rewind(day)
                self.day = max(self.day, day)
            me = self.tag
            tag = f.get("tag", "").upper()
            if kind == "state" and tag == me:
                self._close(complete=False)
                self._open = _Tick(day)
                if "surr" in f:
                    self.own_surr = _progress(f.get("surr"))
            elif kind == "war" and tag == me:
                enemy = f.get("enemy", "").upper()
                if not enemy:
                    return
                if self._open is None:
                    self._open = _Tick(day)
                border = {"1": True, "0": False}.get(f.get("border", ""))
                self._open.enemies[enemy] = border
                if enemy not in self.since and self._full_day and day \
                        and 0 <= _days(self._full_day, day) <= START_GAP_DAYS:
                    self.began.setdefault(enemy, day)
                self.since.setdefault(enemy, day)
                if "surr" in f:
                    self.enemy_surr[enemy] = _progress(f.get("surr"))
            elif kind == "divend" and tag == me:
                self._close(complete=True)
            elif kind == "evt":
                self._event(f, day)

    def _rewind(self, day: str) -> None:
        """A save from ``day`` was loaded: forget what the ledger learned after it. Facts from
        before it stay (the save is of this campaign); who we are at war with waits for the next
        complete tick."""
        self.since = {t: d for t, d in self.since.items() if d <= day}
        self.capitulated = {t: d for t, d in self.capitulated.items() if d <= day}
        self.allies = {t: d for t, d in self.allies.items() if d <= day}
        self.world = deque(((d, t) for d, t in self.world if d <= day), maxlen=WORLD_KEPT)
        self._declared = {t: d for t, d in self._declared.items() if d <= day}
        self.how = {t: h for t, h in self.how.items() if t in self.since}
        self.began = {t: d for t, d in self.began.items() if d <= day}
        self._full_day = ""
        self.enemies, self.complete, self._open = None, False, None
        self.day = day

    def _close(self, complete: bool) -> None:
        if self._open is not None:
            self.enemies = dict(self._open.enemies)
            self.complete = complete
            if complete:
                self._full_day = self._open.day
            # A declaration on the tick's own day may have come after its war lines were printed.
            self._declared = {t: d for t, d in self._declared.items() if d >= self._open.day}
            self._open = None

    def _event(self, f: dict[str, str], day: str) -> None:
        me = self.tag
        a, b, code = f.get("tag", "").upper(), f.get("other", "").upper(), f.get("kind", "")
        if code == "2" and a:
            self.capitulated.setdefault(a, day)
            return
        if code in ("1", "21") and a and b:
            if me in (a, b):
                enemy = b if a == me else a
                self.since.setdefault(enemy, day)
                self.began.setdefault(enemy, day)
                self._declared.setdefault(enemy, day)
                # The mod prints evt 1 before evt 21 for the same war: the declaration wins.
                self.how.setdefault(enemy, HOW[(code, "us" if a == me else "them")])
                return
            # A third country entering a war against one of our enemies fights on our side (ITA
            # against ENG, 1940-04-04); so does one our enemy attacks.
            known = self._current()
            if b in known and a not in known:
                self.allies.setdefault(a, day)
            elif a in known and b not in known:
                self.allies.setdefault(b, day)
            return
        text = {"23": "{a} annexed {b}", "24": "{a} became a subject of {b}",
                "25": "{a} joined {b}'s faction"}.get(code)
        if text and a and b:
            self.world.append((day, text.format(a=a, b=b)))

    def _current(self) -> dict[str, bool | None]:
        known = dict(self.enemies or {})
        if self._open is not None:
            known.update(self._open.enemies)
        for tag in self._declared:
            known.setdefault(tag, None)
        return known

    # -- reading ------------------------------------------------------------------------------

    def at_war_with(self, tag: str) -> bool | None:
        """Whether we are at war with ``tag``: None before the first complete tick."""
        with self._lock:
            if tag.upper() in self._current():
                return True
            return False if self.complete else None

    def fighting(self) -> dict[str, bool | None]:
        """The enemies we are fighting now (not capitulated): tag -> shares a front with us (None
        unknown)."""
        with self._lock:
            return {t: b for t, b in self._current().items()
                    if t not in self.capitulated and t != self.tag}

    def text(self) -> str:
        """The State of the war block; '' before the ledger has seen anything."""
        with self._lock:
            if self.enemies is None and not self._declared and not self.capitulated:
                if self._open is None or not self._open.enemies:
                    return ""
            lines = block(self.tag, enemies=self._current(), since=self.since,
                          capitulated=self.capitulated, allies=self.allies,
                          world=list(self.world), complete=self.complete,
                          today=self.day or None, how=self.how)
            fighting = [t for t in self._current() if t not in self.capitulated and t != self.tag]
            extra = surrender.ledger_lines(self.tag, own=self.own_surr, enemies=self.enemy_surr,
                                           since=self.began, today=self.day or None,
                                           fighting=fighting, person=self.person)
            if extra:
                lines[-1:-1] = extra          # before the closing rule
            return "\n".join(lines)


def front_lines(history, fighting: dict, today: str) -> list[str]:
    """One line per enemy we are fighting (``fighting``: tag -> shares a front) with a known
    movement in the front history (frontreport.FrontHistory): what changed hands over the report's
    window and when the line last moved; a line that did not move is named only for a front or a
    major, not for every dominion. The model then need not guess whether a front is "getting
    crushed" (rehearsal 3 chat id 8 said so of a France that held for five more months). [] when
    the history is empty, or its newest save is after ``today`` or FRONTS_MAX_AGE_DAYS before it.
    """
    from . import frontreport as FR

    snaps = getattr(history, "snapshots", None) or []
    if not snaps or not today:
        return []
    last = snaps[-1].get("date") or ""
    age = FR.days_between(last, today)
    if age is None or age < 0 or age > FRONTS_MAX_AGE_DAYS:
        return []
    rows = []
    for tag in _order(t for t in fighting if t in snaps[-1].get("fronts", {})):
        m = FR._movement(history, tag, last)
        if not m.get("known"):
            continue
        w = m["window"]
        since = history.since.get(tag)
        if w["gained"] or w["lost"]:
            text = (f"  - vs {tag}: over {w['days']} days you took {w['gained']} provinces "
                    f"({w['gained_states']} states) and lost {w['lost']} ({w['lost_states']} states)")
            if since:
                text += f"; the line last moved on {since}"
            rows.append((0, text))
        elif m.get("unchanged_days") is not None and (fighting.get(tag) or tag in MAJORS):
            rows.append((1, f"  - vs {tag}: no province changed hands in {m['unchanged_days']} days"
                            + (" (a stalled front)" if fighting.get(tag) else "")))
    rows.sort(key=lambda r: r[0])
    if not rows:
        return []
    lines = [FRONTS_TITLE.format(day=last)] + [t for _k, t in rows[:FRONTS_NAMED]]
    if len(rows) > FRONTS_NAMED:
        lines.append(f"  - and {len(rows) - FRONTS_NAMED} more fronts")
    return lines


def with_fronts(text: str, lines: list[str]) -> str:
    """The State of the war ``text`` with the front lines put before its closing rule."""
    if not text or not lines:
        return text
    head, _sep, rule = text.rpartition("\n")
    return "\n".join([head, *lines, rule]) if head else text


def _progress(value: str | None) -> float | None:
    """The mod's ``surr`` (0-100, ``[?llmb_surr]``) as 0-1; None when the game did not expand it."""
    try:
        return max(0.0, float(value)) / 100.0
    except (TypeError, ValueError):
        return None


def _days(earlier: str, later: str) -> int:
    try:
        return (_date.fromisoformat(later) - _date.fromisoformat(earlier)).days
    except ValueError:
        return 0


def from_state(state, me: str, title: str) -> list[str]:
    """The same block from the log reader's GameState (adapters/logtail.py) for the INDEX: its
    ``wars`` and ``capitulations``. [] when the state has neither."""
    wars = list(getattr(state, "wars", None) or [])
    caps = dict(getattr(state, "capitulations", None) or {})
    if not wars and not caps:
        return []
    enemies = {w.against.upper(): w.borders for w in wars}
    since = {w.against.upper(): (w.since or "")[:10] for w in wars if w.since}
    known = getattr(state, "known", None)
    complete = bool(known("wars")) if callable(known) else True
    return block(me, enemies=enemies, since=since, capitulated=caps, title=title, complete=complete)
