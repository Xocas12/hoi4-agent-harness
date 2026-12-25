"""#234 item 2: where the political power goes. Live 11-29 run c had 28 one-day drops of more than
10 PP (180 -> 33 on 1937-05-05) folded into "net +1.0/day"; the model guessed at the cause."""

from __future__ import annotations

from hoi4_harness.adapters.logtail import SCHEMA_VERSION, LogTailAdapter
from hoi4_harness.observation.delta import pp_spend_text, render_delta
from hoi4_harness.observation.render import render_full
from hoi4_harness.types import GameState


def line(day: int, pp: float, month: int = 5) -> str:
    return (f"[00:00:00][1937.{month}.{day}.12]: LLMB|v{SCHEMA_VERSION}|state|"
            f"date=1937.{month}.{day}|tag=GER|pp={pp}|stab=80|ws=40|civ=40|mil=30|doc=6|mp=900000\n")


def test_234_a_one_day_drop_is_a_purchase_and_upkeep_is_not(tmp_path):
    log = tmp_path / "game.log"
    log.write_text(line(3, 178.0) + line(4, 180.0) + line(5, 32.7) + line(6, 34.0)
                   + line(7, 30.5) + line(8, 2.0), encoding="utf-8")
    state = LogTailAdapter(log, poll_seconds=0).read_state()
    assert state.pp_spends == [("1937-05-05", 147), ("1937-05-08", 28)]   # the 3.5 dip is not one


def test_234_the_briefs_name_the_purchases():
    state = GameState(date="1937-05-08", country="GER",
                      pp_spends=[("1937-05-05", 147), ("1937-05-08", 28)])
    text = pp_spend_text(state)
    assert text.startswith("Political power spent in one go (newest last): 147 on 1937-05-05, "
                           "28 on 1937-05-08.")
    assert "steer_spending" in text
    assert text in render_full(state)
    before = GameState(date="1937-05-01", country="GER")
    assert text in render_delta(before, state)
    assert text not in render_delta(state, state)        # said once, not every brief
    assert pp_spend_text(GameState()) == ""
