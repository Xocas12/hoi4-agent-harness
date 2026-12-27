"""#1148: in the vanilla full game V1-A, 8 s after SOV (slot 5) attached, its llmb_mb_h node was
freed and made again 48 bytes on (GER's h and op did the same; ENG's ack). The re-find then saw
two seq nodes nearest SOV's unmoved beacon, SOV's own (confirmed seconds before) and ENG's, and
refused the slot in every locate: SOV stayed offline with 169 orders queued.

The memory below is rebuilt from that game's files: the shared cell cache the responders wrote
(slots 1 GER, 2 ENG, 3 FRA) and SOV's attach row from its memchannel.jsonl."""

from __future__ import annotations

import json
import shutil
import struct
from pathlib import Path

from hoi4_harness import memchannel, modgen, varnodes
from hoi4_harness.varnodes import BEACON, CELL_NAMES, DISC, ON, SLOT, H
from test_varnodes_324 import Buffer

HERE = Path(__file__).parent / "fixtures" / "v1a_reattach"
CACHE = json.loads((HERE / "memcells.json").read_text())
SOV_ROW = json.loads((HERE / "sov.json").read_text())
SOV = 5
SCALE = SOV_ROW["attached"]["scale"]
BASE = 0x15843800000
HOUR = 300                                   # every country's h is the same hour
MOVED = 0x30                                 # V1-A: GER's h and op each moved 48 bytes


def cells_of(slot: int) -> dict[str, int]:
    if slot == SOV:
        return {n: int(a, 16) for n, a in SOV_ROW["attached"]["cells"].items()}
    return {n: int(a, 16) for n, a in CACHE["slots"][str(slot)]["addrs"].items()}


SLOTS = (1, 2, 3, SOV)                       # slot 64 sits 140 MB away, outside every window
SOV_SEQ, ENG_SEQ = cells_of(SOV)["llmb_mb_seq"], cells_of(2)["llmb_mb_seq"]


def game(h_moved: bool = True) -> tuple[Buffer, dict[str, int]]:
    """Run mode: registers hold ordinary values, nobody's discovery values."""
    data = bytearray(16 << 20)
    sov_now = cells_of(SOV)
    if h_moved:
        sov_now[H] += MOVED
    for slot in SLOTS:
        cells = sov_now if slot == SOV else cells_of(slot)
        values = {name: 0 for name in CELL_NAMES}
        values.update({BEACON: modgen.BEACON_BASE + modgen.BEACON_SLOT * slot + HOUR, H: HOUR,
                       SLOT: slot, ON: 1, DISC: 0, "llmb_mb_seq": 11 if slot == SOV else 40 + slot,
                       "llmb_mb_ack": 11 if slot == SOV else 40 + slot})
        for name, addr in cells.items():
            at = addr - 32 - BASE
            data[at:at + 40] = varnodes.node_pattern(name) + struct.pack("<q", values[name] * SCALE)
    return Buffer(data, base=BASE), sov_now


def known(with_sov: bool = True) -> dict[int, dict[str, int]]:
    out = {s: cells_of(s) for s in (1, 2, 3)}
    if with_sov:
        out[SOV] = cells_of(SOV)
    return out


def test_1148_the_v1a_refind_is_refused_without_what_this_game_confirmed():
    mem, _ = game()
    report = varnodes.locate_mailboxes(mem, [SOV], near=cells_of(SOV)[BEACON])
    assert SOV not in report.cells
    why = report.rejected[SOV]
    assert why.startswith(f"no single node for llmb_mb_seq near the beacon at {cells_of(SOV)[BEACON]:#x}")
    assert hex(SOV_SEQ) in why and hex(ENG_SEQ) in why             # V1-A's two candidates


def test_1148_the_refind_keeps_sovs_confirmed_cells_and_finds_the_moved_h():
    mem, now = game()
    report = varnodes.locate_mailboxes(mem, [SOV], near=cells_of(SOV)[BEACON], known_cells=known())
    assert report.rejected == {}
    assert report.cells[SOV].addrs == now
    assert report.cells[SOV].addrs["llmb_mb_seq"] == SOV_SEQ
    assert report.passes == ["beacon:near"]                       # no 9 GB all-memory pass


def test_1148_with_sov_dropped_from_the_cache_enGs_confirmed_seq_is_still_left_out():
    # after the first rejection SOV's own entry left the cache; ENG's confirmed seq alone settles it
    mem, now = game()
    report = varnodes.locate_mailboxes(mem, [SOV], near=cells_of(SOV)[BEACON],
                                       known_cells=known(with_sov=False))
    assert report.cells[SOV].addrs["llmb_mb_seq"] == SOV_SEQ
    assert report.cells[SOV].addrs == now


def test_1148_another_slots_confirmed_node_is_never_taken_even_when_nearest():
    mem, _ = game()
    sov_only = {2: {"llmb_mb_seq": SOV_SEQ}}      # pretend SOV's seq address were ENG's
    report = varnodes.locate_mailboxes(mem, [SOV], near=cells_of(SOV)[BEACON], known_cells=sov_only)
    assert report.cells.get(SOV) is None or report.cells[SOV].addrs["llmb_mb_seq"] != SOV_SEQ


def test_1148_the_locator_reuses_the_games_cache_for_a_refind(tmp_path):
    mem, now = game()
    cache = memchannel.CellCache(tmp_path, 0, 0)
    shutil.copyfile(HERE / "memcells.json", cache.path)
    loc = memchannel.Locator(mem, cache_dir=tmp_path, slots=[SOV])
    status, cells = loc.want(SOV, near=cells_of(SOV)[BEACON])
    assert status == "ok", loc.rejected
    assert cells.addrs == now


def test_1148_a_rejected_slot_keeps_its_confirmed_cells_in_the_cache(tmp_path):
    cache = memchannel.CellCache(tmp_path, 0, 0)
    c = varnodes.Cells(SOV, SCALE, cells_of(SOV))
    cache.save({SOV: c}, t=1.0)
    cache.save({}, drop=[SOV], t=2.0)
    assert SOV not in cache.load()
    assert cache.load_confirmed()[SOV] == cells_of(SOV)


class _Writable(Buffer):
    def write(self, address: int, data: bytes) -> None:
        self.writes = getattr(self, "writes", []) + [(address, bytes(data))]
        off = address - self.base
        self.data[off:off + len(data)] = data


def test_1148_still_ambiguous_the_proven_beacon_is_asked_to_rediscover_and_nothing_else_written():
    mem, _ = game()
    mem.__class__ = _Writable
    beacon = cells_of(SOV)[BEACON]
    report = varnodes.locate_mailboxes(mem, [SOV], near=beacon)          # nothing known: refused
    assert memchannel.rejected_beacon(report, SOV) == beacon
    ch = memchannel.MemChannel(mem, "SOV", lambda: [], None)
    ch._ask_rediscovery(beacon)
    assert getattr(mem, "writes", []) == []             # seen once: not yet proven to move
    at = beacon - BASE
    later = modgen.BEACON_BASE + modgen.BEACON_SLOT * SOV + HOUR + 1
    mem.data[at:at + 8] = struct.pack("<q", later * SCALE)
    ch._ask_rediscovery(beacon)                         # the next hour: it moves, it is live
    assert mem.writes == [(beacon, struct.pack("<q", modgen.MB_REDISCOVER * SCALE))]
    ch._ask_rediscovery(beacon)
    assert len(mem.writes) == 1                         # once per failure chain
