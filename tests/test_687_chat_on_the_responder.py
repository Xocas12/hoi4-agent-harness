"""#687: the chat claims that were tested on baked.chat_once and speak_up, which the product no
longer runs, now tested on the live chat path (responder.Responder). chat_once, speak_up and
time_to_speak are gone."""

from __future__ import annotations

import pytest

from hoi4_harness import baked
from test_467_llm_in_charge import PERSONA
from test_baked_chat import DIRECTIVE, World


def test_687_the_chat_prompt_promises_no_relaunch_when_the_channel_is_on(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    r = w.responder("GER")
    r.live = True
    text = r.system_text("chat")
    assert "there is no relaunch" in text and "live channel carries it" in text
    assert "takes effect at the next launch" not in text
    r.live = False
    assert "takes effect at the next launch" in r.system_text("chat")


def test_687_a_chat_turn_carries_the_goals_and_no_player_framing(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="GER", llm=())

    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "finland."}], "wants_plan_change": False}

    sov = w.responder("SOV", chat)
    sov.plan = {**sov.plan, "goals": ["Take Finland"]}
    w.log.post("person", "SOV", "what are you going for?")
    sov.tick()
    prompt, system = sov.chat_session.prompts[0], sov.chat_session.system
    assert "Take Finland" in prompt
    assert system.startswith("You are SOV")
    assert "change your focus path" in system
    for text in (prompt, system):
        for words in PERSONA + ("talking to another player", "another player",
                                "never tell the other player"):
            assert words not in text, words


def test_687_a_chat_turn_answers_and_revises_only_the_rules_it_names(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="GER", llm=())
    changed_b = {"id": "b", "when": {"at_war_with": "GER"}, "do": [DIRECTIVE]}

    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "No."}], "wants_plan_change": False,
                "rules": [changed_b, {"id": "d", "when": {"at_war": True}, "do": [DIRECTIVE]}],
                "drop": ["c"]}

    sov = w.responder("SOV", chat)
    sov.plan = {"rules": [{"id": k, "when": {"at_war": True}, "do": [DIRECTIVE]} for k in "abc"],
                "summary": "old"}
    w.log.post("person", "SOV", "the Baltics are mine")
    sov.tick()
    assert [line for line in w.lines() if line[0] == "SOV"] == [("SOV", "person", "No.")]
    assert [r["id"] for r in sov.plan["rules"]] == ["a", "b", "d"]
    assert sov.plan["rules"][1]["when"] == {"at_war_with": "GER"}
    assert sov.plan["summary"] == "old"
    assert [r["id"] for r in baked.load(sov.run_dir)["rules"]] == ["a", "b", "d"]
    effects = (tmp_path / "mod" / baked.effects_file("SOV")).read_text(encoding="utf-8")
    assert "llmb_plan_d" in effects and "llmb_plan_c" not in effects


def test_687_the_chat_turn_carries_tier_a_and_never_waits_for_the_save(tmp_path, monkeypatch):
    from test_perception import _tree_world

    r, _state = _tree_world(tmp_path, monkeypatch)

    def never(*_a, **_k):
        pytest.fail("a chat answer waited for the save")

    r.sight.wait = never
    r.chat_session.script = lambda text, session, **_: {
        "messages": [{"to": "person", "text": "holding kiev."}], "wants_plan_change": False}
    r.chat.log.post("person", "SOV", "how is the front?")
    r.tick()
    prompt = r.chat_session.prompts[0]
    assert "Kiev held" in prompt and "PP 121" in prompt
    assert [m.text for m in r.chat.log.messages() if m.frm == "SOV"] == ["holding kiev."]
