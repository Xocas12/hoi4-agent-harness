"""A cheap check of a chat line's world claims against what the turn was shown.

Rehearsal 3 (12-18) chat id 24: GER told the person "soviets have been grabbing the baltic
states". Nothing in the log said so: the timeline's only SOV control lines are the Polish
partition. Rehearsal 2 made the same claim ("started annexing the baltics too"). The prompt rule
of #372 ("say only what this shows, or hedge") did not stop it, and nothing checked a reply
before it went out.

``unsupported(text, facts, me)`` finds the sentences of a line that pair a country (a name, an
adjective or a tag: "soviets", "the baltics", "britain") with an event verb (annex, grab, join,
declare, fall, capitulate) and names the countries for which ``facts`` (the State of the war,
its "Lately elsewhere" line, the situation and the news the turn showed) has no line about such
an event. A question, a hedge ("heard", "maybe"), a negation or a prediction ("will", "if") is
not a claim. The responder sends such a line back once to hedge or drop the claim;
``drop_unsupported`` cuts what still makes one from the second answer, and ``hedge`` softens a
line that would be left with nothing.

It is a filter, not a fact checker: a claim worded with no listed verb passes, and so does any
claim about a country that a fitting line of ``facts`` names.
"""

from __future__ import annotations

import re

#: Country names and adjectives a player types, by tag. "the baltics" stands for three.
NAMES: dict[str, tuple[str, ...]] = {
    "SOV": ("soviet", "soviets", "soviet union", "ussr", "russia", "russian", "russians", "stalin"),
    "ENG": ("britain", "british", "brits", "uk", "england", "english", "great britain"),
    "FRA": ("france", "french"),
    "GER": ("germany", "german", "germans"),
    "ITA": ("italy", "italian", "italians", "mussolini"),
    "JAP": ("japan", "japanese"),
    "USA": ("usa", "america", "american", "americans", "u.s.", "united states"),
    "POL": ("poland", "polish", "poles"),
    "ROM": ("romania", "romanian", "romanians", "rumania"),
    "HUN": ("hungary", "hungarian", "hungarians"),
    "BUL": ("bulgaria", "bulgarian", "bulgarians"),
    "YUG": ("yugoslavia", "yugoslav", "yugoslavs", "yugoslavian"),
    "GRE": ("greece", "greek", "greeks"),
    "TUR": ("turkey", "turks", "turkish"),
    "SPR": ("spain", "spanish"),
    "POR": ("portugal", "portuguese"),
    "SWE": ("sweden", "swedish", "swedes"),
    "NOR": ("norway", "norwegian", "norwegians"),
    "DEN": ("denmark", "danish", "danes"),
    "FIN": ("finland", "finnish", "finns"),
    "HOL": ("netherlands", "holland", "dutch"),
    "BEL": ("belgium", "belgian", "belgians"),
    "LUX": ("luxembourg", "luxemburg"),
    "CZE": ("czechoslovakia", "czechs", "czech"),
    "AUS": ("austria", "austrian", "austrians"),
    "SWI": ("switzerland", "swiss"),
    "EST": ("estonia", "estonian", "estonians"),
    "LAT": ("latvia", "latvian", "latvians"),
    "LIT": ("lithuania", "lithuanian", "lithuanians"),
    "CHI": ("china", "chinese"),
    "CAN": ("canada", "canadian", "canadians"),
    "AST": ("australia", "australian", "australians"),
    "ALB": ("albania", "albanian", "albanians"),
    "IRE": ("ireland",),
}
#: Names that stand for several countries: a claim about them needs a line about any one.
GROUPS: dict[str, tuple[str, ...]] = {
    "the baltics": ("EST", "LAT", "LIT"),
    "baltic states": ("EST", "LAT", "LIT"),
    "baltic": ("EST", "LAT", "LIT"),
    "baltics": ("EST", "LAT", "LIT"),
    "benelux": ("HOL", "BEL", "LUX"),
    "low countries": ("HOL", "BEL", "LUX"),
    "lowlands": ("HOL", "BEL", "LUX"),
    "scandinavia": ("NOR", "SWE", "DEN"),
}

#: The claim kinds: the verbs that make one, and the words a line of the facts must carry, beside
#: the country, to back it.
KINDS: dict[str, tuple[str, str]] = {
    "fall": (r"fallen|falling|fell|capitulated|capitulating|surrendered|surrendering|went down|"
             r"gone down|folded|collapsed|knocked out",
             r"capitulat|surrender|annex|subject|\bfell\b|fallen"),
    "annex": (r"annexed|annexing|grabbed|grabbing|swallowed|swallowing|gobbled|gobbling|took over|"
              r"taken over|taking over|absorbed|absorbing|puppeted|occupied|occupying",
              r"annex|subject|\btook\b|taken|\blost\b|handed|capitulat|control|puppet"),
    "war": (r"declared|declaring|joined|joining|jumped in|jumping in|entered the war|"
            r"came in on|got in on",
            r"\bwar\b|since|declar|join|entered|fighting|faction"),
}
_VERBS = {kind: re.compile(rf"\b(?:{verbs})\b", re.I) for kind, (verbs, _b) in KINDS.items()}
#: A line backs a claim with its own words too: the person's "france folded" backs "france folded".
_BACKS = {kind: re.compile(rf"{backs}|\b(?:{verbs})\b", re.I) for kind, (verbs, backs) in KINDS.items()}

#: A sentence with one of these is a question, a hedge, a negation or a prediction, not a claim
#: of a fact: "if britain joins", "i heard romania joined", "nobody has annexed anyone",
#: "poland will fall".
_NOT_A_CLAIM = re.compile(
    r"\?\s*$|\b(?:if|unless|whether|will|won'?t|would|could|should|might|may|maybe|perhaps|"
    r"probably|likely|heard|hear|rumou?rs?|not sure|i think|i guess|i bet|seems|looks like|"
    r"apparently|supposedly|wonder|gonna|going to|about to|wants? to|plans? to|planning|not|"
    r"never|nobody|nothing|neither|nor)\b|n['’]t\b|\w['’]ll\b", re.I)

_SENTENCE = re.compile(r"[^.!?…]+(?:[.!?…]+|$)")
#: Where a sentence splits into clauses: ", ", "; ", " - ", " and ", " but ", " while ".
_CLAUSE = re.compile(r"(\s*[,;:]\s+|\s+[-–—]\s+|\s+(?:and|but|while|so)\s+)", re.I)


def _pattern(name: str) -> re.Pattern:
    return re.compile(rf"(?<![\w.]){re.escape(name)}(?![\w])", re.I)


_MENTIONS: list[tuple[re.Pattern, tuple[str, ...], str]] = sorted(
    [(_pattern(n), (tag,), n) for tag, names in NAMES.items() for n in names]
    + [(_pattern(n), tags, n) for n, tags in GROUPS.items()],
    key=lambda item: -len(item[2]))


def mentions(text: str) -> list[tuple[str, tuple[str, ...]]]:
    """(the words as written, the tags they stand for) for each country named in ``text``, longest
    name first so "soviet union" is one mention; a bare tag in capitals counts too."""
    out: list[tuple[str, tuple[str, ...]]] = []
    taken: list[tuple[int, int]] = []
    for pattern, tags, _name in _MENTIONS:
        for m in pattern.finditer(text or ""):
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            out.append((m.group(0), tags))
    for m in re.finditer(r"\b([A-Z]{3})\b", text or ""):
        if m.group(1) in NAMES and not any(a < m.end() and m.start() < b for a, b in taken):
            out.append((m.group(1), (m.group(1),)))
    return out


def _segments(line: str) -> list[str]:
    """The events of one facts line: the news, "Lately elsewhere" and the war groups put several
    on one line, joined by "; ". Each part keeps the line's label (the words before its first
    ": "), so "- Capitulated elsewhere: POL ..." still says what its list is."""
    parts = [p for p in line.split(";") if p.strip()]
    if len(parts) < 2:
        return [line]
    label = parts[0].split(": ", 1)[0] + ": " if ": " in parts[0] else ""
    return [parts[0]] + [label + p.strip() for p in parts[1:]]


def _backed(tag: str, kind: str, facts_lines: list[str]) -> bool:
    """Some one event of ``facts_lines`` names ``tag`` and carries a word that backs ``kind``. An
    event, not a line: on one news line "GER declared war on FRA; POL capitulated" backs no fall
    of France (12-18 review of #387)."""
    words = [re.compile(rf"\b{tag}\b")] + [_pattern(n) for n in NAMES.get(tag, ())]
    back = _BACKS[kind]
    # "ITA annexed ALB" says Albania fell, not Italy: the taker of an annexation did not fall.
    taker = re.compile(rf"(?:\b{tag}\b|{'|'.join(re.escape(n) for n in NAMES.get(tag, ()))})"
                       r"\s+(?:annex|puppet|took|subjugat)", re.I)
    return any(back.search(seg) and any(w.search(seg) for w in words)
               and not (kind == "fall" and taker.search(seg))
               for line in facts_lines for seg in _segments(line))


#: Words that make us the one who acted: "we swallowed czechoslovakia", "annexed by us".
_US = re.compile(r"\b(?:we|we'?ve|we'?re|we'?d|i|i'?ve|i'?m|us|our|ours|my|me)\b", re.I)


def _ours(clause: str, start: int, end: int, me: str) -> bool:
    """The event verb at ``start``:``end`` of ``clause`` is our own deed: we (or our country by
    name) are named before the verb, or after it as the agent ("annexed by us"). A country named
    beside it is then the object, and our own deeds are not rumours to check."""
    mine = [re.compile(rf"\b{me}\b")] + [_pattern(n) for n in NAMES.get(me, ())]

    def us(text: str) -> bool:
        return bool(_US.search(text)) or any(w.search(text) for w in mine)

    agent = re.match(r"\s+by\s+(?:the\s+)?(\S+)", clause[end:], re.I)
    return us(clause[:start]) or bool(agent and us(agent.group(1)))


def _clause_claims(clause: str, facts_lines: list[str], me: str) -> list[tuple[str, str]]:
    """(the country as written, the claim kind) for each unbacked claim of one clause: a country
    named in the clause paired with an event verb in the same clause, unless an annexation or a
    declaration is our own deed (``_ours``). A fall is checked whoever caused it: the State of the
    war lists every capitulation, ours included, for good."""
    kinds = []
    for kind, verb in _VERBS.items():
        m = verb.search(clause)
        if m and not (kind != "fall" and _ours(clause, m.start(), m.end(), me)):
            kinds.append(kind)
    if not kinds:
        return []
    out = []
    for words, tags in mentions(clause):
        tags = tuple(t for t in tags if t != me)
        if not tags:
            continue
        for kind in kinds:
            if not any(_backed(t, kind, facts_lines) for t in tags):
                out.append((words, kind))
                break
    return out


def _clauses(sentence: str) -> tuple[list[str], list[str]]:
    parts = _CLAUSE.split(sentence)
    return parts[0::2], parts[1::2]


def _claims(sentence: str, facts_lines: list[str], me: str) -> list[tuple[str, str]]:
    """The unbacked claims of one sentence, clause by clause; none when the sentence is a
    question, a hedge, a negation or a prediction."""
    if _NOT_A_CLAIM.search(sentence):
        return []
    out = []
    for clause in _clauses(sentence)[0]:
        out += [c for c in _clause_claims(clause, facts_lines, me) if c not in out]
    return out


def _sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE.findall(text or "") if s.strip()]


def asserted(text: str) -> str:
    """The sentences of ``text`` that state something: without its questions, hedges, negations
    and predictions. What another player asked or denied backs no claim ("did the soviets annex
    latvia?" is no evidence that they did)."""
    return " ".join(s.strip() for s in _sentences(text) if not _NOT_A_CLAIM.search(s))


def unsupported(text: str, facts: str, me: str) -> list[tuple[str, str]]:
    """The unbacked claims of ``text``: (the country as written, the kind: fall, annex or war).
    [] when every claim it makes has a line in ``facts``."""
    lines = (facts or "").splitlines()
    out: list[tuple[str, str]] = []
    for sentence in _sentences(text):
        for claim in _claims(sentence, lines, me.upper()):
            if claim not in out:
                out.append(claim)
    return out


def note(claims: list[tuple[str, str]]) -> str:
    """The send-back reason for a line with these unbacked claims."""
    what = {"fall": "fell or capitulated", "annex": "annexed or grabbed something",
            "war": "joined a war or declared one"}
    said = "; ".join(f'"{w}" {what[k]}' for w, k in claims[:3])
    return (f"you said {said}, but nothing you were shown (the State of the war, its Lately "
            "elsewhere line, the news) says that happened in this game: hedge it as something you "
            "haven't seen or heard for sure, or drop it")


def drop_unsupported(text: str, facts: str, me: str) -> str:
    """``text`` without the clauses that make an unbacked claim. '' when nothing is left."""
    lines = (facts or "").splitlines()
    me = me.upper()
    kept = []
    for sentence in _sentences(text):
        if not _claims(sentence, lines, me):
            kept.append(sentence.strip())
            continue
        clauses, seps = _clauses(sentence)
        out = ""
        for i, clause in enumerate(clauses):
            if _clause_claims(clause, lines, me):
                continue
            out += (seps[i - 1] if out and i else "") + clause
        out = out.strip(" ,;:-–—")
        end = sentence.rstrip()[-1:]
        if out and out[-1] not in ".!?…" and end in ".!?…":
            out += end
        if re.search(r"\w", out):
            kept.append(out)
    return " ".join(kept).strip()


def hedge(text: str) -> str:
    """``text`` as something heard, not seen: the claim stays, marked as a rumour."""
    text = (text or "").strip()
    if not text:
        return text
    return "not sure but i heard " + text[0].lower() + text[1:]
