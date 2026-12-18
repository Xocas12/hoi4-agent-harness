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
    # Anchored to the stub itself: "britain will stand by you? sure lol", "one moment you want
    # peace, the next you mobilize" and "i need to check with italy first" are a player's words.
    (r"\b(give me a (moment|sec(ond)?|minute)|(i'?m|i am) looking into it|"
     r"will (get back to you|answer (you )?properly)|bear with me|let me get back|"
     r"in a (moment|sec(ond)?|minute|bit)\b.*\b(numbers|answer|details))\b|"
     r"(^|[.!?…]\s*)(please )?(one moment|stand ?by)\s*([.!…,]|$)|"
     r"\b(let me (check|look)|i (need|have) to check)( (into|at|on))?"
     r"(\s+(that|it|this|my|the|our)\b|\s*([.!…,]|$))",
     "a holding line: answer now or say nothing"),
    (r"\brule [a-z0-9]*_[a-z0-9_]+\s*:", "a rule id from your plan"),
    (r"\b(set_front_order|set_ai_directive|add_rule|drop_rule|check_order|steer_[a-z_]+|"
     r"diplomacy_act|change_law|[a-z]+_[a-z_]+\s*\{)", "an order or tool name"),
    (r"\b(goes into the plan|next launch|live channel|the harness|planning turn|plan in force|"
     r"cells in the game'?s memory|my (working )?folder|INDEX\.md|\.md\b)",
     "the harness's own words"),
    (r"\b(as an ai|language model|i'?m (an ai|a bot|claude)|i cannot (help|assist) with)\b",
     "an assistant's words: you are a player"),
    (r"\b(i hope this (message )?finds you|great question|i'?d be happy to|"
     r"feel free to (ask|reach out|let me know|contact)|"
     r"let me know if (you have|there'?s) any)\b", "an assistant's register"),
)
_COMPILED = tuple((re.compile(p, re.I), why) for p, why in _SIGNS)


def bot_speak(text: str) -> str | None:
    """Why ``text`` does not read like a player's chat line (None when it does)."""
    for pattern, why in _COMPILED:
        if pattern.search(text or ""):
            return why
    return None


#: A sentence ends at terminal punctuation followed by whitespace or the end of the line, so a
#: decimal ("1.5k planes") or an abbreviation ("U.S.") stays whole.
_SENTENCE = re.compile(r".+?(?:[.!?…]+[\"')\]]*(?=\s|$)|$)\s*")


def _key(sentence: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", " ".join(sentence.lower().split()))


def tidy(text: str, limit: int = PLAYER_MAX_CHARS) -> str:
    """One line as a player would send it: whitespace folded, a sentence it already said
    dropped, at most ``limit`` characters cut at a sentence end (never inside a word)."""
    text = " ".join((text or "").split())
    if not text:
        return ""
    kept, seen, dropped = [], set(), False
    for part in _SENTENCE.findall(text):
        key = _key(part)
        if key and key in seen:
            dropped = True
            continue
        if key:
            seen.add(key)
        kept.append(part.strip())
    if dropped:                     # otherwise the line goes out as written ("?" included)
        text = " ".join(p for p in kept if p)
    return cut_text(text, limit)


# --- refrains (#350) ---------------------------------------------------------------------------
#
# On 12-18 GER ended almost every reply with the same refrain: "your side of the deal still
# stands", "your side of the deal still holds", "that deal still holds if you hold it". The person
# noticed ("you keep saying 'that deal only works if you hold it'"). A phrase of REPEAT_WORDS words
# or more from one of the sender's last REPEAT_LINES lines may not come back: the responder sends
# such a line to the model once to say it another way, then drops the sentence that still repeats.

#: The shortest phrase that counts as a repeat, in words.
REPEAT_WORDS = 5
#: How many of the sender's own latest lines a new line is checked against.
REPEAT_LINES = 5


def _words(sentence: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", (sentence or "").lower().replace("’", "'"))


def _sentences(text: str) -> list[str]:
    return [p.strip() for p in _SENTENCE.findall(" ".join((text or "").split())) if p.strip()]


def _phrases(text: str, n: int = REPEAT_WORDS) -> set[tuple[str, ...]]:
    """Every run of ``n`` words inside one sentence of ``text``."""
    out = set()
    for sentence in _sentences(text):
        words = _words(sentence)
        out |= {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}
    return out


def repeated_phrase(text: str, earlier) -> str | None:
    """The first phrase of REPEAT_WORDS words in ``text`` that one of the lines in ``earlier``
    already used (None when there is none)."""
    seen = set()
    for line in earlier or ():
        seen |= _phrases(line)
    if not seen:
        return None
    for sentence in _sentences(text):
        words = _words(sentence)
        for i in range(len(words) - REPEAT_WORDS + 1):
            if tuple(words[i:i + REPEAT_WORDS]) in seen:
                return " ".join(words[i:i + REPEAT_WORDS])
    return None


def drop_repeats(text: str, earlier) -> str:
    """``text`` without the sentences that repeat a phrase from ``earlier`` ("" when every
    sentence does)."""
    kept = [s for s in _sentences(text) if repeated_phrase(s, earlier) is None]
    return " ".join(kept)
