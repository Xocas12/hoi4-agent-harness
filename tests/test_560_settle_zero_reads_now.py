"""#560: ``WorldWatch.check(settle_seconds=0)`` skipped a save whose mtime came out a hair after
the clock read just after writing it (filesystem timestamp vs ``time.time()``): the difference
was negative, below 0, so the save counted as still being written. That was the 1-in-10 flake of
test_406_start_context_reads_the_start_day_world_not_the_newest_save (start_context touches the
kept start save and reads it at once)."""

from __future__ import annotations

import os
import time

from hoi4_harness import world_public as P
from test_1218_stale_save_campaign import game, save_of  # noqa: F401 - the fixture


def test_560_a_save_dated_ahead_of_the_clock_is_read_at_once_with_no_settle(game):  # noqa: F811
    save = game["stale"]
    save.write_text(save_of("1936.3.1.12"), encoding="utf-8")
    ahead = time.time() + 1.0                   # the mtime later than the clock
    os.utime(save, (ahead, ahead))
    watch = P.WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0) is True
    assert watch.text is not None and watch.save_key is not None


def test_560_a_settle_time_still_holds_a_save_just_written(game):  # noqa: F811
    save = game["stale"]
    save.write_text(save_of("1936.3.1.12"), encoding="utf-8")
    os.utime(save)
    watch = P.WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=60) is False and watch.text is None
