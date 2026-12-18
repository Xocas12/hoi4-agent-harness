"""#324: what the channel writes, and when it stops writing. Every write is 8 bytes (an int64 at
the calibrated scale), seq is written last, every write is read back, an ack line must echo what
was written, and the echo must pass before any order is accepted."""

from __future__ import annotations

import struct

from hoi4_harness import memchannel
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.memchannel import ARGS, OP, SEQ, Ack, NotReady, Timeout
from memgame_helpers import channel, poll_until, ready


def _ready(seed: int, tmp_path=None, **kw):
    game = FakeGame(("SOV",), seed=seed, rate=2.0, **kw)
    game.advance(3)
    ch = channel(game, run_dir=tmp_path)
    ready(game, ch)
    return game, ch


def test_324_every_write_is_8_bytes_of_int64_at_the_scale(tmp_path):
    game, ch = _ready(3, tmp_path)
    for i in range(5):
        assert isinstance(ch.post(1, [i * 1000 + 7, 2_000_000]), Ack)
    cells = set(game.cells("SOV").values())
    assert game.mem.writes
    for address, data in game.mem.writes:
        assert len(data) == 8 and address % 8 == 0 and address in cells
        raw = struct.unpack("<q", data)[0]
        assert raw % 100000 == 0
    assert struct.unpack("<q", game.mem.peek(ch.cells["llmb_mb_a1"], 8))[0] == 2_000_000 * 100000


def test_324_seq_is_written_last_and_only_after_args_and_op(tmp_path):
    game, ch = _ready(5, tmp_path)
    mark = len(game.mem.writes)
    assert isinstance(ch.post(1, [9, 8, 7]), Ack)
    order = [address for address, _ in game.mem.writes[mark:]]
    want = [ch.cells[name] for name in (*ARGS, OP, SEQ)]
    assert order == want


def test_324_a_read_back_mismatch_trips_the_breaker_for_10_minutes(tmp_path):
    game, ch = _ready(7, tmp_path)
    real = game.mem.write
    a2 = ch.cells["llmb_mb_a2"]

    def write(address, data):                  # something else owns this cell now
        real(address, memchannel.encode(4242, 100000) if address == a2 else data)
    game.mem.write = write
    got = ch.post(1, [1, 2, 3])
    game.mem.write = real
    assert isinstance(got, NotReady) and "did not hold" in got.reason
    assert ch.breaker_on() and ch.metrics["breaker_trips"] == 1
    assert ch.status().startswith("write breaker until ")
    assert not any("a2=3" in line for line in game.vm.log)          # seq never written
    mark = len(game.mem.writes)
    poll_until(game, ch.poll, lambda: ch.clock() > ch.breaker_until - 5, limit_s=700)
    assert len(game.mem.writes) == mark                              # nothing while it lasts
    assert isinstance(ch.post(1, [1]), NotReady)
    ready(game, ch, limit_s=120)                                     # re-armed after 10 minutes
    assert isinstance(ch.post(1, [1, 2, 3]), Ack)


def test_324_an_ack_whose_arguments_differ_trips_the_breaker_and_re_arms(tmp_path):
    game, ch = _ready(9, tmp_path)
    real = game.mem.write
    seq_cell = ch.cells[SEQ]

    def write(address, data):
        real(address, data)
        if address == seq_cell:                # the game changes a0 between our write and its tick
            game.mem.poke(ch.cells["llmb_mb_a0"], memchannel.encode(999, 100000))
    game.mem.write = write
    got = ch.post(1, [5])
    game.mem.write = real
    assert isinstance(got, Timeout) and not got.retracted and "different" in got.reason
    assert ch.breaker_on() and ch.metrics["breaker_trips"] == 1 and ch.metrics["refinds"] == 1
    assert isinstance(ch.post(1, [6]), NotReady)
    ready(game, ch, limit_s=700)
    assert not ch.breaker_on() and ch.clock() >= ch.breaker_until
    assert isinstance(ch.post(1, [6]), Ack)


def test_324_the_echo_must_pass_before_an_order_is_accepted(tmp_path):
    game = FakeGame(("SOV",), seed=11, rate=2.0)
    game.advance(3)
    ch = channel(game, run_dir=tmp_path)
    real = game.mem.write
    spoil = {"on": True}

    def write(address, data):
        real(address, data)
        if spoil["on"] and ch.cells and address == ch.cells.get(SEQ):
            game.mem.poke(ch.cells["llmb_mb_a0"], memchannel.encode(1, 100000))
    game.mem.write = write
    sleep = game.sleeper()
    seen = set()
    for _ in range(400):                       # 20 s: located, echo posted, echo failed
        ch.poll()
        seen.add(ch.state)
        got = ch.post(10, [1])
        assert isinstance(got, NotReady), got
        sleep(0.05)
    assert "echo" in seen and not ch.ready()
    assert not any("|op=10|" in line for line in game.vm.log)
    spoil["on"] = False
    ready(game, ch, limit_s=900)
    assert isinstance(ch.post(1, [2]), Ack)
