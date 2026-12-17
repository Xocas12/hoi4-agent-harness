"""Plan orders that are one effect the game documents, at the price a player pays.

The wiki checklist (docs/player-surface-checklist.md) lists what a player does that the baked
plan could not. These are the ones a single documented effect does faithfully: unilateral (no
other side has to agree) and either free in the game too, or charged here what the game charges.
Each compiles to ``if = { limit = { <the game's own condition> } <effect> <charge> <marker> }``:
the marker sits inside the condition, so the plan's done-flag is set only when the game let the
order through, and a week it does not, the rule tries again (baked._done_flag).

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
        "does. Unilateral and free, as in the game.",
        _schema({**_TARGET, "lift": {"type": "boolean"}}, ["target"])),
    "recall_volunteers": Order(
        "Bring home the volunteers you have serving a country, as the diplomacy screen does. "
        "Runs only while you have volunteers there.",
        _schema(_TARGET, ["target"])),
    "release_subject": Order(
        "Release one of your subjects (puppets, dominions) as a free country. Runs only while it "
        "is your subject.",
        _schema(_TARGET, ["target"])),
    "kick_from_faction": Order(
        "As faction leader, remove a member from your faction. Runs only while you lead the "
        "faction and it is a member.",
        _schema(_TARGET, ["target"])),
    "dismantle_faction": Order(
        "As faction leader, dismantle your faction. Permanent: confirm must be true.",
        _schema({"confirm": {"type": "boolean", "const": True,
                             "description": "true: you mean it (it cannot be undone)"}},
                ["confirm"])),
    "grant_license": Order(
        "Grant a country a production licence for one of your equipment types (its newest "
        "variant), as the diplomacy screen does. Free for you, as in the game.",
        _schema({**_TARGET, "equipment": {"type": "string", "description":
                 "An equipment type id, e.g. infantry_equipment_1 or small_plane_airframe_1."}},
                ["target", "equipment"])),
    "set_doctrine": Order(
        "Take a grand doctrine or a subdoctrine in the officer corps screen, paying its "
        "experience cost (army, navy or air, from the game's files; cost reductions are not "
        "applied, so it can cost a little more than the screen shows). Waits until you have the "
        "experience. Ids are in the reference sheet (Doctrines).",
        _schema({"doctrine": {"type": "string"}}, ["doctrine"])),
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


def doctrines(index) -> dict[str, dict]:
    """Doctrine id -> {kind, cost, xp, available}: grand doctrines and subdoctrines."""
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
            for ident, body in _top_blocks(text).items():
                cost = re.search(r"\bxp_cost\s*=\s*([\d.]+)", body)
                xp = re.search(r"\bxp_type\s*=\s*(army|navy|air)", body)
                if not cost or not xp:
                    continue
                available = _inner(body, "available")
                found[ident] = {"kind": kind, "cost": float(cost.group(1)), "xp": xp.group(1),
                                "available": available}
    return found


def _inner(body: str, key: str) -> str:
    from .focus_steer import _close

    match = re.search(rf"\b{key}\s*=\s*\{{", body)
    if not match:
        return ""
    open_at = match.end() - 1
    try:
        return " ".join(body[open_at + 1:_close(body, open_at)].split())
    except (IndexError, ValueError):
        return ""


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

    if name == "trade_embargo":
        target = _target(args, tag, tags)
        if args.get("lift"):
            return guarded(f"country_exists = {target} is_embargoing = {target}",
                           f"break_embargo = {target}")
        return guarded(f"country_exists = {target} NOT = {{ is_embargoing = {target} }}",
                       f"send_embargo = {target}")
    if name == "recall_volunteers":
        target = _target(args, tag, tags)
        return guarded(f"country_exists = {target} {target} = {{ has_volunteers_amount_from = "
                       f"{{ tag = {tag} count > 0 }} }}", f"recall_volunteers_from = {target}")
    if name == "release_subject":
        target = _target(args, tag, tags)
        return guarded(f"country_exists = {target} {target} = {{ is_subject_of = {tag} }}",
                       f"end_puppet = {target}")
    if name == "kick_from_faction":
        target = _target(args, tag, tags)
        return guarded(f"is_faction_leader = yes is_in_faction_with = {target}",
                       f"remove_from_faction = {target}")
    if name == "dismantle_faction":
        return guarded("is_faction_leader = yes", "dismantle_faction = yes")
    if name == "grant_license":
        target = _target(args, tag, tags)
        equipment = str(args.get("equipment") or "")
        if not _ID.match(equipment):
            raise OrderError(f"equipment {equipment!r} is not an equipment type id")
        known = index.equipment_types() if index is not None and hasattr(index, "equipment_types") else None
        if known and equipment not in known:
            raise OrderError(f"there is no equipment type {equipment} in this game")
        return guarded(f"country_exists = {target}",
                       f"create_production_license = {{ target = {target} equipment = "
                       f"{{ type = {equipment} }} }}")
    if name == "set_doctrine":
        ident = str(args.get("doctrine") or "")
        known = doctrines(index) if index is not None else {}
        if ident not in known:
            raise OrderError(f"there is no doctrine {ident!r} (ids in the reference sheet)")
        d = known[ident]
        effect = "set_grand_doctrine" if d["kind"] == "grand" else "set_sub_doctrine"
        cost = d["cost"]
        limit = (f"NOT = {{ has_doctrine = {ident} }} has_{d['xp']}_experience > {cost - 0.01:g}"
                 + (f" {d['available']}" if d["available"] and d["available"] != "always = yes" else ""))
        return guarded(limit, f"{effect} = {ident} {d['xp']}_experience = -{cost:g}")
    if name == "add_faction_goal":
        goal = str(args.get("goal") or "")
        known = faction_goals(index) if index is not None else set()
        if not _ID.match(goal) or (known and goal not in known):
            raise OrderError(f"there is no faction goal {goal!r} (ids in the reference sheet)")
        return guarded("is_faction_leader = yes", f"add_faction_goal = {goal}")
    raise OrderError(f"{name} is not built")
