"""#321 item 2: in a run with no person (``baked --no-person``, LLM countries only) nothing the
model reads calls the rival a person: the plan prompt, the world tree, the responder's prompts.
The person runs keep their wording (the controls in each test)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from hoi4_harness import baked
from test_baked_chat import World
from test_baked_plan import ALLY_FIN, FakeChannel
from test_world_file import build, game, read  # noqa: F401 - game is a fixture

PERSON_WORDS = ("a person, plays", "person at the keyboard", "Instructions from the person")


class RecordingClient:
    """A model that answers with canned JSON and keeps the system prompt it was given."""

    def __init__(self, *answers):
        self.answers, self.systems = list(answers), []

    def complete(self, system, messages, tools=None, max_tokens=None):
        self.systems.append(system)
        return SimpleNamespace(text=json.dumps(self.answers.pop(0)))


def test_321_no_person_plan_prompt_does_not_call_the_rival_a_person():
    p = baked.system_prompt("GER", "POL", "Take Danzig.", person=False)
    for words in PERSON_WORDS:
        assert words not in p
    assert "another player plays POL: another LLM-run country" in p and "No person" in p
    assert "Instructions given before the game:\nTake Danzig." in p
    control = baked.system_prompt("SOV", "GER", "Take Danzig.")
    assert "another player, a person, plays GER" in control and "person at the keyboard" in control


def test_321_no_person_make_plan_tells_the_model_and_refuses_a_say_to_the_person():
    answer = {"rules": [{"id": "a", "when": {"always": True}, "do": [ALLY_FIN]}],
              "says": [{"id": "s1", "to": "person", "text": "hi"}]}
    client = RecordingClient(answer)
    plan, compiled = baked.make_plan(client, FakeChannel(), "GER", "POL", retries=0, person=False)
    assert "a person" not in client.systems[0] and "LLM-run country" in client.systems[0]
    assert compiled.rules == ["a"]
    assert any("the person has no country" in r for r in compiled.refused), compiled.refused


def test_321_no_person_responder_prompt_offers_no_person_channel(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, llm=("GER", "POL"), person=None)
    ger = w.responder("GER")
    for system in (ger.chat_session.system, ger.plan_session.system):
        assert "no person plays" in system
        assert "goes to person" not in system and "replies to the person" not in system
    control = World(tmp_path / "p", monkeypatch, llm=("GER",), person="POL").responder("GER")
    assert "goes to person" in control.chat_session.system


def test_321_no_person_tree_does_not_call_the_rival_a_person(game):  # noqa: F811
    world, _ = build(game, person=False)
    assert world.error is None
    index = read(game, "INDEX.md")
    assert index.startswith("# World file: you play Sweden (SWE); the other player, an LLM-run country, "
                            "plays Germany (GER)")
    assert "a person" not in index and "(the person)" not in index
    assert "a person" not in read(game, "countries/GER.md").splitlines()[0]
    assert "(the person)" not in read(game, "world/countries.md")


def test_321_baked_no_person_passes_no_person_to_the_plan_and_the_tree(tmp_path, monkeypatch, capsys):
    """``baked --no-person`` (the rig's responders): the plan and the sight are told no person
    plays, and the console line does not say one does."""
    from hoi4_harness import cli, paths
    from hoi4_harness.agent.llm import claude_cli

    user, mod = tmp_path / "user", tmp_path / "mod"
    user.mkdir()
    mod.mkdir()
    seen: dict[str, dict] = {}
    monkeypatch.setattr(paths, "find_game_dir", lambda *a, **k: user)
    monkeypatch.setattr(claude_cli, "ClaudeCliClient", lambda **kw: object())
    monkeypatch.setattr(baked, "offline_channel", lambda *a: FakeChannel())
    monkeypatch.setattr(baked, "plan_request", lambda *a: "")
    monkeypatch.setattr(baked.GameSight, "build",
                        classmethod(lambda cls, *a, **kw: seen.setdefault("sight", kw) and None))

    def make_plan(client, channel, tag, player, **kw):
        seen["plan"] = {"player": player, **kw}
        return {"rules": []}, SimpleNamespace(rules=[], refused=[])

    monkeypatch.setattr(baked, "make_plan", make_plan)
    monkeypatch.setattr(baked, "install", lambda *a: [])
    monkeypatch.setattr(baked, "save", lambda *a: tmp_path / "plan.json")
    code = cli.main(["baked", "--tag", "GER", "--no-person", "--llm-tags", "GER,POL", "--game-dir",
                     str(tmp_path / "game"), "--mod-dir", str(mod), "--run-dir", str(tmp_path / "run")])
    assert code == 0
    assert seen["plan"]["player"] == "POL" and seen["plan"]["person"] is False
    assert seen["sight"]["person"] is False
    out = capsys.readouterr().out
    assert "the person plays" not in out and "no person; the other LLM country is POL" in out
