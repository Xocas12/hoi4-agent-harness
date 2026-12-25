"""#324: the live channel attaches at every game speed, from discovery mode and from run mode,
within a stated bound, and never picks a decoy copy of a name.

The fake game is the 12-18 measurement: variable nodes with the name inline and an int64 x100000
value, thousands of copies of the names elsewhere, a scan of all memory that takes 21 s (as on
the live game) while the game runs on, and game.log lines that reach the reader 0.4-4 s late,
sometimes in bursts held back another 4 s.

Bound (docs/live-channel.md): attach <= the log's lag (no scan before the first line, r2-attach)
+ locate + 2 game hours (ending discovery) + echo (1 game hour + the log's lag, at most 8 s with
a burst), measured on the virtual clock."""

from __future__ import annotations

import struct

import pytest

from hoi4_harness import modgen
from hoi4_harness.fakememgame import FakeGame
from memgame_helpers import session, session_ready

RATES = (0.3, 1.0, 3.2, 10.0, 40.0)
SCAN_S = 21.0
LAG = (0.4, 4.0)
MAX_LAG_S = LAG[1] * 2                   # a burst holds a batch back one more maximum lag


def _game(rate: float, mode: str, seed: int = 3) -> FakeGame:
    game = FakeGame(("GER", "SOV"), seed=seed, rate=rate, scan_s=SCAN_S, log_lag=LAG, bursts=True)
    game.advance(2 if mode == "disc" else modgen.MB_DISC_MAX_HOURS + 5)
    return game


@pytest.mark.parametrize("mode", ["disc", "run"])
@pytest.mark.parametrize("rate", RATES)
def test_324_attaches_at_every_speed_from_disc_and_run_mode_within_the_bound(rate, mode, tmp_path):
    game = _game(rate, mode)
    in_disc = game.value("GER", "llmb_mb_disc") == 1
    assert in_disc == (mode == "disc")
    s = session(game, ("GER", "SOV"), tmp_path)
    took = session_ready(game, s, limit_s=300)
    locate = s.locator.reports[-1]
    bound = MAX_LAG_S + locate["scan_s"] + (2 + 1) / rate + MAX_LAG_S + 0.5
    assert took <= bound, (took, bound, locate)
    assert s.locator.locates == 1                          # one scan served both countries
    for tag in ("GER", "SOV"):
        ch = s.channels[tag]
        assert ch.cells == game.cells(tag)
        assert game.value(tag, "llmb_mb_disc") == 0      # discovery ended (or had timed out)
        assert ch.metrics["attaches"] == 1 and ch.metrics["backoffs"] == 0
    if mode == "disc" and rate * locate["scan_s"] < modgen.MB_DISC_MAX_HOURS:
        assert any("|mb|run|tag=GER" in line and "dh=720" not in line for line in game.vm.log)


def test_324_attach_bound_numbers_for_the_docs(tmp_path):
    """The table in docs/live-channel.md: virtual seconds to attach per speed, with a 21 s locate."""
    seen = {}
    for rate in RATES:
        game = _game(rate, "run", seed=11)
        s = session(game, ("GER",), None)
        seen[rate] = round(session_ready(game, s, limit_s=300), 1)
    # no lower bound of SCAN_S since #370: the beacon pass stops once the wanted beacon is confirmed;
    # the gate adds up to one log lag before the scan starts
    assert all(t <= MAX_LAG_S + SCAN_S * 1.4 + 3 / r + MAX_LAG_S for r, t in seen.items()), seen
    print("attach seconds by game hours per second:", seen)


def test_324_distant_decoy_copies_of_the_names_are_never_chosen(tmp_path):
    game = _game(3.2, "run", seed=17)
    s = session(game, ("GER", "SOV"), tmp_path)
    session_ready(game, s)
    real = set(game.cells("GER").values()) | set(game.cells("SOV").values())
    chosen = {a for ch in s.channels.values() for a in ch.cells.values()}
    assert chosen == real and not chosen & set(game.decoy_nodes)
    assert {a for a, _ in game.mem.writes} <= real
    # the decoys were there to be chosen: full-header copies, some with in-range beacon values
    beacons = [a for a in game.decoy_nodes
               if game.mem.peek(a - 32, 14) == b"llmb_mb_beacon"
               and 1_000_000 * 100000 <= struct.unpack("<q", game.mem.peek(a, 8))[0] < 1_200_000 * 100000]
    assert len(beacons) >= 2


def test_324_two_countries_resolve_to_their_own_slots(tmp_path):
    game = FakeGame(("GER", "SOV", "POL"), seed=23, rate=2.0, scan_s=SCAN_S)
    game.advance(3)
    s = session(game, ("SOV", "POL"), tmp_path)             # GER is in the game, not ours
    session_ready(game, s)
    for tag in ("SOV", "POL"):
        assert s.channels[tag].cells == game.cells(tag)
        assert s.channels[tag].slot == modgen.mb_slot(tag)
    assert not set(game.cells("GER").values()) & {a for a, _ in game.mem.writes}


def test_324_the_12_17_value_encodings_never_match_a_node_layout_cell():
    """Negative control: the encodings the 12-17 helper searched (i32/i64 x1000, f32, f64) find
    no beacon cell in this memory, as they found none live; the node search does."""
    import numpy as np

    game = _game(1.0, "run", seed=29)
    beacon = game.cells("GER")["llmb_mb_beacon"]
    lo, hi = 1_001_000, 1_002_000
    hits = set()
    for base, size in game.mem.regions():
        data = game.mem.peek(base, size)
        for dtype, scale in (("<i4", 1000), ("<i8", 1000), ("<f4", 1), ("<f8", 1)):
            arr = np.frombuffer(data, dtype=dtype, count=len(data) // np.dtype(dtype).itemsize)
            with np.errstate(all="ignore"):
                values = arr.astype("f8") / scale
            idx = np.flatnonzero((values >= lo) & (values < hi) & (values == np.floor(values)))
            hits |= {base + int(i) * np.dtype(dtype).itemsize for i in idx}
    assert beacon not in hits and beacon - 4 not in hits and beacon + 4 not in hits
    from hoi4_harness import varnodes

    found = varnodes.find_nodes(game.mem, ["llmb_mb_beacon"])["llmb_mb_beacon"]
    assert beacon in [n.addr for n in found]
