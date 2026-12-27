"""#1136: in live run P9 FRA's channel never attached: GER's seq node sat nearer FRA's beacon
than FRA's own, so the nearest-beacon rule kept two seq nodes for slot 3 and every 40 GB locate
refused the slot. The nodes below are a read-only dump of that game (hoi4.exe 42440), taken twice
5 s apart, of every mailbox node within 64 MB of FRA's beacon."""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from hoi4_harness import modgen, varnodes
from test_varnodes_324 import Buffer

DUMP = json.loads((Path(__file__).parent / "fixtures" / "p9_seq" / "slot3_nodes.json").read_text())
BASE = 0x12670800000                    # 16 MB from here holds both beacons' 4 MB windows
GER, FRA = 1, 3
GER_BEACON, FRA_BEACON = 0x12670d62518, 0x12671072518
SEQ = "llmb_mb_seq"
FRA_SEQ, GER_SEQ = 0x126712393d8, 0x12670f293d8


def game(read: int = 0, extra: dict[int, tuple[str, int]] | None = None) -> Buffer:
    data = bytearray(16 << 20)
    rows = [(n, int(r["addr"], 16), r["raw"]) for n, v in DUMP["reads"][read]["nodes"].items() for r in v]
    rows += [(n, a, raw) for a, (n, raw) in (extra or {}).items()]
    for name, addr, raw in rows:
        at = addr - 32 - BASE
        data[at:at + 40] = varnodes.node_pattern(name) + struct.pack("<q", raw)
    return Buffer(data, base=BASE)


def own(slot: int, read: int = 0) -> dict[str, int]:
    """The dump's nodes of ``slot``: the half of each name's pair on that beacon's side."""
    beacon = {GER: GER_BEACON, FRA: FRA_BEACON}[slot]
    out = {}
    for name in varnodes.CELL_NAMES:
        addrs = [int(r["addr"], 16) for r in DUMP["reads"][read]["nodes"][name]]
        out[name] = min(addrs) if beacon == GER_BEACON else max(addrs)
    return out


def test_1136_the_p9_dump_shows_gers_seq_nearer_fras_beacon_than_fras_own():
    assert abs(GER_SEQ - FRA_BEACON) < abs(GER_SEQ - GER_BEACON)
    assert abs(FRA_SEQ - FRA_BEACON) < 4 << 20


@pytest.mark.parametrize("read", [0, 1])
def test_1136_fras_slot_attaches_to_its_own_nodes_in_the_p9_layout(read):
    report = varnodes.locate_mailboxes(game(read), [FRA])
    assert FRA not in report.rejected
    assert report.cells[FRA].addrs[SEQ] == FRA_SEQ
    assert report.cells[FRA].addrs == own(FRA, read)


def test_1136_one_locate_gives_ger_and_fra_each_their_own_nodes():
    report = varnodes.locate_mailboxes(game())
    assert report.rejected == {}
    assert report.cells[GER].addrs == own(GER)
    assert report.cells[FRA].addrs == own(FRA)


def test_1136_a_value_belongs_to_one_slot_and_one_register_only():
    scale = 100000
    i = varnodes.REGISTERS.index(SEQ)
    low = modgen.DISC_BASE + modgen.DISC_SLOT * FRA + modgen.DISC_STRIDE * i
    assert low == 203130
    for k in range(modgen.DISC_STRIDE):
        assert varnodes.owns(SEQ, (low + k) * scale, FRA, scale)
        assert not varnodes.owns(SEQ, (low + k) * scale, GER, scale)
        assert not varnodes.owns("llmb_mb_ack", (low + k) * scale, FRA, scale)
    assert not varnodes.owns(SEQ, (low + modgen.DISC_STRIDE) * scale, FRA, scale)
    assert not varnodes.owns(SEQ, 124 * scale, FRA, scale)                  # GER's live value
    assert not varnodes.owns(SEQ, (low * scale) + 1, FRA, scale)            # not a whole number


def test_1136_two_nodes_holding_the_slots_values_are_rejected_not_guessed():
    # a stale copy of FRA's seq, 1 MB before its beacon, holding a slot 3 discovery value too
    copy = FRA_BEACON - (1 << 20) + 8
    report = varnodes.locate_mailboxes(game(extra={copy: (SEQ, 203135 * 100000)}), [FRA])
    assert FRA not in report.cells
    why = report.rejected[FRA]
    assert SEQ in why and "2 holding this slot's values" in why
    assert hex(copy) in why and hex(FRA_SEQ) in why


def test_1136_a_slot_in_discovery_never_takes_a_neighbours_register_as_nearest():
    # FRA's seq unreadable: GER's seq is then the one seq node nearest FRA's beacon, and the
    # nearest rule alone would have taken it (a write to GER's mailbox)
    data = game()
    at = FRA_SEQ - 32 - BASE
    data.data[at:at + 40] = bytes(40)
    report = varnodes.locate_mailboxes(data, [FRA])
    assert FRA not in report.cells
    why = report.rejected[FRA]
    assert why.startswith(f"no single node for {SEQ} near the beacon at {hex(FRA_BEACON)}")
    assert f"slot {FRA} is in discovery" in why and hex(GER_SEQ) in why


def test_1136_a_rejection_says_how_many_candidates_each_register_had():
    # GER's and FRA's seq both hold slot 3's values: two candidates, both listed
    report = varnodes.locate_mailboxes(game(extra={GER_SEQ: (SEQ, 203140 * 100000)}), [FRA])
    why = report.rejected[FRA]
    assert why.startswith(f"no single node for {SEQ} near the beacon at {hex(FRA_BEACON)}")
    assert "2 node(s) within" in why and "2 holding this slot's values" in why
