"""The player changing country mid-campaign: a civil war side, a mod's tag switch, `tag` by hand.

HOI4 has no on_action for "the player now plays another country", so the harness watches two
things and believes only the second:

- a HINT: a state line under another tag reading ``ai=0`` (logtail ``human_tags``). In co-op every
  human friend reads ai=0 too, so a hint alone never switches; it asks for a save now;
- the PROOF: the newest harness save's header ``player="TAG"``, which is the host's country.

On a confirmed switch the runner marks the new tag for the mod, unmarks the old, points every
reader at the new tag, runs the campaign start again for it (cadence, human_ai), and tells the
model in the brief. ``campaign_state.json`` keeps ``country`` so a resumed run plays the new tag.
"""

from __future__ import annotations

import re
from pathlib import Path

PLAYER = re.compile(rb'\bplayer="?([A-Z0-9]{3})"?')
HEAD_BYTES = 8192


def save_player(path: Path) -> str | None:
    """The ``player=`` tag in a save's header, or None (no file, binary or no such key)."""
    from ..shared_read import read_shared

    try:
        head = read_shared(Path(path), HEAD_BYTES)       # never in the game's way (#1554)
    except OSError:
        return None
    found = PLAYER.search(head)
    return found.group(1).decode("ascii") if found else None


def hints(human_tags: dict[str, str], current: str, date: str | None,
          asked: set[str], window_days: int = 30) -> list[str]:
    """Tags read as human (ai=0) lately, other than ours, not already chased with a save."""
    from ..world import _days

    out = []
    for tag, seen in sorted(human_tags.items()):
        if tag == current or tag in asked:
            continue
        gap = _days(seen, date) if seen and date else 0
        if gap is not None and gap > window_days:
            continue
        out.append(tag)
    return out


def readers(adapter) -> list:
    """Every object along the adapter that keeps a ``country`` filter (logtail, combined...)."""
    found, seen = [], set()
    stack = [adapter]
    while stack:
        obj = stack.pop()
        if obj is None or id(obj) in seen:
            continue
        seen.add(id(obj))
        if "country" in getattr(obj, "__dict__", {}):
            found.append(obj)
        for name in ("reader", "log", "primary", "secondary", "inner", "base", "adapters"):
            child = getattr(obj, name, None)
            if isinstance(child, (list, tuple)):
                stack.extend(child)
            elif child is not None and not isinstance(child, (str, bytes, int, float, Path)):
                stack.append(child)
    return found


def retarget(adapter, tag: str) -> int:
    """Point every reader's country filter at ``tag``; how many were changed."""
    n = 0
    for obj in readers(adapter):
        try:
            obj.country = tag
            n += 1
        except AttributeError:
            continue
    return n


def mark_lines(old: str, new: str) -> list[str]:
    """Console lines that move the mod's harness mark from ``old`` to ``new``."""
    lines = [f"effect {new} llm_bridge_mark_harness"]
    if old and old != new:
        lines.append(f"effect {old} llm_bridge_unmark_harness")
    return lines


def brief_text(old: str, new: str, date: str, why: str) -> str:
    return (f"YOU NOW PLAY {new} (was {old}) from {date}: {why}. Everything in this brief is "
            f"{new}'s: its states, divisions, wars, focus tree and laws. Plans, directives and "
            f"promises made as {old} no longer bind you; {old} is another country now. Read the "
            "full situation before ordering anything.")
