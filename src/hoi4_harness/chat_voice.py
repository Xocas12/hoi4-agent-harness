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
    """One line as a player would send it: whitespace folded, a sentence it already said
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


# --- refrains (#350) ---------------------------------------------------------------------------
#
# On 12-18 GER ended almost every reply with the same refrain: "your side of the deal still
# stands", "your side of the deal still holds", "that deal still holds if you hold it", "that deal
# only works if you hold it". The person noticed. A line may not bring back a phrase of
# REPEAT_WORDS words or more from one of the sender's last REPEAT_LINES lines, nor a sentence that
# is the same as one of theirs but for a word or two. The responder sends such a line to the model
# once to say it another way, then drops the sentence that still repeats.
#
# A name or a date is not a refrain: "the Free City of Danzig" or "until 1939-09-01" may come
# back as often as the talk needs them, so a run of words that is mostly name or number is not
# counted.

#: The shortest phrase that counts as a repeat, in words.
REPEAT_WORDS = 5
#: How many of the sender's own latest lines a new line is checked against.
REPEAT_LINES = 5
#: A sentence with this share of an earlier one's words, in the same order (and at least
#: REPEAT_WORDS of them), is the earlier sentence said again with a word swapped.
NEAR_COPY = 0.7

_WORD = re.compile(r"[A-Za-z0-9'’]+")


def _words(sentence: str) -> list[str]:
    return [w.lower().replace("’", "'") for w in _WORD.findall(sentence or "")]


def _sentences(text: str) -> list[str]:
    return [p.strip() for p in _parts(" ".join((text or "").split())) if p.strip()]


def _names(*texts) -> set[str]:
    """The words that are names or numbers in ``texts``: any with a digit, and any written with a
    capital inside a sentence ("Danzig", "Free City"), not counting "I"."""
    out = set()
    for text in texts:
        for sentence in _sentences(text):
            raw = _WORD.findall(sentence)
            for i, w in enumerate(raw):
                low = w.lower().replace("’", "'")
                if any(c.isdigit() for c in w):
                    out.add(low)
                elif i and w[0].isupper() and low != "i" and not low.startswith("i'"):
                    out.add(low)
    return out


def _runs(words: list[str], names: set[str]):
    """The runs of REPEAT_WORDS words in ``words`` that count: fewer than two names or numbers."""
    for i in range(len(words) - REPEAT_WORDS + 1):
        run = tuple(words[i:i + REPEAT_WORDS])
        if sum(w in names for w in run) < 2:
            yield run


def _common(a: list[str], b: list[str]) -> int:
    """How many words ``a`` and ``b`` share in the same order (longest common subsequence)."""
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b):
            cur.append(prev[j] + 1 if x == y else max(prev[j + 1], cur[j]))
        prev = cur
    return prev[-1]


#: A shorter run counts too when it carries this many words that are not filler (rehearsal 6,
#: 12-19, to global: "...when their supplies are drying up" and two game months later "supplies
#: are drying up just like i said": a 4-word refrain).
SHORT_REPEAT_WORDS = 4
SHORT_REPEAT_CONTENT = 2
_FILLER = frozenset(
    "a an the and or but so to of in on at by for from with as is are was were be been being am "
    "it its it's this that these those there here they them their we us our i me my you your he "
    "she his her not no do does did have has had just up down out over off all any some more "
    "very really too also now then still yet if when while than like what who how why which "
    "i'm we're they're you're it's that's i'll we'll i've we've lol ngl yeah ok "
    # Idiom words (PR #401 review): "gonna take a while", "can't complain too much" are not refrains.
    "gonna going take takes while can't cant complain much honestly well bit lot got get thing "
    "things way".split())


def _short_runs(words: list[str], names: set[str]):
    """The runs of SHORT_REPEAT_WORDS words with SHORT_REPEAT_CONTENT words that are neither
    filler nor a name or a number."""
    for i in range(len(words) - SHORT_REPEAT_WORDS + 1):
        run = tuple(words[i:i + SHORT_REPEAT_WORDS])
        if sum(w not in _FILLER and w not in names for w in run) >= SHORT_REPEAT_CONTENT:
            yield run


def repeated_phrase(text: str, earlier, short: bool = True) -> str | None:
    """What ``text`` repeats from the lines in ``earlier`` (None when nothing): the first phrase of
    REPEAT_WORDS words one of them already used, or an earlier sentence it says again with a word
    or two swapped. ``short``: shorter refrains count too (``_short_runs``; own lines only)."""
    earlier = [line for line in earlier or () if line]
    if not earlier:
        return None
    names = _names(text, *earlier)
    seen: set[tuple[str, ...]] = set()
    before = []
    for line in earlier:
        for sentence in _sentences(line):
            words = _words(sentence)
            seen |= set(_runs(words, names)) | (set(_short_runs(words, names)) if short else set())
            before.append(words)
    for sentence in _sentences(text):
        words = _words(sentence)
        for run in (*_runs(words, names), *(_short_runs(words, names) if short else ())):
            if run in seen:
                return " ".join(run)
        for old in before:
            shared = _common(words, old)
            if shared >= REPEAT_WORDS and shared >= NEAR_COPY * min(len(words), len(old)) \
                    and shared - sum(w in names for w in set(words) & set(old)) >= REPEAT_WORDS:
                return " ".join(old)
    return None


def drop_repeats(text: str, earlier, short: bool = True) -> str:
    """``text`` without the sentences that repeat a phrase from ``earlier`` ("" when every
    sentence does)."""
    kept = [s for s in _sentences(text) if repeated_phrase(s, earlier, short) is None]
    return " ".join(kept)


# --- own lines that read as answers (rehearsal 6, 12-19) ------------------------------------------
#
# An own line (nobody asked) went to the person opening "yeah the balkans thing went sideways...",
# as if it answered something; a global line said "supplies are drying up just like i said". A
# player who speaks first says the thing, without a reply's opener and without quoting themself.

#: A reply's opener at the start of a line nobody asked for.
_OPENER = re.compile(r"^\s*(?:yeah|yep|yup|yea|nah|nope|true|fair enough|exactly|looks like it)"
                     r"\b[\s,.!…-]*", re.I)
#: Quoting oneself: "just like i said", "as i told you".
_SELF_QUOTE = re.compile(r"[,\s]*\b(?:just )?(?:like|as) i (?:said|told (?:you|ya|u|everyone)|"
                         r"called it|predicted)\b", re.I)


def reply_opener(text: str) -> str | None:
    """The reply's opener ``text`` starts with ("yeah", "nah", "true"), or None."""
    m = _OPENER.match(text or "")
    return m.group(0).strip(" ,.!…-") if m and m.group(0).strip(" ,.!…-") else None


def strip_opener(text: str) -> str:
    """``text`` without its reply's opener, its first letter kept as written."""
    m = _OPENER.match(text or "")
    return (text[m.end():] if m else text or "").strip()


def self_quote(text: str) -> str | None:
    """The words of ``text`` that quote the speaker ("just like i said"), or None."""
    m = _SELF_QUOTE.search(text or "")
    return m.group(0).strip(" ,") if m else None


def drop_self_quote(text: str) -> str:
    """``text`` without the words that quote the speaker."""
    return re.sub(r"\s+([.!?…])", r"\1", _SELF_QUOTE.sub("", text or "")).strip()


# --- a person's phrasing (rehearsal 7, 12-24) --------------------------------------------------------
#
# GER's replies read like a feed reader: "on my news" or "my news has" in most of them, "not that
# i've seen" opening four in a row, ISO dates ("ended back in december (1940-12-07)", "ending on
# 1941-09-15") and "you lot" to the one person. ``humanize`` rewrites what a player would never type;
# ``vary_opener`` swaps a stock hedge that one of the sender's last lines already opened with.

_MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august",
                "september", "october", "november", "december")
_ISO = re.compile(r"(?P<pre>\b(?:on|dated)\s+)?\(?\b(?P<y>1[89]\d\d)-(?P<m>\d\d)-(?P<d>\d\d)\b\)?")
_NEWS_WORDS = (
    (re.compile(r"\b(?:nothing|no\s+\w+(?:\s+\w+)?)\s+(?:on|in)\s+my\s+news\b", re.I), None),
    (re.compile(r"\bmy news (?:has|shows) me\b", re.I), "i've been"),
    (re.compile(r"\bmy news (only )?(?:has|shows|says)\b", re.I), r"i've \1seen"),
    (re.compile(r"\b(?:the )?only (\w+ )?thing (?:i've got |i have )?(?:on|in) my news is\b", re.I),
     r"only \1thing i've seen is"),
    (re.compile(r"(,?)\s*\b(?:on|in|from) my news\b(,?)", re.I),
     lambda m: "," if m.group(1) or m.group(2) else ""),
)
_MY_NEWS = re.compile(r"\s+(?:on|in)\s+my\s+news\b", re.I)
_YOU_LOT = re.compile(r"\byou lot\b", re.I)
#: A stock hedge a reply opens with.
STOCK_OPENER = re.compile(r"^\s*(?:not that i(?:'ve| have) seen|not that i can see|nothing (?:new )?that "
                          r"i(?:'ve| have) seen|nothing on my end|haven'?t seen (?:anything|that))\b"
                          r"[\s,.;:!…-]*", re.I)
_OPENERS = ("nope", "no", "don't think so", "haven't seen it", "nah")


def _when(y: str, m: str, d: str, today: str | None) -> str:
    try:
        month, day = _MONTH_NAMES[int(m) - 1], int(d)
    except (ValueError, IndexError):
        return f"{y}-{m}-{d}"
    part = "early" if day <= 10 else "mid" if day <= 20 else "late"
    year = f" {y}" if today and str(today)[:4] != y else ""
    return f"{part} {month}{year}"


def human_dates(text: str, today: str | None = None) -> str:
    """ISO dates as a player says them: "early december", "mid september 1940". A date in
    brackets right after its month ("back in december (1940-12-07)") is dropped."""
    def one(m: re.Match) -> str:
        whole = m.group(0)
        month = _MONTH_NAMES[int(m["m"]) - 1] if 1 <= int(m["m"]) <= 12 else ""
        if whole.lstrip().startswith("(") or whole.rstrip().endswith(")"):
            before = text[max(0, m.start() - 30):m.start()].lower()
            if month and month in before:
                return ""
        return _when(m["y"], m["m"], m["d"], today)

    out = _ISO.sub(one, text or "")
    return re.sub(r"\s+([.,;!?])", r"\1", re.sub(r"  +", " ", out)).strip()


def humanize(text: str, today: str | None = None, to_one: bool = True) -> str:
    """``text`` without what a player would not type in chat: ISO dates, "on my news", and "you
    lot" to one reader (``to_one``)."""
    out = human_dates(text, today)
    for pattern, repl in _NEWS_WORDS:
        if repl is None:
            out = pattern.sub(lambda m: _MY_NEWS.sub("", m.group(0)), out)
        else:
            out = pattern.sub(repl, out)
    if to_one:
        out = _YOU_LOT.sub("you", out)
    out = re.sub(r"\s+([.,;!?])", r"\1", re.sub(r"\s{2,}", " ", out)).strip()
    out = re.sub(r"^[,;]\s*", "", out)
    return out


def vary_opener(text: str, recent) -> str:
    """``text`` with its stock hedge opener ("not that i've seen") swapped when one of ``recent``
    (the sender's last lines) opened with one too."""
    m = STOCK_OPENER.match(text or "")
    if not m or not any(STOCK_OPENER.match(r or "") for r in list(recent or ())[-4:]):
        return text
    rest = text[m.end():].strip()
    word = _OPENERS[len(list(recent or ())) % len(_OPENERS)]
    return f"{word}. {rest}" if rest else word
