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


# --- Track 4: the panel reads ChatModel -----------------------------------------------------


def _model(tmp_path, spectate=False):
    from hoi4_harness.chat import ChatLog
    from hoi4_harness.chat_gui import ChatModel
    from hoi4_harness.players import PlayersRegistry

    return ChatModel(ChatLog(tmp_path / "chat.jsonl"),
                     PlayersRegistry(tmp_path / "players.json", alive=lambda pid: pid == 1),
                     ("ENG",), {"SOV": "Soviet Union"}, spectate=spectate)


def test_ai_tags_reads_the_registry(tmp_path):
    """Live 12-16 ``p.alive()`` raised TypeError: alive is a property."""
    from hoi4_harness.chat_overlay import ai_tags
    from hoi4_harness.players import PlayersRegistry

    path = tmp_path / "players.json"
    registry = PlayersRegistry(path)
    registry.register("SOV", pid=99999999, status="planned")       # a dead responder
    registry.register("GER", pid=__import__("os").getpid(), status="planned")
    registry.register("SPR", pid=99999999, status="finished")
    assert ai_tags(path) == ["GER"]


def test_blocks_fold_and_style_per_channel(tmp_path):
    from hoi4_harness.chat_gui import GLOBAL, OVERHEARD
    from hoi4_harness.chat_overlay import blocks

    m = _model(tmp_path, spectate=True)
    long = " ".join(f"w{i}" for i in range(300))
    m.log.post("SOV", "person", long, date="1941.06.22")
    m.log.post("person", "SOV", "Short.")
    m.log.post("SOV", "GER", "Private")
    got = blocks(m, "SOV")
    assert [(b.who, b.style) for b in got] == [("Soviet Union", "theirs"), ("You", "mine")]
    assert got[0].more and got[0].when == "1941.06.22" and not got[1].more
    assert blocks(m, "SOV", frozenset({got[0].id}))[0].shown == long
    over = blocks(m, OVERHEARD)
    assert [(b.who, b.style) for b in over] == [("Soviet Union to GER", "overheard")]
    assert blocks(m, GLOBAL) == []


def test_alert_strip_and_start_channel(tmp_path):
    from hoi4_harness.chat import AlertFeed
    from hoi4_harness.chat_overlay import alert_strip, start_channel

    m = _model(tmp_path)
    assert alert_strip(m) == ("", "info", 0)
    AlertFeed(tmp_path / "alerts.jsonl").push("SOV", "front", "Minsk fell", "warn", "1941.06.28")
    assert alert_strip(m) == ("1941.06.28  Soviet Union: Minsk fell", "warn", 1)
    assert start_channel(None) == "global" and start_channel("Everyone") == "global"
    assert start_channel("sov") == "SOV" and start_channel("faction:axis") == "faction:axis"
