"""The person's line to the models that run parts of their country (docs/team-play.md).

Each delegate, and their chief of staff, has a channel in the chat (``staff:<TAG>:<member>``); only
the person reads and writes there. Taking an area back or giving one is read here in code, before
any model: ``take back air``, ``give navy``, ``leave it to air``. Everything else is a line for the
member, answered in its next turn, which starts at once.

``staff.json`` beside the chat file lists the channels for the chat window and the command line.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

from ..chat import STAFF, ChatLog, _atomic_write, _read_json, staff_id
from . import hands, seat
from . import ledger as L
from .roster import HEAD, PERSON

FILE = "staff.json"
LABELS = {HEAD: "Chief of staff", "army": "Army", "air": "Air force", "navy": "Navy",
          "intelligence": "Intelligence", "politics": "Politics", "economy": "Economy"}

_LEAD = r"^(?:please\s+|ok(?:ay)?[,\s]+)?(?:i(?:'ll|\s+will|\s+want\s+to)?\s+|let\s+me\s+)?"
_TAKE = re.compile(_LEAD + r"(?:take\s+(?:back\s+)?|run\s+)(?P<what>.+?)(?:\s+back|\s+myself|\s+from\s+"
                   r"(?:you|here))?[.!]*$", re.I)
_GIVE = re.compile(_LEAD + r"(?:give|hand\s+over|delegate)\s+(?:you\s+)?(?P<what>.+?)"
                   r"(?:\s+to\s+(?P<to>[a-z_ ]+?))?(?:\s+back)?[.!]*$", re.I)
_LEAVE = re.compile(r"^(?:please\s+)?leave\s+(?:it|that|them)(?:\s+to\s+(?P<to>.+?))?[.!]*$", re.I)
_HERE = ("it", "this", "that", "over", "this over", "it over", "these", "them")
_ALL = ("all", "everything", "it all", "all of it")


def label(member: str) -> str:
    return LABELS.get(member, member.replace("_", " ").capitalize())


def listed(folder: Path, tag: str) -> list[tuple[str, str, str]]:
    """``(channel, label, status)`` of ``tag``'s models, from ``staff.json``."""
    data = _read_json(Path(folder) / FILE, {})
    rows = data.get(tag.upper()) if isinstance(data, dict) else None
    return [(str(r["id"]), str(r.get("label") or r["id"]), str(r.get("status") or ""))
            for r in rows or [] if isinstance(r, dict) and r.get("id")]


def forget(folder: Path) -> None:
    """No session's models are listed (play-ai, before its helpers start)."""
    (Path(folder) / FILE).unlink(missing_ok=True)


def _named(text: str, roster) -> list[str]:
    """Every area named in ``air, navy and the spies``; [] when any part of it is not one."""
    out: list[str] = []
    for part in re.split(r"\s*(?:,|\band\b|&|\+)\s*", text.strip()):
        found = seat.named(part, roster) if part else []
        if not found:
            return []
        out += found
    return list(dict.fromkeys(out))


def read(text: str, roster) -> tuple[str, list[str], str] | None:
    """``(take | give | leave, areas, member or "")`` for a line that is an order to the harness;
    None: it is a line for the model ("take Paris", "give me a report"). ``["*"]`` is every area,
    ``["."]`` the ones of whoever it was said to."""
    line = " ".join(text.split())
    if m := _LEAVE.match(line):
        areas = _named(m["to"], roster) if m["to"] else []
        return None if m["to"] and not areas else ("leave", areas, "")
    if m := _TAKE.match(line):
        if m["what"].lower() in _ALL:
            return "take", ["*"], ""
        if m["what"].lower() in _HERE:
            return "take", ["."], ""
        areas = _named(m["what"], roster)
        return ("take", areas, "") if areas else None
    if m := _GIVE.match(line):
        areas = _named(m["what"], roster)
        to = "_".join((m["to"] or "").lower().split())
        return ("give", areas, "" if to in ("you", "a_model", "the_model") else to) if areas else None
    return None


class Staff:
    """One person's country's end of those channels. ``poll`` runs in the crew's tick."""

    def __init__(self, crew, log: ChatLog, *, typing=None, date: Callable[[], str | None] | None = None):
        self.crew, self.log, self.typing = crew, log, typing
        self.date = date or crew.r._now_date
        self.file = log.path.parent / FILE
        self._shown = None
        star = crew.state.data["members"].get("*") or {}
        self.seen = star.get("chat_seen")
        if self.seen is None:                     # lines of an earlier game are no orders for this one
            known = log.messages()
            self.seen = known[-1].id if known else 0

    # --- the channels --------------------------------------------------------------------------

    def ident(self, member: str) -> str:
        return staff_id(self.crew.tag, member)

    def rows(self) -> list[dict]:
        out = []
        for name, lane in self.crew.lanes.items():
            if lane.closed:
                continue
            areas = self.crew.state.areas_of(name)
            out.append({"id": self.ident(name), "label": label(name), "areas": areas,
                        "status": "not answering" if lane.down else ""})
        return out

    def publish(self, rows: list[dict] | None = None) -> None:
        rows = self.rows() if rows is None else rows
        if rows == self._shown:
            return
        data = _read_json(self.file, {})
        data = data if isinstance(data, dict) else {}
        new = self.crew.tag not in data               # the first of this session (forget)
        data[self.crew.tag] = rows
        try:
            _atomic_write(self.file, json.dumps(data))
        except OSError:
            return                                 # the next tick
        self._shown = rows
        if new:
            self._still_yours()

    def _still_yours(self) -> None:
        """A new session on a country where the person had taken a part back: it stays theirs, which
        the start options alone would not tell them."""
        crew = self.crew
        mine = [a for a in crew.roster.owners() if a in crew.state.data["areas"]
                and crew.roster.owners()[a] != PERSON and crew.state.base_owner(a) == PERSON]
        if mine:
            self.say(HEAD, f"You took {_names(mine)} back earlier, so you still run "
                           f"{'them' if len(mine) > 1 else 'it'}. \"give {mine[0]}\" hands it over again.")

    def close(self) -> None:
        self.publish([])

    # --- what the person writes ----------------------------------------------------------------

    def poll(self) -> None:
        self.publish()
        mine = f"{STAFF}{self.crew.tag}:"
        new = [m for m in self.log.messages() if m.id > self.seen]
        for m in new:
            if m.frm == "person" and m.to.startswith(mine):
                self.line(m.to[len(mine):], m.text)
            self.seen = m.id
        if new:
            with self.crew.state.change():
                self.crew._member("*")["chat_seen"] = self.seen

    def line(self, member: str, text: str) -> None:
        """One line to ``member``: an order to the harness is done here and now, the rest is the
        model's to answer."""
        order = read(text, self.crew.roster)
        self.crew.state.journal("person", member=PERSON, to=member, text=text[:400],
                                order=order[0] if order else None)
        if order is not None:
            self.say(member, getattr(self, f"_{order[0]}")(member, *order[1:]))
            self.publish()
            return
        lane = self.crew.lanes.get(member)
        if lane is None or lane.closed:
            self.say(HEAD, f"{label(member)} runs nothing now, so nobody reads this. \"give "
                           f"{member}\" hands it over again.")
            return
        lane.offer("", line=text)

    def _take(self, member: str, areas: list[str], _to: str) -> str:
        crew = self.crew
        if areas == ["*"]:
            areas = [a for a, row in crew.state.data["areas"].items() if row["owner"] != PERSON]
        elif areas == ["."]:                       # said to the one it is about
            areas = crew.state.base_areas(member) if member != HEAD else []
            if not areas:
                return "Which area? For example: take back navy."
        out = crew.take_back(areas)
        if not out["areas"]:
            return "You run that already."
        words = [f"{_names(out['areas'])}: yours again."]
        n = len(out["cancelled"])
        if n:
            words.append(f"{n} order{'s' if n > 1 else ''} not sent yet {'were' if n > 1 else 'was'} "
                         "dropped.")
        for row in out["gone"][:5]:
            words.append(f"Already sent, it cannot be recalled: {_order_words(row)}.")
        return " ".join(words)

    def _give(self, member: str, areas: list[str], to: str) -> str:
        crew = self.crew
        no = [a for a in areas if a in crew.areas_refused]
        if no:
            return " ".join(dict.fromkeys(
                f"{seat.TITLES[a]} is not available: {crew.areas_refused[a]}." for a in no))
        wrong = [a for a in areas if a not in crew.state.data["areas"]]
        if wrong:
            return f"There is no area {', '.join(wrong)}."
        mine = [a for a in areas if crew.state.base_owner(a) == PERSON]
        if not mine:
            return f"{_names(areas)}: a model runs it already."
        if to and to not in crew.lanes and to not in crew.roster.members and to not in LABELS:
            return f"There is nobody called {to} here."
        groups: dict[str, list[str]] = {}
        for a in mine:
            groups.setdefault(to or seat.member_for(a), []).append(a)
        for name, own in groups.items():
            crew.give(name, own)
        return " ".join(f"{label(n)} runs {_names(own)} now. \"take back {n}\" ends it."
                        for n, own in groups.items())

    def _leave(self, member: str, areas: list[str], _to: str) -> str:
        areas = areas or self.crew.state.areas_of(member)
        n = hands.release(self.crew, areas)
        return (f"{n} thing{'s' if n != 1 else ''} you had changed may be changed again."
                if n else "Nothing there was marked as yours.")

    # --- what they write -------------------------------------------------------------------------

    def say(self, member: str, text: str) -> None:
        lane = self.crew.lanes.get(member)
        who = member if lane is not None and not lane.closed else HEAD
        self.log.post(self.ident(who), "person", text, date=self.date())

    def drafting(self, member: str, on: bool) -> None:
        if self.typing is None:
            return
        try:
            if on:
                self.typing.set(self.ident(member), "person")
            else:
                self.typing.clear(self.ident(member))
        except (OSError, TimeoutError):
            pass                                   # a help for the eye only


def _names(areas) -> str:
    return ", ".join(dict.fromkeys(seat.TITLES.get(a, a) for a in areas))


def _order_words(row: dict) -> str:
    order = row.get("order") or {}
    args = " ".join(f"{k}={v}" for k, v in (order.get("arguments") or {}).items()
                    if not isinstance(v, dict))
    state = "it may have arrived" if row.get("state") == L.UNKNOWN else "on its way"
    return f"{order.get('name')} {args} ({row.get('id')}, {state})".replace("  ", " ")


__all__ = ["FILE", "Staff", "forget", "label", "listed", "read"]
