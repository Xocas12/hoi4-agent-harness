"""The chat overlay's window calls on X11, through Xlib and ctypes (#471). No dependency beyond
``libX11`` (and ``libXtst`` for sending keys, plat/keysend.py), which every X desktop has.

What the overlay asks, and what answers it here:

=================  ==============================================================================
find_games         ``_NET_CLIENT_LIST`` of the root window (the window manager's list), or the
                   window tree when no window manager keeps one; the title is ``_NET_WM_NAME``
                   or ``WM_NAME``, the pid ``_NET_WM_PID`` (a game window without one gets
                   the pid of the one running game)
rect               ``XGetGeometry`` and ``XTranslateCoordinates`` to the root: the client area
foreground         ``_NET_ACTIVE_WINDOW``, or the input focus when no window manager sets it
iconic             ``WM_STATE`` is IconicState, or ``_NET_WM_STATE`` holds ``_HIDDEN``
activate           a ``_NET_ACTIVE_WINDOW`` request to the window manager, a raise, and the
                   input focus
attach             ``WM_TRANSIENT_FOR``: the panel belongs to the game window
chat_key           ``XQueryKeymap``: Control and Return (or keypad Enter) both down
=================  ==============================================================================

The panel is an override-redirect window (no frame, not managed), so the window manager does
not keep it above the game: ``keeps_topmost`` tells the overlay to leave it topmost and raise
it as it goes.

X reports a request about a window that has just closed as an error, and Xlib's default is to
end the program. One handler for the process counts such errors on the connections opened here
and goes on; errors on any other connection (Tk's) go to the handler that was there before.

Unverified against the game: whether a full-screen HOI4 lets another window show above it, and
whether it gives up the keyboard to the panel (docs/platforms.md, live probe 4).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import time
from collections.abc import Callable

from .windowing import BackendError

ICONIC_STATE = 3
SUBSTRUCTURE = (1 << 20) | (1 << 19)          # SubstructureRedirectMask | SubstructureNotifyMask
CLIENT_MESSAGE = 33
REVERT_TO_PARENT = 2
KEYSYMS = {"control_l": 0xFFE3, "control_r": 0xFFE4, "return": 0xFF0D, "kp_enter": 0xFF8D}
TREE_DEPTH = 3

_ulong, _long, _int, _uint, _ptr = (ctypes.c_ulong, ctypes.c_long, ctypes.c_int, ctypes.c_uint,
                                    ctypes.c_void_p)
_P = ctypes.POINTER
ERROR_HANDLER = ctypes.CFUNCTYPE(_int, _ptr, _ptr)


class ClientMessage(ctypes.Structure):
    _fields_ = [("type", _int), ("serial", _ulong), ("send_event", _int), ("display", _ptr),
                ("window", _ulong), ("message_type", _ulong), ("format", _int), ("data", _long * 5)]


class Event(ctypes.Union):                    # XEvent: 24 longs
    _fields_ = [("client", ClientMessage), ("pad", _long * 24)]


def load(name: str = "X11"):
    path = ctypes.util.find_library(name) or {"X11": "libX11.so.6", "Xtst": "libXtst.so.6"}.get(name, name)
    try:
        return ctypes.CDLL(path)
    except OSError as exc:
        raise BackendError(f"lib{name} could not be loaded ({exc})") from exc


def declare(x) -> None:
    """Argument and result types: a window id and a pointer are 64 bits, ctypes assumes int."""
    sig = {
        "XOpenDisplay": (_ptr, [ctypes.c_char_p]),
        "XCloseDisplay": (_int, [_ptr]),
        "XDefaultRootWindow": (_ulong, [_ptr]),
        "XInternAtom": (_ulong, [_ptr, ctypes.c_char_p, _int]),
        "XGetWindowProperty": (_int, [_ptr, _ulong, _ulong, _long, _long, _int, _ulong, _P(_ulong),
                                      _P(_int), _P(_ulong), _P(_ulong), _P(_ptr)]),
        "XFree": (_int, [_ptr]),
        "XQueryTree": (_int, [_ptr, _ulong, _P(_ulong), _P(_ulong), _P(_ptr), _P(_uint)]),
        "XGetGeometry": (_int, [_ptr, _ulong, _P(_ulong), _P(_int), _P(_int), _P(_uint), _P(_uint),
                                _P(_uint), _P(_uint)]),
        "XTranslateCoordinates": (_int, [_ptr, _ulong, _ulong, _int, _int, _P(_int), _P(_int), _P(_ulong)]),
        "XGetInputFocus": (_int, [_ptr, _P(_ulong), _P(_int)]),
        "XSetInputFocus": (_int, [_ptr, _ulong, _int, _ulong]),
        "XQueryKeymap": (_int, [_ptr, ctypes.c_char * 32]),
        "XKeysymToKeycode": (ctypes.c_ubyte, [_ptr, _ulong]),
        "XSendEvent": (_int, [_ptr, _ulong, _int, _long, _P(Event)]),
        "XRaiseWindow": (_int, [_ptr, _ulong]),
        "XSetTransientForHint": (_int, [_ptr, _ulong, _ulong]),
        "XFlush": (_int, [_ptr]),
        "XSync": (_int, [_ptr, _int]),
        "XSetErrorHandler": (_ptr, [ERROR_HANDLER]),
    }
    for name, (result, arguments) in sig.items():
        function = getattr(x, name)
        function.restype, function.argtypes = result, arguments


#: One error handler for the process, installed once and never removed or freed: Xlib keeps
#: only its address, and Tk keeps the address of whichever handler was there when it installed
#: its own. It counts errors on the displays opened here and passes every other one on.
_errors: dict[int, int] = {}
_installed: dict[str, object] = {}


def _on_error(display, event) -> int:
    if display in _errors:
        _errors[display] += 1
        return 0
    before = _installed.get("before")
    return before(display, event) if before is not None else 0


def install_error_handler(x) -> None:
    if "handler" in _installed:
        return
    handler = _installed["handler"] = ERROR_HANDLER(_on_error)
    before = x.XSetErrorHandler(handler)
    _installed["before"] = ERROR_HANDLER(before) if before else None


class X11:
    #: The panel is not managed by the window manager: it stays topmost and is raised.
    keeps_topmost = True

    def __init__(self, display: str | None = None, match: Callable[[str], bool] | None = None,
                 lib=None, alive: Callable[[int], bool] | None = None,
                 game_pids: Callable[[], list[int]] | None = None):
        from .windowing import Alive

        self.x = lib or load("X11")
        declare(self.x)
        self.d = self.x.XOpenDisplay(display.encode() if display else None)
        if not self.d:
            raise BackendError(f"the X display {display or '(DISPLAY)'} could not be opened")
        self.root = self.x.XDefaultRootWindow(self.d)
        _errors[self.d] = 0
        install_error_handler(self.x)
        self._atoms: dict[str, int] = {}
        self._match = match
        self._alive = alive or Alive()
        self._games: set[int] = set()
        self._seen = 0
        self._pids: list[int] = []
        self._pids_at: float | None = None
        self._game_pids = game_pids
        self._codes = [int(self.x.XKeysymToKeycode(self.d, sym)) for sym in KEYSYMS.values()]

    @property
    def errors(self) -> int:
        """X errors survived on this connection (a window that closed under a request)."""
        return self._seen if self.d is None else _errors.get(self.d, 0)

    def close(self) -> None:
        if self.d:
            self.x.XSync(self.d, 0)               # errors still on their way arrive now
            self._seen = _errors.pop(self.d, 0)
            self.x.XCloseDisplay(self.d)
            self.d = None

    # --- properties ------------------------------------------------------------------------------

    def atom(self, name: str) -> int:
        if name not in self._atoms:
            self._atoms[name] = int(self.x.XInternAtom(self.d, name.encode(), 0))
        return self._atoms[name]

    def prop(self, window: int, name: str):
        """A property's value: a list of ints (format 32), bytes (format 8), or None."""
        kind, fmt, count, after = _ulong(0), _int(0), _ulong(0), _ulong(0)
        data = _ptr(None)
        code = self.x.XGetWindowProperty(self.d, window, self.atom(name), 0, 4096, 0, 0,
                                         ctypes.byref(kind), ctypes.byref(fmt), ctypes.byref(count),
                                         ctypes.byref(after), ctypes.byref(data))
        if code != 0 or not data.value:
            return None
        try:
            if fmt.value == 32:                   # Xlib hands format 32 back as C longs
                return list(ctypes.cast(data, _P(_ulong))[:count.value])
            if fmt.value == 8:
                return ctypes.string_at(data, count.value)
            return None
        finally:
            self.x.XFree(data)

    def title(self, window: int) -> str:
        for name in ("_NET_WM_NAME", "WM_NAME"):
            raw = self.prop(window, name)
            if isinstance(raw, bytes) and raw:
                return raw.decode("utf-8", "replace")
        return ""

    def children(self, window: int) -> tuple[int, list[int]]:
        """(parent, children) of ``window``; (0, []) when it is gone."""
        root, parent, kids, count = _ulong(0), _ulong(0), _ptr(None), _uint(0)
        if not self.x.XQueryTree(self.d, window, ctypes.byref(root), ctypes.byref(parent),
                                 ctypes.byref(kids), ctypes.byref(count)):
            return 0, []
        try:
            return int(parent.value), (list(ctypes.cast(kids, _P(_ulong))[:count.value]) if kids.value
                                       else [])
        finally:
            if kids.value:
                self.x.XFree(kids)

    def clients(self) -> list[int]:
        listed = self.prop(self.root, "_NET_CLIENT_LIST")
        if listed:
            return [int(w) for w in listed]
        out: list[int] = []
        level = [self.root]
        for _ in range(TREE_DEPTH):               # no window manager: walk the tree a few levels
            level = [kid for window in level for kid in self.children(window)[1]]
            out.extend(level)
        return out

    # --- what the overlay calls ------------------------------------------------------------------

    def find_games(self) -> list[tuple[int, int]]:
        if self._match is None:
            from ..chat_overlay import is_game_title

            self._match = is_game_title
        found = []
        for window in self.clients():
            if self._match(self.title(window)):
                pid = self.prop(window, "_NET_WM_PID")
                found.append((int(window), int(pid[0]) if pid else self._only_game()))
        self._games = {window for window, _ in found}
        return found

    def _only_game(self) -> int:
        """The pid for a game window that carries no ``_NET_WM_PID``: the one running game's,
        or 0 when there is none or more than one (the overlay then does not follow it)."""
        if self._game_pids is None:
            from . import process

            def listed() -> list[int]:
                try:
                    return [int(row[0]) for row in process.list_games()]
                except process.ProcessListError:
                    return []

            self._game_pids = listed
        now = time.monotonic()
        if self._pids_at is None or not 0 <= now - self._pids_at < 2.0:    # a /proc scan: not per tick
            self._pids, self._pids_at = list(self._game_pids()), now
        return self._pids[0] if len(self._pids) == 1 else 0

    def process_alive(self, pid: int) -> bool:
        return self._alive(pid)

    def rect(self, window: int):
        from ..chat_overlay import Rect

        root, x, y, w, h, border, depth = _ulong(0), _int(0), _int(0), _uint(0), _uint(0), _uint(0), _uint(0)
        if not self.x.XGetGeometry(self.d, window, ctypes.byref(root), ctypes.byref(x), ctypes.byref(y),
                                   ctypes.byref(w), ctypes.byref(h), ctypes.byref(border),
                                   ctypes.byref(depth)):
            return None
        left, top, child = _int(0), _int(0), _ulong(0)
        if not self.x.XTranslateCoordinates(self.d, window, self.root, 0, 0, ctypes.byref(left),
                                            ctypes.byref(top), ctypes.byref(child)):
            return None
        return Rect(left.value, top.value, left.value + int(w.value), top.value + int(h.value))

    def foreground(self) -> int | None:
        active = self.prop(self.root, "_NET_ACTIVE_WINDOW")
        if active and active[0]:
            return int(active[0])
        focus, revert = _ulong(0), _int(0)
        self.x.XGetInputFocus(self.d, ctypes.byref(focus), ctypes.byref(revert))
        window = int(focus.value)
        if window in (0, 1):                      # None, PointerRoot
            return None
        for _ in range(8):                        # the focus may sit on a child of the window
            if window in self._games or window == self.root:
                break
            parent = self.children(window)[0]
            if not parent or parent == self.root:
                break
            window = parent
        return window if window != self.root else None

    def iconic(self, window: int) -> bool:
        state = self.prop(window, "WM_STATE")
        if state and state[0] == ICONIC_STATE:
            return True
        return self.atom("_NET_WM_STATE_HIDDEN") in (self.prop(window, "_NET_WM_STATE") or [])

    def activate(self, window: int) -> None:
        event = Event()
        message = event.client
        message.type, message.send_event, message.display = CLIENT_MESSAGE, 1, self.d
        message.window, message.message_type, message.format = window, self.atom("_NET_ACTIVE_WINDOW"), 32
        message.data[0] = 2                       # from a pager: the window manager obeys
        self.x.XSendEvent(self.d, self.root, 0, SUBSTRUCTURE, ctypes.byref(event))
        self.x.XRaiseWindow(self.d, window)
        self.x.XSetInputFocus(self.d, window, REVERT_TO_PARENT, 0)
        self.x.XSync(self.d, 0)

    def attach(self, panel: int, game: int) -> None:
        self.x.XSetTransientForHint(self.d, panel, game)
        self.x.XFlush(self.d)

    def keys_down(self) -> set[int]:
        buf = (ctypes.c_char * 32)()
        self.x.XQueryKeymap(self.d, buf)
        raw = bytes(buf)
        return {code for code in range(8, 256) if raw[code >> 3] & (1 << (code & 7))}

    def chat_key(self) -> bool:
        down = self.keys_down()
        left, right, enter, keypad = self._codes
        return bool(down & {left, right} - {0}) and bool(down & {enter, keypad} - {0})

    def outer(self, widget) -> int:
        """The window that carries the panel on screen: Tk wraps its window in one more, the
        parent of the one it reports."""
        inner = int(widget.winfo_id())
        parent = self.children(inner)[0]
        return parent if parent and parent != self.root else inner

    def own(self, widget) -> set[int]:
        return {int(widget.winfo_id()), self.outer(widget)}
