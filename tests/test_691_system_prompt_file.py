"""#691: each claude CLI call reads its own system prompt, whoever else is calling.

Every ClaudeCliClient used to write ``<temp>/hoi4-harness-claude/system.md`` and then start the
CLI on it. Countries plan at once (a thread each in play_session, a responder process each), so
one country's CLI could open the file after another had overwritten it.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness.agent.llm.base import Msg
from hoi4_harness.agent.llm.claude_cli import ClaudeCliClient
from hoi4_harness.spend import Ledger


def _client(workdir, seen, tag, gate):
    def run(command, **kwargs):
        path = Path(command[command.index("--system-prompt-file") + 1])
        gate.wait(5)                          # every caller has written its prompt by now
        time.sleep(0.05)
        seen[tag] = (path, path.read_text(encoding="utf-8"))
        return SimpleNamespace(returncode=0, stderr="",
                               stdout=json.dumps({"result": f"plan of {tag}", "usage": {}}))

    client = ClaudeCliClient(model="haiku", cli="claude", workdir=workdir, run=run,
                             spend=Ledger(cap=None, path=Path(workdir) / "spend.json"))
    client.plain = True
    return client


def test_691_two_countries_calling_at_once_each_read_their_own_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr("hoi4_harness.agent.llm.claude_cli.find_cli", lambda cli: "claude")
    seen: dict = {}
    tags = ("GER", "ITA", "JAP")
    gate = threading.Barrier(len(tags))
    clients = {tag: _client(tmp_path, seen, tag, gate) for tag in tags}
    replies: dict = {}

    def plan(tag):
        replies[tag] = clients[tag].complete(f"You are {tag}.", [Msg(role="user", text="plan")]).text

    threads = [threading.Thread(target=plan, args=(tag,)) for tag in tags]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert {tag: text for tag, (_p, text) in seen.items()} == {tag: f"You are {tag}." for tag in tags}
    assert len({path for path, _t in seen.values()}) == len(tags)       # a file each
    assert replies == {tag: f"plan of {tag}" for tag in tags}


def test_691_the_prompt_file_is_gone_after_the_call_and_after_a_failed_one(tmp_path, monkeypatch):
    monkeypatch.setattr("hoi4_harness.agent.llm.claude_cli.find_cli", lambda cli: "claude")
    seen: dict = {}
    gate = threading.Barrier(1)
    client = _client(tmp_path, seen, "GER", gate)
    client.complete("You are GER.", [Msg(role="user", text="plan")])
    assert seen["GER"][1] == "You are GER." and not seen["GER"][0].exists()
    assert not list(tmp_path.glob("system*.md"))

    def boom(command, **kwargs):
        raise OSError("no such program")

    client._run = boom
    try:
        client.complete("You are GER.", [Msg(role="user", text="plan")])
    except Exception as exc:  # noqa: BLE001 - whichever error the client raises for it
        assert "claude" in str(exc)
    assert not list(tmp_path.glob("system*.md"))
