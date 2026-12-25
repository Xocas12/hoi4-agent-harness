"""#333: chat replies speak as a player at the keyboard, not as the state or its leader. The
prompts say so with an example of each register, and a line in the harness's or an assistant's
words comes back to the model as not sent."""

from __future__ import annotations

from hoi4_harness.chat_voice import bot_speak, tidy
from test_baked_chat import World

PLAYER = "danzig's mine. give it up"
STATE = "Germany respects Polish sovereignty"
LEADER = "Germany requires living space in the East"


def test_333_every_chat_prompt_shows_the_player_register_and_the_one_to_avoid(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    ger = w.responder("GER")
    for session in (ger.chat_session, ger.speak_session, ger.plan_session, ger.quick_session):
        system = session.system
        assert "You are the player at the keyboard, not the country and not its leader" in system
        assert 'Say "I" and "my army"' in system
        assert "Like this (a player" in system and PLAYER in system
        assert "Not like this (a state, a dictator, an assistant)" in system
        assert STATE in system and LEADER in system
        assert system.index(PLAYER) < system.index("Not like this") < system.index(STATE)


def test_333_harness_and_assistant_words_are_not_a_player_s():
    for text in ("Update on my orders: no change to the plan",
                 "Give me a moment, I'm looking into it and will answer properly shortly.",
                 "rule ger_poland_push: set_front_order goes into the plan",
                 "Let me check my current dispositions - numbers in a moment.",
                 "Great question! I'd be happy to discuss Danzig.",
                 "As an AI I cannot declare war."):
        assert bot_speak(text), text
    for text in ("danzig's mine either way. give it up and i leave the rest of you alone",
                 "how many divs? enough lol", "you really think britain's coming?",
                 "my army is staged on the border, so what", "Poznań stays where it is"):
        assert bot_speak(text) is None, text
    assert tidy("we push. we push. then warsaw.") == "we push. then warsaw."


def test_333_a_line_in_the_harness_s_words_goes_back_to_the_model(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    asked = []

    def chat(text, session, **_):
        asked.append(text)
        if text.startswith("These messages were not sent"):
            return {"messages": [{"to": "person", "text": "nah, danzig's mine"}], "wants_plan_change": False}
        return {"messages": [{"to": "person", "text": "Update on my orders: no change to the plan"}],
                "wants_plan_change": False}

    ger = w.responder("GER", chat)
    w.log.post("person", "GER", "you coming for danzig?")
    ger.tick()
    assert "reads like a bot" in asked[-1]
    assert [m.text for m in w.log.messages() if m.frm == "GER"] == ["nah, danzig's mine"]
