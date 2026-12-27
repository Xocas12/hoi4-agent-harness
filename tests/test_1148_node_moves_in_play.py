"""#1148: one of a country's mailbox nodes is freed and made again 48 bytes on while the game
runs (live in V1-A: SOV's h, GER's h and op, ENG's ack; every other cell stayed put). Replayed
through the channel on the fake game: two countries whose nodes are interleaved (each has a
neighbour's nodes within 4 MB), the mod in run mode, then ready -> node moved -> re-find ->
ready, with nothing written outside the countries' own cells."""

from __future__ import annotations

import re

import pytest

from hoi4_harness import varnodes
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.memchannel import Ack, Timeout
from memgame_helpers import poll_until, session

TAGS = ("GER", "POL")


def _running(tmp_path):
    game = FakeGame(TAGS, seed=23, rate=2.0, shared_arena=True)
    game.advance(3)
    s = session(game, TAGS, tmp_path)
    poll_until(game, s.poll, lambda: s.ready("GER") and s.ready("POL"), 600)
    game.run(5.0)
    s.poll()
    for tag in TAGS:                                # run mode: discovery is over for both
        assert game.value(tag, varnodes.DISC) == 0
        assert s.channels[tag].ready()
    beacons = [game.cells(t)[varnodes.BEACON] for t in TAGS]
    assert abs(beacons[0] - beacons[1]) < 4 << 20   # a neighbour inside the 4 MB window
    return game, s


def _own(game) -> set[int]:
    return {a for t in TAGS for a in game.cells(t).values()}


def _ready_again(game, s, tag="GER") -> float:
    return poll_until(game, s.poll, lambda: s.ready("GER") and s.ready("POL")
                      and s.channels[tag].cells == game.cells(tag), 600)


@pytest.mark.parametrize("names", [("llmb_mb_h",), ("llmb_mb_h", "llmb_mb_op"), ("llmb_mb_seq",)],
                         ids=["h", "h-and-op", "seq"])
def test_1148_a_moved_node_is_found_again_near_the_beacon_and_nothing_else_is_written(tmp_path, names):
    game, s = _running(tmp_path)
    old = dict(game.cells("GER"))
    reports = len(s.locator.reports)
    writes = len(game.mem.writes)
    moved = game.move("GER", *names)
    assert all(moved[n] != old[n] for n in names)
    took = _ready_again(game, s)
    ch = s.channels["GER"]
    assert ch.cells == game.cells("GER")
    assert all(ch.cells[n] == old[n] for n in old if n not in names)        # the rest kept
    assert {a for a, _ in game.mem.writes[writes:]} <= _own(game)
    assert ch.metrics["refinds"] >= 1 and "no longer carries its name" in ch.metrics["last_failure"]
    for report in s.locator.reports[reports:]:
        assert "registers:all" not in report["passes"], report["passes"]    # no all-memory pass
    assert s.locator.rejected.get(ch.slot) is None or s.ready("GER") is not False
    assert took < 120
    assert isinstance(ch.post(1, [7]), Ack)


def _acks(game, tag: str, seq: int) -> int:
    pattern = re.compile(rf"\|mb\|ack\|tag={tag}\|seq={seq}\|")
    return sum(1 for line in game.vm.log if pattern.search(line))


@pytest.mark.parametrize("name", ["llmb_mb_seq", "llmb_mb_op", "llmb_mb_ack"])
def test_1148_a_node_moved_while_a_post_is_in_flight_runs_it_once_and_says_so(tmp_path, monkeypatch, name):
    game, s = _running(tmp_path)
    ch = s.channels["GER"]
    old = dict(ch.cells)
    real = game.mem.write
    done: list[dict[str, int]] = []

    def write(address, data):
        real(address, data)
        if address == old["llmb_mb_seq"] and not done:      # the post's last write: in flight
            done.append(game.move("GER", name))
    monkeypatch.setattr(game.mem, "write", write)
    writes = len(game.mem.writes)
    seq = int(game.value("GER", "llmb_mb_ack")) + 1
    got = ch.post(1, [5])
    assert done, "the move did not happen during the post"
    # never lost silently: an Ack (it ran) or a Timeout that is NOT retracted (it may run: the
    # caller must not fall back to the plan); never a NotReady, which says nothing was sent
    assert isinstance(got, (Ack, Timeout)), got
    if isinstance(got, Timeout):
        assert got.retracted is False and got.seq == seq
    _ready_again(game, s)
    game.run(30.0)
    s.poll()
    ran = _acks(game, "GER", seq)
    assert ran == 1                                  # the game ran it, once
    assert not isinstance(got, Ack) or got.seq == seq
    assert {a for a, _ in game.mem.writes[writes:]} <= _own(game) | set(old.values())
    assert ch.breaker_on() is False                  # a moved node is not a fault of the cells
    assert isinstance(ch.post(1, [6]), Ack)
