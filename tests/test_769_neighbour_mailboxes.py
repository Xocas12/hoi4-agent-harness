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
