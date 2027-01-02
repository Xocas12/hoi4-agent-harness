"""#1566: the raid warning's save read takes the newest save of this game, never a leftover.

U1459T: a llmb_fresh.hoi4 left over from another game (1945) was newer on disk than the running
1942 game's autosave, was read as the newest save, and gave GER five false raid alerts.
"""
import os
import time
from pathlib import Path

import pytest

from hoi4_harness import deskcmd, projects_raids, world


def _save(folder: Path, name: str, date: str, when: float) -> Path:
    path = folder / name
    path.write_bytes(b'HOI4txt\r\ndate="' + date.encode() + b'"\r\ncountries={\r\n}\r\n'
                     b'checksum="abc"')
    os.utime(path, (when, when))
    return path


@pytest.fixture
def fed(monkeypatch):
    """Which saves reached the raid feed, and one alert for each (as the leftover gave)."""
    seen = []

    def feed(text, tag, index=None):
        day = projects_raids.save_date(text)
        seen.append(day)
        return [{"kind": "raid_detected", "date": day}]

    monkeypatch.setattr(projects_raids, "feed_save", feed)
    monkeypatch.setattr(world, "CAMPAIGN", None)
    return seen


def _route(folder: Path):
    return deskcmd.RaidRoute("GER", lambda o, r=None: None, lambda: None, folder / "autosave.hoi4",
                             lambda: {"GER": 5}, None, unproven=True)


def test_1566_a_1945_save_beside_a_1942_game_gives_no_alerts(tmp_path, fed):
    now = time.time()
    _save(tmp_path, "autosave.hoi4", "1942.5.1.12", now - 60)
    _save(tmp_path, "llmb_fresh.hoi4", "1945.7.10.12", now)        # newer on disk, another game
    alerts, note = _route(tmp_path).read_saves("1942-05-01")
    assert fed == ["1942-05-01"], fed
    assert all(a["date"] == "1942-05-01" for a in alerts)
    assert "llmb_fresh.hoi4 is not read" in note and "1945-07-10" in note, note


def test_1566_the_skip_is_logged_once_with_its_reason(tmp_path, fed):
    now = time.time()
    _save(tmp_path, "autosave.hoi4", "1942.5.1.12", now - 60)
    _save(tmp_path, "llmb_fresh.hoi4", "1945.7.10.12", now)
    route = _route(tmp_path)
    _, first = route.read_saves("1942-05-01")
    _, second = route.read_saves("1942-05-01")
    assert first.count("llmb_fresh.hoi4 is not read") == 1
    assert "the game is at 1942-05-01" in first
    assert "llmb_fresh" not in second


def test_1566_a_save_from_before_this_session_is_not_read(tmp_path, fed, monkeypatch):
    """A save written before the session began is this game's only if the game was loaded
    from it (world.fits)."""
    now = time.time()

    class Campaign:
        started = now - 30
        start_save = None

        @staticmethod
        def loaded():
            return "1942-03-24"

        @staticmethod
        def start_slack():
            return 2

    monkeypatch.setattr(world, "CAMPAIGN", Campaign())
    _save(tmp_path, "llmb_fresh.hoi4", "1942.5.1.12", now - 3600)   # of the right date, old file
    alerts, note = _route(tmp_path).read_saves("1942-05-01")
    assert fed == [] and alerts == []
    assert "written before this session" in note, note


def test_1566_the_games_own_newest_save_is_still_read(tmp_path, fed):
    now = time.time()
    _save(tmp_path, "autosave.hoi4", "1942.5.1.12", now)
    alerts, note = _route(tmp_path).read_saves("1942-05-01")
    assert fed == ["1942-05-01"] and len(alerts) == 1
    assert "is not read" not in note
