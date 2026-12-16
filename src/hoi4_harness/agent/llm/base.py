"""Provider-neutral LLM types.

The harness speaks this dialect and nothing else. Each provider module maps it
onto a vendor wire format, which keeps two things true: swapping models is a
config change, and a local model behind an OpenAI-compatible endpoint is a
first-class citizen rather than an afterthought.
"""

from __future__ import annotations

import abc
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from ...actions.registry import ToolSpec


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ToolResult:
    """A tool's answer. ``content`` is text, or a list of provider blocks (``{"type": "text",
    ...}``, ``{"type": "image", "source": ...}``) when the result carries a picture; ``text``
    flattens it for providers that take text only."""

    call_id: str
    content: str | list[dict]
    is_error: bool = False
    name: str = ""

    @property
    def text(self) -> str:
        if isinstance(self.content, str):
            return self.content
        parts = []
        for block in self.content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
            elif isinstance(block, dict):
                parts.append(f"[{block.get('type', 'block')}]")
        return "\n".join(parts)


@dataclass
class Msg:
    """One turn in the conversation.

    ``tool_results`` ride on a user-role message; providers that model tool
    results as their own role (OpenAI, Gemini) expand them at send time.
    """

    role: str                       # user | assistant
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[ToolResult] = field(default_factory=list)
    #: Provider-native blocks an assistant turn must be sent back with,
    #: unchanged -- Anthropic's signed thinking blocks before a tool_use. The
    #: harness never reads them; only the provider that produced them does.
    provider_blocks: list[dict] = field(default_factory=list)


@dataclass
class Usage:
    """Token counts for one call, in one meaning across every provider.

    Vendors disagree about what their own fields mean, so each provider maps
    onto this and the budget never has to know which one it is pricing:

    * ``input_tokens`` -- **every** input token the call billed: uncached,
      read from cache, and written to cache. (Anthropic reports these three
      separately; OpenAI and Gemini fold cache reads into their prompt count.)
    * ``cached_input_tokens`` -- the part of ``input_tokens`` read from cache.
    * ``cache_write_input_tokens`` -- the part written to cache, which Anthropic
      bills *above* the input rate. Zero where a provider caches implicitly.
    * ``output_tokens`` -- every output token billed, reasoning included.
      (Gemini reports thinking tokens apart from the answer; they bill as output.)
    """

    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_input_tokens: int = 0

    @property
    def uncached_input_tokens(self) -> int:
        return max(0, self.input_tokens - self.cached_input_tokens - self.cache_write_input_tokens)

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cached_input_tokens + other.cached_input_tokens,
            self.cache_write_input_tokens + other.cache_write_input_tokens,
        )


STOP_REASONS = ("end_turn", "tool_use", "max_tokens", "refusal", "error")

#: What each vendor calls the same four endings. A reason nobody mapped is kept as the vendor
#: wrote it (lower-cased), so a new one is visible in the transcript rather than hidden.
_STOP_WORDS = {
    "end_turn": "end_turn", "stop": "end_turn", "stop_sequence": "end_turn",
    "tool_use": "tool_use", "tool_calls": "tool_use", "function_call": "tool_use",
    "max_tokens": "max_tokens", "length": "max_tokens",
    "refusal": "refusal", "content_filter": "refusal", "safety": "refusal",
    "prohibited_content": "refusal", "blocklist": "refusal", "spii": "refusal",
    "recitation": "refusal", "error": "error",
}


def normalise_stop(raw: object, *, calls: bool = False) -> str:
    """The neutral stop reason for a vendor's finish reason. A tool call always wins."""
    if calls:
        return "tool_use"
    word = str(getattr(raw, "name", raw) or "").strip().lower()
    return _STOP_WORDS.get(word, word or "end_turn")


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str = "end_turn"   # end_turn | tool_use | max_tokens | refusal | error
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    raw: Any = field(default=None, repr=False)
    provider_blocks: list[dict] = field(default_factory=list, repr=False)

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)


class LLMClient(abc.ABC):
    """What the agent loop needs from a model. Nothing more."""

    name: str = "llm"
    model: str = ""
    #: The provider enforces a tool's JSON Schema at decode time (structured
    #: outputs), so a malformed call cannot be produced in the first place.
    #: Defaulting False on purpose: a wrong True sends a field the endpoint may
    #: reject and fail every call on. It never changes what the harness does
    #: with the calls it gets back -- validate.py runs either way.
    supports_strict_tools: bool = False
    #: The provider has a web search of its own the briefing agent may switch on (#165). False
    #: for the scripted and mailbox clients, which never search.
    web_search_support: bool = False

    @contextmanager
    def prose(self, web: bool = False) -> Iterator[None]:
        """For the calls inside the block: plain text back rather than a tool-call envelope,
        and the provider's web search when ``web`` and supported. Restores the client after,
        so a briefing on the player's own client leaves its play untouched."""
        yield

    @abc.abstractmethod
    def complete(
        self,
        system: str,
        messages: list[Msg],
        tools: list[ToolSpec] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse: ...

    def close(self) -> None:
        """Release clients/sessions. Default: nothing to do."""
