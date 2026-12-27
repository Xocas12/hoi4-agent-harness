"""#769: with three LLM countries only ENG's live channel attached in rehearsal 10 S5.

GER's and SOV's beacon nodes sat 49 KB apart (0x17a9bb16a68 and 0x17a9bb22ce8) and their values
moved with ENG's live beacon in every one of the 12 locates, so they were live, not frozen
copies. Every country has a node of each register name, so both windows held two nodes of
each name and both mailboxes were refused as "copies". Byte buffers laid out the same way."""

from __future__ import annotations

from hoi4_harness import varnodes
from hoi4_harness.varnodes import BEACON, SLOT
from test_varnodes_324 import Buffer, mailbox, node, plant

GER, ENG, SOV = 1, 2, 5
#: S5's distance between GER's and SOV's beacons.
APART = 0x17a9bb22ce8 - 0x17a9bb16a68
#: Registers spread over about 22 KB after the beacon, as ENG's were in S5.
STRIDE = 1400


def game() -> tuple[bytearray, dict[int, dict[str, int]]]:
    data = bytearray(8 << 20)
    at = {GER: 1 << 20, SOV: (1 << 20) + APART, ENG: 6 << 20}
    cells = {slot: plant(data, offset, mailbox(slot, 194), stride=STRIDE)
             for slot, offset in at.items()}
    return data, cells


def test_769_two_countries_mailboxes_49_kb_apart_both_attach():
    data, cells = game()
    report = varnodes.locate_mailboxes(Buffer(data, base=0))
    assert sorted(report.cells) == [GER, ENG, SOV]
    for slot in (GER, SOV, ENG):
        assert report.cells[slot].addrs == cells[slot]
        assert report.rejected.get(slot) is None


def test_769_each_country_gets_its_own_slot_node_not_the_neighbours():
    data, cells = game()
    report = varnodes.locate_mailboxes(Buffer(data, base=0), [GER])
    assert report.cells[GER].addrs[SLOT] == cells[GER][SLOT]
    report = varnodes.locate_mailboxes(Buffer(data, base=0), [SOV])
    assert report.cells[SOV].addrs[SLOT] == cells[SOV][SLOT]


def test_769_the_locate_report_names_the_node_taken_and_why_the_others_were_refused():
    data, cells = game()
    data[3 << 20:(3 << 20) + 40] = node(BEACON, varnodes.beacon_low(GER) + 120)   # a frozen copy
    report = varnodes.locate_mailboxes(Buffer(data, base=0))
    summary = report.summary()
    assert summary["took"][str(GER)] == hex(cells[GER][BEACON])
    rows = {row["beacon"]: row for row in summary["weighed"][str(GER)]}
    assert rows[hex(cells[GER][BEACON])] == {"beacon": hex(cells[GER][BEACON]), "took": True,
                                             "why": ""}
    copy = rows[hex((3 << 20) + 32)]
    assert copy["took"] is False and "copy" in copy["why"]
    assert summary["took"][str(SOV)] == hex(cells[SOV][BEACON])


def test_769_a_stray_second_node_nearest_the_beacon_is_still_a_miss():
    data, cells = game()
    stray = cells[GER]["llmb_mb_a4"] - 32 + 8 * 40                     # beside GER's own a4
    data[stray:stray + 40] = node("llmb_mb_a4", 0)
    report = varnodes.locate_mailboxes(Buffer(data, base=0), [GER])
    assert GER not in report.cells and "llmb_mb_a4" in report.rejected[GER]


#: The register offsets from each beacon measured in the 12-27 rig run (pid 41376, three LLM
#: countries from the 1939 start): GER's and SOV's beacons 49,792 bytes apart, and SOV's ack
#: 25,680 bytes before its beacon, 24,112 after GER's (nearer GER's than its own).
LIVE_1227 = {
    GER: {"op": 6960, "a0": -12528, "a1": 6816, "a2": -22992, "a3": -3552, "a4": 8400, "a5": -21408,
          "a6": -2016, "a7": 17280, "seq": -4464, "ack": -25632, "spare": -8784, "h": -9312,
          "slot": -7968, "on": -3360, "disc": -624},
    SOV: {"op": 6960, "a0": -12480, "a1": 6816, "a2": -22992, "a3": -3504, "a4": 8448, "a5": -21264,
          "a6": -1920, "a7": 17328, "seq": -4464, "ack": -25680, "spare": -8880, "h": -9312,
          "slot": -8064, "on": -3360, "disc": -624},
}


def live_1227_game() -> tuple[bytearray, dict[int, dict[str, int]]]:
    data = bytearray(8 << 20)
    beacons = {GER: (2 << 20) + 0xb8, SOV: (2 << 20) + 0xb8 + 49792}
    cells = {}
    for slot, at in beacons.items():
        values = mailbox(slot, 618)
        addrs = {BEACON: at}
        data[at - 32:at + 8] = node(BEACON, values[BEACON])
        for short, off in LIVE_1227[slot].items():
            name = "llmb_mb_" + short
            data[at + off - 32:at + off + 8] = node(name, values[name])
            addrs[name] = at + off
        cells[slot] = addrs
    cells[ENG] = plant(data, 6 << 20, mailbox(ENG, 618), stride=STRIDE)
    return data, cells


def test_769_a_neighbours_register_past_the_midpoint_is_shared_out_jointly():
    data, cells = live_1227_game()
    report = varnodes.locate_mailboxes(Buffer(data, base=0))
    assert sorted(report.cells) == [GER, ENG, SOV], report.rejected
    for slot in (GER, SOV, ENG):
        assert report.cells[slot].addrs == cells[slot]
    assert report.cells[GER].windows["llmb_mb_ack"] == "joint"
    assert report.cells[SOV].windows["llmb_mb_ack"] == "joint"


def test_769_one_country_asking_alone_still_gets_its_own_ack():
    data, cells = live_1227_game()
    for slot in (GER, SOV):
        report = varnodes.locate_mailboxes(Buffer(data, base=0), [slot])
        assert report.cells[slot].addrs["llmb_mb_ack"] == cells[slot]["llmb_mb_ack"], report.rejected


def test_769_a_stray_third_ack_in_the_pair_is_still_a_miss():
    data, cells = live_1227_game()
    stray = cells[GER]["llmb_mb_ack"] + 4000
    data[stray - 32:stray + 8] = node("llmb_mb_ack", 0)
    report = varnodes.locate_mailboxes(Buffer(data, base=0))
    assert GER not in report.cells and SOV not in report.cells
