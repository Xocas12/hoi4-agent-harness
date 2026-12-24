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

import json
import threading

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
    raise KeyError(name)


# --- the leaves -----------------------------------------------------------------------------------


def _channel(tag: str):
    """The channel the launch plan compiles ``tag``'s orders with (baked.use_channel), else a
    compile-only console channel over the bound index."""
    from . import baked

    channel = baked._CHANNELS.get(tag.upper())
    if channel is not None:
        return channel
    index = _index()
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
        result = compiled(self.name, tag, args)
        if not result.get("accepted"):
            raise ValueError(str(result.get("reason") or "refused"))
        return "\n".join(result.get("lines") or [])

    def cost(self, tag: str, args: dict) -> float:
        """The political power the dispatch tests before the leaf (mb_ops._leaf: ``> cost``),
        0.01 under the cost as the leaf's own guard is, so exactly the cost is enough, as on the
        screen."""
        result = compiled(self.name, tag, args)
        cost = float(result.get("pp_cost") or 0.0) if result.get("accepted") else 0.0
        return max(cost - 0.01, 0.0) if cost > 0 else 0.0

    def __repr__(self) -> str:
        return f"PoliticsOp({self.name!r})"


LIVE_OPS = [
    PoliticsOp("hire_advisor", "hire an advisor: the role's conditions, a free slot, its political "
                               "power charged"),
    PoliticsOp("fire_advisor", "dismiss a hired advisor whose role can be fired (free)"),
    PoliticsOp("set_occupation_law", "set the default occupation law, or the override for one "
                                     "occupied country"),
    PoliticsOp("set_doctrine", "take a grand doctrine or subdoctrine, its experience charged"),
]
