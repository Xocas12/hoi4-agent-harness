"""The officer corps (view ``officers``, parity 4c, R5 SEE): every commander with skills, traits
and the trait XP in progress, who commands which army, who is unassigned, and command power.

A player reads this on the officer corps screen and on each leader's panel: skills, traits, and a
progress bar per trait the leader is earning. Another country's officer corps is on none of their
screens, so ``id=TAG`` is refused.

Where it comes from (checked on a 1.20 save of 1942-09, 12-25):

* the country's commanders: ``countries.<TAG>.characters.character_status`` with
  ``unit_leader=yes`` names the character;
* the character (``character_manager``) holds the rank block, ``field_marshal``,
  ``corps_commander`` or ``navy_leader``. That block has ``id={ id=N type=4713 }``, the id the army
  screen's ``leader`` points at, plus ``skill``, ``attack_skill``..., ``experience``, ``traits``
  and ``in_progress={ trait=xp ... }``, the XP earned towards each trait;
* a trait's XP cost is its ``cost`` in ``common/unit_leader/*.txt`` (``cost = 1000`` for most);
* who commands what: the ``leader`` of each army (``orders_group``) and army group
  (``field_marshal_group``) in ``countries.<TAG>.theatres``.

The game also offers to recruit a new general for command power. That pool is generated when
the button is pressed and is not in the save, so this view does not show it.
"""

from __future__ import annotations

import bisect
import re

from . import hooks
from . import savescan as S

RANKS = ("field_marshal", "corps_commander", "navy_leader")
RANK_NAMES = {"field_marshal": "field marshal", "corps_commander": "general", "navy_leader": "admiral"}
SKILLS = ("attack_skill", "defense_skill", "planning_skill", "logistics_skill", "maneuvering_skill",
          "coordination_skill")
_LEADER_ID = re.compile(r"^\t+(field_marshal|corps_commander|navy_leader)=\{\s*\n"
                        r"\t+id=\{ id=(\d+) type=\d+ \}", re.M)
OTHER = ("another country's officer corps is on none of your screens: only your own commanders "
         "are shown")


def leader_index(scan: S.SaveScan) -> dict[str, tuple[str, str]]:
    """unit leader id (the army screen's ``leader``) -> (character id, rank)."""
    cache = ("leader_index",)
    if cache in scan._parsed:          # noqa: SLF001 - the scan's own per-save cache
        return scan._parsed[cache]     # noqa: SLF001
    chars = scan.characters()
    out: dict[str, tuple[str, str]] = {}
    offsets, ids = getattr(chars, "_offsets", []), getattr(chars, "_ids", [])
    start, end = getattr(chars, "_start", 0), getattr(chars, "_end", 0)
    if offsets:
        for m in _LEADER_ID.finditer(scan.text, start, end):
            slot = bisect.bisect_right(offsets, m.start()) - 1
            if slot >= 0:
                out[m.group(2)] = (str(ids[slot]), m.group(1))
    scan._parsed[cache] = out          # noqa: SLF001
    return out


def trait_costs(index) -> dict[str, float]:
    """trait id -> its XP cost (``cost``) in common/unit_leader."""
    from .event_steer import _Doc
    from .spirits import _children

    out: dict[str, float] = {}
    for path in S.files(index, "common/unit_leader"):
        text = S.read(path)
        if not text:
            continue
        try:
            doc = _Doc(text, strict=False)
        except ValueError:
            continue
        for a, b in doc.blocks(0, len(text), "leader_traits"):
            for trait, ta, tb in _children(doc, a, b):
                cost = doc.value(ta + 1, tb, "cost")
                try:
                    out[trait] = float(cost) if cost is not None else out.get(trait, 0.0)
                except ValueError:
                    continue
    return out


def _name(index, char: dict, block: dict) -> str:
    from .world_full import person

    token = str(char.get("token") or block.get("name") or char.get("name") or "")
    shown = S.name_of(index, token, "") if index is not None and token else ""
    return S.clean(shown) or person(token or "?")


def commands(scan: S.SaveScan, tag: str) -> dict[str, list[str]]:
    """unit leader id -> the armies and army groups it leads, by name."""
    out: dict[str, list[str]] = {}
    theatres = scan.country(tag, "theatres") or {}
    for theatre in S.items(theatres.get("theatre")):
        if not isinstance(theatre, dict):
            continue
        for key, kind in (("field_marshal_group", "army group"), ("orders_group", "army")):
            for group in S.items(theatre.get(key)):
                if isinstance(group, dict) and group.get("leader") and isinstance(group.get("name"), str):
                    out.setdefault(S.ident(group["leader"]), []).append(f"{group['name']} ({kind})")
    return out


def officers(scan: S.SaveScan, index, tag: str) -> list[dict]:
    """Every recruited commander of ``tag``, as the officer corps lists them."""
    status = scan.country(tag, "characters") or {}
    chars = scan.characters()
    costs = S.cached(index, "unit_leader_trait_costs", trait_costs) if index is not None else {}
    leading = commands(scan, tag)
    out = []
    for entry in S.items(status.get("character_status")):
        if not isinstance(entry, dict) or entry.get("unit_leader") != "yes":
            continue
        char = chars.get(S.ident(entry.get("character")))
        for rank in RANKS:
            block = char.get(rank) if char else None
            if not isinstance(block, dict):
                continue
            leader_id = S.ident(block.get("id"))
            progress = []
            for trait, xp in (block.get("in_progress") or {}).items():
                got = S.num(xp)
                if got > 0:
                    cost = costs.get(trait)
                    progress.append({"trait": S.name_of(index, trait, trait) if index is not None else trait,
                                     "id": trait, "xp": round(got, 1),
                                     **({"of": cost, "percent": round(100 * got / cost)} if cost else {})})
            progress.sort(key=lambda p: -(p.get("percent") or 0))
            traits = [str(t) for t in S.items(block.get("traits")) if isinstance(t, str)]
            one = {"name": _name(index, char, block), "rank": RANK_NAMES[rank],
                   "skill": int(S.num(block.get("skill"))),
                   **{k.replace("_skill", ""): int(S.num(block.get(k))) for k in SKILLS if k in block},
                   "experience": round(S.num(block.get("experience")), 1),
                   "traits": [S.name_of(index, t, t) if index is not None else t for t in traits],
                   "traits_in_progress": progress,
                   "commands": leading.get(leader_id) or []}
            out.append(one)
            break
    order = {"field marshal": 0, "general": 1, "admiral": 2}
    return sorted(out, key=lambda o: (order[o["rank"]], -o["skill"], o["name"]))


def view(scan: S.SaveScan, index, me: str, ident: str | None) -> dict:
    if ident and ident.upper() != me.upper():
        if not scan.has_country(ident.upper()):
            return {"error": f"{ident!r} is not a country: this view takes no id (or your own tag)"}
        return {"error": OTHER}
    found = officers(scan, index, me.upper())
    command_power = scan.country_value(me.upper(), "command_power")
    by_rank: dict[str, int] = {}
    for o in found:
        by_rank[o["rank"]] = by_rank.get(o["rank"], 0) + 1
    return {"view": "officers", "country": me.upper(),
            "command_power": round(S.num(command_power), 1) if command_power is not None else None,
            "by_rank": by_rank,
            "unassigned": [o["name"] for o in found if not o["commands"] and o["rank"] != "admiral"],
            "commanders": found,
            "note": "traits_in_progress: XP earned towards each trait against the trait's cost; a "
                    "trait is gained at 100%. Admirals' fleets are on the navy screen (view navy). "
                    "The recruit-a-general pool is drawn when that button is pressed and is not in "
                    "the save."}


@hooks.view("officers", "your officer corps: every field marshal, general and admiral with skills, "
                        "traits, trait XP in progress against its cost, the army each commands, the "
                        "unassigned ones, command power")
def officers_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    return view(scan, ctx.index, ctx.tag, ident)


def _register() -> None:
    try:
        from . import world_file
    except ImportError:  # pragma: no cover
        return
    from .armies_view import own_page

    world_file.register_page("you/officers.md", own_page("Officer corps", "officers",
                                                          "Your commanders (look view=officers)."))


_register()
