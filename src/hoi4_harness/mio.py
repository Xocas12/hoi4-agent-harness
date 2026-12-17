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
sets the flag (``mio:<token> = { set_mio_flag = ... }``, the ``mio:`` scope as in the game's own
events/AAT_Generic_Events.txt). The MIO still needs the points: nothing is given.

Order ``unlock_mio_trait``: the trait a player would click next. ``complete_mio_trait`` cannot
do it (it adds the trait AND one size, so the point a player spends stays unspent: a free trait;
effects_documentation.md:2852-2866), so the order sets the same flag as ``prefer_mio_trait`` and is
refused unless the trait can be reached at all; the MIO's AI spends its next unspent point on it
(or on the parent it still needs) as soon as it has one. Nothing is given: the point still comes
from the MIO's own size-up.

Order ``attach_mio_policy``: no effect attaches a policy, but a policy may carry an ``ai_will_do``
("this affects how likely AI is to spend PP on this policy",
common/military_industrial_organization/policies/_documentation.md), and the AI running the
country attaches policies itself. The order sets ONE MIO flag, ``llmb_pol``, whose value names
the policy (``set_mio_flag = { flag = llmb_pol value = <n> }``, n = ``flag_value(policy)``, a
stable number from the token: effects_documentation.md:7212); a new order overwrites the value,
so an earlier policy stops weighing without knowing the list. The mod overrides the four policy
files with copies in which every policy has ``ai_will_do = { base = 1 modifier = { factor = 0
has_mio_flag = llmb_pol NOT = { <llmb_pol is n> } } modifier = { add = 100 <llmb_pol is n> } }``
("is n" written with the documented ``value <`` form of has_mio_flag, triggers_documentation.md
:4311-4325): the flagged MIO's AI picks that policy (paying its political power and waiting its
cooldown, as a player does) and no other while the flag is set. ``clear: true`` drops it. The
flags are per MIO, so no other country's MIOs change. The patch is the same whatever the plan
says, so the live channel can set the flag with no new file (``LIVE_OPS``).

UNVERIFIED: policies/_documentation.md:83-89 gives the scope of a policy's allowed/visible/
available/on_add/on_remove ("MIO scope") but not of its ``ai_will_do``. has_mio_flag is
INDUSTRIAL_ORG only (triggers_documentation.md:4313). If the game evaluates the policy's
``ai_will_do`` in country scope the weights never apply and error.log fills with "has_mio_flag:
Invalid Scope" lines from the policy files: ``scope_errors(error_log_text)`` finds them, and the
overnight run must show it empty (and the policy attached in the save) before this order counts
as working. A trait's ``ai_will_do`` has the same open question (docs/features/production.md).

Assigning a MIO to an existing production line has no effect either (mouse only); the AI assigns
manufacturers itself.
"""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass, field

from . import hooks
from . import industry_files as files
from . import industry_save as save
from .event_steer import _Doc, _flat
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
    return Trait(token, doc.value(a + 1, b, "name") or token, parents, needed, exclusive,
                 " | ".join(bonuses), _flat(text[ai[0][0] + 1:ai[0][1]], 10 ** 9) if ai else None, origin)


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


def status(trait: Trait, done: set[str], tree: dict[str, Trait]) -> str:
    if trait.token in done:
        return "completed"
    blocked = [e for e in trait.exclusive if e in done]
    if blocked:
        return f"closed by {', '.join(blocked)}"
    have = [p for p in trait.parents if p in done]
    if trait.parents and len(have) < max(trait.needed, 1):
        return f"needs {max(trait.needed, 1)} of {', '.join(trait.parents)}"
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
                   "status": status(trait, done, tree)}
            if trait.bonuses:
                one["bonuses"] = trait.bonuses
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
               "notes": ["a trait's own visible/available conditions are not checked here",
                         "unlock_mio_trait / prefer_mio_trait: the MIO's next points go to that "
                         "trait (it still spends its own points); attach_mio_policy: the AI "
                         "attaches that policy, paying its political power"]}
        if prefs:
            out["preferred"] = prefs
        if have["other"]:
            out["attached_policy"] = have["other"]
        return out
    rows = []
    for token, have in mios.items():
        size_note = (f"size {have['size']}, funds {have['funds']:.0f}, "
                     f"{have['points']} unspent point(s)")
        tree = lib.tree(token)
        done = set(have["traits"])
        ready = [t.token for t in tree.values() if status(t, done, tree) == "can be taken"]
        row = {"token": token, "name": names.get(token, token), "state": size_note,
               "traits": f"{len(done)} of {len(tree)}" if tree else str(len(done)),
               "lines": lines.get(have["id"] or "", [])}
        if have["points"] and ready:
            row["can_take_now"] = ready[:8]
        rows.append(row)
    rows.sort(key=lambda r: (not r["lines"], r["token"]))
    return {"view": "mio", "date": industry.date, "mios": rows,
            "note": "id=<token> for one MIO's trait tree, bonuses and policies"}


@hooks.government
def mio_line(ctx):
    industry = save.from_context(ctx)
    if industry is None or industry.production is None:
        return []
    lib = library(ctx.index) if getattr(ctx.index, "playset", None) is not None else None
    done_focuses = _completed(ctx)
    ready = [(t, m["points"]) for t, m in _state(industry).items()
             if m["points"] > 0 and not (lib and hidden(lib, t, ctx.tag, done_focuses))]
    if not ready:
        return []
    return ["- MIOs with unspent trait points: " + ", ".join(f"{t} ({p})" for t, p in ready[:8])
            + (" ..." if len(ready) > 8 else "")]


# --- orders -----------------------------------------------------------------------------------

def _check(args, index) -> tuple[str, str]:
    token, trait = str(args.get("mio") or ""), str(args.get("trait") or "")
    if not _ID.match(token):
        raise hooks.OrderError(f"mio {token!r} is not a MIO token (tokens are in the mio view)")
    if not _ID.match(trait):
        raise hooks.OrderError(f"trait {trait!r} is not a trait token (mio view, id=<MIO>)")
    if index is not None and hasattr(index, "playset"):
        lib = library(index)
        if token not in lib.mios:
            raise hooks.OrderError(f"there is no MIO {token} in this playset's organisation files")
        if trait not in lib.tree(token):
            raise hooks.OrderError(f"{token} has no trait {trait} (its tree is in the mio view, "
                                   f"id={token})")
    return token, trait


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
    if args.get("clear"):
        return [f"mio:{token} = {{ clr_mio_flag = {FLAG}{trait} }}"]
    return [f"mio:{token} = {{ set_mio_flag = {{ flag = {FLAG}{trait} value = 1 }} }}"]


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
#: One flag per MIO; its value names the policy (``flag_value``).
POLICY_FLAG = "llmb_pol"
_FLAG_MOD = 999_983


def flag_value(token: str) -> int:
    """A stable number in 1..999983 for a policy or trait token, the value of a MIO flag that names
    it. Stable across processes (crc32), so the live channel needs no index to write it."""
    return zlib.crc32(token.encode("utf-8")) % _FLAG_MOD + 1


def flag_is(flag: str, token: str) -> str:
    """Triggers (MIO scope): ``flag`` is set with ``token``'s value, written with the documented
    ``value <`` comparison of has_mio_flag (triggers_documentation.md:4311-4325)."""
    n = flag_value(token)
    return (f"has_mio_flag = {{ flag = {flag} value < {n + 1} }} "
            f"NOT = {{ has_mio_flag = {{ flag = {flag} value < {n} }} }}")


def collisions(tokens) -> list[tuple[str, str]]:
    """Pairs of tokens sharing a flag value (a patch would weigh both on one order)."""
    seen: dict[int, str] = {}
    out = []
    for token in sorted(set(tokens)):
        n = flag_value(token)
        if n in seen:
            out.append((seen[n], token))
        else:
            seen[n] = token
    return out


_SCOPE_ERROR = re.compile(r"military_industrial_organization/(?:policies|organizations)/[^:\n]*:\d+: "
                          r"(?:has_mio_flag|is_mio_trait_completed): Invalid Scope[^\n]*")


def scope_errors(error_log_text: str) -> list[str]:
    """error.log lines saying a MIO flag check in a policy or organisation file ran in the wrong
    scope (the game's shape: ``<file>:<line>: <trigger>: Invalid Scope, supported: ..., provided:
    ...``). Empty is the overnight run's pass for attach_mio_policy / the MIO trait orders."""
    return _SCOPE_ERROR.findall(error_log_text or "")


def policies(index) -> dict[str, str]:
    """Policy token -> the relative path of the file defining it (the playset's own files)."""
    if index is None or not hasattr(index, "playset"):
        return {}
    hit = getattr(index, "_llmb_mio_policies", None)
    if hit is not None:
        return hit
    out: dict[str, str] = {}
    for rel, path in files.source_files(index, POLICY_FOLDER).items():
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


def value_lines(token: str, flag: str, wanted: str, clear: bool = False) -> list[str]:
    """Effect lines: set the MIO's ``flag`` to ``wanted``'s value (replacing whatever it named
    before), or with ``clear`` drop it if it still names ``wanted``."""
    if clear:
        return [f"mio:{token} = {{ if = {{ limit = {{ {flag_is(flag, wanted)} }} "
                f"clr_mio_flag = {flag} }} }}"]
    return [f"mio:{token} = {{ set_mio_flag = {{ flag = {flag} value = {flag_value(wanted)} }} }}"]


def policy_lines(token: str, policy: str, clear: bool = False) -> list[str]:
    """Effect lines: the MIO's policy flag names ``policy`` (any earlier one stops weighing)."""
    return value_lines(token, POLICY_FLAG, policy, clear)


@hooks.order("attach_mio_policy",
             "Attach a policy to one of your MIOs, as on its policy screen: the AI running your "
             "country attaches it as soon as the game allows (its political power price is paid "
             "and its cooldown waited, as a player does) and attaches no other to that MIO while "
             "this stands. clear: true drops it. Policy ids are in the mio view (id=<MIO>).",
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
    known = policies(index)
    if index is not None and hasattr(index, "playset"):
        if token not in library(index).mios:
            raise hooks.OrderError(f"there is no MIO {token} in this playset's organisation files")
        if known and policy not in known:
            raise hooks.OrderError(f"there is no MIO policy {policy}; the ids are in the mio view "
                                   f"(id={token})")
    return policy_lines(token, policy, bool(args.get("clear")))


def policy_patch(text: str) -> str:
    """One policy file with an ai_will_do keyed on the MIO flags added to every policy."""
    doc = _Doc(text, strict=False)
    edits: list[tuple[int, str]] = []
    for token, a, b in _children(doc, -1, len(text)):
        if not _ID.match(token):
            continue
        mine = flag_is(POLICY_FLAG, token)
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
    if index is None or not hasattr(index, "playset"):
        return out
    for rel, path in files.source_files(index, POLICY_FOLDER).items():
        if rel.endswith(".md"):
            continue
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        out[rel] = hooks.patched_header("mio", tag) + policy_patch(text)
    return out


def _wants_policies(plan: dict) -> bool:
    return any(isinstance(a, dict) and a.get("name") == "attach_mio_policy"
               for rule in (plan or {}).get("rules") or [] for a in (rule or {}).get("do") or [])


def _live_trait(tag: str, args: dict) -> str:
    return " ".join(live_trait_lines(args))


def _live_policy(tag: str, args: dict) -> str:
    return " ".join(attach_mio_policy(args, tag, None))


def _live_ops():
    from .domain_glue import LiveOp

    return [LiveOp("unlock_mio_trait", {"mio": {"type": "string"}, "trait": {"type": "string"},
                                        "clear": {"type": "boolean"}}, _live_trait,
                   "the MIO's next trait point goes to this trait (needs live_mod_files installed)"),
            LiveOp("attach_mio_policy", {"mio": {"type": "string"}, "policy": {"type": "string"},
                                         "clear": {"type": "boolean"}}, _live_policy,
                   "the AI attaches this policy to the MIO (needs live_mod_files installed)")]


LIVE_OPS = _live_ops()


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
    edits: list[tuple[int, str]] = []
    for mio in lib.mios.values():
        if mio.rel != rel:
            continue
        token, wanted = mio.token, prefs.get(mio.token) or []
        tree = lib.tree(token)
        for trait in tree.values():
            mods = " ".join(m for m in (modifiers(trait.token, wanted, tree),
                                        live_modifiers(trait.token, tree)) if m)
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


#: One flag per MIO; its value names the trait the live channel wants next (``flag_value``).
LIVE_FLAG = "llmb_live"


def live_modifiers(token: str, tree: dict[str, Trait]) -> str:
    """For one trait: a boost while the MIO's live flag names a trait it leads to (and that trait
    is not done). One flag per MIO, so a new live order replaces the last one. Linear in the
    tree's paths, unlike the plan's per-preference patch."""
    parts = []
    for target in sorted(tree):
        if token in path_to(target, tree):
            parts.append(f"modifier = {{ factor = 1000 {flag_is(LIVE_FLAG, target)} NOT = {{ "
                         f"is_mio_trait_completed = {target} }} }}")
    return " ".join(parts)


def live_patch(lib: Library, rel: str) -> str:
    """One organisation file with every MIO's traits weighted on the live flag (no plan prefs)."""
    return patch(lib, rel, {})


def live_trait_lines(args: dict, index=None) -> list[str]:
    token, trait = _check(args, index)
    return value_lines(token, LIVE_FLAG, trait, bool(args.get("clear")))


def live_mod_files(index, tag: str, plan: dict | None = None) -> dict[str, str]:
    """The files the live channel's MIO ops need in place before launch: every policy file, and
    every organisation file with each trait boosted while the MIO's live flag (``llmb_live``)
    names a trait it leads to. With the baked ``plan``, the plan's preferred MIOs' files carry its
    weights too: the same text ``organisation_files`` writes for them."""
    out = policy_files(index, tag)
    if index is None or not hasattr(index, "playset"):
        return out
    lib = library(index)
    prefs = preferences(plan or {})
    for rel in sorted({m.rel for m in lib.mios.values()}):
        out[rel] = hooks.patched_header("mio", tag) + patch(lib, rel, prefs)
    return out
