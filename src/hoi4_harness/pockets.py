"""Pockets and encirclements: which divisions are cut off on the map, and which provinces, taken,
would cut more off.

A front order pushes along a line; it never asks where the line is thin enough to close behind
the enemy. One province almost never cuts a front, so the search runs over sets of one, two and
three provinces and keeps the smallest set that traps the most divisions. The search and its
shape (candidates at the line and a few rings behind it, undefended ones first) are
Clausewitz-MCP's (github.com/smerss/Clausewitz-MCP, MIT, ``calling/doctrine.py`` ``find_pockets``
/ ``find_cut``), moved from the process's memory onto the save.

**Cut off** means: no path over land (or a strait) held by the same side reaches that side's
supply. Supply here is a capital state or a province with a naval base, because supply also comes
in by sea: Clausewitz-MCP's author found a "pocket" sitting at 108% supply through a port. Being
cut off on the map is not yet starving: a division carries a few days of supply, and only once
it is out of supply does it fight at ``ENCIRCLED_PENALTY`` (-30% in vanilla). The save shows that
for the player's own divisions (``out_of_supply_days``), not for the enemy's.

Both sides are read the same way: enemy pockets are targets, the player's own pockets are a
breakout to make before the supply runs out.
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
from itertools import combinations

#: The largest set of provinces a cut may need, the candidates searched, and how deep behind the
#: line they may lie.
MAX_TILES = 3
MAX_CANDIDATES = 12
DEPTH = 3
BRIEF_CUTS = 2


@dataclass
class Pocket:
    provinces: set[int]
    divisions: int
    states: list[int] = field(default_factory=list)
    #: Own pockets only: the most days any of its divisions has been out of supply.
    out_of_supply_days: int = 0


@dataclass
class Cut:
    provinces: tuple[int, ...]
    states: list[int]
    trapped: int
    pocket_states: list[int]
    defenders: int


class Theatre:
    """One side's land, its supply anchors and its divisions, on the province graph."""

    def __init__(self, land: set[int], adjacent, anchors: set[int], divisions: Counter,
                 capitals: set[int] = frozenset()):
        self.land = land
        self.adjacent = adjacent
        self.anchors = anchors & land
        self.divisions = divisions
        #: Capital-state provinces: never a cut, because a country that loses its capital moves it.
        self.capitals = set(capitals) & land

    def neighbours(self, p: int):
        return self.adjacent(p)

    def _cut_off(self, start: int, exclude: set[int], supplied: set[int]) -> set[int] | None:
        """The component of ``start`` within the side's land minus ``exclude``, or None as soon as
        it reaches an anchor or a province already found supplied (then everything walked is
        supplied too, which keeps a whole-map pass linear)."""
        seen, queue = {start}, deque([start])
        while queue:
            p = queue.popleft()
            if p in self.anchors or p in supplied:
                supplied |= seen
                return None
            for n in self.neighbours(p):
                if n in self.land and n not in exclude and n not in seen:
                    seen.add(n)
                    queue.append(n)
        return seen

    def pockets(self, exclude: set[int] = frozenset(), starts=None) -> list[set[int]]:
        """Components cut off from every anchor that hold a division. ``starts`` limits the search
        to the components of those provinces (a cut only changes the ones next to it)."""
        out, done, supplied = [], set(exclude), set()
        for p in (self.land if starts is None else starts):
            if p in done or p in supplied or p not in self.land:
                continue
            comp = self._cut_off(p, exclude, supplied)
            if comp is None:
                continue
            done |= comp
            if any(self.divisions.get(q) for q in comp):
                out.append(comp)
        return out

    def trapped_by(self, tiles: set[int], already: set[int]) -> tuple[int, set[int]]:
        """Divisions newly cut off if ``tiles`` were taken, and the provinces they would stand in."""
        starts = {n for t in tiles for n in self.neighbours(t) if n in self.land and n not in tiles}
        trapped, where = 0, set()
        for comp in self.pockets(set(tiles), starts):
            new = comp - already
            n = sum(self.divisions.get(q, 0) for q in new)
            if n:
                trapped += n
                where |= new
        return trapped, where


def theatre_for(world, layer, side: set[str], divisions, capital_states: set[int]) -> Theatre:
    """``side``'s land (provinces it controls), anchors (its capital states' provinces and its
    ports) and division count per province."""
    land = {p for p, prov in layer.provinces.items()
            if prov.kind == "land" and world.controller_of(p, layer) in side}
    capitals = {p for s in capital_states if s in layer.states for p in layer.states[s].provinces}
    anchors = capitals | {p for p, level in (getattr(world, "ports", {}) or {}).items() if level}
    count = Counter(d.province for d in divisions)

    def adjacent(p: int):
        yield from layer.adjacent.get(p, ())
        yield from layer.straits.get(p, ())

    return Theatre(land, adjacent, anchors, count, capitals)


def find_pockets(th: Theatre, layer) -> list[Pocket]:
    out = []
    for comp in th.pockets():
        states = sorted({s for s in (layer.state_of(p) for p in comp) if s is not None})
        out.append(Pocket(comp, sum(th.divisions.get(p, 0) for p in comp), states))
    out.sort(key=lambda pk: -pk.divisions)
    return out


def find_cuts(th: Theatre, layer, attackers: set[int], limit: int = BRIEF_CUTS,
              max_tiles: int = MAX_TILES, max_candidates: int = MAX_CANDIDATES,
              depth: int = DEPTH) -> list[Cut]:
    """The smallest sets of the side's provinces that, taken, cut off the most of its divisions.

    ``attackers`` are the provinces the other side's divisions stand in: the candidates are the
    side's provinces next to them and up to ``depth`` - 1 rings behind those, undefended first."""
    already = set().union(*th.pockets()) if th.land else set()
    front = {n for a in attackers for n in th.neighbours(a) if n in th.land}
    ring, frontier = set(), set(front)
    for _ in range(max(0, depth - 1)):
        frontier = {n for q in frontier for n in th.neighbours(q)
                    if n in th.land and n not in front and n not in ring}
        ring |= frontier
        if not frontier:
            break
    cands = sorted((front | ring) - th.capitals,
                   key=lambda q: (q not in front, th.divisions.get(q, 0), q))[:max_candidates]
    for k in range(1, max_tiles + 1):
        found = []
        for combo in combinations(cands, k):
            trapped, where = th.trapped_by(set(combo), already)
            if trapped:
                defenders = sum(th.divisions.get(q, 0) for q in combo)
                found.append((trapped, -defenders, combo, where))
        if found:
            found.sort(key=lambda f: (-f[0], -f[1], f[2]))
            out, used = [], set()
            for trapped, neg_def, combo, where in found:
                if where & used:
                    continue                 # the same pocket by another cut
                used |= where
                out.append(Cut(combo, sorted({s for s in map(layer.state_of, combo) if s is not None}),
                               trapped, sorted({s for s in map(layer.state_of, where) if s is not None}),
                               -neg_def))
                if len(out) >= limit:
                    break
            return out
    return []


@dataclass
class Encirclement:
    """What the brief and the controller use: enemy pockets, cuts that would make more, and the
    player's own divisions cut off."""

    enemy_pockets: list[Pocket] = field(default_factory=list)
    cuts: list[Cut] = field(default_factory=list)
    own_pockets: list[Pocket] = field(default_factory=list)

    def cut_gain(self, state: int) -> int:
        """Divisions a cut through ``state`` would trap (the best cut it is part of), else 0."""
        return max((c.trapped for c in self.cuts if state in c.states), default=0)


def read(pic, layer, friends: set[str] = frozenset()) -> Encirclement:
    """Both sides' pockets and the enemy's best cuts, from a world picture."""
    world = pic.world
    if world is None or layer is None:
        return Encirclement()
    enemies = set(getattr(world, "enemies", None) or ())
    enemies -= {t for t, c in world.countries.items() if getattr(c, "capitulated", False)}
    if not enemies:
        return Encirclement()
    capitals = {t: getattr(c, "capital", None) for t, c in world.countries.items()}
    foe_divs = [d for t, divs in pic.contact.items() if t in enemies for d in divs]
    foe = theatre_for(world, layer, enemies, foe_divs, {capitals[t] for t in enemies if capitals.get(t)})
    side = {pic.me, *friends}
    own_caps = {getattr(world, "capital", None)} | {capitals.get(t) for t in friends}
    mine = theatre_for(world, layer, side, pic.own, {c for c in own_caps if c})
    own_pockets = find_pockets(mine, layer)
    oos = {d.province: max(getattr(d, "out_of_supply_days", 0) or 0, 0) for d in pic.own}
    for pk in own_pockets:
        pk.out_of_supply_days = max((oos.get(p, 0) for p in pk.provinces), default=0)
    attackers = {d.province for d in pic.own}
    return Encirclement(find_pockets(foe, layer), find_cuts(foe, layer, attackers), own_pockets)


def _states(states: list[int], name_of, limit: int = 3) -> str:
    names = [name_of(s) for s in states[:limit]]
    return ", ".join(names) + (f" and {len(states) - limit} more" if len(states) > limit else "")


def brief_lines(enc: Encirclement, name_of) -> list[str]:
    lines = []
    for c in enc.cuts:
        where = ", ".join(f"province {p}" for p in c.provinces)
        lines.append(f"  Encirclement: taking {where} ({_states(c.states, name_of)}) would cut off "
                     f"{c.trapped} enemy division{'s' * (c.trapped != 1)} in "
                     f"{_states(c.pocket_states, name_of)} from every capital and port; "
                     f"{c.defenders} defend{'s' * (c.defenders == 1)} the cut. Push there "
                     f"(set_front_order push on {_states(c.states, name_of)})")
    for pk in enc.enemy_pockets[:3]:
        lines.append(f"  Enemy pocket: {pk.divisions} division{'s' * (pk.divisions != 1)} in "
                     f"{_states(pk.states, name_of)} cut off from every capital and port; once out "
                     "of supply they fight at -30%, so reduce it before it breaks out")
    for pk in enc.own_pockets[:3]:
        days = (f", out of supply for {pk.out_of_supply_days} days" if pk.out_of_supply_days
                else "")
        lines.append(f"  YOUR divisions cut off: {pk.divisions} in {_states(pk.states, name_of)}, no "
                     f"land path to your capital or a port{days}. Break out (attack toward your "
                     "line) or they starve")
    return lines


def view(enc: Encirclement, name_of) -> dict:
    return {
        "view": "pockets",
        "note": ("cut off = no path over land or a strait, held by the same side, to that side's "
                 "capital state or a naval base. Not yet starving: divisions carry a few days of "
                 "supply; out of supply they fight at the encircled penalty (-30% in vanilla)."),
        "cuts": [{"provinces": list(c.provinces), "states": [name_of(s) for s in c.states],
                  "would_trap": c.trapped, "pocket_states": [name_of(s) for s in c.pocket_states],
                  "defenders_on_the_cut": c.defenders} for c in enc.cuts],
        "enemy_pockets": [{"divisions": pk.divisions, "states": [name_of(s) for s in pk.states],
                           "provinces": sorted(pk.provinces)[:40]} for pk in enc.enemy_pockets],
        "own_pockets": [{"divisions": pk.divisions, "states": [name_of(s) for s in pk.states],
                         "out_of_supply_days": pk.out_of_supply_days,
                         "provinces": sorted(pk.provinces)[:40]} for pk in enc.own_pockets],
    }
