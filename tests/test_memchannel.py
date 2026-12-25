"""The live mailbox helper (memchannel.py) against a fake hoi4.exe that runs the mod's own
generated mailbox script over memory laid out as the game lays out variables (fakememgame.py):
attach, posts, ops, refusals. The #324 scenarios have their own files (test_324_*.py)."""

from __future__ import annotations

import json
import os
import statistics
import struct
import sys
from pathlib import Path

import pytest

from hoi4_harness import mb_ops, memchannel, modgen, varnodes
from hoi4_harness.fakememgame import FakeGame, FakeMemory
from hoi4_harness.memchannel import MemChannel, NotReady, Refused
from memgame_helpers import acks, channel, ready, session, session_ready


def test_attach_finds_exactly_the_cells_the_script_writes(tmp_path):
    game = FakeGame(("SOV", "GER"), seed=7, rate=2.0)
    game.advance(3)
    ch = channel(game, run_dir=tmp_path)
    ready(game, ch)
    assert ch.cells == game.cells("SOV") and ch.scale == 100000
    assert ch.locator.locates == 1 and ch.metrics["backoffs"] == 0
    assert game.decoy_nodes and not set(game.decoy_nodes) & set(ch.cells.values())
    assert game.vm.unknown == []


def test_writes_only_ever_touch_the_found_cells_and_are_journalled(tmp_path):
    game = FakeGame(("SOV",), seed=11, rate=2.0)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    ready(game, ch)
    for i in range(20):
        assert isinstance(ch.post(1, [i]), memchannel.Ack)
    cells = set(game.cells("SOV").values())
    assert game.mem.writes and {address for address, _ in game.mem.writes} <= cells
    rows = [json.loads(x) for x in (tmp_path / "memchannel.jsonl").read_text().splitlines()]
    writes = [r for r in rows if r["kind"] == "write"]
    assert len(writes) == len(game.mem.writes)          # every write is journalled
    assert {r["kind"] for r in rows} >= {"locate", "attached", "state", "write", "post", "ack"}
    assert "read" not in {r["kind"] for r in rows}      # one row per round, not one per read


def test_two_hundred_echo_posts_all_acked_within_two_game_hours():
    game = FakeGame(("SOV", "GER"), seed=5, rate=2.0)
    game.advance(2)
    ch = channel(game)
    ready(game, ch)
    hours = []
    for i in range(200):
        ack = ch.post(1, [1000 + i, i % 7])
        assert isinstance(ack, memchannel.Ack), ack
        assert ack.ok == 1 and ack.op == 1 and ack.args[:2] == (1000 + i, i % 7)
        hours.append(ack.game_hours)
    assert ch.metrics["acks"] == 201 and ch.metrics["timeouts"] == 0     # 200 + the echo
    assert sorted(hours)[int(len(hours) * 0.99) - 1] <= 2
    assert statistics.median(hours) <= 1


def test_the_switch_off_mod_writes_nothing_and_the_channel_backs_off_but_never_disables():
    game = FakeGame(("SOV",), seed=29, live=False, rate=2.0, chatter=True)   # the rest of the mod logs (#370)
    game.advance(48)
    assert not any("|mb|" in line for line in game.vm.log)
    ch = channel(game)
    with pytest.raises(AssertionError):
        ready(game, ch, limit_s=200)
    assert ch.state == "backoff" and game.mem.writes == []
    assert ch.metrics["backoffs"] >= 3 and not hasattr(ch, "disabled")


def test_the_hourly_chain_ticks_once_an_hour_and_the_watchdog_restarts_it():
    game = FakeGame(("SOV",), seed=31)
    game.advance(48)
    disc = [line for line in game.vm.log if "|mb|disc|tag=SOV" in line]
    assert len(disc) == 48                              # one per game hour, not one per two
    game.vm.queue.clear()                               # the event was lost
    game.advance(30)
    after = [line for line in game.vm.log if "|mb|disc|tag=SOV" in line]
    assert 48 < len(after) < 48 + 30                    # restarted by the daily watchdog
    hours = [int(line.split("][")[1].split("]")[0].rsplit(".", 1)[1]) for line in after[-5:]]
    assert len(set(hours)) == 5


def test_discovery_times_out_into_run_mode_and_says_so():
    game = FakeGame(("SOV",), seed=37, decoys=False)
    game.advance(modgen.MB_DISC_MAX_HOURS + 3)
    assert any("|mb|timeout|tag=SOV" in line for line in game.vm.log)
    assert any("|mb|run|tag=SOV" in line for line in game.vm.log)
    assert game.vm.log[-1].split("|mb|")[1].startswith("b|")


def test_generated_ops_run_through_the_dispatch(tmp_path):
    """Ops 10+ go through mb_ops' generated per-country table: the leaf for the posted index
    runs, an index outside the table logs ok=0, a political power guard logs ok=2."""
    tables = mb_ops.Tables(technologies=("tech_a", "tech_b", "tech_c", "tech_d", "tech_e", "tech_f"),
                           laws=("law_x", "law_y"))
    ops = [
        mb_ops.LiveOp("research", (mb_ops.Arg("technology", "technologies"),), op=10,
                      effect_body=lambda tag, a: "llmb_test_op = "
                      f"{10 + tables.technologies.index(a['technology'])}"),
        mb_ops.LiveOp("law", (mb_ops.Arg("law", "laws"),), op=11,
                      effect_body=lambda tag, a: "llmb_test_op = 99",
                      cost=lambda tag, a: 9999.0),
    ]
    extra = [mb_ops.dispatch_text("SOV", ops, tables), mb_ops.dispatch_tags_text(["SOV"])]
    game = FakeGame(("SOV",), seed=41, extra_texts=extra, rate=2.0)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    ready(game, ch)
    op, args = mb_ops.encode("research", {"technology": "tech_e"}, ops, tables)
    ack = ch.post(op, args)
    assert ack.ok == mb_ops.OK_RAN and game.vm.ops_run == [("SOV", 14)]
    ack = ch.post(10, [42])                              # outside the table
    assert ack.ok == mb_ops.OK_UNKNOWN and len(game.vm.ops_run) == 1
    ack = ch.post(11, [1])                               # costs more than the 500 PP it has
    assert ack.ok == mb_ops.OK_GUARD and len(game.vm.ops_run) == 1
    assert ch.post(77, []).ok == mb_ops.OK_UNKNOWN
    assert game.vm.unknown == []


def test_arguments_outside_what_the_op_tables_can_mean_are_refused():
    game = FakeGame(("SOV",), seed=43, rate=2.0)
    game.advance(2)
    ch = channel(game)
    ready(game, ch)
    assert isinstance(ch.post(1, [-1]), NotReady)
    assert isinstance(ch.post(1, [memchannel.MAX_CELL + 1]), NotReady)
    assert "4-byte" not in ch.post(0, []).reason


# --- opening a game -------------------------------------------------------------------------


def _pids(tmp_path, rows) -> Path:
    path = tmp_path / "pids.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


def _save(tmp_path, body: bytes, name="s.hoi4") -> Path:
    path = tmp_path / name
    path.write_bytes(body)
    return path


def test_a_pid_not_in_pids_json_is_refused(tmp_path):
    pids = _pids(tmp_path, [{"pid": 10, "role": "game", "image": "hoi4.exe", "status": "live"},
                            {"pid": 11, "role": "game", "image": "hoi4.exe", "status": "ended"},
                            {"pid": 12, "role": "responder", "image": "hoi4.exe", "status": "live"}])
    save = _save(tmp_path, b'HOI4txt\ndate="1941.5.1.12"\ngameplaysettings={\n\tironman=0\n}\n')
    opened = []

    def opener(pid):
        opened.append(pid)
        return FakeMemory(pid=pid)

    for pid in (9, 11, 12):
        with pytest.raises(Refused):
            memchannel.open_game(pid, pid_files=[pids], save=save, opener=opener)
    assert opened == []
    assert memchannel.open_game(10, pid_files=[pids], save=save, opener=opener).pid == 10


def test_ironman_binary_and_unknown_saves_are_refused(tmp_path):
    pids = _pids(tmp_path, [{"pid": 10, "role": "game", "image": "hoi4.exe", "status": "live"}])
    iron = _save(tmp_path, b'HOI4txt\ngameplaysettings={\n\tironman=1\n}\n', "i.hoi4")
    binary = _save(tmp_path, b"HOI4bin\x00\x01\x02", "b.hoi4")
    for save in (iron, binary, tmp_path / "missing.hoi4", None):
        with pytest.raises(Refused):
            memchannel.open_game(10, pid_files=[pids], save=save, opener=lambda p: FakeMemory(pid=p))


def test_a_process_that_is_not_hoi4_is_refused(tmp_path):
    pids = _pids(tmp_path, [{"pid": 10, "role": "game", "image": "hoi4.exe", "status": "live"}])
    save = _save(tmp_path, b'HOI4txt\ngameplaysettings={\n\tironman=0\n}\n')
    fake = FakeMemory(pid=10)
    fake.image = "C:\\Windows\\notepad.exe"
    with pytest.raises(Refused):
        memchannel.open_game(10, pid_files=[pids], save=save, opener=lambda p: fake)


def test_a_country_without_a_slot_is_refused():
    with pytest.raises(Refused):
        MemChannel(FakeMemory(), "ZZZ", lambda: [])


# --- the real Win32 path, on this test's own process -----------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="ReadProcessMemory is Windows only")
def test_win_process_finds_a_node_in_its_own_memory_and_writes_8_bytes():
    import ctypes

    node = varnodes.node_pattern("llmb_mb_beacon") + struct.pack("<q", 1_005_321 * 100000)
    buf = ctypes.create_string_buffer(b"\x11" * 8 + node + b"\x22" * 8, 56)
    value = ctypes.addressof(buf) + 8 + 32
    proc = memchannel.WinProcess.open(os.getpid())
    ro = memchannel.WinProcess.open(os.getpid(), read_only=True)
    try:
        assert proc.create_time > 0
        regions = proc.regions()
        base, size = next((b, s) for b, s in regions if b <= value < b + s)
        hits = varnodes.find_nodes(proc, ["llmb_mb_beacon"], [(base, size)])["llmb_mb_beacon"]
        assert value in [n.addr for n in hits]
        assert varnodes.guard(proc, value, "llmb_mb_beacon") == 1_005_321 * 100000
        proc.write(value, memchannel.encode(1_005_322, 100000))
        assert struct.unpack("<q", buf.raw[40:48])[0] == 1_005_322 * 100000
        assert buf.raw[48:56] == b"\x22" * 8                     # the neighbour is untouched
        with pytest.raises(memchannel.ChannelError):
            ro.write(value, memchannel.encode(1, 100000))
    finally:
        proc.close()
        ro.close()


def test_log_follower_reads_only_new_complete_lines(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("old line\n", encoding="utf-8")
    follow = memchannel.LogFollower(log)
    assert follow() == []
    with open(log, "a", encoding="utf-8") as fh:
        fh.write("[1][1941.05.01.2]: LLMB|v5|mb|b|tag=SOV|b=1005002|seq=0|ack=0\npart")
    assert follow() == ["[1][1941.05.01.2]: LLMB|v5|mb|b|tag=SOV|b=1005002|seq=0|ack=0"]
    with open(log, "a", encoding="utf-8") as fh:
        fh.write("ial\n")
    assert follow() == ["partial"]
    log.write_text("new\n", encoding="utf-8")          # the game started a new log
    assert follow() == ["new"]


def test_session_serves_two_countries_from_one_log_and_one_locate(tmp_path):
    t = mb_ops.Tables(tags=("GER", "SOV"), technologies=("t0", "t1", "t2", "t3", "t4", "t5"),
                      laws=("war_economy",), equipment=("infantry_equipment",),
                      buildings=("civilian_factory",), diplomacy=("guarantee",), states=(64, 219))
    numbers = {"steer_research": 1, "change_law": 2, "steer_production": 3, "set_front_order": 4,
               "queue_construction": 5, "diplomacy_act": 6}

    def body(tag, order):
        return f"llmb_test_op = {numbers[order['name']]}", 0.0

    mod = tmp_path / "mod"
    mb_ops.install(mod, ["SOV", "GER"], t, mb_ops.core_ops(body))
    extra = [(mod / mb_ops.ops_file(tag)).read_text(encoding="utf-8") for tag in ("SOV", "GER")]
    extra.append((mod / mb_ops.DISPATCH_TAGS_FILE).read_text(encoding="utf-8"))
    game = FakeGame(("SOV", "GER"), seed=47, extra_texts=extra, rate=2.0)
    game.advance(2)
    s = session(game, ("SOV", "GER"), tmp_path / "run", mod_dir=mod)
    session_ready(game, s)
    assert s.locator.locates == 1                        # one scan served both countries
    ack = s.deliver_order("SOV", {"name": "steer_research",
                                  "arguments": {"technology": "t5", "level": "first"}})
    assert isinstance(ack, memchannel.Ack) and ack.ok == mb_ops.OK_RAN
    ack = s.deliver_order("GER", {"name": "queue_construction",
                                  "arguments": {"state": "219", "building": "civilian_factory",
                                                "count": 3}})
    assert ack.ok == mb_ops.OK_RAN
    assert game.vm.ops_run == [("SOV", 1), ("GER", 5), ("GER", 5), ("GER", 5)]   # count 3 loops
    # design_division_template is never live (hire_advisor went live in #416)
    refused = s.deliver_order("SOV", {"name": "design_division_template", "arguments": {}})
    assert isinstance(refused, NotReady) and "no live route" in refused.reason
    stats = s.stats()
    assert stats["SOV"]["acks"] == 2 and stats["GER"]["acks"] == 2               # echo + order
    metrics = json.loads((tmp_path / "run" / "memchannel-metrics.json").read_text(encoding="utf-8"))
    assert metrics["channels"]["SOV"]["state"] == "ready" and metrics["locates"] == 1


def test_stage_watch_survives_a_reload_without_writing_orders(tmp_path):
    import random

    game = FakeGame(("SOV",), seed=53, rate=4.0)
    game.advance(2)
    s = session(game, ("SOV",), tmp_path / "run")
    events = {80: game.reload, 200: lambda: game.reload(keep_old=True)}
    sleep = game.sleeper()

    def tick(seconds):
        sleep(seconds)
        for hour in [h for h in events if game.vm.hour >= h]:
            events.pop(hour)()

    report = memchannel.run_stage(s, "watch", tag="SOV", hours=300, clock=game.clock(),
                                  sleep=tick, rng=random.Random(1))
    assert report["passed"], report
    assert report["game_hours"] >= 300 and report["refinds"] == 2
    # a watch posts nothing: the only writes are the end of discovery and the echoes
    ops = [v for v in (memchannel.decode(d, 100000) for _, d in game.mem.writes)]
    assert set(ops) - {float(modgen.MB_DONE)} and all(v == int(v) for v in ops)
    assert not any("|op=" in line and "|op=1|" not in line for line in acks(game))


def test_stage_echo_two_hundred_posts(tmp_path):
    import random

    game = FakeGame(("SOV", "GER"), seed=59, rate=2.0, log_lag=(0.4, 1.0))
    game.advance(2)
    s = session(game, ("SOV", "GER"), tmp_path / "run")
    report = memchannel.run_stage(s, "echo", tag="SOV", posts=200, clock=game.clock(),
                                  sleep=game.sleeper(), rng=random.Random(2))
    assert report["passed"], report
    assert report["acks"] == 200 and report["p95_wall_s"] <= 5 and report["bad"] == []


def test_cli_refuses_a_pid_outside_pids_json(tmp_path, capsys):
    pids = tmp_path / "pids.json"
    pids.write_text("[]", encoding="utf-8")
    code = memchannel.main(["discover", "--pid", "1", "--pids", str(pids), "--save", str(tmp_path / "s"),
                            "--log", str(tmp_path / "g.log"), "--mod", str(tmp_path), "--run",
                            str(tmp_path / "run"), "--tag", "SOV"])
    assert code == 2 and '"passed": false' in capsys.readouterr().out
