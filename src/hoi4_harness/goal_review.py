"""The model's own goal reviews (#510).

The model sets its goals before the game (baked.set_goals, #467) and may change them in any
planning turn. Whether and when it looks at them again is its own call: it schedules a review with
the ``schedule_goal_review`` tool, after a game date, every N game months, or once a condition
holds (the add_rule vocabulary, judged by live_rules while the game runs), or starts one at once.
The harness schedules none itself. When one comes due the responder wakes a planning turn with
what the model asked for (its goals, its earlier reasoning, the situation, its focus tree and its
own note), and the turn keeps, changes or drops the goals.

What is scheduled and every review's outcome are kept in ``<run_dir>/goal_reviews.json``; the
responder also writes each one to timeline.jsonl and decisions.jsonl, which the debrief reads.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .actions.registry import ToolSpec

REVIEWS_FILE = "goal_reviews.json"
#: The id the live-rule judge holds a conditional review under (never a plan rule's id).
RULE_PREFIX = "goal_review__"
#: Reviews scheduled at once, and the outcomes a review turn shows (newest last).
MAX_REVIEWS = 12
HISTORY_SHOWN = 8
NOTE_CHARS = 600
DECISIONS = ("keep", "change", "drop")
_ID = re.compile(r"^[A-Za-z0-9_]{1,40}$")

SCHEDULE = ToolSpec(
    "schedule_goal_review",
    "Schedule a review of your goals: the harness wakes you for it after a game date (after), "
    "every N game months (every_months) or once a condition holds (when: the conditions of "
    "add_rule, see reference/conditions.md; it needs the live channel). now: true starts one at "
    "once. Give exactly one of the four. The review turn shows you your goals, your reasoning when "
    "you set them and at earlier reviews, the situation, your focus tree and this note; you then "
    "keep, change or drop the goals and may schedule the next one. An after or when review runs "
    "once; an every_months review repeats until you drop it. A review with the same id replaces "
    "the earlier one. Nothing reviews your goals unless you schedule it: the harness schedules no "
    "review of its own.",
    {"type": "object",
     "properties": {"id": {"type": "string", "pattern": "^[A-Za-z0-9_]{1,40}$",
                           "description": "letters, digits and _, up to 40"},
                    "note": {"type": "string",
                             "description": "What you want to look at then; shown to you at the review."},
                    "after": {"type": "string", "description": "A game date YYYY.M.D."},
                    "every_months": {"type": "integer", "minimum": 1, "maximum": 60},
                    "when": {"type": ["object", "array"],
                             "description": "A condition, as in add_rule."},
                    "now": {"type": "boolean"}},
     "required": ["id", "note"], "additionalProperties": False})
DROP = ToolSpec(
    "drop_goal_review", "Cancel a goal review you scheduled, by id.",
    {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"],
     "additionalProperties": False})
SPECS = (SCHEDULE, DROP)
NAMES = tuple(s.name for s in SPECS)


def parse_date(text) -> tuple[int, int, int] | None:
    """``(y, m, d)`` of a game date ("1939.9.1", "1939-09-01", "1939.9.1.12"), or None."""
    parts = re.findall(r"\d+", str(text or ""))
    if len(parts) < 3:
        return None
    y, m, d = (int(p) for p in parts[:3])
    if not (1 <= m <= 12 and 1 <= d <= 31):
        return None
    return y, m, d


def fmt(day: tuple[int, int, int] | None) -> str:
    return f"{day[0]}.{day[1]}.{day[2]}" if day else "?"


def add_months(day: tuple[int, int, int], n: int) -> tuple[int, int, int]:
    """``day`` moved on ``n`` months; the day of the month kept, cut to 28 (HOI4 has no leap day)."""
    y, m, d = day
    m0 = m - 1 + n
    return y + m0 // 12, m0 % 12 + 1, min(d, 28)


def record(run_dir: Path | None, tag: str, date, what: str, **fields) -> None:
    """One row in ``<run_dir>/decisions.jsonl`` (the shape decisions.Desk.record writes), kind
    ``goals``."""
    if run_dir is None:
        return
    from .decisions import LOG_FILE

    row = {"t": round(time.time(), 1), "date": date, "tag": tag, "kind": "goals", "what": what,
           **fields}
    try:
        with (Path(run_dir) / LOG_FILE).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, default=str) + "\n")
    except OSError:
        pass


class Reviews:
    """The reviews the model scheduled, and the outcomes of those that ran."""

    def __init__(self, run_dir: Path | None, log: Callable[[str], None] | None = None):
        self.run_dir = Path(run_dir) if run_dir else None
        self._log = log or (lambda message: None)
        self._lock = threading.RLock()
        self.scheduled: dict[str, dict] = {}
        self.history: list[dict] = []
        self._load()

    # --- storage -------------------------------------------------------------------------------

    def _path(self) -> Path | None:
        return self.run_dir / REVIEWS_FILE if self.run_dir else None

    def _load(self) -> None:
        path = self._path()
        if path is None or not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self.scheduled = {str(k): dict(v) for k, v in (raw.get("scheduled") or {}).items()
                          if isinstance(v, dict)}
        self.history = [h for h in raw.get("history") or [] if isinstance(h, dict)]

    def save(self) -> None:
        path = self._path()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps({"scheduled": self.scheduled, "history": self.history},
                                      indent=1, default=str), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass

    # --- the model's tool ----------------------------------------------------------------------

    def schedule(self, args: dict, today,
                 check_when: Callable[[object], str | None]) -> tuple[bool, str, dict]:
        """``(ok, text, review)``. ``check_when(cond)``: why the condition cannot be judged, or
        None. The review is stored only when ``ok``; a ``now`` review is not stored (the caller
        runs it)."""
        rid = str(args.get("id") or "")
        if not _ID.match(rid):
            return False, f"id {rid!r}: letters, digits and _, up to 40", {}
        note = str(args.get("note") or "").strip()[:NOTE_CHARS]
        kinds = [k for k in ("after", "every_months", "when") if args.get(k) not in (None, "", [], {})]
        if args.get("now"):
            kinds.append("now")
        if len(kinds) != 1:
            return False, ("give exactly one of after, every_months, when or now"
                           + (f" (got {', '.join(kinds)})" if kinds else "")), {}
        kind = kinds[0]
        day = parse_date(today)
        review = {"id": rid, "note": note, "set_on": fmt(day) if day else None}
        if kind == "now":
            with self._lock:            # the same id replaces the earlier review
                if self.scheduled.pop(rid, None) is not None:
                    self.save()
            return True, f"goal review {rid} starts now: a planning turn for it follows this turn.", \
                {**review, "trigger": "now"}
        if kind == "after":
            at = parse_date(args["after"])
            if at is None:
                return False, f"after: {args['after']!r} is not a date like 1939.9.1", {}
            review.update(trigger="after", after=fmt(at), due=fmt(at))
            when_text = f"once the game date is past {fmt(at)}" + (
                " (already past: it comes due at once)" if day and at <= day else "")
        elif kind == "every_months":
            try:
                n = int(args["every_months"])
            except (TypeError, ValueError):
                return False, "every_months: a whole number of game months, 1 to 60", {}
            if not 1 <= n <= 60:
                return False, "every_months: a whole number of game months, 1 to 60", {}
            if day is None:
                return False, "every_months: the game date is not known yet; use after", {}
            due = add_months(day, n)
            review.update(trigger="every_months", every_months=n, due=fmt(due))
            when_text = f"every {n} game month(s), first on {fmt(due)}"
        else:
            why = check_when(args["when"])
            if why:
                return False, f"when: {why}", {}
            review.update(trigger="when", when=args["when"])
            when_text = f"once {json.dumps(args['when'])} holds (checked by the harness while the game runs)"
        with self._lock:
            if rid not in self.scheduled and len(self.scheduled) >= MAX_REVIEWS:
                return False, (f"{MAX_REVIEWS} reviews are scheduled already: drop one first "
                               f"({', '.join(sorted(self.scheduled))})"), {}
            replaced = rid in self.scheduled
            self.scheduled[rid] = review
            self.save()
        return True, (f"goal review {rid} scheduled{' (replaces the earlier one)' if replaced else ''}: "
                      f"{when_text}."), review

    def restore(self, review: dict) -> None:
        """Put back a review whose turn did not finish (the caller decides it may)."""
        with self._lock:
            self.scheduled.setdefault(str(review["id"]), dict(review))
            self.save()

    def drop(self, rid: str) -> dict | None:
        with self._lock:
            review = self.scheduled.pop(str(rid), None)
            if review is not None:
                self.save()
            return review

    # --- coming due --------------------------------------------------------------------------

    def due(self, today) -> list[dict]:
        """The date reviews due on ``today``: an ``after`` one leaves the schedule, an
        ``every_months`` one moves to its next date after ``today``."""
        day = parse_date(today)
        if day is None:
            return []
        out = []
        with self._lock:
            for rid, review in list(self.scheduled.items()):
                at = parse_date(review.get("due"))
                if review.get("trigger") not in ("after", "every_months") or at is None or at > day:
                    continue
                out.append({**review, "due_on": fmt(day)})
                if review["trigger"] == "after":
                    del self.scheduled[rid]
                else:
                    n = int(review.get("every_months") or 1)
                    nxt = add_months(at, n)
                    while nxt <= day:
                        nxt = add_months(nxt, n)
                    self.scheduled[rid] = {**review, "due": fmt(nxt)}
            if out:
                self.save()
        return out

    def conditional(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.scheduled.values() if r.get("trigger") == "when"]

    def fired(self, rid: str, today) -> dict | None:
        """A ``when`` review whose condition held: it leaves the schedule (it runs once)."""
        with self._lock:
            review = self.scheduled.get(str(rid))
            if review is None or review.get("trigger") != "when":
                return None
            del self.scheduled[str(rid)]
            self.save()
        day = parse_date(today)
        return {**review, "due_on": fmt(day) if day else None}

    # --- outcomes ------------------------------------------------------------------------------

    def add_outcome(self, entry: dict) -> None:
        with self._lock:
            self.history.append(dict(entry))
            self.save()

    @staticmethod
    def describe(review: dict) -> str:
        trigger = review.get("trigger")
        if trigger == "after":
            when = f"after {review.get('after')}"
        elif trigger == "every_months":
            when = f"every {review.get('every_months')} game month(s), next {review.get('due')}"
        elif trigger == "when":
            when = f"when {json.dumps(review.get('when'))}"
        else:
            when = "now"
        return f"{review.get('id')} ({when}; set {review.get('set_on') or '?'})"

    def scheduled_text(self) -> str:
        with self._lock:
            items = list(self.scheduled.values())
        return "\n".join(f"- {self.describe(r)}: {r.get('note') or '(no note)'}" for r in items) \
            or "(none)"

    def history_text(self) -> str:
        with self._lock:
            items = self.history[-HISTORY_SHOWN:]
        lines = []
        for h in items:
            goals = "; ".join(h.get("goals") or []) or "(none)"
            lines.append(f"- {h.get('date') or '?'} ({h.get('source') or 'review'}): "
                         f"{h.get('decision') or '?'}. Goals then: {goals}. "
                         f"Why: {h.get('why') or '(not given)'}")
        return "\n".join(lines) or "(none)"
