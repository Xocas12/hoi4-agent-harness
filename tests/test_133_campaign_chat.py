"""#133: a campaign with chat on hears `hoi4-harness chat --to <TAG>`. Live 11-29 a grand
campaign with chat on never showed the message: only the co-op path attached the channel."""

from __future__ import annotations

from hoi4_harness.chat import ChatLog
from test_107_player_guidance import from_another_thread, play

TEXT = "keep the rifle stockpile ahead of the division count"


def scenario(tmp_path, **options):
    chat_path = tmp_path / "chat.jsonl"

    def hooks(config):
        return {1: lambda: from_another_thread(
            lambda: ChatLog(chat_path).post("person", "GER", TEXT))}
    return play(tmp_path, hooks, chat=True, chat_path=chat_path, **options)


def test_133_a_direct_message_wakes_the_campaign_country_with_it_in_the_brief(tmp_path):
    summary, client = scenario(tmp_path)
    assert summary["reached_end_date"]
    assert TEXT not in client.briefs[0]
    second = client.briefs[1]
    assert "Messages (reply with send_message" in second and "NEW " in second and TEXT in second
    log = (tmp_path / "run" / "campaign.log").read_text(encoding="utf-8")
    assert "chat: on for GER" in log
    assert "chat: a message from person" in log
    # heard now, not at the review two months on: the model slept 60 days after wake 1
    assert "## GER -- 1936-01-0" in second, second[:300]


def test_133_a_message_seen_once_is_no_longer_new(tmp_path):
    _, client = scenario(tmp_path)
    third = client.briefs[2]
    assert TEXT in third and "NEW " not in third.split("Messages (")[1].split("\n\n")[0]


def test_133_without_chat_on_the_campaign_has_no_messages_section(tmp_path):
    chat_path = tmp_path / "chat.jsonl"
    ChatLog(chat_path).post("person", "GER", TEXT)
    _, client = play(tmp_path, lambda config: {}, chat_path=chat_path)
    assert all("Messages (reply" not in brief for brief in client.briefs)


def test_133_a_message_that_arrives_during_the_turn_stays_new(tmp_path):
    from hoi4_harness.chat import ChatChannel

    log = ChatLog(tmp_path / "chat.jsonl")
    channel = ChatChannel(log, "GER", tmp_path / "seen.json")
    log.post("person", "GER", "first")
    assert any("NEW" in line and "first" in line for line in channel.brief_lines())
    log.post("person", "GER", "second, while the model thinks")
    channel.mark_seen()
    assert [m.text for m in channel.new()] == ["second, while the model thinks"]
    assert channel.wake_reason() == "a message from person"
    assert channel.waiting() is True and channel.waiting() is False   # once per message
