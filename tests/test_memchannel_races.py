"""Races on the live mailbox (memchannel.py): a timed-out post, an hour ticking in the middle of a
post, the game running an op just as the helper takes it back, an order its own guard refuses."""

from __future__ import annotations

import random

from hoi4_harness import memchannel
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.memchannel import Ack, NotReady, Timeout
from memgame_helpers import acks, channel, ready, session, session_ready


def ready_channel(seed: int, tmp_path=None):
    game = FakeGame(("SOV",), seed=seed, rate=2.0)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    ready(game, ch)
    return game, ch


def test_timeout_retracts_the_op_so_it_never_runs_late(tmp_path):
    """A Timeout that is retracted means the order did not run and will not: the plan fallback
    is safe."""
    game, ch = ready_channel(61, tmp_path)
    game.pause()                                           # the person paused the game
    got = ch.post(1, [4242], timeout_s=2.0)
    assert isinstance(got, Timeout) and got.retracted, got
    game.resume()
    game.advance(3)
    assert not any("a0=4242" in line for line in acks(game)), acks(game)
    ack = ch.post(1, [77], timeout_s=50)                   # and the channel still works
    assert isinstance(ack, Ack) and ack.args[0] == 77 and ack.op == 1


def test_a_post_after_a_timeout_never_runs_the_old_op_with_new_arguments(tmp_path):
    """post(1,[111]) times out; post(2,[222]) with an hour ticking after its first write must
    not log op=1 with a0=222."""
    game, ch = ready_channel(67, tmp_path)
    game.pause()
    assert isinstance(ch.post(1, [111], timeout_s=2.0), Timeout)
    game.resume()
    writes = {"n": 0}
    real_write = game.mem.write

    def write(address, data):
        real_write(address, data)
        writes["n"] += 1
        if writes["n"] == 1:
            game.advance(1)                                 # an hour ticks mid-post
    game.mem.write = write
    got = ch.post(2, [222], timeout_s=50)
    game.mem.write = real_write
    game.advance(3)
    assert [line for line in acks(game) if "|op=1|" in line and "a0=222" in line] == []
    assert not any("a0=111" in line for line in acks(game))
    assert isinstance(got, Ack) and got.op == 2 and got.args[0] == 222, got


def test_a_late_ack_found_while_retracting_is_reported_as_an_ack(tmp_path):
    """The game ran the op just as the post gave up: the result says it ran (no fallback)."""
    game, ch = ready_channel(71, tmp_path)
    game.pause()
    real_write = game.mem.write
    op_cell = ch.cells[memchannel.OP]

    def write(address, data):
        if address == op_cell and memchannel.decode(data, 100000) == 0:
            game.advance(1)                                 # the hour ticks just before the retract
        real_write(address, data)
    game.mem.write = write
    got = ch.post(1, [5151], timeout_s=2.0)
    game.mem.write = real_write
    ran = [line for line in acks(game) if "a0=5151" in line]
    assert len(ran) == 1 and "|op=1|" in ran[0]
    assert isinstance(got, Ack) and got.op == 1 and got.args[0] == 5151, (got, ran)
    game.resume()
    game.advance(3)
    assert len([line for line in acks(game) if "a0=5151" in line]) == 1   # never again
    assert isinstance(ch.post(1, [6], timeout_s=50), Ack)


def test_a_dispatch_after_the_op_is_zeroed_is_not_claimed_as_retracted(tmp_path):
    """The hour ticks between zeroing the op and reading the ack cell: this fake game runs op 0,
    but the real mod logs ``op=`` AFTER the op's effect, so an ``op=0`` line cannot prove the
    real op did not run (#324 review): not retracted, and the op never runs again later."""
    game, ch = ready_channel(83, tmp_path)
    game.pause()
    real_write = game.mem.write
    op_cell = ch.cells[memchannel.OP]

    def write(address, data):
        real_write(address, data)
        if address == op_cell and memchannel.decode(data, 100000) == 0:
            game.advance(1)
    game.mem.write = write
    got = ch.post(1, [3131], timeout_s=2.0)
    game.mem.write = real_write
    assert isinstance(got, Timeout) and not got.retracted and "may have run" in got.reason, got
    lines = [line for line in acks(game) if f"seq={got.seq}|" in line]
    assert len(lines) == 1 and "|op=0|" in lines[0] and "ok=0" in lines[0]
    game.resume()
    game.advance(3)
    assert not any("|op=1|" in x and "a0=3131" in x for x in acks(game))
    ack = ch.post(1, [9], timeout_s=50)
    assert isinstance(ack, Ack) and ack.seq == got.seq + 1 and ack.args[0] == 9


def test_a_post_while_an_op_is_pending_in_the_cells_is_refused():
    """seq != ack in the cells (an op the game has not run yet): no new op is written."""
    game, ch = ready_channel(89)
    game.pause()
    game.mem.write(ch.cells[memchannel.SEQ], memchannel.encode(55, 100000))
    writes = len(game.mem.writes)
    got = ch.post(1, [1])
    assert isinstance(got, NotReady) and "pending" in got.reason
    assert len(game.mem.writes) == writes


def test_an_hour_ticking_inside_the_locate_does_not_fail_it(tmp_path):
    """The game moves on while the locate reads 8 GB: the nodes do not move, so it still finds
    them (the 12-17 search lost its candidates exactly here)."""
    game = FakeGame(("SOV",), seed=73, rate=40.0, scan_s=21.0)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    ch.locator.slots = None            # the full 21 s pass (#370 stops early at the live beacon)
    took = ready(game, ch)
    assert ch.cells == game.cells("SOV") and ch.locator.locates == 1
    assert game.vm.hour > 21 * 40 and took < 21 * 1.5 + 5


def test_an_order_its_own_guard_refuses_acks_ok_2_not_ok_1(tmp_path):
    """ok=1 is set inside the order's own guard (next to its click marker), so an order the game
    refuses acks ok=2, and the S8 'order' stage needs the marker in game.log."""
    from hoi4_harness import mb_ops

    tables = mb_ops.Tables(laws=("law_x", "law_y"))

    def body(tag, a):
        flag = "llmb_allowed" if a["law"] == "law_x" else "llmb_never"
        return (f"if = {{ limit = {{ has_country_flag = {flag} }}\nllmb_test_op = 7\n"
                'log = "LLMB|v5|click|e0123456789"\n}')
    ops = [mb_ops.LiveOp("law", (mb_ops.Arg("law", "laws"),), op=10, effect_body=body)]
    text = mb_ops.dispatch_text("SOV", ops, tables)
    assert text.count("llmb_mb_ok = 1 } log = \"LLMB|v5|click|") == 2
    extra = [text, mb_ops.dispatch_tags_text(["SOV"])]
    game = FakeGame(("SOV",), seed=97, extra_texts=extra, rate=2.0)
    game.vm.countries["SOV"].flags.add("llmb_allowed")
    game.advance(2)
    s = session(game, ("SOV",), tmp_path)
    session_ready(game, s)
    ch = s.channels["SOV"]
    refused = ch.post(*mb_ops.encode("law", {"law": "law_y"}, ops, tables))
    assert isinstance(refused, Ack) and refused.ok == mb_ops.OK_GUARD and game.vm.ops_run == []
    given = ch.post(*mb_ops.encode("law", {"law": "law_x"}, ops, tables))
    assert isinstance(given, Ack) and given.ok == mb_ops.OK_RAN and game.vm.ops_run == [("SOV", 7)]
    assert len(ch.clicks) == 1
    assert game.vm.unknown == []


def test_stage_order_needs_the_click_marker_not_only_ok_1(tmp_path, monkeypatch):
    """A body without a marker acks ok=1; the 'order' stage still fails without the marker."""
    game = FakeGame(("SOV",), seed=101, rate=2.0)
    game.advance(2)
    s = session(game, ("SOV",), tmp_path)
    monkeypatch.setattr(s, "deliver_order",
                        lambda tag, order, timeout_s=30.0: s.channels["SOV"].post(1, [5]))
    report = memchannel.run_stage(s, "order", tag="SOV", order={}, clock=game.clock(),
                                  sleep=game.sleeper(), rng=random.Random(3))
    assert "ok=1" in report["result"] and report["click_lines"] == 0
    assert report["passed"] is False
