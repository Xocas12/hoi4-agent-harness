"""The chat overlay's placement and visibility rules (the window itself needs a display)."""

from hoi4_harness.chat import Message
from hoi4_harness.chat_overlay import (
    HEIGHT,
    MARGIN_BOTTOM,
    MARGIN_X,
    Rect,
    awaiting_reply,
    conversation,
    is_game_title,
    place,
    should_show,
)


def test_place_sits_in_the_game_windows_lower_left():
    assert place(Rect(0, 0, 1536, 864)) == (MARGIN_X, 864 - MARGIN_BOTTOM - HEIGHT)
    assert place(Rect(100, 50, 900, 400)) == (100 + MARGIN_X, 90)       # never above the top


def test_shown_only_while_the_game_or_the_panel_is_in_front():
    assert should_show(7, 7, {9})
    assert should_show(9, 7, {9})
    assert not should_show(3, 7, {9})          # another program in front: hidden
    assert not should_show(None, 7, {9})


def test_conversation_and_awaiting_reply():
    msgs = [Message(1, 0, None, "person", "SOV", "hello"),
            Message(2, 0, None, "GER", "person", "old run"),
            Message(3, 0, None, "SOV", "person", "greetings"),
            Message(4, 0, None, "person", "global", "to all"),
            Message(5, 0, None, "person", "POL", "not this")]
    lines = conversation(msgs, "sov")
    assert [m.id for m in lines] == [1, 3, 4]
    assert awaiting_reply(lines) and not awaiting_reply(lines[:2])


def test_game_title_carries_the_renderer():
    assert is_game_title("Hearts of Iron IV (DirectX 11)")      # live 12-16: exact match missed it
    assert is_game_title("Hearts of Iron IV")
    assert not is_game_title("Hearts of Iron IV wiki - Chrome")
