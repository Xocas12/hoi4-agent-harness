"""#1010 The cursor over the chat overlay, after the 12-27 live check ("still glitches a bit").

HOI4 1.20 draws no cursor of its own (checked below against hoi4.exe when it is installed): the
game sets Windows cursors from gfx/cursors. Over the panel Windows drew the panel's cursors
instead: a four-way arrow on the title bar, a hand on channels and buttons, an I-beam on the
entry, an arrow elsewhere, each a flip from the game's pointer, on a layered (translucent) window
whose labels were all configured again every second. Now: the game's own pointer over the whole
panel, an ordinary window unless the person asks for translucency, and nothing redrawn that did
not change.
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_366_overlay_menus as menus  # noqa: E402
import test_1010_overlay_overhaul as overhaul  # noqa: E402
from hoi4_harness.chat_overlay import cursor_file, panel_alpha, tk_cursor  # noqa: E402

GAME = Path(r"C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


# --- what the game does --------------------------------------------------------------------


@pytest.mark.skipif(not (GAME / "hoi4.exe").is_file(), reason="needs HOI4 installed")
def test_1010_hoi4_uses_windows_cursors_and_never_hides_the_system_one():
    exe = (GAME / "hoi4.exe").read_bytes()
    assert b"SetCursor" in exe and b"LoadCursorFromFileA" in exe
    assert b"ShowCursor" not in exe                 # it never hides the system pointer
    assert (GAME / "gfx" / "cursors" / "normal.cur").is_file()


# --- the pointer file ----------------------------------------------------------------------


def _cur(folder: Path) -> Path:
    path = folder / "gfx" / "cursors" / "normal.cur"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0\0\2\0")
    return path


def _mod(user: Path, name: str, folder: Path) -> str:
    (user / "mod").mkdir(parents=True, exist_ok=True)
    (user / "mod" / f"{name}.mod").write_text(f'name="{name}"\npath="{folder.as_posix()}"\n')
    return f"mod/{name}.mod"


def test_1010_the_pointer_is_the_last_enabled_mods_else_the_games(tmp_path):
    install, user = tmp_path / "Hearts of Iron IV", tmp_path / "user"
    vanilla = _cur(install)
    assert cursor_file(install, None) == vanilla
    plain = _mod(user, "plain", tmp_path / "plain")
    (tmp_path / "plain").mkdir()
    early = _mod(user, "early", tmp_path / "early")
    late = _mod(user, "late", tmp_path / "late")
    early_cur, late_cur = _cur(tmp_path / "early"), _cur(tmp_path / "late")
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": [early, plain, late]}))
    assert cursor_file(install, user) == late_cur
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": [late, early, plain]}))
    assert cursor_file(install, user) == early_cur
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": [plain]}))
    assert cursor_file(install, user) == vanilla
    assert cursor_file(tmp_path / "nowhere", None) is None


def test_1010_a_folder_with_spaces_is_one_cursor_name():
    spec = tk_cursor(Path("C:/Program Files (x86)/Hearts of Iron IV/gfx/cursors/normal.cur"))
    assert spec == ("@C:/Program Files (x86)/Hearts of Iron IV/gfx/cursors/normal.cur",)
    assert tk_cursor(None) == "arrow"


def test_1010_the_panel_is_opaque_unless_asked():
    assert panel_alpha({}) == 1.0
    assert panel_alpha({"HOI4_OVERLAY_ALPHA": "0.9"}) == 0.9
    assert panel_alpha({"HOI4_OVERLAY_ALPHA": "x"}) == 1.0
    assert panel_alpha({"HOI4_OVERLAY_ALPHA": "0"}) == 0.3


# --- the panel -----------------------------------------------------------------------------


class _Tracked(menus._Widget):
    made: list = []

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.configures, self.kids = 0, []
        _Tracked.made.append(self)
        if a and hasattr(a[0], "kids"):
            a[0].kids.append(self)

    def winfo_children(self):
        return list(self.kids)

    def destroy(self):
        for made in (_Tracked.made,):
            if self in made:
                made.remove(self)

    def configure(self, **kw):
        self.configures += 1
        super().configure(**kw)

    config = configure


class _Entry(overhaul._Entry, _Tracked):
    pass


class _Text(overhaul._Text, _Tracked):
    pass


class _Root(menus._Root):
    def __init__(self):
        super().__init__()
        self.attrs, self.idle, self.kids = [], 0, []

    def winfo_children(self):
        return list(self.kids)

    def attributes(self, *a):
        self.attrs.append(a)

    def update_idletasks(self):
        self.idle += 1


def _tk():
    tk = types.ModuleType("tkinter")
    tk.Tk, tk.Frame, tk.Label, tk.Text, tk.Entry = _Root, _Tracked, _Tracked, _Text, _Entry
    return tk


def _overlay(tmp_path, monkeypatch):
    from hoi4_harness.chat import ChatLog
    from hoi4_harness.chat_gui import ChatModel
    from hoi4_harness.chat_overlay import Overlay
    from hoi4_harness.players import PlayersRegistry

    _Tracked.made = []
    monkeypatch.setitem(sys.modules, "tkinter", _tk())
    model = ChatModel(ChatLog(tmp_path / "chat.jsonl"),
                      PlayersRegistry(tmp_path / "players.json", alive=lambda pid: pid == 1),
                      ("ENG",), {"SOV": "Soviet Union"})
    return Overlay(model, overhaul._Win()), model


def test_1010_one_cursor_over_the_whole_panel(tmp_path, monkeypatch):
    overlay, model = _overlay(tmp_path, monkeypatch)
    model.log.post("SOV", "person", "Hello")
    overlay.set_folded(False)
    overlay.refresh()                               # the channel rows are drawn too
    cursors = {w.opts.get("cursor") for w in _Tracked.made}
    # no hand, four-way arrow, I-beam or grip arrow; None is a frame that takes its parent's
    assert cursors <= {"arrow", None}, cursors
    assert overlay.entry.opts["cursor"] == overlay.text.opts["cursor"] == "arrow"  # not the I-beam
    overlay.apply_cursor(("@C:/game/gfx/cursors/normal.cur",))
    assert {w.opts.get("cursor") for w in _Tracked.made} <= {("@C:/game/gfx/cursors/normal.cur",)}
    assert overlay.root.opts["cursor"] == ("@C:/game/gfx/cursors/normal.cur",)


def test_1010_no_layered_window_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("HOI4_OVERLAY_ALPHA", raising=False)
    overlay, _ = _overlay(tmp_path, monkeypatch)
    assert not any(a and a[0] == "-alpha" for a in overlay.root.attrs)
    monkeypatch.setenv("HOI4_OVERLAY_ALPHA", "0.9")
    overlay, _ = _overlay(tmp_path, monkeypatch)
    assert ("-alpha", 0.9) in overlay.root.attrs


def test_1010_a_tick_that_changes_nothing_redraws_nothing(tmp_path, monkeypatch):
    overlay, model = _overlay(tmp_path, monkeypatch)
    for _ in range(8):                              # folded: the tab is measured once
        overlay.tick()
    idle = overlay.root.idle
    for _ in range(40):
        overlay.tick()
    assert overlay.root.idle == idle
    overlay.set_folded(False)
    for _ in range(8):
        overlay.tick()
    labels = (overlay.tab, overlay.title, overlay.strip, overlay.typing_label)
    before = [w.configures for w in labels]
    for _ in range(40):
        overlay.tick()
    assert [w.configures for w in labels] == before
    overlay.notice = ("Refused.", float("inf"))     # a change still shows
    overlay.refresh()
    assert overlay.typing_label["text"] == "Refused."
