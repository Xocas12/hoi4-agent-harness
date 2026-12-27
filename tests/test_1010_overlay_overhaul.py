"""The chat overlay overhaul: keyboard hand-off (#1010), moving and sizing (#1011), geometry
only on a change (#1012), typing only on the person's gesture (#1013), the chat key (#1014),
scrolling (#1015), a refusal that stays readable (#1016) and DPI (#1017).

The Overlay is driven with a stand-in tkinter and a stand-in window backend: no window opens,
nothing is sent to any window, and the handlers are called the way Tk would call them.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_366_overlay_menus as menus  # noqa: E402
from hoi4_harness.chat_overlay import Rect  # noqa: E402
from hoi4_harness.overlay_place import (  # noqa: E402
    MIN_SIZE,
    PRESETS,
    Box,
    Places,
    Spot,
    bounds,
    clamp,
    default_box,
    dragged,
    next_preset,
    resized,
)

# --- a stand-in tkinter with an entry and a text view that keep state ------------------------


class _Entry(menus._Widget):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.value = ""
        self.focused = False

    def get(self):
        return self.value

    def delete(self, a, b=None):
        self.value = ""

    def insert(self, at, text):
        self.value = self.value + text if at == "end" else text + self.value

    def focus_set(self):
        self.focused = True


class _Text(menus._Widget):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.view = (0.0, 1.0)
        self.body = ""
        self.tag_binds = {}
        self.moves = []

    def yview(self):
        return self.view

    def yview_moveto(self, top):
        self.moves.append(("moveto", top))

    def see(self, where):
        self.moves.append(("see", where))

    def yview_scroll(self, n, what):
        self.moves.append(("scroll", n))

    def delete(self, a, b=None):
        self.body = ""

    def insert(self, at, text, tags=()):
        self.body += text

    def tag_bind(self, tag, seq, fn):
        self.tag_binds[tag] = fn


def _fake_tk():
    tk = types.ModuleType("tkinter")
    tk.Tk = menus._Root
    tk.Frame = tk.Label = menus._Widget
    tk.Text = _Text
    tk.Entry = _Entry
    return tk


class _Win(menus._Win):
    """The window backend: a game window at ``game``, the panel's own window 5 (its outer 5)."""

    def __init__(self, game=None, dpi=96, monitor=None):
        super().__init__()
        self.game_rect, self.dpi_value = game or Rect(0, 0, 1920, 1080), dpi
        self.monitor_value = monitor or ("DISPLAY1:1920x1080", Box(0, 0, 1920, 1040))
        self.activated, self.hotkeys = [], []
        self.holds = False
        self.key = False
        self.grant = True                         # Windows lets the panel take the keyboard

    def rect(self, hwnd):
        return self.game_rect

    def holds_foreground(self):
        return self.holds

    def activate(self, hwnd):
        self.activated.append(hwnd)
        if hwnd == 5 and self.grant:
            self.holds, self.front = True, 5
        elif hwnd == 1:
            self.holds, self.front = False, 1
        return True

    def hotkey(self, panel, on):
        self.hotkeys.append((panel, on))
        return True

    def chat_key(self):
        return self.key

    def dpi(self, hwnd):
        return self.dpi_value

    def monitor(self, hwnd):
        return self.monitor_value

    def outer(self, widget):
        return 5


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _overlay(tmp_path, monkeypatch, win=None, seen=True):
    from hoi4_harness.chat import ChatLog
    from hoi4_harness.chat_gui import ChatModel
    from hoi4_harness.chat_overlay import Overlay
    from hoi4_harness.players import PlayersRegistry

    monkeypatch.setitem(sys.modules, "tkinter", _fake_tk())
    model = ChatModel(ChatLog(tmp_path / "chat.jsonl"),
                      PlayersRegistry(tmp_path / "players.json", alive=lambda pid: pid == 1),
                      ("ENG",), {"SOV": "Soviet Union"},
                      seen_path=(tmp_path / "overlay_seen.json") if seen else None)
    clock = _Clock()
    win = win or _Win()
    return Overlay(model, win, clock=clock), model, win, clock


def _open(overlay):
    overlay.set_folded(False)
    for _ in range(4):
        overlay.tick()


def _ev(x, y, delta=0):
    return types.SimpleNamespace(x_root=x, y_root=y, delta=delta)


def _geometry(spec):
    w, h, x, y = (int(v) for v in spec.replace("x", "+").split("+"))
    return Box(x, y, w, h)


# --- #1010 the keyboard hand-off --------------------------------------------------------------


def test_1010_enter_hands_the_keyboard_back_only_while_the_panel_holds_it(tmp_path, monkeypatch):
    overlay, model, win, _ = _overlay(tmp_path, monkeypatch)
    _open(overlay)
    win.holds = True                               # the person clicked the entry: the panel is in front
    overlay.open_for_typing()
    overlay.entry.value = "Hello"
    overlay.send()
    assert win.activated == [1]                    # a plain hand-off to the game, nothing else
    assert [m.text for m in model.log.messages()] == ["Hello"]
    win.activated.clear()
    win.holds = False                              # the game took the keyboard back by itself
    overlay.escape()
    assert win.activated == []                     # not ours to hand: nothing is called


def test_1010_ctrl_enter_takes_the_keyboard_through_the_hotkey_not_a_queue_join(tmp_path, monkeypatch):
    overlay, _, win, _ = _overlay(tmp_path, monkeypatch)
    overlay.tick()
    assert win.hotkeys == [(5, True)]              # registered while the game is in front
    win.key = True
    overlay.poll_key()
    assert win.activated == [5] and overlay.keys.typing and overlay.entry.focused
    assert not overlay.folded
    win.front = 77                                 # another program in front: the hotkey is dropped
    overlay.keys.typing = False
    overlay.tick()
    assert win.hotkeys[-1] == (5, False)


def test_1010_when_windows_refuses_the_panel_says_to_click(tmp_path, monkeypatch):
    win = _Win()
    win.grant = False
    overlay, _, win, _ = _overlay(tmp_path, monkeypatch, win)
    overlay.tick()
    win.key = True
    overlay.poll_key()
    assert not overlay.keys.typing                 # nothing forced
    assert "Click the line" in overlay.typing_label["text"]
    assert not overlay.folded                      # but the panel is open, ready for the click


# --- #1011 moving and sizing ------------------------------------------------------------------


def test_1011_drag_moves_the_panel_and_keeps_it_inside_the_game(tmp_path, monkeypatch):
    overlay, _, win, _ = _overlay(tmp_path, monkeypatch)
    _open(overlay)
    start = overlay.box
    overlay.press(_ev(100, 600), "move")
    overlay.motion(_ev(400, 300))
    assert overlay.box == Box(start.x + 300, start.y - 300, start.w, start.h)
    overlay.motion(_ev(5000, -5000))               # far off: held inside the game and the work area
    assert overlay.box.right == 1920 and overlay.box.y == 0
    overlay.release(_ev(5000, -5000))
    saved = json.loads((tmp_path / "overlay_place.json").read_text())
    row = saved["monitors"]["DISPLAY1:1920x1080"]
    assert row["w"] == 600 and row["h"] == 300 and row["fy"] == 0.0


def test_1011_the_spot_is_remembered_per_monitor_and_follows_a_moved_game(tmp_path, monkeypatch):
    overlay, _, win, _ = _overlay(tmp_path, monkeypatch)
    _open(overlay)
    overlay.press(_ev(0, 0), "move")
    overlay.release(_ev(500, -200))
    moved = overlay.box
    # a new overlay (the next session) opens where the person left it
    again, _, win2, _ = _overlay(tmp_path, monkeypatch)
    _open(again)
    assert again.box == moved
    # the game window moves and shrinks: the panel keeps its relative spot, inside the game
    win2.game_rect = Rect(100, 50, 1060, 590)
    win2.monitor_value = ("DISPLAY1:1920x1080", Box(0, 0, 1920, 1040))
    again.tick()
    box = again.box
    assert 100 <= box.x and box.right <= 1060 and 50 <= box.y and box.bottom <= 590
    # another monitor has no spot yet: the default lower left
    win2.monitor_value = ("DISPLAY2:2560x1440", Box(1920, 0, 2560, 1400))
    win2.game_rect = Rect(1920, 0, 4480, 1440)
    again.tick()
    assert again.box == default_box(Box(1920, 0, 2560, 1440))


def test_1011_the_grip_resizes_and_the_button_cycles_presets(tmp_path, monkeypatch):
    overlay, _, _, _ = _overlay(tmp_path, monkeypatch)
    _open(overlay)
    start = overlay.box
    overlay.press(_ev(0, 0), "size")
    overlay.release(_ev(150, 100))
    assert (overlay.box.w, overlay.box.h) == (start.w + 150, start.h + 100)
    assert (overlay.box.x, overlay.box.y) == (start.x, start.y)
    overlay.press(_ev(0, 0), "size")
    overlay.release(_ev(-2000, -2000))             # never below the minimum
    assert (overlay.box.w, overlay.box.h) == MIN_SIZE
    overlay.next_size()                            # closest is small: next is medium
    assert (overlay.box.w, overlay.box.h) == PRESETS["medium"]
    overlay.next_size()
    assert (overlay.box.w, overlay.box.h) == PRESETS["large"]
    overlay.next_size()
    assert (overlay.box.w, overlay.box.h) == PRESETS["small"]


def test_1011_the_tab_sits_at_the_moved_panels_corner_after_the_start_only(tmp_path, monkeypatch):
    overlay, _, _, _ = _overlay(tmp_path, monkeypatch)
    for _ in range(4):
        overlay.tick()
    pre = overlay.box                              # folded before the start: bottom centre (#366)
    assert abs((pre.x + pre.w / 2) - 960) <= 2
    _open(overlay)
    overlay.press(_ev(0, 0), "move")
    overlay.release(_ev(700, -100))
    panel = overlay.box
    overlay.start.started = True
    overlay.set_folded(True)
    assert overlay.box.x == panel.x and overlay.box.bottom == panel.bottom


def test_1011_a_drag_is_not_snapped_back_by_the_tick(tmp_path, monkeypatch):
    overlay, _, _, _ = _overlay(tmp_path, monkeypatch)
    _open(overlay)
    overlay.press(_ev(0, 0), "move")
    overlay.motion(_ev(300, -100))
    held = overlay.box
    overlay.tick()
    assert overlay.box == held


def test_1011_places_geometry():
    game, work = Box(0, 0, 1920, 1080), Box(0, 0, 1920, 1040)
    area = bounds(game, work)
    assert area == Box(0, 0, 1920, 1040)
    assert bounds(game, Box(3000, 0, 100, 100)) == game          # no overlap: the game window
    assert clamp(Box(-50, 2000, 600, 300), area) == Box(0, 740, 600, 300)
    assert clamp(Box(0, 0, 3000, 300), area).w == 1920
    assert dragged(Box(10, 10, 600, 300), (0, 0), (50, 60), area) == Box(60, 70, 600, 300)
    assert resized(Box(10, 10, 600, 300), (0, 0), (5000, 5000), area) == Box(10, 10, 1910, 1030)
    assert next_preset(Box(0, 0, 600, 300)) == "large"
    spot = Spot.of(Box(960, 540, 600, 300), game)
    assert spot.box(Box(0, 0, 960, 540), Box(0, 0, 960, 540)) == Box(360, 240, 600, 300)


def test_1011_places_file_survives_garbage(tmp_path):
    path = tmp_path / "overlay_place.json"
    path.write_text("{not json")
    assert Places(path).spots == {}
    places = Places(path)
    places.put("A:1x1", Spot(0.1, 0.2, 500, 250))
    path.write_text(json.dumps({"monitors": {"A:1x1": {"fx": 0.1, "fy": 0.2, "w": 500, "h": 250},
                                             "B": {"fx": "x"}}}))
    assert Places(path).spots == {"A:1x1": Spot(0.1, 0.2, 500, 250)}
    assert Places(None).get("A") is None


def test_1011_stand_in_is_a_game_window_to_the_overlay_and_seeds_a_chat(tmp_path):
    from hoi4_harness.chat import ChatLog
    from hoi4_harness.chat_gui import fold
    from hoi4_harness.chat_overlay import StartFold, is_game_title
    from hoi4_harness.overlay_standin import TITLE, date_after, seed

    assert is_game_title(TITLE)
    path = seed(tmp_path)
    lines = ChatLog(path).messages()
    assert len(lines) == 4 and any(fold(m.text)[1] for m in lines)     # one folds under "more"
    seed(tmp_path)
    assert len(ChatLog(path).messages()) == 4                          # seeded once
    start = StartFold()
    assert not start.step(date_after(0)) and start.step(date_after(1))  # opens like a real start


def test_1011_cli_stand_in_runs_the_offline_panel(monkeypatch):
    from hoi4_harness import chat_overlay, cli

    called = []
    monkeypatch.setattr(chat_overlay, "run_stand_in", lambda: called.append(True) or 0)
    parser = cli.build_parser() if hasattr(cli, "build_parser") else None
    if parser is None:
        pytest.skip("no parser builder")
    args = parser.parse_args(["chat-overlay", "--stand-in"])
    assert args.func(args) == 0 and called == [True]


# --- #1012 geometry only on a change ----------------------------------------------------------


def test_1012_an_unmoved_game_sets_the_geometry_once(tmp_path, monkeypatch):
    overlay, _, win, _ = _overlay(tmp_path, monkeypatch)
    _open(overlay)
    before = len(overlay.root.geometries)
    for _ in range(40):
        overlay.tick()
    assert len(overlay.root.geometries) == before
    win.game_rect = Rect(10, 0, 1930, 1080)        # the game moved: one move
    for _ in range(8):
        overlay.tick()
    assert len(overlay.root.geometries) == before + 1


# --- #1013 typing only on the person's gesture ------------------------------------------------


def test_1013_a_focus_change_does_not_start_typing(tmp_path, monkeypatch):
    overlay, _, _, _ = _overlay(tmp_path, monkeypatch)
    assert "<FocusIn>" not in overlay.entry.binds
    assert not overlay.keys.typing


def test_1013_a_click_on_the_panel_gives_the_game_its_keyboard_back(tmp_path, monkeypatch):
    overlay, _, win, _ = _overlay(tmp_path, monkeypatch)
    _open(overlay)
    win.holds = True                               # the click activated the panel
    overlay.clicked(overlay.toggle_alerts)
    assert win.activated == [1]
    overlay.open_for_typing()                      # typing: a click elsewhere keeps the keyboard
    win.activated.clear()
    overlay.clicked(overlay.toggle_alerts)
    assert win.activated == []


def test_1013_esc_and_focus_loss_keep_the_draft(tmp_path, monkeypatch):
    overlay, model, win, _ = _overlay(tmp_path, monkeypatch)
    _open(overlay)
    win.holds = True
    overlay.open_for_typing()
    overlay.entry.value = "Half a thought"
    overlay.escape()
    assert not overlay.keys.typing and overlay.entry.value == "Half a thought"
    overlay.open_for_typing()
    assert overlay.entry.value == "Half a thought"
    overlay.entry.value = "Half a thought, more"
    win.holds = False                              # the person clicked the game
    overlay.focus_lost()
    assert not overlay.keys.typing and overlay.entry.value == "Half a thought, more"
    assert model.log.messages() == []


# --- #1014 the chat key -----------------------------------------------------------------------


def test_1014_the_chat_key_needs_both_keys_down_now():
    from hoi4_harness.chat_overlay import Win

    state = {}
    win = object.__new__(Win)
    win.user32 = types.SimpleNamespace(GetAsyncKeyState=lambda vk: state.get(vk, 0))
    state.update({0x11: 0x8000, 0x0D: 0x0001})     # Ctrl held, Enter pressed some time ago
    assert not win.chat_key()
    state.update({0x0D: 0x8000})
    assert win.chat_key()


def test_1014_one_press_opens_once_and_only_with_the_game_in_front(tmp_path, monkeypatch):
    overlay, _, win, _ = _overlay(tmp_path, monkeypatch)
    overlay.tick()
    opened = []
    overlay.open_for_typing = lambda: opened.append(True)
    win.key = True
    for _ in range(5):
        overlay.poll_key()                         # held across polls: one open
    assert opened == [True]
    win.key = False
    overlay.poll_key()
    win.front, win.key = 77, True                  # another program in front
    overlay.poll_key()
    assert opened == [True]


# --- #1015 scrolling --------------------------------------------------------------------------


def _long(model, n=3):
    for i in range(n):
        model.log.post("SOV", "person", f"line {i} " + "word " * 200)


def test_1015_a_reader_scrolled_up_is_not_pulled_to_the_bottom(tmp_path, monkeypatch):
    overlay, model, _, _ = _overlay(tmp_path, monkeypatch)
    _open(overlay)
    _long(model)
    overlay.select("SOV")
    overlay.text.view = (0.2, 0.5)                 # the person scrolled up to read
    overlay.scroll(-3)
    overlay.text.moves.clear()
    model.log.post("SOV", "person", "a new line")
    overlay.refresh()
    assert ("see", "end") not in overlay.text.moves and ("moveto", 0.2) in overlay.text.moves
    overlay.text.view = (0.7, 1.0)                 # back at the bottom: follows new lines
    overlay.scroll(3)
    overlay.text.moves.clear()
    model.log.post("SOV", "person", "another")
    overlay.refresh()
    assert ("see", "end") in overlay.text.moves


def test_1015_more_keeps_the_view_and_less_folds_again(tmp_path, monkeypatch):
    from hoi4_harness.chat_overlay import blocks

    overlay, model, _, _ = _overlay(tmp_path, monkeypatch)
    _open(overlay)
    _long(model, 1)
    overlay.select("SOV")
    first = model.log.messages()[0].id
    overlay.text.view = (0.0, 0.4)
    overlay.text.moves.clear()
    overlay.text.tag_binds[f"more_{first}"](None)
    assert ("see", "end") not in overlay.text.moves
    assert "less" in overlay.text.body and blocks(model, "SOV", {first})[0].less
    overlay.text.tag_binds[f"more_{first}"](None)
    assert first not in overlay.expanded and "  more" in overlay.text.body


def test_1015_the_wheel_scrolls_the_conversation(tmp_path, monkeypatch):
    overlay, _, _, _ = _overlay(tmp_path, monkeypatch)
    _open(overlay)
    overlay.text.moves.clear()
    overlay.wheel(_ev(0, 0, delta=120))
    overlay.wheel(_ev(0, 0, delta=-240))
    assert overlay.text.moves == [("scroll", -3), ("scroll", 3)]


# --- #1016 a refusal stays readable -----------------------------------------------------------


def test_1016_a_refused_line_says_why_and_stays_a_draft(tmp_path, monkeypatch):
    overlay, model, win, clock = _overlay(tmp_path, monkeypatch)
    _open(overlay)

    def refuse(channel, text):
        raise ValueError("Overheard is read-only")

    model.send = refuse
    win.holds = True
    overlay.open_for_typing()
    overlay.entry.value = "Listen to me"
    overlay.send()
    assert overlay.typing_label["text"] == "Overheard is read-only"
    assert overlay.entry.value == "Listen to me"
    clock.t += 5
    overlay.refresh()
    assert overlay.typing_label["text"] == "Overheard is read-only"
    clock.t += 2
    overlay.refresh()
    assert overlay.typing_label["text"] != "Overheard is read-only"


# --- #1017 DPI --------------------------------------------------------------------------------


def test_1017_sizes_scale_with_the_game_windows_dpi(tmp_path, monkeypatch):
    win = _Win(game=Rect(0, 0, 2880, 1620), dpi=144,
               monitor=("DISPLAY1:2880x1620", Box(0, 0, 2880, 1560)))
    overlay, _, _, _ = _overlay(tmp_path, monkeypatch, win)
    _open(overlay)
    assert (overlay.box.w, overlay.box.h) == (900, 450)
    assert overlay.box.x == 21                     # the 14 px margin at 150 %
    overlay.press(_ev(0, 0), "size")
    overlay.release(_ev(-5000, -5000))
    assert (overlay.box.w, overlay.box.h) == (630, 300)          # the minimum, scaled
    row = json.loads((tmp_path / "overlay_place.json").read_text())["monitors"]["DISPLAY1:2880x1620"]
    assert (row["w"], row["h"]) == MIN_SIZE                      # stored at 96 DPI


def test_1017_run_declares_dpi_awareness_before_tk_starts(monkeypatch):
    from hoi4_harness import chat_gui, chat_overlay

    order = []
    monkeypatch.setattr(chat_overlay.sys, "platform", "win32")
    monkeypatch.setattr(chat_overlay, "dpi_aware", lambda: order.append("dpi") or "per-monitor v2")

    class Win:
        def __init__(self):
            order.append("win")

        def process_alive(self, pid):
            return True

    class Overlay:
        def __init__(self, *a, **kw):
            order.append("tk")
            self.root = types.SimpleNamespace(mainloop=lambda: None)

    monkeypatch.setattr(chat_overlay, "Win", Win)
    monkeypatch.setattr(chat_overlay, "Overlay", Overlay)
    monkeypatch.setattr(chat_gui, "default_model", lambda *a, **k: object())
    assert chat_overlay.run() == 0
    assert order == ["dpi", "win", "tk"]
