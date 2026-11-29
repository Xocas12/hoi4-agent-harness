"""#160: the lobby's Custom Game Rules window driven by reading it (campaign/lobby_scan.py),
against a fake window: collapsible sections, a scrolling list, dropdown rows, a footer."""

from __future__ import annotations

import pytest

from hoi4_harness.adapters.ocr import FakeOcr, OcrLine
from hoi4_harness.campaign import lobby, lobby_scan
from hoi4_harness.campaign.lobby_scan import RuleScanner, ScanError, ScanLayout

RECT = (0, 0, 1920, 1080)
LIST_TOP, LIST_BOTTOM, ROW_H, FOOTER_Y = 100, 960, 40, 1000
# Footer: Save Preset ends at 1810, so the panel right edge is 1850 (pad 40) and the dropdown is
# clicked at 1720 (dx 130). As live (11-28): a header's collapse arrow is LEFT of its text
# (header x 900, arrow 872), and the icon at the header's right end (1820) resets the section.
# The title sits 66 px above the scrollbar's top; the lobby behind the window is read too.
FOOTER = [("Apply", 880), ("Reset", 1420), ("Load Preset", 1520), ("Save Preset", 1680)]


class FakeLobby:
    """The window as a state machine: ``sections`` is [(name, [rows])] and ``values`` the
    dropdown values by row label; it is both the OCR source and the clicker."""

    def __init__(self, wheel=True, open_sections=None):
        self.sections = [
            ("Major Nation Buffs", [f"Buff {i}" for i in range(8)]),
            ("Foreign Policy", [f"Policy {i}" for i in range(10)]),
            ("AI Behavior", [f"Country {i}" for i in range(25)] + ["Germany"]),
            ("Game Difficulty", [f"Diff {i}" for i in range(6)]),
        ]
        self.open = set(open_sections if open_sections is not None else (n for n, _ in self.sections))
        self.values = {"Germany": "Default"}
        self.options = ["Default", "Fascist", "Kaiser"]
        self.wheel, self.offset, self.dropdown = wheel, 0, None
        self.applied, self.front, self.log = False, True, []
        self.arrow_x, self.reset_x, self.dd_x = 872, 1820, 1710
        self.resets = 0

    # content ----------------------------------------------------------------------
    def items(self):
        out = []
        for name, rows in self.sections:
            out.append(("header", name))
            if name in self.open:
                out += [("row", r) for r in rows]
        return out

    def height(self):
        return len(self.items()) * ROW_H

    def y_of(self, index):
        return LIST_TOP + index * ROW_H - self.offset

    def lines(self, rect=None):
        out = []
        for index, (kind, text) in enumerate(self.items()):
            y = self.y_of(index)
            if not (LIST_TOP <= y <= LIST_BOTTOM - 24):
                continue
            out.append(OcrLine(text, 1000 if kind == "row" else 900, y, 10 * len(text), 24))
            if kind == "row" and text in self.values:
                out.append(OcrLine(self.values[text], 1650, y, 70, 24))
        if self.dropdown is not None:
            y = self.dropdown + ROW_H
            for option in self.options:
                out.append(OcrLine(option, 1650, y, 70, 24))
                y += 30
        out.append(OcrLine("CUSTOM GAME RULES", 1200, LIST_TOP - 40 + 60 - 66, 330, 24))
        # The lobby behind the window: right of the panel, at the list's heights.
        out.append(OcrLine("Ideology", 1870, LIST_TOP + 5, 40, 24))
        out.append(OcrLine("Fascist", 1870, LIST_TOP + 45, 40, 24))
        # ... and at every row's height, as 'Next Election Never' was beside Germany's row.
        for index, (_kind, text) in enumerate(self.items()):
            if text == "Germany" and LIST_TOP <= self.y_of(index) <= LIST_BOTTOM - 24:
                out.append(OcrLine("Next Election Never", 1860, self.y_of(index) + 2, 50, 24))
        for label, x in FOOTER:
            width = 10 * len(label) + (20 if label == "Save Preset" else 0)
            out.append(OcrLine(label, x, FOOTER_Y, width, 24))
        return out

    # clicker ----------------------------------------------------------------------
    def in_front(self):
        return self.front is True or (callable(self.front) and self.front(len(self.log)))

    def click(self, point, label):
        self.log.append(("click", point, label))
        x, y = point
        if self.dropdown is not None:
            row_y = self.dropdown
            for n, option in enumerate(self.options):
                oy = row_y + ROW_H + 30 * n
                if oy <= y <= oy + 24:
                    self.values["Germany"] = option
            self.dropdown = None
            return
        if abs(y - FOOTER_Y - 12) <= 14 and 870 <= x <= 990:
            self.applied = True
            return
        for index, (kind, text) in enumerate(self.items()):
            cy = self.y_of(index) + 12
            if abs(y - cy) > 14 or not LIST_TOP <= cy <= LIST_BOTTOM:
                continue
            if kind == "header" and abs(x - self.reset_x) <= 12:
                self.resets += 1
            elif kind == "header" and abs(x - self.arrow_x) <= 12:
                self.open ^= {text}
                self.offset = min(self.offset, max(0, self.height() - (LIST_BOTTOM - LIST_TOP)))
            elif kind == "row" and text in self.values and abs(x - self.dd_x) <= 60:
                self.dropdown = self.y_of(index)

    def scroll(self, point, clicks):
        self.log.append(("scroll", point, clicks))
        if self.wheel:
            self._set_offset(self.offset - clicks * 40)

    def drag(self, start, end):
        self.log.append(("drag", start, end))
        span = max(1, self.height() - (LIST_BOTTOM - LIST_TOP))
        track = (FOOTER_Y - 10) - (LIST_TOP - 40 + 60)
        self._set_offset(int(span * (end[1] - (LIST_TOP + 20)) / max(1, track)))

    def _set_offset(self, value):
        self.offset = max(0, min(value, max(0, self.height() - (LIST_BOTTOM - LIST_TOP))))

    def clicks(self):
        return [entry for entry in self.log if entry[0] == "click"]


def scanner(fake, **kwargs):
    lines = []
    layout = kwargs.pop("layout", ScanLayout(settle=0, wheel_clicks=5, drag_step=160))
    sc = RuleScanner(FakeOcr(lambda rect: fake.lines()), fake, lambda: RECT, lines.append,
                     layout=layout, pause=lambda s: None, **kwargs)
    return sc, lines


def test_160_the_scan_collapses_every_section_finds_the_row_and_sets_the_option():
    fake = FakeLobby()
    sc, lines = scanner(fake, layout=ScanLayout(settle=0, wheel_clicks=5, drag_step=160,
                                                collapse_first=True))
    sc.run(["Germany", "GER_ai_behavior"], ["Fascist"])
    assert fake.values["Germany"] == "Fascist"
    assert fake.applied
    assert fake.open == {"AI Behavior"}            # the others were collapsed, this one expanded
    collapsed = [c[2] for c in fake.clicks() if c[2].startswith("collapse")]
    assert len(collapsed) == 4                      # one click per section, never a double toggle
    assert any("now shows 'Fascist'" in line for line in lines)


def test_160_the_scan_drags_the_scrollbar_when_the_wheel_does_nothing():
    fake = FakeLobby(wheel=False)
    sc, lines = scanner(fake)
    sc.run(["Germany"], ["Kaiser"])
    assert fake.values["Germany"] == "Kaiser"
    assert any(entry[0] == "drag" for entry in fake.log)
    assert any("mouse wheel did not scroll" in line for line in lines)


def test_160_the_live_layout_clicks_left_of_the_header_drags_and_never_the_reset_icon():
    """The defaults are the 11-28 live measurements: the arrow left of the header, no wheel (it
    did not scroll and its tooltip read as a scroll), the scrollbar under the title, and only
    lines inside the panel counted (the lobby behind it is read too)."""
    fake = FakeLobby()
    fake.open.discard("AI Behavior")
    sc, lines = scanner(fake, layout=ScanLayout(settle=0))
    sc.run(["Germany", "GER_ai_behavior"], ["Fascist"])
    assert fake.values["Germany"] == "Fascist" and fake.applied
    assert fake.resets == 0
    assert not any(entry[0] == "scroll" for entry in fake.log)
    drags = [entry for entry in fake.log if entry[0] == "drag"]
    assert drags and all(d[1][0] == 1850 + 17 for d in drags)
    assert drags[0][1][1] == LIST_TOP - 40 + 60           # the title's y + 66
    arrows = [c[1] for c in fake.clicks() if c[2].startswith(("collapse", "expand"))]
    assert arrows and all(x == 872 for x, _ in arrows)


def test_160_the_old_right_end_arrow_hits_the_reset_icon_and_stops():
    fake = FakeLobby()
    sc, _ = scanner(fake, layout=ScanLayout(settle=0, arrow_side="right", collapse_first=True))
    with pytest.raises(ScanError, match="changed nothing"):
        sc.run(["Germany"], ["Fascist"])
    assert fake.resets == 1 and not fake.applied


def test_160_headers_in_capitals_count_even_when_their_name_is_not_listed():
    """Live 11-28: 'COVERT ACTIONS' and 'GAMEPLAY RULES' were not in the names, their rows were
    taken for Foreign Policy's, and its arrow was clicked three times."""
    fake = FakeLobby()
    fake.sections.insert(2, ("COVERT ACTIONS", ["Coups", "Boosting Party Popularity"]))
    fake.open.add("COVERT ACTIONS")
    sc, _ = scanner(fake, layout=ScanLayout(settle=0, collapse_first=True))
    sc.run(["Germany"], ["Fascist"])
    assert fake.values["Germany"] == "Fascist"
    collapsed = [c[2] for c in fake.clicks() if c[2].startswith("collapse")]
    assert len(collapsed) == len(set(collapsed)) == 5


def test_160_a_header_is_never_clicked_twice_when_the_next_one_is_unknown():
    fake = FakeLobby()
    fake.sections.insert(2, ("Secret Rules", ["Coups", "Boosting Party Popularity"]))
    fake.open.add("Secret Rules")
    sc, _ = scanner(fake, layout=ScanLayout(settle=0, collapse_first=True))
    with pytest.raises(ScanError, match="still looks open"):
        sc.run(["Germany"], ["Fascist"])
    clicked = [c[2] for c in fake.clicks() if c[2].startswith("collapse")]
    assert len(clicked) == len(set(clicked))


def test_160_by_default_only_the_ai_section_is_touched_whatever_state_the_window_kept():
    """Live 11-28 the window kept the sections as the last run left them, and a missed header
    ('UI') made an open section look like its neighbour's. By default nothing is collapsed: an
    open AI section is left open, a closed one is opened, once."""
    for open_ai in (True, False):
        fake = FakeLobby(open_sections=["Foreign Policy"] + (["AI Behavior"] if open_ai else []))
        sc, lines = scanner(fake, layout=ScanLayout(settle=0))
        sc.run(["Germany"], ["Fascist"])
        assert fake.values["Germany"] == "Fascist" and fake.applied
        toggles = [c[2] for c in fake.clicks() if c[2].startswith(("collapse", "expand"))]
        assert toggles == ([] if open_ai else ["expand 'AI Behavior'"])
        assert "Foreign Policy" in fake.open


def test_160_an_option_that_is_already_set_is_left_alone():
    fake = FakeLobby()
    fake.values["Germany"] = "Fascist"
    sc, lines = scanner(fake)
    sc.run(["Germany"], ["Fascist"])
    assert not any(c[2].startswith("open the dropdown") for c in fake.clicks())
    assert any("already shows" in line for line in lines)


def test_160_every_click_is_behind_the_window_in_front_check():
    fake = FakeLobby()
    fake.front = lambda n: n < 3                    # the game loses focus after three actions
    sc, _ = scanner(fake)
    with pytest.raises(lobby.LobbyError, match="not in front"):
        sc.run(["Germany"], ["Fascist"])
    assert len(fake.log) == 3                       # nothing was done after the window left


def test_160_a_click_that_changes_nothing_stops_the_scan_instead_of_toggling_again():
    fake = FakeLobby()
    layout = ScanLayout(settle=0, arrow_left_dx=300, collapse_first=True)     # a wrong arrow offset
    sc, _ = scanner(fake, layout=layout)
    with pytest.raises(ScanError, match="changed nothing"):
        sc.run(["Germany"], ["Fascist"])
    assert len(fake.clicks()) == 1


def test_160_a_missing_row_is_an_error_naming_what_was_looked_for():
    fake = FakeLobby()
    sc, _ = scanner(fake)
    with pytest.raises(ScanError, match="Atlantis"):
        sc.run(["Atlantis"], ["Fascist"])
    assert not fake.applied


def test_160_an_option_missing_from_the_opened_list_is_an_error():
    fake = FakeLobby()
    sc, _ = scanner(fake)
    with pytest.raises(ScanError, match="Monarchist"):
        sc.run(["Germany"], ["Monarchist"])
    assert not fake.applied


def test_160_a_closed_window_is_reported_before_any_click():
    fake = FakeLobby()
    sc = RuleScanner(FakeOcr(lambda rect: []), fake, lambda: RECT, lambda t: None,
                     pause=lambda s: None)
    with pytest.raises(ScanError, match="footer"):
        sc.run(["Germany"], ["Fascist"])
    assert fake.log == []


def test_160_ocr_that_cannot_run_is_reported_with_its_reason():
    fake = FakeLobby()
    sc = RuleScanner(FakeOcr(lambda rect: [], why="no OCR language"), fake, lambda: RECT,
                     lambda t: None, pause=lambda s: None)
    with pytest.raises(ScanError, match="no OCR language"):
        sc.run(["Germany"], ["Fascist"])


def test_160_calibration_logs_what_it_read_and_clicks_nothing(tmp_path):
    fake = FakeLobby(open_sections=["AI Behavior"])
    dump = tmp_path / "lobby.json"
    sc, lines = scanner(fake, calibrate=True, dump=dump)
    assert sc.run(["Germany"], ["Fascist"]) == 0
    assert fake.log == []
    text = "\n".join(lines)
    assert "'Apply'" in text and "panel right edge 1850" in text
    assert "headers recognised: 'AI Behavior'" in text or "'AI Behavior'" in text
    assert dump.exists() and '"Apply"' in dump.read_text(encoding="utf-8")


def test_160_the_whole_lobby_path_opens_the_window_scans_then_ticks_the_box_and_starts():
    fake = FakeLobby()
    sc, _ = scanner(fake)
    steps = lobby.steps_for("GER_ai_behavior", "FASCIST", None, scan=True)
    assert [s.key for s in steps] == ["custom_rules", "historical_ai", "start"]
    lobby_scan.run_scan_path(sc, steps, ["Germany"], ["Fascist"], fake, lambda t: None,
                             pause=lambda s: None)
    labels = [c[2] for c in fake.clicks()]
    assert labels[0] == "Custom Game Rules button"
    assert labels[-2:] == ["Historical AI Focuses box (toggle; read first where it can be)", "START"]
    assert "Apply" in labels and fake.values["Germany"] == "Fascist"


def test_160_layout_overrides_come_from_the_lobby_points():
    layout = lobby_scan.layout_from({"scan_arrow_dx": 44, "scan_ai_section": ["ai rules"],
                                     "rule_row": [1, 2]})
    assert layout.arrow_dx == 44 and layout.ai_section == ("ai rules",)


def test_160_the_lobby_scan_flags_set_the_config():
    from hoi4_harness.cli import build_parser

    args = build_parser().parse_args(["play", "--campaign", "--choose-path", "--lobby-calibrate"])
    assert args.lobby_calibrate and not getattr(args, "lobby_scan", False)


# --- the Historical AI Focuses box is read before it is toggled (live 11-28) ---------------------


class BoxClicker:
    def __init__(self, ticked):
        self.ticked, self.clicked = ticked, []

    def in_front(self):
        return True

    def click(self, point, label):
        self.clicked.append(label)

    def box_ticked(self, point):
        return self.ticked


def _box_steps():
    return [s for s in lobby.steps_for("GER_ai_behavior", "FASCIST", None, scan=True)
            if s.key in ("historical_ai", "start")]


def test_160_an_unticked_historical_box_is_left_alone():
    """Live 11-28: after a relaunch the box came up unticked, and the blind toggle turned it on."""
    clicker, lines = BoxClicker(False), []
    lobby.run_steps(_box_steps(), clicker, lines.append, pause=lambda s: None)
    assert clicker.clicked == ["START"]
    assert any("already unticked; not clicked" in line for line in lines)
    assert any(line.startswith("lobby: click START at") for line in lines)   # every click is logged


def test_160_a_ticked_box_is_clicked_once_and_an_unreadable_one_as_before():
    for state, says in ((True, "ticked; clicking"), (None, "unreadable; clicking")):
        clicker, lines = BoxClicker(state), []
        lobby.run_steps(_box_steps(), clicker, lines.append, pause=lambda s: None)
        assert clicker.clicked[0].startswith("Historical AI Focuses box") and len(clicker.clicked) == 2
        assert any(says in line for line in lines)


def test_160_the_tick_is_told_from_the_empty_box_by_its_bright_pixels():
    Image = pytest.importorskip("PIL.Image")

    empty = Image.new("RGB", (26, 28), (18, 16, 15))
    ticked = empty.copy()
    for x in range(6, 20):                       # an orange stroke
        ticked.putpixel((x, 14), (230, 140, 40))
    assert lobby.box_is_ticked(ticked) and not lobby.box_is_ticked(empty)


def test_160_the_lobbys_custom_game_rules_button_is_not_taken_for_the_title():
    """Live 11-28: the button (same words, lower down) was read first and taken for the title,
    so the Germany row counted as outside the panel and its value read as None."""
    fake = FakeLobby()
    base = fake.lines
    fake.lines = lambda rect=None: [OcrLine("Custom Game Rules", 1689, 990, 174, 14)] + base(rect)
    sc, lines = scanner(fake, layout=ScanLayout(settle=0))
    sc.run(["Germany"], ["Fascist"])
    assert fake.values["Germany"] == "Fascist" and fake.applied
    assert any("now shows 'Fascist'" in line for line in lines)


def test_160_the_live_clicker_asks_for_the_focus_and_waits_instead_of_stopping(monkeypatch):
    """Live 11-29: an unattended start stopped at its first lobby click because another program's
    window was in front. With a take function the clicker asks (idle-gated) and waits."""
    from types import SimpleNamespace

    from hoi4_harness.adapters import window

    front = {"now": False}
    monkeypatch.setattr(window, "check_focus", lambda title: SimpleNamespace(focused=front["now"]))
    clock = [0.0]
    asked = []

    def take(title):
        asked.append(title)
        if len(asked) == 3:
            front["now"] = True
        return True

    def sleep(s):
        clock[0] += s

    clicker = lobby.LiveClicker.__new__(lobby.LiveClicker)
    clicker.window_title, clicker.take, clicker.wait_seconds = "Hearts of Iron IV", take, 600.0
    clicker._sleep, clicker._clock = sleep, lambda: clock[0]
    assert clicker.in_front() and len(asked) == 3

    front["now"] = False
    asked.clear()
    clicker.take = lambda title: asked.append(title)               # never gets it
    clicker.wait_seconds = 60.0
    assert clicker.in_front() is False and 1 < len(asked) < 5      # gives up after the wait

    clicker.take = None                                              # no take: the old behaviour
    assert clicker.in_front() is False


class ClosingList(FakeLobby):
    """After an option is chosen, the row's value is missing from the next ``blank`` reads:
    the list still closing over it (live 11-29: 'the row shows None' while it showed Fascist)."""

    def __init__(self, blank, **kwargs):
        super().__init__(**kwargs)
        self.blank, self.hidden = blank, 0

    def click(self, point, label):
        was_open = self.dropdown is not None
        super().click(point, label)
        if was_open:
            self.hidden = self.blank

    def lines(self, rect=None):
        out = super().lines(rect)
        if self.hidden:
            self.hidden -= 1
            out = [ln for ln in out if not (ln.text == self.values["Germany"] and ln.x == 1650)]
        return out


def test_160_a_value_missing_from_the_first_read_after_the_choice_is_read_again():
    fake = ClosingList(blank=1)
    sc, lines = scanner(fake)
    sc.run(["Germany"], ["Fascist"])
    assert fake.values["Germany"] == "Fascist" and fake.applied
    assert any("now shows 'Fascist'" in line for line in lines)


def test_160_a_value_that_never_shows_is_still_an_error_saying_what_was_read():
    fake = ClosingList(blank=99)
    sc, _ = scanner(fake)
    with pytest.raises(ScanError, match=r"in 4 reads.*row found: 'Germany'"):
        sc.run(["Germany"], ["Fascist"])
    assert not fake.applied


def test_160_the_check_after_choosing_never_takes_the_section_header_for_the_row():
    # Live 11-29: the labels were ["Germany", "GER_ai_behavior"]; the token matched the header
    # 'AI BEHAVIOR' at 0.83 and the check read the header's line ("row shows None").
    fake = FakeLobby()
    fake.sections[2] = ("AI BEHAVIOR", ["Germany", "Soviet Union", "Japan"])
    fake.open = {name for name, _ in fake.sections}
    sc, lines = scanner(fake)
    sc.run(["Germany", "GER_ai_behavior"], ["Fascist"])
    assert fake.values["Germany"] == "Fascist" and fake.applied
    assert any("Germany now shows 'Fascist'" in line for line in lines)
