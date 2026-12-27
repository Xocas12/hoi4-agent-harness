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

Rehearsal 6 (12-19, #398, tests/test_r6_world_news.py): GER said "haven't heard anything" of its own
military access through Bulgaria, its guarantee of Finland and its pact with Finland, the Second
Vienna Award and the Soviet-Japanese pact. Every one was in the feed, ranked below 14 faction
moves and peace conferences of minors that each held a top slot for a year, and the pact with
Finland had aged out after 180 days though it was still in force. So:

* the country's own relations in force (guarantees, pacts, access, lend-lease, its faction) are a
  block of their own, "Your standing relations", that never ages out: only an ``on=0`` line ends
  one (STANDING_SHOWN of them, the rest counted);
* a faction move or a treaty ranks by who is in it: two majors as a war of majors, one major or
  the country itself as a faction change, minors only as a treaty (kept 180 days);
* the newest NEWS_SHOWN news windows always show, whatever outranks them;
* one join is one item (the ``diplo`` line, the news window and the join request), and one peace
  conference is one item that says who won, who annexed the loser and what the country gained;
* a pact signed by two countries at war with the same enemy, or in one faction, is the mod's
  trigger reading allies, not a pact (FRA and POL, 1939-09-03), and a guarantee that ends with
  the guarantor at war beside the guaranteed country says so;
* the rule no longer tells the model to deny what it was counted in "+N more", and a chat turn
  can pull every kept item about the countries the person named (``asked_about``).

Parity wave 4a (C:/dev/hoi4-parity-audit.md D7, P9): two world-wide ``diplo`` kinds.
``k=war`` is every war pair no harness country is in or at war with (third countries answering a
call to arms were unseen: on_declare_war fires for the declarer only); it goes to the war ledger,
not this section. ``k=government`` is a ruling party changing anywhere, with the new party's name
and ideology: it replaces evt 38's nameless item, which covered only neighbours and enemies.

Fog: every line read here is something every player sees: a World News window, a declaration of
war, a faction join, a government falling. No foreign number is read.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

from . import game_calendar, playset_text
from .loctext import strip_codes
from .playset_countries import majors
from .war_ledger import MAJORS, ago

#: The section's title. No date in it, so the tier A diff resends it only when it changed.
SECTION = "## World news"
TITLE = SECTION + " (live from the game log; what other players see too)"
#: Items one prompt shows; the rest are counted by kind.
SHOWN = 14
#: Of those, the country's own events and the tick's notes shown at most (OWN_KINDS).
OWN_SHOWN = 4
OWN_KINDS = frozenset({"own", "note"})
#: The newest news windows always shown, whatever outranks them (rehearsal 6: the Second Vienna
#: Award was item 38 of 47 a month later).
NEWS_SHOWN = 3
#: The country's own relations in force: their own block, never aged out (rehearsal 6).
STANDING = "Your standing relations (in force now, however long ago they began):"
#: Rehearsal 6 had 15 at 1941-04-03 (5 faction members, 5 pacts and guarantees, 3 access, 2
#: lend-lease); lend-lease goes last.
STANDING_SHOWN = 20
STANDING_KINDS = ("faction", "treaty", "access")
#: The other items' sub-heading when the standing block is there.
RECENT = "What happened lately:"
#: Days within which two lines are one join or one peace conference.
SAME_DAYS = 3
#: States moving both ways between two countries within this many days: a front, not a handover.
FRONT_DAYS = 120
#: Items kept at most (the oldest of the least important go first, counted in ``dropped``).
KEPT = 400
#: Ranks, most important first.
R_WAR_MAJOR, R_FACTION, R_TREATY, R_GOVERNMENT, R_NEWS, R_OWN = 0, 1, 2, 3, 4, 5
#: Game days an item stays, by rank: then it is old news.
#: Rehearsal 7 (12-24): news windows were kept 60 days, so the Second Vienna Award (1940-07-23),
#: the Treaty of Craiova (07-28) and Bessarabia ceded (10-08) were gone when the person asked who got
#: Romania's land on 12-16, and GER said "nothing says romania lost land": NEWS_KEEP_DAYS below.
KEEP_DAYS = {R_WAR_MAJOR: 365, R_FACTION: 365, R_TREATY: 180, R_GOVERNMENT: 90, R_NEWS: 60, R_OWN: 45}
#: A World News window itself is kept this long, whatever its rank (others' lend-lease, also R_NEWS,
#: stays churn at 60 days).
NEWS_KEEP_DAYS = 365
#: What a counted kind is called in the "+N more" line.
KIND_NAMES = {
    "war": "wars", "faction": "faction changes", "peace": "peace conferences",
    "treaty": "guarantees and pacts", "access": "access and lend-lease", "government":
    "government changes", "news": "news windows", "own": "events of yours", "supply": "supply news",
    "civil": "civil wars", "border": "border wars",
    "nuke": "nuclear strikes", "note": "other news", "transfer": "states handed over", "side": "sides",
}
#: A line stamped this many days before the newest one read is a save loaded: what came after the
#: loaded day is another timeline (war_ledger.RELOAD_DAYS).
RELOAD_DAYS = 1
#: The one rule the section carries.
RULE = ("This is what every player saw of the world (pop-ups, World News windows, declarations). "
        "What is counted in a '+N more' line you did see, it is just not listed: if asked about it, "
        "say you'd have to check, not that you never heard. What other countries did that is neither "
        "here, nor counted, nor in the State of the war, you have not seen: don't confirm it.")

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

#: Two majors the mod logs as a pact with ally=1: on one side (rehearsal 7).
SAME_SIDE = ("{a} and {b} are on the same side now (allies or co-belligerents against a common "
             "enemy; the game counts them as at peace with each other)")
#: States going to their owner between two countries not at war (rehearsal 7).
HANDED = ("{frm} handed {n} state{s} over to {to} ({to}'s own now; no war between them in the log: "
          "a handover, a deal or an award, not a battle)")
#: Our states going to their owner (#494): the fact-check's partition of Poland, GER handing
#: SOV seven states on 1939-10-09, reached no prompt, and the guard cut "soviets took the eastern
#: half" as unsupported.
HANDED_OURS = ("you handed {n} state{s} over to {to} ({to}'s own now; you are not at war with them: "
               "a deal, a partition or an award, not a battle)")
TOOK_BACK = "{to} took back {n} of its own state{s} that you held"
#: Ownership moving between two other countries from one map reading to the next (#494): what a
#: player sees on the political map. "took over" backs a claim that one took the other's land.
OWNED = "{to} took over {n} state{s} {frm} owned (the political map, {since} to {day})"
#: The same, to a country that owned nothing before: released or created, not a conquest.
OWNED_NEW = ("{to} now owns {n} state{s} that {frm} owned before ({to} owned none: a country released "
             "or created; the political map, {since} to {day})")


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
    #: A relation's line said it started (``on=1``) or ended (``on=0``).
    on: bool = True
    #: A ``nap`` line the mod marked ``ally=1``: the two were already on one side (#396), so the
    #: pact is no news (``WorldNews._judge``, ``note_text``).
    ally: bool = False


def _iso(y, m, d) -> str:
    try:
        return game_calendar.iso(int(y), int(m), int(d))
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
    return any(t in majors(MAJORS) for t in tags)


def _faction_rank(me: str, *tags) -> int:
    """A faction move ranks as one when a major or the country itself is in it; minors' moves
    are a treaty's (rehearsal 6: LUX, HOL, INS, BEL and COG joining ENG's faction held top slots
    for a year)."""
    return R_FACTION if me in tags or _major(*tags) else R_TREATY


def _title_tags(title: str) -> tuple[str, ...]:
    """The countries a news title names (for ``asked_about``); () without a title."""
    if not title:
        return ()
    from .chat_facts import mentions

    return tuple(dict.fromkeys(t for _w, tags in mentions(title) for t in tags))


def _news_tags(events, ident: str, title: str) -> tuple[str, ...]:
    """The countries a World News window is about, for ``asked_about``: the ones its title names,
    then the ones its description names. "Second Vienna Award" names no country; its text says
    "German arbitration", "Hungarian rule" and [ROM.GetNameDef] (review of #400: a question about
    HUN and ROM was told nothing named them). Not the line's tag: that is whoever answered first."""
    desc = _title(events, ident, "", "desc")
    return tuple(dict.fromkeys(_title_tags(title) + _title_tags(desc)))


def _names_major(title: str) -> bool:
    """A news title names a major by its English name ("Germany Breaks Molotov-Ribbentrop Pact")."""
    from .chat_facts import mentions

    return any(t in majors(MAJORS) for _w, tags in mentions(title) for t in tags)


# --- event titles ---------------------------------------------------------------------------

def _title(events, ident: str, tag: str, field: str = "title") -> str:
    """The event's English title with its scripted names filled in where the line says them
    (``[SOV.GetNameDefCap]`` -> SOV, ``[Root.GetName]`` -> the line's country); '' unknown.
    ``field="desc"``: its description, the same way."""
    if events is None:
        return ""
    try:
        event = events.catalog.get(ident)
        key = getattr(event, field, None) if event is not None else None
        if not key:
            return ""
        raw = events._texts([event]).get(key, "") or ""
    except Exception:  # noqa: BLE001 - a title is a help, never a blocker
        return ""

    def name(m: re.Match) -> str:
        scope, fn = m.group(1), m.group(2)
        who = tag if scope.lower() in ("root", "this") else scope if _TAG.match(scope) else ""
        if not who:
            return "..."
        return f"{who}'s faction" if fn == "GetFactionName" else who

    text = re.sub(r"\[\??([A-Za-z0-9_]+)\.(Get[A-Za-z]+)\]", name, raw)
    text = strip_codes(text)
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
    ours = not playset_text.current().conversion     # a conversion's news.N is its own event
    if ours and ident == "news.289":
        words = (NEWS_289_MINE if tag == me else {}).get(n) or NEWS_289.get(n, NEWS_289[4])
        text = words.format(t=tag) + f" (news.289{': ' + repr(title) if title else ''})"
        # Options 2 and 4 are a join that touches neither the country nor its friends. The line's
        # country is whoever answered first (see below), so only the harness country's own counts.
        rank = R_FACTION if n in (1, 3, 5) and tag == me else R_TREATY
        return Item(day, "faction", text, rank, f"ev|{ident}|{tag}|{day}", (tag,))
    if ours and ident in FACTION_JOIN_NEWS:
        joiner, leader = FACTION_JOIN_NEWS[ident]
        return Item(day, "faction", f"{_who(joiner, me)} joined {_whose(leader, me)} faction ({ident})",
                    _faction_rank(me, joiner, leader), f"join|{joiner}|{leader}", (joiner, leader))
    if title and _JOIN_TITLE.search(title) and _is_news(events, ident):
        return Item(day, "faction", f"news: '{title}' ({ident}): a country joined a faction",
                    R_FACTION if _names_major(title) else R_TREATY, f"ev|{ident}|{day}",
                    _news_tags(events, ident, title))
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
    return Item(day, "news", f"news: {shown}", rank, f"ev|{ident}|{day}", _news_tags(events, ident, title))


# --- one line -------------------------------------------------------------------------------

def parse(line: str, me: str, events=None) -> list[Item]:
    """The items one game.log line makes, for the country ``me``; [] for a line that is none.

    Read here: ``declare`` (the war ledger also reads it), ``evt`` kinds 1, 2, 21, 23, 24, 25 (as
    the ledger's: ``kind`` "war"/"map", left out of the section), 34/35 (peace conference), 36 (a
    nuke) and 38 (ruling party), every ``event`` line, and the ``diplo`` lines, among them the
    world-wide ``war`` (a ledger kind) and ``government`` ones (``_world_line``)."""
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
    if kind == "happen":
        # A battle and the other happenings of llm_bridge_events2_on_actions.txt (event_lines.py):
        # only the reader's own.
        from .event_lines import news_items

        return news_items(line, me)
    if kind == "event":
        try:
            n = int(f.get("opt", "0"))
        except ValueError:
            n = 0
        ident = f.get("id", "")
        item = event_item(ident, n, a, me, events, day) if ident and a else None
        return [item] if item else []
    if kind == "diplo" and f.get("k") in WORLD_DIPLO:
        return _world_line(f, a, me, day)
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
        # why=war (#396): the guaranteed country is at war with the guarantor.
        if f.get("k") == "guarantee" and not on and f.get("why") == "war" and b:
            text += f": {_who(a, me)} {'are' if a == me else 'is'} at war with {_who(b, me)}"
        group, k = what[2], f.get("k")
        rank = _DIPLO_RANK[group]
        mine = me in (a, b)
        if group == "supply":
            rank = R_FACTION if a == me and on else R_NEWS
        elif group == "access" and mine:
            # Its own: in force, the standing block; ended, news (a lend-lease stopped is churn).
            rank = R_NEWS if k == "lendlease" and not on else R_FACTION
        elif k == "lendlease":
            # Others' lend-lease is churn: 8 of the 14 lines at 1939-09-20 in rehearsal 6.
            rank = R_NEWS
        elif group == "treaty":
            rank = (R_FACTION if mine else R_WAR_MAJOR if _major(a) and _major(b)
                    else R_FACTION if _major(a, b) else R_TREATY)
        elif group == "faction":
            rank = _faction_rank(me, a, b)
        # A join and a leave of one pair are one relation: its latest line replaces the other.
        key = f"join|{a}|{b}" if k in ("faction_join", "faction_leave") else f"diplo|{k}|{a}|{b}"
        return [Item(day, group, text, rank, key, (a, b) if b else (a,), state=True,
                     on=on and k != "faction_leave", ally=k == "nap" and on and f.get("ally") == "1")]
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
        # #818: the dropper, the state hit and whose it is, for every LLM country.
        from . import nuclear

        drop = nuclear.from_fields(f)
        if drop is None:
            return []
        tags = tuple(dict.fromkeys(t for t in (a, drop.owner, drop.controller) if t))
        return [Item(day, "nuke", nuclear.text(drop, me, short=True), R_WAR_MAJOR,
                     f"nuke|{a}|{drop.state if drop.state is not None else drop.name}|{day}", tags)]
    if code == "38":
        rank = R_TREATY if _major(a) else R_GOVERNMENT
        return [Item(day, "government", f"{_who(a, me)} changed its ruling party (a new government)", rank,
                     f"gov|{a}|{day}", (a,))]
    return []


#: The world-wide ``diplo`` kinds (llm_bridge_world_on_actions.txt, parity wave 4a), read by
#: ``_world_line`` rather than through DIPLO.
WORLD_DIPLO = frozenset({"war", "government"})
#: The words a government item that names the new party ends its party with (``_world_line``): such
#: an item replaces the bare evt 38 one of the same country and day (``WorldNews._add``).
GOV_NAMED = " now governs"
#: evt 38's bare text as a speak note (``WorldNews.note``); the country's own reads "you".
_GOV_NOTE = re.compile(r"^(?P<tag>[A-Z][A-Z0-9]{2}|you) changed its ruling party \(a new government\)$")


def _world_line(f: dict[str, str], a: str, me: str, day: str) -> list[Item]:
    """The two world-wide ``diplo`` kinds (llm_bridge_world_on_actions.txt, parity D7 and P9).

    ``k=war``: a war pair no harness country is in or at war with (on_war_relation_added, the
    complement of evt kind 21), the attacker's side first. It is the war ledger's (Wars between
    other countries), so it is an item of a ledger kind under evt 21's key: one item per pair
    whichever of the two lines printed it.

    ``k=government``: a ruling party changed anywhere (on_ruling_party_change), with the new
    party and its ideology as the game names them. Same key as evt 38's item (the harness country,
    its neighbours and enemies), which names no party: this one replaces it."""
    if f.get("for", me).upper() != me or not a or f.get("on", "1") == "0":
        return []
    if f["k"] == "war":
        b = f.get("other", "").upper()
        if not b or b == a:
            return []
        from .war_ledger import WAR_SIDES

        return [Item(day, "war", WAR_SIDES.format(a=a, b=b), R_WAR_MAJOR if _major(a, b) else R_FACTION,
                     f"evt|21|{a}|{b}", (a, b))]
    party, ideology = f.get("party", ""), f.get("ideology", "")
    rank = R_TREATY if _major(a) else R_GOVERNMENT
    if not party:
        text = f"{_who(a, me)} changed {'your' if a == me else 'its'} ruling party (a new government)"
    else:
        text = (f"{'you' if a == me else a} changed {'your' if a == me else 'its'} ruling party: "
                f"{party}{f' ({ideology})' if ideology else ''}{GOV_NAMED}")
    return [Item(day, "government", text, rank, f"gov|{a}|{day}", (a,))]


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
    if items[0].ally:
        return None                     # a pact between allies is no news (#396 ally=1)
    if m["k"] == "diplo" and _fields(m["rest"]).get("k") in WORLD_DIPLO:
        # The world-wide lines (parity D7, P9) are the ledger's and the World news section's;
        # as speak notes every war pair and party change anywhere would crowd out the country's
        # own. evt 38 keeps the note for the harness country, its neighbours and enemies.
        return None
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

    def reset(self) -> None:
        """Another game's log (#908): forget the news; the event titles and hooks stay."""
        lock, events, events_fn = self._lock, self.events, self.events_fn
        at_war_with = self.__dict__.get("at_war_with")
        with lock:
            self.__init__(self.tag, events)
            self._lock, self.events_fn = lock, events_fn
            if at_war_with is not None:
                self.at_war_with = at_war_with

    def __init__(self, tag: str, events=None):
        self.tag = tag.upper()
        #: event_steer.Events (titles); or ``events_fn`` returns it (the responder's news has it).
        self.events = events
        self.events_fn = None
        self.items: dict[str, Item] = {}
        self.day = ""
        self.dropped = _Dropped()
        self._lock = threading.Lock()
        #: Who leads the faction each country is in, and the pairs at war, as the lines told it:
        #: what tells a pact from two allies (``_judge``). Approximate (the game start is silent).
        self._leader: dict[str, str] = {}
        self._wars: set[frozenset] = set()
        #: Pact keys dropped as allies' (their ``on=0`` is dropped too).
        self._muted: set[str] = set()
        #: Peace conferences: item key -> {loser, day, winners, annexed, gained, held, ended}.
        self._confs: dict[str, dict] = {}
        #: The states the country controls that another country owns, by owner (its ctl lines):
        #: what it held of a loser going into a conference. Peace terms move ownership and print
        #: no ctl line for a state already held (review of #400).
        self._occupied: dict[str, set[str]] = {}
        #: A handover item's key -> its states (``_elsewhere``).
        self._xfer: dict[str, set[str]] = {}
        #: (from, to) of states moving between two other countries -> the last day (``_flow``).
        self._flows: dict[tuple[str, str], str] = {}
        #: Pairs whose states moved both ways: a front the log never declared (``_flow``).
        self._fronts: set[frozenset] = set()
        #: The map's ownership from the last full ``own`` reading, and its day; the one being
        #: read (``ownbegin`` .. ``ownend``) (#494).
        self._owners: dict[str, str] | None = None
        self._owners_day = ""
        self._reading: dict[str, str] | None = None
        #: Whether we are at war with a tag (war_ledger.WarLedger.at_war_with): True, False, or
        #: None when not known. Set by perception.Perception; None: no handover is told (#494).
        self.at_war_with = None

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
        if "|ctl|" in line:
            with self._lock:
                self._ctl(line)
            return []
        if "|own" in line:
            m = _KIND.search(line)
            if m and m["k"] in ("own", "ownbegin", "ownend"):
                with self._lock:
                    self._own(m["k"], _fields(m["rest"]), line_day(line) or self.day)
                return []
        items = parse(line, self.tag, self._events())
        if not items:
            return []
        out = []
        with self._lock:
            for it in items:
                self._track(it)
                if _conference_part(it):
                    got = self._conference(it)
                    if got is not None:
                        out.append(got)
                    continue
                if it.kind in LEDGER_KINDS:
                    continue
                it = self._judge(it)
                if it is not None and self._add(it):
                    out.append(it)
        return out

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
            if m := _PEACE_NOTE.match(text):
                # The peace plugin's note of evt 34/35/39 (peace.peace_news): part of the one
                # conference item, not a line of its own beside it.
                code = "35" if m["what"] == "ended" else "34"
                return self._conference(Item(iso, "peace", text, R_FACTION,
                                             f"peace|{code}|{m['a']}|{m['b']}|{iso}", (m["a"], m["b"])))
            if any(it.text == text for it in self.items.values()):
                return None
            if (m := _GOV_NOTE.match(text)) and any(
                    it.kind == "government"
                    and it.tags[:1] == (self.tag if m["tag"] == "you" else m["tag"],)
                    and abs(_days(it.day, iso)) <= SAME_DAYS for it in self.items.values()):
                # evt 38's note (note_text) of a change the feed already has, named or not.
                return None
            item = Item(iso, "note", text, R_OWN, f"note|{text}")
            return item if self._add(item, reload=False) else None

    # -- who is with whom --------------------------------------------------------------------

    def _track(self, it: Item) -> None:
        """Faction membership and the pairs at war, from every line (the ledger's kinds too)."""
        parts = it.key.split("|")
        head = parts[0]
        if head == "war" and len(it.tags) == 2 or it.key.startswith("evt|21|"):
            self._wars.add(frozenset(it.tags))
        elif it.key.startswith("evt|23|"):            # the annexed country is gone
            gone = it.tags[1]
            self._wars = {w for w in self._wars if gone not in w}
            self._leader.pop(gone, None)
        elif it.key.startswith("evt|25|") or head == "join":
            a, b = it.tags[0], it.tags[-1]
            if it.on:
                self._leader[a] = b
            elif self._leader.get(a) == b:
                del self._leader[a]
        elif it.key.startswith("diplo|faction_create|"):
            a = it.tags[0]
            if it.on:
                self._leader[a] = a
            else:
                self._leader = {k: v for k, v in self._leader.items() if v != a and k != a}
        elif it.key.startswith("diplo|at_peace|"):
            self._wars = {w for w in self._wars if it.tags[0] not in w}

    def _lead(self, tag: str) -> str | None:
        return self._leader.get(tag) or (tag if tag in self._leader.values() else None)

    def _enemies(self, tag: str) -> set[str]:
        return {t for w in self._wars if tag in w for t in w if t != tag}

    def _allied(self, a: str, b: str) -> bool:
        """In one faction, or at war with the same enemy."""
        lead = self._lead(a)
        return bool(lead and lead == self._lead(b)) or bool(self._enemies(a) & self._enemies(b))

    def _guaranteed(self, a: str, b: str, day: str) -> bool:
        """A guarantee between the pair logged within a day: a treaty signed with the pact (the
        Tripartite Pact's mutual guarantees and pact, GER and ITA 1941-08-19), so a real one."""
        for key in (f"diplo|guarantee|{a}|{b}", f"diplo|guarantee|{b}|{a}"):
            it = self.items.get(key)
            if it is not None and it.on and abs(_days(it.day, day)) <= 1:
                return True
        return False

    def _judge(self, it: Item) -> Item | None:
        """A pact between allies is no news (the mod's trigger reads allies as a pact: FRA and POL
        at war with GER on 1939-09-03, BUL the day it joined GER's faction); a guarantee ended by
        the guarantor going to war beside the guaranteed country says so."""
        if it.key.startswith("diplo|nap|") and len(it.tags) == 2:
            # The mod's ally=1 is the game's own answer; the lines' guess covers older logs.
            if it.on and (it.ally or self._allied(*it.tags)) and not self._guaranteed(*it.tags, it.day):
                self._muted.add(it.key)
                a, b = it.tags
                if _major(a) and _major(b) and self.tag not in it.tags:
                    # Rehearsal 7 (12-24): ENG and SOV, at war with GER, logged as a pact with
                    # ally=1 and muted, and GER told the person "no pact or faction between them
                    # that i've seen". Two majors on one side is the news, said as what it is.
                    return Item(it.day, "side", SAME_SIDE.format(a=a, b=b), R_WAR_MAJOR,
                                f"side|{'|'.join(sorted(it.tags))}", it.tags)
                return None
            if not it.on and it.key in self._muted:
                self._muted.discard(it.key)
                return None
        if it.key.startswith("diplo|guarantee|") and not it.on and len(it.tags) == 2:
            a, b = it.tags
            if self._enemies(a) & self._enemies(b) and ": " not in it.text:
                it.text += (f": {_who(a, self.tag)} {'are' if a == self.tag else 'is'} at war on "
                            f"{_whose(b, self.tag)} side")
        return it

    # -- peace conferences -------------------------------------------------------------------

    def _conference(self, it: Item) -> Item | None:
        """One peace conference, from evt 34/35, the ``diplo`` peace lines and evt 23 of the same
        days: who won, who annexed the loser, and what the country itself gained (rehearsal 6:
        "you (a winner) and GRE (a loser)" twice, ITA's annexation of GRE elsewhere, nothing of
        what GER got, which was nothing; GER said "we both carved up greece")."""
        parts = it.key.split("|")
        annex = it.key.startswith("evt|23|")
        winner, loser = it.tags[0], it.tags[1]
        ended = (parts[1] == "35") if parts[0] == "peace" else (not it.on)
        conf = self._find_conf(loser, it.day)
        if conf is None:
            if annex:
                return None                     # an annexation without a conference: the ledger's
            key = f"conf|{loser}|{it.day}"
            conf = self._confs[key] = {"key": key, "loser": loser, "day": it.day, "winners": [],
                                       "annexed": [], "gained": set(), "ended": False,
                                       "held": set(self._occupied.get(loser, ()))}
        if annex:
            if winner not in conf["annexed"]:
                conf["annexed"].append(winner)
            self._wars = {w for w in self._wars if loser not in w}
        else:
            if winner not in conf["winners"]:
                conf["winners"].append(winner)
            if ended:
                conf["ended"] = True
                self._wars.discard(frozenset((winner, loser)))
        return self._conf_item(conf)

    def _find_conf(self, loser: str, day: str) -> dict | None:
        for conf in self._confs.values():
            if conf["loser"] == loser and abs(_days(conf["day"], day)) <= SAME_DAYS:
                return conf
        return None

    def _ctl(self, line: str) -> None:
        """A state changing hands: counted as the country's gain at a conference it won, and kept
        as a state it holds of another owner."""
        m = _KIND.search(line)
        if not m or m["k"] != "ctl":
            return
        f = _fields(m["rest"])
        state, owner = f.get("state", "?"), f.get("owner", "").upper()
        frm, to = f.get("from", "").upper(), f.get("to", "").upper()
        if self.tag not in (frm, to) and frm and to:
            day = line_day(line) or self.day
            self._flow(frm, to, day)
            if owner == to:
                self._elsewhere(frm, to, state, day)
            return
        if frm == self.tag and to and owner == to:
            self._ours_handed(to, state, line_day(line) or self.day)
        if f.get("from", "").upper() == self.tag:
            for held in self._occupied.values():
                held.discard(state)
        if f.get("to", "").upper() != self.tag:
            return
        if owner and owner != self.tag:
            self._occupied.setdefault(owner, set()).add(state)
        if not self._confs:
            return
        conf = self._find_conf(f.get("from", "").upper(), line_day(line) or self.day)
        if conf is not None and self.tag in conf["winners"]:
            conf["gained"].add(f.get("state", "?"))
            self._conf_item(conf)

    def _elsewhere(self, frm: str, to: str, state: str, day: str) -> None:
        """A state going to its owner between two other countries: part of a peace conference
        of either (what the loser ceded, what a winner gave back), or, when the two are not at
        war, a handover (rehearsal 7: the Second Vienna Award, Craiova, Bessarabia, and ITA
        handing BUL its states read as nothing, then as BUL fighting ITA). Between countries at
        war it is the front, not news."""
        for loser, giver in ((frm, None), (to, frm)):
            conf = self._find_conf(loser, day)
            if conf is None or "annexed" not in conf or conf["annexed"]:
                continue
            if giver is None:
                conf.setdefault("ceded", {}).setdefault(to, set()).add(state)
            elif giver in conf["winners"]:
                conf.setdefault("returned", set()).add(state)
            else:
                continue
            self._conf_item(conf)
            return
        if frozenset((frm, to)) in self._wars or frozenset((frm, to)) in self._fronts:
            return
        for it in self.items.values():
            if it.key.startswith(f"xfer|{frm}|{to}|") and abs(_days(it.day, day)) <= SAME_DAYS:
                states = self._xfer.setdefault(it.key, set())
                if state in states:
                    return
                states.add(state)
                it.text = self._handed(frm, to, len(states))
                return
        key = f"xfer|{frm}|{to}|{day}"
        self._xfer[key] = {state}
        rank = R_FACTION if _major(frm, to) else R_TREATY
        self._add(Item(day, "transfer", self._handed(frm, to, 1), rank, key, (frm, to)))

    def _ours_handed(self, to: str, state: str, day: str) -> None:
        """A state of ``to``'s own that we held going back to it while we are at peace with
        ``to``: a handover (the partition of Poland, #494). Only when ``at_war_with`` (the war
        ledger's, which reads the daily war lines) says False: a game loaded mid-war has no
        declaration in this game.log, and an enemy retaking its own state is the front, which
        the control alerts tell."""
        known = self.at_war_with(to) if self.at_war_with is not None else None
        if known is not False:
            return
        at_war = False
        for it in self.items.values():
            if it.key.startswith(f"xfer|{self.tag}|{to}|") and abs(_days(it.day, day)) <= SAME_DAYS:
                states = self._xfer.setdefault(it.key, set())
                if state in states:
                    return
                states.add(state)
                it.text = self._ours_text(to, len(states), at_war)
                return
        key = f"xfer|{self.tag}|{to}|{day}"
        self._xfer[key] = {state}
        self._add(Item(day, "transfer", self._ours_text(to, 1, at_war), R_FACTION, key, (self.tag, to)))

    @staticmethod
    def _ours_text(to: str, n: int, at_war: bool) -> str:
        return (TOOK_BACK if at_war else HANDED_OURS).format(to=to, n=n, s="s" if n > 1 else "")

    def _own(self, kind: str, f: dict[str, str], day: str) -> None:
        """The map's ownership readings (``ownbegin``, one ``own`` per state, ``ownend``): at each
        end, the states whose owner changed since the last reading between two other countries
        become news (#494). The first reading only sets the baseline; an unfinished one is
        dropped."""
        if kind == "ownbegin":
            self._reading = {}
            return
        if self._reading is None:
            return
        if kind == "own":
            if f.get("state") and f.get("owner"):
                self._reading[f["state"]] = f["owner"].upper()
            return
        reading, self._reading = self._reading, None
        try:
            count = int(f.get("n", ""))
        except ValueError:
            count = None
        if count is not None and count != len(reading):
            return                              # lines lost: not a whole map (the mod's n=)
        before, since = self._owners, self._owners_day
        self._owners, self._owners_day = reading, day
        if before is None or not since or day < since:
            return
        moved: dict[tuple[str, str], int] = {}
        for state, owner in reading.items():
            was = before.get(state)
            if was and was != owner and self.tag not in (was, owner):
                moved[(was, owner)] = moved.get((was, owner), 0) + 1
        for (frm, to), n in moved.items():
            if any(it.key.startswith(f"xfer|{frm}|{to}|") and it.day >= since for it in self.items.values()):
                continue                        # the ctl lines told it already
            if any(c["loser"] == frm and c["day"] >= since for c in self._confs.values()):
                continue                        # a peace conference's item tells it
            new = to not in set(before.values())
            text = (OWNED_NEW if new else OWNED).format(to=to, frm=frm, n=n, s="s" if n > 1 else "",
                                                       since=since, day=day)
            self._add(Item(day, "transfer", text, R_FACTION if _major(frm, to) else R_TREATY,
                           f"own|{frm}|{to}|{day}", (frm, to)))

    def _flow(self, frm: str, to: str, day: str) -> None:
        """States moving both ways between two countries within FRONT_DAYS are a front: a war
        the log never declared (JAP and CHI, at war since before 1939). Their handovers go."""
        self._flows[(frm, to)] = day
        back = self._flows.get((to, frm))
        if back is None or abs(_days(back, day)) > FRONT_DAYS:
            return
        if self._find_conf(frm, day) is not None or self._find_conf(to, day) is not None:
            return                          # a peace conference moves states both ways
        pair = frozenset((frm, to))
        if pair in self._fronts:
            return
        # Its own set, not ``_wars``: a guess must not mute pacts or make allies (review).
        self._fronts.add(pair)
        for key in [k for k in self.items if k.startswith((f"xfer|{frm}|{to}|", f"xfer|{to}|{frm}|"))]:
            del self.items[key]
            self._xfer.pop(key, None)

    def _handed(self, frm: str, to: str, n: int) -> str:
        return HANDED.format(frm=_who(frm, self.tag), to=_who(to, self.tag), n=n, s="s" if n > 1 else "")

    def _conf_item(self, conf: dict) -> Item | None:
        me, loser = self.tag, conf["loser"]
        winners = conf["winners"] or ["?"]
        text = (f"peace conference over {_who(loser, me)}: "
                f"winner{'s' if len(winners) > 1 else ''} {', '.join(_who(w, me) for w in winners)}")
        if not conf["ended"]:
            text += " (under way)"
        for a in conf["annexed"]:
            text += f"; {_who(a, me)} annexed {_who(loser, me)}"
        for w, states in (conf.get("ceded") or {}).items():
            n = len(states)
            text += f"; {_who(loser, me)} ceded {n} state{'s' if n > 1 else ''} to {_who(w, me)}"
        if conf.get("returned"):
            n = len(conf["returned"])
            text += (f"; {_who(loser, me)} got back {n} of its own state{'s' if n > 1 else ''} the "
                     "winners held")
        if conf["ended"] and not conf["annexed"] and loser != me:
            # Rehearsal 7 (12-24): "peace conference over FIN: winner SOV" read as "finland went
            # to the soviets"; Finland ceded two states and fought the USSR again in 1941.
            text += f"; {_who(loser, me)} was not annexed: it is still its own country"
        if me in winners and conf["ended"] and me not in conf["annexed"]:
            # Only states that changed hands print a ctl line: the ones the country held of the
            # loser going in may have become its own with no line (review of #400).
            n, held = len(conf["gained"]), len(conf.get("held", ()) - conf["gained"])
            if held:
                text += (f"; you held {held} of {_whose(loser, me)} states going in (the log does "
                         "not say which you kept)")
                if n:
                    text += f" and were handed {n} more"
            else:
                text += f"; you gained {n} state{'s' if n > 1 else ''}" if n else "; you gained no state"
        tags = tuple(dict.fromkeys((loser, *conf["winners"], *conf["annexed"])))
        rank = R_FACTION if me in tags or _major(*tags) else R_TREATY
        known = self.items.get(conf["key"])
        if known is not None:
            changed = known.text != text
            known.text, known.rank, known.tags = text, rank, tags
            return known if changed else None
        item = Item(conf["day"], "peace", text, rank, conf["key"], tags)
        return item if self._add(item) else None

    # -- keeping ---------------------------------------------------------------------------

    def _standing(self, it: Item) -> bool:
        """The country's own relation in force: shown in its own block, never aged out."""
        return it.state and it.on and it.kind in STANDING_KINDS and self.tag in it.tags

    def _echo(self, item: Item) -> bool:
        """A join request or a news.289 'a country joined your faction': the same join as a
        ``join`` item of ours within SAME_DAYS (rehearsal 6: HUN's join came three ways)."""
        return item.key.startswith("req|") or (item.key.startswith(f"ev|news.289|{self.tag}|")
                                               and item.rank == R_FACTION)

    def _add(self, item: Item, reload: bool = True) -> bool:
        if item.day:
            if reload and self.day and _days(item.day, self.day) > RELOAD_DAYS:
                self._rewind(item.day)
            self.day = max(self.day, item.day)
        if item.kind == "government" and item.tags:
            # One change of government is one item, whichever of evt 38 (no party) and the world
            # line (the party) came first, and however many evenings the game logged it.
            near = [(k, it) for k, it in self.items.items() if it.kind == "government"
                    and it.tags[:1] == item.tags[:1] and abs(_days(it.day, item.day)) <= SAME_DAYS]
            named = item.text.endswith(GOV_NAMED)
            if any(it.text == item.text or (it.text.endswith(GOV_NAMED) and not named) for _k, it in near):
                return False
            if named:
                for k, it in near:
                    if not it.text.endswith(GOV_NAMED):
                        del self.items[k]       # the bare item of the same change
        known = self.items.get(item.key)
        if known is not None and item.state:
            # A relation's new state replaces the old one; the same state again is no news.
            if known.text == item.text:
                return False
            self.items[item.key] = item
            if item.key.startswith("join|") and self.tag in item.tags:
                self._drop_echoes(item.day)
            return True
        if known is not None:
            # The same window again (an ace promoted 79 times): counted, dated by the newest.
            if item.kind == "own":
                known.count += 1
                known.day = max(known.day, item.day)
            return False
        joins = [it for it in self.items.values() if it.key.startswith("join|") and self.tag in it.tags]
        if self._echo(item) and any(abs(_days(it.day, item.day)) <= SAME_DAYS for it in joins):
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
        if item.key.startswith("join|") and self.tag in item.tags:
            self._drop_echoes(item.day)
        self._expire()
        return True

    def _drop_echoes(self, day: str) -> None:
        for k, it in list(self.items.items()):
            if self._echo(it) and abs(_days(it.day, day)) <= SAME_DAYS:
                del self.items[k]

    def _rewind(self, day: str) -> None:
        # The map readings after ``day`` are another timeline's: the next one is a new baseline.
        self._owners, self._owners_day, self._reading = None, "", None
        self.items = {k: it for k, it in self.items.items() if not it.day or it.day <= day}
        self._confs = {k: c for k, c in self._confs.items() if k in self.items}
        self.day = day

    def _expire(self) -> None:
        if self.day:
            old = [k for k, it in self.items.items() if it.day and not self._standing(it)
                   and _days(it.day, self.day) > _keep(it)]
            for k in old:
                del self.items[k]
                self._confs.pop(k, None)
        if len(self.items) > KEPT:
            order = sorted(((k, it) for k, it in self.items.items() if not self._standing(it)),
                           key=lambda kv: (-kv[1].rank, kv[1].day))
            for k, it in order[:len(self.items) - KEPT]:
                self.dropped.by_kind[it.kind] = self.dropped.by_kind.get(it.kind, 0) + 1
                del self.items[k]
                self._confs.pop(k, None)

    def current(self, today: str | None = None) -> list[Item]:
        """The items the section would show, most important first then newest, ledger kinds out;
        the country's standing relations whatever their age."""
        today = iso_day(today) or self.day
        with self._lock:
            items = [it for it in self.items.values() if it.kind not in LEDGER_KINDS
                     and (self._standing(it) or not (
                         today and it.day and _days(it.day, today) > _keep(it)))]
        return sorted(items, key=lambda it: (it.rank, _neg(it.day), it.text))

    def text(self, today: str | None = None, shown: int = SHOWN) -> str:
        """The World news section; '' when there is nothing to say."""
        items = self.current(today)
        if not items:
            return ""
        today = iso_day(today) or self.day or None
        lines = [TITLE]
        standing = sorted((it for it in items if self._standing(it)),
                          key=lambda it: (STANDING_KINDS.index(it.kind), "|lendlease|" in it.key,
                                          _neg(it.day), it.text))
        items = [it for it in items if not self._standing(it)]
        if standing:
            lines.append(STANDING)
            lines += [self._row(it, today) for it in standing[:STANDING_SHOWN]]
            if len(standing) > STANDING_SHOWN:
                lines.append(f"- +{len(standing) - STANDING_SHOWN} more standing relations")
            if items:
                lines.append(RECENT)
        # The country's own events and notes: at most OWN_SHOWN, so they never crowd out what the
        # rest of the world did (review of #392: 12 of 14 lines were its own losses and focuses).
        own = [it for it in items if it.kind in OWN_KINDS]
        first = {id(it) for it in own[:OWN_SHOWN]}
        visible = [it for it in items if it.kind not in OWN_KINDS or id(it) in first]
        top = visible[:shown]
        # The newest news windows, whatever outranks them (rehearsal 6).
        newest = sorted((it for it in visible if it.kind == "news"), key=lambda it: _neg(it.day))
        missing = [it for it in newest[:NEWS_SHOWN] if all(it is not x for x in top)]
        if missing:
            keep = [it for it in visible if all(it is not x for x in missing)][:shown - len(missing)]
            chosen = {id(it) for it in keep + missing}
            top = [it for it in visible if id(it) in chosen]
        chosen = {id(it) for it in top}
        for it in top:
            lines.append(self._row(it, today))
        rest = [it for it in visible if id(it) not in chosen] + own[OWN_SHOWN:]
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

    @staticmethod
    def _row(it: Item, today: str | None) -> str:
        when = it.day + (f", {ago(it.day, today)}" if ago(it.day, today) else "") if it.day else ""
        times = f" (x{it.count})" if it.count > 1 else ""
        return f"- {'[' + when + '] ' if when else ''}{it.text}{times}"

    def asked_about(self, text: str, today: str | None = None, per_tag: int = 8) -> str:
        """Every kept item about the countries ``text`` names (the person's line), newest first:
        what a chat turn adds under the section so a question about BUL finds BUL's items even
        when they are counted, not listed. '' when the text names no country."""
        from .chat_facts import mentions

        tags = list(dict.fromkeys(t for _w, ts in mentions(text or "") for t in ts if t != self.tag))
        today = iso_day(today) or self.day or None
        items = sorted(self.current(today), key=lambda it: (_neg(it.day), it.text))
        # A word of the question in a news window's title: "heard something about vienna" finds
        # 'Second Vienna Award' (rehearsal 7: GER said "vienna i haven't heard about").
        named = {w.lower() for w, _ts in mentions(text or "")}
        words = [w for w in dict.fromkeys(re.findall(r"[a-z]{5,}", (text or "").lower()))
                 if w not in _ASK_STOP and w not in named]
        titled = []
        for w in words:
            hit = re.compile(rf"\b{w}", re.I)
            titled += [it for it in items if it.kind == "news" and hit.search(it.text)
                       and it not in titled]
        if not tags and not titled:
            return ""
        out = []
        shown: set[str] = set()
        if titled:
            out.append("News windows whose title has a word of the question:")
            out += [self._row(it, today) for it in titled[:per_tag]]
            shown.update(it.key for it in titled[:per_tag])
        if not tags:
            return "\n".join(out)
        out.append(f"Asked about {', '.join(tags)} (every item of the World news that names "
                   f"{'it' if len(tags) == 1 else 'them'}, newest first):")
        # News windows whose title and text name no country: they may be about it (review of
        # #400: never "nothing names it" while such a window is in the section).
        blind = [it for it in items if it.kind == "news" and not it.tags]
        for tag in tags:
            word = re.compile(rf"\b{tag}\b")
            hits = [it for it in items if tag in it.tags or word.search(it.text)]
            # Lend-lease churn last: it buried the Second Vienna Award under "+5 older" (rehearsal 7).
            hits.sort(key=lambda it: "lend-lease" in it.text)
            new = [it for it in hits if it.key not in shown]
            out += [self._row(it, today) for it in new[:per_tag]]
            shown.update(it.key for it in new[:per_tag])
            if blind and not any(it.kind == "news" for it in hits):
                # Rehearsal 7: a handover item for HUN is a hit, and the Second Vienna Award window
                # (no country in its title) must still be offered.
                rest = [it for it in blind[:per_tag] if it.key not in shown]
                out.append(f"- {tag}: {'no item names it, but ' if not hits else 'and '}"
                           + ("these news windows don't say whose they are:" if rest else
                              "the news windows above that don't say whose they are may be about it"))
                out += [self._row(it, today) for it in rest]
                shown.update(it.key for it in rest)
                if hits and len(new) > per_tag:
                    out.append(f"- {tag}: +{len(new) - per_tag} older")
            elif not hits:
                out.append(f"- {tag}: nothing in the World news names it (see the State of the war)")
            elif not new:
                out.append(f"- {tag}: in the items above")
            elif len(new) > per_tag:
                out.append(f"- {tag}: +{len(new) - per_tag} older")
        return "\n".join(out)


#: Words of a question that say nothing of what it is about (``asked_about``'s title match).
_ASK_STOP = frozenset(
    "about after again already anyone anything around asked being before between could doing during "
    "every first going happened happen heard hears lately later maybe might never other really since "
    "still their there these thing things think those though through today until where which while "
    "whats what's would yours actually right something someone stuff guys whole lands state states "
    "taken taking declare declared joined joins winning losing".split())


#: The peace plugin's note (peace.peace_news), raw tags.
_PEACE_NOTE = re.compile(r"^peace conference (?P<what>began|ended|is about to begin): "
                         r"(?P<a>[A-Z][A-Z0-9]{2}) \(a winner\) and (?P<b>[A-Z][A-Z0-9]{2}) \(a loser\)$")


def _keep(it: Item) -> int:
    """Game days ``it`` stays: a World News window NEWS_KEEP_DAYS, the rest by rank (KEEP_DAYS)."""
    return NEWS_KEEP_DAYS if it.kind == "news" else KEEP_DAYS.get(it.rank, 60)


def _conference_part(it: Item) -> bool:
    """An item that is part of a peace conference (evt 34/35, the diplo peace line, evt 23)."""
    return len(it.tags) == 2 and (it.key.startswith(("peace|34|", "peace|35|", "diplo|peace|", "evt|23|")))


def _neg(day: str) -> int:
    try:
        return -game_calendar.day_number(day)
    except (TypeError, ValueError):
        return 0


def _days(earlier: str, later: str) -> int:
    try:
        return game_calendar.days_between(earlier, later)
    except (TypeError, ValueError):
        return 0


# --- country names (rehearsal 7) ---------------------------------------------------------------
#
# Rehearsal 7 (12-24): GER told the person "romania and rng signing a non-aggression pact" (RNG,
# the Reorganized National Government of China) and "sikkim joining stalin's faction" (SIK is
# Sinkiang): the prompt showed bare tags and the model wrote one in lowercase or guessed. A tag in
# a prompt is shown with the game's English name at its first mention: "Sinkiang (SIK)".

#: The ideology forms a tag without a plain name is looked up in, in this order (RNG has only
#: ``RNG_fascism`` "Reorganized National Government of the Republic of China" and the others).
NAME_FORMS = ("fascism", "neutrality", "democratic", "communism")
#: A tag the game makes during play (a civil war's side, a released country): no name in the files.
_DYNAMIC = re.compile(r"^D\d\d$")
_TAG_WORD = re.compile(r"(?<![A-Za-z0-9_'.])([A-Z][A-Z0-9]{2})(?![A-Za-z0-9_])")
#: The line the labelled sections end with.
NAMES_RULE = ("Three-letter codes are the game's country tags: in chat say the country's name "
              "(the one beside its tag), never the tag.")


def history_parties(game_dir) -> dict[str, str]:
    """Tag -> its ruling party in the game's history files (the last ``ruling_party`` of
    ``history/countries/<TAG> - *.txt``: the 1939 block comes after the 1936 one)."""
    from pathlib import Path

    out: dict[str, str] = {}
    if not game_dir:
        return out
    for path in sorted((Path(game_dir) / "history" / "countries").glob("*.txt")):
        tag = path.name[:3]
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        found = re.findall(r"^\s*ruling_party\s*=\s*([A-Za-z_]+)", text, re.M)
        if found:
            out[tag] = found[-1]
    return out


def tag_names(raw: dict[str, str], parties: dict[str, str] | None = None, public=None) -> dict[str, str]:
    """Tag -> the name a player sees, from the game's localisation keys (world_public.country_names):
    the ruling party's form (``parties``: tag -> party), the plain key, else an ideology form
    (NAME_FORMS); a save's world (``public``, world_public.PublicWorld) says it best, as the game
    shows it (world_public.display_name). Tags only (three characters)."""
    from .world_public import _loc

    parties = parties or {}
    tags = {k for k in raw if len(k) == 3 and k.isupper()}
    tags |= {k.split("_", 1)[0] for k in raw if len(k) > 4 and k[3] == "_" and k[:3].isupper()}
    out = {}
    for tag in sorted(tags):
        party = parties.get(tag)
        keys = ([f"{tag}_{party}"] if party else []) + [tag] + [f"{tag}_{form}" for form in NAME_FORMS]
        for key in keys:
            name = _loc(raw, key)
            if name:
                out[tag] = name
                break
    if public is not None:
        from .world_public import display_name

        for tag in getattr(public, "countries", {}) or {}:
            try:
                name = display_name(public, raw, tag)
            except Exception:  # noqa: BLE001 - a name is a help, never a blocker
                continue
            if name and name != tag:
                out[tag] = name
    return out


def label_tags(text: str, names: dict[str, str], me: str = "") -> str:
    """``text`` with each country tag's first mention as "Name (TAG)"; a tag the game made during
    play reads "TAG (a country formed during this game)". Other mentions stay tags. ``me`` (the
    country itself) is left as it is."""
    if not text or not names:
        return text
    seen: set[str] = set()

    def one(m: re.Match) -> str:
        tag = m.group(1)
        if tag in seen or tag == me:
            return tag
        name = names.get(tag)
        if name is None and not _DYNAMIC.match(tag):
            return tag
        seen.add(tag)
        if name is None:
            return f"{tag} (a country formed during this game)"
        # Already named just before it ("Germany (GER)", "China (CHI)"): leave it.
        before = text[max(0, m.start() - len(name) - 2):m.start()]
        if before.lower().startswith(name.lower()):
            return tag
        return f"{name} ({tag})"

    return _TAG_WORD.sub(one, text)
