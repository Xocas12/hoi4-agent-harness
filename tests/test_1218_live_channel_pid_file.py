"""#354: play-ai keeps a pids.json the responders' live channel can attach to, and LiveLink says
when it waits for a game that no pid file names."""

import json
from types import SimpleNamespace

from hoi4_harness import memchannel, play_session
from hoi4_harness.responder import LiveLink
from hoi4_harness.session_pids import GamePids


class Games:
    """A fake process list: pid -> creation time."""

    def __init__(self, **running):
        self.running = {int(k[1:]): v for k, v in running.items()}

    def __call__(self):
        return list(self.running.items())


def _session(tmp_path, games, **kw):
    spawned = []

    def spawn(argv, **kws):
        spawned.append(argv)
        return SimpleNamespace(pid=4242, poll=lambda: None, terminate=lambda: None)

    session = play_session.Session("POL", ["GER", "SOV"], game_dir=tmp_path, user_dir=tmp_path / "user",
                                   run_root=tmp_path / "runs", spawn=spawn, out=lambda line: None,
                                   live_channel=True, find_games=games, **kw)
    return session, spawned


def test_354_every_responder_gets_the_sessions_pid_file(tmp_path):
    session, spawned = _session(tmp_path, Games())
    session.start_helpers()
    responders = [a for a in spawned if "baked" in a]
    assert len(responders) == 2
    for argv in responders:
        assert argv[argv.index("--pid-file") + 1] == str(session.dir / "pids.json")
    assert json.loads((session.dir / "pids.json").read_text(encoding="utf-8")) == []


def test_354_the_launched_game_is_a_live_game_row_the_memchannel_accepts(tmp_path):
    games = Games()
    session, _ = _session(tmp_path, games)
    session.start_helpers()
    games.running[4242] = session.game_pids.since + 1
    session.launch()                               # the unhooked launch: the spawned process
    session.game_pids.stop()
    assert memchannel.allowed_pids([session.dir / "pids.json"]) == {4242}


def test_354_the_hooked_game_pid_is_recorded(tmp_path, monkeypatch):
    games = Games()
    session, _ = _session(tmp_path, games, hook_docs=True)
    session.start_helpers()

    def hooked():
        session.hook_game_pid = 777
        games.running[777] = session.game_pids.since + 3

    monkeypatch.setattr(session, "launch_hooked", hooked)
    session.launch()
    session.game_pids.stop()
    assert memchannel.allowed_pids([session.dir / "pids.json"]) == {777}


def test_354_a_game_started_another_way_is_the_newest_one_after_the_session_start(tmp_path):
    games = Games(p25704=1000.0)                   # the person's game, running before the session
    # its command line names the session's folder (#680)
    book = GamePids(tmp_path / "pids.json", since=2000.0, find=games, owns=lambda pid: True)
    book.reset()
    assert book.refresh() == []                    # never a game that was already running
    games.running[31] = 2005.0
    games.running[32] = 2009.0
    assert book.refresh() == [32]
    assert memchannel.allowed_pids([book.path]) == {32}


def test_354_an_exited_game_is_dead_and_a_relaunch_is_a_new_live_row(tmp_path):
    games = Games()
    book = GamePids(tmp_path / "pids.json", since=2000.0, find=games, owns=lambda pid: True)
    book.reset()
    games.running[50] = 2001.0
    book.record(50)
    assert book.refresh() == [50]
    del games.running[50]                          # the game quits
    assert book.refresh() == []
    assert [r["status"] for r in book.rows()] == ["dead"]
    assert memchannel.allowed_pids([book.path]) == set()
    games.running[60] = 2100.0                     # the relaunch
    assert book.refresh() == [60]
    assert [(r["pid"], r["status"]) for r in book.rows()] == [(50, "dead"), (60, "live")]
    games.running[60] = 2200.0                     # the same PID, now another process
    assert book.refresh() == [60]
    assert [r["status"] for r in book.rows()] == ["dead", "dead", "live"]


def test_354_live_link_says_once_that_it_waits_for_the_game(tmp_path):
    now = [0.0]
    said: list[str] = []
    pids = tmp_path / "pids.json"
    pids.write_text("[]", encoding="utf-8")
    link = LiveLink("GER", pid_files=[pids], save_dir=tmp_path, game_log=tmp_path / "game.log",
                    mod_dir=tmp_path, run_dir=tmp_path, log=said.append, clock=lambda: now[0])
    for _ in range(40):                            # 200 s of 5 s attach attempts
        assert link.attach() is False
        now[0] += 5.0
    waiting = [line for line in said if "waiting for the game's process" in line]
    assert waiting == [f"live channel GER: waiting for the game's process (no live game row in {pids})"]
