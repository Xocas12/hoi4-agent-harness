"""The live mailbox helper (memchannel.py) against a fake hoi4.exe that runs the mod's own
generated mailbox script (fakememgame.py): discovery, compare-before-write, re-search, refusals."""

from __future__ import annotations

import json
import os
import statistics
import sys
from pathlib import Path

import pytest

from hoi4_harness import mb_ops, memchannel, modgen
from hoi4_harness.fakememgame import FakeGame, FakeMemory
from hoi4_harness.memchannel import BEACON, REGISTERS, MemChannel, NotReady, Refused


def channel(game: FakeGame, tag: str = "SOV", run_dir=None, **kw) -> MemChannel:
    return MemChannel(game.mem, tag, game.new_lines, run_dir, clock=game.clock(),
                      sleep=game.sleeper(1), **kw)


def real_cells(game: FakeGame, tag: str = "SOV") -> dict[str, int]:
    country = game.vm.countries[tag]
    return {r: country.vars[r] for r in REGISTERS}


@pytest.mark.parametrize("encoding", sorted(memchannel.ENCODINGS))
def test_discovery_converges_to_the_one_real_address_per_register(encoding, tmp_path):
    game = FakeGame(("SOV", "GER"), encoding=encoding, seed=7)
    game.advance(3)
    ch = channel(game, run_dir=tmp_path)
    assert ch.discover(timeout_s=200)
    assert ch.cells == real_cells(game)                 # exactly the cells the script writes
    # an i64 cell is found through its low half (a 4-byte write is right for both widths)
    assert ch.encoding == {"i64x1000": "i32x1000"}.get(encoding, encoding)
    assert ch.stats.searches == 1 and ch.stats.failed_searches == 0
    # the decoys (static, wandering, lagging copies, read-only region) were all there
    assert len(game.lagging) == 8 and len(game.wandering) == 30
    assert game.vm.unknown == []


def test_slow_scan_still_converges(tmp_path):
    """A full scan that takes 8 game hours (k moves while it reads) still finds every cell."""
    game = FakeGame(("SOV",), seed=3, hours_per_mb=2.0)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    start = game.vm.hour
    assert ch.discover(timeout_s=300)
    assert ch.cells == real_cells(game)
    assert game.vm.hour - start >= 8


def test_writes_only_ever_touch_the_discovered_cells(tmp_path):
    game = FakeGame(("SOV",), seed=11)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    assert ch.discover(timeout_s=200)
    for i in range(20):
        assert isinstance(ch.post(1, [i]), memchannel.Ack)
    cells = set(real_cells(game).values())
    assert game.mem.writes and {address for address, _ in game.mem.writes} <= cells
    rows = [json.loads(x) for x in (tmp_path / "memchannel.jsonl").read_text().splitlines()]
    writes = [r for r in rows if r["kind"] == "write"]
    assert len(writes) == len(game.mem.writes)          # every write is journalled
    assert {r["kind"] for r in rows} >= {"scan", "refine", "read", "write", "ready", "ack"}


def test_two_hundred_echo_posts_all_acked_within_two_game_hours(tmp_path):
    game = FakeGame(("SOV", "GER"), seed=5)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    assert ch.discover(timeout_s=200)
    hours = []
    for i in range(200):
        ack = ch.post(1, [1000 + i, i % 7])
        assert isinstance(ack, memchannel.Ack), ack
        assert ack.ok == 1 and ack.op == 1 and ack.args[:2] == (1000 + i, i % 7)
        hours.append(ack.game_hours)
    assert ch.stats.acks == 200 and ch.stats.timeouts == 0
    assert sorted(hours)[int(len(hours) * 0.99) - 1] <= 2
    assert statistics.median(hours) <= 1


def test_a_stale_cell_refuses_the_write_and_searches_again(tmp_path):
    game = FakeGame(("SOV",), seed=13)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    assert ch.discover(timeout_s=200)
    assert isinstance(ch.post(1, [1]), memchannel.Ack)
    # something else changes a0 behind our back
    country = game.vm.countries["SOV"]
    game.vm.set(country, "llmb_mb_a0", 77)
    writes_before = len(game.mem.writes)
    got = ch.post(1, [2])
    assert isinstance(got, NotReady) and "expected" in got.reason
    assert len(game.mem.writes) == writes_before        # nothing was written
    assert ch.stats.stale_refusals == 1 and ch.state == "searching"


def test_a_rehash_is_caught_by_the_beacon_and_the_channel_finds_the_cells_again(tmp_path):
    game = FakeGame(("SOV",), seed=17)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    assert ch.discover(timeout_s=200)
    old = dict(ch.cells)
    before = game.vm.rehashes
    game.grow("SOV", 80)                                # other variables: the map rehashes
    assert game.vm.rehashes > before
    game.advance(1)
    got = ch.post(1, [5])
    assert isinstance(got, NotReady) and "beacon" in got.reason
    assert ch.stats.beacon_mismatches == 1
    # the old cells still hold the stale values: a write there would have done nothing
    assert ch.discover(timeout_s=300)
    assert ch.cells == real_cells(game) and ch.cells != old
    # first discovery, then the beacon alone, then the rediscovery it asked for; none failed
    assert ch.stats.searches == 3 and ch.stats.failed_searches == 0
    assert any("|mb|redisc|" in line for line in game.vm.log)
    assert isinstance(ch.post(1, [6]), memchannel.Ack)


def test_save_and_load_restarts_discovery_and_the_channel_follows(tmp_path):
    game = FakeGame(("SOV",), seed=19)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    assert ch.discover(timeout_s=200)
    assert isinstance(ch.post(1, [1]), memchannel.Ack)
    game.reload()                                        # new addresses, on_startup again
    game.advance(1)
    ch.poll()
    assert ch.state == "searching" and "loaded" in ch.reason
    assert ch.discover(timeout_s=200)
    assert ch.cells == real_cells(game)
    ack = ch.post(1, [9])
    assert isinstance(ack, memchannel.Ack) and ack.seq == 1    # seq restarts with the registers


def test_three_failed_searches_disable_the_channel(tmp_path):
    game = FakeGame(("SOV",), seed=23)
    game.advance(2)
    # a channel that looks for an encoding the game does not use never finds a cell
    ch = channel(game, run_dir=tmp_path, encodings=("f64",))
    assert not ch.discover(timeout_s=200)
    assert ch.state == "disabled" and ch.stats.failed_searches == 3
    assert not ch.ready()
    assert isinstance(ch.post(1, [1]), NotReady)
    assert game.mem.writes == []


def test_the_switch_off_mod_writes_nothing_and_the_channel_never_gets_ready():
    game = FakeGame(("SOV",), seed=29, live=False)
    game.advance(48)
    assert not any("|mb|" in line for line in game.vm.log)
    ch = channel(game)
    assert not ch.discover(timeout_s=20)
    assert ch.state == "searching" and game.mem.writes == []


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
    game = FakeGame(("SOV",), seed=41, extra_texts=extra)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    assert ch.discover(timeout_s=200)
    op, args = mb_ops.encode("research", {"technology": "tech_e"}, ops, tables)
    ack = ch.post(op, args)
    assert ack.ok == mb_ops.OK_RAN and game.vm.ops_run == [("SOV", 14)]
    ack = ch.post(10, [42])                              # outside the table
    assert ack.ok == mb_ops.OK_UNKNOWN and len(game.vm.ops_run) == 1
    ack = ch.post(11, [1])                               # costs more than the 500 PP it has
    assert ack.ok == mb_ops.OK_GUARD and len(game.vm.ops_run) == 1
    assert ch.post(77, []).ok == mb_ops.OK_UNKNOWN
    assert game.vm.unknown == []


def test_arguments_outside_a_four_byte_cell_are_refused():
    game = FakeGame(("SOV",), seed=43)
    game.advance(2)
    ch = channel(game)
    assert ch.discover(timeout_s=200)
    assert isinstance(ch.post(1, [-1]), NotReady)
    assert isinstance(ch.post(1, [memchannel.MAX_CELL + 1]), NotReady)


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
def test_win_process_scans_and_writes_its_own_memory():
    import ctypes
    import time

    value = modgen.DISC_BASE + modgen.DISC_SLOT * modgen.mb_slot("SOV") + 13 * 4 + 3
    buf = (ctypes.c_int32 * 4)(0, value * 1000, 0, 0)
    address = ctypes.addressof(buf) + 4
    proc = memchannel.WinProcess.open(os.getpid())
    try:
        assert proc.image.lower().endswith(("python.exe", "pytest.exe", "python3.exe")) or proc.image
        regions = proc.regions()
        assert any(base <= address < base + size for base, size in regions)
        base, size = next((b, s) for b, s in regions if b <= address < b + s)
        started = time.perf_counter()
        hits = memchannel.scan_buffer(proc.read(base, size), base, [(value, value + 1)], ("i32x1000",))
        assert (address, "i32x1000", float(value)) in hits
        assert memchannel.decode(proc.read(address, 4), "i32x1000") == value
        proc.write(address, memchannel.encode(7, "i32x1000"))
        assert buf[1] == 7000
        # whole-process scan speed, for the night's budget (reported, not asserted tight)
        total, started = 0, time.perf_counter()
        for b, s in regions:
            data = proc.read(b, min(s, memchannel.CHUNK))
            total += len(data)
            memchannel.scan_buffer(data, b, [(200000.0, 400000.0)], ("i32x1000",))
        seconds = time.perf_counter() - started
        print(f"scanned {total / 1e6:.0f} MB in {seconds:.2f} s")
        assert total > 0
    finally:
        proc.close()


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


def test_beacon_and_disc_values_fit_a_32_bit_fixed_point_variable():
    top_slot = len(modgen.MB_SLOT_TAGS)
    biggest = max(modgen.BEACON_BASE + modgen.BEACON_SLOT * top_slot + modgen.BEACON_SLOT,
                  modgen.DISC_BASE + modgen.DISC_SLOT * top_slot + modgen.DISC_STRIDE * len(REGISTERS))
    assert biggest * 1000 < 2 ** 31
    # slot ranges never overlap: one country's values are never another's
    assert modgen.DISC_STRIDE * len(REGISTERS) < modgen.DISC_SLOT
    assert BEACON == REGISTERS[0]


def test_session_serves_two_countries_from_one_log_and_delivers_baked_orders(tmp_path):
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
    game = FakeGame(("SOV", "GER"), seed=47, extra_texts=extra)
    game.advance(2)
    session = memchannel.Session(game.mem, ["SOV", "GER"], game.new_lines, mod, tmp_path / "run",
                                 clock=game.clock(), sleep=game.sleeper(1))
    for _ in range(60):
        session.poll()
        if session.ready():
            break
        game.advance(1)
    assert session.ready("SOV") and session.ready("GER")
    ack = session.deliver_order("SOV", {"name": "steer_research",
                                        "arguments": {"technology": "t5", "level": "first"}})
    assert isinstance(ack, memchannel.Ack) and ack.ok == mb_ops.OK_RAN
    ack = session.deliver_order("GER", {"name": "queue_construction",
                                        "arguments": {"state": "219", "building": "civilian_factory",
                                                      "count": 3}})
    assert ack.ok == mb_ops.OK_RAN
    assert game.vm.ops_run == [("SOV", 1), ("GER", 5), ("GER", 5), ("GER", 5)]   # count 3 loops
    refused = session.deliver_order("SOV", {"name": "hire_advisor", "arguments": {}})
    assert isinstance(refused, NotReady) and "no live op" in refused.reason
    stats = session.stats()
    assert stats["SOV"]["acks"] == 1 and stats["GER"]["acks"] == 1


def _session(game, tmp_path, tags=("SOV",)):
    return memchannel.Session(game.mem, list(tags), game.new_lines, None, tmp_path / "run",
                              clock=game.clock(), sleep=game.sleeper(1))


def test_stage_watch_survives_a_rehash_and_a_reload_without_writing_orders(tmp_path):
    import random

    game = FakeGame(("SOV",), seed=53)
    game.advance(2)
    session = _session(game, tmp_path)
    events = {80: lambda: game.grow("SOV", 80), 200: game.reload}

    def sleep(_s):
        game.advance(1)
        action = events.pop(game.vm.hour, None)
        if action:
            action()

    report = memchannel.run_stage(session, "watch", tag="SOV", hours=300, clock=game.clock(),
                                  sleep=sleep, rng=random.Random(1))
    assert report["passed"], report
    assert report["game_hours"] >= 300 and report["beacon_checks"] > 250
    assert report["mismatches"] == 1                     # the rehash; the reload shows as a disc line
    assert report["searches"] == 4 and report["failed_searches"] == 0
    # read-only stage: the only writes are the discovery marks (done, rediscover)
    values = {memchannel.decode(d, "i32x1000") for _, d in game.mem.writes}
    assert values <= {float(modgen.MB_DONE), float(modgen.MB_REDISCOVER)}


def test_stage_echo_two_hundred_posts(tmp_path):
    import random

    game = FakeGame(("SOV", "GER"), seed=59)
    game.advance(2)
    session = _session(game, tmp_path, ("SOV", "GER"))
    report = memchannel.run_stage(session, "echo", tag="SOV", posts=200, clock=game.clock(),
                                  sleep=game.sleeper(1), rng=random.Random(2))
    assert report["passed"], report
    assert report["acks"] == 200 and report["p99_hours"] <= 2 and report["bad"] == []


def test_cli_refuses_a_pid_outside_pids_json(tmp_path, capsys):
    pids = tmp_path / "pids.json"
    pids.write_text("[]", encoding="utf-8")
    code = memchannel.main(["discover", "--pid", "1", "--pids", str(pids), "--save", str(tmp_path / "s"),
                            "--log", str(tmp_path / "g.log"), "--mod", str(tmp_path), "--run",
                            str(tmp_path / "run"), "--tag", "SOV"])
    assert code == 2 and '"passed": false' in capsys.readouterr().out
