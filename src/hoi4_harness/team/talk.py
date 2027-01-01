"""Requests between members, bounded (docs/team-play.md, "How they talk").

A request is asked, answered once, and may be appealed to the head once. Every open step has a
deadline in game time and in wall time, and a default for when nobody answers, so nothing stays
open. Call everything here inside ``state.change()``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from difflib import SequenceMatcher

from .roster import HARNESS, HEAD, PERSON
from .state import TeamState, date_text, hours

PER_TURN = 3
OPEN_PER_MEMBER = 6
MAX_CHARS = 400
DAYS = 14
DAYS_MAX = 60
#: A paused game does not keep a request open.
WALL_S = 600.0
AGAIN_DAYS = 30
SAME = 0.85

ASKED, APPEALED, OBJECTED = "asked", "appealed", "objected"


def clip(text) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= MAX_CHARS else text[:MAX_CHARS - 3].rstrip() + "..."


class Talk:
    def __init__(self, state: TeamState, clock: Callable[[], float] = time.time):
        self.state, self.clock = state, clock

    def _open(self) -> list[dict]:
        return [r for r in self.state.data["requests"] if r["state"] == "open"]

    def find(self, ident) -> dict | None:
        return next((r for r in self.state.data["requests"] if r["id"] == str(ident)), None)

    def _deadline(self, row: dict, by: str | None = None) -> None:
        now, wanted = self.state.hour, hours(by) if by else None
        if now is not None:
            end = now + DAYS * 24
            if wanted is not None:
                end = max(now + 24, min(wanted, now + DAYS_MAX * 24))
            row["until"] = end
        else:
            row["until"] = None
        row["wall_until"] = self.clock() + WALL_S

    # --- asking ----------------------------------------------------------------------------------

    def ask(self, frm: str, to: str, what: str, why: str = "", by: str | None = None,
            turn: str | None = None) -> tuple[dict | None, str]:
        what, why = clip(what), clip(why)
        known = [*self.state.roster.names(), HEAD]
        if to not in known or to == frm:
            return None, f"to is one of {', '.join(n for n in known if n != frm)}"
        if not what:
            return None, "say what you want"
        rows = self.state.data["requests"]
        if turn is not None and sum(1 for r in rows if r.get("turn") == turn) >= PER_TURN:
            return None, f"{PER_TURN} requests a turn is the most"
        if sum(1 for r in self._open() if r["from"] == frm) >= OPEN_PER_MEMBER:
            return None, f"you have {OPEN_PER_MEMBER} requests open already; wait for the answers"
        for row in reversed(rows):
            if row["from"] != frm or row["to"] != to \
                    or SequenceMatcher(None, row["what"].lower(), what.lower()).ratio() < SAME:
                continue
            if row["state"] == "open":
                return None, f"you asked that already ({row['id']}) and it is not answered yet"
            now = self.state.hour
            if row["answer"] == "no" and row["closed"] is not None and now is not None \
                    and now - row["closed"] < AGAIN_DAYS * 24:
                return None, (f"{to} said no to that on {date_text(row['closed'])} ({row['id']}); ask "
                              f"again after {date_text(row['closed'] + AGAIN_DAYS * 24)}")
        row = {"id": self.state.number("q"), "from": frm, "to": to, "what": what, "why": why,
               "stage": ASKED, "state": "open", "answer": None, "words": "", "by": None,
               "hour": self.state.hour, "closed": None, "turn": turn}
        self._deadline(row, by)
        rows.append(row)
        return row, f"asked {to} ({row['id']}); no answer by {date_text(row['until'])} means no"

    def answer(self, who: str, ident, answer: str, words: str = "") -> tuple[dict | None, str]:
        """The addressee's one answer, or the head's ruling on an appeal or an objection."""
        row, answer = self.find(ident), str(answer or "").lower()
        if row is None or row["state"] != "open":
            return None, f"there is no open request {ident}"
        judge = HEAD if row["stage"] in (APPEALED, OBJECTED) else row["to"]
        if who not in (judge, PERSON):
            return None, f"{ident} is for {judge} to answer"
        if answer not in ("yes", "no"):
            return None, "answer is yes or no (a counter-offer goes in the text of a no)"
        self._close(row, answer, clip(words), who)
        return row, f"{ident} answered: {answer}"

    def appeal(self, frm: str, ident, words: str = "") -> tuple[dict | None, str]:
        row = self.find(ident)
        if row is None or row["from"] != frm or row["state"] != "closed" or row["answer"] != "no":
            return None, f"{ident} is not a request of yours that was refused"
        if row["stage"] != ASKED or row["to"] == HEAD:
            return None, f"{ident} was settled by the head; that is final"
        row.update(stage=APPEALED, state="open", first=row["words"], words="", answer=None,
                   appeal=clip(words), closed=None)
        self._deadline(row)
        return row, (f"{ident} is before the head; without an answer by {date_text(row['until'])} "
                     "the no stands")

    def object(self, frm: str, words: str) -> tuple[dict | None, str]:
        """A member's one objection to its goal in force."""
        goal, words = self.state.goal(frm), clip(words)
        if goal is None:
            return None, "you have no goal to object to"
        if goal["objected"]:
            return None, f"you objected to this goal ({goal['id']}) once already"
        if not words:
            return None, "say why"
        goal["objected"] = True
        row = {"id": self.state.number("q"), "from": frm, "to": HEAD, "what": f"another goal than "
               f"{goal['id']}: {goal['text']}"[:MAX_CHARS], "why": words, "stage": OBJECTED,
               "state": "open", "answer": None, "words": "", "by": None, "hour": self.state.hour,
               "closed": None, "turn": None}
        self._deadline(row)
        self.state.data["requests"].append(row)
        return row, f"the head has your objection ({row['id']}); the goal stands until it answers"

    def _close(self, row: dict, answer: str, words: str, by: str) -> None:
        row.update(state="closed", answer=answer, words=words, by=by, closed=self.state.hour)

    # --- the deadline ----------------------------------------------------------------------------

    def expire(self) -> list[dict]:
        """The defaults at the deadline: the request is a no, the no and the goal stand."""
        now, wall, out = self.state.hour, self.clock(), []
        for row in self._open():
            late = row["until"] is not None and now is not None and now >= row["until"]
            if not late and wall < row["wall_until"]:
                continue
            words = {ASKED: f"{row['to']} did not answer in time",
                     APPEALED: "the head did not rule in time: the no stands",
                     OBJECTED: "the head did not answer in time: the goal stands"}[row["stage"]]
            self._close(row, "no", words, HARNESS)
            out.append(row)
        return out

    def close_for(self, member: str, why: str) -> list[dict]:
        """``member`` is gone (its area was taken back): its open requests end."""
        out = []
        for row in self._open():
            if member in (row["from"], row["to"]):
                self._close(row, "no", why, HARNESS)
                out.append(row)
        return out

    # --- for the prompts -------------------------------------------------------------------------

    def waiting_for(self, member: str) -> list[dict]:
        return [r for r in self._open()
                if (HEAD if r["stage"] in (APPEALED, OBJECTED) else r["to"]) == member]

    @staticmethod
    def line(row: dict) -> str:
        text = f"{row['id']} from {row['from']}: {row['what']}"
        if row["why"]:
            text += f" (why: {row['why']})"
        if row["stage"] == APPEALED:
            text += f" [{row['to']} said no: {row.get('first') or 'no reason'}; appeal: {row.get('appeal')}]"
        return text + f"; answer by {date_text(row['until'])}"
