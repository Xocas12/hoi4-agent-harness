"""Opcode and index tables of the live mailbox (memchannel.py), and the dispatch they compile to.

The mailbox carries numbers only: an opcode and eight integer arguments, written into country
variables the mod created (modgen ``llm_bridge_mailbox.txt``). Everything with a name (a
technology, a law, a country) therefore travels as its position in a table generated here from
the playset, and the mod turns ``(op, a0..a7)`` back into script with a generated dispatch: one
balanced ``if``/``else`` tree per argument (``check_variable``, triggers_documentation.md:2136),
with, at each leaf, the effect script that order compiles to. The leaf bodies come from the same
compiler the baked plan uses (``baked.effect_body`` when Track 3 has added it; the wrapper over
``baked._order`` here until then), so an order posted live runs exactly what it would run from
the plan.

Ops:

* 1 ``echo``: does nothing; the ack line echoes a0..a7 (the night's 200-post test, S8.2);
* 2 ``noop``: does nothing, acknowledged;
* 10-15: the v1 order kinds (research, law, production, front order, construction, diplomacy);
* 100 and up: ``LIVE_OPS`` exposed by the domain modules (front_orders, air_navy, espionage, mio,
  projects_raids, faction_detail), numbered in a fixed order so a table is stable between runs.

Tables are 1-based (0 = "none"); state ids travel as themselves. ``Tables.to_json`` is written
next to the installed mod so the helper and the mod agree on every number.
"""

from __future__ import annotations

import importlib
import json
import logging
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

_log = logging.getLogger(__name__)

#: Arguments a post can carry (a0..a7).
NARGS = 8
#: The fixed opcodes.
OP_ECHO = 1
OP_NOOP = 2
FIRST_DOMAIN_OP = 100
#: The domain modules whose LIVE_OPS the dispatch collects (ImportError tolerant).
DOMAIN_MODULES = ("front_orders", "air_navy", "espionage", "mio", "projects_raids", "faction_detail")
#: A generated op whose argument product is larger than this is refused (the file would be huge).
MAX_LEAVES = 12000
#: The values a mailbox cell can hold: the game's variables are fixed point, 32 bits, x1000
#: (script_concept_documentation.md:190), so +-2,147,483.
MAX_VALUE = 2_000_000

#: Values the ``ok=`` field of the ack line takes.
OK_UNKNOWN = 0     # no such op, or an argument outside its table
OK_RAN = 1         # the body ran: past its own guard (the click marker's branch), if it has one
OK_GUARD = 2       # a guard said no: political power, or the order's own (ran_body)

STEER_LEVELS_RESEARCH = ("first", "clear")
STEER_LEVELS = ("less", "more", "much_more", "clear")
FRONT_ORDERS = ("push", "attack", "probe", "hold", "reserve", "invade", "clear")


class OpError(ValueError):
    """An op or an argument that cannot be encoded."""


@dataclass(frozen=True)
class Arg:
    """One argument: its name in the order's arguments, and the table its number indexes.

    ``table`` names a :class:`Tables` field, or is ``"state"`` (the state id itself) or
    ``"count"`` (a small positive integer, 1..``limit``)."""
    name: str
    table: str
    limit: int = 0


@dataclass(frozen=True)
class LiveOp:
    """One opcode. ``effect_body(tag, args) -> str`` returns the script for one argument
    combination (``args`` maps each Arg name to its value, a string or an int), or raises
    ValueError when that combination cannot be compiled (the leaf then logs ok=0).
    ``cost(tag, args) -> float`` is the political power the order needs (0 = no guard)."""
    name: str
    args_schema: tuple[Arg, ...]
    effect_body: Callable[[str, dict], str] | None = None
    op: int = 0
    #: Arguments the body does not branch on: the dispatch loops the body that many times
    #: (for_loop_effect, effects_documentation.md:4313) instead of one leaf per value.
    repeat: str | None = None
    order: str = ""          # the baked order name the body compiles, for the docs and tests
    cost: Callable[[str, dict], float] | None = None
    #: Number tables this op brings (a domain op's string enums): ``((name, values), ...)``,
    #: merged into :attr:`Tables.extra` at install (:func:`with_op_tables`).
    tables: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass
class Tables:
    """Name -> number for everything a post names. Built from the playset; deterministic."""
    tags: tuple[str, ...] = ()
    technologies: tuple[str, ...] = ()
    laws: tuple[str, ...] = ()
    equipment: tuple[str, ...] = ()
    buildings: tuple[str, ...] = ()
    diplomacy: tuple[str, ...] = ()
    research_levels: tuple[str, ...] = STEER_LEVELS_RESEARCH
    steer_levels: tuple[str, ...] = STEER_LEVELS
    front_orders: tuple[str, ...] = FRONT_ORDERS
    states: tuple[int, ...] = ()
    extra: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @classmethod
    def from_index(cls, index, tags: Iterable[str] | None = None) -> Tables:
        from .actions.catalog import BUILDINGS, DIPLOMACY_ACTS

        try:
            ctx = index.mod_context()
            laws = sorted({o["id"] for options in ctx.ideas()["laws"].values() for o in options})
        except Exception:  # noqa: BLE001 - a playset without readable ideas has no law table
            laws = []
        try:
            equipment = sorted(index.equipment_archetypes())
        except Exception:  # noqa: BLE001
            equipment = []
        return cls(
            tags=tuple(sorted({t.upper() for t in (tags if tags is not None else index.tags)})),
            technologies=tuple(sorted(index.technologies)),
            laws=tuple(laws),
            equipment=tuple(equipment),
            buildings=tuple(BUILDINGS),
            diplomacy=tuple(DIPLOMACY_ACTS),
            states=tuple(sorted(int(s) for s in index.states if str(s).isdigit())),
        )

    def table(self, name: str) -> Sequence:
        if name in self.extra:
            return self.extra[name]
        value = getattr(self, name, None)
        if value is None or name == "extra":
            raise OpError(f"no table {name!r}")
        return value

    def number(self, table: str, value) -> int:
        """The number ``value`` travels as in ``table`` (1-based; states as their id)."""
        if table == "state":
            try:
                state = int(value)
            except (TypeError, ValueError):
                raise OpError(f"{value!r} is not a state id") from None
            if self.states and state not in self.states:
                raise OpError(f"state {state} is not in this playset")
            return state
        if table == "count":
            try:
                return int(value)
            except (TypeError, ValueError):
                raise OpError(f"{value!r} is not a count") from None
        items = self.table(table)
        key = str(value).upper() if table == "tags" else str(value)
        try:
            return list(items).index(key) + 1
        except ValueError:
            raise OpError(f"{value!r} is not in the {table} table ({len(items)} entries)") from None

    def value(self, table: str, number: int):
        """The inverse of :meth:`number`."""
        if table in ("state", "count"):
            return int(number)
        items = self.table(table)
        if not 1 <= number <= len(items):
            raise OpError(f"{number} is outside the {table} table")
        return items[number - 1]

    def to_json(self) -> str:
        body = {k: list(getattr(self, k)) for k in (
            "tags", "technologies", "laws", "equipment", "buildings", "diplomacy",
            "research_levels", "steer_levels", "front_orders", "states")}
        body["extra"] = {k: list(v) for k, v in sorted(self.extra.items())}
        return json.dumps(body, indent=1, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> Tables:
        raw = json.loads(text)
        extra = {k: tuple(v) for k, v in (raw.pop("extra", None) or {}).items()}
        return cls(**{k: tuple(v) for k, v in raw.items()}, extra=extra)


# --- the v1 order kinds ----------------------------------------------------------------------


def _core_ops() -> list[LiveOp]:
    return [
        LiveOp("echo", (), op=OP_ECHO),
        LiveOp("noop", (), op=OP_NOOP),
        LiveOp("research", (Arg("technology", "technologies"), Arg("level", "research_levels")),
               op=10, order="steer_research"),
        LiveOp("change_law", (Arg("law", "laws"),), op=11, order="change_law"),
        LiveOp("steer_production", (Arg("id", "equipment"), Arg("level", "steer_levels")),
               op=12, order="steer_production"),
        LiveOp("front_order", (Arg("state", "state"), Arg("order", "front_orders")),
               op=13, order="set_front_order"),
        LiveOp("construction", (Arg("state", "state"), Arg("building", "buildings"),
                                Arg("count", "count", limit=20)),
               op=14, order="queue_construction", repeat="count"),
        LiveOp("diplomacy", (Arg("action", "diplomacy"), Arg("target", "tags")),
               op=15, order="diplomacy_act"),
    ]


#: The fixed ops' names: a domain op of the same name is the same order (collect_domain_ops).
_CORE_NAMES = frozenset(op.name for op in _core_ops())


def _order_args(op: LiveOp, args: dict) -> dict:
    """The baked order's arguments for one leaf of a core op."""
    if op.order == "steer_production":
        return {"kind": "equipment", "id": args["id"], "level": args["level"]}
    if op.order == "set_front_order":
        return {"state": str(args["state"]), "order": args["order"]}
    if op.order == "queue_construction":
        return {"state": str(args["state"]), "building": args["building"], "count": 1}
    return dict(args)


def baked_body_fn(channel) -> Callable[[str, dict], tuple[str, float]]:
    """``(tag, order) -> (script, political power)`` from Track 3's compiler,
    ``baked.compile_order(tag, order, channel)``: the same compile the plan install runs (one
    compile per leaf; the script is ``baked.effect_body``'s, its lines joined)."""
    from . import baked

    def body(tag: str, order: dict) -> tuple[str, float]:
        result = baked.compile_order(tag, order, channel)
        if not result.get("accepted"):
            raise ValueError(str(result.get("reason") or "refused"))
        return "\n".join(result.get("lines") or []), float(result.get("pp_cost") or 0.0)

    return body


def core_ops(body_fn: Callable[[str, dict], tuple[str, float]] | None = None) -> list[LiveOp]:
    """The fixed ops, with leaf bodies from ``body_fn`` (see :func:`baked_body_fn`)."""
    out = []
    for op in _core_ops():
        if op.order and body_fn is not None:
            def effect(tag, args, _op=op):
                return body_fn(tag, {"name": _op.order, "arguments": _order_args(_op, args)})[0]

            def cost(tag, args, _op=op):
                return body_fn(tag, {"name": _op.order, "arguments": _order_args(_op, args)})[1]

            op = LiveOp(op.name, op.args_schema, effect, op.op, op.repeat, op.order, cost)
        out.append(op)
    return out


def schema_args(op_name: str, schema) -> tuple[tuple[Arg, ...], tuple[tuple[str, tuple[str, ...]], ...]]:
    """A domain op's ``args_schema`` as mailbox arguments, plus the enum tables they index.

    The domain modules (Tracks 8 and 9) give a JSON schema: ``{"type": "object", "properties":
    {...}}`` or the bare ``{name: {...}}`` property map. The mailbox carries integers from finite
    tables, so only these translate: a string ``enum`` (its own table, ``<op>.<arg>``), an
    integer named ``state`` (the state id) and an integer capped at 20 (a count). Anything else
    (free text, a number range, an array, a boolean) raises OpError: that op stays plan-only.
    A tuple of :class:`Arg` (or of Arg-shaped tuples) passes through unchanged."""
    if not isinstance(schema, dict):
        return tuple(a if isinstance(a, Arg) else Arg(*a) for a in (schema or ())), ()
    props = schema.get("properties") if schema.get("type") == "object" or "properties" in schema \
        else schema
    args: list[Arg] = []
    tables: list[tuple[str, tuple[str, ...]]] = []
    for name, spec in (props or {}).items():
        spec = spec if isinstance(spec, dict) else {}
        kind = spec.get("type")
        if kind == "string" and spec.get("enum"):
            table = f"{op_name}.{name}"
            args.append(Arg(name, table))
            tables.append((table, tuple(str(v) for v in spec["enum"])))
        elif kind == "integer" and name == "state":
            args.append(Arg(name, "state"))
        elif kind == "integer" and isinstance(spec.get("maximum"), int) and 1 <= spec["maximum"] <= 20:
            args.append(Arg(name, "count", spec["maximum"]))
        else:
            raise OpError(f"{op_name}: argument {name!r} ({kind or 'untyped'}"
                          f"{', no enum' if kind == 'string' else ''}) has no finite table")
    if len(args) > NARGS:
        raise OpError(f"{op_name} takes more than {NARGS} arguments")
    return tuple(args), tuple(tables)


def with_op_tables(tables: Tables, ops: Iterable[LiveOp]) -> Tables:
    """``tables`` with every op's own enum tables added to ``extra`` (a copy; same numbers for
    the same schema, so the helper and the installed mod agree)."""
    extra = dict(tables.extra)
    for op in ops:
        for name, values in op.tables:
            extra[name] = tuple(values)
    if extra == tables.extra:
        return tables
    from dataclasses import replace

    return replace(tables, extra=extra)


def collect_domain_ops(modules: Sequence[str] = DOMAIN_MODULES) -> list[LiveOp]:
    """LIVE_OPS from the domain modules, numbered 100+ in (module, name) order.

    A module that is missing, fails to import, or has no LIVE_OPS adds nothing. An entry that is
    not LiveOp-shaped is skipped with a warning, never crashes the generator."""
    found: list[tuple[str, object]] = []
    for name in modules:
        try:
            module = importlib.import_module(f"{__package__}.{name}")
        except Exception as exc:  # noqa: BLE001 - a domain module is optional here
            _log.info("mb_ops: %s not importable (%s)", name, exc)
            continue
        for item in getattr(module, "LIVE_OPS", None) or ():
            found.append((name, item))
    out = []
    next_op = FIRST_DOMAIN_OP
    for module, item in sorted(found, key=lambda pair: (pair[0], getattr(pair[1], "name", ""))):
        if not (getattr(item, "name", None) and callable(getattr(item, "effect_body", None))):
            _log.warning("mb_ops: %s.LIVE_OPS has an entry that is not a LiveOp: %r", module, item)
            continue
        name = f"{module}.{item.name}"
        if item.name in _CORE_NAMES:
            # front_orders.front_order is set_front_order again: core op 13 carries it. Both
            # over every state came to 24 MB of script per country (the budget is 12 MB).
            _log.info("mb_ops: %s is core op %r already", name, item.name)
            next_op += 1
            continue
        try:
            schema, own_tables = schema_args(name, getattr(item, "args_schema", ()))
        except (OpError, TypeError) as exc:
            # The op number is still used up, so the numbering does not shift with a schema.
            _log.info("mb_ops: %s stays plan-only (%s)", name, exc)
            next_op += 1
            continue
        out.append(LiveOp(name, schema, item.effect_body, next_op,
                          getattr(item, "repeat", None), getattr(item, "order", ""),
                          getattr(item, "cost", None), own_tables))
        next_op += 1
    return out


def all_ops(body_fn=None, modules: Sequence[str] = DOMAIN_MODULES) -> list[LiveOp]:
    ops = core_ops(body_fn) + collect_domain_ops(modules)
    seen: dict[int, str] = {}
    for op in ops:
        if op.op in seen:
            raise OpError(f"op {op.op} given twice ({seen[op.op]}, {op.name})")
        seen[op.op] = op.name
    return ops


def op_table(ops: Iterable[LiveOp]) -> dict[str, dict]:
    """name -> {op, args: [[name, table], ...]}: written next to the mod with the tables."""
    return {op.name: {"op": op.op, "order": op.order,
                      "args": [[a.name, a.table] for a in op.args_schema],
                      "repeat": op.repeat} for op in ops}


# --- encoding a post -------------------------------------------------------------------------


def encode(op_name: str, args: dict, ops: Iterable[LiveOp], tables: Tables) -> tuple[int, list[int]]:
    """``(op, [a0..a7])`` for one post, or OpError naming what is wrong."""
    by_name = {op.name: op for op in ops}
    op = by_name.get(op_name)
    if op is None:
        raise OpError(f"no live op {op_name!r}; known: {', '.join(sorted(by_name))}")
    if len(op.args_schema) > NARGS:
        raise OpError(f"{op_name} takes more than {NARGS} arguments")
    numbers = [0] * NARGS
    if op.op == OP_ECHO:
        values = list(args.get("values", []))
        if len(values) > NARGS:
            raise OpError("echo carries at most 8 values")
        for i, v in enumerate(values):
            numbers[i] = int(v)
    else:
        unknown = set(args) - {a.name for a in op.args_schema}
        if unknown:
            raise OpError(f"{op_name}: unknown argument(s) {', '.join(sorted(unknown))}")
        for i, arg in enumerate(op.args_schema):
            if arg.name not in args:
                raise OpError(f"{op_name}: missing argument {arg.name!r}")
            numbers[i] = tables.number(arg.table, args[arg.name])
            if arg.table == "count" and not 1 <= numbers[i] <= (arg.limit or 1):
                raise OpError(f"{op_name}: {arg.name} must be 1..{arg.limit or 1}")
    if any(abs(n) > MAX_VALUE for n in numbers):
        raise OpError(f"{op_name}: an argument is outside +-{MAX_VALUE}")
    return op.op, numbers


# --- the dispatch ----------------------------------------------------------------------------


def _check(var: str, op: str, value: int) -> str:
    return f"check_variable = {{ {var} {op} {value} }}"


def tree(var: str, leaves: Sequence[tuple[int, str]], indent: str = "\t") -> list[str]:
    """A balanced if/else tree over the integer values of ``var``: ``leaves`` sorted by value.
    About log2(n) comparisons per post instead of n."""
    leaves = sorted(leaves, key=lambda pair: pair[0])
    if not leaves:
        return []
    if len(leaves) <= 4:
        out = []
        for i, (value, body) in enumerate(leaves):
            word = "if" if i == 0 else "else_if"
            out.append(f"{indent}{word} = {{ limit = {{ {_check(var, '=', value)} }}")
            out += [f"{indent}\t{row}" for row in body.splitlines() if row.strip()]
            out.append(f"{indent}}}")
        return out
    mid = len(leaves) // 2
    pivot = leaves[mid][0]
    return [f"{indent}if = {{ limit = {{ {_check(var, '<', pivot)} }}",
            *tree(var, leaves[:mid], indent + "\t"),
            f"{indent}}}",
            f"{indent}else = {{",
            *tree(var, leaves[mid:], indent + "\t"),
            f"{indent}}}"]


def _leaf(op: LiveOp, tag: str, args: dict) -> str | None:
    """One leaf: the body, guarded by its political power, setting llmb_mb_ok. None when the
    compiler refuses that combination: no branch is written, so the post logs ok=0 (the
    dispatch sets it before branching) and the file stays small."""
    try:
        body = op.effect_body(tag, args) if op.effect_body else ""
        cost = float(op.cost(tag, args)) if op.cost else 0.0
    except (ValueError, KeyError, TypeError):   # a domain body may refuse any of these ways
        return None
    if op.repeat:
        body = (f"for_loop_effect = {{ end = llmb_mb_a{_arg_slot(op, op.repeat)} "
                f"value = llmb_mb_i\n{body}\n}}")
    ran = ran_body(body)
    if cost > 0:
        # has_political_power: triggers_documentation.md:4583
        return (f"if = {{ limit = {{ has_political_power > {cost:g} }}\n{ran}\n}}\n"
                f"else = {{ set_variable = {{ llmb_mb_ok = {OK_GUARD} }} }}")
    return ran


#: The baked compiler's "the order was given" marker (baked._MARKER, baked_effects._marker):
#: logged inside the order's own guard (law allowed, free slot, not yet guaranteed, ...).
CLICK_MARKER = re.compile(r'log = "LLMB\|v5\|click\|[A-Za-z0-9]+"')


def ran_body(body: str) -> str:
    """``body`` with ``llmb_mb_ok`` set to OK_RAN where the order is known to have been given.

    A baked body carries its own guard and logs its click marker inside it: ok is OK_GUARD
    until the marker's branch runs, and OK_RAN is set right before each marker, so an order
    the game refuses (law not allowed, no free slot, already guaranteed) acks ok=2, not ok=1.
    A body without a marker has no guard the helper can see: ok=1 means it ran."""
    if not CLICK_MARKER.search(body):
        return f"set_variable = {{ llmb_mb_ok = {OK_RAN} }}\n{body}"
    marked = CLICK_MARKER.sub(lambda m: f"set_variable = {{ llmb_mb_ok = {OK_RAN} }} {m.group(0)}", body)
    return f"set_variable = {{ llmb_mb_ok = {OK_GUARD} }}\n{marked}"


def _arg_slot(op: LiveOp, name: str) -> int:
    for i, arg in enumerate(op.args_schema):
        if arg.name == name:
            return i
    raise OpError(f"{op.name}: no argument {name!r}")


def op_tree(op: LiveOp, tag: str, tables: Tables, *, states: Sequence[int] | None = None,
            max_leaves: int = MAX_LEAVES) -> list[str]:
    """The script for one op in ``tag``'s scope: nested trees over its branching arguments."""
    branch = [(i, a) for i, a in enumerate(op.args_schema) if a.name != op.repeat]
    domains = []
    for _, arg in branch:
        if arg.table == "state":
            domains.append(list(states if states is not None else tables.states))
        elif arg.table == "count":
            domains.append(list(range(1, (arg.limit or 1) + 1)))
        else:
            domains.append(list(range(1, len(tables.table(arg.table)) + 1)))
    size = 1
    for d in domains:
        size *= max(len(d), 1)
    if size > max_leaves:
        raise OpError(f"{op.name}: {size} leaves is more than {max_leaves}")

    def build(level: int, chosen: dict) -> str | None:
        if level == len(branch):
            args = dict(chosen)
            if op.repeat:
                args[op.repeat] = 1
            return _leaf(op, tag, args)
        i, arg = branch[level]
        leaves = []
        for number in domains[level]:
            chosen[arg.name] = tables.value(arg.table, number)
            got = build(level + 1, chosen)
            if got:
                leaves.append((number, got))
        chosen.pop(arg.name, None)
        return "\n".join(tree(f"llmb_mb_a{i}", leaves, "")) if leaves else None

    return (build(0, {}) or "").splitlines()


def dispatch_text(tag: str, ops: Iterable[LiveOp], tables: Tables, *,
                  states: Sequence[int] | dict | None = None) -> str:
    """``llm_bridge_mb_ops_<TAG>``: the generated ops (10 and up) for one country."""
    tag = tag.upper()
    ops = list(ops)
    tables = with_op_tables(tables, ops)
    if isinstance(states, dict):
        states = states.get(tag)
    leaves = []
    refused = []
    for op in ops:
        if op.op < 10:
            continue
        try:
            lines = op_tree(op, tag, tables, states=states)
            if lines:
                leaves.append((op.op, "\n".join(lines)))
            else:
                refused.append(f"# op {op.op} {op.name}: the compiler refused every combination")
        except OpError as exc:
            refused.append(f"# op {op.op} {op.name} not generated: {exc}")
    head = [
        "# GENERATED by hoi4_harness.mb_ops at install. Do not edit by hand.",
        f"# The live mailbox's ops for {tag} (memchannel.py).",
        "# check_variable: triggers_documentation.md:2136;",
        "# for_loop_effect: effects_documentation.md:4313; set_variable: effects_documentation.md:7890.",
        *refused,
        "",
        f"llm_bridge_mb_ops_{tag} = {{",
    ]
    return "\n".join(head + tree("llmb_mb_op", leaves) + ["}", ""])


def dispatch_tags_text(tags: Iterable[str]) -> str:
    """``llm_bridge_mb_dispatch_tags``: hands the op to the country's own table."""
    out = ["# GENERATED by hoi4_harness.mb_ops at install. Do not edit by hand.",
           "# tag: triggers_documentation.md:7727.", "", "llm_bridge_mb_dispatch_tags = {"]
    for i, tag in enumerate(sorted({t.upper() for t in tags})):
        word = "if" if i == 0 else "else_if"
        out.append(f"\t{word} = {{ limit = {{ tag = {tag} }} llm_bridge_mb_ops_{tag} = yes }}")
    return "\n".join(out + ["}", ""])


DISPATCH_TAGS_FILE = "common/scripted_effects/llm_bridge_mb_dispatch_tags.txt"
TABLES_FILE = "llmb_mb_tables.json"


def ops_file(tag: str) -> str:
    return f"common/scripted_effects/llm_bridge_mb_ops_{tag.upper()}.txt"


def install(mod_dir: Path, tags: Sequence[str], tables: Tables, ops: Sequence[LiveOp], *,
            states: Sequence[int] | dict | None = None) -> list[Path]:
    """Write the per-tag op tables, the tag dispatch and the number tables into ``mod_dir``.

    ``states``: the state ids the state-taking ops (front order, construction) get a leaf for,
    one list for every tag or ``{tag: [ids]}``; None = every state of the playset (about 3 MB a
    tag: pass the country's own and front states from the save to keep it small)."""
    ops = list(ops)
    tables = with_op_tables(tables, ops)
    written = []
    files = {DISPATCH_TAGS_FILE: dispatch_tags_text(tags)}
    for tag in tags:
        files[ops_file(tag)] = dispatch_text(tag, ops, tables, states=states)
    for rel, text in files.items():
        target = Path(mod_dir) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        written.append(target)
    target = Path(mod_dir) / TABLES_FILE
    body = json.loads(tables.to_json())
    body["ops"] = op_table(ops)
    target.write_text(json.dumps(body, indent=1, sort_keys=True), encoding="utf-8")
    written.append(target)
    return written


def uninstall(mod_dir: Path) -> list[Path]:
    """Put the empty tag dispatch back and remove the per-tag tables."""
    from .modgen import mailbox_dispatch_stub

    removed = []
    for path in sorted((Path(mod_dir) / "common" / "scripted_effects").glob("llm_bridge_mb_ops_*.txt")):
        path.unlink()
        removed.append(path)
    stub = Path(mod_dir) / DISPATCH_TAGS_FILE
    stub.parent.mkdir(parents=True, exist_ok=True)
    stub.write_text(mailbox_dispatch_stub(), encoding="utf-8", newline="\n")
    (Path(mod_dir) / TABLES_FILE).unlink(missing_ok=True)
    return removed


# --- what Track 3 calls ---------------------------------------------------------------------------

#: Baked order name -> the live op that carries it, and how its arguments map.
ORDER_OPS = {
    "steer_research": "research",
    "change_law": "change_law",
    "steer_production": "steer_production",
    "set_front_order": "front_order",
    "queue_construction": "construction",
    "diplomacy_act": "diplomacy",
}


def order_to_op(order: dict) -> tuple[str, dict]:
    """A baked order (``{"name", "arguments"}``) as ``(op name, op args)``, or OpError when no
    live op carries it (deliver() then compiles it into the plan for the next launch)."""
    name = order.get("name")
    args = dict(order.get("arguments") or {})
    op = ORDER_OPS.get(name)
    if op is None:
        raise OpError(f"{name!r} has no live op (live ops: {', '.join(sorted(ORDER_OPS))})")
    if name == "steer_research":
        return op, {"technology": args.get("technology"), "level": args.get("level", "first")}
    if name == "steer_production":
        if args.get("kind") != "equipment":
            raise OpError("steer_production goes live only for kind=equipment")
        return op, {"id": args.get("id"), "level": args.get("level")}
    if name == "queue_construction":
        return op, {"state": args.get("state"), "building": args.get("building"),
                    "count": int(args.get("count", 1))}
    if name == "set_front_order":
        return op, {"state": args.get("state"), "order": args.get("order")}
    if name == "diplomacy_act":
        return op, {"action": args.get("action"), "target": args.get("target")}
    return op, args


def install_live(mod_dir: Path, tags: Sequence[str], channel, *, states=None,
                 modules: Sequence[str] = DOMAIN_MODULES) -> list[Path]:
    """Everything ``--live-channel`` needs in the installed mod: the switch on, the per-country
    op tables compiled through the baked compiler (``channel``: baked.offline_channel or the
    session's console channel), and the number tables. Call under baked._INSTALL_LOCK."""
    from .modgen import write_live_config

    tables = Tables.from_index(channel.index)
    ops = all_ops(baked_body_fn(channel), modules=modules)
    written = install(mod_dir, tags, tables, ops, states=states)
    written.append(write_live_config(mod_dir, True))
    return written


def uninstall_live(mod_dir: Path) -> list[Path]:
    from .modgen import write_live_config

    removed = uninstall(mod_dir)
    write_live_config(mod_dir, False)
    return removed


def load_installed(mod_dir: Path) -> tuple[Tables, dict[str, dict]]:
    """The tables and op table an install wrote (llmb_mb_tables.json)."""
    raw = json.loads((Path(mod_dir) / TABLES_FILE).read_text(encoding="utf-8"))
    ops = raw.pop("ops", {})
    return Tables.from_json(json.dumps(raw)), ops


def encode_installed(op_name: str, args: dict, tables: Tables,
                     op_table_: dict[str, dict]) -> tuple[int, list[int]]:
    """``encode`` from the installed tables alone (no compiler needed at post time)."""
    spec = op_table_.get(op_name)
    if spec is None:
        raise OpError(f"no live op {op_name!r} in this install")
    stub = LiveOp(op_name, tuple(Arg(n, t, 20 if t == "count" else 0) for n, t in spec["args"]),
                  op=spec["op"], repeat=spec.get("repeat"))
    return encode(op_name, args, [stub], tables)
