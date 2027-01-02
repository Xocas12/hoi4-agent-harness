"""#1607 (U1599A): a seat asked to stop starts no model turn. ENG's responder was asked to stop at
14:06:27, handed the units back at 14:06:30, and still ran a diplomacy turn at 14:06:46 and
started a new planning session (sonnet, pid 33748): nothing reached the game, but a stopped seat
should start nothing."""

import threading
import time

from hoi4_harness.agent.llm import claude_session as cs


def test_1607_after_the_stop_an_ask_answers_at_once_and_starts_no_process(tmp_path):
    started = []

    def popen(*args, **kwargs):
        started.append(args)
        raise AssertionError("a model process was started after the stop")

    lines = []
    session = cs.ClaudeSession("haiku", cwd=tmp_path, popen=popen, log=lines.append)
    cs.refuse_new_turns("play-ai asked this seat to stop")
    reply = session.ask("What now?", deadline_s=1.0)
    assert reply.is_error and "play-ai asked this seat to stop" in reply.error
    assert not started
    assert any("no turn" in line for line in lines), lines
    try:
        session.start()
    except cs.SessionError as exc:
        assert "no model process starts" in str(exc)
    else:
        raise AssertionError("start() started after the stop")
    assert not started


def test_1607_the_quit_file_refuses_new_turns_while_a_turn_holds_the_tick(tmp_path):
    from hoi4_harness import cli
    from hoi4_harness.responder_watch import QUIT_FILE

    done = threading.Event()

    class Busy:
        kick = threading.Event()
        steady_save = None

        def start_leases(self):
            return self

        def tick(self):
            done.wait(5.0)

        def hand_back(self):
            pass

        def close(self):
            pass

    said = []
    t = threading.Thread(target=cli._run_responder, args=(Busy(), tmp_path, said.append),
                         kwargs={"tick_s": 0.1}, daemon=True)
    t.start()
    time.sleep(0.3)
    assert not cs.turns_refused()
    (tmp_path / QUIT_FILE).write_text("", encoding="utf-8")
    deadline = time.monotonic() + 2.0
    while not cs.turns_refused() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert cs.turns_refused() == "play-ai asked this seat to stop"
    assert any("no new model turn" in line for line in said), said
    done.set()
    t.join(5.0)
    assert not t.is_alive()
