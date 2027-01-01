"""#1061: play-ai says when the game is at the main menu, when it is closing, and when it closed."""

from __future__ import annotations

import json
from pathlib import Path

from hoi4_harness import cmdchannel, quit_watch
from hoi4_harness.quit_watch import IN_GAME, NO_DLL, NO_FRAMES, OUT_OF_GAME, QuitWatch


def _watch(tmp_path, states):
    said, now = [], [0.0]
    seq = iter(states)
    watch = QuitWatch(said.append, lambda: next(seq), tmp_path / "quit_watch.jsonl",
                      clock=lambda: now[0])
    return watch, said, now


def _run(watch, now, steps):
    for _ in range(steps):
        watch.poll()
        now[0] += 30.0


def test_1061_at_the_main_menu_for_3_min_is_said_once(tmp_path):
    watch, said, now = _watch(tmp_path, [IN_GAME] * 2 + [OUT_OF_GAME] * 10)
    _run(watch, now, 12)
    assert len(said) == 1 and said[0].startswith("The game has been out of a game for 3 min")
    assert "Exit to desktop" in said[0]


def test_1061_out_of_a_game_before_any_game_is_the_start_not_a_quit(tmp_path):
    watch, said, now = _watch(tmp_path, [OUT_OF_GAME] * 20 + [NO_FRAMES] * 5)
    _run(watch, now, 25)
    assert said == []


def test_1061_no_frames_is_said_after_1_min_and_again_every_5(tmp_path):
    watch, said, now = _watch(tmp_path, [IN_GAME] + [NO_FRAMES] * 24)
    _run(watch, now, 25)
    assert said[0].startswith("The game has drawn no frame for 1 min: it is closing, or minimized")
    assert [s.split(":")[0] for s in said[1:]] == ["Still no frame from the game after 6 min",
                                                  "Still no frame from the game after 11 min"]


def test_1061_back_in_a_game_starts_over(tmp_path):
    watch, said, now = _watch(tmp_path, [IN_GAME] + [OUT_OF_GAME] * 7 + [IN_GAME] + [OUT_OF_GAME] * 7)
    _run(watch, now, 16)
    assert len(said) == 2


def test_1061_the_closing_time_and_the_state_rows(tmp_path):
    watch, said, now = _watch(tmp_path, [IN_GAME, OUT_OF_GAME, NO_FRAMES])
    _run(watch, now, 3)
    watch.ended()
    assert said[-1].startswith("The game closed at ")
    assert said[-1].endswith(", 1 min after it last showed a game.")
    rows = [json.loads(line)["state"] for line in
            (tmp_path / "quit_watch.jsonl").read_text(encoding="utf-8").splitlines()]
    assert rows == [IN_GAME, OUT_OF_GAME, NO_FRAMES, "closed"]


def test_1061_without_the_dll_only_the_closing_time(tmp_path):
    said = []
    watch = QuitWatch(said.append, None, None)
    for _ in range(50):
        watch.poll()
    watch.ended()
    assert len(said) == 1 and said[0].startswith("The game closed at ")


class _Transport:
    """A DLL that answers a state read as the rig's does: ``paused=-1`` outside a game."""

    def __init__(self, reply):
        self.reply, self.lines, self.injected = reply, [], False

    def attach(self):
        pass

    def inject(self, dll):          # pragma: no cover - must never be called
        self.injected = True

    def signatures_matched(self):
        return True

    def recipe_version(self):
        return 4

    def send(self, message):
        if self.reply == "no pipe":
            raise FileNotFoundError("no pipe")
        seq = int.from_bytes(message[4:8], "little")
        if self.reply is not None:
            self.lines.append(f"LLMB|v5|dll|ack|seq={seq}|ctor=0x0|posted=0|guard=0|state=1|"
                              f"check=wrapper|lax=1|us=0|paused={self.reply}|speed=2")

    def acks(self):
        out, self.lines = self.lines, []
        return out


def test_1061_the_probe_reads_the_dlls_answer_and_never_injects(tmp_path, monkeypatch):
    made = []
    replies = {1: 0, 2: -1, 3: None, 4: "no pipe"}

    def transport(pid, log_dir):
        made.append(_Transport(replies[pid]))
        return made[-1]

    monkeypatch.setattr(quit_watch, "PipeTransport", transport)
    want = {1: IN_GAME, 2: OUT_OF_GAME, 3: NO_FRAMES, 4: NO_DLL}
    for pid, state in want.items():
        probe = quit_watch.dll_probe(lambda pid=pid: [pid], Path(tmp_path / "llmb_cmd.dll"),
                                     timeout=0.05)
        assert probe() == state, pid
    assert len(made) == 4 and not any(t.injected for t in made)
    assert quit_watch.dll_probe(lambda: [], Path(tmp_path / "x.dll"))() is None


def test_1061_the_state_read_is_the_clocks_which_posts_nothing():
    assert cmdchannel.STATE.flags & cmdchannel.FLAG_STATE


def test_1061_play_ai_waits_with_the_watch_and_prints_the_closing_time(tmp_path):
    from hoi4_harness import play_session

    said, alive = [], iter([True, True, True, False])

    class S:
        dir = tmp_path
        command_dll = None
        quit_watch = play_session.Session.quit_watch

        def out(self, line):
            said.append(line)

        def running(self):
            return next(alive, False)

        def check_responders(self):
            pass

        def check_person(self):                          # #1417's line; not what this checks
            pass

        def check_connection(self):                      # #1119's line; not what this checks
            pass

    play_session.Session.wait(S(), poll=0, sleep=lambda s: None)
    assert len(said) == 1 and said[0].startswith("The game closed at ")
