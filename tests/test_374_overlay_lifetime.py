"""#374: a chat overlay ends with its session and follows one game, not any HOI4 window.

Rehearsal 3 (12-18): an overlay started by hand on 12-16 was still running and attached itself to
a new game's Load screen. Pure logic only: the windows and processes are stand-ins.
"""

import json
import sys
from types import SimpleNamespace

import test_366_overlay_menus as menus
from hoi4_harness import baked, play_session
from hoi4_harness.chat_overlay import LINGER_S, RELAUNCH_GRACE_S, Lifetime, read_session_games


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_374_overlay_exits_once_its_parent_process_is_gone():
    parent = {"up": True}
    life = Lifetime(parent_alive=lambda: parent["up"])
    assert life.step([(11, 100)]) == 11 and life.reason is None
    parent["up"] = False
    assert life.step([(11, 100)]) is None
    assert "session" in life.reason


def test_374_bound_overlay_never_moves_to_another_window_and_exits_with_its_game():
    alive = {100: True, 200: True}
    life = Lifetime(parent_alive=lambda: True, alive=lambda pid: alive[pid])
    assert life.step([(11, 100)]) == 11                   # binds to the first game
    assert life.step([(22, 200), (11, 100)]) == 11        # a second game window: ignored
    assert life.step([]) is None and life.reason is None  # no window this moment, still running
    alive[100] = False                                    # the game exits
    assert life.step([(22, 200)]) is None                 # not the other game
    assert "exited" in life.reason
    assert life.step([(22, 200)]) is None                 # and stays ended


def test_374_session_follows_only_its_pids_json_game_and_a_listed_relaunch(tmp_path):
    pids = tmp_path / "pids.json"
    pids.write_text(json.dumps([{"pid": 300, "role": "game", "image": "hoi4.exe", "status": "live"}]))
    clock, alive = _Clock(), {200: True, 300: True, 400: True}
    life = Lifetime(parent_alive=lambda: True, alive=lambda pid: alive[pid], clock=clock,
                    session_games=lambda: read_session_games(pids))
    assert life.step([(22, 200)]) is None                  # a game this session did not start
    assert life.step([(22, 200), (33, 300)]) == 33
    alive[300] = False                                     # exits; the session relaunches it
    pids.write_text(json.dumps([{"pid": 300, "role": "game", "status": "dead"},
                                {"pid": 400, "role": "game", "status": "live"}]))
    assert life.step([(22, 200), (44, 400)]) == 44 and life.reason is None
    alive[400] = False
    pids.write_text(json.dumps([{"pid": 400, "role": "game", "status": "dead"}]))
    assert life.step([(22, 200)]) is None and life.reason is None   # a moment for a relaunch
    clock.t = RELAUNCH_GRACE_S + 1
    assert life.step([(22, 200)]) is None and "exited" in life.reason


def test_374_session_waits_for_a_listed_relaunch_whose_window_is_not_up_yet(tmp_path):
    """play-ai keeps running while a game runs, so a relaunch inside a session is its game too: the
    new hoi4.exe is listed in pids.json well before its window shows. Review of #375: the overlay
    exited at the first tick after the old game died, so the relaunch had no panel."""
    pids = tmp_path / "pids.json"
    pids.write_text(json.dumps([{"pid": 300, "role": "game", "status": "live"}]))
    clock, alive = _Clock(), {300: True, 400: True}
    life = Lifetime(parent_alive=lambda: True, alive=lambda pid: alive[pid], clock=clock,
                    session_games=lambda: read_session_games(pids))
    assert life.step([(33, 300)]) == 33
    alive[300] = False                                     # exits; pids.json not refreshed yet
    assert life.step([]) is None and life.reason is None
    pids.write_text(json.dumps([{"pid": 300, "role": "game", "status": "dead"},
                                {"pid": 400, "role": "game", "status": "live"}]))
    clock.t = 10 * RELAUNCH_GRACE_S                        # the new game loads for a long time
    assert life.step([]) is None and life.reason is None
    assert life.step([(44, 400)]) == 44 and life.reason is None


def test_374_session_overlay_binds_only_to_a_game_its_pids_json_lists(tmp_path):
    """Review of #375: with an empty pids.json (the game not started yet) the overlay bound to
    whatever HOI4 window was there, and then never moved to its own game."""
    pids = tmp_path / "pids.json"
    pids.write_text("[]")
    life = Lifetime(parent_alive=lambda: True, session_games=lambda: read_session_games(pids))
    assert life.step([(22, 200)]) is None and life.pid is None
    pids.write_text(json.dumps([{"pid": 300, "role": "game", "status": "live"}]))
    assert life.step([(22, 200), (33, 300)]) == 33


def test_374_the_game_process_is_looked_up_when_bound_not_after_it_exits():
    """Review of #375: the process handle (which pins the PID) was first taken once the window had
    gone, by which time the PID could name another process: the overlay would wait for it forever."""
    looked = []
    life = Lifetime(alive=lambda pid: looked.append(pid) or True)
    assert life.step([(11, 100)]) == 11
    assert looked == [100]


def test_374_the_job_takes_only_real_children_never_a_pid():
    """Review of #375: ``add`` opened the PID of whatever it was given; a test's stand-in child
    with pid=4242 put that real process in the job, which kills it when the test run exits."""
    import subprocess

    job = play_session.HelperJob()
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        assert job.add(SimpleNamespace(pid=sleeper.pid, poll=lambda: None)) is False
        assert job.add(sleeper) is (sys.platform == "win32")   # its own child, by Popen's handle
    finally:
        sleeper.kill()
        sleeper.wait()


def test_374_hand_started_overlay_exits_when_no_game_comes_back_within_the_linger():
    clock, alive = _Clock(), {100: True, 200: True}
    life = Lifetime(alive=lambda pid: alive[pid], clock=clock)   # by hand: no parent
    assert life.step([(11, 100)]) == 11
    alive[100] = False
    assert life.step([]) is None and life.reason is None
    clock.t = LINGER_S - 1
    assert life.step([]) is None and life.reason is None
    clock.t = LINGER_S + 1
    assert life.step([(22, 200)]) is None                 # too late: a later game is not its own
    assert "no game window" in life.reason


def test_374_hand_started_overlay_moves_to_a_game_started_again_within_the_linger():
    clock, alive = _Clock(), {100: True, 200: True}
    life = Lifetime(alive=lambda pid: alive[pid], clock=clock)
    assert life.step([(11, 100)]) == 11
    alive[100] = False
    assert life.step([]) is None
    clock.t = 60.0
    assert life.step([(22, 200)]) == 22 and life.reason is None   # today's behaviour, by hand
    alive[200] = False
    clock.t = 60.0 + LINGER_S - 1                         # the linger restarts from this close
    assert life.step([]) is None and life.reason is None


def test_374_hand_started_overlay_still_waits_for_a_first_game():
    clock = _Clock()
    life = Lifetime(clock=clock)
    clock.t = 10 * LINGER_S
    assert life.step([]) is None and life.reason is None
    assert life.step([(11, 100)]) == 11


def test_374_read_session_games_reads_only_live_game_rows(tmp_path):
    pids = tmp_path / "pids.json"
    assert read_session_games(pids) == []
    pids.write_text(json.dumps([{"pid": 1, "role": "game", "status": "live"},
                                {"pid": 2, "role": "game", "status": "dead"},
                                {"pid": 3, "role": "helper", "status": "live"}, "junk"]))
    assert read_session_games(pids) == [1]
    pids.write_text("{not json")
    assert read_session_games(pids) == []


def test_374_overlay_tick_closes_the_panel_when_its_session_ends(tmp_path, monkeypatch):
    from hoi4_harness.chat import ChatLog
    from hoi4_harness.chat_gui import ChatModel
    from hoi4_harness.chat_overlay import Overlay
    from hoi4_harness.players import PlayersRegistry

    monkeypatch.setitem(sys.modules, "tkinter", menus._fake_tk())
    model = ChatModel(ChatLog(tmp_path / "chat.jsonl"),
                      PlayersRegistry(tmp_path / "players.json", alive=lambda pid: pid == 1),
                      ("ENG",), {"SOV": "Soviet Union"})
    parent = {"up": True}
    overlay = Overlay(model, menus._Win(), lifetime=Lifetime(parent_alive=lambda: parent["up"]))
    destroyed = []
    overlay.root.destroy = lambda: destroyed.append(True)
    overlay.tick()
    assert overlay.game == 1 and not destroyed
    parent["up"] = False
    overlay.tick()
    assert destroyed == [True]


def _session(tmp_path, monkeypatch, job):
    game, user = tmp_path / "game", tmp_path / "user"
    game.mkdir()
    (game / "hoi4.exe").write_text("")
    (user / "mod" / "llm_bridge").mkdir(parents=True)
    spawned = []

    class Child:
        def __init__(self, argv, **kw):
            self.argv = argv
            spawned.append(self)

        def terminate(self):
            pass

    channel = SimpleNamespace(config=SimpleNamespace(effect_command="eval_effect"),
                              index=SimpleNamespace(tags={"GER", "SOV"}),
                              plan=lambda call, state: SimpleNamespace(lines=[]))
    monkeypatch.setattr(baked, "offline_channel", lambda game_dir, tag: channel)
    plan = {"rules": [], "summary": "x"}
    monkeypatch.setattr(baked, "make_plan", lambda *a, **k: (plan, baked.compile_plan(plan, "SOV", channel)))
    session = play_session.Session("GER", ["SOV"], game_dir=game, user_dir=user, run_root=tmp_path / "runs",
                                    out=lambda s: None, running=lambda: False, spawn=Child, job=job,
                                    find_games=lambda: [])
    monkeypatch.setattr(session, "check", lambda: [])
    monkeypatch.setattr(session, "prepare_playset", lambda: None)
    monkeypatch.setattr(play_session.Session, "wait", lambda self, **k: None)
    monkeypatch.setattr(play_session.Session, "wait_ready", lambda self, **k: [])
    return session, spawned


def test_374_play_ai_ties_the_overlay_to_itself_and_jobs_the_helpers_not_the_game(tmp_path, monkeypatch):
    import os

    added = []
    job = SimpleNamespace(add=lambda child: added.append(child) or True)
    session, spawned = _session(tmp_path, monkeypatch, job)
    assert session.run() == 0
    overlay = next(c for c in spawned if "chat-overlay" in c.argv)
    argv = [str(a) for a in overlay.argv]
    assert argv[argv.index("--parent-pid") + 1] == str(os.getpid())
    assert argv[argv.index("--pid-file") + 1] == str(session.game_pids.path)
    responder = next(c for c in spawned if "baked" in c.argv)
    game = next(c for c in spawned if str(c.argv[0]).endswith("hoi4.exe"))
    assert overlay in added and responder in added
    assert game not in added


def test_374_chat_overlay_by_hand_needs_no_new_arguments(monkeypatch):
    from hoi4_harness import chat_overlay, cli

    got = {}
    monkeypatch.setattr(chat_overlay, "run", lambda *a, **k: got.update(args=a, kw=k) or 0)
    args = cli.build_parser().parse_args(["chat-overlay", "--to", "SOV"])
    assert args.func(args) == 0
    assert got["args"][0] == "SOV"
    assert got["kw"]["parent_pid"] is None and got["kw"]["pid_file"] is None
    assert got["kw"]["linger_s"] == LINGER_S
    args = cli.build_parser().parse_args(["chat-overlay", "--parent-pid", "42", "--pid-file", "p.json",
                                          "--linger", "2"])
    args.func(args)
    assert got["kw"]["parent_pid"] == 42 and str(got["kw"]["pid_file"]) == "p.json"
    assert got["kw"]["linger_s"] == 120.0
