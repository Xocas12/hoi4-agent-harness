"""Which window system this session has, and what the chat overlay does about it (#471).

The overlay (chat_overlay.py) follows the game window: it needs the list of windows with their
titles and pids, the game's rectangle, which window is in front, and whether Ctrl+Enter is held.
On Windows that is user32 (chat_overlay.Win, unchanged). Elsewhere:

* **X11** (``DISPLAY`` set, not a Wayland session): plat/x11.py, Xlib through ctypes.
* **Wayland**: a Wayland compositor does not tell one program where another's window is, which
  window is in front, or what keys are held. No overlay is possible by design. The chat opens
  as a separate window (chat_gui) instead.
* **macOS**: plat/quartz.py can list windows and read keys, but a borderless Tk panel there
  cannot be relied on to take the keyboard or to show above a full-screen game, and none of it
  has run on a Mac. The default is the separate window; ``HOI4_CHAT_OVERLAY=overlay`` tries the
  panel.

``HOI4_CHAT_OVERLAY``: ``overlay`` to try the panel wherever a backend exists (Wayland's
XWayland included), ``window`` for the separate window everywhere but Windows.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping

from . import LINUX, MACOS, WINDOWS, current

OVERLAY_ENV = "HOI4_CHAT_OVERLAY"
OVERLAY, WINDOW = "overlay", "window"
X11, WAYLAND, QUARTZ, NO_DISPLAY = "x11", "wayland", "quartz", "none"


class BackendError(RuntimeError):
    """The window backend could not start; the text says why."""


def session_kind(environ: Mapping[str, str] | None = None, osname: str | None = None) -> str:
    """``windows``, ``quartz``, ``wayland``, ``x11`` or ``none`` (no display at all)."""
    env = os.environ if environ is None else environ
    osname = osname or current()
    if osname == WINDOWS:
        return WINDOWS
    if osname == MACOS:
        return QUARTZ
    if (env.get("XDG_SESSION_TYPE") or "").strip().lower() == "wayland" or env.get("WAYLAND_DISPLAY"):
        return WAYLAND
    return X11 if env.get("DISPLAY") else NO_DISPLAY


def overlay_plan(environ: Mapping[str, str] | None = None, osname: str | None = None) -> tuple[str, str]:
    """(``overlay`` or ``window``, why): what the chat does in this session."""
    env = os.environ if environ is None else environ
    kind = session_kind(env, osname)
    asked = (env.get(OVERLAY_ENV) or "").strip().lower()
    if kind == WINDOWS:
        return OVERLAY, "Windows"
    if kind == NO_DISPLAY:
        return WINDOW, "there is no display (DISPLAY is not set), so no chat window either"
    if asked == WINDOW:
        return WINDOW, f"{OVERLAY_ENV}=window"
    if asked == OVERLAY:
        return OVERLAY, f"{OVERLAY_ENV}=overlay"
    if kind == WAYLAND:
        return WINDOW, ("this is a Wayland session, and Wayland does not let a program see where "
                        "another's window is or which is in front")
    if kind == QUARTZ:
        return WINDOW, ("on macOS the panel on the game window is untested and off by default "
                        f"({OVERLAY_ENV}=overlay tries it)")
    return OVERLAY, "X11"


def backend(environ: Mapping[str, str] | None = None, osname: str | None = None):
    """The window backend for this session (the object chat_overlay.Overlay calls), or
    BackendError saying why there is none."""
    kind = session_kind(environ, osname)
    if kind == WINDOWS:
        from ..chat_overlay import Win

        return Win()
    if kind == QUARTZ:
        from . import quartz

        return quartz.Quartz()
    if kind in (X11, WAYLAND):                     # Wayland on request: the XWayland server
        from . import x11

        env = os.environ if environ is None else environ
        if not env.get("DISPLAY"):
            raise BackendError("there is no X display (DISPLAY is not set)")
        return x11.X11(env.get("DISPLAY"))
    raise BackendError("there is no display (DISPLAY is not set)")


# --- is that process still the one we saw --------------------------------------------------------


def _exists(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True                               # it exists; we may not signal it
    return True


def _linux_identity(pid: int) -> int | None:
    """The start time in clock ticks, None for a zombie or a pid that is gone."""
    try:
        with open(f"/proc/{int(pid)}/stat", encoding="utf-8", errors="replace") as handle:
            stat = handle.read()
        fields = stat[stat.rindex(")") + 2:].split()
        return None if fields[0] == "Z" else int(fields[19])
    except (OSError, ValueError, IndexError):
        return None


def _mac_identity(pid: int) -> int | None:
    from .memory import _mac_created

    made = _mac_created(pid)
    return None if made is None else int(made)


class Alive:
    """``alive(pid)`` for the overlay's Lifetime off Windows: the process exists and is the one
    first asked about (its start time is remembered, so a pid given to another process is not
    it). ``identity`` costs a file read on Linux and a ``ps`` on macOS, so it is asked at most
    every ``every_s``; between asks only existence is checked."""

    def __init__(self, identity: Callable[[int], int | None] | None = None,
                 exists: Callable[[int], bool] = _exists, every_s: float | None = None,
                 clock: Callable[[], float] = time.monotonic, osname: str | None = None):
        osname = osname or current()
        self.identity = identity or (_mac_identity if osname == MACOS else _linux_identity)
        self.every_s = (2.0 if osname == MACOS else 0.0) if every_s is None else every_s
        self.exists, self.clock = exists, clock
        self.first: dict[int, int | None] = {}
        self.asked: dict[int, float] = {}
        self.missed: dict[int, int] = {}

    def __call__(self, pid: int) -> bool:
        pid = int(pid)
        if not self.exists(pid):
            return False
        now = self.clock()
        if pid in self.first and now - self.asked[pid] < self.every_s:
            return True
        self.asked[pid] = now
        seen = self.identity(pid)
        if seen is None and self.every_s:
            # an identity that is asked by running a program (macOS: ps) can fail once for no
            # reason: only two misses in a row count, while the pid still exists
            self.missed[pid] = self.missed.get(pid, 0) + 1
            return self.missed[pid] < 2
        self.missed.pop(pid, None)
        if pid not in self.first:
            self.first[pid] = seen
        return seen is not None and seen == self.first[pid]


__all__ = ["Alive", "BackendError", "LINUX", "OVERLAY", "WINDOW", "backend", "overlay_plan", "session_kind"]
