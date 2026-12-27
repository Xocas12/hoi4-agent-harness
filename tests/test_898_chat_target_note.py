"""#898: chat says when nobody will read a message: a tag outside the session, or no session."""

import json

from hoi4_harness import cli


def _session(tmp_path, ais):
    folder = tmp_path / "play-ger-vs-sov"
    folder.mkdir()
    (folder / "session.json").write_text(json.dumps({"me": "GER", "ais": ais}), encoding="utf-8")
    return folder / "chat.jsonl"


def test_898_a_tag_outside_the_session_gets_a_note(tmp_path, capsys):
    chat = _session(tmp_path, ["SOV"])
    assert cli.main(["chat", "--chat", str(chat), "--to", "XXX", "hi"]) == 0
    out = capsys.readouterr().out
    assert "to XXX: hi" in out
    assert "XXX is not an LLM country in this session (SOV)" in out


def test_898_no_session_beside_the_chat_file_gets_a_note(tmp_path, capsys):
    chat = tmp_path / "typo folder" / "chat.jsonl"
    assert cli.main(["chat", "--chat", str(chat), "--to", "SOV", "hi"]) == 0
    assert "no play-ai session in" in capsys.readouterr().out


def test_898_a_message_to_a_session_country_prints_as_before(tmp_path, capsys):
    chat = _session(tmp_path, ["SOV", "ENG"])
    assert cli.main(["chat", "--chat", str(chat), "--to", "sov", "hello"]) == 0
    assert cli.main(["chat", "--chat", str(chat), "--to", "global", "all"]) == 0
    out = capsys.readouterr().out
    assert "note:" not in out and "to SOV: hello" in out
