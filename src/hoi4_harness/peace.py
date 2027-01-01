"""Peace conferences: what the model's side stands to get, the rules the game's AI bids by, and the
model's own peace aims compiled into those rules.

The country is played by the game's AI, so at a peace conference the AI bids for it. It picks peace
actions by the desires in ``common/peace_conference/ai_peace`` (``peace_ai_desires``: every active
desire's ``ai_desire`` is summed, 0 or less and the action is not taken; the game's
``_documentation.md`` there, 1.20) and pays for them what ``common/peace_conference/cost_modifiers``
and the defines say. A desire changes what the AI wants, never what an action costs.

* view ``peace``: the conference in the newest save (the save's top-level ``peace_conference``
  block, empty outside one), else what a conference would be made of: the wars and the war score
  the save tallies for each pair (the war screen's participation), the states held by the other
  side, cores and claims, the war goals, the desires that name the country, and the defines.
* order ``peace_aims``: what the model wants from a peace (states to take or hand to an ally,
  countries to puppet, liberate or force a government on, states to leave alone, aims to drop, or
  only these). Each aim is a variable (parity 2d): on the state, ``llmb_pa_<TAG>`` (take, leave
  alone, or give to country n); on the target country, ``llmb_pa_<TAG>_puppet`` / ``_liberate`` /
  ``_govt``; on the country itself ``llmb_pa_<TAG>_only``. The desires in
  ``common/peace_conference/ai_peace/llmb_<TAG>_peace.txt`` read them and are the same for every
  plan, so the order works while the game runs: the live op ``peace.aims`` (:data:`LIVE_OPS`)
  sets the variables within a second or two, and a plan rule sets the same ones. Aims
  accumulate; a state or country named again takes its newest aim; ``clear`` (the scripted effect
  ``llmb_<TAG>_peace_clear``) drops them all. Every desire is gated on ``tag = <TAG>``, so no
  other country's bids change, and the game loads every file of that folder (vanilla has 16,
  each its own ``peace_ai_desires``), so no game file is overridden.

Aims apply only when a whole war ends. A capitulation is not a peace: the country that
capitulates stays at war beside its allies (rehearsal 5: eight countries capitulated to GER and
none of GER's wars ended while ENG fought on). A war ends when one whole side is out, when a
war leader's conditional surrender is accepted (surrender.py), or when a scripted ending closes
that one war: events call ``white_peace``, and the effect ``start_peace_conference`` opens a
limited conference (effects_documentation.md; ITA_forced_italo_ethiopian_peace_deal uses it,
#722 item 8).

Faithful: the AI still pays each action's cost from its own conference score, bids only for what
the game offers a winner, and contests as the game's AI does; ``ai_desire`` is the AI's want only
(documentation: "This affects AI behavior but not the cost"). Taking navies, reparations,
demilitarised zones, resource rights and dismantling industry have no ``peace_action_type`` in
``ai_peace``, so they are refused rather than faked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import hooks, surrender
from .adapters import savegame as sg
from .event_steer import _Doc, _flat
from .spirits import _children

ORDER = "peace_aims"
#: Every aim variable starts with this (``llmb_pa_<TAG>`` on a state, ``llmb_pa_<TAG>_<what>``
#: on a country).
VAR = "llmb_pa"
#: The state variable's values: take it, leave it alone, or GIVE + n (give it to the n-th
#: country of :func:`tag_numbers`).
TAKE, LEAVE, GIVE = 1, 2, 100
#: The clear effect's name ({tag}) and the files (one pair per country a model plays).
CLEAR_EFFECT = "llmb_{tag}_peace_clear"
LIVE_EFFECT = "llmb_{tag}_peace_live"
EFFECTS_FILE = "common/scripted_effects/llmb_{tag}_peace.txt"
#: Where the clear effect was defined before 2d (removed at install: one definition only).
OLD_CLEAR_FILE = "common/scripted_effects/llmb_{tag}_peace_clear.txt"
FOLDER = "common/peace_conference/ai_peace"
DESIRES_FILE = FOLDER + "/llmb_{tag}_peace.txt"
WANT = 5000
AVOID = -10000
#: The four peace action types ai_peace knows (ai_peace/_documentation.md, 1.20).
TYPES = ("take_states", "puppet", "force_government", "liberate")
#: Demands the conference screen offers that ai_peace cannot steer.
UNSTEERABLE = ("take_navy", "navy", "reparations", "war_reparations", "demilitarize",
               "demilitarized_zone", "resource_rights", "dismantle_industry", "annex")
DEFINES = ("PEACE_SCORE_SCALE_FACTOR", "PEACE_SCORE_DISTRIBUTION",
           "PEACE_SCORE_TRANSFERRED_TO_FACTION_LEADER", "PEACE_SCORE_RESET_LOW_SCORE_THRESHOLD",
           "PEACE_COST_FACTOR_CONTESTED_BID", "PEACE_CONTEST_REFUND_FACTOR",
           "PEACE_INCREASE_COST_FACTOR_PER_MISSING_PERCENT_FOR_CAPITULATION",
           "PEACE_BID_FOLD_AGAINST_PLAYER_CHANCE", "PEACE_BID_FOLD_TURNS_AGAINST_OTHER_AI",
           "PEACE_AI_GROUP_PEACE_ACTIONS", "PEACE_AI_EVALUATE_FOR_ALLIES",
           "PEACE_AI_EVALUATE_FOR_NON_ALLIES")
MAX_ITEMS = 60
#: A live cell is kind * CELL + id: state ids and country numbers stay below it.
CELL = 100_000

_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")
_WORD_TAG = re.compile(r"(?<![A-Za-z0-9_.@])([A-Z][A-Z0-9]{2})(?![A-Za-z0-9_])")
_NOT_TAGS = {"NOT", "AND", "ROOT", "FROM", "PREV", "THIS", "OR"}


# --- the save ---------------------------------------------------------------------------------


@dataclass
class War:
    first: str
    second: str
    start: str = ""
    #: casualties each side took (first's, second's)
    casualties: tuple[int, int] = (0, 0)
    #: war score parts each side earned against the other, and provinces captured
    score: dict[str, dict[str, float]] = field(default_factory=dict)
    captured: dict[str, int] = field(default_factory=dict)

    def total(self, tag: str) -> float:
        return round(sum(self.score.get(tag, {}).values()), 1)


@dataclass
class Wargoal:
    actor: str
    recipient: str
    kind: str
    states: tuple[str, ...] = ()


@dataclass
class SaveFacts:
    date: str = ""
    conference: str = ""
    wars: list[War] = field(default_factory=list)
    #: state id -> (owner, controller or "" when the owner holds it)
    states: dict[str, tuple[str, str]] = field(default_factory=dict)
    cores: dict[str, set[str]] = field(default_factory=dict)
    claims: dict[str, set[str]] = field(default_factory=dict)
    wargoals: list[Wargoal] = field(default_factory=list)

    def enemies(self, tag: str) -> set[str]:
        return {w.second if w.first == tag else w.first for w in self.wars if tag in (w.first, w.second)}

    def side(self, tag: str) -> set[str]:
        """``tag`` and every country at war with one of its enemies but not with it."""
        foes = self.enemies(tag)
        out = {tag}
        for w in self.wars:
            for a, b in ((w.first, w.second), (w.second, w.first)):
                if b in foes and a not in foes:
                    out.add(a)
        return out


def _section(text: str, key: str) -> str:
    """A top-level block's body: from ``key={`` at the start of a line to the next top-level key
    (a ``}`` at the start of a line is not enough: some nested lines start a column early)."""
    opener = re.escape(key) + r"=\{"
    m = sg.line_search(text, re.compile(opener), re.compile("(?m)^" + opener))
    if not m:
        return ""
    end = sg.line_search(text, _KEY_BODY, _KEY_LINE, m.end())
    return text[m.end():end.start() if end else len(text)]


#: A line that starts a top-level entry, as a multiline pattern and from its first character
#: (sg.line_search: with the save's line index only the lines at column 0 are tried, where the
#: ``^`` pattern tries every line up to its match, #637).
_KEY_LINE = re.compile(r"(?m)^[a-z_]+=")
_KEY_BODY = re.compile(r"[a-z_]+=")
_COUNTRIES_LINE = re.compile(r"(?m)^countries=\{")
_COUNTRIES_BODY = re.compile(r"countries=\{")
_CONFERENCE_LINE = re.compile(r"(?m)^peace_conference=\{")
_CONFERENCE_BODY = re.compile(r"peace_conference=\{")


_BRACES = re.compile(r"[{}]")


def _block(text: str, start: int) -> str:
    """The body of the block whose ``{`` is at or after ``start``: up to where a count of
    every ``{`` and ``}`` from there comes back to zero."""
    open_at = text.find("{", start)
    if open_at >= 0:
        # from brace to brace, not from character to character: the 292 wars of a 1941 save
        # are 5 MB, and a step of Python for each character of them was a third of a second
        depth = 0
        for m in _BRACES.finditer(text, open_at):
            if text[m.start()] == "{":
                depth += 1
            else:
                depth -= 1
                if depth == 0:
                    return text[open_at + 1:m.start()]
        return text[open_at + 1:]
    depth, i = 0, open_at
    while i < len(text):
        c = text[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[open_at + 1:i]
        i += 1
    return text[open_at + 1:]


_Q = r'"?([A-Za-z0-9_.]+)"?'
_NUM_LINE = re.compile(r"(?m)^\s*([a-z_]+)=(-?[\d.]+)\s*$")


def _score(body: str) -> tuple[dict[str, float], int]:
    parts = {}
    for key, value in _NUM_LINE.findall(body):
        try:
            parts[key] = float(value)
        except ValueError:
            continue
    m = re.search(r"captured_provinces=\{([^}]*)\}", body)
    return parts, len(m.group(1).split()) if m else 0


def _war(body: str) -> War | None:
    def get(key):
        m = re.search(rf"(?m)^\s*{key}={_Q}", body)
        return m.group(1) if m else ""

    head = body.split("war_score_", 1)[0]
    first = (re.search(rf"(?m)^\s*first={_Q}", head) or [None, ""])[1]
    second = (re.search(rf"(?m)^\s*second={_Q}", head) or [None, ""])[1]
    if not first or not second:
        return None
    war = War(first, second, get("start_date"))
    try:
        war.casualties = (int(float(get("first_casualties") or 0)),
                          int(float(get("second_casualties") or 0)))
    except ValueError:
        pass
    for key, who in (("war_score_first_vs_second", first), ("war_score_second_vs_first", second)):
        at = body.find(key + "=")
        if at >= 0:
            parts, captured = _score(_block(body, at))
            war.score[who], war.captured[who] = parts, captured
    return war


_STATE_LINE = re.compile(r'\n\t(?:(\d+)=\{|\t(owner|controller)="([A-Z0-9]{3})")')
_COUNTRY_LINE = re.compile(r"\n\t(?:([A-Z][A-Z0-9]{2})=\{|\t(cores|claims)=\{([^}]*)\})")
#: _COUNTRY_LINE's three kinds of line, each with all three groups so a match reads the same.
_COUNTRY_HEAD = re.compile(r"\t([A-Z][A-Z0-9]{2})=\{()()")
_COUNTRY_SETS = tuple((f"\n\t\t{kind}={{", re.compile(rf"\n\t\t()({kind})=\{{([^}}]*)\}}"))
                      for kind in ("cores", "claims"))            # how each begins, and all of it


def _country_lines(text: str, start: int):
    """``_COUNTRY_LINE.finditer(text, start)``. With the save's line index each kind of line
    is found on its own (a country's first line among the lines one tab in, ``cores`` and
    ``claims`` by their literal start) and they are put back in the order of the text, a match
    that begins inside the one before it dropped as the single pattern would never see it:
    that pattern is tried at every one of the three million lines one or more tabs in (#637)."""
    heads = sg.line_matches(text, _COUNTRY_HEAD, "\t", start, lead=1)
    if heads is None:
        return _COUNTRY_LINE.finditer(text, start)
    found = [(m.start() - 1, m) for m in heads]
    for begins, pattern in _COUNTRY_SETS:
        found.extend((m.start(), m) for m in _from(pattern, begins, text, start))
    found.sort(key=lambda pair: pair[0])
    out, resume = [], start
    for begin, m in found:
        if begin >= resume:
            out.append(m)
            resume = m.end()
    return out


_WARGOAL = re.compile(r'wargoaldata_actor="([A-Z0-9]{3})"\s+wargoaldata_recipient="([A-Z0-9]{3})"'
                      r'(?:\s+states=\{([^}]*)\})?\s+type=([A-Za-z0-9_]+)')


def _from(pattern: re.Pattern, literal: str, text: str, start: int = 0):
    """``pattern.finditer(text, start)``, for a pattern whose every match begins with
    ``literal``. Where the literal is, ``str.find`` says, several times as fast over a save as
    the pattern's own search; the pattern is tried only there, and after a match from its end
    on, as finditer goes on."""
    at = text.find(literal, start)
    while at >= 0:
        m = pattern.match(text, at)
        if m is None:
            at = text.find(literal, at + 1)
        else:
            yield m
            at = text.find(literal, max(m.end(), at + 1))

_WAR = "war_relation={"
#: save (hooks.save_stamp) -> its facts, for hooks.SAVES_KEPT saves.
_CACHE: dict[tuple, SaveFacts] = hooks.per_save({})


def read_save(text: str) -> SaveFacts:
    """The facts a conference is made of, from a text save."""
    facts = SaveFacts()
    m = re.search(r'(?m)^date="?([0-9.]+)', text)
    facts.date = m.group(1) if m else ""
    m = sg.line_search(text, _CONFERENCE_BODY, _CONFERENCE_LINE)
    facts.conference = _block(text, m.end() - 1).strip() if m else ""
    seen = set()
    at = text.find(_WAR)
    while at >= 0:
        war = _war(_block(text, at + len(_WAR) - 1))
        if war and (war.first, war.second) not in seen:
            seen.add((war.first, war.second))
            facts.wars.append(war)
        at = text.find(_WAR, at + len(_WAR))
    state = None
    for m in _STATE_LINE.finditer(_section(text, "states")):
        if m.group(1):
            state = m.group(1)
            facts.states[state] = ("", "")
        elif state:
            owner, controller = facts.states[state]
            if m.group(2) == "owner":
                facts.states[state] = (m.group(3), controller)
            else:
                facts.states[state] = (owner, m.group(3))
    tag = None
    # Not _section: a country block holds lines that start a column early (`}` at the start of
    # a line inside GER, 1.20 autosave of 1939), so the walk runs from ``countries={`` on; only
    # country blocks have ``cores``/``claims`` two tabs in.
    start = sg.line_search(text, _COUNTRIES_BODY, _COUNTRIES_LINE)
    for m in _country_lines(text, start.end() if start else 0):
        if m.group(1):
            tag = m.group(1)
        elif tag:
            target = facts.cores if m.group(2) == "cores" else facts.claims
            target[tag] = set(m.group(3).split())
    found = set()
    for m in _from(_WARGOAL, 'wargoaldata_actor="', text):
        goal = Wargoal(m.group(1), m.group(2), m.group(4), tuple((m.group(3) or "").split()))
        key = (goal.actor, goal.recipient, goal.kind, goal.states)
        if key not in found:
            found.add(key)
            facts.wargoals.append(goal)
    return facts


def saved_aims(text: str, tag: str) -> dict:
    """The aim variables a text save holds for ``tag``'s peace aims: ``{"states": {state id:
    value}, "countries": {TAG: {"puppet"|"liberate"|"force_government": value}}, "only": value
    or None}``. 1.20 writes every variable name in lower case: ``llmb_pa_GER`` is saved as
    ``llmb_pa_ger`` (rehearsal 8's autosaves, where a search for ``llmb_pa_GER`` found nothing and
    the post looked lost), so names are matched without case. Flags keep their case."""
    var = state_var(tag).lower()
    suffixes = {COUNTRY_AIMS[k]: k for k in COUNTRY_AIMS}
    out: dict = {"states": {}, "countries": {}, "only": None}
    line = re.compile(rf"\n\t(?:(\d+)=\{{|\t\t{re.escape(var)}=(-?[\d.]+)[ \t\r]*(?=\r?\n))", re.I)
    state = None
    for m in line.finditer(_section(text, "states")):
        if m.group(1):
            state = m.group(1)
        elif state:
            out["states"][state] = float(m.group(2))
    start = sg.line_search(text, _COUNTRIES_BODY, _COUNTRIES_LINE)
    country = re.compile(rf"\n\t(?:([A-Z][A-Z0-9]{{2}})=\{{|\t\t{re.escape(var)}_([a-z]+)=(-?[\d.]+)"
                         r"[ \t\r]*(?=\r?\n))", re.I)
    owner = None
    end = sg.line_search(text, _KEY_BODY, _KEY_LINE, start.end()) if start else None
    for m in country.finditer(text, start.end() if start else 0, end.start() if end else len(text)):
        if m.group(1):
            owner = m.group(1).upper()
        elif owner:
            what, value = m.group(2).lower(), float(m.group(3))
            if what == "only" and owner == tag.upper():
                out["only"] = value
            elif what in suffixes:
                out["countries"].setdefault(owner, {})[suffixes[what]] = value
    return out


def save_facts(ctx) -> SaveFacts | None:
    path = ctx.save_path
    if path is None:
        return None
    key = hooks.save_stamp(ctx)     # the save the context's text is, not the file's stat (#905)
    held = _CACHE.get(key) if key is not None else None
    if held is not None:
        return held
    text = ctx.text()
    if not text.startswith("HOI4txt"):
        return None
    facts = read_save(text)
    if key is not None:
        hooks.make_room(_CACHE, key)    # a 70 MB save's facts are small, its text is not kept
        _CACHE[key] = facts
    return facts


# --- the game's rules -------------------------------------------------------------------------


@dataclass
class Rule:
    name: str
    kind: str              # "desire" or "cost"
    file: str
    types: tuple[str, ...]
    value: str             # ai_desire, or cost_multiplier
    enable: str
    category: str = ""


def rules(index) -> list[Rule]:
    """Every ``peace_ai_desires`` and ``peace_action_modifiers`` entry of the playset."""
    if index is None or not hasattr(index, "playset"):
        return []
    cached = getattr(index, "_peace_rules", None)
    if cached is not None:
        return cached
    out: list[Rule] = []
    for folder, top, kind, key in ((FOLDER, "peace_ai_desires", "desire", "ai_desire"),
                                   ("common/peace_conference/cost_modifiers", "peace_action_modifiers",
                                    "cost", "cost_multiplier")):
        for path in index.playset.layered(folder):
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
                doc = _Doc(text, strict=False)
            except (OSError, ValueError):
                continue
            for a, b in doc.blocks(0, len(text), top):
                for name, ra, rb in _children(doc, a, b):
                    types = doc.value(ra + 1, rb, "peace_action_type")
                    if types is None:
                        found = doc.blocks(ra + 1, rb, "peace_action_type")
                        types = text[found[0][0] + 1:found[0][1]] if found else ""
                    enable = doc.blocks(ra + 1, rb, "enable")
                    out.append(Rule(name, kind, path.name, tuple(types.split()),
                                    doc.value(ra + 1, rb, key) or "?",
                                    _flat(text[enable[0][0] + 1:enable[0][1]], 1200) if enable else "",
                                    doc.value(ra + 1, rb, "category") or ""))
    try:
        index._peace_rules = out
    except AttributeError:
        pass
    return out


def _tags_in(rule: Rule, known) -> set[str]:
    found = {t for t in _WORD_TAG.findall(rule.enable) if t not in _NOT_TAGS}
    return found & set(known) if known else found


_DEFINE = re.compile(r"^\s*(?:NDefines\.\w+\.)?(PEACE_[A-Z_]+)\s*=\s*(\{[^}]*\}|[^,\s]+)"
                     r"\s*,?\s*(?:--\s*(.*))?$", re.M)


def defines(index) -> dict[str, str]:
    """The peace defines that decide how a conference's score is split and contested. Read once
    per index, as ``rules`` is (#928); each caller gets its own copy."""
    out: dict[str, str] = {}
    if index is None or not hasattr(index, "playset"):
        return out
    cached = getattr(index, "_peace_defines", None)
    if isinstance(cached, dict):
        return dict(cached)
    for path in index.playset.layered("common/defines", "*.lua"):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for name, value, note in _DEFINE.findall(text):
            if name in DEFINES:
                note = " ".join(note.split())
                out[name] = " ".join(value.split()) + (f" ({note[:140]})" if note else "")
    try:
        index._peace_defines = dict(out)
    except AttributeError:
        pass
    return out


# --- the order --------------------------------------------------------------------------------


def _states(value, what: str, index) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise hooks.OrderError(f"{what} is a list of state ids, e.g. [64, 763]")
    out = []
    known = getattr(index, "states", None) or {}
    for item in value:
        text = str(item).strip()
        if not text.isdigit() and known and hasattr(index, "resolve_state"):
            found = index.resolve_state(text)
            if found is None:
                from .identifiers import ambiguous_state

                why = ambiguous_state(index, text)
                if why:
                    raise hooks.OrderError(f"{what}: {why}")
            text = found.id if found else text
        if not text.isdigit():
            raise hooks.OrderError(f"{what}: {item!r} is not a state id (a number)")
        if known and text not in known:
            raise hooks.OrderError(f"{what}: there is no state {text} in this game")
        if int(text) >= CELL:
            raise hooks.OrderError(f"{what}: state ids stop below {CELL}")
        if text not in out:
            out.append(text)
    if len(out) > 200:
        raise hooks.OrderError(f"{what}: at most 200 states")
    return out


def _tags(value, what: str, index, me: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise hooks.OrderError(f"{what} is a list of country tags, e.g. [\"POL\"]")
    known = getattr(index, "tags", None)
    out = []
    for item in value:
        tag = str(item).strip().upper()
        if not _TAG.match(tag):
            raise hooks.OrderError(f"{what}: {item!r} is not a country tag")
        if known and tag not in known:
            raise hooks.OrderError(f"{what}: there is no country {tag} in this game")
        if me and tag == me:
            raise hooks.OrderError(f"{what}: {tag} is your own country")
        if tag not in out:
            out.append(tag)
    return out


KEYS = ("take_states", "give_states", "puppet", "liberate", "force_government", "leave_states",
        "drop_states", "drop_countries", "only", "clear")
#: The keys that set or drop an aim (``only`` and ``clear`` are switches).
AIM_KEYS = ("take_states", "give_states", "puppet", "liberate", "force_government", "leave_states",
            "drop_states", "drop_countries")
#: The country aims: order key -> the suffix of the variable set on the target country.
COUNTRY_AIMS = {"puppet": "puppet", "liberate": "liberate", "force_government": "govt"}


def aims(args: dict, tag: str, index) -> dict:
    """The order's arguments checked and in one form (the same aims always read the same).
    ``tag`` empty: the posting country is not known (the live route checks it in the game)."""
    me = (tag or "").upper()
    if not isinstance(args, dict):
        raise hooks.OrderError("peace_aims takes an object of aims")
    for key in args:
        if key in UNSTEERABLE:
            raise hooks.OrderError(
                f"{key}: the game's peace AI has no desire for it (common/peace_conference/ai_peace "
                f"knows only {', '.join(TYPES)}), so it cannot be steered; the AI decides it itself")
        if key not in KEYS:
            raise hooks.OrderError(f"unknown aim {key!r}; known: {', '.join(KEYS)}")
    out: dict = {"take_states": _states(args.get("take_states"), "take_states", index)}
    give = args.get("give_states") or {}
    if not isinstance(give, dict):
        raise hooks.OrderError('give_states is {"TAG": [state ids]}: states for an ally or subject')
    out["give_states"] = {}
    for who, states in sorted(give.items()):
        target = _tags([who], "give_states", index, me)[0]
        found = _states(states, f"give_states {target}", index)
        if found:
            out["give_states"][target] = found
    for key in COUNTRY_AIMS:
        out[key] = _tags(args.get(key), key, index, me)
    out["leave_states"] = _states(args.get("leave_states"), "leave_states", index)
    out["drop_states"] = _states(args.get("drop_states"), "drop_states", index)
    out["drop_countries"] = _tags(args.get("drop_countries"), "drop_countries", index, me)
    wanted = set(out["take_states"])
    given: set[str] = set()
    for states in out["give_states"].values():
        twice = given & set(states)
        if twice:
            raise hooks.OrderError(f"give_states: state {sorted(twice)[0]} given to two countries")
        given |= set(states)
    if wanted & given:
        raise hooks.OrderError(f"state {sorted(wanted & given)[0]} both taken and given away")
    clash = set(out["leave_states"]) & (wanted | given)
    if clash:
        raise hooks.OrderError(f"states both wanted and left alone: {', '.join(sorted(clash))}")
    seen: dict[str, str] = {}
    for key in COUNTRY_AIMS:
        for t in out[key]:
            if t in seen:
                raise hooks.OrderError(f"{t} under both {seen[t]} and {key}: a country holds one aim")
            seen[t] = key
    dropped = set(out["drop_states"]) & (wanted | given | set(out["leave_states"]))
    dropped |= set(out["drop_countries"]) & {t for k in COUNTRY_AIMS for t in out[k]}
    if dropped:
        raise hooks.OrderError(f"both dropped and set in one order: {', '.join(sorted(dropped))}")
    only = args.get("only")
    if only is not None and not isinstance(only, bool):
        raise hooks.OrderError("only is true or false: true bids on nothing outside the aims in "
                               "force, false lifts that")
    out["only"] = only
    clear = args.get("clear", False)
    if not isinstance(clear, bool):
        raise hooks.OrderError("clear is true or false: true drops every peace aim set so far")
    out["clear"] = clear
    if not has_aims(out) and not clear and only is None:
        raise hooks.OrderError("no aim given: name states to take, give or leave alone, countries "
                               "to puppet, liberate or force a government on, aims to drop, "
                               "only: true/false, or clear: true to drop every aim set so far")
    return out


def has_aims(aim: dict) -> bool:
    return any(aim.get(k) for k in AIM_KEYS)


def tag_numbers(index) -> list[str]:
    """The countries ``give_states`` and the live op number, 1-based: every tag of the playset,
    sorted (the order of mb_ops' ``tags`` table). The installed files and the live posts read
    the same list, from the same playset."""
    return sorted({str(t).upper() for t in (getattr(index, "tags", None) or ())})


def _number(numbers: list[str], who: str) -> int:
    try:
        return numbers.index(who) + 1
    except ValueError:
        raise hooks.OrderError(f"give_states: {who} is not in this playset's country list, which "
                               "numbers the countries states are given to") from None


def state_var(tag: str) -> str:
    """The state variable of ``tag``'s aims: :data:`TAKE`, :data:`LEAVE` or ``GIVE + n``."""
    return f"{VAR}_{tag.upper()}"


def country_var(tag: str, key: str) -> str:
    """The variable on a target country: ``tag`` wants it puppeted, liberated or its government
    forced (``key`` an order key of :data:`COUNTRY_AIMS`)."""
    return f"{VAR}_{tag.upper()}_{COUNTRY_AIMS[key]}"


def only_var(tag: str) -> str:
    """On ``tag`` itself: 1 while ``only`` is on."""
    return f"{VAR}_{tag.upper()}_only"


@hooks.order(
    ORDER,
    "What you want from a peace conference; the game's AI bids for you there and pays each "
    "demand from your conference score as the game charges. take_states: [state ids] for you; "
    "give_states: {TAG: [state ids]} for an ally or subject; puppet / liberate / force_government: "
    "[tags]; leave_states: [state ids] never to bid on; drop_states / drop_countries: forget the "
    "aims set on these; only: true to bid on nothing outside the aims in force (false lifts it). "
    "Navies, reparations, demilitarised zones, resource rights and dismantling are not steerable "
    "(the AI decides them). Works while the game runs: aims add up, each order's aims stay in "
    "force beside the earlier ones, and a state or country named again takes its newest aim "
    "(a state left alone and then wanted is wanted); clear: true drops every aim set so far "
    "(with aims in the same order: these replace them). While the game runs one order carries "
    "at most 7 aims (a country you give states to takes one more); send more as several "
    "orders. Aims count only when a whole war ends in a peace conference: a country that "
    "capitulates is out of the fighting but its war goes on while its allies fight, and no "
    "conference is held for it until then, unless an event ends that war early (a white peace "
    "or a limited peace conference).",
    {"type": "object", "properties": {
        "take_states": {"type": "array", "items": {"type": ["integer", "string"]}},
        "give_states": {"type": "object"},
        "puppet": {"type": "array", "items": {"type": "string"}},
        "liberate": {"type": "array", "items": {"type": "string"}},
        "force_government": {"type": "array", "items": {"type": "string"}},
        "leave_states": {"type": "array", "items": {"type": ["integer", "string"]}},
        "drop_states": {"type": "array", "items": {"type": ["integer", "string"]}},
        "drop_countries": {"type": "array", "items": {"type": "string"}},
        "only": {"type": "boolean"},
        "clear": {"type": "boolean"}},
     # No one aim is required, but at least one is (aims() refuses an empty order).
     "required": [], "minProperties": 1})
def peace_aims(args: dict, tag: str, index) -> list[str]:
    """The plan's effect: the same variables the live op sets (:func:`live_cells`), in the same
    order: clear, drops, the aims, then ``only``."""
    me = tag.upper()
    aim = aims(args, me, index)
    var = state_var(me)
    out = [f"{CLEAR_EFFECT.format(tag=me)} = yes"] if aim["clear"] else []
    out += [f"{s} = {{ clear_variable = {var} }}" for s in aim["drop_states"]]
    out += [f"{t} = {{ " + " ".join(f"clear_variable = {country_var(me, k)}" for k in COUNTRY_AIMS)
            + " }" for t in aim["drop_countries"]]
    out += [f"{s} = {{ set_variable = {{ {var} = {TAKE} }} }}" for s in aim["take_states"]]
    out += [f"{s} = {{ set_variable = {{ {var} = {LEAVE} }} }}" for s in aim["leave_states"]]
    if aim["give_states"]:
        numbers = tag_numbers(index)
        for who, states in aim["give_states"].items():
            n = GIVE + _number(numbers, who)
            out += [f"{s} = {{ set_variable = {{ {var} = {n} }} }}" for s in states]
    for key in COUNTRY_AIMS:
        # one aim per country, the newest: the other two are cleared, as the live decoder does
        out += [f"{t} = {{ " + " ".join(f"clear_variable = {country_var(me, k)}" for k in COUNTRY_AIMS
                                         if k != key)
                + f" set_variable = {{ {country_var(me, key)} = 1 }} }}" for t in aim[key]]
    if aim["only"] is not None:
        out.append(f"set_variable = {{ {only_var(me)} = {int(aim['only'])} }}")
    return out


# --- the live op ------------------------------------------------------------------------------
#
# One post carries a whole order: a0 (``head``) the switches, a1..a7 (``c1``..``c7``) one aim
# each as ``kind * CELL + id`` (a state id, or a country's number in :func:`tag_numbers`). Every
# argument is carried, not branched on, so the op is one leaf in the country's op file, a call
# of ``llmb_<TAG>_peace_live``; the trees over states and countries are in the country's own
# scripted effects file (:func:`effects_file`), written at every live install.

#: The cell kinds, in the order :func:`live_cells` writes them.
K_TAKE, K_LEAVE, K_GIVE, K_DROP_STATE, K_TO, K_PUPPET, K_LIBERATE, K_GOVT, K_DROP_COUNTRY = range(1, 10)
#: ``head``: clear first, then only on or off.
H_CLEAR, H_ONLY_ON, H_ONLY_OFF = 1, 2, 4
#: Aims one post carries (a1..a7).
CELLS = 7
_COUNTRY_KINDS = {"puppet": K_PUPPET, "liberate": K_LIBERATE, "force_government": K_GOVT}
OP = "peace.aims"


def live_cells(aim: dict, index) -> tuple[int, list[int]]:
    """``(head, cells)`` for checked aims (:func:`aims`). Drops go first, then the states (a
    give is a ``K_TO`` cell naming the country, then its states), then the countries."""
    head = (H_CLEAR if aim.get("clear") else 0) + {True: H_ONLY_ON, False: H_ONLY_OFF}.get(
        aim.get("only"), 0)
    numbers = tag_numbers(index)
    cells = [K_DROP_STATE * CELL + int(s) for s in aim["drop_states"]]
    cells += [K_DROP_COUNTRY * CELL + _number(numbers, t) for t in aim["drop_countries"]]
    cells += [K_TAKE * CELL + int(s) for s in aim["take_states"]]
    cells += [K_LEAVE * CELL + int(s) for s in aim["leave_states"]]
    for who, states in aim["give_states"].items():
        cells.append(K_TO * CELL + _number(numbers, who))
        cells += [K_GIVE * CELL + int(s) for s in states]
    for key, kind in _COUNTRY_KINDS.items():
        cells += [kind * CELL + _number(numbers, t) for t in aim[key]]
    return head, cells


def live_args(args: dict, index, tag: str | None = None) -> dict:
    """A ``peace_aims`` order's arguments as the op's (``head``, ``c1``..``c7``), for
    ``mb_ops.normalise_order``. Already-translated arguments pass through. ``mb_ops.OpError``
    names what is wrong: the order's own refusal, or more aims than one post carries. ``tag``:
    the ordering country. The game has no branch for a country aim at itself, and would
    acknowledge one (#1191)."""
    from .mb_ops import NOT_LIVE_ITEM, OpError

    names = {"head", *(f"c{i}" for i in range(1, CELLS + 1))}
    if isinstance(args, dict) and set(args) == names:
        return dict(args)
    try:
        aim = aims(args, "", index)
        for key in (*COUNTRY_AIMS, "drop_countries"):
            if tag and tag.upper() in aim[key]:
                raise hooks.OrderError(f"{key}: {tag.upper()} is your own country")
        head, cells = live_cells(aim, index)
    except hooks.OrderError as exc:
        # marked not live, so Delivery reports it refused (ok false), not "goes into the plan"
        raise OpError(f"{ORDER} as given is {NOT_LIVE_ITEM}: {exc}") from None
    if len(cells) > CELLS:
        raise OpError(f"{ORDER} with {len(cells)} aims is {NOT_LIVE_ITEM}: one post carries at "
                      f"most {CELLS} (a country you give states to takes one more); send "
                      "them as several peace_aims orders, which add up")
    cells += [0] * (CELLS - len(cells))
    return {"head": head, **{f"c{i}": c for i, c in enumerate(cells, 1)}}


def _live_body(tag: str, args: dict) -> str:
    return f"{LIVE_EFFECT.format(tag=tag.upper())} = yes"


def _live_ops():
    from .mb_ops import VALUE_TABLE, Arg, LiveOp

    top = 10 * CELL - 1
    return [LiveOp("aims", (Arg("head", VALUE_TABLE, H_CLEAR + H_ONLY_ON + H_ONLY_OFF),
                            *(Arg(f"c{i}", VALUE_TABLE, top) for i in range(1, CELLS + 1))),
                   _live_body, order=ORDER)]


LIVE_OPS = _live_ops()


# --- the files --------------------------------------------------------------------------------


def _desire(name: str, types: str, enable: str, value: int) -> list[str]:
    return [f"\t{name} = {{", f"\t\tpeace_action_type = {types}", f"\t\tenable = {{ {enable} }}",
            f"\t\tai_desire = {value}", "\t}"]


def desires_file(tag: str, index) -> str:
    """``common/peace_conference/ai_peace/llmb_<TAG>_peace.txt``: the desires that read the aim
    variables. The same for every plan, so aims set while the game runs count at the next
    conference. Every entry starts with ``tag = <TAG>``: no other country's bids change."""
    me = tag.upper()
    var, gate = state_var(me), f"tag = {me}"
    body = _desire(f"llmb_{me}_take", "take_states",
                   f"{gate} FROM = {{ tag = {me} }} FROM.FROM.FROM = {{ check_variable = {{ {var} = "
                   f"{TAKE} }} }}", WANT)
    body += _desire(f"llmb_{me}_leave", "{ take_states puppet liberate force_government }",
                    f"{gate} FROM.FROM.FROM = {{ check_variable = {{ {var} = {LEAVE} }} }}", AVOID)
    # GIVE + n of the country itself too: a live post cannot refuse the poster's own tag, and a
    # state "given" to itself is wanted as a take
    for n, who in enumerate(tag_numbers(index), 1):
        body += _desire(f"llmb_{me}_give_{who}", "take_states",
                        f"{gate} FROM = {{ tag = {who} }} FROM.FROM.FROM = {{ check_variable = "
                        f"{{ {var} = {GIVE + n} }} }}", WANT)
    for key in COUNTRY_AIMS:
        body += _desire(f"llmb_{me}_{key}", key,
                        f"{gate} FROM = {{ check_variable = {{ {country_var(me, key)} = 1 }} }}", WANT)
    only = f"{gate} check_variable = {{ {only_var(me)} = 1 }}"
    # A state given to an ally is spared for any taker of the side but this country: the
    # desire to give it names the ally, but one entry per ally here would repeat them all.
    body += _desire(f"llmb_{me}_only_take", "take_states",
                    f"{only} NOT = {{ OR = {{ AND = {{ FROM = {{ tag = {me} }} FROM.FROM.FROM = {{ "
                    f"check_variable = {{ {var} = {TAKE} }} }} }} AND = {{ NOT = {{ FROM = {{ tag = "
                    f"{me} }} }} FROM.FROM.FROM = {{ check_variable = {{ {var} > {GIVE} }} }} }} }} }}",
                    AVOID)
    for key in COUNTRY_AIMS:
        body += _desire(f"llmb_{me}_only_{key}", key,
                        f"{only} NOT = {{ FROM = {{ check_variable = {{ {country_var(me, key)} = 1 }} "
                        "} }", AVOID)
    return (f"# WRITTEN by hoi4-harness (peace.py): {me}'s peace aims. The game reads it at launch.\n"
            f"# Each desire reads a variable the peace_aims order sets, in the plan or live: on a\n"
            f"# state {var} ({TAKE} take, {LEAVE} leave alone, {GIVE}+n give to country n of the\n"
            f"# playset's sorted tags), on a country {VAR}_{me}_puppet/_liberate/_govt = 1, and on\n"
            f"# {me} {only_var(me)} = 1. Unset, no desire is active.\n"
            "peace_ai_desires = {\n" + "\n".join(body) + "\n}\n")


def effects_file(tag: str, index) -> str:
    """``common/scripted_effects/llmb_<TAG>_peace.txt``: the clear effect, and the live op's
    decoder (the head, one cell, and the trees over states and countries)."""
    from .mb_ops import tree

    me = tag.upper()
    var, only = state_var(me), only_var(me)
    country = [country_var(me, k) for k in COUNTRY_AIMS]
    names = {k: f"llmb_{me}_peace_{k}" for k in ("head", "cell", "state", "country", "country_set")}
    clear = CLEAR_EFFECT.format(tag=me)
    out = [f"# WRITTEN by hoi4-harness (peace.py): {me}'s peace aims, cleared and set live (the",
           "# op peace.aims: a0 head, a1-a7 one aim each as kind * 100000 + id; docs/features/peace.md).",
           "# set_variable/subtract_from_variable/clear_variable: effects_documentation.md;",
           "# check_variable: triggers_documentation.md:2136; ROOT.var as a value: vanilla",
           "# events/TOA_Generic_Events.txt (ROOT.monroe_defender).",
           f"{clear} = {{",
           f"\tevery_state = {{ limit = {{ check_variable = {{ {var} > 0 }} }} clear_variable = {var} }}",
           "\tevery_possible_country = { limit = { OR = { "
           + " ".join(f"check_variable = {{ {v} > 0 }}" for v in country) + " } } "
           + " ".join(f"clear_variable = {v}" for v in country) + " }",
           f"\tset_variable = {{ {only} = 0 }}",
           "}",
           f"{LIVE_EFFECT.format(tag=me)} = {{",
           "\tset_variable = { llmb_pa_to = 0 }",
           "\tset_variable = { llmb_pa_c = llmb_mb_a0 }",
           f"\t{names['head']} = yes"]
    for i in range(1, CELLS + 1):
        out += [f"\tset_variable = {{ llmb_pa_c = llmb_mb_a{i} }}", f"\t{names['cell']} = yes"]
    out += ["}",
            f"{names['head']} = {{",
            "\tset_variable = { llmb_pa_on = 0 }",
            "\tset_variable = { llmb_pa_off = 0 }",
            *(f"\tif = {{ limit = {{ check_variable = {{ llmb_pa_c > {bit - 1} }} }} set_variable = "
              f"{{ {flag} = 1 }} subtract_from_variable = {{ llmb_pa_c = {bit} }} }}"
              for bit, flag in ((H_ONLY_OFF, "llmb_pa_off"), (H_ONLY_ON, "llmb_pa_on"))),
            f"\tif = {{ limit = {{ check_variable = {{ llmb_pa_c > 0 }} }} {clear} = yes }}",
            *(f"\tif = {{ limit = {{ check_variable = {{ {flag} > 0 }} }} set_variable = "
              f"{{ {only} = {value} }} }}" for flag, value in (("llmb_pa_on", 1), ("llmb_pa_off", 0))),
            "}",
            f"{names['cell']} = {{",
            # K_TO: the country the next K_GIVE cells give to, kept as GIVE + n
            f"\tif = {{ limit = {{ check_variable = {{ llmb_pa_c > {K_TO * CELL - 1} }} "
            f"check_variable = {{ llmb_pa_c < {(K_TO + 1) * CELL} }} }}",
            "\t\tset_variable = { llmb_pa_to = llmb_pa_c }",
            f"\t\tsubtract_from_variable = {{ llmb_pa_to = {K_TO * CELL - GIVE} }}",
            "\t}",
            f"\telse_if = {{ limit = {{ check_variable = {{ llmb_pa_c > {CELL - 1} }} "
            f"check_variable = {{ llmb_pa_c < {(K_DROP_STATE + 1) * CELL} }} }}",
            "\t\tset_variable = { llmb_pa_id = llmb_pa_c }"]
    states = ((K_TAKE, str(TAKE)), (K_LEAVE, str(LEAVE)), (K_GIVE, "llmb_pa_to"), (K_DROP_STATE, "0"))
    for i, (kind, value) in enumerate(states):
        word = "if" if i == 0 else "else_if"
        out.append(f"\t\t{word} = {{ limit = {{ check_variable = {{ llmb_pa_c < {(kind + 1) * CELL} }} }} "
                   f"set_variable = {{ llmb_pa_v = {value} }} "
                   f"subtract_from_variable = {{ llmb_pa_id = {kind * CELL} }} }}")
    out += [f"\t\t{names['state']} = yes",
            "\t}",
            f"\telse_if = {{ limit = {{ check_variable = {{ llmb_pa_c > {K_PUPPET * CELL - 1} }} "
            f"check_variable = {{ llmb_pa_c < {(K_DROP_COUNTRY + 1) * CELL} }} }}",
            "\t\tset_variable = { llmb_pa_id = llmb_pa_c }"]
    for i, kind in enumerate((K_PUPPET, K_LIBERATE, K_GOVT, K_DROP_COUNTRY)):
        word = "if" if i == 0 else "else_if"
        out.append(f"\t\t{word} = {{ limit = {{ check_variable = {{ llmb_pa_c < {(kind + 1) * CELL} }} }} "
                   f"set_variable = {{ llmb_pa_k = {kind} }} "
                   f"subtract_from_variable = {{ llmb_pa_id = {kind * CELL} }} }}")
    out += [f"\t\t{names['country']} = yes", "\t}", "}"]
    ids = sorted(int(s) for s in (getattr(index, "states", None) or {}) if str(s).isdigit())
    out += [f"{names['state']} = {{",
            *tree("llmb_pa_id", [(s, f"{s} = {{ set_variable = {{ {var} = ROOT.llmb_pa_v }} }}")
                                 for s in ids if s < CELL], "\t"),
            "}",
            f"{names['country']} = {{",
            *tree("llmb_pa_id", [(n, f"{t} = {{ {names['country_set']} = yes }}")
                                 for n, t in enumerate(tag_numbers(index), 1) if t != me], "\t"),
            "}",
            f"{names['country_set']} = {{"]
    for i, (key, kind) in enumerate(_COUNTRY_KINDS.items()):
        word = "if" if i == 0 else "else_if"
        others = " ".join(f"clear_variable = {country_var(me, k)}" for k in COUNTRY_AIMS if k != key)
        out.append(f"\t{word} = {{ limit = {{ ROOT = {{ check_variable = {{ llmb_pa_k = {kind} }} }} }} "
                   f"{others} set_variable = {{ {country_var(me, key)} = 1 }} }}")
    out += ["\telse = { " + " ".join(f"clear_variable = {v}" for v in country) + " }", "}", ""]
    return "\n".join(out)


def files(index, tag: str) -> dict[str, str]:
    """Both files for ``tag``: the desires and the effects."""
    me = tag.upper()
    return {DESIRES_FILE.format(tag=me): desires_file(me, index),
            EFFECTS_FILE.format(tag=me): effects_file(me, index)}


def install_live(mod_dir: Path, index, tag: str) -> list[Path]:
    """Write :func:`files` into ``mod_dir`` (baked.install_live_for, with the op files: the op's
    leaf calls ``llmb_<TAG>_peace_live``) and remove the clear effect of before 2d, which
    defined ``llmb_<TAG>_peace_clear`` too."""
    written = []
    for rel, text in files(index, tag).items():
        path = Path(mod_dir) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    old = Path(mod_dir) / OLD_CLEAR_FILE.format(tag=tag.upper())
    if old.exists():
        old.unlink()
    return written


@hooks.mod_files
def peace_files(index, tag: str, plan: dict, refused: list) -> dict[str, str]:
    """Every plan install writes both files, aims or none: aims can be set while the game runs."""
    return files(index, tag)


# --- the view ---------------------------------------------------------------------------------


def _name(index, state: str) -> str:
    info = (getattr(index, "states", None) or {}).get(state)
    return f"{info.name} ({state})" if info is not None and info.name else state


def _war_line(war: War, me: str) -> dict:
    them = war.second if war.first == me else war.first
    mine_cas, their_cas = war.casualties if war.first == me else war.casualties[::-1]
    return {"against": them, "since": ".".join(war.start.split(".")[:3]),
            "your_score": war.total(me), "their_score": war.total(them),
            "your_parts": {k: round(v, 1) for k, v in war.score.get(me, {}).items() if v},
            "provinces_you_took": war.captured.get(me, 0), "provinces_they_took": war.captured.get(them, 0),
            "casualties_you_took": mine_cas, "casualties_they_took": their_cas}


def _rules_ratio(index) -> float:
    return surrender.rules(index)[0]


def _rules_months(index) -> int:
    return surrender.rules(index)[1]


def overview(index, facts: SaveFacts, me: str, own: bool, viewer: str = "",
             person: str | None = None) -> dict:
    """``me``'s wars and holdings; ``viewer`` (the model's country) sees only the war goals that
    involve it, as the diplomacy screen shows them (``me``'s own when it is the viewer)."""
    me = me.upper()
    viewer = (viewer or me).upper()
    out: dict = {"view": "peace", "country": me, "date": facts.date}
    if facts.conference:
        out["conference"] = ("a peace conference is under way in this save; its block, as saved: "
                             + _flat(facts.conference, 2500))
    else:
        out["conference"] = "none under way in the last save"
    wars = [w for w in facts.wars if me in (w.first, w.second)]
    out["wars"] = [_war_line(w, me) for w in wars]
    foes = facts.enemies(me)
    side = facts.side(me)

    def against_foes(t: str) -> float:
        return round(sum(w.total(t) for w in facts.wars if t in (w.first, w.second)
                         and (w.second if w.first == t else w.first) in foes), 1)

    totals = {t: against_foes(t) for t in side}
    whole = sum(totals.values())
    if foes:
        out["your_side"] = {
            "countries": sorted(side),
            "war_score_vs_your_enemies": dict(sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))),
            "your_share": round(totals.get(me, 0) / whole, 3) if whole else None,
            "note": ("the save's war score tallies (equipment, provinces, casualties, ...) against "
                     "your enemies; a conference hands out score by war participation, which "
                     "these make up")}
    held_by_side, lost = [], []
    for state, (owner, controller) in sorted(facts.states.items(), key=lambda kv: int(kv[0])):
        if controller and controller != owner:
            if owner == me:
                lost.append(f"{_name(index, state)} held by {controller}")
            elif controller in side and owner not in side:
                mark = ("your core" if state in facts.cores.get(me, set())
                        else "your claim" if state in facts.claims.get(me, set()) else "")
                held_by_side.append(f"{_name(index, state)} of {owner} held by {controller}"
                                    + (f" ({mark})" if mark else ""))
    out["states_your_side_holds"] = held_by_side[:MAX_ITEMS] + (
        [f"... {len(held_by_side) - MAX_ITEMS} more (id=<state id>)"]
        if len(held_by_side) > MAX_ITEMS else [])
    out["your_states_held_by_others"] = lost[:MAX_ITEMS] + (
        [f"... {len(lost) - MAX_ITEMS} more"] if len(lost) > MAX_ITEMS else [])
    out["wargoals"] = [f"{g.actor} -> {g.recipient}: {g.kind}"
                       + (f" (states {' '.join(g.states)})" if g.states else "")
                       for g in facts.wargoals
                       if me in (g.actor, g.recipient) and viewer in (g.actor, g.recipient)][:MAX_ITEMS]
    if own:
        view = surrender.war_view(facts, me, ratio=_rules_ratio(index), months=_rules_months(index),
                                  person=person)
        if view:
            out["conditional_surrender"] = view
        out.update(rules_summary(index, me))
    out["how"] = _HOW
    return out


_HOW = ("id=TAG: another country's wars and holdings; id=rules: every AI desire; id=costs: every "
        "cost modifier; id=<rule name>: one rule in full; id=<state id>: one state. Set your aims "
        "with the peace_aims order (the AI bids for you at the conference)")


def _rules_of(index, me: str) -> tuple[list[str], int]:
    """(the lines of the rules that name ``me``, how many desires name no country), found once
    per index and country: every rule's text is searched for tags, and the peace page asked on
    every pass of the world tree (#928)."""
    kept = getattr(index, "_peace_named", None)
    if isinstance(kept, dict) and me in kept:
        return kept[me]
    all_rules = rules(index)
    known = getattr(index, "tags", None)
    named = [r for r in all_rules if me in _tags_in(r, known)]
    generic = [r for r in all_rules if r.kind == "desire" and not _tags_in(r, known)]
    lines = [f"{r.kind} {r.name} [{' '.join(r.types)}] "
             f"{'ai_desire' if r.kind == 'desire' else 'cost x'} {r.value}: "
             f"{_flat(r.enable, 160)}" for r in named][:20]
    lines += [f"... {len(named) - 20} more (id=rules, id=costs)"] if len(named) > 20 else []
    found = (lines, len(generic))
    if index is not None and hasattr(index, "playset"):       # as rules(): only a real index keeps
        try:
            if not isinstance(kept, dict):
                kept = index._peace_named = {}
            kept[me] = found
        except AttributeError:
            pass
    return found


def rules_summary(index, me: str) -> dict:
    lines, generic = _rules_of(index, me)
    return {
        "rules_naming_you": list(lines),
        "generic_desires": (f"{generic} desires that name no country (e.g. take_our_cores); "
                            "id=rules lists them, id=<rule name> shows one"),
        "how_the_ai_bids": ("each active desire's ai_desire is summed per peace action; 0 or less "
                            "and the AI does not take it. Cost modifiers multiply the price. Your "
                            f"peace_aims add {WANT} to what you want and {AVOID} to what you leave"),
        "defines": defines(index),
    }


def _state_view(index, facts: SaveFacts | None, state: str) -> dict:
    out: dict = {"view": "peace", "state": _name(index, state)}
    if facts is not None and state in facts.states:
        owner, controller = facts.states[state]
        out["owner"] = owner
        out["held_by"] = controller or owner
        out["core_of"] = sorted(t for t, s in facts.cores.items() if state in s)
        out["claimed_by"] = sorted(t for t, s in facts.claims.items() if state in s)
    word = re.compile(rf"state = {state}(?!\d)")
    out["rules_naming_it"] = [f"{r.kind} {r.name} [{' '.join(r.types)}] {r.value}"
                              for r in rules(index) if word.search(r.enable)][:40]
    return out


@hooks.view("peace", "the peace conference in the save, or what one would split (wars, war score, "
            "occupied states, war goals) and the rules the AI bids by; id=TAG, id=rules, "
            "id=costs, id=<rule name>, id=<state id>")
def peace_view(ctx, ident: str | None) -> dict:
    index, me = ctx.index, (ctx.tag or "").upper()
    ident = (ident or "").strip()
    if ident in ("rules", "costs"):
        kind = "desire" if ident == "rules" else "cost"
        found = [r for r in rules(index) if r.kind == kind]
        return {"view": "peace", ident: [f"{r.name} [{' '.join(r.types)}] {r.value}" for r in found][:300],
                "count": len(found), "what": "name [peace action types] " + (
                    "ai_desire" if kind == "desire" else "cost multiplier")}
    if ident.isdigit():
        return _state_view(index, save_facts(ctx), ident)
    by_name = [r for r in rules(index) if r.name == ident]
    if ident and by_name:
        return {"view": "peace", "rules": [{
            "name": r.name, "kind": r.kind, "file": r.file, "peace_action_type": list(r.types),
            "ai_desire" if r.kind == "desire" else "cost_multiplier": r.value,
            "category": r.category, "enable": r.enable} for r in by_name]}
    facts = save_facts(ctx)
    if facts is None:
        return {"error": "no text save has been read yet (the game autosaves monthly)"}
    tag = ident.upper() if _TAG.match(ident.upper() or "-") else me
    if not tag:
        return {"error": "no country"}
    known = set(getattr(index, "tags", None) or ()) | {o for o, _c in facts.states.values()} \
        | set(facts.cores)
    if ident and (not _TAG.match(ident.upper()) or tag not in known):
        return {"error": f"no country, rule or state {ident!r}", "how": _HOW}
    return overview(index, facts, tag, own=tag == me, viewer=me, person=(ctx.player or None))


@hooks.government
def peace_line(ctx) -> list[str]:
    world, me = ctx.world, (ctx.tag or "").upper()
    relations = getattr(world, "relations", None) or {}
    if not any(kind == "war_relation" and me in (a, b) for (kind, a, b) in relations):
        return []
    return ["- at a peace conference the game's AI bids for you; peace_aims orders say what it "
            "goes for (view peace: war score, occupied states, the rules). A capitulation is not "
            "a peace: a war ends when a whole side is out, a Conditional Surrender is accepted or "
            "an event ends it (a white peace, a limited conference), and only a conference "
            "makes your aims count (view peace: conditional_surrender)"]


_PEACE_LINE = re.compile(r"LLMB\|v\d+\|evt\|tag=(?P<a>[A-Z0-9]{3})\|other=(?P<b>[A-Z0-9]{3})\|"
                         r"kind=(?P<k>3[459])\|")


@hooks.news
def peace_news(line: str, tag: str) -> str | None:
    m = _PEACE_LINE.search(line)
    if not m or tag.upper() not in (m["a"], m["b"]):
        return None
    what = {"34": "began", "35": "ended", "39": "is about to begin"}[m["k"]]
    return f"peace conference {what}: {m['a']} (a winner) and {m['b']} (a loser)"
