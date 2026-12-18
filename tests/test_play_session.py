"""play-ai: the one-go session for playing against LLM countries (play_session.py)."""

import json
from types import SimpleNamespace

from hoi4_harness import baked, play_session

COUNTRIES = [("GER", "Germany"), ("SOV", "Soviet Union"), ("ENG", "United Kingdom")]


def test_questions_accept_tags_and_names_and_refuse_your_own_country():
    answers = iter(["germany", "GER, Soviet Union", "SOV,ENG"])
    said = []
    me, ais = play_session.ask_countries(COUNTRIES, ask=lambda q: next(answers), say=said.append)
    assert (me, ais) == ("GER", ["SOV", "ENG"])
    assert any("That one is yours" in s for s in said)


def test_vanilla_playset_keeps_dlc_choices():
    text = json.dumps({"enabled_mods": ["mod/ugc_1.mod", "mod/llm_bridge.mod"], "disabled_dlcs": ["x"]})
    out = json.loads(play_session.vanilla_dlc_load(text))
    assert out == {"enabled_mods": ["mod/llm_bridge.mod"], "disabled_dlcs": ["x"]}
    assert json.loads(play_session.vanilla_dlc_load(""))["enabled_mods"] == ["mod/llm_bridge.mod"]


def test_a_session_plans_starts_helpers_launches_and_tidies_up(tmp_path, monkeypatch):
    game, user = tmp_path / "game", tmp_path / "user"
    game.mkdir()
    (game / "hoi4.exe").write_text("")
    (user / "mod" / "llm_bridge").mkdir(parents=True)
    states = iter([False, True, True, False])          # not yet, running, running, closed
    spawned, said, restored = [], [], []

    class Child:
        def __init__(self, argv, **kw):
            spawned.append(argv)
            self.stopped = False

        def terminate(self):
            self.stopped = True

    channel = SimpleNamespace(config=SimpleNamespace(effect_command="eval_effect"),
                              index=SimpleNamespace(tags={"GER", "SOV", "FIN"}),
                              plan=lambda call, state: SimpleNamespace(
                                  lines=[f"effect {state.country} llm_bridge_raise_ally"]))
    monkeypatch.setattr(baked, "offline_channel", lambda game_dir, tag: channel)
    plan = {"rules": [{"id": "a", "do": [{"name": "set_ai_directive", "arguments": {}}]}],
            "summary": "be friendly"}
    monkeypatch.setattr(baked, "make_plan", lambda *a, **k: (plan, baked.compile_plan(plan, "SOV", channel)))
    session = play_session.Session("GER", ["SOV"], game_dir=game, user_dir=user, run_root=tmp_path / "runs",
                                    out=said.append, running=lambda: next(states, False), spawn=Child,
                                    instructions={"SOV": "be cautious"})
    monkeypatch.setattr(session, "check", lambda: [])
    monkeypatch.setattr(session, "prepare_playset", lambda: setattr(session, "backup", "b1"))
    monkeypatch.setattr(play_session, "_live_setup", lambda: SimpleNamespace(
        restore=lambda *a, **k: restored.append(k["backup_name"]), list_processes=lambda: []))
    monkeypatch.setattr(play_session.Session, "wait", lambda self, **k: None)
    monkeypatch.setattr(play_session.Session, "wait_ready", lambda self, **k: [])

    assert session.run() == 0
    run_dir = tmp_path / "runs" / "play-ger-vs-sov" / "sov"
    assert (run_dir / "instructions.txt").read_text() == "be cautious"
    assert baked.load(run_dir)["summary"] == "be friendly"
    assert (user / "mod" / "llm_bridge" / baked.effects_file("SOV")).exists()
    kinds = [" ".join(map(str, argv)) for argv in spawned]
    assert any("baked --tag SOV --player GER" in k and "--chat" in k for k in kinds)
    assert any("chat-overlay --to SOV" in k for k in kinds)         # one AI: opens on its channel
    assert any("chat-overlay" in k and "--me GER --ai SOV" in k for k in kinds)
    assert any("baked --tag SOV --player GER --llm-tags SOV" in k for k in kinds)
    assert any(k.endswith("hoi4.exe -gdpr-compliant") for k in kinds)
    assert restored == ["b1"]
    assert any("Single Player -> 1936 -> GER" in s for s in said)
    assert any("kept in" in s for s in said)

    # The same matchup again reuses the saved plan: no model call.
    monkeypatch.setattr(baked, "make_plan", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    again = play_session.Session("GER", ["SOV"], game_dir=game, user_dir=user, run_root=tmp_path / "runs",
                                 out=said.append, spawn=Child, running=lambda: False, launch_game=False)
    again.plans()
    assert any("kept its plan from last time" in s for s in said)


def test_check_names_what_is_missing(tmp_path, monkeypatch):
    session = play_session.Session("GER", ["SOV"], game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=tmp_path, running=lambda: True)
    problems = " ".join(session.check())
    assert "was not found" in problems and "is running" in problems


def test_cli_output_survives_characters_the_console_cannot_encode(monkeypatch):
    import io
    import sys

    from hoi4_harness import cli

    # A redirected stream is written as UTF-8 now (#338: "Poznań" printed as "Pozna?"); a
    # console that cannot encode a character still prints a "?" rather than dying.
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    cli._safe_output()
    print("stay out of my \u0442\u0435\u0430\u0442\u0440", flush=True)
    assert raw.getvalue().startswith("stay out of my \u0442\u0435\u0430\u0442\u0440".encode())

    class Console(io.TextIOWrapper):
        def isatty(self):
            return True

    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", Console(raw, encoding="cp1252"))
    cli._safe_output()
    print("stay out of my \u0442\u0435\u0430\u0442\u0440", flush=True)
    assert raw.getvalue().startswith(b"stay out of my ?????")
