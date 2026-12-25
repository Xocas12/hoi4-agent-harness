"""#558: the world watch never read the save rehearsal 9 was loaded from.

The save was dated 1939-08-15 and game.log's first date of the load was 1939-08-16. ``world.fits``
took a save written before the session only when its date was the load day exactly, so the first
save any reader took was the 1939-09-01 autosave: no world tree, no screens, no focus picture for
two weeks. Now a save written before the session fits when it is dated the load day or up to
RELOAD_SLACK_DAYS (2) before it, and only against the last load of this session's log: a save
of a timeline that was left, or dated after the load, never fits.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest

from hoi4_harness import decisions
from hoi4_harness import world as W
from hoi4_harness import world_public as P
from test_1218_stale_save_campaign import game, save_of, tree  # noqa: F401 - the fixture
from test_world_file import log_lines

START = Path(__file__).parent / "fixtures" / "r9_start" / "ger_focus_1939_8_15.hoi4"
RHINE = "GER_remilitarize_the_rhineland"


def age(path: Path, seconds_ago: float) -> None:
    then = time.time() - seconds_ago
    os.utime(path, (then, then))


def r9_line(day: str) -> str:
    y, m, d = day.split("-")
    return f"[10:00:00][{int(y)}.{int(m)}.{int(d)}.24]: LLMB|v5|state|tag=GER\n"


@pytest.fixture
def r9(tmp_path):
    """Rehearsal 9's shape: the start save (dated 1939-08-15) written days before the session,
    and a log whose first date of the load is 1939-08-16."""
    saves = tmp_path / "save games"
    saves.mkdir()
    start = saves / "TEST_FAIL_AUS_seyss_inquart_not_hired_1939_8_15.hoi4"
    shutil.copy(START, start)
    age(start, 3 * 86400)
    log = tmp_path / "game.log"
    log.write_text(r9_line("1939-08-16"), encoding="utf-8")
    campaign = W.begin_campaign(log, started=time.time() - 60)
    return {"saves": saves, "start": start, "log": log, "campaign": campaign}


def write_save(path: Path, day: str, days_ago: float | None = 3) -> Path:
    """A minimal text save dated ``day`` (YYYY.M.D), written ``days_ago`` before now (None: now)."""
    path.write_text(f'HOI4txt\ndate="{day}.12"\ncountries={{\n\tGER={{\n\t}}\n}}\n', encoding="utf-8")
    if days_ago is not None:
        age(path, days_ago * 86400)
    return path


# --- the rule ------------------------------------------------------------------------------------


def test_558_a_start_save_a_day_before_the_logs_load_day_fits_this_session(r9):
    assert r9["campaign"].loaded() == "1939-08-16"
    mtime = r9["start"].stat().st_mtime
    assert W.fits("1939-08-15", mtime, "1939-08-16", r9["campaign"])
    assert W.fits("1939-08-14", mtime, "1939-08-16", r9["campaign"])   # two days: the slack
    assert W.fits("1939-08-16", mtime, "1939-08-16", r9["campaign"])   # the load day itself


def test_558_every_save_reader_takes_the_start_save_in_the_rehearsal_9_shape(r9):
    assert W.newest_save(r9["saves"], "1939-08-16") == r9["start"]
    assert W.newest_save(r9["saves"], None) == r9["start"]
    assert P.newest_save(r9["saves"], "1939-08-16") == r9["start"]
    assert W.newest_save(r9["saves"], "1939-08-20", "HAI") == r9["start"]


def test_558_the_world_tree_is_built_from_the_start_save_dated_the_day_before_the_load(game):  # noqa: F811
    W.begin_campaign(game["log"], started=time.time() - 60)
    game["stale"].write_text(save_of("1936.3.1.12"), encoding="utf-8")
    age(game["stale"], 3 * 86400)                # the save the person loaded, from an earlier day
    game["log"].write_text(log_lines(day="1936.03.02") + log_lines(day="1936.03.05"),
                           encoding="utf-8")
    assert W.CAMPAIGN.loaded() == "1936-03-02"
    src = tree(game).read()
    assert src.save_date == "1936-03-01" and src.public is not None and src.world is not None


# --- negative controls: what must never fit -------------------------------------------------------


def test_558_a_save_three_days_before_the_load_or_after_it_does_not_fit(r9):
    mtime = r9["start"].stat().st_mtime
    assert not W.fits("1939-08-13", mtime, "1939-08-16", r9["campaign"])
    assert not W.fits("1939-08-17", mtime, "1939-08-20", r9["campaign"])
    assert not W.fits(None, mtime, "1939-08-16", r9["campaign"])
    r9["start"].unlink()
    write_save(r9["saves"] / "older.hoi4", "1939.8.13")
    write_save(r9["saves"] / "after.hoi4", "1939.8.17")
    assert W.newest_save(r9["saves"], "1939-08-20") is None


def test_558_before_the_log_has_a_line_of_this_session_no_old_save_fits(tmp_path):
    saves = tmp_path / "save games"
    saves.mkdir()
    start = saves / "start.hoi4"
    shutil.copy(START, start)
    age(start, 3 * 86400)
    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")
    W.begin_campaign(log, started=time.time() - 60)
    assert W.newest_save(saves, None) is None
    assert W.newest_save(saves, "1939-08-16") is None


def test_558_after_a_load_the_start_save_of_the_left_timeline_no_longer_fits(r9):
    # the game ran on, then the person loaded another save: the slack is for the load the session
    # started from only, so the 1939-08-15 start save is the left timeline's, even one day off
    with r9["log"].open("a", encoding="utf-8") as fh:
        fh.write(r9_line("1939-09-10"))
        fh.write(r9_line("1939-08-17"))
    assert r9["campaign"].loaded() == "1939-08-17" and r9["campaign"].start_slack() == 0
    assert not W.fits("1939-08-15", r9["start"].stat().st_mtime, "1939-08-17", r9["campaign"])
    assert W.newest_save(r9["saves"], "1939-08-17") is None
    with r9["log"].open("a", encoding="utf-8") as fh:
        fh.write(r9_line("1939-09-20"))
        fh.write(r9_line("1940-01-05"))
        fh.write(r9_line("1939-08-15"))           # loaded on its own day: the exact-day rule
    assert W.newest_save(r9["saves"], "1939-08-15") == r9["start"]


def test_558_a_load_of_a_save_the_readers_cannot_see_does_not_bring_back_the_start_save(r9):
    # the save loaded later is binary (no reader takes it) and dated 08-16; the start save of the
    # timeline that was left (08-15, text) must not stand in for it
    binary = r9["saves"] / "other.hoi4"
    binary.write_bytes(b"HOI4bin\x00\x01")
    age(binary, 2 * 86400)
    with r9["log"].open("a", encoding="utf-8") as fh:
        fh.write(r9_line("1939-09-10"))
        fh.write(r9_line("1939-08-17"))
    assert W.newest_save(r9["saves"], "1939-08-17") is None
    assert P.newest_save(r9["saves"], "1939-08-17") is None


def test_558_of_two_old_saves_in_the_window_the_one_dated_the_nearest_the_load_is_taken(r9):
    # an older timeline's save two days before the load, written after the real start save:
    # the start save (one day before) is the one the world readers take
    other = write_save(r9["saves"] / "autosave.hoi4", "1939.8.14", days_ago=1)
    assert other.stat().st_mtime > r9["start"].stat().st_mtime
    assert W.newest_save(r9["saves"], "1939-08-16") == r9["start"]


def test_558_a_save_this_session_wrote_comes_before_the_start_save(r9):
    fresh = write_save(r9["saves"] / "autosave.hoi4", "1939.9.1", days_ago=None)
    assert W.newest_save(r9["saves"], "1939-09-01") == fresh


def test_558_the_focus_desk_reads_the_start_save_by_the_same_rule(r9):
    assert not hasattr(decisions, "LOAD_SLACK_DAYS")   # one rule: world.started_from
    for day, found in (("1939-08-15", True), ("1939-08-16", True), ("1939-08-17", True),
                       ("1939-08-18", False), ("1939-08-14", False)):
        state = decisions.GameFocus("GER", None, r9["saves"], lambda d=day: d)
        assert (state() is not None) is found, day
        assert W.started_from("1939-08-15", day) is found, day


def test_558_after_a_later_load_the_focus_desk_does_not_take_the_left_timelines_start_save(r9):
    campaign = r9["campaign"]
    state = decisions.GameFocus("GER", None, r9["saves"], campaign.loaded, slack=campaign.start_slack)
    got = state()
    assert got is not None and RHINE in got[0]            # the load the session started from
    with r9["log"].open("a", encoding="utf-8") as fh:
        fh.write(r9_line("1939-09-10"))
        fh.write(r9_line("1939-08-17"))       # a later load, one day past the left start save
    state.reloaded()                          # what the desk does on a new timeline
    assert campaign.loaded() == "1939-08-17" and state() is None
    assert "no save dated 1939-08-17" in state.source


def test_558_play_ai_gives_the_focus_desk_the_sessions_start_slack(r9, monkeypatch):
    from types import SimpleNamespace

    from hoi4_harness import cli

    got = {}

    class Desk:
        def __init__(self, tag, settings, **kw):
            got.update(kw)

        def start(self, tail):
            return self

    monkeypatch.setattr(decisions, "Desk", Desk)
    monkeypatch.setattr(decisions, "LogTail", lambda path: None)
    import hoi4_harness.responder as responder

    monkeypatch.setattr(responder, "default_session_factory", lambda *a, **k: lambda *a2, **k2: None)
    monkeypatch.delenv("HOI4_DECIDE", raising=False)
    args = SimpleNamespace(decide="all=game_ai,focus=llm", live_channel=True, chat_model="m",
                           plan_model="m", command_dll=None, command_route=None)
    sight = SimpleNamespace(watch=SimpleNamespace(focus_state=lambda: None), lookup=None)
    responder_ = SimpleNamespace(_write_system=lambda kind: "", _world_text=lambda: "")
    user = r9["saves"].parent
    cli._start_decisions(args, "GER", responder_, SimpleNamespace(deliver=lambda o: None),
                         SimpleNamespace(index=None), sight, user, user, r9["log"],
                         [], None, lambda s: None, user=user)
    state = got["focus_state"]
    assert state.slack() == W.RELOAD_SLACK_DAYS and RHINE in state()[0]
    with r9["log"].open("a", encoding="utf-8") as fh:
        fh.write(r9_line("1939-09-10"))
        fh.write(r9_line("1939-08-17"))
    state.reloaded()
    assert state.slack() == 0 and state() is None


def test_558_once_the_desk_saw_a_load_a_stale_log_reading_does_not_bring_back_the_start_save(r9):
    # the log reader still says the first load (a read error, or the game relaunched and its count
    # started again) though the desk has seen the date go back: the exact day only
    campaign = r9["campaign"]
    state = decisions.GameFocus("GER", None, r9["saves"], campaign.loaded, slack=lambda: 2)
    assert RHINE in state()[0]
    state.reloaded()
    assert campaign.loaded() == "1939-08-16" and state() is None
