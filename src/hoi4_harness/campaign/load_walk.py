"""From the main menu to a loaded save, running, by reading the window (the benchmark, the night
runner and the memory guard's restart).

The fixed-point walk (restart.MENU_STEPS) judged each step by game.log. Live 11-29 that failed
twice in a row: loading a save writes nothing to game.log, a timestamp touch read as "loaded",
and START was clicked while the save was still loading; the game ended back on the main menu
and the campaign timed out waiting for its first line. This walk reads the screen instead:

    main menu  --Single Player-->  Continue / New Game / Load  --Load-->
    the load lobby (Local / Cloud list, Back to Menu, Load, START)
      --the save's name in the list, then the Load button-->
    the lobby with the save's name in the header and a country selected  --START-->
    the game (START is gone)

Each click is on the text it is looking for, behind the clicker's window-in-front check. The
lobby header shows the save's file name (``BENCH_SPR-1936-CIVIL-WAR.HOI4``, seen live), which is
how the walk knows the load finished.
"""

from __future__ import annotations

import difflib
import time
from collections.abc import Callable

from ..adapters.ocr import OcrLine, OcrPage
from .lobby_scan import _same, norm
from .new_game import MATCH, NewGameError, NewGameWalker


class LoadWalker(NewGameWalker):
    def __init__(self, ocr, clicker, window_rect: Callable[[], tuple[int, int, int, int] | None],
                 log: Callable[[str], None], *, save: str, pause: Callable[[float], None] = time.sleep,
                 settle: float = 3.0, load_wait: float = 240.0, max_steps: int = 10):
        super().__init__(ocr, clicker, window_rect, log, tag="", pause=pause, settle=settle,
                         load_wait=load_wait, max_steps=max_steps)
        self.save = norm(save.rsplit(".", 1)[0])
        self._chosen = False
        self._loading = False
        self._started = False

    def _named(self, page: OcrPage) -> list[OcrLine]:
        """Lines that name the save. OCR misreads letters (live 11-29: "BENCH_5pr-1936-civit-war"
        for BENCH_spr-1936-civil-war), so a close match counts, not only the exact name."""
        out = []
        for ln in page.lines:
            text = norm(ln.text)
            if not self.save or not text:
                continue
            if self.save in text or difflib.SequenceMatcher(None, self.save, text).ratio() >= 0.8:
                out.append(ln)
        return out

    def _in_header(self, page: OcrPage) -> bool:
        """The lobby header names the save. OCR splits it (live 11-29: 'BENCH' and
        'SPR-1936-CIVIL-WAR.H01t1' on two lines), so the header's lines are read as one."""
        top = page.rect[1] + (page.rect[3] or 1080) * 0.12
        if any(ln.y < top for ln in self._named(page)):
            return True
        joined = "".join(norm(ln.text).replace(" ", "") for ln in page.lines if ln.y < top)
        want = self.save.replace(" ", "")
        if not want:
            return False
        if want in joined:
            return True
        # OCR misreads letters in the joined header too (live 12-15: '1936-WIN-HISSIONS' for
        # ...-missions, so START was never clicked): the closest window of the save's length counts
        # when it is a close match
        n = len(want)
        return any(difflib.SequenceMatcher(None, want, joined[i:i + n]).ratio() >= 0.85
                   for i in range(0, max(len(joined) - n, 0) + 1))

    def screen(self, page: OcrPage) -> str:
        has = lambda text: bool(self._find(page, text))  # noqa: E731
        if has("START") and (has("Back to Menu") or has("Custom Game Rules")):
            if self._in_header(page) and not has("No Country Selected"):
                return "ready"
            return "lobby"
        if has("New Game") and has("Load"):
            return "single_player"
        if has("Single Player"):
            return "main"
        return "in_game" if self._started else "unknown"

    def run(self) -> int:
        if not self.clicker.in_front():
            raise NewGameError("the game window is not in front; nothing was clicked")
        waited = 0.0
        while self.clicks <= self.max_steps:
            # The read captures the window's rectangle of the SCREEN. Live 11-29 a person brought
            # an editor forward while the save loaded; the walk read the editor for 240 s, called
            # it an unknown screen and gave up. So: the game in front before every read (the real
            # clicker waits for the keyboard to go idle and brings it back; that wait is not load
            # time), and nothing is read while another window is in front.
            if not self.clicker.in_front():
                raise NewGameError(f"the game window left the front after {self.clicks} clicks and "
                                   "could not be brought back; nothing else was read or clicked")
            page = self.read()
            where = self.screen(page)
            if where == "in_game":
                self.log(f"load: the game is running ({self.clicks} clicks)")
                return self.clicks
            if where == "ready" and not self._started:
                self.click(self._lowest(page, "START"), "START")
                self._started, waited = True, 0.0
                continue
            if where == "main" and not self._started:
                self.click(self._lowest(page, "Single Player"), "Single Player")
                continue
            if where == "single_player" and not self._started:
                loads = [ln for ln in self._find(page, "Load") if not _same(ln.text, "Load Game", MATCH)]
                self.click(min(loads, key=lambda ln: ln.y), "Load")
                continue
            if where == "lobby" and not self._loading:
                named = [ln for ln in self._named(page) if not self._in_header_line(page, ln)]
                if not named:
                    raise NewGameError(f"the save '{self.save}' is not in the load list (read: "
                                       f"{[ln.text for ln in page.lines][:30]})")
                if not self._chosen:
                    self.click(min(named, key=lambda ln: ln.y), "the save")
                    self._chosen = True
                    continue
                self.click(self._lowest(page, "Load"), "the Load button")
                self._loading, waited = True, 0.0
                continue
            # Something is building or loading: the menu drawing, the lobby, the save, the game.
            if waited >= self.load_wait:
                read = [ln.text for ln in page.lines][:20]
                raise NewGameError(f"waited {self.load_wait:.0f}s on the '{where}' screen; stopped "
                                   f"after {self.clicks} clicks (read: {read})")
            self.pause(self.load_wait_step)
            waited += self.load_wait_step
        raise NewGameError(f"the save was not running after {self.max_steps} clicks")

    def _in_header_line(self, page: OcrPage, line: OcrLine) -> bool:
        return line.y < page.rect[1] + (page.rect[3] or 1080) * 0.12
