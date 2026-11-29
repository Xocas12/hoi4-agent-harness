"""Missions running out (#246 item 27).

A mission is a timed decision whose timeout fires its failure effect (Germany's MEFO bills, the
Soviet constitution...). The save's ``decision_status.active_timed_decision`` lists each with
``days`` left and ``state=active`` (checked on 1936-37 saves 11-29: MEFO 166 -> 118 -> 96 days;
a finished one reads ``state=re_enable_cooldown days=0``). The model only ever saw these on
``inspect_world view=research``; one about to fail now says so in the brief and wakes it.
Vanilla names every mission ``*_mission``; other timed decisions have no failure to warn of.
"""

from __future__ import annotations

from .types import GameEvent

#: Days left at which a running mission wakes the model: two scheduled wakes at peace are 60 days
#: apart, so a fortnight is the last useful warning.
WARN_DAYS = 14


def running(decisions: dict | None, save_date: str | None, today: str | None) -> list[tuple[str, int]]:
    """``(decision, days left today)`` for the country's running missions, soonest first."""
    from .world import _days

    if not isinstance(decisions, dict):
        return []
    age = _days(save_date, today) if save_date and today else 0
    age = max(age or 0, 0)
    out = []
    for entry in decisions.get("timed_active") or []:
        name = str(entry.get("decision") or "")
        days = entry.get("days_left")
        if not name.endswith("_mission") or days is None:
            continue
        if entry.get("state", "active") != "active":
            continue
        out.append((name, int(days) - age))
    return sorted(out, key=lambda kv: kv[1])


def brief_lines(missions: list[tuple[str, int]]) -> list[str]:
    if not missions:
        return []
    bits = [f"{name} {'EXPIRED' if days <= 0 else f'{days} days left'}" for name, days in missions[:4]]
    return ["  Missions running (a mission that times out fires its failure effect): "
            + "; ".join(bits)]


def alerts(missions: list[tuple[str, int]], today: str, seen: set[str]) -> list[GameEvent]:
    """A critical event per mission at or under ``WARN_DAYS``, once per mission run."""
    out = []
    for name, days in missions:
        if days > WARN_DAYS or name in seen:
            continue
        seen.add(name)
        out.append(GameEvent("mission_expiring",
                             f"Mission {name} times out in {max(days, 0)} days: meet its "
                             "condition or take its failure effect (inspect_world view=research)",
                             "critical", today))
    return out
