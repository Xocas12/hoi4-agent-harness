"""#705: trends follow the game the person is playing after an earlier save is loaded.

The log is not replaced when a save is loaded inside one game process, so the readings of the
abandoned later days stayed in the trend windows, and stayed their newest day.
"""

from __future__ import annotations

from hoi4_harness.adapters.logtail import SCHEMA_VERSION, LogTailAdapter


def _line(month: int, day: int, mp: int, pp: float = 100.0) -> str:
    return (f"[messagehandler.cpp:290]: LLMB|v{SCHEMA_VERSION}|state|date=1941.{month}.{day}|tag=GER|"
            f"pp={pp}|stab=100|ws=100|civ=93|mil=126|doc=14|mp={mp}\n")


def _log(tmp_path, lines):
    log = tmp_path / "game.log"
    log.write_text("".join(lines), encoding="utf-8")
    return LogTailAdapter(log, poll_seconds=0, country="GER").read_state()


def test_705_a_load_of_an_earlier_save_drops_the_abandoned_days_from_the_manpower_trend(tmp_path):
    # May 1 to July 9: manpower falls 5,000 a day. Then the person loads the May 10 save, and
    # from there it rises 10,000 a day for 20 days.
    first = [_line(5 + (d // 30), 1 + d % 30, 2_000_000 - 5_000 * d) for d in range(70)]
    base = 2_000_000 - 5_000 * 9
    second = [_line(5, 10 + d, base + 10_000 * d) for d in range(21)]
    state = _log(tmp_path, first + second)
    assert state.date == "1941-05-30"
    assert state.trends["manpower"] > 0, state.trends             # rising, as the game now is
    # measured over the days that still happened: May 1 to May 30
    assert state.trend_days == 29


def test_705_the_political_power_trend_and_its_purchases_follow_the_loaded_save(tmp_path):
    first = [_line(5, d, 500_000, pp=200 - 10 * d) for d in range(1, 21)]    # -10 a day to May 20
    first[14] = _line(5, 15, 500_000, pp=0)                                  # a purchase on May 15
    second = [_line(5, d, 500_000, pp=140 + 2 * (d - 6)) for d in range(6, 12)]   # loaded May 6: +2
    state = _log(tmp_path, first + second)
    assert state.date == "1941-05-11"
    assert all(day <= "1941-05-11" for day, _spent in state.pp_spends), state.pp_spends
    # May 1 (190) to May 11 (150) of the game as it now stands: the 20th's zero is gone
    assert state.pp_trend_days == 10 and abs(state.pp_per_day + 4.0) < 1e-9


def test_705_right_after_the_load_the_old_trend_is_not_shown_as_current(tmp_path):
    first = [_line(5 + (d // 30), 1 + d % 30, 2_000_000 - 5_000 * d) for d in range(70)]
    state = _log(tmp_path, first + [_line(5, 3, 1_990_000), _line(5, 4, 2_000_000)])
    assert state.date == "1941-05-04"
    assert "manpower" not in state.trends, state.trends            # three days are no trend


def test_705_a_log_that_only_goes_forward_is_read_as_before(tmp_path):
    state = _log(tmp_path, [_line(5, d, 500_000 - 1_000 * d) for d in range(1, 31)])
    assert round(state.trends["manpower"]) == -30_000 and state.trend_days == 29
