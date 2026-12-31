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
* 16-26: the #349 kinds: 16 ``steer`` (every steer_* area and kind), 17 ``ai_directive``,
  18 ``ai_posture``, 19 ``clear_directives``, 20 ``region_order``, 21 ``prod_target`` and
  22 ``build_target`` (a ``value`` argument copied into the target variable), 24
  ``province_building``, 25 ``cond`` (one in-game condition check: ok=1 true, ok=2 false) and 26
  ``plan_off`` (switches a launch-plan rule off); 23 and 27 are kept for the focus path;
* 100 and up: ``LIVE_OPS`` exposed by the domain modules (every module of the package that defines
  ``LIVE_OPS``: :func:`domain_modules`), numbered in (module, name) order so a table is stable
  between runs.

Tables are 1-based (0 = "none"); state ids travel as themselves. ``Tables.to_json`` is written
next to the installed mod so the helper and the mod agree on every number.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import re
from collections.abc import Callable, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

_log = logging.getLogger(__name__)

#: Arguments a post can carry (a0..a7).
NARGS = 8
#: The fixed opcodes.
OP_ECHO = 1
OP_NOOP = 2
FIRST_DOMAIN_OP = 100
#: The registry of domain modules: every module of this package that defines ``LIVE_OPS`` at its
#: top level is collected (:func:`domain_modules`), so a new per-domain module adds itself by
#: defining ``LIVE_OPS`` and never edits this file. ``DOMAIN_MODULES`` (module attribute) is the
#: discovered tuple.
_LIVE_OPS_LINE = re.compile(r"^LIVE_OPS\s*(?::[^=\n]*)?=", re.MULTILINE)
_DOMAIN_CACHE: list[tuple[str, ...]] = []


def domain_modules() -> tuple[str, ...]:
    """The modules of this package that define ``LIVE_OPS`` at their top level, sorted by name.

    Found from the source files (no import), so discovery has no side effects; the modules are
    imported only when their ops are collected (:func:`collect_domain_ops`, ImportError tolerant).
    Cached for the process."""
    if not _DOMAIN_CACHE:
        _DOMAIN_CACHE.append(scan_domain_modules(Path(__file__).resolve().parent))
    return _DOMAIN_CACHE[0]


def scan_domain_modules(root: Path) -> tuple[str, ...]:
    """The ``.py`` modules directly in ``root`` with a top-level ``LIVE_OPS =``, sorted."""
    found = []
    for path in sorted(Path(root).glob("*.py")):
        if path.stem.startswith("_") or path.stem == "mb_ops":
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _LIVE_OPS_LINE.search(text):
            found.append(path.stem)
    return tuple(found)


def __getattr__(name: str):
    if name == "DOMAIN_MODULES":
        return domain_modules()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
#: A generated op with more leaves than this is refused (the file would be huge). The front order
#: over every state of 1.20 is 10.8k leaves since #349 added exploit and careful; the shared
#: state-scoped bodies keep each leaf small, and the per-country size budget is tested
#: (test_349_mod_static.OP_FILE_BUDGET).
MAX_LEAVES = 16000
#: The largest argument a post may carry. The cells are int64 at the calibrated scale (100000,
#: memchannel.encode), so the cell itself holds far more; 2,000,000 is a policy limit that keeps
#: every argument inside the game's own fixed-point range (script_concept_documentation.md:190).
MAX_VALUE = 2_000_000

#: Values the ``ok=`` field of the ack line takes.
OK_UNKNOWN = 0     # no such op, or an argument outside its table
OK_RAN = 1         # the body ran: past its own guard (the click marker's branch), if it has one
OK_GUARD = 2       # a guard said no: political power, or the order's own (ran_body)
OK_TABLE = 3       # the game numbers its countries from another table: nothing was done (#1184)

#: An argument no caller gives: encode fills it with the one entry of the installed table
#: ``<op>.table_check``, and the game compares it with its own (diplo_live.live_body, #1184).
CHECK_ARG = "table_check"

STEER_LEVELS_RESEARCH = ("first", "clear")
STEER_LEVELS = ("less", "more", "much_more", "clear")


def _front_orders() -> tuple[str, ...]:
    try:
        from .front_orders import ALL_ORDERS

        return (*ALL_ORDERS, "clear")
    except Exception:  # noqa: BLE001 - the v1 list when the domain module is not importable
        return ("push", "exploit", "attack", "careful", "probe", "hold", "reserve", "invade",
                "withdraw", "thin", "reinforce", "clear")


#: Every front order the plan path compiles (exploit and careful too: #349), and clear.
FRONT_ORDERS = _front_orders()
#: Argument tables whose number is the id itself (no table lookup).
ID_TABLES = ("state", "region", "sea_region", "province")
#: Argument tables that are carried as a number and never branched on: the leaf copies the cell.
VALUE_TABLE = "value"

#: The switch for scope arguments (#456): on by default, ops 13 and 14 read their state from the
#: cell as a scope (``var:llmb_mb_a0 = { ... }``) instead of one leaf per id; ``HOI4_MB_SCOPE_ARGS=0``
#: at install turns it off. Op 24 keeps one leaf per province either way: 1.20 takes no variable
#: for ``province =`` (rehearsal 8, error.log "Malformed token: var:ROOT.llmb_mb_a0"). Rehearsal 8
#: passed ops 13 and 14 live in this form (docs/live-channel.md, "Scope arguments").
SCOPE_ARGS_ENV = "HOI4_MB_SCOPE_ARGS"


def scope_args_on() -> bool:
    """Whether this install writes scope arguments (:data:`SCOPE_ARGS_ENV`): on unless it is 0."""
    return os.environ.get(SCOPE_ARGS_ENV, "").strip() != "0"


#: The install's own check (#1194): ``a0`` is the table number the session's installed tables carry
#: (``tables.id``). Only in a playset with mods; the session asks once per country before its first
#: post (memchannel.Session.post) and posts nothing when the running game answers OK_TABLE.
OP_TABLES = 99
TABLES_ID = "tables.id"
#: The fixed opcodes of #349 (16-27; 23 and 27 stay reserved for the focus path).
OP_STEER, OP_DIRECTIVE, OP_POSTURE, OP_CLEAR_DIRECTIVES = 16, 17, 18, 19
OP_REGION_ORDER, OP_PROD_TARGET, OP_BUILD_TARGET = 20, 21, 22
OP_PROVINCE_BUILDING, OP_COND, OP_PLAN_OFF = 24, 25, 26


class OpError(ValueError):
    """An op or an argument that cannot be encoded."""


@dataclass(frozen=True)
class Arg:
    """One argument: its name in the order's arguments, and the table its number indexes.

    ``table`` names a :class:`Tables` field, or is one of :data:`ID_TABLES` (``state``,
    ``region``, ``sea_region``, ``province``: the id itself), ``"count"`` (a small positive
    integer, 1..``limit``) or ``"value"`` (0..``limit``, not branched on: the leaf reads the cell).
    ``optional``: a missing argument travels as 0, and the tree has a 0 leaf that compiles the
    order without it."""
    name: str
    table: str
    limit: int = 0
    optional: bool = False
    #: Carried in its cell but not branched on: the leaf is compiled with the first value the
    #: compiler accepts there, and the click/order marker prints the cell (``[?llmb_mb_aN]``).
    #: For an argument the body does not depend on beyond a check the harness makes before
    #: posting (air_mission's mission: the region's weight is the lever, #349).
    carry: bool = False
    #: An id (state or province) the leaf reads from its cell as a scope or a value, with the
    #: switch on (:func:`scope_args_on`): one leaf for every id instead of one per id, when every
    #: id's compiled body is the same but for the id (:func:`scope_tree`). Encoded against its id
    #: table as before, so the harness still refuses an id outside the live table.
    scope: bool = False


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
    #: The body sets ``llmb_mb_ok`` itself (the cond op's answer): not wrapped by ran_body.
    raw: bool = False
    #: The order kinds this op is the live route for (live_routes derives its Live entries from
    #: these). ``None``: ``(order,)`` when the op names an order, else none (:func:`route_kinds`).
    routes: tuple[str, ...] | None = None
    #: For an op whose carried arguments pick a branch outside the op file (a scripted effect, an
    #: ai_strategy block): ``branches(index, tag) -> (cells, {values of those cells, ...})``, every
    #: post that finds one. The install writes them beside the tables and :func:`encode` refuses
    #: any other: the leaf's ok=1 says the call ran, not that it found anything (#1191).
    branches: Callable | None = None


#: The ops whose carried arguments cannot miss, so they declare no ``LiveOp.branches`` (#1191). Any
#: other op that carries an argument without declaring its branches is left out of the install
#: (:func:`unguarded`): its post would be acknowledged whatever its number met.
ANSWERS_ITSELF = {
    "prod_target": "the number is the amount; the family is branched on",
    "build_target": "the number is the amount; the building is branched on",
    "air_navy.an_air_mission": "the region is branched on; the mission is checked before the post",
    "owner_sweep.owner_sweep": "the number is a token the answer repeats",
    "peace.aims": "states and countries come from the playset's own lists (peace.live_args)",
    "projects_raids.prefer_special_project": "the pick effect sets the answer itself",
    "steer_patch.want": "the dispatch sets the answer itself",
    "steer_patch.want_pick": "the dispatch sets the answer itself",
    "steer_patch.want_rows": "the dispatch sets the answer itself",
    "templatecmd.template_charge": "the body sets the answer itself: paid, or too little",
    "surface_ops.surface": "the press tree sets the answer itself",
    "world_sight.states": "a read: the answer lists what it found",
}


def carries(op: LiveOp) -> bool:
    """Whether a number of ``op``'s post is not branched on in the op file."""
    return any(a.carry or (a.table == VALUE_TABLE and a.name != CHECK_ARG) for a in op.args_schema)


def unguarded(op: LiveOp) -> bool:
    """An op that could acknowledge a post that did nothing (#1191). diplo_live's own body finds
    its country in the game and leaves ok=2 when none has the number."""
    return (carries(op) and op.branches is None and op.name not in ANSWERS_ITSELF
            and not op.name.startswith("diplo_live."))


def route_kinds(op: LiveOp) -> tuple[str, ...]:
    """The order kinds ``op`` carries live (``LiveOp.routes``, else its ``order``)."""
    if op.routes is not None:
        return tuple(op.routes)
    return (op.order,) if op.order else ()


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
    regions: tuple[int, ...] = ()
    sea_regions: tuple[int, ...] = ()
    provinces: tuple[int, ...] = ()
    extra: dict[str, tuple[str, ...]] = field(default_factory=dict)
    #: op name -> ``(cells, values)``: LiveOp.branches as the install wrote them
    #: (:func:`branches_file`), not part of the number tables' own file.
    branches: dict[str, tuple[tuple[int, ...], frozenset]] = field(default_factory=dict)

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
            regions=tuple(sorted(_regions(index)[0])),
            sea_regions=tuple(sorted(_regions(index)[1])),
        )

    def ids(self, table: str) -> tuple[int, ...]:
        """The ids an id table (:data:`ID_TABLES`) has in this playset (empty: not known)."""
        return {"state": self.states, "region": self.regions, "sea_region": self.sea_regions,
                "province": self.provinces}[table]

    def table(self, name: str) -> Sequence:
        if name in self.extra:
            return self.extra[name]
        value = getattr(self, name, None)
        if value is None or name == "extra":
            raise OpError(f"no table {name!r}")
        return value

    def number(self, table: str, value) -> int:
        """The number ``value`` travels as in ``table`` (1-based; states as their id)."""
        if table in ID_TABLES:
            what = table.replace("_", " ")
            try:
                ident = int(value)
            except (TypeError, ValueError):
                raise OpError(f"{value!r} is not a {what} id") from None
            pool = self.ids(table)
            if pool and ident not in pool:
                why = (f": {NOT_LIVE_PROVINCE} (the live table holds the provinces of the "
                       "country, the person's country and the nearest neighbours at launch)"
                       if table == "province" else "")
                raise OpError(f"{what} {ident} is not in the live table{why}")
            return ident
        if table in ("count", VALUE_TABLE):
            try:
                return int(value)
            except (TypeError, ValueError):
                raise OpError(f"{value!r} is not a {'count' if table == 'count' else 'number'}") from None
        items = self.table(table)
        key = str(value).upper() if table == "tags" else str(value)
        for row in self.extra.get(not_live_table(table), ()):
            ident, _, why = str(row).partition("\t")
            if ident in (key, "*"):
                raise OpError(f"{key} is {NOT_LIVE_ITEM}: {why}")
        try:
            return list(items).index(key) + 1
        except ValueError:
            raise OpError(f"{value!r} is not in the {table} table ({len(items)} entries)") from None

    def value(self, table: str, number: int):
        """The inverse of :meth:`number`."""
        if table in (*ID_TABLES, "count", VALUE_TABLE):
            return int(number)
        items = self.table(table)
        if not 1 <= number <= len(items):
            raise OpError(f"{number} is outside the {table} table")
        return items[number - 1]

    def to_json(self) -> str:
        body = {k: list(getattr(self, k)) for k in (
            "tags", "technologies", "laws", "equipment", "buildings", "diplomacy",
            "research_levels", "steer_levels", "front_orders", "states", "regions", "sea_regions",
            "provinces")}
        body["extra"] = {k: list(v) for k, v in sorted(self.extra.items())}
        return json.dumps(body, indent=1, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> Tables:
        raw = json.loads(text)
        raw.pop("playset_stamp", None)      # playset_files.STAMP_KEY: the playset it was built from
        extra = {k: tuple(v) for k, v in (raw.pop("extra", None) or {}).items()}
        return cls(**{k: tuple(v) for k, v in raw.items()}, extra=extra)


def _regions(index) -> tuple[set[int], set[int]]:
    """(every strategic region id, the sea ones) of the playset; empty without its map."""
    try:
        from .air_navy import region_map

        provinces, names, sea = region_map(index)
        every = set(provinces.values()) | set(names)
        return {int(r) for r in every}, {int(r) for r in sea}
    except Exception:  # noqa: BLE001 - no map files: the region ops take any id
        return set(), set()


# --- the fixed order kinds -------------------------------------------------------------------


def _prod_target_body(tag: str, args: dict) -> str:
    from .production import production_variable

    return f"set_variable = {{ {production_variable(args['family'])} = llmb_mb_a1 }}"


def _build_target_body(tag: str, args: dict) -> str:
    from .production import target_variable

    return f"set_variable = {{ {target_variable(args['building'])} = llmb_mb_a1 }}"


def _cond_body(tag: str, args: dict) -> str:
    """op 25: the answer to one condition, in ``llmb_mb_ok`` (1 true, 2 false)."""
    from . import baked, live_rules

    trigger = baked.trigger(live_rules.item_atom(str(args["item"])))
    return (f"if = {{ limit = {{ {trigger} }} set_variable = {{ llmb_mb_ok = {OK_RAN} }} }}\n"
            f"else = {{ set_variable = {{ llmb_mb_ok = {OK_GUARD} }} }}")


def plan_off_flag(version: str) -> str:
    """The flag that switches one version of a launch-plan rule off (baked.compile_plan checks
    it); ``version`` is baked.plan_version, the ``plan_rules`` table's entry."""
    return f"llmb_plan_off_{version}"


def _plan_off_body(tag: str, args: dict) -> str:
    version = str(args["rule"])
    return (f"set_country_flag = {plan_off_flag(version)}\n"
            f'log = "LLMB|v5|plan|tag=[ROOT.GetTag]|rule={version}|off"')


#: The order kinds op 16 (``steer``) carries.
STEER_ROUTES = ("steer_production", "steer_army", "steer_spending", "steer_navy",
                "steer_intelligence", "steer_market")


def _core_ops() -> list[LiveOp]:
    scope = scope_args_on()
    return [
        LiveOp("echo", (), op=OP_ECHO),
        LiveOp("noop", (), op=OP_NOOP),
        LiveOp("research", (Arg("technology", "technologies"), Arg("level", "research_levels")),
               op=10, order="steer_research"),
        LiveOp("change_law", (Arg("law", "laws"),), op=11, order="change_law"),
        # the v1 production steer; op 16 is the route for steer_production now (routes=())
        LiveOp("steer_production", (Arg("id", "equipment"), Arg("level", "steer_levels")),
               op=12, order="steer_production", routes=()),
        LiveOp("front_order", (Arg("state", "state", scope=scope), Arg("order", "front_orders")),
               op=13, order="set_front_order"),
        LiveOp("construction", (Arg("state", "state", scope=scope), Arg("building", "buildings"),
                                Arg("count", "count", limit=20)),
               op=14, order="queue_construction", repeat="count"),
        LiveOp("diplomacy", (Arg("action", "diplomacy"), Arg("target", "tags")),
               op=15, order="diplomacy_act"),
        # #349
        # every steer area with an order kind (the air area's importance blocks are
        # air_mission's, #412); steer_navy's dominance is region-sourced, which steer.pairs
        # leaves out: refused per order (live_routes.route_order)
        LiveOp("steer", (Arg("pair", "steer.pairs"), Arg("level", "steer_levels")),
               op=OP_STEER, order="steer", routes=STEER_ROUTES),
        LiveOp("ai_directive", (Arg("directive", "ai.directives"), Arg("target", "ai.targets")),
               op=OP_DIRECTIVE, order="set_ai_directive"),
        LiveOp("ai_posture", (Arg("posture", "ai.postures"),
                              Arg("theater", "ai.targets", optional=True)),
               op=OP_POSTURE, order="set_ai_posture"),
        LiveOp("clear_directives", (), op=OP_CLEAR_DIRECTIVES, order="clear_ai_directives"),
        LiveOp("region_order", (Arg("region", "region"), Arg("order", "region.orders")),
               op=OP_REGION_ORDER, order="set_region_order"),
        LiveOp("prod_target", (Arg("family", "prod.families"), Arg("factories", VALUE_TABLE, 300)),
               _prod_target_body, op=OP_PROD_TARGET, order="production_target"),
        LiveOp("build_target", (Arg("building", "build.buildings"), Arg("count", VALUE_TABLE, 2000)),
               _build_target_body, op=OP_BUILD_TARGET, order="construction_target"),
        # one leaf per province with the switch on too: the game takes no variable for
        # ``province =`` (#456, rehearsal 8)
        LiveOp("province_building", (Arg("province", "province"),
                                     Arg("building", "province.buildings"),
                                     Arg("count", "count", limit=10)),
               op=OP_PROVINCE_BUILDING, order="queue_province_building", repeat="count"),
        LiveOp("cond", (Arg("item", "cond.items"),), _cond_body, op=OP_COND, raw=True),
        LiveOp("plan_off", (Arg("rule", "plan_rules"),), _plan_off_body, op=OP_PLAN_OFF),
    ]


def steer_pair(area: str, kind: str, ident: str | None) -> str:
    """The ``steer.pairs`` entry of one steer: ``<area>.<kind>:<id>``, ``-`` for no id."""
    return f"{area}.{kind}:{ident or '-'}"


def split_pair(pair: str) -> tuple[str, str, str | None]:
    head, _, ident = str(pair).partition(":")
    area, _, kind = head.partition(".")
    return area, kind, (None if ident in ("", "-") else ident)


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
    if op.order == "queue_province_building":
        return {"province": int(args["province"]), "building": args["building"], "count": 1}
    if op.order == "set_region_order":
        return {"region": str(args["region"]), "order": args["order"]}
    return dict(args)


def _order_of(op: LiveOp, args: dict) -> dict:
    """The baked order one leaf of a core op compiles."""
    if op.order == "steer":
        area, kind, ident = split_pair(args["pair"])
        arguments = {"kind": kind, "level": args["level"]}
        if ident is not None:
            arguments["id"] = ident
        return {"name": f"steer_{area}", "arguments": arguments}
    return {"name": op.order, "arguments": _order_args(op, args)}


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


#: One ``add_building_construction = { ... }`` block (its fields hold no braces).
_CONSTRUCTION = re.compile(r"add_building_construction = \{[^{}]*\}")


def _mark_construction(body: str, args: dict) -> str:
    """Op 14's body with a click marker right after each ``add_building_construction``, inside
    the state's scope and the slot guard the compiler wrote (#456): ran_body then acks ok=1 only
    when a level was queued, ok=2 when the guard said no. The console channel's own body has no
    marker (its check is the save's queue), so the op adds it, with the switch on only
    (:func:`core_ops`). A body with a marker of its own, or with no such block, is returned as
    it is."""
    if CLICK_MARKER.search(body):
        return body
    nonce = f"o14s{int(args.get('state') or 0)}"
    return _CONSTRUCTION.sub(lambda m: f'{m.group(0)} log = "LLMB|v5|click|{nonce}"', body)


def core_ops(body_fn: Callable[[str, dict], tuple[str, float]] | None = None) -> list[LiveOp]:
    """The fixed ops, with leaf bodies from ``body_fn`` (see :func:`baked_body_fn`)."""
    out = []
    # op 14's marker only in the scope form: a marked body is not shared as a scripted effect
    # (_factor), and the per-state tree grew by 2.4 MB with it (SOV 11.76 -> 14.04 MB, #456)
    mark = scope_args_on()
    for op in _core_ops():
        if op.order and op.effect_body is None and body_fn is not None:
            def effect(tag, args, _op=op):
                body = body_fn(tag, _order_of(_op, args))[0]
                return _mark_construction(body, args) if mark and _op.op == 14 else body

            def cost(tag, args, _op=op):
                return body_fn(tag, _order_of(_op, args))[1]

            op = replace(op, effect_body=effect, cost=cost)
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
    required = set(schema.get("required") or ()) if isinstance(schema, dict) else set()
    # A bare property map has no "required": every argument is then required, as before.
    has_required = isinstance(schema, dict) and "required" in schema
    for name, spec in (props or {}).items():
        spec = spec if isinstance(spec, dict) else {}
        kind = spec.get("type")
        kinds_ = set(kind) if isinstance(kind, list) else {kind}
        optional = has_required and name not in required
        if kind == "string" and spec.get("enum"):
            table = f"{op_name}.{name}"
            args.append(Arg(name, table, optional=optional,
                            carry=name in CARRIED.get(op_name, ())))
            tables.append((table, tuple(str(v) for v in spec["enum"])))
        elif kind == "integer" and name == CHECK_ARG:
            args.append(Arg(name, VALUE_TABLE, MAX_VALUE))
        elif kind == "integer" and name == "state":
            args.append(Arg(name, "state", optional=optional))
        elif name == "region" and "integer" in kinds_:
            # A strategic region travels as its id, like a state (#349); names are resolved to
            # ids before encoding (normalise_order).
            table = "sea_region" if op_name in SEA_REGION_OPS else "region"
            args.append(Arg(name, table, optional=optional))
        elif kind == "boolean":
            table = f"{op_name}.{name}"
            args.append(Arg(name, table, optional=optional))
            tables.append((table, ("no", "yes")))
        elif kind == "integer" and isinstance(spec.get("maximum"), int) and 1 <= spec["maximum"] <= 20:
            args.append(Arg(name, "count", spec["maximum"], optional=optional))
        else:
            raise OpError(f"{op_name}: argument {name!r} ({kind or 'untyped'}"
                          f"{', no enum' if kind == 'string' else ''}) has no finite table")
    if len(args) > NARGS:
        raise OpError(f"{op_name} takes more than {NARGS} arguments")
    return tuple(args), tuple(tables)


#: Domain op arguments carried, not branched on (Arg.carry): air_mission's body is the region's
#: weight; the mission is checked against the region by the harness (the tool's compile) before
#: the post. Branching on it made the op 5.3 MB a country.
CARRIED = {"air_navy.an_air_mission": ("mission",)}
#: Domain ops whose region is a sea region (air_navy._region_id(sea_only=True)).
SEA_REGION_OPS = frozenset({"air_navy.an_naval_invasion_priority", "air_navy.an_coast_defense",
                            "air_navy.an_navy_reflex"})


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


def collect_domain_ops(modules: Sequence[str] | None = None) -> list[LiveOp]:
    """LIVE_OPS from the domain modules, numbered 100+ in (module, name) order.

    A module that is missing, fails to import, or has no LIVE_OPS adds nothing. An entry that is
    not LiveOp-shaped is skipped with a warning, never crashes the generator."""
    found: list[tuple[str, object]] = []
    for name in (domain_modules() if modules is None else modules):
        try:
            module = importlib.import_module(f"{__package__}.{name}")
        except Exception as exc:  # noqa: BLE001 - a domain module is optional here
            _log.info("mb_ops: %s not importable (%s)", name, exc)
            continue
        live_ops = getattr(module, "LIVE_OPS", None)
        if live_ops is None:
            # The scan saw a top-level LIVE_OPS, so the module is still importing (an import
            # cycle reached here first): its ops would be missing from this install silently.
            _log.warning("mb_ops: %s has no LIVE_OPS yet (still importing?): its ops are left out", name)
        for item in live_ops or ():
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
        routes = getattr(item, "routes", None)
        # The tables the op brings itself (LiveOp.tables: an op whose schema is a tuple of Args
        # names them), after those its enum schema makes; a name in both takes the op's (#459).
        brought = tuple((str(n), (v,) if isinstance(v, str) else tuple(v))
                        for n, v in (getattr(item, "tables", None) or ()))
        own_tables = tuple(t for t in own_tables if t[0] not in {n for n, _v in brought}) + brought
        out.append(LiveOp(name, schema, item.effect_body, next_op,
                          getattr(item, "repeat", None), getattr(item, "order", ""),
                          getattr(item, "cost", None), own_tables,
                          routes=None if routes is None else tuple(routes),
                          branches=getattr(item, "branches", None)))
        next_op += 1
    return out


def all_ops(body_fn=None, modules: Sequence[str] | None = None) -> list[LiveOp]:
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
                      "args": [[a.name, a.table, a.limit, a.optional] for a in op.args_schema],
                      "repeat": op.repeat} for op in ops}


# --- encoding a post -------------------------------------------------------------------------


def _empty(value) -> bool:
    return value is None or value == ""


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
        if any(a.name == CHECK_ARG for a in op.args_schema):
            args = {**args, CHECK_ARG: tables.table(f"{op_name}.{CHECK_ARG}")[0]}
        for i, arg in enumerate(op.args_schema):
            if _empty(args.get(arg.name)):
                if arg.optional:
                    continue            # 0: the leaf without this argument
                raise OpError(f"{op_name}: missing argument {arg.name!r}")
            value = args[arg.name]
            if isinstance(value, bool):
                value = "yes" if value else "no"
            numbers[i] = tables.number(arg.table, value)
            if arg.table == "count" and not 1 <= numbers[i] <= (arg.limit or 1):
                raise OpError(f"{op_name}: {arg.name} must be 1..{arg.limit or 1}")
            if arg.table == VALUE_TABLE and not 0 <= numbers[i] <= (arg.limit or MAX_VALUE):
                raise OpError(f"{op_name}: {arg.name} must be 0..{arg.limit or MAX_VALUE}")
    if any(abs(n) > MAX_VALUE for n in numbers):
        raise OpError(f"{op_name}: an argument is outside +-{MAX_VALUE}")
    if op_name in tables.branches:
        cells, values = tables.branches[op_name]
        if tuple(numbers[c] for c in cells) not in values:
            raise OpError(_no_branch(op, args, numbers, cells, values))
    return op.op, numbers


def _no_branch(op: LiveOp, args: dict, numbers, cells, values) -> str:
    """Why a post would find nothing in the installed mod (:attr:`LiveOp.branches`)."""
    for at, cell in enumerate(cells):
        arg = op.args_schema[cell]
        if arg.table == "ai.targets" and not numbers[cell]:
            return (f"{op.order or op.name} without a target is {NOT_LIVE_ITEM}: it would be aimed at "
                    "your own country; name another")
        if arg.table == "ai.targets" and not any(v[at] == numbers[cell] for v in values):
            return (f"{op.order or op.name} against {args[arg.name]} is {NOT_LIVE_ITEM}: {NO_LAND} "
                    "(or it is your own country)")
    given = ", ".join(f"{op.args_schema[c].name} {args.get(op.args_schema[c].name) or 'none'}"
                      for c in cells)
    return (f"{op.order or op.name} with {given} is {NOT_LIVE_ITEM}: the game's own files rule it "
            "out for your country, so the installed mod has nothing it could switch on")


# --- the dispatch ----------------------------------------------------------------------------


def _check(var: str, op: str, value: int) -> str:
    return f"check_variable = {{ {var} {op} {value} }}"


def tree(var: str, leaves: Sequence[tuple[int, str]], indent: str = "") -> list[str]:
    """A balanced if/else tree over the integer values of ``var``: ``leaves`` sorted by value.
    About log2(n) comparisons per post instead of n.

    No indentation: the game's parser reads braces, not whitespace, and the leading tabs of a
    tree 12 levels deep were 2.1 MB of GER's 12 MB op file (#438). ``indent`` is kept for a
    caller that wants it on the tree's own lines; leaf rows are written without leading
    whitespace."""
    leaves = sorted(leaves, key=lambda pair: pair[0])
    if not leaves:
        return []
    if len(leaves) <= 4:
        out = []
        for i, (value, body) in enumerate(leaves):
            word = "if" if i == 0 else "else_if"
            out.append(f"{indent}{word} = {{ limit = {{ {_check(var, '=', value)} }}")
            out += [row.lstrip() for row in body.splitlines() if row.strip()]
            out.append(f"{indent}}}")
        return out
    mid = len(leaves) // 2
    pivot = leaves[mid][0]
    return [f"{indent}if = {{ limit = {{ {_check(var, '<', pivot)} }}",
            *tree(var, leaves[:mid], indent),
            f"{indent}}}",
            f"{indent}else = {{",
            *tree(var, leaves[mid:], indent),
            f"{indent}}}"]


#: A compiled body that is ``<state or province id> = { <inner> }`` plus an optional click marker:
#: the inner part is the same for every state (the order and the country), so it is written once
#: as a scripted effect of its own (``llm_bridge_mb_sub_<TAG>``) and the leaf calls it.
_SCOPED = re.compile(r'^(?P<id>\d+) = \{ (?P<inner>.*) \}'
                     r'(?P<tail>( log = "LLMB\|v5\|click\|[A-Za-z0-9]+")?)$', re.S)
#: Inner parts shorter than this stay inline (a call is not much shorter).
SUB_MIN_CHARS = 60


def sub_name(tag: str, number: int) -> str:
    return f"llm_bridge_mb_s_{tag.upper()}_{number}"


def _factor(tag: str, body: str, subs: dict[str, str] | None) -> str:
    if subs is None:
        return body
    found = _SCOPED.match(body.strip())
    if not found or len(found.group("inner")) < SUB_MIN_CHARS or CLICK_MARKER.search(found.group("inner")):
        return body
    inner = found.group("inner")
    name = subs.get(inner)
    if name is None:
        name = subs[inner] = sub_name(tag, len(subs) + 1)
    return f"{found.group('id')} = {{ {name} = yes }}{found.group('tail')}"


def _leaf(op: LiveOp, tag: str, args: dict, subs: dict[str, str] | None = None) -> str | None:
    """One leaf: the body, guarded by its political power, setting llmb_mb_ok. None when the
    compiler refuses that combination: no branch is written, so the post logs ok=0 (the
    dispatch sets it before branching) and the file stays small."""
    try:
        body = op.effect_body(tag, args) if op.effect_body else ""
        cost = float(op.cost(tag, args)) if op.cost else 0.0
    except (ValueError, KeyError, TypeError):   # a domain body may refuse any of these ways
        return None
    if op.raw:
        return body
    body = _factor(tag, body, subs)
    if op.repeat:
        body = (f"for_loop_effect = {{ end = llmb_mb_a{_arg_slot(op, op.repeat)} "
                f"value = llmb_mb_i\n{body}\n}}")
    ran = ran_body(body, tag)
    if cost > 0:
        # has_political_power: triggers_documentation.md:4583
        return (f"if = {{ limit = {{ has_political_power > {cost:g} }}\n{ran}\n}}\n"
                f"else = {{ set_variable = {{ llmb_mb_ok = {OK_GUARD} }} }}")
    return ran


#: The baked compiler's "the order was given" marker (baked._MARKER, baked_effects._marker):
#: logged inside the order's own guard (law allowed, free slot, not yet guaranteed, ...).
CLICK_MARKER = re.compile(r'log = "LLMB\|v5\|click\|[A-Za-z0-9]+"')


#: Keys whose block keeps the scope it is in; any other ``key = {`` around a marker (a state or
#: province id, every_owned_state, a tag) moves the scope away from the country.
_SAME_SCOPE = frozenset({"if", "else", "else_if", "hidden_effect", "for_loop_effect",
                         "while_loop_effect"})
_BRACES = re.compile(r"([^\s{}=]+)\s*=\s*\{|\{|\}")


def _scope_moved(body: str, end: int) -> bool:
    """Whether position ``end`` of ``body`` sits inside a block that changes the scope."""
    stack: list[str] = []
    for m in _BRACES.finditer(body, 0, end):
        if m.group(0) == "}":
            if stack:
                stack.pop()
        else:
            stack.append(m.group(1) or "")
    return any(key not in _SAME_SCOPE for key in stack)


def ran_body(body: str, tag: str | None = None) -> str:
    """``body`` with ``llmb_mb_ok`` set to OK_RAN where the order is known to have been given.

    A baked body carries its own guard and logs its click marker inside it: ok is OK_GUARD
    until the marker's branch runs, and OK_RAN is set right before each marker, so an order
    the game refuses (law not allowed, no free slot, already guaranteed) acks ok=2, not ok=1.
    A body without a marker has no guard the helper can see: ok=1 means it ran.

    A marker inside another scope (``56 = { ... log = click }``, the province building's state)
    sets the country's cell through ``<tag> = { ... }``: a bare set_variable there would set a
    variable of the state, and the country's cell would stay at OK_GUARD (#349 review)."""
    if not CLICK_MARKER.search(body):
        return f"set_variable = {{ llmb_mb_ok = {OK_RAN} }}\n{body}"

    def mark(m: re.Match) -> str:
        ok = f"set_variable = {{ llmb_mb_ok = {OK_RAN} }}"
        if tag and _scope_moved(body, m.start()):
            ok = f"{tag.upper()} = {{ {ok} }}"
        return f"{ok} {m.group(0)}"

    marked = CLICK_MARKER.sub(mark, body)
    return f"set_variable = {{ llmb_mb_ok = {OK_GUARD} }}\n{marked}"


def _carried_leaf(op: LiveOp, tag: str, tables: Tables, args: dict, carried, subs) -> str | None:
    """A leaf for the carried arguments' first accepted values, the marker reading the cells."""
    import itertools

    pools = [[(i, a, v) for v in tables.table(a.table)] for i, a in carried]
    for combo in itertools.product(*pools):
        trial = {**args, **{a.name: v for _i, a, v in combo}}
        got = _leaf(op, tag, trial, subs)
        if got:
            for i, a, v in combo:
                got = got.replace(f"|{a.name}={v}", f"|{a.name}=[?llmb_mb_a{i}]")
            return got
    return None


def _arg_slot(op: LiveOp, name: str) -> int:
    for i, arg in enumerate(op.args_schema):
        if arg.name == name:
            return i
    raise OpError(f"{op.name}: no argument {name!r}")


def op_tree(op: LiveOp, tag: str, tables: Tables, *, states: Sequence[int] | None = None,
            max_leaves: int = MAX_LEAVES, domains: dict | None = None,
            subs: dict[str, str] | None = None,
            grid: dict[tuple[int, ...], str | None] | None = None) -> list[str]:
    """The script for one op in ``tag``'s scope: nested trees over its branching arguments.

    ``domains``: ids an id table gets leaves for (``{"province": [...]}``), instead of the
    table's own; ``states`` is ``domains["state"]``. ``subs``: when given, a state-scoped body is
    written once as a scripted effect (collected here: inner text -> effect name) and called.
    ``grid``: when given, filled with every leaf built, keyed by the branching arguments' numbers
    in slot order (None where the compiler refused): what a post with those numbers must run
    (the equivalence test walks the dispatch against it)."""
    branch = [(i, a) for i, a in enumerate(op.args_schema)
              if a.name != op.repeat and a.table != VALUE_TABLE and not a.carry]
    carried = [(i, a) for i, a in enumerate(op.args_schema) if a.carry]
    given = dict(domains or {})
    if states is not None:
        given["state"] = states
    values = []
    for _, arg in branch:
        if arg.table in ID_TABLES:
            pool = list(given[arg.table] if given.get(arg.table) is not None else tables.ids(arg.table))
        elif arg.table == "count":
            pool = list(range(1, (arg.limit or 1) + 1))
        else:
            pool = list(range(1, len(tables.table(arg.table)) + 1))
        values.append(([0] if arg.optional else []) + pool)
    size = 1
    for d in values:
        size *= max(len(d), 1)
    # The product counts combinations the compiler refuses too (a sea mission over land): the
    # real leaves are counted as they are built, against the same budget.
    if size > 4 * max_leaves:
        raise OpError(f"{op.name}: {size} leaves is more than {max_leaves}")
    made = [0]
    #: every leaf built, by its branch arguments' numbers (None: the compiler refused it)
    grid = {} if grid is None else grid
    path: list[int] = []

    def build(level: int, chosen: dict) -> str | None:
        if level == len(branch):
            args = dict(chosen)
            if op.repeat:
                args[op.repeat] = 1
            got = _carried_leaf(op, tag, tables, args, carried, subs) if carried \
                else _leaf(op, tag, args, subs)
            if got:
                made[0] += 1
                if made[0] > max_leaves:
                    raise OpError(f"{op.name}: more than {max_leaves} leaves")
            grid[tuple(path)] = got
            return got
        i, arg = branch[level]
        leaves = []
        for number in values[level]:
            if number == 0 and arg.optional:
                chosen.pop(arg.name, None)
            else:
                chosen[arg.name] = tables.value(arg.table, number)
            path.append(number)
            got = build(level + 1, chosen)
            path.pop()
            if got:
                leaves.append((number, got))
        chosen.pop(arg.name, None)
        return "\n".join(tree(f"llmb_mb_a{i}", leaves, "")) if leaves else None

    nested = (build(0, {}) or "").splitlines()
    scoped_args = [(k, a) for k, (_i, a) in enumerate(branch) if a.scope]
    # the scope form runs for any id encode accepts: only when the leaves cover the whole table
    whole = all(a.table not in ID_TABLES or not tables.ids(a.table)
                or set(values[k]) >= set(tables.ids(a.table)) for k, a in scoped_args)
    if scoped_args and not whole:
        _log.warning("%s: leaves for part of the %s table only: one leaf per id", op.name,
                     scoped_args[0][1].table)
    elif scoped_args:
        scoped = scope_tree(op, grid, branch)
        if scoped is not None:
            return scoped
        _log.warning("%s: the scope form does not fit (a body differs beyond its id): one leaf "
                     "per id, as without the switch", op.name)
    if len(branch) == 2:
        seq = sequence_tree(grid, (f"llmb_mb_a{branch[0][0]}", f"llmb_mb_a{branch[1][0]}"))
        if seq is not None and len("\n".join(seq)) < len("\n".join(nested)):
            return seq
    return nested


def branch_slots(op: LiveOp) -> tuple[int, ...]:
    """The a-cells of the arguments the dispatch branches on, in order (op_tree's ``grid`` keys)."""
    return tuple(i for i, a in enumerate(op.args_schema)
                 if a.name != op.repeat and a.table != VALUE_TABLE and not a.carry)


#: ``province = <id>``: 1.20 reads only a number there. ``province = var:ROOT.llmb_mb_a0`` was
#: "Malformed token" in error.log, and add_building_construction then said "Province id is
#: required" (rehearsal 8, #456). A leaf with one is never put in the scope form.
_PROVINCE_KEY = re.compile(r"(?<![\w.:])province = ")


def _scoped_leaf(op: LiveOp, leaf: str, ident: int, slot: int) -> str | None:
    """``leaf`` (compiled for ``ident``) with the id read from cell ``slot``: the state scope
    ``<id> = {`` as ``var:llmb_mb_aN = {`` (live on 1.20, rehearsal 8), the click marker's nonce
    replaced by the op and the cell (``click|o13|a0=[?ROOT.llmb_mb_a0]``). None when the id's
    scope is not there, or when the leaf names a province (no variable goes there). Whether the
    id appears anywhere else is decided by comparing the ids' results (:func:`scope_tree`): a
    body that names its id elsewhere differs from the next id's."""
    if _PROVINCE_KEY.search(leaf):
        return None
    var = f"llmb_mb_a{slot}"
    # ROOT: the marker may sit inside the state's scope, where a bare [?llmb_mb_aN] would read
    # the state's own (unset) variable; ROOT is the country the dispatch runs for
    text = CLICK_MARKER.sub(f'log = "LLMB|v5|click|o{op.op}|a{slot}=[?ROOT.{var}]"', leaf)
    text, n = re.subn(rf"(?<![\w.:]){ident} = \{{", f"var:{var} = {{", text)
    return text if n else None


def scope_tree(op: LiveOp, grid: dict[tuple[int, ...], str | None],
               branch: Sequence[tuple[int, Arg]]) -> list[str] | None:
    """The op with its scope argument read from the cell (#456, switch :func:`scope_args_on`):
    a tree over the other arguments whose leaf runs in ``var:llmb_mb_aN``'s scope, guarded by
    ``llmb_mb_aN > 0``. Only when, for every value of the other arguments, every id of the
    domain compiled and the bodies are the same but for the id (``_scoped_leaf``); else None
    and the op keeps one leaf per id. The harness's table check still decides which ids a post
    may carry (encode), so what can be ordered does not change."""
    at = [j for j, (_i, a) in enumerate(branch) if a.scope]
    if len(at) != 1:
        return None
    j = at[0]
    slot = branch[j][0]
    groups: dict[tuple[int, ...], set[str | None]] = {}
    ids: dict[tuple[int, ...], set[int]] = {}
    for key, leaf in grid.items():
        rest = key[:j] + key[j + 1:]
        got = None
        if leaf:
            got = _scoped_leaf(op, leaf, key[j], slot)
            if got is None:
                return None             # compiled, but not in the scope form: keep one leaf per id
        groups.setdefault(rest, set()).add(got)
        ids.setdefault(rest, set()).add(key[j])
    if any(len(v) < 2 for v in ids.values()):
        return None                     # one id cannot show the body does not depend on it
    leaves = {}
    for rest, bodies in groups.items():
        if None in bodies and len(bodies) > 1:
            return None                 # an id refused or different: not one body for every id
        if bodies != {None}:
            if len(bodies) != 1:
                return None
            leaves[rest] = bodies.pop()
    if not leaves:
        return None
    guard = _check(f"llmb_mb_a{slot}", ">", 0)
    others = [i for k, (i, _a) in enumerate(branch) if k != j]

    def nest(level: int, prefix: tuple[int, ...]) -> list[str]:
        if level == len(others):
            return [f"if = {{ limit = {{ {guard} }}", leaves[prefix], "}"]
        values = sorted({k[level] for k in leaves if k[:level] == prefix})
        return tree(f"llmb_mb_a{others[level]}",
                    [(v, "\n".join(nest(level + 1, prefix + (v,)))) for v in values])

    return nest(0, ())


def _balanced(lines: Sequence[str]) -> bool:
    depth = 0
    for line in lines:
        for ch in line:
            depth += 1 if ch == "{" else -1 if ch == "}" else 0
            if depth < 0:
                return False
    return depth == 0


def _common_suffix(bodies: list[list[str]]) -> int:
    n = min(len(b) for b in bodies)
    k = 0
    while k < n and all(b[-1 - k] == bodies[0][-1 - k] for b in bodies):
        k += 1
    return k


def _split(grid: dict[tuple[int, int], list[str]], xs: list[int], ys: list[int],
           key) -> tuple[dict[int, list[str]], dict[int, list[str]]] | None:
    """``body(x, y) == head[x] + tail[y]`` for every x, y, or None. ``key(x, y)`` is the grid key."""
    tails = {}
    for y in ys:
        bodies = [grid[key(x, y)] for x in xs]
        k = _common_suffix(bodies)
        if k == 0:
            return None
        tails[y] = bodies[0][len(bodies[0]) - k:]
    heads = {}
    for x in xs:
        y0 = ys[0]
        body = grid[key(x, y0)]
        heads[x] = body[:len(body) - len(tails[y0])]
        if not heads[x]:
            return None
    for x in xs:
        for y in ys:
            if grid[key(x, y)] != heads[x] + tails[y]:
                return None
    pieces = [*heads.values(), *tails.values()]
    if not all(_balanced(p) and not p[0].lstrip().startswith("else") for p in pieces):
        return None
    return heads, tails


def sequence_tree(grid: dict[tuple[int, int], str | None], names: tuple[str, str]) -> list[str] | None:
    """Two trees in sequence instead of their product, when the leaves allow it (#438): every
    leaf of a two-argument op is ``head(one argument)`` followed by ``tail(the other)``
    (ai_directive: ``llm_bridge_select_<TARGET>``, then ``llm_bridge_raise_<DIRECTIVE>``). The
    first tree runs the head, the second the tail, so a post runs exactly the lines its nested
    leaf held, in the same order: n + m leaves for n * m.

    Only when every combination of the accepted values compiles and each argument's accepted
    values are one run of integers: a guard of two ranges then lets through exactly the posts the
    nested tree had a leaf for (a post's arguments are integers, ``encode``), and any other post
    runs nothing, as before. None when the op does not decompose that way."""
    rows = {k: [r.strip() for r in v.splitlines() if r.strip()] for k, v in grid.items() if v}
    if not rows:
        return None
    firsts = sorted({k[0] for k in rows})
    seconds = sorted({k[1] for k in rows})
    if len(firsts) < 2 or len(seconds) < 2 or len(rows) != len(firsts) * len(seconds):
        return None
    for run in (firsts, seconds):
        if run != list(range(run[0], run[-1] + 1)):
            return None
    # the head may depend on either argument
    for head_on in (1, 0):
        if head_on == 1:
            got = _split(rows, seconds, firsts, lambda x, y: (y, x))
        else:
            got = _split(rows, firsts, seconds, lambda x, y: (x, y))
        if got is None:
            continue
        heads, tails = got
        head_var, tail_var = (names[1], names[0]) if head_on == 1 else names
        guard = " ".join(f"{_check(var, '>', run[0] - 1)} {_check(var, '<', run[-1] + 1)}"
                         for var, run in zip(names, (firsts, seconds), strict=True))
        return [f"if = {{ limit = {{ {guard} }}",
                *tree(head_var, [(x, "\n".join(body)) for x, body in heads.items()]),
                *tree(tail_var, [(y, "\n".join(body)) for y, body in tails.items()]),
                "}"]
    return None


def dispatch_text(tag: str, ops: Iterable[LiveOp], tables: Tables, *,
                  states: Sequence[int] | dict | None = None, domains: dict | None = None,
                  subs: dict[str, str] | None = None,
                  grids: dict[int, tuple[tuple[int, ...], dict]] | None = None,
                  check: tuple[int, int] | None = None) -> str:
    """``llm_bridge_mb_ops_<TAG>``: the generated ops (10 and up) for one country.

    ``domains``: ``{table: ids}`` or ``{table: {tag: ids}}`` for the id tables (op_tree);
    ``subs``: collect the shared state-scoped bodies here (see :func:`sub_text`). ``grids``: when
    given, ``{op: (slots, grid)}``, each op's leaves by its branching arguments (:func:`op_tree`)
    and the a-cells (slots) those arguments travel in. ``check``: :func:`table_ids`' two numbers,
    for a playset with mods: op 99 (:func:`check_leaf`)."""
    tag = tag.upper()
    ops = list(ops)
    tables = with_op_tables(tables, ops)
    if isinstance(states, dict):
        states = states.get(tag)
    own = {}
    for table, ids in (domains or {}).items():
        own[table] = ids.get(tag) if isinstance(ids, dict) else ids
    leaves = [] if check is None else [(OP_TABLES, check_leaf(tag, *check))]
    refused = []
    for op in ops:
        if op.op < 10:
            continue
        try:
            grid: dict = {}
            lines = op_tree(op, tag, tables, states=states, domains=own, subs=subs, grid=grid)
            if grids is not None:
                grids[op.op] = (branch_slots(op), grid)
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
    return "\n".join(head + short_ok(tree("llmb_mb_op", leaves)) + ["}", ""])


def table_ids(tables: Tables, op_table_: dict[str, dict]) -> tuple[int, int]:
    """``(every number a post carries that names a country, the numbers a save keeps)`` as two
    check numbers (diplo_live.check_number). The first covers the op numbers and each table that
    holds countries: tags, targets, steer pairs, condition items and any op's own country list. The
    second only what stays in a save: the espionage arrays (ai.targets and the spy rows) and the
    states a peace aim gives away (tags). The tables a launch's plan changes (rules, provinces) are
    in neither: a new plan does not renumber a country."""
    from .diplo_live import _TAG, check_number

    def rows(*names) -> list[str]:
        return [f"{name}:{'|'.join(map(str, tables.table(name)))}" for name in names
                if name == "tags" or name in tables.extra]

    spy = sorted(k for k in tables.extra if k.startswith("espionage."))
    own = sorted(k for k, v in tables.extra.items()
                 if v and all(_TAG.match(str(t)) for t in v) and k != "ai.targets")
    ops = json.dumps(op_table_, sort_keys=True)
    return (check_number([*rows("tags", "ai.targets", "steer.pairs", "cond.items", *own, *spy), ops]),
            check_number(rows("tags", "ai.targets", *spy)))


#: On the acting country: the numbers its save was written with (:func:`table_ids`' second).
SAVED_VAR = "llmb_mb_saved_table"


def check_leaf(tag: str, number: int, saved: int) -> str:
    """Op 99 (#1194): ok=1 when the session's table number is this file's, else OK_TABLE. A save
    made with another table keeps spy steers and given states by numbers that now name other
    countries: those are dropped, and logged, before anything is posted."""
    from .espionage import LIVE_ARRAYS
    from .peace import GIVE, state_var

    var = state_var(tag)
    drop = " ".join(f"clear_array = {array}" for array in LIVE_ARRAYS.values())
    return (f"if = {{ limit = {{ {_check('llmb_mb_a0', '=', number)} }}\n"
            f"if = {{ limit = {{ has_variable = {SAVED_VAR} NOT = {{ {_check(SAVED_VAR, '=', saved)} "
            f"}} }}\n{drop}\n"
            f"every_state = {{ limit = {{ {_check(var, '>', GIVE)} }} clear_variable = {var} }}\n"
            f'log = "LLMB|v5|tables|tag={tag}|dropped|saved=[?{SAVED_VAR}]|now={saved}"\n}}\n'
            f"set_variable = {{ {SAVED_VAR} = {saved} }}\n"
            f"set_variable = {{ llmb_mb_ok = {OK_RAN} }}\n}}\n"
            f"else = {{ set_variable = {{ llmb_mb_ok = {OK_TABLE} }}\n"
            f'log = "LLMB|v5|tables|tag={tag}|refused|table={number}|posted=[?llmb_mb_a0]"\n}}')


def dropped_notes(lines, tag: str) -> list[str]:
    """What the LLM is told when :func:`check_leaf` dropped a save's old numbers (#1206)."""
    if any(f"LLMB|v5|tables|tag={tag.upper()}|dropped|" in line for line in lines):
        return ["This save was made with another list of countries (the mods changed). The spying "
                "priorities you had set, and any states you had marked to give away in a peace, were "
                "dropped: set them again if you still want them."]
    return []


#: ``set_variable = { llmb_mb_ok = N }`` (N = 1, 2) in a generated op file.
_OK_SET = re.compile(r"set_variable = \{ llmb_mb_ok = ([12]) \}")


def ok_call(ok: int) -> str:
    """The call that sets ``llmb_mb_ok`` to ``ok`` (1 or 2): ``llmb_r1`` / ``llmb_r2``, written
    in the tag dispatch file (modgen.ok_set_effects). Same variable, same scope as the
    set_variable it stands for."""
    from .modgen import OK_SET_EFFECT

    return f"{OK_SET_EFFECT}{int(ok)} = yes"


def short_ok(lines: list[str]) -> list[str]:
    """``lines`` with every ``set_variable = { llmb_mb_ok = 1|2 }`` written as ``llmb_r1|2 = yes``
    (13 bytes for 33, at every leaf: 1.9 MB of GER's 12 MB file before #438)."""
    calls = {"1": ok_call(1), "2": ok_call(2)}
    return [_OK_SET.sub(lambda m: calls[m.group(1)], line) for line in lines]


def sub_text(tag: str, subs: dict[str, str]) -> str:
    """``llm_bridge_mb_sub_<TAG>``: the state-scoped bodies the op leaves call, each written once
    (a front order's flag switch is the same for every state; only the state scope differs)."""
    out = ["# GENERATED by hoi4_harness.mb_ops at install. Do not edit by hand.",
           f"# The shared state-scoped bodies of {tag.upper()}'s live ops (called in the state's scope).",
           ""]
    for inner, name in sorted(subs.items(), key=lambda pair: pair[1]):
        out += [f"{name} = {{", *short_ok([inner]), "}", ""]
    return "\n".join(out)


def dispatch_tags_text(tags: Iterable[str]) -> str:
    """``llm_bridge_mb_dispatch_tags``: hands the op to the country's own table."""
    out = ["# GENERATED by hoi4_harness.mb_ops at install. Do not edit by hand.",
           "# tag: triggers_documentation.md:7727.", "", "llm_bridge_mb_dispatch_tags = {"]
    for i, tag in enumerate(sorted({t.upper() for t in tags})):
        word = "if" if i == 0 else "else_if"
        out.append(f"\t{word} = {{ limit = {{ tag = {tag} }} llm_bridge_mb_ops_{tag} = yes }}")
    from .modgen import ok_set_effects

    return "\n".join(out + ["}", ""] + ok_set_effects())


DISPATCH_TAGS_FILE = "common/scripted_effects/llm_bridge_mb_dispatch_tags.txt"
TABLES_FILE = "llmb_mb_tables.json"
#: The per-tag sizes of the last install (bytes), for the launch-time measurement.
SIZES_FILE = "llmb_mb_sizes.json"


def ops_file(tag: str) -> str:
    return f"common/scripted_effects/llm_bridge_mb_ops_{tag.upper()}.txt"


def sub_file(tag: str) -> str:
    return f"common/scripted_effects/llm_bridge_mb_sub_{tag.upper()}.txt"


def tables_file(tag: str) -> str:
    """The number tables of one country's install (tag-dependent tables: provinces, the focus
    and launch-rule tables)."""
    return f"llmb_mb_tables_{tag.upper()}.json"


def branches_file(tag: str) -> str:
    """The branches of one country's ops (:attr:`LiveOp.branches`), beside its number tables."""
    return f"llmb_mb_branches_{tag.upper()}.json"


def _runs(numbers: Iterable[int]) -> str:
    """``1-160,170``: whole numbers as runs."""
    out: list[list[int]] = []
    for n in sorted(numbers):
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def write_branches(mod_dir: Path, tag: str, index, ops: Iterable[LiveOp]) -> Path:
    """Write every op's branches for ``tag`` (#1191): ``{op: {"cells": [...], "values": {"<all but
    the last cell>": "<runs of the last>"}}}``."""
    body = {}
    for op in ops:
        if op.branches is None:
            continue
        cells, values = op.branches(index, tag.upper())
        groups: dict[str, list[int]] = {}
        for value in values:
            groups.setdefault(" ".join(map(str, value[:-1])), []).append(value[-1])
        body[op.name] = {"cells": list(cells), "values": {k: _runs(v) for k, v in sorted(groups.items())}}
    path = Path(mod_dir) / branches_file(tag)
    path.write_text(json.dumps(body, indent=1, sort_keys=True), encoding="utf-8", newline="\n")
    return path


def load_branches(mod_dir: Path, tag: str) -> dict[str, tuple[tuple[int, ...], frozenset]]:
    """What :func:`write_branches` wrote; empty for an install from before it."""
    try:
        raw = json.loads((Path(mod_dir) / branches_file(tag)).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    out = {}
    for name, item in raw.items():
        values = set()
        for head, runs in item["values"].items():
            first = tuple(map(int, head.split()))
            for run in runs.split(","):
                a, _, b = run.partition("-")
                values |= {(*first, n) for n in range(int(a), int(b or a) + 1)}
        out[name] = (tuple(item["cells"]), frozenset(values))
    return out


def dispatch_files(tags: Sequence[str], tables: Tables | dict, ops: Sequence[LiveOp], *,
                   states: Sequence[int] | dict | None = None, domains: dict | None = None,
                   memo_key: str | None = None, check: bool = False
                   ) -> tuple[dict[str, str], dict[str, Tables], dict[str, dict]]:
    """``(files, tables, op table)`` for :func:`install`, whose arguments these are: each tag's op
    file and shared-body file (rel path -> text, computed or read from the disk cache), the tables
    with the ops' own, and the op table. Nothing is written, so :func:`dispatch_ahead` can call it
    before the install lock is taken (#1264); the install under the lock then finds the files in
    the cache."""
    ops = list(ops)
    table_ops = op_table(ops)
    per_tag = {t.upper(): with_op_tables(tables[t.upper()] if isinstance(tables, dict) else tables, ops)
               for t in tags}
    files: dict[str, str] = {}
    from . import gencache

    for tag in per_tag:
        ids = table_ids(per_tag[tag], table_ops) if check else None

        def one(tag=tag, ids=ids):
            subs: dict[str, str] = {}
            text = dispatch_text(tag, ops, per_tag[tag], states=states, domains=domains, subs=subs,
                                 check=ids)
            return text, sub_text(tag, subs)

        key = memo_key and gencache.digest(memo_key, tag, per_tag[tag].to_json(),
                                           [[op.name, op.op] for op in ops], states, domains, ids)
        files[ops_file(tag)], files[sub_file(tag)] = gencache.memo("mb_dispatch", key, one)
    return files, per_tag, table_ops


def install(mod_dir: Path, tags: Sequence[str], tables: Tables | dict, ops: Sequence[LiveOp], *,
            states: Sequence[int] | dict | None = None, domains: dict | None = None,
            memo_key: str | None = None, check: bool = False) -> list[Path]:
    """Write the per-tag op tables, the tag dispatch and the number tables into ``mod_dir``.

    ``tables``: one Tables for every tag, or ``{tag: Tables}``. ``states``: the state ids the
    state-taking ops (front order, construction) get a leaf for, one list for every tag or
    ``{tag: [ids]}``; None = every state of the playset (the shared bodies keep that small).
    ``memo_key``: what the ops' bodies depend on beyond the tables (install_live: the playset
    and the compiler's switches); given, each country's dispatch is read from the disk cache
    when its tables, states and domains are those of an earlier install (#823). ``check``: write
    op 99 and the number it compares (:func:`table_ids`), for a playset with mods (#1194)."""
    ops = list(ops)
    dispatch, per_tag, table_ops = dispatch_files(tags, tables, ops, states=states, domains=domains,
                                                  memo_key=memo_key, check=check)
    written = []
    files = {DISPATCH_TAGS_FILE: dispatch_tags_text(tags), **dispatch}
    for rel, text in files.items():
        target = Path(mod_dir) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        written.append(target)
    for i, (tag, own) in enumerate(per_tag.items()):
        body = json.loads(own.to_json())
        body["ops"] = table_ops
        if check:
            body["extra"][TABLES_ID] = [str(table_ids(own, table_ops)[0])]
        text = json.dumps(body, indent=1, sort_keys=True)
        for rel in ((TABLES_FILE, tables_file(tag)) if i == 0 else (tables_file(tag),)):
            target = Path(mod_dir) / rel
            target.write_text(text, encoding="utf-8")
            written.append(target)
    sizes_path = Path(mod_dir) / SIZES_FILE
    try:
        sizes = json.loads(sizes_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sizes = {}
    for tag in per_tag:
        sizes[tag] = sum(len(files[rel].encode("utf-8")) for rel in (ops_file(tag), sub_file(tag)))
    sizes_path.write_text(json.dumps(sizes, indent=1, sort_keys=True), encoding="utf-8")
    return written


def uninstall(mod_dir: Path) -> list[Path]:
    """Put the empty tag dispatch back and remove the per-tag tables."""
    from .modgen import mailbox_dispatch_stub

    removed = []
    folder = Path(mod_dir) / "common" / "scripted_effects"
    for pattern in ("llm_bridge_mb_ops_*.txt", "llm_bridge_mb_sub_*.txt"):
        for path in sorted(folder.glob(pattern)):
            path.unlink()
            removed.append(path)
    stub = Path(mod_dir) / DISPATCH_TAGS_FILE
    stub.parent.mkdir(parents=True, exist_ok=True)
    stub.write_text(mailbox_dispatch_stub(), encoding="utf-8", newline="\n")
    (Path(mod_dir) / TABLES_FILE).unlink(missing_ok=True)
    for pattern in ("llmb_mb_tables_*.json", "llmb_mb_branches_*.json"):
        for path in Path(mod_dir).glob(pattern):
            path.unlink()
    return removed


# --- the live tables of one country (#349) ---------------------------------------------------------


def live_tables(index, tag: str, *, target_tags: Sequence[str] | None = None,
                plan: dict | None = None, person: str | None = None,
                first: Sequence[str] = ()) -> tuple[Tables, dict]:
    """``(tables, domains)`` for one country's install: the playset tables plus everything the
    #349 ops index, and the province domain of the province-building op (:func:`province_domain`:
    the country's own provinces, then the person's country and the nearest neighbours').
    ``first``: the person's country (and the other models'), whose war_between pairs op 25 can
    ask before the other majors'."""
    from dataclasses import replace

    from . import live_rules, modgen, steering
    from .actions.catalog import AI_DIRECTIVES, PROVINCE_BUILDINGS

    tag = tag.upper()
    base = Tables.from_index(index)
    every_tag = set(base.tags)
    # #703: every country tag of the playset (modgen.target_tags), as the install's directive
    # files have them; a given list is kept to the playset's tags, sorted
    targets = (tuple(sorted(t for t in target_tags if not every_tag or t in every_tag))
               if target_tags else modgen.target_tags(every_tag))
    known = {"tag": set(targets)}
    try:
        known["archetype"] = set(index.equipment_archetypes())
    except Exception:  # noqa: BLE001
        known["archetype"] = set()
    pairs: list[str] = []
    for area, kinds in steering.AREAS.items():
        for kind, spec in kinds.items():
            if spec.source in ("region", "naval_region"):
                continue            # air_mission and set_region_order carry the region steers
            if spec.source:
                pairs += [steer_pair(area, kind, i) for i in sorted(known.get(spec.source) or ())]
            else:
                pairs += [steer_pair(area, kind, i) for i in (spec.ids or (None,))]
    try:
        from .regions import ORDERS as REGION_ORDERS

        region_orders = (*REGION_ORDERS, "clear")
    except Exception:  # noqa: BLE001
        region_orders = ("clear",)
    from .production import live_buildings, live_families

    families = live_families(index)     # land families, ship hulls, ship/plane roles (#412)

    buildings = tuple(live_buildings(index, plan))     # common/buildings ids, as the bands name them
    from .baked import plan_version

    # the launched version of each rule (op 26 switches that version off, not the id)
    rules = tuple(plan_version(r) for r in (plan or {}).get("rules") or []
                  if isinstance(r, dict) and r.get("id") and r.get("delivered") != "live")
    provinces = province_domain(index, tag, person=person, plan=plan)
    extra = dict(base.extra)
    playset = getattr(index, "playset", None)
    if playset is not None and not getattr(playset, "is_vanilla", True):
        # #1191: a mod's countries without land have no steer blocks: named here, so the order is
        # refused with that reason instead of reaching the game and finding no leaf
        from .diplo_live import table_for

        steer = table_for(index).steer
        extra[not_live_table("steer.pairs")] = tuple(
            f"{pair}\t{split_pair(pair)[2]}: {NO_LAND}" for pair in pairs
            if steering.AREAS[split_pair(pair)[0]][split_pair(pair)[1]].source == "tag"
            and split_pair(pair)[2] not in steer)
    extra.update({
        "steer.pairs": tuple(pairs),
        "ai.directives": tuple(AI_DIRECTIVES),
        "ai.targets": targets,
        "ai.postures": ("defensive", "balanced", "offensive"),
        "region.orders": tuple(region_orders),
        "prod.families": tuple(families),
        "build.buildings": buildings,
        "province.buildings": tuple(PROVINCE_BUILDINGS),
        "cond.items": tuple(live_rules.cond_items(index, tag, targets, first)),
        "plan_rules": rules,
    })
    tables = replace(base, provinces=tuple(sorted(provinces)), extra=extra)
    return tables, {"province": sorted(provinces)}


#: Why a province order cannot go live (Tables.number); Delivery reads it to tell the model the
#: order will not happen during this game, rather than a plan fallback reported as ok (#349).
NOT_LIVE_PROVINCE = "not live, a province gained after launch"
#: An entry the install wrote into a table but could not give a live leaf (surface_ops: a targeted
#: decision whose targets are states, an AI-steered item without its patch). The Delivery says it
#: will not happen while this game runs, not "at the next launch" (play-ai never relaunches).
NOT_LIVE_ITEM = "not live in this game"
#: Why a steer cannot name a country (diplo_live.Table.steer).
NO_LAND = "it holds no land at the start of this playset, so the mod has no steer blocks for it"


def not_live_table(table: str) -> str:
    """The extra table listing ``"<id>\t<why>"`` for the entries of ``table`` that have no live
    leaf (``*`` for all of them)."""
    return f"{table}.not_live"
#: Provinces besides its own that a country's province-building op holds. Each one costs about
#: 2.2 KB of op script (measured on 1.20: POL's 151 added 0.34 MB to GER's 11.17 MB, and GER
#: with POL and its neighbours, 281 more, was 11.80 MB before #438 shrank the op files,
#: against the 12 MB budget of docs/live-channel.md).
EXTRA_PROVINCES = 300


def province_domain(index, tag: str, *, person: str | None = None,
                    plan: dict | None = None) -> set[int]:
    """The provinces op 24 can build in: the states ``tag`` owns in the history files, then whole
    countries while they fit in :data:`EXTRA_PROVINCES`: the person's country (the war a match is
    about: GER's supply hubs in Poland, rehearsal 1), the tags the plan's directives name, then
    the countries that share a strategic region with ``tag``, most shared provinces first (a
    country that does not fit whole is skipped, a smaller one after it may still fit). A province
    of a country left out is refused live and named as gained after launch. Being in the domain
    only lets the order encode: the compiled leaf still builds only ``if is_owned_by = <tag>``,
    so a province occupied but not handed over at a peace is refused by the game (Ack ok=2) and
    Delivery says so instead of promising a relaunch (#349 review)."""
    tag = tag.upper()
    own = _own_provinces(index, tag)
    order: list[str] = []
    if person:
        order.append(person.upper())
    for rule in (plan or {}).get("rules") or []:
        for item in (rule.get("do") or []) if isinstance(rule, dict) else []:
            target = (item.get("arguments") or {}).get("target") if isinstance(item, dict) else None
            if isinstance(target, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2}", target.strip()):
                order.append(target.strip().upper())
    order += _neighbours(index, own, tag)
    out = set(own)
    seen = {tag}
    for other in order:
        if other in seen:
            continue
        seen.add(other)
        more = _own_provinces(index, other) - out
        if more and len(out) - len(own) + len(more) <= EXTRA_PROVINCES:
            out |= more
    return out


def _neighbours(index, own: set[int], tag: str) -> list[str]:
    """The owners of the provinces in the strategic regions ``own`` touches, most first."""
    try:
        from .air_navy import region_map

        prov_region = region_map(index)[0]
    except Exception:  # noqa: BLE001 - no map files: no neighbours
        return []
    regions = {prov_region.get(p) for p in own} - {None}
    if not regions:
        return []
    counts: dict[str, int] = {}
    for state in (getattr(index, "states", None) or {}).values():
        owner = getattr(state, "owner", None)
        if not owner or owner == tag:
            continue
        shared = sum(1 for p in getattr(state, "provinces", ()) if str(p).isdigit()
                     and prov_region.get(int(p)) in regions)
        if shared:
            counts[owner] = counts.get(owner, 0) + shared
    return sorted(counts, key=lambda t: (-counts[t], t))


def _own_provinces(index, tag: str) -> set[int]:
    out: set[int] = set()
    for state in (getattr(index, "states", None) or {}).values():
        owners = {getattr(state, "owner", None)} | {who for _, who in getattr(state, "owner_changes", ())}
        if tag in owners:
            out |= {int(p) for p in getattr(state, "provinces", ()) if str(p).isdigit()}
    return out


# --- what Track 3 calls ---------------------------------------------------------------------------

def order_to_op(order: dict, op_table_: dict[str, dict] | None = None) -> tuple[str, dict]:
    """A baked order (``{"name", "arguments"}``) as ``(op name, op args)``, or OpError when no
    live op carries it. The route table (live_routes) first; otherwise any installed op
    (``op_table_``) whose ``order`` is the order's name, its arguments passed through."""
    from . import live_routes

    name = str(order.get("name"))
    args = dict(order.get("arguments") or {})
    route = live_routes.route(name)
    if isinstance(route, live_routes.Hidden):
        installed = [n for n, spec in (op_table_ or {}).items() if spec.get("order") == name]
        if not installed:
            raise OpError(f"{name!r} has no live route: {route.reason}")
        op = installed[0]
        names = [a[0] for a in op_table_[op].get("args") or []]
        return op, {k: v for k, v in args.items() if k in names}
    op = route.op
    if name == "answer_events" and "s0" in args:
        # several option weights in one post (#929, steer_patch.batch)
        from .steer_patch import ROWS_OP_NAME, ROWS_SLOTS

        return ROWS_OP_NAME, {k: args.get(k, 0) for k in
                              ("kind", "row", *(f"s{i}" for i in range(ROWS_SLOTS)))}
    if name == "steer_research":
        return op, {"technology": args.get("technology"), "level": args.get("level", "first")}
    if name.startswith("steer_") and op == "steer":
        area = name.removeprefix("steer_")
        return op, {"pair": steer_pair(area, str(args.get("kind")), args.get("id")),
                    "level": args.get("level")}
    if name == "queue_construction":
        return op, {"state": args.get("state"), "building": args.get("building"),
                    "count": int(args.get("count", 1))}
    if name == "queue_province_building":
        return op, {"province": args.get("province"), "building": args.get("building"),
                    "count": int(args.get("count", 1))}
    if name == "set_front_order":
        return op, {"state": args.get("state"), "order": args.get("order")}
    if name == "diplomacy_act":
        return op, {"action": args.get("action"), "target": args.get("target")}
    if name == "set_ai_directive":          # weight: the mod's directive blocks have fixed weights
        return op, {"directive": args.get("directive"), "target": args.get("target")}
    if name == "set_ai_posture":
        return op, {"posture": args.get("posture"), "theater": args.get("theater")}
    if name == "clear_ai_directives":
        return op, {}
    if name == "set_region_order":
        return op, {"region": args.get("region"), "order": args.get("order")}
    if name == "production_target":
        return op, {"family": args.get("equipment"),
                    "factories": 0 if args.get("clear") else args.get("factories")}
    if name == "construction_target":
        return op, {"building": args.get("building"),
                    "count": 0 if args.get("clear") else args.get("count")}
    names = [a[0] for a in ((op_table_ or {}).get(op) or {}).get("args") or []]
    return op, ({k: v for k, v in args.items() if k in names} if names else args)


class TablesIndex:
    """The installed number tables standing in for the playset index where a caller has none
    (``python -m hoi4_harness.memchannel order`` starts a Session without one): the state ids and
    the tags ``peace.live_args`` checks an order against. The tags are the whole playset's, sorted,
    as the install numbered them (``Tables.from_index``), which is the order ``peace.tag_numbers``
    gives the installed desires: a country's number is the same either way."""

    def __init__(self, tables: Tables):
        self.tags = set(tables.tags)
        self.states = {str(s): None for s in tables.states}


def normalise_order(order: dict, index, tables: Tables | None = None,
                    tag: str | None = None) -> dict:
    """``order`` with the names a model writes resolved to the ids the live tables hold: a state
    name to its id (the console's resolver, identifiers.resolve_state), a strategic region name
    to its id, a tag in upper case, an equipment id to its family (production_target) or its
    steer category (``infantry``, ``infantry_equipment_1`` -> ``infantry``). Unchanged where
    nothing fits; the encode then names what is wrong. A state name several states
    share raises OpError listing them (#659). ``tables``: the installed tables, which
    stand in for ``index`` where it is None (a peace_aims order is turned into the op's cells
    either way: without, the post failed with "missing argument 'head'", rehearsal 8). ``tag``:
    the ordering country, for an aim that names it itself (peace.live_args, #1191)."""
    from . import steering

    name = str((order or {}).get("name"))
    args = dict((order or {}).get("arguments") or {})
    if name in ("press", "take_decision", "click_gui_button"):
        from .surface_ops import normalise_args

        args = normalise_args(name, args)       # decision_id / gui + button -> item (#428)
    if name == "peace_aims":
        from .peace import live_args

        source = index if index is not None else TablesIndex(tables) if tables is not None else None
        args = live_args(args, source, tag)     # the whole order in the op's eight cells (wave 2d)
    if index is not None:
        if name in ("hire_advisor", "fire_advisor") and args.get("advisor_id"):
            # The picks alert and view name an advisor by its idea token (viktor_schutze); the live
            # table holds character ids (GER_viktor_schutze). V1-B: 10 of GER's 17 hires went
            # into the plan for that, and the alert woke it again each week (#1207).
            character = getattr(index, "advisor_character", None)
            try:
                found = character(str(args["advisor_id"])) if character else None
            except Exception:  # noqa: BLE001
                found = None
            if found:
                args["advisor_id"] = found
        if "state" in args and not str(args["state"]).strip().isdigit():
            resolve = getattr(index, "resolve_state", None)
            found = resolve(str(args["state"])) if resolve else None
            if found is not None:
                args["state"] = str(found.id)
            else:
                from .identifiers import ambiguous_state

                why = ambiguous_state(index, args["state"])
                if why:
                    raise OpError(why)      # a shared name is not "nothing fits" (#659)
        if "region" in args and args["region"] not in (None, "") \
                and not str(args["region"]).strip().isdigit():
            rid = region_id(index, str(args["region"]))
            if rid is not None:
                args["region"] = rid
        if name == "production_target" and args.get("equipment"):
            from .hooks import OrderError
            from .production import target_id

            try:
                args["equipment"] = target_id(str(args["equipment"]), index)[0]
            except OrderError:
                pass                    # the encode names what is wrong
    if "region" in args and str(args.get("region")).strip().isdigit():
        args["region"] = int(str(args["region"]).strip())
    for key in ("target", "theater"):
        if isinstance(args.get(key), str):
            args[key] = args[key].strip().upper()
    if name.startswith("steer_") and args.get("id"):
        area = name.removeprefix("steer_")
        args["id"] = steering.normalise(area, str(args.get("kind")), str(args["id"]))
        spec = steering.spec_for(area, str(args.get("kind")))
        if spec is not None and spec.source == "tag":
            args["id"] = str(args["id"]).strip().upper()
    return {**order, "arguments": args}


def region_id(index, text: str) -> int | None:
    """The strategic region a name means (case-insensitive), or None."""
    try:
        from .air_navy import region_map

        names = region_map(index)[1]
    except Exception:  # noqa: BLE001
        return None
    wanted = text.strip().lower()
    for rid, label in names.items():
        if str(label).strip().lower() == wanted:
            return int(rid)
    return None


def _bind_live(mod_dir: Path, index, *, write: bool = True) -> list[Path]:
    """Make what the op bodies read besides their tables this process's, for ``index``'s playset:
    the prices, the slot table and the directive targets, the diplomacy table, the region index
    and the installed mod's effect files, in the order a live install has always set them.
    ``write`` (the install, under the install lock): the files that hold the slot table, the
    targets and the diplomacy table are written into ``mod_dir`` as well; returns the diplomacy
    files. Without it only the state is set and nothing is written (:func:`bound_as_install`).
    :class:`_Bound` takes and puts back everything that is set here: keep the two together."""
    from . import diplo_live, modgen, playset_text

    playset_text.use(getattr(index, "playset", None))    # the leaves charge this playset's prices (#1160)
    if getattr(index, "playset", None) is not None and getattr(index, "tags", None):
        # the slot table and the directive targets for the playset's country tags (#703), so the
        # ai.targets rows below have their blocks and every harness country has a slot
        if write:
            modgen.write_playset_tags(mod_dir, index.tags)
        else:
            modgen.use_tags_of(index.tags)
    # the countries the diplomacy ops name and their numbers, before all_ops builds them (#1184)
    if write:
        diplo_files = diplo_live.install(mod_dir, index)
    else:
        diplo_live.bind(diplo_live.table_for(index))
        diplo_files = []
    try:
        from .air_navy import bind_index

        bind_index(index)               # the region ops check sea against land (their leaves)
    except Exception:  # noqa: BLE001
        pass
    from .faction_detail import EFFECTS_FILE as FACTION_FILE
    from .faction_detail import bind_mod_dir

    # the leaves call the effects the installed file defines (#1099), not a previous install's
    bind_mod_dir(mod_dir if (Path(mod_dir) / FACTION_FILE).exists() else None)
    from .politics_live import bind_mod_dir as bind_politics

    bind_politics(mod_dir)              # shared_names falls back to the committed file if absent
    return diplo_files


class _Bound:
    """What :func:`_bind_live` sets in this process, as it is now, so that it can be put back
    (:func:`bound_as_install` binds for the length of a compute and leaves the process as it
    found it). One field for each thing set there."""

    def __init__(self):
        from . import air_navy, diplo_live, faction_detail, modgen, playset_text, politics_live

        self.prices = playset_text.current()
        self.slots, self.targets = modgen.slot_table(), modgen._PLAYSET_TAGS[0]
        self.diplo, self.diplo_ops = diplo_live._BOUND[0], diplo_live.LIVE_OPS
        self.regions = air_navy._LIVE_INDEX[0]
        self.faction, self.politics = faction_detail._INSTALLED[0], politics_live._INSTALLED[0]

    def restore(self) -> None:
        from . import air_navy, diplo_live, faction_detail, modgen, playset_text, politics_live

        playset_text._current = self.prices
        modgen.use_slot_tags(self.slots)
        modgen.use_playset_tags(self.targets)
        diplo_live._BOUND[0], diplo_live.LIVE_OPS = self.diplo, self.diplo_ops
        air_navy.bind_index(self.regions)
        faction_detail.bind_mod_dir(self.faction)
        politics_live.bind_mod_dir(self.politics)


@contextmanager
def bound_as_install(mod_dir: Path, index, *, steer: bool = False):
    """For the length of the block this process reads what a live install into ``mod_dir`` makes
    it read (:func:`_bind_live`, without the files), and after it what it read before: the block
    computes what the install computes, before the install lock is taken (#1264), and the install
    that follows finds the process as it would have without the block. ``steer``: steer_patch's
    switch is on in the block, as it is once baked.install_live_for has installed its dispatch,
    which it does before the op files are compiled."""
    from . import steer_patch

    held = _Bound()
    try:
        _bind_live(mod_dir, index, write=False)
        if steer:
            with steer_patch.as_installed(mod_dir):
                yield
        else:
            yield
    finally:
        held.restore()


def _live_parts(channel, tags: Sequence[str], *, modules, plan, target_tags, person, first
                ) -> tuple[dict[str, Tables], dict[str, list[int]], list[LiveOp]]:
    """``(tables, province domains, ops)`` of a live install for ``tags``, once :func:`_bind_live`
    has run: what :func:`install` is given."""
    per_tag, provinces = {}, {}
    for tag in tags:
        per_tag[tag.upper()], domains = live_tables(channel.index, tag, target_tags=target_tags,
                                                     plan=plan, person=person, first=first)
        provinces[tag.upper()] = domains["province"]
    ops = all_ops(baked_body_fn(channel), modules=modules)
    from .live_routes import live_ops_routes

    loose = [op.name for op in ops if unguarded(op)]
    if loose:
        _log.warning("mb_ops: %s left out: a post whose number meets nothing would be acknowledged "
                     "(declare LiveOp.branches)", ", ".join(loose))
        ops = [op for op in ops if op.name not in loose]
    live_ops_routes(ops)        # two ops carrying one order kind fail the install, not a later turn
    return per_tag, provinces, ops


def _checked(index) -> bool:
    """A playset with mods gets op 99 and the number it compares (#1194)."""
    return not getattr(getattr(index, "playset", None), "is_vanilla", True)


def dispatch_ahead(tags: Sequence[str], channel, *, states=None,
                   modules: Sequence[str] | None = None, plan: dict | None = None,
                   target_tags: Sequence[str] | None = None, person: str | None = None,
                   first: Sequence[str] = ()) -> bool:
    """Compute the op files :func:`install_live` is about to write for ``tags`` and leave them in
    the disk cache, where the install finds them (#1264). Call inside :func:`bound_as_install`:
    the files are kept under what the op bodies read when they are compiled, so a block that set
    something else than the install will have (steer_patch's switch, say, when its install then
    fails) keeps them under another key, and the install computes its own as before. Nothing is
    written into the mod. False when nothing can be kept (the cache off, a playset without a
    key): the install would only compute everything a second time."""
    from . import gencache

    index = channel.index
    if not gencache.enabled():
        return False
    key = _dispatch_key(index, modules)
    if key is None:
        return False
    per_tag, provinces, ops = _live_parts(channel, tags, modules=modules, plan=plan,
                                          target_tags=target_tags, person=person, first=first)
    dispatch_files(tags, per_tag, ops, states=states, domains={"province": provinces},
                   memo_key=key, check=_checked(index))
    return True


def install_live(mod_dir: Path, tags: Sequence[str], channel, *, states=None,
                 modules: Sequence[str] | None = None, plan: dict | None = None,
                 target_tags: Sequence[str] | None = None, person: str | None = None,
                 first: Sequence[str] = ()) -> list[Path]:
    """Everything ``--live-channel`` needs in the installed mod: the switch on, the per-country
    op tables compiled through the baked compiler (``channel``: baked.offline_channel or the
    session's console channel), and the number tables. Call under baked._INSTALL_LOCK."""
    from .modgen import write_live_config

    index = channel.index
    diplo_files = _bind_live(mod_dir, index)
    per_tag, provinces, ops = _live_parts(channel, tags, modules=modules, plan=plan,
                                          target_tags=target_tags, person=person, first=first)
    written = install(mod_dir, tags, per_tag, ops, states=states, domains={"province": provinces},
                      memo_key=_dispatch_key(index, modules), check=_checked(index))
    written += [write_branches(mod_dir, tag, index, ops) for tag in tags]
    if any(op.name == "surface_ops.surface" for op in ops):
        # The op's leaf calls llmb_sf_press_<TAG>: the press tree (or a stub) is written with the
        # op file, never one without the other (an undefined scripted effect is a load error).
        from .surface_ops import install_or_stub

        written += install_or_stub(mod_dir, channel.index, tags)
    _stamp_tables(mod_dir, tags, channel.index, written)
    written += diplo_files
    written.append(write_live_config(mod_dir, True))
    return written


def _dispatch_key(index, modules) -> str | None:
    """What the op bodies compiled through the baked compiler read besides the tables: the
    playset, the domain modules asked for, and the per-process switches a leaf looks at
    (steer_patch's dispatch installed, the production bands' countries). None (no caching) when
    the playset cannot be keyed."""
    from . import gencache

    ps = gencache.playset_key(index)
    if ps is None:
        return None
    try:
        from . import production, steer_patch

        switches = [steer_patch.bound(), sorted(production.LIVE_TAGS)]
    except Exception:  # noqa: BLE001
        return None
    return gencache.digest(ps, None if modules is None else list(modules), switches)


def _stamp_tables(mod_dir: Path, tags: Sequence[str], index, written: Sequence[Path]) -> None:
    """Stamp the number tables (and press rows) this install wrote with the playset they were
    built from (playset_files.STAMP_KEY, wave 3d): a start checks it against the playset the game
    loads. Only files in ``written``: a leftover from another playset must keep its old stamp."""
    playset = getattr(index, "playset", None)
    if playset is None:
        return
    from .playset_files import playset_stamp, stamp_json

    names = {TABLES_FILE} | {n for t in tags
                             for n in (tables_file(t.upper()), f"llmb_surface_{t.upper()}.json")}
    paths = {Path(p) for p in written if Path(p).name in names}
    if not paths:
        return
    try:
        stamp = playset_stamp(playset)
    except Exception as exc:  # noqa: BLE001 - unstamped tables fail the start check, which says so
        _log.warning("mb_ops: playset stamp failed: %s", exc)
        return
    for path in paths:
        stamp_json(path, stamp)


def load_installed(mod_dir: Path, tag: str | None = None) -> tuple[Tables, dict[str, dict]]:
    """The tables and op table an install wrote (``llmb_mb_tables_<TAG>.json`` when ``tag`` has
    one, else llmb_mb_tables.json)."""
    path = Path(mod_dir) / TABLES_FILE
    if tag is not None and (Path(mod_dir) / tables_file(tag)).exists():
        path = Path(mod_dir) / tables_file(tag)
    raw = json.loads(path.read_text(encoding="utf-8"))
    ops = raw.pop("ops", {})
    tables = Tables.from_json(json.dumps(raw))
    if tag is not None:
        tables.branches = load_branches(mod_dir, tag)
    return tables, ops


def encode_installed(op_name: str, args: dict, tables: Tables,
                     op_table_: dict[str, dict]) -> tuple[int, list[int]]:
    """``encode`` from the installed tables alone (no compiler needed at post time)."""
    spec = op_table_.get(op_name)
    if spec is None:
        raise OpError(f"no live op {op_name!r} in this install")
    stub = LiveOp(op_name, tuple(_stub_arg(a) for a in spec["args"]),
                  op=spec["op"], repeat=spec.get("repeat"), order=spec.get("order") or "")
    return encode(op_name, args, [stub], tables)


def _stub_arg(row) -> Arg:
    name, table = row[0], row[1]
    limit = row[2] if len(row) > 2 else (20 if table == "count" else 0)
    optional = bool(row[3]) if len(row) > 3 else False
    return Arg(name, table, limit, optional)


#: A dispatch comparison: ``check_variable = { llmb_mb_op < 25 }`` / ``{ llmb_mb_a0 = 3522 }``.
_DISPATCH_CELL = re.compile(r"^llmb_mb_(?:op|a\d)$")
#: A marker's cell reference (``[?ROOT.llmb_mb_a0]`` in the scope form, #456).
_CELL_REF = re.compile(r"\[\?(?:ROOT\.)?(llmb_mb_(?:op|a\d))\]")
_MARKER_TEXT = re.compile(r"^LLMB\|v5\|click\|(.+)$")


def _dispatch_limit(limit) -> list[tuple[str, str, int]] | None:
    """The comparisons of a dispatch node's limit, or None for any other limit (a leaf's guard)."""
    if not isinstance(limit, list) or not limit:
        return None
    out = []
    for key, _op, inner in limit:
        if key != "check_variable" or not isinstance(inner, list) or len(inner) != 1:
            return None
        name, cmp, value = inner[0]
        if not name or not _DISPATCH_CELL.match(name) or not re.fullmatch(r"-?\d+", str(value)):
            return None
        out.append((name, cmp, int(value)))
    return out


def _holds(have: int, cmp: str, want: int) -> bool:
    return {"=": have == want, "<": have < want, ">": have > want, "<=": have <= want,
            ">=": have >= want, "!=": have != want}.get(cmp, False)


def _walk_markers(nodes, cells: dict[str, int], out: list[str]) -> None:
    chain_dispatch = False
    chain_done = False
    for key, _op, value in nodes:
        if key in ("if", "else_if", "else") and isinstance(value, list):
            if key == "if":
                chain_dispatch = _dispatch_limit(_node_get(value, "limit")) is not None
                chain_done = False
            if not chain_dispatch:
                _walk_markers(value, cells, out)    # the leaf's own guard: its markers are the leaf's
                continue
            if chain_done:
                continue
            conds = None if key == "else" else _dispatch_limit(_node_get(value, "limit"))
            if key == "else" or (conds is not None and all(
                    _holds(cells.get(n, 0), c, v) for n, c, v in conds)):
                chain_done = True
                _walk_markers([n for n in value if n[0] != "limit"], cells, out)
            continue
        chain_dispatch = False
        if key == "log" and isinstance(value, str):
            m = _MARKER_TEXT.match(value)
            if m:
                out.append(_CELL_REF.sub(lambda r: str(cells.get(r.group(1), 0)), m.group(1)))
        elif isinstance(value, list):
            _walk_markers(value, cells, out)


def _node_get(nodes, key: str):
    """The first value of ``key`` in a parsed block (``modcontext.script.get``)."""
    for n in nodes or ():
        if n[0] == key:
            return n[2]
    return None


def leaf_markers(ops_text: str, tag: str, op: int, values: Sequence[int]) -> list[str]:
    """The click markers of the leaf a post ``(op, values)`` reaches in an installed op file
    (``llm_bridge_mb_ops_<TAG>``), as the game would print them: the dispatch's
    ``check_variable`` branches are followed with the post's cells, every marker inside the leaf
    (behind its own guard) is returned, and a cell reference (``[?ROOT.llmb_mb_a0]``, the scope
    form) is replaced by the cell's value. A per-id leaf's marker is the compiler's nonce
    (op 24's ``qc84614498a`` in rehearsal 9), not ``o<op>``: a check of a click line has to
    read it from here (#548). Empty when the post reaches no leaf."""
    from .modcontext.script import parse

    body = _node_get(parse(ops_text), f"llm_bridge_mb_ops_{tag.upper()}")
    if not isinstance(body, list):
        return []
    cells = {"llmb_mb_op": int(op), **{f"llmb_mb_a{i}": int(v) for i, v in enumerate(values)}}
    out: list[str] = []
    _walk_markers(body, cells, out)
    return list(dict.fromkeys(out))


def click_line(lines: Iterable[str], markers: Iterable[str]) -> str | None:
    """The last game.log line that is the click of one of ``markers`` (:func:`leaf_markers`),
    or None. A line matches when its text after ``LLMB|v5|click|`` is exactly the marker."""
    want = set(markers)
    found = None
    for line in lines:
        at = line.find("LLMB|v5|click|")
        if at >= 0 and line[at + len("LLMB|v5|click|"):].strip() in want:
            found = line.rstrip("\n")
    return found
