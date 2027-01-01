"""#324 review of PR #340: a retraction is proven by game.log, never by the ack line's op; no
write before the beacon has moved (cache attach, after a pause); a dead game is let go of; the
cache, the lock shortcut, the spare write and process handles."""

from __future__ import annotations

import os
import threading
import time

import pytest

from hoi4_harness import memchannel, modgen, varnodes
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.memchannel import Ack, CellCache, Locator, NotReady, Timeout
from hoi4_harness.responder import LiveLink
from memgame_helpers import acks, channel, poll_until, ready, session, session_ready

SC = 100000


def _ready(seed: int, tmp_path, **kw):
    game = FakeGame(("SOV",), seed=seed, rate=kw.pop("rate", 2.0), **kw)
    game.advance(2)
    ch = channel(game, run_dir=tmp_path)
    ready(game, ch)
    return game, ch


def _mod_finishes_dispatch(game: FakeGame, ch, seq: int, op_logged: int, a0: int) -> None:
    """What the real mod does when it was already inside the op's effect while the helper wrote:
    it logs the ack line with op and seq as they are NOW, then sets ack = seq."""
    seq_now = memchannel.decode(game.mem.peek(ch.cells[memchannel.SEQ], 8), SC)
    args = "".join(f"|a{i}={a0 if i == 0 else 0}" for i in range(8))
    game.vm.log.append(f"[00:00:00][{game.vm.date()}]: LLMB|v5|mb|ack|tag=SOV|seq={int(seq_now)}"
                       f"|op={op_logged}{args}|ok=1")
    game._stamp()
    game.mem.poke(ch.cells[memchannel.ACK], memchannel.encode(seq_now if seq is None else seq, SC))


def test_324_a_dispatch_inside_the_op_while_seq_is_set_back_is_not_called_retracted(tmp_path):
    """The game read op=1 and is running it when the helper zeroes op and sets seq back; the mod
    then logs op=0 seq=prev and sets ack = prev. The ack cell reads prev: it looks retracted,
    but the order ran, so falling back to the plan would run it twice."""
    game, ch = _ready(101, tmp_path)
    game.pause()
    real_write = game.mem.write
    seq_cell = ch.cells[memchannel.SEQ]
    ran = []

    def write(address, data):
        real_write(address, data)
        value = memchannel.decode(data, SC)
        if address == seq_cell and ch.pending is not None and value == ch.pending.prev and not ran:
            ran.append(1)
            _mod_finishes_dispatch(game, ch, None, 0, 4545)
    game.mem.write = write
    got = ch.post(1, [4545], timeout_s=2.0)
    game.mem.write = real_write
    assert ran, "the race was not staged"
    assert isinstance(got, Timeout) and not got.retracted, got


def test_324_a_dispatch_inside_the_op_while_it_is_zeroed_is_not_called_retracted(tmp_path):
    """The game is inside op 1 when the helper zeroes op; its ack line then says op=0 and the ack
    cell reaches seq. The line's op is read after the effect, so it is no proof."""
    game, ch = _ready(103, tmp_path)
    game.pause()
    real_write = game.mem.write
    op_cell = ch.cells[memchannel.OP]

    def write(address, data):
        real_write(address, data)
        if address == op_cell and memchannel.decode(data, SC) == 0 and ch.pending is not None:
            _mod_finishes_dispatch(game, ch, ch.pending.seq, 0, 4646)
    game.mem.write = write
    got = ch.post(1, [4646], timeout_s=2.0)
    game.mem.write = real_write
    assert isinstance(got, Timeout) and not got.retracted, got


def test_324_a_retraction_is_proven_only_once_a_beacon_line_at_or_past_the_writes_arrives(tmp_path):
    """No dispatch at all: retracted, and only after game.log shows the beacon hour the helper
    read after its writes (lines come 0.4-4 s late here)."""
    game, ch = _ready(107, tmp_path, log_lag=(0.4, 4.0))
    game.pause()
    got = ch.post(1, [4747], timeout_s=2.0)                 # the last hour's lines still in flight
    assert isinstance(got, Timeout) and got.retracted, got
    game.resume()
    game.advance(3)
    assert not any("a0=4747" in line for line in acks(game))


def test_324_cells_from_the_cache_are_not_written_before_the_beacon_moves(tmp_path):
    """A load left the old nodes intact (names and frozen values): a responder that starts now
    loads them from the cache and they pass every guard. Nothing may be written to them."""
    game = FakeGame(("SOV",), seed=11, rate=2.0, log_lag=(0.4, 4.0))
    game.advance(3)
    first = session(game, ("SOV",), tmp_path / "a", cache_dir=tmp_path)
    session_ready(game, first)
    old = set(first.channels["SOV"].cells.values())
    game.reload(keep_old=True)
    late = session(game, ("SOV",), tmp_path / "b", cache_dir=tmp_path)
    mark = len(game.mem.writes)
    session_ready(game, late)
    ch = late.channels["SOV"]
    assert ch.cells == game.cells("SOV")
    assert not {a for a, _ in game.mem.writes[mark:]} & old
    assert ch.metrics["refinds"] >= 1


def test_324_a_post_right_after_a_load_that_kept_the_old_nodes_writes_nothing_to_them(tmp_path):
    """The owner sits on the load screen (the game still), loads, and play resumes; 1.5 s later
    an order is posted. The old nodes pass the guard; the post must not write them."""
    game = FakeGame(("SOV",), seed=7, rate=1.0)
    game.advance(3)
    ch = channel(game, run_dir=tmp_path)
    ready(game, ch)
    assert isinstance(ch.post(1, [11]), Ack)
    old = set(ch.cells.values())
    game.pause()
    sleep = game.sleeper()
    for _ in range(600):
        ch.poll()
        sleep(0.05)
    game.reload(keep_old=True)
    game.resume()
    for _ in range(30):
        ch.poll()
        sleep(0.05)
    mark = len(game.mem.writes)
    got = ch.post(1, [42], timeout_s=30)
    assert not {a for a, _ in game.mem.writes[mark:]} & old
    assert isinstance(got, NotReady), got                 # nothing written: the plan fallback is safe
    poll_until(game, ch.poll, ch.ready)
    assert ch.cells == game.cells("SOV")
    assert not {a for a, _ in game.mem.writes[mark:]} & old
    ack = ch.post(1, [43], timeout_s=30)
    assert isinstance(ack, Ack) and ack.args[0] == 43


def test_324_the_mod_rewriting_spare_between_write_and_read_back_does_not_trip_the_breaker(tmp_path):
    """In discovery the mod rewrites spare every hour; an hour landing between the helper's
    spare = 9 and its read-back is the mod's write, not corruption."""
    game = FakeGame(("SOV",), seed=13, rate=2.0)
    game.advance(3)
    ch = channel(game, run_dir=tmp_path)
    real_write = game.mem.write
    hits = []

    def write(address, data):
        real_write(address, data)
        if address == ch.cells.get(memchannel.SPARE) and memchannel.decode(data, SC) == modgen.MB_DONE \
                and not hits:
            hits.append(1)
            slot = modgen.mb_slot("SOV")
            i = modgen.MB_REGISTERS.index(memchannel.SPARE)
            disc = modgen.DISC_BASE + modgen.DISC_SLOT * slot + modgen.DISC_STRIDE * i + 4
            game.mem.poke(address, memchannel.encode(disc, SC))       # the mod's hour, mid-write
    game.mem.write = write
    took = ready(game, ch)
    game.mem.write = real_write
    assert hits, "the spare write was not staged"
    assert ch.metrics["breaker_trips"] == 0 and ch.metrics["refinds"] == 0
    assert took < 30


def test_324_a_locate_that_found_only_another_country_does_not_answer_this_one(tmp_path):
    """The cache holds a fresh GER entry only (GER's re-find); POL asks with no old beacon and
    must get a locate of its own, not 'no beacon node for slot'."""
    game = FakeGame(("GER", "POL"), seed=17, rate=2.0)
    game.advance(3)
    ger = modgen.mb_slot("GER")
    pol = modgen.mb_slot("POL")
    report = varnodes.locate_mailboxes(game.mem, [ger])
    for cells in report.cells.values():
        cells.t = 10.0
    CellCache(tmp_path, game.mem.pid, game.mem.create_time).save(report.cells, t=10.0)
    game.t = 20.0
    loc = Locator(game.mem, cache_dir=tmp_path, clock=game.clock(), sleep=game.sleeper())
    status, got = loc.want(pol, newer_than=5.0)
    assert status == "ok" and got.slot == pol, (status, got)
    assert loc.locates == 1


def test_324_a_cache_that_cannot_be_replaced_keeps_the_finished_locate(tmp_path, monkeypatch):
    """os.replace fails (WinError 5) while another process reads the cache: the scan's result
    stands, and the failure is journalled."""
    game = FakeGame(("SOV",), seed=19, rate=2.0)
    game.advance(3)
    notes = []

    def replace(src, dst):
        raise PermissionError(5, "Access is denied")
    monkeypatch.setattr(memchannel.os, "replace", replace)
    monkeypatch.setattr(memchannel.time, "sleep", lambda s: None)
    loc = Locator(game.mem, cache_dir=tmp_path, clock=game.clock(), sleep=game.sleeper(),
                  note=lambda kind, **f: notes.append(kind))
    status, got = loc.want(modgen.mb_slot("SOV"))
    assert status == "ok" and loc.error is None
    assert "cache_save_failed" in notes
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.skipif(os.name != "nt", reason="the sharing violation is Windows behaviour")
def test_324_a_cache_held_open_by_a_reader_is_replaced_once_it_is_closed(tmp_path):
    cache = CellCache(tmp_path, 1, 2)
    cache.save({}, t=1.0)
    reader = open(cache.path, "rb")                      # noqa: SIM115 - another process's read
    import threading
    threading.Timer(0.1, reader.close).start()
    cache.save({}, t=2.0)                                # retries past the reader
    assert '"t": 2.0' in cache.path.read_text(encoding="utf-8")


class _Proc:
    def __init__(self, image="C:\\Games\\HOI4\\hoi4.exe", alive=True):
        self.pid, self.image, self.create_time = 1, image, 1
        self.closed = False
        self._alive = alive

    def regions(self):
        return []

    def read(self, address, size):
        return b""

    def write(self, address, data):
        raise AssertionError("no write")

    def alive(self):
        return self._alive and not self.closed

    def close(self):
        self.closed = True


def _pids(tmp_path, *pids):
    import json
    path = tmp_path / "pids.json"
    path.write_text(json.dumps([{"role": "game", "status": "live", "image": "hoi4.exe", "pid": p}
                                for p in pids]), encoding="utf-8")
    return path


def _save(tmp_path):
    save = tmp_path / "s.hoi4"
    save.write_bytes(b"HOI4txt\nironman=no\n")
    return save


def test_324_open_game_closes_the_handle_of_a_process_that_is_not_hoi4(tmp_path):
    proc = _Proc(image="C:\\Windows\\notepad.exe")
    with pytest.raises(memchannel.Refused):
        memchannel.open_game(1, pid_files=[_pids(tmp_path, 1)], save=_save(tmp_path),
                             opener=lambda pid: proc)
    assert proc.closed


class _Turns(threading.Event):
    """A LiveLink's stop event that holds its thread at every wait, so the test moves it one turn
    at a time and no wall clock decides what it has done by then (#543). ``waits``: how long each
    wait asked for. The 60 s bounds only stop a hung link from hanging the run."""

    def __init__(self):
        super().__init__()
        self.waits: list[float] = []
        self._parked, self._go = threading.Semaphore(0), threading.Semaphore(0)

    def wait(self, timeout=None):
        self.waits.append(timeout)
        self._parked.release()
        self._go.acquire(timeout=60)
        return self.is_set()

    def set(self):
        super().set()
        self._go.release()

    def parked(self, said) -> None:
        assert self._parked.acquire(timeout=60), f"the link did not finish its turn: {said}"

    def turn(self, said) -> None:
        self._go.release()
        self.parked(said)


def _relaunch_link(tmp_path):
    """A link attached to the game of PID 100, held at its first wait."""
    pids = _pids(tmp_path, 100)
    procs = {100: _Proc(), 200: _Proc()}
    said: list[str] = []

    def starter(*, pid, **kw):
        return memchannel.Session.start(pid=pid, opener=lambda p: procs[p], threaded=False, **kw)
    link = LiveLink("SOV", pid_files=[pids], save_dir=tmp_path, game_log=tmp_path / "game.log",
                    mod_dir=tmp_path, run_dir=tmp_path / "run", save=_save(tmp_path),
                    starter=starter, log=said.append)
    (tmp_path / "game.log").write_text("", encoding="utf-8")
    link._stop = turns = _Turns()
    return link, turns, procs, said


def _stop(link) -> None:
    link.stop()
    link._thread.join(60)
    assert not link._thread.is_alive()


def test_324_a_live_link_lets_go_of_a_game_that_exited_and_attaches_to_the_relaunch(tmp_path):
    """A dead game reads as empty memory, never as an error: the link must notice the exit,
    close the handle and attach to the game pids.json names now."""
    link, turns, procs, said = _relaunch_link(tmp_path)
    link.start()
    try:
        turns.parked(said)
        assert getattr(link.session, "mem", None) is procs[100], said
        procs[100]._alive = False                        # the game crashed
        _pids(tmp_path, 100, 200)                        # the rig relaunched it (old row still live)
        turns.turn(said)
        assert getattr(link.session, "mem", None) is procs[200], said   # the exited PID is skipped
    finally:
        _stop(link)
    assert procs[100].closed
    assert any("has exited" in line for line in said)


def test_324_a_relaunch_written_after_the_link_found_no_live_game_is_attached_within_retry_s(
        tmp_path):
    """The CI flake of the test above, made deterministic: the link sees the crash, its attach
    finds only the dead PID in pids.json and gives up, and only then does the rig write the
    relaunch's row. The next attach must come retry_s later, not after a fixed 5 s."""
    link, turns, procs, said = _relaunch_link(tmp_path)
    link.retry_s = 0.05
    link.start()
    try:
        turns.parked(said)
        assert getattr(link.session, "mem", None) is procs[100], said
        procs[100]._alive = False                        # the game crashed
        turns.turn(said)
        assert any("not attached: PID 100 has exited" in line for line in said), said
        assert turns.waits[-1] == 0.05, turns.waits      # the wait it is in is retry_s
        _pids(tmp_path, 100, 200)                        # only now: the relaunch's row
        turns.turn(said)
        assert getattr(link.session, "mem", None) is procs[200], said
    finally:
        _stop(link)


def test_543_the_relaunch_tests_do_not_depend_on_the_wall_clock(tmp_path, monkeypatch):
    """A runner so slow that every reading of the clock is 10 s after the last one: a deadline
    of 5 s is over before the link has had a turn."""
    now = [time.monotonic()]

    def slow():
        now[0] += 10.0
        return now[0]

    monkeypatch.setattr(time, "monotonic", slow)
    exited = test_324_a_live_link_lets_go_of_a_game_that_exited_and_attaches_to_the_relaunch
    late = test_324_a_relaunch_written_after_the_link_found_no_live_game_is_attached_within_retry_s
    for name, test in (("exited", exited), ("late", late)):
        (tmp_path / name).mkdir()
        test(tmp_path / name)


def test_324_two_countries_whose_mailboxes_sit_side_by_side_each_attach_to_their_own(tmp_path):
    """Two harness countries set up in the same pass: their nodes are interleaved, every name has
    two nodes near each beacon. Until #1136 the channel refused to guess and never attached; the
    discovery values now tell each country's nodes apart, so both attach to their own nodes and
    every write lands in the writer's own mailbox."""
    game = FakeGame(("GER", "POL"), seed=23, rate=2.0, shared_arena=True)
    game.advance(3)
    beacons = [game.cells(t)[varnodes.BEACON] for t in ("GER", "POL")]
    assert abs(beacons[0] - beacons[1]) < 64 << 10        # the fake really put them side by side
    s = session(game, ("GER", "POL"), tmp_path)
    sleep = game.sleeper()
    for _ in range(400):
        s.poll()
        sleep(0.05)
    assert s.ready("GER") and s.ready("POL")
    own = {a for t in ("GER", "POL") for a in game.cells(t).values()}
    assert game.mem.writes and all(addr in own for addr, _ in game.mem.writes)
