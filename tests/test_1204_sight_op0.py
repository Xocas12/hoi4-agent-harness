"""#1204: a sight read dispatched as op 0 after the take-back did not run: every read logs its
``sight|q=<seq>`` line first, and none came. V1-B GER seq 11218 was journalled "may have run" and
the POL read was lost."""

from __future__ import annotations

import json

from hoi4_harness import memchannel
from hoi4_harness.memchannel import Timeout
from memgame_helpers import acks
from test_496_live_sight import make_game, sight_for


def _race(g, s):
    """Pause, and let one hour run just after the helper zeroes the op cell: the seq goes out
    with op 0. The game runs again afterwards. Returns the undo."""
    op_cell = s.channels["GER"].cells[memchannel.OP]
    real_write = g.mem.write
    raced = []

    def write(address, data):
        real_write(address, data)
        if not raced and address == op_cell and memchannel.decode(data, 100000) == 0:
            raced.append(True)
            g.advance(1)
            g.resume()

    g.mem.write = write
    g.pause()
    return lambda: setattr(g.mem, "write", real_write)


def _journal(tmp_path):
    return [json.loads(line) for path in (tmp_path / "run").rglob("memchannel.jsonl")
            for line in path.read_text(encoding="utf-8").splitlines()]


def test_1204_a_sight_read_dispatched_as_op_0_is_retracted(tmp_path):
    g, s = make_game(tmp_path)
    undo = _race(g, s)
    got = s.post("GER", "world_sight.country", {"of": "SOV"}, timeout_s=2.0)
    undo()
    assert isinstance(got, Timeout) and got.retracted, got
    assert any(f"seq={got.seq}|op=0|" in line for line in acks(g, "GER"))
    row, = [r for r in _journal(tmp_path) if r["kind"] == "timeout"]
    assert row["retracted"] is True and "no sight line" in row["why"]


def test_1204_the_lost_read_is_posted_again(tmp_path):
    g, s = make_game(tmp_path)
    undo = _race(g, s)
    out = sight_for(g, s).look("SOV")
    undo()
    assert "country" in out and out["source"].startswith("live query"), out
    assert [r["kind"] for r in _journal(tmp_path)].count("timeout") == 1
