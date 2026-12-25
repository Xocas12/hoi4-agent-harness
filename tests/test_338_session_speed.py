"""#338: where the 12-18 reply latency came from, and the fixes for each source.

Measured: haiku thought 10 to 20 s per model call before a one-line chat reply even at
``--effort low`` (1.6 to 2.2 s with ``MAX_THINKING_TOKENS=0``); a chat turn makes a call per file
it opens; the chat process was rebuilt every game month and its CLI took 24 to 30 s to open with
the MCP server, against a 25 s deadline; a timed-out turn queued a plan job that waited behind
the alert wakes (84 plan jobs in 41 minutes). Fixed: the chat roles run without extended
thinking, the chat and quick sessions are kept started (``warm``), and a slow turn is answered by
the quick session (no tools, no MCP), never by a plan job."""

from __future__ import annotations

import io
import threading
from pathlib import Path

from hoi4_harness import responder as R
from hoi4_harness.agent.llm.claude_session import ClaudeSession, Reply
from test_baked_chat import World


class Popen:
    """Records the command and environment of every process a session starts."""

    def __init__(self):
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw.get("env") or {}))
        return Proc()


class Proc:
    pid = 1
    stdin = None

    def __init__(self):
        self.stdout, self.stderr = io.BytesIO(b""), io.BytesIO(b"")

    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


def make(role, tmp_path):
    factory = R.default_session_factory("haiku", "sonnet", tag="GER")
    system = tmp_path / "system.md"
    system.write_text("x", encoding="utf-8")
    session = factory(role, system, tmp_path, {"type": "object"}, tmp_path / "mcp.json")
    session.cli = ["claude"]          # CI has no claude CLI on PATH; nothing is started here
    return session


def test_338_chat_roles_answer_without_extended_thinking(tmp_path):
    for role in ("chat", "speak", "quick"):
        assert make(role, tmp_path).thinking is False, role
    assert make("plan", tmp_path).thinking is True
    popen = Popen()
    session = ClaudeSession("haiku", cwd=tmp_path, cli=["claude"], popen=popen, thinking=False)
    session.start()
    assert popen.calls[-1][1].get("MAX_THINKING_TOKENS") == "0"
    plan = ClaudeSession("sonnet", cwd=tmp_path, cli=["claude"], popen=popen)
    plan.start()
    assert "MAX_THINKING_TOKENS" not in popen.calls[-1][1]


def test_338_the_quick_session_has_no_tools_no_mcp_and_one_turn(tmp_path):
    quick = make("quick", tmp_path)
    cmd = quick.command()
    assert cmd[cmd.index("--tools") + 1] == "" and "--mcp-config" not in cmd
    assert cmd[cmd.index("--max-turns") + 1] == "1" and "--json-schema" not in cmd
    chat = make("chat", tmp_path)
    assert "--mcp-config" in chat.command() and chat.max_turns == R.CHAT_MAX_TURNS


def test_338_warm_starts_a_stopped_session_and_never_waits_for_a_turn(tmp_path):
    popen = Popen()
    session = ClaudeSession("haiku", cwd=tmp_path, cli=["claude"], popen=popen)
    assert session.warm() is True and len(popen.calls) == 1
    assert session.warm() is False and len(popen.calls) == 1        # already running
    session.month = "1939-08"
    session.new_month("1939-09")                                     # idle: closed now
    with session._lock:                                              # a turn holds it
        out = []
        t = threading.Thread(target=lambda: out.append(session.warm()))
        t.start()
        t.join(5)
        assert out == [False]
    assert session.warm() is True and len(popen.calls) == 2


class Warmable:
    def __init__(self, role):
        self.role, self.warmed, self.prompts = role, 0, []

    def warm(self):
        self.warmed += 1
        return True

    def ask(self, text, images=(), deadline_s=25.0, **_):
        self.prompts.append(text)
        return Reply(structured={"messages": [], "wants_plan_change": False}, text="")

    def new_month(self, month):
        return True

    def close(self):
        pass


def test_338_each_tick_keeps_the_chat_and_quick_sessions_started(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    ger = w.responder("GER")
    ger.chat_session, ger.quick_session = Warmable("chat"), Warmable("quick")
    ger.tick()
    ger.tick()
    assert ger.chat_session.warmed == 2 and ger.quick_session.warmed == 2


def test_338_a_slow_turn_never_queues_a_plan_job_to_answer(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())

    def chat(text, session, **_):
        if session.role == "quick":
            return {"messages": [{"to": "person", "text": "enough divs lol"}], "wants_plan_change": False}
        return Reply(timed_out=True, elapsed_s=30.0)

    ger = w.responder("GER", chat)
    w.log.post("person", "GER", "how many divisions are you parking on our border?")
    result = ger.tick()["chat"]
    assert result.timed_out and ger._job is None
    assert [(m.frm, m.text) for m in w.log.messages()][-1] == ("GER", "enough divs lol")


def test_338_a_turn_with_no_answer_at_all_retries_then_gives_up(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    now = {"t": 1000.0}
    ger = w.responder("GER", lambda text, session, **_: Reply(is_error=True, error="cli down"),
                      clock=lambda: now["t"])
    w.log.post("person", "GER", "you there?")
    assert ger.tick()["chat"] is not None
    assert ger.tick()["chat"] is None                    # waits RETRY_S before trying again
    for _ in range(R.REPLY_TRIES - 1):
        now["t"] += R.RETRY_S + 1
        assert ger.tick()["chat"] is not None
    # #410: a try with nothing for the person answers it honestly, and it is read; #423: the
    # second try does so only past PATIENT_CAP_S of waiting, the last try always.
    assert w.lines()[-1][:2] == ("GER", "person") and w.lines()[-1][2].startswith(R.HONEST_PLAIN)
    now["t"] += R.RETRY_S + 1
    assert ger.tick()["chat"] is None
    assert Path(ger.run_dir).exists()
