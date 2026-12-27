"""Which window is in front, and where the pointer is. Read only.

Nothing here sends a key, a click or a window message, and nothing brings a window to the
front (no_input.py): the call that pulled the game window forward and the one that asked it
to change its keyboard layout were deleted with the input they served. What is left reads:
the focused window's title and client area, whether a window exists, the pointer's position.

The rule the focus check keeps: **an unimplemented platform reports "unsupported", never
"fine"**. A guard that always passes is worse than no guard, because it is trusted.
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass


class WindowCheckUnsupported(RuntimeError):
    """No way to read the focused window on this platform."""


@dataclass
class FocusCheck:
    focused: bool
    title: str | None
    supported: bool = True
    reason: str = ""


def active_window_title() -> str | None:
    """Title of the focused window, or None if there isn't one.

    Raises :class:`WindowCheckUnsupported` where it cannot be determined.
    """
    if sys.platform == "win32":
        return _windows_title()
    if sys.platform == "darwin":
        return _macos_title()
    if sys.platform.startswith("linux"):
        return _linux_title()
    raise WindowCheckUnsupported(f"no focused-window check for {sys.platform}")


def _windows_title() -> str | None:
    import ctypes

    user32 = ctypes.windll.user32
    handle = user32.GetForegroundWindow()
    if not handle:
        return None
    length = user32.GetWindowTextLengthW(handle)
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(handle, buffer, length + 1)
    return buffer.value or None


#: The game's executable names, lower case (#534): a window counts as the game's only when its
#: process runs one of these, whatever its title says.
GAME_IMAGES = frozenset({"hoi4.exe", "hoi4"})


def _image_of(hwnd) -> str | None:
    """The executable name (lower case) of the process that owns window ``hwnd``, or None when
    it cannot be read. Windows only. GetWindowThreadProcessId, OpenProcess with
    PROCESS_QUERY_LIMITED_INFORMATION and QueryFullProcessImageNameW: read only."""
    import ctypes
    from ctypes import wintypes

    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None
    kernel32 = ctypes.windll.kernel32
    process = kernel32.OpenProcess(0x1000, False, pid.value)
    if not process:
        return None
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(process, 0, buffer, ctypes.byref(size)):
            return None
        return buffer.value.replace("/", "\\").rsplit("\\", 1)[-1].lower() or None
    finally:
        kernel32.CloseHandle(process)


def foreground_image() -> str | None:
    """The executable name of the focused window's process (lower case), or None when it is not
    known (no window, another platform, or the process cannot be opened)."""
    if sys.platform != "win32":
        return None
    import ctypes

    handle = ctypes.windll.user32.GetForegroundWindow()
    return _image_of(handle) if handle else None


def _macos_title() -> str | None:
    script = (
        'tell application "System Events" to get name of first application process '
        "whose frontmost is true"
    )
    try:
        out = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise WindowCheckUnsupported(f"osascript unavailable: {exc}") from exc
    if out.returncode != 0:
        raise WindowCheckUnsupported(f"osascript failed: {out.stderr.strip()}")
    return out.stdout.strip() or None


def _linux_title() -> str | None:
    for command in (["xdotool", "getactivewindow", "getwindowname"], ["xprop", "-root"]):
        try:
            out = subprocess.run(command, capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            continue
        if out.returncode == 0 and command[0] == "xdotool":
            return out.stdout.strip() or None
    raise WindowCheckUnsupported(
        "install xdotool for the focused-window check, or pass --no-window-guard "
        "if you accept that input may go to the wrong window"
    )


def check_focus(expected_title: str) -> FocusCheck:
    """Is a window whose title contains ``expected_title`` focused?

    Matching is a case-insensitive substring, because the real title carries the
    version ("Hearts of Iron IV v1.16.4") and a launcher may add its own suffix.
    """
    if not expected_title.strip():
        # An empty title is a substring of every title: the guard would pass
        # whatever window has focus.
        return FocusCheck(False, None, reason="no window title is configured to look for")
    try:
        title = active_window_title()
    except WindowCheckUnsupported as exc:
        return FocusCheck(focused=False, title=None, supported=False, reason=str(exc))

    if title is None:
        return FocusCheck(False, None, reason="no window is focused")
    if expected_title.strip().lower() in title.lower():
        # #534: a browser tab on this repo has the game's name in its title too. Where the
        # focused window's process is known, it must be the game's.
        image = foreground_image()
        if image is not None and image not in GAME_IMAGES:
            return FocusCheck(False, title, reason=f"focused window is {title!r}, a window of "
                                                   f"{image}, not of the game")
        return FocusCheck(True, title)
    return FocusCheck(False, title, reason=f"focused window is {title!r}")


def _find_window(title: str) -> int | None:
    """The handle of the first visible top-level window whose title contains ``title``
    (case-insensitive), or None. Windows only."""
    if sys.platform != "win32" or not title.strip():
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found: list[int] = []
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if title.strip().lower() in buffer.value.lower():
                image = _image_of(hwnd)          # #534: the game's process, not just its name
                if image is None or image in GAME_IMAGES:
                    found.append(hwnd)
                    return False
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return found[0] if found else None


def window_visible(title: str) -> bool:
    """Whether a visible top-level window whose title contains ``title`` exists (Windows only;
    False elsewhere). Sends nothing, moves nothing."""
    return _find_window(title) is not None


def client_rect() -> tuple[int, int, int, int] | None:
    """The focused window's client area as ``(x, y, width, height)`` in screen
    pixels, or None where it cannot be read (not Windows, no window).

    The size the game draws its interface into: a borderless window is the whole
    display, a windowed one excludes the title bar and frame. Windows only so far;
    UNVERIFIED live (docs/live-session.md)."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDPIAware()      # pixels, not the scaled values a 125% desktop reports
    except (AttributeError, OSError):
        pass
    handle = user32.GetForegroundWindow()
    if not handle:
        return None
    rect, origin = wintypes.RECT(), wintypes.POINT(0, 0)
    if not user32.GetClientRect(handle, ctypes.byref(rect)) or \
            not user32.ClientToScreen(handle, ctypes.byref(origin)):
        return None
    return (origin.x, origin.y, rect.right - rect.left, rect.bottom - rect.top)


def pointer_position() -> tuple[int, int] | None:
    """Where the person's mouse pointer is, in screen pixels (Windows; None elsewhere). Reads
    it; never moves it."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    point = wintypes.POINT()
    if not ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):
        return None
    return int(point.x), int(point.y)


def desktop_size() -> tuple[int, int] | None:
    """The primary display's size in pixels (Windows; None elsewhere)."""
    if sys.platform != "win32":
        return None
    import ctypes

    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
