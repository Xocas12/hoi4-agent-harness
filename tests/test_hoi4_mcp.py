"""The hoi4 MCP server: JSON-RPC in process, over streams, and as the child claude.exe starts."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import hoi4_mcp, tools

SRC = str(Path(__file__).resolve().parents[1] / "src")


def compile_fn(tag, order):
    if order["arguments"].get("law") == "nonsense_law":
        return {"refused": True, "reason": "there is no law 'nonsense_law'"}
    return {"accepted": True, "pp_cost": 150.0, "lines": ["x"]}


def host():
    return tools.ToolHost("SOV", compile_fn, plan={"rules": []})


def rpc(server, method, params=None, ident=1):
    message = {"jsonrpc": "2.0", "id": ident, "method": method}
    if params is not None:
        message["params"] = params
    return server.handle(message)


def test_initialize_list_call_in_process():
    server = hoi4_mcp.local(host())
    init = rpc(server, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "t", "version": "0"}})
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert "tools" in init["result"]["capabilities"]
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    listed = rpc(server, "tools/list", {}, 2)["result"]["tools"]
    names = {t["name"] for t in listed}
    assert {"add_rule", "plan", "change_law"} <= names
    assert not names & set(tools.CANNOT_DO)
    assert all("inputSchema" in t for t in listed)
    ok = rpc(server, "tools/call", {"name": "change_law", "arguments": {"law": "war_economy"}}, 3)
    assert ok["result"]["isError"] is False
    assert "150 political power" in ok["result"]["content"][0]["text"]
    bad = rpc(server, "tools/call", {"name": "change_law", "arguments": {}}, 4)
    assert bad["result"]["isError"] is True
    assert "law: missing" in bad["result"]["content"][0]["text"]
    refused = rpc(server, "tools/call", {"name": "change_law",
                                         "arguments": {"law": "nonsense_law"}}, 5)
    assert "nonsense_law" in refused["result"]["content"][0]["text"]
    assert rpc(server, "nope", {}, 6)["error"]["code"] == -32601
    assert rpc(server, "ping", {}, 7)["result"] == {}


def test_chat_toolset_is_small():
    server = hoi4_mcp.local(host(), "chat")
    names = {t["name"] for t in rpc(server, "tools/list", {})["result"]["tools"]}
    # #510: the goal review tools too, so a review can be started or scheduled on any turn
    assert names == {"add_rule", "drop_rule", "plan", "check_order", "schedule_goal_review",
                     "drop_goal_review"}


def test_serve_over_streams():
    server = hoi4_mcp.local(host())
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
             json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
             "not json",
             json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                         "params": {"name": "plan", "arguments": {}}})]
    out = io.StringIO()
    server.serve(io.StringIO("\n".join(lines) + "\n"), out)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [r.get("id") for r in replies] == [1, None, 2]
    assert replies[1]["error"]["code"] == -32700
    assert "SOV's plan in force" in replies[2]["result"]["content"][0]["text"]


@pytest.mark.parametrize("quiet", [False, True], ids=["python", "pythonw"])
def test_child_process_forwards_to_the_harness(tmp_path, quiet):
    """The process claude.exe would start, from the config make_mcp_config writes, talking to a
    ToolServer here: the compile runs in this process, the staging is visible here."""
    h = host()
    server = tools.ToolServer(h)
    try:
        if quiet and os.name != "nt":
            pytest.skip("pythonw is Windows only")
        python = None if quiet else sys.executable     # None: the config's own (pythonw)
        config = json.loads(tools.make_mcp_config(tmp_path, "SOV", server,
                                                  python=python).read_text())["mcpServers"]["hoi4"]
        env = {**os.environ, **config["env"]}
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "add_rule", "arguments": {"id": "laws", "do": [
                    {"name": "change_law", "arguments": {"law": "war_economy"}}]}}},
        ]
        proc = subprocess.run([config["command"], *config["args"]], env=env, text=True,
                              input="\n".join(json.dumps(m) for m in messages) + "\n",
                              capture_output=True, timeout=60, encoding="utf-8")
        replies = {r["id"]: r for r in map(json.loads, proc.stdout.splitlines())}
        assert "change_law" in {t["name"] for t in replies[2]["result"]["tools"]}
        assert replies[3]["result"]["isError"] is False, replies[3]
        assert h.changes()["rules"][0]["id"] == "laws"
    finally:
        server.close()


def test_child_without_endpoint_checks_arguments():
    messages = [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                 "params": {"name": "steer_research", "arguments": {"level": "first"}}}]
    proc = subprocess.run([sys.executable, "-m", "hoi4_harness.hoi4_mcp", "--tag", "SOV"],
                          env={**os.environ, "PYTHONPATH": SRC}, text=True, encoding="utf-8",
                          input=json.dumps(messages[0]) + "\n", capture_output=True, timeout=60)
    reply = json.loads(proc.stdout.splitlines()[0])
    assert reply["result"]["isError"] is True
    assert "technology: missing" in reply["result"]["content"][0]["text"]
