"""#1096: the locate child classifies beacons with the parent's slot table.

Live 12-27 in KaiserreduX the installed slot table had 413 tags (GER 1, FRA 3, RUS 341). The
responder loaded it, but the locate runs in a child process (``python -m hoi4_harness.memlocate``,
#423), and a new process starts with the committed 112-tag table. ``classify_beacon`` drops a beacon
past the table's end, so the child found GER and FRA and never RUS: "no beacon node for slot 341",
three locates of about 20 GB each, while game.log held 85 ``mb|disc|tag=RUS|slot=341`` lines.

The child here runs in this process, so its fresh state is made explicit: the committed table is
put back before ``memlocate.main`` runs, as a new process would have it.
"""

from __future__ import annotations

import io
import json
import subprocess
from contextlib import redirect_stdout
from types import SimpleNamespace

import pytest

from hoi4_harness import memchannel, memlocate, modgen, varnodes
from hoi4_harness.fakememgame import FakeGame


def _table(size: int, at: dict[str, int]) -> tuple[str, ...]:
    """A playset-sized slot table with the given tags at the given slots (1-based)."""
    filler = (f"Z{i // 36:01d}{'0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'[i % 36]}" for i in range(10_000))
    table: list[str | None] = [None] * size
    for tag, slot in at.items():
        table[slot - 1] = tag
    taken = set(at)
    for i, tag in enumerate(table):
        if tag is None:
            tag = next(t for t in filler if t not in taken)
            taken.add(tag)
            table[i] = tag
    return tuple(table)


@pytest.fixture
def playset_table():
    before = modgen.slot_table()
    modgen.use_slot_tags(_table(413, {"GER": 1, "FRA": 3, "SWE": 256, "RUS": 341}))
    yield
    modgen.use_slot_tags(before)


def _game(tags, seed):
    """A fake game whose mod numbers the slots by the playset's table, as the install writes it."""
    game = FakeGame(tags, seed=seed, rate=2.0, extra_texts=[modgen.mailbox_slots(modgen.slot_table())])
    for tag in tags:
        assert game.vm.countries[tag], tag
    return game


def _child_as_a_new_process(game, ran):
    def fake_run(cmd, **kw):
        assert cmd[1:3] == ["-m", "hoi4_harness.memlocate"]
        ran.append(cmd)
        parent = modgen.slot_table()
        modgen.use_slot_tags(modgen.MB_SLOT_TAGS)          # what a fresh process starts with
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                memlocate.main(cmd[3:], opener=lambda pid: game.mem)
        finally:
            modgen.use_slot_tags(parent)
        return SimpleNamespace(stdout=out.getvalue(), returncode=0)
    return fake_run


@pytest.mark.parametrize("tag", ["SWE", "RUS"])        # slot 256 (above 255) and 341 (above 340)
def test_1096_the_child_locate_finds_a_beacon_past_the_committed_table(tmp_path, monkeypatch,
                                                                       playset_table, tag):
    assert modgen.mb_slot(tag) > len(modgen.MB_SLOT_TAGS)
    game = _game(("GER", "FRA", tag), seed=7)
    game.advance(3)
    ran = []
    monkeypatch.setattr(subprocess, "run", _child_as_a_new_process(game, ran))
    loc = memchannel.Locator(game.mem, cache_dir=tmp_path, threaded=False, isolated=True,
                             slots=[modgen.mb_slot(t) for t in ("GER", "FRA", tag)])
    status, cells = loc.want(modgen.mb_slot(tag))
    assert ran, "the locate did not run in a child"
    assert status == "ok", loc.rejected
    assert cells.addrs == game.cells(tag)
    for other in ("GER", "FRA"):                         # the low slots are still found
        assert loc.want(modgen.mb_slot(other))[0] == "ok"


def test_1096_the_child_is_given_the_parents_table(playset_table):
    loc = memchannel.Locator(SimpleNamespace(pid=1, create_time=0), threaded=False, isolated=True)
    cmd = loc._child_command(None, None, -1e300, 341, [341])
    given = [c for c in cmd if c.startswith("--slot-tags=")]
    assert given and tuple(given[0].split("=", 1)[1].split(",")) == modgen.slot_table()
    assert given[0].split("=", 1)[1].split(",")[340] == "RUS"


def test_1096_a_slot_asked_for_counts_past_the_table_and_an_unasked_one_does_not():
    assert len(modgen.slot_table()) < 341                # the committed table
    for slot in (256, 341):
        raw = (varnodes.beacon_low(slot) + 17) * 100000
        assert varnodes.classify_beacon(raw, [slot]) == (slot, 100000)
        assert varnodes.classify_beacon(raw) is None
    past = (varnodes.beacon_low(modgen.MB_MAX_SLOTS + 1) + 1) * 100000
    assert varnodes.classify_beacon(past, [modgen.MB_MAX_SLOTS + 1]) is None


def test_1096_the_child_answers_on_its_own_command_line(tmp_path, playset_table):
    game = _game(("GER", "RUS"), seed=3)
    game.advance(3)
    table = ",".join(modgen.slot_table())
    modgen.use_slot_tags(modgen.MB_SLOT_TAGS)              # the child's fresh state
    out = io.StringIO()
    with redirect_stdout(out):
        code = memlocate.main(["--pid", str(game.mem.pid), "--cache-dir", str(tmp_path),
                               f"--slot-tags={table}"], opener=lambda pid: game.mem)
    answer = json.loads(out.getvalue().strip().splitlines()[-1])
    assert code == 0 and 341 in answer["found"] and 1 in answer["found"]
