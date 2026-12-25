"""The chat overlay's window calls on macOS, through CoreGraphics and ctypes (#471). No pyobjc.

**None of this has run against the game, and the panel is off by default on macOS**
(plat/windowing.py: the chat opens as a separate window; ``HOI4_CHAT_OVERLAY=overlay`` tries
this). What is here:

=================  ==============================================================================
find_games         ``CGWindowListCopyWindowInfo`` (on-screen windows, front to back): the normal
                   windows (layer 0) owned by a game process. The owner's pid comes with the
                   list; window titles need the Screen Recording permission and are not used
rect               ``kCGWindowBounds``
foreground         the first normal window in the list: the one in front
iconic             the window is not on screen (minimised, or on another Space)
activate           ``NSRunningApplication activateWithOptions:`` for the window's process
attach             nothing: macOS has no owner window across programs; the panel stays topmost
chat_key           ``CGEventSourceKeyState``: Control and Return (or keypad Enter) both down
=================  ==============================================================================

A handle is a CGWindowID. Known limits, all unverified: a full-screen game has a Space of its
own that other programs' windows do not enter; a borderless Tk window may not take the
keyboard; ``CGEventSourceKeyState`` may need the Input Monitoring permission.
"""

from __future__ import annotations

import ctypes
import os
import time
from collections.abc import Callable

from .windowing import BackendError

ON_SCREEN_ONLY, EXCLUDE_DESKTOP = 1, 16
UTF8 = 0x08000100
SINT64 = 4                                   # kCFNumberSInt64Type
KEY_CONTROL, KEY_RIGHT_CONTROL, KEY_RETURN, KEY_KEYPAD_ENTER = 59, 62, 36, 76
ACTIVATE_IGNORING_OTHER_APPS = 2
FRAMEWORKS = "/System/Library/Frameworks"

_ptr, _long, _u32 = ctypes.c_void_p, ctypes.c_long, ctypes.c_uint32


class CGRect(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double), ("w", ctypes.c_double),
                ("h", ctypes.c_double)]


class CoreGraphics:  # pragma: no cover - needs macOS
    """The few CoreGraphics and CoreFoundation calls, bound once with their types."""

    def __init__(self):
        try:
            cg = self.cg = ctypes.CDLL(f"{FRAMEWORKS}/CoreGraphics.framework/CoreGraphics")
            cf = self.cf = ctypes.CDLL(f"{FRAMEWORKS}/CoreFoundation.framework/CoreFoundation")
        except OSError as exc:
            raise BackendError(f"CoreGraphics could not be loaded ({exc})") from exc
        cg.CGWindowListCopyWindowInfo.restype, cg.CGWindowListCopyWindowInfo.argtypes = _ptr, [_u32, _u32]
        cg.CGRectMakeWithDictionaryRepresentation.restype = ctypes.c_bool
        cg.CGRectMakeWithDictionaryRepresentation.argtypes = [_ptr, ctypes.POINTER(CGRect)]
        cg.CGEventSourceKeyState.restype = ctypes.c_bool
        cg.CGEventSourceKeyState.argtypes = [ctypes.c_int32, ctypes.c_uint16]
        cf.CFArrayGetCount.restype, cf.CFArrayGetCount.argtypes = _long, [_ptr]
        cf.CFArrayGetValueAtIndex.restype, cf.CFArrayGetValueAtIndex.argtypes = _ptr, [_ptr, _long]
        cf.CFDictionaryGetValue.restype, cf.CFDictionaryGetValue.argtypes = _ptr, [_ptr, _ptr]
        cf.CFNumberGetValue.restype, cf.CFNumberGetValue.argtypes = ctypes.c_bool, [_ptr, _long, _ptr]
        cf.CFStringCreateWithCString.restype = _ptr
        cf.CFStringCreateWithCString.argtypes = [_ptr, ctypes.c_char_p, _u32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFStringGetCString.argtypes = [_ptr, ctypes.c_char_p, _long, _u32]
        cf.CFRelease.restype, cf.CFRelease.argtypes = None, [_ptr]
        self.keys = {name: cf.CFStringCreateWithCString(None, name.encode(), UTF8)
                     for name in ("kCGWindowNumber", "kCGWindowOwnerPID", "kCGWindowLayer",
                                  "kCGWindowBounds", "kCGWindowOwnerName")}

    def _number(self, row, key: str) -> int | None:
        value = self.cf.CFDictionaryGetValue(row, self.keys[key])
        out = ctypes.c_int64(0)
        if not value or not self.cf.CFNumberGetValue(value, SINT64, ctypes.byref(out)):
            return None
        return int(out.value)

    def _text(self, row, key: str) -> str:
        value = self.cf.CFDictionaryGetValue(row, self.keys[key])
        buf = ctypes.create_string_buffer(1024)
        if not value or not self.cf.CFStringGetCString(value, buf, 1024, UTF8):
            return ""
        return buf.value.decode("utf-8", "replace")

    def windows(self) -> list[dict]:
        """The on-screen windows, front to back: number, pid, layer, owner, bounds."""
        listed = self.cg.CGWindowListCopyWindowInfo(ON_SCREEN_ONLY | EXCLUDE_DESKTOP, 0)
        if not listed:
            return []
        out = []
        try:
            for i in range(self.cf.CFArrayGetCount(listed)):
                row = self.cf.CFArrayGetValueAtIndex(listed, i)
                number, pid = self._number(row, "kCGWindowNumber"), self._number(row, "kCGWindowOwnerPID")
                if number is None or pid is None:
                    continue
                rect = CGRect()
                bounds = self.cf.CFDictionaryGetValue(row, self.keys["kCGWindowBounds"])
                made = bounds and self.cg.CGRectMakeWithDictionaryRepresentation(bounds, ctypes.byref(rect))
                if not made:
                    rect = None
                out.append({"number": number, "pid": pid, "layer": self._number(row, "kCGWindowLayer") or 0,
                            "owner": self._text(row, "kCGWindowOwnerName"),
                            "bounds": None if rect is None else (rect.x, rect.y, rect.w, rect.h)})
        finally:
            self.cf.CFRelease(listed)
        return out

    def key_down(self, code: int) -> bool:
        return bool(self.cg.CGEventSourceKeyState(0, code))       # the combined session state

    def activate(self, pid: int) -> bool:
        """Bring the application that is ``pid`` in front (AppKit through the Objective-C runtime)."""
        ctypes.CDLL(f"{FRAMEWORKS}/AppKit.framework/AppKit")
        objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
        objc.objc_getClass.restype, objc.objc_getClass.argtypes = _ptr, [ctypes.c_char_p]
        objc.sel_registerName.restype, objc.sel_registerName.argtypes = _ptr, [ctypes.c_char_p]
        with_pid = ctypes.CFUNCTYPE(_ptr, _ptr, _ptr, ctypes.c_int)(("objc_msgSend", objc))
        with_options = ctypes.CFUNCTYPE(ctypes.c_bool, _ptr, _ptr, ctypes.c_ulong)(("objc_msgSend", objc))
        app = with_pid(objc.objc_getClass(b"NSRunningApplication"),
                       objc.sel_registerName(b"runningApplicationWithProcessIdentifier:"), int(pid))
        if not app:
            return False
        return bool(with_options(app, objc.sel_registerName(b"activateWithOptions:"),
                                 ACTIVATE_IGNORING_OTHER_APPS))


def _game_pids() -> set[int]:
    from . import process

    try:
        return {int(row[0]) for row in process.list_games()}
    except process.ProcessListError:
        return set()


class Quartz:
    """``api``: :class:`CoreGraphics`, or a fake with ``windows()``, ``key_down(code)`` and
    ``activate(pid)``. ``game_pids``: the pids of running games (the process list, read at
    most every two seconds)."""

    keeps_topmost = True

    def __init__(self, api=None, game_pids: Callable[[], set[int]] | None = None,
                 alive: Callable[[int], bool] | None = None, own_pid: int | None = None,
                 clock: Callable[[], float] = time.monotonic):
        from .windowing import Alive

        self.api = api or CoreGraphics()
        self._game_pids = game_pids or _game_pids
        self._alive = alive or Alive()
        self._own_pid = os.getpid() if own_pid is None else own_pid
        self._clock = clock
        self._pids: set[int] = set()
        self._pids_at: float | None = None
        self._owner: dict[int, int] = {}

    def _normal(self) -> list[dict]:
        rows = self.api.windows()
        self._owner.update({row["number"]: row["pid"] for row in rows})
        return [row for row in rows if row["layer"] == 0]

    def find_games(self) -> list[tuple[int, int]]:
        now = self._clock()
        if self._pids_at is None or now - self._pids_at >= 2.0:
            self._pids, self._pids_at = set(self._game_pids()), now
        return [(row["number"], row["pid"]) for row in self._normal() if row["pid"] in self._pids]

    def process_alive(self, pid: int) -> bool:
        return self._alive(pid)

    def rect(self, window: int):
        from ..chat_overlay import Rect

        for row in self.api.windows():
            if row["number"] == window and row["bounds"]:
                x, y, w, h = (int(round(v)) for v in row["bounds"])
                return Rect(x, y, x + w, y + h)
        return None

    def foreground(self) -> int | None:
        rows = [row for row in self._normal() if row["pid"] != self._own_pid]
        return rows[0]["number"] if rows else None

    def iconic(self, window: int) -> bool:
        return all(row["number"] != window for row in self.api.windows())

    def activate(self, window: int) -> None:
        self.api.activate(self._owner.get(window, self._own_pid))

    def attach(self, panel: int, game: int) -> None:
        return None

    def chat_key(self) -> bool:
        key = self.api.key_down
        return (key(KEY_CONTROL) or key(KEY_RIGHT_CONTROL)) and (key(KEY_RETURN) or key(KEY_KEYPAD_ENTER))

    def outer(self, widget) -> int:
        return int(widget.winfo_id())

    def own(self, widget) -> set[int]:
        return {row["number"] for row in self.api.windows() if row["pid"] == self._own_pid}
