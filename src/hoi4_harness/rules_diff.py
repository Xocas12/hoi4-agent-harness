"""The plan in force, in a plan prompt: whole to a new process, the changes to a warm one (#595).

Every plan prompt carried the whole plan in force as JSON (rehearsal 9: 61 rules, 29,210
characters by 1941-10) whether or not it changed since the last prompt the same process had. A
warm process has that text in its context already; resending it grew the context about 8k tokens
a turn, and 81 of 233 turns started a new process because the context passed 100k tokens (a turn
on a new process took median 33 s, on a warm one 10.7 s).

:class:`RulesDiff` keeps, per reader, the rules last sent and the process they went to (the same
``(id(session), starts)`` key as perception.TierDiff). ``push`` returns the whole list the first
time and for another process; otherwise the rules added or changed and the ids gone, or one line
saying the plan is as last shown. ``after`` keys or forgets it once the turn is over, as
responder._tier_after does for tier A.
"""

from __future__ import annotations

import json
import threading

WHOLE = "Your plan in force: "
SAME = "Your plan in force: as in your last planning prompt ({n} rules); nothing changed since."
CHANGED = ("Your plan in force: as in your last planning prompt, except these changes since "
           "({n} rules now).")


def _key(rule) -> str:
    return str(rule.get("id")) if isinstance(rule, dict) else json.dumps(rule, ensure_ascii=False)


def _text(rule) -> str:
    return json.dumps(rule, ensure_ascii=False, sort_keys=True)


class RulesDiff:
    def __init__(self):
        self._sent: dict[str, tuple[object, dict[str, str]]] = {}
        self._lock = threading.Lock()
        self.full = 0
        self.diffs = 0
        self.chars_saved = 0

    def push(self, reader: str, rules: list, session_id: object = None) -> str:
        whole = WHOLE + json.dumps(rules, ensure_ascii=False)
        now = {_key(r): _text(r) for r in rules}
        with self._lock:
            last = self._sent.get(reader)
            self._sent[reader] = (session_id, now)
            if last is None or session_id is None or last[0] != session_id:
                self.full += 1
                return whole
            before = last[1]
            self.diffs += 1
            changed = [r for r in rules if before.get(_key(r)) != now[_key(r)]]
            gone = [k for k in before if k not in now]
            if not changed and not gone:
                out = SAME.format(n=len(rules))
            else:
                out = CHANGED.format(n=len(rules))
                if changed:
                    out += "\nAdded or changed: " + json.dumps(changed, ensure_ascii=False)
                if gone:
                    out += "\nNo longer in the plan: " + ", ".join(gone)
            self.chars_saved += max(0, len(whole) - len(out))
            return out

    def forget(self, reader: str | None = None) -> None:
        with self._lock:
            if reader is None:
                self._sent.clear()
            else:
                self._sent.pop(reader, None)

    def after(self, reader: str, used: object, now: object, failed: bool = False) -> None:
        """After the turn: ``used`` is the process key the prompt was cut for (None: sent whole),
        ``now`` the process that answered (None: it is not alive). A failed turn, a dead process
        or another process sends the whole list next time; a whole list that started the process
        is keyed on it."""
        with self._lock:
            last = self._sent.get(reader)
            if failed or now is None or (used is not None and used != now):
                self._sent.pop(reader, None)
            elif used is None and last is not None:
                self._sent[reader] = (now, last[1])
