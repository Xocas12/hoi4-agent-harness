"""The watch list (#496): what the model keeps fresh without asking, and how often.

The mod already keeps the map (a ``ctl`` line per flip), the fronts (``div`` lines every telemetry
tick) and the top bar (the ``state`` line every tick) in the log. The watch list adds what the model
wants on top: any subject ``look view=now`` takes (a state, several states, a country, ``front``,
``map``, ``me``), with facets and a cadence in game hours. The responder runs what is due through
the live sight query (world_sight) and writes the answers, each with its as-of, to
``views/watch.md`` in the tree.

The list is the model's to edit (the ``watch`` tool: add, remove, list) and lives in the run folder
(``watch.json``), so it survives a restart. Two defaults, which the model may remove: the front and
its own top bar, daily.

Budget, per country and game day, told to the model in every answer of the tool: at most
:data:`POSTS_PER_DAY` posts and about :data:`LINES_PER_DAY` log lines (the estimate per post is
:func:`lines_per_post`). An entry that would go over is refused with the numbers. At run time at
most :data:`PER_TICK` due entries run per responder tick, so a backlog never blocks a tick.
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

WATCH_FILE = "watch.json"
VIEW_FILE = "views/watch.md"
POSTS_PER_DAY = 24
LINES_PER_DAY = 3000
#: Most due entries one tick runs (each is one post, about a quarter second).
PER_TICK = 2
MIN_HOURS = 1
MAX_HOURS = 24 * 30
MAX_ENTRIES = 16
#: A look that did not run live is tried again this many game hours later.
RETRY_HOURS = 6
_ID = re.compile(r"^[a-z0-9_-]{1,32}$")
_STAMP = re.compile(r"(\d{4})[.-](\d{1,2})[.-](\d{1,2})(?:[.-](\d{1,2}))?")
_MONTH_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


def game_hour(date) -> int | None:
    """Hours since 1936-01-01 of a game date (``1943.11.07.14``, ``1943-11-07``)."""
    m = _STAMP.search(str(date or ""))
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    h = int(m.group(4) or 0)
    days = (y - 1936) * 365 + sum(_MONTH_DAYS[:mo - 1]) + d - 1
    return days * 24 + h


_LOG_HOUR = re.compile(rb"(?m)^\[[^\]\n]*\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})\.(\d{1,2})\]")


def log_hour(path, tail: int = 256 * 1024) -> int | None:
    """The game hour of game.log's newest stamped line (``[12:00:01][1943.11.7.14]``), None
    without one. The cadence is counted in these hours, so it holds below a day."""
    try:
        with Path(path).open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - tail))
            data = handle.read()
    except (OSError, TypeError, ValueError):
        return None
    stamps = _LOG_HOUR.findall(data)
    if not stamps:
        return None
    return game_hour(".".join(x.decode() for x in stamps[-1]))


#: Log lines one post writes (header, answer, ack), by what the subject resolves to.
LINES = {"map": 1085, "front": 60, "country": 8}


def cost(kind: str, target=None) -> tuple[int, int]:
    """``(posts, lines)`` of one look at a subject that LiveSight.resolve made ``(kind, target)``:
    a states look is one post per 8 states and about 2 lines plus 1 per state."""
    if kind == "states":
        n = max(1, len(target or ()))
        return -(-n // 8), 2 + n
    if kind == "list":         # #618: the states, then one post per country
        states, countries = target["states"], len(target["countries"])
        posts, lines = cost("states", states) if states else (0, 0)
        return posts + countries, lines + countries * LINES["country"]
    if kind == "coast":        # front, country, and up to 40 coastal states (#577)
        return 7, LINES["front"] + LINES["country"] + 12 + 40
    return 1, LINES.get(kind, LINES["map"])


def _guess(subject: str) -> tuple[str, object]:
    """``(kind, target)`` without the live sight's resolve (a list loaded before it is there)."""
    s = re.sub(r"^(?:the|my|our)\s+", "", str(subject).strip(), flags=re.I).lower()
    if s in ("map", "world", "control"):
        return "map", None
    if s in ("", "front", "fronts", "divisions", "division", "units"):
        return "front", None
    from .world_sight import OWN_WORDS

    if s in OWN_WORDS or re.fullmatch(r"(?:country\s+)?[a-z][a-z0-9]{2}", s):
        return "country", None
    return "states", [p for p in re.split(r"[,;]", s) if p.strip()]


def lines_per_post(subject: str) -> int:
    """About how many log lines one post of ``subject`` writes, without resolving it."""
    return cost(*_guess(subject))[1]


@dataclass
class Entry:
    id: str
    subject: str
    every_hours: int
    facets: list[str] = field(default_factory=list)
    last_hour: int | None = None
    last_as_of: str | None = None
    #: Posts and log lines of one look, from what the subject resolved to when it was added.
    posts: int = 1
    lines: int = 0

    def __post_init__(self) -> None:
        if not self.lines:
            self.posts, self.lines = cost(*_guess(self.subject))

    def posts_per_day(self) -> float:
        return self.posts * 24.0 / self.every_hours

    def lines_per_day(self) -> float:
        return self.lines * 24.0 / self.every_hours


def _entry(row) -> Entry | None:
    """One row of watch.json, or None when it is not a well-formed entry (dropped, never a crash
    of the tick that reads it)."""
    if not isinstance(row, dict):
        return None

    def whole(value, low, high, none_ok=False):
        if value is None and none_ok:
            return True
        return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high

    if not (isinstance(row.get("id"), str) and _ID.match(row["id"])
            and isinstance(row.get("subject"), str) and row["subject"].strip()
            and whole(row.get("every_hours"), MIN_HOURS, MAX_HOURS)
            and whole(row.get("last_hour"), -10**9, 10**9, none_ok=True)
            and whole(row.get("posts", 1), 1, 1000) and whole(row.get("lines", 0), 0, 10**6)):
        return None
    facets = row.get("facets") or []
    if not isinstance(facets, list):
        return None
    as_of = row.get("last_as_of")
    return Entry(row["id"], row["subject"], row["every_hours"], [str(f) for f in facets],
                 row.get("last_hour"), str(as_of) if as_of is not None else None,
                 row.get("posts", 1), row.get("lines", 0))


DEFAULTS = (Entry("front", "front", 24), Entry("top", "me", 24))


class WatchList:
    """``runs/<tag>/watch.json``: the entries, written on every change."""

    def __init__(self, run_dir: Path, resolve=None):
        self.path = Path(run_dir) / WATCH_FILE
        #: world_sight.LiveSight.resolve, to refuse a subject the query cannot take.
        self.resolve = resolve
        self.entries: dict[str, Entry] = {}
        self.answers: dict[str, dict] = {}
        #: The last look that did not run live, per id, shown next to the last good answer.
        self.misses: dict[str, dict] = {}
        #: The tool thread edits the list while the watch thread records answers.
        self.lock = threading.RLock()
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = None
        if not isinstance(raw, dict) or not isinstance(raw.get("entries"), list):
            self.entries = {e.id: Entry(**asdict(e)) for e in DEFAULTS}
            return
        for row in raw["entries"][:MAX_ENTRIES]:
            entry = _entry(row)
            if entry is not None:
                self.entries[entry.id] = entry

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"entries": [asdict(e) for e in self.entries.values()]}, indent=1),
                       encoding="utf-8")
        os.replace(tmp, self.path)

    def use(self) -> tuple[float, float]:
        posts = sum(e.posts_per_day() for e in self.entries.values())
        lines = sum(e.lines_per_day() for e in self.entries.values())
        return round(posts, 1), round(lines)

    def budget_text(self) -> str:
        posts, lines = self.use()
        return (f"budget per game day: {posts:g} of {POSTS_PER_DAY} posts, about {lines:g} of "
                f"{LINES_PER_DAY} log lines")

    def _add(self, subject: str, every_hours: int = 24, facets=None, ident: str | None = None) -> str:
        subject = str(subject or "").strip()
        if not subject:
            raise ValueError("a watch needs a subject (what look view=now id= takes)")
        try:
            every = int(every_hours)
        except (TypeError, ValueError):
            raise ValueError("every_hours must be a whole number of game hours") from None
        if not MIN_HOURS <= every <= MAX_HOURS:
            raise ValueError(f"every_hours must be {MIN_HOURS}..{MAX_HOURS}")
        kind, target = _guess(subject)
        if self.resolve is not None:
            kind, target, error = self.resolve(subject)
            if not error and kind == "list" and target["unknown"]:
                # a watch is kept: a typo in it is refused, not reported on every look (#618)
                error = f"not a state, province or country: {', '.join(target['unknown'])}"
            if error:
                raise ValueError(error)
            from .world_sight import FACETS

            unknown = [f for f in facets or () if kind in FACETS
                       and str(f).strip().lower() not in FACETS[kind]]
            if unknown:
                raise ValueError(f"facet(s) {', '.join(map(str, unknown))} are not answered for a "
                                 f"{kind} look; the live facets: {', '.join(FACETS[kind])}")
            if kind == "screen":
                raise ValueError(f"{subject!r} is not reached by the live query yet; its screen is in "
                                 "the tree (views/) as of the newest save")
        ident = str(ident or re.sub(r"[^a-z0-9_-]+", "_", subject.lower()).strip("_")[:32] or "watch")
        if not _ID.match(ident):
            raise ValueError("id: 1-32 of a-z, 0-9, _ and -")
        posts_one, lines_one = cost(kind, target)
        entry = Entry(ident, subject, every, [str(f) for f in facets or ()],
                      posts=posts_one, lines=lines_one)
        old = self.entries.get(ident)
        if old is None and len(self.entries) >= MAX_ENTRIES:
            raise ValueError(f"at most {MAX_ENTRIES} watches; remove one first")
        trial = dict(self.entries)
        trial[ident] = entry
        posts = sum(e.posts_per_day() for e in trial.values())
        lines = sum(e.lines_per_day() for e in trial.values())
        if posts > POSTS_PER_DAY or lines > LINES_PER_DAY:
            raise ValueError(f"over budget: this would be {posts:.1f} posts and about {lines:.0f} lines "
                             f"a game day (budget {POSTS_PER_DAY} and {LINES_PER_DAY}); watch it less "
                             "often or remove another")
        before = self.entries
        self.entries = trial
        try:
            self._save()
        except OSError:
            self.entries = before            # not on disk, so not on the list either
            raise
        self.answers.pop(ident, None)        # a replaced entry's old answer is not this one's
        self.misses.pop(ident, None)
        return ident

    def _remove(self, ident: str) -> bool:
        gone = self.entries.pop(str(ident), None) is not None
        self.answers.pop(str(ident), None)
        self.misses.pop(str(ident), None)
        if gone:
            self._save()
        return gone

    def _due(self, hour: int | None) -> list[Entry]:
        if hour is None:
            return []
        out = [e for e in self.entries.values()
               if e.last_hour is None or hour - e.last_hour >= e.every_hours or hour < e.last_hour]
        out.sort(key=lambda e: (e.last_hour is not None, e.last_hour or 0))
        return out[:PER_TICK]

    def _record(self, entry: Entry, hour: int, answer: dict) -> None:
        entry.last_hour = hour
        entry.last_as_of = str(answer.get("as_of") or "")
        self.answers[entry.id] = answer
        self.misses.pop(entry.id, None)
        self._save()

    def _listing(self) -> str:
        rows = [f"- {e.id}: {e.subject}" + (f" [{', '.join(e.facets)}]" if e.facets else "")
                + f", every {e.every_hours} game hours"
                + (f", last {e.last_as_of}" if e.last_as_of else ", not looked at yet")
                for e in self.entries.values()]
        return "\n".join(["Watching:" if rows else "Watching nothing.", *rows, self.budget_text()])

    def _page(self) -> str:
        """``views/watch.md``: every entry's latest answer, with its as-of."""
        out = ["# Watch list (live looks on a cadence)", "",
               "Edit it with the watch tool. " + self.budget_text() + ".", ""]
        for e in self.entries.values():
            out.append(f"## {e.id}: {e.subject} (every {e.every_hours} game hours)")
            answer = self.answers.get(e.id)
            miss = self.misses.get(e.id)
            if miss is not None:
                out.append("last try did not run live: "
                           + str(miss.get("error") or miss.get("why") or "no answer")
                           + "; tried again later" + (", the last live answer is below" if answer else ""))
            if answer is None:
                out += ["not looked at yet", ""]
                continue
            out.append(f"as of {answer.get('as_of', 'unknown')}")
            out.append("```json")
            out.append(json.dumps({k: v for k, v in answer.items() if k not in ("as_of", "source")},
                                  ensure_ascii=False, indent=1, default=str)[:6000])
            out += ["```", ""]
        return "\n".join(out)

    # the public calls, each under the lock

    def save(self) -> None:
        with self.lock:
            self._save()

    def add(self, subject: str, every_hours: int = 24, facets=None, ident: str | None = None) -> str:
        with self.lock:
            return self._add(subject, every_hours, facets, ident)

    def remove(self, ident: str) -> bool:
        with self.lock:
            return self._remove(ident)

    def due(self, hour: int | None) -> list[Entry]:
        with self.lock:
            return self._due(hour)

    def record(self, entry: Entry, hour: int, answer: dict) -> None:
        with self.lock:
            if self.entries.get(entry.id) is entry:     # not removed or replaced meanwhile
                self._record(entry, hour, answer)

    def miss(self, entry: Entry, hour: int, answer: dict) -> None:
        """The look did not run live: try again in :data:`RETRY_HOURS` (or the cadence)."""
        with self.lock:
            if self.entries.get(entry.id) is entry:
                entry.last_hour = hour - entry.every_hours + min(RETRY_HOURS, entry.every_hours)
                self.misses[entry.id] = answer
                self._save()

    def listing(self) -> str:
        with self.lock:
            return self._listing()

    def page(self) -> str:
        with self.lock:
            return self._page()
