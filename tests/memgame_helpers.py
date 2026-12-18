"""Shared helpers for the live mailbox tests (memchannel.py over fakememgame.FakeGame)."""

from __future__ import annotations

import random

from hoi4_harness import memchannel
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.memchannel import MemChannel, Session


def channel(game: FakeGame, tag: str = "SOV", run_dir=None, **kw) -> MemChannel:
    """A channel with a synchronous locator, on the game's virtual clock."""
    return MemChannel(game.mem, tag, game.new_lines, run_dir, clock=game.clock(), sleep=game.sleeper(),
                      rng=random.Random(kw.pop("seed", 1)), **kw)


def session(game: FakeGame, tags=("SOV",), run_dir=None, mod_dir=None, **kw) -> Session:
    return Session(game.mem, list(tags), game.new_lines, mod_dir, run_dir, clock=game.clock(),
                   sleep=game.sleeper(), rng=random.Random(kw.pop("seed", 1)), **kw)


def poll_until(game: FakeGame, poll, done, limit_s: float = 600.0, step_s: float = 0.05) -> float:
    """Call ``poll`` every ``step_s`` of virtual time until ``done()``; the virtual seconds taken."""
    start = game.t
    sleep = game.sleeper()
    while game.t - start < limit_s:
        poll()
        if done():
            return game.t - start
        sleep(step_s)
    raise AssertionError(f"not done after {limit_s} virtual seconds")


def ready(game: FakeGame, ch: MemChannel, limit_s: float = 600.0) -> float:
    return poll_until(game, ch.poll, ch.ready, limit_s)


def session_ready(game: FakeGame, s: Session, limit_s: float = 600.0) -> float:
    return poll_until(game, s.poll, s.ready, limit_s)


def acks(game: FakeGame, tag: str = "SOV") -> list[str]:
    return [line for line in game.vm.log if f"|mb|ack|tag={tag}|" in line]


def written_values(game: FakeGame) -> list[float]:
    return [memchannel.decode(data, 100000) for _, data in game.mem.writes]
