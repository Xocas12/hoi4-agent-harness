"""ClaudeSession against a fake stream-json child: flags, turns, deadline, kill, hold, rebuilds."""

from __future__ import annotations

import json
import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hoi4_harness.agent.llm.claude_session import ClaudeSession

FAKE = textwrap.dedent(r'''
    import json, os, sys, time, threading
    out_lock = threading.Lock()
    def emit(obj):
        with out_lock:
            sys.stdout.write(json.dumps(obj) + "\n"); sys.stdout.flush()
    emit({"type": "system", "subtype": "init", "argv": sys.argv[1:],
          "api_key": "ANTHROPIC_API_KEY" in os.environ, "cwd": os.getcwd()})
    total = 0.0
    interrupted = threading.Event()
    pending = []
    def answer(content):
        global total
        if isinstance(content, list):
            text = " ".join(b.get("text", "") for b in content if b.get("type") == "text")
            images = [b for b in content if b.get("type") == "image"]
        else:
            text, images = content, []
        if images and os.environ.get("FAKE_REJECT_IMAGES"):
            emit({"type": "result", "subtype": "error_during_execution", "is_error": True,
                  "errors": ["image content is not supported"], "num_turns": 0})
            return
        turns = 1
        if text.startswith("READ "):
            for i, path in enumerate(text.split()[1:]):
                emit({"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "id": f"r{i}", "name": "Read", "input": {"file_path": path}}]}})
                # a leading-slash path is denied, as the CLI denies it outside ./**
                denied = path.startswith("/")
                emit({"type": "user", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": f"r{i}", "is_error": denied,
                     "content": "Permission to use Read has been denied" if denied else "# file"}]}})
                turns += 1
        if text.startswith("CALLS"):
            # several model calls in one turn; the result's usage sums them, as the CLI does
            calls = [int(n) for n in text.split()[1:] if n.isdigit()]
            for n in calls:
                emit({"type": "assistant", "message": {"usage": {
                    "input_tokens": 2, "cache_read_input_tokens": n - 2,
                    "cache_creation_input_tokens": 0}, "content": [
                    {"type": "tool_use", "id": f"c{n}", "name": "Grep", "input": {"pattern": "x"}}]}})
            usage = {"input_tokens": sum(calls), "cache_read_input_tokens": 0,
                     "cache_creation_input_tokens": 0}
            if "ITER" in text:
                usage["iterations"] = [{"input_tokens": n, "cache_read_input_tokens": 0,
                                        "cache_creation_input_tokens": 0} for n in calls]
            total += 0.01
            emit({"type": "result", "subtype": "success", "is_error": False, "num_turns": len(calls),
                  "result": "{}", "structured_output": {"reply": "calls"}, "total_cost_usd": total,
                  "usage": usage, "permission_denials": []})
            return
        if text.startswith("SLOW"):
            end = time.time() + float(text.split()[1])
            while time.time() < end:
                if interrupted.is_set() and "IGNORE" not in text:
                    interrupted.clear()
                    emit({"type": "result", "subtype": "error_during_execution", "is_error": True,
                          "num_turns": 1})
                    return
                time.sleep(0.02)
        if text == "DIE":
            sys.exit(3)
        total += 0.01
        tokens = int(text.split()[1]) if text.startswith("BIG") else 1000
        reply = {"reply": f"echo:{text}", "images": len(images)}
        emit({"type": "assistant", "message": {"content": [{"type": "text", "text": json.dumps(reply)}]}})
        emit({"type": "result", "subtype": "success", "is_error": False, "num_turns": turns,
              "result": json.dumps(reply), "structured_output": reply, "total_cost_usd": total,
              "usage": {"input_tokens": 10, "cache_read_input_tokens": tokens,
                        "cache_creation_input_tokens": 0}, "permission_denials": []})
    def reader():
        for line in sys.stdin:
            msg = json.loads(line)
            if msg.get("type") == "control_request":
                interrupted.set()
                emit({"type": "control_response", "response": {"subtype": "success"}})
                continue
            pending.append(msg)
        pending.append(None)
    threading.Thread(target=reader, daemon=True).start()
    while True:
        if not pending:
            time.sleep(0.01); continue
        msg = pending.pop(0)
        if msg is None:
            break
        answer(msg["message"]["content"])
''')

SCHEMA = {"type": "object", "properties": {"reply": {"type": "string"}}, "required": ["reply"]}


@pytest.fixture
def fake(tmp_path):
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE, encoding="utf-8")
    return [sys.executable, str(script)]


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "world" / "SOV-vs-GER"
    (root / "you").mkdir(parents=True)
    (root / "you" / "now.md").write_text("# Now\n", encoding="utf-8")
    (root / "maps").mkdir()
    (root / "maps" / "front.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    return root


def session(fake, tree, **kw):
    kw.setdefault("json_schema", SCHEMA)
    return ClaudeSession("haiku", None, tree, cli=fake, **kw)


def test_command_flags(fake, tree, tmp_path):
    mcp = tmp_path / "mcp.json"
    s = session(fake, tree, mcp_config=mcp, max_turns=4)
    cmd = s.command()
    joined = " ".join(cmd)
    assert "--input-format stream-json" in joined and "--output-format stream-json" in joined
    assert "--permission-mode dontAsk" in joined and "--strict-mcp-config" in joined
    assert cmd[cmd.index("--setting-sources") + 1] == ""
    assert cmd[cmd.index("--tools") + 1] == "Read,Grep,Glob"
    assert cmd[cmd.index("--max-turns") + 1] == "4"
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == SCHEMA
    assert cmd[cmd.index("--mcp-config") + 1] == str(mcp)
    # the file tools only inside the tree: unscoped Read read the other country's tree (live)
    assert cmd[cmd.index("--allowedTools") + 1] == "Read(./**),Grep(./**),Glob(./**),mcp__hoi4"
    assert "--bare" not in cmd and "--add-dir" not in cmd


def test_ask_answers_from_structured_output_in_one_process(fake, tree, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-used")
    s = session(fake, tree)
    try:
        first = s.ask("READ you/now.md you/army.md", deadline_s=20)
        assert first.structured == {"reply": "echo:READ you/now.md you/army.md", "images": 0}
        assert first.files_read == ["you/now.md", "you/army.md"] and first.turns == 3
        assert not first.timed_out and not first.is_error
        second = s.ask("hello", deadline_s=20)
        assert second.structured["reply"] == "echo:hello"
        assert s.starts == 1
        assert abs(second.cost_usd - 0.01) < 1e-9 and abs(s.total_cost_usd - 0.02) < 1e-9
    finally:
        s.close()


def test_child_has_no_api_key_and_runs_in_the_tree(fake, tree, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-used")
    s = session(fake, tree)
    seen = []
    original = s._read

    def spy(proc, events):
        line = proc.stdout.readline()
        seen.append(json.loads(line))
        original(proc, events)

    s._read = spy
    try:
        s.ask("hi", deadline_s=20)
        assert seen[0]["api_key"] is False
        assert Path(seen[0]["cwd"]).resolve() == tree.resolve()
    finally:
        s.close()


def test_deadline_interrupts_the_turn_and_keeps_the_process(fake, tree):
    s = session(fake, tree, interrupt_grace_s=3.0)
    try:
        start = time.monotonic()
        reply = s.ask("SLOW 20", deadline_s=0.5)
        assert reply.timed_out and reply.structured is None
        assert time.monotonic() - start < 3.0
        after = s.ask("again", deadline_s=20)
        assert after.structured["reply"] == "echo:again" and s.starts == 1
    finally:
        s.close()


def test_an_unanswered_interrupt_kills_and_the_next_ask_restarts(fake, tree):
    s = session(fake, tree, interrupt_grace_s=0.5)
    try:
        reply = s.ask("SLOW 20 IGNORE", deadline_s=0.5)
        assert reply.timed_out and reply.elapsed_s < 3.0
        assert not s.alive
        after = s.ask("back", deadline_s=20)
        assert after.structured["reply"] == "echo:back" and s.starts == 2
    finally:
        s.close()


def test_hold_is_called_once_and_the_reply_still_arrives(fake, tree):
    held = []
    s = session(fake, tree)
    try:
        reply = s.ask("SLOW 1", deadline_s=20, hold_s=0.2, on_hold=lambda: held.append(1))
        assert held == [1] and reply.held and not reply.timed_out
        assert reply.structured["reply"] == "echo:SLOW 1"
    finally:
        s.close()


def test_files_read_lists_only_reads_that_succeeded(fake, tree):
    s = session(fake, tree)
    try:
        reply = s.ask("READ /INDEX.md you/now.md /changes.md", deadline_s=20)
        assert [ok for ok, _ in reply.tool_results] == [True, False, True]
        assert reply.files_read == ["you/now.md"]
    finally:
        s.close()


@pytest.mark.parametrize("text", ["CALLS 3232 3988 4310 9900", "CALLS 3232 3988 4310 9900 ITER"])
def test_context_tokens_is_the_last_call_not_the_turn_sum(fake, tree, text):
    # live turn 1: four calls summing to 21430 while the context was ~9.9k
    s = session(fake, tree, max_context_tokens=20000)
    try:
        reply = s.ask(text, deadline_s=20)
        assert reply.context_tokens == 9900 and s.context_tokens == 9900
        assert not s.needs_rebuild()
    finally:
        s.close()


def test_rebuild_past_the_context_limit_and_on_a_new_month(fake, tree):
    s = session(fake, tree, max_context_tokens=5000)
    try:
        s.ask("BIG 9000", deadline_s=20)
        assert s.needs_rebuild()
        s.ask("small", deadline_s=20)
        assert s.starts == 2
        assert s.new_month("1941-05") is False
        assert s.new_month("1941-05") is False
        assert s.new_month("1941-06") is True
        s.ask("next", deadline_s=20)
        assert s.starts == 3
    finally:
        s.close()


def test_images_go_inline(fake, tree):
    s = session(fake, tree)
    try:
        reply = s.ask("look", images=[tree / "maps" / "front.png"], deadline_s=20)
        assert reply.structured["images"] == 1
    finally:
        s.close()


def test_rejected_images_fall_back_to_read_inside_the_tree(fake, tree, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_REJECT_IMAGES", "1")
    outside = tmp_path / "save.png"
    outside.write_bytes(b"\x89PNG")
    s = session(fake, tree)
    try:
        reply = s.ask("look", images=[tree / "maps" / "front.png", outside], deadline_s=20)
        assert not s.images_inline
        assert "maps/front.png" in reply.structured["reply"]
        assert "save.png" not in reply.structured["reply"]
    finally:
        s.close()


def test_a_dead_process_is_an_error_reply_then_a_restart(fake, tree):
    s = session(fake, tree)
    try:
        dead = s.ask("DIE", deadline_s=20)
        assert dead.is_error and not dead.timed_out
        assert s.ask("alive", deadline_s=20).structured["reply"] == "echo:alive"
        assert s.starts == 2
    finally:
        s.close()


@pytest.mark.skipif(os.name != "nt", reason="CREATE_NO_WINDOW is Windows only")
def test_started_without_a_window(fake, tree):
    flags = {}

    def popen(cmd, **kwargs):
        import subprocess

        flags.update(kwargs)
        return subprocess.Popen(cmd, **kwargs)

    s = session(fake, tree, popen=popen)
    try:
        s.ask("hi", deadline_s=20)
        assert flags["creationflags"] & 0x08000000
        assert "ANTHROPIC_API_KEY" not in flags["env"]
    finally:
        s.close()


def test_mcp_tools_are_not_deferred_and_init_is_kept(fake, tree, tmp_path):
    """Live 12-16: with tool search on, mcp__hoi4__* were deferred behind ToolSearch (not among
    the session's tools) and the model claimed calls it never made."""
    envs = []

    def popen(cmd, **kwargs):
        import subprocess

        envs.append(kwargs["env"])
        return subprocess.Popen(cmd, **kwargs)

    s = session(fake, tree, popen=popen, mcp_config=tmp_path / "mcp.json")
    plain = session(fake, tree, popen=popen)
    try:
        s.ask("hi", deadline_s=20)
        plain.ask("hi", deadline_s=20)
        assert envs[0]["ENABLE_TOOL_SEARCH"] == "false"
        assert "ENABLE_TOOL_SEARCH" not in envs[1] or envs[1]["ENABLE_TOOL_SEARCH"] != "false" \
            or os.environ.get("ENABLE_TOOL_SEARCH") == "false"
        assert s.init.get("subtype") == "init"
    finally:
        s.close()
        plain.close()


# --- the one-shot CLI client and the SDK provider (Track 2 changes) ---------------------------


def test_cli_client_structured_output_replaces_fence_parsing(tmp_path):
    from types import SimpleNamespace

    from hoi4_harness.agent.llm.base import Msg
    from hoi4_harness.agent.llm.claude_cli import ClaudeCliClient

    commands = []

    def run(cmd, **kwargs):
        commands.append(cmd)
        envelope = {"result": "```json\n{\"reply\": \"fenced\"}\n```", "is_error": False}
        if "--json-schema" in cmd:
            envelope["structured_output"] = {"reply": "clean"}
        return SimpleNamespace(returncode=0, stdout=json.dumps(envelope), stderr="")

    client = ClaudeCliClient(cli="claude", workdir=tmp_path, run=run)
    with client.prose(), client.structured(SCHEMA):
        reply = client.complete("sys", [Msg(role="user", text="hi")])
    assert json.loads(reply.text) == {"reply": "clean"}
    assert json.loads(commands[-1][commands[-1].index("--json-schema") + 1]) == SCHEMA
    with client.prose():
        plain = client.complete("sys", [Msg(role="user", text="hi")])
    assert "--json-schema" not in commands[-1] and "fenced" in plain.text


def test_anthropic_model_effort_thinking_per_call_and_image_results():
    from types import SimpleNamespace as NS

    from hoi4_harness.agent.llm.anthropic_provider import AnthropicClient, wire_messages
    from hoi4_harness.agent.llm.base import Msg, ToolResult

    client = AnthropicClient.__new__(AnthropicClient)
    client.client = NS()
    client.model, client.max_tokens, client.effort, client.cache_prefix = "opus", 100, "high", False
    msgs = [Msg(role="user", text="hi")]
    default = client.request("sys", msgs)
    assert default["model"] == "opus" and default["thinking"] == {"type": "adaptive"}
    chat = client.request("sys", msgs, model="haiku", effort="low", thinking=False)
    assert chat["model"] == "haiku" and chat["output_config"] == {"effort": "low"}
    assert "thinking" not in chat
    with client.settings(model="sonnet", thinking=False):
        assert client.request("sys", msgs)["model"] == "sonnet"
        assert "thinking" not in client.request("sys", msgs)
    assert client.model == "opus" and client.thinking is True
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AA=="}}
    result = ToolResult("tu_1", [{"type": "text", "text": "the front"}, image], name="view_image")
    wire = wire_messages([Msg(role="user", tool_results=[result])])
    assert wire[0]["content"][0]["content"][1]["type"] == "image"
    assert result.text == "the front\n[image]"
    assert ToolResult("tu_2", "plain").text == "plain"
