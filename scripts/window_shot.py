"""Render the Play window with made-up data, check its layout and save pictures of it (#1055).

    python scripts/window_shot.py --out <folder> [--scale 1 1.5 2]

The window is drawn on a desktop of its own that nobody sees (Windows), so nothing appears over
what is running and no window loses the focus; the picture is of that window alone. Nothing of this
PC is read: the countries, checks and earlier games are made up. Exit 1 on a layout fault (a widget
squeezed below the size it asked for, or hanging outside its parent).
"""

from __future__ import annotations

import argparse
import ctypes
import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def hidden_desktop() -> None:
    """Move this thread to a new desktop, before any window is made."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.CreateDesktopW.restype = ctypes.c_void_p
    user32.SetThreadDesktop.argtypes = [ctypes.c_void_p]
    desk = user32.CreateDesktopW(f"hoi4-shot-{os.getpid()}", None, None, 0, 0x10000000, None)
    if not desk or not user32.SetThreadDesktop(desk):
        raise SystemExit("no hidden desktop could be made: not opening a window on a visible one")


def capture(root, path: Path) -> None:
    """The window's own pixels (PrintWindow) as a PNG."""
    from ctypes import wintypes

    user32, gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    for fn, res, args in (
            (user32.GetAncestor, wintypes.HWND, (wintypes.HWND, wintypes.UINT)),
            (user32.GetWindowRect, wintypes.BOOL, (wintypes.HWND, ctypes.c_void_p)),
            (user32.GetDC, wintypes.HDC, (wintypes.HWND,)),
            (user32.PrintWindow, wintypes.BOOL, (wintypes.HWND, wintypes.HDC, wintypes.UINT)),
            (gdi32.CreateCompatibleDC, wintypes.HDC, (wintypes.HDC,)),
            (gdi32.CreateCompatibleBitmap, wintypes.HBITMAP, (wintypes.HDC, ctypes.c_int, ctypes.c_int)),
            (gdi32.SelectObject, wintypes.HGDIOBJ, (wintypes.HDC, wintypes.HGDIOBJ)),
            (gdi32.GetDIBits, ctypes.c_int, (wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                                             ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT))):
        fn.restype, fn.argtypes = res, args
    hwnd = user32.GetAncestor(root.winfo_id(), 2)
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    screen = user32.GetDC(None)
    dc = gdi32.CreateCompatibleDC(screen)
    bitmap = gdi32.CreateCompatibleBitmap(screen, width, height)
    gdi32.SelectObject(dc, bitmap)
    user32.PrintWindow(hwnd, dc, 2)
    header = ctypes.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0,
                                                     0, 0), 40)
    pixels = ctypes.create_string_buffer(width * height * 4)
    gdi32.GetDIBits(dc, bitmap, 0, height, pixels, header, 0)
    raw = pixels.raw
    rows = bytearray()
    for y in range(height):
        row = raw[y * width * 4:(y + 1) * width * 4]
        rgb = bytearray(width * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        rows += b"\x00" + rgb

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2,
                                                                       0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


def layout_faults(root) -> list[str]:
    """Widgets on screen that are smaller than they asked to be, or outside their parent."""
    faults = []
    #: these give way by design: they scroll, wrap or stretch
    flexible = {"Canvas", "Listbox", "Text", "Frame", "TFrame", "TNotebook", "TProgressbar", "TScrollbar",
                "TEntry", "TCombobox", "TLabelframe"}

    def walk(widget):
        for child in widget.winfo_children():
            if not child.winfo_ismapped():
                continue
            kind = child.winfo_class()
            if kind not in flexible:
                width, height = child.winfo_width(), child.winfo_height()
                need_w, need_h = child.winfo_reqwidth(), child.winfo_reqheight()
                if width + 1 < need_w or height + 1 < need_h:
                    faults.append(f"{kind} {child}: {width}x{height}, needs {need_w}x{need_h}")
            if widget.winfo_class() != "Canvas":
                if child.winfo_x() + child.winfo_width() > widget.winfo_width() + 1:
                    faults.append(f"{kind} {child}: past the right edge of its parent")
            walk(child)

    walk(root)
    return faults


def fake_backend():
    from hoi4_harness import play_model
    from hoi4_harness.prereqs import Check

    class Fake(play_model.Backend):
        def load(self):
            return play_model.Choices(me="POL", ais=["GER", "SOV"])

        def save(self, choices):
            pass

        def game_dir(self, chosen=""):
            return Path("C:/game")

        def checks(self, game_dir):
            return [Check("display", "warn", "The game is in exclusive fullscreen, so the chat panel "
                          "cannot show over it.", "In the game: Settings, Video, Borderless fullscreen.")]

        def countries(self, game_dir, vanilla, cached_only=False):
            return [("ENG", "United Kingdom"), ("FRA", "France"), ("GER", "German Reich"),
                    ("POL", "Poland"), ("SOV", "Soviet Union"),
                    ("RUS", "Russian Republic with a very long name for a narrow list")]

        def mods(self, game_dir):
            return "KaiserreduX + Expert AI"

        def earlier(self):
            return [play_model.Earlier("POL", ("GER", "SOV"), 1_800_000_000.0)]

        def running(self):
            return None

    return Fake()


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--scale", type=float, nargs="+", default=[1.0, 1.5, 2.0])
    a = ap.parse_args(argv)
    os.environ.setdefault("HOI4_HARNESS_HOME", tempfile.mkdtemp(prefix="shot-"))
    if sys.platform == "win32":
        hidden_desktop()
    from hoi4_harness import setup_gui

    setup_gui.sharp_text()
    import tkinter

    found = 0
    for scale in a.scale:
        # Tk scales by points: 96 dots an inch at 100 percent
        original = tkinter.Tk.__init__

        def scaled(self, *args, _scale=scale, _init=original, **kw):
            _init(self, *args, **kw)
            self.tk.call("tk", "scaling", _scale * 96 / 72)

        tkinter.Tk.__init__ = scaled
        try:
            window = setup_gui.SetupWindow(None, play=fake_backend())
        finally:
            tkinter.Tk.__init__ = original
        root, pane = window.root, window.play

        def settle(window=root):
            for _ in range(30):
                window.update()
                window.after(20)
                window.update()

        for name, open_more in (("main", False), ("more", True)):
            if open_more:
                pane.toggle_more()
            settle()
            faults = layout_faults(root)
            button = pane.play_button
            if button.winfo_rooty() + button.winfo_height() > root.winfo_rooty() + root.winfo_height():
                faults.append("the Play button is outside the window")
            for fault in faults:
                print(f"{scale:g} {name}: {fault}")
            found += len(faults)
            if a.out and sys.platform == "win32":
                a.out.mkdir(parents=True, exist_ok=True)
                capture(root, a.out / f"play-{int(scale * 100)}-{name}.png")
                if open_more:
                    pane.canvas.yview_moveto(1.0)
                    settle()
                    capture(root, a.out / f"play-{int(scale * 100)}-{name}-end.png")
        print(f"{scale:g}: {root.winfo_width()}x{root.winfo_height()}, page "
              f"{pane.page.winfo_reqwidth()}x{pane.page.winfo_reqheight()}")
        root.destroy()
    print(f"{found} layout fault(s)")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
