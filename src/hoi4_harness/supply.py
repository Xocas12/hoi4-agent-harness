"""Supply bottlenecks: the weakest railway between the capital and each hub that feeds divisions
short of supply (#246 item 22).

Supply flows from the capital along railways to the hubs and from the hubs to the divisions. The
save gives the railway level and hub level per province (world.logistics) and each division's
supply ratio; the map gives which provinces touch. This walks the player's own railway provinces
from the capital outward keeping the widest path (the highest lowest level on the way), and for
each hub in a state where a division is under 70% supply reports that lowest level: 0 means the
hub has no railway to the capital through land the player holds. An approximation: the save keeps
one railway level per province, not per link.
"""

from __future__ import annotations

import heapq

LOW_SUPPLY = 70.0


def widest(world, me: str, layer, capital_state: int) -> dict[int, int]:
    """Province -> the best lowest railway level on a path from the capital (own provinces only)."""
    rail = {p: r for p, (_hub, r) in world.logistics.items() if r}
    found = layer.states.get(capital_state) if layer is not None else None
    sources = [p for p in getattr(found, "provinces", []) or [] if rail.get(p)]
    best: dict[int, int] = {}
    heap = [(-rail[p], p) for p in sources]
    heapq.heapify(heap)
    while heap:
        neg, p = heapq.heappop(heap)
        level = -neg
        if best.get(p, -1) >= level:
            continue
        best[p] = level
        for q in layer.neighbours(p, straits=False):
            r = rail.get(q)
            if not r or world.controller_of(q, layer) != me:
                continue
            through = min(level, r)
            if best.get(q, -1) < through:
                heapq.heappush(heap, (-through, q))
    return best


def bottlenecks(world, me: str, layer, capital_state: int | None, divisions) -> list[tuple[int, int, int]]:
    """(hub province, its state, lowest railway level to the capital) for each own hub in a state
    holding a division under LOW_SUPPLY, worst first."""
    if layer is None or capital_state is None or not world.logistics:
        return []
    short = {d.state for d in divisions if d.supply is not None and d.supply < LOW_SUPPLY}
    if not short:
        return []
    best = widest(world, me, layer, capital_state)
    out = []
    for p, (hub, _rail) in world.logistics.items():
        state = layer.state_of(p)
        if hub and state in short and world.controller_of(p, layer) == me:
            out.append((p, state, best.get(p, 0)))
    return sorted(out, key=lambda t: (t[2], t[0]))


def brief_lines(found: list[tuple[int, int, int]], name_of, top: int = 3) -> list[str]:
    weak = [f for f in found if f[2] <= 2][:top]
    if not weak:
        return []
    bits = [f"{name_of(state)} hub: " + ("NO railway to the capital through your land" if level == 0
                                         else f"railway level {level} at its weakest")
            for _p, state, level in weak]
    return ["  Supply: divisions under 70% supply; " + "; ".join(bits)
            + ". No tool queues a railway (the game's AI builds them); a supply hub nearer the "
            "front (queue_province_building supply_hub) or fewer divisions on the weak line helps."]
