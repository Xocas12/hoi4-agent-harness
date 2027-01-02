"""One persistent ``claude -p`` process per AI country: a chat reply without the process start.

``ClaudeCliClient`` starts a new ``claude -p`` for every call. That costs about 3 s of process
start each time and a cold prompt cache, and the baked chat used one call per round of looking,
so a reply with three looks took minutes (research-tooling.md section 1). A ``ClaudeSession`` is
one process in stream-json mode that stays up between messages:

* it reads the world tree with the CLI's own Read, Grep and Glob, in ``cwd`` (the tree), which
  is the only readable root: the tools are allowed only as ``Read(./**)``, ``Grep(./**)`` and
  ``Glob(./**)``, so under ``--permission-mode dontAsk`` a path outside the tree is denied, and no
  ``--add-dir`` is ever passed. Live 12-16, ``--allowedTools Read`` (unscoped) let Haiku read
  ``../GER-vs-SOV/INDEX.md``, the other country's tree; with the scoped rules Read, Grep and Glob
  on it were all denied and an absolute path inside the tree still read. The save folder (true
  numbers) stays out of reach and the fog of war holds;
* the final answer is the CLI's ``structured_output``, checked against ``json_schema`` by the
  CLI itself; ``extract_json`` on the text is only a fallback;
* the process is started with no console window and with ``ANTHROPIC_API_KEY`` and every other
  variable that bills the API removed (``subscription_env``), so play stays on the subscription
  (never ``--bare``, whose auth is the API key only);
  ``--setting-sources ""`` and ``--strict-mcp-config`` keep the person's settings, hooks and MCP
  servers out of it;
* ``ask`` has a deadline: past ``hold_s`` the caller is told once (``on_hold``, to send a holding
  line), past ``deadline_s`` the turn is interrupted (the process is killed if the interrupt is
  not answered) and the reply comes back with ``timed_out=True``;
* the process is rebuilt when its context passes ``max_context_tokens`` or when the game month
  changes (``new_month``), so a long game does not carry a month-old conversation.

Images ride in the user message as base64 image blocks. If the CLI refuses them once, the session
falls back for good to naming the files for the model to open with Read (which is measured to
work), as long as they are inside the tree.
"""

from __future__ import annotations

import base64
import contextlib
import json
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .claude_cli import CREATE_NO_WINDOW, extract_json, find_cli, subscription_env

#: Rebuild the process past this many tokens of context (the last turn's whole input).
MAX_CONTEXT_TOKENS = 100_000
#: The tools a chat session reads the tree with. Nothing that writes, nothing that runs a shell.
READ_TOOLS = ("Read", "Grep", "Glob")
_MEDIA = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
          ".webp": "image/webp"}


#: #1607: set when this process's seat is asked to stop (responder.hand_back): no model turn
#: starts from then on, and no CLI process. One seat runs in one process. U1599A: ENG was asked
#: to stop and still ran a diplomacy turn 19 s later and started a new planning session.
_STOPPED = threading.Event()
_STOPPED_WHY = ["the seat is stopping"]


def refuse_new_turns(why: str = "the seat is stopping") -> None:
    """From now on every :meth:`ClaudeSession.ask` answers at once with an error and no model
    process starts (#1607)."""
    _STOPPED_WHY[0] = why
    _STOPPED.set()


def turns_refused() -> str:
    """Why new turns are refused, or '' while they are not."""
    return _STOPPED_WHY[0] if _STOPPED.is_set() else ""


class SessionError(RuntimeError):
    """The session process could not be started or died in a way a retry will not fix."""


@dataclass
class Reply:
    """One answer. ``structured`` is the schema-checked object (None without a schema, or when
    the turn was cut off); ``text`` the model's final text."""

    structured: dict | None = None
    text: str = ""
    turns: int = 0
    #: Paths the model Read successfully (a denied Read is left out). The system prompt must tell
    #: the model to use paths relative to the tree: a leading-slash path is denied (live probe).
    files_read: list[str] = field(default_factory=list)
    elapsed_s: float = 0.0
    timed_out: bool = False
    #: ``on_hold`` was called (the caller sent a holding line).
    held: bool = False
    is_error: bool = False
    error: str = ""
    cost_usd: float = 0.0
    #: Tool calls the CLI refused (``permission_denials`` in the result): an out-of-tree Read.
    denials: list[dict] = field(default_factory=list)
    #: Every tool the model called this turn, in order: ``(name, input)``.
    tool_calls: list[tuple[str, dict]] = field(default_factory=list)
    #: The tool results the CLI fed back, in order: ``(is_error, first 300 characters)``.
    tool_results: list[tuple[bool, str]] = field(default_factory=list)
    #: The last turn's input tokens (uncached + cache read + cache written): the context size.
    context_tokens: int = 0
    #: Wall time from the message written to the first event of the answer.
    first_event_s: float | None = None
    #: The turn's usage summed over its model calls (the result event's ``usage``): uncached
    #: input, cache reads, cache writes and output, for the cost ledger (usage_ledger.py).
    input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    #: The model id the CLI ran (its init event's ``model``), e.g. claude-sonnet-5-6.
    model_id: str = ""


def _usage_tokens(usage) -> int:
    """One usage block's input tokens: uncached + cache read + cache written."""
    if not isinstance(usage, dict):
        return 0
    return (int(usage.get("input_tokens") or 0) + int(usage.get("cache_read_input_tokens") or 0)
            + int(usage.get("cache_creation_input_tokens") or 0))


def scoped_rules(tools: Sequence[str], mcp: bool = False) -> list[str]:
    """``--allowedTools`` rules: the file tools only inside the cwd (the tree), any other tool by
    name, and the ``hoi4`` MCP server's tools when one is configured."""
    rules = [f"{t}(./**)" if t in READ_TOOLS else t for t in tools]
    if mcp:
        rules.append("mcp__hoi4")
    return rules


def clean_env(extra: dict | None = None) -> dict:
    """The environment for a CLI child: every variable that would bill the API instead of the
    subscription removed (``subscription_env``, #722), ``extra`` added."""
    env = subscription_env()
    if extra:
        env.update(extra)
    return env


class ClaudeSession:
    """A persistent ``claude -p --input-format stream-json --output-format stream-json``."""

    def __init__(self, model: str = "haiku", system_file: str | Path | None = None,
                 cwd: str | Path | None = None, tools: Sequence[str] = READ_TOOLS,
                 json_schema: dict | None = None, max_turns: int = 4,
                 mcp_config: str | Path | None = None, *, effort: str | None = "low",
                 cli: str | Sequence[str] | None = None, allowed_tools: Sequence[str] | None = None,
                 max_context_tokens: int = MAX_CONTEXT_TOKENS, interrupt_grace_s: float = 3.0,
                 popen: Callable[..., subprocess.Popen] | None = None,
                 log: Callable[[str], None] | None = None, spend=None, label: str = "",
                 thinking: bool = True, role: str = "",
                 on_usage: Callable[[Reply, str], None] | None = None):
        from ...spend import Ledger

        #: The run's shared spend cap (spend.py; HOI4_SPEND_CAP_USD): a spent cap answers every
        #: ask with an error reply instead of starting a turn.
        self.spend = spend if spend is not None else Ledger()
        self.model = model or "haiku"
        #: Whose session this is in the log lines ("GER chat"): two responders each run a chat
        #: and a plan session, on different models, and the bare model name read as a per-country
        #: difference on 12-17 (#321).
        self.label = label
        #: The role this session plays (plan, chat, quick, speak, decide, ...) and where each
        #: answered turn's usage goes: ``on_usage(reply, role)`` (usage_ledger.Recorder).
        self.role = role
        self.on_usage = on_usage
        self.model_id = ""
        #: False: the model answers without extended thinking (``MAX_THINKING_TOKENS=0``). Haiku
        #: thought for 10 to 20 s before a one-line chat reply even at ``--effort low`` (12-18
        #: measurement, #338); without it the same reply took 1.6 to 2.2 s.
        self.thinking = thinking
        self.system_file = Path(system_file) if system_file else None
        self.cwd = Path(cwd) if cwd else None
        self.tools = list(tools)
        self.mcp_config = Path(mcp_config) if mcp_config else None
        self.allowed_tools = (list(allowed_tools) if allowed_tools is not None
                              else scoped_rules(self.tools, mcp=self.mcp_config is not None))
        self.json_schema = json_schema
        self.max_turns = max_turns
        self.effort = effort
        self.cli = cli
        self.max_context_tokens = max_context_tokens
        self.interrupt_grace_s = interrupt_grace_s
        self._popen = popen or subprocess.Popen
        self._log = log or (lambda message: None)
        self.proc: subprocess.Popen | None = None
        self._events: queue.Queue = queue.Queue()
        self._reader: threading.Thread | None = None
        self._stderr: list[str] = []
        self.month: str | None = None
        #: The month changed while a turn was running ("1941-05 -> 1941-06"): rebuild before the
        #: next turn, not under it. None when no rebuild is pending.
        self._month_stale: str | None = None
        #: The CLI's ``system``/``init`` event of the current process: its tools and MCP servers.
        self.init: dict = {}
        self.context_tokens = 0
        self._pending_reads: dict[str, str] = {}
        self._last_call_tokens: int | None = None
        self.starts = 0
        self.total_cost_usd = 0.0
        self.images_inline = True
        # Re-entrant: turn() holds it across building the caller's prompt and ask.
        self._lock = threading.RLock()
        self._settled = False
        self._requests = 0
        self._cost_seen = 0.0

    # --- the process ------------------------------------------------------------------------

    def command(self) -> list[str]:
        if isinstance(self.cli, (list, tuple)):
            head = list(self.cli)
        else:
            head = [find_cli(self.cli)]
        cmd = head + ["-p", "--model", self.model,
                      "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                      "--tools", ",".join(self.tools),
                      "--permission-mode", "dontAsk",
                      "--max-turns", str(self.max_turns),
                      "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence"]
        if self.allowed_tools:
            cmd += ["--allowedTools", ",".join(self.allowed_tools)]
        if self.effort:
            cmd += ["--effort", self.effort]
        if self.json_schema is not None:
            cmd += ["--json-schema", json.dumps(self.json_schema, separators=(",", ":"))]
        if self.system_file is not None:
            cmd += ["--system-prompt-file", str(self.system_file)]
        if self.mcp_config is not None:
            cmd += ["--mcp-config", str(self.mcp_config)]
        return cmd

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> None:
        if self.alive:
            return
        if _STOPPED.is_set():
            raise SessionError(f"no model process starts: {_STOPPED_WHY[0]} (#1607)")
        # MCP tools are deferred behind ToolSearch by default, and ToolSearch is not among the
        # session's tools: live 12-16 the model never saw mcp__hoi4__* and claimed it had called
        # them. With tool search off they are in the tool list from the first turn.
        extra = {"ENABLE_TOOL_SEARCH": "false"} if self.mcp_config is not None else {}
        if not self.thinking:
            extra["MAX_THINKING_TOKENS"] = "0"
        kwargs = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                      cwd=str(self.cwd) if self.cwd else None, env=clean_env(extra), bufsize=0)
        if sys.platform == "win32":
            kwargs["creationflags"] = CREATE_NO_WINDOW
        try:
            self.proc = self._popen(self.command(), **kwargs)
        except OSError as exc:
            raise SessionError(f"could not start the claude CLI: {exc}") from exc
        self._events = queue.Queue()
        self._stderr = []
        self.context_tokens = 0
        self._cost_seen = 0.0
        self.starts += 1
        proc, events = self.proc, self._events
        self._reader = threading.Thread(target=self._read, args=(proc, events), daemon=True,
                                        name="claude-session-reader")
        self._reader.start()
        threading.Thread(target=self._drain_stderr, args=(proc,), daemon=True,
                         name="claude-session-stderr").start()
        self._log(f"claude session started ({self._who()}, pid {getattr(proc, 'pid', '?')})")

    def _read(self, proc, events: queue.Queue) -> None:
        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else raw.strip()
            if not line:
                continue
            try:
                events.put(json.loads(line))
            except ValueError:
                events.put({"type": "_text", "text": line})
        events.put({"type": "_eof"})

    def _drain_stderr(self, proc) -> None:
        stream = getattr(proc, "stderr", None)
        if stream is None:
            return
        for raw in iter(stream.readline, b""):
            text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
            self._stderr.append(text)
            del self._stderr[:-50]

    def close(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass

    def warm(self) -> bool:
        """Start the process now if it is not running (and do the rebuilds due first), so the
        next ``ask`` does not wait for the CLI to open: 24 to 30 s with an MCP server, more than a
        chat turn's deadline (12-18, #338). Never waits: a turn in progress is left alone. True
        when it started a process."""
        if not self._lock.acquire(blocking=False):
            return False
        try:
            self._settle()
            if self.alive:
                return False
            self.start()
            return True
        finally:
            self._lock.release()

    def kill(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None and proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass

    def _who(self) -> str:
        return f"{self.label}, {self.model}" if self.label else self.model

    def new_month(self, month: str) -> bool:
        """Call with the game's year-month; a change rebuilds the process. True when it rebuilt
        or scheduled the rebuild. A turn running in another thread (a plan job) is never cut
        short: the rebuild then happens, and is logged, at the start of the next turn. On 12-17
        a month change killed the plan session mid-turn about every other job, losing what that
        turn had staged (#321)."""
        before, self.month = self.month, month
        if before is None or before == month or self.proc is None:
            return False
        who = f" ({self.label})" if self.label else ""
        if self._lock.acquire(blocking=False):       # idle: rebuild now
            try:
                self._log(f"claude session rebuilt: game month {before} -> {month}{who}")
                self.close()
            finally:
                self._lock.release()
        else:                                         # a turn is running: rebuild after it
            first = (self._month_stale or f"{before} ->").partition(" ->")[0]
            self._month_stale = f"{first} -> {month}"
            self._log(f"claude session: game month {before} -> {month}{who}; "
                      "the rebuild waits for the running turn")
        return True

    @contextlib.contextmanager
    def turn(self):
        """Hold the session for one turn whose prompt the caller builds for this very process (a
        tier A diff keyed to it): the rebuilds that are due happen now, before the prompt is
        built, and a month change while it is held waits for the next turn, as it does for a
        running one. Without this a month change between building the prompt and ``ask`` handed
        a fresh process a diff of a text it never saw."""
        with self._lock:
            self._settle()
            self._settled = True
            try:
                yield self
            finally:
                self._settled = False

    def _settle(self) -> None:
        """The rebuilds due at the start of a turn: a month change that waited, a full context."""
        if self._month_stale:
            months, self._month_stale = self._month_stale, None
            if self.proc is not None:
                who = f" ({self.label})" if self.label else ""
                self._log(f"claude session rebuilt: game month {months}{who}, "
                          "after the turn that was running")
                self.close()
        if self.alive and self.needs_rebuild():
            self._log(f"claude session rebuilt: context {self.context_tokens} tokens")
            self.close()

    def needs_rebuild(self) -> bool:
        return self.context_tokens >= self.max_context_tokens

    # --- one turn ---------------------------------------------------------------------------

    def _content(self, text: str, images: Sequence[Path]) -> list[dict] | str:
        if not images:
            return text
        if not self.images_inline:
            return text + self._images_as_reads(images)
        blocks: list[dict] = []
        for path in images:
            path = Path(path)
            media = _MEDIA.get(path.suffix.lower())
            if media is None:
                continue
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            blocks.append({"type": "image", "source": {"type": "base64", "media_type": media,
                                                       "data": data}})
        blocks.append({"type": "text", "text": text})
        return blocks

    def _images_as_reads(self, images: Sequence[Path]) -> str:
        names = []
        for path in images:
            path = Path(path)
            if self.cwd is not None:
                try:
                    names.append(path.resolve().relative_to(self.cwd.resolve()).as_posix())
                    continue
                except ValueError:
                    pass
            # outside the tree: the model cannot open it, and must not be pointed outside
        if not names:
            return ""
        return "\n\n(Pictures for this message, open them with Read: " + ", ".join(names) + ")"

    def _send(self, content) -> None:
        self._requests += 1
        message = {"type": "user", "message": {"role": "user", "content": content},
                   "parent_tool_use_id": None, "session_id": "default"}
        data = (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except (OSError, ValueError, AttributeError) as exc:
            raise SessionError(f"the claude session's input is closed: {exc}") from exc

    def _interrupt(self) -> None:
        request = {"type": "control_request", "request_id": f"int-{self._requests}",
                   "request": {"subtype": "interrupt"}}
        try:
            self.proc.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except (OSError, ValueError, AttributeError):
            pass

    def ask(self, text: str, images: Sequence[Path] = (), deadline_s: float = 25.0, *,
            hold_s: float | None = None, on_hold: Callable[[], None] | None = None,
            usage_role: str | None = None) -> Reply:
        """Send one user message; wait for the answer up to ``deadline_s``. ``usage_role``: the
        role this one turn is booked to (a fact-guard resend on the chat session), else the
        session's own."""
        from ...spend import SpendCapReached

        try:
            self.spend.check()
        except SpendCapReached as exc:
            self._log(f"claude session: {exc}")
            return Reply(is_error=True, error=str(exc))
        if _STOPPED.is_set():
            self._log(f"claude session ({self._who()}): no turn: {_STOPPED_WHY[0]} (#1607)")
            return Reply(is_error=True, error=f"no turn: {_STOPPED_WHY[0]}")
        with self._lock:
            if not self._settled:         # inside turn() the caller settled before its prompt
                self._settle()
            reply = self._ask(text, list(images), deadline_s, hold_s, on_hold)
            if (reply.is_error and images and self.images_inline
                    and "image" in (reply.error + reply.text).lower()):
                # The CLI refused the image blocks: name the files for Read from now on.
                self._log("claude session: image blocks refused, falling back to Read")
                self.images_inline = False
                remaining = max(1.0, deadline_s - reply.elapsed_s)
                again = self._ask(text, list(images), remaining, None, None)
                again.elapsed_s += reply.elapsed_s
                self._book(reply, usage_role)
                self._book(again, usage_role)
                return again
            self._book(reply, usage_role)
            return reply

    def _book(self, reply: Reply, usage_role: str | None) -> None:
        """Hand the turn's usage to ``on_usage``; a failing ledger never loses the reply."""
        if getattr(self, "on_usage", None) is None:
            return
        try:
            self.on_usage(reply, usage_role or getattr(self, "role", ""))
        except Exception as exc:  # noqa: BLE001 - accounting must not break a turn
            self._log(f"claude session: usage not recorded: {type(exc).__name__}: {exc}")

    def _ask(self, text, images, deadline_s, hold_s, on_hold) -> Reply:
        if not self.alive:
            self.start()
        start = time.monotonic()
        reply = Reply()
        self._pending_reads = {}
        self._last_call_tokens = None
        self._send(self._content(text, images))
        deadline = start + deadline_s
        hold_at = start + hold_s if hold_s is not None and on_hold is not None else None
        interrupted_at: float | None = None
        while True:
            now = time.monotonic()
            if hold_at is not None and now >= hold_at and not reply.held:
                reply.held = True
                try:
                    on_hold()
                except Exception as exc:  # noqa: BLE001 - a holding line must not lose the reply
                    self._log(f"claude session: on_hold failed: {exc}")
            if interrupted_at is None and now >= deadline:
                reply.timed_out = True
                interrupted_at = now
                self._interrupt()
            if interrupted_at is not None and now >= interrupted_at + self.interrupt_grace_s:
                # The interrupt was not answered: the turn dies with the process.
                self.kill()
                break
            wake = [deadline if interrupted_at is None else interrupted_at + self.interrupt_grace_s]
            if hold_at is not None and not reply.held:
                wake.append(hold_at)
            try:
                event = self._events.get(timeout=max(0.05, min(min(wake) - now, 1.0)))
            except queue.Empty:
                continue
            if reply.first_event_s is None and event.get("type") not in ("system", "_text"):
                reply.first_event_s = time.monotonic() - start
            kind = event.get("type")
            if kind == "system" and event.get("subtype") == "init":
                self.init = event
                self.model_id = str(event.get("model") or getattr(self, "model_id", ""))
                continue
            if kind == "_eof":
                reply.is_error = True
                # Not Ajv's schema warnings ("strict mode: use allowUnionTypes ..."), printed at
                # every start: quoted as the reason, they read as the cause on 12-17 (#321).
                tail = "".join(line for line in self._stderr
                               if not line.lstrip().startswith("strict mode:"))[-400:].strip()
                reply.error = reply.error or f"the claude session ended{': ' + tail if tail else ''}"
                self.proc = None
                break
            if kind == "assistant":
                self._take_assistant(event, reply)
            elif kind == "user":
                self._take_tool_results(event, reply)
            elif kind == "control_response":
                continue
            elif kind == "result":
                self._take_result(event, reply)
                break
        reply.elapsed_s = time.monotonic() - start
        if reply.timed_out:
            reply.structured = None
        self.total_cost_usd += reply.cost_usd
        self.spend.add(reply.cost_usd, f"session:{self.model}")
        return reply

    def _take_assistant(self, event: dict, reply: Reply) -> None:
        message = event.get("message") or {}
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                name = str(block.get("name") or "")
                args = block.get("input") if isinstance(block.get("input"), dict) else {}
                reply.tool_calls.append((name, args))
                if name == "Read" and args.get("file_path"):
                    # counted as read only once its tool_result comes back without an error
                    self._pending_reads[str(block.get("id") or "")] = str(args["file_path"])
            elif block.get("type") == "text" and block.get("text"):
                reply.text = str(block["text"])
        # Each model call's own input is the context size; the result's usage sums every call.
        tokens = _usage_tokens(message.get("usage"))
        if tokens:
            self._last_call_tokens = tokens

    def _take_tool_results(self, event: dict, reply: Reply) -> None:
        content = (event.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                body = block.get("content")
                if isinstance(body, list):
                    body = " ".join(str(b.get("text") or "") for b in body if isinstance(b, dict))
                failed = bool(block.get("is_error"))
                reply.tool_results.append((failed, str(body or "")[:300]))
                path = self._pending_reads.pop(str(block.get("tool_use_id") or ""), None)
                if path is not None and not failed:
                    reply.files_read.append(path)

    def _take_result(self, event: dict, reply: Reply) -> None:
        reply.turns = int(event.get("num_turns") or 0)
        # The CLI reports the session's running total: this turn's cost is the difference.
        total = float(event.get("total_cost_usd") or 0.0)
        reply.cost_usd = max(0.0, total - self._cost_seen)
        self._cost_seen = max(self._cost_seen, total)
        reply.denials = list(event.get("permission_denials") or [])
        # ``usage`` sums every model call of the turn; the context is the LAST call's input.
        usage = event.get("usage") or {}
        iterations = usage.get("iterations") if isinstance(usage, dict) else None
        last = _usage_tokens(iterations[-1]) if isinstance(iterations, list) and iterations else 0
        self.context_tokens = (last or self._last_call_tokens
                               or _usage_tokens(usage))
        reply.context_tokens = self.context_tokens
        if isinstance(usage, dict):
            reply.input_tokens = int(usage.get("input_tokens") or 0)
            reply.cache_read_tokens = int(usage.get("cache_read_input_tokens") or 0)
            reply.cache_write_tokens = int(usage.get("cache_creation_input_tokens") or 0)
            reply.output_tokens = int(usage.get("output_tokens") or 0)
        reply.model_id = getattr(self, "model_id", "")
        result = event.get("result")
        if isinstance(result, str) and result:
            reply.text = result
        subtype = str(event.get("subtype") or "")
        if event.get("is_error") or (subtype and subtype != "success"):
            reply.is_error = True
            errors = event.get("errors")
            # An API error comes as is_error with subtype "success": the reason is in ``result``
            # (rehearsal 6, 12-19: "chat turn failed: success" hid it).
            if errors:
                why = str(errors)
            elif subtype in ("", "success") and result:
                why = str(result)
            else:
                why = subtype or str(result or "")
            reply.error = why[:400]
        structured = event.get("structured_output")
        if isinstance(structured, dict):
            reply.structured = structured
        elif self.json_schema is not None and reply.text and not reply.timed_out:
            try:
                reply.structured = extract_json(reply.text)
            except ValueError:
                reply.structured = None
