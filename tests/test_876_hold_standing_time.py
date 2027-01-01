"""#876: the longest clock hold is the time the game stood under it, not the hold rows' begin to end."""

from __future__ import annotations

import pytest

from hoi4_harness import rehearsal_grade as RG
from hoi4_harness import speed5
from test_481_clock_hold import FakeGame, Timer
from test_644_speed5_report import T0, _run
from test_647_urgent_hold import Mono, paced


def _row(at: float, hour: str, kind: str = "wake", **fields) -> dict:
    return {"ts": T0 + at, "kind": kind, "hour": hour, **fields}


def _pair(*between: dict, last: str = "1939.10.07.13", seconds: float = 37.52) -> list[dict]:
    """ENG's urgent hold of the 12-27 run: begin at 1939.10.03.04, end 37.5 s and 105 h later."""
    why = "something happened in the game: enemy divisions in Cairo"
    return [_row(-200, "1939.09.25.00"),
            _row(0, "1939.10.03.04", "clock_hold", step="begin", hold="eng-urgent", why=why),
            *between,
            _row(seconds, last, "clock_hold", step="end", hold="eng-urgent"),
            _row(2000, "1939.11.01.00")]


BETWEEN = (_row(0.07, "1939.10.03.04", "plan_start", lane="urgent"), _row(1.04, "1939.10.03.04"),
           _row(3.37, "1939.10.03.04"))


def test_876_the_time_the_game_ran_is_not_counted_as_held(tmp_path):
    m = speed5.measure(_pair(*BETWEEN))
    assert m["longest_s"] == pytest.approx(3.4) and m["over_target"] == 0
    assert m["merged"]["max"] == pytest.approx(37.5)                # begin to end is still told
    got = _run(tmp_path, _pair(*BETWEEN))["#644b"]
    assert got.verdict == RG.PASS
    assert "longest 3 s with the game standing" in got.evidence[0] and "longest 37.5 s" in got.evidence[0]


def test_876_a_hold_the_game_stood_under_for_its_whole_length_still_fails(tmp_path):
    rows = _pair(*BETWEEN, last="1939.10.03.04")
    assert speed5.measure(rows)["longest_s"] == pytest.approx(37.5)
    assert _run(tmp_path, rows)["#644b"].verdict == RG.FAIL


def test_876_a_stamp_that_lags_or_goes_back_is_not_the_game_running():
    late = (_row(5, "1939.10.02.23"), _row(12, "1939.10.03.04"), _row(30, "1939.10.03.06"))
    assert speed5.measure(_pair(*late, last="1939.10.03.06"))["longest_s"] == pytest.approx(37.5)


def test_876_an_urgent_hold_past_its_cap_resumes_the_game_and_writes_its_end_then(tmp_path):
    """The hold's side of the report, as the code is now (this passes without #876's change)."""
    game, marks, mono = FakeGame(), [], Mono()
    held = paced(game, tmp_path, marks=marks, mono=mono, cap_s=20.0)
    assert held.begin("something happened in the game", urgent=True) and game.paused
    assert Timer.made[-1].seconds == 20.0
    mono.t += 20.0
    Timer.made[-1].fn()
    assert not game.paused and not held.holding and marks[-1]["step"] == "end"
    held.end()                                           # the turn ends later: no second row
    assert [m["step"] for m in marks].count("end") == 1
