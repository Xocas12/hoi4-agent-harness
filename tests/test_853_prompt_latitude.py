"""#853: the default prompts tell an LLM country it need not be stiff and can do whatever it wants,
within the game's rules and what a human player could do, and the hard limits stay said."""

from __future__ import annotations

from hoi4_harness import baked, urgent_lane
from hoi4_harness.agent import prompts
from hoi4_harness.guidance import load as load_guidance
from test_baked_chat import World

#: The latitude, as the owner asked for it (12-27).
LOOSE = ("You do not have to be stiff or play it by the book.",
         "Take risks, go for unusual or ahistorical goals, change your mind and your goals "
         "whenever you like, and talk in the chat the way you would naturally talk.",
         "Anything a human player in your seat could do in the game is fair game.")
#: The hard limits that stay.
LIMITS = ("no cheats or debug tools unless this run allows them",
          "no console",
          "state as fact only what the game shows you",
          "keep your war plans out of it unless you want them known")


def _has_all(text: str, words, where: str) -> None:
    flat = " ".join(text.split())
    for w in words:
        assert w in flat, (where, w)


def test_853_the_latitude_and_the_limits_are_one_text():
    _has_all(prompts.LATITUDE, LOOSE + LIMITS, "LATITUDE")
    assert "\u2014" not in prompts.LATITUDE


def test_853_every_responder_role_says_it_need_not_be_stiff(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=("SOV",))
    ger = w.responder("GER")
    for session in (ger.chat_session, ger.speak_session, ger.plan_session, ger.quick_session):
        _has_all(session.system, LOOSE + LIMITS, session.role)
        # right after who it is, before the mechanics
        assert session.system.index(LOOSE[0]) < session.system.index("Your working folder")
    _has_all(ger.system_text(urgent_lane.ROLE), LOOSE + LIMITS, "urgent")
    # the truth rule (#371) is still there in full
    assert "State as a fact of this game only what" in ger.plan_session.system


def test_853_the_baked_plan_prompt_says_it_too():
    for person in (True, False):
        prompt = baked.system_prompt("GER", "POL", person=person)
        _has_all(prompt, LOOSE + LIMITS, f"baked person={person}")
        assert prompt.startswith("You are GER in Hearts of Iron IV 1.20")


def test_853_the_default_agent_prompt_says_it_and_the_advisor_does_not_hear_it():
    _has_all(prompts.build_system("doctrine"), LOOSE + LIMITS, "build_system")
    _has_all(prompts.SYSTEM, LOOSE, "SYSTEM")
    advisor = prompts.build_system("doctrine", advisor=True)
    assert LOOSE[0] not in advisor and "Advisor mode" in advisor


def test_853_the_default_doctrine_no_longer_steers_away_from_gambles():
    text = load_guidance("doctrine")
    assert "Prefer positions you can hold to gambles" not in text
    assert "Know which gambles you could not recover from" in text
