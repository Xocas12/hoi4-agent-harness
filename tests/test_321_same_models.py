"""#321 item 3: "GER's chat ran on Sonnet and POL's on Haiku" was a misreading. Each responder
runs a chat session (haiku) and a plan session (sonnet), and the log line named only the model.
Every country gets the same models, the rig passes them explicitly, and the log names the
session's country and role."""

from __future__ import annotations

from hoi4_harness.responder import default_session_factory
from test_claude_session import fake, session, tree  # noqa: F401 - fake and tree are fixtures
from test_overnight import ov


def _models(argv):
    return argv[argv.index("--chat-model") + 1], argv[argv.index("--plan-model") + 1]


def test_321_responder_argv_pins_the_same_models_for_every_tag(tmp_path):
    rig = ov.Rig(tmp_path / "rig")
    argvs = [ov.responder_argv(rig, tag, "none", llm_tags=["GER", "POL"], game_dir=tmp_path)
             for tag in ("GER", "POL")]
    assert _models(argvs[0]) == _models(argvs[1]) == ("haiku", "sonnet")
    told = [ov.responder_argv(rig, tag, "none", llm_tags=["GER", "POL"], game_dir=tmp_path,
                              chat_model="sonnet") for tag in ("GER", "POL")]
    assert _models(told[0]) == _models(told[1]) == ("sonnet", "sonnet")


def test_321_the_run_and_stack_pass_their_models_to_the_responders():
    args = ov.build_parser().parse_args(["run", "--chat-model", "sonnet"])
    assert (args.chat_model, args.plan_model) == ("sonnet", "sonnet")
    args = ov.build_parser().parse_args(["stack", "--tag", "GER"])
    assert (args.chat_model, args.plan_model) == (ov.CHAT_MODEL, ov.PLAN_MODEL)


def test_321_the_session_log_names_the_country_and_the_role(fake, tree):  # noqa: F811
    said: list[str] = []
    make = default_session_factory("haiku", "sonnet", said.append, tag="GER")
    sessions = {role: make(role, tree / "system.md", tree, {}, None) for role in ("chat", "plan")}
    assert sessions["chat"].model == "haiku" and sessions["plan"].model == "sonnet"
    assert sessions["chat"].label == "GER chat" and sessions["plan"].label == "GER plan"
    s = session(fake, tree, log=said.append, label="GER chat")
    try:
        s.new_month("1940-07")
        assert not s.ask("hello", deadline_s=20).is_error
        assert s.new_month("1940-08")
    finally:
        s.close()
    assert any(line.startswith("claude session started (GER chat, haiku, pid ") for line in said), said
    assert "claude session rebuilt: game month 1940-07 -> 1940-08 (GER chat)" in said


def test_321_a_session_with_no_label_logs_as_before(fake, tree):  # noqa: F811
    said: list[str] = []
    s = session(fake, tree, log=said.append)
    try:
        s.new_month("1940-07")
        s.ask("hello", deadline_s=20)
        s.new_month("1940-08")
    finally:
        s.close()
    assert any(line.startswith("claude session started (haiku, pid ") for line in said), said
    assert "claude session rebuilt: game month 1940-07 -> 1940-08" in said
