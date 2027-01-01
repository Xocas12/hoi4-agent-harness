"""#1417: the person loaded a save and took another country.

``--me`` is what play-ai was started with. The proof of a change is the newest save written in
this session: its header's ``player=`` (campaign/switch.py). A state line reading ``ai=0`` is no
proof and is not looked at. play-ai writes the country to ``person.json`` in the session folder,
which each responder reads (Responder.person_tick)."""

from __future__ import annotations

import json
from pathlib import Path

from .campaign.switch import HEAD_BYTES, PLAYER
from .shared_read import read_shared

PERSON_FILE = "person.json"


class SaveWatch:
    """The ``player=`` of the newest save in ``save_dir`` written since ``since``."""

    def __init__(self, save_dir: Path, since: float):
        self.save_dir, self.since = Path(save_dir), since
        self._seen: tuple | None = None

    def player(self) -> str | None:
        """The tag, once per new save; None with no save newer than the last one read."""
        try:
            saves = [(p.stat().st_mtime, str(p)) for p in self.save_dir.glob("*.hoi4")]
            newest = max((s for s in saves if s[0] >= self.since), default=None)
            if newest is None or newest == self._seen:
                return None
            found = PLAYER.search(read_shared(Path(newest[1]), HEAD_BYTES))
        except OSError:
            return None
        if found is None:
            return None              # binary, or half written: looked at again
        self._seen = newest
        return found.group(1).decode("ascii")


def write_person(folder: Path, tag: str) -> None:
    (Path(folder) / PERSON_FILE).write_text(json.dumps({"player": tag}), encoding="utf-8")


def read_person(folder: Path) -> str | None:
    try:
        return str(json.loads((Path(folder) / PERSON_FILE).read_text(encoding="utf-8"))["player"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def told(old: str, new: str, stopped: bool) -> str:
    """What the person reads."""
    text = f"You now play {new}, not {old}. Requests you send are now held for the AI countries as {new}'s."
    if stopped:
        text += (f" {new} was run by the AI: it gives no more orders and holds nothing back from "
                 "the game. It does not take the country back by itself.")
    return (text + f" For the AI countries to treat you as {new} in everything, save, quit the game "
            f"and start play-ai again with --me {new}.")
