"""#910: events/*.txt is event_steer's; its copies carry steer_patch's gates, last in every
ai_chance block, and steer_patch.install says nothing about a copy that carries them all."""

from __future__ import annotations

import re

from hoi4_harness import event_steer as E
from hoi4_harness import steer_patch as sp
from test_437_answer_events_live import _game

ANSWERS = {"t.1": 2}       # GER's plan answers t.1 with option 2: event_steer's own modifiers


def _blocks(text: str, key: str) -> list[str]:
    """Every ``key = { ... }`` block of ``text`` (braces balanced)."""
    out = []
    for m in re.finditer(rf"\b{key} = \{{", text):
        depth, i = 0, m.end() - 1
        while True:
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            if depth == 0:
                break
            i += 1
        out.append(text[m.start():i + 1])
    return out


def _check_composed(copy) -> None:
    text = copy.read_text(encoding="utf-8")
    assert E.owner(copy) == ""
    chances = _blocks(text, "ai_chance")
    assert chances
    for block in chances:
        gate = block.find("llmb_w_event_")
        assert gate != -1, block                         # every option is gated
        # event_steer's plan modifiers, when there are any, come before the gate (#783: file order)
        plan = block.rfind("has_country_flag = llmb_ev_")
        assert plan < gate, block
        # and the gate's five modifiers are the last thing in the block
        assert re.search(r"check_variable = \{ llmb_w_event_\d+ > 3 \} \} \}$", block), block
    assert text.count("add = 100000") == 3              # t.1's three options carry the answer


def test_910_event_steer_then_steer_patch_composes_and_says_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {})
    index, bridge = _game(tmp_path)
    refused: list[str] = []
    E.install(bridge, index, "GER", ANSWERS, refused)
    sp.install(bridge, index, ["GER"], refused=refused)
    assert not any("another patcher" in r for r in refused), refused
    _check_composed(bridge / "events" / "Test.txt")


def test_910_steer_patch_then_event_steer_composes_and_says_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {})
    index, bridge = _game(tmp_path)
    refused: list[str] = []
    sp.install(bridge, index, ["GER"], refused=refused)
    assert sp.owned(bridge / "events" / "Test.txt")
    E.install(bridge, index, "GER", ANSWERS, refused)
    sp.install(bridge, index, ["GER"], refused=refused)         # the next responder's install
    assert not any("another patcher" in r for r in refused), refused
    _check_composed(bridge / "events" / "Test.txt")


def test_910_a_copy_without_some_gates_is_named_with_the_count(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "_BOUND", {})
    index, bridge = _game(tmp_path)
    refused: list[str] = []
    E.install(bridge, index, "GER", ANSWERS, refused)
    copy = bridge / "events" / "Test.txt"
    text = copy.read_text(encoding="utf-8")
    gone = sorted(set(re.findall(r"llmb_w_event_\d+", text)))[:2]
    for var in gone:
        text = text.replace(var, "llmb_x_gone")
    copy.write_text(text, encoding="utf-8")
    sp.install(bridge, index, ["GER"], refused=refused)
    lines = [r for r in refused if "another patcher" in r]
    assert len(lines) == 1 and "events/Test.txt" in lines[0] and "without 2 of" in lines[0]
    assert E.owner(copy) == ""                                    # still left alone
