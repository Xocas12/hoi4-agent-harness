"""Vision adapter: read the game the way a person does.

Status: skeleton. Capture works once ``mss`` is installed; turning pixels into a
:class:`GameState` is left to a vision model call, wired through the same
provider-neutral LLM layer the planner uses.

This adapter exists because it is the only one that sees *everything the player
sees* -- alerts, the map, combat -- and the only one that works on ironman. It is
also the slowest and the most expensive per observation, so the intended pattern
is: savegame or mock for the numbers, screen for the handful of things numbers
cannot express, and never once per tick.
"""

from __future__ import annotations

import struct
import sys
import zlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..types import ActionCall, ActionResult, GameState
from .base import AdapterInfo, GameAdapter


@dataclass
class Region:
    """A named rectangle of the HOI4 UI, in 1920x1080 reference coordinates."""

    name: str
    x: int
    y: int
    w: int
    h: int


# Scaled by the actual window size at capture time. Values are a starting point,
# not a promise: they need calibrating per resolution and UI scale.
REGIONS = [
    Region("top_bar", 0, 0, 1920, 40),        # date, PP, manpower, factories, speed
    Region("alerts", 1400, 40, 520, 120),     # the icons that mean "something needs you"
    Region("outliner", 1640, 160, 280, 720),  # focus, research, production, armies
]


class ScreenAdapter(GameAdapter):
    supported_actions = frozenset()

    def __init__(self, window_title: str = "Hearts of Iron IV", out_dir: Path | None = None):
        self.window_title = window_title
        self.out_dir = out_dir or Path("screenshots")

    def info(self) -> AdapterInfo:
        return AdapterInfo(
            name="screen",
            readable=True,
            writable=False,
            clock_control=False,
            notes="Requires the 'screen' extra (mss). Vision-model call per observation.",
        )

    def capture(self, region: Region | None = None) -> bytes:
        """Grab a PNG of the game window, or one region of it."""
        try:
            import mss
            import mss.tools
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError("pip install 'hoi4-agent-harness[screen]' for screen capture") from exc

        with mss.mss() as sct:
            monitor = sct.monitors[1]
            box = (
                {
                    "left": monitor["left"] + region.x,
                    "top": monitor["top"] + region.y,
                    "width": region.w,
                    "height": region.h,
                }
                if region
                else monitor
            )
            shot = sct.grab(box)
            return mss.tools.to_png(shot.rgb, shot.size)

    def read_state(self) -> GameState:
        raise NotImplementedError(
            "ScreenAdapter.read_state needs a vision model. Capture with .capture(), send the "
            "PNG through agent.llm with a structured-output schema matching GameState, and fill "
            "unknown_fields for anything the model would not commit to."
        )

    def apply(self, call: ActionCall) -> ActionResult:
        return self.unsupported(call)

    def advance(self, days: int) -> GameState:
        raise NotImplementedError("Pair ScreenAdapter with a clock-capable sink.")


# --- one window by its handle ------------------------------------------------------------------

#: PrintWindow flags: the client area only, rendered by DWM in full (a DirectX window prints
#: black without PW_RENDERFULLCONTENT). No focus change, no input, no window moved.
PW_CLIENTONLY = 0x1
PW_RENDERFULLCONTENT = 0x2


class ForeignWindow(RuntimeError):
    """The handle is not a window of a process the caller is allowed to capture."""


class WindowApi(Protocol):
    def is_window(self, hwnd: int) -> bool: ...
    def pid_of(self, hwnd: int) -> int | None: ...
    def client_size(self, hwnd: int) -> tuple[int, int]: ...
    def print_window(self, hwnd: int, width: int, height: int) -> bytes | None: ...


def png_from_bgra(bgra: bytes, width: int, height: int) -> bytes:
    """A PNG (RGB, 8 bit) from top-down BGRA rows, with the standard library only."""
    if len(bgra) != width * height * 4:
        raise ValueError(f"{len(bgra)} bytes is not {width}x{height} BGRA")
    rows = bytearray()
    stride = width * 4
    for y in range(height):
        row = bgra[y * stride:(y + 1) * stride]
        rgb = bytearray(width * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        rows += b"\x00" + rgb

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


def capture_window(hwnd: int, *, allowed_pids: Iterable[int], api: WindowApi | None = None) -> bytes:
    """A PNG of one window's client area, taken by handle with PrintWindow.

    Refuses (``ForeignWindow``) unless the handle is a live window owned by one of
    ``allowed_pids`` -- the game's process id from the rig's pids.json, never "whatever is on
    screen". The whole-monitor ``ScreenAdapter.capture`` would include the person's other
    windows; this cannot. Nothing is focused, moved or clicked.
    """
    allowed = {int(p) for p in allowed_pids if p}
    if not allowed:
        raise ForeignWindow("no allowed process ids: refusing to capture an unknown window")
    api = api or _Win32WindowApi()
    if not hwnd or not api.is_window(hwnd):
        raise ForeignWindow(f"handle {hwnd!r} is not a window")
    owner = api.pid_of(hwnd)
    if owner not in allowed:
        raise ForeignWindow(f"window {hwnd:#x} belongs to process {owner}, not to the game "
                            f"({sorted(allowed)}): refusing to capture it")
    width, height = api.client_size(hwnd)
    if width <= 0 or height <= 0:
        raise RuntimeError(f"window {hwnd:#x} has no client area (minimised?)")
    pixels = api.print_window(hwnd, width, height)
    if pixels is None:
        raise RuntimeError(f"PrintWindow failed for window {hwnd:#x}")
    return png_from_bgra(pixels, width, height)


class _Win32WindowApi:  # pragma: no cover - needs Windows and a window
    def __init__(self):
        if sys.platform != "win32":
            raise RuntimeError("capture_window needs Windows")
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.wintypes = ctypes, wintypes
        self.user32, self.gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        self.user32.GetDC.restype = wintypes.HDC
        self.user32.GetDC.argtypes = [wintypes.HWND]
        self.user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        self.user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
        self.user32.IsWindow.argtypes = [wintypes.HWND]
        self.user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.gdi32.CreateCompatibleDC.restype = wintypes.HDC
        self.gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        self.gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
        self.gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
        self.gdi32.SelectObject.restype = wintypes.HGDIOBJ
        self.gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        self.gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        self.gdi32.DeleteDC.argtypes = [wintypes.HDC]
        # Without argtypes ctypes passes the handles as C int: a 64-bit HDC/HBITMAP then raises
        # ArgumentError (OverflowError) on 64-bit Python, for most windows.
        self.gdi32.GetDIBits.restype = ctypes.c_int
        self.gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                                         ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
        self.user32.PrintWindow.restype = wintypes.BOOL

    def is_window(self, hwnd: int) -> bool:
        return bool(self.user32.IsWindow(hwnd))

    def pid_of(self, hwnd: int) -> int | None:
        pid = self.wintypes.DWORD(0)
        self.user32.GetWindowThreadProcessId(hwnd, self.ctypes.byref(pid))
        return int(pid.value) or None

    def client_size(self, hwnd: int) -> tuple[int, int]:
        rect = self.wintypes.RECT()
        if not self.user32.GetClientRect(hwnd, self.ctypes.byref(rect)):
            return (0, 0)
        return (rect.right - rect.left, rect.bottom - rect.top)

    def print_window(self, hwnd: int, width: int, height: int) -> bytes | None:
        ctypes, wintypes = self.ctypes, self.wintypes

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                        ("biClrImportant", wintypes.DWORD)]

        window_dc = self.user32.GetDC(hwnd)
        if not window_dc:
            return None
        memory_dc = self.gdi32.CreateCompatibleDC(window_dc)
        bitmap = self.gdi32.CreateCompatibleBitmap(window_dc, width, height)
        old = self.gdi32.SelectObject(memory_dc, bitmap)
        try:
            if not self.user32.PrintWindow(hwnd, memory_dc, PW_CLIENTONLY | PW_RENDERFULLCONTENT):
                return None
            header = BITMAPINFOHEADER()
            header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            header.biWidth, header.biHeight = width, -height          # negative: top-down rows
            header.biPlanes, header.biBitCount, header.biCompression = 1, 32, 0
            buffer = ctypes.create_string_buffer(width * height * 4)
            lines = self.gdi32.GetDIBits(memory_dc, bitmap, 0, height, buffer,
                                         ctypes.byref(header), 0)
            return buffer.raw if lines == height else None
        finally:
            self.gdi32.SelectObject(memory_dc, old)
            self.gdi32.DeleteObject(bitmap)
            self.gdi32.DeleteDC(memory_dc)
            self.user32.ReleaseDC(hwnd, window_dc)
