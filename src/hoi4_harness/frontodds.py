"""Attack odds on the line: for each enemy province next to the army, what an attack from where the
divisions stand would face, and per enemy state the best place to hit it.

Counting divisions is not enough. The 2026-11 campaigns pushed fronts where the ratio looked fine
and the ground did not: across the Rhine, into hills behind a fort, ten divisions from one side.
Each of those cuts the attack (combat_rules.py), and the cuts add up: a small river and a forest
take 45% off before the first shot. So, for every enemy-held land province touching a province
where own divisions stand:

* the directions it can be attacked from (each own province next to it with divisions in it), the
  divisions in each and whether that border is a river crossing (rivers.py);
* the attack multiplier: terrain, river (weighted by the divisions that cross), fort level (land
  forts are public on the map) and stacking past the playset's limit;
* the effective ratio: own divisions, each weighted by how full it is, times the multiplier,
  against the enemy divisions seen in the province.

What it cannot see, and says: the defender's entrenchment (+2% a level in vanilla) and its
organisation and strength unless it is in a battle with own divisions (world._foreign_division's
fog rule), its air support and its templates. The ratio is a count ratio with the ground's
penalties applied, a reading a player makes from the map, not a battle prediction.

Thresholds follow Clausewitz-MCP's micro engine (github.com/smerss/Clausewitz-MCP, MIT,
``calling/ragemicro.py``): attack at 1.15 effective or better, which there was tuned to "take
every opening" without throwing divisions at a river.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

#: Effective ratio at which an attack is worth making, and the bands the brief names.
ATTACK = 1.15
STRONG = 2.0
PROBE = 0.8
#: Sectors the brief lists.
BRIEF_SECTORS = 6


@dataclass
class Approach:
    """An attack on one enemy province from the own provinces next to it."""

    target: int
    state: int | None
    holder: str
    terrain: str
    fort: int
    #: ``{own province: (divisions, river 0/1/2)}``
    directions: dict[int, tuple[int, int]]
    own: int
    own_power: float
    foe: int
    multiplier: float
    reasons: list[str]

    @property
    def ratio(self) -> float:
        """Effective ratio; infinity for an empty province."""
        return float("inf") if not self.foe else self.own_power * self.multiplier / self.foe

    @property
    def crosses_river(self) -> bool:
        return any(r for _, r in self.directions.values())


@dataclass
class SectorOdds:
    """An enemy state on the line: its approaches, the best first."""

    state: int
    holder: str
    approaches: list[Approach] = field(default_factory=list)

    @property
    def best(self) -> Approach | None:
        return self.approaches[0] if self.approaches else None

    @property
    def multiplier(self) -> float:
        """The best approach's multiplier: what an attack on this state can get at best."""
        return self.best.multiplier if self.best else 1.0

    @property
    def all_rivers(self) -> bool:
        return bool(self.approaches) and all(a.crosses_river for a in self.approaches)


def _key(a: Approach) -> tuple:
    ratio = a.ratio
    return (-(ratio if ratio != float("inf") else 1e9), -a.multiplier, a.foe, a.target)


def _fill(d) -> float:
    m = getattr(d, "manpower", None)
    return 1.0 if m is None else max(0.0, min(1.0, float(m)))


def approaches(pic, layer, rules, crossings, enemies: set[str] | None = None) -> list[Approach]:
    """Every enemy-held land province next to a province with own divisions, best first."""
    world = pic.world
    if world is None or layer is None:
        return []
    if enemies is None:
        enemies = set(getattr(world, "enemies", None) or ())
        enemies -= {t for t, c in world.countries.items() if getattr(c, "capitulated", False)}
    own_at: dict[int, list] = defaultdict(list)
    for d in pic.own:
        p = layer.provinces.get(d.province)
        if p is not None and p.kind == "land":
            own_at[d.province].append(d)
    foe_at: dict[int, int] = defaultdict(int)
    for tag, divs in pic.contact.items():
        if tag in enemies:
            for d in divs:
                foe_at[d.province] += 1
    targets: dict[int, dict[int, tuple[int, int]]] = defaultdict(dict)
    for src, divs in own_at.items():
        for t in layer.adjacent.get(src, ()):
            prov = layer.provinces.get(t)
            if prov is None or prov.kind != "land" or world.controller_of(t, layer) not in enemies:
                continue
            targets[t][src] = (len(divs), crossings.between(src, t) if crossings is not None else 0)
    out = []
    forts = getattr(world, "forts", {}) or {}
    for t, dirs in targets.items():
        prov = layer.provinces[t]
        fort = int(forts.get(t, 0) or 0)
        mult, reasons = rules.attack_multiplier(prov.terrain, dirs, fort)
        power = sum(_fill(d) for src in dirs for d in own_at[src])
        out.append(Approach(t, layer.state_of(t), world.controller_of(t, layer), prov.terrain, fort,
                            dirs, sum(n for n, _ in dirs.values()), power, foe_at.get(t, 0), mult, reasons))
    out.sort(key=_key)
    return out


def by_sector(found: list[Approach]) -> dict[int, SectorOdds]:
    sectors: dict[int, SectorOdds] = {}
    for a in found:
        if a.state is None:
            continue
        sectors.setdefault(a.state, SectorOdds(a.state, a.holder)).approaches.append(a)
    for s in sectors.values():
        s.approaches.sort(key=_key)
    return sectors


def verdict(ratio: float) -> str:
    if ratio == float("inf"):
        return "undefended"
    if ratio >= STRONG:
        return "strong"
    if ratio >= ATTACK:
        return "worth attacking"
    if ratio >= PROBE:
        return "probe at most"
    return "do not attack"


def _ratio_words(a: Approach) -> str:
    if a.foe == 0:
        return f"{a.own} against none seen"
    return f"{a.own} against {a.foe}, {a.ratio:.2f}:1 effective"


def _approach_words(a: Approach) -> str:
    dirs = len(a.directions)
    mods = ", ".join(a.reasons) if a.reasons else "no penalty"
    return (f"province {a.target} ({a.terrain or 'plains'}) from {dirs} direction{'s' * (dirs != 1)}: "
            f"{_ratio_words(a)} (x{a.multiplier:.2f}: {mods}) -> {verdict(a.ratio)}")


def brief_lines(sectors: dict[int, SectorOdds], name_of, limit: int = BRIEF_SECTORS) -> list[str]:
    if not sectors:
        return []
    rows = sorted(sectors.values(), key=lambda s: _key(s.best))
    lines = ["  Attack odds (from where your divisions stand; terrain, river crossings, forts and "
             "stacking by this playset's rules; divisions count alike whatever their template, and enemy "
             "entrenchment is not visible, so check the front report's win rates before trusting a "
             "ratio):"]
    for s in rows[:limit]:
        b = s.best
        tail = ""
        if s.all_rivers:
            tail = "; every approach crosses a river"
        elif b.crosses_river is False and any(a.crosses_river for a in s.approaches[1:]):
            tail = "; the other approaches cross a river"
        lines.append(f"    {name_of(s.state)} ({s.holder}): best at {_approach_words(b)}{tail}")
    if len(rows) > limit:
        lines.append(f"    ... {len(rows) - limit} more sectors: inspect_world view=odds")
    return lines


def view(sectors: dict[int, SectorOdds], name_of, limit: int = 60) -> dict:
    rows = sorted(sectors.values(), key=lambda s: _key(s.best))
    return {
        "view": "odds",
        "note": ("effective ratio = own divisions (weighted by how full they are) x the attack "
                 f"multiplier / enemy divisions seen; {ATTACK} or better is worth attacking. The "
                 "multiplier adds terrain, river crossings (for the divisions that cross), land "
                 "forts and stacking past the limit. Enemy entrenchment, organisation and air "
                 "support are not visible and not included."),
        "sectors": [{
            "state": s.state, "name": name_of(s.state), "held_by": s.holder,
            "every_approach_crosses_a_river": s.all_rivers,
            "approaches": [{
                "province": a.target, "terrain": a.terrain or "plains", "fort": a.fort,
                "own_divisions": a.own, "enemy_divisions_seen": a.foe,
                "directions": [{"from_province": src, "divisions": n,
                                "river": ("none", "small", "large")[r]}
                               for src, (n, r) in sorted(a.directions.items())],
                "multiplier": round(a.multiplier, 2), "modifiers": a.reasons,
                "effective_ratio": None if a.foe == 0 else round(a.ratio, 2),
                "verdict": verdict(a.ratio)} for a in s.approaches[:8]],
        } for s in rows[:limit]],
    }
