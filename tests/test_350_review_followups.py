"""#350, review follow-ups to PR #351:

1. the overlay's read markers are message ids, and a fresh rig chat counts from 1 again: they go
   with the old chat, or the new run's first lines show as read;
2. a rig whose old chat cannot be moved (Windows: another process has it open) goes on in it
   rather than crash the install;
3. the quick turn's second answer is read in the same loose shapes as its first;
4. a name or a date said again is not a refrain, an abbreviation does not end a sentence, and a
   refrain said again with a word swapped is still a repeat (line 67 of the 12-18 chat)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

import test_overnight
from hoi4_harness import chat_voice
from hoi4_harness.agent.llm.claude_session import Reply
from hoi4_harness.chat import ChatLog
from hoi4_harness.chat_gui import ChatModel
from test_1217_live_check import LiveOps, args_for, put_save
from test_baked_chat import World
from test_overnight import ov, ready_rig

real_user = test_overnight.real_user


@pytest.fixture(scope="module")
def lc():
    spec = importlib.util.spec_from_file_location(
        "live_check_350b", Path(__file__).resolve().parents[1] / "scripts" / "live_check.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --- 1 and 2. the rig's chat -------------------------------------------------------------------


def test_350_a_fresh_rig_chat_does_not_inherit_the_overlays_read_markers(tmp_path):
    rig = ov.Rig(tmp_path / "rig")
    rig.home.mkdir(parents=True)
    seen = rig.home / "overlay_seen.json"
    log = ChatLog(rig.chat)
    for i in range(10):
        log.post("GER", "person", f"last run, line {i}")
    old = ChatModel(log, human_tags=["POL"], seen_path=seen)
    old.mark_read("GER")
    assert old.unread("GER") == 0 and seen.exists()

    assert rig.fresh_chat() is not None
    log = ChatLog(rig.chat)
    for i in range(3):
        log.post("GER", "person", f"this run, line {i}")
    assert ChatModel(log, human_tags=["POL"], seen_path=seen).unread("GER") == 3


def test_350_a_chat_that_cannot_be_moved_is_kept_and_the_install_goes_on(lc, tmp_path, real_user,
                                                                         monkeypatch):
    rig = ready_rig(tmp_path, real_user, p1=None)
    put_save(rig)
    lc.use_save(rig, "ger_pol_1939", log=lambda _: None)
    ChatLog(rig.chat).post("person", "GER", "a line from the last run")
    (rig.home / "overlay_seen.json").write_text('{"GER": 1}', encoding="utf-8")
    real_replace = Path.replace

    def locked(self, target):
        if self.name == "chat.jsonl":
            raise PermissionError(32, "The process cannot access the file because it is being "
                                      "used by another process")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", locked)
    lines: list[str] = []
    args = args_for(lc, "--rig", str(rig.root), "install")
    assert lc.install(rig, LiveOps(real_user), args, real_user=real_user, log=lines.append) == 0
    assert [m.text for m in ChatLog(rig.chat).messages()] == ["a line from the last run"]
    assert not list(rig.home.glob("chat-*.jsonl"))
    assert (rig.home / "overlay_seen.json").exists()     # the markers still match the chat
    assert any("could not move the last run's chat aside" in line for line in lines)


# --- 3. the quick turn's second answer ---------------------------------------------------------


def test_350_the_quick_turns_rephrased_answer_is_read_like_its_first(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    quick = []

    def chat(text, session, **_):
        if session.role != "quick":
            return Reply(timed_out=True)
        quick.append(text)
        if text.startswith("These messages were not sent"):
            return {"messages": ["Norway, probably. You're fine."]}      # a bare string
        return {"messages": [{"to": "person", "text": "Norway, probably. Your side of the deal "
                                                      "still stands."}]}

    ger = w.responder("GER", chat)
    w.log.post("GER", "person", "yeah a buffer would make sense. your side of the deal still holds.")
    w.log.post("person", "GER", "is Norway next?")
    ger.tick()
    assert len(quick) == 2, quick
    assert [m.text for m in w.log.messages() if m.frm == "GER"][-1] == "Norway, probably. You're fine."


# --- 4. what counts as a repeat ----------------------------------------------------------------


def test_350_names_and_dates_said_again_are_not_refrains():
    earlier = ["We want the Free City of Danzig and a road through the corridor.",
               "The United States of America will not come.",
               "You have until 1939-09-01 to decide."]
    for line in ("So, the Free City of Danzig: yes or no?",
                 "The United States of America is far away.",
                 "Clock is ticking, you have until 1939-09-01."):
        assert chat_voice.repeated_phrase(line, earlier) is None, line
        assert chat_voice.drop_repeats(line, earlier) == line
    # A refrain is still one with a name in it.
    assert chat_voice.repeated_phrase("Fine. We want the Free City of Danzig and a road through it.",
                                      earlier) == "of danzig and a road"


def test_350_an_abbreviation_does_not_end_a_sentence():
    assert chat_voice.drop_repeats("The U.S. will stay out of this war, trust me. Norway is next.",
                                   ["The U.S. will stay out of this war, I think."]) == "Norway is next."
    assert chat_voice.drop_repeats("Mr. Beck, you should take the offer now.",
                                   ["Mr. Beck, you should take the offer now."]) == ""
    assert chat_voice.tidy("Mr. Beck is late. Mr. Beck is late. Gen. Guderian is not.") \
        == "Mr. Beck is late. Gen. Guderian is not."


def test_350_a_refrain_with_a_word_swapped_is_still_a_repeat():
    # 12-18, lines 62 and 67: the second is the line the person called out.
    earlier = ["depends on you, doesn't it. stay neutral, stay quiet, and nothing changes. "
               "that deal still holds if you hold it."]
    later = ("stay out. britain can't protect you anyway. you join them, we're done talking. "
             "that deal only works if you hold it.")
    assert chat_voice.repeated_phrase(later, earlier) == "that deal still holds if you hold it"
    assert chat_voice.drop_repeats(later, earlier) == ("stay out. britain can't protect you anyway. "
                                                       "you join them, we're done talking.")
    # Two sentences that share a few common words are not copies.
    assert chat_voice.repeated_phrase("i think we hold the line in the west for now.",
                                      ["you know we will hold it if you hold yours."]) is None
