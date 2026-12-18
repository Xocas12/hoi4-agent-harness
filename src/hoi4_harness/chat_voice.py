"""What a player's chat line may not look like (#338, #333).

On 12-18 a person played POL against an LLM GER in the chat, and the channel around a decent
model read like a bot: a holding stub before nearly every answer ("Give me a moment, I'm looking
into it..."), the harness's own status as chat ("Update on my orders: no change to the plan", a
2,000-character dump of "rule ger_poland_push: set_front_order goes into the plan..." repeated
eight times), and replies of 400 to 900 characters. A person in a multiplayer lobby writes none
of that.

``bot_speak(text)`` names the first sign of the harness or an assistant in a line (None when it
reads like a player); the responder refuses such a line and tells the model why, the same way the
chat policy refuses a repeat. ``tidy(text)`` drops a sentence the line already said and cuts a
long line at a sentence end (chat.cut_text), so a line is never cut inside a word and never says
the same thing twice. Status (what the plan job did, a slow turn) goes to the harness log, never
to the chat.
"""

from __future__ import annotations

import re

from .chat import cut_text

#: A line to another player is at most this long once tidied: a chat line, not a memo. The
#: 12-18 replies that read best were 150 to 400 characters.
PLAYER_MAX_CHARS = 600

#: (pattern, why) pairs: the harness's words, a holding stub, an assistant's register. Checked
#: case-insensitively on the whole line.
_SIGNS: tuple[tuple[str, str], ...] = (
    (r"\bupdate on my orders\b", "harness status (order updates go to the log, not the chat)"),
    (r"\b(give me a (moment|sec(ond)?|minute)|(i'?m|i am) looking into it|"
     r"will (get back to you|answer (you )?properly)|bear with me|one moment|stand ?by|"
     r"in a (moment|sec(ond)?|minute|bit)\b.*\b(numbers|answer|details)|"
     r"let me (check|look|get back)|i (need|have) to check)\b",
     "a holding line: answer now or say nothing"),
    (r"\brule [a-z0-9_]+\s*:", "a rule id from your plan"),
    (r"\b(set_front_order|set_ai_directive|add_rule|drop_rule|check_order|steer_[a-z_]+|"
     r"diplomacy_act|change_law|[a-z]+_[a-z_]+\s*\{)", "an order or tool name"),
    (r"\b(goes into the plan|next launch|live channel|the harness|planning turn|plan in force|"
     r"cells in the game'?s memory|my (working )?folder|INDEX\.md|\.md\b)",
     "the harness's own words"),
    (r"\b(as an ai|language model|i'?m (an ai|a bot|claude)|i cannot (help|assist) with)\b",
     "an assistant's words: you are a player"),
    (r"\b(i hope this (message )?finds you|great question|i'?d be happy to|feel free to|"
     r"let me know if (you have|there'?s) any)\b", "an assistant's register"),
)
_COMPILED = tuple((re.compile(p, re.I), why) for p, why in _SIGNS)


def bot_speak(text: str) -> str | None:
    """Why ``text`` does not read like a player's chat line (None when it does)."""
    for pattern, why in _COMPILED:
        if pattern.search(text or ""):
            return why
    return None


_SENTENCE = re.compile(r"[^.!?…]+(?:[.!?…]+[\"')\]]*|$)\s*")


def _key(sentence: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", " ".join(sentence.lower().split()))


def tidy(text: str, limit: int = PLAYER_MAX_CHARS) -> str:
    """One line as a player would send it: whitespace folded, a sentence it already said
    dropped, at most ``limit`` characters cut at a sentence end (never inside a word)."""
    text = " ".join((text or "").split())
    if not text:
        return ""
    kept, seen = [], set()
    for part in _SENTENCE.findall(text):
        key = _key(part)
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        kept.append(part.strip())
    return cut_text(" ".join(p for p in kept if p), limit)
