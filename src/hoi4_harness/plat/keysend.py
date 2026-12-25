"""Key input off Windows (#471): what adapters/keys.py's scan codes become.

adapters/keys.py speaks PC scan codes (set 1) and on Windows hands them to SendInput. Here:

* **X11**: the XTest extension (``XTestFakeKeyEvent``), which the server treats as a key from a
  keyboard. An X keycode is the kernel's key number plus 8, and the kernel's key numbers for
  the keys in keys.SCAN_CODES are the set-1 scan codes, so the keycode is ``scan + 8``: a
  position on the keyboard, as on Windows, not a character.
* **macOS**: ``CGEventCreateKeyboardEvent`` and ``CGEventPost``, with the ANSI virtual keycode
  of the same key. macOS delivers posted events only from a program the person has allowed
  under Privacy & Security > Accessibility; without that this refuses, in words.
* **Wayland**: refused. A Wayland compositor does not let one program send keys to another.

Unverified: whether the game's own input layer takes these on Linux or macOS (on Windows it
ignores synthetic events that carry no scan code). No play-ai path sends keys.
"""

from __future__ import annotations

import ctypes
from collections.abc import Callable, Mapping

from . import windowing

#: keys.SCAN_CODES name -> macOS virtual keycode (ANSI layout positions).
MAC_KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11,
    "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21,
    "6": 22, "5": 23, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "o": 31, "u": 32, "i": 34,
    "p": 35, "enter": 36, "l": 37, "j": 38, "'": 39, "k": 40, ",": 43, "n": 45, "m": 46, ".": 47,
    "tab": 48, "space": 49, "grave": 50, "backspace": 51, "escape": 53, "shift": 56, "alt": 58,
    "ctrl": 59, "kp_plus": 69, "kp_minus": 78,
}
MAC_FLAGS = {"shift": 0x20000, "ctrl": 0x40000, "alt": 0x80000}
X_KEYCODE_OFFSET = 8


def _unsupported(text: str) -> Exception:
    from ..adapters.keys import UnsupportedPlatform

    return UnsupportedPlatform(text)


def x_keycode(scan: int) -> int:
    """Set-1 scan codes and the kernel's key numbers agree up to 0x58 (F12); a raw code above
    that (keys.scan_code takes any) would be another key, so it is refused."""
    if not 0 < int(scan) <= 0x58:
        raise _unsupported(f"scan code {int(scan):#04x} has no X keycode in this mapping (0x01-0x58)")
    return int(scan) + X_KEYCODE_OFFSET


def mac_keycode(scan: int) -> int:
    from ..adapters.keys import key_name

    name = key_name(scan)
    if name not in MAC_KEYCODES:
        raise _unsupported(f"scan code {scan:#04x} has no macOS keycode in this table")
    return MAC_KEYCODES[name]


class X11Keys:
    def __init__(self, display: str | None = None, x=None, xtst=None):
        from . import x11

        try:
            self.x = x or x11.load("X11")
            self.t = xtst or x11.load("Xtst")
        except windowing.BackendError as exc:
            raise _unsupported(f"key input on X11 needs libX11 and libXtst: {exc}") from exc
        ptr = ctypes.c_void_p
        self.x.XOpenDisplay.restype, self.x.XOpenDisplay.argtypes = ptr, [ctypes.c_char_p]
        self.x.XFlush.restype, self.x.XFlush.argtypes = ctypes.c_int, [ptr]
        self.t.XTestFakeKeyEvent.restype = ctypes.c_int
        self.t.XTestFakeKeyEvent.argtypes = [ptr, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        self.t.XTestQueryExtension.restype = ctypes.c_int
        self.t.XTestQueryExtension.argtypes = [ptr] + [ctypes.POINTER(ctypes.c_int)] * 4
        self.d = self.x.XOpenDisplay(display.encode() if display else None)
        if not self.d:
            raise _unsupported(f"the X display {display or '(DISPLAY)'} could not be opened")
        four = [ctypes.c_int(0) for _ in range(4)]
        if not self.t.XTestQueryExtension(self.d, *(ctypes.byref(v) for v in four)):
            raise _unsupported("this X server has no XTest extension, which key input needs")

    def send(self, scan: int, up: bool) -> None:
        if not self.t.XTestFakeKeyEvent(self.d, x_keycode(scan), 0 if up else 1, 0):
            raise OSError("XTestFakeKeyEvent did not accept the key event")
        self.x.XFlush(self.d)


class MacKeys:  # pragma: no cover - needs macOS
    def __init__(self, trusted: Callable[[], bool] | None = None):
        frameworks = "/System/Library/Frameworks"
        self.cg = ctypes.CDLL(f"{frameworks}/CoreGraphics.framework/CoreGraphics")
        self.cf = ctypes.CDLL(f"{frameworks}/CoreFoundation.framework/CoreFoundation")
        ptr = ctypes.c_void_p
        self.cg.CGEventCreateKeyboardEvent.restype = ptr
        self.cg.CGEventCreateKeyboardEvent.argtypes = [ptr, ctypes.c_uint16, ctypes.c_bool]
        self.cg.CGEventSetFlags.restype, self.cg.CGEventSetFlags.argtypes = None, [ptr, ctypes.c_uint64]
        self.cg.CGEventPost.restype, self.cg.CGEventPost.argtypes = None, [ctypes.c_uint32, ptr]
        self.cf.CFRelease.restype, self.cf.CFRelease.argtypes = None, [ptr]
        if trusted is None:
            services = ctypes.CDLL(f"{frameworks}/ApplicationServices.framework/ApplicationServices")
            services.AXIsProcessTrusted.restype = ctypes.c_bool
            trusted = services.AXIsProcessTrusted
        if not trusted():
            raise _unsupported(
                "macOS delivers posted keys only from a program allowed under System Settings > "
                "Privacy & Security > Accessibility. Allow the terminal (or the Python) that runs "
                "the harness there; nothing was sent")
        self.flags = 0

    def send(self, scan: int, up: bool) -> None:
        from ..adapters.keys import key_name

        code = mac_keycode(scan)
        flag = MAC_FLAGS.get(key_name(scan) or "", 0)
        self.flags = (self.flags & ~flag) if up else (self.flags | flag)
        event = self.cg.CGEventCreateKeyboardEvent(None, code, not up)
        if not event:
            raise OSError("CGEventCreateKeyboardEvent returned nothing")
        try:
            self.cg.CGEventSetFlags(event, self.flags)
            self.cg.CGEventPost(0, event)                       # kCGHIDEventTap
        finally:
            self.cf.CFRelease(event)


def make(environ: Mapping[str, str] | None = None, osname: str | None = None) -> Callable[[int, bool], None]:
    """The sender for this session, or keys.UnsupportedPlatform saying why there is none."""
    import os

    env = os.environ if environ is None else environ
    kind = windowing.session_kind(env, osname)
    if kind == windowing.WAYLAND:
        raise _unsupported("this is a Wayland session: Wayland does not let one program send keys "
                           "to another. Scan-code key input works on Windows and in an X11 session")
    if kind == windowing.X11:
        return X11Keys(env.get("DISPLAY")).send
    if kind == windowing.QUARTZ:
        return MacKeys().send
    if kind == windowing.NO_DISPLAY:
        raise _unsupported("there is no display (DISPLAY is not set): no key input off Windows "
                           "without an X11 session")
    raise _unsupported("on Windows scan-code key input goes through SendInput (adapters/keys.py)")


_sender: Callable[[int, bool], None] | None = None


def send(scan: int, up: bool) -> None:
    """adapters/keys.py's default sender off Windows: made on first use, then kept."""
    global _sender
    if _sender is None:
        _sender = make()
    _sender(scan, up)
