"""Queued laws: a law refused only for political power is sent the first turn the country has it.

Under the game's AI (human_ai) the AI spends political power on ideas and decisions as it comes
in. Live 12-15 Republican Spain sat on civilian_economy through the whole war in every run, model
and AI alike: the model asked for low_economic_mobilisation at 15 PP of 150, was refused, and by
its next wake two weeks later the AI had spent what had come in. Neither side ever held 150 on a
day someone asked.

So a ``change_law`` refused only for political power is queued in the run folder
(``queued_laws.json``) and the runner sends it the first turn the state line shows enough. One
law is queued at a time, the newest; any other refusal drops it.
"""

from __future__ import annotations

import json
from pathlib import Path

FILE = "queued_laws.json"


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
    path = Path(run_dir) / FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"law": law, "cost": cost, "since": date}), encoding="utf-8")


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
    return (f"  Queued law: {queued['law']} (since {queued.get('since') or '?'}), sent the first turn "
            f"political power reaches {float(queued['cost']):g} (now {held}). The game's AI spends "
            "political power as it comes in: steer_spending kind=pp_amount id=idea level=less, and "
            "kind=pp for what it buys, keep it in hand. change_law again to replace it.")
