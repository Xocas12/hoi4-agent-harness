"""Bombing damage in the LLM country's states as a wake (#829).

The mod's daily sweep (``mod/llm_bridge/common/scripted_effects/llm_bridge_bombing.txt``) logs one
``LLMB|v5|bomb|...`` line for every state the country controls that was strategically bombed in
the last two days, with each building's level and damaged level. A person sees the damaged
buildings turn red in the state view; this turns the line into an alert when a state's damage
rose since its last line, so days of bombing on one state wake the model once per rise, not once
a day.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from . import alerts as alerts_mod

#: (field, words) for each building the line carries, in the order the alert names them.
BUILDINGS = (("civ", "civilian factories"), ("mil", "military factories"), ("dock", "dockyards"),
             ("infra", "infrastructure"), ("air", "air base"), ("aa", "anti-air"),
             ("radar", "radar"))
_LINE = re.compile(r"LLMB\|v\d+\|bomb\|(?P<rest>[^\r\n]*)")
_STAMP = re.compile(r"\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})")


def parse(line: str) -> dict | None:
    """The fields of a bomb line, or None for any other line."""
    found = _LINE.search(line)
    if not found:
        return None
    row = dict(p.partition("=")[::2] for p in found.group("rest").split("|") if p)
    stamp = _STAMP.search(line)
    if stamp:
        row["_date"] = f"{int(stamp[1]):04d}-{int(stamp[2]):02d}-{int(stamp[3]):02d}"
    return row


def _num(value) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


class BombWatch:
    """Keeps each state's last damage and says which lines show it rising."""

    def __init__(self, tag: str):
        self.tag = tag.upper()
        self.last: dict[str, tuple[float, ...]] = {}

    def lines(self, lines, state_name: Callable[[int], str] | None = None,
              date: str = "") -> list:
        out = []
        for line in lines or []:
            row = parse(line)
            if row is None or row.get("tag", "").upper() != self.tag or not row.get("state"):
                continue
            sid = row["state"]
            damage = tuple(_num(row.get(f"{key}_d")) for key, _ in BUILDINGS)
            was = self.last.get(sid)
            self.last[sid] = damage
            if not any(damage) or (was is not None and sum(damage) <= sum(was)):
                continue
            label = sid
            if state_name is not None:
                try:
                    name = state_name(int(sid))
                except (TypeError, ValueError):
                    name = ""
                if name and not name.startswith("state "):
                    label = f"{name} ({sid})"
            hit = [f"{d:g} of {_num(row.get(key)):g} {words}"
                   for (key, words), d in zip(BUILDINGS, damage, strict=True) if d]
            owner = row.get("owner", "").upper()
            whose = "" if owner in ("", self.tag) else f" (owned by {owner}, held by you)"
            text = f"{label}{whose} was bombed: {', '.join(hit)} damaged and out of action until repaired"
            out.append(alerts_mod.Alert("bombed", alerts_mod.WAKE, self.tag, text,
                                        row.get("_date") or date,
                                        f"bomb|{sid}|{'/'.join(f'{d:g}' for d in damage)}"))
        return out
