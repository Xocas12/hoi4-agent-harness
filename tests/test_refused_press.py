"""#1296: a press the game refused names the condition, promises nothing and is not repeated,
and the press tool names no items the screen may hide."""

from __future__ import annotations

import pytest

from hoi4_harness import baked, surface_ops, surface_page

LINE = ("[01:00:00][1940.08.06.10]: LLMB|v5|act|tag=GER|item=GER_guns_before_butter|ok=0"
        "|fail=category.visible\n")
ORDER = {"name": "take_decision", "arguments": {"decision_id": "GER_guns_before_butter"}}


@pytest.fixture
def delivery(tmp_path):
    log = tmp_path / "game.log"
    log.write_text(LINE, encoding="utf-8")
    made = baked.Delivery("GER", run_dir=tmp_path)
    made.game_log_of = lambda: log
    return made


def _page(monkeypatch, date, state=None):
    items = [] if state is None else [{"id": "GER_guns_before_butter", "state": state}]
    monkeypatch.setattr(surface_page, "page_data", lambda tag, index=None, log_lines=None: {
        "date": date, "screens": {"decisions": [{"items": items}]}})


def test_1296_the_refusal_names_the_condition_and_no_next_launch(delivery):
    out, why = delivery._press_refused("take_decision", ORDER)
    assert not out.ok and out.guard and out.channel == "plan"
    assert "does not show this decision's category" in why
    assert "next launch" not in out.text


def test_1296_an_unchanged_refusal_is_not_sent_again(delivery, monkeypatch):
    delivery._press_refused("take_decision", ORDER)
    _page(monkeypatch, "1940.8.13.1")
    held = delivery._unchanged_refusal("take_decision", ORDER["arguments"])
    assert held is not None and "was not sent" in held.text and "nothing has changed" in held.text


@pytest.mark.parametrize("date,state", [("1940.8.13.1", "press now"), ("1940.10.1.1", None)])
def test_1296_it_is_sent_once_something_may_have_changed(delivery, monkeypatch, date, state):
    delivery._press_refused("take_decision", ORDER)
    _page(monkeypatch, date, state)
    assert delivery._unchanged_refusal("take_decision", ORDER["arguments"]) is None


def test_1296_the_tool_names_no_item(monkeypatch):
    class Item:
        id, kind = "GER_guns_before_butter", "decision"

    class Cat:
        def items(self, tag):
            return [Item()]

    text = surface_ops.offer_text("GER", Cat())
    assert "GER_guns_before_butter" not in text and "you/surfaces.md" in text
