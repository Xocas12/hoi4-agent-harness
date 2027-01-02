"""#908: a game.log left by another game is set aside before a responder reads anything.

play-ai starts the responders before the game, so game.log still holds the last game: its wars,
news and dates reached a new game's first chat answer. The game writes game.log anew when it
starts, so a log older than every running game process (or with no game running) is not this
game's. It is renamed to ``game.log.previous`` and an empty file left in its place."""

from __future__ import annotations

import os
import sys
from pathlib import Path

PREVIOUS = "game.log.previous"
#: Seconds a log may be older than the game process and still be its own (file time grain).
SLACK_S = 5.0


def game_start_times() -> list[float] | None:
    """The creation time of every running game, [] with none, None when that cannot be told."""
    try:
        if sys.platform != "win32":
            from .plat import process

            return [made for _pid, made in process.list_games()]
        from .campaign.watch import process_pids
        from .cmdchannel import process_started

        pids = process_pids("hoi4.exe")
        times = None if pids is None else [process_started(pid) for pid in pids]
    except Exception:  # noqa: BLE001 - unknown: the log is left as it is
        return None
    return None if times is None or None in times else times


def set_aside_old_log(game_log: Path | None) -> Path | None:
    """Move another game's game.log out of the readers' way; where it went, None when it stays."""
    if game_log is None:
        return None
    try:
        written = Path(game_log).stat()
    except OSError:
        return None
    if not written.st_size:
        return None
    started = game_start_times()
    if started is None or (started and written.st_mtime >= min(started) - SLACK_S):
        return None
    aside = Path(game_log).with_name(PREVIOUS)
    try:
        os.replace(game_log, aside)
        Path(game_log).touch()
    except OSError:             # held (a game is writing it) or a read-only folder
        return None
    return aside
