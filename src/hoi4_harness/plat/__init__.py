"""The platform layer: everything play-ai needs from the operating system, in one package.

Hearts of Iron IV ships for Windows, Linux and macOS. The harness was written on Windows; the
modules here name the OS once (:func:`current`) and hold what differs per OS, so the rest of the
harness asks this package instead of testing ``sys.platform`` itself:

* ``gamepaths``  where Steam, the game, its executable, the user folder, the launcher's files
  and the logs are (#468);
* ``process``    the running game (pid and creation time), launching and ending it, the helper
  processes, the desktop shortcut and the test mode's user-folder isolation (#469);
* ``memory``     another process's memory: /proc/<pid>/mem on Linux, mach_vm on macOS (#470);
* ``windowing``, ``x11`` and ``quartz``  what the chat overlay asks of the window system, per
  session (#471). It reads the keyboard (the person's own Ctrl+Enter) and never writes to it:
  the key senders this package had were deleted (no_input.py).

Windows keeps the code it had (memchannel.WinProcess, chat_overlay.Win, session_pids): this
package dispatches to it and adds nothing to it. Linux and macOS are **experimental**: the code is
tested against fakes and on CI runners, never against a running game (docs/platforms.md has the
live probes an owner runs).

``current()`` reads ``sys.platform`` each time it is called, so a test fakes an OS by
monkeypatching ``sys.platform``.
"""

from __future__ import annotations

import sys

WINDOWS, LINUX, MACOS = "windows", "linux", "macos"
#: The platforms no running game has verified yet (docs/platforms.md).
EXPERIMENTAL = frozenset({LINUX, MACOS})
#: The game process's image name per OS (what the process list shows).
GAME_IMAGES = {WINDOWS: "hoi4.exe", LINUX: "hoi4", MACOS: "hoi4"}


def current() -> str:
    """``windows``, ``macos`` or ``linux`` (every other POSIX counts as Linux)."""
    if sys.platform in ("win32", "cygwin"):
        return WINDOWS
    if sys.platform == "darwin":
        return MACOS
    return LINUX


def is_windows() -> bool:
    return current() == WINDOWS


def experimental(osname: str | None = None) -> bool:
    return (osname or current()) in EXPERIMENTAL


def game_image(osname: str | None = None) -> str:
    """``hoi4.exe`` on Windows, ``hoi4`` elsewhere."""
    return GAME_IMAGES[osname or current()]


def game_images() -> frozenset[str]:
    """Every image name a game row of a pids.json may carry, lower case: this OS's, and
    ``hoi4.exe`` (rows written by the Windows rigs, and the fakes of the tests)."""
    return frozenset({game_image().lower(), GAME_IMAGES[WINDOWS]})
