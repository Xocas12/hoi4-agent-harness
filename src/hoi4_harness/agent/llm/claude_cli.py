"""A model behind the Claude Code CLI: unattended play on the person's subscription.

The mailbox provider needs an agent outside the harness to answer every request; this one
is that agent, run by the harness itself. Each turn is one ``claude -p`` call:

* the system prompt goes in ``--system-prompt-file``, the turn (tools and conversation, the
  mailbox's markdown rendering) on stdin, with a closing instruction to answer in the
  mailbox's JSON (``{"text": ..., "calls": [{"name": ..., "arguments": {...}}]}``);
* ``--tools ""`` gives the model no tools of its own (it cannot touch files or the shell),
  ``--setting-sources ""`` and ``--strict-mcp-config`` keep the person's hooks, settings and
  MCP servers out of it, ``--no-session-persistence`` keeps the session list clean;
* it runs in a scratch folder outside any repository, so no CLAUDE.md is picked up;
* on Windows the npm shim (``claude.cmd``) is skipped for the ``claude.exe`` it calls, and the
  process is started with no console window: a cmd window flashing over the game on every
  turn is exactly what a person playing does not want.

No API key is read or needed: the CLI uses whatever login it has. The spend the harness's
budget sees is zero; ``total_cost_usd`` from the CLI is kept on the response for the log.

A reply that is not the JSON asked for is not an error the run dies on: the provider asks
once more with the parse problem, and then returns the text with no calls, which the agent
loop treats like a model that chose to do nothing.

Inside ``structured(schema)`` the call passes ``--json-schema``: the CLI checks the answer
against the schema and returns it as ``structured_output``, which comes back as the reply's text
(JSON). ``extract_json`` on the free text is then only the fallback for an answer without it
(live: Haiku put its JSON in a code fence although told not to; research-tooling.md section 2).
"""

from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from ...actions.registry import ToolSpec
from .base import LLMClient, LLMResponse, Msg, ToolCall, Usage
from .mailbox import render_markdown

ANSWER_INSTRUCTION = (
    "\n\n---\nYou cannot run tools yourself. Answer this request with ONLY one JSON object and "
    "nothing else (no prose before or after, no code fence):\n"
    '{"text": "one or two sentences: why", "calls": [{"name": "<tool>", "arguments": {...}}]}\n'
    "Use only the tools listed above, with their argument names and allowed values. If the "
    "conversation asks you to end the turn with a specific tool (advance_time, end_turn), "
    "include it last."
)

CREATE_NO_WINDOW = 0x08000000

# Variables the claude CLI reads that take a call off the claude.ai subscription: an API key or
# bearer token (billed per token), a gateway or proxy endpoint, a profile or workload identity
# federation login, and the third-party providers (Bedrock, Vertex, Foundry, Claude Platform on
# AWS or Google Cloud, Mantle), each switched on by a CLAUDE_CODE_USE_* flag (code.claude.com
# /docs/en/env-vars, read 12-26, #722). CLAUDE_CODE_OAUTH_TOKEN stays: it is the subscription.
BILLING_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
               "ANTHROPIC_PROFILE", "ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID",
               "ANTHROPIC_WORKSPACE_ID", "ANTHROPIC_AWS_API_KEY", "ANTHROPIC_FOUNDRY_API_KEY",
               "ANTHROPIC_FOUNDRY_AUTH_TOKEN", "AWS_BEARER_TOKEN_BEDROCK")
BILLING_ENV_PREFIX = "CLAUDE_CODE_USE_"


def subscription_env(base: dict | None = None) -> dict:
    """A copy of ``base`` (the process environment by default) without any variable that would move
    a ``claude`` child off the subscription onto API or cloud billing. Values are never read out."""
    env = dict(os.environ if base is None else base)
    for name in list(env):
        if name.upper() in BILLING_ENV or name.upper().startswith(BILLING_ENV_PREFIX):
            del env[name]
    return env


class ClaudeCliError(RuntimeError):
    """The CLI could not be run or returned nothing usable."""


def find_cli(explicit: str | None = None) -> str:
    """The CLI executable: an explicit path, else ``claude`` on PATH (the .exe behind the
    npm shim on Windows)."""
    if explicit:
        return explicit
    found = shutil.which("claude")
    if not found:
        raise ClaudeCliError("the claude CLI is not on PATH (npm i -g @anthropic-ai/claude-code)")
    path = Path(found)
    if path.suffix.lower() in (".cmd", ".ps1", "") and sys.platform == "win32":
        exe = path.parent / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
        if exe.exists():
            return str(exe)
    return found


def extract_json(text: str) -> dict:
    """The answer object in ``text``: the whole text, a fenced block, or the outermost braces."""
    text = text.strip()
    candidates = [text]
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        candidates.append(fence.group(1))
    first, last = text.find("{"), text.rfind("}")
    if first != -1 and last > first:
        candidates.append(text[first:last + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    raise ValueError("no JSON object in the reply")


class ClaudeCliClient(LLMClient):
    name = "claude-cli"
    web_search_support = True

    def __init__(self, model: str = "haiku", *, cli: str | None = None,
                 timeout_seconds: float = 300.0, workdir: str | Path | None = None,
                 run: Callable[..., subprocess.CompletedProcess] | None = None,
                 retries: int = 1, spend=None, **_ignored):
        from ...spend import Ledger

        #: The run's shared spend cap (spend.py; HOI4_SPEND_CAP_USD): uncapped without the variable.
        self.spend = spend if spend is not None else Ledger()
        self.model = model or "haiku"
        self.cli = cli
        self.timeout_seconds = timeout_seconds
        self.workdir = Path(workdir) if workdir else Path(tempfile.gettempdir()) / "hoi4-harness-claude"
        self._run = run or subprocess.run
        self.retries = retries
        self.web = False
        self.plain = False
        #: A JSON Schema for the answer (``--json-schema``), set by ``structured``.
        self.json_schema: dict | None = None
        self._ids = itertools.count(1)
        self.seq = 0
        self.last_cost_usd = 0.0
        self.total_cost_usd = 0.0
        #: ``on_usage(usage, cost_usd, model_id)`` after each call (usage_ledger.client_hook).
        self.on_usage = None

    @contextmanager
    def prose(self, web: bool = False) -> Iterator[None]:
        """Inside the block: the reply as it comes, and WebSearch/WebFetch (only those) when ``web``."""
        before = (self.plain, self.web)
        self.plain, self.web = True, web
        try:
            yield
        finally:
            self.plain, self.web = before

    @contextmanager
    def structured(self, schema: dict | None) -> Iterator[None]:
        """Inside the block: the answer is checked against ``schema`` by the CLI and comes back as
        its JSON (``structured_output``), so no fence or prose has to be parsed away."""
        before = self.json_schema
        self.json_schema = schema
        try:
            yield
        finally:
            self.json_schema = before

    def _command(self, system_file: Path) -> list[str]:
        tools = "WebSearch,WebFetch" if self.web else ""
        command = [find_cli(self.cli), "-p", "--model", self.model, "--output-format", "json",
                   "--tools", tools, "--setting-sources", "", "--strict-mcp-config",
                   "--no-session-persistence", "--system-prompt-file", str(system_file)]
        left = self.spend.remaining()
        if left is not None:
            command += ["--max-budget-usd", f"{left:.4f}"]
        if self.json_schema is not None:
            command += ["--json-schema", json.dumps(self.json_schema, separators=(",", ":"))]
        return command

    def _call(self, system_file: Path, prompt: str) -> tuple[str, dict]:
        from ...spend import SpendCapReached

        try:
            self.spend.check()
        except SpendCapReached as exc:
            raise ClaudeCliError(str(exc)) from exc
        kwargs = dict(input=prompt, capture_output=True, text=True, encoding="utf-8",
                      timeout=self.timeout_seconds, cwd=str(self.workdir))
        if sys.platform == "win32":
            kwargs["creationflags"] = CREATE_NO_WINDOW
        # Never let a key, token, gateway or provider switch in the environment turn subscription
        # play into API billing (#722).
        kwargs["env"] = subscription_env()
        try:
            proc = self._run(self._command(system_file), **kwargs)
        except subprocess.TimeoutExpired as exc:
            raise ClaudeCliError(f"claude -p took longer than {self.timeout_seconds:.0f} s") from exc
        except OSError as exc:
            raise ClaudeCliError(f"could not run the claude CLI: {exc}") from exc
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip()[-400:]
            raise ClaudeCliError(f"claude -p exited {proc.returncode}: {tail}")
        try:
            envelope = json.loads(proc.stdout)
        except ValueError:
            return proc.stdout, {}
        if envelope.get("is_error"):
            raise ClaudeCliError(f"claude -p reported an error: {str(envelope.get('result'))[:400]}")
        structured = envelope.get("structured_output")
        if self.json_schema is not None and isinstance(structured, dict):
            return json.dumps(structured, ensure_ascii=False), envelope
        return str(envelope.get("result") or ""), envelope

    def complete(self, system: str, messages: list[Msg], tools: list[ToolSpec] | None = None,
                 max_tokens: int | None = None) -> LLMResponse:
        self.seq += 1
        if self.plain:
            return self._complete_plain(system, messages)
        tools = list(tools or [])
        prompt = render_markdown(self.seq, tools, messages) + ANSWER_INSTRUCTION
        usage, text, problem = Usage(), "", ""
        with self._system_file(system) as system_file:
            for attempt in range(self.retries + 1):
                ask = prompt if attempt == 0 else (
                    prompt + f"\n\nYour previous reply could not be used ({problem}). Reply with "
                    "the JSON object only.")
                text, envelope = self._call(system_file, ask)
                usage = usage + self._usage(envelope)
                try:
                    data = extract_json(text)
                except ValueError as exc:
                    problem = str(exc)
                    continue
                return self._response(data, usage)
        return LLMResponse(text=text, tool_calls=[], stop_reason="end_turn", usage=usage,
                           model=self.model)

    @contextmanager
    def _system_file(self, system: str):
        """The system prompt in a file of this call's own, removed when the call is over.

        It used to be ``workdir/system.md``, and the default workdir is one temp folder for
        every client and every process: countries planning at once (play_session's pool, one
        responder process per country) overwrote each other's prompt between the write and the
        moment the CLI opened the file, so GER could plan under ITA's system prompt (#691)."""
        self.workdir.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix="system-", suffix=".md", dir=self.workdir)
        path = Path(name)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                out.write(system)
            yield path
        finally:
            with suppress(OSError):
                path.unlink()

    def _complete_plain(self, system: str, messages: list[Msg]) -> LLMResponse:
        """One call, the reply as it comes: a briefing is prose, not a tool-call envelope."""
        prompt = "\n\n".join(m.text for m in messages if m.text)
        with self._system_file(system) as system_file:
            text, envelope = self._call(system_file, prompt)
        return LLMResponse(text=text.strip(), stop_reason="end_turn", usage=self._usage(envelope),
                           model=self.model)

    def _usage(self, envelope: dict) -> Usage:
        raw = envelope.get("usage") or {}
        cost = float(envelope.get("total_cost_usd") or 0.0)
        self.last_cost_usd = cost
        self.total_cost_usd += cost
        self.spend.add(cost, f"cli:{self.model}")
        uncached = int(raw.get("input_tokens") or 0)
        read = int(raw.get("cache_read_input_tokens") or 0)
        write = int(raw.get("cache_creation_input_tokens") or 0)
        usage = Usage(input_tokens=uncached + read + write, output_tokens=int(raw.get("output_tokens") or 0),
                      cached_input_tokens=read, cache_write_input_tokens=write)
        if getattr(self, "on_usage", None) is not None:
            model_id = _main_model(envelope.get("modelUsage"), self.model)
            try:
                self.on_usage(usage, cost, model_id)
            except Exception:  # noqa: BLE001 - accounting must not break a call
                pass
        return usage

    def _response(self, data: dict, usage: Usage) -> LLMResponse:
        if "text" not in data and "calls" not in data:
            # An object in some other shape (the system prompt asked for its own): hand it back
            # whole as the text instead of an empty reply the caller cannot read.
            return LLMResponse(text=json.dumps(data), tool_calls=[], stop_reason="end_turn",
                               usage=usage, model=self.model)
        calls = []
        for raw in data.get("calls") or []:
            if not isinstance(raw, dict) or not raw.get("name"):
                continue
            args = raw.get("arguments")
            if not isinstance(args, dict) or (not args and len(raw) > 2):
                # Live 11-29 Sonnet's first call was `note` with no arguments, and it was
                # refused ("missing required field 'text'"): the fields sat beside "name"
                # instead of under "arguments". Take them from there.
                flat = {k: v for k, v in raw.items() if k not in ("name", "id", "arguments")}
                args = flat if flat else (args if isinstance(args, dict) else {})
            calls.append(ToolCall(id=f"cli-{self.seq}-{next(self._ids)}", name=str(raw["name"]),
                                  arguments=args if isinstance(args, dict) else {}))
        return LLMResponse(text=str(data.get("text") or ""), tool_calls=calls,
                           stop_reason="tool_use" if calls else "end_turn", usage=usage,
                           model=self.model)


def _main_model(by_model, asked: str) -> str:
    """The ``modelUsage`` key of the model the call asked for (#924): the CLI may run a helper
    model for its own side work, and the first key is then not the one that answered. The key
    naming ``asked``'s family, else the one with the most output tokens, else ''."""
    if not isinstance(by_model, dict) or not by_model:
        return ""
    family = str(asked or "").lower()
    for word in ("opus", "sonnet", "haiku", "fable"):
        if word in family:
            named = [k for k in by_model if word in str(k).lower()]
            if named:
                return named[0]
    def out(key):
        row = by_model.get(key)
        return float(row.get("outputTokens") or 0) if isinstance(row, dict) else 0.0
    return max(by_model, key=out)
