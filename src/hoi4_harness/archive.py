"""The declassified archive: what each country said to the others, beside what it was privately
planning at the time.

``hoi4-harness archive <session folder>`` reads a finished game's session folder and writes one
HTML page. No model call, no running game, no network; the page opens offline and holds no script.
Everything on it is copied from what the game's own players wrote down while it ran:

* ``chat.jsonl``: every line sent, by date;
* ``<tag>/goal_reviews.json`` (or, when it is missing or cut off, the ``goals`` rows of
  ``<tag>/decisions.jsonl``): each LLM country's goals, with the date it wrote them and its why;
* ``<tag>/chat_refused.jsonl``: lines the chat limits stopped;
* ``<tag>/timeline.jsonl``: wars and capitulations as the countries heard of them;
* ``<tag>/front_history.json``: finished battles.

Any of them may be missing or cut off: the page then says what it could not read.

**Pairing.** A goal entry belongs to the day it was written and stands until the next one
replaces it. It is shown beside the lines sent to a country when one of its goals, or its why,
names that country. Nothing is reconstructed: an entry with no date of its own is shown as such
and never ranked.

**Ranking** (``contrasts``) is a fixed points rule, printed on the page (``RULE``).

**Spoilers.** The page opens every rival's private goals, so ``standing`` decides whether the game
is over. A session's folder is how the same game is continued (docs/play-vs-llm.md, Stopping), and
nothing records that a game was played to its end. The one certain sign is that a later game moved
it aside (matchup_aside.py). Everything else needs ``--spoilers``.
"""

from __future__ import annotations

import bisect
import html
import json
import re
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from . import chat_facts, game_calendar

#: Written into every page: ``--out`` replaces only a file that has it.
MARK = '<meta name="generator" content="hoi4-harness archive">'
PERSON = "person"
#: A line may come this many days before the note it is set beside.
BEFORE_DAYS = 45
#: The line and the note count as written close together within this many days.
CLOSE_DAYS = 30
#: The contrasts shown, and the most of them from one country to one other.
TOP = 12
PER_DIRECTION = 3
#: Fewer points than this is no contrast worth a card.
FLOOR = 4
#: A session with no record of its game counts as running while a file changed this recently.
FRESH_S = 600.0
#: Battles named per month, the largest first; the rest are counted.
BATTLES_SHOWN = 3

_WORDS = ("no", "one", "two", "three", "four", "five")
RULE = (
    "A contrast is a friendly line from one country to another, set beside a private note by the same "
    "country that names the other. The note must either plan to act against that country, or speak of "
    "what it has been told or must not be told. Points: one for each kind of friendly phrase in the "
    "line, up to three; three if the note plans to act against the country, or one if that plan hangs "
    "on an \"if\"; three if it speaks of what the country was told or must not hear; one if the note "
    "already stood when the line was sent; one if the two were written within "
    f"{CLOSE_DAYS} days of each other. Two fewer if the note also means to keep the peace or the pact "
    "with that country, because the line was then partly true. Ties go to the pair written closest "
    "together. Each line is used once, each note once for the country it names, and no more than "
    f"{_WORDS[PER_DIRECTION]} come from one country to the same other. Pairs under "
    f"{_WORDS[FLOOR]} points are left out. Lines sent after the two were at war are not "
    "counted, because by then the hostility was no secret. The rule matches words, not meaning, so it "
    "can misread a sentence. Nothing was picked by hand."
)

#: The capital (or the formal name) a writer uses for a country, beside chat_facts.NAMES.
CAPITALS = {
    "SOV": ("moscow", "kremlin"), "ENG": ("london", "whitehall", "united kingdom"),
    "FRA": ("paris",), "GER": ("berlin",),
    "ITA": ("rome",), "JAP": ("tokyo",), "USA": ("washington",), "POL": ("warsaw",),
    "ROM": ("bucharest",), "HUN": ("budapest",), "BUL": ("sofia",), "YUG": ("belgrade",),
    "GRE": ("athens",), "TUR": ("ankara",), "SPR": ("madrid",), "POR": ("lisbon",),
    "SWE": ("stockholm",), "NOR": ("oslo",), "DEN": ("copenhagen",), "FIN": ("helsinki",),
    "HOL": ("amsterdam",), "BEL": ("brussels",), "CZE": ("prague",), "AUS": ("vienna",),
}
#: How a name reads in a sentence, where the game's own is formal ("United Kingdom").
SHORT = {"SOV": "Soviet Union", "ENG": "Britain", "GER": "Germany", "FRA": "France", "ITA": "Italy",
         "JAP": "Japan", "USA": "United States", "HOL": "Netherlands"}
#: Words of a formal name that do not tell one country from another.
_GENERIC = frozenset(
    "the of and a an de la el kingdom kingdomship republic republics empire imperial union united state "
    "states federation federal confederation commonwealth commune people peoples democratic socialist "
    "soviet free national grand duchy principality sultanate emirate khanate dominion protectorate "
    "government second third first new great north south east west northern southern eastern western "
    "central reich nation mandate territory league council provisional islamic holy".split())


# --- reading ----------------------------------------------------------------------------------

def _rows(path: Path, needle: Callable[[str], bool] | None = None) -> Iterator[dict]:
    """The JSON objects of a JSON-lines file, one at a time; a line cut off is passed over."""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if needle is not None and not needle(line):
                    continue
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(row, dict):
                    yield row
    except OSError:
        return


def _json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _day(value) -> int | None:
    found = game_calendar.parse(str(value)) if value else None
    return game_calendar.ymd_number(*found) if found else None


def _text(value) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _texts(value) -> tuple[str, ...]:
    return tuple(t for t in map(_text, value) if t) if isinstance(value, list) else ()


@dataclass(frozen=True)
class Line:
    """One chat line. ``frm`` and ``to`` are tags; the person's are ``Game.person``'s."""
    n: int
    day: int | None
    frm: str
    to: str
    text: str
    reason: str = ""            # why it was not sent (a refused line)
    members: tuple[str, ...] = ()


@dataclass(frozen=True)
class Note:
    """One private goal entry of ``tag``, as it was written."""
    tag: str
    n: int
    day: int | None             # None: the file gives no date for when it was written
    until: int | None           # the day the next entry replaced it
    goals: tuple[str, ...]
    why: str


@dataclass(frozen=True)
class Event:
    day: int
    kind: str                   # declared, war, capitulated, annexed
    a: str
    b: str = ""


@dataclass
class Game:
    folder: Path
    ais: list[str]
    person: str | None          # the tag the person played, or PERSON when it is not recorded
    lines: list[Line] = field(default_factory=list)
    refused: list[Line] = field(default_factory=list)
    notes: dict[str, list[Note]] = field(default_factory=dict)
    events: list[Event] = field(default_factory=list)
    battles: list[dict] = field(default_factory=list)
    states: dict[str, str] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    vanilla: bool = True
    missing: list[str] = field(default_factory=list)

    def name(self, tag: str) -> str:
        if tag == PERSON:
            return "The player"
        if tag == "global":
            return "everyone"
        if tag.startswith("faction:"):
            return f"the {tag[len('faction:'):].strip().title() or 'same'} faction"
        if self.vanilla:
            known = SHORT.get(tag) or (chat_facts.NAMES.get(tag) or ("",))[0].title()
            if known:
                return known
        return self.names.get(tag) or tag

    def first_last(self) -> tuple[int, int] | None:
        days = [x.day for x in self.lines if x.day is not None]
        days += [n.day for ns in self.notes.values() for n in ns if n.day is not None]
        days += [e.day for e in self.events]
        return (min(days), max(days)) if days else None


def load(folder: Path) -> Game:
    """Everything the page shows, from a session folder."""
    from .debrief import session_person, session_tags

    folder = Path(folder)
    session = _json(folder / "session.json")
    me = session_person(folder)
    ais = [t for t in dict.fromkeys(session_tags(folder)) if t != me]
    if not ais:                       # no session.json and no plan: any country folder will do
        ais = sorted({p.parent.name.upper() for name in ("goal_reviews.json", "chat_refused.jsonl")
                      for p in folder.glob(f"*/{name}")})
    game = Game(folder, ais, me, vanilla=bool(session.get("vanilla", not session.get("mods"))))
    named = _json(folder / "country_names.json")
    names = game.names = {str(k): _text(v) for k, v in named.items() if _text(v)}
    if not session:                   # a game set aside leaves its session.json behind
        game.vanilla = all(_usual(t, names[t]) for t in ais if t in names)

    for n, row in enumerate(_rows(folder / "chat.jsonl")):
        line = _line(game, n, row)
        if line:
            game.lines.append(line)
    if not game.lines:
        game.missing.append("No chat could be read, so there are no lines to set beside the notes.")
    game.lines.sort(key=lambda x: (x.day is None, x.day or 0, x.n))

    for tag in game.ais:
        run = folder / tag.lower()
        game.notes[tag] = _notes(run, tag)
        if not game.notes[tag]:
            game.missing.append(f"No private goals could be read for {game.name(tag)}.")
        for n, row in enumerate(_rows(run / "chat_refused.jsonl")):
            line = _line(game, n, {"from": tag, **row})
            if line:
                game.refused.append(line)
    _read_events(game)
    _read_battles(game)
    return game


def _usual(tag: str, formal: str) -> bool:
    """Whether a tag's name in this playset is the country the base game gives the tag to."""
    usual = (*chat_facts.NAMES.get(tag, ()), *CAPITALS.get(tag, ()))
    words = f" {formal.lower()} "
    return any(f" {u} " in words or any(u.startswith(w) for w in Names.stems(formal)) for u in usual)


def _line(game: Game, n: int, row: dict) -> Line | None:
    def party(value) -> str:
        from .chat import _norm

        tag = _norm(str(value or ""))
        if tag == PERSON:
            return game.person or PERSON
        return tag

    text = _text(row.get("text"))
    frm, to = party(row.get("from")), party(row.get("to"))
    if not text or not frm or not to:
        return None
    if frm == PERSON or to == PERSON:
        game.person = PERSON
    members = row.get("members")
    return Line(n, _day(row.get("date")), frm, to, text, _text(row.get("reason")),
                tuple(str(m).upper() for m in members) if isinstance(members, list) else ())


def _notes(run: Path, tag: str) -> list[Note]:
    from .goal_review import REVIEWS_FILE

    history = _json(run / REVIEWS_FILE).get("history")
    rows = [h for h in history if isinstance(h, dict)] if isinstance(history, list) else []
    if not rows:
        rows = [r for r in _rows(run / "decisions.jsonl", lambda s: '"goals"' in s)
                if r.get("kind") == "goals" and isinstance(r.get("goals"), list)]
    dated = [(d, r) for r in rows if (d := _day(r.get("date"))) is not None]
    dated.sort(key=lambda x: x[0])              # stable: the order written, within a day
    out = []
    if dated and _texts(dated[0][1].get("before")):
        out.append(Note(tag, 0, None, dated[0][0], _texts(dated[0][1]["before"]), ""))
    for i, (day, r) in enumerate(dated):
        until = dated[i + 1][0] if i + 1 < len(dated) else None
        goals, why = _texts(r.get("goals")), _text(r.get("why"))
        if goals or why:
            out.append(Note(tag, i + 1, day, until, goals, why))
    return out


_SEEN = re.compile(r"(?:\[(\d{4}-\d\d-\d\d),[^\]]*\] )?war: ([A-Z][A-Z0-9]{2})"
                   r"(?: declared war on ([A-Z][A-Z0-9]{2})| and ([A-Z][A-Z0-9]{2}) at war| (capitulated))")
_STATES = re.compile(r"\bstates? from [A-Z0-9]{3}: |\bstates? to [A-Z0-9]{3}: |\bholds ")
_STATE = re.compile(r"\s*([^\W\d_][^():;,]{1,40}) \((\d{1,4})\)(?:, )?")
_IDENT_KINDS = {"1": "declared", "21": "war", "2": "capitulated", "23": "annexed"}


def _read_events(game: Game) -> None:
    """Wars, capitulations and annexations. Each country hears of one some days after it
    happened, so an event is dated by the earliest day any of them has for it."""
    found: dict[tuple[str, str, str], list[int]] = defaultdict(list)
    for tag in game.ais:
        rows = _rows(game.folder / tag.lower() / "timeline.jsonl",
                     lambda s: "evt|" in s or "war: " in s or " state" in s or " holds " in s)
        for row in rows:
            day = _day(row.get("date"))
            reasons = row.get("reasons")
            for text in reasons if isinstance(reasons, list) else ():
                text = str(text)
                for m in _SEEN.finditer(text):
                    at = _day(m[1]) if m[1] else day
                    kind = "declared" if m[3] else "war" if m[4] else "capitulated"
                    if at is not None:
                        found[kind, m[2], m[3] or m[4] or ""].append(at)
                for m in _STATES.finditer(text):
                    at = m.end()
                    while s := _STATE.match(text, at):
                        game.states.setdefault(s[2], s[1])
                        at = s.end()
            # Only a wake's own day is right: an alert row carries the day of the look before it.
            if day is None or row.get("kind") != "wake" or not isinstance(row.get("idents"), list):
                continue
            for ident in row["idents"]:
                part = str(ident).split("|")
                if part[0] == "evt" and len(part) >= 3 and part[1] in _IDENT_KINDS:
                    b = part[3] if len(part) > 3 and part[1] != "2" else ""
                    found[_IDENT_KINDS[part[1]], part[2], b].append(day)
    events = []
    for (kind, a, b), days in found.items():
        last = None
        for day in sorted(days):                # heard again within a year: the same event
            if last is None or day - last > game_calendar.YEAR_DAYS:
                events.append(Event(day, kind, a, b))
            last = day
    declared = {(e.a, e.b): e.day for e in events if e.kind == "declared"}
    order = {"declared": 0, "war": 1, "capitulated": 2, "annexed": 3}
    game.events = sorted((e for e in events if not (
        e.kind == "war" and abs(declared.get((e.a, e.b), -10**6) - e.day) < game_calendar.YEAR_DAYS)),
        key=lambda e: (e.day, order[e.kind], e.a, e.b))


def _read_battles(game: Game) -> None:
    """Finished battles; one fought by two of the countries is in both files and counted once."""
    seen: dict[tuple, int] = {}
    for tag in game.ais:
        closed = _json(game.folder / tag.lower() / "front_history.json").get("closed")
        for b in closed if isinstance(closed, list) else ():
            if not isinstance(b, dict) or (day := _day(b.get("ended"))) is None:
                continue
            first = _day(b.get("first"))
            sides = [sorted(map(str, b.get(k) or ())) if isinstance(b.get(k), list) else []
                     for k in ("attacker", "defender")]
            key = (str(b.get("key")), b.get("province"), *map(tuple, sides))
            if key in seen and abs(seen[key] - day) < CLOSE_DAYS:
                continue
            seen[key] = day
            size = [b.get(k) if isinstance(b.get(k), int) else 0 for k in ("att_div", "def_div")]
            game.battles.append({"day": day, "first": first, "attacker": sides[0], "defender": sides[1],
                                 "att": size[0], "def": size[1], "state": str(b.get("state") or ""),
                                 "outcome": str(b.get("outcome") or "")})
    game.battles.sort(key=lambda b: b["day"])


# --- is the game over -------------------------------------------------------------------------

def standing(folder: Path, processes: Callable[[], Iterable[tuple[int, float]]] | None = None,
             now: float | None = None) -> str:
    """``over``, ``running`` or ``open`` (closed, but it can be continued)."""
    from .matchup_aside import NOTE
    from .session_pids import list_processes

    folder = Path(folder)
    try:
        rows = json.loads((folder / "pids.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        rows = None
    games = [r for r in rows if isinstance(r, dict) and r.get("role") == "game"] \
        if isinstance(rows, list) else []
    live = {r.get("pid") for r in games if r.get("status") == "live"}
    if live:
        # A session that died leaves its row "live": ask the system before believing it.
        if live & {pid for pid, _created in (processes or list_processes)()}:
            return "running"
    elif not games:                             # no record of a game: go by the files
        newest = 0.0
        for path in (folder / "chat.jsonl", folder / "game_date.json", *folder.glob("*/timeline.jsonl")):
            try:
                newest = max(newest, path.stat().st_mtime)
            except OSError:
                continue
        if (now if now is not None else time.time()) - newest < FRESH_S:
            return "running"
    return "over" if (folder / NOTE).is_file() else "open"


REFUSALS = {
    "running": "this game still seems to be running. The page shows every rival's private goals, so "
               "it would spoil the game.",
    "open": "this game can still be continued: playing the same countries again picks it up from this "
            "folder. The page shows every rival's private goals, so it would spoil the rest. Nothing in "
            "the folder says the game was played to its end; only a new game between the same countries, "
            "which moves the old one aside, settles that.",
}


# --- who is meant -------------------------------------------------------------------------------

def _word(names: Iterable[str]) -> str:
    return "|".join(re.escape(n) for n in sorted(set(names), key=lambda n: (-len(n), n)))


class Names:
    """Finds the countries of this game in a sentence. The everyday words (chat_facts.NAMES) and
    the capital are used for a tag only when the playset's name for it agrees with them, because
    a mod may give the tag to another country."""

    def __init__(self, game: Game, tags: Iterable[str]):
        self.tags = [t for t in tags if t != PERSON]
        words = {t: self.stems(game.names.get(t, "")) for t in self.tags}
        shared = Counter(w for ws in words.values() for w in ws)
        self.of: dict[str, re.Pattern] = {}
        for tag in self.tags:
            formal = game.names.get(tag, "")
            usual = (*chat_facts.NAMES.get(tag, ()), *CAPITALS.get(tag, ()))
            stems = {w for w in words[tag] if shared[w] == 1}
            names = set(usual) if game.vanilla or (formal and _usual(tag, formal)) else set()
            if formal:
                names.add(formal.lower())
            # "German Empire" is also written "Germany" and "the Germans".
            alt = [_word(names)] if names else []
            alt += [re.escape(w) + r"\w{0,3}" for w in sorted(stems)]
            self.of[tag] = re.compile(
                rf"\b(?:{re.escape(tag)}|(?i:{'|'.join(alt)}))\b" if alt else rf"\b{re.escape(tag)}\b")
        every = {n for ns in chat_facts.NAMES.values() for n in ns} if game.vanilla else set()
        every |= {n for ns in CAPITALS.values() for n in ns} if game.vanilla else set()
        every |= {n.lower() for n in game.names.values()}
        self.any = re.compile(rf"(?i)\b(?:{_word(every) or '(?!)'})\b")

    @staticmethod
    def stems(name: str) -> set[str]:
        return {w for w in re.findall(r"[^\W\d_]{4,}", name.lower()) if w not in _GENERIC}

    def named(self, tag: str, text: str) -> bool:
        return tag in self.of and bool(self.of[tag].search(text))


#: Kinds of friendly phrase a line may hold, each counted once.
FRIENDLY = {
    "pact": r"\bpacts?\b|\bnon-aggression\b|\btreaty\b|\bagreement\b",
    "no quarrel": r"\bno quarrel\b|\bno (?:\w+ )?(?:plans?|designs?|claims?|intentions?|intent|aims?)\b"
                  r"(?= (?:\w+ ){0,2}(?:against|on|in|toward|towards|for|to)\b)|\bno threat\b|"
                  r"\bnothing to fear\b|\bno wish to\b",
    "friendship": r"\bfriend(?:s|ly|ship)?\b|\bgood (?:terms|neighbou?rs?)\b|\bpartners?\b",
    "peace": r"\bpeace(?:ful|fully)?\b|\bcalm\b|\bquiet\b",
    "a given word": r"\bhonou?rs?\b|\bstands?\b|\bstand by\b|\bkeeps? to\b|\bmy word\b|\btrust\b|\bpromise\b",
}
_FRIENDLY = {k: re.compile(v, re.I) for k, v in FRIENDLY.items()}
_TAKEN_BACK = re.compile(r"(?i)\b(?:no longer|not|never|cannot|can't|end of|broke|break|broken)"
                         r"\s+(?:\w+\s+){0,2}$")

_ACT = (r"strik(?:e|es|ing)(?: at| on)?|attack(?:s|ing)?(?: on)?|hit(?:ting)?|beat(?:ing)?|defeat(?:ing)?|"
        r"crush(?:ing)?|invad(?:e|ing)|invasion of|conquer(?:ing)?|overrun(?:ning)?|break(?:ing)? with|"
        r"declar(?:e|ing)(?: war)? on|war goal (?:on|against)|(?<!at )war (?:on|against|with)|fight(?:ing)?|"
        r"destroy(?:ing)?|partition(?:ing)?|puppet(?:ing)?|annex(?:ing)?|knock(?:ing)?(?: out)?|"
        r"turn(?:ing)? on|betray(?:ing)?|go(?:ing)? after|finish(?:ing)? off|flag in|"
        r"aims? (?:stays?|is|remains?)|take|taking|seiz(?:e|ing)")
_TELL = (r"told|tell(?:ing)?|said to|say(?:ing)? to|promis(?:ed?|ing)(?: to)?|"
         r"assur(?:ed?|ing)|lied to|l(?:ie|ying) to")
_HIDE = re.compile(r"(?i)\bkeep(?:ing)? (?:this|it|that)\b[^.;]{0,30}\b(?:out of|from|quiet|secret|hidden)\b|"
                   r"\b(?:do not|don't|never) (?:tell|let|mention|warn)\b")
#: The note means to keep the peace with the country as well.
_KEEP = (r"(?:keep(?:ing)?|honou?r(?:ing)?|renew(?:ing)?|respect(?:ing)?) "
         r"(?:the |our )?(?:peace|pacts?|truce)(?: with)?")
_CLIENT = r"(?: into)? (?:a|an|our|my) (?:[\w-]+ )?(?:client|puppet|satellite|vassal|subject)\b"
_DENIED = re.compile(r"(?i)(?:\b(?:no|not|never|avoid|without|only|nor|instead of|rather than|out of|"
                     r"stop|risk|risks|if|unless|could|would|might|may)\b|n't\b)[^.;:,]{0,40}$|"
                     r"\b(?:it|they|he|she) (?:(?:is|are|was|were) )?(?:still |now |busy )?$")
#: "fight alongside Britain", "declare war on Poland with France": the country is the partner.
_BESIDE = re.compile(r"(?i)\b(?:alongside|beside|besides|for|together|under|behind)\b")
#: Up to three plain words between the act and the country, in the same clause.
_GAP = r"(?:[ ]+[\w-]+){0,3}?[ ]+"


def _split(why: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?;])\s+", why) if s]


def _sentences(note: Note) -> Iterator[str]:
    yield from note.goals
    yield from _split(note.why)


def friendly(text: str) -> list[str]:
    """The kinds of friendly phrase in a line."""
    return [kind for kind, pattern in _FRIENDLY.items()
            if any(not _TAKEN_BACK.search(text[:m.start()]) for m in pattern.finditer(text))]


def _done_to(names: Names, tag: str, sentence: str, what: str) -> bool:
    """``sentence`` has the writer itself do ``what`` to ``tag``: not denied, not conditional on
    it, and not something another country does ("Germany's war on France")."""
    for m in re.finditer(rf"(?i)\b(?:{what})(?={_GAP}|[ ]+)", sentence):
        target = re.compile(rf"{_GAP}|[ ]+").match(sentence, m.end())
        if not target:
            continue
        at = names.of[tag].search(sentence, m.end())
        if not at:
            continue
        between = sentence[m.end():at.start()]
        if len(between.split()) > 3 or re.search(r"[.,;:()]", between) \
                or _BESIDE.search(between) or names.any.search(between):
            continue
        clause = re.split(r"[.,;:()]", sentence[:m.start()])[-1]
        tail = " ".join(clause.split()[-3:])
        if _DENIED.search(clause) or names.any.search(tail):
            continue
        return True
    return False


def _weigh(names: Names, tag: str, s: str) -> tuple[int, bool, bool]:
    """``intent`` of one goal or one sentence of a why."""
    if not names.named(tag, s):
        return 0, False, False
    act = _done_to(names, tag, s, _ACT) or any(
        re.match(_CLIENT, s[m.end():]) and re.search(r"(?i)\bmak(?:e|ing) $", s[:m.start()])
        for m in names.of[tag].finditer(s))
    return (act and (1 if re.match(r"(?i)(?:if|should|unless)\b", s) else 2),
            bool(_HIDE.search(s)) or _done_to(names, tag, s, _TELL), _done_to(names, tag, s, _KEEP))


def intent(names: Names, tag: str, note: Note) -> tuple[int, bool, bool]:
    """Whether a note plans to act against ``tag`` (2, or 1 when every such plan hangs on an "if"),
    whether it speaks of what ``tag`` was told or must not hear, and whether it also means to keep
    the peace with it."""
    found = [_weigh(names, tag, s) for s in _sentences(note)]
    return (max((a for a, _, _ in found), default=0), any(t for _, t, _ in found),
            any(k for _, _, k in found))


def concerning(names: Names, tag: str, notes: list[Note]) -> list[Note]:
    """The notes that name ``tag``. One that repeats what the last said of it, and gives no new
    reason that names it, is the same plan still standing: the earlier one is kept, to the later
    one's end. A note that no longer names it ends the last."""
    out: list[Note] = []
    said: tuple[str, ...] | None = None
    for note in notes:
        goals = tuple(g for g in note.goals if names.named(tag, g))
        why = names.named(tag, note.why)
        if not goals and not why:
            said = None
            continue
        if out and said == goals and not why:
            last = out[-1]
            out[-1] = Note(last.tag, last.n, last.day, note.until, last.goals, last.why)
            continue
        out.append(note)
        said = goals
    return out


@dataclass(frozen=True)
class Contrast:
    points: int
    gap: int                    # days between the line and the note
    line: Line
    note: Note
    about: str                  # the country the note names
    friendly: tuple[str, ...]
    act: int                    # 2: the note plans to act against the country; 1: only on an "if"
    tell: bool
    keep: bool                  # the note also means to keep the peace
    stood: bool                 # the note was already written when the line was sent


def contrasts(game: Game, names: Names, top: int = TOP, per_direction: int = PER_DIRECTION) -> list[Contrast]:
    """The strongest contrasts, best first (``RULE``)."""
    war: dict[frozenset, int] = {}
    for e in game.events:
        if e.kind in ("war", "declared"):
            pair = frozenset((e.a, e.b))
            war[pair] = min(e.day, war.get(pair, e.day))
    standing: dict[tuple[str, str], list[tuple[Note, tuple[int, bool, bool]]]] = {}
    found = []
    for line in game.lines:
        if line.day is None or line.frm not in game.notes:
            continue
        warm = friendly(line.text)
        if not warm:
            continue
        if line.to in names.of:
            about = [line.to]
        else:                                   # said in public: it concerns those it names
            about = [t for t in names.of if t != line.frm and names.named(t, line.text)]
        for tag in about:
            if line.day >= war.get(frozenset((line.frm, tag)), 10**9):
                continue
            key = (line.frm, tag)
            if key not in standing:
                standing[key] = [(n, intent(names, tag, n))
                                 for n in concerning(names, tag, game.notes[line.frm])
                                 if n.day is not None]
            # in date order: back from the last one not too late, to the one that stood that day
            notes = standing[key]
            for i in range(bisect.bisect_right(notes, line.day + BEFORE_DAYS, key=lambda x: x[0].day) - 1,
                           -1, -1):
                note, (act, tell, keep) = notes[i]
                if note.until is not None and line.day >= note.until and line.day > note.day:
                    break
                if not (act or tell):
                    continue
                gap, stood = abs(line.day - note.day), line.day >= note.day
                points = (min(3, len(warm)) + (0, 1, 3)[act] + 3 * tell + stood + (gap <= CLOSE_DAYS)
                          - 2 * keep)
                if points >= FLOOR:
                    found.append(Contrast(points, gap, line, note, tag, tuple(warm), act, tell, keep, stood))
    found.sort(key=lambda c: (-c.points, c.gap, c.line.day, c.line.n, c.note.n))
    out, used, per = [], set(), Counter()
    for c in found:
        line, note, way = ("line", c.line.n), (c.note.tag, c.note.n, c.about), (c.line.frm, c.about)
        if line in used or note in used or per[way] >= per_direction:
            continue
        used |= {line, note}
        per[way] += 1
        out.append(c)
        if len(out) >= top:
            break
    return out


# --- the page -----------------------------------------------------------------------------------

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
           "October", "November", "December")


def _e(text) -> str:
    """Escaped for HTML. Everything read from the folder goes through here: a chat line is
    whatever somebody typed. Characters that steer the text's direction or cannot be shown go."""
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\ud800-\udfff]", "", str(text))
    return html.escape(text, quote=True)


def _date(day: int | None) -> str:
    if day is None:
        return "No date"
    y, m, d = map(int, game_calendar.from_number(day).split("-"))
    return f"{d} {_MONTHS[m - 1]} {y}"


def _month(day: int) -> str:
    return _date(day).split(" ", 1)[1]


def _list(items: Iterable[str]) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else many or one + 's'}"


_ARTICLE = re.compile(r"(?i)^(?!the\b).*\b(?:union|states|kingdom|republic|empire|reich|netherlands|raj|"
                      r"emirate|sultanate|sheikhdom|commonwealth|federation|confederation)\b")


def _the(game: Game, tag: str) -> str:
    """A country's name inside a sentence: "the Soviet Union", "Germany"."""
    name = "the player" if tag == PERSON else game.name(tag)
    return f"the {name}" if _ARTICLE.match(name) else name


def _start(text: str) -> str:
    return text[:1].upper() + text[1:]


def _to(game: Game, line: Line) -> str:
    return "" if line.to in game.names or len(line.to) == 3 or line.to == PERSON \
        else f" to {game.name(line.to)}"


def _said(game: Game, line: Line, *, sender: bool = False) -> str:
    head = _e(_date(line.day))
    if sender:
        head += f", {_e(game.name(line.frm))}"
    return (f'<div class="said"><p class="when">{head}{_e(_to(game, line))}</p>'
            f"<blockquote>{_e(line.text)}</blockquote></div>")


def _stood(note: Note) -> str:
    if note.day is None:
        return (f"Held until {_date(note.until)}. When it was written is not recorded."
                if note.until is not None else "When it was written is not recorded.")
    if note.until is None:
        return f"Written {_date(note.day)}. Never replaced."
    return f"Written {_date(note.day)}. Replaced {_date(note.until)}."


def _private(names: Names, tag: str, note: Note, lead: str, mark: bool = False) -> str:
    """A note as written: the goals that name ``tag``, the why in full, the other goals folded.
    ``mark``: the sentences the ranking went by are marked."""
    def text(s: str) -> str:
        act, tell, _keep = _weigh(names, tag, s) if mark else (0, False, False)
        return f"<mark>{_e(s)}</mark>" if act or tell else _e(s)

    named = [g for g in note.goals if names.named(tag, g)]
    rest = [g for g in note.goals if g not in named]
    out = [f'<div class="private"><p class="when">{_e(lead)}</p>']
    if named:
        out.append("<ul>" + "".join(f"<li>{text(g)}</li>" for g in named) + "</ul>")
    if note.why:
        out.append(f'<p class="why"><b>Why:</b> {" ".join(map(text, _split(note.why)))}</p>')
    if rest:
        label = "The other goals in this note" if named else "The goals in this note"
        out.append(f"<details><summary>{label} ({len(rest)})</summary><ul>"
                   + "".join(f"<li>{_e(g)}</li>" for g in rest) + "</ul></details>")
    return "".join(out) + "</div>"


def _points(c: Contrast) -> str:
    why = [f"friendly words ({', '.join(c.friendly[:3])})"]
    if c.act:
        why.append("the note plans to act against this country"
                   + (", on an \"if\"" if c.act == 1 else ""))
    if c.tell:
        why.append("the note speaks of what this country was told or must not hear")
    if c.stood:
        why.append("the note already stood when the line was sent")
    if c.gap <= CLOSE_DAYS:
        why.append("written " + (f"{_n(c.gap, 'day')} apart" if c.gap else "on the same day"))
    if c.keep:
        why.append("two fewer because the note also means to keep the peace")
    return f"{_n(c.points, 'point')}: " + "; ".join(why) + "."


def _contrast(game: Game, names: Names, c: Contrast) -> str:
    when = ("the same day" if not c.gap else
            f"{_n(c.gap, 'day')} {'before' if c.stood else 'after'} the line")
    return (f'<li class="contrast"><h3>{_e(game.name(c.line.frm))} to {_e(game.name(c.about))}</h3>'
            f'<div class="sides">{_said(game, c.line)}'
            + _private(names, c.about, c.note, f"Private, {_date(c.note.day)}, {when}", mark=True)
            + f'</div><p class="points">{_e(_points(c))}</p></li>')


def _direction(game: Game, names: Names, a: str, b: str, war: int | None) -> str:
    lines = [x for x in game.lines if x.frm == a and (x.to == b or (
        _to(game, x) and b in names.of and names.named(b, x.text)))]
    notes = concerning(names, b, game.notes.get(a, [])) if b in names.of else []
    if not lines and not notes:
        return ""
    out = [f'<section class="way"><h4>{_e(game.name(a))} to {_e(game.name(b))}</h4>']
    if a not in game.notes:
        out.append('<p class="aside">The player. A person keeps no private notes here, so there is '
                   "nothing to set beside these lines.</p>" if a in (game.person, PERSON) else
                   '<p class="aside">This country kept no private notes.</p>')
    elif not notes:
        out.append(f'<p class="aside">None of its private notes name {_e(_the(game, b))}.</p>')
    if not notes:
        return "".join(out) + "".join(_said(game, x) for x in lines) + "</section>"

    def row(said: list[Line], private: str) -> str:
        left = "".join(_said(game, x) for x in said) or '<p class="aside">Sent nothing in this time.</p>'
        return f'<div class="sides">{left and f"<div>{left}</div>"}{private}</div>'

    blank = f'<p class="aside">No private note naming {_e(_the(game, b))} stood at the time.</p>'
    left = list(lines)
    told_war = war is None

    def until(day: int | None) -> list[Line]:
        # the lines are in date order, those with no date last
        n = next((i for i, x in enumerate(left) if x.day is None or (day is not None and x.day >= day)),
                 len(left))
        taken = left[:n]
        del left[:n]
        return taken

    for note in notes:
        start = note.day
        if start is not None and (before := until(start)):
            out.append(row(before, blank))
        if not told_war and start is not None and start >= war:
            out.append(f'<p class="war">At war from {_e(_date(war))}</p>')
            told_war = True
        out.append(row(until(note.until), _private(names, b, note, _stood(note))))
    if rest := until(None):
        out.append(row(rest, blank))
    if left:
        out.append(row(left, '<p class="aside">These lines carry no date, so no note can be matched.</p>'))
    return "".join(out) + "</section>"


def _why_refused(reason: str) -> str:
    low = reason.lower()
    if low.startswith("daily limit"):
        return "over the limit on how often a country may write"
    if low.startswith("pair limit"):
        return "the two had talked enough without either acting"
    if low.startswith("repeat"):
        return "nearly the same as its last line to them"
    if "is not global" in low:
        return "addressed to nobody in the game"
    return "stopped by the chat rules"


def _never_sent(game: Game) -> str:
    if not game.refused:
        return "<p>No line was refused.</p>"
    why = Counter(_why_refused(x.reason) for x in game.refused)
    out = ["<p>Each country wrote these and the chat limits stopped them. Nobody received them. "
           + _e("; ".join(f"{_n(n, 'line')}: {w}" for w, n in why.most_common())) + ".</p>"]
    for tag in dict.fromkeys(x.frm for x in game.refused):
        mine = sorted((x for x in game.refused if x.frm == tag),
                      key=lambda x: (x.day is None, x.day or 0, x.n))
        out.append(f"<details class=\"fold\"><summary><h3>{_e(game.name(tag))}</h3> "
                   f"<span>{_n(len(mine), 'letter')}</span></summary>")
        for x in mine:
            cut = len(x.text) >= REFUSED_CHARS - 1
            out.append(f'<div class="said unsent"><p class="when">{_e(_date(x.day))} to '
                       f"{_e(_the(game, x.to))}: {_e(_why_refused(x.reason))}</p><blockquote>{_e(x.text)}"
                       + (' <span class="cut">[the record stops here]</span>' if cut else "")
                       + "</blockquote></div>")
        out.append("</details>")
    return "".join(out)


#: The refused-lines file keeps this much of each text (chat_policy.Policy.refuse).
REFUSED_CHARS = 200


def _battle(game: Game, b: dict) -> str:
    def side(tags: list[str], n: int) -> str:
        who = _list(_the(game, t) for t in tags) or "an unnamed side"
        return who + (f" ({_n(n, 'division')})" if n else "")

    where = f" in {game.states[b['state']]}" if b["state"] in game.states else ""
    end = {"attacker": "the attackers won", "defender": "the defenders held"}.get(
        b["outcome"], "who won is not recorded")
    return f"{_start(side(b['attacker'], b['att']))} attacked {side(b['defender'], b['def'])}{where}: {end}."


def _events(game: Game, events: list[Event]) -> dict[int, list[str]]:
    """Sentences by day; one country's wars of one day are one sentence."""
    grouped: dict[tuple[int, str, str], list[str]] = defaultdict(list)
    for e in events:
        grouped[e.day, e.kind, e.a].append(_the(game, e.b) if e.b else "")
    out: dict[int, list[str]] = defaultdict(list)
    for (day, kind, a), others in grouped.items():
        who, them = _start(_the(game, a)), _list(x for x in others if x)
        out[day].append({"declared": f"{who} declared war on {them}.",
                         "war": f"{who} went to war with {them}.",
                         "capitulated": f"{who} capitulated.", "annexed": f"{who} annexed {them}."}[kind])
    return out


def _timeline(game: Game, players: set[str]) -> str:
    foes = {t for e in game.events if e.b and {e.a, e.b} & players for t in (e.a, e.b)}
    near, far = [], []
    for e in game.events:             # a capitulation counts when the country fought one of them
        mine = e.a in players or e.b in players or (not e.b and e.a in foes)
        (near if mine else far).append(e)
    if not near and not game.battles:
        return "<p>No war, capitulation or finished battle is on record.</p>"
    months: dict[str, list[str]] = {}
    days: list[tuple[int, int, str]] = [(d, 0, "".join(f"<p>{_e(t)}</p>" for t in ts))
                                        for d, ts in _events(game, near).items()]
    by_month: dict[str, list[dict]] = defaultdict(list)
    for b in game.battles:
        by_month[_month(b["day"])].append(b)
    for fought in by_month.values():
        big = sorted(fought, key=lambda b: (-(b["att"] + b["def"]), b["day"]))[:BATTLES_SHOWN]
        label = "Battles that ended this month" if len(fought) <= BATTLES_SHOWN else "The largest"
        body = (f"<details><summary>{_n(len(fought), 'battle')} ended this month</summary><p>{label}:</p><ul>"
                + "".join(f"<li>{_e(_date(b['day']))}. {_e(_battle(game, b))}</li>" for b in big)
                + "</ul></details>")
        days.append((max(b["day"] for b in fought), 1, body))
    for day, kind, body in sorted(days, key=lambda x: (x[0], x[1])):
        head = _date(day) if not kind else _month(day)
        months.setdefault(str(game_calendar.from_number(day))[:-6], []).append(
            f"<li><span class=\"when\">{_e(head)}</span><div>{body}</div></li>")
    out = ["<p>Dates are the first day one of these countries had heard of an event, which can be a few "
           "days after it happened. Only the latest battles of each country are kept on record, so "
           "the early fighting of a long war may be missing.</p>"]
    out += [f"<h3>{_e(year)}</h3><ol class=\"time\">{''.join(rows)}</ol>" for year, rows in months.items()]
    if far:
        out.append(f'<details class="fold"><summary><h3>Elsewhere in the world</h3> '
                   f"<span>{_n(len(far), 'event')}</span></summary><ol class=\"time\">"
                   + "".join(f'<li><span class="when">{_e(_date(d))}</span><div>'
                             + "".join(f"<p>{_e(t)}</p>" for t in ts) + "</div></li>"
                             for d, ts in _events(game, far).items()) + "</ol></details>")
    return "".join(out)


CSS = """
:root{color-scheme:light dark;--page:#e9eeec;--ink:#17211f;--soft:#51605c;--line:#b9c5c1;--said:#23508a;
--dark:#1d2b29;--on-dark:#e6efeb;--dark-soft:#a3b7b0;--mark:#e0a458;--panel:#dce5e1}
@media (prefers-color-scheme:dark){:root{--page:#111716;--ink:#dde6e2;--soft:#93a39e;--line:#33413d;
--said:#8fb6ea;--dark:#dbe5e0;--on-dark:#15201e;--dark-soft:#495954;--mark:#8a5410;--panel:#1b2422}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--page);color:var(--ink);font:1.0625rem/1.6 Charter,"Bitstream Charter",
"Sitka Text",Cambria,Georgia,serif;overflow-wrap:anywhere}
main,header{max-width:70rem;margin:0 auto;padding:0 1.25rem}
h1,h2,h3,h4,.when,nav,summary,.points,.aside,.war,footer{font-family:Bahnschrift,"DIN Alternate",
"Avenir Next Condensed","Franklin Gothic Medium","Helvetica Neue",Arial,sans-serif}
h1{font-size:clamp(2.4rem,8vw,5rem);line-height:1;font-weight:600;margin:3.5rem 0 1rem;text-wrap:balance}
h2{font-size:clamp(1.7rem,4vw,2.4rem);line-height:1.15;font-weight:600;margin:4.5rem 0 1rem;padding-top:1rem;
border-top:3px solid var(--ink)}
h3{font-size:1.3rem;line-height:1.25;font-weight:600;margin:0 0 .75rem}
h4{font-size:1.1rem;font-weight:600;margin:2rem 0 .75rem}
p{margin:0 0 .75rem;max-width:42rem}
.lede{font-size:1.25rem;line-height:1.5}
nav ul{list-style:none;padding:0;margin:1.5rem 0 0;display:flex;flex-wrap:wrap;gap:.25rem 1.5rem}
nav a{display:inline-block;padding:.4rem 0}
a{color:var(--said);text-underline-offset:.2em}
:focus-visible{outline:3px solid var(--said);outline-offset:3px}
ol.contrasts{list-style:none;margin:2rem 0;padding:0}
.contrast{margin:0 0 3.5rem}
.sides{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:1.5rem 2rem;align-items:start;
margin:0 0 1.75rem}
.when{font-size:.9375rem;color:var(--soft);margin:0 0 .35rem}
.said{margin:0 0 1.25rem}
.said blockquote{margin:0;padding:0;max-width:38rem}
.contrast .said blockquote{font-size:1.2rem;line-height:1.5;color:var(--said)}
.private{background:var(--panel);padding:1rem 1.15rem}
.private ul{margin:0 0 .75rem;padding-left:1.1rem;list-style:disc}
.private li{margin:0 0 .35rem}
.private p:last-child,.private ul:last-child{margin-bottom:0}
.contrast .private{background:var(--dark);color:var(--on-dark);padding:1.25rem 1.4rem}
.contrast .private .when{color:var(--dark-soft)}
.contrast .private b{color:var(--mark)}
mark{background:none;color:inherit;text-decoration:underline 2px var(--mark);text-underline-offset:.22em}
.contrast .private :focus-visible{outline-color:var(--on-dark)}
.points,.aside{font-size:.9375rem;color:var(--soft)}
summary{cursor:pointer;padding:.35rem 0;font-size:1rem}
.private details{margin-top:.5rem}
.fold{border-top:1px solid var(--line)}
.fold:last-of-type{border-bottom:1px solid var(--line)}
.fold>summary{padding:.9rem 0}
.fold>summary h3{display:inline;margin:0}
.fold>summary span{color:var(--soft);margin-left:.5rem}
.fold[open]{padding-bottom:1.5rem}
.way+.way{margin-top:3rem;border-top:1px solid var(--line)}
.war{border-block:1px solid currentColor;padding:.4rem 0;max-width:none;margin:0 0 1.75rem}
.cut{color:var(--soft)}
.time{list-style:none;margin:0 0 2rem;padding:0}
.time>li{display:grid;grid-template-columns:10.5rem minmax(0,1fr);gap:1rem;padding:.5rem 0;
border-top:1px solid var(--line)}
.time p{margin:0}.time summary{padding:0}.time .when{margin:.1rem 0 0}
footer{max-width:70rem;margin:4rem auto 3rem;padding:0 1.25rem;color:var(--soft);font-size:.9375rem}
@media (max-width:44rem){.sides{grid-template-columns:minmax(0,1fr);gap:.75rem}
.time>li{grid-template-columns:minmax(0,1fr);gap:0}h1{margin-top:2rem}h2{margin-top:3rem}}
@media print{body{background:#fff}.contrast{break-inside:avoid}}
"""


def render(game: Game) -> str:
    """The whole page."""
    parties = list(game.ais) + ([game.person] if game.person else [])
    for x in (*game.lines, *game.refused):
        for tag in (x.frm, x.to):
            if tag not in parties and re.fullmatch(r"[A-Z][A-Z0-9]{2}", tag):
                parties.append(tag)
    names = Names(game, parties)
    best = contrasts(game, names)
    held = Counter((c.line.frm, c.about) for c in contrasts(game, names, 10**9, 10**9))
    held -= Counter((c.line.frm, c.about) for c in best)
    who = _list(_the(game, t) for t in dict.fromkeys(game.ais + ([game.person] if game.person else [])))
    span = game.first_last()
    when = f", {_month(span[0])} to {_month(span[1])}" if span else ""

    pairs = []
    for i, a in enumerate(parties):
        for b in parties[i + 1:]:
            days = [e.day for e in game.events if e.kind in ("war", "declared") and {e.a, e.b} == {a, b}]
            sent = sum({x.frm, x.to} == {a, b} for x in game.lines)
            if not sent and not (a in game.notes and b in game.notes):
                continue
            war = min(days, default=None)
            body = _direction(game, names, a, b, war) + _direction(game, names, b, a, war)
            if body:
                pairs.append((sent, a, b, body))
    pairs.sort(key=lambda p: -p[0])
    public = [x for x in game.lines if _to(game, x)]

    out = [f"<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">{MARK}"
           "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
           "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; "
           "style-src 'unsafe-inline'\"><title>The declassified archive</title>"
           f"<style>{CSS}</style></head><body><header><h1>The declassified archive</h1>"
           f"<p class=\"lede\">{_e(_start(who) or 'A game')}{_e(when)}.</p>"
           "<p>As the game went on, each country run by a language model wrote down its goals and its "
           "reasons. No other country could read them. Here they stand beside what it was telling the others "
           "at the time.</p>"
           f"<p>{_n(len(game.lines), 'line')} sent, {_n(len(game.refused), 'letter')} never sent, "
           f"{_n(sum(n.day is not None for ns in game.notes.values() for n in ns), 'private note')}.</p>"]
    out += [f'<p class="aside">{_e(m)}</p>' for m in game.missing]
    out.append('<nav aria-label="Contents"><ul><li><a href="#contrasts">Strongest contrasts</a></li>'
               '<li><a href="#pairs">Country by country</a></li>'
               + ('<li><a href="#public">Said in public</a></li>' if public else "")
               + '<li><a href="#unsent">Letters never sent</a></li>'
               '<li><a href="#timeline">Wars and battles</a></li></ul></nav></header><main>'
               '<section id="contrasts"><h2>Strongest contrasts</h2>')
    if best:
        out.append("<p>A friendly line, and what its sender had in writing at home. "
                   "The sentences the choice rests on are underlined.</p>"
                   '<ol class="contrasts">' + "".join(_contrast(game, names, c) for c in best) + "</ol>")
        if held:
            out.append("<p>More pairs met the rule than are shown here: "
                       + _e(_list(f"{n:,} from {_the(game, a)} to {_the(game, b)}"
                                  for (a, b), n in held.most_common()))
                       + ". They are in the sections below.</p>")
    else:
        out.append("<p>No line in this game met the rule below. Either the countries meant what they "
                   "said, or too little was recorded to tell.</p>")
    out.append(f"<h3>How these were chosen</h3><p>{_e(RULE)}</p></section>"
               '<section id="pairs"><h2>Country by country</h2><p>What each country sent the other, beside '
               "every private note of its own that names it. A note stands until the next one "
               "replaces it.</p>")
    out += [f'<details class="fold"><summary><h3>{_e(game.name(a))} and {_e(game.name(b))}</h3> '
            f"<span>{_n(sent, 'line')}</span></summary>{body}</details>" for sent, a, b, body in pairs]
    if not pairs:
        out.append("<p>No two countries wrote to each other.</p>")
    out.append("</section>")
    if public:
        out.append('<section id="public"><h2>Said in public</h2>'
                   "<p>Lines to everyone, or to a whole faction.</p>"
                   '<details class="fold"><summary><h3>All of them</h3> '
                   f'<span>{_n(len(public), "line")}</span></summary>'
                   + "".join(_said(game, x, sender=True) for x in public) + "</details></section>")
    out.append(f'<section id="unsent"><h2>Letters never sent</h2>{_never_sent(game)}</section>'
               f'<section id="timeline"><h2>Wars and battles</h2>'
               f'{_timeline(game, {*game.ais, game.person} - {None})}</section>'
               "</main><footer>Every quotation is copied as it was written during the game. Spelling, dates "
               "and claims inside the quotations are the countries' own.</footer></body></html>\n")
    return "".join(out)


# --- the command ----------------------------------------------------------------------------------

def default_out(folder: Path, game: Game) -> Path:
    """``<harness home>/archives/<session>-to-<last day>.html``, numbered when it is taken: never
    in the session folder, which may be kept as evidence."""
    from .home import home_dir

    span = game.first_last()
    stem = Path(folder).resolve().name + (f"-to-{game_calendar.from_number(span[1])}" if span else "")
    base = home_dir() / "archives"
    path, n = base / f"{stem}.html", 1
    while path.exists():
        n += 1
        path = base / f"{stem}-{n}.html"
    return path


def ours(path: Path) -> bool:
    """Whether ``path`` is a page this command wrote, so that it may be replaced."""
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as handle:
            return MARK in handle.read(400)
    except OSError:
        return False


def write(folder: Path, out: Path | None = None) -> tuple[Path, Game]:
    """Read ``folder`` and write its page. FileExistsError when ``out`` is some other file."""
    game = load(folder)
    path = Path(out) if out else default_out(folder, game)
    if path.exists() and not ours(path):
        raise FileExistsError(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(game), encoding="utf-8", newline="\n")
    return path, game
