"""Attack odds on the line: for each enemy province next to the army, what an attack from where the
divisions stand would face, and per enemy state the best place to hit it.

Counting divisions is not enough. The 2026-11 campaigns pushed fronts where the ratio looked fine
and the ground did not: across the Rhine, into hills behind a fort, ten divisions from one side.
And a division is not a division: a 10-width Chinese brigade at half organisation is not a
fresh 20-width Japanese one. So, for every enemy-held land province touching a province where own
divisions stand:

* **the ground**: the directions it can be attacked from, the divisions in each and whether that
  border is a river crossing (rivers.py); the attack multiplier from terrain, river (weighted by
  the divisions that cross), fort level and stacking past the playset's limit (combat_rules.py).
* **each side's power**: a division counts as its template's combat width over a standard 20
  (its size, read from the playset's units), times its organisation and its strength as shares of
  the best copy of its template (the save writes no maximum, condition.py), and for the defender
  times ``1 + DIG_IN_FACTOR x entrenchment``. Only as many divisions as the battle's combat width
  takes count, strongest first: the rest wait in reserve.
* **what the player can see of the defender**: a division fighting own divisions shows its bars
  in the battle window, so it counts exactly. Otherwise the game shows an *estimate* of enemy
  strength whose range narrows with army intel (``INTEL_LEVEL_*_STRENGTH_ESTIMATE_HALF_RANGE``);
  here the range follows intel.py's scale (exact from 70%, about +-80% at 5%), placed by a stable
  hash so its middle does not give the truth away. Below 5% nothing is known of the defender but
  its count: each is assumed a fresh standard division, not entrenched, with the widest range.
* **the effective ratio**: own power x the multiplier over the defender's power, with the range
  the estimate allows.

Still not counted, and said so: equipment and technology (attack and defence values per
battalion), experience, and the defender's supply (generals, air superiority and encirclement
are counted since #294). The ratio is a reading
a player makes from the map, the battle windows and the intel ledger, not a battle prediction.

Thresholds follow Clausewitz-MCP's micro engine (github.com/smerss/Clausewitz-MCP, MIT,
``calling/ragemicro.py``): attack at 1.15 effective or better, which there was tuned to "take
every opening" without throwing divisions at a river.
"""

from __future__ import annotations

import zlib
from collections import defaultdict
from dataclasses import dataclass, field

from .combat_rules import STANDARD_WIDTH

#: Effective ratio at which an attack is worth making, and the bands the brief names.
ATTACK = 1.15
STRONG = 2.0
PROBE = 0.8
#: Sectors the brief lists.
BRIEF_SECTORS = 6
#: How the defender is known: in a battle with own divisions, exact by intel, an estimate, or
#: nothing but its count.
SEEN_ORDER = ("battle", "exact", "estimate", "count only")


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
    #: Own divisions that fit the battle's width; the defender's power as a range and its middle.
    own_fit: int = 0
    foe_low: float = 0.0
    foe_high: float = 0.0
    foe_power: float = 0.0
    seen: str = "count only"

    @property
    def ratio(self) -> float:
        """Effective ratio at the middle of the estimate; infinity for an empty province."""
        if not self.foe or self.foe_power <= 0:
            return float("inf")
        return self.own_power * self.multiplier / self.foe_power

    @property
    def ratio_range(self) -> tuple[float, float]:
        if not self.foe or self.foe_low <= 0:
            return (float("inf"), float("inf"))
        attack = self.own_power * self.multiplier
        return (attack / self.foe_high, attack / self.foe_low)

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
    def ratio(self) -> float | None:
        """The best approach's effective ratio (power, ground and intel counted), None when empty."""
        if self.best is None:
            return None
        r = self.best.ratio
        return None if r == float("inf") else r

    @property
    def all_rivers(self) -> bool:
        return bool(self.approaches) and all(a.crosses_river for a in self.approaches)


def _key(a: Approach) -> tuple:
    ratio = a.ratio
    return (-(ratio if ratio != float("inf") else 1e9), -a.multiplier, a.foe, a.target)


class Power:
    """A division's power: size x organisation x strength, against its template's best copy."""

    def __init__(self, world, rules):
        from .battles import reference_maxima

        self.world = world
        self.rules = rules
        self.ref_org, self.ref_str = reference_maxima(world)
        self.battalions = getattr(world, "template_battalions", {}) or {}
        self._width: dict[tuple[str, str], float] = {}

    def width(self, d) -> float:
        k = (d.country, d.template)
        if k not in self._width:
            bats = self.battalions.get(k)
            w = self.rules.template_width(bats) if bats else 0.0
            self._width[k] = w if w > 0 else STANDARD_WIDTH
        return self._width[k]

    def shares(self, d) -> tuple[float, float]:
        k = (d.country, d.template)
        org = _share(d.organisation, self.ref_org.get(k))
        strength = _share(d.strength, self.ref_str.get(k))
        if strength is None and getattr(d, "manpower", None) is not None:
            strength = max(0.0, min(1.0, float(d.manpower)))
        return (1.0 if org is None else org, 1.0 if strength is None else strength)

    def of(self, d, defending: bool = False) -> float:
        org, strength = self.shares(d)
        p = self.width(d) / STANDARD_WIDTH * org * strength
        if defending:
            p *= 1.0 + self.rules["DIG_IN_FACTOR"] * max(0.0, float(getattr(d, "dig_in", 0) or 0))
            p *= 1.0 + self.rules.defence(getattr(d, "leader_defense", 0))
        else:
            p *= 1.0 + self.rules.offence(getattr(d, "leader_attack", 0))
        return p


def _share(value, reference) -> float | None:
    if value is None or not reference:
        return None
    return max(0.0, min(1.0, float(value) / reference))


def fit(items: list[tuple[float, float]], limit: float) -> tuple[float, int]:
    """The power of the strongest ``(power, width)`` items that fit ``limit`` (the first always
    does), and how many."""
    total, used, n = 0.0, 0.0, 0
    for p, w in sorted(items, key=lambda x: -x[0]):
        if n and used + w > limit:
            continue
        total += p
        used += w
        n += 1
    return total, n


def _intel(pic, tag: str) -> float | None:
    intel = (getattr(pic, "intel", None) or {}).get(tag)
    if intel is None or getattr(intel, "assumed", False):
        return None
    return getattr(intel, "army", None)


def defender(pic, power: Power, divs: list, limit: float, seed: str) -> tuple[float, float, float, str]:
    """The defender's power as the player can know it: ``(low, middle, high, how seen)``."""
    from . import intel as I

    engaged = getattr(pic, "engaged", set()) or set()
    holder = divs[0].country
    value = _intel(pic, holder)
    level = I.band(value, "army")
    if level == "unknown":
        # nothing but the count: fresh standard divisions, not entrenched
        n = min(len(divs), max(1, int(limit // STANDARD_WIDTH)))
        mid = float(n)
        known = sum(1 for d in divs if d.key in engaged)
        if known == len(divs):
            exact, _ = fit([(power.of(d, True), power.width(d)) for d in divs], limit)
            return exact, exact, exact, "battle"
        return mid * (1 - I.WIDEST), mid, mid * (1 + I.WIDEST), "count only"
    true, _ = fit([(power.of(d, True), power.width(d)) for d in divs], limit)
    if level == "exact" or all(d.key in engaged for d in divs):
        return true, true, true, "battle" if all(d.key in engaged for d in divs) else "exact"
    hw = I.half_width(value, "army")
    span = 2 * hw * true
    where = (zlib.crc32(seed.encode("utf-8")) % 1000) / 1000.0
    low = max(0.0, true - where * span)
    high = low + span
    return low, (low + high) / 2, high, "estimate"


def air_factor(share: float | None, impact: float) -> tuple[float, float, str]:
    """``(own factor, defender factor, words)`` from the attacker's share of the fighters over the
    region (airsup.py). The side under the other's air superiority loses up to
    ``ENEMY_AIR_SUPERIORITY_IMPACT`` (-35% in vanilla), scaled here by how far the share is from
    even, an approximation: the game weighs the superiority percentage, and AA, more finely."""
    if share is None:
        return 1.0, 1.0, ""
    if share > 0.5:
        cut = impact * (2 * share - 1)
        return 1.0, 1.0 + cut, f"your air {share:.0%}, defender {cut:+.0%}"
    if share < 0.5:
        cut = impact * (1 - 2 * share)
        return 1.0 + cut, 1.0, f"enemy air {1 - share:.0%}, you {cut:+.0%}"
    return 1.0, 1.0, ""


def approaches(pic, layer, rules, crossings, enemies: set[str] | None = None, *,
               air: dict[int, float | None] | None = None, encircled: set[int] = frozenset(),
               own_encircled: set[int] = frozenset()) -> list[Approach]:
    """Every enemy-held land province next to a province with own divisions, best first.

    ``air``: province -> the attacker's share of fighters over its strategic region (None or
    absent when unknown). ``encircled``: enemy provinces cut off from every capital and port
    (pockets.py), whose defenders fight at ``ENCIRCLED_PENALTY``. ``own_encircled``: own
    provinces cut off: divisions there out of supply attack at the same penalty."""
    world = pic.world
    if world is None or layer is None:
        return []
    if enemies is None:
        enemies = set(getattr(world, "enemies", None) or ())
        enemies -= {t for t, c in world.countries.items() if getattr(c, "capitulated", False)}
    power = Power(world, rules)
    own_at: dict[int, list] = defaultdict(list)
    for d in pic.own:
        p = layer.provinces.get(d.province)
        if p is not None and p.kind == "land":
            own_at[d.province].append(d)
    foe_at: dict[int, list] = defaultdict(list)
    for tag, divs in pic.contact.items():
        if tag in enemies:
            for d in divs:
                foe_at[d.province].append(d)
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
        limit = rules.width_limit(prov.terrain, len(dirs))
        mine = [d for src in dirs for d in own_at[src]]
        cut = 1.0 + rules["ENCIRCLED_PENALTY"]

        def mine_power(d, cut=cut):
            p = power.of(d)
            if d.province in own_encircled and (getattr(d, "out_of_supply_days", 0) or 0) > 0:
                p *= cut
            return p

        own_power, own_fit = fit([(mine_power(d), power.width(d)) for d in mine], limit)
        own_air, foe_air, air_words = air_factor((air or {}).get(t), rules["ENEMY_AIR_SUPERIORITY_IMPACT"])
        own_power *= own_air
        reasons = list(reasons)
        if air_words:
            reasons.append(air_words)
        foes = foe_at.get(t, [])
        a = Approach(t, layer.state_of(t), world.controller_of(t, layer), prov.terrain, fort, dirs,
                     len(mine), own_power, len(foes), mult, reasons, own_fit)
        if foes:
            a.foe_low, a.foe_power, a.foe_high, a.seen = defender(
                pic, power, foes, limit, f"{a.holder}:{t}:{getattr(pic, 'date', '')}")
            factor = foe_air * (cut if t in encircled else 1.0)
            if t in encircled:
                a.reasons.append(f"defender encircled {rules['ENCIRCLED_PENALTY']:+.0%}")
            a.foe_low, a.foe_power, a.foe_high = (a.foe_low * factor, a.foe_power * factor,
                                                  a.foe_high * factor)
        out.append(a)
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
        # one empty province, not an empty state: live 12-15 "Valladolid ... -> undefended" read as
        # the whole state free while 8 Nationalist divisions stood one province back
        return "empty province: walk in"
    if ratio >= STRONG:
        return "strong"
    if ratio >= ATTACK:
        return "worth attacking"
    if ratio >= PROBE:
        return "probe at most"
    return "do not attack"


def _ratio_words(a: Approach) -> str:
    fit_words = f", {a.own_fit} fit the width" if a.own_fit < a.own else ""
    if a.foe == 0:
        return (f"{a.own} divisions (power {a.own_power:.1f}{fit_words}) against nobody in that "
                "province as the save shows it")
    lo, hi = a.ratio_range
    foe = (f"{a.foe_power:.1f}" if a.foe_low == a.foe_high
           else f"{a.foe_low:.1f}-{a.foe_high:.1f}")
    rng = f" ({lo:.2f}-{hi:.2f})" if hi - lo >= 0.01 else ""
    return (f"{a.own} divisions (power {a.own_power:.1f}{fit_words}) against {a.foe} "
            f"(power {foe}, {a.seen}): {a.ratio:.2f}:1{rng} effective")


def _approach_words(a: Approach) -> str:
    dirs = len(a.directions)
    mods = ", ".join(a.reasons) if a.reasons else "no penalty"
    return (f"province {a.target} ({a.terrain or 'plains'}) from {dirs} direction{'s' * (dirs != 1)}: "
            f"{_ratio_words(a)}, ground x{a.multiplier:.2f}; {mods} -> {verdict(a.ratio)}")


def brief_lines(sectors: dict[int, SectorOdds], name_of, limit: int = BRIEF_SECTORS) -> list[str]:
    if not sectors:
        return []
    rows = sorted(sectors.values(), key=lambda s: _key(s.best))
    lines = ["  Attack odds (from where your divisions stand. Power = width/20 x organisation x "
             "strength, defender x entrenchment, only what fits the battle's width; the defender as "
             "the battle window or your army intel shows it; the ground by this playset's rules; "
             "generals, air superiority and encirclement counted. Equipment and experience are "
             "not):"]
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

    def num(x: float) -> float | None:
        return None if x == float("inf") else round(x, 2)

    return {
        "view": "odds",
        "note": ("power of a division = template combat width / 20 x organisation share x strength "
                 "share (shares of the best copy of its template); the defender's also x (1 + "
                 "entrenchment x DIG_IN_FACTOR). Only the strongest divisions that fit the battle's "
                 "combat width count. The defender is exact when it fights your divisions or your "
                 "army intel on its country is 70%+, an estimate range below that, and only its count "
                 "(fresh standard divisions assumed) under 5%. effective ratio = own power x the "
                 f"ground multiplier / defender power; {ATTACK} or better is worth attacking. Not "
                 "counted: equipment, technology, experience. An approach with no defender is one "
                 "empty province as of the save, not an empty state."),
        "sectors": [{
            "state": s.state, "name": name_of(s.state), "held_by": s.holder,
            "every_approach_crosses_a_river": s.all_rivers,
            "approaches": [{
                "province": a.target, "terrain": a.terrain or "plains", "fort": a.fort,
                "own_divisions": a.own, "own_fit_width": a.own_fit, "own_power": round(a.own_power, 2),
                "enemy_divisions_seen": a.foe, "enemy_known_by": a.seen if a.foe else None,
                "enemy_power": ([round(a.foe_low, 2), round(a.foe_high, 2)] if a.foe else None),
                "directions": [{"from_province": src, "divisions": n,
                                "river": ("none", "small", "large")[r]}
                               for src, (n, r) in sorted(a.directions.items())],
                "multiplier": round(a.multiplier, 2), "modifiers": a.reasons,
                "effective_ratio": num(a.ratio) if a.foe else None,
                "effective_ratio_range": [num(x) for x in a.ratio_range] if a.foe else None,
                "verdict": verdict(a.ratio)} for a in s.approaches[:8]],
        } for s in rows[:limit]],
    }
