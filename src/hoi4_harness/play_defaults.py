"""play-ai's defaults in one place (#1046), for the CLI and anything that sets a session up (a
setup window reads these rather than repeating them).

* :data:`CONTROL`: the control profile with no --control, --control-file or $HOI4_CONTROL
  (``commander,micro=ai``: the LLM keeps every domain, the game's AI moves single divisions);
* :func:`dll_request`: whether play-ai builds and loads the command DLL (on Windows when it
  launches the game, unless --no-command-dll or $HOI4_COMMAND_DLL=off);
* :data:`DLL_OFF` and :data:`DLL_LOST`: the words that turn it off, and what a session loses
  without it (the one line a failed build prints).
"""

from __future__ import annotations

import os

from .control_profile import DEFAULT_SPEC as CONTROL

__all__ = ["CONTROL", "DLL_ENV", "DLL_LOST", "DLL_OFF", "dll_request"]

#: the environment variable naming the DLL (a path, ``build`` or an off word)
DLL_ENV = "HOI4_COMMAND_DLL"
#: $HOI4_COMMAND_DLL words that turn the command DLL off (as --no-command-dll)
DLL_OFF = frozenset({"off", "0", "no", "none", "false"})
#: what a session loses without the DLL
DLL_LOST = ("the harness cannot hold the game clock while an LLM country decides, and unit orders "
            "and the command routes fall back to the mod's route")


def dll_request(command_dll: str | None = None, *, no_command_dll: bool = False,
                no_launch: bool = False, environ=None,
                windows: bool | None = None) -> tuple[str | None, bool]:
    """``(asked, by_default)``: None (no DLL), a path, or ``build``. ``no_command_dll`` or an off
    word in $HOI4_COMMAND_DLL: none. ``command_dll`` or $HOI4_COMMAND_DLL: that. Otherwise
    ``build`` by default on Windows when the session launches the game; else none, as before."""
    environ = os.environ if environ is None else environ
    if no_command_dll:
        return None, False
    asked = command_dll or environ.get(DLL_ENV) or None
    if asked and asked.strip().lower() in DLL_OFF:
        return None, False
    if asked:
        return asked, False
    if windows is None:
        from . import plat

        windows = plat.is_windows()
    if windows and not no_launch:
        return "build", True
    return None, False
