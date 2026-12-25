"""#573: model per role, the usage ledger, and ``hoi4-harness cost``."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import role_models as RM
from hoi4_harness import usage_ledger as UL
from hoi4_harness.agent.llm.claude_session import ClaudeSession
from hoi4_harness.cli import build_parser, main
from hoi4_harness.responder import default_session_factory

sys.path.insert(0, str(Path(__file__).parent))
from test_claude_session import FAKE  # noqa: E402

# --- role models ----------------------------------------------------------------------------------

def test_573_defaults_keep_todays_models():
    table = RM.table("sonnet", "haiku")
    assert table["planner"] == table["goal_review"] == table["decide"] == "sonnet"
    assert table["debrief"] == table["judge"] == "sonnet"
    assert table["chat"] == table["quick"] == table["speak"] == table["fact_guard"] == "haiku"


def test_573_role_model_parse_and_precedence(tmp_path):
    assert RM.parse(["planner=opus", "chat=sonnet,quick=haiku"]) == {
        "planner": "opus", "chat": "sonnet", "quick": "haiku"}
    assert RM.parse("plan=opus") == {"planner": "opus"}            # the session name works too
    with pytest.raises(RM.RoleModelError):
        RM.parse(["pilot=opus"])
    with pytest.raises(RM.RoleModelError):
        RM.parse(["chat=gpt-4"])
    config = tmp_path / "models.json"
    config.write_text(json.dumps({"role_models": {"planner": "sonnet", "judge": "opus"}}))
    env = {RM.ENV: "planner=haiku,speak=sonnet"}
    got = RM.gather(["planner=opus"], config, env)
    assert got == {"planner": "opus", "judge": "opus", "speak": "sonnet"}
    assert RM.resolve("plan", "sonnet", "haiku", got) == "opus"
    assert RM.resolve("goal_review", "sonnet", "haiku", got) == "sonnet"


def test_573_cli_takes_role_model_on_every_command():
    parser = build_parser()
    for argv in (["baked", "--tag", "GER", "--game-dir", "g", "--role-model", "planner=opus"],
                 ["play-ai", "--role-model", "chat=sonnet", "--models-config", "m.json"],
                 ["debrief", "--run", "x", "--role-model", "debrief=haiku"],
                 ["review-run", "--run-dir", "x", "--role-model", "judge=opus"]):
        args = parser.parse_args(argv)
        assert args.role_model and args.role_model[0].count("=") == 1


def test_573_factory_uses_the_role_model_and_books_usage(tmp_path):
    rec = UL.Recorder(tmp_path, "GER")
    make = default_session_factory("haiku", "sonnet", tag="GER",
                                   role_models={"planner": "opus", "decide": "haiku"}, usage=rec)
    plan = make("plan", None, tmp_path, {}, None)
    decide = make("decide", None, tmp_path, {}, None)
    chat = make("chat", None, tmp_path, {}, None)
    guard = make("fact_guard", None, tmp_path, {}, None)
    assert (plan.model, decide.model, chat.model, guard.model) == ("opus", "haiku", "haiku", "haiku")
    assert (plan.role, decide.role, guard.role) == ("planner", "decide", "fact_guard")
    assert plan.on_usage is not None and guard.max_turns == 1


def test_573_play_ai_passes_role_models_to_every_responder(tmp_path):
    from hoi4_harness.play_session import role_text

    assert role_text({"chat": "sonnet", "planner": "opus"}) == "planner=opus,chat=sonnet"


# --- the ledger -----------------------------------------------------------------------------------

@pytest.fixture
def fake(tmp_path):
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE, encoding="utf-8")
    return [sys.executable, str(script)]


def test_573_every_answered_turn_writes_a_ledger_line(fake, tmp_path):
    rec = UL.Recorder(tmp_path / "ger", "GER")
    s = ClaudeSession("haiku", None, tmp_path, cli=fake, role="chat",
                      on_usage=UL.session_hook(rec, "haiku"))
    try:
        s.ask("hello", deadline_s=20)
        s.ask("CALLS 3000 4000", deadline_s=20, usage_role="fact_guard")
    finally:
        s.close()
    rows = [json.loads(x) for x in (tmp_path / "ger" / UL.USAGE_FILE).read_text().splitlines()]
    assert [r["role"] for r in rows] == ["chat", "fact_guard"]
    first = rows[0]
    assert first["tag"] == "GER" and first["model"] == "haiku"
    assert (first["input"], first["cache_read"], first["cache_write"]) == (10, 1000, 0)
    assert first["cli_usd"] == pytest.approx(0.01)
    assert rows[1]["input"] == 7000


def test_573_cli_client_books_its_calls(tmp_path):
    from hoi4_harness.agent.llm.base import Usage

    rec = UL.Recorder(tmp_path, "SOV")
    hook = UL.client_hook(rec, "judge", "sonnet")
    hook(Usage(input_tokens=1500, output_tokens=200, cached_input_tokens=1000,
               cache_write_input_tokens=300), 0.02, "claude-sonnet-5-6")
    row = json.loads((tmp_path / UL.USAGE_FILE).read_text())
    assert (row["role"], row["input"], row["cache_read"], row["cache_write"], row["output"]) == (
        "judge", 200, 1000, 300, 200)


def test_573_api_prices():
    # 1M uncached sonnet input + 1M output = $2 + $10; cache read 0.1x, write 1.25x
    assert UL.api_usd("sonnet", 1_000_000, 0, 0, 1_000_000) == pytest.approx(12.0)
    assert UL.api_usd("claude-opus-5-6", 0, 1_000_000, 1_000_000, 0) == pytest.approx(0.4 + 5.0)
    assert UL.api_usd("haiku", 1_000_000, 0, 0, 0) == pytest.approx(0.10)
    assert UL.api_usd("gpt", 1, 1, 1, 1) is None


# --- the report -----------------------------------------------------------------------------------

def _session(tmp_path) -> Path:
    run = tmp_path / "play-hai-vs-ger-sov"
    for tag in ("GER", "SOV"):
        rec = UL.Recorder(run / tag.lower(), tag)
        rec.write("planner", "sonnet", 1000, 50_000, 5000, 2000, cli_usd=0.0)
        rec.write("chat", "haiku", 100, 9000, 0, 300, cli_usd=0.004)
    (run / "session.json").write_text("{}")
    return run


def test_573_cost_report_per_role_and_country(tmp_path, capsys):
    run = _session(tmp_path)
    rep = UL.report(run)
    assert not rep.estimated
    assert {(x.tag, x.role) for x in rep.lines} == {("GER", "planner"), ("GER", "chat"),
                                                    ("SOV", "planner"), ("SOV", "chat")}
    planner = next(x for x in rep.lines if x.role == "planner")
    # no CLI figure: list prices; 1000*2 + 50000*0.2 + 5000*2.5 + 2000*10 per 1M
    assert planner.usd == pytest.approx((2000 + 10000 + 12500 + 20000) / 1e6)
    chat = next(x for x in rep.lines if x.role == "chat")
    assert chat.usd == pytest.approx(0.004)                     # the CLI's own figure wins
    assert main(["cost", str(run)]) == 0
    out = capsys.readouterr().out
    assert "subscription" in out and "API-equivalent" in out and "not spend" in out
    assert "GER" in out and "SOV" in out and "ESTIMATED" not in out


def test_573_cost_estimates_a_run_with_no_ledger(tmp_path):
    ger = tmp_path / "rehearsal" / "run" / "ger"
    ger.mkdir(parents=True)
    (ger / "chat.out").write_text(
        "claude session started (GER plan, sonnet, pid 1)\n"
        "claude session started (GER chat, haiku, pid 2)\n"
        "responder GER: quick turn: timed out\n", encoding="utf-8")
    rows = [{"kind": "decided"}] * 5 + [{"kind": "goal_review"}] * 2 + [
        {"kind": "chat_reply", "path": "chat"}] * 3 + [{"kind": "speak"}]
    (ger / "timeline.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    (ger / "decisions.jsonl").write_text(json.dumps({"what": "answered"}) + "\n"
                                         + json.dumps({"what": "delivered"}), encoding="utf-8")
    rep = UL.report(tmp_path / "rehearsal")
    turns = {x.role: x.turns for x in rep.lines}
    assert turns == {"planner": 3, "goal_review": 2, "chat": 3, "quick": 1, "speak": 1, "decide": 1}
    assert rep.estimated == ["GER"] and all(x.estimated for x in rep.lines)
    text = UL.text(rep)
    assert "ESTIMATED" in text and "(est.)" in text and "Range:" in text


def test_573_debrief_carries_the_cost_section(tmp_path):
    from hoi4_harness import debrief

    run = _session(tmp_path)
    section = debrief.cost_section(run)
    assert section.startswith("## Model use and cost") and "| GER | planner |" in section


def test_573_role_setup_splits_only_roles_with_their_own_model(tmp_path):
    from hoi4_harness.cli import _role_setup

    said = []
    args = SimpleNamespace(role_model=None, models_config=None, plan_model="sonnet", chat_model="haiku")
    _, _, split = _role_setup(args, "GER", tmp_path, said.append)
    assert split == ()
    args = SimpleNamespace(role_model=["goal_review=opus,fact_guard=sonnet"], models_config=None,
                           plan_model="sonnet", chat_model="haiku")
    overrides, usage, split = _role_setup(args, "GER", tmp_path, said.append)
    assert split == ("goal_review", "fact_guard") and isinstance(usage, UL.Recorder)
    assert any(line.startswith("models: planner=sonnet goal_review=opus") for line in said)


# --- the responder: a role with a model of its own gets a session of its own ---------------------

def _review_world(tmp_path, monkeypatch, split):
    sys.path.insert(0, str(Path(__file__).parent))
    from test_510_goal_review import _keep, _responder

    _w, r, news = _responder(tmp_path, monkeypatch, _keep, split_roles=split)
    r.plan_host.call("schedule_goal_review", {"id": "spring", "note": "n", "after": "1937.4.1"})
    news.date = "1937-04-02"
    r.tick()
    r.run_pending_job()
    return r


def test_573_a_goal_review_job_goes_to_its_own_session_when_split(tmp_path, monkeypatch):
    r = _review_world(tmp_path, monkeypatch, ("goal_review",))
    assert r.review_session is not None
    assert r.review_session.prompts and r.review_session.prompts[-1].startswith("Planning turn")
    assert not any("goal review you scheduled" in p for p in r.plan_session.prompts)


def test_573_without_a_split_the_goal_review_rides_on_the_planner(tmp_path, monkeypatch):
    r = _review_world(tmp_path, monkeypatch, ())
    assert r.review_session is None
    assert any("goal review you scheduled" in p for p in r.plan_session.prompts)


def _guard_world(tmp_path, monkeypatch, split):
    sys.path.insert(0, str(Path(__file__).parent))
    from hoi4_harness import perception as P
    from test_371_chat_fact_guard import _lines
    from test_baked_chat import News, World

    def chat(text, session, **_):
        if "were not sent" in text:
            return {"messages": [{"to": "person", "text": "no idea what stalin's doing up north"}],
                    "wants_plan_change": False}
        return {"messages": [{"to": "person", "text": "soviets have been grabbing the baltic states"}],
                "wants_plan_change": False}

    w = World(tmp_path, monkeypatch, person="HAI", llm=())
    p = P.Perception(None, "GER")
    r = w.responder("GER", chat, news=News(), perception=p, split_roles=split)
    p.set_interest(r.interest)
    p.feed(_lines("1939-11-01"))
    if r.fact_guard_session is not None:      # the test World hands extra roles the plan script
        r.fact_guard_session.script = chat
    w.log.post("person", "GER", "what are the soviets up to?")
    return r, r.chat_turn()


def test_573_a_fact_guard_resend_goes_to_its_own_session_with_the_lines(tmp_path, monkeypatch):
    r, result = _guard_world(tmp_path, monkeypatch, ("fact_guard",))
    assert len(r.chat_session.prompts) == 1
    resend = r.fact_guard_session.prompts[-1]
    assert "were not sent" in resend and "baltic states" in resend and "You play GER" in resend
    assert [s.message.text for s in result.sent] == ["no idea what stalin's doing up north"]


def test_573_without_a_split_the_resend_goes_back_to_the_chat_session(tmp_path, monkeypatch):
    r, _result = _guard_world(tmp_path, monkeypatch, ())
    assert r.fact_guard_session is None and len(r.chat_session.prompts) == 2


def test_573_a_post_game_ledger_row_keeps_the_estimate_of_an_old_run(tmp_path):
    ger = tmp_path / "run" / "ger"
    ger.mkdir(parents=True)
    (ger / "timeline.jsonl").write_text("\n".join([json.dumps({"kind": "decided"})] * 4), encoding="utf-8")
    UL.Recorder(ger, "GER").write("debrief", "sonnet", 100, 0, 2000, 900, cli_usd=0.05)
    rep = UL.report(tmp_path / "run")
    by = {x.role: x for x in rep.lines}
    assert by["planner"].estimated and by["planner"].turns == 4
    assert not by["debrief"].estimated and by["debrief"].usd == pytest.approx(0.05)
    assert rep.estimated == ["GER"]


def test_573_a_ledger_line_prices_each_turn_without_a_cli_figure(tmp_path):
    rec = UL.Recorder(tmp_path, "GER")
    rec.write("chat", "sonnet", 1_000_000, 0, 0, 0, cli_usd=0.5)
    rec.write("chat", "sonnet", 1_000_000, 0, 0, 0, cli_usd=0.0)
    (line,) = UL.report(tmp_path).lines
    assert line.usd == pytest.approx(0.5 + 2.0)


def test_573_a_job_with_an_alert_besides_the_review_stays_a_plan_job():
    from hoi4_harness.responder import _review_only

    review = {"id": "spring"}
    only = SimpleNamespace(reviews=[review], reasons=["the goal review you scheduled: spring (due)"],
                           alerts=[], reply_to=[], more=0)
    assert _review_only(only)
    mixed = SimpleNamespace(reviews=[review], alerts=[], reply_to=[], more=0,
                            reasons=["the goal review you scheduled: spring (due)",
                                     "war: GER and POL at war"])
    assert not _review_only(mixed)
    asked = SimpleNamespace(**{**only.__dict__, "reply_to": ["person"]})
    assert not _review_only(asked)


def test_573_baked_writes_the_plan_with_the_planner_model(tmp_path, monkeypatch):
    import hoi4_harness.agent.llm.claude_cli as CC

    made = []

    class Client:
        def __init__(self, model, timeout_seconds):
            made.append(model)
            raise RuntimeError("stop here")

    monkeypatch.setattr(CC, "ClaudeCliClient", Client)
    monkeypatch.setattr("hoi4_harness.baked.offline_channel", lambda *a, **k: object())
    game = tmp_path / "game"
    game.mkdir()
    (tmp_path / "mod").mkdir()
    with pytest.raises(RuntimeError, match="stop here"):
        main(["baked", "--tag", "GER", "--no-person", "--game-dir", str(game),
              "--run-dir", str(tmp_path / "ger"), "--mod-dir", str(tmp_path / "mod"),
              "--role-model", "planner=opus"])
    assert made == ["opus"]
