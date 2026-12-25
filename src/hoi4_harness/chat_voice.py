"""A chat line tidied before it is sent (#338): whitespace folded, a sentence the line already
said dropped, cut at a sentence end to PLAYER_MAX_CHARS (chat.cut_text), so a line is never cut
inside a word and never says the same thing twice.

Until #467 this module also refused or rewrote lines for their tone (``bot_speak``: "an
assistant's register", "a holding line"; ``humanize``/``vary_opener``: a person's phrasing; the
refrain check, #350). The owner's direction of 2026-12-25 made the model the one in charge of
how it talks, so those went; what is still checked is truth (chat_facts.py) and the chat's
length.
"""

from __future__ import annotations

import re

from .chat import cut_text

#: A chat line is at most this long once tidied (the chat panel's line, not a memo).
PLAYER_MAX_CHARS = 600

#: A sentence ends at terminal punctuation followed by whitespace or the end of the line, so a
#: decimal ("1.5k planes") or an abbreviation ("U.S.") stays whole.
_SENTENCE = re.compile(r".+?(?:[.!?…]+[\"')\]]*(?=\s|$)|$)\s*")


#: A part that ends in one of these is not a sentence end: "Mr. Beck", "the U.S. will", "Gen.
#: Guderian" (#350: a sentence dropped at "U.S." left the line "The U.S.").
_ABBREV = re.compile(r"(?:\b(?:[A-Za-z]\.){1,3}|\b(?:mr|mrs|ms|dr|st|gen|adm|col|lt|sgt|capt|"
                     r"maj|cpt|fm|vs|etc|approx|jr|sr|inc|ltd|e\.g|i\.e)\.)[\"')\]]*\s*$", re.I)


def _parts(text: str) -> list[str]:
    """``text`` split into sentences, each with its trailing space; an abbreviation does not end
    one."""
    parts: list[str] = []
    for part in _SENTENCE.findall(text):
        if parts and _ABBREV.search(parts[-1]):
            parts[-1] += part
        else:
            parts.append(part)
    return parts


def _key(sentence: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", " ".join(sentence.lower().split()))


def tidy(text: str, limit: int = PLAYER_MAX_CHARS) -> str:
    """One chat line: whitespace folded, a sentence it already said
    dropped, at most ``limit`` characters cut at a sentence end (never inside a word)."""
    text = " ".join((text or "").split())
    if not text:
        return ""
    kept, seen, dropped = [], set(), False
    for part in _parts(text):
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


#: How many of the country's own latest lines the responder keeps in view (the honest fallback
#: line rotates on it).
REPEAT_LINES = 5
