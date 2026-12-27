"""War goals, claims, cores and pending diplomatic requests, as a player sees them.

What the save holds (checked 12-16 on 1.20.2 text saves, 1936-1942, see
docs/features/diplomacy-claims.md):

* ``countries/<A>/diplomacy/wargoals/<type>={ id={..} wargoaldata_actor="A"
  wargoaldata_recipient="B" states={..} puppets={..} type=<type> expire="date" }``: the war goals
  A holds. ``expire`` is set on a justified goal (it lapses); goals from focuses and civil wars
  have none. ``countries/<A>/diplomacy/available_wargoals/wargoal={ id=.. }`` lists the goals A can
  declare a war with now (on the real save, the ones on countries A was not yet at war with).
* ``countries/<A>/cores={ state ids }`` and ``countries/<A>/claims={ state ids }``.
* ``countries/<B>/incoming_diplomatic_action/<n>={ id={..} <action>={ actor="A" recipient="B"
  date=".." } }``: a request A made that B has not answered (real saves: market access
  requests a human sent to an AI country, unanswered for over a year; a call to arms).

A justification in progress is not in any save looked at; the game fires
``on_justifying_wargoal_pulse`` (ROOT the justifier, FROM the target) every day while it runs. The
mod file below logs it, once a week per pair, when the model's country is either side, and every
war declaration anywhere (``on_declare_war``, ROOT the declarer, FROM the target). The news
parser turns those lines into notes (a declaration between others is a key event, "war: ..."),
and remembers the pairs for the view and the header; the war ledger lists the wars between
others (war_ledger.py).
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from . import game_calendar, hooks

PLUGIN = "diplomacy_claims"
#: A pulse is logged once per this many days per pair (the flag's ``days``).
PULSE_DAYS = 7
#: No pulse for this long: the justification is over (won, or dropped).
ENDED_AFTER_DAYS = 10
MAX_LIST = 40

_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[{}=]|[^\s{}="]+')
_COUNTRY = re.compile(r"\n\t([A-Z][A-Z0-9]{2})=\{")
_COUNTRY_BODY = re.compile(r"\t([A-Z][A-Z0-9]{2})=\{")       # _COUNTRY from the line's tab on
_TOP_END = re.compile(r"\n\}\r?\n[a-z_]+=")
_STAMP = re.compile(r"^\[[^\]]*\]\[(?P<y>\d{4})\.(?P<m>\d{1,2})\.(?P<d>\d{1,2})")
_JUSTIFY = re.compile(r"LLMB\|v\d+\|justify\|for=(?P<me>[A-Z0-9]{3})\|tag=(?P<a>[A-Z0-9]{3})"
                      r"\|target=(?P<b>[A-Z0-9]{3})")
_DECLARE = re.compile(r"LLMB\|v\d+\|declare\|for=(?P<me>[A-Z0-9]{3})\|tag=(?P<a>[A-Z0-9]{3})"
                      r"\|target=(?P<b>[A-Z0-9]{3})")
_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")


# --- the save ------------------------------------------------------------------------------

@dataclass
class WarGoal:
    actor: str
    target: str
    type: str
    states: list[str] = field(default_factory=list)
    puppets: list[str] = field(default_factory=list)
    expire: str = ""
    available: bool = False


@dataclass
class Request:
    action: str
    actor: str
    recipient: str
    date: str


@dataclass(frozen=True)
class Access:
    """``countries/<first>/diplomacy/active_relations/<second>/<kind>={ first second start_date }``
    (or ``offer_<kind>`` with the two the other way round, ``_RELATION_KEYS``): ``first`` has the
    right in ``second`` (docking at its ports, basing planes at its air bases,
    crossing its land). The save stores each pair once, in ``first``'s block (1.20 autosave of
    1941.5.1: 68 docking, 37 air base and 8 military access pairs, all so)."""
    kind: str
    first: str
    second: str
    since: str = ""


@dataclass
class Diplomacy:
    date: str = ""
    goals: list[WarGoal] = field(default_factory=list)
    cores: dict[str, list[str]] = field(default_factory=dict)
    claims: dict[str, list[str]] = field(default_factory=dict)
    requests: list[Request] = field(default_factory=list)
    access: list[Access] = field(default_factory=list)
    #: The save's ``game_unique_id``: two saves with different ids are different games.
    game: str = ""


#: The access rights read from each country's relations (parity D6).
ACCESS_KINDS = ("military_access", "docking_rights", "air_base_access")
ACCESS_LABEL = {"military_access": "military access", "docking_rights": "docking rights",
                "air_base_access": "air base access"}
#: Relation key -> (the right, whether first and second swap). An offered right is stored as
#: ``offer_<kind>={ first=<giver> second=<holder> }`` in the giver's block (IRQ's
#: offer_air_base_access to ENG, 1936.1.1, in every 1.20 save looked at).
_RELATION_KEYS = {**{k: (k, False) for k in ACCESS_KINDS}, **{f"offer_{k}": (k, True) for k in ACCESS_KINDS}}
#: A request's action (the engine's names, 1.20 exe strings) -> the right it asks for, and whether
#: the actor (an ask) or the recipient (an offer) would hold it.
REQUEST_RIGHT = {
    "military_access": ("military_access", "actor"), "docking_rights": ("docking_rights", "actor"),
    "air_base_access": ("air_base_access", "actor"),
    "offer_military_access": ("military_access", "recipient"),
    "offer_docking_rights": ("docking_rights", "recipient"),
    "offer_air_base_access": ("air_base_access", "recipient"),
}
_PAIR = re.compile(r'first="?([A-Z][A-Z0-9]{2})"?\s+second="?([A-Z][A-Z0-9]{2})"?'
                   r'(?:\s+start_date="?([0-9.]+))?')


def _block(text: str, start: int) -> tuple[list, int]:
    """The ``{ ... }`` opening at ``start`` as ``[(key or None, value)]`` (value a str or a nested
    list), and the position after its ``}``."""
    stack: list[list] = [[]]
    pending: str | None = None
    pos = start
    for m in _TOKEN.finditer(text, start):
        token, pos = m.group(), m.end()
        if token == "=":
            continue
        if token == "{":
            child: list = []
            stack[-1].append((pending, child))
            stack.append(child)
            pending = None
        elif token == "}":
            stack.pop()
            pending = None
            if len(stack) == 1:
                break
        elif text[m.end():m.end() + 4].lstrip()[:1] == "=":
            pending = token.strip('"')
        else:
            stack[-1].append((pending, token.strip('"')))
            pending = None
    root = stack[0]
    return (root[0][1] if root and isinstance(root[0][1], list) else []), pos


def _get(block: list, key: str):
    return next((v for k, v in block if k == key), None)


def _ids(block) -> list[str]:
    return [v for k, v in block if k is None and isinstance(v, str)] if isinstance(block, list) else []


def _goal_id(block) -> str:
    inner = _get(block, "id")
    return str(_get(inner, "id")) if isinstance(inner, list) else ""


def _country_spans(text: str) -> list[tuple[str, int, int]]:
    start = text.find("\ncountries={")
    if start < 0:
        return []
    # A "}" at column 0 followed by the next top-level key closes it (some inner lists put a lone
    # "}" at column 0 too).
    end_match = _TOP_END.search(text, start + 12)
    end = end_match.start() if end_match else len(text)
    from .adapters import savegame as sg

    found = sg.line_matches(text, _COUNTRY_BODY, "\t", start, end, lead=1)      # #637
    if found is not None:
        heads = [(m.group(1), m.start() - 1) for m in found]
    else:
        heads = [(m.group(1), m.start()) for m in _COUNTRY.finditer(text, start, end)]
    return [(tag, a, heads[i + 1][1] if i + 1 < len(heads) else end)
            for i, (tag, a) in enumerate(heads)]


def _find(text: str, needle: str, start: int, end: int) -> int:
    """Where the ``{`` of ``needle`` is (needle ends with it), or -1. str.find, not a regex:
    a 70 MB save took 7 s with ``^``-anchored patterns."""
    at = text.find(needle, start, end)
    return at + len(needle) - 1 if at >= 0 else -1


def parse(text: str) -> Diplomacy:
    """The war goals, cores, claims and pending requests of every country in a save's text."""
    if not text.startswith("HOI4txt"):
        # A binary or foreign file would parse as "no war goals anywhere": say so instead.
        raise ValueError("the save is not a plain-text HOI4 save (save_as_binary=no)")
    out = Diplomacy()
    if m := re.search(r'^date="?([0-9.]+)', text[:4000], re.M):
        out.date = m.group(1)
    if m := re.search(r'^game_unique_id="?([^"\s]+)', text[:8000], re.M):
        out.game = m.group(1)
    # Keys at a fixed depth: the save writes one tab per level.
    for tag, a, b in _country_spans(text):
        for needle, store in (("\n\t\tcores={", out.cores), ("\n\t\tclaims={", out.claims)):
            if (at := _find(text, needle, a, b)) >= 0:
                ids = _ids(_block(text, at)[0])
                if ids:
                    store[tag] = ids
        # Only the two war-goal lists of the diplomacy block: its relations are most of a save.
        if (start := _find(text, "\n\t\tdiplomacy={", a, b)) >= 0:
            close = text.find("\n\t\t}", start, b)
            end = close if close >= 0 else b
            listed = _find(text, "\n\t\t\tavailable_wargoals={", start, end)
            available = {str(_get(v, "id")) for k, v in (_block(text, listed)[0] if listed >= 0 else [])
                         if k == "wargoal" and isinstance(v, list)}
            for key, (kind, swap) in _RELATION_KEYS.items():
                needle = f"\n\t\t\t\t\t{key}={{"
                at = text.find(needle, start, end)
                while at >= 0:
                    body_end = text.find("}", at + len(needle), end)
                    if m := _PAIR.search(text, at + len(needle), body_end if body_end >= 0 else end):
                        first, second = (m.group(2), m.group(1)) if swap else (m.group(1), m.group(2))
                        out.access.append(Access(kind, first, second, m.group(3) or ""))
                    at = text.find(needle, at + len(needle), end)
            goals = _find(text, "\n\t\t\twargoals={", start, end)
            for kind, goal in (_block(text, goals)[0] if goals >= 0 else []):
                if not isinstance(goal, list):
                    continue
                out.goals.append(WarGoal(
                    actor=str(_get(goal, "wargoaldata_actor") or tag),
                    target=str(_get(goal, "wargoaldata_recipient") or "?"),
                    type=str(_get(goal, "type") or kind),
                    states=_ids(_get(goal, "states")), puppets=_ids(_get(goal, "puppets")),
                    expire=str(_get(goal, "expire") or ""),
                    available=_goal_id(goal) in available))
        if (at := _find(text, "\n\t\tincoming_diplomatic_action={", a, b)) >= 0:
            for _n, entry in _block(text, at)[0]:
                if not isinstance(entry, list):
                    continue
                for action, body in entry:
                    if action == "id" or not isinstance(body, list):
                        continue
                    out.requests.append(Request(
                        action=str(action), actor=str(_get(body, "actor") or "?"),
                        recipient=str(_get(body, "recipient") or tag),
                        date=str(_get(body, "date") or "")))
    return out


#: save (hooks.save_stamp) -> its diplomacy, for hooks.SAVES_KEPT saves.
_CACHE: dict[tuple, Diplomacy] = hooks.per_save({})
_CACHE_LOCK = threading.Lock()


def read(ctx: hooks.ViewContext) -> Diplomacy | None:
    """The newest save's diplomacy, parsed once per save file."""
    if ctx.save_path is None:
        return None
    path = Path(ctx.save_path)
    # the save the context's text is, not the file's stat (#905)
    mark = hooks.save_stamp(ctx) or (str(path), 0, 0)
    with _CACHE_LOCK:
        cached = _CACHE.get(mark)
        if cached is not None:
            return cached
    found = parse(ctx.text())
    with _CACHE_LOCK:
        hooks.make_room(_CACHE, mark)
        _CACHE[mark] = found
    return found


# --- save to save: replies to our requests, access granted to or by us (parity D6) ----------

#: Answers and access changes stay in the header and the proposals view this many game days after
#: the save that showed them (the game autosaves monthly).
REPLY_KEEP_DAYS = 45
#: Header lines at most.
REPLY_SHOWN = 5


@dataclass
class _Seen:
    date: str
    game: str
    #: (action, recipient) of the requests ``me`` sent that were waiting in that save.
    pending: set[tuple[str, str]]
    #: (kind, first, second) of the access rights ``me`` is in.
    access: set[tuple[str, str, str]]


#: The model's tag -> the last save diffed, and the answers and changes found (save date, text).
_SEEN: dict[str, _Seen] = {}
_REPLIES: dict[str, list[tuple[str, str]]] = {}
_SEEN_LOCK = threading.Lock()


def _date_key(stamp: str) -> tuple[int, ...]:
    """Year, month, day and hour: two saves of one day are ordered by the hour (review of #450)."""
    try:
        return tuple(int(x) for x in stamp.split(".")[:4])
    except ValueError:
        return ()


def _snapshot(diplo: Diplomacy, me: str) -> _Seen:
    return _Seen(diplo.date, diplo.game,
                 {(r.action, r.recipient) for r in diplo.requests if r.actor == me},
                 {(a.kind, a.first, a.second) for a in diplo.access if me in (a.first, a.second)})


def _replies(before: _Seen, now: _Seen, me: str) -> list[str]:
    """What a player was told between two saves: each request of ours that is no longer waiting,
    answered yes when the right it asks for is in force now and was not before (the save keeps no
    answer, only the request and the relation), and docking or air base access that began or
    ended with us on either side. Military access has its own daily mod line (k=access)."""
    out: list[str] = []
    told: set[tuple[str, str, str]] = set()
    for action, recipient in sorted(before.pending - now.pending):
        right = REQUEST_RIGHT.get(action)
        what = action.replace("_", " ")
        if right is None:
            out.append(f"{recipient} answered your {what} request, or it lapsed "
                       "(the save does not say which)")
            continue
        kind, holder = right
        key = (kind, me, recipient) if holder == "actor" else (kind, recipient, me)
        label = ACCESS_LABEL[kind]
        ask = f"your request for {label}" if holder == "actor" else f"your offer of {label}"
        if key in now.access and key not in before.access:
            out.append(f"{recipient} accepted {ask}")
            told.add(key)
        elif key in now.access:
            out.append(f"{recipient} answered {ask} (it was already in force)")
        else:
            out.append(f"{recipient} refused {ask}, or it lapsed: no {label} in force")
    for kind, first, second in sorted(now.access - before.access):
        if kind != "military_access" and (kind, first, second) not in told:
            label = ACCESS_LABEL[kind]
            out.append(f"{second} granted you {label}" if first == me else f"you granted {first} {label}")
    for kind, first, second in sorted(before.access - now.access):
        if kind != "military_access":
            label = ACCESS_LABEL[kind]
            out.append(f"your {label} in {second} ended" if first == me
                       else f"{first}'s {label} in your country ended")
    return out


def observe(diplo: Diplomacy, me: str) -> list[tuple[str, str]]:
    """Diff this save against the last one seen for ``me`` and return the answers and access
    changes still worth saying, ``(save date, text)``, newest last. The first save is the baseline;
    an older save (a game loaded) resets it and drops what was found after its date."""
    me = me.upper()
    now = _snapshot(diplo, me)
    with _SEEN_LOCK:
        before = _SEEN.get(me)
        kept = _REPLIES.setdefault(me, [])
        if before is not None and now.game and before.game and now.game != before.game:
            # Another game (a bench scenario after another, a new campaign): nothing to diff.
            kept.clear()
            before = None
        if before is not None and now.date and before.date and now.date != before.date:
            if _date_key(now.date) > _date_key(before.date):
                kept.extend((now.date, text) for text in _replies(before, now, me))
            else:
                kept[:] = [(d, t) for d, t in kept if _date_key(d) <= _date_key(now.date)]
        if before is None or now.date != before.date:
            _SEEN[me] = now
        if now.date:
            kept[:] = [(d, t) for d, t in kept
                       if 0 <= _gap(d, now.date) <= REPLY_KEEP_DAYS][-MAX_LIST:]
        return list(kept)


def _access_lines(diplo: Diplomacy, me: str) -> list[str]:
    """The access rights in force with us on either side, as the diplomacy screen lists them."""
    out = []
    for a in sorted(diplo.access, key=lambda a: (a.kind, a.first, a.second)):
        since = f" (since {'.'.join(a.since.split('.')[:3])})" if a.since else ""
        if a.first == me:
            out.append(f"you have {ACCESS_LABEL[a.kind]} in {a.second}{since}")
        elif a.second == me:
            out.append(f"{a.first} has {ACCESS_LABEL[a.kind]} in your country{since}")
    return out


# --- game.log: justifications and declarations ----------------------------------------------

@dataclass
class Justifying:
    actor: str
    target: str
    first: str
    last: str
    ended: bool = False


#: The model's tag -> (actor, target) -> what game.log said, and the newest date it showed.
JUSTIFYING: dict[str, dict[tuple[str, str], Justifying]] = {}
LOG_DATE: dict[str, str] = {}
_DECLARED: dict[str, set[tuple[str, str, str]]] = {}
_LOG_LOCK = threading.Lock()


def _day(stamp: str) -> int | None:
    try:
        y, m, d = (int(x) for x in stamp.split(".")[:3])
        return game_calendar.ymd_number(y, m, d)
    except ValueError:
        return None


def _gap(earlier: str, later: str) -> int:
    a, b = _day(earlier), _day(later)
    return b - a if a is not None and b is not None else 0


def _who(tag: str, me: str) -> str:
    return "you" if tag == me else tag


@hooks.news
def news(line: str, tag: str) -> str | None:
    """Justification started or ended (yours, or on you), and war declarations elsewhere."""
    me = tag.upper()
    stamp = _STAMP.match(line)
    today = f"{int(stamp['y'])}.{int(stamp['m'])}.{int(stamp['d'])}" if stamp else ""
    notes: list[str] = []
    with _LOG_LOCK:
        pairs = JUSTIFYING.setdefault(me, {})
        if today:
            LOG_DATE[me] = today
            for pair in pairs.values():
                if not pair.ended and _gap(pair.last, today) > ENDED_AFTER_DAYS:
                    pair.ended = True
                    notes.append(f"{_who(pair.actor, me)} stopped justifying a war goal on "
                                 f"{_who(pair.target, me)} (last seen {pair.last}): the goal "
                                 "is won or dropped; the claims view shows which")
        if m := _JUSTIFY.search(line):
            if m["me"] != me:
                return "; ".join(notes) or None
            key, when = (m["a"], m["b"]), today or LOG_DATE.get(me, "")
            known = pairs.get(key)
            if known is None or known.ended:
                pairs[key] = Justifying(m["a"], m["b"], when, when)
                if m["b"] == me:
                    notes.append(f"WARNING: {m['a']} is justifying a war goal on you (first seen {when}); "
                                 "it can declare war once it is done")
                else:
                    notes.append(f"you are justifying a war goal on {m['b']} (first seen {when})")
            else:
                known.last = when or known.last
        elif m := _DECLARE.search(line):
            if m["me"] == me and me not in (m["a"], m["b"]):
                # Once per declaration: a log read again repeats it, a later war on the same
                # country (after a peace) is news again.
                seen = _DECLARED.setdefault(me, set())
                key = (m["a"], m["b"], today or LOG_DATE.get(me, ""))
                if key not in seen:
                    seen.add(key)
                    # A key event (initiative._KEY_NOTE, "war:"): a war between two other
                    # countries can wake a speak turn. As "world news: ..." it was a speak-only
                    # note that aged out unread (rehearsal 5: SOV-FIN, ITA-GRE, JAP-USA). First
                    # in the note, so a justification ending on the same line does not hide it.
                    notes.insert(0, f"war: {m['a']} declared war on {m['b']}")
    return "; ".join(notes) or None


def justifying(me: str) -> list[Justifying]:
    """The justifications game.log showed that are still running."""
    me = me.upper()
    with _LOG_LOCK:
        today = LOG_DATE.get(me, "")
        return [Justifying(**vars(p)) for p in JUSTIFYING.get(me, {}).values()
                if not p.ended and not (today and _gap(p.last, today) > ENDED_AFTER_DAYS)]


# --- the mod file ---------------------------------------------------------------------------

def on_actions(tag: str) -> str:
    """The on_actions that log a justification touching ``tag`` (weekly per pair) and every
    declaration of war. Each line names ``tag`` (``for=``): another AI player's file logs its own."""
    tag = tag.upper()
    return (
        f"# hoi4-harness ({PLUGIN}): justifications and declarations of war, for {tag}'s news.\n"
        "on_actions = {\n"
        "\t# ROOT the justifier, FROM the target (00_on_actions.txt); fires daily.\n"
        "\ton_justifying_wargoal_pulse = {\n\t\teffect = {\n\t\t\tif = {\n"
        f"\t\t\t\tlimit = {{\n\t\t\t\t\tOR = {{ tag = {tag} FROM = {{ tag = {tag} }} }}\n"
        f"\t\t\t\t\tNOT = {{ has_country_flag = llmb_{tag}_justifying@FROM }}\n\t\t\t\t}}\n"
        f"\t\t\t\tset_country_flag = {{ flag = llmb_{tag}_justifying@FROM value = 1 "
        f"days = {PULSE_DAYS} }}\n"
        f'\t\t\t\tlog = "LLMB|v5|justify|for={tag}|tag=[ROOT.GetTag]|target=[FROM.GetTag]"\n'
        "\t\t\t}\n\t\t}\n\t}\n"
        "\t# FROM is the war target (00_on_actions.txt).\n"
        "\ton_declare_war = {\n\t\teffect = {\n"
        f'\t\t\tlog = "LLMB|v5|declare|for={tag}|tag=[ROOT.GetTag]|target=[FROM.GetTag]"\n'
        "\t\t}\n\t}\n}\n")


@hooks.mod_files
def files(index, tag: str, plan, refused) -> dict[str, str]:
    if not _TAG.match(str(tag).upper()):
        return {}
    return {f"common/on_actions/llmb_{tag.upper()}_claims.txt": on_actions(tag)}


# --- what the model reads -------------------------------------------------------------------

def _state_names(index, ids: list[str], limit: int = 12) -> str:
    states = getattr(index, "states", None) or {}
    names = []
    for ident in ids[:limit]:
        info = states.get(str(ident))
        names.append(f"{info.name} ({ident})" if info is not None and info.name else str(ident))
    more = f" +{len(ids) - limit} more" if len(ids) > limit else ""
    return ", ".join(names) + more


def _goal(goal: WarGoal, index, me: str) -> str:
    parts = [f"{_who(goal.actor, me)} -> {_who(goal.target, me)}: {goal.type}"]
    if goal.states:
        parts.append("states " + _state_names(index, goal.states, 6))
    if goal.puppets:
        parts.append("puppet " + ", ".join(goal.puppets))
    if goal.expire:
        parts.append("justified, expires " + ".".join(goal.expire.split(".")[:3]))
    if goal.available:
        parts.append("usable now")
    return parts[0] + (f" ({'; '.join(parts[1:])})" if len(parts) > 1 else "")


def _claimed_from(diplo: Diplomacy, tag: str) -> dict[str, list[str]]:
    """Other countries' claims on ``tag``'s cores: claimant -> state ids."""
    mine = set(diplo.cores.get(tag, []))
    out = {}
    for other, ids in diplo.claims.items():
        hit = [s for s in ids if s in mine and other != tag]
        if hit:
            out[other] = hit
    return out


def _country(diplo: Diplomacy, tag: str, me: str, index) -> dict:
    held = _capped([_goal(g, index, me) for g in diplo.goals if g.actor == tag])
    against = _capped([_goal(g, index, me) for g in diplo.goals if g.target == tag])
    out = {"country": tag, "war_goals_held": held or "none", "war_goals_against": against or "none",
           "cores": f"{len(diplo.cores.get(tag, []))} states",
           "claims": _state_names(index, diplo.claims.get(tag, []), 30) or "none"}
    on_cores = _claimed_from(diplo, tag)
    if on_cores:
        out["claims_on_its_cores"] = {t: _state_names(index, ids, 8) for t, ids in sorted(on_cores.items())}
    running = [j for j in justifying(me) if tag in (j.actor, j.target)]
    if running:
        out["justifying_now"] = [f"{_who(j.actor, me)} on {_who(j.target, me)} since {j.first}"
                                 for j in running]
    return out


def _state(diplo: Diplomacy, ident: str, index) -> dict:
    cores = sorted(t for t, ids in diplo.cores.items() if ident in ids)
    claims = sorted(t for t, ids in diplo.claims.items() if ident in ids)
    goals = sorted({f"{g.actor} -> {g.target} ({g.type})" for g in diplo.goals if ident in g.states})
    return {"state": _state_names(index, [ident]), "cores": cores or "none", "claims": claims or "none",
            "war_goals_on_it": goals or "none"}


def _capped(lines: list[str]) -> list[str]:
    return lines[:MAX_LIST] + ([f"... {len(lines) - MAX_LIST} more: id=TAG"] if len(lines) > MAX_LIST else [])


@hooks.view("claims", "war goals held and being justified, by and against you and any country, "
                      "claims and cores; id=TAG for one country, id=state id for one state")
def view_claims(ctx: hooks.ViewContext, ident: str | None) -> dict:
    diplo = read(ctx)
    if diplo is None:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    me = (ctx.tag or "").upper()
    head = {"view": "claims", "date": ".".join(diplo.date.split(".")[:3])}
    if ident:
        key = str(ident).strip()
        if key.isdigit():
            return {**head, **_state(diplo, key, ctx.index)}
        tag = key.upper()
        known = ({g.actor for g in diplo.goals} | {g.target for g in diplo.goals}
                 | set(diplo.cores) | set(diplo.claims))
        if tag not in known:
            return {"error": f"no country {ident!r} with cores, claims or war goals in the last save"}
        return {**head, **_country(diplo, tag, me, ctx.index)}
    running = justifying(me)
    out = {**head,
           "on_you": _capped([_goal(g, ctx.index, me) for g in diplo.goals if g.target == me]) or "none",
           "yours": _capped([_goal(g, ctx.index, me) for g in diplo.goals if g.actor == me]) or "none",
           "being_justified": [f"{_who(j.actor, me)} on {_who(j.target, me)} since {j.first} "
                               f"(last pulse {j.last})" for j in running]
           or "none seen in game.log (a justification on you or by you shows here within a week)",
           "your_claims": _state_names(ctx.index, diplo.claims.get(me, []), 30) or "none",
           "claims_on_your_cores": {t: _state_names(ctx.index, ids, 8)
                                    for t, ids in sorted(_claimed_from(diplo, me).items())} or "none"}
    others = [g for g in diplo.goals if me not in (g.actor, g.target)]
    usable = [g for g in others if g.available or g.expire]
    rest = [g for g in others if g not in usable]
    out["world"] = _capped([_goal(g, ctx.index, me) for g in [*usable, *rest]])
    out["note"] = ("A war goal 'usable now' is in the holder's available list; 'justified' ones "
                   "lapse on their date. id=TAG or id=<state id> for detail.")
    return out


@hooks.view("proposals", "diplomatic requests waiting for an answer, to you or from you")
def view_proposals(ctx: hooks.ViewContext, ident: str | None) -> dict:
    diplo = read(ctx)
    if diplo is None:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    me = (ctx.tag or "").upper()

    def lines(requests: list[Request], side: str) -> list[str]:
        """One line per (action, other country): the same request is often asked again."""
        grouped: dict[tuple[str, str], list[str]] = {}
        for r in requests:
            other = r.actor if side == "from" else r.recipient
            grouped.setdefault((r.action, other), []).append(".".join(r.date.split(".")[:3]))
        out = []
        for (action, other), dates in grouped.items():
            times = f"asked {len(dates)} times, latest {dates[-1]}" if len(dates) > 1 else f"asked {dates[0]}"
            out.append(f"{action} {side} {other} ({times})")
        return out

    answers = [f"{'.'.join(d.split('.')[:3])}: {t}" for d, t in observe(diplo, me)]
    to_you = lines([r for r in diplo.requests if r.recipient == me], "from")
    from_you = lines([r for r in diplo.requests if r.actor == me], "to")
    if ident:
        other = str(ident).upper()
        to_you = [x for x in to_you if f" {other} " in x]
        from_you = [x for x in from_you if f" {other} " in x]
        answers = [x for x in answers if re.search(rf"\b{re.escape(other)}\b", x)]
    return {"view": "proposals", "date": ".".join(diplo.date.split(".")[:3]),
            "waiting_for_your_answer": to_you or "none",
            "you_are_waiting_for": from_you or "none",
            "answered_lately": answers or "none seen between the last saves",
            "access_in_force": [x for x in _access_lines(diplo, me)
                                if not ident or re.search(rf"\b{re.escape(str(ident).upper())}\b", x)]
            or "none",
            "note": ("Requests not yet answered, as the save holds them (incoming_diplomatic_action). "
                     "Some stay unanswered for a long time, and a request asked again shows once "
                     "with its count. Requests between other countries are not shown to a player. "
                     "An answer is read from two saves in a row: a request that is gone, with the "
                     "right it asked for now in force, was accepted; gone without it, refused or "
                     "lapsed. A request sent and answered between two saves is not seen.")}


@hooks.government
def header(ctx: hooks.ViewContext) -> list[str]:
    """Up to three lines: war goals on you, answers to your requests and access granted to or by
    you since the last saves, and justifications on you in progress."""
    me = (ctx.tag or "").upper()
    lines = []
    try:
        diplo = read(ctx)
    except (OSError, ValueError):
        diplo = None
    if diplo is not None:
        wars = getattr(ctx.world, "relations", {}) or {}
        at_war = {b if a == me else a for (kind, a, b) in wars if kind == "war_relation" and me in (a, b)}
        goals = [g for g in diplo.goals if g.target == me and g.actor not in at_war
                 and g.type != "civil_war"]
        if goals:
            shown = [_goal(g, ctx.index, me) for g in goals[:5]]
            more = f" +{len(goals) - 5} more" if len(goals) > 5 else ""
            lines.append("- WAR GOALS ON YOU (a war can start from one): " + "; ".join(shown) + more)
        replies = observe(diplo, me) if me else []
        if replies:
            shown = [t for _d, t in replies[-REPLY_SHOWN:]]
            more = f" +{len(replies) - REPLY_SHOWN} more" if len(replies) > REPLY_SHOWN else ""
            lines.append("- ANSWERS AND ACCESS (since the last saves): " + "; ".join(shown) + more
                         + " (proposals view)")
    running = [j for j in justifying(me) if j.target == me]
    if running:
        lines.append("- BEING JUSTIFIED ON YOU: " + ", ".join(
            f"{j.actor} since {j.first}" for j in running) + " (claims view)")
    return lines
