"""campaign/new_game.py: from the main menu to the lobby by reading the window.

The fake is the screens seen live on 2026-11-29 (1920x1080, 1.20), as OCR lines at the points
measured there; a click on a line moves to the next screen. Live: Single Player (960, 226),
New Game (960, 388) under a Continue row, Select Scenario (1142, 812) under its title,
German Reich under its portrait, Select Country (1064, 958) under its title."""

from __future__ import annotations

import pytest

from hoi4_harness.adapters.ocr import FakeOcr, OcrLine
from hoi4_harness.campaign.new_game import NewGameError, NewGameWalker


def L(text, x, y):  # noqa: N802 - a line at its centre
    return OcrLine(text, x - 5 * len(text), y - 8, 10 * len(text), 16)


SCREENS = {
    "loading": [],
    "main": [L("SINGLE PLAYER", 960, 226), L("MULTIPLAYER", 960, 276), L("QUIT", 960, 578)],
    "single": [L("CONTINUE", 960, 338), L("NEW GAME", 960, 388), L("LOAD", 960, 438),
               L("BACK", 960, 588)],
    "scenario": [L("Select Scenario", 960, 248), L("1 January, 1936", 796, 484),
                 L("Back", 772, 812), L("Select Scenario", 1142, 812)],
    "country": [L("Select Country", 960, 124), L("France", 306, 466), L("German Reich", 1244, 466),
                L("Soviet Union", 1430, 466), L("German Reich", 960, 664),
                L("Back", 852, 958), L("Select Country", 1064, 958)],
    "lobby": [L("German Reich", 1660, 44), L("Custom Game Rules", 1776, 764),
              L("Historical AI Focuses", 1290, 929), L("START", 1742, 1028)],
}


class FakeGame:
    def __init__(self, start="main", loads=0, picked="France"):
        self.at, self.loads, self.picked = start, loads, picked
        self.clicks, self.front = [], True
        self.pending: str | None = None

    def lines(self, rect=None):
        if self.pending is not None:            # the next screen still building
            if self.loads:
                self.loads -= 1
                return SCREENS[self.at]
            self.at, self.pending = self.pending, None
        return SCREENS[self.at]

    def in_front(self):
        return self.front

    def click(self, point, label):
        self.clicks.append((point, label))
        hit = next((ln.text for ln in SCREENS[self.at] if abs(ln.centre[0] - point[0]) < 40
                    and abs(ln.centre[1] - point[1]) < 12), None)
        nxt = {("main", "SINGLE PLAYER"): "single", ("single", "NEW GAME"): "scenario",
               ("scenario", "Select Scenario"): "country", ("country", "Select Country"): "lobby"}
        if self.at == "country" and hit == "German Reich":
            self.picked = "German Reich"
            return
        target = nxt.get((self.at, hit))
        if target == "country" and point[1] < 500:
            target = None                       # the title, not the button
        if target == "lobby" and self.picked != "German Reich":
            SCREENS["lobby"][0] = L(self.picked, 1660, 44)
        if target:
            self.pending = target


def walker(game, tag="GER", **kw):
    log = []
    w = NewGameWalker(FakeOcr(game.lines), game, lambda: (0, 0, 1920, 1080), log.append,
                      tag=tag, pause=lambda s: None, **kw)
    return w, log


def test_the_walk_clicks_the_buttons_by_their_text_and_reaches_the_lobby():
    game = FakeGame(loads=2)
    w, log = walker(game)
    assert w.run() == 5
    assert [label for _, label in game.clicks] == [
        "Single Player", "New Game", "Select Scenario", "German Reich", "Select Country"]
    points = [p for p, _ in game.clicks]
    assert points[2] == (1142, 812)          # the button, not the title of the same words
    assert points[3] == (1244, 466)          # the name under the portrait, not the panel's
    assert points[4] == (1064, 958)
    assert "new game: at the lobby with German Reich after 5 clicks" in log


def test_already_at_the_lobby_nothing_is_clicked():
    game = FakeGame(start="lobby")
    w, _ = walker(game)
    assert w.run() == 0 and game.clicks == []


def test_the_menu_still_drawing_is_waited_for():
    game = FakeGame(start="loading")
    game.pending, game.loads = "main", 3
    w, _ = walker(game)
    assert w.run() == 5


def test_a_country_not_named_on_the_screen_stops_at_select_country():
    game = FakeGame()
    w, _ = walker(game, tag="SWE")
    with pytest.raises(NewGameError, match="pick it there by hand"):
        w.run()
    assert [label for _, label in game.clicks] == ["Single Player", "New Game", "Select Scenario"]


def test_a_label_given_for_another_country_is_used():
    game = FakeGame()
    w, _ = walker(game, tag="SOV", label="Soviet Union")
    with pytest.raises(NewGameError, match="'Soviet Union' is not the country shown"):
        w.run()     # the fake only switches to German Reich; the lobby check catches it
    assert ("Soviet Union" in [label for _, label in game.clicks])


def test_every_click_is_behind_the_window_check():
    game = FakeGame()
    game.front = False
    w, _ = walker(game)
    with pytest.raises(NewGameError, match="not in front"):
        w.run()
    assert game.clicks == []


def test_a_screen_it_does_not_know_stops_with_what_it_read():
    game = FakeGame(start="loading")
    w, _ = walker(game, load_wait=40)
    with pytest.raises(NewGameError, match="waited 40s"):
        w.run()
    assert game.clicks == []


def test_a_click_that_changes_nothing_stops_the_walk():
    game = FakeGame()
    game.click = lambda point, label: game.clicks.append((point, label))   # dead buttons
    w, _ = walker(game)
    with pytest.raises(NewGameError, match="changed nothing"):
        w.run()
    assert len(game.clicks) == 1
