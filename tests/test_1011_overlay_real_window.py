"""#1011 #1012 #1017 The overlay with real Tk and real windows, on a desktop nobody sees.

The rest of the overlay tests use a stand-in tkinter. This one runs the real panel against a
stand-in game window (a Tk window titled like the game), each made by real Tk and placed by
Windows, to check what a stand-in tkinter cannot: that the geometry the panel asks for is the
rectangle Windows gives its window, that it is owned by the game window, and that dragging,
resizing, folding and following a moved game hold on real windows. Nothing reaches the person's
screen: a child process creates a desktop of its own (CreateDesktop) and puts its thread on it
before any window exists, so no window shows and the person's focus is not touched. The window
in front is not read (a hidden desktop has none); the backend is told the stand-in is in front,
and its hotkey is not registered. Nothing is sent to any window.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
GAME_CURSOR = Path(r"C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV/gfx/cursors/normal.cur")

SCRIPT = r'''
import ctypes, json, os, sys, types
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.windll.user32
user32.CreateDesktopW.restype = wintypes.HANDLE
desk = user32.CreateDesktopW(f"hoi4-overlay-test-{os.getpid()}", None, None, 0, 0x10000000, None)
if not desk or not user32.SetThreadDesktop(desk):
    print(json.dumps({"skip": "no desktop of its own"}))
    sys.exit(0)

from hoi4_harness import chat_overlay as co
from hoi4_harness.chat import ChatLog
from hoi4_harness.chat_gui import ChatModel
from hoi4_harness.players import PlayersRegistry
from hoi4_harness.overlay_standin import TITLE, seed

home = Path(sys.argv[1])
awareness = co.dpi_aware()
import tkinter as tk

stand = tk.Tk()
stand.title(TITLE)
stand.geometry("1000x690+10+10")
stand.update()
seed(home)
model = ChatModel(ChatLog(home / "chat.jsonl"), PlayersRegistry(home / "players.json"), ("ENG",),
                  {}, seen_path=home / "overlay_seen.json")
win = co.Win()
game_hwnd = None
win.foreground = lambda: game_hwnd
win.hotkey = lambda panel, on: False


def pump(overlay, n=6):
    for _ in range(n):
        overlay.tick()
        overlay.root.update()
        stand.update()


def rect(hwnd):
    r = win.rect(hwnd)
    return [r.left, r.top, r.right - r.left, r.bottom - r.top]


overlay = co.Overlay(model, win, lifetime=co.Lifetime(alive=win.process_alive))
game_hwnd = overlay.game
work = win.monitor(game_hwnd)[1] if game_hwnd else None
if work is None or work.x > 10 or work.y > 10 or work.right < 1020 or work.bottom < 710:
    print(json.dumps({"skip": f"the screen is too small for the stand-in: {work}"}))
    sys.exit(0)
out = {"awareness": awareness, "game": game_hwnd, "dpi": win.dpi(game_hwnd) if game_hwnd else None}
pump(overlay)
outer = win.outer(overlay.root)
out["owner"] = int(user32.GetWindow(outer, 4)) == game_hwnd          # GW_OWNER
out["layered"] = bool(user32.GetWindowLongW(outer, -20) & 0x80000)  # WS_EX_LAYERED (#1010)
out["folded_rect"], out["folded_box"] = rect(outer), list(vars(overlay.box).values())
overlay.set_folded(False)
pump(overlay)
out["open_rect"], out["open_box"] = rect(outer), list(vars(overlay.box).values())
ev = lambda x, y: types.SimpleNamespace(x_root=x, y_root=y)
overlay.press(ev(0, 0), "move")
overlay.motion(ev(150, 40))
overlay.release(ev(150, 40))
pump(overlay)
out["moved_rect"], out["moved_box"] = rect(outer), list(vars(overlay.box).values())
overlay.press(ev(0, 0), "size")
overlay.release(ev(40, 30))
pump(overlay)
out["sized_rect"] = rect(outer)
overlay.next_size()
pump(overlay)
out["preset_rect"] = rect(outer)
stand.geometry("1000x690+20+20")
pump(overlay)
out["followed_rect"], out["game_rect"] = rect(outer), rect(game_hwnd)
geometry_calls = []
real_geometry = overlay.root.geometry
overlay.root.geometry = lambda *a: geometry_calls.append(a) or real_geometry(*a)
pump(overlay, 20)
out["geometry_calls_unmoved"] = len(geometry_calls)
# one pointer over every widget: the game's own when the install is found (#1010)
spec = overlay.root.cget("cursor")
seen, stack = set(), list(overlay.root.winfo_children())
while stack:
    w = stack.pop()
    seen.add(str(w.cget("cursor")))
    stack.extend(w.winfo_children())
out["cursor"], out["cursors"] = str(spec), sorted(seen)
# the conversation and the keyboard on real widgets (the hand-off itself is recorded, not made)
handed = []
win.activate = lambda hwnd: handed.append(hwnd) or True
win.holds_foreground = lambda: True
overlay.select("GER")
pump(overlay, 2)
long_id = max(m.id for m in model.log.messages() if len(m.text) > 300)
overlay.expand(long_id)
out["less_shown"] = "  less" in overlay.text.get("1.0", "end")
overlay.collapse(long_id)
out["more_shown"] = "  more" in overlay.text.get("1.0", "end")
overlay.wheel(types.SimpleNamespace(delta=120))
overlay.open_for_typing()
overlay.entry.insert("end", "Draft line")
overlay.escape()
out["draft_kept"] = overlay.entry.get()
overlay.open_for_typing()
overlay.send()
out["sent"] = model.log.messages()[-1].text
out["handed"] = [h == game_hwnd for h in handed]
pump(overlay, 2)
out["saved"] = json.loads((home / "overlay_place.json").read_text(encoding="utf-8"))
print(json.dumps(out))
'''


@pytest.mark.skipif(sys.platform != "win32", reason="needs Windows")
def test_1011_real_panel_on_a_hidden_desktop_moves_sizes_and_follows(tmp_path):
    run = subprocess.run([sys.executable, "-c", SCRIPT, str(tmp_path)], capture_output=True,
                         text=True, timeout=120, cwd=REPO,
                         env={**os.environ, "HOI4_HARNESS_HOME": str(tmp_path),
                              "PYTHONPATH": str(REPO / "src")})
    assert run.returncode == 0, run.stderr
    assert "chat overlay:" not in run.stderr, run.stderr       # a tick that failed and went on
    out = json.loads(run.stdout.strip().splitlines()[-1])
    if "skip" in out:
        pytest.skip(out["skip"])
    assert out["game"], "the stand-in was not found as the game window"
    assert out["owner"], "the panel is not owned by the game window"
    assert not out["layered"], "the panel is a layered window by default"           # #1010
    assert out["cursors"] == [out["cursor"]], out["cursors"]                         # #1010
    if (GAME_CURSOR).is_file():
        assert "gfx/cursors/normal.cur" in out["cursor"], out["cursor"]
    # what the panel asked for is what Windows gave its window
    for name in ("folded", "open", "moved"):
        assert out[f"{name}_rect"] == out[f"{name}_box"], name
    scale = out["dpi"] / 96
    gx, gy = 10, 10
    assert out["open_rect"][2:] == [round(600 * scale), round(300 * scale)]      # #1017
    assert out["moved_rect"][0] == out["open_rect"][0] + 150
    assert out["moved_rect"][1] == out["open_rect"][1] + 40
    assert out["sized_rect"][2:] == [out["moved_rect"][2] + 40, out["moved_rect"][3] + 30]
    assert out["preset_rect"][2:] == [round(780 * scale), round(440 * scale)]
    # the game moved by (10, 10): the panel kept its spot relative to it, inside it
    game = out["game_rect"]
    assert game[0] != gx or game[1] != gy
    follow = out["followed_rect"]
    assert game[0] <= follow[0] and follow[0] + follow[2] <= game[0] + game[2]
    assert game[1] <= follow[1] and follow[1] + follow[3] <= game[1] + game[3]
    assert out["geometry_calls_unmoved"] == 0                                     # #1012
    assert len(out["saved"]["monitors"]) == 1
    assert out["less_shown"] and out["more_shown"]                                # #1015
    assert out["draft_kept"] == "Draft line" and out["sent"] == "Draft line"      # #1013
    assert out["handed"] == [True, True]          # Esc and Enter hand the keyboard to the game
