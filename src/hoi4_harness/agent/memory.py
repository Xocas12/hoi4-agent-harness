"""Campaign memory: what the agent knows that is not in the current snapshot.

Two layers, both bounded:

* a **journal** of dated lines the model wrote itself via the ``note`` action --
  intent, plans, tripwires;
* a **rolling digest** of recent turns, so the conversation itself can be reset
  every turn without the agent losing the thread.

Resetting the conversation every turn is the point. Keeping a 200-turn
transcript in context is both expensive and worse: old briefs contradict the
current one, and the model re-litigates settled decisions.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class JournalEntry:
    date: str
    turn: int
    text: str


#: Arguments that name WHAT an action is about, for telling two calls of it apart. A call's other
#: arguments (a level, a reason) do not make it a different attempt.
_KEY_ARGS = ("target", "tag", "country", "enemy", "id", "kind", "law", "decision_id", "focus_id",
             "technology", "state", "army", "directive", "advisor", "equipment", "building")
#: Results that did not do what was asked. "unverified" counts: an action sent again and again
#: while nothing shows it working is the pattern the 11-22 and 11-27 campaigns repeated.
FAILED_KINDS = frozenset({"rejected", "unverified", "not_executed", "invalid_args", "unsupported",
                          "invalid_action"})
#: A failure not repeated for this many game days leaves the summary: by then what refused it
#: has usually changed (11-28: "war_economy costs 150, 8.7 held" stayed after the AI took it).
FAILURE_EXPIRY_DAYS = 180


#: The economy and army levers a front-heavy model forgets (11-29 meta review of three runs: 87
#: front calls against 30 production, 12 template and 0 research or design calls). A lever not
#: pulled for LEVER_IDLE_DAYS is named in the memory block, so leaving it to the game's AI is a
#: choice rather than an oversight.
LEVERS: dict[str, tuple[str, ...]] = {
    "production": ("set_production", "add_production_line", "change_production_equipment",
                   "steer_production"),
    "construction": ("queue_construction", "queue_province_building"),
    "division templates": ("design_division_template",),
    "equipment designs": ("design_equipment",),
    "research": ("start_research", "steer_research"),
    "laws and advisors": ("change_law", "hire_advisor", "fire_advisor", "set_occupation_law",
                          "steer_spending"),
}
LEVER_IDLE_DAYS = 90


def _day_number(date: str) -> int | None:
    try:
        y, m, d = (int(x) for x in str(date)[:10].split("-"))
    except ValueError:
        return None
    return y * 372 + m * 31 + d


@dataclass
class Failure:
    action: str
    key: str
    kind: str
    count: int
    first: str
    last: str
    reason: str


def attempt_key(name: str, arguments: dict) -> str:
    parts = [f"{k}={arguments[k]}" for k in _KEY_ARGS if arguments.get(k) not in (None, "")]
    return " ".join(parts)


@dataclass
class Memory:
    max_journal: int = 12
    max_digest: int = 6
    journal: list[JournalEntry] = field(default_factory=list)
    digest: list[str] = field(default_factory=list)
    #: The briefing agent's orientation (briefing.context_block), shown above the journal and
    #: below the standing objective. Pinned: neither trimmed nor reset (#165).
    briefing: str = ""
    #: Attempts that did not work, by (action, what it was about): how often, since when, the last
    #: reason. Shown from the second time (epic #183, workstream 4): the 11-22 and 11-27 campaigns
    #: re-sent the same refused declaration four times and an unverified steer thirteen.
    failures: dict = field(default_factory=dict)
    max_failures: int = 8
    #: Lever -> the last date an action of it worked; and the first and latest turn dates.
    lever_last: dict = field(default_factory=dict)
    first_date: str = ""
    last_date: str = ""

    def note(self, date: str, turn: int, text: str) -> None:
        text = text.strip()
        if len(text) > 600:                       # kept, trimmed: a long note used to be rejected
            text = text[:597].rstrip() + "..."
        self.journal.append(JournalEntry(date=date, turn=turn, text=text))
        del self.journal[: max(0, len(self.journal) - self.max_journal)]

    def expire_failures(self, date: str) -> None:
        now = _day_number(date)
        if now is None:
            return
        for key, f in list(self.failures.items()):
            last = _day_number(f.last)
            if last is not None and now - last > FAILURE_EXPIRY_DAYS:
                del self.failures[key]

    def record_turn(self, date: str, actions: list[str]) -> None:
        self.expire_failures(date)
        if not self.first_date:
            self.first_date = date
        self.last_date = date
        summary = ", ".join(actions) if actions else "no action"
        self.digest.append(f"{date}: {summary}")
        del self.digest[: max(0, len(self.digest) - self.max_digest)]

    def record_result(self, date: str, name: str, arguments: dict, ok: bool, kind: str | None,
                      message: str) -> None:
        """Count a failed attempt, or clear the record of one that has now worked."""
        key = (name, attempt_key(name, arguments or {}))
        if ok:
            self.failures.pop(key, None)
            for lever, names in LEVERS.items():
                if name in names:
                    self.lever_last[lever] = date
            return
        if (kind or "rejected") not in FAILED_KINDS:
            return
        reason = " ".join(str(message or "").split())
        if len(reason) > 160:
            reason = reason[:157].rstrip() + "..."
        old = self.failures.get(key)
        if old is None:
            self.failures[key] = Failure(name, key[1], kind or "rejected", 1, date, date, reason)
        else:
            old.count, old.last, old.kind, old.reason = old.count + 1, date, kind or old.kind, reason
        if len(self.failures) > self.max_failures * 3:
            keep = sorted(self.failures.items(), key=lambda kv: kv[1].last)[-self.max_failures * 3:]
            self.failures = dict(keep)

    def repeats_block(self) -> str:
        repeated = sorted((f for f in self.failures.values() if f.count >= 2),
                          key=lambda f: (-f.count, f.action))[: self.max_failures]
        if not repeated:
            return ""
        lines = [f"- {f.action}{' ' + f.key if f.key else ''}: {f.count} times since {f.first}, "
                 f"each {f.kind} (last {f.last}: {f.reason})" for f in repeated]
        return ("Tried and did not work (do not send these again unless something has changed; "
                "the reason says what):\n" + "\n".join(lines))

    def levers_block(self, offered=None) -> str:
        """The levers not pulled for LEVER_IDLE_DAYS (or never), among those offered this run."""
        start, now = _day_number(self.first_date), _day_number(self.last_date)
        if start is None or now is None or now - start < LEVER_IDLE_DAYS:
            return ""
        idle = []
        for lever, names in LEVERS.items():
            if offered is not None and not any(n in offered for n in names):
                continue
            last = _day_number(self.lever_last.get(lever, ""))
            if last is None:
                idle.append(f"{lever} never")
            elif now - last >= LEVER_IDLE_DAYS:
                idle.append(f"{lever} not for {now - last} days")
        if not idle:
            return ""
        return ("Levers you have not pulled: " + "; ".join(idle) + ". The game's AI runs them "
                "meanwhile. If that is your choice, fine; if not, check them against the war you "
                "are in (templates and designs for the enemy you face, production for the "
                "equipment gap, research for the next two years).")

    def context_block(self, offered=None) -> str:
        """Compact memory text for the prompt. Empty string when there is nothing."""
        parts: list[str] = []
        if self.briefing:
            parts.append(self.briefing)
        if self.journal:
            parts.append(
                "Standing plan (your own notes):\n"
                + "\n".join(f"- [{e.date}] {e.text}" for e in self.journal)
            )
        if self.digest:
            parts.append("Recent turns:\n" + "\n".join(f"- {d}" for d in self.digest))
        repeats = self.repeats_block()
        if repeats:
            parts.append(repeats)
        levers = self.levers_block(offered)
        if levers:
            parts.append(levers)
        return "\n\n".join(parts)

    def save(self, path: Path) -> None:
        path.write_text(
            json.dumps(
                {
                    "journal": [e.__dict__ for e in self.journal],
                    "digest": self.digest,
                    "briefing": self.briefing,
                    "failures": [f.__dict__ for f in self.failures.values()],
                    "lever_last": self.lever_last,
                    "first_date": self.first_date,
                    "last_date": self.last_date,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: Path) -> Memory:
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        memory = cls()
        memory.journal = [JournalEntry(**e) for e in data.get("journal", [])]
        memory.digest = list(data.get("digest", []))
        memory.briefing = str(data.get("briefing", "") or "")
        memory.lever_last = dict(data.get("lever_last") or {})
        memory.first_date = str(data.get("first_date", "") or "")
        memory.last_date = str(data.get("last_date", "") or "")
        for raw in data.get("failures", []) or []:
            try:
                f = Failure(**raw)
            except TypeError:
                continue
            memory.failures[(f.action, f.key)] = f
        return memory
