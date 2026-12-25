"""Air and navy support for the land front (``micro_support`` in the profile).

The ground controller decides where to attack; this decides where the fighters and the fleet go to
help, through the same standing orders the LLM has (``set_region_order``, ``steer_navy``):

* **air**: each land strategic region where the front runs gets a score from the divisions in
  contact there, more where they attack and more where the air is contested or the enemy's (the
  air map's colour, airsup.py). The best ``AIR_REGIONS`` get ``air_superiority``. Nothing is sent
  without own fighters.
* **navy**: a sea region whose coast holds both an own (or faction) port and enemy coast is the
  water between the two: the best ``SEA_REGIONS`` get ``dominate``, which also screens own coast
  from naval invasions. With submarines, the biggest enemy's convoys get ``raiding more``.

Only the orders this module gave are ever cleared (``support_orders.json``): an order the LLM gave
stays. A region keeps its order while it ranks within one place of the cut, so the orders do not
flap from one turn to the next.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from ..types import ActionCall

AIR_REGIONS = 2
SEA_REGIONS = 2
OWN_FILE = "support_orders.json"
FIGHTERS = frozenset({"fighter", "heavy fighter", "interceptor", "cv fighter", "cv_fighter"})
ATTACKING = frozenset({"push", "attack", "probe"})


@dataclass
class SupportPicture:
    """What the planner reads; built from the world in ``picture`` and by hand in tests."""

    #: land region id -> [(own divisions, foe divisions, the standing order on the sector)]
    land: dict[int, list[tuple[int, int, str]]] = field(default_factory=dict)
    #: region id -> own share of the fighters (None: neither side flies there; missing: unknown)
    air: dict[int, float | None] = field(default_factory=dict)
    #: sea region id -> (own ports on its coast, enemy coast provinces)
    sea: dict[int, tuple[int, int]] = field(default_factory=dict)
    fighters: int = 0
    ships: int = 0
    submarines: int = 0
    #: the enemy whose convoys are worth hunting (the biggest by states), None at peace
    main_enemy: str | None = None
    names: dict[int, str] = field(default_factory=dict)


def air_scores(pic: SupportPicture) -> list[tuple[int, float, str]]:
    out = []
    for rid, sectors in pic.land.items():
        score = 0.0
        attacking = 0
        for own, foe, order in sectors:
            weight = 2.0 if order in ATTACKING else 1.0
            attacking += order in ATTACKING
            score += weight * (own + foe)
        share = pic.air.get(rid, 0.5)
        if share is None or share < 0.4:
            score *= 1.5
            sky = "enemy air" if share is not None else "empty sky"
        elif share > 0.8:
            score *= 0.5
            sky = "own air"
        else:
            sky = "contested air"
        if score > 0:
            why = (f"{attacking} attacking sector(s), " if attacking else "") + sky
            out.append((rid, score, why))
    return sorted(out, key=lambda t: (-t[1], t[0]))


def sea_scores(pic: SupportPicture) -> list[tuple[int, float, str]]:
    out = [(rid, float(min(ports, 6) + min(foe, 12) / 2), f"{ports} own port(s), {foe} enemy coast")
           for rid, (ports, foe) in pic.sea.items() if ports and foe]
    return sorted(out, key=lambda t: (-t[1], t[0]))


def _choose(ranked: list[tuple[int, float, str]], held: set[int], limit: int) -> dict[int, str]:
    """The top ``limit``, but a held region ranking just past the cut keeps its place."""
    top = {rid: why for rid, _s, why in ranked[:limit]}
    for rid, _s, why in ranked[limit:limit + 1]:
        if rid in held:
            dropped = next((r for r in reversed(list(top)) if r not in held), None)
            if dropped is not None:
                top.pop(dropped)
                top[rid] = why
    return top


def plan(pic: SupportPicture, ours: dict[str, str]) -> list[tuple[ActionCall, str, str]]:
    """(call, key in ``ours``, value) for each order to give; value "" means the key is dropped."""
    calls: list[tuple[ActionCall, str, str]] = []

    def region(rid: int, order: str, why: str, key_prefix: str) -> None:
        name = pic.names.get(rid, str(rid))
        calls.append((ActionCall("set_region_order", {"region": str(rid), "order": order},
                                 rationale=f"micro support: {name} {order}" + (f" ({why})" if why else "")),
                      f"{key_prefix}{rid}", "" if order == "clear" else order))

    for prefix, ranked, limit, order, have in (
            ("air:", air_scores(pic), AIR_REGIONS, "air_superiority", pic.fighters > 0),
            ("sea:", sea_scores(pic), SEA_REGIONS, "dominate", pic.ships > 0)):
        held = {int(k[len(prefix):]) for k in ours if k.startswith(prefix)}
        want = _choose(ranked, held, limit) if have else {}
        for rid, why in want.items():
            if rid not in held:
                region(rid, order, why, prefix)
        for rid in sorted(held - set(want)):
            region(rid, "clear", "", prefix)

    held_raid = next((k for k in ours if k.startswith("raid:")), None)
    want_raid = f"raid:{pic.main_enemy}" if pic.submarines and pic.main_enemy else None
    if held_raid != want_raid:
        if held_raid:
            calls.append((ActionCall("steer_navy", {"kind": "raiding", "id": held_raid[5:], "level": "clear"},
                                     rationale="micro support: stop hunting those convoys"), held_raid, ""))
        if want_raid:
            calls.append((ActionCall("steer_navy", {"kind": "raiding", "id": pic.main_enemy, "level": "more"},
                                     rationale=f"micro support: submarines hunt {pic.main_enemy}'s convoys"),
                          want_raid, "more"))
    return calls


def picture(world, pic, current: dict[int, str], obs=None) -> SupportPicture | None:
    """Read the support picture from the WorldObserver and its picture; None without a map. ``obs``
    is the ground controller's observation of the turn when there is one (read again otherwise)."""
    layer = getattr(world, "layer", None)
    w = getattr(pic, "world", None)
    if layer is None or w is None:
        return None
    regions = world.strategic_regions() if hasattr(world, "strategic_regions") else None
    if not regions:
        return None
    region_of = {p: rid for rid, r in regions.items() for p in r.provinces}
    me = pic.me
    full = getattr(w, "full", None)
    faction = full.faction_of(me) if full is not None and hasattr(full, "faction_of") else None
    side = {me, *((faction or {}).get("members", []))}
    foes = set(w.enemies)
    out = SupportPicture(names={rid: r.name for rid, r in regions.items() if r.name})

    # land: sectors are enemy states on the line; the region is where most of the state lies
    if obs is None:
        from .interface import build_observation

        obs = build_observation(pic, layer, getattr(world, "history", None), current)
    for sec in obs.sectors:
        provs = getattr(layer.states.get(sec.state), "provinces", None) or []
        counts: dict[int, int] = {}
        for p in provs:
            if p in region_of:
                counts[region_of[p]] = counts.get(region_of[p], 0) + 1
        if counts:
            rid = max(counts, key=lambda r: (counts[r], -r))
            out.land.setdefault(rid, []).append((sec.own, sec.foe, current.get(sec.state, "")))

    shares = world.air_shares(pic) if hasattr(world, "air_shares") else {}
    out.air = dict(shares)

    ports = getattr(w, "ports", None) or {}
    for rid, r in regions.items():
        if not r.sea:
            continue
        own_ports = foe_coast = 0
        seen: set[int] = set()
        for sp in r.provinces:
            for p in layer.adjacent.get(sp, ()):
                if p in seen or region_of.get(p) == rid:
                    continue
                seen.add(p)
                holder = w.controller_of(p, layer)
                if holder in side and p in ports:
                    own_ports += 1
                elif holder in foes:
                    foe_coast += 1
        if own_ports or foe_coast:
            out.sea[rid] = (own_ports, foe_coast)

    if full is not None:
        try:
            from .. import world_full as F

            top = getattr(full, "air_top", None)
            wings = F.read_air(top, me, {}, full.base_state) if top else []
            out.fighters = sum(int(x.get("planes") or 0) for x in wings if x.get("type") in FIGHTERS)
            mine = full.countries.get(me) if hasattr(full, "countries") else None
            for tf in getattr(mine, "fleets", None) or []:
                ships = tf.get("ships") or {}
                n = sum(ships.values()) if isinstance(ships, dict) else int(ships or 0)
                out.ships += n
                if isinstance(ships, dict):
                    out.submarines += sum(v for k, v in ships.items() if "sub" in str(k).lower())
        except Exception:  # noqa: BLE001 - no air or navy reading: those orders are skipped
            pass
    if foes:
        sizes = {t: sum(1 for s in w.states.values() if s.owner == t) for t in foes}
        out.main_enemy = max(sorted(sizes), key=lambda t: sizes[t])
    return out


class SupportRuntime:
    """Once a turn, after the ground controller: plan and send; remember what this module ordered."""

    def __init__(self, env, run_dir: Path, log=None):
        self.env = env
        self.run_dir = Path(run_dir)
        self.log = log or (lambda text: None)
        path = self.run_dir / OWN_FILE
        try:
            self.ours: dict[str, str] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except (OSError, ValueError):
            self.ours = {}

    def step(self, state, current: dict[int, str] | None = None, obs=None) -> list[str]:
        world = getattr(self.env, "world", None)
        if world is None:
            return []
        pic = world.picture(state)
        if pic is None:
            return []
        sp = picture(world, pic, current or {}, obs)
        if sp is None:
            return []
        planned = plan(sp, self.ours)
        if not planned:
            return []
        results = self.env.act_many([c for c, _k, _v in planned], state.date or "", auto=True)
        lines = []
        for (call, key, value), result in zip(planned, results, strict=False):
            if not result.ok:
                self.log(f"micro support: {call.name} {call.arguments} refused: {result.message}")
                continue
            if value:
                self.ours[key] = value
            else:
                self.ours.pop(key, None)
            lines.append(f"support {call.arguments.get('order') or call.arguments.get('level')} "
                         f"{call.arguments.get('region') or call.arguments.get('id')}")
        try:
            (self.run_dir / OWN_FILE).write_text(json.dumps(self.ours, sort_keys=True), encoding="utf-8")
        except OSError:
            pass
        return lines
