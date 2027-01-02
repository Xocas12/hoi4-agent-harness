"""The world file: everything a player can see, kept on disk as Markdown an LLM can read in parts.

The chat model of a baked-plan game (baked.py) gets the game three ways today: the live state
line, one long brief (``WorldWatch.text``), and up to 24 ``look`` views answered as JSON. That is
a picture it cannot search, with no record of what changed, and every look costs a model round.

This module writes the same information as a small tree of Markdown files (docs/world-file-design.md):

* ``INDEX.md``: read first, always in the prompt. The date and how old each source is, the
  top bar, alerts, what changed since the model last looked, one line per section file with its
  source, date and size, and one line per country that matters.
* ``you/*.md``: the country's own screens (top bar, politics, research, economy, army, fronts,
  navy and air, intelligence, projects, occupation, diplomacy).
* ``world/*.md``: what every player sees (wars, treaties, factions, tension, every country in one
  table, who holds whose land).
* ``countries/<TAG>.md``: one page per country, public facts first, then what the reader's
  intel shows of its army, industry and politics.
* ``events.md`` and ``changes.md``: the message feed from game.log, and a dated log of every
  fact that changed between two builds.

Nothing here reads the save by itself except the intel ledger (``read_ledger``): every other
number comes from the existing readers (world.py, world_full.py, world_public.py,
adapters/logtail.py), so a foreign army, factory count or stockpile is shown through the same
intel bands (intel.py) as everywhere else. Each file says where it came from (the live log or
the monthly save) and of what date.

``WorldFile`` keeps the tree current (``refresh``: cheap for the log, a reread when the game
writes a new save), writes each file atomically, and answers ``lookup(view, id)`` in the shape
``baked.ask_looking`` already uses, adding ``file``, ``find`` and ``changes`` to the views.
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import game_calendar, manpower_words, playset_countries, playset_text, war_ledger
from .playset_countries import majors

INDEX = "INDEX.md"
CHANGES = "changes.md"
EVENTS = "events.md"
STATE_FILE = ".state.json"
#: Rough size of a token in characters, for the size column of the index (dense tags and
#: numbers run nearer 3; prose nearer 4.5).
CHARS_PER_TOKEN = 4
#: One page of a file as ``lookup`` returns it (ask_looking cuts everything looked at to 40,000
#: characters, so three pages fit in a round).
PAGE_CHARS = 12000
#: The index is in every prompt: it is cut to this.
INDEX_CHARS = 6000
MAJORS = ("GER", "SOV", "ENG", "FRA", "ITA", "JAP", "USA")
#: Change entries kept in the state file, and shown in the index.
CHANGES_KEPT = 1500
INDEX_CHANGES = 24
#: More changes than this from one file in one build are cut in the log (the file has them all).
FOLD_OVER = 60
#: Lines one file may take of the index's change list.
INDEX_PER_FILE = 4
#: Log events that are the harness talking to itself, not the game.
_QUIET = ("info",)


# --- small helpers ------------------------------------------------------------------------------


def iso(value) -> str:
    """``1938.1.1.2`` or ``1938-01-01`` as ``1938-01-01``; empty when there is no date."""
    match = re.match(r"\s*(\d{4})[.-](\d{1,2})[.-](\d{1,2})", str(value or ""))
    return f"{int(match[1]):04d}-{int(match[2]):02d}-{int(match[3]):02d}" if match else ""


def days_between(earlier: str, later: str) -> int | None:
    try:
        return game_calendar.days_between(earlier, later)
    except (TypeError, ValueError):
        return None


#: A page whose as-of date is more than this many game days before the game's date is stale:
#: the INDEX marks it and ``look`` says so above its text (#423: rehearsal 8 showed espionage.md
#: as of 1942-02 while the game was in 1942-09, with nothing to say it was old). A save section
#: is up to a month old by design (the game saves on the 1st), hence the margin.
STALE_DAYS = 45
_ASOF = re.compile(r"^source: .*?\| as of (?P<asof>[^|]*)\|", re.M)
_SAVE_OF = re.compile(r"^source: .*?\| save of (?P<save>[^|]*)\|", re.M)
#: A page built from a save more than this many game days before the game's date shows its age
#: above its text in ``look`` and in the INDEX (#1492); STALE_DAYS is the stronger warning.
OLD_DAYS = 3
#: the Files heading's note that pages can be of different dates (#1492)
DATES_NOTE = ('; files can be of different dates: "save of" names the older save a page was '
              'built from')


def page_asof(text: str) -> str:
    """The date a page's data is as of ('' when it has none): the save it was built from when the
    header names one (#1492), else the newest game date in its "as of" field."""
    head = (text or "")[:600]
    m = _SAVE_OF.search(head)
    if m:
        found = re.findall(r"\d{4}[.-]\d{1,2}[.-]\d{1,2}", m.group("save"))
        if found:
            return min(iso(d) for d in found)
    m = _ASOF.search(head)
    found = re.findall(r"\d{4}[.-]\d{1,2}[.-]\d{1,2}", m.group("asof")) if m else []
    return max((iso(d) for d in found), default="")


def age_note(text: str, today: str) -> str:
    """The line that tells the model a page is older than the game (#1492): the STALE warning past
    STALE_DAYS; for a page whose header names an older save ("save of"), that save's date and age
    past OLD_DAYS; else ''. A page without "save of" already says its date in "as of"."""
    stale = stale_note(text, today)
    if stale:
        return stale
    if not _SAVE_OF.search((text or "")[:600]):
        return ""
    asof = page_asof(text)
    age = days_between(asof, today) if asof and today else None
    if age is None or age <= OLD_DAYS:
        return ""
    return (f"AS OF {asof}: built from the save of {asof}, {age} game days before the game's date "
            f"({today}). The live blocks of your prompt are newer.")


def stale_note(text: str, today: str) -> str:
    """The line that tells the model a page is stale ('' when it is not, or a date is missing)."""
    asof = page_asof(text)
    age = days_between(asof, today) if asof and today else None
    if age is None or age <= STALE_DAYS:
        return ""
    return (f"STALE PAGE: as of {asof}, {age} game days before the game's date ({today}). "
            "What it says may have changed since: trust the live blocks of your prompt over it, "
            "and hedge what you take from it.")


#: #1517: a page more than this many game days older than the game says its age above its text
#: (picture_note), and the responder logs a build whose save is that old (baked.picture_age_line).
PICTURE_OLD_DAYS = 10


def picture_note(text: str, today: str) -> str:
    """The line that tells the model a page is more than PICTURE_OLD_DAYS old and not yet STALE
    ('' otherwise): W1's SPR planned for three weeks from pages "as of 1945-07-07" with nothing
    above them saying how old that was."""
    asof = page_asof(text)
    age = days_between(asof, today) if asof and today else None
    if age is None or age <= PICTURE_OLD_DAYS or age > STALE_DAYS:
        return ""
    return (f"AS OF {asof}: this page is {age} game days older than the game ({today}). The live "
            "blocks of your prompt are newer: trust them where the two differ.")


#: The longest a build waits for its own parse of the save (#482); past it the build goes on
#: with the last save's public half and the parse finishes in the background.
SAVE_READ_TIMEOUT_S = 10.0
#: What ``WorldFile._read_public`` answers while its parse is still running.
STILL_READING = object()
#: The INDEX's war section title (war_ledger.block); the responder drops it when its live block
#: from the perception thread is in the same prompt.
WAR_TITLE = war_ledger.SECTION


def _is_war_line(line: str) -> bool:
    return line.startswith(("AT WAR ", "Capitulated, still formally at war"))


def tokens(chars: int) -> int:
    return -(-chars // CHARS_PER_TOKEN)


def _scalar(value) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _s(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{round(value, 2):g}"
    return str(value)


def _empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _inline(value) -> str:
    """A dict or list on one line: ``key value; key value`` and ``a, b, c``."""
    if _scalar(value):
        return _s(value)
    if isinstance(value, dict):
        return "; ".join(f"{k} {_inline(v) if _scalar(v) else '(' + _inline(v) + ')'}"
                         for k, v in value.items() if not _empty(v))
    return ", ".join(_inline(v) if _scalar(v) else "(" + _inline(v) + ")" for v in value)


#: Keys a view repeats on every answer, and keys whose number is a state id.
_SKIP = ("view", "tag")
_STATE_KEYS = ("state", "from_state", "to_state")
#: A list entry longer than this is spread over several lines.
LINE_CHARS = 220


def render(value, indent: int = 0, cap: int = 40, name=None) -> list[str]:
    """A view's answer (the dicts ``world.query`` returns) as compact lines: one ``key: value``
    per scalar, one line per list entry, nesting by two spaces. Lists are cut at ``cap``;
    ``name`` turns a state id into the state's name."""
    pad = "  " * indent
    out: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _SKIP or _empty(item):
                continue
            if name is not None and key in _STATE_KEYS and isinstance(item, int):
                item = name(item)
            if _scalar(item):
                out.append(f"{pad}{key}: {_s(item)}")
            elif isinstance(item, list) and all(_scalar(x) for x in item):
                more = f" (+{len(item) - cap} more)" if len(item) > cap else ""
                out.append(f"{pad}{key}: " + ", ".join(_s(x) for x in item[:cap]) + more)
            elif isinstance(item, dict) and len(item) <= 12 and all(_scalar(x) for x in item.values()):
                out.append(f"{pad}{key}: {_inline(item)}")
            else:
                out.append(f"{pad}{key}:")
                out += render(item, indent + 1, cap, name)
    elif isinstance(value, list):
        for item in value[:cap]:
            if isinstance(item, dict) and name is not None:
                item = {k: name(v) if k in _STATE_KEYS and isinstance(v, int) else v
                        for k, v in item.items()}
            line = _inline(item)
            if len(line) <= LINE_CHARS or not isinstance(item, dict):
                out.append(f"{pad}- {line}")
                continue
            flat = {k: v for k, v in item.items() if _scalar(v)}
            out.append(f"{pad}- {_inline(flat)}")
            out += render({k: v for k, v in item.items() if not _scalar(v)}, indent + 1, cap, name)
        if len(value) > cap:
            out.append(f"{pad}(+{len(value) - cap} more)")
    else:
        out.append(pad + _s(value))
    return out


# --- what a build reads -------------------------------------------------------------------------


@dataclass
class Section:
    """One file of the tree. ``facts`` are what the change log watches: a label with ``True``
    is a thing that exists (reported as new or ended), a label with a value is a reading
    (reported as ``old -> new``; a number only once it moved by its tolerance in ``tol``)."""

    path: str
    title: str
    what: str
    source: str
    asof: str
    lines: list[str] = field(default_factory=list)
    facts: dict[str, object] = field(default_factory=dict)
    tol: dict[str, float] = field(default_factory=dict)
    #: False when the source was missing: the file says so and its old facts are kept.
    ok: bool = True
    #: The date of the save the section was built from, when it is older than ``asof`` (#1492):
    #: a page built on a later log pass still holds that save's data.
    save_of: str = ""

    def text(self) -> str:
        save = f"save of {self.save_of} | " if self.save_of and self.save_of != self.asof else ""
        head = [f"# {self.title}", f"source: {self.source} | as of {self.asof or 'unknown'} | "
                f"{save}file: {self.path}", ""]
        return "\n".join(head + self.lines).rstrip() + "\n"


@dataclass
class Sources:
    """Everything one build reads, already loaded: the live state from game.log, the country's
    own picture and the public world from the newest save, and the names."""

    me: str
    player: str
    state: object | None = None        # types.GameState (adapters/logtail.py)
    observer: object | None = None     # world.WorldObserver
    pic: object | None = None          # world.Picture, filtered to what ``me`` sees
    brief: list[str] = field(default_factory=list)
    save_events: list[str] = field(default_factory=list)
    public: object | None = None       # world_public.PublicWorld
    names: dict[str, str] = field(default_factory=dict)
    #: The intel ledger of the save, for every country (fog.ledger), intelb lines folded in.
    ledger: dict[str, object] = field(default_factory=dict)
    #: Tags whose ledger row a newer ``intelb`` bucket line replaced.
    intelb: set[str] = field(default_factory=set)
    #: Problems the build found (fog.reconcile drops, stale sources): alerts.Alert.
    problems: list = field(default_factory=list)
    index: object | None = None
    layer: object | None = None
    notes: list[str] = field(default_factory=list)
    #: The newest game date of any LLMB line, any country (WorldFile._newest_log_date).
    log_date_any: str = ""
    #: alerts.Alert of this build (alerts.run over the PageContexts), most severe first.
    alerts: list = field(default_factory=list)
    #: The detectors have not compared this build's save yet (#1642): ``alerts`` are older ones.
    alerts_pending: bool = False
    #: False when no person plays: ``player`` is then another LLM-run country (#321).
    person: bool = True
    #: ``name`` answers kept for this build: (the public world, the names, {tag: name}).
    _named: tuple = field(default=(None, None, None), repr=False, compare=False)

    @property
    def log_date(self) -> str:
        return iso(getattr(self.state, "date", "")) if self.state is not None else ""

    def other_label(self) -> str:
        """How a list marks ``player``: the person, or (no person) the other player."""
        return " (the person)" if self.person else " (the other player)"

    @property
    def save_date(self) -> str:
        if self.pic is not None and getattr(self.pic, "date", None):
            return iso(self.pic.date)
        return iso(getattr(self.public, "date", "")) if self.public is not None else ""

    @property
    def date(self) -> str:
        return max(self.log_date, self.save_date)

    @property
    def world(self):
        return getattr(self.pic, "world", None) if self.pic is not None else None

    def name(self, tag: str) -> str:
        public = self.public
        if public is not None:
            # One answer per tag and build: the wars section alone asked 550 times a pass for
            # some sixty countries (#928), and the name is a walk through the save's
            # countries, owners and wars. The public world is not changed once it is read.
            kept = self._named
            if kept[0] is not public or kept[1] is not self.names:
                kept = self._named = (public, self.names, {})
            found = kept[2].get(tag)
            if found is None:
                from . import world_public as WP

                found = kept[2][tag] = WP.name(public, self.names, tag)
            return found
        return f"{self.names.get(tag, tag)} ({tag})"

    def short(self, tag: str) -> str:
        """A tag for dense lists; a civil-war side says whose it is: ``D07(SOV rebels)``."""
        country = self.public.countries.get(tag) if self.public is not None else None
        origin = getattr(country, "original_tag", "") if country else ""
        if not origin and self.world is not None:
            origin = (getattr(self.world, "dynamic", None) or {}).get(tag, "")
        return f"{tag}({origin} rebels)" if origin and origin != tag else tag

    def faction_of(self, tag: str) -> str:
        factions = self.public.factions if self.public is not None else []
        return next((name for name, _, members in factions if tag in members), "")

    def plain(self, tag: str) -> str:
        """The country's name without its tag: ``Germany``, ``Russia rebels``."""
        return self.name(tag).split(" (", 1)[0]

    def state_name(self, sid) -> str:
        from . import world as W

        try:
            return W._state_name(self.index, int(sid))
        except (TypeError, ValueError):
            return str(sid)

    def blank_state(self):
        from .types import GameState

        if self.state is not None:
            return self.state
        # No log line yet: the date is not known, so the observer takes the newest save as it is
        # (with the default date it would refuse every save written after 1936-01-01).
        return GameState(country=self.me, unknown_fields=["date"])

    def view(self, view: str, ident: str | None = None, limit: int = 60) -> dict | None:
        """One of the existing views (world.query, world_full.query), or None without a save."""
        if self.observer is None or self.pic is None:
            return None
        try:
            return self.observer.query(self.blank_state(), view, ident, limit)
        except Exception as exc:  # noqa: BLE001 - one view that fails costs its section only
            return {"error": f"{type(exc).__name__}: {exc}"}

    def foreign_view(self, view: str, tag: str, limit: int = 30) -> dict | None:
        if self.pic is None:
            return None
        from . import world as W

        try:
            return W.query(self.pic, view, tag, self.index, self.layer, limit)
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"}

    def intel(self, tag: str):
        """The reader's intel on ``tag``: the save's ledger (with ``intelb`` bucket lines that
        agree folded in, fog.reconcile); None when it has no row (every number ???). The mod's
        raw ``intel`` line is never used: it logged the same numbers for every target (F1)."""
        return self.ledger.get(tag)

    def alive(self) -> list[str]:
        """Every country on the map: it has an army or owns a state."""
        held = self.__dict__.get("_alive")
        if held is not None:
            return list(held)
        found = self._alive_of()
        self.__dict__["_alive"] = found
        return list(found)

    def living(self, tag: str) -> bool:
        """``public.alive(tag)``, asked once per tag and build: each answer walks every state's
        owner, and the wars section alone asked 400 times a pass (#928)."""
        kept = self.__dict__.get("_living")
        if kept is None or kept[0] is not self.public:
            kept = self.__dict__["_living"] = (self.public, {})
        got = kept[1].get(tag)
        if got is None:
            got = kept[1][tag] = bool(self.public.alive(tag))
        return got

    def _alive_of(self) -> list[str]:
        tags = set()
        if self.public is not None:
            tags |= {t for t in self.public.countries if self.living(t)}
        if self.world is not None:
            tags |= {s.owner for s in self.world.states.values() if s.owner}
        return sorted(tags)

    def watched(self) -> list[str]:
        """The countries the index names: the person's, enemies, neighbours, faction partners,
        the majors."""
        out = [self.player]
        if self.state is not None:
            out += [w.against for w in getattr(self.state, "wars", []) if getattr(w, "against", None)]
        if self.world is not None:
            out += sorted(getattr(self.world, "enemies", ()) or ())
        if self.pic is not None:
            out += list(self.pic.foreign)
        alive = set(self.alive())
        out += [t for t in majors(MAJORS) if not alive or t in alive]
        return [t for t in dict.fromkeys(out) if t and t != self.me]


def read_ledger(path: Path, me: str, order: list[str]) -> dict[str, object]:
    """The intel ledger a player opens (``countries.<me>.intel.intel``: one entry per country in
    the save's country order, in percent), as ``world.Intel`` by tag."""
    from . import world as W
    from . import world_full as F
    from .adapters import savegame as sg

    block = sg.country_block(sg.read_text(Path(path)), me)
    items = F._items(F._dig(block, "intel", "intel")) if isinstance(block, dict) else []
    out: dict[str, object] = {}
    for number, entry in enumerate(items):
        if not isinstance(entry, dict) or not entry or not 1 <= number <= len(order):
            continue

        def share(key: str, entry=entry) -> float | None:
            # The save leaves out a level of 0 (V1-B, GER's row on USA has no airforce key while
            # the game logs air band 0): a missing key is 0, not unknown (#1209).
            try:
                return float(entry.get(key, 0)) / 100.0
            except (TypeError, ValueError):
                return None

        out[order[number - 1]] = W.Intel(civilian=share("civilian"), army=share("army"),
                                         navy=share("navy"), air=share("airforce"))
    return out


# --- the country's own screens ------------------------------------------------------------------


def _missing(path: str, title: str, what: str, source: str, why: str) -> Section:
    return Section(path, title, what, source, "", [why], ok=False)


NO_SAVE = ("No text save of this campaign has been read yet. The game autosaves on the first of "
           "each month; until then only the log sections exist.")
NO_LOG = ("No LLM Bridge line in game.log yet. The mod writes them daily or weekly once the game "
          "runs; until then only the save sections exist.")


def _no_log(c) -> str:
    """NO_LOG, or, when the log has other countries' lines, that none are from this one."""
    other = getattr(c, "log_date_any", "") or ""
    if other:
        return (f"No LLM Bridge line from your country in game.log, although the log has other "
                f"countries' lines up to {other}: the mod is not writing for you (check that its "
                "hourly/daily chain runs for this tag). Only the save sections exist.")
    return NO_LOG


def _view_section(c: Sources, path: str, title: str, what: str, views: list[tuple[str, str]],
                  cap: int = 40) -> tuple[Section, dict[str, dict]]:
    """A section that is one or more existing views, rendered; also returns the raw answers."""
    if c.pic is None:
        return _missing(path, title, what, "save", NO_SAVE), {}
    lines: list[str] = []
    got: dict[str, dict] = {}
    for view, heading in views:
        data = c.view(view) or {}
        got[view] = data
        if heading:
            lines += ["", f"## {heading}"]
        lines += render(data, cap=cap, name=c.state_name) or ["(nothing)"]
    return Section(path, title, what, "save", c.save_date, lines), got


def now_section(c: Sources) -> Section:
    what = "top bar, focus, research, resources, equipment gap, wars (the freshest numbers)"
    st = c.state
    if st is None:
        return _missing("you/now.md", f"Now: {c.name(c.me)}", what, "log", _no_log(c))
    from .observation.render import render_full

    lines, skipping = [], False
    for line in render_full(st, max_events=0).splitlines():
        if line.startswith("Since last turn"):
            skipping = True                      # the feed is events.md and changes.md
            continue
        if skipping and (line.startswith("  ") or not line.strip()):
            continue
        skipping = False
        lines.append(line)
    sec = Section("you/now.md", f"Now: {c.name(c.me)}", what, "log", c.log_date, lines)
    facts, tol = sec.facts, sec.tol
    if getattr(st, "national_focus", None):
        facts["national focus"] = st.national_focus
    for slot in getattr(st, "research", []) or []:
        if getattr(slot, "technology", None):
            facts[f"researching {slot.technology}"] = True
    for label, attr in (("civilian factories", "civilian_factories"),
                        ("military factories", "military_factories"), ("dockyards", "dockyards")):
        value = getattr(st, attr, None)
        if value is not None and st.known(attr):
            facts[label] = value
    for label, attr in (("stability %", "stability"), ("war support %", "war_support")):
        value = getattr(st, attr, None)
        if value is not None:
            facts[label], tol[label] = round(value * 100), 3
    manpower = getattr(st, "manpower", None)
    if manpower:
        # #517: named by what it is, so a switch from the pool to the free figure is not a "drop"
        label = manpower_words.label(st)
        facts[label], tol[label] = manpower, max(1000.0, manpower * 0.15)
    tension = getattr(getattr(st, "observed", None), "tension", None)
    if tension is not None:
        facts["world tension %"], tol["world tension %"] = round(tension * 100, 1), 2
    for war in getattr(st, "wars", []) or []:
        if getattr(war, "against", None):
            facts[f"at war with {c.name(war.against)}"] = True
    if getattr(st, "ideology", None):
        facts["ruling ideology"] = st.ideology
    return sec


def brief_section(c: Sources) -> Section:
    what = "the one-page summary: army, battles, supply, industry, laws, fronts, odds, pockets, AI intentions"
    if not c.brief:
        return _missing("you/brief.md", "Your country in one page", what, "save", NO_SAVE)
    return Section("you/brief.md", "Your country in one page", what, "save", c.save_date,
                   [line[2:] if line.startswith("  ") else line for line in c.brief])


def politics_section(c: Sources) -> Section:
    sec, got = _view_section(c, "you/politics.md", "Politics and government",
                             "ruling party, party support, leaders, elections, laws, advisors, spirits",
                             [("politics", "")])
    data = got.get("politics") or {}
    if data.get("ruling_party"):
        sec.facts["ruling party"] = data["ruling_party"]
    for key, word in (("laws", "law"), ("spirits", "national spirit")):
        for item in data.get(key) or []:
            sec.facts[f"{word} {item}"] = True
    for advisor in data.get("advisors") or []:
        who = advisor.get("name") or advisor.get("character") if isinstance(advisor, dict) else advisor
        if who:
            sec.facts[f"advisor {who}"] = True
    for party, share in (data.get("parties") or {}).items():
        if isinstance(share, (int, float)):
            label = f"support for {party} %"
            sec.facts[label], sec.tol[label] = share, 5
    return sec


def research_section(c: Sources) -> Section:
    sec, got = _view_section(c, "you/research.md", "Focus, research, doctrines, decisions",
                             "focus and progress, completed focuses, research slots, doctrines, timed "
                             "and targeted decisions", [("research", "")])
    data = got.get("research") or {}
    if data.get("focus_current"):
        sec.facts["focus in the save"] = data["focus_current"]
    if isinstance(data.get("focuses_completed"), int):
        sec.facts["focuses completed"] = data["focuses_completed"]
    if isinstance(data.get("idle_slots"), int):
        sec.facts["idle research slots"] = data["idle_slots"]
    for doctrine in data.get("doctrines") or []:
        if isinstance(doctrine, dict) and doctrine.get("doctrine"):
            sec.facts[f"{doctrine.get('folder', '')} doctrine"] = doctrine["doctrine"]
    for decision in data.get("timed_active") or []:
        if isinstance(decision, dict) and decision.get("decision"):
            sec.facts[f"timed decision {decision['decision']} ({decision.get('state', 'active')})"] = True
    return sec


def economy_section(c: Sources) -> Section:
    what = ("factories, production lines, stockpile, equipment in service and need, resources, "
            "fuel, convoys, trade, design companies, your designs")
    if c.pic is None:
        return _missing("you/economy.md", "Economy and production", what, "save+log", NO_SAVE)
    data = dict(c.view("economy") or {})
    routes = data.pop("trade_routes", None) or []
    from .world import SAVE_FACTORIES, _gap_text

    gap = _gap_text(c.pic)
    lines = [f"factories ({getattr(c.pic, 'industry_source', '') or SAVE_FACTORIES}): "
             f"{_inline(c.pic.industry)}", "production lines (save, factories each):"]
    lines += [f"- {line.equipment} x{line.factories if line.factories is not None else '?'}"
              + ("" if line.kind == "military" else f" ({line.kind})")
              for line in sorted(c.pic.production, key=lambda x: -(x.factories or 0))] or ["- none"]
    if gap:
        lines.append(f"factories against the lines (save): {gap}")
    lines += render(data)
    if routes:
        count: dict[tuple[str, str, str], int] = {}
        for route in routes:
            key = (route.get("direction", "?"), route.get("partner", "?"),
                   "sea" if route.get("sea") else "land")
            count[key] = count.get(key, 0) + 1
        lines.append("trade routes (direction partner by land or sea: routes): " + ", ".join(
            f"{d} {p} {how}: {n}" for (d, p, how), n in sorted(count.items(), key=lambda kv: -kv[1])[:30]))
    designs = [v for v in getattr(c.world, "variants", None) or [] if not v.obsolete and v.name]
    if designs:
        lines += ["", "## Your tank, ship and plane designs (not obsolete)"]
        lines += [f"- {v.name} ({v.type}): "
                  + ", ".join(f"{slot} {module}" for slot, module in v.modules.items())
                  + (f" | upgrades {_inline(v.upgrades)}" if v.upgrades else "") for v in designs[:40]]
        if len(designs) > 40:
            lines.append(f"(+{len(designs) - 40} more)")
    asof = c.save_date + (f" (resources and equipment need: log {iso(data.get('mod_read_on'))})"
                          if data.get("mod_read_on") else "")
    sec = Section("you/economy.md", "Economy and production", what, "save+log", asof, lines)
    for line in c.pic.production:
        sec.facts[f"production line {line.equipment}"] = True
    fuel = (data.get("fuel") or {}).get("stock")
    if isinstance(fuel, (int, float)):
        sec.facts["fuel stock"], sec.tol["fuel stock"] = fuel, max(1000.0, abs(fuel) * 0.2)
    if isinstance(data.get("convoys"), (int, float)):
        sec.facts["convoys"], sec.tol["convoys"] = data["convoys"], max(5.0, data["convoys"] * 0.15)
    return sec


def army_section(c: Sources) -> Section:
    what = "templates, divisions by state with what faces them, the worst-off divisions, commanders"
    if c.pic is None:
        return _missing("you/army.md", "Army", what, "save", NO_SAVE)
    from . import world as W

    pic = c.pic
    lines = [f"divisions: {len(pic.own)}", "", "## Templates"]
    lines += render(c.view("templates") or {}, cap=30)
    by_state: dict[object, list] = {}
    for division in pic.own:
        by_state.setdefault(division.state, []).append(division)
    foes: dict[object, list] = {}
    for divisions in pic.contact.values():
        for division in divisions:
            foes.setdefault(division.state, []).append(division)
    lines += ["", "## By state (own divisions | foreign divisions seen in the same state)"]
    lines += ["- " + W._group_line(c.index, state, divisions, foes.get(state))
              for state, divisions in sorted(by_state.items(), key=lambda kv: -len(kv[1]))]
    worst = c.view("divisions", limit=25) or {}
    lines += ["", "## Worst-off divisions (25 of the list; look view=divisions for all)"]
    for row in worst.get("divisions") or []:
        keep = {k: row.get(k) for k in ("template", "state", "org", "manpower", "supply",
                                        "equipment_fill", "in_battle", "encircled") if k in row}
        problems = ", ".join(row.get("problems") or [])
        lines.append(f"- {_inline(keep)}" + (f" | {problems}" if problems else ""))
    lines += ["", "## Commanders"]
    lines += render(c.view("commanders", limit=40) or {}, cap=40, name=c.state_name)
    sec = Section("you/army.md", "Army", what, "save", c.save_date, lines)
    sec.facts["divisions"], sec.tol["divisions"] = len(pic.own), max(3.0, len(pic.own) * 0.05)
    return sec


def fronts_section(c: Sources) -> Section:
    what = "fronts and how they moved, battles, attack odds by sector, pockets, border states, supply"
    if c.pic is None:
        return _missing("you/fronts.md", "Fronts, battles and supply", what, "save", NO_SAVE)
    lines = ["## Fronts"] + render(c.view("fronts") or {}, cap=20)
    battles = dict(c.view("battles", limit=30) or {})
    slim = []
    for battle in battles.get("battles") or []:
        row = {k: v for k, v in battle.items() if k not in ("id", "province", "duration_hours")}
        for side in ("attacker", "defender"):
            if isinstance(row.get(side), dict):
                row[side] = {k: v for k, v in row[side].items() if k != "units"}
        slim.append(row)
    battles["battles"] = slim
    lines += ["", "## Battles (look view=battles lists every division in each)"] + render(battles, cap=30)
    odds = c.view("odds", limit=40) or {}
    lines += ["", "## Attack odds (best approach per enemy-held state; look view=odds for every approach)"]
    if odds.get("note"):
        lines.append(f"note: {odds['note']}")
    for sector in odds.get("sectors") or []:
        approaches = sector.get("approaches") or []
        best = approaches[0] if approaches else {}
        ratio = best.get("effective_ratio") or best.get("effective_ratio_range")
        lines.append(f"- {sector.get('name')} ({sector.get('held_by')}): "
                     f"{best.get('own_divisions', 0)} own vs {best.get('enemy_divisions_seen', 0)} seen, "
                     f"{best.get('terrain', '?')}" + (f", ratio {_inline(ratio)}" if ratio else "")
                     + f" -> {best.get('verdict', '?')}"
                     + ("; every approach crosses a river" if sector.get("every_approach_crosses_a_river")
                        else ""))
    lines += ["", "## Pockets"] + (render(c.view("pockets") or {}, cap=20) or ["(none)"])
    by_holder: dict[str, list[str]] = {}
    for sid, (holder, terrain) in sorted(c.pic.borders.items()):
        by_holder.setdefault(holder, []).append(f"{c.state_name(sid)} [{terrain}]" if terrain
                                                else c.state_name(sid))
    lines += ["", "## Border states on the other side (holder: state [terrain])"]
    lines += [f"- {c.short(holder)}: " + ", ".join(states) for holder, states in sorted(by_holder.items())]
    supply = dict(c.view("supply", limit=15) or {})
    lines += ["", "## Supply"] + render(supply, cap=15, name=c.state_name)
    sec = Section("you/fronts.md", "Fronts, battles and supply", what, "save", c.save_date, lines)
    for holder in by_holder:
        sec.facts[f"land border with {c.name(holder)}"] = True
    seen = len(c.pic.battles or [])
    sec.facts["battles seen"], sec.tol["battles seen"] = seen, max(3.0, seen * 0.5)
    return sec


def navy_air_section(c: Sources) -> Section:
    sec, got = _view_section(c, "you/navy-air.md", "Navy and air force",
                             "fleets and task forces with missions, air wings with bases and missions",
                             [("navy", "Navy"), ("air", "Air force")], cap=30)
    for view, label in (("navy", "ships"), ("air", "planes")):
        value = (got.get(view) or {}).get(label)
        if isinstance(value, (int, float)):
            sec.facts[label], sec.tol[label] = value, max(3.0, value * 0.1)
    return sec


def intel_section(c: Sources) -> Section:
    what = "your agency, operatives, networks, and the intel ledger for every country"
    if c.pic is None:
        return _missing("you/intel.md", "Intelligence", what, "save+log", NO_SAVE)
    data = dict(c.view("intel") or {})
    data.pop("intel_levels_percent", None)
    lines = render(data, cap=30)
    lines += ["", "## Intel ledger (percent: civilian army navy air). What each level shows is the "
              "game's own table (00_defines.lua NIntel): divisions a range from 5 army, exact from "
              "70; factories from 10 / 50 civilian; ships from 10 / 80 navy; focus taken from 50, "
              "current from 70 civilian; tech count from 50, researched 70, researching 80."]
    live: set[str] = set(getattr(c, "intelb", ()) or ())
    for tag in c.alive():
        got = c.intel(tag)
        if tag == c.me or got is None:
            continue
        cells = " ".join(f"{round(v * 100):d}" if v is not None else "-"
                         for v in (got.civilian, got.army, got.navy, got.air))
        lines.append(f"- {c.short(tag)}: {cells}" + (" (log)" if tag in live else ""))
    asof = c.save_date + (f"; ledger lines marked (log): {c.log_date}" if live else "")
    return Section("you/intel.md", "Intelligence", what, "save+log", asof, lines)


def projects_section(c: Sources) -> Section:
    return _view_section(c, "you/projects.md", "Special projects and scientists",
                         "active and finished projects, facilities, scientists, breakthrough points",
                         [("projects", "")])[0]


def occupation_section(c: Sources) -> Section:
    what = "occupied states with resistance and compliance, your land held by others, victory points"
    if c.pic is None:
        return _missing("you/occupation.md", "Occupation", what, "save+log", NO_SAVE)
    data = dict(c.view("occupation", limit=200) or {})
    lines: list[str] = []
    for key in ("occupied_by_you_resisting", "foreign_states_you_hold", "your_states_held_by_others"):
        rows = data.pop(key, None) or []
        lines.append(f"{key}: {len(rows)}")
        calm: list[str] = []
        groups: dict[str, list[str]] = {}
        for row in rows:
            if not isinstance(row, dict):
                calm.append(str(row))
                continue
            label = c.state_name(row.get("state"))
            if (row.get("resistance") or 0) or (row.get("compliance") or 0) or row.get("active"):
                # One short entry per state, grouped by who holds it (the long form was 20k
                # characters for SOV in 1941): resistance now/target, its speed, compliance.
                cell = (f"{label} r{_s(row.get('resistance'))}/{_s(row.get('target'))}"
                        + (f" ({_s(row.get('speed'))}/day)" if row.get("speed") else "")
                        + f" c{_s(row.get('compliance'))}")
                holder = row.get("held_by") or row.get("owner") or "?"
                groups.setdefault(str(holder), []).append(cell)
            else:
                calm.append(label + (f" ({row['owner']})" if row.get("owner") else ""))
        for holder, cells in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            lines.append(f"- held by {holder} ({len(cells)}): " + ", ".join(cells))
        if groups:
            lines.insert(len(lines) - len(groups), "  (state r<resistance>/<target> (<change a day>) "
                         "c<compliance>)")
        if calm:
            lines.append("- no resistance or compliance yet: " + ", ".join(calm[:80])
                         + (f" (+{len(calm) - 80} more)" if len(calm) > 80 else ""))
    lines += render(data, cap=30)
    return Section("you/occupation.md", "Occupation", what, "save+log", c.save_date, lines)


def diplomacy_section(c: Sources) -> Section:
    sec, got = _view_section(c, "you/diplomacy.md", "Your diplomacy and faction",
                             "your wars, treaties, opinions of you, war goals, your faction's goals "
                             "and rules",
                             [("diplomacy", "Diplomacy"), ("faction", "Faction")])
    data = got.get("diplomacy") or {}
    for other, kinds in (data.get("treaties") or {}).items():
        for kind in (kinds if isinstance(kinds, dict) else {}):
            sec.facts[f"{kind} with {c.name(other)}"] = True
    for goal in data.get("war_goals") or []:
        sec.facts[f"war goal {_inline(goal)}"] = True
    for member in (got.get("faction") or {}).get("members") or []:
        if member != c.me:
            sec.facts[f"faction partner {c.name(member)}"] = True
    return sec


# --- the world every player sees ----------------------------------------------------------------


def _war_pairs(c: Sources) -> dict[tuple[str, str], str]:
    pairs: dict[tuple[str, str], str] = {}
    if c.public is None:
        return pairs
    living = getattr(c, "living", None) or c.public.alive
    for (kind, first, second), start in c.public.relations.items():
        if kind == "war_relation" and living(first) and living(second):
            pairs[tuple(sorted((first, second)))] = iso(start)
    return pairs


def war_groups(pairs: dict[tuple[str, str], str]) -> list[tuple[str, list[str], list[str]]]:
    """Wars as two sides: each connected group of war relations, split into the two camps when
    it splits cleanly (``(since, side, other side)``); a three-way war comes back pair by pair."""
    graph: dict[str, set[str]] = {}
    for a, b in pairs:
        graph.setdefault(a, set()).add(b)
        graph.setdefault(b, set()).add(a)
    seen: set[str] = set()
    out = []
    for start in sorted(graph):
        if start in seen:
            continue
        side = {start: 0}
        queue, clean = [start], True
        while queue:
            node = queue.pop()
            for other in graph[node]:
                if other not in side:
                    side[other] = 1 - side[node]
                    queue.append(other)
                elif side[other] == side[node]:
                    clean = False
        seen |= set(side)
        members = [p for p in pairs if p[0] in side]
        since = min((pairs[p] for p in members if pairs[p]), default="")
        if clean:
            out.append((since, sorted(t for t, s in side.items() if s == 0),
                        sorted(t for t, s in side.items() if s == 1)))
        else:
            out += [(pairs[p], [p[0]], [p[1]]) for p in sorted(members)]
    return sorted(out, key=lambda war: (war[0], war[1]))


#: Log events that are news of the world, for the wars file.
_WORLD_EVENTS = ("war_declared", "war_joined", "war_ended", "capitulation", "annexed", "puppeted",
                 "joined_faction", "peace_conference_started", "peace_conference_ended",
                 "ruling_party_changed", "nuke_dropped", "justifying")


def wars_section(c: Sources) -> Section:
    what = "every war as two sides with its start date, every civil war, and war news newer than the save"
    if c.public is None:
        return _missing("world/wars.md", "Wars and civil wars", what, "save+log", NO_SAVE)
    pairs = _war_pairs(c)
    lines = ["## Wars (side vs side, since)"]
    for since, left, right in war_groups(pairs):
        lines.append(f"- {', '.join(c.short(t) for t in left)} vs {', '.join(c.short(t) for t in right)}"
                     + (f" (since {since})" if since else ""))
    if not pairs:
        lines.append("- none")
    lines += ["", "## Civil wars"]
    civil = []
    for tag, country in sorted(c.public.countries.items()):
        if (c.public.alive(tag) and country.original_tag and country.original_tag != tag
                and country.civil_war_target and c.public.at_war(tag, country.original_tag)):
            civil.append(f"- in {c.names.get(country.original_tag, country.original_tag)}: "
                         f"{c.name(country.civil_war_target)} against {c.name(tag)}")
    lines += civil or ["- none"]
    news = [e for e in _events(c) if e[0] > c.save_date and e[1] in _WORLD_EVENTS]
    if news:
        lines += ["", f"## Since the save (log, {c.save_date} to {c.log_date}): the lists above do "
                  "not have these yet"]
        lines += [f"- {day}: {_event_line(kind, text)}" for day, kind, _, text in news[-40:]]
    sec = Section("world/wars.md", "Wars and civil wars", what, "save+log",
                  c.save_date + (f" (news to {c.log_date})" if news else ""), lines)
    for a, b in pairs:
        sec.facts[f"war between {c.name(a)} and {c.name(b)}"] = True
    for line in civil:
        sec.facts["civil war " + line[2:]] = True
    return sec


def treaties_section(c: Sources) -> Section:
    what = "guarantees, non-aggression pacts, subjects, military access, docking, embargoes, volunteers"
    if c.public is None:
        return _missing("world/treaties.md", "Treaties and volunteers", what, "save", NO_SAVE)
    from . import world_public as WP

    world = c.public
    lines = ["Tags are named in world/countries.md. Read each line as: <country> <relation> <list>."]
    sec = Section("world/treaties.md", "Treaties and volunteers", what, "save", c.save_date, lines)
    for kind, words in WP.RELATIONS.items():
        if kind == "war_relation":
            continue
        by_first: dict[str, list[str]] = {}
        for (k, first, second), _ in sorted(world.relations.items()):
            if k == kind and world.alive(first) and world.alive(second):
                by_first.setdefault(first, []).append(second)
                sec.facts[f"{c.name(first)} {words} {c.name(second)}"] = True
        if by_first:
            lines += ["", f"## {words}"]
            lines += [f"- {c.short(first)}: " + ", ".join(c.short(t) for t in seconds)
                      for first, seconds in sorted(by_first.items())]
    lines += ["", "## Volunteers"]
    any_volunteers = False
    for tag, country in sorted(world.countries.items()):
        if world.alive(tag) and country.volunteers_sent:
            where = ", ".join(c.short(t) for t in sorted(country.volunteer_theatres)) or "abroad"
            lines.append(f"- {c.short(tag)}: {country.volunteers_sent} division(s) fighting for {where}")
            sec.facts[f"{c.name(tag)} has volunteers with {where}"] = True
            any_volunteers = True
    for sender, receiver in sorted(world.transfers):
        lines.append(f"- on the move: {c.short(sender)} -> {c.short(receiver)}")
        any_volunteers = True
    if not any_volunteers:
        lines.append("- none")
    return sec


def factions_section(c: Sources) -> Section:
    what = "every faction and its members; goals and rules of yours and the other player's"
    if c.public is None:
        return _missing("world/factions.md", "Factions", what, "save", NO_SAVE)
    lines = []
    sec = Section("world/factions.md", "Factions", what, "save", c.save_date, lines)
    for name, ideology, members in c.public.factions:
        lines.append(f"- {name} ({ideology}): " + ", ".join(c.name(m) for m in members))
        for member in members:
            sec.facts[f"{c.name(member)} in faction {name}"] = True
    if not c.public.factions:
        lines.append("- no faction exists")
    for tag in dict.fromkeys((c.me, c.player)):
        data = c.view("faction", tag) if tag == c.me else c.foreign_view("faction", tag)
        if data and data.get("faction", True) is not None and "error" not in data:
            lines += ["", f"## The faction of {c.name(tag)} in detail"] + render(data, cap=30)
    return sec


def tension_section(c: Sources) -> Section:
    what = "world tension percent and who raised it, newest last"
    if c.public is None and c.state is None:
        return _missing("world/tension.md", "World tension", what, "save+log", NO_SAVE)
    lines = []
    live = getattr(getattr(c.state, "observed", None), "tension", None) if c.state is not None else None
    if live is not None:
        lines.append(f"world tension now: {live * 100:.1f}% (log {c.log_date})")
    tension = list(c.public.tension) if c.public is not None else []
    if tension:
        lines.append(f"sum of the save's log: {sum(v for _, _, v in tension):.1f} (save {c.save_date})")
        lines += ["", "## Who raised it (save, newest last)"]
        lines += [f"- {c.short(tag)}: {label} (+{value:.1f})" for tag, label, value in tension[-40:]]
    return Section("world/tension.md", "World tension", what, "save+log",
                   " / ".join(d for d in (c.log_date and f"log {c.log_date}",
                                          c.save_date and f"save {c.save_date}") if d), lines)


def _seed(c: Sources) -> str:
    """The date every range on every page is seeded with: the save's (fog.show, F4)."""
    return getattr(c.world, "date", None) or c.save_date


def _shown_army(c: Sources, tag: str, true: int) -> str:
    """A foreign division count as the game shows it at the reader's army intel."""
    from . import fog

    foreign = (c.pic.foreign.get(tag) if c.pic is not None else None) or {}
    if foreign.get("divisions"):
        return str(foreign["divisions"])
    return fog.show("divisions", true, tag, c.intel(tag), _seed(c))


def _shown_factories(c: Sources, tag: str) -> str:
    from . import fog

    foreign = (c.pic.foreign.get(tag) if c.pic is not None else None) or {}
    factories = foreign.get("factories")
    if isinstance(factories, dict):
        return "/".join(str(factories.get(k, "?")) for k in ("civ", "mil", "dock"))
    if factories:
        return str(factories)
    if c.world is None:
        return fog.HIDDEN
    true = c.world.factories(tag)
    return "/".join(fog.show(f"factories.{k}", true[k], tag, c.intel(tag), _seed(c))
                    for k in ("civ", "mil", "dock"))


def _focus_shown(c: Sources, tag: str, country) -> tuple[str, list[str]]:
    """The current focus and the completed ones as the game shows them to the reader: the
    current from 70% civilian intel, the taken ones from 50% (CIVILIAN_INTEL_NEEDED_TO_SHOW_
    CURRENT_FOCUS / _FOCUS_TREE, 00_defines.lua:4048-4049; fog audit F3). Own: everything."""
    from . import fog

    current = getattr(country, "focus", "") or ""
    done = list(getattr(country, "completed", []) or [])
    if tag == c.me:
        return current, done
    got = c.intel(tag)
    return (current if fog.allowed("current_focus", got) else "",
            done if fog.allowed("focus_tree", got) else [])


def _facts_about(c: Sources) -> dict[str, dict]:
    """Per country, the public things the table and the pages share."""
    world = c.public
    out: dict[str, dict] = {}
    pairs = _war_pairs(c)
    # One pass over the states and the pairs (it was one pass per country: 0.13 s a log pass).
    owned_by: dict[str, int] = {}
    held_by: dict[str, int] = {}
    for state in (c.world.states.values() if c.world is not None else ()):
        owned_by[state.owner] = owned_by.get(state.owner, 0) + 1
        holder = state.controller or state.owner
        held_by[holder] = held_by.get(holder, 0) + 1
    enemies: dict[str, set[str]] = {}
    for a, b in pairs:
        enemies.setdefault(a, set()).add(b)
        enemies.setdefault(b, set()).add(a)
    overlords = {second: first for (kind, first, second) in (world.relations if world else {})
                 if kind == "puppet"}
    for tag in c.alive():
        country = world.countries.get(tag) if world is not None else None
        faction = next((name for name, _, members in (world.factions if world else []) if tag in members), "")
        overlord = overlords.get(tag, "")
        wars = sorted(enemies.get(tag, ()))
        owned, controlled = owned_by.get(tag, 0), held_by.get(tag, 0)
        out[tag] = {"country": country, "faction": faction, "overlord": overlord, "wars": wars,
                    "owned": owned, "controlled": controlled,
                    "divisions": getattr(country, "divisions", 0) if country else 0}
    return out


def _few(tags: list[str], most: int = 5) -> str:
    """A tag list for one table cell: the first ``most`` and how many more (world/wars.md has
    every war in full)."""
    if not tags:
        return "-"
    return ", ".join(tags[:most]) + (f" +{len(tags) - most} more" if len(tags) > most else "")


def _own_factories_note(c: Sources) -> str:
    """Where the country's own factory counts in a table come from (#489)."""
    from .world import SAVE_FACTORIES

    source = getattr(c.pic, "industry_source", "") if c.pic is not None else ""
    return f"Your own factories: {source or SAVE_FACTORIES}."


def countries_section(c: Sources, about: dict[str, dict]) -> Section:
    what = "every country in one table: ideology, faction, wars, army and factories as your intel shows them"
    if c.public is None:
        return _missing("world/countries.md", "Every country", what, "save", NO_SAVE)
    lines = ["One line per country on the map. Columns: tag name | ruling ideology | faction | "
             "subject of | at war with | divisions | factories civ/mil/dock | states owned "
             "(controlled, when different) | current focus.",
             "Divisions, factories and focus of others are what your intel ledger shows: a "
             "range, or ??? (you/intel.md has the ledger). Yours are exact. Page: countries/<TAG>.md.",
             _own_factories_note(c), ""]
    sec = Section("world/countries.md", "Every country", what, "save", c.save_date, lines)
    watched = set(c.watched())
    for tag, info in about.items():
        country = info["country"]
        ideology = getattr(country, "ruling_party", "") or "?"
        if tag == c.me and c.pic is not None:
            divisions = str(len(c.pic.own))
            factories = "/".join(str(c.pic.industry.get(k, "?")) for k in ("civ", "mil", "dock"))
        else:
            divisions, factories = _shown_army(c, tag, info["divisions"]), _shown_factories(c, tag)
        states = str(info["owned"]) + (f" ({info['controlled']})"
                                       if info["controlled"] != info["owned"] else "")
        lines.append(" | ".join([
            f"{tag} {c.plain(tag)}"
            + (" (YOU)" if tag == c.me else c.other_label() if tag == c.player else ""),
            ideology, info["faction"] or "-", info["overlord"] or "-",
            _few(info["wars"]), divisions, factories, states,
            (_focus_shown(c, tag, country)[0] or ("-" if tag == c.me else "???"))]))
        sec.facts[f"{c.name(tag)} exists"] = True
        if ideology != "?":
            sec.facts[f"ruling ideology of {c.name(tag)}"] = ideology
        if c.world is not None:
            sec.facts[f"states owned by {c.name(tag)}"] = info["owned"]
        if info["overlord"]:
            sec.facts[f"{c.name(tag)} is a subject of {c.name(info['overlord'])}"] = True
        if tag in watched and _focus_shown(c, tag, country)[0]:
            sec.facts[f"focus of {c.name(tag)}"] = _focus_shown(c, tag, country)[0]
    return sec


def strength_section(c: Sources, about: dict[str, dict]) -> Section:
    """world/strength.md: the military balance the ledger screen gives, one row per country that
    matters, every foreign number through fog.show (the same seeds as the country pages)."""
    what = ("army, industry, navy, air, manpower and fuel of the countries that matter, as your "
            "intel shows them")
    if c.pic is None:
        return _missing("world/strength.md", "Strength", what, "save", NO_SAVE)
    lines = ["Columns: country | divisions | factories civ/mil/dock | ships | air wings | manpower | "
             "fuel. Others are what your intel ledger shows (a range or ???); yours are exact.",
             _own_factories_note(c), ""]
    sec = Section("world/strength.md", "Strength", what, "save", c.save_date, lines)
    for tag in [c.me] + [t for t in c.watched() if t in about][:24]:
        if tag == c.me:
            navy = c.view("navy") or {}
            air = c.view("air") or {}
            econ = c.view("economy") or {}
            row = [str(len(c.pic.own)),
                   "/".join(str(c.pic.industry.get(k, "?")) for k in ("civ", "mil", "dock")),
                   str(navy.get("ships", "?")), str(len(air.get("wings") or [])),
                   # #517: the save's own figure is the pool, not the top bar's free manpower
                   f"pool {(econ.get('manpower') or {}).get('available', '?')}",
                   str((econ.get("fuel") or {}).get("stock", "?"))]
        else:
            navy = c.foreign_view("navy", tag) or {}
            air = c.foreign_view("air", tag) or {}
            econ = c.foreign_view("economy", tag) or {}
            row = [_shown_army(c, tag, about[tag]["divisions"]), _shown_factories(c, tag),
                   str(navy.get("ships", "???")), str(air.get("air_wings", "???")),
                   str(econ.get("manpower", "???")), str(econ.get("fuel", "???"))]
        lines.append(" | ".join([f"{tag} {c.plain(tag)}" + (" (YOU)" if tag == c.me else "")] + row))
    return sec


def map_section(c: Sources, about: dict[str, dict]) -> Section:
    what = "states held by someone other than their owner (occupation, fronts), by owner and holder"
    if c.world is None:
        return _missing("world/map.md", "Who holds whose land", what, "save", NO_SAVE)
    held: dict[tuple[str, str], list[str]] = {}
    for sid, state in sorted(c.world.states.items()):
        if state.owner and state.controller and state.controller != state.owner:
            held.setdefault((state.owner, state.controller), []).append(c.state_name(sid))
    lines = ["Each country's page lists the states it owns. A state changes owner in a peace; "
             "until then the map shows who controls it.", "",
             "## States controlled by another country (owner <- holder: states)"]
    sec = Section("world/map.md", "Who holds whose land", what, "save", c.save_date, lines)
    for (owner, holder), states in sorted(held.items()):
        lines.append(f"- {c.short(owner)} <- {c.short(holder)} ({len(states)}): " + ", ".join(states[:40])
                     + (f" (+{len(states) - 40} more)" if len(states) > 40 else ""))
        label = f"states of {c.name(owner)} held by {c.name(holder)}"
        sec.facts[label], sec.tol[label] = len(states), 1
    if not held:
        lines.append("- none")
    fronts = len({p for p in c.world.controllers})
    lines += ["", f"provinces held by someone other than their state's owner: {fronts}"]
    return sec


#: Country page budgets (PLAN Track 1 item 6): Tier A pages (the countries that matter now) at
#: most 6,000 characters, every other page 1,500.
TIER_A_CHARS, TIER_B_CHARS = 6000, 1500
#: At most this many Tier A pages.
TIER_A_MOST = 16


def tier_a(c: Sources) -> list[str]:
    """The countries whose pages are in full: the person, the countries in contact or across a
    border, faction partners, then the majors; at most TIER_A_MOST. (tiers.py decides what goes
    in the prompt; this decides how long a page on disk is.)"""
    held = c.__dict__.get("_tier_a")
    if held is not None:
        return held
    out = [c.player]
    if c.pic is not None:
        out += sorted(c.pic.contact, key=lambda t: -len(c.pic.contact[t]))
        out += sorted({holder for holder, _ in c.pic.borders.values()})
        out += sorted(getattr(c.pic, "allies", ()) or ())
    alive = set(c.alive())
    out += [t for t in majors(MAJORS) if not alive or t in alive]
    found = [t for t in dict.fromkeys(out) if t and t != c.me][:TIER_A_MOST]
    c.__dict__["_tier_a"] = found
    return found


#: What _fit counts a number as, whatever its width (a range like ``18-25/11-16`` is one).
NUMBER_WIDTH = 8
#: A number as fog prints it (``9-35``, ``~2``, ``18-25/11-16``, ``1,253,471``, ``43%``).
_NUMBERS = re.compile(r"[0-9~?][0-9~?,./%-]*")


def _fit(lines: list[str], budget: int, tag: str) -> list[str]:
    """``lines`` cut to ``budget`` characters, saying where the rest is. A number counts as a
    fixed NUMBER_WIDTH characters: where the cut falls must not depend on how wide a fogged range
    came out, or a line's presence tells something of the true value (the leak scan caught SIK's
    last line coming and going as its ranges moved)."""
    out, used = [], 0
    for line in lines:
        size = len(_NUMBERS.sub("#" * NUMBER_WIDTH, line))
        if used + size + 1 > budget - 120:
            out.append(f"(page cut at {budget:,} characters: look view=public id={tag} for every "
                       f"public fact, look view=country id={tag} for its army)")
            break
        out.append(line)
        used += size + 1
    return out


_WAR_FACT = re.compile(r"^(?P<a>.+) at war with (?P<b>.+) \(since (?P<since>[0-9.]+)\)$")
_FACTION_FACT = re.compile(r"^(?P<head>faction .+?, led by [^:]+\)): (?P<members>.+)$")
_TAG_IN = re.compile(r"\(([A-Z][A-Z0-9]{2})[,)]")


def _war_days(tag: str, facts: list[str]) -> tuple[dict[str, str], list[str]]:
    """``tag``'s "X at war with Y (since D)" facts as ``{other: D}``, and the other facts. The
    page's header names each enemy with its day instead (MEX's 36 wars were 2,500 characters of
    sentences; the 108 country pages carried 46k of them, and named every enemy twice)."""
    days: dict[str, str] = {}
    rest: list[str] = []
    for fact in facts:
        m = _WAR_FACT.match(fact)
        sides = [_TAG_IN.search(m.group("a")), _TAG_IN.search(m.group("b"))] if m else []
        tags = [x.group(1) if x else None for x in sides]
        if m and tag in tags and None not in tags:
            days[tags[1] if tags[0] == tag else tags[0]] = m.group("since")
            continue
        f = _FACTION_FACT.match(fact)
        if f:
            # every member's page carried the whole member list (fourth international: 15 pages
            # of 600 characters); world/factions.md lists the members once
            members = f.group("members").count("(")
            fact = f"{f.group('head')}, {members} members (world/factions.md lists them)"
        rest.append(fact)
    return days, rest


def _war_list(c, wars: list[str], days: dict[str, str], named: int = 8) -> str:
    """The header's enemies: the first ``named`` by name, the rest by tag, each with the day its
    war began when the save says."""
    def since(t: str) -> str:
        return f" since {days[t]}" if t in days else ""

    out = [c.name(t) + since(t) for t in wars[:named]]
    if len(wars) > named:
        out.append(f"and {len(wars) - named} more: " + ", ".join(t + since(t) for t in wars[named:]))
    return ", ".join(out) or "nobody"


def country_page(c: Sources, tag: str, info: dict, public_facts: list[str]) -> Section:
    sec = _country_page(c, tag, info, public_facts)
    if tag != c.me:
        budget = TIER_A_CHARS if tag in tier_a(c) else TIER_B_CHARS
        sec.lines[:] = _fit(sec.lines, budget - len(sec.title) - 80, tag)
    return sec


def _country_page(c: Sources, tag: str, info: dict, public_facts: list[str]) -> Section:
    country = info["country"]
    title = c.name(tag) + (" (YOU)" if tag == c.me else " (the other player, a person)"
                           if tag == c.player and c.person else " (the other player, an LLM-run country)"
                           if tag == c.player else "")
    lines: list[str] = []
    sec = Section(f"countries/{tag}.md", title, "", "save+log" if c.state is not None else "save",
                  c.save_date, lines)
    ideology = getattr(country, "ruling_party", "") or "?"
    lines.append(f"ruling ideology: {ideology} | faction: {info['faction'] or 'none'}"
                 + (f" | subject of {c.name(info['overlord'])}" if info["overlord"] else ""))
    wars = info["wars"]
    days, public_facts = _war_days(tag, public_facts)
    lines.append("at war with: " + _war_list(c, [*wars, *sorted(t for t in days if t not in wars)],
                                             days))
    if tag == c.me:
        lines.append("This is your country: the you/ files have it in full.")
    else:
        got = c.intel(tag)
        from . import intel as I

        if got is None:
            lines.append("your intel: no reading in the save's ledger, so its army, industry and "
                         "politics read ???")
        else:
            lines.append(f"your intel (ledger of the save of {c.save_date}): " + ", ".join(
                f"{kind} {round(value * 100)}% ({I.band(value, key)})" if value is not None
                else f"{kind} ???"
                for kind, key, value in (("civilian", "civilian", got.civilian), ("army", "army", got.army),
                                         ("navy", "navy", got.navy), ("air", "air", got.air))))
        lines.append(f"divisions: {_shown_army(c, tag, info['divisions'])} | factories civ/mil/dock: "
                     f"{_shown_factories(c, tag)}")
        detailed = (c.pic is not None and tag in c.pic.foreign and tag in tier_a(c))
        if detailed:
            seen = c.foreign_view("country", tag, limit=20) or {}
            for key in ("templates", "production"):
                if seen.get(key) and seen[key] != "unknown":
                    lines.append(f"{key}: {_inline(seen[key])}")
            contact = seen.get("in_contact") or []
            if contact:
                # Aggregated by template and state (PLAN Track 1 item 6): 26 lines of the same
                # "Paratroopers; Chelyabinsk" became one.
                lines += [f"divisions in contact with you ({len(c.pic.contact.get(tag, []))}), "
                          "by template and state:"]
                counted: dict[tuple, int] = {}
                for d in contact:
                    key = (d.get("template"), d.get("state"))
                    counted[key] = counted.get(key, 0) + 1
                lines += [f"- {n} x {tpl} in {state}" for (tpl, state), n in
                          sorted(counted.items(), key=lambda kv: -kv[1])]
                fighting = [d for d in contact if d.get("in_battle_with_yours")]
                keys = ("template", "state", "org_pct", "strength_pct")
                lines += ["- in battle with yours: " + _inline({k: d.get(k) for k in keys if k in d})
                          for d in fighting[:8]]
            for view, heading in (("politics", "Politics"),
                                  ("economy", "Stockpile, manpower, fuel, convoys"),
                                  ("research", "Research and doctrines"), ("navy", "Navy"),
                                  ("air", "Air force"), ("diplomacy", "Diplomacy")):
                data = dict(c.foreign_view(view, tag, limit=25) or {})
                for drop in ("tag", "known", "ruling_party"):
                    data.pop(drop, None)
                if isinstance(data.get("treaties"), dict):
                    data["treaties"] = {
                        other: kinds for other, kinds in data["treaties"].items()
                        if not isinstance(kinds, dict) or set(kinds) - _TRADE}
                body = render(data, cap=25, name=c.state_name)
                if body:
                    lines += ["", f"## {heading} (as your intel shows it)"] + body
        else:
            lines.append(f"short page: view=navy|air|economy|politics|research id={tag} shows more.")
    current, completed = _focus_shown(c, tag, country) if country is not None else ("", [])
    hidden = (country is not None and tag != c.me and not current and not completed)
    if hidden and (country.focus or country.completed):
        # one line, not three: ~95 of the 108 country pages say only this (the tree size budget)
        lines += ["", "## National focus: ??? (what is taken shows from 50% civilian intel, the "
                  "current focus from 70%)"]
    elif country is not None and (country.focus or country.completed):
        lines += ["", "## National focus (the tree is the game's; what is taken shows from 50% "
                  "civilian intel, the current focus from 70%)"]
        if current:
            lines.append(f"working on: {current}")
        elif country.focus and tag != c.me:
            lines.append("working on: ??? (your civilian intel is under 70%)")
        if completed:
            lines.append(f"completed {len(completed)}; the latest, oldest first: "
                         + ", ".join(completed[-12:]))
        elif country.completed and tag != c.me:
            lines.append("completed: ??? (your civilian intel is under 50%)")
    if public_facts:
        lines += ["", "## Public facts"] + [f"- {fact}" for fact in public_facts[:60]]
    if c.world is not None:
        owned = [(sid, s) for sid, s in sorted(c.world.states.items()) if s.owner == tag]
        lost = [c.state_name(sid) + f" (held by {s.controller})" for sid, s in owned
                if s.controller and s.controller != tag]
        taken = [c.state_name(sid) + f" (owner {s.owner})" for sid, s in sorted(c.world.states.items())
                 if s.controller == tag and s.owner != tag]
        lines += ["", f"## Map: owns {len(owned)} states"]
        counts: dict[str, int] = {}
        for sid, _ in owned:
            counts[c.state_name(sid)] = counts.get(c.state_name(sid), 0) + 1
        shown = [name if n == 1 else f"{name} x{n}" for name, n in counts.items()]
        lines.append(", ".join(shown[:150]) + (f" (+{len(shown) - 150} more)" if len(shown) > 150 else ""))
        if lost:
            lines.append(f"of these, held by others ({len(lost)}): " + ", ".join(lost[:60]))
        if taken:
            lines.append(f"holds of others' land ({len(taken)}): " + ", ".join(taken[:60]))
    stance = ("AT WAR WITH YOU" if c.me in info["wars"] else
              "in your faction" if info["faction"] and info["faction"] == c.faction_of(c.me) else "")
    army = "" if tag == c.me else f"divisions {_shown_army(c, tag, info['divisions'])}"
    sec.what = "; ".join(x for x in (ideology, info["faction"] or "no faction", stance, army) if x)
    return sec


#: Relations every pair of trading countries has: not news on a country's page.
_TRADE = {"market_access", "trade", "trade_equipment"}


# --- the feed -----------------------------------------------------------------------------------

_LISTED = ("state_control", "core_state_lost")


def _events(c: Sources) -> list[tuple[str, str, str, str]]:
    """The log's events as ``(date, kind, severity, text)``, oldest first, with a run of the same
    thing on one day (146 states changing hands in a peace) folded into one entry."""
    if c.state is None:
        return []
    held = c.__dict__.get("_events_memo")
    if held is not None:
        return held
    out = _events_of(c)
    c.__dict__["_events_memo"] = out
    return out


def _events_of(c: Sources) -> list[tuple[str, str, str, str]]:
    groups: dict[tuple[str, str, str], list[str]] = {}
    severity: dict[tuple[str, str, str], str] = {}
    for event in getattr(c.state, "events", []) or []:
        if getattr(event, "severity", "info") in _QUIET:
            continue
        day, kind, text = iso(event.date), event.kind, " ".join(str(event.text).split())
        label = kind.replace("_", " ")
        if text.lower().startswith(label + ": "):
            text = text[len(label) + 2:]
        head = ""
        if kind in _LISTED and ": " in text:
            head, text = text.split(": ", 1)
        key = (day, kind, text)
        groups.setdefault(key, []).append(head)
        severity[key] = event.severity
    out = []
    for key, heads in groups.items():
        day, kind, text = key
        named = [h for h in heads if h]
        if named:
            text = (f"{text} ({len(named)} state{'s' if len(named) != 1 else ''}: "
                    + ", ".join(named[:4]) + (f", +{len(named) - 4} more" if len(named) > 4 else "") + ")")
        elif len(heads) > 1:
            text += f" (x{len(heads)})"
        out.append((day, kind, severity[key], text))
    return sorted(out, key=lambda e: e[0])


def events_section(c: Sources) -> Section:
    what = "the message feed: states changing hands, wars, annexations, focuses, research, construction"
    if c.state is None and not c.save_events:
        return _missing(EVENTS, "Events", what, "log+save", _no_log(c))
    lines: list[str] = []
    if c.save_events:
        lines += [f"## Event windows, from the save of {c.save_date} (the game's AI answered them)"]
        lines += [line.strip() for line in c.save_events] + [""]
    events = _events(c)
    lines.append(f"## Message feed from the log, newest first (to {c.log_date})")
    last = None
    for day, kind, sev, text in reversed(events[-150:]):
        if day != last:
            lines.append(f"{day}:")
            last = day
        lines.append(f"- {'! ' if sev == 'critical' else ''}{_event_line(kind, text)}")
    if len(events) > 150:
        lines.append(f"({len(events) - 150} older entries are not shown)")
    if not events:
        lines.append("(nothing yet)")
    return Section(EVENTS, "Events", what, "log+save", c.log_date or c.save_date, lines)


# --- alerts -------------------------------------------------------------------------------------

_BRIEF_ALERTS = ("Army condition:", "YOUR divisions cut off", "Economy check", "Supply:")


def alerts(c: Sources) -> list[str]:
    """What the game's alert strip would show, from what the readers already know."""
    held = c.__dict__.get("_alerts_memo")
    if held is not None:
        return list(held)
    out = _alerts_of(c)
    c.__dict__["_alerts_memo"] = list(out)
    return out


def _alerts_of(c: Sources) -> list[str]:
    out: list[str] = []
    st = c.state
    age = days_between(c.save_date, c.log_date) if c.save_date and c.log_date else None
    live_wars = ({w.against for w in getattr(st, "wars", []) or [] if getattr(w, "against", None)}
                 if st else set())
    if st is not None and c.world is not None and age:
        for tag in sorted(set(getattr(c.world, "enemies", ()) or ()) - live_wars):
            out.append(f"the save ({c.save_date}) still shows a war with {c.name(tag)}; the log "
                       f"({c.log_date}) does not: every save section about it is out of date")
        for tag in sorted(live_wars - set(getattr(c.world, "enemies", ()) or ())):
            out.append(f"NEW WAR with {c.name(tag)} since the save: the save sections do not show "
                       "its front yet")
    if st is not None:
        gone = [e for e in getattr(st, "events", []) or []
                if e.kind in ("annexed", "capitulation") and iso(e.date) > c.save_date]
        for event in gone[-4:]:
            out.append(f"{iso(event.date)} (log): {event.text}")
        if st.known("national_focus") and not getattr(st, "national_focus", None):
            out.append("no national focus selected")
        surrender = getattr(st, "surrender_progress", None)
        if surrender and surrender > 0.05:
            out.append(f"your surrender progress is {surrender:.0%}")
        gaps = []
        for name, row in (getattr(getattr(st, "observed", None), "equipment", None) or {}).items():
            need, held = row.get("need") or 0, row.get("army") or 0
            if need > 0 and held < need * 0.9:
                gaps.append((need - held, f"{name} {held:,.0f} of {need:,.0f}"))
        if gaps:
            out.append("equipment short in the field: "
                       + ", ".join(t for _, t in sorted(gaps, reverse=True)[:4]))
    try:
        # Event windows open now and events the tooltips announced (parity 2c, event_steer).
        from . import event_steer

        out += event_steer.alert_lines(c)
    except Exception as exc:  # noqa: BLE001 - the event lines must never cost the strip
        c.notes.append(f"event alerts: {type(exc).__name__}: {exc}")
    research = c.view("research") or {}
    if research.get("idle_slots"):
        out.append(f"{research['idle_slots']} research slot(s) idle")
    for line in c.brief:
        text = line.strip()
        if text.startswith(_BRIEF_ALERTS) and text not in out:
            out.append(text if len(text) < 420 else text[:417] + "...")
    if age is not None and age > 35:
        out.append(f"the save is {age} days old: the game may be saving less often than monthly")
    return out


# --- pages other modules add (Tracks 8/9: fronts, navy, air, espionage, DLC) ---------------------

#: Modules that register pages when imported (world_file.register_page). Each is optional: a module
#: that is not there yet (ImportError) is skipped. Track 1 owns this list.
PAGE_MODULES = ("front_page", "front_alerts", "navy_page", "air_page", "spy_page", "dlc_page",
                "surface_page", "world_extras_view", "armies_view", "training_view", "officer_view",
                "tech_view", "coast_reserve", "nuclear_page")
#: LLMB lines kept for the pages' ``log_lines`` (spy_page / dlc_page "since the save").
LOG_KEPT = 2000


class PageContext:
    """What a registered page renders from. ``save_text`` is read lazily (once per save) because
    most pages never need it; ``fog`` is the fog module (``fog.show`` / ``fog.allowed``): every
    foreign number a page prints must come out of ``fog.show``."""

    def __init__(self, src: Sources, live=None, alerts_seen: list | None = None,
                 text_source=None):
        from . import fog as _fog

        self.src = src
        self.tag, self.player = src.me, src.player
        self.world = src.world                # world.World of the save (own view), or None
        self.picture = src.pic                # world.Picture filtered to what ``tag`` sees
        self.public = src.public              # world_public.PublicWorld, or None
        self.state = src.state                # types.GameState from game.log, or None
        self.live = live                      # live_front.LiveFront, or None
        self.intel = src.ledger               # tag -> world.Intel (the save ledger, reconciled)
        self.fog = _fog
        self.date, self.save_date, self.log_date = src.date, src.save_date, src.log_date
        self.own_log_date = src.log_date
        self.log_date_any = getattr(src, "log_date_any", "") or src.log_date
        self.problems = list(src.problems)
        self.contradictions: list[str] = []
        self.alerts = alerts_seen or []
        self._text: str | None = None
        self._text_key: tuple | None = None
        #: WorldFile's per-save cache (counted in save_reads); None: read once for this context.
        #: It answers with the text, or with ``(key, text)`` (WorldFile._save_text_keyed).
        self._text_source = text_source

    @property
    def save_text(self) -> str:
        if self._text is None:
            if self._text_source is not None:
                got = self._text_source(getattr(self.world, "path", None))
                if isinstance(got, tuple):
                    self._text_key, got = got
                self._text = got
            else:
                self._text = _read_save_text(getattr(self.world, "path", None))
        return self._text

    @property
    def save_key(self) -> tuple | None:
        """``(path, mtime, size)`` of the read ``save_text`` came from, when its source says
        (the world tree's: the save the picture came from). The plugin readers keep a save's
        facts under it (hooks.save_stamp, #905); None: they go by the file."""
        self.save_text      # noqa: B018 - the source gives the key with the text
        return self._text_key

    def name(self, tag: str) -> str:
        return self.src.name(tag)

    def state_name(self, sid) -> str:
        return self.src.state_name(sid)


def _read_save_text(path) -> str:
    """The save's text through savegame.read_text (UTF-8, then cp1252), '' when unreadable."""
    from .adapters import savegame as sg

    if not path:
        return ""
    try:
        return sg.read_text(Path(path))
    except OSError:
        return ""


PageRender = "Callable[[PageContext], str | dict[str, str]]"
_PAGES: dict[str, object] = {}
_PAGES_LOADED = {"done": False, "errors": {}}


def register_page(path: str, render) -> None:
    """Add a page to every tree: ``render(ctx: PageContext)`` returns the page's Markdown, or a
    dict ``{relative path: markdown}`` for a family of pages (``fronts/`` -> ``fronts/GER.md``
    ...; each path must start with ``path``'s folder). A render that raises costs its page only."""
    _PAGES[path] = render


def unregister_page(path: str) -> None:
    _PAGES.pop(path, None)


def load_pages() -> dict[str, str]:
    """Import PAGE_MODULES once (they register themselves); module -> error for the missing."""
    if not _PAGES_LOADED["done"]:
        import importlib

        for name in PAGE_MODULES:
            full = f"{__package__}.{name}"
            try:
                importlib.import_module(full)
            except ModuleNotFoundError as exc:
                # Only the page module itself missing is "not installed"; a missing import
                # inside it is a bug in that module and says so.
                _PAGES_LOADED["errors"][name] = (f"not installed ({name})" if exc.name == full
                                                 else f"ModuleNotFoundError: {exc}")
            except Exception as exc:  # noqa: BLE001 - a broken page module must not cost the tree
                _PAGES_LOADED["errors"][name] = f"{type(exc).__name__}: {exc}"
        _PAGES_LOADED["done"] = True
    return dict(_PAGES_LOADED["errors"])


def _age_by_asof(asof: str, today: str) -> int | None:
    """A page's age by its "as of" alone, its save date aside (the INDEX's cap, #1492)."""
    found = re.findall(r"\d{4}[.-]\d{1,2}[.-]\d{1,2}", asof or "")
    return days_between(max(iso(d) for d in found), today) if found and today else None


def _src_save(src) -> str:
    """The SAVE sections' save date of an index source ('' when it has none)."""
    return iso(getattr(src, "save_date", "") or "") if getattr(src, "save_date", "") else ""


def _save_of(ctx) -> str:
    """The save a page renders from when it is older than the build's date (#1492), else ''. A
    context without a save date (a test's stand-in) has none."""
    save = getattr(ctx, "save_date", "") or ""
    return save if save and save != getattr(ctx, "date", "") else ""


def page_sections(ctx: PageContext, reserved=(), between=None) -> list[Section]:
    """Every registered page's sections. A page may write only its own path, or files under its
    own folder, never a built-in section's path (``reserved``): a page registered as
    ``navy.md`` returning ``{"INDEX.md": ...}`` is dropped and named in an error file.
    ``between`` is called after each page (a build hands its heavy turn on there, #1553)."""
    load_pages()
    reserved = set(reserved) | {INDEX, EVENTS}
    out: list[Section] = []
    for path, render in list(_PAGES.items()):
        out += render_page(ctx, path, render, reserved)
        if between is not None:
            between()
    return out


def _with_late(alerts: list, late: list) -> list:
    """``alerts``, and after them those of an overtaken build's run that they do not hold (#1632)."""
    known = {a.ident for a in alerts}
    return alerts + [a for a in late if a.ident not in known]


def _handed_on(seconds: dict) -> None:
    """Between two parts of a build (#1553): the heavy turn goes to whoever waits for it. What
    that took is the build's 'heavy turn' part, not a part of the work around it."""
    from . import heavy

    waited = heavy.pause()
    if waited >= heavy.COUNTED_S:
        seconds["heavy turn"] = seconds.get("heavy turn", 0.0) + waited


def render_page(ctx: PageContext, path: str, render, reserved) -> list[Section]:
    """One registered page's sections, as page_sections builds them (and the page worker, #1492)."""
    out: list[Section] = []
    try:
        got = render(ctx)
    except Exception as exc:  # noqa: BLE001
        out.append(Section(f"errors/page-{path.replace('/', '_')}", f"page {path} failed",
                           "could not be built", "page", ctx.date, [f"{type(exc).__name__}: {exc}"],
                           ok=False))
        return out
    pages = got if isinstance(got, dict) else {path: got} if got else {}
    if pages:
        from . import live_routes

        # #349: a page's "Levers:" never offers a kind the live channel refuses; #403: nor,
        # channel on or off, a call-shaped name that is no order kind
        live = live_routes.channel_on()
        try:
            pages = {rel: live_routes.filter_levers(text, live=live) if isinstance(text, str)
                     else text for rel, text in pages.items()}
        except Exception as exc:  # noqa: BLE001 - a broken kinds list must not cost the tree
            if live:
                raise
            import logging

            logging.getLogger(__name__).warning("world_file: levers of %s not checked (%s)",
                                                path, exc)
    folder = path.rsplit("/", 1)[0] + "/" if "/" in path else ""
    refused = []
    for rel, text in pages.items():
        if not isinstance(text, str):
            continue
        inside = rel.startswith(folder) if folder else rel == path
        if not inside or rel in reserved or ".." in rel.split("/"):
            refused.append(rel)
            continue
        body = text.splitlines()
        title = body[0][2:].strip() if body and body[0].startswith("# ") else rel
        what = next((ln for ln in body[1:6] if ln.strip() and not ln.startswith("#")), "")[:120]
        # a registered page obeys the same page size as the built-in ones (dlc/peace.md
        # ran to 15,500 characters on the 1941 save): one Read is still one look
        # #1492: a page renders from the save of ctx.save_date, whatever the log's date
        out += split_long(Section(rel, title, what or title, "page", ctx.date,
                                  body[1:] if body and body[0].startswith("# ") else body,
                                  save_of=_save_of(ctx)))
    if refused:
        out.append(Section(f"errors/page-{path.replace('/', '_')}", f"page {path} refused files",
                           "wrote outside its own path", "page", ctx.date,
                           [f"refused: {', '.join(sorted(refused))} (a page writes only "
                            f"{folder + '*' if folder else path})"], ok=False))
    return out


def TREE_ROOT(tag: str, player: str) -> Path:  # noqa: N802 - the name the program uses
    """Where the tree of ``tag`` playing beside ``player`` lives: ``HOI4_TREE_ROOT`` (default
    ``runs/world`` under the working folder) / ``<TAG>_vs_<PLAYER>``."""
    base = Path(os.environ.get("HOI4_TREE_ROOT") or Path.cwd() / "runs" / "world")
    return base / f"{tag.upper()}_vs_{player.upper()}"


# --- one campaign's tree (#376) -----------------------------------------------------------------
#
# The tree is kept per matchup, so it outlives the session and the campaign: on 12-18 a new game
# loaded at 1939-08-15 found rehearsal 2's 1940-10-24 tree in its folder, and GER told everyone
# France was down. The rule is the one #359 applies to saves (world.fits): a tree built before
# the session began is this game's only when its date is the date the log shows the game was
# loaded at. Any other is moved aside (never deleted) before a reader runs; one that cannot be
# judged yet (no line of this game in the log) is held aside until it can, and comes back when it
# turns out to be this game's (Continue). The model sessions work in the tree's folder, so moving
# the files out is what keeps them from reading the old ones, not only hiding them here.

#: What a tree folder holds that is not about a game: the reference docs (tools.write_reference).
TREE_KEEP = frozenset({"reference"})
#: The note left in a folder set aside.
ASIDE_NOTE = "SET_ASIDE.txt"
#: How many set-aside trees of one folder are kept (the oldest beyond this are deleted): each is
#: a full tree, and every new game sets one aside.
KEEP_ASIDE = 5
#: A held tree's note starts its reason with this; a verdict appends a line starting JUDGED_MARK.
#: One with no verdict was never judged (the session ended first) and is taken back next time.
HELD_MARK = "held:"
JUDGED_MARK = "Judged: "
#: What a prompt says while the tree has no build of this game.
NO_PICTURE = ("No world picture yet: the world file is built from this game's first save and log "
              "lines and has none of this game yet. Go by the live lines above; nothing from an "
              "earlier game is this game's.")
_GATES: dict[str, TreeGate] = {}
_GATES_LOCK = threading.Lock()


def _tree_children(out: Path) -> list[Path]:
    try:
        return [p for p in Path(out).iterdir() if p.name not in TREE_KEEP and p.name != ASIDE_NOTE]
    except OSError:
        return []


def _tree_built(out: Path) -> float | None:
    """When the tree in ``out`` was last built: the newest of its state file and its index."""
    times = []
    for name in (STATE_FILE, INDEX):
        try:
            times.append((Path(out) / name).stat().st_mtime)
        except OSError:
            pass
    return max(times) if times else None


def tree_span(out: Path) -> tuple[str, str]:
    """The game dates the tree in ``out`` covers: the save it was last built from (its oldest
    source) and the newest date it was built to; ('', '') when it says none. A tree with no
    state file is judged by its index's date alone."""
    try:
        state = json.loads((Path(out) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    dates: list[str] = []
    first = ""
    if isinstance(state, dict):
        dates = [iso(state.get(k)) for k in ("date", "log_date", "save_date")]
        first = iso(state.get("save_date"))
    else:
        try:
            head = (Path(out) / INDEX).read_text(encoding="utf-8")[:400]
        except OSError:
            head = ""
        found = re.search(r"game date (\d{4}-\d{2}-\d{2})", head)
        dates = [found.group(1)] if found else []
    dates = [d for d in dates if d]
    last = max(dates) if dates else ""
    return (first or (min(dates) if dates else "")), last


def tree_date(out: Path) -> str:
    """The newest game date the tree in ``out`` was built to ('' when it says none)."""
    return tree_span(out)[1]


def tree_verdict(out: Path, campaign) -> bool | None:
    """Whether the tree in ``out`` may be read in ``campaign`` (world.Campaign): True when it is
    empty, was built during the session, or is this game's by Campaign.holds (a Continue/Load of
    the campaign it was built in, or the same run of the game with the harness restarted); False
    when it was built before the session to any other date (another campaign, or an earlier save
    of this one); None while the log shows no line of this game yet (the load date is unknown)."""
    if not _tree_children(out):
        return True
    built = _tree_built(out)
    if built is not None and built >= campaign.started:
        return True
    return campaign.holds(*tree_span(out))


def set_aside(out: Path, why: str, attempts: int = 5) -> Path | None:
    """Move everything of the tree in ``out`` but its reference docs into a new sibling folder
    ``<name>.old-<time>`` with a note saying why, and return that folder (None when there was
    nothing to move). The folder itself stays: a model session may have it as its working folder,
    and Windows will not rename a folder in use."""
    out = Path(out)
    children = _tree_children(out)
    if not children:
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = out.parent / f"{out.name}.old-{stamp}"
    n = 1
    while dest.exists():
        n += 1
        dest = out.parent / f"{out.name}.old-{stamp}-{n}"
    dest.mkdir(parents=True)
    failed = []
    for child in children:
        for attempt in range(attempts):
            try:
                os.replace(child, dest / child.name)
                break
            except OSError:
                if attempt + 1 == attempts:
                    failed.append(child.name)
                else:
                    time.sleep(0.1 * (attempt + 1))
    note = (f"Set aside {time.strftime('%Y-%m-%d %H:%M:%S')} from {out}: {why}\n"
            f"The tree was built to game date {tree_date(dest) or 'unknown'}. Nothing was deleted; "
            "move the files back to use it again.\n")
    if failed:
        note += f"Could not move (in use): {', '.join(failed)}\n"
    write_atomic(dest / ASIDE_NOTE, note)
    _prune_aside(out, keep=dest)
    return dest


def _asides(out: Path) -> list[Path]:
    """The folders set aside from ``out``, oldest first."""
    out = Path(out)
    try:
        found = [p for p in out.parent.iterdir()
                 if p.is_dir() and p.name.startswith(out.name + ".old-")]
    except OSError:
        return []

    def when(p: Path) -> float:
        try:
            return (p / ASIDE_NOTE).stat().st_mtime
        except OSError:
            return p.stat().st_mtime if p.exists() else 0.0

    return sorted(found, key=lambda p: (when(p), p.name))


def _prune_aside(out: Path, keep: Path | None = None) -> None:
    """Delete the oldest set-aside trees of ``out`` beyond KEEP_ASIDE (never ``keep``, nor one
    still held and not judged: that may be this campaign's)."""
    import shutil

    old = [p for p in _asides(out) if p != keep]
    extra = len(old) + (1 if keep is not None else 0) - KEEP_ASIDE
    for path in old:
        if extra <= 0:
            break
        if _unjudged(path):
            continue
        shutil.rmtree(path, ignore_errors=True)
        extra -= 1


def _unjudged(aside: Path) -> bool:
    try:
        note = (Path(aside) / ASIDE_NOTE).read_text(encoding="utf-8")
    except OSError:
        return False
    return f": {HELD_MARK}" in note and JUDGED_MARK not in note


def _restore(out: Path, aside: Path) -> bool:
    """Move a held tree back into ``out``, unless ``out`` has been built since (then the held one
    stays aside, as one that was not this game's)."""
    out, aside = Path(out), Path(aside)
    if _tree_children(out):
        return False
    out.mkdir(parents=True, exist_ok=True)
    for child in _tree_children(aside):
        try:
            os.replace(child, out / child.name)
        except OSError:
            return False
    (aside / ASIDE_NOTE).unlink(missing_ok=True)
    try:
        aside.rmdir()
    except OSError:
        pass
    return True


class TreeGate:
    """One tree folder in one campaign: what ``begin_tree`` decided, and a held tree waiting for
    the load date (``poll``)."""

    def __init__(self, out: Path, campaign):
        self.out, self.campaign = Path(out), campaign
        #: Where the old tree went (None: nothing was moved).
        self.aside: Path | None = None
        #: The tree is held aside until the load date says whose it is.
        self.held = False
        self.lock = threading.Lock()

    def poll(self) -> bool:
        """Judge a held tree once the log shows the load date; True when it was this game's and
        is back in its folder just now (a WorldFile that has not built yet reloads its state)."""
        if not self.held:
            return False
        with self.lock:
            if not self.held or self.aside is None:
                return False
            verdict = tree_verdict(self.aside, self.campaign)
            if verdict is None:
                return False
            self.held = False
            if verdict and _restore(self.out, self.aside):
                self.aside = None
                return True
            try:
                with open(self.aside / ASIDE_NOTE, "a", encoding="utf-8") as fh:
                    fh.write(JUDGED_MARK
                         + (f"not this game's: the game was loaded at {self.campaign.loaded()}.\n"
                            if not verdict else "this game's, but a new tree was built first.\n"))
            except OSError:
                pass
            return False


def begin_tree(out: Path, campaign=None, *, new: bool = False) -> TreeGate | None:
    """Claim the tree folder ``out`` for the running campaign (``campaign``, by default
    world.CAMPAIGN) before anything reads it: a tree of another campaign is set aside, one that
    cannot be judged yet is held aside (TreeGate.poll), ``new`` (a new game) sets any tree aside.
    Called once per session (cli baked) and by every WorldFile; the same campaign gets the same
    gate. None without a campaign and without ``new``: nothing to judge by."""
    if campaign is None:
        from . import world as W

        campaign = W.CAMPAIGN
    if campaign is None and not new:
        return None
    key = os.path.normcase(str(Path(out).absolute()))
    with _GATES_LOCK:
        gate = _GATES.get(key)
        if gate is not None and gate.campaign is campaign and not new:
            return gate
        gate = _GATES[key] = TreeGate(out, campaign)
        if not new and not _tree_children(out):
            # A tree held aside by an earlier session that ended before the game's load date was
            # in its log was never judged: it comes back here and is judged now, so a Continue
            # after a launch that never got going does not lose its campaign's tree.
            held = [p for p in _asides(out) if _unjudged(p)]
            if held:
                _restore(out, held[-1])
        if new:
            gate.aside = set_aside(out, "a new game (--new)")
            return gate
        verdict = tree_verdict(out, campaign)
        if verdict is False:
            gate.aside = set_aside(out, f"built to {tree_date(out) or 'an unknown date'} before this "
                                        f"session; the game was loaded at {campaign.loaded()}")
        elif verdict is None:
            gate.aside = set_aside(out, f"{HELD_MARK} built before this session, and the game's load "
                                        "date was not in the log yet (comes back if it matches)")
            gate.held = gate.aside is not None
        return gate


def poll_tree(out: Path) -> None:
    """Judge the held tree of ``out`` now, if there is one (the responder, before it looks)."""
    gate = _GATES.get(os.path.normcase(str(Path(out).absolute())))
    if gate is not None:
        gate.poll()


# --- every section ------------------------------------------------------------------------------


#: Builders that read the live log: re-rendered on every pass. Every other builder reads only the
#: save (and the ledger), so its section is reused until the next save (WorldFile's cache).
LOG_BUILDERS = frozenset({"now_section", "events_section", "wars_section", "tension_section",
                          "intel_section", "army_section", "fronts_section", "occupation_section",
                          # own views that add live numbers (observation.mechanics.view_extras)
                          "brief_section", "politics_section", "research_section", "economy_section"})


def sections(c: Sources, cache: dict | None = None, signature: object = None) -> list[Section]:
    """Every file of the tree but the index and the change log. A section that fails says so in
    its file and never costs the others. ``cache`` (with ``signature``, which changes with the
    save, the ledger and the wars) keeps the save-only sections between log passes."""
    built: list[Section] = []
    if cache is not None and cache.get("_sig") != signature:
        cache.clear()
        cache["_sig"] = signature

    def add(builder, *args):
        name = getattr(builder, "__name__", "section")
        key = (name,) + ((args[0],) if args and isinstance(args[0], str) else ())
        if cache is not None and name not in LOG_BUILDERS and key in cache:
            built.append(cache[key])
            return
        try:
            got = builder(c, *args)
            built.append(got)
            if cache is not None and name not in LOG_BUILDERS and got.ok:
                cache[key] = got
        except Exception as exc:  # noqa: BLE001 - one section must never cost the file
            name = getattr(builder, "__name__", "section")
            built.append(Section(f"errors/{name}.md", f"{name} failed", "could not be built", "build",
                                 "", [f"{type(exc).__name__}: {exc}"], ok=False))

    for builder in (now_section, brief_section, politics_section, research_section, economy_section,
                    army_section, fronts_section, navy_air_section, intel_section, projects_section,
                    occupation_section, diplomacy_section, wars_section, treaties_section,
                    factions_section, tension_section):
        add(builder)
    try:
        about = _facts_about(c)
    except Exception as exc:  # noqa: BLE001
        about = {}
        c.notes.append(f"countries: {type(exc).__name__}: {exc}")
    add(countries_section, about)
    add(strength_section, about)
    add(map_section, about)
    add(events_section)
    if c.public is not None:
        from . import world_public as WP

        known = cache.get("_facts") if cache is not None else None
        if known is None:
            try:
                known = WP.facts(c.public, c.names)
            except Exception:  # noqa: BLE001
                known = []
            if cache is not None:
                cache["_facts"] = known
        for tag, info in about.items():
            if cache is not None and ("country_page", tag) in cache:
                built.append(cache[("country_page", tag)])
                continue
            mine = [f for f in known if f"({tag})" in f or f"({tag}," in f]
            add(country_page, tag, info, mine)
    return [part for sec in built for part in split_long(sec)]


_PART = re.compile(r"^(?P<stem>.+)-(?P<n>\d+)\.md$")


def _orphan_parts(out: Path, texts: dict[str, str]) -> list[str]:
    """The ``<stem>-<n>.md`` files on disk under ``out`` whose ``<stem>.md`` this build wrote but
    which it did not write itself: the left-over parts of a page that got shorter."""
    gone = []
    root = str(Path(out))
    cut = len(root) + 1
    # os.walk, not Path.rglob: every log pass lists the tree, and a Path per file with its
    # relative_to cost 27 ms a pass on 153 files (#928)
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            if not name.endswith(".md"):
                continue
            rel = os.path.join(folder, name)[cut:].replace("\\", "/")
            m = _PART.match(rel)
            if m and rel not in texts and f"{m.group('stem')}.md" in texts:
                gone.append(rel)
    return gone


def split_long(sec: Section, size: int = PAGE_CHARS) -> list[Section]:
    """A section over ``size`` characters as ``path`` plus ``<stem>-2.md``, ``-3`` ...: no file
    of the tree is over PAGE_CHARS (12,000), so a Read of any file is one look."""
    if len(sec.text()) <= size:
        return [sec]
    parts: list[list[str]] = [[]]
    used = 0
    budget = size - 600
    for line in sec.lines:
        if used + len(line) + 1 > budget and parts[-1]:
            parts.append([])
            used = 0
        if len(line) > budget:
            line = line[:budget - 20] + " ... (cut)"
        parts[-1].append(line)
        used += len(line) + 1
    stem = sec.path[:-3] if sec.path.endswith(".md") else sec.path
    names = [sec.path] + [f"{stem}-{i}.md" for i in range(2, len(parts) + 1)]
    out = []
    for i, (name, lines) in enumerate(zip(names, parts, strict=True)):
        tail = [f"(continued in {names[i + 1]})"] if i + 1 < len(names) else []
        part = Section(name, sec.title + (f" (part {i + 1})" if i else ""), sec.what, sec.source,
                       sec.asof, lines + tail, ok=sec.ok, save_of=sec.save_of)
        if i == 0:
            part.facts, part.tol = sec.facts, sec.tol
        out.append(part)
    return out


# --- changes ------------------------------------------------------------------------------------


def diff_facts(before: dict, after: dict, tol: dict[str, float]) -> tuple[list[str], dict]:
    """What changed between two sets of facts, and the facts to remember.

    A number inside its tolerance is not reported and the OLD value is remembered, so a slow
    drift is reported once it adds up."""
    out: list[str] = []
    kept = dict(after)
    for label, value in after.items():
        if label not in before:
            out.append(f"new: {label}" if value is True else f"{label}: {_s(value)} (new)")
            continue
        old = before[label]
        if value is True or old == value:
            continue
        if isinstance(value, (int, float)) and isinstance(old, (int, float)) and not isinstance(old, bool):
            if abs(value - old) < tol.get(label, 0):
                kept[label] = old
                continue
        out.append(f"{label}: {_s(old)} -> {_s(value)}")
    out += [f"ended: {label}" for label, value in before.items() if label not in after and value is True]
    return out, kept


def _weight(entry: dict) -> int:
    """How early a change belongs in the index: wars and governments before factories."""
    path, text = entry["path"], entry["text"]
    if text.startswith("! "):
        return 0
    if entry.get("kind") in _WORLD_EVENTS or path in ("world/wars.md", "you/diplomacy.md",
                                                       "you/politics.md"):
        return 1
    if path.startswith("you/") or path == EVENTS:
        return 2
    return 3


def _event_line(kind: str, text: str) -> str:
    """An event as one line: its text, with the kind in front when the text alone says too little."""
    return text if len(text.split()) > 2 else f"{kind.replace('_', ' ')}: {text}"


# --- the tree on disk ---------------------------------------------------------------------------


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def write_atomic(path: Path, text: str, attempts: int = 5, differs: bool = False) -> bool:
    """Write ``text`` so a reader sees the old file or the new one, never half of it. Returns
    False (and writes nothing) when the file already holds exactly this. ``differs``: the caller
    knows the file holds another text (it wrote that one itself), so the file is not read back
    first (WorldFile._put)."""
    path = Path(path)
    data = text.encode("utf-8")
    if not differs:
        try:
            if path.read_bytes() == data:
                return False
        except OSError:
            pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    for attempt in range(attempts):
        try:
            os.replace(tmp, path)
            return True
        except PermissionError:               # Windows: a reader has the old file open
            if attempt == attempts - 1:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05 * (attempt + 1))
    return True


#: The longest the alert worker waits for a build to read what its detectors need of the save.
PIN_WAIT_S = 120.0


@dataclass
class AlertRun:
    """One run of the alert detectors: its build, and the seconds of both (#1632)."""

    generation: int
    date: str
    save_date: str
    #: what the build took until its files were written
    build_s: float
    #: the detectors after it, and how much of that was waiting for the heavy turn
    seconds: float
    turn_s: float = 0.0
    #: #1642: the part of ``seconds`` before the run began, behind the runs of earlier builds
    queued_s: float = 0.0
    #: the CPU seconds of the detectors: far under their wall seconds, others had the interpreter
    cpu_s: float = 0.0
    #: the slowest detectors: (name, seconds, CPU seconds)
    slowest: tuple = ()
    #: readings of a save answered from what was kept, and read from its text (readings.COUNTS)
    kept: int = 0
    read: int = 0
    #: whether the save worker's readings were there for this build's save
    worker: bool = False
    #: the builds whose runs still waited when this one was over
    waiting: int = 0

    def parts(self) -> str:
        """Where the seconds went, for the log; '' for a run that did not say."""
        if not self.slowest:
            return ""
        names = ", ".join(f"{name} {wall:.1f}/{cpu:.1f}" for name, wall, cpu in self.slowest)
        return (f"; behind earlier runs {self.queued_s:.1f} s, CPU {self.cpu_s:.1f} s, slowest "
                f"(wall/CPU) {names}; readings {self.kept} kept, {self.read} read, the save worker's "
                f"{'there' if self.worker else 'not there'}; {self.waiting} more runs waiting")


@dataclass
class _AlertJob:
    """One build's run of the detectors, waiting for the alert worker (#1642)."""

    ctx: object
    src: Sources
    #: the tree's count of campaigns and reloads at the build: a run of an earlier one is dropped
    epoch: int
    at: float
    save: tuple | None = None
    report: Report | None = None
    #: set once the context holds what it reads of its save (WorldFile._pin)
    ready: threading.Event = field(default_factory=threading.Event)


@dataclass
class Report:
    """What one build did."""

    generation: int = 0
    date: str = ""
    files: int = 0
    written: int = 0
    chars: int = 0
    index_chars: int = 0
    changes: int = 0
    seconds: dict[str, float] = field(default_factory=dict)
    #: the date of the save the save sections are built from ("" with no save). ``date`` is the
    #: newer of it and the log's, so it moves on while the first build is made (#558)
    save_date: str = ""

    @property
    def tokens(self) -> int:
        return tokens(self.chars)

    def line(self) -> str:
        took = ", ".join(f"{k} {v:.1f}s" for k, v in self.seconds.items())
        return (f"build {self.generation} ({self.date}): {self.files} files, {self.written} rewritten, "
                f"{self.chars:,} chars (~{self.tokens:,} tokens), index {self.index_chars:,} chars "
                f"(~{tokens(self.index_chars):,} tokens), {self.changes} changes; {took}")


class WorldFile:
    """The tree in ``out_dir`` for country ``me`` playing against ``player`` (a person, or with
    ``person=False`` another LLM-run country).

    ``refresh()`` reads what is new (the log every time, the save when the game wrote one) and
    rewrites the files that changed. ``text()`` is the index for the prompt, ``lookup`` answers
    the model's looks, ``mark_read()`` moves the "since you last looked" line."""

    def __init__(self, out_dir: Path, me: str, player: str, *, save_dir: Path | None = None,
                 log_path: Path | None = None, game_dir: Path | None = None, index=None, layer=None,
                 run_dir: Path | None = None, fallback=None, reader: str = "llm",
                 observer=None, public=None, adapter=None, front=None, maps: bool = False,
                 person: bool = True, pages: str = "now", alerts: str = "now"):
        """``observer`` (world.WorldObserver), ``public`` (a world_public.PublicWorld, or a
        WorldWatch / anything with ``.world``) and ``adapter`` (a logtail.LogTailAdapter) are the
        readers the game session already has (baked.GameSight): passed in, the tree parses no
        save and tails no log of its own. ``front``: a live_front.LiveFrontReader (or anything
        with ``snapshot()``) for the live control overlay. ``maps``: draw maps/*.png (Track 6's
        mapmodes.render_set) on each new save, when that module is there. ``pages``: "now"
        renders the registered pages inside each build; "after" (#1492, the play session) builds
        and publishes the sections first and renders the pages on a thread of their own, one at
        a time, the pages a reader opened while old first. ``alerts``: "now" runs the alert
        detectors inside each build; "after" (#1642, the play session) on one thread of their
        own, one build at a time in the order the builds were written, and tells ``alerts_out``
        after each: no build waits for the detectors of another."""
        self.out = Path(out_dir)
        self.pages = pages
        #: registered page -> the sections it last rendered ("after"); rel file -> its page
        self._page_secs: dict[str, list[Section]] = {}
        self._page_of: dict[str, str] = {}
        #: the registered pages opened while old, in the order asked: rendered first
        self._page_want: list[str] = []
        self._page_save: dict[str, str] = {}        # page -> date of the save it was last rendered from
        self._page_job = None
        self._page_wake = threading.Event()
        self._page_thread: threading.Thread | None = None
        #: (the save a round renders from, the pages it rendered): a newer job of the same save
        #: goes on with the pages not rendered yet, so log passes never starve the last pages
        self._page_round: tuple = (None, set())
        #: (save date, wall seconds, pages, slowest page, its seconds) of the last full round:
        #: the responder logs it (the run's pass line on page age, #1492)
        self.last_pages: tuple | None = None
        #: (page, seconds) of the page worker's renders, newest last (what a run reports)
        self.page_times: list[tuple[str, float]] = []
        self.me, self.player = me.upper(), player.upper()
        #: Whether a person plays ``player``; False in a run of LLM countries only (#321).
        self.person = person
        self.save_dir = Path(save_dir) if save_dir else None
        self.log_path = Path(log_path) if log_path else None
        self.game_dir = Path(game_dir) if game_dir else None
        self.index, self._layer = index, layer
        self.run_dir = run_dir
        #: The existing ``lookup(view, id)`` (WorldWatch.query): every view this class has no file for.
        self.fallback = fallback
        self.reader = reader
        self.error: str | None = None
        self.last: Report | None = None
        self._adapter = adapter
        self._observer = observer
        self._public_src = public
        self._front = front
        self.maps = maps
        #: How many times this object read a save itself (the public half): 0 with ``public``.
        self.save_reads = 0
        #: of-tag -> the newest ``intelb`` line (on_log_lines).
        self._intelb: dict[str, str] = {}
        #: The newest LLMB lines handed to on_log_lines (the pages' ``log_lines``), at most LOG_KEPT.
        self._log_lines: list[str] = []
        #: The newest game date of any LLMB line (any country): the staleness alert's clock.
        self.log_date_any = ""
        #: The game's date as the responder last told it (Responder.tick, #423): a page is
        #: judged stale against it even while no build runs.
        self.today = ""
        self._section_cache: dict = {}
        self._prev_ctx = None
        #: The alerts of the last build (alerts.run), most severe first.
        self.alerts: list = []
        #: #1632: the runs of the alert detectors nobody has read yet (the responder's log
        #: takes them out); each runs after its build's files are written.
        self._late_alerts: list = []
        self.alert_runs: collections.deque[AlertRun] = collections.deque(maxlen=200)
        #: #1642 (``alerts="after"``): the builds whose detectors have not run, oldest first.
        self.alert_mode = alerts
        self.alerts_out = None                      # called with the alerts after each run
        self.alerts_idle = None                     # called when no run is left
        self._alert_jobs: collections.deque[_AlertJob] = collections.deque()
        self._alert_busy = False                    # a run is waiting or under way
        self._alerts_done = threading.Event()       # set while none is, and alerts_idle was told
        self._alerts_done.set()
        self._alert_thread: threading.Thread | None = None
        self._alert_now: _AlertJob | None = None    # the run under way
        self._compared: tuple | None = None         # the newest save whose run is over
        self._epoch = 0
        self._page_next: tuple | None = None        # the newest build's pages, not queued yet
        self._names: dict[str, str] | None = None
        self._save_key: tuple | None = None
        self._public = None
        self._ledger: dict = {}
        self._texts: dict[str, str] = {}
        #: (path, mtime, size) -> the save's text, for PageContext.save_text: one read per save.
        self._save_text: tuple[tuple, str] | None = None
        self._last: tuple | None = None
        #: file -> the hash of the text this object knows the file holds (it wrote it, or read
        #: it back and found it): _put.
        self._on_disk: dict[str, str] = {}
        self._lock = threading.RLock()
        self._stop = threading.Event()
        # Before the state is read: a tree of another campaign is moved aside first (#376).
        self._gate = begin_tree(self.out)
        self._state = self._load_state()

    # -- reading ---------------------------------------------------------------------------

    def _admit(self) -> None:
        """Before any read: the tree on disk is this campaign's (#376). A campaign begun after
        this object was made claims the folder again (and drops what this object held of the old
        one); a held tree whose load date is now known comes back, and a tree that has not built
        yet reloads its state from it."""
        import sys

        W = sys.modules.get(__package__ + ".world")
        campaign = getattr(W, "CAMPAIGN", None)
        gate = self._gate
        if campaign is not None and (gate is None or gate.campaign is not campaign):
            gate = self._gate = begin_tree(self.out, campaign)
            if gate is not None and gate.aside is not None:
                with self._lock:
                    self._state = self._fresh_state()
                    self._texts, self._last, self._prev_ctx = {}, None, None
                    self._section_cache = {}
                    self._on_disk = {}
                    self.last = None
                    self.alerts, self._late_alerts = [], []
                    self._epoch += 1
            return
        if gate is not None and gate.held and gate.poll():
            with self._lock:
                if self._last is None:
                    self._state = self._load_state()
                    self._on_disk = {}

    def _load_state(self) -> dict:
        try:
            data = json.loads((self.out / STATE_FILE).read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("me") == self.me:
                return data
        except (OSError, ValueError):
            pass
        return self._fresh_state()

    def _rewound(self, src: Sources) -> bool:
        """The log or the save is dated before what the last build read from the same source."""
        state = self._state
        return any(now and state.get(key) and now < state[key]
                   for now, key in ((src.log_date, "log_date"), (src.save_date, "save_date")))

    def _fresh_state(self) -> dict:
        return {"me": self.me, "generation": 0, "serial": 0, "facts": {}, "changes": [],
                "events": [], "cursors": {}, "hashes": {}}

    @property
    def layer(self):
        if self._layer is None and self.index is not None and getattr(self.index, "playset", None):
            from .mapdata import MapLayer

            try:
                self._layer = MapLayer.load(self.index.playset)
            except Exception:  # noqa: BLE001 - without map files the picture has no borders
                self._layer = False
        return self._layer or None

    def _public_world(self, path: Path):
        """The public half of the save the picture came from: the session's own reader's when
        it read the same save (no second parse), else a read of ``path``."""
        from . import fog
        from . import world_public as WP

        src = self._public_src
        if src is not None:
            got = src() if callable(src) and not hasattr(src, "countries") else src
            got = getattr(got, "world", got) if not hasattr(got, "countries") else got
            world = getattr(self._observer, "world", None)
            if got is not None and hasattr(got, "countries") and (
                    world is None
                    or fog.day(getattr(got, "date", "")) == fog.day(getattr(world, "date", ""))):
                return got
        reading = getattr(src, "reading", None)
        if reading is not None:
            try:
                if reading[:2] == (str(path), Path(path).stat().st_mtime):
                    return STILL_READING    # the watch is parsing this very save (#637)
            except OSError:
                pass
        return self._read_public(Path(path), WP.read)

    def _read_public(self, path: Path, reader):
        """``reader(path)`` (a full parse of the save, 72 s on rehearsal 8's 86 MB one) in a
        thread of its own, waited for at most SAVE_READ_TIMEOUT_S (#482). STILL_READING while it runs:
        the build goes on with the previous public half and the log sections, and a later
        build takes the result once it is there. The game rewrites autosave.hoi4 every few
        real minutes at high speed, so a build that waited for each parse never caught up."""
        try:
            stat = path.stat()
            key = (str(path), stat.st_mtime, stat.st_size)
        except OSError:
            key = (str(path), None, None)
        pending = getattr(self, "_pending_public", None)
        if pending is None or pending["key"] != key:
            if pending is not None and pending["thread"].is_alive():
                return STILL_READING           # one parse at a time: the older one finishes first
            box: dict = {"key": key}

            def run() -> None:
                try:
                    box["world"] = reader(path)
                except Exception as exc:  # noqa: BLE001 - reported by the build that takes it
                    box["error"] = exc

            box["thread"] = threading.Thread(target=run, name="world-file-save-read", daemon=True)
            self._pending_public = pending = box
            self.save_reads += 1
            box["thread"].start()
        pending["thread"].join(SAVE_READ_TIMEOUT_S)
        if pending["thread"].is_alive():
            return STILL_READING
        self._pending_public = None
        if "error" in pending:
            raise pending["error"]
        return pending.get("world")

    def _shared_save_text(self, key) -> tuple[tuple, str] | None:
        """``(key, text)`` from the session's reader (``public``, a WorldWatch) when the bytes it
        holds are the save version ``key`` names (``(path, mtime, size)``, or ``(path, mtime)``
        as an observer names the save its picture came from), else None."""
        src = getattr(self, "_public_src", None)
        data = getattr(src, "_data", None)
        if (data is None or not hasattr(src, "save_text") or data[1] is None
                or tuple(data[0][:len(key)]) != tuple(key)):
            return None
        try:
            text = src.save_text()
        except Exception:  # noqa: BLE001 - then the tree reads the file itself
            return None
        # the watch may have taken the next save meanwhile: then this text is not ``key``'s
        return (tuple(data[0]), text) if getattr(src, "_data", None) is data else None

    def _save_text_for(self, path) -> str:
        """The save's text for the pages (_save_text_keyed without the key)."""
        return WorldFile._save_text_keyed(self, path)[1]

    def _save_text_keyed(self, path) -> tuple[tuple | None, str]:
        """``(key, text)`` of the save for the pages, read once per save version and counted in
        ``save_reads`` (a page that needs it costs one read per save, not one per build).
        ``key`` is the ``(path, mtime, size)`` of the read the text came from, which the plugin
        readers keep the save's facts under (hooks.save_stamp); None with no text.

        It is the text of the save the picture came from (#905). The game writes the next
        autosave over the same file, and the tree's observer has it only once the session's
        own reader has read it: until then the pages keep the text of the picture's save (held
        here, or the watch's). Taking the file's text by its stat put the new save's facts on
        23 pages under the old save's date, read in the caller's thread (the responder's tick)."""
        if not path:
            return None, ""
        try:
            stat = Path(path).stat()
        except OSError:
            return None, ""
        key = (str(path), stat.st_mtime, stat.st_size)
        with self._lock:
            held = self._save_text
            if held is not None and held[0] == key:
                return held
            pictured = getattr(getattr(self, "_observer", None), "_key", None)
            if pictured is not None and pictured[0] == key[0] and pictured[1] != key[1]:
                # the file is no longer the save the picture came from
                if held is not None and tuple(held[0][:2]) == tuple(pictured[:2]):
                    return held
                shared = WorldFile._shared_save_text(self, tuple(pictured[:2]))
                if shared is not None:
                    self._save_text = shared
                    return shared
                # neither is at hand (no page had asked for that save's text): the file's
            shared = WorldFile._shared_save_text(self, key)
            if shared is not None:
                # the session's watch read these very bytes (WorldWatch._data): no second read
                self._save_text = shared
                return shared
            from .adapters import savegame as sg

            try:
                # #1591: with the line ends the game wrote, as the watch decodes it. read_text's
                # LF text is another text: what the save worker read for the detectors, and what
                # they kept themselves, never fitted a save a catch-up read had brought in.
                read, text = sg.written_text(Path(path))
                if read == (stat.st_mtime_ns, stat.st_size):    # the very version ``key`` names
                    from . import readings

                    readings.text_is(key, text)
            except sg.SaveCutShort:
                # #891: the file was cut short after the picture was read from it. The pages go
                # on with the text of the save the picture came from, not with '' or a part.
                return held if held is not None and held[0][0] == key[0] else (None, "")
            except OSError:
                text = ""
            self.save_reads += 1
            self._save_text = (key, text)
            if getattr(self, "_public_src", None) is None:
                from . import hooks

                hooks.settle(key)       # no watch beside this tree: the saves before are done with
            return key, text

    def _newest_log_date(self) -> str:
        """The newest game date of any LLMB line in the last 256 kB of game.log (any country): a
        country whose own lines stop while this moves on is silent (alerts.freshness)."""
        if self.log_path is None:
            return self.log_date_any
        try:
            with open(self.log_path, "rb") as fh:
                fh.seek(0, os.SEEK_END)
                size = fh.tell()
                fh.seek(max(0, size - 262144))
                tail = fh.read().decode("utf-8", "replace")
        except OSError:
            return self.log_date_any
        found = re.findall(r"\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})[.\d]*\]: LLMB\|", tail)
        if found:
            y, m, d = max((int(a), int(b), int(c)) for a, b, c in found)
            self.log_date_any = max(self.log_date_any, f"{y:04d}-{m:02d}-{d:02d}")
        return self.log_date_any

    def _live(self):
        if self.log_path is None and self._adapter is None:
            return None
        if self._adapter is None:
            from .adapters.logtail import LogTailAdapter

            self._adapter = LogTailAdapter(self.log_path, country=self.me)
        try:
            return self._adapter.read_state()
        except (OSError, RuntimeError):
            return None

    def read(self, seconds: dict[str, float] | None = None) -> Sources:
        """Load what a build needs: the log from where the last read stopped, and the newest
        save when it is one this object has not read."""
        seconds = seconds if seconds is not None else {}
        started = time.time()
        self._admit()
        if self._names is None:
            from . import world_public as WP

            self._names = WP.country_names(self.game_dir, getattr(self.index, "playset", None))
        src = Sources(self.me, self.player, names=self._names, index=self.index, person=self.person)
        src.state = self._live()
        src.log_date_any = self._newest_log_date()
        seconds["log"] = time.time() - started
        if self.save_dir is None and self._observer is None:
            return src
        from . import world as W

        started = time.time()
        src.layer = self.layer
        if self._observer is None:
            self._observer = W.WorldObserver(self.me, self.save_dir, index=self.index, layer=src.layer,
                                             others=(self.player,), run_dir=self.run_dir)
        observer = self._observer
        blank = src.blank_state()
        try:
            src.pic = observer.picture(blank)
            if src.pic is not None:
                src.observer = observer
                src.brief = observer.brief_lines(blank)
                src.save_events = observer.event_lines(blank)
        except Exception as exc:  # noqa: BLE001 - the public half and the log stand on their own
            src.notes.append(f"own picture: {type(exc).__name__}: {exc}")
        if observer.error:
            src.notes.append(f"save: {observer.error}")
        seconds["own save"] = time.time() - started
        started = time.time()
        # The public half is read from the save the observer accepted, and only in the version
        # it read: the game overwrites autosave.hoi4 in place, and the observer refuses a save
        # dated more than world.LOG_LAG_DAYS after the last log line, so the file on disk can be
        # newer than the picture.
        world = observer.world
        path = getattr(world, "path", None)
        held = getattr(observer, "_key", None)
        if world is None and self._save_key is not None:
            # The observer dropped the save it held: not this campaign's (world.fits). Its public
            # half and ledger go with it, so no page or alert repeats another game's world.
            self._public, self._ledger, self._save_key = None, {}, None
        if path is not None:
            try:
                mark = getattr(W.PASS, "mark", None)
                if mark is not None and held is not None and tuple(held) == tuple(mark[:2]):
                    key = tuple(mark)   # #1591: the save of the pass, whatever the file is by now
                else:
                    stat = Path(path).stat()
                    key = (str(path), stat.st_mtime, stat.st_size)
                due = key != self._save_key and (held is None or held[1] == key[1])
                fresh = self._public_world(Path(path)) if due else STILL_READING
                if due and fresh is STILL_READING:
                    src.notes.append(f"public world: the save is still being read (over "
                                     f"{SAVE_READ_TIMEOUT_S:.0f} s); the save sections are the "
                                     "last save's until it is done")
                if fresh is not STILL_READING:
                    self._public = fresh
                    playset_countries.saw(fresh, self._names)
                    seconds["public read"] = time.time() - started
                    got = getattr(observer, "ledger", None)
                    if got:
                        # The observer read it with the picture (world.WorldObserver._publish_ledger):
                        # no second read of the save.
                        self._ledger = dict(got)
                    else:
                        order = list(getattr(getattr(world, "full", None), "order", []) or [])
                        try:
                            self._ledger = read_ledger(Path(path), self.me, order) if order else {}
                        except Exception as exc:  # noqa: BLE001 - without a ledger others read ???
                            self._ledger = {}
                            src.notes.append(f"intel ledger: {type(exc).__name__}: {exc}")
                        from . import fog

                        fog.publish(self.me, self._ledger, getattr(world, "date", "") or "")
                    self._save_key = key
            except Exception as exc:  # noqa: BLE001
                src.notes.append(f"public world: {type(exc).__name__}: {exc}")
        src.public = self._public
        self._apply_ledger(src)
        seconds["public save"] = time.time() - started
        return src

    def _apply_ledger(self, src: Sources) -> None:
        """The ledger of the save the picture came from, with the ``intelb`` lines that agree
        folded in (fog.reconcile); published so every reader in the process gates by it."""
        from . import fog

        base = dict(self._ledger)
        merged, problems = fog.reconcile(base, list(self._intelb.values()), self.me,
                                         asof=iso(getattr(self._public, "date", "")))
        src.ledger = merged
        src.intelb = {tag for tag in merged if merged[tag] is not base.get(tag)}
        src.problems += [("intel", p) for p in problems]
        for p in problems:
            src.notes.append(p)

    # -- building --------------------------------------------------------------------------

    def refresh(self) -> Report:
        """Read, build, write. Safe to call from one thread at a time (``start`` does). A heavy
        job of the process (heavy.py, #1553): one at a time, so the watch's listener and the
        log pass are never inside it together; inside a job that has the turn already (the
        watch's save pass, the log pass) this takes nothing."""
        from . import heavy

        seconds: dict[str, float] = {}
        with heavy.turn(f"{self.me or 'the tree'}'s tree build") as turn:
            if getattr(turn, "waited", 0.0) >= heavy.COUNTED_S:
                seconds["heavy turn"] = turn.waited
            src = self.read(seconds)
            return self.build(src, seconds)

    def _signature(self, src: Sources) -> tuple:
        """What the save-only sections depend on: the save, the ledger, the wars, the date."""
        ledger = tuple(sorted((t, tuple(round(v or -1, 3) for v in (i.civilian, i.army, i.navy, i.air)))
                              for t, i in src.ledger.items() if i is not None))
        wars = tuple(sorted(getattr(w, "against", "") or "" for w in getattr(src.state, "wars", []) or []))
        return (self._save_key, src.save_date, hash(ledger), wars, bool(src.state))

    def _context(self, src: Sources):
        live = None
        if self._front is not None:
            try:
                live = self._front.snapshot() if hasattr(self._front, "snapshot") else self._front
            except Exception:  # noqa: BLE001 - the overlay is extra
                live = None
        ctx = PageContext(src, live, text_source=self._save_text_keyed)
        ctx.contradictions = [a for a in alerts(src) if "still shows a war" in a or "NEW WAR" in a]
        # What the domain pages and detectors of Tracks 8/9 read besides the shared fields
        # (front_model.from_context, domain_glue's ViewContext, dlc_page, spy_page).
        ctx.observer = src.observer
        ctx.pic = src.pic
        ctx.index, ctx.layer = self.index, src.layer
        ctx.game_dir, ctx.run_dir = self.game_dir, self.run_dir
        ctx.save_path = getattr(src.world, "path", None)
        ctx.game_date = src.date
        ctx.log_lines = list(self._log_lines)
        ctx.name_of = src.name
        return ctx

    def build(self, src: Sources, seconds: dict[str, float] | None = None) -> Report:
        seconds = seconds if seconds is not None else {}
        started, before = time.time(), seconds.get("heavy turn", 0.0)
        built = sections(src, self._section_cache, self._signature(src))
        ctx = self._context(src)
        base = {s.path for s in built}
        if self.pages == "after":
            with self._lock:
                order = {page: i for i, page in enumerate(_PAGES)}    # as a build renders them
                held = [sec for page in sorted(self._page_secs, key=lambda q: order.get(q, len(order)))
                        for sec in self._page_secs[page] if sec.path not in base]
            built += held                 # each as the page last rendered it, with its own date
        else:
            # #1553: between two parts of a build (no lock is held at any of these points) the
            # heavy turn goes to whoever waits for it
            _handed_on(seconds)
            built += page_sections(ctx, base, between=lambda: _handed_on(seconds))
            _handed_on(seconds)
        # (what the build waited for its turn is a part of its own, not the render's)
        seconds["render"] = time.time() - started - (seconds.get("heavy turn", 0.0) - before)
        started = time.time()
        with self._lock:
            if self._rewound(src):
                # Time went backwards: another campaign of the same pair (the tree is kept per
                # country and person) or a reload of an earlier save. Its facts and change log
                # are not this game's: start again rather than diff against them.
                self._state = self._fresh_state()
                self._page_secs.clear()
                self._page_of.clear()
                self._page_save.clear()
                built = [sec for sec in built if sec.source != "page" or sec.path in base]
                self.alerts, self._late_alerts = [], []
                self._epoch += 1
            # #1632: until this build's detectors have run, its INDEX keeps the alerts of the
            # last run, each with its own date: no alert is out of a reader's sight meanwhile
            src.alerts = list(self.alerts)
            # #1642: and says so where a save's own alerts are still to come
            src.alerts_pending = self.alert_mode == "after" and self._save_key != self._compared
            state = self._state
            first = state["generation"] == 0
            texts = {sec.path: sec.text() for sec in built}
            hashes = {path: _hash(text) for path, text in texts.items()}
            previous = state.get("hashes") or {}
            idle = not first and hashes == {k: v for k, v in previous.items() if k != CHANGES}
            entries: list[dict] = []
            written = 0
            if not idle:
                state["generation"] += 1
                entries = self._changes(src, built, first)
            texts[CHANGES] = self._changes_text(src)
            hashes[CHANGES] = _hash(texts[CHANGES])
            for path, text in texts.items():
                # A file whose text is what the last build wrote is left alone, so a file's
                # modification time is the last time its content changed.
                if hashes[path] != previous.get(path) or not (self.out / path).exists():
                    written += self._put(path, text, hashes[path])
            folder = self.out / "countries"
            for old in folder.glob("*.md") if folder.is_dir() else []:
                if f"countries/{old.name}" not in texts:
                    old.unlink(missing_ok=True)
            # A page that shrank leaves its old "-2" part behind (split_long), never rewritten:
            # rehearsal 8's dlc/mio-2.md stayed as of 1941-09 and you/brief-2.md as of 1941-07
            # (#423). A part of a page this build wrote, that this build did not write, goes.
            for gone in _orphan_parts(self.out, texts):
                try:
                    (self.out / gone).unlink(missing_ok=True)
                except OSError:           # open elsewhere: the next build tries again
                    pass
            state["hashes"] = hashes
            state["date"] = src.date
            # Each source's own date, so a rewind is told from a log that has no line yet.
            state["log_date"] = src.log_date or state.get("log_date", "")
            state["save_date"] = src.save_date or state.get("save_date", "")
            self._last = (src, built)
            self._texts = texts
            # The index last: it only ever names files that are complete on disk.
            written += self._write_index()
            if written:
                self._put(STATE_FILE, json.dumps(state, ensure_ascii=False))
            generation = state["generation"]
            job = self._alert_job(ctx, src, base) if self.alert_mode == "after" else None
        seconds["write"] = time.time() - started
        chars = sum(len(text) for text in self._texts.values())
        report = self.last = Report(generation, src.date, len(self._texts), written, chars,
                           len(self._texts[INDEX]), len(entries),
                           {k: round(v, 2) for k, v in seconds.items()}, src.save_date)
        self.error = "; ".join(src.notes) or None
        # #1632: the files are written before the detectors run. No section holds an alert, and
        # in a war the detectors, with the turns handed on between them, kept finished sections
        # from their reader for up to two minutes. The INDEX does list the alerts: it is written
        # again with them, unless a newer build has written its own meanwhile (_detect).
        if job is not None:
            # #1642: on the alert worker's thread, in the order the builds were written
            job.report = report
            try:
                self._pin(ctx)
            finally:
                job.ready.set()
            return report
        kept = src.alerts
        self._detect(ctx, src, report)
        with self._lock:
            if self._last is not None and self._last[0] is src and src.alerts != kept:
                self._write_index()
                report.index_chars = len(self._texts[INDEX])
        # (where a detector handed the turn on, another thread's build may have been written
        # meanwhile: its pages are the newer ones, and are not put back to this build's)
        if self.pages == "after" and self._last is not None and self._last[0] is src:
            self._queue_pages(ctx, base)
        return report

    def _detect(self, ctx, src: Sources, report: Report) -> None:
        """Every alert detector over the last build's context and this one's, in the same call as
        the build and after its files, so every build has its own run: a newer save never takes
        an older one's away. What each took is in ``alert_runs``, beside the build's seconds."""
        from . import alerts as A

        took: dict[str, float] = {}
        started = time.time()
        _handed_on(took)
        found = A.run(self._prev_ctx, ctx, between=lambda: _handed_on(took))
        with self._lock:
            newest = self._last[0] if self._last is not None else None
            if newest is None:
                pass                            # another campaign has the folder: none of it is its own
            elif newest is src:
                self.alerts = src.alerts = _with_late(found, self._late_alerts)
                self._late_alerts, self._prev_ctx = [], ctx
            elif newest is getattr(self._prev_ctx, "src", None):
                # Another thread's build was written, and had its own detectors, while these had
                # handed the turn on. Its run compared with the same build before, so its alerts
                # stand and the next run goes on from it. What only this build's save showed is
                # added once, with its own date.
                self.alerts = newest.alerts = _with_late(self.alerts, found)
                self._write_index()
                self.last.index_chars = len(self._texts[INDEX])
            else:
                self._late_alerts = _with_late(self._late_alerts, found)    # its run is not over
        self.alert_runs.append(AlertRun(report.generation, src.date, src.save_date,
                                        sum(report.seconds.values()), time.time() - started,
                                        took.get("heavy turn", 0.0)))

    # -- the alert worker (#1642) --------------------------------------------------------------

    def _alert_job(self, ctx, src: Sources, base) -> _AlertJob:
        """Under the lock, as the build is written: its run of the detectors, last in the line."""
        job = _AlertJob(ctx, src, self._epoch, time.time(), save=self._save_key)
        self._alert_busy = True
        self._alerts_done.clear()
        self._alert_jobs.append(job)
        self._page_next = (ctx, set(base), self._pictured())
        if self._alert_thread is None:
            self._alert_thread = threading.Thread(target=self._alert_loop, name="world-alerts",
                                                  daemon=True)
            self._alert_thread.start()
        return job

    @staticmethod
    def _pin(ctx) -> None:
        """What the detectors read through the session's readers, read while those still have
        this build's save: the text, and the front model (front_model keeps it by context)."""
        try:
            ctx.save_text   # noqa: B018 - kept in the context
            from . import front_model

            front_model.from_context(ctx)
        except Exception:  # noqa: BLE001 - the detector that asks for it says so
            pass

    def comparing(self) -> bool:
        """Whether a build's detectors are still to run or running."""
        return self._alert_busy

    def alerts_behind(self) -> tuple[int, float]:
        """How many builds' runs are waiting or under way, and the seconds since the oldest of
        those builds was written."""
        with self._lock:
            jobs = ([self._alert_now] if self._alert_now is not None else []) + list(self._alert_jobs)
        return len(jobs), time.time() - jobs[0].at if jobs else 0.0

    def alerts_done(self, wait: float = 0.0) -> bool:
        """Whether every build's detectors have run, waited for at most ``wait`` seconds."""
        return self._alerts_done.wait(wait)

    def _alert_loop(self) -> None:
        """Every run that waits, one after the other; then the thread ends (the next build
        begins another)."""
        while True:
            with self._lock:
                if self._stop.is_set():
                    self._alert_jobs.clear()
                job = self._alert_jobs.popleft() if self._alert_jobs else None
                self._alert_now = job
                if job is None:
                    self._alert_busy, self._alert_thread = False, None
            if job is None:
                break
            try:
                self._alert_run(job)
            except Exception as exc:  # noqa: BLE001 - the next build's run must still come
                self.error = f"alerts: {type(exc).__name__}: {exc}"
            # The newest build's pages go after the run under way when it was written, whatever
            # came of that run, and never behind the whole line.
            with self._lock:
                pages, self._page_next = self._page_next, None
            if pages is not None and self.pages == "after" and not self._stop.is_set():
                self._queue_pages(*pages)
        self._say(self.alerts_idle)
        with self._lock:
            if not self._alert_busy:
                self._alerts_done.set()

    def _say(self, to, *args) -> None:
        if to is not None:
            try:
                to(*args)
            except Exception as exc:  # noqa: BLE001 - a listener must never cost the alerts
                self.error = f"alerts: {type(exc).__name__}: {exc}"

    def _alert_run(self, job: _AlertJob) -> None:
        """The detectors over the build before ``job``'s and its own. The builds come in their
        order, so nothing is compared twice and nothing left out: what stood only in a build
        that a newer one has followed is in the alerts after this run, and once after the next."""
        from . import alerts as A
        from . import heavy, readings

        if not job.ready.wait(PIN_WAIT_S):
            raise TimeoutError(f"the build of {job.src.date} did not read its save in {PIN_WAIT_S:.0f} s: "
                               "the next run compares with the build before it")
        if job.epoch != self._epoch:
            return                                  # another campaign, or an earlier save loaded
        began, took, each = time.time(), {}, []
        before = dict(readings.COUNTS)
        with heavy.turn(f"{self.me or 'the tree'}'s alerts") as turn:
            if getattr(turn, "waited", 0.0) >= heavy.COUNTED_S:
                took["heavy turn"] = turn.waited
            found = A.run(self._prev_ctx, job.ctx, between=lambda: _handed_on(took),
                          took=lambda *row: each.append(row))
        with self._lock:
            if job.epoch != self._epoch or self._stop.is_set():
                return
            self.alerts = _with_late(found, self._late_alerts)
            self._late_alerts = found if self._alert_jobs else []
            self._prev_ctx, self._compared = job.ctx, job.save
            waiting, last = len(self._alert_jobs), self._last
            pending = self._save_key != self._compared
            if last is not None and (last[0].alerts, last[0].alerts_pending) != (self.alerts, pending):
                last[0].alerts, last[0].alerts_pending = list(self.alerts), pending
                try:
                    self._write_index()
                    if self.last is not None:
                        self.last.index_chars = len(self._texts[INDEX])
                except OSError as exc:              # the next build writes it; the alerts go out
                    self.error = f"alerts: {type(exc).__name__}: {exc}"
        now = time.time()
        self.alert_runs.append(AlertRun(
            job.report.generation, job.src.date, job.src.save_date, sum(job.report.seconds.values()),
            now - job.at, took.get("heavy turn", 0.0), began - job.at, sum(row[2] for row in each),
            tuple(sorted(each, key=lambda row: -row[1])[:3]), readings.COUNTS["kept"] - before["kept"],
            readings.COUNTS["read"] - before["read"], readings.from_worker(job.ctx.save_text), waiting))
        self._say(self.alerts_out, list(self.alerts))

    # -- the page worker (#1492) ---------------------------------------------------------------

    def _pictured(self):
        """The save the observer's picture is of now: a page job renders only while it holds."""
        return getattr(getattr(self, "_observer", None), "_key", None)

    def _queue_pages(self, ctx, base, pictured=None) -> None:
        with self._lock:
            self._page_job = (ctx, set(base), pictured or self._pictured())
            if self._page_thread is None or not self._page_thread.is_alive():
                self._page_thread = threading.Thread(target=self._page_loop, name="world-pages",
                                                     daemon=True)
                self._page_thread.start()
        self._page_wake.set()

    def want_page(self, rel: str) -> None:
        """A reader opened ``rel`` while it is older than the last build: its page goes first."""
        with self._lock:
            page = self._page_of.get(rel)
            if page is not None and page not in self._page_want:
                self._page_want.append(page)
        self._page_wake.set()

    def _page_loop(self) -> None:
        while not self._stop.is_set():
            self._page_wake.wait(5.0)
            self._page_wake.clear()
            with self._lock:
                job = self._page_job
            if job is None:
                continue
            try:
                if self._run_pages(job):
                    with self._lock:
                        if self._page_job is job:
                            self._page_job = None
            except Exception as exc:  # noqa: BLE001 - the pages must never take the chat down
                self.error = f"pages: {type(exc).__name__}: {exc}"
                with self._lock:
                    if self._page_job is job:
                        self._page_job = None

    def _page_order(self, done: set[str]) -> list[str]:
        """The pages still to render: those asked for, then the one from the oldest save first
        (pages of one save in the order they were registered). A round ends when the picture moves
        on, and the next one always began with the same pages: in U1599A the later ones stood for
        42 game days (#1602)."""
        load_pages()
        with self._lock:
            want = [p for p in self._page_want if p in _PAGES and p not in done]
            rest = [p for p in _PAGES if p not in done and p not in want]
            return want + sorted(rest, key=lambda p: self._page_save.get(p, ""))

    def _run_pages(self, job) -> bool:
        """Render every page of ``job`` once, asked-for pages first, publishing each as it is
        done. False when a newer job took its place (the rest are rendered from that one). A page
        rendered while the observer moved to another save is dropped, never published: no page
        mixes two saves."""
        from . import heavy

        # #1553: the pages are a heavy job with its turn, handed on after each page
        with heavy.turn(f"{self.me or 'the tree'}'s tree pages"):
            return self._run_pages_in_turn(job)

    def _run_pages_in_turn(self, job) -> bool:
        from . import heavy

        ctx, base, pictured = job
        with self._lock:
            if self._page_round[0] != pictured or not self._page_order(self._page_round[1]):
                self._page_round = (pictured, set())
            done = self._page_round[1]
        began, times = time.time(), []
        while not self._stop.is_set():
            heavy.pause()
            order = self._page_order(done)
            if not order:
                break
            path = order[0]
            with self._lock:
                if self._page_job is not job:
                    return False
            if self._pictured() != pictured:
                return False
            started = time.time()
            secs = render_page(ctx, path, _PAGES[path], base | {INDEX, EVENTS})
            took = time.time() - started
            if self._pictured() != pictured:
                return False
            with self._lock:
                if self._page_job is not job:
                    return False
                self._publish_page(path, secs)
                self._page_save[path] = ctx.save_date
                if path in self._page_want:
                    self._page_want.remove(path)
            done.add(path)
            times.append((path, round(took, 2)))
            self.page_times = (self.page_times + [(path, round(took, 2))])[-400:]
        with self._lock:
            if self._page_job is job and self._last is not None:
                self._write_index()
        if times:
            slow = max(times, key=lambda t: t[1])
            self.last_pages = (ctx.save_date, round(time.time() - began, 1), len(times), *slow)
        return True

    def _publish_page(self, path: str, secs: list[Section]) -> None:
        """Under the lock: ``path``'s new files replace its old ones, in the texts, the hashes,
        the INDEX's list and on disk."""
        old = [sec.path for sec in self._page_secs.get(path, [])]
        new = {sec.path for sec in secs}
        hashes = self._state.setdefault("hashes", {})
        for rel in old:
            if rel not in new:
                self._texts.pop(rel, None)
                hashes.pop(rel, None)
                self._page_of.pop(rel, None)
                try:
                    (self.out / rel).unlink(missing_ok=True)
                except OSError:
                    pass
        for sec in secs:
            text = sec.text()
            digest = _hash(text)
            self._texts[sec.path] = text
            if digest != hashes.get(sec.path) or not (self.out / sec.path).exists():
                self._put(sec.path, text, digest)
            hashes[sec.path] = digest
            self._page_of[sec.path] = path
        self._page_secs[path] = secs
        if self._last is not None:
            src, built = self._last
            keep = [sec for sec in built if sec.path not in old and sec.path not in new]
            # the INDEX lists the pages in registration order, as a build renders them, not in
            # the order the worker finished them: a page done last must not move past the cut
            order = {page: i for i, page in enumerate(_PAGES)}
            base = [sec for sec in keep if sec.path not in self._page_of]
            pages = [sec for sec in keep + list(secs) if sec.path in self._page_of]
            pages.sort(key=lambda sec: order.get(self._page_of[sec.path], len(order)))
            self._last = (src, base + pages)

    def _write_index(self) -> int:
        src, built = self._last
        text = self._index(src, built, self._texts, self._state["hashes"])
        self._texts[INDEX] = text
        return int(self._put(INDEX, text))

    def _put(self, rel: str, text: str, digest: str | None = None) -> bool:
        """``write_atomic`` for one file of the tree. The file is read back first (and left
        alone when it already holds ``text``) only while this object does not know what it
        holds. Once it has written a file, or found it equal, it knows: the same text again is
        left alone while the file is there, and another text is written straight away. A log
        pass rewrites a dozen pages, and reading each one back first to find it different was
        most of what the writes cost (#928: 8 ms a file, the virus scanner reading it too,
        against under 1 ms for the write)."""
        digest = digest or _hash(text)
        known = self._on_disk.get(rel)
        path = self.out / rel
        if known == digest and path.exists():
            return False
        wrote = write_atomic(path, text, differs=known is not None)
        self._on_disk[rel] = digest
        return wrote

    def _changes(self, src: Sources, built: list[Section], first: bool) -> list[dict]:
        """Diff every section's facts against the last build and log the events that are new."""
        state = self._state
        found: list[tuple[str, str, str, str, str]] = []       # day, source, path, kind, text
        for sec in built:
            if not sec.ok:
                continue                    # its source is missing: keep what was known
            before = state["facts"].get(sec.path)
            if before is None:
                state["facts"][sec.path] = dict(sec.facts)      # the first reading is the baseline
                continue
            changed, kept = diff_facts(before, sec.facts, sec.tol)
            state["facts"][sec.path] = kept
            # A log fact is dated by the log's newest day (any country's line), not only the own
            # country's clock, which stops when its lines do.
            day = (max(src.log_date or "", src.log_date_any or "") or src.log_date
                   if sec.source == "log" else src.save_date or src.date)
            source = "log" if sec.source == "log" else "save"
            if len(changed) > FOLD_OVER:
                changed = changed[:FOLD_OVER] + [f"(+{len(changed) - FOLD_OVER} more changes in {sec.path})"]
            found += [(day, source, sec.path, "fact", text) for text in changed]
        seen = set(state["events"])
        for day, kind, sev, text in _events(src):
            key = f"{day}|{kind}|{text}"
            if key in seen:
                continue
            seen.add(key)
            state["events"].append(key)
            if not first:
                found.append((day, "log", EVENTS, kind, ("! " if sev == "critical" else "")
                              + _event_line(kind, text)))
        entries = []
        for day, source, path, kind, text in sorted(found, key=lambda f: f[0]):
            state["serial"] += 1
            entries.append({"n": state["serial"], "build": state["generation"], "date": day,
                            "src": source, "path": path, "kind": kind, "text": text})
        state["events"] = state["events"][-5000:]
        state["changes"] = (state["changes"] + entries)[-CHANGES_KEPT:]
        return entries

    def _changes_text(self, src: Sources) -> str:
        lines = ["# Changes", f"source: build (facts compared between builds; events from the log) | "
                 f"as of {src.date or 'unknown'} | file: {CHANGES}", "",
                 "Newest first. Each line: [source] file: what changed. 'new' and 'ended' are things "
                 "that began or stopped existing; 'a -> b' is a reading that moved. A save fact is "
                 "dated by its save, so it can be up to a month late; a log fact is dated by its day.", ""]
        last = None
        for entry in reversed(self._state["changes"]):
            head = f"## {entry['date'] or 'undated'} (build {entry['build']})"
            if head != last:
                lines.append(head)
                last = head
            lines.append(f"- [{entry['src']}] {entry['path']}: {entry['text']}")
        if not self._state["changes"]:
            lines.append("(nothing has changed since the first build)")
        return "\n".join(lines) + "\n"

    def _index(self, src: Sources, built: list[Section], texts: dict[str, str],
               hashes: dict[str, str], role: str | None = None) -> str:
        state = self._state
        cursor = state["cursors"].get(role or self.reader) or {}
        me, player = src.name(self.me), src.name(self.player)
        age = days_between(src.save_date, src.log_date) if src.save_date and src.log_date else None
        lines = [f"# World file: you play {me}; a person plays {player}" if self.person else
                 f"# World file: you play {me}; the other player, an LLM-run country, plays {player}",
                 f"build {state['generation']} | game date {src.date or 'unknown'}"]
        fresh = []
        if src.log_date:
            fresh.append(f"LOG sections are live to {src.log_date} (game.log, the mod writes daily or "
                         "weekly)")
        else:
            fresh.append("no live log lines yet")
        if src.save_date:
            fresh.append(f"SAVE sections are the autosave of {src.save_date}"
                         + (f", {age} days old" if age is not None and age >= 0 else "")
                         + (f", {-age} days newer than the last log line" if age is not None and age < 0
                            else "")
                         + " (the game saves on the 1st of each month)")
        else:
            fresh.append("no save read yet")
        if src.log_date_any and src.log_date_any != src.log_date:
            fresh.append(f"the game log as a whole runs to {src.log_date_any}")
        lines.append("Freshness: " + "; ".join(fresh) + ". As of: " + (src.date or "unknown")
                     + " (the newer of the two clocks; where they disagree, the newer is right). "
                     "Every number about another country is what your intel ledger shows (a range "
                     "or ???), never the true one.")
        now = next((s for s in built if s.path == "you/now.md"), None)
        if now is not None and now.ok:
            # The war lines get a block of their own (#371): cut at line 7, Now showed one war of
            # sixteen, ENG sat in the folded line after it and the capitulations after that.
            lines += ["", f"## Now (log {src.log_date})"] + [ln for ln in now.lines[1:8]
                                                              if ln.strip() and not _is_war_line(ln)]
        war = war_ledger.from_state(src.state, self.me, f"{WAR_TITLE} (log {src.log_date})")
        if war:
            lines += [""] + war
        found = [a.line() for a in getattr(src, "alerts", []) or [] if a.kind != "intel_problem"]
        found += [a for a in alerts(src) if a not in found]
        pending = getattr(src, "alerts_pending", False)
        if found or src.notes or pending:
            lines += ["", "## Alerts"] + [f"- {a}" for a in found[:12]]
            if pending:
                lines.append(f"- (what is new in the save of {src.save_date} is still being compared: "
                             "its alerts come in a moment)")
            lines += [f"- (reader problem) {note}" for note in src.notes[:4]]
        since = cursor.get("n", 0)
        new = [e for e in state["changes"] if e["n"] > since]
        lines += ["", "## Changed since you last looked"
                  + (f" (build {cursor['build']}, game date {cursor.get('date') or '?'})" if cursor else "")]
        if not cursor and not new:
            lines.append("- first look: nothing to compare with yet")
        elif not new:
            lines.append("- nothing")
        else:
            ranked, taken = [], {}
            for entry in sorted(new, key=lambda e: (_weight(e), -e["n"])):
                room = INDEX_PER_FILE * (3 if entry["path"] == EVENTS else 1)
                if taken.get(entry["path"], 0) < room and len(ranked) < INDEX_CHANGES:
                    taken[entry["path"]] = taken.get(entry["path"], 0) + 1
                    ranked.append(entry)
            for entry in sorted(ranked, key=lambda e: -e["n"]):
                text = entry["text"] if len(entry["text"]) < 260 else entry["text"][:257] + "..."
                where = "" if entry["path"] == EVENTS else f" ({entry['path']})"
                lines.append(f"- {entry['date']} [{entry['src']}] {text}{where}")
            if len(new) > len(ranked):
                lines.append(f"- (+{len(new) - len(ranked)} more in {CHANGES})")
        seen_hashes = cursor.get("hashes") or {}
        head = lines

        def compose(level: int, bare: bool = False) -> str:
            """The index with the Files rows at compaction ``level``: 0 full; 1 the domain pages'
            descriptions cut short; 2 the domain pages without one; 3 every description cut; 4 the
            domain pages as paths on one line. With every track's pages registered the full table
            alone ran past INDEX_CHARS and cut the countries and "how to look" off the end.
            ``bare``: without the date additions of #1492 (the heading's note, "save of", the
            age, a STALE mark a page has only by its save's date), the index the cap is
            measured on: the additions never add a line, so both have the same lines."""
            out = list(head)
            out += ["", "## Files (open one with look view=file id=<path>; * = changed since you "
                    "last looked" + ("" if bare else DATES_NOTE) + ")",
                    "path | what is in it | source, as of | ~tokens"]
            folded: list[str] = []
            for sec in built:
                if sec.path.startswith("countries/"):
                    continue
                mark = "*" if seen_hashes and seen_hashes.get(sec.path) != hashes.get(sec.path) else ""
                what, page = sec.what, sec.path in _PAGES
                if level >= 4 and page:
                    folded.append(f"{sec.path}{mark}")
                    continue
                if (level >= 1 and page) or level >= 3:
                    what = what if len(what) <= 40 else what[:37] + "..."
                asof = sec.asof or "not yet"
                # #1492: a page from an older save than the SAVE sections' (the Freshness line
                # above) names its save and age; one from the same save needs no words here
                behind = (not bare and bool(sec.save_of)
                          and sec.save_of not in (sec.asof, _src_save(src)))
                if behind:
                    asof += f", save of {sec.save_of}"
                age = days_between(page_asof(texts[sec.path]), src.date) if src.date else None
                if bare and sec.save_of:
                    age = _age_by_asof(sec.asof, src.date)
                if age is not None and age > STALE_DAYS:
                    asof += f" (STALE: {age} days old)"
                elif age is not None and age > OLD_DAYS and behind:
                    asof += f" ({age} days old)"
                if level >= 2 and page:
                    out.append(f"{sec.path}{mark} | {sec.source} {asof} | "
                               f"{tokens(len(texts[sec.path])):,}")
                    continue
                out.append(f"{sec.path}{mark} | {what} | {sec.source} {asof} | "
                           f"{tokens(len(texts[sec.path])):,}")
            out.append(f"{CHANGES} | every change between builds, newest first | build | "
                       f"{tokens(len(texts[CHANGES])):,}")
            if folded:
                out.append("more pages: " + " ".join(folded))
            out += tail
            return "\n".join(out) + "\n"

        tail: list[str] = []
        pages = [s for s in built if s.path.startswith("countries/")]
        if pages:
            total = sum(len(texts[s.path]) for s in pages)
            tail += ["", f"## Countries ({len(pages)} pages, countries/<TAG>.md, ~{tokens(total):,} tokens "
                      "in all; every country is one line in world/countries.md)"]
            by_tag = {s.path[len("countries/"):-3]: s for s in pages if "-" not in s.path[len("countries/"):]}
            watched = [t for t in src.watched() if t in by_tag]
            for tag in watched[:24]:
                sec = by_tag[tag]
                mark = "*" if seen_hashes and seen_hashes.get(sec.path) != hashes.get(sec.path) else ""
                note = src.other_label() if tag == self.player else ""
                tail.append(f"- {tag}{mark} {src.plain(tag)}{note}: {sec.what}")
            rest = [t for t in by_tag if t not in watched[:24] and t != self.me]
            if rest:
                tail.append("- others: " + " ".join(rest))
        tail += ["", "## How to look",
                  'Answer {"look": [{"view": "file", "id": "you/economy.md"}]} to open a file (a long '
                  'file comes in pages: id "you/army.md#2"); {"view": "file", "id": "GER"} opens a '
                  'country page; {"view": "find", "id": "Sudetenland"} searches every file for a word '
                  'and returns the lines; {"view": "changes"} is the change log. The older views '
                  "(divisions, odds, state id=..., public id=TAG, ...) still answer from the save."]
        tail[-1] = playset_text.fit(tail[-1])
        # #1492: the date additions do not count against INDEX_CHARS: the level and the cut are
        # chosen on the index without them, so it keeps the rows and the cut it had
        for level in range(5):
            bare = compose(level, bare=True)
            if len(bare) <= INDEX_CHARS:
                break
        text = compose(level)
        if len(bare) > INDEX_CHARS:
            note = f"\n(index cut at {INDEX_CHARS:,} characters)\n"
            kept = bare[:INDEX_CHARS - len(note)].rsplit("\n", 1)[0].count("\n") + 1
            text = "\n".join(text.split("\n")[:kept]) + note
        return text

    # -- reading it back -------------------------------------------------------------------

    def text(self) -> str | None:
        """The index, for the prompt; None before the first build."""
        self._admit()
        with self._lock:
            return self._texts.get(INDEX) or self._disk(INDEX)

    def game_today(self) -> str:
        """The newest game date this tree knows of: what the responder last told it
        (``today``), the newest LLMB line, the last build's date."""
        state_date = str((getattr(self, "_state", None) or {}).get("date") or "")
        return max(iso(getattr(self, "today", "") or ""), iso(self.log_date_any or ""),
                   iso(state_date))

    def _disk(self, path: str) -> str | None:
        try:
            return (self.out / path).read_text(encoding="utf-8")
        except OSError:
            return None

    def read_point(self) -> dict:
        """The cursor ``mark_read`` would set now. Take it when the prompt is built and pass it
        as ``at``, so changes filed while the turn runs stay unread."""
        self._admit()
        with self._lock:
            state = self._state
            return {"n": state["serial"], "build": state["generation"], "date": state.get("date", ""),
                    "hashes": dict(state.get("hashes") or {})}

    def mark_read(self, role: str | None = None, at: dict | None = None) -> None:
        """``role`` (``"chat"``, ``"plan"``; default the reader) has been given the index:
        "changed since you last looked" starts again from here (or from ``at``, a ``read_point``
        taken when the prompt was built) for that role. Track 3 calls it after each reply, one
        mark per role; the view never marks by itself."""
        self._admit()
        with self._lock:
            state = self._state
            state["cursors"][role or self.reader] = dict(at) if at is not None else self.read_point()
            if self._last is not None and (role or self.reader) == self.reader:
                self._write_index()
            if self.out.is_dir():
                self._put(STATE_FILE, json.dumps(state, ensure_ascii=False))

    def index_text(self, role: str | None = None) -> str:
        """INDEX.md as ``role`` would read it (its own "changed since you last looked"), at most
        INDEX_CHARS (6,000) characters; '' before the first build."""
        self._admit()
        with self._lock:
            if self._last is None:
                return self.text() or ""
            if (role or self.reader) == self.reader:
                return self._texts.get(INDEX) or ""
            src, built = self._last
            return self._index(src, built, self._texts, self._state["hashes"], role)

    def changes_since(self, role: str | None = None, limit: int = 60) -> str:
        """The change-log entries ``role`` has not been marked as having read, newest first, as
        Markdown lines ('' when nothing changed). Does not move the mark (``mark_read`` does)."""
        self._admit()
        with self._lock:
            cursor = self._state["cursors"].get(role or self.reader) or {}
            since = cursor.get("n", 0)
            new = [e for e in self._state["changes"] if e["n"] > since]
        if not new:
            return ""
        lines = [f"- {e['date']} [{e['src']}] {e['path']}: {e['text']}" for e in reversed(new[-limit:])]
        if len(new) > limit:
            lines.append(f"- (+{len(new) - limit} older in {CHANGES})")
        return "\n".join(lines)

    def on_new_save(self, save_path: Path | None = None, text: str | None = None) -> Report:
        """The game wrote a save: rebuild from it now (the readers notice the new file; with a
        session's observer and public reader passed in, nothing is parsed twice), then draw the
        maps (Track 6) when ``maps`` is on. ``text`` is accepted for callers that have it."""
        del save_path, text
        report = self.refresh()
        if self.maps:
            self._draw_maps()
        return report

    def on_log_lines(self, lines: list[str]) -> Report | None:
        """New game.log lines: keep the newest ``intelb`` line per target (folded into the
        ledger when it agrees, fog.reconcile), move the log clock, and rebuild the log sections
        (the save sections come from the cache). Returns None when nothing in them was LLMB."""
        from . import fog

        seen = False
        for line in lines:
            if "LLMB|" not in line:
                continue
            seen = True
            self._log_lines.append(line)
            parsed = fog.parse_intelb(line)
            if parsed is not None and parsed[0] == self.me:
                self._intelb[parsed[1]] = line
            m = re.search(r"\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})", line)
            if m:
                stamp = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
                self.log_date_any = max(self.log_date_any, stamp)
        del self._log_lines[:-LOG_KEPT]
        if seen:
            from . import event_steer

            event_steer.windows(self.me).feed(lines, self.index)     # the alerts' event windows
        return self.refresh() if seen else None

    def _draw_maps(self) -> None:
        try:
            from . import heavy, mapmodes
        except ImportError:
            return
        heavy.pause()                   # #1553: before the maps the turn goes to whoever waits
        world = getattr(self._observer, "world", None)
        path = getattr(world, "path", None)
        if path is None:
            return
        live = None
        try:
            live = self._front.snapshot() if self._front is not None else None
        except Exception:  # noqa: BLE001
            live = None
        try:
            control = getattr(live, "control", None) or {}
            live_ctl = {k: v.controller for k, v in control.items() if getattr(v, "source", "") != "save"}
            ring = None
            if self.run_dir is not None:
                from .map_snapshots import Ring

                ring = Ring(Path(self.run_dir))          # momentum's day-by-day control
            pc = mapmodes.parse_pc_lines([ln for ln in self._log_lines if "|pc|" in ln], tag=self.me)
            mapmodes.render_set(self.out, Path(path), self.me, layer=self.layer,
                                playset=getattr(self.index, "playset", None), ring=ring,
                                live_ctl=live_ctl or None, live_pc=pc or None,
                                live_date=getattr(live, "date", None))
        except Exception as exc:  # noqa: BLE001 - maps are extra; the index says why they are missing
            self.error = (self.error + "; " if self.error else "") + f"maps: {type(exc).__name__}: {exc}"

    def paths(self) -> list[str]:
        self._admit()
        with self._lock:
            built = set(self._texts)
        # Other writers put pages in the tree's folder too (the views/ pages of the production
        # ledger and the watch, #620): list them beside the tree's own, each once.
        try:
            disk = {str(p.relative_to(self.out)).replace("\\", "/") for p in self.out.rglob("*.md")}
        except OSError:
            disk = set()
        return sorted(built | disk)

    def _resolve(self, ident: str) -> str | None:
        paths = self.paths()
        want = ident.strip().replace("\\", "/")
        low = want.lower()
        for candidate in (want, want + ".md", f"countries/{want.upper()}.md"):
            if candidate in paths:
                return candidate
        for path in paths:
            if path.lower().rsplit("/", 1)[-1] in (low, low + ".md"):
                return path
        for tag, name in (self._names or {}).items():
            if name.lower() == low and f"countries/{tag}.md" in paths:
                return f"countries/{tag}.md"
        return None

    def file(self, ident: str | None) -> dict:
        ident, _, page = (ident or INDEX).partition("#")
        path = self._resolve(ident)
        if path is None:
            return {"error": f"no file {ident!r}", "files": [p for p in self.paths()
                                                           if not p.startswith("countries/")]}
        with self._lock:
            text = self._texts.get(path) or self._disk(path) or ""
            built_save = self._last[0].save_date if self._last is not None else ""
        if self.pages == "after" and path in self._page_of:
            made = page_asof(text)
            if built_save and made and made < built_save:
                self.want_page(path)          # #1492: opened while old, rendered next
        pages = paginate(text)
        try:
            number = max(1, min(len(pages), int(page or 1)))
        except ValueError:
            number = 1
        out = {"view": "file", "id": path, "text": pages[number - 1]}
        today = self.game_today()
        note = age_note(text, today) or picture_note(text, today)
        if note:
            out["stale"] = note
            out["text"] = note + "\n\n" + out["text"]
        if len(pages) > 1:
            out["page"] = f"{number} of {len(pages)}"
            if number < len(pages):
                out["next"] = f"{path}#{number + 1}"
        return out

    def find(self, needle: str | None, limit: int = 40) -> dict:
        needle = (needle or "").strip().lower()
        if len(needle) < 2:
            return {"error": "find needs id=<a word or phrase of two letters or more>"}
        hits, total = [], 0
        for path in self.paths():
            if path == CHANGES:
                continue
            with self._lock:
                text = self._texts.get(path) or self._disk(path) or ""
            for number, line in enumerate(text.splitlines(), 1):
                if needle in line.lower():
                    total += 1
                    if len(hits) < limit:
                        hits.append(f"{path}:{number}: {line.strip()[:300]}")
        return {"view": "find", "id": needle, "matches": total, "lines": hits}

    def lookup(self, view: str, ident: str | None) -> dict:
        """``lookup(view, id)`` as ``baked.ask_looking`` calls it."""
        view = (view or "").lower()
        if view in ("file", "section", "page"):
            return self.file(ident)
        if view == "index":
            return self.file(INDEX)
        if view == "changes":
            return self.file(CHANGES + (f"#{ident}" if ident and str(ident).isdigit() else ""))
        if view == "events":
            return self.file(EVENTS)
        if view == "find":
            return self.find(ident)
        if self.fallback is not None:
            out = self.fallback(view, ident)
            if isinstance(out, dict) and str(out.get("error", "")).startswith("unknown view"):
                # Name this tree's own views too, so a guess ("regions", "wars") is steered here.
                return {"error": f"unknown view {view!r}. The tree: file id=<path>, find id=<word>, "
                                 f"changes, events, index. The game: {out['error']}"}
            return out
        return {"error": f"unknown view {view!r}: file, find, changes, events, index"}

    # -- keeping it current ----------------------------------------------------------------

    def start(self, poll_seconds: float = 20.0) -> WorldFile:
        threading.Thread(target=self._run, args=(poll_seconds,), name="world-file", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._page_wake.set()
        for thread in (self._page_thread, self._alert_thread):
            if thread is not None and thread is not threading.current_thread():
                thread.join(10.0)

    def _run(self, poll_seconds: float) -> None:
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception as exc:  # noqa: BLE001 - the builder must never take the chat down
                self.error = f"{type(exc).__name__}: {exc}"
            self._stop.wait(poll_seconds)


def paginate(text: str, size: int = PAGE_CHARS) -> list[str]:
    """``text`` cut into pages of at most ``size`` characters, at line ends."""
    pages, page, used = [], [], 0
    for line in text.splitlines():
        if used + len(line) + 1 > size and page:
            pages.append("\n".join(page))
            page, used = [], 0
        page.append(line[:size])
        used += len(line) + 1
    if page or not pages:
        pages.append("\n".join(page))
    return pages


# --- command line -------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """``python -m hoi4_harness.world_file --tag SOV --player GER --out runs/x/world``"""
    import argparse

    parser = argparse.ArgumentParser(description="Write the world file for an LLM country.")
    parser.add_argument("--tag", required=True, help="the LLM's country")
    parser.add_argument("--player", required=True, help="the person's country")
    parser.add_argument("--out", required=True, help="folder to write the files into")
    parser.add_argument("--save-dir", help="the game's save folder (default: the user folder's)")
    parser.add_argument("--log", help="game.log (default: the user folder's)")
    parser.add_argument("--game-dir", help="the game's install folder, for names and the map")
    parser.add_argument("--watch", type=float, default=0, help="keep it current, polling every N seconds")
    args = parser.parse_args(argv)
    from . import paths

    user = paths.find_game_dir()
    save_dir = Path(args.save_dir) if args.save_dir else (user / "save games" if user else None)
    log_path = Path(args.log) if args.log else (user / "logs" / "game.log" if user else None)
    index = None
    started = time.time()
    if args.game_dir:
        from .config import HarnessConfig

        index = HarnessConfig(game_dir=Path(args.game_dir), country=args.tag.upper()).build_index()
    world = WorldFile(Path(args.out), args.tag, args.player, save_dir=save_dir, log_path=log_path,
                      game_dir=Path(args.game_dir) if args.game_dir else None, index=index)
    print(f"playset index: {time.time() - started:.1f}s", flush=True)
    print(world.refresh().line(), flush=True)
    if world.error:
        print(f"notes: {world.error}", flush=True)
    while args.watch:
        try:
            time.sleep(args.watch)
            report = world.refresh()
            if report.written:
                print(report.line(), flush=True)
        except KeyboardInterrupt:
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
