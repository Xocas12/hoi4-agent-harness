"""#734, pre-registration 2: the micro controller decided on saves up to 72 game hours old, and in
the ger_1942 rigs 39-43% of GER divisions had moved, started or left a battle, or started a
retreat a day or more after a save. The bench's micro_live arm sets a fresher bound through the
environment, and every order row says how old its save was. Fakes only: the desk of test_733."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from test_530_front_intent import Transport, div, rows
from test_733_micro_hold import Picture, desk_with, hour_of

SRC = str(Path(__file__).resolve().parents[1] / "src")


def _constants(env: dict) -> str:
    code = "from hoi4_harness.micro import own_units as o; print(o.FRESH_HOURS, o.ASK_EVERY_S)"
    full = {**os.environ, "PYTHONPATH": SRC, **env}
    for key in ("HOI4_MICRO_FRESH_HOURS", "HOI4_MICRO_ASK_EVERY_S"):
        if key not in env:
            full.pop(key, None)
    return subprocess.run([sys.executable, "-c", code], env=full, capture_output=True, text=True,
                          check=True).stdout.split()


def test_734_the_freshness_bounds_default_to_72_hours_and_60_s():
    assert _constants({}) == ["72", "60.0"]


def test_734_the_environment_sets_fresher_bounds_and_ignores_nonsense():
    assert _constants({"HOI4_MICRO_FRESH_HOURS": "6", "HOI4_MICRO_ASK_EVERY_S": "10"}) == ["6", "10.0"]
    assert _constants({"HOI4_MICRO_FRESH_HOURS": "soon", "HOI4_MICRO_ASK_EVERY_S": "-1"}) == ["72", "60.0"]


def test_734_every_order_row_says_how_old_its_save_was(tmp_path):
    t = Transport()
    pic = Picture([div(1, 10, org=90), div(2, 10, org=80)], "1942.7.19.0")
    desk, clock = desk_with(tmp_path, pic, t)
    clock["hour"] = hour_of("1942.7.20.6")              # 30 game hours after the save
    desk.call({"action": "move", "state": 1, "to_state": 2, "divisions": 2})
    desk.tick()
    posted = rows(tmp_path, "posted")
    assert len(posted) == 2 and all(r["save_age_h"] == 30 for r in posted)
