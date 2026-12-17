"""What intel lets a player see of another country: a thin shim over fog.py (#246 items 3-4).

The game's rules are per item (``common/defines/00_defines.lua`` NIntel): divisions show as a
range from 5% army intel and exactly from 70%, factories from 10% / 50% civilian, ships from 10% /
80% navy, air wings from 0% / 70% air, and so on. fog.py reads that table from the installed
defines; this module keeps the old ``band`` / ``shown`` signatures for the readers that call them
(tiers.py, frontodds.py), mapping each intel kind to its headline item.

Before fog.py this module used one curve for everything (shown from 5%, exact at 70%, navy 80%),
which leaked factories at 5-10% civilian and hid them at 50-70%.
"""

from __future__ import annotations

from . import fog

#: The item each intel kind's single number stands for in the old callers.
HEADLINE = {"army": "divisions", "civilian": "factories", "navy": "ships", "air": "air_wings"}


def item_for(kind: str) -> str:
    return HEADLINE.get(kind, kind)


def __getattr__(name: str):
    # WIDEST: the half-width of the divisions range at its lowest intel, from the defines
    # (ARMY_ARMY_COUNT_INTEL_RANGE_AT_LOWEST_INTEL, 00_defines.lua NIntel); 1.0 (the cautious
    # reading fog uses) when the table is not read. frontodds.defender's count-only band uses it.
    if name == "WIDEST":
        found = fog.rule("divisions")
        return found.widest if found is not None else 1.0
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def half_width(value: float | None, kind: str = "army") -> float:
    """Half-width of the kind's headline range at this intel, as a share of the true value:
    ``widest`` at the item's MIN, falling linearly to 0 at its MAX (fog.show's interpolation)."""
    found = fog.rule(item_for(kind))
    if found is None or value is None:
        return 1.0
    if found.high is None or value >= found.high:
        return 0.0
    span = max(found.high - found.low, 1e-9)
    return found.widest * min(1.0, max(0.0, (found.high - value) / span))


def band(value: float | None, kind: str = "army") -> str:
    """exact, estimate or unknown, for the kind's headline item."""
    item = item_for(kind)
    if not fog.allowed(item, {fog.rule(item).kind if fog.rule(item) else kind: value}
                       if value is not None else None):
        return "unknown"
    found = fog.rule(item)
    return "exact" if fog.exact(item, {found.kind: value}) else "estimate"


def shown(true: int, value: float | None, seed: str, kind: str = "army") -> str:
    """The number as the game would show it at this intel: exact, a range, or unknown.

    ``seed`` is ``TAG|what|date``; the range is seeded by (tag, item, the newest save's date),
    so it agrees with the world tree's."""
    parts = seed.split("|")
    tag = parts[0] if parts else ""
    what = parts[1] if len(parts) > 1 else kind
    date = parts[-1] if len(parts) > 2 else ""
    item = item_for(kind)
    found = fog.rule(item)
    key = item if what in (kind, item, "army", "civilian", "navy", "air") else f"{item}.{what}"
    text = fog.show(key, true, tag, {found.kind if found else kind: value} if value is not None
                    else None, fog.latest_seed_date(date))
    plain = fog.untag(text)
    return "unknown" if plain == fog.HIDDEN else text
