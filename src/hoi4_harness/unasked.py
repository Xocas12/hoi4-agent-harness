"""The requests the game's AI answered for the LLM's country without it being asked (#1495).

The DLL holds another country's request for the LLM (requestcmd.HeldRequestRoute), but not while a
save loads, while the responder is stopped, or once a hold has run out. The game's AI answers then,
within a game hour, and nothing says so. A save does: the sender's entry on a country keeps when its
last request to it went (``active_relations/<TAG>/last_send_diplomat``, the send plus 24 hours). Every
kind of request sets it. Improving relations, wars and purchases do not (the saves of the rig run of
2027-01-01). One that no longer waits and was never told of is told here, once.

Only a country's last request is kept, so of two sent between two saves the earlier is not seen.
"""

from __future__ import annotations

import re

from . import game_calendar, person_requests

#: ``kind: what the save calls the relation`` a yes brings
RELATIONS = ("docking_rights", "military_access", "air_base_access", "non_aggression_pact",
             "market_access_rights", "lend_lease", "offer_docking_rights", "offer_military_access",
             "offer_air_base_access")
#: A request is heard of a day late at the most: the responder's date may be behind the game's.
SLACK_DAYS = 1


def last_sends(text: str, tag: str) -> dict[str, tuple[str, list[str]]]:
    """``{sender: (the day its last request to tag went, [relation since that day])}``."""
    at = text.find("\ncountries={")
    if at < 0:
        return {}
    out: dict[str, tuple[str, list[str]]] = {}
    entry, close = f"\n\t\t\t\t{tag}={{", "\n\t}\n\t"           # plain searches: a save has 80 MB
    start = at
    while (start := text.find(entry, start)) >= 0:
        start += len(entry)
        body = text[start:text.find("\n\t\t\t\t}", start)]
        last = text.rfind(close, at, start)                     # the country before the sender ends
        who = text[last + len(close):last + len(close) + 3] if last >= 0 else text[at + 14:at + 17]
        sent = re.search(r'\n\t{5}last_send_diplomat="(\d+\.\d+\.\d+)', body)
        if not sent or not re.fullmatch(r"[A-Z][A-Z0-9]{2}", who):
            continue
        day = game_calendar.add_days(person_requests._day(sent[1]), -1)
        new = [r[1] for r in re.finditer(r'\n\t{5}(\w+)=\{(.*?)\n\t{5}\}', body, re.S)
               if r[1] in RELATIONS and (since := re.search(r'start_date="([\d.]+)', r[2]))
               and person_requests._day(since[1]) >= day]
        out[who] = (day, new)
    return out


class Unasked:
    """What a country was sent, against what its LLM was told of. Kept in the route's own file, so a
    responder that was stopped tells what came meanwhile."""

    def __init__(self, tag: str):
        self.tag = tag
        self.reset()

    def reset(self) -> None:
        #: the day the session began: what was sent before it is not told
        self.since = ""
        #: ``sender -> day`` of its last request, as that save had it
        self.sends: dict[str, str] = {}
        #: ``sender -> day`` the LLM was last told of a request of theirs
        self.told: dict[str, str] = {}
        #: the count began on the first day seen, which may be the loading screen's: not kept yet
        self.new = False

    def state(self) -> dict:
        return {"since": "" if self.new else self.since, "sends": self.sends, "told": self.told}

    def take(self, raw: dict) -> None:
        self.since = str(raw.get("since") or "")
        self.sends, self.told = dict(raw.get("sends") or {}), dict(raw.get("told") or {})

    def begin(self, today: str, earlier: bool = False) -> None:
        """The day the session began; ``earlier``: an earlier save was loaded. A responder that was
        stopped and came back goes on from what it kept."""
        if game_calendar.parse(today) and (not self.since or earlier):
            self.reset()
            self.since, self.new = today[:10], True

    def loaded(self, today: str) -> None:
        """The day went from the loading screen's to the save's: a count begun on the first starts
        again on the second. One kept from before the responder was stopped goes on."""
        if self.new:
            self.begin(today, earlier=True)

    def settle(self) -> None:
        """The game's day has moved on: the count's first day is the game's own, and is kept."""
        self.new = False

    def heard(self, country: str, day: str) -> None:
        if country and game_calendar.parse(day):
            self.told[country] = max(self.told.get(country, ""), day[:10])

    def check(self, text: str, waiting: set[str]) -> str:
        """The line for the LLM, '' when there is nothing to say; ``waiting`` are the countries one of
        whose requests still waits."""
        if not self.since:
            return ""
        waiting = waiting | {r.sender for r in person_requests.incoming(text, self.tag)}
        lines = []
        for who, (day, new) in sorted(last_sends(text, self.tag).items()):
            if day < self.since or self.sends.get(who) == day or who in waiting:
                continue                                        # one that waits is looked at again
            self.sends[who] = day
            if self.told.get(who, "") >= game_calendar.add_days(day, -SLACK_DAYS):
                continue
            names = ", ".join(sorted(new))
            lines.append(f"{who} on {day} (" + (f"{names}: in force since" if names else
                         "the save does not say for what, and no new right or pact of it is in force") + ")")
        if not lines:
            return ""
        return ("Without you being asked, your country's AI answered a request of " + "; ".join(lines)
                + ". They no longer wait. Where it matters, ask them in the chat or send your own.")
