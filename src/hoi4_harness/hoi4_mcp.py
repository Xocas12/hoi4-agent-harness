"""The ``hoi4`` MCP server: the order tools for a ``claude -p`` session, over stdio.

``claude.exe`` starts this process from the config ``tools.make_mcp_config`` writes. It speaks
MCP's JSON-RPC (one JSON object per line) and does no game work itself: each ``tools/call`` is
forwarded to the ``ToolServer`` in the harness process, which holds the compile function, the
plan and the views. Without ``--endpoint`` it can still check arguments (``--game-dir`` adds an
offline compile), which is what the tests and a manual check use.

No dependency beyond the standard library: the harness ships with ``dependencies = []``.
Started by ``pythonw`` on Windows so no console window opens over the game.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from typing import IO

PROTOCOL_VERSION = "2025-06-18"
SERVER_INFO = {"name": "hoi4", "version": "1"}


class Server:
    """MCP over newline-delimited JSON-RPC 2.0. ``call(name, args) -> (text, is_error)`` and
    ``list_tools() -> [mcp tool dicts]`` do the work."""

    def __init__(self, list_tools: Callable[[], list[dict]],
                 call: Callable[[str, dict], tuple[str, bool]]):
        self.list_tools = list_tools
        self.call = call

    def handle(self, message: dict) -> dict | None:
        """The response to one message (None for a notification)."""
        method = message.get("method")
        ident = message.get("id")
        if ident is None:          # notifications/initialized, cancelled, ...: no reply
            return None
        try:
            if method == "initialize":
                asked = (message.get("params") or {}).get("protocolVersion")
                result = {"protocolVersion": asked or PROTOCOL_VERSION,
                          "capabilities": {"tools": {"listChanged": False}},
                          "serverInfo": SERVER_INFO}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                params = message.get("params") or {}
                args = params.get("arguments")
                text, is_error = self.call(str(params.get("name") or ""),
                                           args if isinstance(args, dict) else {})
                result = {"content": [{"type": "text", "text": text}], "isError": bool(is_error)}
            elif method in ("resources/list", "prompts/list"):
                result = {method.split("/")[0]: []}
            else:
                return {"jsonrpc": "2.0", "id": ident,
                        "error": {"code": -32601, "message": f"method not found: {method}"}}
        except Exception as exc:  # noqa: BLE001 - one bad call must not end the session
            return {"jsonrpc": "2.0", "id": ident,
                    "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"}}
        return {"jsonrpc": "2.0", "id": ident, "result": result}

    def serve(self, stdin: IO[str], stdout: IO[str]) -> None:
        for raw in stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                message = json.loads(raw)
            except ValueError:
                reply = {"jsonrpc": "2.0", "id": None,
                         "error": {"code": -32700, "message": "parse error"}}
            else:
                reply = self.handle(message) if isinstance(message, dict) else None
            if reply is not None:
                stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
                stdout.flush()


def forwarding(endpoint: str, token: str, timeout: float = 120.0) -> Server:
    """A server whose tools are the ToolServer's at ``endpoint``."""
    from . import tools

    def list_tools() -> list[dict]:
        return tools.call_endpoint(endpoint, token, {"list": True}, timeout=timeout)["tools"]

    def call(name: str, args: dict) -> tuple[str, bool]:
        try:
            reply = tools.call_endpoint(endpoint, token, {"name": name, "arguments": args},
                                        timeout=timeout)
        except ConnectionRefusedError as exc:
            return f"the harness did not answer ({exc}); nothing was staged", True
        except OSError as exc:
            # The request reached the harness (#675): it may have been staged before the reply
            # was lost, or (past its deadline) not run at all. Say so, not "nothing was staged".
            return (f"the harness did not answer ({exc or type(exc).__name__}); it is unknown "
                    f"whether {name} was staged. Check with plan before sending it again"), True
        return str(reply.get("text") or ""), bool(reply.get("is_error"))

    return Server(list_tools, call)


def local(host, toolset: str = "plan") -> Server:
    """A server over a ToolHost in this process (tests, and ``--game-dir``)."""
    from . import tools

    on = bool(getattr(host, "channel_on", False))
    clock = getattr(host, "clock_fn", None) is not None
    profile = getattr(host, "profile", None)
    specs = (tools.order_specs(host.tag, on, clock, profile) if toolset == "plan"
             else tools.chat_specs(host.tag, on, clock, profile))

    def call(name: str, args: dict) -> tuple[str, bool]:
        outcome = host.call(name, args)
        return outcome.text, outcome.is_error

    return Server(lambda: tools.to_mcp(specs), call)


def _streams() -> tuple[IO[str], IO[str]]:
    """stdin/stdout as UTF-8 text, also under pythonw (where sys.stdin may be None)."""
    if sys.stdin is not None and sys.stdout is not None:
        sys.stdin.reconfigure(encoding="utf-8")
        sys.stdout.reconfigure(encoding="utf-8")
        return sys.stdin, sys.stdout
    return (open(0, encoding="utf-8", closefd=False),  # noqa: SIM115 - the process's own stdio
            open(1, "w", encoding="utf-8", closefd=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hoi4_mcp")
    parser.add_argument("--tag", required=True)
    parser.add_argument("--endpoint", default="")
    parser.add_argument("--toolset", default="plan", choices=("plan", "chat"))
    parser.add_argument("--game-dir", default="", help="offline compile without an endpoint")
    args = parser.parse_args(argv)
    if args.endpoint:
        server = forwarding(args.endpoint, os.environ.get("HOI4_MCP_TOKEN", ""))
    else:
        from . import tools

        if args.game_dir:
            from pathlib import Path

            from . import baked

            compile_fn = tools.compile_with_channel(baked.offline_channel(Path(args.game_dir),
                                                                          args.tag.upper()))
        else:
            def compile_fn(tag, order):
                return {"refused": True, "reason": "no compiler here: arguments checked only"}
        server = local(tools.ToolHost(args.tag, compile_fn), args.toolset)
    stdin, stdout = _streams()
    server.serve(stdin, stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
