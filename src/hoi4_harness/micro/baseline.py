"""The rule-based baseline: concentrate on the weakest enemy sector, rotate tired divisions,
hold elsewhere. It is the thing a learned policy has to beat."""

from __future__ import annotations

import math

from .features import sector_features
from .interface import Intent, MicroOrder, Observation, SectorState

#: A sector with this share of its divisions low on organisation is rotated out.
ROTATE_SHARE = 0.25
#: Effective ratio at which an attack that closes a pocket is worth pushing (Clausewitz-MCP's
#: ``cut_ratio``): trapping divisions is worth a harder fight than taking ground.
CUT_RATIO = 0.9
MAX_ORDERS = 6
#: Besides the main effort, up to this many sectors per front attack where the odds are already
#: lopsided (effective ratio >= SECONDARY_RATIO): holding a 7-against-1 sector wastes it (live 12-15,
#: Republican Spain: every sector but the LLM's held while the Nationalists took Asturias).
SECONDARY = 2
SECONDARY_RATIO = 2.0
_RANK = {"push": 0, "attack": 1, "probe": 2, "reserve": 3, "hold": 4}


def baseline_action(own: int, foe: int, low_org_share: float = 0.0, mult: float = 1.0,
                    cut_gain: int = 0, ratio: float | None = None) -> str:
    """The order for a sector chosen as the main effort, from the forces and the ground: ``mult``
    is the attack multiplier of the best approach (frontodds.py), 1.0 when unknown; ``cut_gain``
    the enemy divisions taking the sector would cut off (pockets.py); ``ratio`` the effective ratio
    with each side's power counted (frontodds.py), which replaces the count ratio when given."""
    if own == 0:
        return "hold"
    if low_org_share >= ROTATE_SHARE:
        return "reserve"
    if ratio is None:
        ratio = own * mult / max(foe, 1)
    if ratio >= 2 or (cut_gain and ratio >= CUT_RATIO):
        return "push"
    if ratio >= 1:
        return "attack"
    if ratio >= 0.5:
        return "probe"
    return "hold"


def baseline_from_features(f: dict[str, float]) -> str:
    """The same rule from a feature dict (own and foe recovered from the logs), for offline comparison."""
    own = round(max(0.0, math.expm1(f.get("log_own", 0.0))))
    foe = round(max(0.0, math.expm1(f.get("log_foe", 0.0))))
    return baseline_action(own, foe, f.get("low_org_share", 0.0))


def _effective(s) -> float:
    """The sector's odds: the power ratio when read (frontodds.py), else the count ratio with the
    ground; a sector nobody defends counts as the attacker's own strength."""
    if getattr(s, "power_ratio", None) is not None:
        return s.power_ratio
    return (s.own * getattr(s, "attack_mult", 1.0) + 1) / (s.foe + 1)


def intent_order(intent: Intent) -> str:
    if intent.posture != "offensive":
        return "hold"
    return "push" if intent.concentration >= 0.6 else "attack" if intent.concentration >= 0.3 else "probe"


class RuleController:
    name = "rule"

    def __init__(self, max_orders: int = MAX_ORDERS):
        self.max_orders = max_orders

    def main_effort(self, sec: SectorState) -> str:
        """The order for the sector the controller picked on its own; a learned one overrides this."""
        return baseline_action(sec.own, sec.foe, sector_features(sec)["low_org_share"],
                               getattr(sec, "attack_mult", 1.0), getattr(sec, "cut_gain", 0),
                               getattr(sec, "power_ratio", None))

    def decide(self, intents: list[Intent], obs: Observation) -> list[MicroOrder]:
        wanted = self.plan(intents, obs)
        orders = [o for o in wanted.values() if obs.current.get(o.state) != o.order]
        orders.sort(key=lambda o: (_RANK[o.order], o.state))
        return orders[: self.max_orders]

    def plan(self, intents: list[Intent], obs: Observation) -> dict[int, MicroOrder]:
        """The order the controller wants on every state it has a view on, before standing orders
        are filtered out and the cap applied (exploration.py perturbs this)."""
        wanted: dict[int, MicroOrder] = {}
        by_front: dict[str, list[SectorState]] = {}
        for sec in obs.sectors:
            by_front.setdefault(sec.enemy, []).append(sec)
        for enemy, sectors in sorted(by_front.items()):
            said = [i for i in intents if i.front == enemy]
            target = None
            for intent in said:
                sec = obs.sector(intent.sector) if intent.sector is not None else None
                if sec is not None and sec.enemy == enemy:
                    target = target or sec
                    wanted[sec.state] = MicroOrder(
                        sec.state, intent_order(intent),
                        f"intent {intent.posture} at {intent.concentration:.1f}")
            # a front the LLM put on hold or defence gets no offensive sector of the controller's own
            standing_down = any(i.posture != "offensive" and i.sector is None for i in said)
            if target is None and not standing_down:
                cands = [s for s in sectors if s.foe and s.own]
                if cands:
                    # the weakest sector once the ground is counted: a river or a fort makes a
                    # sector with fewer defenders the harder one (frontodds.py)
                    def effective(s):
                        if getattr(s, "power_ratio", None) is not None:
                            return s.power_ratio
                        return (s.own * getattr(s, "attack_mult", 1.0) + 1) / (s.foe + 1)

                    # a sector whose capture closes a pocket comes first when the odds allow it
                    target = max(cands, key=lambda s: (
                        getattr(s, "cut_gain", 0) if effective(s) >= CUT_RATIO else 0,
                        effective(s), -s.foe, -s.state))
                    why = f"weakest sector: {target.own} against {target.foe}"
                    if getattr(target, "power_ratio", None) is not None:
                        why += f", {target.power_ratio:.2f}:1 by power"
                    if getattr(target, "cut_gain", 0) and effective(target) >= CUT_RATIO:
                        why = (f"closes a pocket of {target.cut_gain}: {target.own} against "
                               f"{target.foe}")
                    mult = getattr(target, "attack_mult", 1.0)
                    if mult != 1.0:
                        why += f", attack x{mult:.2f}"
                        if getattr(target, "odds_reason", ""):
                            why += f" ({target.odds_reason})"
                    wanted[target.state] = MicroOrder(target.state, self.main_effort(target), why)
            if not standing_down:
                # an enemy state nobody is seen defending is taken by walking in: it costs nothing
                for sec in sectors:
                    if sec.state not in wanted and sec.own and not sec.foe:
                        wanted[sec.state] = MicroOrder(sec.state, "attack",
                                                       f"undefended: {sec.own} against none seen")
                spare = sorted((s for s in sectors if s.state not in wanted and s.own and s.foe
                                and _effective(s) >= SECONDARY_RATIO
                                and sector_features(s)["low_org_share"] < ROTATE_SHARE),
                               key=lambda s: (-_effective(s), s.state))
                for sec in spare[:SECONDARY]:
                    wanted[sec.state] = MicroOrder(
                        sec.state, "attack",
                        f"secondary: {sec.own} against {sec.foe}, {_effective(sec):.2f}:1")
            for sec in sectors:
                if sec.state not in wanted:
                    wanted[sec.state] = MicroOrder(sec.state, "hold", "hold elsewhere")
            for sec in sectors:
                if sector_features(sec)["low_org_share"] >= ROTATE_SHARE and sec.rear_state is not None:
                    wanted.setdefault(sec.rear_state, MicroOrder(
                        sec.rear_state, "reserve",
                        f"rotate: {sec.own_low_org} of {sec.own} low on organisation"))
        return wanted
