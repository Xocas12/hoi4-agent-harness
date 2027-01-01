"""Diplomacy while the game runs: the diplomacy screen's buttons as live mailbox ops (#418).

Every button of the 1.20 diplomacy screen (the ``DIPLOMACY_*_ACTION_DESC`` keys of
``localisation/english/diplomacy_l_english.yml``) has an entry in :data:`BUTTONS`: the order that
presses it, and how faithfully. There are three routes, and the model is told which:

* **direct**: one documented effect does what the click does, the click needs nobody's answer,
  and the game's own cost and conditions are in the guard (``trade_embargo``, ``recall_volunteers``,
  ``recall_attache``, ``revoke_guarantee``; ``guarantee`` and ``leave_faction`` are core op 15).
* **steered**: the click asks the other side, or no effect presses it. The country's own AI is
  leaned towards sending the request (``diplo_action_desire``) or towards answering the other
  side's request (``diplo_action_acceptance``): one ai_strategy block per (answer, action,
  country), on while a variable on that country holds the answer (:func:`strategy_text`,
  written with the plan). The AI picks the moment and the other side decides, as it would for
  a person's click. One answer per (country, action): a new one replaces the last.
  ``diplomacy_steer`` carries these; ``grant_license`` is the licensor's answer to licence
  requests (1.20 has no button that offers a licence: the other side requests one).
* **none**: no route exists (the reason is in :data:`BUTTONS`).

The ``diplo_action_*`` targets the vanilla ai_strategy files use are marked ``proven`` in
:data:`STEER_ACTIONS`; the rest are the engine's own action names, read from the 1.20 executable,
which no vanilla file uses: an unknown target is ignored silently, so those need a live check and
the model is told they are unproven.

The live ops carry the country as a number and do not branch on it (``mb_ops.CARRIED``): the
leaf numbers every country of :func:`targets` (``llm_bridge_diplo_index``, a static file of the
mod, :func:`index_text`), then acts inside the one whose number the post carries
(``every_other_country``). Branching on the country instead made these ops 2.3 MB a country, past
the 12 MB budget. A number that matches no country leaves the ack at ok=2.

What a click costs is from ``common/defines/00_defines.lua`` (1.20): ``EMBARGO_COST = 100``,
``REVOKE_EMBARGO_COST = 0``, ``EMBARGO_THREAT_THRESHOLD = 30`` (the target's generated tension,
``has_added_tension_amount``), ``REVOKE_GUARANTEE_COST = 15``. The embargo's two are scaled in
script by the sender's ``embargo_cost_factor`` and ``embargo_threshold_factor`` (#674).
Effects and triggers are in ``documentation/effects_documentation.md`` and
``triggers_documentation.md`` (1.20).

Not live, on purpose: ``release_subject``. The 1.20 diplomacy screen has no button that frees a
subject (an overlord only reduces autonomy; the subject raises its own), so ``end_puppet`` would do
what no person can click.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import hooks, mb_ops
from .mb_ops import LiveOp
from .playset_text import DEFINES, define

_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")

#: The defines a click charges (00_defines.lua, 1.20), for the texts written for vanilla. What a
#: click charges in the session's game is playset_text.define's (#1160).
EMBARGO_COST = DEFINES["EMBARGO_COST"]
REVOKE_EMBARGO_COST = DEFINES["REVOKE_EMBARGO_COST"]
EMBARGO_THREAT_THRESHOLD = DEFINES["EMBARGO_THREAT_THRESHOLD"]
REVOKE_GUARANTEE_COST = DEFINES["REVOKE_GUARANTEE_COST"]

#: ``diplo_action_*`` targets this module steers: ``{action: (what the click is, proven)}``.
#: ``proven``: a vanilla common/ai_strategy file uses the target. The others are engine action
#: names read from the 1.20 executable (next to the proven ones): unproven until a live game shows
#: the AI acting on them.
STEER_ACTIONS: dict[str, tuple[str, bool]] = {
    "improve_relation": ("improve relations (10 political power, then a daily upkeep)", True),
    "non_aggression_pact": ("offer a non-aggression pact", False),
    "offer_military_access": ("offer them military access through our land", False),
    "send_attache": ("send an attache (100 political power and command power)", False),
    "generate_wargoal": ("justify a war goal", False),
    "offer_join_faction": ("invite them into our faction", False),
    "request_licensed_production": ("request a production licence from them", False),
    "reduce_autonomy": ("reduce our subject's autonomy (political power)", False),
    "increase_autonomy": ("raise our own autonomy towards our overlord (political power)", False),
    "request_expeditionary_forces": ("ask our subject for expeditionary forces", False),
    "ask_for_state_control": ("ask for control of a state they occupy", False),
    "give_state_control": ("give them control of a state we occupy", False),
    "request_foreign_manpower": ("ask for manpower for our garrisons", False),
}
#: Requests another country sends us that we can only answer (#1028): ``{action: (what their
#: request is, proven, trigger in our scope that is true once the request is in force)}``. Their
#: names are the engine's (the save's ``incoming_diplomatic_action`` keys and the strings next to
#: them in the 1.20 executable); ``proven`` marks the ones vanilla ai_strategy files use. An
#: accept block turns itself off once its trigger holds, so a standing acceptance is spent by the
#: answer it gave.
REQUESTS: dict[str, tuple[str, bool, str]] = {
    "military_access": ("they ask for military access through your land", True,
                        "gives_military_access_to = {s}"),
    "docking_rights": ("they ask for docking rights in your ports", True, ""),
    "air_base_access": ("they ask to base air wings in your air bases", True, ""),
    "call_allies": ("they call you to arms in their war", True, "has_war_together_with = {s}"),
    "alliance": ("they ask to join your faction", False, "is_in_faction_with = {s}"),
    "lend_lease": ("they offer you lend-lease", False, ""),
    "market_access_rights": ("they ask for access to your market", True, ""),
}
#: Our side's answer-only reading of the STEER_ACTIONS they can send us: what their request is,
#: and the trigger that is true once it is in force (as REQUESTS).
THEIR_SENDS: dict[str, tuple[str, str]] = {
    "non_aggression_pact": ("they offer a non-aggression pact", "has_non_aggression_pact_with = {s}"),
    "offer_military_access": ("they offer you military access through their land",
                              "has_military_access_to = {s}"),
    "offer_join_faction": ("they invite you into their faction", "is_in_faction_with = {s}"),
    "request_licensed_production": ("they ask you for a production licence", ""),
    "ask_for_state_control": ("they ask for control of a state you occupy", ""),
    "give_state_control": ("they offer you control of a state they occupy", ""),
    "request_foreign_manpower": ("they ask for manpower for their garrisons", ""),
    "request_expeditionary_forces": ("as your overlord, they ask for expeditionary forces", ""),
}
#: Every action an accept or refuse answer can name.
ANSWERABLE: tuple[str, ...] = (*STEER_ACTIONS, *REQUESTS)
#: The acceptance value of a standing answer to a country the game's AI runs (#1028). Every
#: request kind is accepted when the acceptance sum (0x1197d50 in 1.20.2.1) is at least one
#: threshold (0x118de90, shared by every request action's vtable), so a value beyond every other
#: reason makes the answer the LLM's. A person's request never meets it: the block is off when the
#: sender is not run by the AI, because the sum's strategy line (DR_STRATEGY_ACCEPTANCE /
#: DR_STRATEGY_RELUCTANCE, "has strategic reasons to accept: N") is on the person's own screen.
#: Vanilla's largest acceptance value is 99999 (BUL.txt, call_allies); this is ten of them, and a
#: few stacked stay far inside a 32-bit sum.
DECISIVE = 1_000_000


def in_force(action: str, sender: str) -> str:
    """The trigger, in our scope, that is true once ``sender``'s request of ``action`` holds."""
    if action in REQUESTS:
        return REQUESTS[action][2].format(s=sender)
    return THEIR_SENDS.get(action, ("", ""))[1].format(s=sender)


def their_request(action: str) -> str:
    """What ``sender``'s request of ``action`` is, as the model is told."""
    if action in REQUESTS:
        return REQUESTS[action][0]
    if action in THEIR_SENDS:
        return THEIR_SENDS[action][0]
    return f"their request: {STEER_ACTIONS[action][0]}"


#: ``answer`` -> the ai_strategy it raises (``stop``: none). The answer's code is its 1-based place
#: here (send 1, accept 2, refuse 3, stop 4): the value of the steer's variable, and the number a
#: live post carries for it.
#: send weighs what set_ai_directive's ask_* weighs (300); accept and refuse are DECISIVE (#1028).
ANSWERS: dict[str, tuple[str, int] | None] = {
    "send": ("diplo_action_desire", 300),
    "accept": ("diplo_action_acceptance", DECISIVE),
    "refuse": ("diplo_action_acceptance", -DECISIVE),
    "stop": None,
}
_SHORT = {"send": "s", "accept": "a", "refuse": "r"}

#: The static mod file that numbers the countries (index_text), and its effect.
INDEX_PATH = "common/scripted_effects/llm_bridge_diplo.txt"
INDEX_EFFECT = "llm_bridge_diplo_index"
INDEX_VAR = "llmb_dl_n"


#: What :data:`INDEX_EFFECT` sets on the acting country, and a post carries: the table's check
#: number (:func:`check_number`). Vanilla's file sets none, so it reads 0 there.
CHECK_VAR = "llmb_dl_check"
#: The table an install wrote, for a session that only reads the installed mod.
TABLE_FILE = "llmb_diplo_table.json"


class DiploError(ValueError):
    pass


@dataclass(frozen=True)
class Table:
    """The countries the live diplomacy ops can name (#1184). ``tags``: in number order (1-based).
    ``steer``: those with steer blocks (:func:`strategy_text`). ``check``: 0 for vanilla's table,
    else the number every post and the installed index file share. ``absent``: vanilla's countries
    this playset does not define; their numbers stay unused, and an order naming one is refused."""

    tags: tuple[str, ...]
    steer: frozenset[str]
    check: int = 0
    absent: frozenset[str] = frozenset()

    def refusal(self, tag: str, steer: bool) -> str | None:
        """Why an order cannot name ``tag`` (a steer: ``steer``), or None."""
        if tag in self.absent:
            return NO_COUNTRY
        return NO_STEER if steer and tag not in self.steer else None


def check_number(tags) -> int:
    """A number for this exact list in this exact order, 1..2,000,000 (a mailbox cell's range)."""
    digest = hashlib.sha256(" ".join(tags).encode("utf-8")).hexdigest()
    return int(digest[:15], 16) % mb_ops.MAX_VALUE + 1


def base_table() -> Table:
    """Vanilla's: modgen.DEFAULT_TAGS (every country with land in 1936, and the civil-war tags)."""
    from .modgen import DEFAULT_TAGS

    return Table(tuple(DEFAULT_TAGS), frozenset(DEFAULT_TAGS))


def table_for(index) -> Table:
    """The table of ``index``'s playset (#1184). Vanilla, or no playset: :func:`base_table`. With
    mods: the same countries at the same numbers, then every other country the playset defines,
    sorted. The steer blocks are 53 a country, so those go to the added countries that hold land
    at the start or in a later bookmark: what DEFAULT_TAGS is in vanilla."""
    playset = getattr(index, "playset", None)
    base = base_table()
    if playset is None or getattr(playset, "is_vanilla", True):
        return base
    have = {t for t in (str(t).upper() for t in getattr(index, "tags", None) or ()) if _TAG.match(t)}
    extra = sorted(have - base.steer)
    if not extra:
        return base
    states = (getattr(index, "states", None) or {}).values()
    land = {who for s in states for who in (s.owner, *(o for _when, o in s.owner_changes))}
    tags = (*base.tags, *extra)
    return Table(tags, (base.steer & have) | (land & set(extra)), check_number(tags),
                 base.steer - have)


#: The table this process's live ops are built from: vanilla's until an install or a session's
#: installed mod names another (:func:`bind`).
_BOUND: list[Table | None] = [None]


def bound() -> Table:
    return _BOUND[0] or base_table()


def bind(table: Table) -> None:
    """Build the live ops from ``table``."""
    global LIVE_OPS
    _BOUND[0] = table
    LIVE_OPS = _live_ops()


def install(mod_dir, index) -> list[Path]:
    """Bind ``index``'s table and write it into the installed mod: the index file, and
    :data:`TABLE_FILE` for a later session. Vanilla's index file is the committed one, so only
    another playset's leftovers are cleared there."""
    table = table_for(index)
    bind(table)
    side, path = Path(mod_dir) / TABLE_FILE, Path(mod_dir) / INDEX_PATH
    if not table.check:
        if side.exists():
            side.unlink()
            path.write_text(index_text(getattr(index, "tags", None)), encoding="utf-8", newline="\n")
            return [path]
        return []
    path.parent.mkdir(parents=True, exist_ok=True)
    side.write_text(json.dumps({"tags": list(table.tags), "steer": sorted(table.steer),
                                "check": table.check, "absent": sorted(table.absent)}) + "\n",
                    encoding="utf-8", newline="\n")
    path.write_text(index_text(index.tags, table), encoding="utf-8", newline="\n")
    return [side, path]


def load(mod_dir) -> None:
    """Bind the table an install wrote into ``mod_dir``; vanilla's when it wrote none."""
    try:
        raw = json.loads((Path(mod_dir) / TABLE_FILE).read_text(encoding="utf-8"))
        table = Table(tuple(raw["tags"]), frozenset(raw["steer"]), int(raw["check"]),
                      frozenset(raw["absent"]))
    except (OSError, ValueError, KeyError, TypeError):
        table = base_table()
    bind(table)


_CHECK_LINE = re.compile(rf"\b{CHECK_VAR} = (\d+)")
#: What the model and the log are told when the numbers do not agree (#1184).
OTHER_TABLE = ("this session and the {where} number the countries differently (the mod or the "
               "playset changed since), so the order was refused rather than given to the wrong "
               "country")


def mismatch(mod_dir, tables) -> str | None:
    """Why no diplomacy op may be posted: the op tables a session posts from (``tables``) and the
    installed index file do not carry the same check number. None when they do."""
    try:
        text = (Path(mod_dir) / INDEX_PATH).read_text(encoding="utf-8")
    except OSError:
        return None             # no index file: the game finds no country and answers ok=2
    found = _CHECK_LINE.search(text)
    checks = {int(v[0]) for k, v in tables.extra.items()
              if k.startswith("diplo_live.") and k.endswith(f".{mb_ops.CHECK_ARG}")} or {0}
    if checks == {int(found.group(1)) if found else 0}:
        return None
    return OTHER_TABLE.format(where="installed mod")


def targets() -> tuple[str, ...]:
    """The countries a live diplomacy op can name, in their number order (:func:`table_for`)."""
    return bound().tags


def steer_targets(index=None) -> tuple[str, ...]:
    """The countries diplomacy_steer can name, in number order: ``index``'s, else the bound
    table's."""
    table = table_for(index) if getattr(index, "playset", None) is not None else bound()
    return tuple(t for t in table.tags if t in table.steer)


def _nonce(name: str, args: dict) -> str:
    text = json.dumps([name, args], sort_keys=True, separators=(",", ":"))
    return "d" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


def marker(name: str, args: dict) -> str:
    """The click marker (mb_ops.CLICK_MARKER): logged inside the guard, so the ack is ok=1 only
    when the game let the click through."""
    return f'log = "LLMB|v5|click|{_nonce(name, args)}"'


def _target(args: dict, tag: str) -> str:
    target = str(args.get("target") or "").strip().upper()
    if not _TAG.match(target):
        raise DiploError(f"target {args.get('target')!r} is not a country tag")
    if target == tag.upper():
        raise DiploError("the target is your own country")
    return target


def _yes(value) -> bool:
    return value is True or str(value).lower() in ("yes", "true", "1")


# --- what each click does ---------------------------------------------------------------------
#
# A click is ``(guard, effect, marker)``: the guard is a trigger in the target country's scope;
# the effect runs there too, ``me = { ... PREV ... }`` (``me`` is the acting country's tag, the
# plan and the live op are compiled per country; inside ``me = { }`` PREV is the target).


#: The variables the embargo's price and threshold are worked out in (#674): on the target, its
#: generated tension minus the sender's threshold; on the sender, its threshold, its price and
#: its political power left after paying.
EMBARGO_VARS = ("llmb_em_tn", "llmb_em_t", "llmb_em_c", "llmb_em_left")


def embargo_before(me: str) -> str:
    """#674: in the target's scope, before the guard. The screen's price is EMBARGO_COST times
    (1 + the sender's ``embargo_cost_factor``) and its threshold EMBARGO_THREAT_THRESHOLD times
    (1 + ``embargo_threshold_factor``): ideology (democratic -0.5 and -0.5, fascist cost +1,
    communist threshold +0.5 in 1.20's 00_ideologies.txt) and spirits (the USA's neutrality
    acts) change both; ``00_defines.lua`` says the threshold is "affected by modifiers".
    ``modifier@<name>`` and ``has_added_tension_amount`` are variables in country scope
    (dynamic_variables_documentation.md; vanilla SWE_scripted_effects.txt:824)."""
    tn, t, c, left = EMBARGO_VARS
    cost, threshold = define("EMBARGO_COST"), define("EMBARGO_THREAT_THRESHOLD")
    return (f"set_variable = {{ {tn} = has_added_tension_amount }} {me} = {{ "
            f"set_variable = {{ {t} = modifier@embargo_threshold_factor }} "
            f"add_to_variable = {{ {t} = 1 }} multiply_variable = {{ {t} = {threshold:g} }} "
            f"set_variable = {{ {c} = modifier@embargo_cost_factor }} "
            f"add_to_variable = {{ {c} = 1 }} multiply_variable = {{ {c} = {cost:g} }} "
            f"set_variable = {{ {left} = political_power }} subtract_from_variable = {{ {left} = {c} }} }} "
            f"subtract_from_variable = {{ {tn} = {me}.{t} }}")


def embargo_inner(me: str, lift: bool) -> tuple[str, str, str]:
    """Send: the screen's price, only against a country that has generated the sender's
    threshold of world tension and that we do not embargo yet (both worked out first by
    :func:`embargo_before`, #674). Lift: free in vanilla (REVOKE_EMBARGO_COST), only while we
    embargo it."""
    mark = marker("trade_embargo", {"me": me, "lift": bool(lift)})
    if lift:
        cost = define("REVOKE_EMBARGO_COST")
        can, pay = (f" {me} = {{ has_political_power > {cost - 0.01:g} }}",
                    f"add_political_power = -{cost:g} ") if cost else ("", "")
        return f"is_embargoed_by = {me}{can}", f"{me} = {{ {pay}break_embargo = PREV }}", mark
    tn, _t, c, left = EMBARGO_VARS
    return (f"NOT = {{ is_embargoed_by = {me} }} check_variable = {{ {tn} > -0.001 }} "
            f"{me} = {{ check_variable = {{ {left} > -0.01 }} }}",
            f"{me} = {{ multiply_variable = {{ {c} = -1 }} add_political_power = {c} "
            f"send_embargo = PREV }}", mark)


def _before(kind: str, args: dict, me: str) -> str:
    """Effects in the target's scope before a click's guard (the embargo's price, #674)."""
    if kind == "trade_embargo" and not _yes(args.get("lift")):
        return embargo_before(me)
    return ""


def recall_volunteers_inner(me: str) -> tuple[str, str, str]:
    """Only while we have volunteers there; free, as the button is."""
    return (f"has_volunteers_amount_from = {{ tag = {me} count > 0 }}",
            f"{me} = {{ recall_volunteers_from = PREV }}", marker("recall_volunteers", {"me": me}))


def recall_attache_inner(me: str) -> tuple[str, str, str]:
    """Only while our attache is there; free (no define charges it)."""
    return (f"has_attache_from = {me}", f"{me} = {{ recall_attache = PREV }}",
            marker("recall_attache", {"me": me}))


def revoke_guarantee_inner(me: str) -> tuple[str, str, str]:
    """Only while we guarantee them; REVOKE_GUARANTEE_COST political power (15 in vanilla)."""
    cost = define("REVOKE_GUARANTEE_COST")
    return (f"is_guaranteed_by = {me} "
            f"{me} = {{ has_political_power > {cost - 0.01:g} }}",
            f"{me} = {{ add_political_power = -{cost:g} diplomatic_relation = {{ "
            f"country = PREV relation = guarantee active = no }} }}",
            marker("revoke_guarantee", {"me": me}))


def var(me: str, action: str) -> str:
    """The variable, set on the target country, that ``me``'s steer blocks of ``action`` read:
    its value is the answer's code (:func:`code`). One answer per (country, action): a new one
    replaces the last, so accept and refuse exclude each other, and stop (4) turns all off."""
    return f"llmb_dl_{me}_{action}"


def standing_from_save(data: bytes, me: str) -> dict[tuple[str, str], str]:
    """``{(target, action): answer}``: the answers ``me``'s steering left standing in a text
    save (the :func:`var` variables on each target, which the game writes lowercased). The
    save carries them: a load of it keeps them, so they need not be posted again (rehearsal 10:
    about 80 ``diplomacy_steer`` items queued after every load, ahead of the front orders).
    ``send`` is a one-off and ``stop`` stands for none: neither is returned."""
    import bisect
    import re

    data = data or b""
    start = data.find(b"\ncountries={")
    if start < 0:
        return {}
    # the variables set on countries: after the countries block opens (the states' variables
    # come before it), each under the nearest country heading above it
    body = data[start:]
    heads = [(m.start(), m.group(1).decode()) for m in
             re.finditer(rb"\n\t([A-Z][A-Z0-9]{2})=\{", body)]
    if not heads:
        return {}
    starts = [at for at, _tag in heads]
    names = list(ANSWERS)
    prefix = f"llmb_dl_{me.lower()}_".encode()
    out: dict[tuple[str, str], str] = {}
    for m in re.finditer(rb"\n\t\t\t" + re.escape(prefix) + rb"([a-z_]+)=(-?[\d.]+)", body):
        action = m.group(1).decode()
        if action not in ANSWERABLE:
            continue
        try:
            answer = names[int(float(m.group(2))) - 1]
        except (ValueError, IndexError):
            continue
        if answer not in ("accept", "refuse"):
            continue
        i = bisect.bisect_right(starts, m.start()) - 1
        if i >= 0:
            out[(heads[i][1], action)] = answer
    return out


def code(answer: str) -> int:
    return list(ANSWERS).index(answer) + 1


def steer_inner(me: str, action: str, answer: str) -> tuple[str, str, str]:
    """Set the (``me``, action) variable on the target to the answer's code. No guard: the AI
    decides whether and when to act on it."""
    if action not in ANSWERABLE:
        raise DiploError(f"action is one of {', '.join(ANSWERABLE)}, got {action!r}")
    if answer not in ANSWERS:
        raise DiploError(f"answer is one of {', '.join(ANSWERS)}, got {answer!r}")
    if answer == "send" and action not in STEER_ACTIONS:
        raise DiploError(f"{action} is their request: answer accept, refuse or stop")
    return ("", f"set_variable = {{ {var(me, action)} = {code(answer)} }}",
            marker("diplomacy_steer", {"me": me, "action": action, "answer": answer}))


def in_target(click: tuple[str, str, str]) -> str:
    """The click written in the target's scope (the live op's form): guard, effect, marker."""
    guard, effect, mark = click
    if not guard:
        return f"{effect} {mark}"
    return f"if = {{ limit = {{ {guard} }} {effect} {mark} }}"


#: Steer kinds: their blocks exist only for steer_targets() (strategy_text).
_STEERED = frozenset({"diplomacy_steer", "grant_license"})


def _inner(kind: str, args: dict):
    """``me -> click`` for one order of ``kind``; one table for the plan orders and the live ops."""
    if kind == "trade_embargo":
        lift = _yes(args.get("lift"))
        return lambda me: embargo_inner(me, lift)
    if kind == "recall_volunteers":
        return recall_volunteers_inner
    if kind == "recall_attache":
        return recall_attache_inner
    if kind == "revoke_guarantee":
        return revoke_guarantee_inner
    if kind == "grant_license":
        return lambda me: steer_inner(me, "request_licensed_production", "accept")
    if kind == "diplomacy_steer":
        action, answer = str(args.get("action") or ""), str(args.get("answer") or "")
        steer_inner("XXX", action, answer)      # refuse a bad action or answer here
        return lambda me: steer_inner(me, action, answer)
    raise DiploError(f"{kind} is not a diplomacy order of this module")


#: Why an order, or a steer, cannot name a country in a mod's playset.
NO_COUNTRY = "is not a country of this playset"
NO_STEER = ("holds no land at the start of this playset, so it has no steer blocks; "
            "trade_embargo and the recalls can still name it")


def plan_lines(kind: str, args: dict, tag: str, index=None) -> list[str]:
    """The plan's lines for one order. The guard is tested in the named country's scope and the
    effect runs there, but the marker is logged in the acting country's own scope: the plan's
    done-flag is set where the marker is (baked._done_flag), and the rule checks it here."""
    tag = tag.upper()
    target = _target(args, tag)
    steerable = steer_targets(index) if kind in _STEERED else ()
    if kind in _STEERED and target not in steerable:
        if steerable != base_table().tags:
            table = table_for(index) if getattr(index, "playset", None) is not None else bound()
            raise DiploError(f"{target} {table.refusal(target, True) or NO_COUNTRY}")
        raise DiploError(f"{target} has no steer blocks: a steer names one of "
                         f"{', '.join(t for t in steerable if not t.startswith('D'))} or a "
                         "civil-war side D01-D20")
    guard, effect, mark = _inner(kind, args)(tag)
    inner = f"{target} = {{ {guard} }}" if guard else ""
    before = _before(kind, args, tag)
    lines = [f"if = {{ limit = {{ country_exists = {target} }} {target} = {{ {before} }} }}"] \
        if before else []
    return lines + [f"if = {{ limit = {{ country_exists = {target} {inner} }} "
                    f"{target} = {{ {effect} }} {mark} }}"]


def live_body(kind: str, slot: int):
    """``effect_body(tag, args)`` of one live op: number the countries, then the click inside the
    one whose number is in the post's cell ``slot`` (the target is carried, not branched). The
    marker is inside the target's guard; mb_ops.ran_body sets the acting country's ack there.

    A mod's table (#1184): the post's last cell is the check number of the table it was numbered
    from. The game compares it with the one its own loaded index file sets, and touches no country
    when they differ: the running game, a loaded save and the session cannot disagree silently."""
    check = bound().check
    cell = len(_live_props(kind))
    def body(tag: str, args: dict) -> str:
        tag = tag.upper()
        if kind == "diplomacy_steer":
            inner = steer_tree(tag)
        else:
            inner = in_target(_inner(kind, args)(tag))
            before = _before(kind, args, tag)
            inner = f"{before} {inner}" if before else inner
        # a mod's table also logs which country the number was: the click's own line has no name
        said = f'log = "LLMB|v5|dtable|tag={tag}|{kind}|target=[THIS.GetTag]" ' if check else ""
        click = (f"every_other_country = {{ limit = {{ check_variable = {{ "
                 f"{INDEX_VAR} = {tag}.llmb_mb_a{slot} }} }} {said}{inner} }}")
        if not check:
            return f"{INDEX_EFFECT} = yes {click}"
        # cleared first: the variable is saved, and vanilla's index file sets none
        return (f"set_variable = {{ {CHECK_VAR} = 0 }} {INDEX_EFFECT} = yes "
                f"if = {{ limit = {{ check_variable = {{ {CHECK_VAR} = llmb_mb_a{cell} }} }} "
                f"{click} }} "
                f"else = {{ set_variable = {{ llmb_mb_ok = {mb_ops.OK_TABLE} }} "
                f'log = "LLMB|v5|dtable|tag={tag}|refused|table=[?{CHECK_VAR}]'
                f'|posted=[?llmb_mb_a{cell}]" }}')
    return body


def _cell_is(tag: str, slot: int, number: int) -> str:
    return f"{tag} = {{ check_variable = {{ llmb_mb_a{slot} = {number} }} }}"


def _chain(branches: list[tuple[str, str]]) -> str:
    """``if``/``else_if`` over ``(condition, effect)`` pairs."""
    return " ".join(f"{'if' if i == 0 else 'else_if'} = {{ limit = {{ {cond} }} {effect} }}"
                    for i, (cond, effect) in enumerate(branches))


def steer_tree(tag: str) -> str:
    """The live steer's body in the target's scope. Action and answer are carried too (their
    numbers are 1-based in the schema's enum order, slots 0 and 2): the answer's number is its
    code (:func:`code`), copied into the variable; the branch on the action is written here, once
    inside the country loop. Branching on both in the op tree repeated the country loop in 52
    leaves, past the 12 MB budget once main grew."""
    props = list(STEER_SCHEMA["properties"])
    a_slot, n_slot = props.index("action"), props.index("answer")
    # The marker is in each branch, after the variable is set: ran_body acks ok=1 there, so a post
    # whose action number matches no branch acks ok=2, not ok=1 for a steer never stored (#418).
    mark = marker("diplomacy_steer", {"me": tag})
    branches = [(_cell_is(tag, a_slot, i),
                 f"set_variable = {{ {var(tag, action)} = {tag}.llmb_mb_a{n_slot} }} {mark}")
                for i, action in enumerate(ANSWERABLE, start=1)]
    return _chain(branches)


def index_text(tags=None, table: Table | None = None) -> str:
    """The static ``llm_bridge_diplo_index`` effect: country i of :func:`targets` gets
    ``llmb_dl_n = i`` (1-based: the number a live post carries, mb_ops.Tables.number). A country
    the playset does not define (``tags``, else modgen.default_tags) is left out and keeps its
    number unused (#1099): naming it is a script error in a conversion mod. ``table``: a mod's
    (:func:`table_for`), which also sets its check number (#1184); vanilla's when not given."""
    from .modgen import default_tags

    # no tags given: the committed (vanilla) file, whatever playset this process installed last
    table = table or base_table()
    present = set(table.tags if tags is None else default_tags(tags)) | (
        set(table.tags) - base_table().steer)
    out = ["# GENERATED by hoi4-harness diplo_live.index_text(): do not edit (a test checks it).",
           "# Numbers the countries a live diplomacy op can name, in the order of the op's table,",
           "# so the op can act in the one whose number the post carries.",
           "",
           f"{INDEX_EFFECT} = {{",
           f"\tevery_country = {{ set_variable = {{ {INDEX_VAR} = 0 }} }}"]
    if table.check:
        out.append(f"\tset_variable = {{ {CHECK_VAR} = {table.check} }}")
    for number, tag in enumerate(table.tags, start=1):
        if tag not in present:
            continue
        out.append(f"\tif = {{ limit = {{ country_exists = {tag} }} {tag} = {{ set_variable = "
                   f"{{ {INDEX_VAR} = {number} }} }} }}")
    out += ["}", ""]
    return "\n".join(out)


def strategy_text(tag: str, tags=None, playset_tags=None, table: Table | None = None) -> str:
    """``common/ai_strategy/llmb_<TAG>_diplo.txt``: one block per (answer, action, country), on
    while its variable on that country holds the answer's code, for ``tag`` only (``original_tag``)."""
    tag = tag.upper()
    out = [hooks.patched_header("diplo_live", tag).replace("# PATCHED", "# WRITTEN"),
           f"# Diplomacy steers for {tag} (diplo_live.py): each block leans the AI towards sending",
           "# one diplomatic action to one country, or towards accepting or refusing theirs.", ""]
    from .modgen import default_tags

    # the playset's countries (#1099): the plan's index when given; a plan can be written before
    # the install sets them for the process (P9: the files loaded at start named YUG in KX)
    table = table or bound()
    steer = [t for t in table.tags if t in table.steer]
    present = set(default_tags(playset_tags)) | (set(steer) - base_table().steer)
    for action in ANSWERABLE:
        for target in tags or steer:
            if target == tag or (tags is None and target not in present):
                continue
            for answer, (kind, value) in ((a, v) for a, v in ANSWERS.items() if v):
                if answer == "send" and action not in STEER_ACTIONS:
                    continue
                extra = ""
                if answer != "send":
                    # #1028: a person's request is never answered by a standing value (it would
                    # show on their screen), and an acceptance is spent once the request holds
                    extra = " is_ai = yes"
                    held = in_force(action, target) if answer == "accept" else ""
                    tail = f" NOT = {{ {held} }}" if held else ""
                else:
                    tail = ""
                out += [f"llmb_dl_{tag}_{_SHORT[answer]}_{action}_{target} = {{",
                        f"\tallowed = {{ original_tag = {tag} }}",
                        f"\tenable = {{ country_exists = {target} {target} = {{ "
                        f"check_variable = {{ {var(tag, action)} = {code(answer)} }}{extra} }}{tail} }}",
                        "\tabort_when_not_enabled = yes",
                        f'\tai_strategy = {{ type = {kind} id = "{target}" target = {action} '
                        f"value = {value} }}",
                        "}", ""]
    return "\n".join(out)


def strategy_file(tag: str) -> str:
    return f"common/ai_strategy/llmb_{tag.upper()}_diplo.txt"


@hooks.mod_files
def files(index, tag: str, plan, refused) -> dict[str, str]:
    """The steer blocks, written with every plan: the live op sets the variables they read."""
    if not _TAG.match(str(tag).upper()):
        return {}
    return {strategy_file(tag): strategy_text(tag, playset_tags=getattr(index, "tags", None) or None,
                                              table=table_for(index) if getattr(index, "playset", None)
                                              is not None else None)}


# --- the plan orders this module adds (the same clicks the live ops run) -------------------------

_TARGET = {"target": {"type": "string", "description": "A country tag, e.g. GER."}}


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required}


def _unproven() -> str:
    return ", ".join([*(a for a, (_w, proven) in STEER_ACTIONS.items() if not proven),
                      *(a for a, (_w, proven, _h) in REQUESTS.items() if not proven)])


def _plan_order(kind: str):
    def compile_(args: dict, tag: str, index) -> list[str]:
        try:
            return plan_lines(kind, args, tag, index)
        except DiploError as exc:
            raise hooks.OrderError(str(exc)) from None
    compile_.__name__ = f"compile_{kind}"
    return compile_


STEER_SCHEMA = _schema({"action": {"type": "string", "enum": list(ANSWERABLE)}, **_TARGET,
                        "answer": {"type": "string", "enum": list(ANSWERS)}},
                       ["action", "target", "answer"])

hooks.order(
    "diplomacy_steer",
    "Diplomacy towards one country. answer=send: where the reply says it was sent, the request went out "
    "now, as the diplomacy screen's button sends it; otherwise (steered) your AI is only leaned towards it "
    "and decides. Cost and their answer are the game's. answer=accept or "
    "refuse (a standing answer, exact): set ahead, it covers every request of that kind the "
    "target sends you from now on, and the game gives your answer when the request arrives. It "
    "holds until you change it or say stop, except that an acceptance is spent once what they "
    "asked for is in force. It covers countries the game's AI runs only: a request from a "
    "human-played country is answered by your AI on its own reasons, because a standing answer "
    "would show on that player's diplomacy screen (answer_request, where this game carries it, "
    "answers those). A call to arms that the faction's rules accept "
    "on their own is not covered. One answer per country and action: a new one replaces the "
    "last. Actions you send: "
    + "; ".join(f"{a} ({w})" for a, (w, _p) in STEER_ACTIONS.items())
    + ". Requests you can only answer: "
    + "; ".join(f"{a} ({w})" for a, (w, _p, _h) in REQUESTS.items())
    + ". Unproven in a live game (the game may ignore them): " + _unproven() + ".",
    STEER_SCHEMA)(_plan_order("diplomacy_steer"))
hooks.order("recall_attache",
            "Recall your attache from a country, as the diplomacy screen does. Runs only while "
            "your attache is there; free, as in the game.",
            _schema(_TARGET, ["target"]))(_plan_order("recall_attache"))
hooks.order("revoke_guarantee",
            f"Revoke your guarantee of a country, as the diplomacy screen does: "
            f"{REVOKE_GUARANTEE_COST} political power. Runs only while you guarantee it.",
            _schema(_TARGET, ["target"]))(_plan_order("revoke_guarantee"))


# --- the live channel ---------------------------------------------------------------------------


def _live_specs(target: dict) -> list[tuple[str, dict]]:
    """``(kind, argument schema)`` of each live op; ``target``: the country argument's."""
    return [
        ("trade_embargo", {"type": "object", "required": ["target"],
                           "properties": {"target": target, "lift": {"type": "boolean"}}}),
        ("recall_volunteers", {"target": target}),
        ("recall_attache", {"target": target}),
        ("revoke_guarantee", {"target": target}),
        ("grant_license", {"target": target}),
        ("diplomacy_steer", {"type": "object", "required": ["action", "target", "answer"],
                             "properties": {**STEER_SCHEMA["properties"], "target": target}}),
    ]


def _live_props(kind: str) -> dict:
    schema = dict(_live_specs({}))[kind]
    return schema.get("properties", schema)


def _live_ops() -> list[LiveOp]:
    table = bound()
    ops = []
    for kind, schema in _live_specs({"type": "string", "enum": list(table.tags)}):
        props = schema.get("properties", schema)
        slot = list(props).index("target")
        # the country is carried in its cell, not branched on (mb_ops.CARRIED is the registry
        # schema_args reads; the leaf finds the country by number, live_body)
        # (diplomacy_steer carries action and answer too: steer_tree branches on them)
        carried = ("action", "target", "answer") if kind == "diplomacy_steer" else ("target",)
        mb_ops.CARRIED[f"{__name__.rsplit('.', 1)[-1]}.{kind}"] = carried
        tables: tuple = ()
        if table.check:
            # the last cell: the check number, which encode fills in (mb_ops.CHECK_ARG, #1184)
            schema = {**schema, "properties": {**props, mb_ops.CHECK_ARG: {"type": "integer"}}} \
                if "properties" in schema else {**schema, mb_ops.CHECK_ARG: {"type": "integer"}}
            refused = ((t, table.refusal(t, kind in _STEERED)) for t in table.tags)
            tables = ((f"diplo_live.{kind}.{mb_ops.CHECK_ARG}", (str(table.check),)),
                      (mb_ops.not_live_table(f"diplo_live.{kind}.target"),
                       tuple(f"{t}\t{t} {why}" for t, why in refused if why)))
        ops.append(LiveOp(kind, schema, live_body(kind, slot), order=kind, tables=tables))
    return ops


LIVE_OPS = _live_ops()

#: What the model is told about a kind whose live route differs from its plan text (tools.LIVE_NOTES
#: is the registry tools.describe reads while the channel is on).
LIVE_NOTES = {
    "trade_embargo": f" While the game runs an embargo costs what the screen charges ({EMBARGO_COST} "
                     f"political power before your embargo_cost_factor: half for a democracy, "
                     f"double for a fascist country) and needs the target to have generated "
                     f"{EMBARGO_THREAT_THRESHOLD} world tension before your "
                     f"embargo_threshold_factor; lifting it is free.",
    "grant_license": " While the game runs this is your answer to their licence requests: your AI "
                     "is leaned to say yes when they ask (steered; which equipment they ask for, "
                     "and when, is theirs; equipment is ignored). Unproven in a live game: the "
                     "game may ignore this steer. The game has no button that offers a licence "
                     "unasked.",
    "recall_volunteers": " The game's 180-day wait after the volunteers arrive is not checked.",
}


def _register_notes() -> None:
    try:
        from . import tools
    except ImportError:          # pragma: no cover - tools is on every base
        return
    for kind, note in LIVE_NOTES.items():
        tools.LIVE_NOTES.setdefault(kind, note)


_register_notes()


# --- every button, and where it goes ------------------------------------------------------------

#: ``DIPLOMACY_<KEY>_ACTION_DESC`` -> (route, fidelity). Fidelity: ``direct`` (an effect with the
#: click's cost and conditions), ``steered`` (the AI is leaned; it picks the moment and the other
#: side answers), ``unproven`` (steered by an engine action name no vanilla file uses), ``plan``
#: (a plan order with no live route), ``none`` (no route; the reason). Keys from
#: localisation/english/diplomacy_l_english.yml (1.20); a test checks the list against the install.
BUTTONS: dict[str, tuple[str, str]] = {
    "WAR": ("set_ai_directive declare_war", "steered"),
    "ADD_WARGOAL": ("diplomacy_steer generate_wargoal", "unproven"),
    "PEACE_PROPOSAL": ("set_ai_directive offer_conditional_surrender (off by default, #394)",
                       "unproven"),
    "GUARANTEE": ("diplomacy_act guarantee", "direct"),
    "REVOKE_GUARANTEE": ("revoke_guarantee", "direct"),
    "MILACC": ("set_ai_directive ask_military_access", "steered"),
    "ASKSTATECONTROL": ("diplomacy_steer ask_for_state_control", "unproven"),
    "GIVESTATECONTROL": ("diplomacy_steer give_state_control", "unproven"),
    "REVOKE_MILACC": ("none: diplomatic_relation's direction for military access is not "
                      "documented, so a revoke could cancel the wrong side's access", "none"),
    "OFFER_MILACC": ("diplomacy_steer offer_military_access", "unproven"),
    "REVOKE_OFFER_MILACC": ("none: as REVOKE_MILACC", "none"),
    "CALL_ALLY": ("set_ai_directive call_to_arms", "steered"),
    "JOIN_ALLY": ("set_ai_directive join_their_war", "steered"),
    "NAVAL_BLOCKADE": ("naval_blockade", "plan"),
    "NAVAL_BLOCKADE_REVOKE": ("naval_blockade", "plan"),
    "IMPROVERELATION": ("diplomacy_steer improve_relation", "steered"),
    "CANCEL_IMPROVERELATION": ("diplomacy_steer improve_relation answer=stop", "steered"),
    "NONAGGRESSIONPACT": ("diplomacy_steer non_aggression_pact (accept/refuse answers theirs)",
                          "unproven"),
    "REVOKE_NONAGGRESSIONPACT": ("none: a pact cannot be broken for 12 months and then only with "
                                 "a border force ratio (NAP_UNBREAKABLE_MONTHS, NAP_BREAK_FORCE_"
                                 "BALANCE_*), which no trigger exposes", "none"),
    "CREATE_FACTION": ("none here: faction creation is faction_detail's (wave 1e)", "none"),
    "JOIN_FACTION": ("set_ai_directive ally", "steered"),
    "OFFER_JOIN_FACTION": ("diplomacy_steer offer_join_faction", "unproven"),
    "KICK_FROM_FACTION": ("kick_from_faction", "plan"),
    "ESPIONAGE": ("spy_mission / spy_operation", "plan"),
    "LEND_LEASE": ("set_ai_directive lend_lease", "steered"),
    "LEND_LEASE_EXISTING": ("set_ai_directive lend_lease", "steered"),
    "LEND_LEASE_CANCEL": ("clear_ai_directives (drops the lend_lease steer; the AI ends the "
                          "contract itself)", "steered"),
    "INCOMING_LEND_LEASE": ("none: no effect or AI strategy asks for lend-lease", "none"),
    "INCOMING_LEND_LEASE_EXISTING": ("none: as INCOMING_LEND_LEASE", "none"),
    "INCOMING_LEND_LEASE_CANCEL": ("none: as INCOMING_LEND_LEASE", "none"),
    "REQUEST_LICENSED_PRODUCTION": ("diplomacy_steer request_licensed_production", "unproven"),
    "MANAGE_LICENSED_PRODUCTION_EXISTING": ("diplomacy_steer request_licensed_production",
                                            "unproven"),
    "CANCEL_LICENSED_PRODUCTION": ("none: no effect ends a licence", "none"),
    "REQUEST_ACCESS_TO_LICENCE_PRODUCTION": ("none: no effect or known AI target", "none"),
    "CANCEL_ACCESS_TO_LICENCE_PRODUCTION": ("none: no effect or known AI target", "none"),
    "REQUEST_EQUIPMENT_PURCHASE": ("steer_market buy_from", "steered"),
    "CANCEL_EQUIPMENT_PURCHASE": ("steer_market buy_from level=clear", "steered"),
    "REQUEST_INTERNATIONAL_MARKET_ACCESS_RIGHTS": ("set_ai_directive ask_market_access",
                                                   "steered"),
    "REVOKE_INTERNATIONAL_MARKET_ACCESS_RIGHTS": ("none: no effect or AI target", "none"),
    "SEND_EXP_FORCE": ("none: the divisions are picked from an army, which no script scope "
                       "reaches", "none"),
    "SEND_VOLUNTEERS": ("set_ai_directive volunteers", "steered"),
    "RECALL_VOLUNTEERS": ("recall_volunteers", "direct"),
    "GENERATE_WARGOAL": ("set_ai_directive prepare_war, or diplomacy_steer generate_wargoal",
                         "steered"),
    "CANCEL_GENERATE_WARGOAL": ("diplomacy_steer generate_wargoal answer=stop", "unproven"),
    "REQUEST_EXP_FORCE": ("diplomacy_steer request_expeditionary_forces", "unproven"),
    "BOOST_PARTY_POPULARITY": ("none here: espionage's (wave 1b)", "none"),
    "CANCEL_BOOST_PARTY_POPULARITY": ("none here: espionage's (wave 1b)", "none"),
    "STAGE_COUP": ("none here: espionage's (wave 1b)", "none"),
    "CANCEL_STAGE_COUP": ("none here: espionage's (wave 1b)", "none"),
    "SEND_ATTACHE": ("diplomacy_steer send_attache", "unproven"),
    "RETURN_ATTACHE": ("recall_attache", "direct"),
    "LEAVE_FACTION": ("diplomacy_act leave_faction", "direct"),
    "DISMANTLE_FACTION": ("dismantle_faction", "plan"),
    "ASSUME_FACTION_LEADERSHIP": ("none: no effect with its 200 political power and influence "
                                  "conditions", "none"),
    "REDUCEAUTONOMY": ("diplomacy_steer reduce_autonomy", "unproven"),
    "INCREASEAUTONOMY": ("diplomacy_steer increase_autonomy", "unproven"),
    "AIR_BASE_ACCESS": ("set_ai_directive ask_air_base_access", "steered"),
    "REVOKE_AIR_BASE_ACCESS": ("none: as REVOKE_MILACC", "none"),
    "OFFER_AIR_BASE_ACCESS": ("set_ai_directive offer_air_base_access", "steered"),
    "REVOKE_OFFER_AIR_BASE_ACCESS": ("none: as REVOKE_MILACC", "none"),
    "DOCKING_RIGHTS": ("set_ai_directive ask_docking_rights", "steered"),
    "REVOKE_DOCKING_RIGHTS": ("none: as REVOKE_MILACC", "none"),
    "OFFER_DOCKING_RIGHTS": ("set_ai_directive offer_docking_rights", "steered"),
    "REVOKE_OFFER_DOCKING_RIGHTS": ("none: as REVOKE_MILACC", "none"),
    "REQUEST_FOREIGN_MANPOWER": ("diplomacy_steer request_foreign_manpower", "unproven"),
    "CANCEL_FOREIGN_MANPOWER": ("none: no effect or known AI target", "none"),
    "CANCEL_FOREIGN_MANPOWER_MESSAGE": ("none: a notice, not a choice", "none"),
    "HEAD_OF_COUNTERINTEL": ("none: faction intelligence roles have no effect or AI target",
                             "none"),
    "HEAD_OF_CRYPTOLOGY": ("none: as HEAD_OF_COUNTERINTEL", "none"),
    "HEAD_OF_OPERATIONS": ("none: as HEAD_OF_COUNTERINTEL", "none"),
    "SPYMASTER": ("none: as HEAD_OF_COUNTERINTEL", "none"),
    "EMBARGO": ("trade_embargo", "direct"),
    "REVOKE_EMBARGO": ("trade_embargo lift=true", "direct"),
}
#: ``DIPLOMACY_*_ACTION_DESC`` keys that are not buttons (a message's text).
NOT_BUTTONS = frozenset({"MESSAGE"})
