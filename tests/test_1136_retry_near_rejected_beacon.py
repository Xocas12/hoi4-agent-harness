"""#1136: a slot rejected at a beacon is retried with a pass near that beacon before another full
pass. In live run P9 every retry of FRA's slot read all 40.5 GB again (200-354 s each)."""

from __future__ import annotations

import subprocess

from hoi4_harness import memchannel, modgen, varnodes
from hoi4_harness.fakememgame import FakeGame
from memgame_helpers import channel, ready
from test_1096_locate_child_slot_table import _child_as_a_new_process


def _fail_self_check(monkeypatch, failing) -> None:
    """The locate's self-check fails while ``failing()``, as P9's slot 3 did every time."""
    real = varnodes.check_cells

    def check(proc, cells):
        if failing():
            return False, "llmb_mb_seq: forced for the test", {}
        return real(proc, cells)
    monkeypatch.setattr(varnodes, "check_cells", check)


def test_1136_a_rejected_slot_is_retried_near_its_beacon_not_across_all_memory(tmp_path, monkeypatch):
    game = FakeGame(("SOV",), seed=9, rate=2.0)
    game.advance(3)
    ch = channel(game, run_dir=tmp_path)
    _fail_self_check(monkeypatch, lambda: len(ch.locator.reports) < 1)
    ready(game, ch, limit_s=400)
    passes = [r["passes"] for r in ch.locator.reports]
    assert passes[0][0] == "beacon:all" and "llmb_mb_seq" in ch.metrics["last_failure"]
    assert passes[-1] == ["beacon:near"], passes
    assert ch.cells == game.cells("SOV")


def test_1136_a_near_retry_that_fails_too_goes_back_to_a_full_pass(tmp_path, monkeypatch):
    game = FakeGame(("SOV",), seed=9, rate=2.0)
    game.advance(3)
    ch = channel(game, run_dir=tmp_path)
    _fail_self_check(monkeypatch, lambda: len(ch.locator.reports) < 2)
    ready(game, ch, limit_s=400)
    passes = [r["passes"][0].split(",")[0] for r in ch.locator.reports]
    assert passes == ["beacon:all", "beacon:near", "beacon:all"], passes
    assert ch.cells == game.cells("SOV")


def test_1136_the_locate_child_reports_where_a_slot_was_rejected(tmp_path, monkeypatch):
    game = FakeGame(("SOV",), seed=9, rate=2.0, extra_texts=[modgen.mailbox_slots(modgen.slot_table())])
    game.advance(3)
    ran = []
    monkeypatch.setattr(subprocess, "run", _child_as_a_new_process(game, ran))
    _fail_self_check(monkeypatch, lambda: True)
    slot = modgen.mb_slot("SOV")
    loc = memchannel.Locator(game.mem, cache_dir=tmp_path, threaded=False, isolated=True, slots=[slot])
    status, why = loc.want(slot)
    assert ran and status == "fail" and "forced" in why
    assert loc.rejected_at[slot] == game.cells("SOV")[varnodes.BEACON]


def test_1136_a_copy_is_not_where_a_rejected_slot_is_retried():
    report = varnodes.LocateReport()
    report.weigh(3, 0x5000, "no single node for llmb_mb_seq near the beacon at 0x5000")
    report.weigh(3, 0x9000, "a copy: 12 of its registers have no single node nearer it than another beacon")
    assert memchannel.rejected_beacon(report, 3) == 0x5000
    assert memchannel.rejected_beacon(report, 4) is None
