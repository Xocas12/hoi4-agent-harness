"""From the main menu to the new-game lobby with the country selected, by reading the window.

The lobby step (lobby.py, lobby_scan.py) needs the game already at the lobby: the screen with
Custom Game Rules, Historical AI Focuses and START, the country chosen. Until this module a
person clicked there by hand; live 11-29 a campaign started before the game reached it, and its
first click landed on the main menu. With ``campaign_new_game`` the harness walks there itself:

    main menu  --Single Player-->  Continue / New Game / Load  --New Game-->
    Select Scenario (1936 is preselected)  --Select Scenario-->
    Select Country (the majors by name under their portraits)  --<name>, Select Country-->
    the lobby

Each step reads the window with OCR and clicks the text it is looking for, not a fixed point:
the rows move (the menu has a Continue row only when there are saves). Every click is behind
the window-in-front check of the clicker. A screen it does not recognise, or a click that
changes nothing, stops the walk with what it read. Only the majors can be picked, because only
they are named on that screen (the others are flags); for any other country the walk stops at
Select Country and says to pick it by hand.

Seen live 2026-11-29 (1920x1080, 1.20): Single Player (960, 226); New Game (960, 388) under a
Continue row; Select Scenario button (1142, 812) under a title of the same words at (960, 248);
Select Country button (1064, 958) under a title of the same words; German Reich (1244, 466)
under its portrait, preselected as the last country played.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from ..adapters.ocr import OcrLine, OcrPage, OcrUnavailable
from .lobby import LobbyError
from .lobby_scan import _same, norm

#: The names the Select Country screen shows under the majors' portraits (1936 and 1939).
MAJOR_NAMES = {
    "FRA": "France", "USA": "United States", "ENG": "United Kingdom", "ITA": "Italy",
    "JAP": "Japanese Empire", "GER": "German Reich", "SOV": "Soviet Union",
}
MATCH = 0.8


class NewGameError(LobbyError):
    """The walk could not reach the lobby; the message says where it stopped and what it read."""


class NewGameWalker:
    def __init__(self, ocr, clicker, window_rect: Callable[[], tuple[int, int, int, int] | None],
                 log: Callable[[str], None], *, tag: str, label: str | None = None,
                 pause: Callable[[float], None] = time.sleep, settle: float = 4.0,
                 load_wait: float = 120.0, max_steps: int = 12, stale_reads: int = 3):
        self.ocr, self.clicker, self.window_rect, self.log = ocr, clicker, window_rect, log
        self.tag = (tag or "").upper()
        self.label = label or MAJOR_NAMES.get(self.tag)
        self.pause, self.settle, self.load_wait, self.max_steps = pause, settle, load_wait, max_steps
        self.stale_reads = stale_reads
        self.clicks = 0
        self._picked = False
        self._confirmed = False

    # --- reading ------------------------------------------------------------------------

    def read(self) -> OcrPage:
        rect = self.window_rect()
        if not rect or rect[2] <= 0 or rect[3] <= 0:
            raise NewGameError("the game window's rectangle cannot be read; nothing was clicked")
        why = self.ocr.available()
        if why:
            raise NewGameError(f"the new-game walk reads the window with OCR, which cannot run: {why}")
        try:
            return self.ocr.read(rect)
        except OcrUnavailable as exc:
            raise NewGameError(f"OCR failed reading the window: {exc}") from exc

    @staticmethod
    def _find(page: OcrPage, text: str) -> list[OcrLine]:
        return [ln for ln in page.lines if _same(ln.text, text, MATCH)]

    def screen(self, page: OcrPage) -> str:
        """Which screen this is: lobby, country, scenario, single_player, main or unknown."""
        has = lambda text: bool(self._find(page, text))  # noqa: E731
        if has("Custom Game Rules") and has("START"):
            return "lobby"
        if has("Select Country"):
            return "country"
        if has("Select Scenario"):
            return "scenario"
        if has("New Game"):
            return "single_player"
        if has("Single Player"):
            return "main"
        return "unknown"

    # --- acting -------------------------------------------------------------------------

    def click(self, line: OcrLine, what: str) -> None:
        if not self.clicker.in_front():
            raise NewGameError(f"the game window is not in front before '{what}'; stopped after "
                               f"{self.clicks} clicks, nothing more was clicked")
        self.log(f"new game: click {what} at {line.centre}")
        self.clicker.click(line.centre, what)
        self.clicks += 1
        self.pause(self.settle)

    def _lowest(self, page: OcrPage, text: str) -> OcrLine:
        # The button, not the window title of the same words above it.
        return max(self._find(page, text), key=lambda ln: ln.y)

    def step(self, page: OcrPage, where: str) -> None:
        if where == "main":
            self.click(self._lowest(page, "Single Player"), "Single Player")
        elif where == "single_player":
            self.click(self._lowest(page, "New Game"), "New Game")
        elif where == "scenario":
            self.click(self._lowest(page, "Select Scenario"), "Select Scenario")
        elif where == "country":
            if not self._picked:
                if not self.label:
                    raise NewGameError(
                        f"{self.tag} is not one of the majors named on the Select Country screen "
                        f"({', '.join(MAJOR_NAMES)}): pick it there by hand, or give its name as "
                        "campaign_new_game_label")
                names = [ln for ln in self._find(page, self.label)
                         if not _same(ln.text, "Select Country", MATCH)]
                if not names:
                    raise NewGameError(f"'{self.label}' is not on the Select Country screen "
                                       f"(read: {[ln.text for ln in page.lines][:30]})")
                # The name under the portrait is the topmost; the panel lower down repeats it.
                self.click(min(names, key=lambda ln: ln.y), self.label)
                self._picked = True
                return
            self.click(self._lowest(page, "Select Country"), "Select Country")
            self._confirmed = True
        else:
            raise NewGameError(f"the window shows no screen the walk knows (read: "
                               f"{[ln.text for ln in page.lines][:30]})")

    @property
    def load_wait_step(self) -> float:
        return min(self.load_wait, 20.0)

    def run(self) -> int:
        """Walk to the lobby. Returns the clicks made (0 when it was already there)."""
        if not self.clicker.in_front():
            raise NewGameError("the game window is not in front; nothing was clicked")
        last, waited, stale = None, 0.0, 0
        while self.clicks < self.max_steps:
            page = self.read()
            where = self.screen(page)
            if where == "lobby":
                return self._at_lobby(page)
            loading = (
                (where == "unknown" and last is None)          # the menu is still drawing
                or (where == "scenario" and last == "scenario")
                or (where == "country" and self._confirmed)
            )
            if loading:
                # The next screen takes a while to build (the country screen ~20 s live).
                if waited >= self.load_wait:
                    raise NewGameError(f"waited {self.load_wait:.0f}s on the '{where}' screen for "
                                       f"the next one; stopped after {self.clicks} clicks (read: "
                                       f"{[ln.text for ln in page.lines][:20]})")
                self.pause(self.load_wait_step)
                waited += self.load_wait_step
                continue
            waited = 0.0
            if where == last and where != "country":
                # The next screen may draw a moment after the click: look again before calling
                # the click dead, and never click the same button twice.
                stale += 1
                if stale > self.stale_reads:
                    raise NewGameError(f"a click on the '{where}' screen changed nothing; "
                                       f"stopped after {self.clicks} clicks")
                self.pause(self.settle)
                continue
            stale = 0
            self.step(page, where)
            last = where
        raise NewGameError(f"the lobby was not reached in {self.max_steps} clicks")

    def _at_lobby(self, page: OcrPage) -> int:
        if self.label and not self._find(page, self.label):
            raise NewGameError(f"the lobby is open but '{self.label}' is not the country shown "
                               f"(read: {[norm(ln.text) for ln in page.lines][:20]}); pick it by "
                               "hand")
        self.log(f"new game: at the lobby with {self.label or self.tag} after {self.clicks} clicks")
        return self.clicks
