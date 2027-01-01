"""Air superiority by strategic region, as the air map's three colours (#246 item 9).

No trigger or variable gives a region's air superiority, so this ESTIMATES it from the save's
``strategic_air`` block: fighters (fighter, heavy fighter, interceptor, carrier fighter) on air
superiority or interception, the player's and its faction's against its enemies', per region.
Fair play: only regions the player's own wings fly a mission in, where the game shows it the
colour; and only the colour band, never the enemy's plane count. The game weighs agility,
detection and more; a plane count is the rough part, so the brief says "estimate".
"""

from __future__ import annotations

FIGHTERS = frozenset({"fighter", "heavy fighter", "interceptor", "cv fighter", "cv_fighter"})
SUPERIORITY = frozenset({"air_superiority", "interception"})
#: The air map's colours: under 40% the enemy's, 40-60% contested, over 60% yours.
LOW, HIGH = 0.4, 0.6


def region_names(index) -> dict[int, str]:
    """The playset's strategic region names, read once per index. The cache holds the index: an
    ``id()`` alone can be a collected index's address again (#1528)."""
    if index is None:
        return {}
    from .savescan import cached

    return cached(index, "region_names", _read_names)


def _read_names(index) -> dict[int, str]:
    try:
        from .pathchoice import _clean, _localisation
        from .regions import name_regions, read_regions

        regions = read_regions(index.playset)
        name_regions(regions, lambda keys: _localisation(index, keys))
        return {rid: _clean(r.name) for rid, r in regions.items() if r.name}
    except Exception:  # noqa: BLE001 - no map files: region numbers
        return {}


def _fighters_by_region(rows: list[dict]) -> dict[int, int]:
    out: dict[int, int] = {}
    for w in rows:
        if w.get("type") in FIGHTERS and w.get("mission") in SUPERIORITY and w.get("region"):
            out[w["region"]] = out.get(w["region"], 0) + int(w.get("planes") or 0)
    return out


def estimate(air: dict[str, list[dict]], me: str, friends: set[str], foes: set[str]
             ) -> list[tuple[int, float | None]]:
    """(region, our share of the fighters or None when neither side has any) for each region a
    wing of ``me`` flies a mission in, ``air`` holding each country's wings (world_full.read_air)."""
    mine = [w for w in air.get(me, []) if w.get("region") and w.get("mission") != "idle"]
    regions = sorted({w["region"] for w in mine})
    ours: dict[int, int] = {}
    theirs: dict[int, int] = {}
    for tag, rows in air.items():
        target = ours if tag == me or tag in friends else theirs if tag in foes else None
        if target is None:
            continue
        for region, n in _fighters_by_region(rows).items():
            target[region] = target.get(region, 0) + n
    out = []
    for r in regions:
        a, b = ours.get(r, 0), theirs.get(r, 0)
        out.append((r, a / (a + b) if a + b else None))
    return out


def band(share: float | None) -> str:
    if share is None:
        return "no fighters either side"
    if share < LOW:
        return "ENEMY's (red)"
    if share > HIGH:
        return "yours (green)"
    return "contested (yellow)"


def brief_lines(found: list[tuple[int, float | None]], names: dict[int, str], top: int = 5) -> list[str]:
    if not found:
        return []
    bits = [f"{names.get(r) or f'region {r}'} {band(s)}" for r, s in found[:top]]
    return ["  Air over your missions (estimate from fighters on superiority/interception): "
            + "; ".join(bits) + (f" (+{len(found) - top} more)" if len(found) > top else "")]


def overloaded(rows: list[dict], capacity: dict[int, int]) -> list[tuple[int | None, int, int]]:
    """(state, planes, capacity) for each of the player's air bases holding more planes than its
    capacity (#246 item 9): the wings past it fly less."""
    by_base: dict[int, list] = {}
    for w in rows:
        if w.get("air_base"):
            by_base.setdefault(w["air_base"], []).append(w)
    out = []
    for base, wings in by_base.items():
        planes = sum(int(w.get("planes") or 0) for w in wings)
        cap = capacity.get(base)
        if cap and planes > cap:
            out.append((wings[0].get("state"), planes, cap))
    return sorted(out, key=lambda t: -(t[1] - t[2]))


def overload_lines(found: list[tuple[int | None, int, int]], name_of, top: int = 3) -> list[str]:
    if not found:
        return []
    bits = [f"{name_of(state)} {planes} planes for {cap}" for state, planes, cap in found[:top]]
    return ["  Air bases OVERLOADED (wings past capacity fly less; spread them or build air bases): "
            + "; ".join(bits)]
