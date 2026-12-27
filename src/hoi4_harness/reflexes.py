"""Which urgent alerts the plan's rules already answer (#760).

At speed 5 one wall second is some ten game hours (docs/speed5.md), and a planning turn takes
ten to a hundred seconds: an answer by a model comes days late. The rules of the plan do not: a
rule's condition is checked every game hour (baked.py, the mod's hourly chain) or judged live by
the harness (live_rules.py), and its orders run with no model turn. They are the reflexes.

This module is the link between the two. :func:`answers` reads an urgent alert (a war declared
on or by the country, a capitulation, a landing, a lost core state, enemy divisions in an empty
sector) and names the rules whose condition that event makes true:

* a war with TAG: a rule that waits on ``at_war_with: TAG``, and, when the country declared it,
  a rule of its own that orders the war (``declare_war`` or ``invade`` on TAG): the war is then
  the plan's own doing, not news;
* TAG capitulated: a rule that waits on ``capitulated: TAG``;
* a landing, a drop, enemy contact: ``enemy_in_own_territory``, ``enemy_in_state`` for the state,
  ``coast_unguarded``, ``front_unguarded``;
* a core state lost: ``core_enemy_held``, ``state_lost``.

A condition under ``not`` does not count. A rule that fired already and does not repeat cannot
fire again, so it answers nothing (``fired``: the ids the live judge knows have fired).

With a paced clock hold (pace.PacedHold) an alert a rule answers holds nothing and gets no urgent
turn: the responder marks it (:class:`Answered`), writes a ``reflex`` row and starts a planning
turn in the background at once. :func:`coverage` is the prompt section that shows the planner
what is staged and what is not, so that it stages the answers it can foresee ahead of the event.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable

from . import alerts as alerts_mod

#: Conditions that answer enemy divisions on the country's own land, a lost core state.
LAND_GUARDS = ("enemy_in_own_territory", "front_unguarded", "coast_unguarded")
CORE_GUARDS = ("core_enemy_held", "state_lost")
#: Orders that start a war with their ``target``.
WAR_DIRECTIVES = ("declare_war", "invade")
#: Conditions a rule added while the game runs can use for these alerts (the live judge's).
LIVE_KEYS = ("at_war_with", "capitulated", "enemy_in_state", "enemy_in_own_territory", "front_with")


@dataclasses.dataclass(frozen=True)
class Answered(alerts_mod.Alert):
    """An urgent alert the plan's rules answer: it wakes the planner, and holds nothing."""

    rules: tuple[str, ...] = ()
    #: The severity it had (URGENT).
    was: int = alerts_mod.URGENT


def conditions(when) -> list[tuple[str, object]]:
    """Every ``(key, value)`` of a rule's ``when`` that must or may hold for it to fire: the
    leaves under ``all`` and ``any``; nothing under ``not``."""
    out: list[tuple[str, object]] = []
    if not isinstance(when, dict):
        return out
    for key, value in when.items():
        if key in ("all", "any"):
            for item in value if isinstance(value, list) else []:
                out += conditions(item)
        elif key != "not":
            out.append((str(key), value))
    return out


def _orders_war_on(rule: dict, tag: str) -> bool:
    for order in rule.get("do") or []:
        args = order.get("arguments") if isinstance(order, dict) else None
        if not isinstance(args, dict) or str(args.get("target") or "").upper() != tag:
            continue
        if str(order.get("name")) == "declare_war" or str(args.get("directive")) in WAR_DIRECTIVES:
            return True
    return False


def _states(text: str) -> set[int]:
    return {int(s) for s in str(text).replace(";", ",").split(",") if s.strip().isdigit()}


def event(alert, tag: str) -> tuple[str, object] | None:
    """What an urgent alert is, from its key: ``("war", TAG)`` and ``("own_war", TAG)`` (a war
    declared on, or by, the country), ``("capitulated", TAG)``, ``("landing", states)``,
    ``("contact", states)``, ``("core", None)``; None for anything else."""
    part = str(getattr(alert, "ident", "") or "").split("|")
    tag = tag.upper()
    if part[0] == "evt" and len(part) >= 4 and part[1] == "1" and tag in part[2:4]:
        return ("own_war", part[3]) if part[2] == tag else ("war", part[2])
    if part[0] == "evt" and len(part) >= 3 and part[1] == "2" and part[2]:
        return ("capitulated", part[2])
    if part[0] == "evt" and len(part) >= 3 and part[1] in ("30", "32"):
        return ("landing", _states(part[3] if len(part) > 3 else ""))
    if part[0] == "contact":
        return ("contact", _states(part[1] if len(part) > 1 else ""))
    if part[0] == "core":
        return ("core", None)
    return None


def answers(rules: Iterable[dict], alert, tag: str, fired: Iterable[str] = ()) -> list[str]:
    """The ids of the rules in ``rules`` that answer ``alert`` (module docstring), in plan order;
    [] when none does, or when the alert is not one a rule can answer."""
    what = event(alert, tag)
    if what is None:
        return []
    kind, subject = what
    done = {str(f) for f in fired}
    out: list[str] = []
    for rule in rules or []:
        if not isinstance(rule, dict) or not rule.get("do"):
            continue
        rid = str(rule.get("id"))
        if rid in done and not rule.get("every_weeks"):
            continue
        conds = conditions(rule.get("when"))
        hit = False
        if kind in ("war", "own_war"):
            hit = any(k == "at_war_with" and str(v).upper() == subject for k, v in conds) or (
                kind == "own_war" and _orders_war_on(rule, str(subject)))
        elif kind == "capitulated":
            hit = any(k == "capitulated" and str(v).upper() == subject for k, v in conds)
        elif kind in ("landing", "contact"):
            hit = any(k in LAND_GUARDS and v not in (False, None) for k, v in conds) or any(
                k == "enemy_in_state" and str(v).strip().isdigit() and int(str(v)) in subject
                for k, v in conds)
        elif kind == "core":
            hit = any(k in CORE_GUARDS for k, _v in conds)
        if hit and rid not in out:
            out.append(rid)
    return out


def mark(alerts: Iterable, rules: Iterable[dict], tag: str, fired: Iterable[str] = ()) -> list:
    """``alerts`` with every urgent one a rule answers replaced by its :class:`Answered` copy
    (severity WAKE, the rules named in its text); the others as they are."""
    rules, fired = list(rules or []), list(fired)
    out = []
    for alert in alerts:
        ids = (answers(rules, alert, tag, fired)
               if getattr(alert, "severity", 0) >= alerts_mod.URGENT else [])
        if not ids:
            out.append(alert)
            continue
        out.append(Answered(alert.kind, alerts_mod.WAKE, alert.tag,
                            f"{alert.text} (your rule{'s' if len(ids) > 1 else ''} "
                            f"{', '.join(ids)} answer{'' if len(ids) > 1 else 's'} this with no "
                            "turn)", alert.game_date, alert.key, own=getattr(alert, "own", True),
                            rules=tuple(ids), was=alert.severity))
    return out


#: Alert kinds no stop of the game can help (#780): an operative captured is not brought back by
#: an order given in twenty seconds. Under a paced hold they are news like any other.
NO_STOP_HELPS = ("spy_",)


def calm(alerts: Iterable) -> list:
    """``alerts`` with the urgent ones of a kind in :data:`NO_STOP_HELPS` lowered to WAKE."""
    out = []
    for alert in alerts:
        if (getattr(alert, "severity", 0) >= alerts_mod.URGENT
                and str(getattr(alert, "kind", "")).startswith(NO_STOP_HELPS)):
            alert = dataclasses.replace(alert, severity=alerts_mod.WAKE)
        out.append(alert)
    return out


def answered(alerts: Iterable) -> list[Answered]:
    return [a for a in alerts or () if isinstance(a, Answered)]


def coverage(rules: Iterable[dict], tag: str, cap_s: float, fired: Iterable[str] = ()) -> str:
    """The planner's prompt section under a paced hold: the reflexes in force and the urgent
    alerts with nothing staged."""
    rules = [r for r in rules or [] if isinstance(r, dict) and r.get("do")]
    done = {str(f) for f in fired}
    live = [r for r in rules if not (str(r.get("id")) in done and not r.get("every_weeks"))]
    wars: dict[str, list[str]] = {}
    declared: dict[str, list[str]] = {}
    fell: dict[str, list[str]] = {}
    land: list[str] = []
    core: list[str] = []
    for rule in live:
        rid = str(rule.get("id"))
        for key, value in conditions(rule.get("when")):
            if key == "at_war_with":
                wars.setdefault(str(value).upper(), []).append(rid)
            elif key == "capitulated":
                fell.setdefault(str(value).upper(), []).append(rid)
            elif key in LAND_GUARDS or key == "enemy_in_state":
                land.append(rid)
            elif key in CORE_GUARDS:
                core.append(rid)
        for order in rule.get("do") or []:
            args = order.get("arguments") if isinstance(order, dict) else None
            target = str((args or {}).get("target") or "").upper() if isinstance(args, dict) else ""
            if target and _orders_war_on(rule, target):
                declared.setdefault(target, []).append(rid)

    def ids(found: list[str]) -> str:
        return ", ".join(dict.fromkeys(found))

    lines = ["Reflexes: at this speed a turn of yours comes days after its news, so what must "
             "happen at once has to stand as a rule before the event. Staged now:"]
    for other in sorted(set(wars) | set(declared)):
        if other in wars:
            lines.append(f"- war with {other}: {ids(wars[other])}"
                         + (f" (you declare it: {ids(declared[other])})" if other in declared else ""))
        else:
            lines.append(f"- war with {other}: you declare it ({ids(declared[other])}), and no rule "
                         f"waits on at_war_with {other}")
    for other in sorted(fell):
        lines.append(f"- {other} capitulates: {ids(fell[other])}")
    lines.append("- enemy divisions on your land (a landing, a drop, a breakthrough): "
                 + (ids(land) if land else "nothing staged"))
    lines.append("- a core state lost: " + (ids(core) if core else "nothing staged"))
    lines.append(
        "An urgent alert a rule answers does not stop the game. One that no rule answers (a war "
        "declared on you by a country with no at_war_with rule, a landing with nothing staged) "
        f"stops it for at most {cap_s:g} s and gets a short emergency turn, then a planning turn "
        "with the game running. Stage the answers you can foresee; while the game runs a new "
        f"rule can wait on {', '.join(LIVE_KEYS)}.")
    return "\n".join(lines)
