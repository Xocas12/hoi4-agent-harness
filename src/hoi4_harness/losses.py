"""Ships and convoys sunk, the player's own and those it sank (#246 item 10).

The save keeps every sinking (``sunk_ship={ name killer_name country killer_country definition
date convoy }``) and convoy losses by month (``sunk_convoys_history={ sunk_convoy={ month convoys
killer_country owner } }``, month = year x 12 + month index: 23268 is January 1939). Both were
read on a 1940 save 11-29. A player sees its own losses and its own kills in the naval log, so
only entries with the player as owner or killer are kept: nothing about two other countries.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SHIP = re.compile(r"sunk_ship=\{(.*?)\n\t*\}", re.S)
CONVOY = re.compile(r"sunk_convoy=\{(.*?)\}", re.S)
FIELD = re.compile(r'(\w+)=("([^"]*)"|[^\s{}]+)')

#: How far back the brief looks, in days.
WINDOW_DAYS = 60


def _fields(body: str) -> dict[str, str]:
    return {m.group(1): (m.group(3) if m.group(3) is not None else m.group(2))
            for m in FIELD.finditer(body)}


@dataclass
class Losses:
    #: (date, ship name, hull type) of the player's ships sunk, and of the ships it sank.
    lost: list[tuple[str, str, str, str]] = field(default_factory=list)
    sank: list[tuple[str, str, str, str]] = field(default_factory=list)
    #: (month index, convoys, the other country): convoys lost and convoys sunk.
    convoys_lost: list[tuple[int, int, str]] = field(default_factory=list)
    convoys_sunk: list[tuple[int, int, str]] = field(default_factory=list)


def _iso(date: str) -> str:
    parts = (date or "").split(".")
    try:
        return f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
    except (IndexError, ValueError):
        return ""


def read(text: str, me: str) -> Losses:
    me = me.upper()
    out = Losses()
    start = text.find("sunk_ship={")
    seen: set[tuple[str, str, str]] = set()
    if start >= 0:
        for m in SHIP.finditer(text, start):
            f = _fields(m.group(1))
            if f.get("convoy") == "yes":
                continue
            # The same sinking is written once per country that keeps a record of it (9 copies of
            # one on a 1940 save): one per date, ship and owner.
            key = (f.get("date", ""), f.get("name", ""), f.get("country", ""))
            if key in seen:
                continue
            seen.add(key)
            row = (_iso(f.get("date", "")), f.get("name", "?"), f.get("definition", "?"),
                   f.get("killer_country") if f.get("country") == me else f.get("country", "?"))
            if f.get("country") == me:
                out.lost.append(row)
            elif f.get("killer_country") == me:
                out.sank.append(row)
    out.lost.sort()
    out.sank.sort()
    start = text.find("sunk_convoys_history={")
    if start >= 0:
        end = text.find("\n}", start)
        for m in CONVOY.finditer(text, start, end if end > 0 else len(text)):
            f = _fields(m.group(1))
            try:
                month, n = int(f.get("month", "")), int(f.get("convoys", ""))
            except ValueError:
                continue
            if f.get("owner") == me:
                out.convoys_lost.append((month, n, f.get("killer_country", "?")))
            elif f.get("killer_country") == me:
                out.convoys_sunk.append((month, n, f.get("owner", "?")))
    return out


def _month(date: str) -> int | None:
    try:
        y, m = int(date[:4]), int(date[5:7])
    except (TypeError, ValueError):
        return None
    return y * 12 + m - 1


def brief_lines(losses: Losses, date: str | None) -> list[str]:
    """What was sunk in the last WINDOW_DAYS (ships) and the last two months (convoys)."""
    from .world import _days

    if not date:
        return []
    recent = lambda rows: [r for r in rows if r[0] and 0 <= (_days(r[0], date) or 0) <= WINDOW_DAYS]  # noqa: E731
    lines = []
    lost, sank = recent(losses.lost), recent(losses.sank)
    if lost or sank:
        bits = []
        if lost:
            bits.append(f"you LOST {len(lost)} (" + ", ".join(f"{name} [{hull}] to {who}"
                                                         for _, name, hull, who in lost[-4:]) + ")")
        if sank:
            kinds: dict[str, int] = {}
            for *_, hull, _who in sank:
                kinds[hull] = kinds.get(hull, 0) + 1
            bits.append(f"you sank {len(sank)} (" + ", ".join(f"{n} {k}" for k, n in kinds.items()) + ")")
        lines.append(f"  Ships sunk, last {WINDOW_DAYS} days: " + "; ".join(bits))
    now = _month(date)
    if now is not None:
        def total(rows):
            by: dict[str, int] = {}
            for month, n, who in rows:
                if now - 1 <= month <= now:
                    by[who] = by.get(who, 0) + n
            return by
        lost_c, sunk_c = total(losses.convoys_lost), total(losses.convoys_sunk)
        if lost_c or sunk_c:
            bits = []
            def most(by):
                return sorted(by.items(), key=lambda kv: -kv[1])

            if lost_c:
                bits.append("you LOST " + ", ".join(f"{n} to {w}" for w, n in most(lost_c)))
            if sunk_c:
                bits.append("you sank " + ", ".join(f"{n} of {w}'s" for w, n in most(sunk_c)))
            lines.append("  Convoys sunk, this month and last: " + "; ".join(bits))
    return lines
