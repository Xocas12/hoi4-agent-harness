"""#481b: a planning turn's timeline rows carry the game's date at that moment.

Rehearsal 10 S1: 45 of 185 turns had plan_start dated days before the turn it decided on,
because the row's ``date`` was the last tick's (``news.date``), which stands days behind at
speed 5, while its ``hour`` was game.log's newest stamp. The date now comes from the hour.
"""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

from hoi4_harness.responder import TIMELINE_FILE, Responder


def _responder(tmp_path, tick_date, log_text):
    log = tmp_path / "game.log"
    log.write_text(log_text, encoding="utf-8")
    r = Responder.__new__(Responder)
    r.tag, r.run_dir = "GER", tmp_path
    r.news = SimpleNamespace(date=tick_date, path=log)
    r._probe_lock = threading.Lock()
    return r, log


def _rows(tmp_path):
    return [json.loads(x) for x in (tmp_path / TIMELINE_FILE).read_text(encoding="utf-8").splitlines()]


def test_481b_plan_start_date_is_the_hour_date_not_the_stale_tick(tmp_path):
    r, _ = _responder(tmp_path, "1939-09-03", "[12:00:00][1939.9.10.14][x] something\n")
    r.mark("plan_start", reasons=["x"])
    row = _rows(tmp_path)[0]
    assert row["hour"] == "1939.09.10.14"
    assert row["date"] == "1939-09-10"
    assert row["tick_date"] == "1939-09-03"


def test_481b_turn_without_game_time_passing_grades_pass(tmp_path):
    r, log = _responder(tmp_path, "1939-09-03", "[12:00:00][1939.9.10.14][x] a\n")
    r.mark("plan_start")
    r.news.date = "1939-09-05"   # a tick lands mid-turn, still days behind the log
    r.mark("decided")
    a, b = _rows(tmp_path)
    assert a["date"] == b["date"] == "1939-09-10"


def test_481b_other_rows_and_explicit_dates_keep_their_date(tmp_path):
    r, _ = _responder(tmp_path, "1939-09-03", "[12:00:00][1939.9.10.14][x] a\n")
    r.mark("chat_in", text="hi")                         # not an hour mark
    r.mark("decided", date="1939-09-04")                 # the caller gave one
    a, b = _rows(tmp_path)
    assert a["date"] == "1939-09-03" and "tick_date" not in a
    assert b["date"] == "1939-09-04" and "tick_date" not in b


def test_481b_no_log_keeps_the_tick_date(tmp_path):
    r, log = _responder(tmp_path, "1939-09-03", "")
    log.unlink()
    r.mark("plan_start")
    row = _rows(tmp_path)[0]
    assert row["date"] == "1939-09-03" and row.get("hour") is None

