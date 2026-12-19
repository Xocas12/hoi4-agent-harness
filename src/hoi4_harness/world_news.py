"""What a player hears of the rest of the world, live from game.log: one feed for every prompt.

Rehearsal 5 (12-18, GER AI against a person as HAI, 1939-1942) showed the AI missing most of what
a human player's pop-ups say:

* wars between other countries (SOV-FIN, ITA-GRE, JAP-USA): the mod logs every declaration
  (``LLMB|v5|declare|for=GER|tag=SOV|target=FIN``) but it became a speak-only note that aged out
  after 45 game days; GER had 6 speak turns in 3 years and none mentioned them;
* other countries' World News windows (the USSR occupying eastern Poland, the Winter War, the
  Second Vienna Award, Japan's demands on Indochina, the Chinese warlords capitulating): 42 of the
  200 ``event`` lines were dropped because their ``tag`` was not GER's;
* faction joins: the mod's on_join_faction (evt kind 25) fired once for about 14 Axis joins; the
  joins that come from events and focuses show only as a news event (``news.289`` and others);
* ruling-party changes (evt kind 38): logged 15 times, read by nothing play-ai runs;
* and all of it reached only the speak prompt, never a chat reply, a quick answer or a plan job.

:func:`parse` turns one mod line into :class:`Item` s (plain words, the game day, a rank), and
:class:`WorldNews` keeps them, deduplicated, and renders the "World news" section that goes into
every prompt kind (chat, quick, plan, speak) beside the State of the war. The wars, capitulations
and map changes (declarations, evt 1/2/21/23/24/25) are the war ledger's (war_ledger.py): the
State of the war lists them, so this section leaves them out.

It also reads the ``diplo`` lines a later mod change adds (docs/llmb-diplo.md): guarantees,
non-aggression pacts, military access, lend-lease, faction joins and leaves, peace conferences,
low supply and encirclements, each started (``on=1``) or ended (``on=0``).

Volume: a section shows at most SHOWN items, most important first (wars involving a major,
faction changes, peace conferences, then guarantees and pacts, government changes, the rest), and
says how many more there are and of what kind; nothing is dropped without a count. An item stays
for KEEP_DAYS by rank (a faction join for a year, a minor news window for six weeks), counted from
the newest day read.

Fog: every line read here is something every player sees: a World News window, a declaration of
war, a faction join, a government falling. No foreign number is read.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from datetime import date as _date

from .war_ledger import MAJORS, ago

#: The section's title. No date in it, so the tier A diff resends it only when it changed.
SECTION = "## World news"
TITLE = SECTION + " (live from the game log; what other players see too)"
#: Items one prompt shows; the rest are counted by kind.
SHOWN = 14
#: Of those, the country's own events and the tick's notes shown at most (OWN_KINDS).
OWN_SHOWN = 4
OWN_KINDS = frozenset({"own", "note"})
#: Items kept at most (the oldest of the least important go first, counted in ``dropped``).
KEPT = 400
#: Ranks, most important first.
R_WAR_MAJOR, R_FACTION, R_TREATY, R_GOVERNMENT, R_NEWS, R_OWN = 0, 1, 2, 3, 4, 5
#: Game days an item stays, by rank: then it is old news.
KEEP_DAYS = {R_WAR_MAJOR: 365, R_FACTION: 365, R_TREATY: 180, R_GOVERNMENT: 90, R_NEWS: 60, R_OWN: 45}
#: What a counted kind is called in the "+N more" line.
KIND_NAMES = {
    "war": "wars", "faction": "faction changes", "peace": "peace conferences",
    "treaty": "guarantees and pacts", "access": "access and lend-lease", "government":
    "government changes", "news": "news windows", "own": "events of yours", "supply": "supply news",
    "nuke": "nuclear strikes", "note": "other news",
}
#: A line stamped this many days before the newest one read is a save loaded: what came after the
#: loaded day is another timeline (war_ledger.RELOAD_DAYS).
RELOAD_DAYS = 1
#: The one rule the section carries.
RULE = ("This is what every player saw of the world (pop-ups, World News windows, declarations). "
        "What other countries did that is not here or in the State of the war, you have not seen: "
        "say you haven't heard.")

_STAMP = re.compile(r"^\[[^\]]*\]\[(?P<y>\d{4})\.(?P<m>\d{1,2})\.(?P<d>\d{1,2})")
_KIND = re.compile(r"LLMB\|v\d+\|(?P<k>[a-z_]+)\|(?P<rest>.*)$")
_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")

#: The ``diplo`` line's kinds (docs/llmb-diplo.md): what each says started (on=1) and ended (on=0).
#: ``{a}`` the line's ``tag``, ``{b}`` its ``other``.
#: ``{a_s}``/``{b_s}`` their possessive ("GER's", "your"), ``{is}``/``{has}`` agree with ``{a}``.
DIPLO = {
    "guarantee": ("{a} guaranteed {b_s} independence", "{a_s} guarantee of {b} ended", "treaty"),
    "nap": ("{a} and {b} signed a non-aggression pact", "the non-aggression pact of {a} and {b} ended",
            "treaty"),
    "access": ("{a} got military access through {b}", "{a} lost military access through {b}", "access"),
    "lendlease": ("{a} {is} sending lend-lease to {b}", "{a} stopped lend-lease to {b}", "access"),
    "faction_join": ("{a} joined {b_s} faction", "{a} left {b_s} faction", "faction"),
    "faction_create": ("{a} created a faction", "{a_s} faction was dissolved", "faction"),
    "faction_leave": ("{a} left {b_s} faction", "{a} left {b_s} faction", "faction"),
    "peace": ("peace conference began: {a} (a winner) and {b} (a loser)",
              "peace conference ended: {a} (a winner) and {b} (a loser)", "peace"),
    "supply_low": ("{a_s} army is short of supply", "{a_s} army is supplied again", "supply"),
    "encircled": ("{a} {has} units encircled", "{a_s} encircled units are free or gone", "supply"),
    "at_peace": ("{a} made peace: at war with nobody now", "{a} made peace: at war with nobody now",
                 "peace"),
}
_DIPLO_RANK = {"treaty": R_TREATY, "access": R_GOVERNMENT, "faction": R_FACTION, "peace": R_FACTION,
               "supply": R_GOVERNMENT}

#: News windows that say who joined which faction with the tags in their own title
#: (localisation/english, 1.20): id -> (joiner, the faction's leader). Read from the game files.
FACTION_JOIN_NEWS = {
    "news.239": ("AST", "SOV"),
    "news.247": ("CAN", "GER"),
    "news.252": ("CAN", "GER"),
    "news.217": ("TUR", "ENG"),
    "news.245": ("USA", "AST"),
    "dod_news.2": ("CZE", "GER"),
    "dod_news.3": ("CZE", "SOV"),
    "lar_news.23": ("SPR", "ENG"),
    "lar_news.24": ("SPR", "GER"),
    "nsb_news.409": ("JAP", "GER"),
    "wuw_HUN_news_events.2": ("HUN", "GER"),
}
#: news.289 ("[alliance_applicant] joins the [alliance_inviter]'s faction", NewsEvents.txt:11358)
#: is sent to every country; the option the line's country took says how the join touches it:
#: 1 it is the inviter or the applicant, 2 nobody involved is at war, 3 an enemy of it, 4 the
#: faction is at war, 5 an ally of it. ``{t}`` the line's country.
NEWS_289 = {
    1: "{t} took a country into its faction, or joined one",
    2: "a country joined a faction (nobody involved is at war)",
    3: "a country joined a faction at war with {t}",
    4: "a country joined a faction that is at war",
    5: "a country joined a faction allied with {t}",
}
NEWS_289_MINE = {
    1: "a country joined your faction, or you joined one",
    3: "a country joined a faction at war with you",
    5: "a country joined a faction allied with you",
}
#: Other news windows about a faction join, found by their title.
_JOIN_TITLE = re.compile(r"\bjoins?\b.*\b(?:faction|axis|allies|comintern|alliance|pact|union|"
                         r"entente|initiative)\b|\bsigns the tripartite\b", re.I)
#: The capitulation window (CapitulationEvents.txt: "[Root.GetName] has capitulated").
CAPITULATED = "country_capitulated.0"
#: Country events that ask the faction leader to take a country in: generic.2 ("[From.GetNameDefCap]
#: seeks to join the [Root.GetFactionName]", Generic.txt) and WW_hungary.26 ("... Wishes to Join
#: Our Faction"); others by their title. The mod logs ROOT (the leader), not FROM (who asked), so
#: the joiner is not named (review of #392: rehearsal 5's two requests GER answered).
JOIN_REQUESTS = frozenset({"generic.2", "WW_hungary.26"})
_REQUEST_TITLE = re.compile(r"\b(?:seeks?|wishes|asks?|requests?) to join\b|\bjoin our faction\b", re.I)


@dataclass
class Item:
    day: str
    kind: str
    text: str
    rank: int
    key: str
    tags: tuple[str, ...] = ()
    count: int = 1
    #: A relation's latest state (a ``diplo`` line): the key has no day and no ``on``, and a new
    #: line about the same relation replaces the item instead of adding one (review of #392:
    #: a weekly ``supply_low`` filled the section).
    state: bool = False


def _iso(y, m, d) -> str:
    try:
        return _date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return ""


def line_day(line: str) -> str:
    """The game day of a game.log line's stamp, ISO; '' without one."""
    m = _STAMP.match(line or "")
    return _iso(m["y"], m["m"], m["d"]) if m else ""


_MONTHS = {m: n for n, m in enumerate(("january", "february", "march", "april", "may", "june", "july",
                                        "august", "september", "october", "november", "december"), 1)}


def iso_day(text) -> str:
    """A game date as the harness meets it, ISO ('' when it is not one): ``1940-10-09``,
    ``1940.10.9.12`` and the mod's ``[GetDateText]`` (`` 1:00, 18 December, 1939``), which read
    as ``[0001-00-21]`` when its numbers were taken in order (rehearsal 5)."""
    text = str(text or "").strip()
    if m := re.search(r"(\d{1,2})\s+([A-Za-z]+),?\s+(\d{4})", text):
        month = _MONTHS.get(m.group(2).lower())
        return _iso(m.group(3), month, m.group(1)) if month else ""
    if m := re.match(r"^(\d{4})[-.](\d{1,2})[-.](\d{1,2})", text):
        return _iso(*m.groups())
    return ""


def _fields(rest: str) -> dict[str, str]:
    out = {}
    for part in rest.rstrip("\r").split("|"):
        key, sep, value = part.partition("=")
        if sep and not value.startswith("["):        # an unexpanded token is unread
            out[key] = value.strip()
    return out


def _who(tag: str, me: str) -> str:
    return "you" if tag == me else tag


def _whose(tag: str, me: str) -> str:
    return "your" if tag == me else f"{tag}'s"


def _major(*tags) -> bool:
    return any(t in MAJORS for t in tags)


def _names_major(title: str) -> bool:
    """A news title names a major by its English name ("Germany Breaks Molotov-Ribbentrop Pact")."""
    from .chat_facts import mentions

    return any(t in MAJORS for _w, tags in mentions(title) for t in tags)


# --- event titles ---------------------------------------------------------------------------

def _title(events, ident: str, tag: str) -> str:
    """The event's English title with its scripted names filled in where the line says them
    (``[SOV.GetNameDefCap]`` -> SOV, ``[Root.GetName]`` -> the line's country); '' unknown."""
    if events is None:
        return ""
    try:
        event = events.catalog.get(ident)
        if event is None or not event.title:
            return ""
        raw = events._texts([event]).get(event.title, "") or ""
    except Exception:  # noqa: BLE001 - a title is a help, never a blocker
        return ""

    def name(m: re.Match) -> str:
        scope, fn = m.group(1), m.group(2)
        who = tag if scope.lower() in ("root", "this") else scope if _TAG.match(scope) else ""
        if not who:
            return "..."
        return f"{who}'s faction" if fn == "GetFactionName" else who

    text = re.sub(r"\[\??([A-Za-z0-9_]+)\.(Get[A-Za-z]+)\]", name, raw)
    text = re.sub(r"§.", "", text.replace("§!", ""))
    text = re.sub(r"\[[^\]]*\]|\$[^$]*\$", "...", text).replace("\\n", " ")
    return " ".join(text.split())


def _is_news(events, ident: str) -> bool:
    try:
        event = events.catalog.get(ident) if events is not None else None
    except Exception:  # noqa: BLE001
        event = None
    if event is not None:
        return event.kind == "news_event"
    return "news" in ident.lower() or ident == CAPITULATED


def _hidden(events, ident: str) -> bool:
    try:
        return bool(events is not None and getattr(events.catalog.get(ident), "hidden", False))
    except Exception:  # noqa: BLE001
        return False


def event_item(ident: str, n: int, tag: str, me: str, events=None, day: str = "") -> Item | None:
    """One ``event`` line: the event window ``tag`` answered with option ``n``. Every such line is
    a window the watching country saw (event_steer.py): its own events and the World News of the
    whole world. None for a hidden event (it shows no window)."""
    tag, me = tag.upper(), me.upper()
    if _hidden(events, ident):
        return None
    if ident == CAPITULATED:
        return Item(day, "war", f"war: {tag} capitulated", R_WAR_MAJOR if _major(tag) else R_FACTION,
                    f"cap|{tag}", (tag,))
    title = _title(events, ident, tag)
    if ident == "news.289":
        words = (NEWS_289_MINE if tag == me else {}).get(n) or NEWS_289.get(n, NEWS_289[4])
        text = words.format(t=tag) + f" (news.289{': ' + repr(title) if title else ''})"
        return Item(day, "faction", text, R_FACTION, f"ev|{ident}|{tag}|{day}", (tag,))
    if ident in FACTION_JOIN_NEWS:
        joiner, leader = FACTION_JOIN_NEWS[ident]
        return Item(day, "faction", f"{_who(joiner, me)} joined {_whose(leader, me)} faction ({ident})",
                    R_FACTION, f"join|{joiner}|{leader}", (joiner, leader))
    if title and _JOIN_TITLE.search(title) and _is_news(events, ident):
        return Item(day, "faction", f"news: '{title}' ({ident}): a country joined a faction",
                    R_FACTION, f"ev|{ident}|{day}")
    if tag == me:
        # Its own windows, worded as before (event_steer.Events.line).
        text = (events.line(ident, n, tag) if events is not None
                else f"event {ident}: you took option {n}")
        if ident in JOIN_REQUESTS or (title and _REQUEST_TITLE.search(title)):
            return Item(day, "faction", text + " (a country asked to join your faction; the log does "
                        "not say which)", R_FACTION, f"req|{ident}|{day}", (tag,))
        if not _is_news(events, ident):
            return Item(day, "own", text, R_OWN, f"own|{ident}|{n}", (tag,))
    elif not _is_news(events, ident):
        # Another country's own event (a country event, not a World News window): its window
        # shows on that country's screen only, so it is not news here (fog).
        return None
    # A World News window is sent to every country, and the mod logs the one that answered it
    # first: the line's tag is not the news's subject (review of #392: "The Fall of Moscow" came
    # with BEL, "The Fall of Paris" with AFG). Not named, and not ranked by it: a window ranks
    # higher when its title names a major.
    shown = f"'{title}' ({ident})" if title else ident
    rank = R_GOVERNMENT if title and _names_major(title) else R_NEWS
    return Item(day, "news", f"news: {shown}", rank, f"ev|{ident}|{day}")


# --- one line -------------------------------------------------------------------------------

def parse(line: str, me: str, events=None) -> list[Item]:
    """The items one game.log line makes, for the country ``me``; [] for a line that is none.

    Read here: ``declare`` (the war ledger also reads it), ``evt`` kinds 1, 2, 21, 23, 24, 25 (as
    the ledger's: ``kind`` "war"/"map", left out of the section), 34/35 (peace conference), 36 (a
    nuke) and 38 (ruling party), every ``event`` line, and the ``diplo`` lines."""
    m = _KIND.search(line or "")
    if not m:
        return []
    me = me.upper()
    day = line_day(line)
    kind, f = m["k"], _fields(m["rest"])
    a = f.get("tag", "").upper()
    if kind == "declare":
        b = f.get("target", "").upper()
        if f.get("for", me).upper() != me or not a or not b:
            return []
        return [Item(day, "war", f"war: {a} declared war on {b}", R_WAR_MAJOR if _major(a, b) else R_FACTION,
                     f"war|{a}|{b}|{day}", (a, b))]
    if kind == "event":
        try:
            n = int(f.get("opt", "0"))
        except ValueError:
            n = 0
        ident = f.get("id", "")
        item = event_item(ident, n, a, me, events, day) if ident and a else None
        return [item] if item else []
    if kind == "diplo":
        what = DIPLO.get(f.get("k", ""))
        if what is None or not a or f.get("for", me).upper() != me:
            return []
        b = f.get("other", "").upper()
        if "{b}" in what[0] and not b:
            return []
        on = f.get("on", "1") != "0"
        text = (what[0] if on else what[1]).format(
            a=_who(a, me), b=_who(b, me), a_s=_whose(a, me), b_s=_whose(b, me),
            **{"is": "are" if a == me else "is", "has": "have" if a == me else "has"})
        if f.get("k") == "faction_create" and b and on:
            text += f" with {_who(b, me)}"
        group = what[2]
        rank = _DIPLO_RANK[group]
        if group == "supply":
            rank = R_FACTION if a == me and on else R_NEWS
        elif group == "access" and me in (a, b):
            rank = R_TREATY
        return [Item(day, group, text, rank, f"diplo|{f.get('k')}|{a}|{b}", (a, b), state=True)]
    if kind != "evt":
        return []
    b, code = f.get("other", "").upper(), f.get("kind", "")
    if not a:
        return []
    if code == "1" and b:
        return [Item(day, "war", f"war: {a} declared war on {b}", R_WAR_MAJOR if _major(a, b) else R_FACTION,
                     f"war|{a}|{b}|{day}", (a, b))]
    if code == "2":
        return [Item(day, "war", f"war: {a} capitulated", R_WAR_MAJOR if _major(a) else R_FACTION,
                     f"cap|{a}", (a,))]
    if code in ("21", "23", "24", "25") and b:
        from .war_ledger import WAR_SIDES

        text = {"21": WAR_SIDES.format(a=a, b=b), "23": f"{a} annexed {b}",
                "24": f"{a} became a subject of {b}", "25": f"{a} joined {b}'s faction"}[code]
        return [Item(day, "map", text, R_FACTION, f"evt|{code}|{a}|{b}", (a, b))]
    if code in ("34", "35") and b:
        what = "began" if code == "34" else "ended"
        return [Item(day, "peace", f"peace conference {what}: {_who(a, me)} (a winner) and {_who(b, me)} "
                                   "(a loser)", R_FACTION, f"peace|{code}|{a}|{b}|{day}", (a, b))]
    if code == "36":
        return [Item(day, "nuke", f"{_who(a, me)} dropped a nuclear bomb", R_WAR_MAJOR,
                     f"nuke|{a}|{day}", (a,))]
    if code == "38":
        rank = R_TREATY if _major(a) else R_GOVERNMENT
        return [Item(day, "government", f"{_who(a, me)} changed its ruling party (a new government)", rank,
                     f"gov|{a}|{day}", (a,))]
    return []


def note_text(line: str, me: str, events=None) -> str | None:
    """The news note (baked.GameNews) of the lines this module reads that the old reader did not:
    other countries' event windows, a ruling party changing, a ``diplo`` line. None otherwise."""
    m = _KIND.search(line or "")
    if not m or m["k"] not in ("event", "diplo", "evt"):
        return None
    items = parse(line, me, events)
    if not items:
        return None
    if m["k"] == "evt" and items[0].kind != "government":
        return None                     # the old reader's (baked._WAR_KINDS, peace.py)
    return items[0].text


# --- the feed -------------------------------------------------------------------------------

#: Item kinds the State of the war shows (war_ledger.py): not repeated in this section.
LEDGER_KINDS = frozenset({"war", "map"})


@dataclass
class _Dropped:
    by_kind: dict[str, int] = field(default_factory=dict)


class WorldNews:
    """The feed of one harness country. ``line`` (the perception thread, and the backfill) and
    ``note`` (the tick's news notes from the plugins) add to it; ``text`` renders the section."""

    def __init__(self, tag: str, events=None):
        self.tag = tag.upper()
        #: event_steer.Events (titles); or ``events_fn`` returns it (the responder's news has it).
        self.events = events
        self.events_fn = None
        self.items: dict[str, Item] = {}
        self.day = ""
        self.dropped = _Dropped()
        self._lock = threading.Lock()

    def _events(self):
        if self.events is None and self.events_fn is not None:
            try:
                self.events = self.events_fn()
            except Exception:  # noqa: BLE001
                self.events = None
        return self.events

    def line(self, line: str) -> list[Item]:
        """Read one game.log line; the new items it made."""
        if "LLMB|v" not in (line or ""):
            return []
        items = [it for it in parse(line, self.tag, self._events()) if it.kind not in LEDGER_KINDS]
        if not items:
            return []
        with self._lock:
            return [it for it in items if self._add(it)]

    def note(self, day: str | None, text: str) -> Item | None:
        """A news note the tick read (the plugins' parsers: justifications, spies, volunteers, the
        focus moving on, its own losses). A war note is the State of the war's; a note already in
        the feed is not added again.

        A note is never taken for a save loaded (review of #392): the tick reads the log a second
        or more behind the perception thread, and its date can stand still (#362), so a note dated
        before ``self.day`` is lag, not another timeline. The notes are mostly the country's own
        bookkeeping, so they rank last (R_OWN) and at most OWN_SHOWN of them are shown."""
        text = str(text or "").strip()
        if not text or text.startswith(("war:", "world news:")):
            return None
        iso = iso_day(day) or self.day
        with self._lock:
            if any(it.text == text for it in self.items.values()):
                return None
            item = Item(iso, "note", text, R_OWN, f"note|{text}")
            return item if self._add(item, reload=False) else None

    def _add(self, item: Item, reload: bool = True) -> bool:
        if item.day:
            if reload and self.day and _days(item.day, self.day) > RELOAD_DAYS:
                self._rewind(item.day)
            self.day = max(self.day, item.day)
        known = self.items.get(item.key)
        if known is not None and item.state:
            # A relation's new state replaces the old one; the same state again is no news.
            if known.text == item.text:
                return False
            self.items[item.key] = item
            return True
        if known is not None:
            # The same window again (an ace promoted 79 times): counted, dated by the newest.
            if item.kind == "own":
                known.count += 1
                known.day = max(known.day, item.day)
            return False
        # The same words within a few days: DEN's ruling party logged three times one evening is
        # one change; three countries joining a faction one after another are counted (x3).
        for k, other in list(self.items.items()):
            if other.text == item.text and abs(_days(other.day, item.day)) <= 3:
                if other.kind == "note" and item.kind != "note":
                    # The tick's note of a line the perception thread reads late: the line's
                    # item (its kind and rank) replaces it.
                    del self.items[k]
                    break
                if item.kind == "faction":
                    other.count += 1
                    other.day = max(other.day, item.day)
                return False
        self.items[item.key] = item
        self._expire()
        return True

    def _rewind(self, day: str) -> None:
        self.items = {k: it for k, it in self.items.items() if not it.day or it.day <= day}
        self.day = day

    def _expire(self) -> None:
        if self.day:
            old = [k for k, it in self.items.items()
                   if it.day and _days(it.day, self.day) > KEEP_DAYS.get(it.rank, 60)]
            for k in old:
                del self.items[k]
        if len(self.items) > KEPT:
            order = sorted(self.items.items(), key=lambda kv: (-kv[1].rank, kv[1].day))
            for k, it in order[:len(self.items) - KEPT]:
                self.dropped.by_kind[it.kind] = self.dropped.by_kind.get(it.kind, 0) + 1
                del self.items[k]

    def current(self, today: str | None = None) -> list[Item]:
        """The items the section would show, most important first then newest, ledger kinds out."""
        today = iso_day(today) or self.day
        with self._lock:
            items = [it for it in self.items.values() if it.kind not in LEDGER_KINDS
                     and not (today and it.day and _days(it.day, today) > KEEP_DAYS.get(it.rank, 60))]
        return sorted(items, key=lambda it: (it.rank, _neg(it.day), it.text))

    def text(self, today: str | None = None, shown: int = SHOWN) -> str:
        """The World news section; '' when there is nothing to say."""
        items = self.current(today)
        if not items:
            return ""
        today = iso_day(today) or self.day or None
        lines = [TITLE]
        # The country's own events and notes: at most OWN_SHOWN, so they never crowd out what the
        # rest of the world did (review of #392: 12 of 14 lines were its own losses and focuses).
        own = [it for it in items if it.kind in OWN_KINDS]
        first = {id(it) for it in own[:OWN_SHOWN]}
        visible = [it for it in items if it.kind not in OWN_KINDS or id(it) in first]
        for it in visible[:shown]:
            when = it.day + (f", {ago(it.day, today)}" if ago(it.day, today) else "") if it.day else ""
            times = f" (x{it.count})" if it.count > 1 else ""
            lines.append(f"- {'[' + when + '] ' if when else ''}{it.text}{times}")
        rest = visible[shown:] + own[OWN_SHOWN:]
        if rest:
            counts: dict[str, int] = {}
            for it in rest:
                counts[it.kind] = counts.get(it.kind, 0) + 1
            what = ", ".join(f"{n} {KIND_NAMES.get(k, k)}" for k, n in
                             sorted(counts.items(), key=lambda kv: -kv[1]))
            lines.append(f"- +{len(rest)} more, older or less important ({what})")
        gone = sum(self.dropped.by_kind.values())
        if gone:
            lines.append(f"- ({gone} older items no longer kept)")
        lines.append(RULE)
        return "\n".join(lines)


def _neg(day: str) -> int:
    try:
        return -_date.fromisoformat(day).toordinal()
    except (TypeError, ValueError):
        return 0


def _days(earlier: str, later: str) -> int:
    try:
        return (_date.fromisoformat(later) - _date.fromisoformat(earlier)).days
    except (TypeError, ValueError):
        return 0
