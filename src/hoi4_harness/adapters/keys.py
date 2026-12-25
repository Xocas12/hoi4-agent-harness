"""Keys as hardware scan codes, for the fake game only.

No key reaches a real game or any window from here (``no_input.py``, the owner's rule of
2026-12-25): the operating-system sender this module had was deleted. What is left is the key
tables, the chord order and the text typing, all through one injected function,
``send(scan_code, up)``, which the fake game supplies (``fakegame.FakeHOI4.send``, ``FileKeys``).
``ScanCodeKeys()`` without one refuses.

Typing text: lowercase letters, digits, space, ``-``, ``'``, ``,`` and ``.`` map to
a scan code; uppercase letters and ``_`` go with shift. Anything else (``ö``, say)
has no scan code on a US layout and cannot be typed: ``type_text`` refuses the
whole string before sending a single key, so a half-typed search never happens.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from ..no_input import removed

_ROWS = {
    "q": 0x10, "w": 0x11, "e": 0x12, "r": 0x13, "t": 0x14, "y": 0x15, "u": 0x16, "i": 0x17,
    "o": 0x18, "p": 0x19, "a": 0x1E, "s": 0x1F, "d": 0x20, "f": 0x21, "g": 0x22, "h": 0x23,
    "j": 0x24, "k": 0x25, "l": 0x26, "z": 0x2C, "x": 0x2D, "c": 0x2E, "v": 0x2F, "b": 0x30,
    "n": 0x31, "m": 0x32,
}
SCAN_CODES: dict[str, int] = {
    **_ROWS,
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06, "6": 0x07, "7": 0x08, "8": 0x09,
    "9": 0x0A, "0": 0x0B, "-": 0x0C, "backspace": 0x0E, "tab": 0x0F, "enter": 0x1C,
    "ctrl": 0x1D, "shift": 0x2A, "alt": 0x38, "space": 0x39, "escape": 0x01,
    "'": 0x28, ",": 0x33, ".": 0x34,
    "kp_plus": 0x4E, "kp_minus": 0x4A,
    # The key left of 1: the console key on every layout, wherever its legend
    # sits (` on US, ^ on German, ; on Swedish). A scan code is a position.
    "grave": 0x29,
}
ALIASES = {
    "return": "enter", "esc": "escape", "control": "ctrl", "add": "kp_plus",
    "subtract": "kp_minus", "plus": "kp_plus", "minus": "kp_minus", " ": "space",
}
_NAMES: dict[int, str] = {code: name for name, code in SCAN_CODES.items()}
#: What shift turns a typed character into: the key that carries it.
SHIFTED = {"_": "-"}

SendFn = Callable[[int, bool], None]


def scan_code(key: str) -> int:
    name = " " if key == " " else key.strip().lower()
    name = ALIASES.get(name, name)
    if name.startswith("0x"):
        # A raw scan code, for a key this table does not name (a rebound console key).
        try:
            code = int(name, 16)
        except ValueError:
            raise ValueError(f"no scan code for key {key!r}") from None
        if not 0 < code < 0x80:
            raise ValueError(f"scan code {key!r} is outside 0x01-0x7F")
        return code
    if name not in SCAN_CODES:
        raise ValueError(f"no scan code for key {key!r}")
    return SCAN_CODES[name]


def key_name(code: int) -> str | None:
    """The key a scan code names, or None. The inverse of ``scan_code``, for
    anything that has to read the keys the harness sent (the fake game)."""
    return _NAMES.get(code)


def parse_chord(spec: str) -> list[int]:
    """``'ctrl+shift+tab'`` -> scan codes, modifiers first, in the order written."""
    if spec == "+":
        return [scan_code("kp_plus")]
    return [scan_code(part) for part in spec.split("+")]


def text_chords(text: str) -> list[list[int]]:
    """One chord per character, or ValueError naming the first untypable one."""
    chords = []
    for char in text:
        if char in SHIFTED:
            chords.append([SCAN_CODES["shift"], SCAN_CODES[SHIFTED[char]]])
        elif char.isascii() and char.isupper():
            chords.append([SCAN_CODES["shift"], SCAN_CODES[char.lower()]])
        elif char in SCAN_CODES or char == " ":
            chords.append([scan_code(char)])
        else:
            raise ValueError(
                f"cannot type {char!r} (U+{ord(char):04X}): it has no scan code; "
                "choose an ASCII-only fragment"
            )
    return chords


class ScanCodeKeys:
    """Presses chords and types text as scan codes, into the sender it was given (the fake game's)."""

    def __init__(self, send: SendFn | None = None, sleep: Callable[[float], None] = time.sleep,
                 key_gap: float = 0.03, hold: float = 0.06, char_gap: float = 0.02):
        if send is None:
            raise removed("a keyboard with no injected sender (ScanCodeKeys without send=)",
                          "Only the fake game has one.")
        self._send = send
        self._sleep = sleep
        self.key_gap, self.hold, self.char_gap = key_gap, hold, char_gap
        #: Called right after every key event goes out. Rival mode uses it to take the
        #: system's last-input stamp as its own, so a stamp that differs later is a person's.
        self.on_send: Callable[[], None] | None = None
        #: Called right before every key event goes out (and may only observe: raising here
        #: would leave a key down). Rival mode checks for the person's input between two of
        #: our events, so one that falls inside a chord is seen at its next event.
        self.before_send: Callable[[], None] | None = None

    def _emit(self, code: int, up: bool) -> None:
        if self.before_send is not None:
            self.before_send()
        self._send(code, up)
        if self.on_send is not None:
            self.on_send()

    def chord(self, spec: str) -> None:
        self._chord(parse_chord(spec))

    def _chord(self, codes: list[int]) -> None:
        for code in codes:
            self._emit(code, False)
            self._sleep(self.key_gap)
        self._sleep(self.hold)
        for code in reversed(codes):
            self._emit(code, True)
            self._sleep(self.key_gap)

    @contextmanager
    def held(self, spec: str) -> Iterator[None]:
        """Keep a key (or chord) down while the body runs: shift for a queued order."""
        codes = parse_chord(spec)
        for code in codes:
            self._emit(code, False)
            self._sleep(self.key_gap)
        try:
            yield
        finally:
            for code in reversed(codes):
                self._emit(code, True)
                self._sleep(self.key_gap)

    def type_text(self, text: str) -> None:
        chords = text_chords(text)       # every character checked before any is sent
        for codes in chords:
            self._chord(codes)
            self._sleep(self.char_gap)


class GuiKeys:
    """Keys through an injected mouse-and-keyboard double (what a test hands the driver as
    ``gui=``). Nothing real is behind it."""

    def __init__(self, gui):
        self._gui = gui

    def chord(self, spec: str) -> None:
        parts = spec.split("+") if spec != "+" else ["+"]
        if len(parts) > 1 and hasattr(self._gui, "hotkey"):
            self._gui.hotkey(*parts)
        else:
            self._gui.press(spec)

    @contextmanager
    def held(self, spec: str) -> Iterator[None]:
        parts = spec.split("+") if spec != "+" else ["+"]
        for part in parts:
            self._gui.keyDown(part)
        try:
            yield
        finally:
            for part in reversed(parts):
                self._gui.keyUp(part)

    def type_text(self, text: str) -> None:
        self._gui.write(text, interval=0.02)
