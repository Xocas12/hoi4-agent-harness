"""#338 review follow-ups to PR #347: what the chat-quality fixes did to ordinary chat.

tidy() split on every '.', so "1.5k planes" reached the person as "1. 5k planes" and a bare "?"
came back empty. bot_speak() refused player lines that only shared a word with a holding stub
("britain will stand by you? sure lol"). A sender's date floor reached into an earlier game kept
in the same matchup's chat.jsonl. The quick session, which has no schema, dropped an answer
written as bare strings. warm() restarted two CLI processes each game month with nobody waiting.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from hoi4_harness import play_session
from hoi4_harness.chat import GAME_DATE_FILE, ChatLog
from hoi4_harness.chat_voice import bot_speak, tidy
from test_338_session_speed import Warmable
from test_baked_chat import World


def test_338_tidy_keeps_decimals_abbreviations_and_bare_punctuation():
    assert tidy("i have 1.5k planes") == "i have 1.5k planes"
    assert tidy("your 2.5 divisions lol") == "your 2.5 divisions lol"
    assert tidy("U.S. stays out") == "U.S. stays out"
    assert tidy("i've got 1.5k planes, the u.s. won't save you") == (
        "i've got 1.5k planes, the u.s. won't save you")
    for text in ("?", "...", "!!!"):
        assert tidy(text) == text
    # ... and still drops a sentence it already said
    assert tidy("we push. we push. then warsaw.") == "we push. then warsaw."


def test_338_player_lines_that_share_a_word_with_a_stub_are_sent():
    for text in ("you think the uk will stand by poland?",
                 "britain will stand by you? sure lol",
                 "britain won't stand by you lol",
                 "one moment you want peace, the next you mobilize",
                 "i need to check with italy first",
                 "let me check if my tanks agree lol",
                 "rule one: never trust the french",
                 "feel free to try"):
        assert bot_speak(text) is None, text
    for text in ("give me a moment", "Stand by.", "ok. one moment.", "let me check that",
                 "i need to check.", "rule ger_poland_push: hold", "feel free to ask"):
        assert bot_speak(text), text


def test_338_an_earlier_game_s_dates_do_not_stamp_a_new_one(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    log.set_game_date("1940-04-28")
    log.post("GER", "person", "norway's next", date="1940-04-28")
    log.post("person", "GER", "we'll see")
    log.set_game_date("1939-08-14")                 # a new game in the same matchup, or a reload
    assert log.post("person", "GER", "danzig?").date == "1939-08-14"
    assert log.post("GER", "person", "mine", date="1939-08-14").date == "1939-08-14"
    # within the game the floor still holds (the 12-18 stamp)
    log.set_game_date("1939-08-22")
    log.post("GER", "person", "first", date="1939-08-22")
    assert log.post("GER", "person", "second", date="1939-08-16").date == "1939-08-22"


def test_338_a_session_start_clears_the_last_session_s_game_date(tmp_path):
    folder = tmp_path / "runs" / "play-pol-vs-ger"
    folder.mkdir(parents=True)
    (folder / GAME_DATE_FILE).write_text(json.dumps({"date": "1940-04-28", "ts": 1.0}))
    session = play_session.Session(
        "POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path, run_root=tmp_path / "runs",
        out=lambda _: None, running=lambda: False, launch_game=False,
        spawn=lambda argv, **kw: SimpleNamespace(poll=lambda: None, terminate=lambda: None))
    session.start_helpers()
    assert not (folder / GAME_DATE_FILE).exists()
    assert ChatLog(session.chat).post("person", "GER", "hi").date is None


def test_338_the_quick_session_s_answer_as_bare_strings_is_sent(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())

    def chat(text, session, **_):
        if session.role == "quick":
            return {"messages": ["not telling you that lol"], "wants_plan_change": False}
        return SimpleNamespace(timed_out=True, is_error=False, error="", structured=None, text="",
                               elapsed_s=30.0)

    ger = w.responder("GER", chat)
    assert "\"to\": \"person\"" in ger.quick_session.system
    w.log.post("person", "GER", "how many divisions on my border?")
    ger.tick()
    assert [(m.frm, m.to, m.text) for m in w.log.messages()][-1] == (
        "GER", "person", "not telling you that lol")


def test_338_with_no_person_the_sessions_are_not_kept_warm(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person=None, llm=("GER", "SOV"))
    ger = w.responder("GER")
    ger.chat_session, ger.quick_session = Warmable("chat"), Warmable("quick")
    ger.tick()
    assert ger.chat_session.warmed == 0 and ger.quick_session.warmed == 0
