"""The assist controller: order a sector only with a reason, and leave the rest of the line to the
game's AI (#304).

Live 12-15 (Republican Spain under game_ai) the rule controller ended below the game's AI alone in
every run it was on, and worst with no model above it. A ``hold`` front order is
``execute_order = no manual_attack = no`` at priority 300 (front_orders.py), above the AI's own
front plans, so "hold elsewhere" switched the attack off along most of the line, and ``reserve``
pulled divisions out of it. This controller sends neither of its own accord:

* the main effort of a front only when the odds are worth an attack (``frontodds.ATTACK``), pushed
  when they are strong or the cut closes a pocket;
* secondary attacks at 2:1 or better, as the rule controller does;
* an enemy state with nobody seen in it only when the picture is fresh (``FRESH_DAYS``): on a
  month-old save "nobody there" is a guess;
* ``clear`` on a sector it ordered before and no longer has a reason for, so the AI's own plan
  takes the stretch back.

The model's own front orders are its intent and are never cleared.
"""

from __future__ import annotations

from ..frontodds import ATTACK
from .baseline import CUT_RATIO, SECONDARY, SECONDARY_RATIO, RuleController, _effective, intent_order
from .features import sector_features
from .interface import Intent, MicroOrder, Observation, SectorState

#: A picture older than this many days does not justify walking into a state nobody was seen in.
FRESH_DAYS = 10
_RANK = {"push": 0, "attack": 1, "probe": 2, "reserve": 3, "hold": 4, "clear": 5}


class AssistController(RuleController):
    name = "assist"

    def decide(self, intents: list[Intent], obs: Observation) -> list[MicroOrder]:
        wanted = self.plan(intents, obs)
        orders = [o for o in wanted.values() if obs.current.get(o.state) != o.order
                  and not (o.order == "clear" and o.state not in obs.current)]
        orders.sort(key=lambda o: (_RANK[o.order], o.state))
        return orders[: self.max_orders]

    def plan(self, intents: list[Intent], obs: Observation) -> dict[int, MicroOrder]:
        wanted: dict[int, MicroOrder] = {}
        said_states = {i.sector for i in intents if i.sector is not None}
        fresh = getattr(obs, "age_days", None) is not None and obs.age_days <= FRESH_DAYS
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
            standing_down = any(i.posture != "offensive" and i.sector is None for i in said)
            if standing_down:
                continue
            fit = [s for s in sectors if s.foe and s.own
                   and sector_features(s)["low_org_share"] < 0.25
                   and (_effective(s) >= ATTACK
                        or (getattr(s, "cut_gain", 0) and _effective(s) >= CUT_RATIO))]
            if target is None and fit:
                target = max(fit, key=lambda s: (
                    getattr(s, "cut_gain", 0) if _effective(s) >= CUT_RATIO else 0,
                    _effective(s), -s.foe, -s.state))
                why = f"main effort: {target.own} against {target.foe}, {_effective(target):.2f}:1"
                if getattr(target, "cut_gain", 0) and _effective(target) >= CUT_RATIO:
                    why = f"closes a pocket of {target.cut_gain}: " + why.split(": ", 1)[1]
                order = self.main_effort(target)
                if order in ("push", "attack"):
                    wanted[target.state] = MicroOrder(target.state, order, why)
            if fresh:
                for sec in sectors:
                    if sec.state not in wanted and sec.own and not sec.foe:
                        wanted[sec.state] = MicroOrder(
                            sec.state, "attack",
                            f"nobody seen: {sec.own} against none, picture {obs.age_days} days old")
            spare = sorted((s for s in fit if s.state not in wanted and _effective(s) >= SECONDARY_RATIO),
                           key=lambda s: (-_effective(s), s.state))
            for sec in spare[:SECONDARY]:
                wanted[sec.state] = MicroOrder(
                    sec.state, "attack", f"secondary: {sec.own} against {sec.foe}, {_effective(sec):.2f}:1")
        for sec in obs.sectors:
            if sec.state not in wanted and sec.state not in said_states and sec.state in obs.current:
                wanted[sec.state] = MicroOrder(sec.state, "clear", "no reason left: the AI's own plan")
        return wanted
