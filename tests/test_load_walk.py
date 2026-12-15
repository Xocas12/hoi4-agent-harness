"""The load walk reads the window: Single Player, Load, the save by name, the Load button, then
START only once the lobby header names the save and a country is selected; done when the game
runs. Live 11-29 the fixed walk clicked START while the save was still loading."""

from __future__ import annotations

import pytest

from hoi4_harness.adapters.ocr import OcrLine, OcrPage
from hoi4_harness.campaign.load_walk import LoadWalker
from hoi4_harness.campaign.new_game import NewGameError

RECT = (0, 0, 1920, 1080)


def page(*rows):
    return OcrPage(tuple(OcrLine(t, x, y, 100, 20) for t, x, y in rows), RECT)


MAIN = page(("Single Player", 900, 220), ("Multiplayer", 900, 270))
SP = page(("Continue", 900, 330), ("New Game", 900, 380), ("Load", 900, 430), ("Back", 900, 580))
LIST = page(("Gathering Storm", 900, 50), ("No Country Selected", 1600, 40), ("Local", 100, 390),
            ("BENCH_5pr-1936-civit-war", 100, 450), ("SPR 1937 03 22 04", 100, 520),
            ("Back to Menu", 100, 1020), ("Load", 300, 1020), ("START", 1740, 1020))
LOADING = LIST
READY = page(("BENCH", 820, 50), ("SPR-1936-CIVIL-WAR.H01t1", 900, 50), ("Spain", 1650, 40),
             ("Back to Menu", 100, 1020), ("Load", 300, 1020), ("START", 1740, 1020))
GAME = page(("1936", 900, 20), ("Spain", 50, 20))


class _Ocr:
    def __init__(self, pages):
        self.pages = list(pages)

    def available(self):
        return ""

    def read(self, rect):
        return self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]


class _Clicker:
    def __init__(self):
        self.clicks = []

    def in_front(self):
        return True

    def click(self, point, what):
        self.clicks.append(what)


def walk(pages, **kw):
    clicker = _Clicker()
    w = LoadWalker(_Ocr(pages), clicker, lambda: RECT, lambda _t: None,
                   save="BENCH_spr-1936-civil-war.hoi4", pause=lambda _s: None, **kw)
    return w, clicker


def test_the_whole_walk_waits_for_the_named_header_before_start():
    w, clicker = walk([MAIN, SP, LIST, LIST, LOADING, LOADING, READY, READY, GAME])
    assert w.run() == 5
    assert clicker.clicks == ["Single Player", "Load", "the save", "the Load button", "START"]


def test_start_is_never_clicked_before_the_header_names_the_save():
    w, clicker = walk([MAIN, SP, LIST, LIST] + [LOADING] * 3, load_wait=10)
    with pytest.raises(NewGameError, match="waited 10s on the 'lobby' screen"):
        w.run()
    assert "START" not in clicker.clicks


def test_back_on_the_main_menu_after_start_is_an_error_not_a_loop():
    w, clicker = walk([READY, MAIN], load_wait=10)
    with pytest.raises(NewGameError, match="'main' screen"):
        w.run()
    assert clicker.clicks == ["START"]


class _Counting(_Ocr):
    def __init__(self, pages):
        super().__init__(pages)
        self.reads = 0

    def read(self, rect):
        self.reads += 1
        return super().read(rect)


def test_nothing_is_read_while_another_window_is_in_front():
    """Live 11-29: an editor came forward during the load; the walk OCR'd the editor."""
    ocr = _Counting([MAIN, SP, LIST, LIST, LOADING, READY, GAME])
    clicker = _Clicker()
    # the editor comes forward once the Load button is clicked, while the save loads
    clicker.in_front = lambda: len(clicker.clicks) < 4
    w = LoadWalker(ocr, clicker, lambda: RECT, lambda _t: None,
                   save="BENCH_spr-1936-civil-war.hoi4", pause=lambda _s: None)
    with pytest.raises(NewGameError, match="left the front after 4 clicks"):
        w.run()
    assert ocr.reads == 4
    assert "START" not in clicker.clicks


def test_a_save_missing_from_the_list_stops_the_walk():
    other = page(("Local", 100, 390), ("SPR_1937_03_22_04", 100, 520), ("Back to Menu", 100, 1020),
                 ("Load", 300, 1020), ("START", 1740, 1020))
    w, _ = walk([other])
    with pytest.raises(NewGameError, match="not in the load list"):
        w.run()


def test_a_header_with_a_misread_letter_still_names_the_save():
    # live 12-15: 'BENCH SPR-' / '1936-WIN-HISSIONS' for BENCH_spr-1936-win-missions: START was never
    # clicked and the walk timed out on the lobby
    w = LoadWalker(_Ocr([MAIN]), _Clicker(), lambda: RECT, lambda _t: None,
                   save="BENCH_spr-1936-win-missions.hoi4", pause=lambda _s: None)
    header = page(("BENCH SPR-", 820, 50), ("1936-WIN-HISSIONS", 900, 50), ("Spain", 1650, 40),
                  ("Back to Menu", 100, 1020), ("Load", 300, 1020), ("START", 1740, 1020))
    assert w.screen(header) == "ready"
    other = page(("BENCH SPR-", 820, 50), ("1939-GER-POLAND", 900, 50), ("Spain", 1650, 40),
                 ("Back to Menu", 100, 1020), ("Load", 300, 1020), ("START", 1740, 1020))
    assert w.screen(other) == "lobby"
