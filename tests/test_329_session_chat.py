"""#329: each play-ai matchup has its own chat file, used by its responders and its overlay."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import play_session

#: The sessions this module's test launched: launch() starts the game-pids poll, which reads
#: pids.json every few seconds until stopped. Left running it went on into later tests (#604).
LAUNCHED: list = []


@pytest.fixture(autouse=True)
def _stop_launched_sessions():
    yield
    while LAUNCHED:
        LAUNCHED.pop().game_pids.stop()


def _helpers(tmp_path, me, ais):
    spawned, said = [], []

    def spawn(argv, **kw):
        spawned.append((argv, kw.get("env") or {}))
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None)

    session = play_session.Session(me, ais, game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=tmp_path / "runs", out=said.append, spawn=spawn,
                                   running=lambda: False, launch_game=False)
    session.start_helpers()
    LAUNCHED.append(session)
    session.launch()
    return session, spawned, said


def test_329_responders_and_overlay_use_the_matchups_own_chat(tmp_path):
    session, spawned, _ = _helpers(tmp_path, "POL", ["GER"])
    chat = tmp_path / "runs" / "play-pol-vs-ger" / "chat.jsonl"
    assert session.chat == chat
    for argv, env in spawned:
        flag = "--chat-file" if "baked" in argv else "--chat"
        assert argv[argv.index(flag) + 1] == str(chat)
        assert env["HOI4_CHAT"] == str(chat)
    assert {("baked" in a) for a, _ in spawned} == {True, False}      # a responder and the overlay


def test_329_a_new_matchup_starts_empty_and_the_same_one_keeps_its_history(tmp_path):
    first, _, _ = _helpers(tmp_path, "POL", ["GER"])
    first.chat.write_text('{"id": 1}\n', encoding="utf-8")
    other, _, _ = _helpers(tmp_path, "GER", ["SOV"])
    assert other.chat != first.chat and not other.chat.exists()
    again, _, _ = _helpers(tmp_path, "POL", ["GER"])
    assert again.chat == first.chat and again.chat.read_text(encoding="utf-8") == '{"id": 1}\n'


def test_329_launch_text_says_how_to_chat_from_a_terminal(tmp_path):
    session, _, said = _helpers(tmp_path, "POL", ["GER"])
    assert f'hoi4-harness chat --chat "{session.chat}" --to GER' in "\n".join(said)
    assert os.environ.get("HOI4_CHAT") != str(session.chat)     # the parent's own env is untouched


def test_329_a_seen_mark_from_the_old_shared_chat_does_not_hide_the_new_files_messages(tmp_path):
    import json

    from hoi4_harness.chat import ChatChannel, ChatLog

    run_dir = tmp_path / "play-pol-vs-ger" / "ger"
    run_dir.mkdir(parents=True)
    (run_dir / "chat_seen.json").write_text(json.dumps({"GER": 140}))   # counted on the shared file
    log = ChatLog(tmp_path / "play-pol-vs-ger" / "chat.jsonl")
    channel = ChatChannel(log, "GER", run_dir / "chat_seen.json")
    log.post("POL", "GER", "Danzig stays Polish.")
    assert [m.text for m in channel.new()] == ["Danzig stays Polish."]


def test_329_the_printed_chat_path_works_from_any_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=Path("runs"), out=lambda line: None)
    assert session.chat.is_absolute()
    assert session.chat == tmp_path / "runs" / "play-pol-vs-ger" / "chat.jsonl"
