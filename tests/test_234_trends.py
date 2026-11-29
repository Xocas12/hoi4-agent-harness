"""#234 item 3: trends and projections. Live 11-29 manpower fell from 1.27M to 0 over a year
while every brief showed only the current number."""

from __future__ import annotations

from hoi4_harness.adapters.logtail import SCHEMA_VERSION, LogTailAdapter
from hoi4_harness.observation.delta import render_delta, trend_text
from hoi4_harness.types import GameState


def line(date: str, mp: int, surr: float) -> str:
    y, m, d = date.split("-")
    return (f"[00:00:00][{y}.{int(m)}.{int(d)}.12]: LLMB|v{SCHEMA_VERSION}|state|"
            f"date={y}.{int(m)}.{int(d)}|tag=GER|pp=50|stab=80|ws=70|civ=40|mil=50|doc=6|"
            f"mp={mp}|surr={surr}\n")


def test_234_the_reader_computes_a_month_of_change_over_the_kept_days(tmp_path):
    log = tmp_path / "game.log"
    log.write_text(line("1941-07-01", 400_000, 10) + line("1941-08-01", 300_000, 16)
                   + line("1941-08-31", 200_000, 22), encoding="utf-8")
    state = LogTailAdapter(log, poll_seconds=0).read_state()
    assert state.trend_days == 61
    assert round(state.trends["manpower"]) == round(-200_000 / 61 * 30)
    assert abs(state.trends["surrender_progress"] - 0.12 / 61 * 30) < 1e-9


def test_234_the_brief_says_how_long_until_zero_and_until_capitulation():
    state = GameState(date="1941-08-31", country="GER", manpower=200_000,
                      surrender_progress=0.22,
                      trends={"manpower": -100_000.0, "surrender_progress": 0.06}, trend_days=61)
    text = trend_text(state)
    assert text.startswith("Trends (last 61 days): manpower -100,000/month (about 2 months to zero)")
    assert "your own surrender progress +6 points/month (about 13 months to capitulation" in text
    assert "Trends (last 61 days)" in render_delta(GameState(date="1941-08-01", country="GER"), state)


def test_234_a_flat_or_unknown_trend_says_nothing():
    assert trend_text(GameState(manpower=500_000, trends={"manpower": 200.0}, trend_days=30)) == ""
    assert trend_text(GameState(manpower=500_000)) == ""
    assert "already zero" in trend_text(GameState(manpower=0, trends={"manpower": -5000.0},
                                                  trend_days=30))
