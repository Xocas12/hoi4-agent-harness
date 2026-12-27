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
an event. A question, a negation or a prediction ("will", "if") is not a claim; a hedge ("heard",
"maybe") still is, in our own line. The responder sends such a line back once to drop the claim;
``drop_unsupported`` cuts what still makes one from the second answer, and a line left with
nothing is not sent (the owner's rule: false information is never passed on, not as a rumour
either; the harness says it is not sure instead, responder.HONEST_UNSURE).

It is a filter, not a fact checker: a claim worded with no listed verb passes, and so does any
claim about a country that a fitting line of ``facts`` names.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from types import SimpleNamespace

from . import playset_countries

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
              r"taken over|taking over|absorbed|absorbing|puppeted|occupied|occupying|"
              # Rehearsal 6 (12-19): "we both carved it up", "they're taking their slice".
              r"carv\w* (?:\w+ )?up|partitioned|partitioning|split (?:it|them)(?: up)?|"
              r"(?:took|taking|take|takes|got|getting) (?:their|a|its|his) (?:slice|cut|share)",

              r"annex|subject|\btook\b|taken|\blost\b|handed|capitulat|control|puppet"),
    "war": (r"declared|declaring|joined|joining|jumped in|jumping in|entered the war|"
            r"came in on|got in on|"
            # Rehearsal 6 (12-19): "did the soviets just go into poland too?" - "yeah looks like it".
            r"invade[ds]?|invading|attack(?:ed|ing|s)?|go(?:ne|es)? into|went into|going into|"
            r"moved into|rolled into|marched into",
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
#: The hedges of _NOT_A_CLAIM. In what another player says they still back nothing (``asserted``,
#: ``premise``), but in our own line a hedged claim is still the claim passed on: the owner's
#: rule is that false information never goes out, not as a rumour either ("i heard the soviets
#: grabbed the baltics" is checked like "the soviets grabbed the baltics").
_HEDGE = re.compile(r"\b(?:heard|hear|rumou?rs?|not sure|i think|i guess|i bet|seems|looks like|"
                    r"apparently|supposedly|probably|likely|maybe|perhaps)\b", re.I)


_HEDGE_WORDS = (r"heard|hear|rumou?rs?|not sure|i think|i guess|i bet|seems|looks like|apparently|"
                r"supposedly|probably|likely|maybe|perhaps")
#: A hedge with the subject that says it ("i heard", "i'm not sure but"): taken out of our own
#: sentence before its claims are read, so "i heard the soviets annexed ..." reads as the claim.
_HEDGE_LEAD = re.compile(rf"(?:\b(?:i'?m|i am|i'?ve|i have|we'?ve|we|i|it|that|this)\s+)?"
                         rf"\b(?:{_HEDGE_WORDS})\b(?:\s+(?:but|that|like))?", re.I)


def _unhedged(sentence: str) -> str:
    return " ".join(_HEDGE_LEAD.sub(" ", sentence).split()) if _HEDGE.search(sentence) else sentence


def _own_not_a_claim(sentence: str) -> bool:
    """A sentence of our own line that states no fact: a question, a negation or a prediction.
    A hedge does not count (``_HEDGE``)."""
    return bool(_NOT_A_CLAIM.search(_HEDGE.sub(" ", sentence)))

_SENTENCE = re.compile(r"[^.!?…]+(?:[.!?…]+|$)")
#: Where a sentence splits into clauses: ", ", "; ", " - ", " and ", " but ", " while ".
_CLAUSE = re.compile(r"(\s*[,;:]\s+|\s+[-–—]\s+|\s+(?:and|but|while|so)\s+)", re.I)


def _clause_of(sentence: str, start: int, end: int) -> str:
    """The clause of ``sentence`` around ``start``:``end`` (cut at , ; and but so)."""
    cuts = [m.span() for m in _CLAUSE.finditer(sentence)]
    a = max((e for _s, e in cuts if e <= start), default=0)
    b = min((s for s, _e in cuts if s >= end), default=len(sentence))
    return sentence[a:b]


@lru_cache(maxsize=8192)
def _pattern(name: str) -> re.Pattern:
    return re.compile(rf"(?<![\w.]){re.escape(name)}(?![\w])", re.I)


_MENTIONS: list[tuple[re.Pattern, tuple[str, ...], str]] = sorted(
    [(_pattern(n), (tag,), n) for tag, names in NAMES.items() for n in names]
    + [(_pattern(n), tags, n) for n, tags in GROUPS.items()],
    key=lambda item: -len(item[2]))
#: NAMES as a table like a conversion's (playset_countries.Lexicon).
_VANILLA = SimpleNamespace(names=NAMES, tags=frozenset(NAMES))


def _table():
    """The words of the game this process plays: a conversion's own (#1161), else NAMES."""
    return playset_countries.lexicon() or _VANILLA


def _mentions(text: str):
    """_MENTIONS for that game (a conversion has hundreds: the ones whose words are in ``text``)."""
    words = playset_countries.lexicon()
    if words is None:
        return _MENTIONS
    if not hasattr(words, "mentions"):
        words.mentions = sorted(((_pattern(n), tags, n) for n, tags in
                                 {**words.groups, **words.words}.items()), key=lambda item: -len(item[2]))
    low = (text or "").lower()
    return [m for m in words.mentions if m[2] in low]


def _either(tag: str) -> str:
    """A pattern for the tag or any of its names."""
    return "|".join([rf"\b{tag}\b", *(re.escape(n) for n in _table().names.get(tag, ()))])


def mentions(text: str) -> list[tuple[str, tuple[str, ...]]]:
    """(the words as written, the tags they stand for) for each country named in ``text``, longest
    name first so "soviet union" is one mention; a bare tag in capitals counts too."""
    out: list[tuple[str, tuple[str, ...]]] = []
    taken: list[tuple[int, int]] = []
    for pattern, tags, _name in _mentions(text):
        for m in pattern.finditer(text or ""):
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            out.append((m.group(0), tags))
    for m in re.finditer(r"\b([A-Z]{3})\b", text or ""):
        if m.group(1) in _table().tags and not any(a < m.end() and m.start() < b for a, b in taken):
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
    words = [re.compile(rf"\b{tag}\b")] + [_pattern(n) for n in _table().names.get(tag, ())]
    back = _BACKS[kind]
    # "ITA annexed ALB" says Albania fell, not Italy: the taker of an annexation did not fall.
    taker = re.compile(rf"(?:{_either(tag)})"
                       r"\s+(?:annex|puppet|took|subjugat)", re.I)
    # "ENG has as a subject RAJ, CAN" says nothing fell, least of all the overlord: the world
    # lines print it for every country with subjects, and it backed "britain surrendered" (#692).
    overlord = re.compile(rf"(?:{_either(tag)})"
                          r"\s+(?:has|have|had|holds|keeps)\s+(?:as\s+)?(?:an?\s+)?subjects?\b", re.I)
    return any(back.search(seg) and any(w.search(seg) for w in words)
               and not (kind == "fall" and (taker.search(seg) or overlord.search(seg)))
               for line in facts_lines for seg in _segments(line))


#: Words that make us the one who acted: "we swallowed czechoslovakia", "annexed by us".
_US = re.compile(r"\b(?:we|we'?ve|we'?re|we'?d|i|i'?ve|i'?m|us|our|ours|my|me)\b", re.I)


def _ours(clause: str, start: int, end: int, me: str) -> bool:
    """The event verb at ``start``:``end`` of ``clause`` is our own deed: we (or our country by
    name) are named before the verb, or after it as the agent ("annexed by us"). A country named
    beside it is then the object, and our own deeds are not rumours to check."""
    mine = [re.compile(rf"\b{me}\b")] + [_pattern(n) for n in _table().names.get(me, ())]

    def us(text: str) -> bool:
        return bool(_US.search(text)) or any(w.search(text) for w in mine)

    agent = re.match(r"\s+by\s+(?:the\s+)?(\S+)", clause[end:], re.I)
    return us(clause[:start]) or bool(agent and us(agent.group(1)))


#: A clause that has another country start a war on us (rehearsal 5, 12-18: "greece just went to
#: war against us", "greece just dragged themselves into this mess", when Italy had declared on
#: Greece and GER came in on Italy's side). Only checked against our own declaration
#: (``_we_started``): GER joining Italy's war on Greece is logged like ENG joining Poland's
#: defence, so that line alone cannot say Greece did not start it.
_ON_US = re.compile(
    r"\b(?:went to war (?:against|with|on) (?:us|me)|declared (?:war )?on (?:us|me)|"
    r"attacked (?:us|me)|jumped (?:on|at) (?:us|me)|came (?:at|for) (?:us|me)|"
    r"dragged (?:themselves|itself|themself) in(?:to)?|started (?:a|the) war (?:on|with|against) "
    r"(?:us|me))\b", re.I)


def _we_started(tag: str, me: str, facts_lines: list[str]) -> bool:
    """Some event of ``facts_lines`` says we (``me``) declared war on ``tag``: our declaration's
    news line, or the State of the war's "you declared war on them" beside it. Only a declaration
    (kind 1) says who started a war: the kind 21 line ("GER and ENG at war (GER on the attacking
    side)", "your side is the attacker") names the sides, not who joined, and ENG joining POL's
    defence is logged as GER attacking ENG (#389 review), so "britain declared on us over poland"
    is not the war turned around. A line that does not say who started a war backs neither
    reading, and the check lets it be (the #387 guard's "war" kind still asks for a line about the
    war at all)."""
    words = [re.compile(rf"\b{tag}\b")] + [_pattern(n) for n in _table().names.get(tag, ())]
    direct = re.compile(rf"\b{me} declared war on {tag}\b")
    ours = re.compile(r"you declared war on them")
    return any(direct.search(seg) or (ours.search(seg) and any(w.search(seg) for w in words))
               for line in facts_lines for seg in _segments(line))


#: A join that names a faction: "finland joined the allies", "japan joined the axis".
_FACTION_WORD = re.compile(r"\b(?:allies|axis|comintern|faction|alliance)\b", re.I)


def _did(tag: str, role: str, facts_lines: list[str]) -> bool:
    """Some event of ``facts_lines`` has ``tag`` as the one who acted: named before "declar" for
    a declaration, before "join"/"entered" for a faction join. Not just named beside a war word:
    "Wars between other countries: SOV declared war on FIN" backs no "finland joined the allies"
    and "ITA declared war on GRE" no "greece declared war on italy" (review of #392)."""
    names = "|".join([rf"\b{tag}\b"] + [rf"(?<![\w.]){re.escape(n)}(?![\w])"
                                        for n in _table().names.get(tag, ())])
    verb = r"declar" if role == "declare" else r"(?:join|entered)"
    pattern = re.compile(rf"(?:{names})[^;]*?\b{verb}", re.I)
    return any(pattern.search(seg.split(": ", 1)[-1])
               for line in facts_lines for seg in _segments(line))


def _subject_claims(clause: str, facts_lines: list[str], me: str) -> list[tuple[str, str]]:
    """The countries a clause says declared war on another country, or joined a faction, that no
    event shows doing it (``_did``). A declaration on us is the older checks' (``_ON_US`` and the
    "war" kind): ENG joining POL's defence is logged as a war, not as who declared (#389)."""
    m = _VERBS["war"].search(clause)
    if not m or _ours(clause, m.start(), m.end(), me):
        return []
    verb, after = m.group(0).lower(), clause[m.end():]
    if verb.startswith("declar"):
        mine = [re.compile(rf"\b{me}\b")] + [_pattern(n) for n in _table().names.get(me, ())]
        if _US.search(after) or any(w.search(after) for w in mine) or not any(
                b >= m.end() for _a, b, _t in _spans(clause)):
            return []
        role = "declare"
    elif verb.startswith("join") and _FACTION_WORD.search(after):
        role = "join"
    else:
        return []
    out = []
    for start, end, tags in sorted(_spans(clause)):
        others = tuple(t for t in tags if t != me)
        if end <= m.start() and others and not any(_did(t, role, facts_lines) for t in others):
            out.append((clause[start:end], "war"))
    return out


def _clause_claims(clause: str, facts_lines: list[str], me: str) -> list[tuple[str, str]]:
    """(the country as written, the claim kind) for each unbacked claim of one clause: a country
    named in the clause paired with an event verb in the same clause, unless an annexation or a
    declaration is our own deed (``_ours``). A fall is checked whoever caused it: the State of the
    war lists every capitulation, ours included, for good. A country said to have started a war
    on us (``_ON_US``) when a line shows our side started it is the war turned around (kind
    "on_us")."""
    if on_us := _ON_US.search(clause):
        # Only who the clause says started it, named before the verb: "britain and france declared
        # on us over poland" says nothing of who started the war with Poland (#389 review).
        out = [(clause[a:b], "on_us") for a, b, named in sorted(_spans(clause))
               if b <= on_us.start() and (others := [t for t in named if t != me])
               and any(_we_started(t, me, facts_lines) for t in others)]
        if out:
            return out
    if strict := _subject_claims(clause, facts_lines, me):
        return strict
    kinds = {}
    for kind, verb in _VERBS.items():
        m = verb.search(clause)
        if m and not (kind != "fall" and _ours(clause, m.start(), m.end(), me)):
            kinds[kind] = m
    if not kinds:
        return []
    spans = sorted(_spans(clause))
    fallen = None
    if "fall" in kinds:
        # A fall is its subject's: the country named last before the verb (#494: "soviets took
        # the eastern half after poland folded" said Poland fell, not the Soviets). With none
        # before it ("folded: poland"), every country named after it.
        before = [(a, b) for a, b, _t in spans if b <= kinds["fall"].start()]
        fallen = {before[-1]} if before else {(a, b) for a, b, _t in spans}
    out = []
    for a, b, tags in spans:
        tags = tuple(t for t in tags if t != me)
        if not tags:
            continue
        for kind in kinds:
            if kind == "fall" and (a, b) not in fallen:
                continue
            if not any(_backed(t, kind, facts_lines) for t in tags):
                out.append((clause[a:b], kind))
                break
    return out


def _clauses(sentence: str) -> tuple[list[str], list[str]]:
    parts = _CLAUSE.split(sentence)
    return parts[0::2], parts[1::2]


#: Two other countries fighting each other (rehearsal 7, 12-24): "they've already taken four states
#: off italy" (they: Bulgaria, named earlier in the sentence) and "bulgaria's been fighting italy",
#: when ITA had handed BUL four of BUL's own states and the two were never at war.
_PAIR = re.compile(
    r"\b(?:fight(?:ing|s)?|fought|at war with|(?:been )?in it against|went to war with|"
    # "off", not "from": "hungary got a chunk of land from romania" is how a handover is told.
    r"(?:took|taken|taking|take|takes|grabbed|grabbing)\s+(?:\w+\s+){0,3}?"
    r"(?:states?|land|territory|provinces?|bits?|chunks?|pieces?)\s+off(?:\s+of)?)\s+",
    re.I)
#: What makes "fighting" a fight beside someone, not against them (rehearsal 9, 1940-10-05: "our
#: Italian and Balkan partners are fighting alongside us, and Hungary joined the Axis" was read as
#: Italy fighting Hungary).
_PAIR_BESIDE = re.compile(r"^(?:\s*(?:alongside|beside|next to|together|with us|with me|"
                          r"on (?:our|my|the same|"
                          r"their|its) side|for (?:us|me))\b)", re.I)
#: Between the verb and the country it is said of: nothing that ends the clause (", and Hungary
#: joined": Hungary is the next clause's subject, not the one fought).
_PAIR_GAP = re.compile(r"[,;:.!?]|\s[-–—]\s|\b(?:and|but|while|us|me|we|i)\b", re.I)
#: A facts event that backs a war between two countries: it names both and says war, not a handover.
_PAIR_BACK = re.compile(r"\bwar\b|declar|fighting|\btook\b|attack|capitulated to", re.I)
_PAIR_NOT = re.compile(r"handed|not at war|same side|transfer", re.I)


def _pair_backed(a: str, b: str, facts_lines: list[str]) -> bool:
    return any(_PAIR_BACK.search(seg) and not _PAIR_NOT.search(seg) and _named(a, seg) and _named(b, seg)
               for line in facts_lines for seg in _segments(line))


def _named(tag: str, text: str) -> bool:
    return bool(re.search(rf"\b{tag}\b", text)) or any(
        _pattern(n).search(text) for n in _table().names.get(tag, ()))


def _pair_contrary(a: str, b: str, facts_lines: list[str]) -> bool:
    """``facts_lines`` show ``a`` and ``b`` not at war: an event naming both says a handover or
    one side, both are listed as fighting our enemies, or both joined our faction. Without such a
    line a war between them is not checked: one the log never declared (JAP and CHI) is real
    (PR #411 review: "britain is at war with italy in africa" was sent back)."""
    for line in facts_lines:
        if line.lstrip("- ").startswith("Also fighting your enemies") and _named(a, line) and _named(b, line):
            return True
        if any(_PAIR_NOT.search(seg) and _named(a, seg) and _named(b, seg) for seg in _segments(line)):
            return True
    joined = [seg for line in facts_lines for seg in _segments(line) if "joined your faction" in seg]
    return any(_named(a, seg) for seg in joined) and any(_named(b, seg) for seg in joined)


def _pair_claims(sentence: str, facts_lines: list[str], me: str) -> list[tuple[str, str]]:
    """(the second country as written, "pair") for each "X fighting / took states off Y" of
    ``sentence`` between two other countries that ``facts_lines`` show not at war
    (``_pair_contrary``) and no event of them shows at war. X is
    the last country named before the verb in the sentence (a "they" after "bulgaria joined my
    side and"), Y the first after it; our own fights are not checked here."""
    out = []
    spans = sorted(_spans(sentence))
    for m in _PAIR.finditer(sentence):
        before = [t for a, b, t in spans if b <= m.start()]
        after = [(a, b, t) for a, b, t in spans if a >= m.end() - 1]
        if not before or not after:
            continue
        if _PAIR_BESIDE.match(sentence[m.end() - 1:]) or _PAIR_GAP.search(sentence[m.end():after[0][0]]):
            continue
        subject = [t for t in before[-1] if t != me]
        obj = [t for t in after[0][2] if t != me]
        # "i'm fighting stalin", "we took three states off them": our own deed.
        lead = sentence[:m.start()]
        last = max((b for a, b, t in spans if b <= m.start()), default=0)
        between = lead[last:]
        if not subject or not obj or (_US.search(between) and not re.search(r"\bthey\b", between, re.I)):
            continue
        pairs = [(x, y) for x in subject for y in obj if x != y]
        if pairs and not any(_pair_backed(x, y, facts_lines) for x, y in pairs) \
                and any(_pair_contrary(x, y, facts_lines) for x, y in pairs):
            out.append((sentence[after[0][0]:after[0][1]], "pair"))
    return out


#: We started a war (rehearsal 7, 12-24): "i jumped greece around 8 oct", when ITA had declared on
#: GRE the day before and GER came in on Italy's side.
_WE_STARTED = re.compile(r"\b(?:i|we)(?:['’]ve| have)?\s+(?:just\s+)?(?:jumped|attacked|invaded|hit|"
                         r"went after|went into|declared (?:war )?on)\s+", re.I)


def _joined_claims(sentence: str, facts_lines: list[str], me: str) -> list[tuple[str, str]]:
    """(the country as written, "joined") for "i jumped X" where the State of the war says we
    joined another country's war on X (war_ledger.JOINED)."""
    out = []
    for m in _WE_STARTED.finditer(sentence):
        after = [(a, b, t) for a, b, t in sorted(_spans(sentence)) if a >= m.end()]
        if not after:
            continue
        a, b, tags = after[0]
        if any(re.search(rf"\b{t}\b[^;]*you joined \w+'s war on them", line)
               for t in tags for line in facts_lines):
            out.append((sentence[a:b], "joined"))
    return out


def _claims(sentence: str, facts_lines: list[str], me: str) -> list[tuple[str, str]]:
    """The unbacked claims of one sentence, clause by clause; none when the sentence is a
    question, a negation or a prediction (a hedge is still a claim: ``_HEDGE``)."""
    if _own_not_a_claim(sentence):
        return []
    sentence = _unhedged(sentence)
    out = [c for c in _pair_claims(sentence, facts_lines, me) + _joined_claims(sentence, facts_lines, me)]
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
            "war": "joined a war or declared one", "pair": "was fought or had land taken off it"}
    joined = [w for w, k in claims if k == "joined"]
    if joined:
        return (f'you said you started the war with "{joined[0]}", but what you were shown says you '
                "joined another country's war on them: say it that way, or drop it")
    turned = [w for w, k in claims if k == "on_us"]
    if turned:
        return (f'you said "{turned[0]}" started the war with you, but what you were shown says '
                "you declared war on them: say it the right way round, or drop it")
    said = "; ".join(f'"{w}" {what[k]}' for w, k in claims[:3])
    return (f"you said {said}, but nothing you were shown (the State of the war, its Lately "
            "elsewhere line, the news) says that happened in this game: drop it, or say you don't "
            "know; don't pass it on as something you heard")


def drop_unsupported(text: str, facts: str, me: str) -> str:
    """``text`` without the sentences that make an unbacked claim. '' when nothing is left.

    A whole sentence, not a clause: cutting clauses at ", " and " and " left rehearsal 9's
    "Our Italian, and Hungary joined the Axis on 1 September." (#550), since " and " also joins
    the nouns of one clause. What is left is the line's other sentences, as written."""
    lines = (facts or "").splitlines()
    me = me.upper()
    return " ".join(s.strip() for s in _sentences(text) if not _claims(s, lines, me)).strip()


# --- faction membership and existence (#550) ----------------------------------------------------

#: Words a player names a faction by, and the word of the faction's name in the save they stand for
#: (1.20's factions are "axis", "allies", "comintern"; Japan's is "Greater East-Asian
#: Co-Prosperity Sphere").
FACTION_WORDS: dict[str, str] = {"axis": "axis", "allies": "allies", "allied": "allies",
                                 "comintern": "comintern", "co-prosperity sphere": "co-prosperity",
                                 "co prosperity sphere": "co-prosperity"}
_FACTION_WORD_RE = "|".join(sorted((re.escape(w) for w in FACTION_WORDS), key=len, reverse=True))
#: A faction as a line names it: "the Axis", "our Axis faction", "Britain's faction", "the
#: faction of the UK", "our alliance", "the British-led faction". The country of a possessive is
#: read by ``_spans`` from the words.
def _faction_pattern(table) -> re.Pattern:
    country = "|".join(sorted({re.escape(n) for names in table.names.values() for n in names}
                              | set(table.tags), key=len, reverse=True)) or r"(?!)"
    return re.compile(
        rf"(?<![\w.])(?:the\s+)?(?:(?P<our>our|my)\s+(?:own\s+)?)?"
        rf"(?:(?P<word>{_FACTION_WORD_RE})(?:\s+(?:faction|alliance|bloc|pact))?(?!\s+of\b)"
        rf"|(?P<owner>{country}|their|its)['’]s?\s+(?:faction|alliance|bloc)"
        rf"|(?P<plain>faction|alliance|bloc)(?:\s+of\s+(?:the\s+)?(?P<of>{country}))?)(?![\w])", re.I)


_FACTION_REF = _faction_pattern(_VANILLA)


def _faction_ref() -> re.Pattern:
    """_FACTION_REF for the game this process plays."""
    words = playset_countries.lexicon()
    if words is None:
        return _FACTION_REF
    if not hasattr(words, "faction_ref"):
        words.faction_ref = _faction_pattern(words)
    return words.faction_ref


#: "X joined the Axis", "X is now in Britain's faction", "X signed up with the allies".
_JOIN = re.compile(r"\b(?:has\s+|have\s+|had\s+)?(?:now\s+|just\s+|also\s+|finally\s+|officially\s+)*"
                   r"(?:joined|joining|entered|signed (?:up )?(?:with|to)|"
                   r"(?:is|are)\s+(?:now\s+|still\s+|also\s+)*"
                   r"(?:in|part of|members? of|inside))\s+", re.I)
#: "X left the Allies", "X was kicked out of the Axis".
_LEFT = re.compile(r"\b(?:has\s+|have\s+)?(?:now\s+|just\s+)*(?:left|quit|walked out of|"
                   r"(?:was|were|got|been)\s+"
                   r"(?:kicked|thrown|expelled|dismissed)\s+(?:out\s+)?(?:of|from))\s+", re.I)
#: "Britain's faction has been dissolved", "the Allies are gone", "the comintern broke up".
_DISSOLVED = re.compile(
    r"^\s*(?:(?:has|have|had|is|are|was|were|got|been|now|just|finally|already|effectively|officially)\s+)*"
    r"(?:dissolved|disbanded|dissolving|disbanding|broken up|broke up|breaking up|fallen apart|fell apart|"
    r"falling apart|collapsed|gone|no more|no longer exists?|ceased to exist)"
    # the word ends the claim: "the allies are gone from Norway", "collapsed at dunkirk" are a
    # front, not the faction (PR review)
    r"(?=\s*$|\s*[.,;!?]|\s+(?:and|but|now|already|too|as well|for good|in the log|on \d|last|this|"
    r"yesterday|today|lol)\b)", re.I)
#: A facts event that backs a faction's end or a member leaving.
_ENDED_BACK = re.compile(r"dissolv|disband|left (?:the |your |\w+'s )?faction|faction_leave|kicked|expelled|"
                         r"dismissed from", re.I)


def _faction_lists(factions) -> dict[str, tuple[str, ...]]:
    """``{"faction:axis": {"name", "members"}}`` (chat.Factions), ``{"axis": [tags]}`` or
    ``[(name, ideology, members)]`` as ``{lower-case name: members}``."""
    out: dict[str, tuple[str, ...]] = {}
    if isinstance(factions, dict):
        items = factions.items()
    else:
        items = [(row[0], row[-1]) for row in factions or ()]
    for key, value in items:
        name, members = str(key), value
        if isinstance(value, dict):
            name, members = str(value.get("name") or key), value.get("members") or []
        name = name.lower()
        if name.startswith("faction:"):
            name = name[len("faction:"):]
        out[name.replace("_", " ")] = tuple(str(t).upper() for t in members or ())
    return out


def _resolve(ref: re.Match, sentence: str, lists: dict[str, tuple[str, ...]], me: str,
             subject: tuple[str, ...] = ()) -> tuple[str, tuple[str, ...] | None] | None:
    """(the faction as written, its members, or None when it does not exist) for one
    ``_FACTION_REF``, or None when the words do not say which faction."""
    words = ref.group(0)
    if ref.group("our"):
        mine = [m for m in lists.values() if me in m]
        return words, (mine[0] if mine else None)
    if ref.group("word"):
        key = FACTION_WORDS[ref.group("word").lower()]
        named = [m for n, m in lists.items() if key in n]
        if named:
            return words, named[0]
        # A renamed faction is not one that went away: unknown, not checked.
        return None
    owner = ref.group("owner") or ref.group("of")
    if owner:
        tags = [t for _a, _b, ts in _spans(owner) for t in ts]
        if not tags and re.search(r"\b(?:their|its|his|her)\s*$", owner, re.I) and subject:
            tags = list(subject)
        if re.search(r"\b(?:our|my)\s*$", owner, re.I):
            tags = [me]
        if not tags:
            return None
        tag = tags[-1]
        held = [m for m in lists.values() if tag in m]
        return words, (held[0] if held else None)
    return None


def _subjects(sentence: str, at: int, me: str) -> list[tuple[int, int, tuple[str, ...]]]:
    """The countries the verb at ``at`` is said of: those named in its clause before it (", and
    Hungary joined": Hungary; "Italy and Hungary joined": both), or for "which joined" the last
    country of the clause before."""
    clauses = [(m.start(), m.end()) for m in _SOFT.finditer(sentence)]
    start = max((e for _s, e in clauses if e <= at), default=0)
    spans = sorted((a, b, t) for a, b, t in _spans(sentence) if start <= a and b <= at)
    # "Britain's faction" before the verb is the faction, not a subject
    spans = [(a, b, t) for a, b, t in spans
             if not re.match(r"['’]s?\s+(?:faction|alliance|bloc)", sentence[b:])]
    if not spans and re.match(r"\s*(?:which|who|that)\b", sentence[start:at], re.I):
        spans = sorted(_spans(sentence[:start]))[-1:]
    return spans


def _joined_backed(tag: str, members: tuple[str, ...] | None, me: str, facts_lines: list[str]) -> bool:
    """A facts event says ``tag`` joined this faction (``members``): "HUN joined your faction"
    (ours), "YUG joined ENG's faction" (another member named), the log's faction_join. Such a
    line can be newer than the save the list was read from. With ``members`` unknown, any join."""
    for line in facts_lines:
        for seg in _segments(line):
            if not (_named(tag, seg) and re.search(r"\bjoin|faction_join", seg, re.I)):
                continue
            if members is None:
                return True
            if (me in members and re.search(r"your faction", seg, re.I)) or any(
                    _named(t, seg) for t in members if t != tag):
                return True
    return False


def faction_claims(text: str, factions, facts: str, me: str) -> list[tuple[str, str, str]]:
    """(the words as written, the kind, why it is wrong) for each claim of ``text`` about faction
    membership or a faction's existence that the faction list (``factions``: the newest save's,
    chat.Factions; or the live one) and ``facts`` (the log's joins) do not back. Kinds:
    "member" (a country said to have joined, or to be in, a faction it is not in and that no
    join line names), "left" (a country said to have left a faction it is still in) and
    "dissolved" (a faction said to be dissolved or gone that the list still has). Rehearsal 9
    (#550): "Britain's faction has been dissolved in the log" went out with the Allies intact.
    [] when ``factions`` is empty: no list, no check. A question, a hedge, a negation or a
    prediction is not a claim."""
    lists = _faction_lists(factions)
    if not lists:
        return []
    me = me.upper()
    facts_lines = (facts or "").splitlines()
    out: list[tuple[str, str, str]] = []
    for sentence in _sentences(text):
        if _own_not_a_claim(sentence):
            continue
        for ref in _faction_ref().finditer(sentence):
            after = sentence[ref.end():]
            gone = _DISSOLVED.match(after)
            subject = tuple(t for _a, _b, ts in _subjects(sentence, ref.start(), me) for t in ts)
            got = _resolve(ref, sentence, lists, me, subject)
            if got is None:
                continue
            words, members = got
            if gone and members:
                if any(re.search(r"dissolv|disband", seg, re.I) and any(_named(t, seg) for t in members)
                       for line in facts_lines for seg in _segments(line)):
                    continue
                listed = ", ".join(members[:6]) + (", ..." if len(members) > 6 else "")
                out.append((words.strip(), "dissolved", f"{words.strip()} still exists: the faction "
                            f"list has it with {len(members)} member(s) ({listed})"))
                continue
            lead = sentence[:ref.start()]
            join = None
            for m in _JOIN.finditer(lead):
                if m.end() == len(lead):
                    join = m
            left = None
            for m in _LEFT.finditer(lead):
                if m.end() == len(lead):
                    left = m
            verb = join or left
            if verb is None:
                continue
            for a, b, tags in _subjects(sentence, verb.start(), me):
                said = sentence[a:b]
                for tag in tags:
                    if join is not None:
                        if (members is not None and tag in members) \
                                or _joined_backed(tag, members, me, facts_lines):
                            continue
                        where = next((n for n, m in lists.items() if tag in m), None)
                        out.append((said, "member", f"{said} is not in {words.strip()}: "
                                    + (f"it is in the {where} faction" if where else "it is in no faction")))
                    elif members is not None and tag in members and not any(
                            _ENDED_BACK.search(seg) and _named(tag, seg)
                            for line in facts_lines for seg in _segments(line)):
                        out.append((said, "left", f"{said} is still in {words.strip()}"))
    seen, unique = set(), []
    for claim in out:
        if (claim[0].lower(), claim[1]) not in seen:
            seen.add((claim[0].lower(), claim[1]))
            unique.append(claim)
    return unique


def faction_note(claims: list[tuple[str, str, str]]) -> str:
    """The send-back reason for a line with faction claims the faction list contradicts."""
    said = "; ".join(f'"{w}": {why}' for w, _k, why in claims[:3])
    return (f"what you said about the factions does not match the faction list: {said}. Say what "
            "it shows, or drop it")


def drop_factions(text: str, factions, facts: str, me: str) -> str:
    """``text`` without the sentences ``faction_claims`` finds wrong (whole sentences). '' when
    nothing is left."""
    return " ".join(s.strip() for s in _sentences(text)
                    if not faction_claims(s, factions, facts, me)).strip()


# --- talk about our own next operations (rehearsal 5) --------------------------------------------

#: Words that put an operation of ours in the future. Rehearsal 5 (12-18), to everyone, the person
#: included: "denmark and norway first, benelux right behind" (on 1940-06-06; those wars began in
#: January and February) and "the east is coming into focus sooner than i thought" (two days
#: after GER declared on the USSR).
_NEXT = re.compile(
    r"\b(?:next|right behind|(?:coming )?into focus|up next|on deck|lined up|after that|coming for|"
    # Rehearsal 6 (12-19), to the person, the pact with the USSR just gone and no war yet: "got
    # some business to handle in the east now".
    r"business to (?:handle|take care of|attend to)|(?:got|have) (?:plans|work) (?:for|in)|"
    r"going after|(?:gonna|going to|i'?ll|we'?ll) (?:hit|take|attack|invade|go after|deal with|"
    r"turn on)|heading (?:for|into)|turn(?:ing)? (?:east|west|on))\b", re.I)
#: "next" as a time ("next month") or a place ("next to us"), not a target.
_NEXT_TIME = re.compile(r"next\s+(?:month|week|year|time|turn|day|spring|summer|autumn|fall|winter)\b",
                        re.I)
_NEXT_TO = re.compile(r"next\s+(?:to|door)\b", re.I)
#: _NEXT phrases that are an act with a subject ("coming for", "going after", "heading into"): with
#: another country as the subject the act is theirs, not ours (#389 review: "the soviets are coming
#: for warsaw", "italy is heading into greece now").
_ACT = re.compile(r"^(?:coming for|going after|gonna|going to|heading|turn|business|got|have)", re.I)
#: A first-person subject: the act is ours ("we'll hit", "i'm going after", "let's turn on").
_WE = re.compile(r"\b(?:we|i|let)(?:['’](?:ll|re|m|ve|d|s))?\b", re.I)
#: The words between a country and the act that keep it the act's subject: "the soviets are
#: coming for", "italy is now heading into", "the brits just went going after".
_AUX = re.compile(r"^(?:\s*(?:['’]s|['’]re|is|are|was|were|will|be|been|has|have|had|just|now|"
                  r"already|also|still|really|clearly|probably|finally|seem|seems|look|looks|"
                  r"might|may|could|must)\b)*\s*$", re.I)
#: Directions a player names an enemy by.
REGIONS: dict[str, tuple[str, ...]] = {"the east": ("SOV",), "eastern front": ("SOV",)}
#: A question or a denial names no operation: "are you next?", "i'm not going after sweden".
_ASKED_OR_DENIED = re.compile(r"\?\s*$|\b(?:not|never|no)\b|n['’]t\b", re.I)


def named_tags(text: str, me: str) -> list[str]:
    """The countries ``text`` names (by name, adjective, tag or REGIONS), ``me`` left out."""
    me = me.upper()
    tags: list[str] = []
    for _words, ts in mentions(text):
        tags += [t for t in ts if t != me and t not in tags]
    for name, ts in (REGIONS if playset_countries.lexicon() is None else {}).items():
        if _pattern(name).search(text):
            tags += [t for t in ts if t != me and t not in tags]
    return tags


def _spans(text: str) -> list[tuple[int, int, tuple[str, ...]]]:
    """(start, end, tags) of each country ``mentions`` finds in ``text``."""
    out: list[tuple[int, int, tuple[str, ...]]] = []
    for pattern, tags, _name in _mentions(text):
        for m in pattern.finditer(text or ""):
            if not any(a < m.end() and m.start() < b for a, b, _t in out):
                out.append((m.start(), m.end(), tags))
    for m in re.finditer(r"\b([A-Z]{3})\b", text or ""):
        if m.group(1) in _table().tags and not any(a < m.end() and m.start() < b for a, b, _t in out):
            out.append((m.start(), m.end(), (m.group(1),)))
    return out


def _ours_next(sentence: str, me: str) -> bool:
    """Some ``_NEXT`` phrase of ``sentence`` speaks of an operation of ours: not "next" as a time
    without us as the subject ("romania is coming in on our side next month") or as a place ("next
    to us"), and not an act ("coming for", "heading into") whose subject is another country ("the
    soviets are coming for warsaw")."""
    spans = [(a, b) for a, b, tags in _spans(sentence) if any(t != me for t in tags)]
    for m in _NEXT.finditer(sentence):
        rest = sentence[m.start():]
        if _NEXT_TO.match(rest):
            continue
        if _NEXT_TIME.match(rest) and not _WE.search(sentence):
            continue
        if _ACT.match(m.group(0)):
            before = re.split(r"[,;:—–]", sentence[:m.start()])[-1]
            off = m.start() - len(before)
            if any(off <= a and b <= m.start() and _AUX.match(sentence[b:m.start()]) for a, b in spans):
                continue
        return True
    return False


def plan_talk(text: str, me: str, begun) -> list[tuple[str, str, tuple[str, ...]]]:
    """``(sentence, kind, tags)`` for each sentence of ``text`` that speaks of an operation of
    ours as still to come (``_NEXT`` beside a country or a region, ``_ours_next``). ``kind``
    "stale": every country it names is in ``begun`` (at war with us or beaten already), so it is
    not to come; "next": it names one we are not at war with, our next operation for whoever reads
    it."""
    me = me.upper()
    begun = {t.upper() for t in begun}
    out = []
    for sentence in _sentences(text):
        if not _NEXT.search(sentence) or _ASKED_OR_DENIED.search(sentence):
            continue
        if not _ours_next(sentence, me):
            continue
        tags = named_tags(sentence, me)
        if tags:
            kind = "stale" if all(t in begun for t in tags) else "next"
            out.append((sentence.strip(), kind, tuple(tags)))
    return out


#: A first-person subject or owner: the act is ours ("I will", "our plan is", "my army").
_OURS = re.compile(r"\b(?:we|i|us|our|ours|my|let['’]?s)\b|\b(?:we|i)['’](?:ll|re|m|ve|d)\b",
                   re.I)
#: A denial: "I have declared nothing on Britain", "no plans against France".
_DENIED = re.compile(r"\b(?:not|never|no|nothing|none|neither|nor)\b|n['’]t\b", re.I)
#: What puts a sentence in the future: the closed set of English future and intent markers.
#: Grammar, not a list of plan words: "my log shows the handover to the Soviet Union" is the past,
#: and names no plan; "going to" is the future before a verb, not before a name ("Vilna going to
#: Lithuania"). A date is no marker: "Poland capitulated on 29 September" is the past.
_LATER = re.compile(
    r"\b(?:will|shall|going to (?=(?-i:[a-z]))|gonna|intend\w*|plan\w*|aim\w*|mean to|about to|"
    r"prepar\w*|ready to|soon|next|tomorrow|until)\b|['’]ll\b", re.I)


def plan_leaks(text: str, me: str, targets) -> list[tuple[str, tuple[str, ...]]]:
    """``(sentence, tags)`` for each sentence of ``text`` that speaks of us (``_OURS``) in the
    future (``_LATER``) and names a country of ``targets`` (the countries our plan makes war
    on), neither a question nor a denial. No list of plan words: what makes it a plan is the
    target the plan holds and, for the caller, that the war had not begun when the line was
    written (rehearsal 10 S5, to everyone on 1939-08-15: "I will finish the Polish campaign.
    Our plan is to sign the pact with the Soviet Union and go to war with Poland around 1
    September").

    Whether to say it is the model's choice (#467): this reports it, the harness does not stop
    it."""
    want = {t.upper() for t in targets}
    out = []
    for sentence in _sentences(text):
        clean = sentence.strip()
        if (not clean or clean.endswith("?") or not _OURS.search(clean) or _DENIED.search(clean)
                or not _LATER.search(clean)):
            continue
        named = tuple(t for t in named_tags(clean, me) if t in want)
        if named:
            out.append((clean, named))
    return out


def drop_sentences(text: str, sentences) -> str:
    """``text`` without ``sentences`` (as ``plan_talk`` returned them). '' when nothing is left."""
    gone = {s.strip() for s in sentences}
    return " ".join(s.strip() for s in _sentences(text) if s.strip() not in gone).strip()


# --- agreeing with what the other player asked (rehearsal 6) -----------------------------------

#: A reply that opens by agreeing: "yeah looks like it", "yep", "they did".
_AFFIRM = re.compile(
    r"^\s*(?:(?:yeah|yep|yup|yes|ya|yea|sure|correct|looks like it|seems so|they did|it did|for sure|"
    r"definitely)\b|"
    # Words that only say yes on their own (PR #401 review): "right now i'm only watching the west",
    # "true story", "it is what it is", "exactly what i was wondering" are not a yes.
    r"(?:true|right|exactly|it is|they are|they have)\s*(?:[,.!…;:-]|$))", re.I)
_NEGATION = re.compile(r"\b(?:no|not|nah|nope|never|nothing|haven'?t|didn'?t|don'?t|dunno)\b|n['’]t\b",
                       re.I)
#: The words a question starts with before its claim: "yo did the soviets just go into poland".
_ASKING = re.compile(r"^\s*(?:(?:yo|hey|so|and|ok|okay|wait|btw|also|oh|lol|hm+|wow|"
                     r"did|do|does|is|are|has|have|was|were|u|ya)\b[\s,]*)+", re.I)


def premise(question: str) -> str:
    """The claim a yes/no question carries ("yo did the soviets just go into poland too?" -> "the
    soviets just go into poland too"), with "you" made "we": the reply speaks for us. '' when the
    question carries no claim: a hedge ("heard ..."), a modal ("could britain ...")."""
    parts = [s for s in _sentences(question or "") if "?" in s]
    if not parts:
        return ""
    text = parts[-1].replace("?", " ").strip()
    text = _ASKING.sub("", text).strip()
    text = re.sub(r"\byou\b", "we", text, flags=re.I)
    text = re.sub(r"\byour\b", "our", text, flags=re.I)
    if not text or _NOT_A_CLAIM.search(text):
        return ""
    return text


def agreed_premise(reply: str, question: str, facts: str, me: str) -> list[tuple[str, str]]:
    """The unbacked claims of ``question`` that ``reply`` agrees with: the reply's first sentence
    says yes ("yeah looks like it"), with no negation in it. Rehearsal 6 (12-19): "yo did the soviets
    just go into poland too?" got "yeah looks like it. they're taking their slice...", with no
    Soviet move on Poland in the game; the reply's own words named nobody, so ``unsupported``
    found nothing to check."""
    first = next(iter(_sentences(reply or "")), "")
    if not _AFFIRM.match(first) or _NEGATION.search(first):
        return []
    claim = premise(question)
    return unsupported(claim, facts, me) if claim else []


def premise_note(claims: list[tuple[str, str]], question: str) -> str:
    """The send-back reason for a reply that agreed with an unbacked premise."""
    return (f'they asked "{question.strip()[:120]}" and you said yes, but nothing you were shown '
            f'(the State of the war, its Lately elsewhere line, the news) says "{claims[0][0]}" did '
            "that in this game: say you haven't seen it, or what you did see")


#: What goes out instead of a yes nothing backs, when there is no time to ask again.
UNCONFIRMED = "not sure, haven't seen that myself"


def unconfirm(reply: str) -> str:
    """``reply`` with its agreeing first sentence made UNCONFIRMED. A later sentence stays when it
    names a country (it answers something else: "anyway italy's in and britain's still holding");
    one that names nobody goes with the yes it carries on ("they're taking their slice")."""
    rest = [s.strip() for s in _sentences(reply or "")[1:] if s.strip() and mentions(s)]
    return " ".join([UNCONFIRMED + ("." if rest else ""), *rest])


# --- relative dates (#493) ----------------------------------------------------------------------

#: A relative date and the gaps, in game days, it fits. The fact-check of 12-25: "poland's done,
#: capitulated today" went out 17 days after Poland capitulated, "greece folded last week" 33
#: days after Greece did: a line is written in one turn and sent in a later one, or the model
#: says "today" of a dated event.
RELATIVE: dict[str, tuple[int, int]] = {
    "today": (0, 1), "this morning": (0, 1), "just now": (0, 1), "tonight": (0, 1),
    "yesterday": (1, 2), "last night": (1, 2),
    "the other day": (1, 7), "a few days ago": (2, 7), "this week": (0, 7),
    "last week": (4, 14), "a week ago": (4, 10),
    "a couple weeks ago": (8, 24), "a couple of weeks ago": (8, 24), "two weeks ago": (10, 18),
    "this month": (0, 31), "last month": (20, 62), "a month ago": (20, 45),
}
_RELATIVE = re.compile(r"\b(?:" + "|".join(sorted((re.escape(k) for k in RELATIVE), key=len, reverse=True))
                       + r")\b", re.I)
#: The events a relative date is checked for: a fall, an annexation, a declaration or a join.
#: Not "attacked" or "fighting": a war that began years ago can be fought today.
_DATED = re.compile(rf"\b(?:{KINDS['fall'][0]}|{KINDS['annex'][0]}|declared|joined|entered the war|"
                    r"came in|jumped in)\b", re.I)
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_MONTH_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august",
                "september", "october", "november", "december")


def _gap(day: str, today: str) -> int | None:
    from .game_calendar import days_between

    try:
        return days_between(day[:10], today[:10])
    except ValueError:
        return None


def _event_day(tag: str, sentence: str, facts_lines: list[str], today: str) -> str | None:
    """The newest day, not after ``today``, of an event of ``facts_lines`` about ``tag`` that
    backs one of the kinds ``sentence`` claims: the date written after the tag in its segment
    ("Capitulated elsewhere: POL 1939-10-04, ..."), or else the one before it ("[1939-10-04] ...")."""
    kinds = [k for k, verb in _VERBS.items() if verb.search(sentence)]
    best = None
    words = [re.compile(rf"\b{tag}\b")] + [_pattern(n) for n in _table().names.get(tag, ())]
    for line in facts_lines:
        for seg in _segments(line):
            if not any(_BACKS[k].search(seg) for k in kinds):
                continue
            at = next((m for w in words if (m := w.search(seg))), None)
            if at is None:
                continue
            found = _ISO.search(seg, at.end()) or next(reversed(list(_ISO.finditer(seg[:at.start()]))), None)
            if found is None:
                continue
            day = found.group(0)
            if day <= today[:10] and (best is None or day > best):
                best = day
    return best


def phrase_for(day: str, today: str) -> str:
    """How a player says when ``day`` was, seen from ``today``."""
    n = _gap(day, today)
    if n is None or n < 0:
        return ""
    if n <= 1:
        return "today" if n == 0 else "yesterday"
    if n <= 6:
        return "a few days ago"
    if n <= 13:
        return "last week"
    if n <= 24:
        return "a couple weeks ago"
    if n <= 45:
        return "last month"
    month = _MONTH_NAMES[int(day[5:7]) - 1]
    return f"back in {month}" + (f" {day[:4]}" if day[:4] != today[:4] else "")


def _stale_spans(text: str, facts: str, today: str | None, me: str) -> list[tuple[int, int, str, str]]:
    """(start, end, the event's day, what to say instead) in ``text`` for each relative date that
    sits in the clause of a dated event (a fall, an annexation, a declaration) of a country the
    sentence names, when that event's day in ``facts`` does not fit it. A relative date in
    another clause belongs to another verb ("britain declared on me but today i'm pushing")."""
    if not today or not facts:
        return []
    lines = facts.splitlines()
    out = []
    for sm in _SENTENCE.finditer(text or ""):
        sentence = sm.group(0)
        if not sentence.strip() or "?" in sentence or not _DATED.search(sentence):
            continue
        tags = [t for _a, _b, ts in _spans(sentence) for t in ts if t != me.upper()]
        if not tags:
            continue
        for m in _RELATIVE.finditer(sentence):
            clause = _clause_of(sentence, m.start(), m.end())
            if not _DATED.search(clause):
                continue
            # The event of the clause's own country ("britain declared today too"), else the
            # sentence's ("poland's done, capitulated today").
            own = [t for _a, _b, ts in _spans(clause) for t in ts if t != me.upper()]
            where = clause if own else sentence
            days = [d for t in dict.fromkeys(own or tags) if (d := _event_day(t, where, lines, today))]
            if not days:
                continue
            low, high = RELATIVE[m.group(0).lower()]
            if any(low <= g <= high for d in days if (g := _gap(d, today)) is not None):
                continue
            instead = phrase_for(max(days), today)
            if instead and instead.lower() != m.group(0).lower():
                out.append((sm.start() + m.start(), sm.start() + m.end(), max(days), instead))
    return out


def stale_dates(text: str, facts: str, today: str | None, me: str) -> list[tuple[str, str, str]]:
    """(the relative date as written, the event's day, what to say instead) for each relative
    date ``_stale_spans`` finds. [] when every one fits or none can be dated."""
    return [(text[a:b], day, instead) for a, b, day, instead in _stale_spans(text, facts, today, me)]


def fix_dates(text: str, facts: str, today: str | None, me: str) -> str:
    """``text`` with each relative date ``stale_dates`` finds said as the real gap, in place:
    "capitulated today" 17 days on becomes "capitulated a couple weeks ago"."""
    for a, b, _day, instead in sorted(_stale_spans(text, facts, today, me), reverse=True):
        if text[a:a + 1].isupper():
            instead = instead[:1].upper() + instead[1:]
        text = text[:a] + instead + text[b:]
    return text


# --- economy, fuel and state-control claims (#495) ----------------------------------------------


@dataclass
class Economy:
    """What a line's economy and ground claims are checked against: the log's state and resource
    lines, the save's production lines and the newest state control (ctl, div and own lines over
    the save). A field left None (or empty) is unknown, and a claim about it is not checked."""

    me: str = ""
    #: Resource -> net per day (the log's ``res`` lines: production + imports - use - exports).
    net: dict[str, float] = field(default_factory=dict)
    #: Resource -> what the save's production lines lack of it (``need`` above zero).
    short: dict[str, float] = field(default_factory=dict)
    #: The save's production lines were read: a resource absent from ``short`` is not short.
    lines_read: bool = False
    civ: int | None = None
    mil: int | None = None
    dock: int | None = None
    #: Military factories running on lines (save), and on air lines.
    running: int | None = None
    air_running: int | None = None
    fuel: float | None = None
    max_fuel: float | None = None
    #: Lower-case state name -> the tag that controls it now.
    control: dict[str, str] = field(default_factory=dict)


_RESOURCES = {"steel": "steel", "rubber": "rubber", "aluminium": "aluminium", "aluminum": "aluminium",
              "oil": "oil", "tungsten": "tungsten", "chromium": "chromium", "chrome": "chromium"}
_RESOURCE = re.compile(r"\b(" + "|".join(_RESOURCES) + r")\b", re.I)
_SHORTAGE = re.compile(
    r"\b(?:short(?:age)?s?|low on|out of|run(?:ning)? (?:dry|low|out)|starv\w*|lack\w*|missing|"
    r"(?:don'?t|do not|dont) have(?: (?:any|enough|the|spare))?|no spare|not enough|can'?t get|"
    r"cannot get|need more|empty|bottleneck\w*|nothing (?:left|to spare)|with no|not easy)\b", re.I)
#: A clause that denies a shortage: "i'm not short on steel", "plenty of rubber".
_NOT_SHORT = re.compile(r"\b(?:not|n'?t|never|no)\s+(?:\w+\s+){0,2}?(?:short|low|lacking|out of)\b|"
                        r"\bplenty\b|\bno shortage\b|\b(?:got|have|has) enough\b|\bnot a problem\b", re.I)
_IDLE = re.compile(
    r"\b(?:idle|doing nothing|sitting (?:idle|around|on (?:empty|nothing))|not doing anything|"
    r"standing still|do(?:ing)? nothing|sitting empty|nothing to (?:do|build|make))\b", re.I)
_FACTORY = re.compile(r"\b(?:factor(?:y|ies)|industry|mills?|plants?)\b", re.I)
#: Words that stand for factories named earlier: "half of them are idle", "the rest are idle".
_FACTORY_REF = re.compile(r"\b(?:half of them|half (?:of )?my \w+|the rest)\b", re.I)
_FACTORY_TALK = re.compile(r"\bfactor(?:y|ies)|\bindustry\b|\bmills\b|\bair side\b", re.I)
_FUEL = re.compile(
    r"\b(?:out of fuel|no fuel|fuel(?:'s| is)? (?:gone|empty|out|dry)|run(?:ning)? (?:out of|low on|dry on) "
    r"fuel|short (?:of|on) fuel|low on fuel|without fuel|fuel shortage)\b", re.I)
#: "14 factories on air", "158 mil factories", "14 is what's left of the air side".
_COUNT = re.compile(
    r"\b(\d{1,4})\s+(?:(mil(?:itary)?|civ(?:ilian)?|naval|dock(?:yard)?s?|air)\s+)?"
    r"(?:factor(?:y|ies)|civs|mils|dockyards)\b(?:\s+(?:on|for|making|building)\s+(air|planes?|aircraft))?"
    r"|\b(\d{1,4})\s+(?:is|are)\s+what'?s left of the (air)\b", re.I)
#: A count that is a change, not a total: "built 12 mil factories", "lost 3 factories".
_DELTA = re.compile(r"\b(?:built|build|building|lost|losing|added|adding|new|more|another|extra|queued|"
                    r"bombed|gained|got back)\s+(?:\w+\s+)?$", re.I)
_YOU = re.compile(r"\b(?:you|u|ur|your|you've|youve|you're|youre)\b", re.I)
#: Where a clause ends for these checks: not at "and" ("steel and rubber i don't have").
_SOFT = re.compile(r"\s*[,;:]\s+|\s+[-–—]\s+|\s+(?:but|while|though|tho|whereas)\s+", re.I)
_HYPOTHETICAL = re.compile(r"\?\s*$|\b(?:if|unless|would|could|might|maybe|perhaps|once)\b", re.I)
#: Someone other than us doing it: "they're holding", "the enemy lost".
_THIRD = re.compile(r"\b(?:they|they'?re|they'?ve|theyre|he|she|the enemy|enemy|them)\b", re.I)
#: Holding ground named by the sentence before: "not giving up that ground", "not pulling it back".
_HOLD_IT = re.compile(r"\bnot (?:giving up|letting go of) (?:that|the|this) ground\b|"
                      r"\bnot pulling (?:it|them) (?:back|out)\b|\bnot pulling out\b|"
                      r"\b(?:still )?holding (?:it|that|there|on there)\b", re.I)


def _state_spans(sentence: str, control: dict[str, str]) -> list[tuple[int, int, str]]:
    """(start, end, state name) for each state of ``control`` named in ``sentence``, longest first."""
    out: list[tuple[int, int, str]] = []
    low = sentence.lower()
    for name in sorted(control, key=len, reverse=True):
        if len(name) < 4 or name not in low:
            continue
        for m in re.finditer(rf"(?<![\w]){re.escape(name)}(?![\w])", low):
            if not any(a < m.end() and m.start() < b for a, b, _n in out):
                out.append((m.start(), m.end(), name))
    return out


def _soft_clauses(sentence: str) -> list[str]:
    return [c for c in _SOFT.split(sentence) if c and c.strip()]


def _others(text: str, me: str) -> bool:
    """``text`` names a country other than ``me``: the claim is about them, not us."""
    return any(t != me for _w, tags in mentions(text) for t in tags)


def _we_act(prefix: str, me: str) -> bool:
    """The words before a verb make us its subject, or leave it out ("still holding kaluga"):
    no other country and no "they" in them."""
    return not _others(prefix, me) and not _THIRD.search(prefix)


#: Words that put a line beside a state, not in it: "holding outside smolensk".
_NEAR = (r"(?:outside|near|nearby|around|by|at|in|on|close|behind|toward|towards|past|beyond|before|"
         r"short|west|east|north|south|of|from)\b")
#: Possession to come: "moscow's mine by christmas", "moscow is mine soon".
_FUTURE = re.compile(r"\b(?:soon|by|next|tomorrow|will|gonna|going to|until)\b|\w'll\b", re.I)


def _control_claims(sentences: list[str], i: int, eco: Economy) -> list[tuple[str, str, str]]:
    """"<state> is gone / lost / taken", "i lost <state>", "<state> as lost" with the state ours,
    and "still holding <state>", "<state> is mine", "not giving up that ground" (after a sentence
    about the state) with another country controlling it."""
    sentence, out, me = sentences[i], [], eco.me

    def held(name: str) -> tuple[str, str, str]:
        return (name, "holding", f"{name} is controlled by {eco.control[name]}, not by you "
                "(your divisions may be in it, but you do not hold it)")

    for clause in _soft_clauses(sentence):
        low = clause.lower()
        if _FUTURE.search(low):
            continue
        for _a, _b, name in _state_spans(clause, eco.control):
            holder = eco.control[name]
            if not holder:
                continue
            state = re.escape(name)
            # Not "taken" or "fallen": of a state we hold, that is our capture ("kaluga has
            # fallen"). And the word ends the claim: "hessen's gone quiet" is not a loss.
            lost = (re.search(rf"{state}(?:'s| is| has| was| got)?\s+(?:been\s+)?(?:gone|lost|not mine|"
                              rf"not ours)\b(?=\s*$|\s*[.!]|\s+(?:to\b(?!\s+(?:me|us|my|our)\b)|on my|"
                              rf"too|now|already|for good|lol|tho|though|then|and|so)\b)", low)
                    or re.search(rf"{state}\s+as\s+(?:lost|gone|taken)\b", low))
            lost_by_us = re.search(rf"(?:^|\b)((?:i|we)(?:'ve| have)?\s+(?:just\s+)?(?:lost|losing)\s+"
                                   rf"(?:\w+\s+){{0,2}}?){state}\b", low)
            if lost_by_us and re.search(r"\b(?:took|take|got|get|won|win)\s+(?:it|them)\s+back\b|"
                                        r"\bretook\b|\bretaken\b", sentence, re.I):
                lost_by_us = None                       # "i lost bryansk for a day but took it back"
            if re.search(r"\b(?:but|though|tho)\s+(?:it|that|they)(?:'s| is| are)?\s*(?:n'?t|not)\b",
                         sentence, re.I):
                lost = lost_by_us = None                # "the reports say hessen is lost but it isn't"
            if holder == me and (lost or lost_by_us):
                if lost and not _we_act(low[:lost.start()], me) and not re.search(r"\bmy\b", low):
                    continue
                out.append((name, "lost", f"{name} is yours: you control it now"))
                continue
            if holder == me:
                continue
            hold = re.search(rf"(?:still\s+)?(?:holding|hold|keeping)(?:\s+on\s*to|\s+onto)?\s+"
                             rf"(?:(?!{_NEAR})\w+\s+){{0,2}}?{state}\b", low)
            mine = re.search(rf"{state}(?:'s| is| are)\s+(?:still\s+)?(?:mine|ours)\b", low)
            # "trying to hold westfalen" is an aim, not a claim (live 1944-02-01).
            aim = hold and re.search(r"\b(?:trying|try|want|wants|going|gonna|need|needs|hope|hoping|"
                                     r"plan|planning|have)\s+to\s+$", low[:hold.start()])
            if (hold and not aim and _we_act(low[:hold.start()], me)) or mine:
                out.append(held(name))
    if i and _HOLD_IT.search(sentence) and not _state_spans(sentence, eco.control):
        hit = _HOLD_IT.search(sentence)
        topic = sorted(_state_spans(sentences[i - 1], eco.control))
        if topic and _we_act(sentence[:hit.start()].split(",")[-1], me):
            name = topic[0][2]
            if eco.control[name] and eco.control[name] != me:
                out.append(held(name))
    return out


def _count_claims(clause: str, eco: Economy, subject: re.Pattern) -> list[tuple[str, str, str]]:
    out = []
    for m in _COUNT.finditer(clause):
        n = int(m.group(1) or m.group(4))
        prefix = clause[:m.start()]
        if m.group(1) and (_DELTA.search(prefix) or not subject.search(clause)):
            continue
        if not m.group(3) and re.match(r"\s+(?:on|for|making|building|producing)\s+", clause[m.end():]):
            continue                    # the factories on one line ("60 mil factories on infantry")
        kind = (m.group(2) or "").lower()
        air = bool(m.group(3) or m.group(5) or kind == "air")
        actual = (eco.air_running if air else eco.mil if kind.startswith("mil") else
                  eco.civ if kind.startswith("civ") else
                  eco.dock if kind.startswith(("dock", "naval")) else None)
        if actual is None or abs(n - actual) <= max(2, 0.2 * actual):
            continue
        what = ("military factories on air lines" if air else
                {"m": "military factories", "c": "civilian factories"}.get(kind[:1], "dockyards"))
        out.append((m.group(0), "count", f"you have {actual} {what}, not {n}"))
    return out


def economy_claims(text: str, eco: Economy | None, context: str = "") -> list[tuple[str, str, str]]:
    """(the words as written, the kind, why it is wrong) for each claim of ``text`` about our own
    economy or map that ``eco`` contradicts. Kinds: "shortage" (a resource said short that has a
    surplus and no line short of it), "idle" (factories said idle when every military factory runs
    on a line), "fuel" (out of fuel with the stock above a quarter of the maximum), "count" (our
    factory count off by more than a fifth), "holding" (a state said held that another country
    controls) and "lost" (a state of ours said lost, gone or taken). Each is read clause by clause
    with us as the subject: a clause that names another country ("italy is starving for steel"),
    denies a shortage ("not short on steel") or counts a change ("built 12 factories") makes none.
    A question or a hypothetical is not a claim. ``context``: the line this answers ("u have 158 mil
    factories"), for what "half of them" stands for."""
    if eco is None:
        return []
    me = eco.me
    out: list[tuple[str, str, str]] = []
    sentences = _sentences(text)
    talk = bool(_FACTORY_TALK.search(f"{context} {text}"))
    for i, sentence in enumerate(sentences):
        if _HYPOTHETICAL.search(sentence):
            continue
        for clause in _soft_clauses(sentence):
            if _others(clause, me):
                continue
            if _SHORTAGE.search(clause) and not _NOT_SHORT.search(clause):
                for m in _RESOURCE.finditer(clause):
                    res = _RESOURCES[m.group(1).lower()]
                    net = eco.net.get(res)
                    if net is None and not eco.lines_read:
                        continue
                    if (net is None or net >= 0) and eco.short.get(res, 0) <= 0:
                        out.append((m.group(0), "shortage", f"{res} is not short: "
                                    + (f"you make {net:+.0f} a day more than you use, and "
                                       if net is not None else "") + "no production line is short of it"))
            idle = _IDLE.search(clause)
            busy = eco.mil and eco.running is not None and eco.mil - eco.running <= max(2, 0.05 * eco.mil)
            if idle and busy and (_FACTORY.search(clause) or (talk and _FACTORY_REF.search(clause))):
                out.append((idle.group(0), "idle", f"every military factory runs on a line ({eco.running} "
                            f"of {eco.mil}); the lines ask for more than you have, but none is idle"))
            fuel = _FUEL.search(clause)
            if fuel and eco.fuel is not None and eco.max_fuel and eco.fuel / eco.max_fuel >= 0.25:
                out.append((fuel.group(0), "fuel", f"your fuel stock is {eco.fuel:,.0f} of "
                            f"{eco.max_fuel:,.0f} ({eco.fuel / eco.max_fuel:.0%}); a unit short of fuel is "
                            "a supply problem, not an empty stock"))
            out += _count_claims(clause, eco, _US)
        if eco.control:
            out += _control_claims(sentences, i, eco)
    seen, unique = set(), []
    for claim in out:
        if (claim[0].lower(), claim[1]) not in seen:
            seen.add((claim[0].lower(), claim[1]))
            unique.append(claim)
    return unique


def economy_note(claims: list[tuple[str, str, str]]) -> str:
    """The send-back reason for a line with economy or ground claims the game contradicts."""
    said = "; ".join(f'"{w}": {why}' for w, _k, why in claims[:3])
    return (f"what you said does not match your own numbers and map: {said}. Say what they show, "
            "or drop it")


def drop_economy(text: str, eco: Economy | None, context: str = "",
                 numbers: tuple[str, ...] = ()) -> str:
    """``text`` without the sentences that make a claim ``economy_claims`` finds wrong (a sentence,
    not a clause: "half of them are idle with no steel" has nothing true left in it), nor those
    that repeat a wrong number of ``numbers`` (``agreed_numbers``). '' when nothing is left."""
    sentences = _sentences(text)
    kept = []
    for i, sentence in enumerate(sentences):
        if economy_claims(sentence, eco, context or text):
            continue
        if eco is not None and eco.control and i and _HOLD_IT.search(sentence) \
                and any(k == "holding" for _w, k, _y in _control_claims(sentences, i, eco)):
            continue
        if any(re.search(rf"\b{re.escape(n)}\b", sentence) for n in numbers):
            continue
        kept.append(sentence.strip())
    return " ".join(kept).strip()


def agreed_numbers(reply: str, question: str, eco: Economy | None) -> list[tuple[str, str, str]]:
    """The wrong counts of OUR factories in ``question`` (the other player's line: "u only got like
    14 factories on air stuff") that ``reply`` takes up: it opens with a yes, or repeats the number
    in a sentence that does not deny it. "no way, i've got 7 on air, not 14" is a correction."""
    if eco is None:
        return []
    wrong = []
    for sentence in _sentences(question or ""):
        for clause in _soft_clauses(sentence.replace("?", " ")):
            if not _others(clause, eco.me):
                wrong += _count_claims(clause, eco, _YOU)
    if not wrong:
        return []
    sentences = _sentences(reply or "")
    first = next(iter(sentences), "")
    numbers = {re.match(r"\d+", w).group(0) for w, _k, _y in wrong}
    yes = bool(_AFFIRM.match(first) or re.match(r"\s*(?:lol\s+)?fair\b", first, re.I)) \
        and not _NEGATION.search(first)
    dismiss = re.compile(r"\b(?:more|less|cute|wrong|cap|nah|nope|way off|try again|lol no)\b", re.I)
    repeats = any(re.search(rf"\b{n}\b", s) and not _NEGATION.search(s) and not dismiss.search(s)
                  for s in sentences for n in numbers)
    return wrong if yes or repeats else []
