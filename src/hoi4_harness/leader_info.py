"""The country leader, the advisors and the high command, with what each trait does (view ``leader``).

A player reads this on the politics screen: the leader's portrait with ideology and traits, and
the advisor slots (political advisors, theorists, the three chiefs and the high command), each
hired character's traits on hover. Another country's leader, ideology and traits are on its
diplomacy screen, and its ideas, advisors among them, show at any intel (``INTEL_TO_SHOW_IDEAS =
{ 0.0, 0.0, 0.0, 0.0 }``, common/defines/00_defines.lua; #937): ``view politics id=TAG`` lists
them (world_full). ``id=TAG`` here shows the leader alone.

Where it comes from (checked 12-16 on a 1.20 autosave of 1939 and the 1.20 install):

* the leader: ``countries.<TAG>.politics.parties.<ruling party>.country_leader`` names the
  character; ``character_manager`` holds it (``country_leaders.country_leader`` with ``ideology``
  and ``traits``);
* the advisors: ``countries.<TAG>.characters.appointed_advisors`` lists ``{ slot character }``
  (``politics.ideas`` does not hold them in 1.20); the character's ``advisors.advisor`` for that
  slot has the ``traits`` and the ``political_power`` cost;
* what a trait does: ``common/country_leader/*.txt``, ``leader_traits = { <trait> = { ... } }``,
  modifier lines with the file's ``@variables`` resolved. ``ai_*`` lines, ``ai_will_do`` and
  ``hidden_modifier`` are not on the player's tooltip and are left out.
"""

from __future__ import annotations

import re

from . import hooks
from . import savescan as S
from .event_steer import _Doc, _flat
from .spirits import _children, _top_lines

#: Lines of a trait that are not effects a player reads.
META = {"random", "sprite", "allowed", "ai_will_do", "custom_modifier_tooltip", "hidden_modifier",
        "ai_strategy", "type", "name", "slot", "specialist_advisor_trait", "expert_advisor_trait",
        "genius_advisor_trait"}
EFFECT_BLOCKS = ("equipment_bonus", "targeted_modifier", "modifier")
MILITARY_SLOTS = ("army_chief", "navy_chief", "air_chief", "high_command")
_VAR = re.compile(r"(?m)^\s*(@[A-Za-z0-9_]+)\s*=\s*(-?[0-9.]+)")


def _traits(index) -> dict[str, str]:
    """trait id -> its effects as one line."""
    out: dict[str, str] = {}
    for path in S.files(index, "common/country_leader"):
        text = S.read(path)
        if not text:
            continue
        variables = dict(_VAR.findall(text))
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for a, b in doc.blocks(0, len(text), "leader_traits"):
            for trait, ta, tb in _children(doc, a, b):
                body = text[ta + 1:tb]
                parts = [f"{k} = {variables.get(v, v)}" for k, v in _top_lines(body)
                         if k not in META and not k.startswith("ai_")]
                for key in EFFECT_BLOCKS:
                    for x, y in doc.blocks(ta + 1, tb, key):
                        parts.append(f"{key}: {_flat(text[x + 1:y], 300)}")
                tip = doc.value(ta + 1, tb, "custom_modifier_tooltip")
                if tip:
                    parts.append(f"tooltip:{tip}")
                out[trait] = " ".join(parts)
    return out


def _effects(index, traits: list[str]) -> list[dict]:
    known = S.cached(index, "leader_traits", _traits) if index is not None else {}
    tips = {t: re.search(r"tooltip:(\S+)", known.get(t, "")) for t in traits}
    names = S.loc(index, set(traits) | {m.group(1) for m in tips.values() if m}) if index else {}
    out = []
    for trait in traits:
        effects = known.get(trait)
        if effects and tips[trait]:
            tip = S.clean(names.get(tips[trait].group(1), ""))
            effects = effects.replace(f"tooltip:{tips[trait].group(1)}", f"({tip})" if tip else "")
        out.append({"trait": S.clean(names.get(trait, "")) or trait, "id": trait,
                    "effects": (effects or "").strip() or "(no effects in common/country_leader)"})
    return out


def _person(index, char: dict, fallback: str) -> str:
    from .world_full import person

    token = str(char.get("name") or char.get("token") or "")
    return S.name_of(index, token, person(token or fallback)) if token else person(fallback)


def leader(scan: S.SaveScan, index, tag: str) -> dict | None:
    politics = scan.country(tag, "politics")
    if not isinstance(politics, dict):
        return None
    ruling = str(politics.get("ruling_party", ""))
    party = (politics.get("parties") or {}).get(ruling)
    entry = next((e for e in S.items((party or {}).get("country_leader")) if isinstance(e, dict)), None)
    out = {"ruling_party": S.name_of(index, ruling, ruling) if ruling else None,
           "ruling_party_id": ruling or None}
    if entry is None:
        return {**out, "leader": None}
    char = scan.characters().get(S.ident(entry.get("character")))
    ideology = str(entry.get("ideology", ""))
    roles = [r for held in S.items((char or {}).get("country_leaders")) if isinstance(held, dict)
             for r in S.items(held.get("country_leader")) if isinstance(r, dict)]
    role = next((r for r in roles if str(r.get("ideology")) == ideology), roles[0] if roles else {})
    traits = [str(t) for t in S.items(role.get("traits")) if isinstance(t, str)]
    return {**out, "leader": _person(index, char or {}, S.ident(entry.get("character"))),
            "ideology": S.name_of(index, ideology, ideology) if ideology else None,
            "traits": _effects(index, traits)}


def advisors(scan: S.SaveScan, index, tag: str) -> tuple[list[dict], list[dict]]:
    """(government advisors, military: chiefs and high command), as hired."""
    block = scan.country(tag, "characters") or {}
    government, military = [], []
    for entry in S.items(block.get("appointed_advisors")):
        if not isinstance(entry, dict):
            continue
        slot = str(entry.get("slot", ""))
        char = scan.characters().get(S.ident(entry.get("character")))
        role = next((a for a in S.items((char.get("advisors") or {}).get("advisor"))
                     if isinstance(a, dict) and str(a.get("slot")) == slot), {}) if char else {}
        traits = [str(t) for t in S.items(role.get("traits")) if isinstance(t, str)]
        one = {"slot": slot.replace("_", " "),
               "name": _person(index, char or {}, S.ident(entry.get("character"))),
               "traits": _effects(index, traits)}
        if role.get("political_power"):
            one["hire_cost_pp"] = S.num(role.get("political_power"))
        (military if slot in MILITARY_SLOTS else government).append(one)
    return government, military


def view(scan: S.SaveScan, index, me: str, ident: str | None) -> dict:
    tag = (ident or me).upper()
    if ident and not scan.has_country(tag):
        known = S.cached(index, "leader_traits", _traits) if index is not None else {}
        if ident in known:
            return {"view": "leader", **_effects(index, [ident])[0]}
        return {"error": f"no country {ident!r} in the last save and no leader trait of that id"}
    head = leader(scan, index, tag)
    if head is None:
        return {"error": f"{tag} has no government in the last save"}
    out = {"view": "leader", "country": tag, **head}
    if tag == me:
        out["advisors"], out["high_command"] = advisors(scan, index, tag)
    else:
        out["note"] = ("another country's advisors and high command are not on its diplomacy "
                       "screen: only its leader, ideology and traits")
    return out


@hooks.view("leader", "your country leader with ideology and what each trait does, your political "
                      "advisors and high command (chiefs, high command) with traits and effects; "
                      "id=TAG: that country's leader and traits; id=trait id: one trait")
def leader_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    return view(scan, ctx.index, ctx.tag, ident)
