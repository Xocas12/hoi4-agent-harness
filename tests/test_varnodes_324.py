"""#324: finding the mailbox cells by their variable-name nodes (varnodes.py), on byte buffers.

The layout was measured on the live 12-18 game (docs/live-channel.md, "Memory layout"): a variable is
a std::string with its name inline (16 bytes, size, capacity 15) followed by the value as an
int64 at scale 100000."""

from __future__ import annotations

import random
import struct

import pytest

from hoi4_harness import modgen, varnodes
from hoi4_harness.varnodes import BEACON, CELL_NAMES, SLOT, H, ReadStats

#: The 40 bytes at the GER beacon's value - 32 in the live game (pid 39488, 2026-12-18 02:40),
#: read with PROCESS_VM_READ only: "llmb_mb_beacon", size 14, capacity 15, 1001332 x 100000.
LIVE_BEACON = bytes.fromhex("6c6c6d625f6d625f626561636f6e0000" "0e00000000000000"
                            "0f00000000000000" "8060675017000000")


class Buffer:
    """A ProcessMemory over one bytearray at ``base``; pages in ``holes`` cannot be read."""

    def __init__(self, data: bytearray, base: int = 0x1_0000_0000, holes=()):
        self.data, self.base, self.holes = data, base, set(holes)
        self.reads: list[tuple[int, int]] = []

    def regions(self):
        return [(self.base, len(self.data))]

    def read(self, address: int, size: int) -> bytes:
        self.reads.append((address, size))
        off = address - self.base
        if off < 0 or off + size > len(self.data):
            return b""
        page = address - address % varnodes.PAGE
        while page < address + size:
            if page in self.holes:
                size = max(0, page - address)
                break
            page += varnodes.PAGE
        return bytes(self.data[off:off + size])


def node(name: str, value: float, scale: int = 100000) -> bytes:
    return varnodes.node_pattern(name) + struct.pack("<q", int(round(value * scale)))


def mailbox(slot: int, h: int, *, scale: int = 100000, disc: int = 0, slot_value: int | None = None,
            on: int = 1) -> dict[str, float]:
    values = {name: 0.0 for name in CELL_NAMES}
    values.update({BEACON: varnodes.beacon_low(slot) + h, H: h, "llmb_mb_on": on, "llmb_mb_disc": disc,
                   SLOT: slot if slot_value is None else slot_value})
    return values


def plant(data: bytearray, offset: int, values: dict[str, float], scale: int = 100000,
          stride: int = 56) -> dict[str, int]:
    """Each name's node, ``stride`` bytes apart from ``offset`` (8-aligned); value addresses."""
    out = {}
    for i, (name, value) in enumerate(values.items()):
        at = offset + i * stride
        data[at:at + 40] = node(name, value, scale)
        out[name] = at + 32
    return out


def test_324_the_pattern_matches_the_bytes_measured_in_the_live_game():
    assert varnodes.node_pattern(BEACON) == LIVE_BEACON[:32]
    raw = struct.unpack("<q", LIVE_BEACON[32:])[0]
    assert varnodes.classify_beacon(raw) == (1, 100000)          # GER is slot 1
    assert all(len(name) <= 15 for name in CELL_NAMES)          # every name is stored inline


def test_324_a_node_with_an_unaligned_header_is_not_a_hit():
    data = bytearray(4096)
    data[1003:1043] = node(BEACON, 1001005)
    data[2048:2088] = node(BEACON, 1001006)
    proc = Buffer(data)
    hits = varnodes.find_nodes(proc, [BEACON])[BEACON]
    assert [n.addr - proc.base for n in hits] == [2048 + 32]


@pytest.mark.parametrize("at", [56, 64, 72, 80, 88, 96])
def test_324_a_node_split_across_a_chunk_boundary_is_found(at):
    data = bytearray(256)
    data[at:at + 40] = node(BEACON, 1001005)
    proc = Buffer(data)
    hits = varnodes.find_nodes(proc, [BEACON], chunk=96)[BEACON]    # boundary inside the node
    assert [n.addr - proc.base for n in hits] == [at + 32]
    assert hits[0].raw == 1001005 * 100000


def test_324_a_page_that_fails_to_read_loses_at_most_4_kb_and_the_node_is_still_found():
    size = 64 << 10
    data = bytearray(random.Random(1).randbytes(size))
    proc = Buffer(data, holes={0x1_0000_0000 + 5 * varnodes.PAGE})
    values = mailbox(1, 5)
    addrs = plant(data, 6 * varnodes.PAGE + 8, values)
    stats = ReadStats()
    hits = varnodes.find_nodes(proc, CELL_NAMES, stats=stats, chunk=32 << 10)
    assert stats.bytes_lost == varnodes.PAGE and stats.chunk_failures == 1
    assert stats.bytes_read == size - varnodes.PAGE
    assert {name: [n.addr - proc.base for n in hits[name]] for name in CELL_NAMES} == \
        {name: [addrs[name]] for name in CELL_NAMES}


@pytest.mark.parametrize("scale", [100000, 1000])
def test_324_the_scale_is_calibrated_from_the_slot_node(scale):
    data = bytearray(1 << 20)
    plant(data, 4096, mailbox(5, 321, scale=scale), scale=scale)
    report = varnodes.locate_mailboxes(Buffer(data))
    assert list(report.cells) == [5] and report.cells[5].scale == scale


def test_324_the_self_check_rejects_h_disagreeing_with_the_beacon_and_a_wrong_slot():
    data = bytearray(12 << 20)                      # mailboxes far apart, as the live ones were
    good = plant(data, 4096, mailbox(1, 10))
    bad_h = mailbox(5, 10)
    bad_h[H] = 11
    plant(data, 4 << 20, bad_h)
    bad_slot = mailbox(7, 10, slot_value=8)
    plant(data, 8 << 20, bad_slot)
    report = varnodes.locate_mailboxes(Buffer(data))
    assert sorted(report.cells) == [1]
    assert report.cells[1].addrs == {k: v + 0x1_0000_0000 for k, v in good.items()}
    assert "h (11) disagrees" in report.rejected[5]
    assert "slot node holds 8" in report.rejected[7]


def test_324_the_switch_off_and_a_non_integer_register_fail_the_self_check():
    data = bytearray(12 << 20)
    plant(data, 4096, mailbox(1, 10, on=0))
    values = mailbox(5, 10)
    values["llmb_mb_a3"] = 0.5
    plant(data, 8 << 20, values)
    report = varnodes.locate_mailboxes(Buffer(data))
    assert report.cells == {}
    assert "switch" in report.rejected[1] and "llmb_mb_a3" in report.rejected[5]


def test_324_two_nodes_of_one_name_near_a_beacon_are_a_miss_not_a_guess():
    data = bytearray(1 << 20)
    plant(data, 4096, mailbox(1, 10))
    data[8192:8232] = node("llmb_mb_a4", 0)            # a second a4 node within 256 KB
    report = varnodes.locate_mailboxes(Buffer(data))
    assert report.cells == {} and "llmb_mb_a4" in report.rejected[1]


def test_324_guard_reads_the_name_back_before_a_write():
    data = bytearray(4096)
    addrs = plant(data, 512, {BEACON: 1001003.0})
    proc = Buffer(data, base=0)
    assert varnodes.guard(proc, addrs[BEACON], BEACON) == 1001003 * 100000
    assert varnodes.guard(proc, addrs[BEACON], "llmb_mb_seq") is None
    data[512:520] = b"\x10" * 8                         # the allocator's free-list pointer
    assert varnodes.guard(proc, addrs[BEACON], BEACON) is None


def test_324_beacon_ranges_fit_every_slot_at_every_scale():
    top = len(modgen.MB_SLOT_TAGS)
    for scale in varnodes.SCALES:
        assert varnodes.classify_beacon((varnodes.beacon_low(top) + 999) * scale) == (top, scale)
    assert varnodes.classify_beacon(0) is None
    assert varnodes.classify_beacon(7 * 100000) is None
