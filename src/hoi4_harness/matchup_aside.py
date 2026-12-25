"""A new game moves the last game's files out of the matchup folder (#384).

Rehearsal 4 (12-18) started ``play-ai --new`` in a matchup folder that still held a 1939 game
played to 1940-06: the session chat (``chat.jsonl``, its acts, the overlay's read marks) and in
each country's run dir the plan, the timeline, deliveries, front history, map ring, chat refusals,
initiative counts, live rules and queue. The chat, speak and plan turns read several of those, so
the new game opened on the old one's talk and history. A new game (``--new``, or a ``--start``
other than the saved plans' bookmark) now moves them into a sibling ``<folder>.old-<time>`` with a
note, as the world tree is (#376); ``baked --new`` does the same with its run dir. Nothing is
deleted.

What stays: the session's own ``session.json`` (written by this session before the plans, it
names the settings backup to restore) and each country's ``instructions.txt`` and ``brief.md``
(what the person told that country and the brief they gave it, not a record of the game).
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from pathlib import Path

#: The note in the set-aside folder (the world tree's name for it, world_file.ASIDE_NOTE).
NOTE = "SET_ASIDE.txt"
#: Files of the matchup folder itself that belong to this session, not the last game.
KEEP = frozenset({"session.json"})
#: Files in a country's run dir that are the person's, not the last game's.
KEEP_IN_COUNTRY = frozenset({"instructions.txt", "brief.md"})


@dataclass
class Aside:
    """Where the last game's files went, and those that could not be moved (held open by another
    process: they stay in the matchup folder, and the new game will see them)."""

    folder: Path
    failed: list[str] = field(default_factory=list)


def _move(src: Path, dest: Path, attempts: int) -> bool:
    for attempt in range(attempts):
        try:
            os.replace(src, dest)
            return True
        except OSError:
            if attempt + 1 < attempts:
                time.sleep(0.1 * (attempt + 1))
    return False


def set_aside_matchup(folder: Path, why: str, *, keep=KEEP, keep_in_country=KEEP_IN_COUNTRY,
                      attempts: int = 5) -> Aside | None:
    """Move everything an earlier game left in the matchup ``folder`` into a new sibling
    ``<name>.old-<time>`` with a note saying why, and return it with the files that could not be
    moved (None when there was nothing to move).
    ``keep`` names files of ``folder`` that stay; in each subfolder (a country's run dir) the
    ``keep_in_country`` files stay and the rest moves. Folders stay in place, emptied."""
    folder = Path(folder)
    try:
        children = sorted(folder.iterdir())
    except OSError:
        return None
    moves: list[tuple[Path, str]] = []          # (source, path relative to the set-aside folder)
    for child in children:
        if child.is_dir():
            try:
                inner = sorted(child.iterdir())
            except OSError:
                continue
            moves += [(item, f"{child.name}/{item.name}") for item in inner
                      if item.name not in keep_in_country]
        elif child.name not in keep:
            moves.append((child, child.name))
    if not moves:
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = folder.parent / f"{folder.name}.old-{stamp}"
    n = 1
    while dest.exists():
        n += 1
        dest = folder.parent / f"{folder.name}.old-{stamp}-{n}"
    dest.mkdir(parents=True)
    failed = []
    for src, rel in moves:
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if not _move(src, target, attempts):
            failed.append(rel)
    note = (f"Set aside {time.strftime('%Y-%m-%d %H:%M:%S')} from {folder}: {why}\n"
            "These are an earlier game's files (its chat, plans, timelines and history). Nothing "
            "was deleted; move them back to use them again.\n")
    if failed:
        note += f"Could not move (in use): {', '.join(failed)}\n"
    (dest / NOTE).write_text(note, encoding="utf-8")
    return Aside(dest, failed)
