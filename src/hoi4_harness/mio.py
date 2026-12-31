"""Military Industrial Organisations: the MIO screen, and which trait the country's MIOs take next.

View ``mio`` (the country's own MIOs, as its player sees them): each MIO's size, funds, unspent
trait points, traits taken, the production lines it is assigned to; ``id=<MIO token>`` for its
whole trait tree (each trait's bonuses, parents, exclusions and whether it can be taken now) and
its policies with their political-power price. Definitions come from
``common/military_industrial_organization/organizations`` (``include``, ``trait``, ``add_trait``,
``override_trait``, ``remove_trait``, as its ``_documentation.md`` describes), the state from the
save's ``countries/<TAG>/production/industrial_organisations``.

Order ``prefer_mio_trait``: the AI, which runs the country, spends each MIO's trait points itself
(a point comes with each size-up, paid for by the MIO's funds); this order makes it spend them
on the way to one trait. The mod overrides the file that defines the MIO with a copy in which every
trait of the tree has an ``ai_will_do`` modifier keyed on a flag of that MIO,
``llmb_pref_<trait>``: off the way to the trait, ``factor = 0`` while the flag is set and the
trait is not completed (nor one of its exclusive traits); on the way, ``factor = 10``. The order
sets the flag on the country's own MIO (``every_military_industrial_organization`` limited by
``is_military_industrial_organization``: see the orders section), guarded as the MIO screen is.
The MIO still needs the points: nothing is given.

Order ``unlock_mio_trait``: the trait a player would click next. ``complete_mio_trait`` cannot
do it (it adds the trait AND one size, so the point a player spends stays unspent: a free trait;
effects_documentation.md:2852-2866), so the order sets the same flag as ``prefer_mio_trait`` and is
refused unless the trait can be reached at all; the MIO's AI spends its next unspent point on it
(or on the parent it still needs) as soon as it has one. Nothing is given: the point still comes
from the MIO's own size-up.
The order's guard carries the trait's own ``visible``/``available`` blocks (``FROM`` written as
``owner``), and a live order the last save shows out of reach is refused before it is posted,
naming what is missing (#1285). An ack is the flag set, not the trait taken: a standing order the
next save shows untaken is reported in the status line as not applied, with why.

Order ``attach_mio_policy``: no effect attaches a policy, but a policy may carry an ``ai_will_do``
("this affects how likely AI is to spend PP on this policy",
common/military_industrial_organization/policies/_documentation.md), and the AI running the
country attaches policies itself. The order sets ONE MIO flag, ``llmb_pol``, whose value names
the policy (``set_mio_flag = { flag = llmb_pol value = <n> }``, n = the policy's row in
``policy_table``, the playset's sorted policy tokens: effects_documentation.md:7212); a new order
overwrites the value, so an earlier policy stops weighing. The mod overrides the four policy
files with copies in which every policy has ``ai_will_do = { base = 1 modifier = { factor = 0
has_mio_flag = llmb_pol NOT = { <llmb_pol is n> } } modifier = { add = 100 <llmb_pol is n> } }``
("is n" written with the documented ``value <`` form of has_mio_flag, triggers_documentation.md
:4311-4325): the flagged MIO's AI picks that policy (paying its political power and waiting its
cooldown, as a player does) and no other while the flag is set. ``clear: true`` drops it. The
flags are per MIO, so no other country's MIOs change. The patch is the same whatever the plan
says, so the live channel can set the flag with no new file.

Live (``LIVE_OPS``, the mailbox): ``unlock_mio_trait`` (which also carries ``prefer_mio_trait``)
and ``attach_mio_policy`` are mailbox ops over per-country tables. The MIO is the dispatch's
branch, and a country's leaves are only the MIOs it can have (``tag_mios``, from each MIO's
``allowed``); the trait or policy travels as its row and is the op's loop count, the flag counted
up to it (``_counted``). The trait goes to a second flag, ``llmb_live`` (one per MIO, its value the
trait's row in ``trait_table``), which every organisation file's traits are weighted on
(``live_mod_files``), so the live order needs no per-plan patch. The tables are the playset's,
known at install: ``mb_ops.install_live`` binds the index (air_navy.bind_index; ``bind_index``
here) before it collects ``LIVE_OPS``. Each leaf is guarded per row (the trait in this MIO's
tree and still open, the policy one ``has_mio_policy`` allows), so a row the MIO cannot take acks
ok=2. The latest trait order wins: a live one clears the plan's ``llmb_pref_*`` flags of that
MIO, a plan one clears ``llmb_live``. The rows are positions in the playset's sorted tables, so a
save continued after the mod list or the game adds a trait or policy reads its standing flags
against the new rows (re-issue the orders then).

UNVERIFIED: policies/_documentation.md:83-89 gives the scope of a policy's allowed/visible/
available/on_add/on_remove ("MIO scope") but not of its ``ai_will_do``. has_mio_flag is
INDUSTRIAL_ORG only (triggers_documentation.md:4313). If the game evaluates the policy's
``ai_will_do`` in country scope the weights never apply and error.log fills with "has_mio_flag:
Invalid Scope" lines from the policy files: ``scope_errors(error_log_text)`` finds them, and the
overnight run must show it empty (and the policy attached in the save) before this order counts
as working. A trait's ``ai_will_do`` has the same open question (docs/features/production.md).

Assigning a MIO to an existing production line has no effect (mouse only); the AI assigns
manufacturers itself. A NEW line can name one (``add_equipment_production``'s
``industrial_manufacturer``, effects_documentation.md:1228), which is production.py's
``add_production_line``, not this module.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from . import hooks
from . import industry_files as files
from . import industry_save as save
from .event_steer import _Doc, _flat
from .modcontext import script as S
from .spirits import _children

FOLDER = "common/military_industrial_organization/organizations"
FLAG = "llmb_pref_"
_ID = re.compile(r"^[A-Za-z0-9_.\-]+$")
_WORD = re.compile(r"[A-Za-z0-9_.\-]+")
_PARENT_KEYS = {"traits", "num_parents_needed"}
BONUS_BLOCKS = ("equipment_bonus", "production_bonus", "organization_modifier")


@dataclass
class Trait:
    token: str
    name: str
    parents: list[str] = field(default_factory=list)
    needed: int = 0
    exclusive: list[str] = field(default_factory=list)
    bonuses: str = ""
    #: The ``ai_will_do`` block's inside (None without one).
    ai: str | None = None
    #: The MIO whose file defines the trait.
    origin: str = ""
    #: The trait's own ``visible`` and ``available`` blocks, parsed (modcontext.script nodes):
    #: MIO scope, ``FROM`` the owner country (vanilla's ``FROM = { original_tag = SOV }``). The
    #: MIO screen greys out a trait whose ``available`` fails (#1285).
    visible: list = field(default_factory=list)
    available: list = field(default_factory=list)


@dataclass
class Mio:
    token: str
    rel: str
    span: tuple[int, int]
    include: str | None
    equipment: list[str]
    initial: str
    #: token -> spans of this MIO's own ``trait``/``add_trait`` blocks (two for an MTG/no-MTG pair).
    own: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    overrides: dict[str, list[tuple[int, int]]] = field(default_factory=dict)
    removed: set[str] = field(default_factory=set)
    traits: dict[str, Trait] = field(default_factory=dict)
    patches: dict[str, Trait] = field(default_factory=dict)


@dataclass
class Library:
    mios: dict[str, Mio]
    texts: dict[str, str]
    docs: dict[str, _Doc]

    def tree(self, token: str, _seen: frozenset = frozenset()) -> dict[str, Trait]:
        """Every trait of a MIO, its includes resolved."""
        mio = self.mios.get(token)
        if mio is None or token in _seen:
            return {}
        out: dict[str, Trait] = {}
        if mio.include:
            out = {k: Trait(**vars(v)) for k, v in self.tree(mio.include, _seen | {token}).items()}
        for gone in mio.removed:
            out.pop(gone, None)
        for key, patch in mio.patches.items():
            if key in out:
                base = out[key]
                for name in ("parents", "exclusive", "bonuses", "ai"):
                    value = getattr(patch, name)
                    if value:
                        setattr(base, name, value)
                if patch.parents:
                    base.needed = patch.needed
        out.update({k: Trait(**vars(v)) for k, v in mio.traits.items()})
        return out

    def equipment(self, token: str) -> list[str]:
        """The MIO's equipment types, from its own definition or the one it includes."""
        seen = set()
        while token in self.mios and token not in seen:
            seen.add(token)
            if self.mios[token].equipment:
                return self.mios[token].equipment
            token = self.mios[token].include or ""
        return []


def _words(text: str) -> list[str]:
    return _WORD.findall(_flat(text, 100000))


def _trait(doc: _Doc, a: int, b: int, origin: str) -> Trait | None:
    token = doc.value(a + 1, b, "token")
    if not token:
        return None
    text = doc.text
    parents: list[str] = []
    needed = 0
    for x, y in doc.blocks(a + 1, b, "parent"):
        for p, q in doc.blocks(x + 1, y, "traits"):
            parents += _words(text[p + 1:q])
        need = doc.value(x + 1, y, "num_parents_needed")
        needed = int(need) if need and need.isdigit() else 1
    for x, y in doc.blocks(a + 1, b, "any_parent"):
        parents += _words(text[x + 1:y])
        needed = 1
    for x, y in doc.blocks(a + 1, b, "all_parents"):
        found = _words(text[x + 1:y])
        parents += found
        needed = len(found)
    exclusive = [w for x, y in doc.blocks(a + 1, b, "mutually_exclusive") for w in _words(text[x + 1:y])]
    bonuses = []
    for key in BONUS_BLOCKS:
        for x, y in doc.blocks(a + 1, b, key):
            body = _flat(text[x + 1:y], 400)
            if body:
                bonuses.append(f"{key}: {body}")
    limit = doc.blocks(a + 1, b, "limit_to_equipment_type")
    if limit:
        bonuses.append("for " + " ".join(_words(text[limit[0][0] + 1:limit[0][1]])))
    ai = doc.blocks(a + 1, b, "ai_will_do")
    shown = [n for x, y in doc.blocks(a + 1, b, "visible") for n in S.parse(text[x + 1:y])]
    ready = [n for x, y in doc.blocks(a + 1, b, "available") for n in S.parse(text[x + 1:y])]
    return Trait(token, doc.value(a + 1, b, "name") or token, parents, needed, exclusive,
                 " | ".join(bonuses), _flat(text[ai[0][0] + 1:ai[0][1]], 10 ** 9) if ai else None, origin,
                 shown, ready)


def library(index) -> Library:
    """Every MIO of the playset's organisation files (read once per index)."""
    hit = getattr(index, "_llmb_mio_library", None)
    if hit is not None:
        return hit
    mios: dict[str, Mio] = {}
    texts: dict[str, str] = {}
    docs: dict[str, _Doc] = {}
    for rel, path in files.source_files(index, FOLDER).items():
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            doc = _Doc(text, strict=False)
        except (OSError, ValueError):
            continue
        texts[rel], docs[rel] = text, doc
        for token, a, b in _children(doc, -1, len(text)):
            include = doc.value(a + 1, b, "include")
            eq = doc.blocks(a + 1, b, "equipment_type")
            init = doc.blocks(a + 1, b, "initial_trait")
            mio = Mio(token, rel, (a, b), include,
                      _words(text[eq[0][0] + 1:eq[0][1]]) if eq else [],
                      (doc.value(init[0][0] + 1, init[0][1], "name") or "") if init else "")
            for key in ("trait", "add_trait"):
                for x, y in doc.blocks(a + 1, b, key):
                    trait = _trait(doc, x, y, token)
                    if trait is not None:
                        mio.own.setdefault(trait.token, []).append((x, y))
                        mio.traits.setdefault(trait.token, trait)
            for x, y in doc.blocks(a + 1, b, "override_trait"):
                trait = _trait(doc, x, y, token)
                if trait is not None:
                    mio.overrides.setdefault(trait.token, []).append((x, y))
                    mio.patches[trait.token] = trait
            for x, y in doc.blocks(a + 1, b, "remove_trait"):
                mio.removed.update(_words(text[x + 1:y]))
            mios[token] = mio
    out = Library(mios, texts, docs)
    try:
        index._llmb_mio_library = out
    except AttributeError:
        pass
    return out


# --- the view -----------------------------------------------------------------------------------

def _state(industry) -> dict[str, dict]:
    """The country's MIOs from the save: token -> {id, funds, size, points, traits, policies, flags}."""
    out = {}
    for token, body in save.get(industry.production, "industrial_organisations") or []:
        if not token or not isinstance(body, list):
            continue
        out[token] = {
            "id": save.ref(save.get(body, "id")),
            "funds": save.num(save.get(body, "funds")),
            "size": int(save.num(save.get(body, "size"))),
            "points": int(save.num(save.get(body, "points"))),
            "traits": [str(save.get(u, "trait")) for u in save.every(body, "unlocked")
                       if save.get(u, "trait")],
            "policies": save.bare(save.get(body, "allowed_policies")),
            "flags": [k for k, _v in save.get(body, "flags") or [] if k],
            "flag_values": {k: int(save.num(save.get(v, "value", v) if isinstance(v, list) else v))
                            for k, v in save.get(body, "flags") or [] if k},
            "research_bonus": save.num(save.get(body, "research_bonus")),
            # The attached policy and the end of its cooldown (``policy=`` and ``cooldown="<date>"``
            # in the MIO's block: GER's Messerschmitt in rehearsal 8's 1942 saves).
            "attached": str(save.get(body, "policy") or "").strip('"'),
            "cooldown": str(save.get(body, "cooldown") or "").strip('"'),
            # A policy attached shows under a key of its own; none in the 1939 save checked.
            "other": {k: v for k, v in body if k and "polic" in k and k != "allowed_policies"},
        }
    return out


_TAG_IN_LIMIT = re.compile(r"\b(?:original_tag|tag)\s*=\s*([A-Z0-9]{3})\b")
_FOCUS = re.compile(r"\bhas_completed_focus\s*=\s*([A-Za-z0-9_.\-]+)")


def hidden(lib: Library, token: str, tag: str, completed) -> bool:
    """True when the MIO's ``visible`` hides it from ``tag``'s player.

    Vanilla writes ``visible`` as ``IF = { limit = { FROM = { original_tag = X } } FROM = {
    has_completed_focus = ... } }`` (GER's Skoda MIOs before GER_integrate_czech_manufacturers,
    SOV's for ETH): an IF whose limit names the country and whose body names focuses, none of
    them completed, hides it. Any other shape is taken as visible (it is not evaluated).
    ``completed`` None (no save picture) hides nothing."""
    mio = lib.mios.get(token)
    if mio is None or completed is None:
        return False
    doc = lib.docs[mio.rel]
    done = set(completed)
    for a, b in doc.blocks(mio.span[0] + 1, mio.span[1], "visible"):
        for x, y in doc.blocks(a + 1, b, "IF") + doc.blocks(a + 1, b, "if"):
            limit = doc.blocks(x + 1, y, "limit")
            if not limit:
                continue
            tags = set(_TAG_IN_LIMIT.findall(doc.text[limit[0][0]:limit[0][1]]))
            if tag.upper() not in tags:
                continue
            body = doc.text[limit[0][1] + 1:y]
            focuses = _FOCUS.findall(body)
            if focuses and not done.intersection(focuses):
                return True
    return False


def _completed(ctx):
    world = getattr(ctx, "world", None)
    country = getattr(world, "countries", {}).get(ctx.tag.upper()) if world is not None else None
    return list(country.completed) if country is not None else None


def _lines(industry) -> dict[str, list[str]]:
    """MIO id -> the designs of the production lines it is assigned to."""
    out: dict[str, list[str]] = {}
    for kind, body in industry.production or []:
        if kind in ("military_lines", "naval_lines"):
            mio = save.ref(save.get(body, "industrial_manufacturer"))
            if mio:
                out.setdefault(mio, []).append(
                    industry.design(save.ref(save.get(body, "equipment_variant_index"))))
    return out


# --- a trait's own conditions (#1285) -----------------------------------------------------------
#
# V1-B: SOV ordered 13 merge-plant traits (unlock_mio_trait) that the game never gave. Each acked
# ok=1, since the order only sets the flag the MIO's AI weighs, and the model heard "delivered".
# 11 need SOV_merge_tank_and_materiel_plants or SOV_merge_naval_plants, which SOV never completed.
# The other 2, merge_plant_no_28 for Ilyushin, were ordered while SOV_merge_aircraft_plants was
# not yet done (1938-05, 1941-06; it completed between the 1942-01-12 and 1942-07-17 saves).
# Then MiG's standing order for the same trait took it first. Its on_complete sets
# SOV_merge_plant_no_28_flag, and every other MIO's copy of the trait needs that flag unset.
# Now the trait's own conditions are read against the last save, the live guard carries them,
# and a standing order the save shows untaken is reported as not applied, with why.


@dataclass
class Facts:
    """What the last save says about one country: the date, its completed focuses, its country
    flags and its MIOs (``_state``). Any of them None: not known."""

    tag: str
    date: str | None = None
    focuses: set | None = None
    flags: set | None = None
    mios: dict | None = None


#: tag -> the newest Facts the view or the status line read (the live pre-check uses them)
_FACTS: dict[str, Facts] = {}


def remember(facts: Facts) -> None:
    _FACTS[facts.tag.upper()] = facts


def facts_for(tag: str) -> Facts | None:
    return _FACTS.get(str(tag).upper())


def _country_facts(ctx, industry) -> Facts:
    world = getattr(ctx, "world", None)
    country = getattr(world, "countries", {}).get(ctx.tag.upper()) if world is not None else None
    focuses = set(country.completed) if country is not None else None
    flags = set(getattr(country, "flags", None) or {}) if country is not None else None
    return Facts(ctx.tag.upper(), getattr(industry, "date", None), focuses, flags, _state(industry))


#: The keys that switch to the owner country inside a trait's conditions (MIO scope).
_OWNER = {"FROM", "owner"}


def owner_scoped(nodes) -> list:
    """The nodes with ``FROM`` written as ``owner``: inside the live guard the trigger runs in
    the MIO's scope from a country-scope leaf, where FROM is not the owner (vanilla's own
    ``available`` blocks use both forms, 222 FROM and 63 owner in 1.20)."""
    out = []
    for key, op, value in nodes:
        key = "owner" if key == "FROM" else key
        out.append((key, op, owner_scoped(value) if isinstance(value, list) else value))
    return out


def conditions_text(trait: Trait) -> str:
    """The trait's visible and available blocks as one MIO-scope trigger line ('' for none)."""
    return S.inline(owner_scoped(trait.visible + trait.available))


def _atom_truth(key: str, value, facts: Facts) -> tuple[bool | None, str]:
    """One country-scope trigger: (value, its words). None: not known offline."""
    v = str(value)
    if key == "has_completed_focus":
        if facts.focuses is None:
            return None, f"focus {v} completed"
        return v in facts.focuses, f"focus {v} completed"
    if key == "has_country_flag":
        flag = v if not isinstance(value, list) else str(dict((k, w) for k, _o, w in value).get("flag"))
        if facts.flags is None:
            return None, f"country flag {flag} set"
        return flag in facts.flags, f"country flag {flag} set"
    if key in ("original_tag", "tag"):
        return v.upper() == facts.tag, f"{key} {v}"
    if key == "always":
        return v == "yes", f"always {v}"
    return None, S.readable([(key, "=", value)], limit=1)


def _negated(node, facts: Facts) -> str:
    """The words of a NOT whose inside holds: ``needs country flag X NOT set``."""
    key, _op, value = node
    if not isinstance(value, list):
        return f"needs NOT {_atom_truth(key, value, facts)[1]}"
    return "needs NOT " + S.readable([node], limit=2)


def _truth(nodes, facts: Facts, country: bool) -> tuple[bool | None, list[str], list[str]]:
    """All of ``nodes`` (an AND): (value, what failed, what is not known). ``country``: in the
    owner's scope (inside FROM/owner), where the country triggers can be read."""
    failed: list[str] = []
    unknown: list[str] = []
    value: bool | None = True
    for key, _op, body in nodes:
        if key is None:
            continue
        if key in _OWNER and isinstance(body, list):
            v, f, u = _truth(body, facts, True)
        elif key == "AND" and isinstance(body, list):
            v, f, u = _truth(body, facts, country)
        elif key == "NOT" and isinstance(body, list):
            parts = [_truth([n], facts, country) for n in body]
            if any(p[0] is True for p in parts):
                v, f, u = False, [_negated(n, facts) for n, p in zip(body, parts, strict=True)
                                  if p[0] is True], []
            elif all(p[0] is False for p in parts):
                v, f, u = True, [], []
            else:
                v, f, u = None, [], ["not " + S.readable(body, limit=3)]
        elif key == "OR" and isinstance(body, list):
            parts = [_truth([n], facts, country) for n in body]
            if any(p[0] is True for p in parts):
                v, f, u = True, [], []
            elif parts and all(p[0] is False for p in parts):
                v, f, u = False, ["one of: " + S.readable(body, limit=4)], []
            else:
                v, f, u = None, [], ["one of: " + S.readable(body, limit=4)]
        elif country and not isinstance(body, list) or key == "has_country_flag":
            v, words = _atom_truth(key, body, facts)
            f, u = ([] if v is not False else [f"needs {words}"]), ([words] if v is None else [])
        else:
            v, f, u = None, [], [S.readable([(key, "=", body)], limit=2)]
        failed += f
        unknown += u
        if v is False:
            value = False
        elif v is None and value is True:
            value = None
    return value, failed, unknown


def condition_truth(trait: Trait, facts: Facts | None) -> tuple[bool | None, list[str], list[str]]:
    """The trait's own visible and available blocks against ``facts``: (value, what failed,
    what cannot be read offline). No facts: every condition is unknown."""
    nodes = trait.visible + trait.available
    if not nodes:
        return True, [], []
    if facts is None:
        return None, [], [S.readable(nodes, limit=4)]
    return _truth(nodes, facts, False)


def trait_refusal(tag: str, args: dict, index=None) -> str | None:
    """Why ``unlock_mio_trait``/``prefer_mio_trait`` ``args`` cannot apply, from the last save
    (:func:`facts_for`): the MIO lacks it, the trait or one exclusive with it is taken, the
    trait's own conditions fail, or no path of parents can be taken. None: nothing known
    against it (the game's guard still decides)."""
    if args.get("clear") in (True, "yes"):
        return None
    index = index if _has_playset(index) else _bound()
    facts = facts_for(tag)
    if not _has_playset(index) or facts is None:
        return None
    token, trait = str(args.get("mio") or ""), str(args.get("trait") or "")
    lib = library(index)
    tree = lib.tree(token)
    if trait not in tree:
        return None
    have = (facts.mios or {}).get(token)
    if facts.mios is not None and have is None:
        return f"{tag} has no MIO {token} in the {facts.date or 'last'} save"
    done = set((have or {}).get("traits") or [])
    if trait in done:
        return f"{token} has already taken {trait}"
    return _blocked(trait, tree, done, facts, set())


def _blocked(trait: str, tree: dict, done: set, facts: Facts, seen: set) -> str | None:
    """Why ``trait`` can never be reached from ``done`` on the save's facts, else None."""
    if trait in done or trait in seen:
        return None
    seen = seen | {trait}
    t = tree[trait]
    closed = [e for e in t.exclusive if e in done]
    if closed:
        return f"{trait} is closed: {', '.join(closed)} is taken and excludes it"
    value, failed, _unknown = condition_truth(t, facts)
    if value is False:
        return f"{trait} is not available in the {facts.date or 'last'} save: " + "; ".join(failed)
    parents = [p for p in t.parents if p in tree]
    if not parents:
        return None
    need = max(t.needed, 1)
    open_ = [p for p in parents if p in done or _blocked(p, tree, done, facts, seen) is None]
    if len(open_) >= need:
        return None
    why = [_blocked(p, tree, done, facts, seen) for p in parents if p not in open_]
    some = "none" if not open_ else f"only {len(open_)}"
    return (f"{trait} needs {need} of {', '.join(parents)}, and {some} can be taken: "
            + "; ".join(w for w in why if w))


def unapplied(facts: Facts, lib: Library, index) -> list[tuple[str, str, str]]:
    """The MIOs whose standing live trait order (llmb_live) the save shows not taken yet:
    (MIO, trait, why). The order only steers the MIO's next point, so this is where the model
    hears that it has not happened, and why."""
    out = []
    for token, have in sorted((facts.mios or {}).items()):
        wanted = standing_orders(have.get("flag_values") or {}, lib, index).get("live_trait_order")
        if not wanted or wanted not in lib.tree(token) or wanted in have.get("traits", []):
            continue
        tree = lib.tree(token)
        why = _blocked(wanted, tree, set(have.get("traits") or []), facts, set())
        if why is None:
            why = ("waits for a trait point (one comes with each size-up)" if not have.get("points")
                   else f"{have['points']} unspent point(s): it goes to this trait or a parent at the "
                        "MIO's next pick")
        out.append((token, wanted, why))
    return out


def status(trait: Trait, done: set[str], tree: dict[str, Trait], facts: Facts | None = None) -> str:
    """What the MIO screen shows for ``trait``: completed, closed, waiting for parents, not
    available (with what its own conditions miss, #1285), or can be taken."""
    if trait.token in done:
        return "completed"
    blocked = [e for e in trait.exclusive if e in done]
    if blocked:
        return f"closed by {', '.join(blocked)}"
    value, missing, unknown = condition_truth(trait, facts)
    if value is False:
        return "not available: " + "; ".join(missing)
    have = [p for p in trait.parents if p in done]
    if trait.parents and len(have) < max(trait.needed, 1):
        return f"needs {max(trait.needed, 1)} of {', '.join(trait.parents)}"
    if unknown:
        return "can be taken if " + "; ".join(unknown)
    return "can be taken"


@hooks.view("mio", "your military industrial organisations: size, funds, unspent trait points, "
                   "traits, lines; id=<MIO token> for its trait tree and policies")
def mio_view(ctx, ident):
    industry = save.from_context(ctx)
    if industry is None or industry.production is None:
        return {"error": "no text save of this country has been read yet (the game autosaves monthly)"}
    mios = _state(industry)
    lib = library(ctx.index) if ctx.index is not None else Library({}, {}, {})
    done_focuses = _completed(ctx)
    facts = _country_facts(ctx, industry)
    remember(facts)
    mios = {t: m for t, m in mios.items() if not hidden(lib, t, ctx.tag, done_focuses)}
    if not mios:
        return {"view": "mio", "mios": [], "note": "your country has no MIOs in the last save"}
    lines = _lines(industry)
    names = files.names(ctx.index, set(mios)) if ctx.index is not None else {}
    if ident:
        token = str(ident).strip()
        if token not in mios:
            return {"error": f"{ctx.tag} has no MIO {token!r} (tokens are in the mio view)"}
        have = mios[token]
        tree = lib.tree(token)
        done = set(have["traits"])
        tnames = files.names(ctx.index, {t.name for t in tree.values()}) if ctx.index else {}
        traits = []
        for trait in tree.values():
            one = {"token": trait.token, "name": tnames.get(trait.name, trait.name),
                   "status": status(trait, done, tree, facts)}
            if trait.bonuses:
                from .effect_words import words_for
                one["bonuses"] = words_for(ctx.index).of_bonuses(trait.bonuses, full=True)
            if trait.parents:
                one["after"] = (("all of " if trait.needed > 1 and trait.needed == len(trait.parents)
                                 else f"{max(trait.needed, 1)} of ") + ", ".join(trait.parents))
            if trait.exclusive:
                one["excludes"] = trait.exclusive
            traits.append(one)
        costs = {p: {k: save.num(v) for k, v in body if k}
                 for p, body in save.get(industry.production, "policies") or []
                 if p and isinstance(body, list)}
        prefs = [f[len(FLAG):] for f in have["flags"] if f.startswith(FLAG)]
        out = {"view": "mio", "token": token, "name": names.get(token, token),
               "size": have["size"], "funds": round(have["funds"], 1),
               "unspent_trait_points": have["points"],
               "lines": lines.get(have["id"] or "", []),
               "equipment": lib.equipment(token),
               "traits": traits,
               "policies": [{"id": p, "political_power": costs.get(p, {}).get("cost"),
                             "cooldown_days": costs.get(p, {}).get("cooldown")}
                            for p in have["policies"]],
               "notes": ["status reads each trait's own conditions against this save (focuses, "
                         "country flags); 'can be taken if' names what it cannot read",
                         "unlock_mio_trait / prefer_mio_trait: the MIO's next points go to that "
                         "trait (it still spends its own points); attach_mio_policy: the AI "
                         "attaches that policy, paying its political power"]}
        if prefs:
            out["preferred"] = prefs
        out.update(standing_orders(have["flag_values"], lib, ctx.index))
        waiting = [why for mio_, _t, why in unapplied(facts, lib, ctx.index) if mio_ == token]
        if waiting:
            out["live_trait_order_status"] = "not applied in this save: " + waiting[0]
        if out.get("policy_order"):
            out["policy_order_status"] = policy_order_status(
                out["policy_order"], have, costs.get(out["policy_order"], {}).get("cost"),
                _political_power(ctx), industry.date)
        if have["research_bonus"]:
            out["research_bonus"] = have["research_bonus"]
        if have["other"]:
            out["attached_policy"] = have["other"]
        return out
    rows = []
    for token, have in mios.items():
        size_note = (f"size {have['size']}, funds {have['funds']:.0f}, "
                     f"{have['points']} unspent point(s)")
        tree = lib.tree(token)
        done = set(have["traits"])
        ready = [t.token for t in tree.values() if status(t, done, tree, facts) == "can be taken"]
        row = {"token": token, "name": names.get(token, token), "state": size_note,
               "traits": f"{len(done)} of {len(tree)}" if tree else str(len(done)),
               "lines": lines.get(have["id"] or "", [])}
        if have["points"] and ready:
            row["can_take_now"] = ready[:8]
        rows.append(row)
    rows.sort(key=lambda r: (not r["lines"], r["token"]))
    return {"view": "mio", "date": industry.date, "mios": rows,
            "note": "id=<token> for one MIO's trait tree, bonuses and policies"}


def _political_power(ctx) -> float | None:
    """The country's political power in the save the view reads (None: not found)."""
    try:
        from . import savescan

        politics = savescan.of(ctx).country(ctx.tag, "politics") or {}
        value = politics.get("political_power")
        return None if value is None else float(value)
    except Exception:  # noqa: BLE001 - a save without it: the status says nothing of the price
        return None


def policy_order_status(order: str, have: dict, cost, power, date: str | None) -> str:
    """What the standing attach_mio_policy order is waiting for, in the save's terms (#415).

    No 1.20 effect attaches a policy (effects_documentation.md has only add/set_mio_policy_cost and
    _cooldown), so the order is a standing weight on the AI's own choice: the AI attaches it when
    it spends political power on a policy, which needs the price (25 by default,
    DEFAULT_INITIAL_POLICY_ATTACH_COST) and the MIO's cooldown run out, as on the policy screen.
    Rehearsal 8: GER's order stood from 1942.4.5 and its political power was -24.5, 6.8 and 21.7
    at the next three monthly saves, under the 25 the policy costs, so nothing was attached."""
    if have.get("attached") == order:
        return "attached"
    waits = []
    if cost is not None and (power is None or power < cost):
        have_pp = f" (you have {power:.1f})" if power is not None else ""
        waits.append(f"{cost:g} political power{have_pp}")
    cooldown = have.get("cooldown") or ""
    if cooldown and date and _date_key(cooldown) > _date_key(date):
        waits.append(f"this MIO's policy cooldown, until {cooldown}")
    held = f"; {have['attached']} is attached now" if have.get("attached") else ""
    need = " and ".join(waits) if waits else "the AI's next political power spending on a policy"
    return (f"standing, not attached yet{held}: the AI attaches it when it spends on a policy, "
            f"which needs {need}. No effect attaches a policy outright, so the AI's own "
            "spending decides the day")


def _date_key(text: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", text)[:4])


def standing_orders(flag_values: dict, lib: Library, index) -> dict:
    """The MIO's live orders read back from its flags: the trait its next points go to
    (``llmb_live``) and the policy the AI is to attach (``llmb_pol``), by their table rows."""
    out = {}
    for flag, key, table in ((LIVE_FLAG, "live_trait_order", lambda: trait_table(lib)),
                             (POLICY_FLAG, "policy_order", lambda: policy_table(index))):
        n = flag_values.get(flag)
        if not n:
            continue
        rows = table() if lib.mios else ()
        out[key] = rows[n - 1] if 0 < n <= len(rows) else f"row {n} (not in this playset's table)"
    return out


@hooks.government
def mio_line(ctx):
    industry = save.from_context(ctx)
    if industry is None or industry.production is None:
        return []
    lib = library(ctx.index) if getattr(ctx.index, "playset", None) is not None else None
    done_focuses = _completed(ctx)
    facts = _country_facts(ctx, industry)
    remember(facts)
    ready = [(t, m["points"]) for t, m in (facts.mios or {}).items()
             if m["points"] > 0 and not (lib and hidden(lib, t, ctx.tag, done_focuses))]
    out = []
    if ready:
        out.append("- MIOs with unspent trait points: " + ", ".join(f"{t} ({p})" for t, p in ready[:8])
                   + (" ..." if len(ready) > 8 else ""))
    # #1285: an unlock_mio_trait order is only a flag until the MIO spends a point on it; the
    # save is where it shows taken or not
    pending = unapplied(facts, lib, ctx.index) if lib is not None else []
    if pending:
        out.append(f"- MIO trait orders NOT applied in the {facts.date or 'last'} save: "
                   + "; ".join(f"{m} -> {t}: {why}" for m, t, why in pending[:6])
                   + (" ..." if len(pending) > 6 else ""))
    return out


# --- orders -----------------------------------------------------------------------------------
#
# Every order runs in the country's scope and reaches its MIO through
# ``every_military_industrial_organization`` (effects_documentation.md:3938) limited by
# ``is_military_industrial_organization`` (triggers_documentation.md:5968): the country's own MIO
# of that token, never another country's copy of a generic MIO. The guard is
# ``any_military_industrial_organization`` (triggers_documentation.md:1459), which like the MIO
# screen sees only visible MIOs, with ``is_mio_available`` (triggers_documentation.md:5995): a
# MIO the screen shows locked takes no order. The click marker sits inside the guard, so a plan
# rule retries until the MIO is there and a live post acks ok=2 while it is not.

#: The live channel's playset index (``bind_index``); ``mb_ops.install_live`` binds air_navy's
#: before it collects the ops, and :func:`_bound` falls back to that one.
_LIVE_INDEX: list = [None]


def bind_index(index) -> None:
    """Give the live ops the playset index their tables (MIO, trait and policy tokens) come from."""
    _LIVE_INDEX[0] = index


def _bound():
    if _LIVE_INDEX[0] is not None:
        return _LIVE_INDEX[0]
    try:
        from .air_navy import _LIVE_INDEX as shared
    except Exception:  # noqa: BLE001 - no bound index: the live ops have placeholder tables
        return None
    return shared[0]


def _has_playset(index) -> bool:
    return index is not None and hasattr(index, "playset")


def _check(args, index) -> tuple[str, str]:
    token, trait = str(args.get("mio") or ""), str(args.get("trait") or "")
    if not _ID.match(token):
        raise hooks.OrderError(f"mio {token!r} is not a MIO token (tokens are in the mio view)")
    if not _ID.match(trait):
        raise hooks.OrderError(f"trait {trait!r} is not a trait token (mio view, id=<MIO>)")
    if _has_playset(index):
        lib = library(index)
        if token not in lib.mios:
            raise hooks.OrderError(f"there is no MIO {token} in this playset's organisation files")
        if trait not in lib.tree(token):
            raise hooks.OrderError(f"{token} has no trait {trait} (its tree is in the mio view, "
                                   f"id={token})")
    return token, trait


def _marker(name: str, args: dict) -> str:
    from .baked_effects import _marker as marker

    return marker(name, args)


def has_mio(token: str, *, available: bool = True, extra: str = "") -> str:
    """Trigger (country scope): the country has the MIO ``token``, visible (and available)."""
    inner = f"is_military_industrial_organization = {token}"
    if available:
        inner += " is_mio_available = yes"
    if extra:
        inner += f" {extra}"
    return f"any_military_industrial_organization = {{ {inner} }}"


def on_mio(token: str, effect: str) -> str:
    """Effect (country scope): ``effect`` in the scope of the country's own MIO ``token``."""
    return (f"every_military_industrial_organization = {{ limit = {{ "
            f"is_military_industrial_organization = {token} }} {effect} }}")


def guarded(token: str, effect: str, marker: str, *, available: bool = True, extra: str = "") -> str:
    return (f"if = {{ limit = {{ {has_mio(token, available=available, extra=extra)} }} "
            f"{on_mio(token, effect)} {marker} }}")


def _open(trait: str, tree: dict[str, Trait]) -> str:
    """MIO-scope triggers: ``trait`` is not taken, nor closed by a trait exclusive with it, and
    its own visible and available blocks hold (#1285: the MIO screen greys it out otherwise, and
    the order then sets a flag the MIO's AI can never act on)."""
    closed = tree[trait].exclusive if trait in tree else []
    own = conditions_text(tree[trait]) if trait in tree else ""
    return " ".join([f"NOT = {{ is_mio_trait_completed = {trait} }}"]
                    + [f"NOT = {{ is_mio_trait_completed = {e} }}" for e in closed]
                    + ([own] if own else []))


@hooks.order("prefer_mio_trait",
             "Have one of your MIOs spend its trait points on the way to a trait (the parents "
             "first), as you would pick on the MIO screen. Its points still come only from its "
             "size-ups. clear: true drops the preference. Tokens are in the mio view.",
             {"type": "object", "properties": {
                 "mio": {"type": "string", "description": "MIO token, e.g. SOV_tula_arms_plant_organization"},
                 "trait": {"type": "string"}, "clear": {"type": "boolean"}},
              "required": ["mio", "trait"]})
def prefer_mio_trait(args, tag, index):
    token, trait = _check(args, index)
    clear = bool(args.get("clear"))
    marker = _marker("prefer_mio_trait", {"mio": token, "trait": trait, "clear": clear})
    # Either way the live preference (llmb_live) goes: the latest order wins, plan or live.
    if clear:
        return [guarded(token, f"clr_mio_flag = {FLAG}{trait} clr_mio_flag = {LIVE_FLAG}", marker,
                        available=False)]
    tree = library(index).tree(token) if _has_playset(index) else {}
    return [guarded(token, f"set_mio_flag = {{ flag = {FLAG}{trait} value = 1 }} clr_mio_flag = {LIVE_FLAG}",
                    marker, extra=_open(trait, tree))]


@hooks.order("unlock_mio_trait",
             "Take this trait with the MIO's next trait point, as you would click it on the MIO "
             "screen: the MIO spends its next unspent point(s) on it (and on a parent it still "
             "needs) as soon as it has one. Points come only from its size-ups; nothing is given. "
             "clear: true drops it. Tokens are in the mio view.",
             {"type": "object", "properties": {
                 "mio": {"type": "string"}, "trait": {"type": "string"},
                 "clear": {"type": "boolean"}},
              "required": ["mio", "trait"]})
def unlock_mio_trait(args, tag, index):
    return prefer_mio_trait(args, tag, index)


POLICY_FOLDER = "common/military_industrial_organization/policies"
#: One flag per MIO; its value is the policy's row in :func:`policy_table`.
POLICY_FLAG = "llmb_pol"
#: One flag per MIO; its value is the wanted trait's row in :func:`trait_table` (the live channel).
LIVE_FLAG = "llmb_live"


def trait_table(lib: Library) -> tuple[str, ...]:
    """Every trait token of the playset's MIO trees, sorted: a trait's flag value is its row
    (1-based). The live op carries the row in its trait cell and counts the flag up to it."""
    hit = getattr(lib, "_llmb_traits", None)
    if hit is None:
        hit = tuple(sorted({t for token in lib.mios for t in lib.tree(token)}))
        lib._llmb_traits = hit
    return hit


def policy_table(index) -> tuple[str, ...]:
    """Every MIO policy token of the playset, sorted: a policy's flag value is its row."""
    return tuple(sorted(policies(index)))


def mio_table(lib: Library) -> tuple[str, ...]:
    return tuple(sorted(lib.mios))


def row(table, token: str) -> int:
    """``token``'s 1-based row in ``table`` (the flag value that names it)."""
    try:
        return list(table).index(token) + 1
    except ValueError:
        raise hooks.OrderError(f"{token} is not in this playset's MIO tables") from None


def flag_is(flag: str, n: int) -> str:
    """Triggers (MIO scope): ``flag`` is set with value ``n``, written with the documented
    ``value <`` comparison of has_mio_flag (triggers_documentation.md:4311-4325)."""
    return (f"has_mio_flag = {{ flag = {flag} value < {n + 1} }} "
            f"NOT = {{ has_mio_flag = {{ flag = {flag} value < {n} }} }}")


_SCOPE_ERROR = re.compile(r"military_industrial_organization/(?:policies|organizations)/[^:\n]*:\d+: "
                          r"(?:has_mio_flag|is_mio_trait_completed): Invalid Scope[^\n]*")


def scope_errors(error_log_text: str) -> list[str]:
    """error.log lines saying a MIO flag check in a policy or organisation file ran in the wrong
    scope (the game's shape: ``<file>:<line>: <trigger>: Invalid Scope, supported: ..., provided:
    ...``). Empty is the overnight run's pass for attach_mio_policy / the MIO trait orders."""
    return _SCOPE_ERROR.findall(error_log_text or "")


def policies(index) -> dict[str, str]:
    """Policy token -> the relative path of the file defining it (the playset's own files)."""
    if not _has_playset(index):
        return {}
    hit = getattr(index, "_llmb_mio_policies", None)
    if hit is not None:
        return hit
    out: dict[str, str] = {}
    for rel, path in files.source_files(index, POLICY_FOLDER).items():
        if rel.endswith(".md"):
            continue
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            doc = _Doc(text, strict=False)
        except (OSError, ValueError):
            continue
        for token, _a, _b in _children(doc, -1, len(text)):
            if _ID.match(token):
                out[token] = rel
    try:
        index._llmb_mio_policies = out
    except AttributeError:
        pass
    return out


@hooks.order("attach_mio_policy",
             "Attach a policy to one of your MIOs, as on its policy screen: a standing order. "
             "No game effect attaches a policy, so the AI running your country attaches this one "
             "when it next spends political power on a policy (the price paid and the MIO's "
             "cooldown waited, as a player does) and no other to that MIO while this stands; "
             "short of political power that can take months. The mio view (id=<MIO>) shows "
             "policy_order_status: attached, or what it waits for. clear: true drops the order. "
             "Policy ids are in the mio view.",
             {"type": "object", "properties": {
                 "mio": {"type": "string"}, "policy": {"type": "string"},
                 "clear": {"type": "boolean"}},
              "required": ["mio", "policy"]})
def attach_mio_policy(args, tag, index):
    token, policy = str(args.get("mio") or ""), str(args.get("policy") or "")
    if not _ID.match(token):
        raise hooks.OrderError(f"mio {token!r} is not a MIO token (tokens are in the mio view)")
    if not _ID.match(policy):
        raise hooks.OrderError(f"policy {policy!r} is not a policy id (mio view, id=<MIO>)")
    if not _has_playset(index):
        raise hooks.OrderError("attach_mio_policy needs the playset's policy files")
    if token not in library(index).mios:
        raise hooks.OrderError(f"there is no MIO {token} in this playset's organisation files")
    table = policy_table(index)
    if policy not in table:
        raise hooks.OrderError(f"there is no MIO policy {policy}; the ids are in the mio view "
                               f"(id={token})")
    clear = bool(args.get("clear"))
    marker = _marker("attach_mio_policy", {"mio": token, "policy": policy, "clear": clear})
    if clear:
        return [guarded(token, f"clr_mio_flag = {POLICY_FLAG}", marker, available=False)]
    # has_mio_policy: the policy is one this MIO may take (triggers_documentation.md:4345),
    # the list its policy screen shows.
    return [guarded(token, f"set_mio_flag = {{ flag = {POLICY_FLAG} value = {row(table, policy)} }}",
                    marker, extra=f"has_mio_policy = {policy}")]


def policy_patch(text: str, table) -> str:
    """One policy file with an ai_will_do keyed on the MIO's policy flag added to every policy
    (``table``: :func:`policy_table`, whose rows the flag values are)."""
    doc = _Doc(text, strict=False)
    edits: list[tuple[int, str]] = []
    for token, a, b in _children(doc, -1, len(text)):
        if not _ID.match(token) or token not in table:
            continue
        mine = flag_is(POLICY_FLAG, row(table, token))
        mods = (f"modifier = {{ factor = 0 has_mio_flag = {POLICY_FLAG} NOT = {{ AND = {{ {mine} }} }} }} "
                f"modifier = {{ add = 100 {mine} }}")
        ai = doc.blocks(a + 1, b, "ai_will_do")
        if ai:
            edits.append((ai[0][1], f" {mods} "))
        else:
            edits.append((b, f"\tai_will_do = {{ base = 1 {mods} }}\n"))
    for pos, insert in sorted(edits, key=lambda e: -e[0]):
        text = text[:pos] + insert + text[pos:]
    return text


def policy_files(index, tag: str) -> dict[str, str]:
    """Every policy file of the playset, patched (the same for any plan: live-channel ready)."""
    out = {}
    if not _has_playset(index):
        return out
    table = policy_table(index)
    for rel, path in files.source_files(index, POLICY_FOLDER).items():
        if rel.endswith(".md"):
            continue
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        out[rel] = hooks.patched_header("mio", tag) + policy_patch(text, table)
    return out


def _wants_policies(plan: dict) -> bool:
    return any(isinstance(a, dict) and a.get("name") == "attach_mio_policy"
               for rule in (plan or {}).get("rules") or [] for a in (rule or {}).get("do") or [])


# --- the live ops (per-country tables) --------------------------------------------------------

_POSITIVE_TAG = re.compile(r"\b(?i:original_tag|tag)\s*=\s*([A-Z0-9]{3})\b")
_NOT_OPEN = re.compile(r"(?<![A-Za-z0-9_])NOT\s*=\s*\{")
#: An ``allowed`` no country passes: vanilla's sample and debug MIOs (mio.txt, 00_DEBUG).
_NEVER = re.compile(r"\b(?:always\s*=\s*no|is_debug\s*=\s*yes)\b")
NOBODY = "---"


def allowed_tags(lib: Library, token: str) -> tuple[set[str], set[str]]:
    """``(named, excluded)``: the tags the MIO's ``allowed`` names outside any NOT, and inside one.
    Vanilla writes a country's MIO as ``allowed = { tag = X }`` (or an OR of tags, the foreign
    ones behind a DLC) and a generic MIO as ``allowed = { NOT = { OR = { original_tag = ... } } }``.
    An ``allowed`` no country passes (``always = no``, ``is_debug = yes``) names :data:`NOBODY`."""
    mio = lib.mios.get(token)
    if mio is None:
        return set(), set()
    doc = lib.docs[mio.rel]
    named: set[str] = set()
    excluded: set[str] = set()
    for a, b in doc.blocks(mio.span[0] + 1, mio.span[1], "allowed"):
        nots = [(m.end() - 1, doc.close.get(m.end() - 1, b)) for m in _NOT_OPEN.finditer(doc.text, a, b)
                if not doc.in_comment(m.start())]
        for m in _POSITIVE_TAG.finditer(doc.text, a, b):
            if doc.in_comment(m.start()):
                continue
            inside = any(x < m.start() < y for x, y in nots)
            (excluded if inside else named).add(m.group(1))
        for m in _NEVER.finditer(doc.text, a, b):
            if not doc.in_comment(m.start()) and not any(x < m.start() < y for x, y in nots):
                named.add(NOBODY)
    return named, excluded


def tag_mios(lib: Library, tag: str) -> tuple[str, ...]:
    """The MIOs ``tag``'s live table holds: those whose ``allowed`` names it, and the generic
    ones (naming no country) that do not exclude it. Wider than the game's own test (DLC and
    scripted triggers are not evaluated): the in-game guard decides; this only keeps the op's
    leaves to the MIOs the country can have."""
    tag = tag.upper()
    cache = lib.__dict__.setdefault("_llmb_tag_mios", {})
    if tag in cache:
        return cache[tag]
    out = []
    for token in sorted(lib.mios):
        named, excluded = allowed_tags(lib, token)
        if (tag in named) if named else (tag not in excluded):
            out.append(token)
    cache[tag] = tuple(out)
    return cache[tag]


def _live_mio(tag: str, args: dict) -> str:
    """The MIO of a live post, or ValueError (no leaf) when ``tag`` cannot have it."""
    index = _bound()
    token = str(args.get("mio") or "")
    if not _has_playset(index) or not _ID.match(token):
        raise ValueError("no playset bound to the live MIO ops")
    if token not in tag_mios(library(index), tag):
        raise ValueError(f"{tag} cannot have the MIO {token}")
    return token


#: The cell the trait or policy row travels in (its place in the op's arguments: mio, row, clear).
ROW_CELL = "llmb_mb_a1"
#: ``NDefines.NGame.MAX_EFFECT_ITERATION`` (common/defines/00_defines.lua:25): a loop stops there,
#: so a row past it is given no guard branch (the post acks ok=2) rather than counted short.
MAX_LOOP = 1000


def _rows(rows: list[tuple[int, str]]) -> str | None:
    """Trigger (country scope): the row cell holds one of ``rows``, each with its own MIO-scope
    check (``(row, any_military_industrial_organization trigger)``). Rows past MAX_LOOP drop;
    None when no row is left."""
    parts = [f"AND = {{ check_variable = {{ {ROW_CELL} = {n} }} {check} }}" for n, check in rows
             if 0 < n <= MAX_LOOP]
    return f"OR = {{ {' '.join(parts)} }}" if parts else None


def _trait_rows(lib: Library, token: str) -> str | None:
    tree, table = lib.tree(token), trait_table(lib)
    return _rows([(row(table, t), has_mio(token, extra=_open(t, tree))) for t in sorted(tree)])


def _policy_rows(index, token: str) -> str | None:
    table = policy_table(index)
    return _rows([(row(table, p), has_mio(token, extra=f"has_mio_policy = {p}")) for p in table])


#: The two live flags and what each pass does to them (see :func:`_counted`).
_KINDS = {"t": LIVE_FLAG, "p": POLICY_FLAG}


def live_name(lib: Library, tag: str, token: str, what: str) -> str:
    """A scripted trigger or effect of ``tag``'s MIO ``token`` (its place in :func:`tag_mios`):
    ``t``/``p`` the per-row guard of the trait/policy op, ``ts``/``ta``/``tc`` and ``ps``/``pa``/
    ``pc`` the first pass, a later pass and the clear of each. Kept out of the dispatch, which has
    a 12 MB budget per country (test_349)."""
    return f"llmb_mio_{tag.upper()}_{what}{tag_mios(lib, tag).index(token) + 1}"


def _bodies(lib: Library, token: str, kind: str) -> dict[str, str]:
    """The three MIO-scope effects of one live flag: first pass, later pass, clear. A trait order
    (and its clear) also drops the plan's trait preferences of the MIO: the latest order wins."""
    flag = _KINDS[kind]
    drop = (" " + " ".join(f"clr_mio_flag = {FLAG}{t}" for t in sorted(lib.tree(token)))) \
        if kind == "t" else ""
    return {f"{kind}s": on_mio(token, f"set_mio_flag = {{ flag = {flag} value = 1 }}{drop}"),
            f"{kind}a": on_mio(token, f"modify_mio_flag = {{ flag = {flag} value = 1 }}"),
            f"{kind}c": on_mio(token, f"clr_mio_flag = {flag}{drop}")}


def live_script_files(index, tag: str) -> dict[str, str]:
    """``tag``'s scripted triggers (the per-row guards) and effects (the flag passes) the live
    MIO leaves call, one set per MIO of :func:`tag_mios`."""
    if not _has_playset(index):
        return {}
    lib, tag = library(index), tag.upper()
    head = hooks.patched_header("mio", tag)
    triggers, effects = [head.rstrip("\n"), ""], [head.rstrip("\n"), ""]
    for token in tag_mios(lib, tag):
        for kind, rows in (("t", _trait_rows(lib, token)), ("p", _policy_rows(index, token))):
            triggers.append(f"{live_name(lib, tag, token, kind)} = {{ {rows or 'always = no'} }}")
            for what, body in _bodies(lib, token, kind).items():
                effects.append(f"{live_name(lib, tag, token, what)} = {{ {body} }}")
    return {f"common/scripted_triggers/llmb_mio_live_{tag}.txt": "\n".join(triggers) + "\n",
            f"common/scripted_effects/llmb_mio_live_{tag}.txt": "\n".join(effects) + "\n"}


def _counted(lib: Library, tag: str, token: str, kind: str, rows: str | None, marker: str,
             clear: bool) -> str:
    """One pass of the live op's loop (``LiveOp.repeat``: the dispatch runs it N times, N the
    wanted row, ``llmb_mb_i`` = 0..N-1): the first pass sets the MIO's flag to 1, every later one
    adds 1 (modify_mio_flag, effects_documentation.md:4898), so the flag ends at the row. The
    guard is per row (what the MIO screen checks for that trait or policy), so a row this MIO
    cannot take acks ok=2 and changes nothing. Clear drops the flag on the first pass, whatever
    row it holds. The guard and the passes are scripted (:func:`live_script_files`)."""
    first = "check_variable = { llmb_mb_i = 0 }"

    def name(what):
        return live_name(lib, tag, token, what)

    if clear:
        return (f"if = {{ limit = {{ {first} {has_mio(token, available=False)} }} "
                f"{name(kind + 'c')} = yes {marker} }}")
    if rows is None:
        raise ValueError(f"{token} can take no row of this op")
    return (f"if = {{ limit = {{ {name(kind)} = yes }} "
            f"if = {{ limit = {{ {first} }} {name(kind + 's')} = yes {marker} }} "
            f"else = {{ {name(kind + 'a')} = yes }} }}")


def _is_clear(args: dict) -> bool:
    return args.get("clear") in (True, "yes")


def _live_trait(tag: str, args: dict) -> str:
    token, clear = _live_mio(tag, args), _is_clear(args)
    lib = library(_bound())
    return _counted(lib, tag, token, "t", None if clear else _trait_rows(lib, token),
                    _marker("unlock_mio_trait", {"mio": token, "clear": clear}), clear)


def _live_policy(tag: str, args: dict) -> str:
    token, clear = _live_mio(tag, args), _is_clear(args)
    index = _bound()
    return _counted(library(index), tag, token, "p", None if clear else _policy_rows(index, token),
                    _marker("attach_mio_policy", {"mio": token, "clear": clear}), clear)


def live_ops(index=None) -> list:
    """The two live ops over ``index``'s tables. The MIO is a branch of the dispatch (only the
    MIOs the country can have: :func:`tag_mios`); the trait or policy is the loop count
    (``repeat``), its row in :func:`trait_table` / :func:`policy_table`, so a country's leaves
    are its MIOs times clear, not times every trait. Without a playset the tables are one
    placeholder row, which compiles to no leaf (the post acks ok=0)."""
    from .mb_ops import LiveOp

    lib = library(index) if _has_playset(index) else None
    mios = mio_table(lib) if lib else ()
    traits = trait_table(lib) if lib else ()
    pols = policy_table(index) if lib else ()
    clear = {"type": "boolean"}

    def enum(values):
        return {"type": "string", "enum": list(values or ("-",))}

    return [LiveOp("attach_mio_policy",
                   {"type": "object", "properties": {"mio": enum(mios), "policy": enum(pols),
                                                     "clear": clear},
                    "required": ["mio", "policy"]},
                   _live_policy, repeat="policy", order="attach_mio_policy"),
            LiveOp("unlock_mio_trait",
                   {"type": "object", "properties": {"mio": enum(mios), "trait": enum(traits),
                                                     "clear": clear},
                    "required": ["mio", "trait"]},
                   _live_trait, repeat="trait", order="unlock_mio_trait",
                   routes=("unlock_mio_trait", "prefer_mio_trait"))]


class _LiveOps(Sequence):
    """``LIVE_OPS``, built from the bound playset each time mb_ops collects it (its tables are the
    playset's, which is known only at install)."""

    def _ops(self) -> list:
        return live_ops(_bound())

    def __iter__(self):
        return iter(self._ops())

    def __len__(self) -> int:
        return len(self._ops())

    def __getitem__(self, i):
        return self._ops()[i]


LIVE_OPS = _LiveOps()


# --- the patched organisation files ------------------------------------------------------------

def preferences(plan: dict) -> dict[str, list[str]]:
    """MIO token -> the traits the plan prefers for it (cleared ones left out)."""
    out: dict[str, list[str]] = {}
    for rule in (plan or {}).get("rules") or []:
        for action in (rule or {}).get("do") or []:
            if not isinstance(action, dict) or action.get("name") not in ("prefer_mio_trait",
                                                                          "unlock_mio_trait"):
                continue
            args = action.get("arguments") or {}
            token, trait = str(args.get("mio") or ""), str(args.get("trait") or "")
            if args.get("clear") or not _ID.match(token) or not _ID.match(trait):
                continue
            if trait not in out.setdefault(token, []):
                out[token].append(trait)
    return out


def path_to(trait: str, tree: dict[str, Trait]) -> set[str]:
    """The trait and every trait before it (each alternative parent too)."""
    out, todo = set(), [trait]
    while todo:
        token = todo.pop()
        if token in out or token not in tree:
            continue
        out.add(token)
        todo += tree[token].parents
    return out


def modifiers(token: str, prefs: list[str], tree: dict[str, Trait]) -> str:
    parts = []
    for pref in prefs:
        if pref not in tree:
            continue
        flag = FLAG + pref
        if token in path_to(pref, tree):
            parts.append(f"modifier = {{ factor = 10 has_mio_flag = {flag} }}")
        else:
            closed = " ".join(f"NOT = {{ is_mio_trait_completed = {e} }}" for e in tree[pref].exclusive)
            parts.append(f"modifier = {{ factor = 0 has_mio_flag = {flag} NOT = {{ "
                         f"is_mio_trait_completed = {pref} }}" + (f" {closed}" if closed else "") + " }")
    return " ".join(parts)


def patch(lib: Library, rel: str, prefs: dict[str, list[str]]) -> str:
    """The text of one organisation file: every MIO's traits weighted on the live flag
    (``live_modifiers``) and every preferred MIO's also on the plan's preferences. One patch for
    both channels, so the plan's copy of a file is a superset of the live copy and installing one
    after the other never drops the other's weights (``live_mod_files(index, tag, plan)`` gives
    the same text as ``organisation_files`` for the plan's files)."""
    text, doc = lib.texts[rel], lib.docs[rel]
    table = trait_table(lib)
    edits: list[tuple[int, str]] = []
    for mio in lib.mios.values():
        if mio.rel != rel:
            continue
        token, wanted = mio.token, prefs.get(mio.token) or []
        tree = lib.tree(token)
        for trait in tree.values():
            mods = " ".join(m for m in (modifiers(trait.token, wanted, tree),
                                        live_modifiers(trait.token, tree, table)) if m)
            if not mods:
                continue
            spans = mio.own.get(trait.token) or mio.overrides.get(trait.token)
            if not spans:
                base = trait.ai or "base = 1"
                edits.append((mio.span[1], f"\toverride_trait = {{ token = {trait.token} "
                                           f"ai_will_do = {{ {base} {mods} }} }}\n"))
                continue
            for a, b in spans:
                ai = doc.blocks(a + 1, b, "ai_will_do")
                if ai:
                    edits.append((ai[0][1], f" {mods} "))
                else:
                    base = trait.ai or "base = 1"
                    edits.append((b, f"\tai_will_do = {{ {base} {mods} }}\n\t"))
    for pos, insert in sorted(edits, key=lambda e: -e[0]):
        text = text[:pos] + insert + text[pos:]
    return text


@hooks.mod_files
def organisation_files(index, tag, plan, refused):
    out = policy_files(index, tag) if _wants_policies(plan) else {}
    prefs = preferences(plan)
    if not prefs or index is None or not hasattr(index, "playset"):
        return out
    lib = library(index)
    for rel in sorted({lib.mios[t].rel for t in prefs if t in lib.mios}):
        out[rel] = hooks.patched_header("mio", tag) + patch(lib, rel, prefs)
    for token in prefs:
        if token not in lib.mios:
            refused.append(f"prefer_mio_trait: there is no MIO {token} in the organisation files")
    return out


def live_modifiers(token: str, tree: dict[str, Trait], table) -> str:
    """For one trait: a boost while the MIO's live flag names a trait it leads to (and that trait
    is not done). One flag per MIO, its value the wanted trait's row in ``table``
    (:func:`trait_table`), so a new live order replaces the last one. Linear in the tree's paths,
    unlike the plan's per-preference patch."""
    parts = []
    for target in sorted(tree):
        if token in path_to(target, tree) and target in table:
            parts.append(f"modifier = {{ factor = 1000 {flag_is(LIVE_FLAG, row(table, target))} NOT = {{ "
                         f"is_mio_trait_completed = {target} }} }}")
    return " ".join(parts)


def live_patch(lib: Library, rel: str) -> str:
    """One organisation file with every MIO's traits weighted on the live flag (no plan prefs)."""
    return patch(lib, rel, {})


def live_mod_files(index, tag: str, plan: dict | None = None) -> dict[str, str]:
    """:func:`_live_mod_files` through the disk cache (#823): the playset's, the country's and
    the plan's MIO preferences are all it reads."""
    from . import gencache

    ps = gencache.playset_key(index)
    key = ps and gencache.digest(ps, tag.upper(), tag, preferences(plan or {}))
    return dict(gencache.memo("mio_live", key, lambda: _live_mod_files(index, tag, plan)))


def _live_mod_files(index, tag: str, plan: dict | None = None) -> dict[str, str]:
    """The files the live channel's MIO ops need in place before launch: ``tag``'s scripted
    triggers and effects the live leaves call, every policy file, and every organisation file
    with each trait boosted while the MIO's live flag (``llmb_live``) names a trait it leads to.
    With the baked ``plan``, the plan's preferred MIOs' files carry its weights too: the same
    text ``organisation_files`` writes for them."""
    out = policy_files(index, tag)
    if index is None or not hasattr(index, "playset"):
        return out
    out.update(live_script_files(index, tag))
    lib = library(index)
    prefs = preferences(plan or {})
    for rel in sorted({m.rel for m in lib.mios.values()}):
        out[rel] = hooks.patched_header("mio", tag) + patch(lib, rel, prefs)
    return out
