"""City names to states (#565): "who holds Paris now?" means the state with the Paris victory point.

The names are the playset's English localisation (``VICTORY_POINTS_<province>: "Paris"``, and a
country's own ``POL_VICTORY_POINTS_<province>: "Warszawa"``); the province's state comes from the
index's ``StateInfo.provinces``. A state name wins over a city name, and the game's own name for a
province wins over a country's name for another one. Names are matched without diacritics. Two
cities of one name (Birmingham) are both looked at in free text; an explicit look takes neither.

Free text is guarded two ways, because people type in lower case ("who holds paris?") and a
capitalisation rule would miss them: names under four letters never match ("van", "hue"), and
:data:`COMMON_WORDS` never match. An explicit ``look view=now id=Nice`` is subject to neither.
"""

from __future__ import annotations

import re
import unicodedata

#: As prelook.MIN_NAME for state names.
MIN_NAME = 4
#: Victory point names that are ordinary words in chat. The first two lines are the 1.20 names
#: that also occur in lower case in the game's own English text; the last is picked by hand.
COMMON_WORDS = frozenset((
    "hull", "liege", "male", "mobile", "nice", "phoenix", "providence", "ruse", "split", "thorn",
    "tours", "wake", "wean",
    "batman", "cork", "midway", "natal", "perm", "sedan", "tabor", "trent",
))
#: Letters NFKD does not decompose, and the typographic apostrophe.
_PLAIN = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "ı": "i", "\u2019": "'"})
_KEY = re.compile(r'^\s*([A-Z][A-Z0-9]{2}_)?VICTORY_POINTS_(\d+):\d*\s*"([^"]+)"', re.M)


def _fold_with_offsets(text: str) -> tuple[str, list[int]]:
    """``text`` casefolded without diacritics, and for each character its place in ``text``."""
    out, where = [], []
    for i, char in enumerate(text):
        for c in unicodedata.normalize("NFKD", char).casefold().translate(_PLAIN):
            if not unicodedata.combining(c):
                out.append(c)
                where.append(i)
    return "".join(out), where


def fold(text: str) -> str:
    return _fold_with_offsets(text)[0]


def _read(index) -> dict[str, tuple[int, ...]]:
    playset = getattr(index, "playset", None)
    states = getattr(index, "states", None) or {}
    if playset is None or not states:
        return {}
    province = {p: int(sid) for sid, info in states.items() if str(sid).isdigit()
                for p in info.provinces}
    # The files the game keeps these in; reading all of the localisation would take seconds.
    files = [p for p in playset.layered("localisation", "*.yml")
             if "english" in p.as_posix().lower()
             and ("victory" in p.name.lower() or "state" in p.name.lower())]
    files.sort(key=lambda p: "replace" in p.parent.parts)
    keys: dict[tuple[str, str], str] = {}
    for path in files:
        replacing = "replace" in path.parent.parts
        for tag, pid, name in _KEY.findall(path.read_text(encoding="utf-8-sig", errors="replace")):
            if replacing or (tag, pid) not in keys:
                keys[(tag, pid)] = name
    own: dict[str, set[int]] = {}
    other: dict[str, set[int]] = {}
    for (tag, pid), name in keys.items():
        if pid in province:
            (other if tag else own).setdefault(fold(name.strip()), set()).add(province[pid])
    named: dict[str, set[int]] = {}
    for sid, info in states.items():
        if str(sid).isdigit():
            named.setdefault(fold(info.name), set()).add(int(sid))
    table = {**other, **own}
    table.update({name: named[name] for name in table if name in named})
    return {name: tuple(sorted(ids)) for name, ids in table.items() if name}


def _table(index) -> tuple[dict[str, tuple[int, ...]], re.Pattern | None]:
    cache = getattr(index, "_city_names", None)
    if cache is None:
        table = _read(index)
        free = sorted((n for n in table if len(n) >= MIN_NAME and n not in COMMON_WORDS),
                      key=len, reverse=True)         # "new york" before "york"
        pattern = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, free)) + r")(?!\w)") \
            if free else None
        cache = (table, pattern)
        try:
            index._city_names = cache
        except AttributeError:
            pass
    return cache


def find(text: str, index) -> list[tuple[int, int, str, tuple[int, ...]]]:
    """``(start, end, name as written, state ids)`` for each city ``text`` names."""
    table, pattern = _table(index)
    if pattern is None or not text:
        return []
    folded, where = _fold_with_offsets(text)
    out = []
    for m in pattern.finditer(folded):
        start, end = where[m.start()], where[m.end() - 1] + 1
        out.append((start, end, text[start:end], table[m.group()]))
    return out


def state_of(name: str, index) -> int | None:
    """The state of the city ``name``; None when no city, or cities in two states, have it."""
    ids = _table(index)[0].get(fold(str(name).strip()), ())
    return ids[0] if len(ids) == 1 else None
