"""What intel lets a player see of another country, by the game's rules (#246 items 3-4).

Fair play: the model may see no more than a human player without debug mode. The save and the
mod know every country's exact numbers; the game shows them by intel level:

* below 5% (or with no intel reading at all): unknown;
* from 5%: a range, about plus or minus 80% wide at 5% and narrowing as intel rises;
* from 70% (navy 80%): exact (wiki Intel, "Army intel effects"; the 1.20 defines
  ARMY_TEMPLATE_UNIT_COUNT_INTEL_MIN/MAX 0.5/0.7).

Before this, 33-66% printed the true number rounded to 5 ("~140"), 66% counted as exact, a country
with no intel line was assumed to sit at 40%, and the daily war line printed every enemy's exact
division total at any intel.

The range does not sit centred on the truth (that would give it away): a stable hash of the
country, the kind and the date picks where the true value falls inside it, so two looks at one
save agree and the next save moves it.
"""

from __future__ import annotations

import zlib

#: Intel from which a number is shown exactly, by kind.
EXACT = {"army": 0.70, "air": 0.70, "civilian": 0.70, "navy": 0.80}
#: Below this nothing is shown.
SEEN = 0.05
#: Half-width of the range, as a share of the true value, at SEEN intel.
WIDEST = 0.80


def band(value: float | None, kind: str = "army") -> str:
    """exact, estimate or unknown."""
    if value is None or value < SEEN:
        return "unknown"
    return "exact" if value >= EXACT.get(kind, 0.70) else "estimate"


def half_width(value: float, kind: str = "army") -> float:
    exact = EXACT.get(kind, 0.70)
    if value >= exact:
        return 0.0
    share = (exact - max(value, SEEN)) / (exact - SEEN)
    return max(0.0, min(WIDEST, WIDEST * share))


def shown(true: int, value: float | None, seed: str, kind: str = "army") -> str:
    """The number as the game would show it at this intel: exact, a range, or unknown."""
    level = band(value, kind)
    if level == "unknown":
        return "unknown"
    if level == "exact":
        return str(true)
    width = 2 * half_width(value, kind) * max(true, 1)
    where = (zlib.crc32(seed.encode("utf-8")) % 1000) / 1000.0
    low = max(0, round(true - where * width))
    high = max(low, round(low + width))
    return f"{low}-{high}" if high > low else f"~{low}"
