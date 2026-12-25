"""The owner's rule (2026-12-25): an agent does not click.

A single player game may be shared with the person playing it, and a click or a key the harness
sends lands in whatever window is in front: in rehearsal 9 an idle-gated click went into the
person's browser (#534). An idle gate is therefore no substitute, and there is none here:

* nothing in this repository sends a mouse or keyboard event to the game or to any window,
  and nothing walks a menu;
* a game action goes through the engine's own commands (``cmdchannel``: ``CPauseGame``,
  ``CSetGameSpeedCommand``, ``CAutosave`` and the ones mapped since) or through the mod
  (``memchannel``, the inbox). An action that has neither is done by the person, or not done;
* a save is loaded by the person, or from the command line (``play-ai --continue-save``,
  which starts the game with ``-continuelastsave``).

The operating-system senders were deleted, not switched off: the scan-code sender (SendInput,
XTest, CGEvent), the pyautogui mouse, the lobby and load-menu clickers and the call that pulled
the game window to the front. What is left of the old hotkey adapters runs against the fake game
only, through an injected sender, and says :class:`SyntheticInputRemoved` anywhere else.
``tests/test_568_no_synthetic_input.py`` scans every module and script for a way back in.
"""

from __future__ import annotations

RULE = ("an agent does not click (owner's rule, 2026-12-25): the harness sends no mouse or "
        "keyboard input to the game or to any window")


class SyntheticInputRemoved(RuntimeError):
    """Something asked for real mouse or keyboard input. There is no code left that sends it."""


def removed(what: str, instead: str = "") -> SyntheticInputRemoved:
    """The error for ``what`` (a path that used to send input), with what to do instead."""
    tail = f" {instead}" if instead else ""
    return SyntheticInputRemoved(
        f"{what} needs synthetic input, which was removed: {RULE}. Game actions go through the "
        f"engine's commands (play-ai --command-dll) or the mod; anything else is the person's.{tail}")
