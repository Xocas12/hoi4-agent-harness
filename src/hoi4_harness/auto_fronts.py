"""Sovereign mode: the harness gives every idle army a front, so the game's AI always has armies (#307).

In sovereign mode (``control = "sovereign"``, sovereign.py) ``human_ai`` is off: the model runs the
country and the game's AI is handed armies one at a time, by a front line drawn for each against a
named enemy (``assign_army_front``). Until #307 nothing did that but the model, which had to notice
an idle army in the brief and spend a call on it; an army the model forgot sat still for the war.

With ``sovereign_auto_fronts`` on, the runner does it each turn at war, before the model is asked:

* only armies with divisions and NO front (``sovereign.gaps``): a front the model gave is its own
  and is never touched, so the model's offensive lines stay where it put them;
* only enemies the save says border us (``War.borders`` not False), heaviest first
  (``enemy_divisions``);
* armies largest first, paired with enemies in turn (the save gives an army no location, so the
  pairing is by size, not by place; the click path picks the border province next to our
  strongest state against that enemy, adapters/armies.py);
* an army tried and still without a front is tried again only after ``RETRY_DAYS``, so a click
  path that fails does not spend every turn failing (``auto_fronts.json`` in the run folder).

Pace is ``balanced``: the front is carried out, neither held nor rushed.
"""

from __future__ import annotations

import json
from pathlib import Path

FILE = "auto_fronts.json"
#: Days before an army that was given a front and still shows none is tried again.
RETRY_DAYS = 14
MODE = "balanced"


def load(run_dir) -> dict:
    path = Path(run_dir) / FILE if run_dir else None
    if path is None or not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(run_dir, tried: dict) -> None:
    if not run_dir:
        return
    path = Path(run_dir) / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(tried, sort_keys=True), encoding="utf-8")


def enemies(wars) -> list[str]:
    """Enemies at war with us whose territory touches ours (or not known not to), heaviest first."""
    seen: dict[str, int] = {}
    for war in wars or []:
        if war.borders is False or not war.against:
            continue
        seen[war.against] = max(seen.get(war.against, 0), war.enemy_divisions or 0)
    return sorted(seen, key=lambda tag: (-seen[tag], tag))


def plan(state, tried: dict, date: str | None) -> list[tuple[str, str]]:
    """(army, enemy) pairs to send this turn."""
    from .frontreport import days_between
    from .sovereign import gaps

    found = gaps(state)
    foes = enemies(getattr(state, "wars", None))
    if not found or not found.no_front or not foes:
        return []
    size = {g.name: g.members for g in getattr(state, "army_groups", None) or []}
    due = []
    for army in found.no_front:
        last = (tried.get(army) or {}).get("date")
        waited = days_between(last, date) if last and date else None
        if last and (waited is None or waited < RETRY_DAYS):
            continue
        due.append(army)
    due.sort(key=lambda name: (-size.get(name, 0), name))
    return [(army, foes[i % len(foes)]) for i, army in enumerate(due)]


def note(tried: dict, sent: list[tuple[str, str]], date: str | None) -> dict:
    for army, enemy in sent:
        tried[army] = {"enemy": enemy, "date": date}
    return tried
