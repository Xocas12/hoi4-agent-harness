"""#1145: one locate per game. In live run P9 three responders (GER, FRA, RUS) each scanned the
same 18-40 GB of hoi4.exe at once: RUS's pass stopped once its own slot was confirmed (the other
countries had not logged yet), and GER's and FRA's lock waits (180 s) ran out before the 200-354 s
passes they waited for, so each started its own."""

from __future__ import annotations

import subprocess
import sys
import time

from hoi4_harness import memchannel, modgen, responder, varnodes
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.memchannel import CellCache, Locator, Session
from memgame_helpers import session


def test_1145_a_responder_locates_for_every_llm_country_of_the_session(tmp_path):
    game = FakeGame(("GER", "FRA", "SOV"), seed=3, rate=2.0)
    s = session(game, ("GER",), tmp_path, peers=("FRA", "SOV"))
    assert s.locator.slots == sorted(modgen.mb_slot(t) for t in ("GER", "FRA", "SOV"))
    assert list(s.channels) == ["GER"]                # a channel only for its own country


def test_1145_the_other_responders_attach_from_the_first_ones_pass(tmp_path):
    game = FakeGame(("GER", "FRA", "SOV"), seed=3, rate=2.0)
    game.advance(3)
    first = session(game, ("GER",), tmp_path, peers=("FRA", "SOV"))
    first.locator.want(modgen.mb_slot("GER"))
    assert first.locator.locates == 1
    for tag in ("FRA", "SOV"):
        other = session(game, (tag,), tmp_path, peers=("GER",))
        status, cells = other.locator.want(modgen.mb_slot(tag))
        assert status == "ok" and cells.addrs == game.cells(tag)
        assert other.locator.locates == 0             # no scan of its own


def test_1145_a_slot_the_shared_pass_rejected_is_not_scanned_again_by_its_responder(tmp_path, monkeypatch):
    game = FakeGame(("GER", "FRA"), seed=3, rate=2.0)
    game.advance(3)
    fra = modgen.mb_slot("FRA")
    real = varnodes.check_cells
    monkeypatch.setattr(varnodes, "check_cells", lambda proc, cells: (
        (False, "llmb_mb_seq: forced for the test", {}) if cells.slot == fra else real(proc, cells)))
    first = Locator(game.mem, cache_dir=tmp_path, slots=[modgen.mb_slot("GER"), fra])
    first.want(modgen.mb_slot("GER"))
    assert fra in first.rejected
    second = Locator(game.mem, cache_dir=tmp_path, slots=[fra])
    second.cache_loads = 0
    status, why = second.want(fra, newer_than=-1.0)
    assert status == "fail" and "forced" in why
    assert second.locates == 0
    assert second.rejected_at[fra] == game.cells("FRA")[varnodes.BEACON]   # its retry goes near


def test_1145_a_found_slot_clears_its_old_rejection_in_the_cache(tmp_path):
    cache = CellCache(tmp_path, 1, 2)
    cache.save({}, rejected={3: ("no single node", 0x5000)}, t=10.0)
    assert cache.load_rejected() == {3: (10.0, "no single node", 0x5000)}
    cells = varnodes.Cells(3, 100000, {varnodes.BEACON: 0x5000}, {})
    cache.save({3: cells}, t=11.0)
    assert cache.load_rejected() == {} and 3 in cache.load()


def test_1145_the_lock_wait_covers_a_full_pass():
    # P9's full passes: 203 s (GER) and 354 s (FRA, wall)
    assert memchannel.LOCK_WAIT_S >= 2 * 354
    assert Locator(object()).lock_wait_s == memchannel.LOCK_WAIT_S


def test_1145_a_locate_holder_that_dies_frees_the_lock_at_once(tmp_path):
    holder = subprocess.Popen(
        [sys.executable, "-c",
         "import sys, time; from pathlib import Path; from hoi4_harness.memchannel import CellCache;"
         "lock = CellCache(Path(sys.argv[1]), 7, 1).lock(5, time.sleep, time.monotonic);"
         "print('held', flush=True); time.sleep(600)", str(tmp_path)],
        stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        cache = CellCache(tmp_path, 7, 1)
        assert cache.lock(0.5, time.sleep, time.monotonic) is None      # held by the other process
        holder.kill()
        holder.wait(10)
        t0 = time.monotonic()
        lock = cache.lock(memchannel.LOCK_WAIT_S, time.sleep, time.monotonic)
        assert lock is not None and time.monotonic() - t0 < 5
        lock.release()
    finally:
        if holder.poll() is None:
            holder.kill()


def test_1145_live_link_hands_the_session_its_peers(tmp_path, monkeypatch):
    got = {}

    def starter(**kw):
        got.update(kw)
        raise RuntimeError("stop here")
    pids = tmp_path / "pids.json"
    link = responder.LiveLink("GER", pid_files=[pids], save_dir=tmp_path, game_log=tmp_path / "game.log",
                              mod_dir=tmp_path, run_dir=tmp_path, starter=starter,
                              peers=("ger", "FRA", "SOV"))
    assert link.peers == ["FRA", "SOV"]
    monkeypatch.setattr(memchannel, "allowed_pids", lambda files: [4242])
    link.attach()
    assert got["tags"] == ["GER"] and got["peers"] == ["FRA", "SOV"]


def test_1145_session_accepts_peers_without_a_channel_for_them(tmp_path):
    game = FakeGame(("GER", "FRA"), seed=3, rate=2.0)
    s = Session(game.mem, ["GER"], game.new_lines, None, tmp_path, peers=["FRA"])
    assert set(s.channels) == {"GER"}


def test_1145_a_responder_self_checks_cells_from_the_shared_pass_before_any_write(tmp_path):
    game = FakeGame(("GER", "FRA"), seed=3, rate=2.0)
    game.advance(3)
    first = session(game, ("GER",), tmp_path, peers=("FRA",))
    first.locator.want(modgen.mb_slot("GER"))
    cache = first.locator.cache
    shared = cache.load()
    fra = shared[modgen.mb_slot("FRA")]
    ger_seq = game.cells("GER")["llmb_mb_seq"]
    fra.addrs["llmb_mb_seq"] = ger_seq                  # a wrong address in the shared cache
    cache.save(shared, t=fra.t)
    mark = len(game.mem.writes)
    other = session(game, ("FRA",), tmp_path, peers=("GER",))
    sleep = game.sleeper()
    for _ in range(100):
        other.poll()
        sleep(0.05)
    assert ger_seq not in {a for a, _ in game.mem.writes[mark:]}
    assert other.channels["FRA"].cells.get("llmb_mb_seq") != ger_seq
