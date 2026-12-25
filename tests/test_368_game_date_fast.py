"""#368: game_date.json is written from the perception thread, not the responder's tick.

Rehearsal 2 (12-18): the file said 1940-09-11 while game.log's newest line was 1940-10-25. The
tick that wrote it takes 40-200 s a pass at speed; perception reads game.log every 25 ms.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from hoi4_harness.chat import GAME_DATE_FILE, ChatLog
from hoi4_harness.perception import Perception
from test_350_chat_polish import LogNews
from test_baked_chat import World


def _line(date: str, hour: int = 12) -> str:
    y, m, d = date.split("-")
    return f"[08:37:11][{y}.{int(m)}.{int(d)}.{hour}]: LLMB|v5|mb|b|tag=GER|b=1|seq=0|ack=0"


def _append(path: Path, *dates: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for d in dates:
            fh.write(_line(d) + "\n")
    return path


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def _rig(tmp_path):
    log = ChatLog(tmp_path / "home" / "chat.jsonl")
    game = tmp_path / "game.log"
    clock = Clock()
    p = Perception(None, "GER", clock=clock)
    p.date_sink = lambda date: log.set_game_date(date, game_log=game)
    return log, game, clock, p


def _row(log: ChatLog) -> dict:
    return json.loads(log.game_date_path.read_text(encoding="utf-8"))


def test_368_perception_writes_the_log_date_without_a_tick(tmp_path):
    log, game, _clock, p = _rig(tmp_path)
    p.feed([_line("1940-10-25", 16), _line("1940-10-25", 17)])
    row = _row(log)
    # Format the readers expect: {"date", "ts", "log"}.
    assert set(row) == {"date", "ts", "log"}
    assert row["date"] == "1940-10-25" and row["log"] == str(game)


def test_368_writes_are_throttled_and_the_last_date_lands_when_the_game_pauses(tmp_path):
    log, _game, clock, p = _rig(tmp_path)
    writes = []
    sink = p.date_sink
    p.date_sink = lambda d: (writes.append(d), sink(d))
    p.feed([_line("1940-10-25")])
    clock.now += 0.3
    p.feed([_line("1940-10-26")])
    clock.now += 0.3
    p.feed([_line("1940-10-27")])
    assert writes == ["1940-10-25"]                      # at most one write a wall second
    clock.now += 0.5
    p.feed([])                                           # paused: no lines, a later poll
    assert writes == ["1940-10-25", "1940-10-27"]
    assert _row(log)["date"] == "1940-10-27"
    clock.now += 5
    p.feed([])
    assert len(writes) == 2                              # unchanged date: no write


def test_368_never_moves_back_except_on_a_reload(tmp_path):
    log, _game, clock, p = _rig(tmp_path)
    p.feed([_line("1940-10-26", 0)])
    clock.now += 2
    p.feed([_line("1940-10-25", 23)])                    # a line a few hours late: jitter
    assert _row(log)["date"] == "1940-10-26"
    clock.now += 2
    p.feed([_line("1940-09-11")])                        # an earlier save loaded
    assert _row(log)["date"] == "1940-09-11"


def test_368_the_tick_does_not_overwrite_the_perception_date(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    game = _append(tmp_path / "game.log", "1940-10-25")
    ger = w.responder("GER", news=LogNews(game, "1940-09-11"))   # the tick's stale date

    class Dating:
        dating = True

    ger.perception = Dating()
    w.log.set_game_date("1940-10-25", game_log=game)
    written = []
    real = w.log.set_game_date
    monkeypatch.setattr(w.log, "set_game_date", lambda d, **kw: (written.append(d), real(d, **kw)))
    ger.tick()
    # Not even for a moment: the overlay polls the file while the tick runs.
    assert written == []
    row = json.loads((w.log.path.parent / GAME_DATE_FILE).read_text(encoding="utf-8"))
    assert row["date"] == "1940-10-25"


def test_368_without_perception_the_tick_still_writes(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    game = _append(tmp_path / "game.log", "1940-10-25")
    ger = w.responder("GER", news=LogNews(game, "1940-10-25"))
    ger.perception = None
    ger.tick()
    row = json.loads((w.log.path.parent / GAME_DATE_FILE).read_text(encoding="utf-8"))
    assert row["date"] == "1940-10-25" and row["log"] == str(game)


def test_368_start_perception_wires_the_writer_and_the_overlay_reads_it(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    game = _append(tmp_path / "game.log", "1940-09-11")
    ger = w.responder("GER", news=LogNews(game, "1940-09-11"))
    p = Perception(game, "GER", from_end=False, poll_s=0.01)
    ger.perception = p
    ger.start_perception()
    try:
        _append(game, "1940-10-25")
        path = w.log.path.parent / GAME_DATE_FILE
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if path.exists() and json.loads(path.read_text(encoding="utf-8"))["date"] == "1940-10-25":
                break
            time.sleep(0.05)
        assert json.loads(path.read_text(encoding="utf-8"))["date"] == "1940-10-25"
        assert p.dating
        # A line posted with no date gets the fresh one, as the overlay reads it.
        assert w.log.game_date() == "1940-10-25"
        assert w.log.post("person", "GER", "where are you?").date == "1940-10-25"
    finally:
        p.stop()
        ger._stopping.set()


def test_368_a_failed_write_is_tried_again_while_the_game_is_paused(tmp_path, monkeypatch):
    # Windows: a reader can hold game_date.json through every replace() retry. The reader thread
    # must not count that date as written, or the file stays stale for the whole pause.
    import hoi4_harness.chat as chat_mod

    log, _game, clock, p = _rig(tmp_path)
    real = chat_mod._atomic_write
    held = {"on": True}

    def flaky(path, text):
        if held["on"]:
            raise PermissionError("held by a reader")
        real(path, text)

    monkeypatch.setattr(chat_mod, "_atomic_write", flaky)
    p.feed([_line("1940-10-25")])                        # the write fails, perception lives on
    assert not log.game_date_path.exists()
    held["on"] = False
    clock.now += 0.5
    p.feed([])
    assert not log.game_date_path.exists()               # retries keep the wall-second throttle
    clock.now += 0.6
    p.feed([])                                           # paused, no new lines: tried again
    assert _row(log)["date"] == "1940-10-25"
