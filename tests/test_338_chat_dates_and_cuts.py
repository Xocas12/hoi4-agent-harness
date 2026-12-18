"""#338 in the chat file itself (chat.ChatLog.post): every line carries the game date at sending,
the dates never go back per sender, and a long line is cut at a word, never inside one."""

from __future__ import annotations

import re

from hoi4_harness.chat import ELLIPSIS, MAX_CHARS, ChatLog


def test_338_a_line_posted_without_a_date_gets_the_game_date(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    log.set_game_date("1939-08-22")
    m = log.post("person", "GER", "how many divisions on my border?")     # the chat command
    assert m.date == "1939-08-22"
    assert log.messages()[-1].date == "1939-08-22"


def test_338_a_sender_s_dates_never_go_back(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    log.set_game_date("1939-08-22")                # the floor holds within the game being played
    log.post("GER", "person", "first", date="1939-08-22")
    late = log.post("GER", "person", "second", date="1939-08-16")          # the 12-18 stamp
    assert late.date == "1939-08-22"
    log.post("POL", "GER", "other sender", date="1939-08-10")
    assert [m.date for m in log.messages()] == ["1939-08-22", "1939-08-22", "1939-08-10"]
    assert log.post("GER", "person", "third", date="1939-09-01").date == "1939-09-01"


def test_338_a_long_line_is_cut_at_a_word_not_inside_one(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    text = ("rule ger_poland_push: set_front_order goes into the plan; " * 60).strip()
    m = log.post("GER", "person", text)
    assert m.cut and len(m.text) <= MAX_CHARS and m.text.endswith(ELLIPSIS)
    body = m.text[:-len(ELLIPSIS)]
    # ... at a word's end: what follows in the original is a space or punctuation, not a letter
    assert text.startswith(body) and re.match(r"[\s:;,]", text[len(body)]), m.text[-40:]
    sentences = ("Danzig is mine. " * 200).strip()
    assert log.post("GER", "person", sentences).text.endswith("Danzig is mine.")
