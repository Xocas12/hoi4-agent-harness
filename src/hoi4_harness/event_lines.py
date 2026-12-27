"""Happenings a human player gets a message or popup for, from the mod's ``happen`` lines.

The perception audit (docs/perception-coverage.md, package P3) found game happenings the mod did
not hook at all, so the model never heard of them: its generals and admirals winning and losing
battles (rows B18, F10), and more to come in this module. The mod's
``common/on_actions/llm_bridge_events2_on_actions.txt`` logs one ``LLMB|v5|happen|k=<kind>|...``
line per happening; this module turns a line into

* :func:`detect_lines` -> alerts for the responder (``Responder.line_alerts``): a wake where a
  human is interrupted by it, a note where the human only gets a message at the bottom of the
  screen;
* :func:`news_items` -> items for the World news section (world_news.parse calls it for a
  ``happen`` line), the words the model reads in every prompt.

Fog: a human is told of their own country's battles, nobody else's. The mod logs battles only
for a harness country (a human player's included), and both functions here drop a line whose
``tag`` is not the reader's.

Battles (``k=battle``, ``dom`` land or naval, ``won`` 1 or 0, ``leader`` the general or admiral):
a won battle is a note; a lost naval battle wakes the model (a fleet is a few ships, each one a
loss a player stops for); a lost land battle is a note, and the day's losses wake the model once
they reach LAND_LOSSES_WAKE, again at each further multiple (a front giving way, not one division
pushed back). The hooks name neither the enemy nor the place (llm_bridge_events2_on_actions.txt).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .alerts import NOTE, WAKE, Alert

#: The mod line's kind.
KIND = "happen"
_LINE = re.compile(r"LLMB\|v\d+\|happen\|(?P<rest>.*)$")
_STAMP = re.compile(r"^\[[^\]]*\]\[(?P<y>\d{4})\.(?P<m>\d{1,2})\.(?P<d>\d{1,2})")
_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")

#: Land battles lost in one game day that wake the model (and each further multiple of it).
LAND_LOSSES_WAKE = 3


def parse_line(line: str) -> dict[str, str] | None:
    """The fields of a ``happen`` line, with ``day`` (ISO) from the log stamp; None otherwise.
    A field the game left unexpanded (``[ROOT.GetName]``) is left out."""
    m = _LINE.search(line or "")
    if not m:
        return None
    out: dict[str, str] = {}
    for part in m["rest"].rstrip("\r").split("|"):
        key, sep, value = part.partition("=")
        if sep and not value.startswith("["):
            out[key] = value.strip()
    s = _STAMP.match(line or "")
    out["day"] = f"{int(s['y']):04d}-{int(s['m']):02d}-{int(s['d']):02d}" if s else ""
    if "tag" in out:
        out["tag"] = out["tag"].upper()
    return out


def _leader(row: dict) -> str:
    who = row.get("leader", "")
    return f" ({who})" if who else ""


def _battle_words(row: dict) -> tuple[str, str]:
    """('land'|'naval', the sentence) of a battle line, for its own country."""
    naval = row.get("dom") == "naval"
    won = row.get("won") == "1"
    who = "your admiral" if naval else "your general"
    what = "a naval battle" if naval else "a land battle"
    verb = "won" if won else "lost"
    return ("naval" if naval else "land"), f"{who}{_leader(row)} {verb} {what}"


@dataclass
class BattleTally:
    """Land battles the country lost, per game day: what makes a run of them one wake."""
    lost: dict[str, list[str]] = field(default_factory=dict)

    def add(self, tag: str, day: str, leader: str) -> int:
        key = f"{tag}|{day}"
        if key not in self.lost:
            # one day at a time is enough: drop the other days of this country
            self.lost = {k: v for k, v in self.lost.items() if not k.startswith(f"{tag}|")}
            self.lost[key] = []
        self.lost[key].append(leader)
        return len(self.lost[key])

    def leaders(self, tag: str, day: str) -> list[str]:
        return list(dict.fromkeys(x for x in self.lost.get(f"{tag}|{day}", []) if x))


def detect_lines(lines, tag: str, date: str = "", tally: BattleTally | None = None) -> list[Alert]:
    """The alerts the ``happen`` lines make for the country ``tag``."""
    tag = (tag or "").upper()
    out: list[Alert] = []
    for line in lines or []:
        row = parse_line(line)
        if not row or row.get("tag") != tag:
            continue
        day = row.get("day") or (date or "")[:10]
        if row.get("k") == "battle":
            out += _battle_alerts(row, tag, day, tally)
    return out


def _battle_alerts(row: dict, tag: str, day: str, tally: BattleTally | None) -> list[Alert]:
    dom, text = _battle_words(row)
    won = row.get("won") == "1"
    leader = row.get("leader", "")
    key = f"{tag}:battle:{dom}:{'won' if won else 'lost'}:{leader}:{day}"
    if won or dom == "land":
        out = [Alert(f"battle_{'won' if won else 'lost'}", NOTE, tag, text, day, key)]
    else:
        out = [Alert("battle_lost", WAKE, tag, text, day, key)]
    if dom == "land" and not won and tally is not None:
        n = tally.add(tag, day, leader)
        if n % LAND_LOSSES_WAKE == 0:
            names = ", ".join(tally.leaders(tag, day))
            out.append(Alert("battles_lost", WAKE, tag,
                             f"your generals lost {n} land battles on {day}"
                             + (f" ({names})" if names else ""),
                             day, f"{tag}:battles_lost:{day}:{n}"))
    return out


def news_items(line: str, me: str) -> list:
    """The World news items of one ``happen`` line for the country ``me`` ([] for another
    country's line: a human is not told of it)."""
    from .world_news import R_OWN, Item

    row = parse_line(line)
    me = (me or "").upper()
    if not row or row.get("tag") != me or not _TAG.match(me):
        return []
    day = row.get("day", "")
    if row.get("k") == "battle":
        dom, text = _battle_words(row)
        verb = "won" if row.get("won") == "1" else "lost"
        # One item per leader and result: the same again is counted (x2) and dated by the newest.
        return [Item(day, "own", text, R_OWN, f"battle|{me}|{dom}|{verb}|{row.get('leader', '')}", (me,))]
    return []
