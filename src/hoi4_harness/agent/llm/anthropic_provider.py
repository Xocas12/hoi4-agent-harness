"""Anthropic provider (Claude).

Notes that matter for cost on a long campaign:

* the system prompt and the tool block are marked cacheable, so the stable
  prefix is billed at cache-read rates from the second call onward -- keep
  volatile text (the situation brief) in the last user message, never in
  ``system``;
* adaptive thinking with an ``effort`` setting replaces the old fixed thinking
  budget; ``low`` is usually right for routine turns and ``high`` for war;
* streaming is used unconditionally so a large ``max_tokens`` cannot trip an
  HTTP timeout;
* model, effort and thinking can be set per call (``complete(..., model=, effort=,
  thinking=)``, or ``settings(...)`` around calls made by code that does not pass them): a chat
  reply wants a small model at low effort, a plan revision a large one, on one client;
* a tool result may be a list of blocks (text and images), passed through as the
  ``tool_result`` content: an SDK tool can hand the model a map picture.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager

from ...actions.registry import ToolSpec
from .base import LLMClient, LLMResponse, Msg, ToolCall, Usage, normalise_stop

#: The API's server-side web search tool (no harness code runs it).
WEB_SEARCH_TOOL = "web_search_20250305"


def usage_from_wire(raw) -> Usage:
    """Anthropic's usage block -> Usage.

    Anthropic's ``input_tokens`` counts only the uncached remainder; cache reads
    and cache writes are reported beside it. All three are billed input, so all
    three are summed -- before this, cache writes were not counted at all and a
    run's input total was short by its entire cached prefix.
    """
    uncached = getattr(raw, "input_tokens", 0) or 0
    read = getattr(raw, "cache_read_input_tokens", 0) or 0
    written = getattr(raw, "cache_creation_input_tokens", 0) or 0
    return Usage(
        input_tokens=uncached + read + written,
        output_tokens=getattr(raw, "output_tokens", 0) or 0,
        cached_input_tokens=read,
        cache_write_input_tokens=written,
    )


def wire_tools(tools: list[ToolSpec] | None, cache_prefix: bool = True) -> list[dict]:
    """Tool specs -> Anthropic `tools`. The last entry carries the cache breakpoint."""
    if not tools:
        return []
    payload = [
        {"name": t.name, "description": t.description, "input_schema": t.parameters}
        for t in tools
    ]
    if cache_prefix:
        payload[-1] = {**payload[-1], "cache_control": {"type": "ephemeral"}}
    return payload


def wire_messages(messages: list[Msg]) -> list[dict]:
    """Neutral messages -> Anthropic `messages`.

    Tool results are `tool_result` blocks on a *user* message, and they come
    before any new user text so the model reads results then instructions.
    """
    wire: list[dict] = []
    for msg in messages:
        if msg.role == "assistant":
            # Thinking blocks go back first and unchanged: the API checks their
            # signatures against the tool_use they preceded.
            content: list[dict] = [dict(block) for block in msg.provider_blocks]
            if msg.text:
                content.append({"type": "text", "text": msg.text})
            for call in msg.tool_calls:
                content.append(
                    {"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments}
                )
            if content:
                wire.append({"role": "assistant", "content": content})
        else:
            content = [
                {
                    "type": "tool_result",
                    "tool_use_id": result.call_id,
                    # text, or a list of text/image blocks (an SDK tool returning a picture)
                    "content": (result.content if isinstance(result.content, str)
                                else [dict(block) for block in result.content]),
                    **({"is_error": True} if result.is_error else {}),
                }
                for result in msg.tool_results
            ]
            if msg.text:
                content.append({"type": "text", "text": msg.text})
            if content:
                wire.append({"role": "user", "content": content})
    return wire


class AnthropicClient(LLMClient):
    name = "anthropic"
    web_search_support = True
    #: Uses of the server-side web search a call may make; 0 is off (see ``prose``).
    web_search_uses = 0
    #: Adaptive thinking on (the default) or off, for calls that do not say (see ``settings``).
    thinking = True

    def __init__(
        self,
        model: str = "claude-opus-5",
        max_tokens: int = 16000,
        effort: str = "high",
        api_key: str | None = None,
        base_url: str | None = None,
        cache_prefix: bool = True,
        temperature: float | None = None,
    ):
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise RuntimeError("pip install 'hoi4-agent-harness[anthropic]'") from exc

        kwargs = {}
        if api_key or os.environ.get("ANTHROPIC_API_KEY"):
            kwargs["api_key"] = api_key or os.environ["ANTHROPIC_API_KEY"]
        if base_url:
            kwargs["base_url"] = base_url
        self.client = anthropic.Anthropic(**kwargs)
        self.model = model
        self.max_tokens = max_tokens
        self.effort = effort
        self.cache_prefix = cache_prefix

    @contextmanager
    def prose(self, web: bool = False, max_uses: int = 5) -> Iterator[None]:
        """The API's server-side web search tool, added to the calls inside the block."""
        before = self.web_search_uses
        self.web_search_uses = max_uses if web else 0
        try:
            yield
        finally:
            self.web_search_uses = before

    @contextmanager
    def settings(self, model: str | None = None, effort: str | None = None,
                 thinking: bool | None = None) -> Iterator[None]:
        """Inside the block: calls use this model, effort and thinking; restored after."""
        before = (self.model, self.effort, self.thinking)
        self.model = model or self.model
        self.effort = effort or self.effort
        self.thinking = self.thinking if thinking is None else thinking
        try:
            yield
        finally:
            self.model, self.effort, self.thinking = before

    def _tools(self, tools: list[ToolSpec] | None) -> list[dict]:
        wire = wire_tools(tools, self.cache_prefix)
        if self.web_search_uses:
            wire.append({"type": WEB_SEARCH_TOOL, "name": "web_search",
                         "max_uses": self.web_search_uses})
        return wire

    def _messages(self, messages: list[Msg]) -> list[dict]:
        return wire_messages(messages)

    def request(self, system, messages, tools=None, max_tokens=None, *, model: str | None = None,
                effort: str | None = None, thinking: bool | None = None) -> dict:
        """The keyword arguments of one ``messages.stream`` call (also what the tests check)."""
        system_blocks = [{"type": "text", "text": system}]
        if self.cache_prefix:
            system_blocks[0]["cache_control"] = {"type": "ephemeral"}
        kwargs = dict(
            model=model or self.model,
            max_tokens=max_tokens or self.max_tokens,
            system=system_blocks,
            messages=self._messages(messages),
            tools=self._tools(tools),
            output_config={"effort": effort or self.effort},
        )
        if (self.thinking if thinking is None else thinking):
            kwargs["thinking"] = {"type": "adaptive"}
        return kwargs

    def complete(self, system, messages, tools=None, max_tokens=None, *, model: str | None = None,
                 effort: str | None = None, thinking: bool | None = None) -> LLMResponse:
        kwargs = self.request(system, messages, tools, max_tokens, model=model, effort=effort,
                              thinking=thinking)
        with self.client.messages.stream(**kwargs) as stream:
            message = stream.get_final_message()

        text = "".join(b.text for b in message.content if b.type == "text")
        calls = [
            ToolCall(id=b.id, name=b.name, arguments=dict(b.input))
            for b in message.content
            if b.type == "tool_use"
        ]
        usage = usage_from_wire(message.usage)
        return LLMResponse(
            provider_blocks=_thinking_blocks(message.content),
            text=text,
            tool_calls=calls,
            stop_reason=normalise_stop(message.stop_reason),
            usage=usage,
            model=kwargs["model"],
            raw=message,
        )


def _thinking_blocks(content) -> list[dict]:
    """The reply's thinking blocks, as the wire dicts to send them back with."""
    blocks: list[dict] = []
    for block in content:
        if block.type == "thinking":
            blocks.append({"type": "thinking", "thinking": block.thinking,
                           "signature": block.signature})
        elif block.type == "redacted_thinking":
            blocks.append({"type": "redacted_thinking", "data": block.data})
    return blocks
