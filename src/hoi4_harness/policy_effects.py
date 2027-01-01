"""Politics from the console or the inbox, with the game's own conditions and costs.

``add_ideas`` does not charge, does not read a law's ``available`` block and does not ask the law
it replaces whether it may go; ``set_occupation_law`` and ``give_guarantee`` do not either. Each
plan here is therefore one ``if`` in the country's scope that does what the screen does:

* ``change_law``: the new law's ``allowed``, ``visible`` and ``available`` blocks, copied verbatim
  into the ``limit`` (the game evaluates them, not the harness); for every other law of the group
  the country may hold, "not held, or its ``allowed_to_remove`` holds"; the political power the new
  law costs, tested in the ``limit`` and taken after it. The old law is removed and the new one
  added, so its ``on_add`` runs as it does from the screen.
* ``set_occupation_law``: the law's ``visible`` and ``available`` blocks (it has no cost).
* ``diplomacy_act``: ``guarantee`` and ``leave_faction``, the two acts that need nobody's answer.
  Every other act is refused with the reason and the faithful route, never approximated.

Each effect logs a marker (``LLMB|v5|click|<nonce>``) inside the guard, the way a custom window's
click does (``modcontext/gui.py``), so the log line is the proof the game let it through.

What no trigger can test is listed under ``unchecked`` and reported on the result: cost modifiers
(the base cost is charged), and for diplomacy the engine's own limits on who may be guaranteed.
Unverified against a live game, like the decisions: that ``add_ideas`` of a law replaces the one in
its slot is not assumed (the old one is removed first), and that ``leave_faction`` takes ``= yes``.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field

from .modcontext import script as S
from .modcontext.gui import CONSOLE_LINE, INBOX_LINE, marker
from .modcontext.script import COST_MODIFIER_NOTE
from .playset_text import DEFINES, define

_SAFE_ID = re.compile(r"^[A-Za-z0-9_.\-]+$")
_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")
_UNSCOPED = {"FROM", "PREV"}


@dataclass
class PolicyPlan:
    line: str | None = None
    reason: str = ""
    cost: float = 0.0
    unchecked: list[str] = field(default_factory=list)
    nonce: str = ""
    #: What the result says when the game logged the marker.
    done: str = ""
    #: Top-level thresholds of the law's ``available`` block the state line can check before
    #: anything is sent: ``(field, op, value)`` with field ``war_support`` or ``stability``.
    requires: list = field(default_factory=list)

    @property
    def executable(self) -> bool:
        return self.line is not None


def _refuse(reason: str) -> PolicyPlan:
    return PolicyPlan(reason=reason)


def _finish(country: str, guard: str, body: str, cost: float, unchecked: list[str], done: str,
            effect_command: str, console: bool, *, before: str = "", after: str = "") -> PolicyPlan:
    """``before``/``after``: effects around the ``if`` (a price the guard reads, worked out first)."""
    from .adapters.console import UnsafeConsoleLine, check_console_line

    nonce = "p" + secrets.token_hex(5)
    inner = f'if = {{ limit = {{ {guard or "always = yes"} }} {body} log = "{marker(nonce)}" }}'
    inner = " ".join(x for x in (before, inner, after) if x)
    line = f"{effect_command} {country} = {{ {inner} }}"
    limit = CONSOLE_LINE if console else INBOX_LINE
    if len(line) > limit:
        return _refuse(f"its conditions make a {len(line)}-character line (limit {limit})")
    if console:
        try:
            check_console_line(line)
        except UnsafeConsoleLine as exc:
            return _refuse(f"{exc} (the inbox has no such limit: use --transport inbox)")
    return PolicyPlan(line, "", cost, unchecked, nonce, done)


def finish(country: str, guard: str, body: str, cost: float, unchecked: list[str], done: str,
           effect_command: str = "eval_effect", console: bool = True) -> PolicyPlan:
    """One guarded effect with a marker inside the guard, for the other planners (the console)."""
    return _finish(country, guard, body, cost, unchecked, done, effect_command, console)


def _needs_dlc(what: str, dlcs, *blocks) -> PolicyPlan | None:
    """A refusal when ``has_dlc`` tests in ``blocks`` alone rule the item out for the active
    ``dlcs`` (None: unknown, nothing is refused). The game evaluates the blocks itself, so this
    is for saying why, in the DLC's name, before a line is written that could only fail."""
    if dlcs is None:
        return None
    gone: list[str] = []
    for block in blocks:
        if block and S.dlc_truth(block, dlcs) is False:
            gone += [n for n in S.dlc_names(block) if n not in dlcs and n not in gone]
    if not gone:
        return None
    from .dlc import needs_message

    return _refuse(needs_message(what, gone))


def _inline(*blocks) -> str:
    return " ".join(S.inline(b) for b in blocks if b)


# --- laws ---------------------------------------------------------------------------------


_THRESHOLDS = {"has_war_support": "war_support", "has_stability": "stability"}


def top_thresholds(block) -> list[tuple[str, str, float]]:
    """``has_war_support > 0.5`` and ``has_stability`` comparisons at the TOP level of a block
    (all ANDed there). Ones inside OR / NOT / if are left to the game."""
    out = []
    for item in block or []:
        if not isinstance(item, tuple) or len(item) != 3:
            continue
        key, op, value = item
        if key in _THRESHOLDS and op in (">", "<") and isinstance(value, str):
            try:
                out.append((_THRESHOLDS[key], op, float(value)))
            except ValueError:
                continue
    return out


def threshold_failure(requires, state) -> str | None:
    """Why the state line already shows a law's threshold unmet, or None."""
    names = {"war_support": "war support", "stability": "stability"}
    for field_name, op, value in requires or []:
        if not state.known(field_name):
            continue
        held = getattr(state, field_name)
        if (op == ">" and not held > value) or (op == "<" and not held < value):
            return (f"needs {names[field_name]} {op} {value:.0%}, {held:.0%} held "
                    "(the law's available block)")
    return None


def plan_law(law: dict, siblings: list[dict], country: str, *, effect_command: str = "eval_effect",
             console: bool = True, dlcs=None) -> PolicyPlan:
    """The line that changes ``country``'s ``law.category`` group to ``law``, or why it cannot.

    ``law`` and ``siblings`` are ``ModContext.ideas()["laws"]`` records of one group."""
    ident = law["id"]
    if not _SAFE_ID.match(ident):
        return _refuse("its id has characters the console would split on")
    if S.tag_truth(law["allowed"], country, dlcs) is False:
        return (_needs_dlc(f"law {ident}", dlcs, law["allowed"], law.get("visible") or [],
                           law.get("available") or [])
                or _refuse(f"its allowed block rules {country} out: this country never has it"))
    needs = _needs_dlc(f"law {ident}", dlcs, law.get("visible") or [], law.get("available") or [])
    if needs is not None:
        return needs
    cost = law["cost"]
    if cost is None:
        return _refuse("it names no cost: it is not a law a player picks on the politics screen "
                       "(a focus, event or decision sets it)")
    if cost < 0:
        return _refuse("a negative cost")
    others = [s for s in siblings if s["id"] != ident and _SAFE_ID.match(s["id"])]
    conditions = [law["allowed"], law.get("visible") or [], law.get("available") or []]
    leaving = []
    for other in others:
        removal = other.get("allowed_to_remove") or []
        if removal:
            conditions.append(removal)
            leaving.append((other["id"], removal))
    if any(S.mentions(block, _UNSCOPED) for block in conditions):
        return _refuse("its conditions read FROM/PREV, which have no value in a console scope")
    parts = [_inline(law["allowed"], law.get("visible"), law.get("available"))]
    for other_id, removal in leaving:
        parts.append(f"OR = {{ NOT = {{ has_idea = {other_id} }} AND = {{ {S.inline(removal)} }} }}")
    if cost:
        parts.append(f"has_political_power > {cost - 0.01:g}")
    parts.append(f"NOT = {{ has_idea = {ident} }}")
    guard = " ".join(p for p in parts if p)
    body = " ".join(f"if = {{ limit = {{ has_idea = {o['id']} }} remove_ideas = {o['id']} }}"
                    for o in others)
    body += f" add_ideas = {ident}"
    if cost:
        body += f" add_political_power = -{cost:g}"
    unchecked = [COST_MODIFIER_NOTE.format(names="the law group's <group>_cost_factor, "
                                                "political_power_cost"),
                 "the law you leave being known: whichever of the group is held is replaced"]
    plan = _finish(country, guard, body.strip(), cost, unchecked,
                   f"law changed to {ident}" + (f": {cost:g} political power spent" if cost else ""),
                   effect_command, console)
    plan.requires = top_thresholds(law.get("available") or [])
    return plan


# --- advisors -----------------------------------------------------------------------------

#: Triggers that read a character, not a country: in a country-scope guard they are errors the
#: game reads as false, so an advisor whose conditions use one is refused with the reason rather
#: than left to fail silently.
CHARACTER_TRIGGERS = {"has_character_flag", "is_hired_as_advisor", "not_already_hired_except_as",
                      "has_trait", "is_country_leader", "has_unit_leader", "is_unit_leader"}

#: The vanilla 1.20 advisor slots and how many a country has (common/idea_tags/00_idea.txt
#: ``character_slot`` lines), for a playset whose idea_tags cannot be read.
DEFAULT_SLOTS = {"political_advisor": 3, "theorist": 1, "army_chief": 1, "navy_chief": 1,
                 "air_chief": 1, "high_command": 3}


def slot_capacity(index) -> dict[str, int]:
    """Slot -> how many advisors of it a country can hire: the ``character_slot`` lines of the
    playset's common/idea_tags (the politics screen's and officer corps' slots), summed over the
    idea categories. A category is counted once (#459): a mod that defines ``government`` again
    in a file of its own replaces it, it does not add three more political advisor places; the
    definition read last in load order (playset.layered's file order) is the one kept. Which of
    two the engine keeps is not documented; the last is the override a mod means."""
    categories: dict[str, list[str]] = {}
    try:
        files = index.playset.layered("common/idea_tags")
    except Exception:  # noqa: BLE001 - no playset: the vanilla slots
        files = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for key, _op, body in S.parse(text):
            if key != "idea_categories" or not isinstance(body, list):
                continue
            for category, _o, spec in body:
                if category and isinstance(spec, list):
                    categories[category] = [str(v) for k, _x, v in spec
                                            if k == "character_slot" and isinstance(v, str)]
    found: dict[str, int] = {}
    for slots in categories.values():
        for slot in slots:
            found[slot] = found.get(slot, 0) + 1
    return found or dict(DEFAULT_SLOTS)


def slot_free_trigger(slot: str | None, capacity: int | None, others: list[str]) -> str:
    """A country-scope trigger that holds while ``slot`` has room: fewer than ``capacity`` of the
    other advisors that can fill it (their idea tokens, ``others``) are hired. The screen offers
    no hire into a full slot; ``activate_advisor`` is not documented to refuse one. "" when the
    slot cannot be full (fewer candidates than places) or is not known.
    count_triggers / has_idea: triggers_documentation.md."""
    tokens = sorted({t for t in others if t and _SAFE_ID.match(t)})
    if not slot or not capacity or len(tokens) < capacity:
        return ""
    return (f"NOT = {{ count_triggers = {{ amount = {capacity} "
            + " ".join(f"has_idea = {t}" for t in tokens) + " } }")


#: The country variables an advisor's price is worked out in (#487): the price, the slot's cost
#: factor plus one, and the political power left after paying it.
ADVISOR_VARS = ("llmb_adv_c", "llmb_adv_f", "llmb_adv_left")
#: The shared effect that takes the price worked out by ``advisor_price_effect``.
ADVISOR_PAY = "llm_bridge_pl_pay"


def advisor_price_effect(slot: str) -> str:
    """The shared effect that prices a hire in ``slot`` (#487)."""
    return f"llm_bridge_pl_price_{slot}"


def advisor_price_effects(slots) -> dict[str, str]:
    """Shared effects, name -> body, in the hiring country's scope (#487). The price of an
    advisor is its base cost times one plus the slot's cost factor, as the screen shows it: the
    ``<IdeaGroup>_cost_factor`` modifier, whose modified types include each advisor slot
    (political_advisor, theorist, army_chief, navy_chief, air_chief, high_command:
    modifiers_documentation.md, ``<IdeaGroup>_cost_factor``), read as ``modifier@<name>`` (the
    country's modifier total, dynamic_variables_documentation.md; vanilla
    SWE_scripted_effects.txt:824). A factor under -100% makes the hire free, never a gain.
    Before calling one, ``llmb_adv_c`` holds the base cost; after it ``llmb_adv_c`` is the price
    and ``llmb_adv_left`` the political power left after paying it. ``ADVISOR_PAY`` takes the
    price (add_political_power of a variable, as GUARANTEE_PAY) and clears the three variables.
    set_variable, add_to_variable, multiply_variable, subtract_from_variable, clear_variable:
    effects_documentation.md; check_variable: triggers_documentation.md."""
    c, f, left = ADVISOR_VARS
    out = {}
    for slot in sorted({s for s in slots if s and _SAFE_ID.match(s)}):
        out[advisor_price_effect(slot)] = (
            f"set_variable = {{ {f} = modifier@{slot}_cost_factor }} add_to_variable = {{ {f} = 1 }} "
            f"if = {{ limit = {{ check_variable = {{ {f} < 0 }} }} set_variable = {{ {f} = 0 }} }} "
            f"multiply_variable = {{ {c} = {f} }} "
            f"set_variable = {{ {left} = political_power }} subtract_from_variable = {{ {left} = {c} }}")
    out[ADVISOR_PAY] = (f"multiply_variable = {{ {c} = -1 }} add_political_power = {c} "
                        f"clear_variable = {c} clear_variable = {f} clear_variable = {left}")
    return out


def advisor_price(slot: str | None, cost: float, *, inline: bool = False) -> tuple[str, str, str]:
    """``(before, guard, charge)`` of a hire's price (#487): the base cost set and priced by the
    slot's shared effect first, the guard that holds while the country can pay the price
    (exactly the price is enough), and the charge. ``inline``: the shared effects' bodies written
    out (the plan route, whose line runs where the politics file may not be loaded). Without a
    slot (or a cost) the nominal cost is tested and charged, as before."""
    if not cost:
        return "", "", ""
    if not slot or not _SAFE_ID.match(slot):
        return "", f"has_political_power > {cost - 0.01:g}", f"add_political_power = -{cost:g}"
    c, _f, left = ADVISOR_VARS
    shared = advisor_price_effects([slot])
    price = shared[advisor_price_effect(slot)] if inline else f"{advisor_price_effect(slot)} = yes"
    pay = shared[ADVISOR_PAY] if inline else f"{ADVISOR_PAY} = yes"
    return (f"set_variable = {{ {c} = {cost:g} }} {price}",
            f"check_variable = {{ {left} > -0.01 }}", pay)


def advisor_guard(character: str, token: str | None, cost: float, conditions: dict[str, list],
                  slot_free: str | None = None, *, with_allowed: bool = True,
                  slot: str | None = None, inline: bool = False) -> tuple[str, str, str]:
    """``(refusal, guard, body)`` of one advisor hire in the country's scope: the role's
    ``allowed``/``visible``/``available`` blocks, the political power, not hired already, the
    slot's room (``slot_free``); the body hires and charges. ``refusal`` is "" when it can be
    written. Shared by :func:`plan_advisor` and the live shared effects (politics_live), which
    leave ``allowed`` out (``with_allowed=False``): a country gets a leaf for the advisor only when
    its ``allowed`` block holds for it outright (ModContext.advisors), so the test is spent."""
    allowed, visible, available = (conditions.get(k) or [] for k in ("allowed", "visible", "available"))
    blocks = [allowed, visible, available]
    if any(S.mentions(block, _UNSCOPED) for block in blocks):
        return "its conditions read FROM/PREV, which have no value in a console scope", "", ""
    if any(S.mentions(block, CHARACTER_TRIGGERS) for block in blocks):
        return ("its visible/available conditions test the character itself (a character flag "
                "or whether it is already hired), which a country-scope guard cannot copy: "
                "hire it on the screen"), "", ""
    parts = [_inline(*(blocks if with_allowed else blocks[1:]))]
    # With ``slot`` the price is the slot's (#487): the caller runs advisor_price's ``before``
    # ahead of the guard (the guard reads the price it leaves).
    _before, can_pay, charge = advisor_price(slot, cost, inline=inline)
    if can_pay:
        parts.append(can_pay)
    if token and _SAFE_ID.match(token):
        parts.append(f"NOT = {{ has_idea = {token} }}")
    if slot_free:
        parts.append(slot_free)
    guard = " ".join(p for p in parts if p)
    # activate_advisor takes the role's idea token (effects_documentation.md:640, "activate_advisor
    # = GER_character_token_air_chief"; every vanilla use names a token, e.g. IRQ_abd_al_ilah_regent),
    # which also picks the role of a character with several (#416 review).
    hire = token if token and _SAFE_ID.match(token) else character
    body = f"activate_advisor = {hire}" + (f" {charge}" if charge else "")
    return "", guard, body


def advisor_clear() -> str:
    """Clears the price variables after a hire's ``if``, taken or refused (#487)."""
    return " ".join(f"clear_variable = {v}" for v in ADVISOR_VARS)


def plan_advisor(advisor: str, character: str, token: str | None, cost: float,
                 conditions: dict[str, list], country: str, *, effect_command: str = "eval_effect",
                 console: bool = True, dlcs=None, slot_free: str | None = None,
                 slot: str | None = None) -> PolicyPlan:
    """The line that hires ``character`` as ``country``'s advisor: the role's own ``allowed``,
    ``visible`` and ``available`` blocks in the ``limit`` (the game evaluates them), the political
    power cost tested in it and taken after it, and a marker logged inside it. ``slot_free``: the
    trigger that the role's slot has room (:func:`slot_free_trigger`); None when it is not known,
    and the result then says the slot is unchecked."""
    if not _SAFE_ID.match(character):
        return _refuse("its id has characters the console would split on")
    if cost < 0:
        return _refuse("a negative cost")
    allowed, visible, available = (conditions.get(k) or [] for k in ("allowed", "visible", "available"))
    needs = _needs_dlc(f"advisor {advisor}", dlcs, allowed, visible, available)
    if needs is not None:
        return needs
    if S.tag_truth(allowed, country, dlcs) is False:
        return _refuse(f"its allowed block rules {country} out: this country never has this advisor")
    refused, guard, body = advisor_guard(character, token, cost, conditions, slot_free, slot=slot,
                                         inline=True)
    if refused:
        return _refuse(refused)
    before = advisor_price(slot, cost, inline=True)[0]
    slot_note = ("an advisor of that slot hired from outside this country's own list (an event's "
                 "add_advisor_role), or a slot added by script, is not counted" if slot_free is not None
                 else "whether the slot is free (activate_advisor into a full slot is unverified)")
    cost_note = ([] if before else
                 [COST_MODIFIER_NOTE.format(names=f"{slot or 'the slot'}_cost_factor")])
    unchecked = [*cost_note,
                 slot_note,
                 "the role's visible/available blocks are evaluated here in country scope; where the "
                 "game evaluates them in another the guard fails closed (nothing is hired)"]
    return _finish(country, guard, body, cost, unchecked,
                   f"{advisor} hired" + (f": {cost:g} political power before the slot's cost "
                                         "factor" if before else f": {cost:g} political power spent"
                                         if cost else ""),
                   effect_command, console, before=before, after=advisor_clear() if before else "")


# --- occupation laws ----------------------------------------------------------------------


#: The occupier's variable naming its default law by row (1-based, in the playset's sorted law
#: ids): the patched laws' ai_will_do reads it (politics_live.occupation_patch, #416).
OCCUPATION_VAR = "llmb_occ"


def plan_occupation_law(law: dict, country: str, occupied: str | None = None, *,
                        effect_command: str = "eval_effect", console: bool = True,
                        state: str | None = None, dlcs=None, row: int = 0) -> PolicyPlan:
    """The line that sets ``country``'s occupation law: the default, the override for ``occupied``
    (a country), or the override for one ``state`` (an id) the country controls and does not own.

    The default is set with ``set_occupation_law_where_available``, which also clears every
    country and state override below it (effects_documentation.md, 1.20): with plain
    ``set_occupation_law`` the default changed but every occupied state kept the law the AI had
    picked for it (rehearsal 8, #416: GER's default_law was harsh_quotas_occupation in the save
    while all 66 occupied states stayed on military_governor_occupation). ``row`` (the law's row in
    the sorted law ids) is stored in ``llmb_occ`` so the AI's later per-state picks lean to it."""
    ident = law["id"]
    if not _SAFE_ID.match(ident):
        return _refuse("its id has characters the console would split on")
    if occupied and state:
        return _refuse("name a country or a state, not both")
    visible, available = law.get("visible") or [], law.get("available") or []
    needs = _needs_dlc(f"occupation law {ident}", dlcs, visible, available)
    if needs is not None:
        return needs
    if S.tag_truth(visible, country, dlcs) is False:
        return _refuse("its visible block rules it out (`always = no`, or another tag): the game "
                       "never shows it to this country")
    if S.mentions([*visible, *available], _UNSCOPED):
        return _refuse("its visible/available conditions read FROM (the occupied country), which "
                       "have no value in a console scope: pick it on the screen, per country")
    guard = _inline(visible, available)
    if state:
        state = str(state).strip()
        if not state.isdigit():
            return _refuse(f"{state!r} is not a state id")
        guard = (guard + f" {state} = {{ is_controlled_by = {country} NOT = {{ is_owned_by = "
                         f"{country} }} }}").strip()
        body = f"{state} = {{ set_occupation_law = {ident} }}"
        done = f"occupation law {ident} set for state {state}"
    elif occupied:
        occupied = occupied.upper()
        if not _TAG.match(occupied):
            return _refuse(f"{occupied!r} is not a country tag")
        guard = (guard + f" any_occupied_country = {{ tag = {occupied} }}").strip()
        body = f"{occupied} = {{ set_occupation_law = {ident} }}"
        done = f"occupation law {ident} set for {occupied}'s land"
    else:
        body = f"set_occupation_law_where_available = {ident}"
        if row > 0:
            body += f" set_variable = {{ {OCCUPATION_VAR} = {row} }}"
        done = f"default occupation law set to {ident} (every country and state override cleared)"
    unchecked = ["the law's ai_will_do: the game's AI may pick another law for a state later "
                 "(the default leans it to this law only where the patched law files are "
                 "installed, and only for a law with an AI weight: secret_police_oversight has "
                 "none in 1.20)"]
    if state:
        unchecked.append("whether the law may be set on a state (a law can be limited to a country "
                         "or the default: the game declines it then, and nothing changes)")
    return _finish(country, guard, body, 0.0, unchecked, done, effect_command, console)


# --- diplomacy ----------------------------------------------------------------------------

#: act -> why it has no faithful effect, and where to go instead.
DIPLOMACY_REFUSALS: dict[str, str] = {
    "military_access": (
        "it needs the other country to accept, and the game's AI decides that; the effect that "
        "grants access would skip the answer. Use the diplomacy action where the mouse plays, or "
        "steer the AI: set_ai_directive befriend or ally"),
    "join_faction": (
        "it needs the faction leader to accept; add_to_faction would skip the answer. Use the "
        "diplomacy action where the mouse plays, or steer the AI: set_ai_directive ally"),
    "invite_to_faction": (
        "it needs the invited country to accept; add_to_faction would skip the answer. Use the "
        "diplomacy action where the mouse plays, or steer the AI: set_ai_directive ally"),
    "non_aggression_pact": (
        "it needs the other country to accept, and no effect asks it. Use the diplomacy action "
        "where the mouse plays, or steer the AI: set_ai_directive befriend"),
    "lend_lease": (
        "lend-lease is a standing contract the other side accepts, and send_equipment is a gift "
        "with none of its terms. Steer the AI: set_ai_directive lend_lease (it sends it itself), "
        "or use the diplomacy action where the mouse plays"),
    "send_volunteers": (
        "volunteers are divisions picked from an army, which no script scope reaches. Steer the "
        "AI: set_ai_directive volunteers, or use the diplomacy action where the mouse plays"),
    "send_attache": (
        "no effect sends an attache (only recall_attache exists). Use the diplomacy action where "
        "the mouse plays"),
    "improve_relations": (
        "it costs political power and time on a cooldown, and add_opinion_modifier would give the "
        "opinion without either. Use the diplomacy action where the mouse plays, or steer the AI: "
        "set_ai_directive befriend"),
    "justify_war_goal": (
        "justifying takes weeks (and political power) before the war goal exists, and "
        "create_wargoal gives it at once: that is a different game. Use the diplomacy action where "
        "the mouse plays, or steer the AI: set_ai_directive prepare_war (it justifies and masses "
        "troops itself) then declare_war"),
    "declare_war": (
        "declare_war_on skips the war goal, the justification time and the tension a declaration "
        "costs. Use the diplomacy action where the mouse plays, or steer the AI: set_ai_directive "
        "declare_war (it declares when its own rules allow)"),
}


def plan_diplomacy(action: str, target: str | None, country: str, *,
                   effect_command: str = "eval_effect", console: bool = True) -> PolicyPlan:
    """The line for ``guarantee`` or ``leave_faction``, or why the act is refused."""
    if action in DIPLOMACY_REFUSALS:
        return _refuse(f"{action} has no faithful effect: {DIPLOMACY_REFUSALS[action]}")
    if action == "leave_faction":
        # The screen's rule (DIPLOMACY_LEAVE_FACTION_FIGHTING_WAR_TOGETHER): not while fighting
        # a war beside a member (#670).
        guard = ("is_in_faction = yes NOT = { is_faction_leader = yes } NOT = { any_other_country "
                 f"= {{ is_in_faction_with = {country} has_war_together_with = {country} }} }}")
        unchecked = ["the faction's own rules on leaving (no trigger exposes them)"]
        return _finish(country, guard, "leave_faction = yes", 0.0, unchecked,
                       f"{country} left its faction", effect_command, console)
    if action != "guarantee":
        return _refuse(f"{action!r} is not a diplomatic act the harness knows")
    tag = (target or "").upper()
    if not _TAG.match(tag):
        return _refuse("guarantee needs a target: a country tag")
    if tag == country:
        return _refuse("a country cannot guarantee itself")
    before, guard_price, charge, after = guarantee_price(country)
    tension, other = GUARANTEE_RULE_VARS
    cost = define("GUARANTEE_COST")
    # #673: the screen's two rules on who may guarantee whom. World tension at least the
    # guarantor's guarantee_tension (its ideology's, e.g. 0.25 democratic and 0.4 neutral in
    # 00_ideologies.txt, plus its spirits'), and a target of its own ruling ideology unless it has
    # can_guarantee_other_ideologies (democratic only in vanilla). has_government = <TAG>: the
    # same ruling ideology group (vanilla uses ``has_government = ROOT``/``FROM`` that way).
    guard = (f"country_exists = {tag} NOT = {{ has_war_with = {tag} }} "
             f"NOT = {{ has_guaranteed = {tag} }} check_variable = {{ {tension} > -0.001 }} "
             f"OR = {{ check_variable = {{ {other} > 0 }} has_government = {tag} }} {guard_price}")
    unchecked = ["the engine's own limits on who may be guaranteed (\"they are too powerful compared "
                 "to us\", GU_NOT_THEY_ARE_TOO_POWERFUL: no trigger exposes them), and the world "
                 "tension a guarantee changes",
                 "the guard refuses below the guarantor's guarantee_tension "
                 "(GUARANTEE_TENSION_DESC) and a target of another ruling ideology unless the "
                 "guarantor can_guarantee_other_ideologies; its script form (global.threat and "
                 "modifier@ read into variables) awaits a live probe",
                 f"the price is {cost:g} political power for each guarantee held plus this "
                 "one (GUARANTEE_COST, \"each guarantee increases the cost\"); the exact scaling is "
                 "the engine's and unverified in a live game; cost modifiers are not applied"]
    return _finish(country, guard, f"{charge} give_guarantee = {tag}", cost,
                   unchecked, f"{country} now guarantees {tag}", effect_command, console,
                   before=before, after=after)


#: The base price of a guarantee (common/defines/00_defines.lua:169, 1.20: ``GUARANTEE_COST =
#: 15, -- Scale with the number of already guaranteed countries.``). The screen's tooltip:
#: "We currently guarantee $COUNT$ nations, and guaranteeing $NAME$ will then cost $COST$, as each
#: guarantee increases the cost" (diplomacy_l_english.yml:708, GUARANTEEE_COST2).
GUARANTEE_COST = DEFINES["GUARANTEE_COST"]
#: The country variables the price is worked out in.
GUARANTEE_VARS = ("llmb_gq_n", "llmb_gq_left")
#: The country variables the screen's rules are read into (#673): world tension minus the
#: guarantor's ``guarantee_tension`` modifier, and its ``can_guarantee_other_ideologies``.
GUARANTEE_RULE_VARS = ("llmb_gq_tn", "llmb_gq_oi")
#: What a guarantee's guard checks, for the text of a refusal (#673).
GUARANTEE_RULES = ("world tension at least the guarantor's guarantee_tension (its ideology's limit, "
                   "e.g. 25% for a democracy and 40% for a neutral country, plus its spirits')",
                   "a target of the guarantor's own ruling ideology, unless the guarantor "
                   "can_guarantee_other_ideologies (democracies in vanilla)",
                   f"the political power price ({GUARANTEE_COST} for each guarantee held plus this "
                   "one)", "not at war with the target and not guaranteeing it already")


#: Failed rule, as the live op logs it (guarantee_why) -> what the refusal says.
GUARANTEE_FAILED = {
    "tension": "world tension is below your guarantee_tension (your ideology's limit, e.g. 25% for "
               "a democracy and 40% for a neutral country, plus your spirits')",
    "ideology": "{target} has another ruling ideology and you lack can_guarantee_other_ideologies "
                "(democracies have it in vanilla)",
    "price": f"you lack the political power ({GUARANTEE_COST} for each guarantee held plus this one)",
    "war": "you are at war with {target}",
    "held": "you guarantee {target} already",
    "gone": "{target} does not exist",
}
_REFUSAL_LOG = "LLMB|v5|gqno|tag={tag}|other={target}|rule="
_LOG_TAIL = 256 * 1024


def guarantee_why(tag: str, target: str) -> str:
    """The ``else`` of the live op's guarantee guard: one game.log line for each rule that failed,
    after a ``begin`` line (#673: the mailbox's ok=2 cannot say which). Every trigger is the
    guard's own, negated; the price effect has filled the variables."""
    line = _REFUSAL_LOG.format(tag=tag, target=target)
    tension, other = GUARANTEE_RULE_VARS
    failed = {
        "tension": f"NOT = {{ check_variable = {{ {tension} > -0.001 }} }}",
        "ideology": f"NOT = {{ has_government = {target} }} NOT = {{ check_variable = {{ {other} > 0 }} }}",
        "price": f"NOT = {{ check_variable = {{ {GUARANTEE_VARS[1]} > -0.01 }} }}",
        "war": f"has_war_with = {target}",
        "held": f"has_guaranteed = {target}",
        "gone": f"NOT = {{ country_exists = {target} }}",
    }
    checks = " ".join(f'if = {{ limit = {{ {trigger} }} log = "{line}{rule}" }}'
                      for rule, trigger in failed.items())
    return f'else = {{ log = "{line}begin" {checks} }}'


def guarantee_refused(game_log=None, tag: str = "", target: str = "") -> str:
    """Why the game's guard refused a guarantee: the rules the op's newest attempt logged as
    failed, else every rule the guard checks, in the playset's terms (#673, #1159)."""
    from .playset_text import fit

    mark = _REFUSAL_LOG.format(tag=tag.upper(), target=target.upper())
    failed: list[str] = []
    try:
        with open(game_log, "rb") as handle:
            handle.seek(max(0, handle.seek(0, 2) - _LOG_TAIL))
            text = handle.read().decode("utf-8", "replace")
    except (OSError, TypeError):
        text = ""
    for found in re.findall(re.escape(mark) + r"(\w+)", text):
        failed = [] if found == "begin" else [*failed, found]
    said = [GUARANTEE_FAILED[r].format(target=target.upper()) for r in failed if r in GUARANTEE_FAILED]
    if said:
        return fit("the game's guard said no: " + "; ".join(said))
    return fit("the game's guard said no; a guarantee needs " + "; ".join(GUARANTEE_RULES))


#: The committed mod file with the two shared effects (guarantee_text): every guarantee leaf of
#: the live op calls them, so the price costs each per-country op file a few bytes a target, not
#: the whole count (the op files have a 12 MB budget, test_349_mod_static).
GUARANTEE_FILE = "common/scripted_effects/llm_bridge_guarantee.txt"
GUARANTEE_PRICE = "llm_bridge_guarantee_price"
GUARANTEE_PAY = "llm_bridge_guarantee_pay"


def guarantee_effects(cost: float | None = None) -> dict[str, str]:
    """The two shared effects, name -> body, in the acting country's scope. ``price`` counts the
    countries it guarantees now (every_other_country, PREV the acting country as in vanilla
    SWI_scripted_effects.txt:701-704) plus this one, times GUARANTEE_COST, and leaves its political
    power minus that (the ``political_power`` game variable, dynamic_variables_documentation.md)
    in ``llmb_gq_left``; ``pay`` takes the price (add_political_power of a variable, as vanilla
    WTT_politcal_power_struggle_decisions.txt:7899 does). every_other_country, set_variable,
    add_to_variable, multiply_variable, subtract_from_variable, clear_variable:
    effects_documentation.md; is_guaranteed_by: triggers_documentation.md."""
    n, left = GUARANTEE_VARS
    tension, other = GUARANTEE_RULE_VARS
    cost = define("GUARANTEE_COST") if cost is None else cost
    # #673: global.threat is world tension 0..1 (dynamic_variables_documentation.md, scope
    # global; vanilla reads global.countries and global.majors the same way), and
    # modifier@<name> a country's modifier total (vanilla SWE_scripted_effects.txt:824).
    return {
        GUARANTEE_PRICE: (f"set_variable = {{ {n} = 1 }} every_other_country = {{ limit = {{ "
                          f"is_guaranteed_by = PREV }} PREV = {{ add_to_variable = {{ {n} = 1 }} }} }} "
                          f"multiply_variable = {{ {n} = {cost:g} }} "
                          f"set_variable = {{ {left} = political_power }} "
                          f"subtract_from_variable = {{ {left} = {n} }} "
                          f"set_variable = {{ {tension} = global.threat }} "
                          f"subtract_from_variable = {{ {tension} = modifier@guarantee_tension }} "
                          f"set_variable = {{ {other} = modifier@can_guarantee_other_ideologies }}"),
        GUARANTEE_PAY: (f"multiply_variable = {{ {n} = -1 }} add_political_power = {n} "
                        f"clear_variable = {n} clear_variable = {left} "
                        f"clear_variable = {tension} clear_variable = {other}"),
    }


def guarantee_text(cost: float = GUARANTEE_COST) -> str:
    """The committed ``GUARANTEE_FILE`` (a test checks it matches); an install writes it with the
    playset's GUARANTEE_COST (playset_static, #1160)."""
    out = ["# GENERATED by hoi4-harness policy_effects.guarantee_text(): do not edit (a test checks it).",
           f"# The price of a guarantee (#459): GUARANTEE_COST = {cost:g} political power for "
           "each country guaranteed now",
           "# plus this one (common/defines/00_defines.lua:169; GUARANTEEE_COST2, "
           "diplomacy_l_english.yml:708).", ""]
    for name, body in guarantee_effects(cost).items():
        out += [f"{name} = {{", f"\t{body}", "}", ""]
    return "\n".join(out)


def guarantee_price(country: str) -> tuple[str, str, str, str]:
    """``(before, guard, charge, after)`` for a guarantee: the price worked out first (the shared
    effect), the guard that holds while the country can pay it, and the charge. ``after`` is
    empty: a refused guarantee leaves the two variables, which the next price overwrites.
    check_variable: triggers_documentation.md."""
    return (f"{GUARANTEE_PRICE} = yes", f"check_variable = {{ {GUARANTEE_VARS[1]} > -0.01 }}",
            f"{GUARANTEE_PAY} = yes", "")
