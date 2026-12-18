"""#370: the live channel scans only once the country's mod has logged, a backoff left by a scan
that ran before then is cut short by the first line, and the first locate is cheaper.

Rehearsal 2 (12-18, play-hai-vs-ger): the channel scanned from 08:12:48 with the game at the main
menu (7 scans, 0 beacons, about 47 GB), the backoff reached 300 s, the save launched at 08:25:03,
the first GER mailbox line came at 08:27:41 and the next locate was not allowed until 08:29:11.
The locate that then ran was starved before its first read returned and took 227.6 s."""

from __future__ import annotations

import json
import random
import threading

import pytest

from hoi4_harness import memchannel, modgen, varnodes
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.memchannel import Locator, MemChannel
from memgame_helpers import channel, poll_until, ready, session, session_ready


def _rows(path, kind):
    return [r for r in map(json.loads, path.read_text().splitlines()) if r["kind"] == kind]


def _idle(game: FakeGame, poll, seconds: float) -> None:
    with pytest.raises(AssertionError):
        poll_until(game, poll, lambda: False, limit_s=seconds)


def test_370_no_scan_before_the_mod_logs_then_one_locate_attaches(tmp_path):
    game = FakeGame(("GER", "SOV"), seed=3, rate=1.0, menu=True)
    s = session(game, ("GER", "SOV"), tmp_path)
    _idle(game, s.poll, 600)                              # 10 minutes at the menu
    assert s.locator.locates == 0
    for ch in s.channels.values():
        assert ch.state == "waiting" and ch.metrics["backoffs"] == 0
        assert "waiting for" in ch.status()
    game.launch()
    took = session_ready(game, s, limit_s=120)
    assert s.locator.locates == 1 and took < 60
    for tag, ch in s.channels.items():
        assert ch.cells == game.cells(tag) and ch.metrics["backoffs"] == 0


def test_370_first_line_cuts_a_blind_backoff_short(tmp_path):
    game = FakeGame(("GER",), seed=5, rate=1.0, menu=True)
    ch = channel(game, "GER", run_dir=tmp_path)
    ch.poll()
    ch._backoff_n = 6                                    # the chain rehearsal 2 had built up
    ch._fail(f"no beacon node for slot {ch.slot} in the game's memory")
    assert ch.state == "backoff" and ch.retry_at - game.t >= memchannel.BACKOFF_CAP_S
    game.launch()
    took = ready(game, ch, limit_s=120)
    assert took < 30, took                               # not after the 300 s retry
    first_line = next(r["t"] for r in _rows(tmp_path / "memchannel.jsonl", "backoff_cut"))
    locate = _rows(tmp_path / "memchannel.jsonl", "locate")[0]
    assert locate["t"] - locate["scan_s"] - first_line <= 0.06      # within one 50 ms poll


def test_370_gate_opens_on_run_mode_lines_after_the_720_hour_cap(tmp_path):
    game = FakeGame(("GER",), seed=7, rate=2.0)
    game.advance(modgen.MB_DISC_MAX_HOURS + 5)
    game.new_lines()                                     # a late attach: the disc lines are long gone
    ch = channel(game, "GER", run_dir=tmp_path)
    ready(game, ch, limit_s=120)
    assert ch.cells == game.cells("GER")
    kinds = {line.kind for line in ch.lines}
    assert "b" in kinds and "disc" not in kinds


def test_370_session_on_a_paused_game_waits_without_scanning_then_attaches(tmp_path):
    game = FakeGame(("GER",), seed=9, rate=2.0)
    game.advance(30)
    game.pause()
    game.new_lines()
    ch = channel(game, "GER", run_dir=tmp_path)
    _idle(game, ch.poll, 120)
    assert ch.locator.locates == 0 and ch.state == "waiting" and game.mem.writes == []
    game.resume()
    ready(game, ch, limit_s=120)
    assert ch.cells == game.cells("GER") and ch.locator.locates == 1


@pytest.mark.parametrize("keep_old", [False, True])
def test_370_reload_refind_still_works_with_the_gate(keep_old, tmp_path):
    game = FakeGame(("GER",), seed=11, rate=2.0)
    game.advance(3)
    ch = channel(game, "GER", run_dir=tmp_path)
    ready(game, ch)
    old = set(ch.cells.values())
    writes_before = len(game.mem.writes)
    game.pause()
    game.reload(keep_old=keep_old)
    locates = ch.locator.locates
    _idle(game, ch.poll, 60)
    assert ch.locator.locates == locates                 # no scan while the game is paused
    assert len(game.mem.writes) == writes_before
    game.resume()
    new = set(game.cells("GER").values())
    # with keep_old the frozen cells read "ready" until the stale rule re-finds (no write: _beacon_live)
    poll_until(game, ch.poll, lambda: ch.ready() and set(ch.cells.values()) == new, limit_s=300)
    assert not new & old
    assert not {address for address, _ in game.mem.writes[writes_before:]} & old


def test_370_switch_off_mod_still_scans_and_backs_off(tmp_path):
    game = FakeGame(("GER",), seed=29, live=False, rate=2.0, chatter=True)
    game.advance(48)
    assert not any("|mb|" in line for line in game.vm.log)
    ch = channel(game, "GER", run_dir=tmp_path)
    _idle(game, ch.poll, 900)
    assert ch.state == "backoff" and game.mem.writes == []
    assert ch.metrics["backoffs"] >= 3 and ch.locator.locates >= 3
    assert _rows(tmp_path / "memchannel.jsonl", "gate_fallback")


def _slots(*tags):
    return [modgen.mb_slot(t) for t in tags]


def test_370_beacon_pass_stops_once_the_wanted_slots_are_confirmed():
    game = FakeGame(("GER", "SOV"), seed=13, rate=2.0)
    game.advance(3)
    kw = dict(clock=game.clock(), sleep=game.sleeper())
    full = varnodes.locate_mailboxes(game.mem, _slots("GER", "SOV"), **kw)
    early = varnodes.locate_mailboxes(game.mem, None, stop_for=_slots("GER", "SOV"), **kw)
    assert "beacon:all, stopped early" in early.passes
    assert early.stats.bytes_read < full.stats.bytes_read
    for tag in ("GER", "SOV"):
        assert early.cells[modgen.mb_slot(tag)].addrs == game.cells(tag)


def test_370_early_stop_skips_a_frozen_copy_that_comes_first():
    game = FakeGame(("GER",), seed=17, rate=2.0)
    game.advance(3)
    frozen = game.cells("GER")
    game.reload(keep_old=True)                           # the old nodes stay intact and still
    live = game.cells("GER")
    assert min(frozen.values()) < min(live.values())     # the frozen copy is first in scan order
    report = varnodes.locate_mailboxes(game.mem, None, stop_for=_slots("GER"),
                                       clock=game.clock(), sleep=game.sleeper())
    assert report.cells[modgen.mb_slot("GER")].addrs == live


def test_370_early_stop_does_not_report_a_frozen_copy_of_a_slot_it_did_not_stop_for():
    """The pass stops for GER; SOV's frozen node (a load left it in place) comes before its live
    one. The stopped pass must not hand that frozen node to the cache as SOV's cells."""
    game = FakeGame(("GER", "SOV"), seed=1, rate=2.0)
    game.advance(3)
    game.reload(keep_old=True)
    live = game.cells("SOV")
    report = varnodes.locate_mailboxes(game.mem, None, stop_for=_slots("GER"),
                                       clock=game.clock(), sleep=game.sleeper())
    assert report.passes[0] == "beacon:all, stopped early"
    sov = modgen.mb_slot("SOV")
    assert sov not in report.rejected
    if sov in report.cells:
        assert report.cells[sov].addrs == live


class _StalledMemory:
    """The game's memory, whose first read does not return until released."""

    def __init__(self, mem):
        self.mem = mem
        self.entered = threading.Event()
        self.release = threading.Event()

    def regions(self):
        return self.mem.regions()

    def read(self, address, size):
        self.entered.set()
        self.release.wait(10)
        return self.mem.read(address, size)


def test_370_promotion_fires_when_the_first_read_stalls():
    game = FakeGame(("GER",), seed=19)
    mem = _StalledMemory(game.mem)
    now = [0.0]
    calls = []

    def set_priority(level):
        calls.append((level, threading.current_thread().name))

    loc = Locator(mem, clock=lambda: now[0], sleep=lambda s: None, threaded=True,
                  set_priority=set_priority, slots=_slots("GER"), move_wait_s=0.0)
    try:
        assert loc.want(modgen.mb_slot("GER"))[0] == "pending"
        assert mem.entered.wait(5)
        assert not loc.nudge()                           # not before PROMOTE_AFTER_S
        now[0] = memchannel.PROMOTE_AFTER_S + 1
        assert loc.nudge()
        assert (memchannel.THREAD_PRIORITY_NORMAL, threading.current_thread().name) in calls
        assert not loc.nudge()                           # once
    finally:
        mem.release.set()
        loc._thread.join(10)


def test_370_locate_rows_say_where_the_beacon_sat_and_how_the_reads_went(tmp_path):
    game = FakeGame(("GER",), seed=23, rate=2.0)
    game.advance(3)
    ch = MemChannel(game.mem, "GER", game.new_lines, tmp_path, clock=game.clock(), sleep=game.sleeper(),
                    rng=random.Random(1))
    ch.locator.set_priority = game.set_priority          # as the threaded worker does: _Promoting
    ready(game, ch)
    row = _rows(tmp_path / "memchannel.jsonl", "locate")[0]
    assert row["read_ms_p50"] is not None and row["read_ms_p99"] >= row["read_ms_p50"]
    assert "process_cpu_s" in row and "cpu_s" in row
    beacon = game.cells("GER")[varnodes.BEACON]
    hit = next(w for w in row["beacon_where"] if int(w["addr"], 16) == beacon)
    assert {"scanned_before", "region", "region_base", "region_size"} <= set(hit)
