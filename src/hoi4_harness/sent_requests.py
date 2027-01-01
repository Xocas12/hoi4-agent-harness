"""What became of the requests the LLM's country sent (#1475).

A person who sends a request on the diplomacy screen gets a message when the other side answers. An
LLM country was only told that its request went out, and repeated it for weeks. Each request a
command route posts (deskcmd.DiplomacyRoute, send_request.SendRoute) is written down here, and the
first save that settles it says what became of it. That is told once:

* accepted: the right, the pact or the place in the faction is in force;
* void: nobody is left to answer, or the two are at war or in one faction now;
* refused: it waits no longer and none of these holds. The engine keeps a request for 30 days, so
  after that the save does not say whether it was refused or left unanswered, and the line says so.

A save has no reason for a refusal: where the command DLL can read them, the game's reasons against it
now are added (likely_answer.py). The sender's ``last_send_diplomat`` toward a country, a day after
its last request, says whether the save was written after the request went out.

The newest save of the game is read, whoever asked for it. When none came for :data:`ASK_DAYS` game
days one is asked for.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from . import chat, fresh_save, game_calendar, person_requests

FILE = "sent_requests.json"
REFUSED = " was refused"
#: How long the engine keeps a request.
LIFE_DAYS = 30
#: Game days without a newer save after which one is asked for, and the pause after a failed try.
ASK_DAYS, RETRY_S = 7, 60.0
#: A save this long after the post that shows no sign of the request says that it never went out.
GONE_DAYS = 2
#: The requests that stand as an entry of the two countries' relations: ``request -> its keys``.
RELATIONS = {
    "military_access": ("military_access", "offer_military_access"),
    "docking_rights": ("docking_rights", "offer_docking_rights"),
    "air_base_access": ("air_base_access", "offer_air_base_access"),
    "non_aggression_pact": ("non_aggression_pact",),
}
FACTION = ("offer_join_faction", "join_faction", "alliance")
#: ``{tag: SentRequests}`` of the countries whose routes are in this process (cli._command_routes).
SENT: dict[str, SentRequests] = {}


@dataclass
class Sent:
    country: str
    request: str
    #: the game day it was posted ('' until the next tick), and the wall clock
    day: str
    at: float
    #: a save showed it waiting
    seen: bool = False


def _relations(text: str, a: str, b: str) -> list[dict]:
    """The entries of ``a`` and ``b`` on each other: a pair's treaty is written in one of them."""
    from . import dlc_page

    out = []
    for me, other in ((a, b), (b, a)):
        rel = (((dlc_page.own_block(text, me).get("diplomacy") or {}).get("active_relations") or {})
               .get(other))
        out.append(rel if isinstance(rel, dict) else {})
    return out


def _one_faction(text: str, a: str, b: str) -> bool:
    return any({a, b} <= set(f["members"]) for f in
               chat.save_factions(text.encode("utf-8", "replace")).values())


def _in_force(relations: list[dict], tag: str, one: Sent) -> bool:
    """Whether the save shows the right ``one`` asks for. ``first`` of an entry holds the right, and
    of an ``offer_`` entry gives it (diplomacy_claims.Access)."""
    name = one.request.removeprefix("offer_")
    holder = one.country if one.request.startswith("offer_") else tag
    for rel in relations:
        for key in RELATIONS[name]:
            entry = rel.get(key)
            if not isinstance(entry, dict):
                continue
            side = "second" if key.startswith("offer_") else "first"
            if name == "non_aggression_pact" or str(entry.get(side) or "").strip('"') == holder:
                return True
    return False


def outcome(text: str, tag: str, one: Sent) -> str | None:
    """What a save says became of ``one``, as the LLM is told; None while it waits or the save is
    too early to say. Marks ``one`` as seen when it waits."""
    from . import dlc_page, world

    date = person_requests.save_date(text)
    if not date or not one.day or date <= one.day:
        return None
    if any(r.kind == one.request and r.sender.strip('"') == tag
           for r in person_requests.incoming(text, one.country)):
        one.seen = True
        return None
    days = game_calendar.days_between(one.day, date)
    mine, theirs = _relations(text, tag, one.country)
    what, who = f"your {one.request} request to {one.country} of {one.day}", one.country
    faction = _one_faction(text, tag, who)
    if one.request in FACTION:
        if faction:
            return f"{what} was accepted: you are in one faction"
    elif one.request.removeprefix("offer_") in RELATIONS:
        if _in_force([mine, theirs], tag, one):
            return f"{what} was accepted: it is in force"
    sent = person_requests._day(str(mine.get("last_send_diplomat") or ""))
    if not one.seen and sent <= one.day:
        return (f"{what} did not go out: the save shows no request of yours to them since"
                if days >= GONE_DAYS else None)
    if one.request not in FACTION and one.request.removeprefix("offer_") not in RELATIONS:
        return f"{what} waits no longer; the save does not say what they answered"
    if any("war_relation" in rel for rel in (mine, theirs)):
        return f"{what} is void: you are at war with each other"
    if faction:
        return f"{what} is void: you are in one faction now"
    block = dlc_page.own_block(text, who)
    if not block or world._capitulated(block):
        return f"{what} is void: {who} has " + ("capitulated" if block else "gone")
    if days >= LIFE_DAYS:
        return (f"{what} came to nothing: it was refused, or lapsed without an answer after "
                f"{LIFE_DAYS} days")
    return what + REFUSED


class SentRequests:
    """One country's requests under way, kept in ``<run>/sent_requests.json``."""

    def __init__(self, tag: str, saves: Path, run_dir: Path, *, save: Callable[[], str] | None = None,
                 log: Callable[[str], None] = lambda line: None,
                 clock: Callable[[], float] = time.time):
        self.tag, self.saves, self.path = tag.upper(), Path(saves), Path(run_dir) / FILE
        #: the text of a save asked for now; raises when there is none
        self.save, self._log, self._clock = save, log, clock
        self.rows: list[Sent] = []
        #: ``(country, request) -> the game's reasons against it, or ''`` (likely_answer.why_not)
        self.why: Callable[[str, str], str] = lambda country, request: ""
        #: the date of the last save looked at
        self.looked = ""
        self.today = ""
        self._ask_after = float("-inf")
        self._lock = threading.RLock()
        try:
            self.rows = [Sent(**row) for row in json.loads(self.path.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            pass

    def note(self, country: str, request: str) -> None:
        """A request the game took. One that replaces an unsettled one of its kind stands for both."""
        with self._lock:
            self.rows = [r for r in self.rows if (r.country, r.request) != (country.upper(), request)]
            self.rows.append(Sent(country.upper(), request, self.today, self._clock()))
            self._write()

    def _write(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps([asdict(r) for r in self.rows], indent=1), encoding="utf-8")
        except OSError as exc:
            self._log(f"requests {self.tag}: {FILE} not written ({exc})")

    def tick(self, today: str) -> list[str]:
        """What to tell the LLM of the requests a newer save settles."""
        if not game_calendar.parse(today):
            return []
        today = today[:10]
        with self._lock:
            self.today = today
            if self.looked > today:                     # an earlier save was loaded
                self.looked = ""
            kept = [r for r in self.rows if r.day <= today]
            undated = [r for r in kept if not r.day]
            for row in undated:
                row.day = today
            if undated or len(kept) != len(self.rows):
                self.rows = kept
                self._write()
            if not kept:
                return []
            oldest, born = min(r.day for r in kept), min(r.at for r in kept)
        text = fresh_save.read_newer(self.saves, max(oldest, self.looked), today, born) or self._ask(today)
        if not text:
            return []
        said = []
        with self._lock:
            self.looked = person_requests.save_date(text)
            for row in list(self.rows):
                became = outcome(text, self.tag, row)
                if became:
                    self.rows.remove(row)
                    said.append((row, became))
            self._write()
        return [became + self._reasons(row, became) for row, became in said]

    def _reasons(self, row: Sent, became: str) -> str:
        if not became.endswith(REFUSED):
            return ""
        try:
            why = self.why(row.country, row.request)
        except Exception as exc:  # noqa: BLE001 - the refusal is told without them
            self._log(f"requests {self.tag}: no reasons for the refusal: {type(exc).__name__}: {exc}")
            return ""
        return f"; {why}" if why else ""

    def _ask(self, today: str) -> str:
        """A save asked for now, when a request has been out too long without one. One a save showed
        waiting can wait for its 30 days."""
        with self._lock:
            due = [r for r in self.rows if game_calendar.days_between(max(r.day, self.looked), today)
                   >= ASK_DAYS and (not r.seen or game_calendar.days_between(r.day, today) > LIFE_DAYS)]
        if not due or self.save is None or self._clock() < self._ask_after:
            return ""
        self._ask_after = self._clock() + RETRY_S
        try:
            return self.save()
        except Exception as exc:  # noqa: BLE001 - asked again later
            self._log(f"requests {self.tag}: no save to read what became of the requests sent: {exc}")
            return ""
