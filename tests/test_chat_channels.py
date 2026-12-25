"""The GUI model behind the window and the overlay: channels with badges and colours, per-channel
unread that survives a restart, faction and Overheard channels, typing, folding, alerts."""

from __future__ import annotations

import pytest

from hoi4_harness.chat import AlertFeed, ChatLog, Factions, Typing
from hoi4_harness.chat_gui import (
    GLOBAL,
    OVERHEARD,
    ChatModel,
    country_colours,
    fold,
    spectate_from_env,
)
from hoi4_harness.players import PlayersRegistry

GAME = "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV"


def make(tmp_path, human=("ENG",), spectate=False, seen=True, names=None, colours=None):
    log = ChatLog(tmp_path / "chat.jsonl")
    registry = PlayersRegistry(tmp_path / "players.json", alive=lambda pid: True)
    model = ChatModel(log, registry, human, names or {"SOV": "Soviet Union", "GER": "Germany"},
                      spectate=spectate, seen_path=(tmp_path / "overlay_seen.json") if seen else None,
                      colours=colours)
    return model, log, registry


def test_channel_list_with_badges_status_and_colours(tmp_path):
    m, log, registry = make(tmp_path, colours={"SOV": "#7d0d18"})
    registry.register("SOV", "claude-cli", "claude-haiku-4-5", status="planned")
    registry.register("GER", "claude-cli", "sonnet")
    sov = m.channel("SOV")
    assert (sov.kind, sov.badge, sov.status, sov.colour) == ("llm", "AI · haiku-4-5", "planned", "#7d0d18")
    assert "AI · haiku-4-5" in sov.title() and "(planned)" in sov.title()
    assert [c.id for c in m.channels()] == [GLOBAL, "GER", "SOV", "ENG"]
    assert m.channel("ENG").can_send is False
    assert m.name("SOV") == "Soviet Union"


def test_per_channel_unread_persists_across_a_restart(tmp_path):
    m, log, registry = make(tmp_path)
    registry.register("SOV")
    registry.register("GER")
    log.post("SOV", "person", "one")
    log.post("SOV", "person", "two")
    log.post("GER", "person", "hallo")
    log.post("GER", "global", "to all")
    assert {c.id: c.unread for c in m.channels()} == {GLOBAL: 1, "GER": 1, "SOV": 2, "ENG": 0}
    m.mark_read("SOV")
    m.mark_read(GLOBAL)
    again, _, _ = make(tmp_path)                                   # the overlay restarted
    assert {c.id: c.unread for c in again.channels()} == {GLOBAL: 0, "GER": 1, "SOV": 0, "ENG": 0}
    assert again.total_unread() == 1
    assert (tmp_path / "overlay_seen.json").exists()


def test_overheard_only_when_spectating_italic_and_read_only(tmp_path):
    m, log, registry = make(tmp_path)
    log.post("SOV", "GER", "Partition Poland?")
    log.post("GER", "SOV", "Agreed, along the Bug.")
    assert OVERHEARD not in [c.id for c in m.channels()]
    assert m.conversation(OVERHEARD) == []
    assert all("Partition" not in line for c in m.channels() for line in m.lines(c.id))
    spy, _, _ = make(tmp_path, spectate=True, seen=False)
    channel = spy.channel(OVERHEARD)
    assert channel.style == "overheard" and not channel.can_send and channel.unread == 2
    assert spy.lines(OVERHEARD) == ["SOV Soviet Union to GER Germany: Partition Poland?",
                                    "GER Germany to SOV Soviet Union: Agreed, along the Bug."]
    with pytest.raises(ValueError, match="read-only"):
        spy.send(OVERHEARD, "hello")


def test_faction_channel_for_the_persons_faction(tmp_path):
    m, log, registry = make(tmp_path, human=("ENG",))
    Factions(tmp_path / "factions.json").write(
        {"allies": {"name": "Allies", "members": ["ENG", "FRA"]}, "axis": ["GER", "ITA"]})
    log.post("FRA", "faction:allies", "Hold the Maginot line")
    log.post("GER", "faction:axis", "Axis only")
    fac = m.channel("faction:allies")
    assert (fac.kind, fac.label, fac.style, fac.unread) == ("faction", "Faction: Allies", "faction", 1)
    assert "faction:axis" not in [c.id for c in m.channels()]
    assert [x.text for x in m.conversation("faction:allies")] == ["Hold the Maginot line"]
    sent = m.send("faction:allies", "Agreed, Paris")
    assert sent.to == "faction:allies" and sent.members == ("ENG", "FRA")
    spy, _, _ = make(tmp_path, spectate=True, seen=False)
    assert [x.text for x in spy.conversation(OVERHEARD)] == ["Axis only"]


def test_typing_indicator_from_file(tmp_path):
    m, log, registry = make(tmp_path)
    registry.register("SOV")
    typing = Typing(tmp_path / "typing.json")
    assert m.typing_line("SOV") == "" and not m.channel("SOV").typing
    typing.set("SOV", "person")
    assert m.typing_line("SOV") == "Soviet Union is typing..."
    assert m.channel("SOV").typing
    typing.set("GER", "SOV")                                  # LLM-to-LLM: hidden from the person
    assert m.typing_line(GLOBAL) == "" and m.typing_line("GER") == ""
    spy, _, _ = make(tmp_path, spectate=True, seen=False)
    assert spy.typing_line(OVERHEARD) == "Germany is typing..."
    typing.clear("SOV")
    assert m.typing_line("SOV") == ""


def test_long_messages_fold_under_more():
    text = " ".join(f"word{i}" for i in range(200))
    shown, more = fold(text)
    assert more and shown + " " + more == text
    assert fold("short line") == ("short line", "")


def test_alerts_in_the_model_respect_spectate_and_unread(tmp_path):
    m, log, registry = make(tmp_path)
    feed = AlertFeed(tmp_path / "alerts.jsonl")
    feed.push("GER", "war", "Germany declared war on you", "urgent", "1941.06.22")
    feed.push("SOV", "plan", "SOV revised its plan", audience="spectate")
    assert [a.kind for a in m.alerts()] == ["war"] and m.unread_alerts() == 1
    m.mark_alerts_read()
    assert m.unread_alerts() == 0
    spy, _, _ = make(tmp_path, spectate=True, seen=False)
    assert [a.kind for a in spy.alerts()] == ["war", "plan"]


def test_spectate_from_env():
    assert spectate_from_env({"HOI4_CHAT_SPECTATE": "1"})
    assert not spectate_from_env({})
    assert not spectate_from_env({"HOI4_CHAT_SPECTATE": "0"})


def test_country_colours_parse_rgb_and_hsv(tmp_path):
    folder = tmp_path / "common" / "countries"
    folder.mkdir(parents=True)
    (folder / "colors.txt").write_text(
        "#comment\nGER = {\n\tcolor = HSV { 0.1 0.15 0.4 }\n\tcolor_ui = rgb { 1 2 3 }\n}\n"
        "SOV = {\n\tcolor = rgb { 125 13 24 }\n}\n", encoding="utf-8")
    got = country_colours(tmp_path)
    assert got["SOV"] == "#7d0d18" and got["GER"].startswith("#") and len(got["GER"]) == 7
    assert country_colours(None) == {}


@pytest.mark.skipif(not __import__("os").path.isdir(GAME), reason="no game install")
def test_country_colours_from_the_installed_game():
    got = country_colours(__import__("pathlib").Path(GAME))
    assert len(got) > 100 and got["SOV"] == "#7d0d18"
