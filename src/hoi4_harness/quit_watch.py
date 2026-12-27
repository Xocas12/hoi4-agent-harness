"""What the game is doing after the person may have quit: at the main menu, closing, or closed.

On 2026-12-27 the owner said twice that they had quit, but hoi4.exe stayed up with its window
visible and responding, 1.3 to 2 cores busy, and nothing new in game.log; it was ended by hand
both times. Nothing in the harness holds the exit (the DLL has no detach code, its pipe thread
ends with ExitProcess, the Present hook only drains its queue), and "Quit" in the game's menu
leaves to the main menu unless "Exit to desktop" is chosen. play-ai waited without a word.

While play-ai waits for the game, this asks the command DLL (already in the game: nothing is
injected here) every 30 s what it sees, with the same state read the clock uses, which posts
nothing:

* an answer with the clock known: a game is on screen;
* an answer without a clock (the DLL's ``ingame_idler`` is NULL): the main menu, the lobby or a
  loading screen;
* no answer at all: the game draws no frames (the DLL drains its pipe in the Present hook), so it
  is closing, or minimized;
* no pipe: the DLL is not in this game, and nothing is said.

It says so once per stretch, and when the game has closed it prints the time. Each change of
state is a row in ``quit_watch.jsonl`` in the session folder, so an exit can be timed later.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

IN_GAME = "in game"
OUT_OF_GAME = "out of game"
NO_FRAMES = "no frames"
NO_DLL = "no dll"

EVERY_S = 30.0          # between two state reads
MENU_AFTER_S = 180.0    # out of a game this long: said (a load can take minutes)
FRAMES_AFTER_S = 60.0   # no frame drawn this long: said
REPEAT_S = 300.0        # while it stays closing, said again this often


class PipeTransport:
    """The DLL's pipe and log for a game it is already in. Unlike ``cmdchannel.WindowsTransport``
    it never injects and never opens the game's memory: a message goes only to a pipe the DLL
    made, so with no DLL there is nothing to write to."""

    def __init__(self, pid: int, log_dir: Path):
        from .cmdchannel import DllLog

        self.pid = pid
        self.pipe_name = rf"\\.\pipe\llmb-cmd-{pid}"
        self.log = Path(log_dir) / "llmb_cmd.log"
        self._log = DllLog(self.log, pid)

    def attach(self) -> None:
        self._log.start = 0
        self._log.pos = self.log.stat().st_size if self.log.exists() else 0

    def signatures_matched(self) -> bool | None:
        return self._log.signatures_matched()

    def recipe_version(self) -> int:
        return self._log.recipe_version()

    def send(self, message: bytes) -> None:
        # One try: the pipe is shared with the responders; a busy pipe is one missed read.
        with open(self.pipe_name, "wb", buffering=0) as pipe:
            pipe.write(message)

    def acks(self) -> list[str]:
        return self._log.acks()


def dll_probe(pids: Callable[[], list[int]], dll: Path, timeout: float = 5.0) -> Callable[[], str | None]:
    """A probe for :class:`QuitWatch`: what the DLL in the session's game sees now, or None when
    it cannot tell (no live game row, an older DLL)."""
    from . import cmdchannel

    channels: dict[int, object] = {}

    def probe() -> str | None:
        live = pids()
        if not live:
            return None
        pid = live[-1]
        channel = channels.get(pid)
        if channel is None:
            channel = cmdchannel.CommandChannel(PipeTransport(pid, Path(dll).resolve().parent),
                                                Path(dll), _seq=cmdchannel.seq_base())
            channel.adopt()
            channels.clear()
            channels[pid] = channel
        if channel.transport.signatures_matched() is not True:
            return NO_DLL
        try:
            ack = channel.post_wait(cmdchannel.STATE, timeout)
        except OSError:
            return NO_DLL                       # no pipe: the DLL is not in this game (or it is gone)
        except cmdchannel.NotReady:
            return None
        if not ack:
            return NO_FRAMES                    # sent, never drained: no frame drawn
        if ack.refused:
            return None                         # a DLL too old to read the clock
        return IN_GAME if ack.paused is not None else OUT_OF_GAME

    return probe


class QuitWatch:
    """Polled from play-ai's wait loop; says what it sees, each once per stretch."""

    def __init__(self, out: Callable[[str], None], probe: Callable[[], str | None] | None,
                 log: Path | None = None, *, clock: Callable[[], float] = time.time,
                 every: float = EVERY_S, menu_after: float = MENU_AFTER_S,
                 frames_after: float = FRAMES_AFTER_S, repeat: float = REPEAT_S):
        self.out, self.probe, self.log, self.clock = out, probe, log, clock
        self.every, self.menu_after, self.frames_after, self.repeat = every, menu_after, frames_after, repeat
        self.state: str | None = None
        self.since = 0.0
        self.last_poll: float | None = None
        self.seen_game = False
        self.last_in_game: float | None = None
        self.said_at: float | None = None

    def _row(self, **row) -> None:
        if self.log is None:
            return
        try:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            with self.log.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"t": round(self.clock(), 1), **row}) + "\n")
        except OSError:
            pass

    def poll(self) -> None:
        if self.probe is None:
            return
        now = self.clock()
        if self.last_poll is not None and now - self.last_poll < self.every:
            return
        self.last_poll = now
        try:
            state = self.probe()
        except Exception:  # noqa: BLE001 - the wait goes on without it
            state = None
        if state is None:
            return
        if state != self.state:
            self.state, self.since, self.said_at = state, now, None
            self._row(state=state)
        if state == IN_GAME:
            self.seen_game, self.last_in_game = True, now
            return
        if not self.seen_game:
            return                              # still starting or loading: not the person's quit
        held = now - self.since
        if state == OUT_OF_GAME and held >= self.menu_after and self.said_at is None:
            self.said_at = now
            self.out(f"The game has been out of a game for {_minutes(held)} (the main menu, or "
                     "loading a save). To end the session, choose Quit and then Exit to desktop; "
                     "play-ai tidies up once the game has closed.")
        elif state == NO_FRAMES and held >= self.frames_after and (
                self.said_at is None or now - self.said_at >= self.repeat):
            first = self.said_at is None
            self.said_at = now
            self.out(("The game has drawn no frame for " if first else "Still no frame from the game after ")
                     + f"{_minutes(held)}: it is closing, or minimized. play-ai tidies up once it "
                     "has closed.")

    def ended(self) -> None:
        """The game has closed: the time, and how long after it left its last game."""
        now = self.clock()
        stamp = time.strftime("%H:%M:%S", time.localtime(now))
        after = ""
        if self.seen_game and self.state in (OUT_OF_GAME, NO_FRAMES) and self.last_in_game is not None:
            after = f", {_minutes(now - self.last_in_game)} after it last showed a game"
        self._row(state="closed")
        self.out(f"The game closed at {stamp}{after}.")


def _minutes(seconds: float) -> str:
    m = int(seconds // 60)
    return f"{m} min" if m else f"{int(seconds)} s"
