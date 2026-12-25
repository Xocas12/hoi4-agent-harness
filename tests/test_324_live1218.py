"""#324, the 12-18 live run (evidence-1218-channel): a hooked rig game at speed 2 on a PC under
heavy load from other test runs, GER the LLM country.

What the run showed, and what each test here reproduces on the fake game:

* the locate took 233.9 s (0.034 GB/s: the below-normal locate worker starved by the load);
  the mod's discovery (started at the load) hit its 720-hour cap during it (game.log:
  ``mb|run|tag=GER|slot=1|b=1001721|dh=720`` then ``mb|timeout|tag=GER``), so the cells were
  attached with ``disc = 0`` and the channel went straight to the echo. That part was right:
  the mod dispatches only in run mode (modgen ``llm_bridge_mb_tick``: the dispatch is the
  ``else`` of ``llmb_mb_disc > 0``), and it was already in run mode;
* the echo's ten guarded writes took 0.86 s while the game ran about 4 hours a second, and the
  post was timed out 80 ms after seq was written with "no ack within 3 game hours": the hours
  were counted from the beacon read before the writes began, not from the post;
* the re-find that followed started a fresh locate of all memory although the cells were fine.
"""

from __future__ import annotations

import sys

import pytest

from hoi4_harness import memchannel, modgen, varnodes
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.memchannel import Ack, Timeout
from memgame_helpers import acks, channel, poll_until, ready

RATE = 4.0                         # game hours per second, 12-18 game.log 03:53:05-03:53:09
IO_S = 0.03                        # one read or write call under load: 10 guarded writes ~0.9 s
LAG = (0.4, 4.0)
SLOW_SCAN_S = 230.0                # 7.9 GB at 0.034 GB/s
NORMAL_SCAN_S = 21.0               # the read-only probe of the same game: 7.9 GB in 21.9 s


def _game(seed: int = 41, **kw) -> FakeGame:
    kw.setdefault("scan_s", SLOW_SCAN_S)
    game = FakeGame(("GER",), seed=seed, rate=RATE, log_lag=LAG, io_s=IO_S, **kw)
    game.advance(2)                                    # just loaded: discovery mode
    assert game.value("GER", "llmb_mb_disc") == 1
    return game


def _journal(tmp_path) -> list[dict]:
    import json

    path = tmp_path / "memchannel.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_324_1218_discovery_timing_out_during_a_slow_locate_attaches_in_run_mode(tmp_path):
    """#324 the 12-18 sequence up to the echo: the mod left discovery by its own 720-hour cap
    while the locate ran, so the channel attaches with disc = 0 and skips ending_disc."""
    game = _game()
    ch = channel(game, "GER", run_dir=tmp_path)
    ch.locator.slots = None            # the full pass 12-18 ran (#370 stops early): a 230 s locate
    poll_until(game, ch.poll, lambda: ch.state not in ("detached", "locating", "waiting"), limit_s=400)
    assert ch.state == "echo"
    assert any("|mb|run|tag=GER|" in line and "dh=720" in line for line in game.vm.log)
    attached = [r for r in _journal(tmp_path) if r["kind"] == "attached"]
    assert attached[-1]["disc"] == 0


@pytest.mark.parametrize("seed", range(41, 49))
def test_324_1218_the_echo_on_a_loaded_pc_is_acked_not_timed_out(seed, tmp_path):
    """#324 the echo after a slow locate, with writes as slow as 12-18's, is acked: the ack
    timeout counts game hours from the beacon read after seq is written, so the hours the
    writes themselves took are not counted against the post. (Seeds: the tick lands at
    different points of the post; on 12-18 none landed in the 80 ms before the timeout.)"""
    game = _game(seed)
    ch = channel(game, "GER", run_dir=tmp_path)
    ready(game, ch, limit_s=600)
    rows = _journal(tmp_path)
    assert [r for r in rows if r["kind"] == "timeout"] == []
    assert ch.metrics["timeouts"] == 0 and ch.metrics["refinds"] == 0 and ch.metrics["acks"] == 1
    assert ch.metrics["ack_hours"] and ch.metrics["ack_hours"][0] <= 2
    assert ch.locator.locates == 1
    assert len(acks(game, "GER")) == 1
    # and an order afterwards, on the same slow PC
    got = ch.post(1, [4242], timeout_s=30)
    assert isinstance(got, Ack) and got.args[0] == 4242, got


def test_324_1218_a_read_stalled_between_the_ack_and_beacon_reads_is_not_a_timeout(tmp_path):
    """#324 the poll thread stalls (descheduled under load) while reading the ack cell, long
    enough for 4 game hours, and the tick that acks the post lands in that stall. The hours
    are judged by a beacon read taken BEFORE the ack read, so the stall cannot turn an acked
    post into a timeout."""
    game = FakeGame(("GER",), seed=43, rate=RATE)
    game.advance(modgen.MB_DISC_MAX_HOURS + 5)
    ch = channel(game, "GER", run_dir=tmp_path)
    ready(game, ch)
    ack_addr = ch.cells[memchannel.ACK]
    real = game.mem.read
    state = {"armed": False, "stalled": 0}

    def read(address, size):
        data = real(address, size)                     # the value as it was before the stall
        if state["armed"] and address == ack_addr - 32 and state["stalled"] == 0:
            state["stalled"] += 1
            game.run(4.0 / RATE)                       # 4 game hours pass: the post is acked
        return data
    game.mem.read = read
    real_put = ch._put

    def put(name, value, mod_may_write=()):
        ok = real_put(name, value, mod_may_write)
        if name == memchannel.SEQ:
            state["armed"] = True
        return ok
    ch._put = put
    got = ch.post(1, [77], timeout_s=30)
    assert state["stalled"] == 1
    assert isinstance(got, Ack), got
    assert ch.metrics["timeouts"] == 0 and ch.metrics["refinds"] == 0


def test_324_1218_after_an_ack_timeout_the_known_cells_are_reverified_before_a_full_locate(tmp_path):
    """#324 an ack timeout (here: seq and ack cells the channel held were copies the mod never
    reads) re-checks the cells the locate found at their addresses (a few hundred bytes) and
    attaches again without scanning memory; on the slow PC a scan would take minutes."""
    game = _game(seed=45, scan_s=60.0)
    ch = channel(game, "GER", run_dir=tmp_path)
    ready(game, ch, limit_s=600)
    locates = ch.locator.locates
    copies = {}
    for address in game.decoy_nodes:
        name = game.mem.peek(address - 32, 16).rstrip(b"\0").decode()
        if name in (memchannel.SEQ, memchannel.ACK):
            copies.setdefault(name, address)
    for address in copies.values():
        game.mem.poke(address, memchannel.encode(3, 100000))
    ch.cells.update(copies)
    got = ch.post(1, [77], timeout_s=60)
    assert isinstance(got, Timeout), got
    assert ch.metrics["refinds"] == 1
    took = ready(game, ch, limit_s=600)
    assert ch.locator.locates == locates, "a full locate ran although the found cells were fine"
    assert took < 10, took
    assert ch.cells == game.cells("GER")
    rows = _journal(tmp_path)
    assert [r for r in rows if r["kind"] == "attached"][-1]["source"] == "reverify"
    assert isinstance(ch.post(1, [78], timeout_s=30), Ack)


def test_324_1218_a_reverify_is_tried_once_then_the_full_locate_runs(tmp_path):
    """#324 cells that pass the re-check but still do not ack (the locate's own result was
    wrong) are not re-checked forever: the second timeout in a row runs a full locate."""
    game = _game(seed=47, scan_s=20.0)
    ch = channel(game, "GER", run_dir=tmp_path)
    ready(game, ch, limit_s=600)
    locates = ch.locator.locates
    copies = {}
    for address in game.decoy_nodes:
        name = game.mem.peek(address - 32, 16).rstrip(b"\0").decode()
        if name in (memchannel.SEQ, memchannel.ACK):
            copies.setdefault(name, address)
    for address in copies.values():
        game.mem.poke(address, memchannel.encode(3, 100000))
    ch.cells.update(copies)
    ch.locator.found[ch.slot].addrs.update(copies)      # the located cells themselves are wrong
    assert isinstance(ch.post(1, [77], timeout_s=60), Timeout)
    ready(game, ch, limit_s=600)
    assert ch.locator.locates == locates + 1
    assert ch.cells == game.cells("GER")
    sources = [r["source"] for r in _journal(tmp_path) if r["kind"] == "attached"]
    assert sources[-2:] == ["reverify", "scan"], sources


def test_324_1218_a_starved_locate_raises_its_worker_to_normal_priority(tmp_path, monkeypatch):
    """#324 the locate starts below normal; when its read rate projects a locate longer than
    PROMOTE_PROJECTED_S it raises itself to normal priority once, so a loaded PC takes about
    the normal-priority time (21 s on the 12-18 game) and not 234 s. (Chunks are shrunk so the
    fake's 13 MB has as many reads per second of scan as the 8 GB game has with 4 MB chunks.)"""
    monkeypatch.setattr(varnodes, "CHUNK", 64 << 10)
    game = _game(seed=49, scan_s=SLOW_SCAN_S, scan_s_normal=NORMAL_SCAN_S)
    loc = memchannel.Locator(game.mem, clock=game.clock(), sleep=game.sleeper(),
                             set_priority=game.set_priority)
    ch = channel(game, "GER", run_dir=tmp_path, locator=loc)
    took = ready(game, ch, limit_s=600)
    assert game.priorities == [-1, 0], game.priorities
    assert loc.reports[-1]["scan_s"] < memchannel.PROMOTE_AFTER_S + NORMAL_SCAN_S * 1.5, loc.reports[-1]
    assert took < 60, took


def test_324_1218_an_unloaded_locate_stays_below_normal(tmp_path):
    """#324 a locate going at the normal rate is never raised: the game keeps its priority."""
    game = _game(seed=51, scan_s=NORMAL_SCAN_S, scan_s_normal=NORMAL_SCAN_S)
    loc = memchannel.Locator(game.mem, clock=game.clock(), sleep=game.sleeper(),
                             set_priority=game.set_priority)
    ch = channel(game, "GER", run_dir=tmp_path, locator=loc)
    ready(game, ch, limit_s=600)
    assert game.priorities == [-1], game.priorities


@pytest.mark.skipif(sys.platform != "win32", reason="thread priorities are Windows only")
def test_324_1218_the_locate_worker_really_runs_below_normal():
    """#324 the threaded locate's own thread reads memory at THREAD_PRIORITY_BELOW_NORMAL. The
    12-17/12-18 helper called SetThreadPriority without ctypes handle types, so the call failed
    (ERROR_INVALID_HANDLE) and every locate ran at normal priority: 12-18's 234 s locate was
    not a below-normal worker starving."""
    import ctypes
    import threading
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentThread.restype = wintypes.HANDLE
    k.GetThreadPriority.argtypes = (wintypes.HANDLE,)
    k.GetThreadPriority.restype = ctypes.c_int
    game = FakeGame(("GER",), seed=53)
    game.advance(3)
    seen = []
    real = game.mem.read

    def read(address, size):
        if threading.current_thread().name == "memchannel-locate":
            seen.append(k.GetThreadPriority(k.GetCurrentThread()))
        return real(address, size)
    game.mem.read = read
    loc = memchannel.Locator(game.mem, threaded=True)
    assert loc.want(modgen.mb_slot("GER"))[0] == "pending"
    loc._thread.join(60)
    assert loc.want(modgen.mb_slot("GER"))[0] == "ok"
    assert seen and set(seen) == {-1}, sorted(set(seen))
    assert loc.reports[-1]["priority"] == "below normal"
