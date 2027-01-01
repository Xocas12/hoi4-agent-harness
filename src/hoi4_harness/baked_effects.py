"""Plan orders that are one effect the game documents, at the price a player pays.

The wiki checklist (docs/player-surface-checklist.md) lists what a player does that the baked
plan could not. These are the ones a single documented effect does faithfully: unilateral (no
other side has to agree) and either free in the game too, or charged here what the game charges.
Each compiles to ``if = { limit = { <the game's own condition> } <effect> <charge> <marker> }``:
the marker sits inside the condition, so the plan's done-flag is set only when the game let the
order through, and a week it does not, the rule tries again (baked._done_flag).

``trade_embargo`` and ``grant_license`` compile as the live ops do (diplo_live.plan_lines): one
click, one cost. ``release_subject`` is gone (#459): no 1.20 button frees a subject (the
diplomacy screen only reduces or raises autonomy, diplomacy_l_english.yml), so ``end_puppet``
did what no person can click; baked.INSTEAD says so when a plan names it.

What is NOT here, on purpose (the same line policy_effects.DIPLOMACY_REFUSALS draws): effects
that skip the other side's answer (military access, joining a faction, a non-aggression pact,
giving market access) or skip time and cost (create_wargoal, declare_war_on, build_railway).
Those are steered through the game's AI instead (set_ai_directive).

Effect and trigger names are from the game's documentation/effects_documentation.md and
triggers_documentation.md (1.20); doctrine costs from common/doctrines, faction goals from
common/factions/goals.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")
_ID = re.compile(r"^[A-Za-z0-9_.\-]+$")
_TOP = re.compile(r"^([A-Za-z0-9_]+)\s*=\s*\{", re.M)


class OrderError(ValueError):
    pass


@dataclass(frozen=True)
class Order:
    description: str
    parameters: dict


def _schema(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required}


_TARGET = {"target": {"type": "string",
                      "description": "A country tag, e.g. GER (civil-war sides too, e.g. D07)."}}

ORDERS: dict[str, Order] = {
    "trade_embargo": Order(
        "Embargo a country's trade, or lift your embargo (lift: true), as the diplomacy screen "
        "does: an embargo costs 100 political power and needs the target to have generated 30 "
        "world tension (EMBARGO_COST, EMBARGO_THREAT_THRESHOLD), both scaled by your "
        "embargo_cost_factor and embargo_threshold_factor (a democracy pays 50 and needs 15, a "
        "fascist country pays 200); lifting it is free. Waits until both hold.",
        _schema({**_TARGET, "lift": {"type": "boolean"}}, ["target"])),
    "recall_volunteers": Order(
        "Bring home the volunteers you have serving a country, as the diplomacy screen does. "
        "Runs only while you have volunteers there.",
        _schema(_TARGET, ["target"])),
    "kick_from_faction": Order(
        "As faction leader, remove a member from your faction. Runs only while you lead the "
        "faction, it is a member and the diplomacy screen would let it go: not a subject, no "
        "active dismissal rule that keeps it, and a member for at least 90 days.",
        _schema(_TARGET, ["target"])),
    "dismantle_faction": Order(
        "As faction leader, dismantle your faction. Runs only when it holds nobody but you and "
        "your subjects, as the diplomacy screen requires. Permanent: confirm must be true.",
        _schema({"confirm": {"type": "boolean", "const": True,
                             "description": "true: you mean it (it cannot be undone)"}},
                ["confirm"])),
    "grant_license": Order(
        "Answer a country's licence requests with yes: your AI is leaned to accept when they "
        "ask (steered, as the live op does). The game has no button that offers a licence "
        "unasked: they request one, pick the equipment and pay the civilian factories. "
        "equipment is ignored. Unproven in a live game: the game may ignore this steer.",
        _schema({**_TARGET, "equipment": {"type": "string", "description":
                 "Ignored: the country that asks picks the equipment."}},
                ["target"])),
    "set_doctrine": Order(
        "Take a grand doctrine or a subdoctrine in the officer corps screen, paying its "
        "experience cost (army, navy or air, from the game's files; cost reductions are not "
        "applied, so it can cost a little more than the screen shows). Waits until you have the "
        "experience. Ids are in the reference sheet (Doctrines).",
        _schema({"doctrine": {"type": "string"}}, ["doctrine"])),
    "take_spirit": Order(
        "Take an officer corps spirit (army, navy or air) in the officer corps screen, paying its "
        "experience: the spirit's own conditions, the screen's price with the country's cost "
        "modifiers, and it replaces the spirit of the same category you hold. Ids are the spirits "
        "of view=picks id=spirits. No other order takes a particular spirit: hire_advisor and "
        "change_law do not, and steer_spending only leans the game's AI.",
        _schema({"spirit": {"type": "string"}}, ["spirit"])),
    "steer_doctrine": Order(
        "Steered: weigh one grand doctrine or subdoctrine for the game's AI, which still picks "
        "when to spend the experience and pays what the screen asks: level more, much_more, only "
        "(it takes this one when it next takes one of its kind), forbid (never this one) or clear. "
        "For a doctrine taken at once, set_doctrine. Ids are in the reference sheet (Doctrines). "
        "Needs the weights installed with the live channel.",
        _schema({"doctrine": {"type": "string"},
                 "level": {"type": "string", "enum": ["more", "much_more", "only", "forbid", "clear"]}},
                ["doctrine", "level"])),
    "add_faction_goal": Order(
        "As faction leader, add a goal to your faction (ids in the reference sheet, Faction "
        "goals).",
        _schema({"goal": {"type": "string"}}, ["goal"])),
}


def _nonce(name: str, args: dict) -> str:
    text = json.dumps([name, args], sort_keys=True, separators=(",", ":"))
    return "e" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]


def _marker(name: str, args: dict) -> str:
    return f'log = "LLMB|v5|click|{_nonce(name, args)}"'


def _target(args: dict, tag: str, tags) -> str:
    target = str(args.get("target") or "").upper()
    if not _TAG.match(target):
        raise OrderError(f"target {args.get('target')!r} is not a country tag")
    if target == tag:
        raise OrderError("the target is your own country")
    dynamic = re.match(r"^D\d{2}$", target)
    if tags and target not in tags and not dynamic:
        raise OrderError(f"there is no country {target} in this game")
    return target


# --- data from the game's files -----------------------------------------------------------

def _files(index, folder: str) -> list[Path]:
    playset = getattr(index, "playset", None)
    if playset is not None and hasattr(playset, "layered"):
        out = []
        for path in playset.layered(folder):
            out.append(path)
        try:
            root = Path(playset.game_dir) / folder
            out += [p for p in root.rglob("*.txt") if p not in out]
        except (AttributeError, OSError):
            pass
        return out
    return []


def _top_blocks(text: str) -> dict[str, str]:
    from .focus_steer import _close

    out: dict[str, str] = {}
    for match in _TOP.finditer(text):
        open_at = match.end() - 1
        try:
            out[match.group(1)] = text[open_at + 1:_close(text, open_at)]
        except (IndexError, ValueError):
            continue
    return out


#: index id -> its doctrines: read once per playset (the live set_doctrine op compiles every
#: doctrine of a country at install, #416).
_DOCTRINES: dict[int, tuple[object, dict[str, dict]]] = {}


def doctrines(index) -> dict[str, dict]:
    """Doctrine id -> {kind, cost, xp, available, visible, folder, tracks, xor}: grand doctrines
    and subdoctrines. ``tracks``: a grand doctrine's (the tracks it opens) or a subdoctrine's
    (the tracks it may sit in); ``folder``: a grand doctrine's (a subdoctrine's is its grand
    doctrines'); ``available``/``visible``: the blocks inline ("" when absent)."""
    held = _DOCTRINES.get(id(index))
    if held is not None and held[0] is index:
        return held[1]
    from .modcontext import script as S

    found: dict[str, dict] = {}
    for kind, folder in (("grand", "common/doctrines/grand_doctrines"),
                         ("sub", "common/doctrines/subdoctrines")):
        for path in _files(index, folder):
            if path.name.startswith("_"):
                continue
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            for ident, _op, body in S.parse(text):
                if not ident or not isinstance(body, list):
                    continue
                cost, xp = S.number(S.text(body, "xp_cost")), S.text(body, "xp_type")
                if cost is None or xp not in ("army", "navy", "air"):
                    continue
                track = S.get(body, "tracks" if kind == "grand" else "track")
                tracks = S.bare(track) if isinstance(track, list) else ([track] if track else [])
                found[ident] = {"kind": kind, "cost": float(cost), "xp": xp,
                                "available": S.inline(S.block(body, "available") or []),
                                "visible": S.inline(S.block(body, "visible") or []),
                                "folder": S.text(body, "folder") or "",
                                "tracks": tracks, "xor": S.bare(S.block(body, "xor") or [])}
    _DOCTRINES[id(index)] = (index, found)
    return found


def doctrine_folders(index) -> dict[str, str]:
    """Folder id -> its ``allowed`` block inline (common/doctrines/folders)."""
    from .modcontext import script as S

    out: dict[str, str] = {}
    for path in _files(index, "common/doctrines/folders"):
        if path.name.startswith("_"):
            continue
        try:
            nodes = S.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            continue
        for ident, _op, body in nodes:
            if ident and isinstance(body, list):
                out[ident] = S.inline(S.block(body, "allowed") or [])
    return out


def doctrine_guard(ident: str, known: dict[str, dict], folders: dict[str, str] | None = None) -> str:
    """The officer corps screen's conditions for taking ``ident`` (a ``limit`` body), or
    OrderError when no screen would offer it: not held already; the experience its ``xp_cost``
    names (cost reductions are not applied: never cheaper than the screen); its ``visible`` and
    ``available`` blocks; its folder's ``allowed``; for a subdoctrine, a grand doctrine held that
    opens one of its tracks, and none of its ``xor`` set held. A held xor doctrine refuses even a
    replacement on the same track the screen allows: set_sub_doctrine picks the track itself."""
    d = known[ident]
    cost = d["cost"]
    parts = [f"NOT = {{ has_doctrine = {ident} }}", f"has_{d['xp']}_experience > {cost - 0.01:g}"]
    for key in ("visible", "available"):
        if d.get(key) and d[key] != "always = yes":
            parts.append(d[key])
    folder_names = {d.get("folder")} if d["kind"] == "grand" else set()
    if d["kind"] == "sub":
        tracks = set(d.get("tracks") or ())
        opens = sorted(g for g, v in known.items()
                       if v["kind"] == "grand" and tracks & set(v.get("tracks") or ()))
        if tracks and not opens:
            raise OrderError(f"no grand doctrine opens a track of {ident} ({', '.join(sorted(tracks))})")
        if opens:
            parts.append("OR = { " + " ".join(f"has_doctrine = {g}" for g in opens) + " }")
            folder_names = {known[g].get("folder") for g in opens}
        for other in d.get("xor") or ():
            if _ID.match(other):
                parts.append(f"NOT = {{ has_doctrine = {other} }}")
    for name in sorted(n for n in folder_names if n):
        allowed = (folders or {}).get(name)
        if allowed and allowed != "always = yes" and len(folder_names) == 1:
            parts.append(allowed)
    return " ".join(parts)


def doctrine_effect(ident: str, known: dict[str, dict]) -> str:
    """The effect that takes ``ident`` (no cost: the caller charges it).

    A grand doctrine: ``set_grand_doctrine``. A subdoctrine: ``set_sub_doctrine``, whose simple
    form "is assigned to the first matching track that the system can find"
    (effects_documentation.md:7781-7784), filled or not. Where a held grand doctrine opens more
    than one track the subdoctrine fits (1.20: the special forces subdoctrines, ``track = {
    special_forces_first special_forces_second }``), that could replace the subdoctrine in the
    first track while the second is empty; the officer corps screen puts it in the empty slot the
    player picks. So the extended form names the first matching track with no subdoctrine
    (has_subdoctrine_in_track, triggers_documentation.md:4879; ``track`` is the index among all
    the grand doctrine's tracks, ``folder`` its folder); only when every one is filled does the
    simple form replace one, as the screen allows (#459, from the #424 review)."""
    d = known[ident]
    if d["kind"] == "grand":
        return f"set_grand_doctrine = {ident}"
    simple = f"set_sub_doctrine = {ident}"
    mine = set(d.get("tracks") or ())
    branches = []
    for grand in sorted(g for g, v in known.items() if v["kind"] == "grand"):
        g = known[grand]
        slots = [(i, track) for i, track in enumerate(g.get("tracks") or ()) if track in mine]
        if len(slots) < 2 or not g.get("folder") or not all(_ID.match(t) for _i, t in slots):
            continue
        for i, track in slots:
            branches.append(f"limit = {{ has_doctrine = {grand} NOT = {{ has_subdoctrine_in_track = "
                            f"{track} }} }} set_sub_doctrine = {{ sub_doctrine = {ident} "
                            f"folder = {g['folder']} track = {i} }}")
    if not branches:
        return simple
    chain = [f"{'if' if n == 0 else 'else_if'} = {{ {b} }}" for n, b in enumerate(branches)]
    return " ".join(chain + [f"else = {{ {simple} }}"])


def spirit_list(index) -> dict[str, object]:
    """Officer corps spirit id -> its picks.Pick (category, cost, experience, conditions): the
    ideas view=picks lists as spirits."""
    from . import picks

    return {p.id: p for p in picks.catalog(index) if p.kind == "s" and p.cost is not None}


def spirit_parts(ident: str, known: dict) -> tuple[str, str, str]:
    """``(before, guard, body)`` of taking the spirit ``ident`` in the country's scope: its
    ``allowed``, ``visible`` and ``available`` blocks, not held, the experience the screen asks
    (the base cost times one plus the category's and the spirit type's cost factors), and the
    other spirits of its category (one slot each, common/idea_tags) given up.

    ``modifier@<name>`` for ``<IdeaGroup>_cost_factor`` and
    ``<IdeaCategory>_category_type_cost_factor``: modifiers_documentation.md;
    ``has_<xp>_experience > <variable>`` and ``<xp>_experience = <variable>``: as vanilla's
    FIN decisions and scripted effects write them."""
    from .modcontext import script as S
    from .policy_effects import _UNSCOPED

    pick = known[ident]
    blocks = [pick.conditions.get(k) or [] for k in ("allowed", "visible", "available")]
    if any(S.mentions(block, _UNSCOPED) for block in blocks):
        raise OrderError(f"{ident}: its conditions read FROM/PREV, which have no value here")
    xp = pick.currency.replace("_xp", "")
    before = (f"set_temp_variable = {{ llmb_sp_f = 1 }} "
              f"add_to_temp_variable = {{ llmb_sp_f = modifier@{pick.group}_cost_factor }} "
              f"add_to_temp_variable = {{ llmb_sp_f = modifier@{xp}_spirit_category_type_cost_factor }} "
              f"if = {{ limit = {{ check_variable = {{ llmb_sp_f < 0 }} }} "
              f"set_temp_variable = {{ llmb_sp_f = 0 }} }} "
              f"set_temp_variable = {{ llmb_sp_c = {pick.cost:g} }} "
              f"multiply_temp_variable = {{ llmb_sp_c = llmb_sp_f }} "
              f"set_temp_variable = {{ llmb_sp_n = llmb_sp_c }} "
              f"subtract_from_temp_variable = {{ llmb_sp_n = 0.01 }}")
    guard = " ".join(p for p in [f"NOT = {{ has_idea = {ident} }}",
                                 *[S.inline(block) for block in blocks],
                                 f"has_{xp}_experience > llmb_sp_n"] if p)
    others = " ".join(f"if = {{ limit = {{ has_idea = {o} }} remove_ideas = {o} }}"
                      for o, p in sorted(known.items()) if o != ident and p.group == pick.group)
    body = (f"{others} add_ideas = {ident} multiply_temp_variable = {{ llmb_sp_c = -1 }} "
            f"{xp}_experience = llmb_sp_c").strip()
    return before, guard, body


def faction_goals(index) -> set[str]:
    goals: set[str] = set()
    for path in _files(index, "common/factions/goals"):
        if path.name.startswith("_"):
            continue
        try:
            goals |= set(_top_blocks(path.read_text(encoding="utf-8-sig", errors="replace")))
        except OSError:
            continue
    return goals


def reference_lines(index) -> list[str]:
    """For the model's reference sheet."""
    lines = []
    docs = doctrines(index)
    if docs:
        for kind in ("grand", "sub"):
            ids = sorted(f"{d} ({v['cost']:g} {v['xp']} xp)" for d, v in docs.items() if v["kind"] == kind)
            lines.append(f"Doctrines ({kind}): " + ", ".join(ids))
    goals = faction_goals(index)
    if goals:
        lines.append("Faction goals: " + ", ".join(sorted(goals)))
    return lines


# --- compiling --------------------------------------------------------------------------------

def compile_order(name: str, args: dict, tag: str, index=None) -> list[str]:
    """The effect script for one order in ``tag``'s scope."""
    if name not in ORDERS:
        raise OrderError(f"{name!r} is not an effect order")
    tag = tag.upper()
    tags = getattr(index, "tags", None)
    mark = _marker(name, args)

    def guarded(limit: str, effect: str) -> list[str]:
        return [f"if = {{ limit = {{ {limit} }} {effect} {mark} }}"]

    if name in ("trade_embargo", "grant_license"):
        # The diplomacy screen's click, compiled as the live op compiles it (diplo_live): the
        # embargo's 100 political power and 30 generated tension; grant_license is the answer to
        # their requests, since no 1.20 button offers a licence unasked (#459).
        from . import diplo_live

        _target(args, tag, tags)
        kind_args = {"target": args.get("target")}
        if name == "trade_embargo":
            kind_args["lift"] = args.get("lift")
        try:
            return diplo_live.plan_lines(name, kind_args, tag, index)
        except diplo_live.DiploError as exc:
            raise OrderError(str(exc)) from None
    if name == "recall_volunteers":
        target = _target(args, tag, tags)
        return guarded(f"country_exists = {target} {target} = {{ has_volunteers_amount_from = "
                       f"{{ tag = {tag} count > 0 }} }}", f"recall_volunteers_from = {target}")
    if name == "kick_from_faction":
        target = _target(args, tag, tags)
        # #782: the live op's dismissal rules (llm_bridge_faction_may_dismiss, generated by
        # faction_detail.mod_texts, which also holds the 90-day rule for new members).
        from .faction_detail import DISMISS_TRIGGER
        return guarded(f"is_faction_leader = yes is_in_faction_with = {target} "
                       f"{target} = {{ {DISMISS_TRIGGER} = yes }}",
                       f"remove_from_faction = {target}")
    if name == "dismantle_faction":
        # The screen's rule (DIPLOMACY_DISMANTLE_FACTION_LEADER_NOT_ALONE): only a faction that
        # holds the leader and its subjects, and nobody else, can be dismantled (#669).
        return guarded(f"is_faction_leader = yes NOT = {{ any_other_country = {{ "
                       f"is_in_faction_with = {tag} NOT = {{ is_subject_of = {tag} }} }} }}",
                       "dismantle_faction = yes")
    if name == "steer_doctrine":
        from . import steer_patch

        if index is None or not steer_patch.bound():
            raise OrderError("the doctrine weights are not installed for this playset (they come "
                             "with the live channel's install); set_doctrine takes one at once")
        try:
            want = steer_patch.doctrine_args(index, args, tag)
        except ValueError as exc:
            raise OrderError(str(exc)) from None
        var = steer_patch.variable("doctrine", want["row"])
        return [f"set_variable = {{ {var} = {want['step']} }} {mark}"]
    if name == "set_doctrine":
        ident = str(args.get("doctrine") or "")
        known = doctrines(index) if index is not None else {}
        if ident not in known:
            raise OrderError(f"there is no doctrine {ident!r} (ids in the reference sheet)")
        d = known[ident]
        cost = d["cost"]
        # set_grand_doctrine / set_sub_doctrine / <xp>_experience: effects_documentation.md;
        # has_doctrine / has_<xp>_experience: triggers_documentation.md
        limit = doctrine_guard(ident, known, doctrine_folders(index))
        return guarded(limit, f"{doctrine_effect(ident, known)} {d['xp']}_experience = -{cost:g}")
    if name == "take_spirit":
        ident = str(args.get("spirit") or "")
        known = spirit_list(index) if index is not None else {}
        if ident not in known or not _ID.match(ident):
            raise OrderError(f"there is no officer corps spirit {ident!r} (view=picks id=spirits)")
        before, limit, body = spirit_parts(ident, known)
        return [before, *guarded(limit, body)]
    if name == "add_faction_goal":
        goal = str(args.get("goal") or "")
        known = faction_goals(index) if index is not None else set()
        if not _ID.match(goal) or (known and goal not in known):
            raise OrderError(f"there is no faction goal {goal!r} (ids in the reference sheet)")
        return guarded("is_faction_leader = yes", f"add_faction_goal = {goal}")
    raise OrderError(f"{name} is not built")
