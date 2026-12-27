"""A stand-in game window for the chat overlay (#1011): ``hoi4-harness chat-overlay --stand-in``.

The overlay finds the game by its window title, so a plain window titled "Hearts of Iron IV
(stand-in)" is a game to it. This module is that window, run as its own process (the real game
is one too): a dark map-coloured window that can be moved, resized and closed, and a clock that
writes ``game_date.json`` beside the chat file once a second, so the panel's StartFold (#366)
opens it after a few seconds as the first real date advance would. No game is started, nothing
is sent to any window, and the chat files are the stand-in folder's, not the real ones.

``python -m hoi4_harness.overlay_standin FOLDER`` runs the window; ``seed(FOLDER)`` writes the
sample conversation the stand-in overlay shows.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

TITLE = "Hearts of Iron IV (stand-in)"
SIZE = (1280, 720)
START = "1936-01-01"

LONG = ("We have watched the Rhineland closely. Our divisions are not ready for a war in the "
        "west this year, and our factories are still being converted. If you guarantee Austria "
        "we will read it as a hostile act; if you stay out of the Danube we will stay out of the "
        "Low Countries. Think about the price of steel before you answer. We will keep the trade "
        "agreement as long as the rubber keeps coming, and we expect an answer before the spring "
        "manoeuvres begin, because after that the generals decide, not us.")


def seed(folder: Path) -> Path:
    """A chat file with a few lines (one long enough to fold) when there is none yet."""
    from .chat import ChatLog

    log = ChatLog(Path(folder) / "chat.jsonl")
    if not log.messages():
        log.post("GER", "person", "Good morning. Shall we talk about Austria?", date="1936.1.1")
        log.post("person", "GER", "Only if you talk about the Rhineland first.", date="1936.1.1")
        log.post("GER", "person", LONG, date="1936.1.2")
        log.post("SOV", "global", "The Soviet Union wants peace with every neighbour.", date="1936.1.2")
    return log.path


def date_after(seconds: int) -> str:
    """The stand-in clock's date ``seconds`` after it started: one game day a second (the game's
    calendar, game_calendar.py: no leap days)."""
    from .game_calendar import add_days

    return add_days(START, max(0, seconds))


def main(argv: list[str]) -> int:  # pragma: no cover - needs a display
    import tkinter as tk

    folder = Path(argv[0]) if argv else Path(".")
    target = folder / "game_date.json"
    root = tk.Tk()
    root.title(TITLE)
    root.geometry(f"{SIZE[0]}x{SIZE[1]}+120+80")
    root.configure(bg="#2b3a2a")
    tk.Label(root, text="Stand-in game window for the chat overlay.\nMove or resize this window: "
             "the panel follows it.\nClose it to end the test.", bg="#2b3a2a", fg="#e6dcc3",
             font=("Georgia", 12)).pack(pady=40)
    clock = tk.Label(root, bg="#2b3a2a", fg="#e3c77d", font=("Georgia", 14, "bold"))
    clock.pack()
    state = {"s": 0}

    def tick() -> None:
        date = date_after(state["s"])
        clock.configure(text=date)
        try:
            target.write_text(json.dumps({"date": date, "ts": 0}), encoding="utf-8")
        except OSError:
            pass
        state["s"] += 1
        root.after(1000, tick)

    root.after(1000, tick)
    root.mainloop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv[1:]))
