"""Events the game's AI answered, from the text save (#234 item 6).

Under game_ai the AI answers the country's event windows itself and no trigger reports which
fired. The save does: ``fired_event_names`` is the set of every event that has fired, so the
difference between two saves is what fired in between; and the country's ``delayed_event`` blocks
are the events scheduled for it, with the days left. Titles come from the localisation
(``<id>.t``).
"""

from __future__ import annotations

import re

_FIRED = re.compile(r"\bid=([\w.\-]+)")
_DELAYED = re.compile(r'delayed_event=\{\s*event="([\w.\-]+)"\s*hours=(\d+)\s*days=(\d+)\s*months=(\d+)')


def fired(text: str) -> set[str]:
    """Every event id in the save's ``fired_event_names`` block."""
    start = text.find("\nfired_event_names={")
    if start < 0:
        return set()
    end = text.find("\n}", start + 1)
    return set(_FIRED.findall(text[start:end if end > 0 else len(text)]))


def delayed(text: str, tag: str) -> list[tuple[str, int]]:
    """``(event id, days until it fires)`` for the events scheduled in ``tag``'s scope."""
    start = text.find("\ncountries={")
    head = re.compile(rf"\n\t{re.escape(tag.upper())}=\{{\n").search(text, max(start, 0))
    if start < 0 or not head:
        return []
    end = text.find("\n\t}\n", head.end())
    block = text[head.end():end if end > 0 else len(text)]
    return sorted(((event, int(months) * 30 + int(days))
                   for event, _hours, days, months in _DELAYED.findall(block)),
                  key=lambda item: item[1])


def relevant(ids, tag: str, hints: tuple[str, ...] = ()) -> list[str]:
    """The ids that are about the country (its tag or a name hint in the id) or world news."""
    tag = tag.lower()
    words = (tag,) + tuple(h.lower() for h in hints if h)
    out = []
    for ident in sorted(ids):
        low = ident.lower()
        head = re.split(r"[._]", low)
        if low.startswith("news.") or any(w in head or low.startswith(w + "_") for w in words):
            out.append(ident)
    return out


def brief_lines(new: list[str], scheduled: list[tuple[str, int]], titles: dict[str, str],
                limit: int = 6) -> list[str]:
    def name(ident: str) -> str:
        title = re.sub(r"\[[^\]]*\]|\$[^$]*\$|§.", "", titles.get(f"{ident}.t", "")).strip()
        return f"{title} ({ident})" if title else ident

    out = []
    if new:
        shown = ", ".join(name(i) for i in new[:limit])
        more = f" (+{len(new) - limit} more)" if len(new) > limit else ""
        out.append(f"  Events since the last save (the game's AI chose the options): {shown}{more}")
    # ``scheduled`` is no longer printed: a player does not see an event before it fires (fog
    # audit row 34, PLAN Track 1 F5). The argument stays for callers; ``delayed`` stays for code
    # that needs it internally, never for the model's text.
    del scheduled
    return out
