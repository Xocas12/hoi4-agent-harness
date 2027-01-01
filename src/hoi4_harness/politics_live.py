"""Politics in a running game: hire and fire advisors, set occupation law, take a doctrine (#416).

Parity audit wave 1a (P2, P5, R1). Each of these four order kinds was plan-only: with the live
channel on, play-ai hides any kind without a live route, so mid-game the model could not hire an
advisor, change occupation law or pick a doctrine at all. Here each gets a mailbox op
(``LIVE_OPS``: mb_ops discovers this module, live_routes derives the Live route from ``order``).

The mailbox carries numbers, so every name travels as its row in a table built from the playset
at install: the advisors (character ids), their slots, the occupation laws, the doctrines. The
tables are the playset's, so one schema serves every country; the leaves are per country,
because each leaf is compiled for that country and a name the country can never use (another
country's advisor, a law its ``visible`` rules out) gets no leaf: posting it acks ok=0 and
nothing runs.

Fake-human-player rule: a leaf is exactly what the launch plan compiles for the same order
(``baked.compile_order`` through the session's channel), so live and plan run the same guarded
script, with the costs and conditions the game's screens enforce:

* ``hire_advisor``: the role's ``allowed``/``visible``/``available`` blocks, the political power
  it costs (charged), a free slot (policy_effects.slot_free_trigger), not already hired;
* ``fire_advisor``: only a hired advisor whose role can be fired; free, as on the screen;
* ``set_occupation_law``: the law's ``visible``/``available`` blocks; the default law only. An
  override for one occupied country or one state is a leaf per law and country (state): about
  0.5 MB for GER, over the per-country op budget, so naming ``occupied`` or ``state`` fails the
  encode and the order goes into the plan;
* ``take_spirit``: the officer corps spirit's conditions and the experience the screen asks
  (cost modifiers included), replacing the one held in its category;
* ``set_doctrine``: the experience it costs (charged), its ``visible``/``available`` blocks, the
  folder's ``allowed``, and for a subdoctrine a grand doctrine that opens its track and none of
  its ``xor`` set held (baked_effects.compile_order).

The index the tables are read from is bound by :func:`bind_index`; mb_ops.install_live binds the
playset's index for the region ops (air_navy.bind_index) right before it collects the ops, and
that one is used when this module's is not set. Unbound (the route table, tests without a
playset) every table holds one placeholder, so the kinds are still routed live and no leaf is
written.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path

from . import bundle

#: The placeholder row of an unbound table: never a real id, and refused by every body.
NONE = "none"

_BOUND: list = [None]
_LOCK = threading.RLock()
_CACHE: dict = {}


def bind_index(index) -> None:
    """The playset index the tables and leaves are built from (None: unbind)."""
    with _LOCK:
        _BOUND[0] = index
        _CACHE.clear()


def _index():
    if _BOUND[0] is not None:
        return _BOUND[0]
    try:
        from .air_navy import _LIVE_INDEX  # bound by mb_ops.install_live before all_ops

        if _LIVE_INDEX[0] is not None:
            return _LIVE_INDEX[0]
    except Exception:  # noqa: BLE001 - no index: placeholder tables
        pass
    try:
        from .baked import _CHANNELS

        for channel in list(_CHANNELS.values()):
            if getattr(channel, "index", None) is not None:
                return channel.index
    except Exception:  # noqa: BLE001
        pass
    return None


def _memo(key: str, build):
    index = _index()
    full = (id(index), key)
    with _LOCK:
        if full not in _CACHE:
            _CACHE[full] = build(index)
        return _CACHE[full]


# --- the tables ---------------------------------------------------------------------------------


def _advisor_map(index) -> tuple[dict, dict]:
    """``({character: [roles]}, {idea token: character})`` of the playset (empty: none read)."""
    if index is None or not hasattr(index, "advisor_roles"):
        return {}, {}
    try:
        index.advisor_roles("")             # reads common/characters once
    except Exception:  # noqa: BLE001
        return {}, {}
    return dict(getattr(index, "_advisors", None) or {}), dict(getattr(index, "_advisor_tokens", None) or {})


def advisor_slots() -> tuple[str, ...]:
    def build(index):
        roles, _tokens = _advisor_map(index)
        return tuple(sorted({r.slot for rs in roles.values() for r in rs if r.slot})) or (NONE,)
    return _memo("slots", build)


def advisor_ids() -> tuple[str, ...]:
    """Every character with an advisor role: the ids the plan prompt lists ("Advisors <TAG> can
    hire (character, slot, cost)"). An idea token is not a row (one leaf per token would double
    the script): posting one fails the encode, and the order goes into the plan."""
    def build(index):
        roles, _tokens = _advisor_map(index)
        return tuple(sorted(roles)) or (NONE,)
    return _memo("advisors", build)


def occupation_laws() -> tuple[str, ...]:
    def build(index):
        try:
            laws = index.mod_context().occupation_laws()
        except Exception:  # noqa: BLE001
            laws = {}
        return tuple(sorted(laws)) or (NONE,)
    return _memo("occupation", build)


def doctrine_ids() -> tuple[str, ...]:
    def build(index):
        if index is None:
            return (NONE,)
        from .baked_effects import doctrines

        try:
            return tuple(sorted(doctrines(index))) or (NONE,)
        except Exception:  # noqa: BLE001
            return (NONE,)
    return _memo("doctrines", build)


def spirit_ids() -> tuple[str, ...]:
    def build(index):
        if index is None:
            return (NONE,)
        from .baked_effects import spirit_list

        try:
            return tuple(sorted(spirit_list(index))) or (NONE,)
        except Exception:  # noqa: BLE001
            return (NONE,)
    return _memo("spirits", build)


def own_advisors(tag: str) -> frozenset[str]:
    """The character ids and tokens ``tag``'s politics screen can show (ModContext.advisors):
    the leaves of the other countries' advisors are not even compiled."""
    def build(index):
        try:
            rows = index.mod_context().advisors(tag.upper())
        except Exception:  # noqa: BLE001
            return frozenset()
        return frozenset([r["character"] for r in rows] + [r["token"] for r in rows if r.get("token")])
    return _memo(f"own:{tag.upper()}", build)


def _enum(values, description: str) -> dict:
    return {"type": "string", "enum": list(values), "description": description}


def _schema(name: str) -> dict:
    if name in ("hire_advisor", "fire_advisor"):
        return {"type": "object", "required": ["advisor_id"], "properties": {
            "advisor_id": _enum(advisor_ids(), "The character id or idea token."),
            "slot": _enum(advisor_slots(), "Only when the character has several roles.")}}
    if name == "set_occupation_law":
        return {"type": "object", "required": ["law"], "properties": {
            "law": _enum(occupation_laws(), "Occupation law id."),
            # An override (one occupied country, or one state) is one leaf per law and country or
            # state: 1.2k leaves and 0.5 MB for GER, over the op budget. Naming either fails the
            # encode, so the order goes into the plan; it is never dropped silently (order_to_op
            # keeps only the arguments the op declares).
            "occupied": _enum((NONE,), "An override for one country is not live: plan only."),
            "state": _enum((NONE,), "An override for one state is not live: plan only.")}}
    if name == "set_doctrine":
        return {"type": "object", "required": ["doctrine"], "properties": {
            "doctrine": _enum(doctrine_ids(), "A grand doctrine or subdoctrine id.")}}
    if name == "take_spirit":
        return {"type": "object", "required": ["spirit"], "properties": {
            "spirit": _enum(spirit_ids(), "An officer corps spirit id (view=picks).")}}
    raise KeyError(name)


# --- the leaves -----------------------------------------------------------------------------------


def _channel(tag: str):
    """The channel the launch plan compiles ``tag``'s orders with (baked.use_channel) when it
    reads the index the tables were read from (:func:`_index`), else a compile-only console
    channel over that index: a leaf and the table row it answers read one playset (#459, from
    the #424 review: a session channel over another index could compile a leaf for a row the
    tables number differently, or refuse one they list)."""
    from . import baked

    index = _index()
    channel = baked._CHANNELS.get(tag.upper())
    if channel is not None and (index is None or getattr(channel, "index", None) is index):
        return channel
    if index is None:
        return None

    def build(_index_):
        from types import SimpleNamespace

        from .adapters.console import ConsoleChannel, ConsoleConfig

        driver = SimpleNamespace(dry_run=True, _sleep=lambda seconds: None)
        return ConsoleChannel(driver, ConsoleConfig(country=tag.upper()), index=index,
                              sleep=lambda seconds: None)
    return _memo(f"channel:{tag.upper()}", build)


def _order_args(name: str, tag: str, args: dict) -> dict:
    """The order's arguments for one leaf, or ValueError when the leaf is not written."""
    if any(v == NONE for v in args.values()):
        raise ValueError("placeholder row")
    out = {k: v for k, v in args.items() if v not in (None, "")}
    if name in ("hire_advisor", "fire_advisor"):
        advisor = str(out.get("advisor_id"))
        if advisor not in own_advisors(tag):
            raise ValueError(f"{advisor} is not one of {tag}'s advisors")
        roles, tokens = _memo("advisor_map", _advisor_map)
        character = advisor if advisor in roles else tokens.get(advisor, advisor)
        slots = [r.slot for r in roles.get(character) or ()]
        if out.get("slot") and out["slot"] not in slots:
            raise ValueError(f"{advisor} has no {out['slot']} role")
        # The compile is the same for the id and the token, and for a one-role character with or
        # without its slot (the console looks the roles up by either): compile it once.
        out["advisor_id"] = character
        if len(slots) == 1:
            out.pop("slot", None)
    return out


def compiled(name: str, tag: str, args: dict) -> dict:
    """``baked.compile_order`` of one leaf's order (cached: the body and the cost ask twice)."""
    order = {"name": name, "arguments": _order_args(name, tag, args)}
    key = (id(_index()), tag.upper(), json.dumps(order, sort_keys=True))
    with _LOCK:
        hit = _CACHE.get(key)
    if hit is not None:
        return hit
    from . import baked

    channel = _channel(tag)
    if channel is None:
        raise ValueError("no playset index is bound to the live ops")
    result = baked.compile_order(tag.upper(), order, channel)
    with _LOCK:
        _CACHE[key] = result
    return result


# --- the shared bodies (the committed mod) ---------------------------------------------------------
#
# The live per-country op file has a 12 MB budget (#349) that the province domain fills, so the
# bodies of hire, fire and doctrine are scripted effects in the committed mod, written once for
# every country (mod_texts, from the 1.20 install), and each country's leaf only calls one. Each
# effect answers the mailbox itself: llmb_mb_ok 2, then 1 inside the guard. A name the committed
# file does not have (a mod's advisor, one whose conditions use script the documentation does not
# list) gets no leaf, and a post of it goes into the plan.

MOD = bundle.root() / "mod" / "llm_bridge"
EFFECTS_FILE = "common/scripted_effects/llm_bridge_politics.txt"
TRIGGERS_FILE = "common/scripted_triggers/llm_bridge_politics_triggers.txt"
_WORD = re.compile(r"^[A-Za-z0-9_]+$")
_NAME = re.compile(r"^(llm_bridge_pl_\w+) = \{", re.M)


def hire_effect(token: str) -> str:
    return f"llm_bridge_pl_hire_{token}"


def fire_effect(token: str) -> str:
    return f"llm_bridge_pl_fire_{token}"


def doctrine_effect(ident: str) -> str:
    return f"llm_bridge_pl_doctrine_{ident}"


def spirit_effect(ident: str) -> str:
    return f"llm_bridge_pl_spirit_{ident}"


def slot_trigger(slot: str) -> str:
    return f"llm_bridge_pl_slot_free_{slot}"


def slot_count_effect(slot: str) -> str:
    """The shared effect that counts the country's hired advisors in ``slot`` into the temp
    variable SLOT_COUNT_VAR, read by :func:`slot_trigger` (#1152)."""
    return f"llm_bridge_pl_slot_count_{slot}"


SLOT_COUNT_VAR = "llmb_pl_sn"
#: #1238: what makes an advisor's idea a seat in its slot, asked in the character's scope.
HIRED = "is_hired_as_advisor = yes"


#: The installed mod whose politics file the leaves call, once playset_static wrote it for the
#: session's playset (#1099: a doctrine left out in KaiserreduX had a leaf calling it, P9).
_INSTALLED: list = [None]


def bind_mod_dir(mod_dir) -> None:
    _INSTALLED[0] = None if mod_dir is None else Path(mod_dir)


def shared_names(mod_dir: Path | None = None) -> frozenset[str]:
    """The effects the installed mod (bind_mod_dir), else the committed one, defines (read once)."""
    if mod_dir is None:
        bound = _INSTALLED[0]
        mod_dir = bound if bound is not None and (bound / EFFECTS_FILE).exists() else MOD
    key = ("shared", str(mod_dir))
    with _LOCK:
        if key not in _CACHE:
            try:
                text = (Path(mod_dir) / EFFECTS_FILE).read_text(encoding="utf-8-sig")
            except OSError:
                text = ""
            _CACHE[key] = frozenset(_NAME.findall(text))
        return _CACHE[key]


def _role_token(tag: str, args: dict) -> str:
    """The idea token of the role a hire or fire names, or ValueError (no leaf)."""
    if any(v == NONE for v in args.values()):
        raise ValueError("placeholder row")
    advisor = str(args.get("advisor_id") or "")
    if advisor not in own_advisors(tag):
        raise ValueError(f"{advisor} is not one of {tag}'s advisors")
    roles, tokens = _memo("advisor_map", _advisor_map)
    character = advisor if advisor in roles else tokens.get(advisor, advisor)
    found = [r for r in roles.get(character) or () if not args.get("slot") or r.slot == args["slot"]]
    if len(found) != 1:
        raise ValueError(f"{advisor}: name one of its roles (slot)" if found else
                         f"{advisor} has no {args.get('slot')} role")
    token = found[0].token
    if not token or not _WORD.match(token):
        raise ValueError(f"{advisor}'s role has no idea token")
    return token


def _call(effect: str) -> str:
    if effect not in shared_names():
        raise ValueError(f"{effect} is not in the installed mod ({EFFECTS_FILE})")
    return f"{effect} = yes"


class PoliticsOp:
    """A LiveOp-shaped op whose argument tables are read from the bound playset each time mb_ops
    collects the ops (install time), not frozen at import."""

    repeat = None
    routes = None
    raw = False

    def __init__(self, name: str, description: str):
        self.name = name
        self.order = name
        self.description = description

    @property
    def args_schema(self) -> dict:
        return _schema(self.name)

    @property
    def tables(self) -> tuple:
        return ()

    def effect_body(self, tag: str, args: dict) -> str:
        if self.name == "hire_advisor":
            return _call(hire_effect(_role_token(tag, args)))
        if self.name == "fire_advisor":
            return _call(fire_effect(_role_token(tag, args)))
        if self.name == "set_doctrine":
            ident = str(args.get("doctrine") or "")
            if ident == NONE or not _WORD.match(ident):
                raise ValueError("placeholder row")
            return _call(doctrine_effect(ident))
        if self.name == "take_spirit":
            ident = str(args.get("spirit") or "")
            if ident == NONE or not _WORD.match(ident):
                raise ValueError("placeholder row")
            return _call(spirit_effect(ident))
        result = compiled(self.name, tag, args)
        if not result.get("accepted"):
            raise ValueError(str(result.get("reason") or "refused"))
        return "\n".join(result.get("lines") or [])

    def cost(self, tag: str, args: dict) -> float:
        """0: every guard (the political power a hire costs too) is in the body, as on the screen
        (has_political_power > cost - 0.01: exactly the cost is enough)."""
        return 0.0

    def __repr__(self) -> str:
        return f"PoliticsOp({self.name!r})"


# --- occupation law: the AI's per-state picks lean to the default the order set (#416) ------------
#
# Rehearsal 8: set_occupation_law acked ok=1 and the save's default_law was the one ordered, but every
# occupied state kept the law GER's AI had picked for it. The order's default now clears those
# overrides (policy_effects.plan_occupation_law: set_occupation_law_where_available) and stores the
# law's row in the occupier's ``llmb_occ``; each law's ai_will_do (scope: the state, FROM: the
# occupier, common/occupation_laws/occupation_laws.txt header) gets a term read from it, so the AI's
# later per-state picks lean to that law when it re-assigns (it still weighs garrison manpower and
# equipment, as for its own picks). A law without ai_will_do is left alone: the game's default
# weight is not documented, so adding one could change every country's AI.

OCCUPATION_FOLDER = "common/occupation_laws"
#: Added to the ordered law's ai_will_do. Vanilla's own weights reach 1000
#: (brutally_oppressive_occupation's add = 1000, independent_rule up to 950), so the term is two
#: orders of magnitude above them whether the game takes the best law or draws by weight.
OCCUPATION_PREFER_ADD = 100000
#: The patched law files are the same for every country (the term reads the occupier's variable).
OCCUPATION_OWNER = "ALL"


def occupation_term(row: int) -> str:
    from .policy_effects import OCCUPATION_VAR

    return (f"modifier = {{ add = {OCCUPATION_PREFER_ADD} FROM = {{ check_variable = "
            f"{{ {OCCUPATION_VAR} = {row} }} }} }}")


def occupation_patch(text: str, laws) -> str:
    """One occupation law file with each law's ai_will_do given its term (``laws``: the playset's
    sorted law ids, whose 1-based rows the variable holds)."""
    from .event_steer import _Doc
    from .spirits import _children

    rows = {law: i for i, law in enumerate(laws, 1)}
    doc = _Doc(text, strict=False)
    edits: list[tuple[int, str]] = []
    for law, a, b in _children(doc, -1, len(text)):
        if law not in rows:
            continue
        ai = doc.blocks(a + 1, b, "ai_will_do")
        if ai:
            edits.append((ai[0][1], f" {occupation_term(rows[law])} "))
    for pos, insert in sorted(edits, key=lambda e: -e[0]):
        text = text[:pos] + insert + text[pos:]
    return text


def occupation_files(index) -> dict[str, str]:
    """Every occupation law file of the playset, patched (the same for any plan and country)."""
    if index is None or getattr(index, "playset", None) is None:
        return {}
    from . import hooks
    from . import industry_files as files

    try:
        laws = sorted(index.mod_context().occupation_laws())
    except Exception:  # noqa: BLE001 - no readable laws: nothing to patch
        return {}
    out = {}
    for rel, path in files.source_files(index, OCCUPATION_FOLDER).items():
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        out[rel] = hooks.patched_header("politics_live", OCCUPATION_OWNER) + occupation_patch(text, laws)
    return out


def _wants_occupation(plan: dict | None) -> bool:
    return any(isinstance(a, dict) and a.get("name") == "set_occupation_law"
               for rule in (plan or {}).get("rules") or [] for a in (rule or {}).get("do") or [])


def _register_files() -> None:
    from . import hooks

    @hooks.mod_files
    def occupation_law_files(index, tag: str, plan: dict, refused: list) -> dict[str, str]:
        """The plan's copy: written when the plan sets an occupation law (the live channel writes
        them with every install, baked._write_live_files)."""
        return occupation_files(index) if _wants_occupation(plan) else {}


_register_files()


LIVE_OPS = [
    PoliticsOp("hire_advisor", "hire an advisor: the role's conditions, a free slot, its political "
                               "power charged"),
    PoliticsOp("fire_advisor", "dismiss a hired advisor whose role can be fired (free)"),
    PoliticsOp("set_occupation_law", "set the default occupation law, or the override for one "
                                     "occupied country"),
    PoliticsOp("set_doctrine", "take a grand doctrine or subdoctrine, its experience charged"),
    PoliticsOp("take_spirit", "take an officer corps spirit, its experience charged"),
]


# --- generating the committed files ---------------------------------------------------------------


def _install_index(game_dir: Path):
    from .config import HarnessConfig

    return HarnessConfig(game_dir=Path(game_dir), country="GER").build_index()


def _role_conditions(index) -> dict[tuple[str, str, str], dict[str, list]]:
    """``(character, slot, token) -> {allowed, visible, available}`` of every advisor role, read in
    one pass (the last file defining a character wins, as in the game)."""
    from .modcontext import script as S
    from .modcontext.surface import _advisor_nodes

    by_char: dict[str, dict] = {}
    for path in index.playset.layered("common/characters"):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        if "advisor" not in text:
            continue
        for key, _op, body in S.parse(text):
            if key != "characters" or not isinstance(body, list):
                continue
            for char, _o, spec in body:
                if not char or not isinstance(spec, list):
                    continue
                roles = {}
                for advisor in _advisor_nodes(spec):
                    roles[(S.text(advisor, "slot") or "", S.text(advisor, "idea_token") or "")] = {
                        k: S.block(advisor, k) or [] for k in ("allowed", "visible", "available")}
                if roles:
                    by_char[char] = roles
    return {(c, slot, tok): conds for c, roles in by_char.items() for (slot, tok), conds in roles.items()}


def _nonce(name: str) -> str:
    return "l" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:10]


def _answering(name: str, guard: str, body: str, before: str = "", after: str = "") -> list[str]:
    """One effect that answers the mailbox: 2 unless the guard holds, then 1 and the click marker.
    ``before``/``after``: effects around the ``if`` (a price the guard reads, #487)."""
    return [f"{name} = {{", "\tset_variable = { llmb_mb_ok = 2 }",
            *([f"\t{before}"] if before else []),
            f"\tif = {{ limit = {{ {guard or 'always = yes'} }} {body} set_variable = {{ llmb_mb_ok = 1 }} "
            f'log = "LLMB|v5|click|{_nonce(name)}" }}', *([f"\t{after}"] if after else []), "}", ""]


def mod_texts(game_dir: Path, index=None) -> dict[str, str]:
    """The committed mod files (relative to mod/llm_bridge), from the 1.20 install: one trigger
    per advisor slot (fewer of its advisors hired than the slot holds: the character_slot counts
    of common/idea_tags), one hire and one fire effect per advisor role, one effect per doctrine.
    The guards are policy_effects.advisor_guard's and baked_effects.doctrine_guard's, the ones the
    plan compiles. An item the guard refuses, or whose conditions use script mod_docs cannot find
    in the game's documentation, is left out with the reason (it stays plan-only)."""
    from . import mod_docs, policy_effects
    from .adapters.console import default_advisor_cost
    from .baked_effects import doctrine_effect as take_doctrine
    from .baked_effects import (
        doctrine_folders,
        doctrine_guard,
        doctrines,
        spirit_list,
        spirit_parts,
    )

    index = index if index is not None else _install_index(game_dir)
    roles, _tokens = _advisor_map(index)
    capacity = policy_effects.slot_capacity(index)
    conditions = _role_conditions(index)
    head = ["# GENERATED by src/hoi4_harness/politics_live.py (mod_texts) from the 1.20 install's",
            "# common/characters, common/idea_tags and common/doctrines. Do not edit by hand. Called by",
            "# the live politics ops (mb_ops leaves, #416). has_character, has_idea, is_hired_as_advisor (a",
            "# character's token as its scope, as vanilla's DEN.txt writes it), has_doctrine,",
            "# has_political_power, has_<xp>_experience: triggers_documentation.md; activate_advisor,",
            "# deactivate_advisor, set_grand_doctrine, set_sub_doctrine, <xp>_experience,",
            "# add_political_power, set_variable, add_to_temp_variable: effects_documentation.md.", ""]
    by_slot: dict[str, set[str]] = {}
    holders: dict[str, set[tuple[str, str]]] = {}
    for char, rs in roles.items():
        for r in rs:
            if r.slot and r.token and _WORD.match(r.token):
                by_slot.setdefault(r.slot, set()).add(r.token)
                if _WORD.match(char):
                    holders.setdefault(r.slot, set()).add((char, r.token))
    trig = list(head)
    slot_free = {}
    counting: list[str] = []
    for slot in sorted(by_slot):
        cap = capacity.get(slot)
        if not cap or len(by_slot[slot]) < cap:
            continue
        slot_free[slot] = f"{slot_trigger(slot)} = yes"
        # #1152: has_idea on the role of a character another country holds is a script error
        # ("not a valid Idea", thousands of error.log lines in V1-B), so the count is taken by an
        # effect that asks has_idea only behind has_character, and the trigger reads the count.
        # #1238: a character in one of the faction's intelligence slots (spymaster, head of
        # cryptology...) keeps its idea (has_idea) but holds no seat in its slot: only one hired
        # as an advisor (is_hired_as_advisor, as vanilla DEN.txt asks it) is counted.
        trig += [f"# Fewer than {cap} {slot} advisors hired (common/idea_tags character_slot):",
                 f"# the count {slot_count_effect(slot)} left in {SLOT_COUNT_VAR}.",
                 f"{slot_trigger(slot)} = {{",
                 f"\tcheck_variable = {{ {SLOT_COUNT_VAR} < {cap} }}", "}", ""]
        counting += [f"# The country's hired {slot} advisors, counted into {SLOT_COUNT_VAR}.",
                     f"{slot_count_effect(slot)} = {{",
                     f"\tset_temp_variable = {{ {SLOT_COUNT_VAR} = 0 }}",
                     *[f"\tif = {{ limit = {{ has_character = {c} }} if = {{ limit = {{ has_idea = {tok} "
                       f"{c} = {{ {HIRED} }} }} add_to_temp_variable = {{ {SLOT_COUNT_VAR} = 1 }} }} }}"
                       for c, tok in sorted(holders.get(slot, ()))], "}", ""]
    defined = ({slot_trigger(s) for s in slot_free} | {slot_count_effect(s) for s in slot_free}
               | set(policy_effects.advisor_price_effects(by_slot)))
    checker_snapshot = mod_docs.load_snapshot()

    playset = getattr(index, "playset", None)
    vocab = None
    if playset is not None and getattr(playset, "mods", None):
        from .playset_vocab import names_only

        vocab = names_only(playset)     # a mod's playset: no vanilla tag or ideology it lacks (#1099)

    def unknown(text: str) -> list[str]:
        checker = mod_docs.Checker(checker_snapshot, defined)
        checker.file(EFFECTS_FILE, f"llmb_probe = {{ {text} }}")
        words = sorted({k for _rel, k, _w in checker.missing})
        if vocab is not None:
            from .playset_vocab import foreign

            words += [f"{w} (not in this playset)" for w in foreign(text, vocab)]
        return words

    eff = list(head)
    left_out: list[str] = []
    default_cost: dict = {}
    priced: set[str] = set()
    for char in sorted(roles):
        for r in roles[char]:
            token = r.token
            if not token or not _WORD.match(token) or not r.slot:
                left_out.append(f"{char}: a role with no plain idea token")
                continue
            if r.cost is None and r.slot not in default_cost:
                default_cost[r.slot] = default_advisor_cost(index, r.slot)
            cost = r.cost if r.cost is not None else default_cost[r.slot]
            conds = conditions.get((char, r.slot, token)) or {}
            # allowed is left out: only a country it holds for outright gets a leaf (own_advisors)
            refused, guard, body = policy_effects.advisor_guard(char, token, float(cost or 0), conds,
                                                               slot_free.get(r.slot), with_allowed=False,
                                                               slot=r.slot)
            if refused:
                left_out.append(f"{token}: {refused}")
                continue
            before = policy_effects.advisor_price(r.slot, float(cost or 0))[0]
            if r.slot in slot_free:
                before = f"{slot_count_effect(r.slot)} = yes {before}".strip()
            words = unknown(f"if = {{ limit = {{ {guard} }} {body} }}")
            if words:
                left_out.append(f"{token}: its conditions use {', '.join(words)}, which the game's "
                                "documentation does not list")
                continue
            if policy_effects.advisor_price(r.slot, float(cost or 0))[0]:
                priced.add(r.slot)
            priced_here = bool(policy_effects.advisor_price(r.slot, float(cost or 0))[0])
            eff += _answering(hire_effect(token), guard, body, before,
                              policy_effects.advisor_clear() if priced_here else "")
            if r.can_be_fired:
                eff += _answering(fire_effect(token), f"has_idea = {token}", f"deactivate_advisor = {token}")
    known = doctrines(index)
    folders = doctrine_folders(index)
    for ident in sorted(known):
        if not _WORD.match(ident):
            continue
        d = known[ident]
        try:
            guard = doctrine_guard(ident, known, folders)
        except ValueError as exc:
            left_out.append(f"{ident}: {exc}")
            continue
        body = f"{take_doctrine(ident, known)} {d['xp']}_experience = -{d['cost']:g}"
        words = unknown(f"if = {{ limit = {{ {guard} }} {body} }}")
        if words:
            left_out.append(f"{ident}: its conditions use {', '.join(words)}, which the game's "
                            "documentation does not list")
            continue
        eff += _answering(doctrine_effect(ident), guard, body)
    spirits = spirit_list(index)
    for ident in sorted(spirits):
        if not _WORD.match(ident):
            continue
        try:
            before, guard, body = spirit_parts(ident, spirits)
        except ValueError as exc:
            left_out.append(str(exc))
            continue
        words = unknown(f"{before} if = {{ limit = {{ {guard} }} {body} }}")
        if words:
            left_out.append(f"{ident}: its conditions use {', '.join(words)}, which the game's "
                            "documentation does not list")
            continue
        eff += _answering(spirit_effect(ident), guard, body, before)
    # The price of a hire in each slot: base cost times one plus the slot's cost factor (#487).
    for name, body in policy_effects.advisor_price_effects(priced).items():
        eff += [f"{name} = {{", f"\t{body}", "}", ""]
    eff += counting
    eff += ["# Left out (plan-only):", *[f"# {line}" for line in left_out], ""]
    return {TRIGGERS_FILE: "\n".join(trig), EFFECTS_FILE: "\n".join(eff)}


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Write the committed politics mod files from an install.")
    parser.add_argument("game_dir", type=Path)
    parser.add_argument("--mod", type=Path, default=MOD)
    args = parser.parse_args(argv)
    for rel, text in mod_texts(args.game_dir).items():
        target = args.mod / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        print(f"{target}: {len(text.encode('utf-8'))} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
