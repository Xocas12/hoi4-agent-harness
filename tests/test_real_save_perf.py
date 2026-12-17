"""On the real 1941 autosave (skipped without it, and unless HOI4_REAL_PERF=1: it takes about a
minute): Germany's first read of the save, and a repeat look served from the cache."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

USER = Path(os.path.expanduser("~")) / "OneDrive" / "Documents" / "Paradox Interactive" / "Hearts of Iron IV"
GAME = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")

pytestmark = pytest.mark.skipif(
    os.environ.get("HOI4_REAL_PERF") != "1" or not (USER / "save games" / "autosave.hoi4").exists()
    or not GAME.is_dir(), reason="set HOI4_REAL_PERF=1 on a machine with the game and the autosave")


def test_germanys_first_read_and_a_repeat_look(tmp_path, monkeypatch):
    from hoi4_harness import baked

    monkeypatch.setenv("HOI4_WORLD_FILE_DIR", str(tmp_path))
    index = baked.offline_channel(GAME, "GER").index
    sight = baked.GameSight.build(USER, GAME, index, "GER", "SOV", USER / "logs" / "game.log")
    started = time.time()
    assert sight.read_now()
    # A guard against a regression, not a speed claim: the review of f2831ab measured 72.9 to
    # 120.3 s for this first read on one machine (run order and load moved it by 17-42 s), and
    # the tiered sight did not change it (a new save is still parsed twice).
    assert time.time() - started <= 150
    sight.lookup("focus", None)
    started = time.time()
    again = sight.lookup("focus", None)
    assert time.time() - started < 1.0 and "can_start" in again
    started = time.time()
    text = sight.tier_a("chat")
    assert time.time() - started < 2.0 and len(text) <= 6000
