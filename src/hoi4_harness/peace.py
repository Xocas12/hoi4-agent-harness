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
  countries to puppet, liberate or force a government on, states to leave alone, or only these).
  The order sets a flag of its own, ``llmb_peace_aims_<N>``, N a number naming these aims; the
  plan's mod file ``common/peace_conference/ai_peace/llmb_<TAG>_peace.txt`` adds desires gated on
  ``tag = <TAG>`` and that flag, so no other country's bids change. Aims accumulate (#394): each
  rule's aims stay in force beside the others' until a ``clear`` order (the scripted effect
  ``llmb_<TAG>_peace_clear`` in ``common/scripted_effects/llmb_<TAG>_peace_clear.txt``) clears
  every aims flag of the plan. Until #394 one flag value was replaced by the next order, so only
  the last rule's aims counted. The game loads every file of that folder (vanilla has 16, each its
  own ``peace_ai_desires``), so no game file is overridden.

Aims apply only when a whole war ends. A capitulation is not a peace: the country that
capitulates stays at war beside its allies (rehearsal 5: eight countries capitulated to GER and
none of GER's wars ended while ENG fought on), and a conference opens only when one whole side
is out or a war leader's conditional surrender is accepted (surrender.py).

Faithful: the AI still pays each action's cost from its own conference score, bids only for what
the game offers a winner, and contests as the game's AI does; ``ai_desire`` is the AI's want only
(documentation: "This affects AI behavior but not the cost"). Taking navies, reparations,
demilitarised zones, resource rights and dismantling industry have no ``peace_action_type`` in
``ai_peace``, so they are refused rather than faked.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import hooks, surrender
from .event_steer import _Doc, _flat
from .spirits import _children

#: The aims flag's prefix: each set of aims sets ``llmb_peace_aims_<N>``. Before #394 this was one
#: flag whose value named the aims in force; the clear effect still clears that old flag.
FLAG = "llmb_peace_aims"
ORDER = "peace_aims"
#: Where the clear effect is defined, and its name ({tag}).
CLEAR_EFFECT = "llmb_{tag}_peace_clear"
CLEAR_FILE = "common/scripted_effects/llmb_{tag}_peace_clear.txt"
FOLDER = "common/peace_conference/ai_peace"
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
    m = re.search(rf"(?m)^{re.escape(key)}=\{{", text)
    if not m:
        return ""
    end = re.compile(r"(?m)^[a-z_]+=").search(text, m.end())
    return text[m.end():end.start() if end else len(text)]


def _block(text: str, start: int) -> str:
    """The body of the block whose ``{`` is at or after ``start``."""
    open_at = text.find("{", start)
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
_WARGOAL = re.compile(r'wargoaldata_actor="([A-Z0-9]{3})"\s+wargoaldata_recipient="([A-Z0-9]{3})"'
                      r'(?:\s+states=\{([^}]*)\})?\s+type=([A-Za-z0-9_]+)')

_CACHE: dict[str, tuple[tuple, SaveFacts]] = {}


def read_save(text: str) -> SaveFacts:
    """The facts a conference is made of, from a text save."""
    facts = SaveFacts()
    m = re.search(r'(?m)^date="?([0-9.]+)', text)
    facts.date = m.group(1) if m else ""
    m = re.search(r"(?m)^peace_conference=\{", text)
    facts.conference = _block(text, m.end() - 1).strip() if m else ""
    seen = set()
    for m in re.finditer(r"war_relation=\{", text):
        war = _war(_block(text, m.end() - 1))
        if war and (war.first, war.second) not in seen:
            seen.add((war.first, war.second))
            facts.wars.append(war)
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
    start = re.search(r"(?m)^countries=\{", text)
    for m in _COUNTRY_LINE.finditer(text, start.end() if start else 0):
        if m.group(1):
            tag = m.group(1)
        elif tag:
            target = facts.cores if m.group(2) == "cores" else facts.claims
            target[tag] = set(m.group(3).split())
    found = set()
    for m in _WARGOAL.finditer(text):
        goal = Wargoal(m.group(1), m.group(2), m.group(4), tuple((m.group(3) or "").split()))
        key = (goal.actor, goal.recipient, goal.kind, goal.states)
        if key not in found:
            found.add(key)
            facts.wargoals.append(goal)
    return facts


def save_facts(ctx) -> SaveFacts | None:
    path = ctx.save_path
    if path is None:
        return None
    try:
        stat = Path(path).stat()
        key = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = None
    hit = _CACHE.get(str(path))
    if hit and key is not None and hit[0] == key:
        return hit[1]
    text = ctx.text()
    if not text.startswith("HOI4txt"):
        return None
    facts = read_save(text)
    _CACHE.clear()      # one save at a time: a 70 MB save's facts are small, its text is not kept
    _CACHE[str(path)] = (key, facts)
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
    """The peace defines that decide how a conference's score is split and contested."""
    out: dict[str, str] = {}
    if index is None or not hasattr(index, "playset"):
        return out
    for path in index.playset.layered("common/defines", "*.lua"):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for name, value, note in _DEFINE.findall(text):
            if name in DEFINES:
                note = " ".join(note.split())
                out[name] = " ".join(value.split()) + (f" ({note[:140]})" if note else "")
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
            text = found.id if found else text
        if not text.isdigit():
            raise hooks.OrderError(f"{what}: {item!r} is not a state id (a number)")
        if known and text not in known:
            raise hooks.OrderError(f"{what}: there is no state {text} in this game")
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
        if tag == me:
            raise hooks.OrderError(f"{what}: {tag} is your own country")
        if tag not in out:
            out.append(tag)
    return out


KEYS = ("take_states", "give_states", "puppet", "liberate", "force_government", "leave_states", "only",
        "clear")
AIM_KEYS = ("take_states", "give_states", "puppet", "liberate", "force_government", "leave_states")


def aims(args: dict, tag: str, index) -> dict:
    """The order's arguments checked and in one form (the same aims always read the same)."""
    me = tag.upper()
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
        out["give_states"][target] = _states(states, f"give_states {target}", index)
    for key in ("puppet", "liberate", "force_government"):
        out[key] = _tags(args.get(key), key, index, me)
    out["leave_states"] = _states(args.get("leave_states"), "leave_states", index)
    clash = set(out["leave_states"]) & (set(out["take_states"])
                                        | {s for v in out["give_states"].values() for s in v})
    if clash:
        raise hooks.OrderError(f"states both wanted and left alone: {', '.join(sorted(clash))}")
    out["only"] = bool(args.get("only"))
    clear = args.get("clear", False)
    if not isinstance(clear, bool):
        raise hooks.OrderError("clear is true or false: true drops every peace aim set so far")
    if not any(out[k] for k in AIM_KEYS):
        if clear and not out["only"]:
            return {"clear": True}
        raise hooks.OrderError("no aim given: name states to take, countries to puppet, liberate "
                               "or force a government on, or states to leave alone (or clear: true "
                               "to drop every aim set so far)")
    if clear:
        out["clear"] = True
    return out


def has_aims(aim: dict) -> bool:
    return any(aim.get(k) for k in AIM_KEYS)


def flag(aim: dict) -> str:
    """The flag that puts these aims in force: ``llmb_peace_aims_<N>``."""
    return f"{FLAG}_{number(aim)}"


def number(aim: dict) -> int:
    """The number naming these aims, the same on every compile (1 to 2**20). ``clear`` is not part
    of the aims: the same aims with and without it are one set."""
    aim = {k: v for k, v in aim.items() if k != "clear"}
    text = json.dumps(aim, sort_keys=True, separators=(",", ":"))
    return int(hashlib.sha1(text.encode("utf-8")).hexdigest()[:5], 16) + 1


@hooks.order(
    ORDER,
    "What you want from a peace conference; the game's AI bids for you there and pays each "
    "demand from your conference score as the game charges. take_states: [state ids] for you; "
    "give_states: {TAG: [state ids]} for an ally or subject; puppet / liberate / force_government: "
    "[tags]; leave_states: [state ids] never to bid on; only: true to bid on nothing else (nothing "
    "outside all the aims in force). Navies, reparations, demilitarised zones, "
    "resource rights and dismantling are not steerable (the AI decides them). Aims add up: each "
    "peace_aims order's aims stay in force beside the earlier ones; clear: true drops every aim "
    "set so far (with aims in the same order: these replace them). A state one order leaves "
    "alone stays left alone while that order is in force, whatever a later order wants: to take "
    "it, clear: true with the new aims. Aims count only when a whole "
    "war ends in a peace conference: a country that capitulates is out of the fighting but its "
    "war goes on while its allies fight, and no conference is held for it until then.",
    {"type": "object", "properties": {
        "take_states": {"type": "array", "items": {"type": ["integer", "string"]}},
        "give_states": {"type": "object"},
        "puppet": {"type": "array", "items": {"type": "string"}},
        "liberate": {"type": "array", "items": {"type": "string"}},
        "force_government": {"type": "array", "items": {"type": "string"}},
        "leave_states": {"type": "array", "items": {"type": ["integer", "string"]}},
        "only": {"type": "boolean"},
        "clear": {"type": "boolean"}},
     # No one aim is required, but at least one is (aims() refuses an empty order).
     "required": [], "minProperties": 1})
def peace_aims(args: dict, tag: str, index) -> list[str]:
    aim = aims(args, tag, index)
    out = [f"{CLEAR_EFFECT.format(tag=tag.upper())} = yes"] if aim.get("clear") else []
    if has_aims(aim):
        out.append(f"set_country_flag = {flag(aim)}")
    return out


def _or(conditions: list[str]) -> str:
    return conditions[0] if len(conditions) == 1 else "OR = { " + " ".join(conditions) + " }"


def _state_set(states: list[str]) -> str:
    return "FROM.FROM.FROM = { " + _or([f"state = {s}" for s in states]) + " }"


def _takes(me: str, aim: dict) -> list[tuple[str, list[str]]]:
    return [(me, aim["take_states"])] + sorted(aim["give_states"].items())


def _wanted(me: str, aim: dict, key: str) -> list[str]:
    """The conditions naming what ``aim`` wants for one action type (``take_states`` or a tag list)."""
    if key == "take_states":
        return [f"AND = {{ FROM = {{ tag = {who} }} {_state_set(states)} }}"
                for who, states in _takes(me, aim) if states]
    return [f"FROM = {{ tag = {t} }}" for t in aim[key]]


def desires(tag: str, aim: dict, others: list[dict] | None = None) -> list[str]:
    """The ``peace_ai_desires`` entries for one set of aims, each gated on the country and the
    aims' flag. ``others``: the plan's other sets of aims; ``only`` spares what any of them in
    force wants (aims add up, #394)."""
    me, n = tag.upper(), number(aim)
    gate = f"tag = {me} has_country_flag = {flag(aim)}"
    out: list[tuple[str, str, str, int]] = []
    takes = _takes(me, aim)
    for who, states in takes:
        if states:
            out.append((f"take_{who}", "take_states",
                        f"FROM = {{ tag = {who} }} {_state_set(states)}", WANT))
    for key in ("puppet", "liberate"):
        if aim[key]:
            out.append((key, key, "FROM = { " + _or([f"tag = {t}" for t in aim[key]]) + " }", WANT))
    # force_government: FROM is the country the government is forced on, as vanilla reads it
    # (ai_peace/00_misc.txt democracy_force_government_on_austria `ROOT.FROM = { tag = AUS }`,
    # cost_modifiers/00_generic_peace.txt democracy_force_government_on_evil_* `ROOT.FROM`); FROM.FROM
    # is the state's owner before, which is another country when the target was annexed.
    if aim["force_government"]:
        out.append(("force_government", "force_government",
                    "FROM = { " + _or([f"tag = {t}" for t in aim["force_government"]]) + " }", WANT))
    if aim["leave_states"]:
        out.append(("leave", "{ take_states puppet liberate force_government }",
                    _state_set(aim["leave_states"]), AVOID))
    if aim["only"]:
        others = [o for o in (others or []) if has_aims(o) and number(o) != n]
        for key in ("take_states", "puppet", "liberate", "force_government"):
            wanted = _wanted(me, aim, key)
            # What another set of aims wants is spared while that set is in force.
            for other in others:
                theirs = _wanted(me, other, key)
                if theirs:
                    wanted.append(f"AND = {{ has_country_flag = {flag(other)} {_or(theirs)} }}")
            cond = f"NOT = {{ {_or(wanted)} }}" if wanted else "always = yes"
            out.append(("only_take" if key == "take_states" else f"only_{key}", key, cond, AVOID))
    lines = []
    for name, types, cond, desire in out:
        lines += [f"\tllmb_{me}_{n}_{name} = {{",
                  f"\t\tpeace_action_type = {types}",
                  f"\t\tenable = {{ {gate} {cond} }}",
                  f"\t\tai_desire = {desire}",
                  "\t}"]
    return lines


def _distinct(aims_list: list[dict]) -> list[dict]:
    out, seen = [], set()
    for aim in aims_list:
        n = number(aim)
        if has_aims(aim) and n not in seen:
            seen.add(n)
            out.append(aim)
    return out


def mod_file(tag: str, aims_list: list[dict]) -> str:
    me = tag.upper()
    found = _distinct(aims_list)
    body = []
    for aim in found:
        body += desires(me, aim, found)
    return (f"# WRITTEN by hoi4-harness (peace.py): {me}'s peace aims from its plan. The game reads it "
            "at launch.\n# Each desire is gated on the country's tag and the flag of its set of "
            f"aims ({FLAG}_<N>), which the plan's peace_aims order sets.\n"
            "# Aims add up: every set whose flag is set is in force; a clear order clears them all.\n"
            "peace_ai_desires = {\n" + "\n".join(body) + "\n}\n")


def clear_file(tag: str, aims_list: list[dict]) -> str:
    """The scripted effect a ``clear`` order runs: clears the flag of every set of aims in the
    plan, and the one flag of before #394 (clr_country_flag: effects_documentation.md)."""
    me = tag.upper()
    lines = [f"\tclr_country_flag = {flag(a)}" for a in _distinct(aims_list)]
    lines.append(f"\tclr_country_flag = {FLAG}")
    return (f"# WRITTEN by hoi4-harness (peace.py): clears {me}'s peace aims (a peace_aims order "
            "with clear: true).\n"
            f"{CLEAR_EFFECT.format(tag=me)} = {{\n" + "\n".join(lines) + "\n}\n")


def plan_aims(plan: dict, tag: str, index) -> list[dict]:
    out = []
    for rule in (plan or {}).get("rules") or []:
        for action in (rule or {}).get("do") or []:
            if isinstance(action, dict) and action.get("name") == ORDER:
                args = action.get("arguments") or {}
                if not isinstance(args, dict):
                    continue      # refused by the compiler; must not cost the other rules' aims
                try:
                    out.append(aims(dict(args), tag, index))
                except hooks.OrderError:
                    continue      # the compiler already refused it and said why
    return out


def clashes(aims_list: list[dict]) -> list[str]:
    """States one set of aims leaves alone and another wants: while both are in force the leave
    (AVOID) outweighs the want (WANT), so the want does nothing. aims() refuses such a clash inside
    one order; this finds it between orders (#394)."""
    found = _distinct(aims_list)
    out = []
    for leave in found:
        for want in found:
            if want is leave or want.get("clear"):
                continue          # a want given with clear: true drops the leave when it runs
            wanted = set(want["take_states"]) | {s for v in want["give_states"].values() for s in v}
            both = sorted(set(leave["leave_states"]) & wanted, key=lambda x: (len(x), x))
            if both:
                out.append(f"{ORDER}: state{'s' if len(both) > 1 else ''} {', '.join(both)} wanted by "
                           f"one order and left alone by another; while both are in force the leave "
                           f"({AVOID}) outweighs the want ({WANT}) and the AI never bids for "
                           f"{'them' if len(both) > 1 else 'it'}. To take "
                           f"{'them' if len(both) > 1 else 'it'}, give the new aims with clear: true")
    return out


@hooks.mod_files
def peace_files(index, tag: str, plan: dict, refused: list) -> dict[str, str]:
    found = plan_aims(plan, tag, index)
    if not found:
        return {}
    refused.extend(clashes(found))
    me = tag.upper()
    out = {CLEAR_FILE.format(tag=me): clear_file(me, found)}
    if any(has_aims(a) for a in found):
        out[f"{FOLDER}/llmb_{me}_peace.txt"] = mod_file(me, found)
    return out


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
            "war_score_vs_your_enemies": dict(sorted(totals.items(), key=lambda kv: -kv[1])),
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


def rules_summary(index, me: str) -> dict:
    all_rules = rules(index)
    known = getattr(index, "tags", None)
    named = [r for r in all_rules if me in _tags_in(r, known)]
    generic = [r for r in all_rules if r.kind == "desire" and not _tags_in(r, known)]
    return {
        "rules_naming_you": [f"{r.kind} {r.name} [{' '.join(r.types)}] "
                             f"{'ai_desire' if r.kind == 'desire' else 'cost x'} {r.value}: "
                             f"{_flat(r.enable, 160)}" for r in named][:20]
        + ([f"... {len(named) - 20} more (id=rules, id=costs)"] if len(named) > 20 else []),
        "generic_desires": (f"{len(generic)} desires that name no country (e.g. take_our_cores); "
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
            "a peace: a conference opens only when a whole side is out or a Conditional Surrender "
            "is accepted, and only then do your aims count (view peace: conditional_surrender)"]


_PEACE_LINE = re.compile(r"LLMB\|v\d+\|evt\|tag=(?P<a>[A-Z0-9]{3})\|other=(?P<b>[A-Z0-9]{3})\|"
                         r"kind=(?P<k>3[459])\|")


@hooks.news
def peace_news(line: str, tag: str) -> str | None:
    m = _PEACE_LINE.search(line)
    if not m or tag.upper() not in (m["a"], m["b"]):
        return None
    what = {"34": "began", "35": "ended", "39": "is about to begin"}[m["k"]]
    return f"peace conference {what}: {m['a']} (a winner) and {m['b']} (a loser)"
