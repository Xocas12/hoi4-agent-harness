"""#327: the first plan is written for the bookmark the person will pick, 1936 or 1939."""

import json
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, cli, play_session


class Client:
    """Answers one empty plan and keeps the system prompt it was given."""

    def __init__(self):
        self.systems = []

    def complete(self, system, messages, tools=None, max_tokens=None):
        self.systems.append(system)
        return SimpleNamespace(text=json.dumps({"rules": [], "summary": "wait"}))


CHANNEL = SimpleNamespace(config=SimpleNamespace(effect_command="eval_effect"),
                          index=SimpleNamespace(tags={"GER", "POL"}))


def test_327_plan_prompt_names_the_chosen_bookmark():
    late = baked.system_prompt("GER", "POL", start="1939")
    assert "starting 14 August 1939 (the 1939 bookmark)" in late
    assert "played by the game's AI" in late and "starting 1936" not in late
    assert "starting 1 January 1936" in baked.system_prompt("GER", "POL")      # the default
    with pytest.raises(ValueError):
        baked.system_prompt("GER", "POL", start="1941")


def test_327_make_plan_sends_the_start_to_the_model():
    client = Client()
    baked.make_plan(client, CHANNEL, "GER", "POL", start="1939")
    assert client.systems and all("14 August 1939" in s for s in client.systems)


def test_327_play_ai_and_baked_take_start():
    parser = cli.build_parser()
    assert parser.parse_args(["play-ai", "--me", "POL", "--ai", "GER", "--start", "1939"]).start == "1939"
    assert parser.parse_args(["baked", "--tag", "GER", "--player", "POL", "--game-dir", "x",
                              "--start", "1939"]).start == "1939"
    assert parser.parse_args(["play-ai"]).start == "1936"
    with pytest.raises(SystemExit):
        parser.parse_args(["play-ai", "--start", "1940"])


def _session(tmp_path, spawned, said, start):
    def spawn(argv, **kw):
        spawned.append(argv)
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None)

    return play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path,
                                run_root=tmp_path / "runs", out=said.append, spawn=spawn,
                                running=lambda: False, launch_game=False, start=start)


def test_327_session_plans_for_its_start_tells_the_responder_and_the_person(tmp_path, monkeypatch):
    spawned, said, asked = [], [], {}
    session = _session(tmp_path, spawned, said, "1939")
    monkeypatch.setattr(baked, "offline_channel", lambda game_dir, tag: CHANNEL)
    monkeypatch.setattr(baked, "install", lambda *a, **k: [])

    def make_plan(*a, **k):
        asked.update(k)
        return {"rules": [], "summary": ""}, baked.compile_plan({"rules": []}, "GER", CHANNEL)

    monkeypatch.setattr(baked, "make_plan", make_plan)
    session.plans()
    assert asked["start"] == "1939"
    session.start_helpers()
    responder = next(a for a in spawned if "baked" in a)
    assert responder[responder.index("--start") + 1] == "1939"
    session.launch()
    assert any("Single Player -> 1939 -> POL" in s for s in said)
    with pytest.raises(ValueError):
        _session(tmp_path, [], [], "1937")
