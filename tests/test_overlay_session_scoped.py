"""The chat panel belongs to its play-ai session (12-18 audit, pol-path gap 1 and features gap 2).

* The panel listed every country in the global players registry (SPR, D01, SOV from other runs)
  and took the person's country from the game.log of the game before, so the LLM opponent could
  show as "(you)" with sending blocked. play-ai now passes ``--me``/``--ai`` and the model uses
  exactly those.
* The panel opened on Everyone, and a person's line to Everyone woke nobody. In a 1v1 it now opens
  on the AI's channel, a line to Everyone wakes the AI, and its answer shows on Everyone.
"""

from __future__ import annotations

import inspect
import json
from types import SimpleNamespace

from hoi4_harness import chat_gui, cli, play_session
from hoi4_harness.chat import ChatChannel, ChatLog
from hoi4_harness.chat_gui import GLOBAL, ChatModel
from hoi4_harness.chat_policy import Policy, wakes
from hoi4_harness.players import PlayersRegistry
from test_baked_chat import World


def _stale_registry(tmp_path):
    registry = PlayersRegistry(tmp_path / "players.json", alive=lambda pid: True)
    for tag in ("SPR", "D01", "SOV"):
        registry.register(tag, "claude-cli", "haiku", str(tmp_path / tag), status="running")
    return registry


# --- (1) the session's countries, not the global state -------------------------------------------


def test_session_model_lists_exactly_the_session_countries(tmp_path):
    registry = _stale_registry(tmp_path)
    log = ChatLog(tmp_path / "chat.jsonl")
    log.post("SOV", "person", "an old thread from another game")
    model = ChatModel(log, registry, ["POL"], session_llms=["GER"])
    assert model.llm_tags() == ["GER"]
    kinds = {c.id: c.kind for c in model.channels()}
    assert kinds == {GLOBAL: "global", "GER": "llm", "POL": "human"}
    assert model.channel("GER").can_send


def test_default_model_with_me_and_ai_skips_the_registry_and_the_log(tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "home"))
    _stale_registry(tmp_path / "home")
    # The game.log of the game before showed GER as the human country.
    monkeypatch.setattr(chat_gui, "human_tags_from_log", lambda: ["GER"])
    model = chat_gui.default_model(tmp_path / "chat.jsonl", spectate=False, me="POL", ais=["GER"])
    assert model.human_tags == ["POL"]
    assert model.llm_tags() == ["GER"]
    ger = model.channel("GER")
    assert ger.kind == "llm" and "(you)" not in ger.title() and ger.can_send
    model.send("GER", "Danzig stays Polish.")             # not "the country you play"


def test_default_model_without_a_session_reads_as_before(tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "home"))
    _stale_registry(tmp_path / "home")
    monkeypatch.setattr(chat_gui, "human_tags_from_log", lambda: ["GER"])
    model = chat_gui.default_model(tmp_path / "chat.jsonl", spectate=False)
    assert model.human_tags == ["GER"]
    assert set(model.llm_tags()) == {"SPR", "D01", "SOV"}


def test_chat_overlay_cli_passes_me_and_ai():
    args = SimpleNamespace(me="pol", ai=["GER", "ita,jap"])
    assert cli.overlay_countries(args) == {"me": "POL", "ais": ["GER", "ITA", "JAP"]}
    assert cli.overlay_countries(SimpleNamespace(me=None, ai=None)) == {}
    parsed = cli.build_parser().parse_args(["chat-overlay", "--me", "POL", "--ai", "GER"])
    assert cli.overlay_countries(parsed) == {"me": "POL", "ais": ["GER"]}


def _spawned_overlay(tmp_path, me, ais):
    session = play_session.Session(me, ais, game_dir=tmp_path / "game", user_dir=tmp_path / "user",
                                   run_root=tmp_path / "runs", out=lambda s: None,
                                   spawn=lambda argv, **kw: spawned.append(argv) or SimpleNamespace(),
                                   running=lambda: False, launch_game=False)
    spawned: list = []
    session.job = SimpleNamespace(add=lambda child: None)
    session.start_helpers()
    return next(list(map(str, a)) for a in spawned if "chat-overlay" in a)


def test_play_session_passes_the_session_countries_and_opens_on_the_one_ai(tmp_path):
    argv = _spawned_overlay(tmp_path, "POL", ["GER"])
    assert argv[argv.index("--to") + 1] == "GER"
    assert argv[argv.index("--me") + 1] == "POL"
    assert argv[argv.index("--ai") + 1] == "GER"


def test_play_session_with_two_ais_opens_on_everyone(tmp_path):
    argv = _spawned_overlay(tmp_path, "POL", ["GER", "SOV"])
    assert argv[argv.index("--to") + 1] == "global"
    assert argv[argv.index("--ai") + 1] == "GER,SOV"


# --- (2) a line to Everyone in a 1v1 --------------------------------------------------------------


def test_a_person_line_to_everyone_wakes_the_sessions_llms():
    from hoi4_harness.chat import Message

    line = Message(1, 0, None, "person", "global", "shut up")
    assert wakes(line, "GER", ["GER"])
    assert wakes(line, "GER", ["GER", "SOV"])                # several LLMs: each (#627)
    assert not wakes(line, "GER", ["SOV", "ENG"])            # not one of them: nobody
    assert not wakes(line, "GER")                            # not known: nobody
    assert not wakes(Message(2, 0, None, "SOV", "global", "a long line to all"), "GER", ["GER"])


def test_baked_chat_builds_the_policy_with_the_session_llms_text_guard():
    source = inspect.getsource(cli._baked_chat)
    assert "Policy(run_dir, log, llm_tags=" in source


def test_1v1_global_line_is_answered_and_the_answer_shows_on_everyone(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))

    def chat(prompt, session, **_):
        if session.role in ("chat", "quick") and "shut up" in prompt:
            return {"messages": [{"to": "person", "text": "make me"}], "wants_plan_change": False}
        return {"messages": [], "wants_plan_change": False}

    ger = w.responder("GER", chat)
    ger.policy = Policy(ger.run_dir, w.log, llm_tags=["GER"])
    # Both credits spent: the answer still goes out, as a reply to the person.
    for text in ("the corridor is ours", "warsaw by autumn"):
        w.log.post("GER", "global", text)
    model = ChatModel(w.log, PlayersRegistry(tmp_path / "players.json"), ["POL"],
                      session_llms=["GER"])
    model.send(GLOBAL, "shut up")
    result = ger.chat_turn()
    assert result is not None
    assert [(s.message.to, s.message.text) for s in result.sent] == [("person", "make me")]
    assert not ger.policy.refusals()
    everyone = model.lines(GLOBAL)
    assert everyone[-2].endswith("You (to everyone): shut up")
    assert everyone[-1].endswith("GER (to you): make me")
    assert model.lines("GER")[-1].endswith("GER: make me")


def test_a_line_to_person_that_answers_nothing_global_stays_off_everyone(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    model = ChatModel(log, PlayersRegistry(tmp_path / "players.json"), ["POL"], session_llms=["GER"])
    asked = log.post("person", "GER", "where are your tanks?")
    ChatChannel(log, "GER").send("person", "in Berlin", reply_to=asked.id)
    assert model.conversation(GLOBAL) == []


# --- review of #381 --------------------------------------------------------------------------------


def test_a_person_line_to_everyone_from_an_earlier_game_wakes_nobody(tmp_path):
    """The chat file and ger/chat_seen.json are reused across games of the same matchup. A
    'shut up' to Everyone written after GER's last woken turn of a rehearsal stays above the
    seen mark; tonight's responder must not answer it at game start."""
    now = [1000.0]
    log = ChatLog(tmp_path / "chat.jsonl", clock=lambda: now[0])
    seen = tmp_path / "ger" / "chat_seen.json"
    last = log.post("GER", "person", "the rehearsal's last answer")
    seen.parent.mkdir(parents=True)
    seen.write_text(json.dumps({"GER": last.id}))         # the rehearsal's last woken turn
    log.post("person", "global", "shut up")                # never answered
    now[0] = 5000.0                                        # tonight
    policy = Policy(tmp_path / "ger", log, clock=lambda: now[0], llm_tags=["GER"])
    channel = ChatChannel(log, "GER", seen)
    assert [m.text for m in channel.new()] == ["shut up"]  # still above the seen mark
    assert channel.wakes(policy=policy) == []
    now[0] = 5010.0
    log.post("person", "global", "shut up again")
    assert [m.text for m in channel.wakes(policy=policy)] == ["shut up again"]


def test_an_old_direct_line_still_wakes(tmp_path):
    now = [1000.0]
    log = ChatLog(tmp_path / "chat.jsonl", clock=lambda: now[0])
    seen = tmp_path / "ger" / "chat_seen.json"
    last = log.post("GER", "person", "the rehearsal's last answer")
    seen.parent.mkdir(parents=True)
    seen.write_text(json.dumps({"GER": last.id}))
    log.post("person", "GER", "where are your tanks?")
    now[0] = 5000.0
    policy = Policy(tmp_path / "ger", log, clock=lambda: now[0], llm_tags=["GER"])
    assert [m.text for m in ChatChannel(log, "GER", seen).wakes(policy=policy)] == [
        "where are your tanks?"]


def test_an_answer_to_everyone_counts_once_and_reads_in_either_channel(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    model = ChatModel(log, PlayersRegistry(tmp_path / "players.json"), ["POL"], session_llms=["GER"])
    asked = model.send(GLOBAL, "shut up")
    ChatChannel(log, "GER").send("person", "make me", reply_to=asked.id)
    assert model.unread(GLOBAL) == 1 and model.unread("GER") == 1
    assert model.total_unread() == 1                       # one line, not two
    model.mark_read(GLOBAL)
    assert model.unread("GER") == 0 and model.total_unread() == 0
    # And the other way round, for the next answer.
    again = model.send(GLOBAL, "really?")
    ChatChannel(log, "GER").send("person", "really", reply_to=again.id)
    model.mark_read("GER")
    assert model.unread(GLOBAL) == 0 and model.total_unread() == 0
    # A plain direct line still counts on its own channel only.
    log.post("GER", "person", "and another thing")
    assert model.unread("GER") == 1 and model.unread(GLOBAL) == 0 and model.total_unread() == 1
