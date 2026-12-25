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
from hoi4_harness.chat import ChatLog
from hoi4_harness.chat_gui import ChatModel
from test_1217_live_check import LiveOps, args_for, put_save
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


def test_350_an_abbreviation_does_not_end_a_sentence():
    assert chat_voice.tidy("Mr. Beck is late. Mr. Beck is late. Gen. Guderian is not.") \
        == "Mr. Beck is late. Gen. Guderian is not."

