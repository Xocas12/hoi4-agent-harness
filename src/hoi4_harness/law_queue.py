"""Queued laws: a law refused only for political power is sent the first turn the country has it.

Under the game's AI (human_ai) the AI spends political power on ideas and decisions as it comes
in. Live 12-15 Republican Spain sat on civilian_economy through the whole war in every run, model
and AI alike: the model asked for low_economic_mobilisation at 15 PP of 150, was refused, and by
its next wake two weeks later the AI had spent what had come in. Neither side ever held 150 on a
day someone asked.

So a ``change_law`` refused only for political power is queued in the run folder
(``queued_laws.json``) and the runner sends it the first turn the state line shows enough. One
law is queued at a time, the newest; any other refusal drops it.

Live 12-15 round 2 that was not enough: the law waited seven months and never went out. Twice
the AI held 140 of 150 and the next turn held 2, spent on something of its own, and a turn is
up to two weeks. So while a law waits the harness (1) steers the AI off its political-power
spends itself (``HOLD``, released again when the law is sent or dropped; steers the model had
already given stay), and (2) learns the country's daily gain from turn to turn and asks the clock
to stop the day the cost is projected to be in hand (``days_until``) instead of two weeks on.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

FILE = "queued_laws.json"

#: steer_spending (kind, id) pairs set to ``less`` while a law waits: everything the AI buys with
#: political power that is not diplomacy.
HOLD = (("pp_amount", "idea"), ("pp_amount", "decision"), ("pp", "political_advisor"),
        ("pp", "decision"), ("pp", "industrial_concern"), ("pp", "army_chief"),
        ("pp", "navy_chief"), ("pp", "admiral"), ("pp", "supportive_scientist"))


def load(run_dir) -> dict | None:
    path = Path(run_dir) / FILE if run_dir else None
    if path is None or not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("law") else None


def queue(run_dir, law: str, cost: float, date: str | None) -> None:
    if not run_dir:
        return
    entry = {"law": law, "cost": cost, "since": date}
    held = (load(run_dir) or {}).get("held")
    if held is not None:
        entry["held"] = held        # the steers belong to the harness, whichever law waits
    save(run_dir, entry)


def save(run_dir, entry: dict) -> None:
    if not run_dir:
        return
    path = Path(run_dir) / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entry), encoding="utf-8")


def observe(run_dir, queued: dict, political_power: float | None, date: str | None) -> dict:
    """Note this turn's political power; a rise since the last turn gives the daily gain. A fall
    (the AI spent) keeps the old rate: the gain did not change, the stock did."""
    from .frontreport import days_between

    if political_power is None or not date:
        return queued
    before, then = queued.get("pp"), queued.get("date")
    days = days_between(then, date) if then else None
    if before is not None and days and days > 0 and political_power > before:
        queued["rate"] = round((political_power - float(before)) / days, 4)
    queued["pp"], queued["date"] = political_power, date
    save(run_dir, queued)
    return queued


def days_until(queued: dict | None, political_power: float | None) -> int | None:
    """Days until the cost is in hand at the learned daily gain, or None before one is known."""
    rate = (queued or {}).get("rate")
    if not queued or political_power is None or not rate or rate <= 0:
        return None
    need = float(queued["cost"]) - political_power
    return 0 if need <= 0 else math.ceil(need / rate)


def drop(run_dir) -> None:
    path = Path(run_dir) / FILE if run_dir else None
    if path is not None and path.exists():
        try:
            path.unlink()
        except OSError:
            pass


def due(queued: dict | None, political_power: float | None) -> bool:
    return bool(queued) and political_power is not None and political_power >= float(queued["cost"])


def brief_line(queued: dict | None, political_power: float | None) -> str | None:
    if not queued:
        return None
    held = f"{political_power:g}" if political_power is not None else "?"
    days = days_until(queued, political_power)
    when = f", about {days} days at the current gain" if days else ""
    return (f"  Queued law: {queued['law']} (since {queued.get('since') or '?'}), sent the day "
            f"political power reaches {float(queued['cost']):g} (now {held}{when}). Meanwhile the "
            "harness steers the game's AI off spending political power on advisors, ideas and "
            "decisions, and lifts that again once the law is out. change_law again to replace it.")
