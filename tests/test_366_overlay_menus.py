"""#366: the chat panel covered the Load screen's save list before the game started (12-18).

Before the game's clock first moves in a session the panel is folded, and the folded tab sits
where it covers none of the menus; the first date advance opens it, once, unless the person
folded or opened it by hand. The Overlay itself is driven with a stand-in tkinter, so no window
is ever created.
"""

import json
import sys
import types
from dataclasses import dataclass

import pytest

from hoi4_harness.chat_overlay import HEIGHT, Rect, place

#: The issue's own numbers at 1920x1080, kept here apart from the code's MENU_KEEP_CLEAR so the
#: Overlay tests below also run (and fail) against the code before #366.
ISSUE_ZONES = {"save list": Rect(20, 360, 430, 950), "bottom buttons": Rect(20, 1010, 610, 1045),
               "START": Rect(1600, 1010, 1880, 1045)}


def _overlaps(a, b):
    return a.left < b.right and b.left < a.right and a.top < b.bottom and b.top < a.bottom

SIZES = [Rect(0, 0, 1920, 1080), Rect(0, 0, 1536, 864), Rect(0, 0, 1280, 720),
         Rect(0, 0, 2560, 1440), Rect(100, 50, 1700, 950)]
#: The folded tab's size range: "✉ Chat" up to "✉ Chat  (123 new)  ⚑ 45", at 100 % to 150 %.
TABS = [(90, 26), (160, 32), (240, 40), (330, 48)]


def test_366_starts_folded_and_unfolds_once_when_the_date_first_advances():
    from hoi4_harness.chat_overlay import StartFold

    start = StartFold()
    assert not start.started
    assert start.step(None) is False                 # no game_date.json yet (deleted at start)
    assert start.step("1936-01-01") is False         # the save's date, clock not moving
    assert start.step("1936-01-01") is False
    assert start.step("1936-01-02") is True and start.started
    assert start.step("1936-01-03") is False         # once only


def test_366_a_date_that_goes_back_is_only_a_new_baseline():
    from hoi4_harness.chat_overlay import StartFold

    start = StartFold()
    assert start.step("1941-06-01") is False         # last session's file, or another save
    assert start.step("1936-01-01") is False
    assert not start.started
    assert start.step("1936.1.2.12") is True


def test_366_a_hand_choice_before_the_start_is_kept():
    from hoi4_harness.chat_overlay import StartFold

    start = StartFold()
    start.step("1936-01-01")
    start.by_hand()
    assert start.step("1936-01-02") is False and start.started


@pytest.mark.parametrize("game", SIZES)
@pytest.mark.parametrize("size", TABS)
def test_366_pre_game_tab_covers_no_menu(game, size):
    from hoi4_harness.chat_overlay import keep_clear, overlaps, place_folded

    w, h = size
    x, y = place_folded(game, w, h, started=False)
    tab = Rect(x, y, x + w, y + h)
    assert game.left <= tab.left and tab.right <= game.right
    assert game.top <= tab.top and tab.bottom <= game.bottom
    for name, zone in keep_clear(game).items():
        assert not overlaps(tab, zone), f"the tab {tab} covers the {name} {zone}"


def test_366_the_old_lower_left_tab_covered_the_save_list():
    """The spot the tab used before #366, and still uses once the game runs."""
    from hoi4_harness.chat_overlay import keep_clear, overlaps, place_folded

    game, w, h = Rect(0, 0, 1920, 1080), 160, 32
    x, y = place_folded(game, w, h, started=True)
    px, py = place(game)
    assert (x, y) == (px, py + HEIGHT - h)
    assert overlaps(Rect(x, y, x + w, y + h), keep_clear(game)["save list"])


@dataclass
class _Ch:
    id: str
    unread: int


def test_366_tab_counts_every_channel_and_alerts():
    """Folded, nothing is marked read, so a line in the selected channel (Everyone) counts too."""
    from hoi4_harness.chat_overlay import tab_text

    assert tab_text([_Ch("global", 2), _Ch("SOV", 1)], 0) == "✉ Chat  (3 new)"
    assert tab_text([_Ch("global", 1)], 2) == "✉ Chat  (1 new)  ⚑ 2"
    assert tab_text([_Ch("global", 0)], 0) == "✉ Chat"


# --- the Overlay itself, with a stand-in tkinter ---------------------------------------------


class _Widget:
    def __init__(self, *a, **kw):
        self.opts = dict(kw)
        self.packed = False
        self.binds = {}

    def __getitem__(self, key):
        return self.opts.get(key, "")

    def pack(self, *a, **kw):
        self.packed = True

    def pack_forget(self):
        self.packed = False

    def configure(self, **kw):
        self.opts.update(kw)

    config = configure

    def bind(self, event, fn):
        self.binds[event] = fn

    def winfo_reqwidth(self):
        return 150

    def winfo_reqheight(self):
        return 30

    def winfo_id(self):
        return 5

    def winfo_children(self):
        return []

    def __getattr__(self, name):           # everything else a widget does: nothing
        return lambda *a, **kw: ""


class _Root(_Widget):
    def __init__(self):
        super().__init__()
        self.geometries = []

    def geometry(self, spec):
        self.geometries.append(spec)


def _fake_tk():
    tk = types.ModuleType("tkinter")
    tk.Tk = _Root
    tk.Frame = tk.Label = tk.Text = tk.Entry = _Widget
    return tk


class _Win:
    user32 = types.SimpleNamespace(GetParent=lambda h: 0)

    def __init__(self):
        self.front = 1

    def find_games(self):
        return [(1, 100)]

    def process_alive(self, pid):
        return True

    def rect(self, hwnd):
        return Rect(0, 0, 1920, 1080)

    def foreground(self):
        return self.front

    def iconic(self, hwnd):
        return False

    def attach(self, panel, game):
        pass

    def chat_key(self):
        return False

    def own(self, widget):
        return {5}

    def activate(self, hwnd):
        pass


def _overlay(tmp_path, monkeypatch):
    from hoi4_harness.chat import ChatLog
    from hoi4_harness.chat_gui import ChatModel
    from hoi4_harness.chat_overlay import Overlay
    from hoi4_harness.players import PlayersRegistry

    monkeypatch.setitem(sys.modules, "tkinter", _fake_tk())
    model = ChatModel(ChatLog(tmp_path / "chat.jsonl"),
                      PlayersRegistry(tmp_path / "players.json", alive=lambda pid: pid == 1),
                      ("ENG",), {"SOV": "Soviet Union"})
    return Overlay(model, _Win()), model


def _date(tmp_path, date):
    (tmp_path / "game_date.json").write_text(json.dumps({"date": date, "ts": 0}))


def _ticks(overlay, n=4):
    for _ in range(n):
        overlay.tick()


def test_366_overlay_opens_folded_off_the_save_list_then_unfolds_on_the_clock(tmp_path, monkeypatch):
    overlay, model = _overlay(tmp_path, monkeypatch)
    assert overlay.folded and overlay.tab.packed and not overlay.frame.packed
    _ticks(overlay)
    w, h, x, y = (int(v) for v in overlay.root.geometries[-1].replace("x", "+").split("+"))
    tab = Rect(x, y, x + w, y + h)
    assert not any(_overlaps(tab, z) for z in ISSUE_ZONES.values())

    model.log.post("SOV", "global", "Greetings.")          # an unread line in the selected channel
    _date(tmp_path, "1936-01-01")
    _ticks(overlay)
    assert overlay.folded and "(1 new)" in overlay.tab["text"]
    _date(tmp_path, "1936-01-02")                           # the clock moves
    _ticks(overlay)
    assert not overlay.folded and overlay.frame.packed
    assert overlay.root.geometries[-1].startswith("600x300+")

    overlay.set_folded(True)                               # folded by hand later: stays folded
    _date(tmp_path, "1936-01-05")
    _ticks(overlay)
    assert overlay.folded


def test_366_overlay_keeps_a_hand_choice_made_before_the_start(tmp_path, monkeypatch):
    overlay, _ = _overlay(tmp_path, monkeypatch)
    _date(tmp_path, "1936-01-01")
    _ticks(overlay)
    overlay.set_folded(False)                              # the tab clicked: opened by hand
    overlay.set_folded(True)                               # and folded again
    _date(tmp_path, "1936-01-02")
    _ticks(overlay)
    assert overlay.folded


def test_366_a_jump_ahead_in_the_lobby_is_only_a_new_baseline():
    from hoi4_harness.chat_overlay import StartFold

    start = StartFold()
    assert start.step("1936-01-01") is False         # the lobby builds the 1936 history
    assert start.step("1939-08-14") is False         # a later bookmark or save, clock not moving
    assert not start.started
    assert start.step("1939-08-15") is True          # the clock moves
    late = StartFold()
    late.step("1936-01-01")
    assert late.step("1936-03-20") is True           # a date file weeks behind a speed-5 clock


def test_366_overlay_first_appears_on_the_game_window_not_the_top_left(tmp_path, monkeypatch):
    overlay, _ = _overlay(tmp_path, monkeypatch)
    assert overlay.root.geometries
    assert not any(g.endswith("+40+40") for g in overlay.root.geometries)
    w, h, x, y = (int(v) for v in overlay.root.geometries[-1].replace("x", "+").split("+"))
    assert y > 80                                    # clear of the top bar from the first frame
