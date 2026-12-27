"""#1136: re-attaching mid-game. A load moves every node but does not run on_startup, so the mod
stays in run mode and the registers carry no slot's discovery values. With two countries'
nodes interleaved (the P9 clash, here the fake's shared arena) the nearest rule then refuses
both slots for the rest of the game. A responder restarted on the same game reuses the cells
confirmed earlier in that game process instead."""

from __future__ import annotations

import json

from hoi4_harness import modgen, varnodes
from hoi4_harness.fakememgame import FakeGame
from memgame_helpers import poll_until, session

TAGS = ("GER", "POL")


def _both_ready(game, s, limit_s=900.0) -> float:
    return poll_until(game, s.poll, lambda: s.ready("GER") and s.ready("POL"), limit_s)


def _attached(tmp_path):
    game = FakeGame(TAGS, seed=23, rate=2.0, shared_arena=True)
    game.advance(3)
    s = session(game, TAGS, tmp_path)
    _both_ready(game, s)
    return game, s


def _notes(tmp_path, kind):
    rows = [json.loads(line) for line in (tmp_path / "memchannel.jsonl").read_text().splitlines()]
    return [r for r in rows if r.get("kind") == kind]


def test_1136_after_a_load_interleaved_countries_ask_for_discovery_and_attach_again(tmp_path):
    game, s = _attached(tmp_path)
    game.reload()                                     # new addresses, run mode, no on_startup
    mark = len(game.mem.writes)
    _both_ready(game, s)
    for tag in TAGS:
        assert s.channels[tag].cells == game.cells(tag)
    asked = _notes(tmp_path, "rediscover")
    # one country rediscovers; once its new cells are confirmed the other's are no longer
    # ambiguous (#1148: another slot's confirmed nodes are left out), so it may not need to
    assert asked and {r["tag"] for r in asked} <= set(TAGS)
    beacons = {game.cells(t)[varnodes.BEACON] for t in TAGS}
    cells = {a for t in TAGS for a in game.cells(t).values()}
    for addr, data in game.mem.writes[mark:]:
        assert addr in cells, hex(addr)               # nothing outside the two mailboxes
        if addr in beacons:                           # the only beacon write is the request
            assert data[:8] == (modgen.MB_REDISCOVER * s.channels["GER"].scale).to_bytes(8, "little")


def test_1136_a_frozen_copy_left_by_a_load_is_never_written(tmp_path):
    game, s = _attached(tmp_path)
    old = {a for t in TAGS for a in game.cells(t).values()}
    game.reload(keep_old=True)                        # the old nodes stay, intact and frozen
    mark = len(game.mem.writes)
    _both_ready(game, s)
    assert not {a for a, _ in game.mem.writes[mark:]} & old


def test_1136_a_restarted_responder_reuses_the_cells_confirmed_in_this_game(tmp_path):
    game, s = _attached(tmp_path)
    game.advance(30)                                  # long past discovery: run mode
    again = session(game, TAGS, tmp_path)             # the same session folder, a new process
    _both_ready(game, again, limit_s=60)
    assert again.locator.reports == []                # no scan: the cache, then the self-check
    for tag in TAGS:
        assert again.channels[tag].cells == game.cells(tag)
