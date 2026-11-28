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
        summary = ", ".join(actions) if actions else "no action"
        self.digest.append(f"{date}: {summary}")
        del self.digest[: max(0, len(self.digest) - self.max_digest)]

    def record_result(self, date: str, name: str, arguments: dict, ok: bool, kind: str | None,
                      message: str) -> None:
        """Count a failed attempt, or clear the record of one that has now worked."""
        key = (name, attempt_key(name, arguments or {}))
        if ok:
            self.failures.pop(key, None)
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

    def context_block(self) -> str:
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
        return "\n\n".join(parts)

    def save(self, path: Path) -> None:
        path.write_text(
            json.dumps(
                {
                    "journal": [e.__dict__ for e in self.journal],
                    "digest": self.digest,
                    "briefing": self.briefing,
                    "failures": [f.__dict__ for f in self.failures.values()],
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
        for raw in data.get("failures", []) or []:
            try:
                f = Failure(**raw)
            except TypeError:
                continue
            memory.failures[(f.action, f.key)] = f
        return memory
