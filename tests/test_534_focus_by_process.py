"""#534: the focus check names the game's window by its process, not by its title alone: a
browser tab on this repo carries "Hearts of Iron IV" in its title and passed."""

from __future__ import annotations

import sys

import pytest

from hoi4_harness.adapters import window

TITLE = "Hearts of Iron IV"


def _front(monkeypatch, title, image):
    monkeypatch.setattr(window, "active_window_title", lambda: title)
    monkeypatch.setattr(window, "foreground_image", lambda: image)


def test_534_another_process_with_the_games_name_in_its_title_is_not_focused(monkeypatch):
    _front(monkeypatch, "Issue #534 Hearts of Iron IV - Xocas12/hoi4-agent-harness - Google Chrome",
           "chrome.exe")
    got = window.check_focus(TITLE)
    assert not got.focused and "chrome.exe" in got.reason and "not of the game" in got.reason


def test_534_the_games_own_window_passes(monkeypatch):
    _front(monkeypatch, "Hearts of Iron IV (DirectX 11)", "hoi4.exe")
    assert window.check_focus(TITLE).focused


def test_534_an_unknown_process_falls_back_to_the_title(monkeypatch):
    # where the process cannot be read (another platform, a protected process) the title decides
    _front(monkeypatch, "Hearts of Iron IV (DirectX 11)", None)
    assert window.check_focus(TITLE).focused
    _front(monkeypatch, "Notepad", None)
    assert not window.check_focus(TITLE).focused


@pytest.mark.skipif(sys.platform != "win32", reason="reads the real foreground window")
def test_534_the_foreground_image_is_read_without_error():
    image = window.foreground_image()
    assert image is None or (image == image.lower() and "\\" not in image)
