"""Pressing what a country can press: the ``surface`` op and the ``press`` order kind (wave 3b).

The surface catalog (``modcontext/catalog.py``, 3a) lists every decision, custom-window button,
focus-inlay button, scripted diplomatic action and continuous focus a country has, with its guard
clauses verbatim, its cost and a fidelity verdict. This module turns one of those items into the
script a human's click runs, and nothing else:

* the item's guard clauses, in order, each its own ``if``: the first that fails is logged
  ``LLMB|v5|act|tag=<TAG>|item=<id>|ok=0|fail=<clause label>`` and nothing is charged or run;
* when every clause holds, the item's ``action`` (``activate_decision``, the button's click
  effect), then ``LLMB|v5|act|...|ok=1``. The cost is charged once, by whoever the screen's click
  leaves it to: ``activate_(targeted_)decision`` charges a decision's ``cost`` itself (seen live
  in rehearsal 8, #428), a custom cost is taken by the decision's own effect, and a button's
  click effect takes what it costs. The ``cost`` clause (``has_political_power``) and the
  ``custom_cost_trigger`` are in the guard, so a press the screen would block is never charged;
* for a ``fire_only_once`` decision or one with a cooldown (``activate_*`` ignores both, and no
  trigger tests either), the harness records its own takes in country flags and adds the clause
  that tests them;
* an item the game's own AI does (fidelity ``steered`` for a continuous focus or a scripted
  diplomatic action: no effect selects or sends one) is not pressed: the press sets that item's
  variable in the AI-steering patch (``steer_patch.py``, wave 2a), logs ``via=ai_steer`` and says
  the game's AI picks the moment;
* an item with fidelity ``no`` is refused with the catalog's reason.

Nothing is pressed through the console: the plan path (the ``press`` order, compiled into the
baked plan) and the live path (the ``surface`` mailbox op) run the same generated script.

Live layout (the 12 MB op-file budget of docs/live-channel.md stays untouched):

* The op ``surface_ops.surface`` carries a0 = item row (1-based in the country's own item table),
  a1 = target (the ``tags`` table of the install), a2 = times (0 or 1 = once, at most
  :data:`TIMES_LIMIT`), a3 = list row (1-based). None of them is branched on in the country's op
  file: its one leaf calls ``llmb_sf_press_<TAG>``.
* :func:`install` writes ``common/scripted_effects/llmb_surface_<TAG>.txt`` (the tree over a0,
  then a1 or a3, each leaf the guarded press), ``llmb_surface_<TAG>.json`` (the rows, stamped
  with the catalog's playset hash) and adds the row table to the install's
  ``llmb_mb_tables_<TAG>.json`` so an order's item id encodes to its row. Run it after
  ``mb_ops.install_live``, which writes that file.

Unverified live (the game is never launched here): that ``activate_targeted_decision`` charges
its cost the way ``activate_decision`` does (rehearsal 8 saw only the latter), that it takes
``target = var:<TAG>.llmb_sf_target``, and that temp variables keep their value inside
``for_each_scope_loop``.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import threading
from pathlib import Path

from . import hooks
from .modcontext.catalog import PRESSABLE_KINDS, TARGET, SurfaceItem

#: The order kinds the op carries live. The live install (``baked.install_live_for``) runs
#: :func:`install` after ``mb_ops.install_live`` for every LLM country, so the press tree and the
#: row table are there; an alias's old arguments are written as ``item`` by :func:`normalise_args`
#: (``mb_ops.normalise_order``) before ``order_to_op``, which keeps only the op's argument names.
ROUTES: tuple[str, ...] = ("press", "take_decision", "click_gui_button")
#: The kinds this op carries live (the same as ROUTES since the install is wired).
LIVE_KINDS: tuple[str, ...] = ROUTES
#: The op's name in this module's LIVE_OPS, and as mb_ops numbers and names it.
OP = "surface"
OP_NAME = "surface_ops.surface"
#: The order kind, and the older kinds that are now its aliases.
ORDER = "press"
ALIASES = ("take_decision", "click_gui_button")
#: The per-country row table's name in the install's number tables.
ITEMS_TABLE = "surface.items"
#: a2 and a3 limits.
TIMES_LIMIT = 10
ROW_LIMIT = 500
#: The item row's encode limit before :func:`install` gives it its own table.
ITEM_LIMIT = 200_000
#: Kinds the game's AI does, steered (no effect selects a continuous focus or sends a request).
AI_STEERED = frozenset({"continuous_focus", "scripted_diplo"})
#: steer_patch's kind and the weight step a press asks for.
STEER_KIND = {"continuous_focus": "continuous", "scripted_diplo": "diplo"}
STEER_STEP = {"continuous_focus": "only", "scripted_diplo": "much_more"}

_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")
_FLAG_CHARS = re.compile(r"[^A-Za-z0-9_]")
_LOCK = threading.RLock()
_BOUND: dict = {"index": None, "catalog": None}
_CATALOGS: dict[int, object] = {}


class PressError(hooks.OrderError):
    """A press that cannot compile: the message says why, for the model to fix."""


# --- the catalog this process presses from ---------------------------------------------------------


def bind(index=None, catalog=None) -> None:
    """Give the live op and the tool text the playset (an IdentifierIndex) or a built catalog."""
    with _LOCK:
        if index is not None:
            _BOUND["index"] = index
        if catalog is not None:
            _BOUND["catalog"] = catalog


def catalog_for(index=None):
    """The SurfaceCatalog of ``index`` (cached per index), else the bound one, else None."""
    from .modcontext.catalog import SurfaceCatalog

    with _LOCK:
        if index is None:
            if _BOUND["catalog"] is not None:
                return _BOUND["catalog"]
            index = _BOUND["index"]
        if index is None or not hasattr(index, "mod_context"):
            return None
        key = id(index)
        if key not in _CATALOGS:
            _CATALOGS[key] = (index, SurfaceCatalog(index.mod_context()))
        return _CATALOGS[key][1]


def item_table(cat, tag: str) -> list[SurfaceItem]:
    """The country's live rows: its pressable items (fidelity yes or steered) in catalog order.
    Row n (1-based) is ``item_table(cat, tag)[n - 1]``; stable for one playset hash."""
    return [it for it in cat.items(tag.upper()) if it.kind in PRESSABLE_KINDS and it.fidelity != "no"]


# --- resolving an order ----------------------------------------------------------------------------


def normalise_args(kind: str, args: dict) -> dict:
    """``args`` of a press or an alias with the item written as ``item`` (the op's argument): a
    ``take_decision`` names it ``decision_id``, a ``click_gui_button`` ``gui`` + ``button``. The
    alias keys are dropped; anything that names no item is left as it is (the encode says why)."""
    args = dict(args or {})
    if kind not in (ORDER, *ALIASES):
        return args
    try:
        ident = _item_arg(kind, args)
    except PressError:
        return args
    for key in ("decision_id", "gui", "button"):
        args.pop(key, None)
    args["item"] = ident
    return args



def _item_arg(kind: str, args: dict) -> str:
    if args.get("item") not in (None, ""):
        return str(args["item"]).strip()
    if kind == "take_decision" and args.get("decision_id") not in (None, ""):
        return str(args["decision_id"]).strip()
    if kind == "click_gui_button" and args.get("gui") and args.get("button"):
        return f"{str(args['gui']).strip()}.{str(args['button']).strip()}"
    raise PressError("name the item: item=<id> (a decision id, <window>.<button>, <inlay>.<button>, "
                     "a continuous focus or a diplomatic action)")


def resolve(cat, tag: str, kind: str, args: dict) -> tuple[SurfaceItem, str | None, int | None, int]:
    """``(item, target, row, times)`` for one order of ``kind`` (press or an alias), or
    PressError with the reason."""
    if cat is None:
        raise PressError("no playset is loaded, so the items cannot be checked")
    tag = tag.upper()
    ident = _item_arg(kind, args or {})
    item = cat.item(tag, ident)
    if item is None:
        ids = [it.id for it in cat.items(tag) if it.kind in PRESSABLE_KINDS]
        # only what the screen shows may be suggested (#1296)
        from . import surface_page

        seen = surface_page.on_screen(tag, getattr(getattr(cat, "ctx", None), "index", None))
        close = difflib.get_close_matches(ident, [i for i in ids if i in seen], n=3)
        raise PressError(f"{ident!r} is not on {tag}'s screen" + (
            f"; did you mean {', '.join(close)}?" if close else ""))
    if item.kind not in PRESSABLE_KINDS:
        raise PressError(f"{item.id} is a {item.kind}: something to read, not to press")
    if kind == "take_decision" and item.kind not in ("decision", "targeted_decision"):
        raise PressError(f"{item.id} is a {item.kind}, not a decision: use press")
    if kind == "click_gui_button" and item.kind not in ("gui_button", "inlay_button"):
        raise PressError(f"{item.id} is a {item.kind}, not a button: use press")
    if item.fidelity == "no":
        raise PressError(f"{item.id} cannot be pressed: {item.fidelity_reason}")
    target = args.get("target")
    target = None if target in (None, "") else str(target).strip()
    if "target" in item.args and item.kind not in AI_STEERED:
        if target is None:
            listed = f": one of {', '.join(item.targets)}" if item.targets else ""
            raise PressError(f"{item.id} is targeted: name a target{listed}")
        kind_of = (item.extra or {}).get("target_kind")
        index = getattr(getattr(cat, "ctx", None), "index", None)
        if kind_of == "state" and not item.targets and not target.isdigit():
            # a state named by its name or key (the selection a person clicks on the map)
            from .identifiers import ambiguous_state

            found = index.resolve_state(target) if hasattr(index, "resolve_state") else None
            if found is None and (why := ambiguous_state(index, target)):
                raise PressError(f"{item.id} targets a state: {why}")       # #643, #659
            if found is None:
                raise PressError(f"{item.id} targets a state: give its state id or one state's "
                                 f"name ({target!r} names none, or more than one)")
            target = str(found.id)
        target = target.upper() if not target.isdigit() else target
        dynamic = any(c.label == "target_in_list" and "original_tag" in c.script for c in item.guard)
        if item.targets and target not in item.targets and not (dynamic and _TAG.match(target)):
            raise PressError(f"{target} is not one of {item.id}'s targets ({', '.join(item.targets)})")
        if kind_of == "state" and not item.targets:
            states = getattr(index, "states", None)
            if states and target not in states:
                raise PressError(f"there is no state {target} in this playset")
        elif kind_of == "country" and target.isdigit():
            raise PressError(f"{item.id} targets a country: give its tag, not a state id")
        elif not (_TAG.match(target) or (target.isdigit() and item.targets)):
            raise PressError(f"target {target!r} is not a country tag")
    elif target is not None and item.kind not in AI_STEERED:
        raise PressError(f"{item.id} takes no target")
    row = args.get("row")
    if "row" in item.args:
        try:
            row = int(row)
        except (TypeError, ValueError):
            raise PressError(f"{item.id} is a button in a list row: give row=<n> (1 = the first row "
                             f"of {item.row_array})") from None
        if not 1 <= row <= ROW_LIMIT:
            raise PressError(f"row must be 1..{ROW_LIMIT}")
    elif row not in (None, ""):
        raise PressError(f"{item.id} is not in a list: it takes no row")
    else:
        row = None
    times = args.get("times", 1)
    try:
        times = int(times if times not in (None, "") else 1)
    except (TypeError, ValueError):
        raise PressError(f"times must be 1..{TIMES_LIMIT}") from None
    if not 1 <= times <= TIMES_LIMIT:
        raise PressError(f"times must be 1..{TIMES_LIMIT}")
    if item.kind in AI_STEERED:
        _steer_variable(item, cat)      # refuses when the patch is not there
    return item, target, row, times


# --- the generated script ----------------------------------------------------------------------------


def _flag_id(text: str) -> str:
    return _FLAG_CHARS.sub("_", text)


def _nonce(tag: str, item: SurfaceItem, target, row) -> str:
    raw = f"{tag}|{item.key}|{target}|{row}".encode()
    return "sf" + hashlib.sha1(raw).hexdigest()[:10]


def _log(tag: str, item: SurfaceItem, tail: str, where: str) -> str:
    return f'log = "LLMB|v5|act|tag={tag}|item={item.id}{where}|{tail}"'


def _own_takes(item: SurfaceItem, tag: str,
               tgt: str | None = None) -> tuple[list[tuple[str, str, str]], list[tuple[str, str]]]:
    """The clauses that stand in for fire_only_once and a cooldown (label, script, scope) and the
    records a take leaves (script, scope). A targeted decision's are kept on the target."""
    extra = item.extra or {}
    if item.kind not in ("decision", "targeted_decision"):
        return [], []
    scope = "target" if item.kind == "targeted_decision" else "ROOT"
    # a state target keeps its records as state flags: has_country_flag in a state is "Invalid
    # scope" (KaiserreduX's state-targeted integration decisions, the mod atlas's checks, #591);
    # vanilla sets state flags with days the same way (CHI_decisions.txt, INS.txt)
    kind = ("state" if scope == "target" and (extra.get("target_kind") == "state"
                                             or str(tgt or "").isdigit()) else "country")
    who = _flag_id(f"{tag}_{item.id}")
    clauses, records = [], []
    if extra.get("fire_only_once"):
        flag = f"llmb_sf_once_{who}"
        clauses.append(("fire_only_once", f"NOT = {{ has_{kind}_flag = {flag} }}", scope))
        records.append((f"set_{kind}_flag = {flag}", scope))
    days = int(extra.get("days_re_enable") or 0)
    if item.kind == "targeted_decision":
        # activate_targeted_decision cannot activate one that is active (effects documentation);
        # the busy flag covers its days_remove too, so the press is not charged for nothing.
        days += int(extra.get("days_remove") or 0)
    elif days:
        days += int(extra.get("days_remove") or 0)
    if days > 0:
        flag = f"llmb_sf_busy_{who}"
        clauses.append(("cooldown", f"NOT = {{ has_{kind}_flag = {flag} }}", scope))
        records.append((f"set_{kind}_flag = {{ flag = {flag} days = {days} value = 1 }}", scope))
    return clauses, records


#: Blocks that keep the scope they are in (a scope held in a variable may be named unqualified
#: inside them, ``var:x = { ... }``, as mod_docs and vanilla write it).
_LOGIC = frozenset({"if", "else", "else_if", "limit", "AND", "OR", "NOT", "hidden_trigger",
                    "hidden_effect", "custom_trigger_tooltip", "count_triggers"})
_BLOCKS = re.compile(r"([^\s{}=]+)\s*=\s*\{|\{|\}")
_VAR_TARGET = re.compile(r"^var:(?P<tag>[A-Z][A-Z0-9]{2})\.(?P<name>\w+)$")


def _substitute(script: str, tgt: str | None, nested: bool = False) -> str:
    """``script`` with the target written in: a variable-held target is qualified with the
    country (``var:GER.llmb_sf_target``) wherever it is a value or a scope inside another scope,
    and unqualified (``var:llmb_sf_target = {``) where it opens a scope in the country's own.
    ``nested``: the script runs inside another scope (the target's, a list row's), so every
    occurrence is qualified."""
    if tgt is None or TARGET not in script:
        return script
    held = _VAR_TARGET.match(tgt)
    if held is None:
        return script.replace(TARGET, tgt)
    out, last = [], 0
    for found in re.finditer(re.escape(TARGET) + r"(\s*=\s*\{)?", script):
        stack: list[str] = []
        for m in _BLOCKS.finditer(script, 0, found.start()):
            if m.group(0) == "}":
                if stack:
                    stack.pop()
            else:
                stack.append(m.group(1) or "")
        own = found.group(1) and not nested and all(k in _LOGIC for k in stack)
        out.append(script[last:found.start()])
        out.append(f"var:{held['name']}{found.group(1)}" if own else tgt + (found.group(1) or ""))
        last = found.end()
    out.append(script[last:])
    return "".join(out)


def _scope_key(tgt: str | None) -> str | None:
    """The target as a scope opened in the country's own scope."""
    held = _VAR_TARGET.match(tgt or "")
    return f"var:{held['name']}" if held else tgt


def _test(script: str, scope: str, tag: str, tgt: str | None, in_row: bool) -> str:
    script = _substitute(script, tgt, nested=scope == "target" or in_row)
    if scope == "target":
        return f"{_scope_key(tgt)} = {{ {script} }}"
    if scope == "ROOT" and in_row:
        return f"{tag} = {{ {script} }}"
    return f"AND = {{ {script} }}"


#: Kinds whose action is ``activate_decision`` / ``activate_targeted_decision``. Those effects
#: charge the decision's ``cost`` themselves, as the click on the screen does: rehearsal 8 pressed
#: GER's war_building_slot (cost 50) at 50.14 political power and the country was at -49.15 the
#: next day, once from the press's own ``add_political_power = -50`` and once from the effect
#: (#428). A custom cost is paid by the decision's own complete_effect, which the effect runs.
GAME_CHARGES = frozenset({"decision", "targeted_decision"})


def _charge(item: SurfaceItem) -> list[str]:
    """What the press must charge on top of the action: nothing for a decision (the activate effect
    charges its cost, see :data:`GAME_CHARGES`); for a button, the cost the screen names that its
    click effect does not take itself."""
    if item.kind in GAME_CHARGES:
        return []
    out = []
    if item.cost.political_power > 0 and "political power" not in item.cost.paid_by_effect:
        out.append(f"add_political_power = -{item.cost.political_power:g}")
    if item.cost.command_power > 0 and "command power" not in item.cost.paid_by_effect:
        out.append(f"add_command_power = -{item.cost.command_power:g}")
    return out


def guarded(item: SurfaceItem, tag: str, *, tgt: str | None = None, in_row: bool = False,
            live: bool = False, where: str = "", nonce: str = "") -> str:
    """One press of ``item`` in ``tag``'s scope (or a list row's, ``in_row``): each guard clause
    its own branch, the first failing one logged; else the charge, the action and ok=1.

    ``tgt``: the target as script (a tag, a state id, or ``var:<TAG>.llmb_sf_target``);
    ``live``: inside the mailbox op (sets ``llmb_mb_ok`` and stops the repeat loop on a failure)."""
    tag = tag.upper()
    takes, records = _own_takes(item, tag, tgt)
    # exists is a country trigger: a state id from a mixed target list gets no such test, and its
    # target_in_list keeps only the list's states (tag is a country trigger too)
    state_tgt = str(tgt or "").isdigit()
    clauses = []
    for c in item.guard:
        if c.label == "target_exists" and state_tgt:
            continue
        script = c.script
        if c.label == "target_in_list" and tgt and not tgt.startswith("var:") and item.targets:
            kept = [t for t in item.targets if t.isdigit() == state_tgt]
            word = "original_tag" if "original_tag" in c.script else "tag"
            script = "OR = { " + " ".join(f"state = {t}" if t.isdigit() else f"{word} = {t}"
                                          for t in kept) + " }" if kept else "always = no"
        if c.label == "target_in_array" and state_tgt:
            # a state in the array is tested by its id (tag is a country trigger, #648)
            script = script.replace(f"tag = {TARGET}", f"state = {TARGET}")
        clauses.append((c.label, script, c.scope))
    clauses += takes
    if item.cost.command_power > 0 and not any(lab == "cost.command_power" for lab, _s, _c in clauses) \
            and "command power" not in item.cost.paid_by_effect:
        clauses.append(("cost.command_power", f"command_power > {item.cost.command_power - 0.01:g}",
                        "ROOT"))
    # live: a failure stops the repeat loop and acks ok=2, even after an earlier press of it
    stop = (f" set_temp_variable = {{ llmb_sf_tb = 1 }} {tag} = {{ set_variable = {{ llmb_mb_ok = 2 }} }}"
            if live else "")
    parts = []
    for i, (label, script, scope) in enumerate(clauses):
        if scope == "row" and not in_row:
            scope = "ROOT"
        test = _test(script, scope, tag, tgt, in_row)
        word = "if" if i == 0 else "else_if"
        parts.append(f"{word} = {{ limit = {{ NOT = {{ {test} }} }} "
                     f"{_log(tag, item, f'ok=0|fail={label}', where)}{stop} }}")
    action = _substitute(item.action, tgt)
    if TARGET in action:
        raise PressError(f"{item.id} needs a target")
    success = _charge(item) + [action]
    for script, scope in records:
        success.append(f"{_scope_key(tgt)} = {{ {script} }}" if scope == "target" else
                       (f"{tag} = {{ {script} }}" if in_row else script))
    if live:
        success.append(f"{tag} = {{ set_variable = {{ llmb_mb_ok = 1 }} }}")
    success.append(_log(tag, item, "ok=1", where))
    if nonce:
        # The plan's done flag goes right before this marker (baked._done_flag): in a list row's
        # scope it must still land on the country.
        marker = f'log = "LLMB|v5|click|{nonce}"'
        success.append(f"{tag} = {{ {marker} }}" if in_row else marker)
    body = " ".join(s for s in success if s)
    if not parts:
        return body
    return " ".join(parts) + f" else = {{ {body} }}"


def _list_spec(cat, item: SurfaceItem) -> dict:
    lists = {}
    try:
        lists = cat._lists(item.group)       # the catalog's own reading of the window's lists
    except Exception:  # noqa: BLE001 - a catalog without the window: the defaults below
        lists = {}
    for spec in lists.values():
        if spec.get("array") == item.row_array:
            return spec
    return {"array": item.row_array, "change_scope": any(c.scope == "row" for c in item.guard),
            "value": "v", "index": "i"}


def _in_row(cat, item: SurfaceItem, tag: str, row_expr: str, inner, where: str, live: bool) -> str:
    """``inner(in_row)`` run for list row ``row_expr`` (1-based) of the item's array: in the row's
    scope when the list changes scope, else with the list's value/index temp variables set."""
    spec = _list_spec(cat, item)
    array = spec.get("array") or item.row_array
    stop = " set_temp_variable = { llmb_sf_tb = 1 }" if live else ""
    missing = (f"if = {{ limit = {{ check_variable = {{ llmb_sf_hit = 0 }} }} "
               f"{_log(tag, item, 'ok=0|fail=row', where)}{stop} }}")
    if spec.get("change_scope"):
        return ("set_temp_variable = { llmb_sf_hit = 0 } set_temp_variable = { llmb_sf_k = 0 } "
                "set_temp_variable = { llmb_sf_rb = 0 } "
                f"for_each_scope_loop = {{ array = {array} break = llmb_sf_rb "
                "add_to_temp_variable = { llmb_sf_k = 1 } "
                f"if = {{ limit = {{ check_variable = {{ llmb_sf_k = {row_expr} }} }} "
                "set_temp_variable = { llmb_sf_hit = 1 } set_temp_variable = { llmb_sf_rb = 1 } "
                f"{inner(True)} }} }} {missing}")
    value, index = spec.get("value") or "v", spec.get("index") or "i"
    return ("set_temp_variable = { llmb_sf_hit = 0 } set_temp_variable = { llmb_sf_rb = 0 } "
            f"set_temp_variable = {{ llmb_sf_k = {row_expr} }} "
            "subtract_from_temp_variable = { llmb_sf_k = 1 } "
            f"for_each_loop = {{ array = {array} value = {value} index = {index} break = llmb_sf_rb "
            f"if = {{ limit = {{ check_variable = {{ {index} = llmb_sf_k }} }} "
            "set_temp_variable = { llmb_sf_hit = 1 } set_temp_variable = { llmb_sf_rb = 1 } "
            f"{inner(False)} }} }} {missing}")


def _steer_installed(steer_patch) -> bool:
    """steer_patch's copies and dispatch are in the mod (``steer_patch.bound()``, #417): without
    them a steered press sets a variable nothing reads. A stand-in without ``bound`` counts as
    installed."""
    bound = getattr(steer_patch, "bound", None)
    return bool(bound()) if callable(bound) else True


def _steer_variable(item: SurfaceItem, cat) -> tuple[str, int]:
    """``(variable, step value)`` the AI-steering patch reads for ``item``, or PressError."""
    try:
        from . import steer_patch  # type: ignore[attr-defined]
    except ImportError:
        raise PressError(f"{item.id} is done by the game's AI ({item.fidelity_reason}); its steering "
                         "patch (steer_patch.py, wave 2a) is not in this build, so it cannot be "
                         "steered yet") from None
    if not _steer_installed(steer_patch):
        raise PressError(f"{item.id} is done by the game's AI ({item.fidelity_reason}); its steering "
                         "patch (steer_patch.py) is not installed in this game's mod, so it cannot "
                         "be steered while this game runs")
    kind = STEER_KIND[item.kind]
    index = getattr(getattr(cat, "ctx", None), "index", None)
    found = steer_patch.lookup(index, kind, item.id)
    if found is None:
        raise PressError(f"{item.id} has no row in the AI-steering patch, so it cannot be steered")
    if not getattr(found, "steerable", True):
        raise PressError(f"{item.id} cannot be steered: {getattr(found, 'why', '')}")
    step = STEER_STEP[item.kind]
    return steer_patch.variable(kind, found.row), steer_patch.STEPS.index(step)


def _steered(item: SurfaceItem, tag: str, cat, live: bool) -> str:
    variable, step = _steer_variable(item, cat)
    note = ("|via=ai_steer|note=steered: the game's AI " +
            ("picks it when it next chooses a continuous focus"
             if item.kind == "continuous_focus" else "sends it when it chooses, and picks the target"))
    out = [f"set_variable = {{ {variable} = {step} }}"]
    if live:
        out.append("set_variable = { llmb_mb_ok = 1 }")
    out.append(f'log = "LLMB|v5|act|tag={tag}|item={item.id}|ok=1{note}"')
    return " ".join(out)


def press_script(cat, item: SurfaceItem, tag: str, target: str | None = None, row: int | None = None,
                 times: int = 1) -> str:
    """The plan path: one press with a literal target and row, ``times`` presses in a row (each
    one checks the guard again and is charged again). One line of script."""
    tag = tag.upper()
    if item.kind in AI_STEERED:
        return _steered(item, tag, cat, live=False)
    nonce = _nonce(tag, item, target, row)
    where = (f"|target={target}" if target else "") + (f"|row={row}" if row else "")

    def inner(in_row: bool) -> str:
        return guarded(item, tag, tgt=target, in_row=in_row, where=where, nonce=nonce)

    body = _in_row(cat, item, tag, str(row), inner, where, False) if row else inner(False)
    if times > 1:
        body = f"for_loop_effect = {{ end = {times} value = llmb_sf_t {body} }}"
    return body


# --- the live dispatch (llmb_surface_<TAG>.txt) -----------------------------------------------------


def press_effect(tag: str) -> str:
    return f"llmb_sf_press_{tag.upper()}"


def target_effect(tag: str) -> str:
    return f"llmb_sf_target_{tag.upper()}"


def dispatch_file(tag: str) -> str:
    return f"common/scripted_effects/llmb_surface_{tag.upper()}.txt"


def rows_file(tag: str) -> str:
    return f"llmb_surface_{tag.upper()}.json"


def _live_leaf(cat, item: SurfaceItem, tag: str, tags: list[str]) -> str | None:
    """The body of row ``item`` in the live tree (a1 = target, a2 = times, a3 = row), or None
    when it cannot run live (its targets are states, which the tags table cannot carry)."""
    if item.kind in AI_STEERED:
        return "set_variable = { llmb_mb_ok = 2 } " + _steered(item, tag, cat, live=True)
    numbers = {t: i + 1 for i, t in enumerate(tags)}
    where_row = "|row=[?llmb_mb_a3]" if "row" in item.args else ""

    def press(tgt: str | None, where: str) -> str:
        def inner(in_row: bool) -> str:
            return guarded(item, tag, tgt=tgt, in_row=in_row, live=True,
                           where=where if not in_row else where.replace(where_row, ""),
                           nonce=_nonce(tag, item, tgt, "live"))
        if "row" in item.args:
            return _in_row(cat, item, tag, "llmb_sf_row", inner, where, True)
        return inner(False)

    if "target" in item.args:
        if (item.extra or {}).get("target_kind") == "state" and not item.targets:
            return None
        if item.targets:
            if any(t not in numbers for t in item.targets):
                return None
            leaves = [(numbers[t], "set_temp_variable = { llmb_sf_hit = 1 } "
                       + press(t, f"|target={t}" + where_row)) for t in item.targets]
            from .mb_ops import tree

            body = ("set_temp_variable = { llmb_sf_hit = 0 }\n" + "\n".join(tree("llmb_mb_a1", leaves, ""))
                    + f"\nif = {{ limit = {{ check_variable = {{ llmb_sf_hit = 0 }} }} "
                    f"{_log(tag, item, 'ok=0|fail=target', '|target=[?llmb_mb_a1]')} "
                    "set_temp_variable = { llmb_sf_tb = 1 } }")
        else:
            tgt = f"var:{tag}.llmb_sf_target"
            body = (f"set_temp_variable = {{ llmb_sf_tok = 0 }} {target_effect(tag)} = yes "
                    f"if = {{ limit = {{ check_variable = {{ llmb_sf_tok = 0 }} }} "
                    f"{_log(tag, item, 'ok=0|fail=target', '|target=[?llmb_mb_a1]')} "
                    "set_temp_variable = { llmb_sf_tb = 1 } } "
                    f"else = {{ {press(tgt, '|target=[?llmb_mb_a1]' + where_row)} }}")
    else:
        body = press(None, where_row)
    return ("set_variable = { llmb_mb_ok = 2 } set_temp_variable = { llmb_sf_tb = 0 }\n"
            f"for_loop_effect = {{ end = llmb_sf_n value = llmb_sf_t break = llmb_sf_tb\n{body}\n}}")


def dispatch_text(cat, tag: str, tags: list[str]) -> str:
    """``llmb_surface_<TAG>.txt``: the press tree over a0 (the country's rows), the target
    resolver over a1 (the install's tags table) and the shared setup (a2 times, a3 row)."""
    return _dispatch(cat, tag, tags)[0]


def _dispatch(cat, tag: str, tags: list[str]) -> tuple[str, dict[str, str]]:
    """The press tree's text, and ``{item id: why}`` for the rows that have no live leaf (the
    install writes these into the number tables, so such an order is refused before it is
    posted instead of reaching no leaf and acking ok=0)."""
    from .mb_ops import tree

    tag = tag.upper()
    rows = item_table(cat, tag)
    leaves = []
    refused = []
    not_live: dict[str, str] = {}
    for number, item in enumerate(rows, 1):
        try:
            leaf = _live_leaf(cat, item, tag, tags)
        except PressError as exc:
            leaf, why = None, str(exc)
        else:
            why = "its targets are states, which the live tags table cannot carry"
        if leaf is None:
            refused.append(f"# row {number} {item.id}: not live ({why})")
            not_live[item.id] = why
            continue
        leaves.append((number, leaf))
    head = [
        "# GENERATED by hoi4_harness.surface_ops at install. Do not edit by hand.",
        f"# {tag}'s pressable items (the surface catalog, playset {cat.playset_hash}): row n of",
        f"# {rows_file(tag)} is a0 = n of the live op {OP_NAME}.",
        "# check_variable: triggers_documentation.md:2136; set_variable: effects_documentation.md:7890;",
        "# for_loop_effect: effects_documentation.md:4313; for_each_scope_loop / for_each_loop:",
        "# effects_documentation.md:4297 / 4280; clamp_temp_variable: effects_documentation.md:2682.",
        *refused,
        "",
    ]
    any_target = [it for it in rows if "target" in it.args and not it.targets
                  and it.kind not in AI_STEERED]
    body = []
    if any_target:
        resolve_leaves = [(i + 1, f"set_variable = {{ llmb_sf_target = {t} }} "
                                  "set_temp_variable = { llmb_sf_tok = 1 }")
                          for i, t in enumerate(tags) if _TAG.match(t)]
        body += [f"{target_effect(tag)} = {{", *tree("llmb_mb_a1", resolve_leaves), "}", ""]
    body += [
        f"{press_effect(tag)} = {{",
        "\tset_temp_variable = { llmb_sf_n = llmb_mb_a2 }",
        f"\tclamp_temp_variable = {{ var = llmb_sf_n min = 1 max = {TIMES_LIMIT} }}",
        "\tset_temp_variable = { llmb_sf_row = llmb_mb_a3 }",
        *tree("llmb_mb_a0", leaves),
        "}",
        "",
    ]
    return "\n".join(head + body), not_live


def rows_json(cat, tag: str, tags: list[str], not_live: dict[str, str] | None = None) -> dict:
    rows = item_table(cat, tag)
    not_live = _dispatch(cat, tag, tags)[1] if not_live is None else not_live
    return {"version": 1, "op": OP_NAME, "tag": tag.upper(), "playset_hash": cat.playset_hash,
            "table": ITEMS_TABLE, "tags": list(tags),
            "rows": [{"row": i, "id": it.id, "kind": it.kind, "fidelity": it.fidelity,
                      "args": list(it.args), "targets": list(it.targets),
                      "live": it.id not in not_live,
                      **({"why": not_live[it.id]} if it.id in not_live else {})}
                     for i, it in enumerate(rows, 1)]}


def _install_tags(mod_dir: Path, tag: str, index) -> list[str]:
    from . import mb_ops

    path = Path(mod_dir) / mb_ops.tables_file(tag)
    if path.exists():
        try:
            return list(json.loads(path.read_text(encoding="utf-8")).get("tags") or [])
        except (OSError, ValueError):
            pass
    return list(mb_ops.Tables.from_index(index).tags) if index is not None else []


def _patch_tables(mod_dir: Path, tag: str, ids: list[str],
                  not_live: dict[str, str] | None = None) -> Path | None:
    """Give the install's number tables the country's row table, so an order's item id encodes
    to its row (mb_ops.encode_installed reads the op's argument tables from this file), and the
    rows with no live leaf with the reason (``mb_ops.not_live_table``: such an item is refused
    at encode, saying it will not happen while this game runs)."""
    from . import mb_ops

    path = Path(mod_dir) / mb_ops.tables_file(tag)
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.setdefault("extra", {})[ITEMS_TABLE] = list(ids)
    raw["extra"][mb_ops.not_live_table(ITEMS_TABLE)] = [f"{k}\t{v}" for k, v in (not_live or {}).items()]
    spec = (raw.get("ops") or {}).get(OP_NAME)
    if spec is not None:
        for arg in spec.get("args") or []:
            if arg and arg[0] == "item":
                arg[1] = ITEMS_TABLE
    path.write_text(json.dumps(raw, indent=1, sort_keys=True), encoding="utf-8")
    return path


def install(mod_dir: Path, index, tags, *, cat=None) -> list[Path]:
    """Write each country's press tree, rows and row table into the installed mod. Call after
    ``mb_ops.install_live`` (it writes the number tables this patches)."""
    cat = cat if cat is not None else catalog_for(index)
    if cat is None:
        raise PressError("no playset: install needs the IdentifierIndex")
    bind(index=index, catalog=cat)
    written = []
    for tag in tags:
        tag = tag.upper()
        numbers = _install_tags(mod_dir, tag, index)
        text, not_live = _dispatch(cat, tag, numbers)
        files = {dispatch_file(tag): text,
                 rows_file(tag): json.dumps(rows_json(cat, tag, numbers, not_live), indent=1)}
        for rel, body in files.items():
            path = Path(mod_dir) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8", newline="\n")
            written.append(path)
        patched = _patch_tables(mod_dir, tag, [it.id for it in item_table(cat, tag)], not_live)
        if patched is not None:
            written.append(patched)
    return written


def stub_text(tag: str, why: str) -> str:
    """A press tree with no rows: the op's leaf calls ``llmb_sf_press_<TAG>``, so the effect must
    exist even when the catalog could not be built (an undefined scripted effect is a load error)."""
    tag = tag.upper()
    reason = _FLAG_CHARS.sub("_", why)[:60]
    return ("# GENERATED by hoi4_harness.surface_ops at install: NO ROWS. The surface catalog could not\n"
            f"# be built ({why.replace(chr(10), ' ')[:200]}); every press is refused before it is posted.\n"
            f"{press_effect(tag)} = {{\n"
            f'\tlog = "LLMB|v5|act|tag={tag}|item=none|ok=0|fail=not_installed_{reason}"\n'
            "}\n")


def install_or_stub(mod_dir: Path, index, tags) -> list[Path]:
    """:func:`install`, or, when it cannot run, a stub ``llmb_sf_press_<TAG>`` per country and
    every press refused at encode with the reason. Called by ``mb_ops.install_live`` whenever the
    surface op is among the installed ops, so the op file's leaf never calls an undefined effect."""
    try:
        return install(mod_dir, index, tags)
    except Exception as exc:  # noqa: BLE001 - the stub keeps the mod loadable; the reason is said
        why = f"{type(exc).__name__}: {exc}"
    print(f"live channel: the press tree was not written ({why}); press, take_decision and "
          "click_gui_button go into the plan", flush=True)
    written = []
    for tag in tags:
        tag = tag.upper()
        path = Path(mod_dir) / dispatch_file(tag)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(stub_text(tag, why), encoding="utf-8", newline="\n")
        written.append(path)
        patched = _patch_tables(mod_dir, tag, [], {"*": f"the press tree was not installed ({why})"})
        if patched is not None:
            written.append(patched)
    return written


def uninstall(mod_dir: Path) -> list[Path]:
    removed = []
    for pattern in ("common/scripted_effects/llmb_surface_*.txt", "llmb_surface_*.json"):
        for path in sorted(Path(mod_dir).glob(pattern)):
            path.unlink()
            removed.append(path)
    return removed


# --- the op ------------------------------------------------------------------------------------


def effect_body(tag: str, args: dict) -> str:
    """The op's one leaf in the country's op file: ok=0 (unknown) until the press tree in
    ``llmb_surface_<TAG>.txt`` matches the row and sets 2 (a guard said no) or 1 (pressed)."""
    return f"set_variable = {{ llmb_mb_ok = 0 }}\n{press_effect(tag)} = yes"


def _live_ops():
    from .mb_ops import VALUE_TABLE, Arg, LiveOp

    return [LiveOp(OP, (Arg("item", VALUE_TABLE, ITEM_LIMIT),
                        Arg("target", "tags", optional=True, carry=True),
                        Arg("times", VALUE_TABLE, TIMES_LIMIT, optional=True),
                        Arg("row", VALUE_TABLE, ROW_LIMIT, optional=True)),
                   effect_body, order=ORDER, routes=ROUTES)]


LIVE_OPS = _live_ops()


# --- the order kinds ---------------------------------------------------------------------------------

PRESS_DESCRIPTION = (
    "Press something a player can press: a decision (targeted ones need a target), a button in a "
    "custom window (row=<n> for a button in a list row), a focus-inlay button. The game's own "
    "conditions run first, in order, and the first that fails is reported; then the cost the game "
    "charges, then the click. Continuous focuses and scripted diplomatic actions are done by the "
    "game's AI: a press steers it to them and the AI picks the moment. An item that cannot be "
    "pressed is refused with the reason. times presses it again, each checked and charged.")
PRESS_SCHEMA = {
    "type": "object",
    "properties": {
        "item": {"type": "string",
                 "description": "A decision id, <window>.<button>, <inlay>.<button>, a continuous "
                                "focus or a diplomatic action key."},
        "target": {"type": "string", "description": "A country tag (or state id) for a targeted item."},
        "row": {"type": "integer", "minimum": 1, "maximum": ROW_LIMIT,
                "description": "The list row (1 = first) for a button in a list."},
        "times": {"type": "integer", "minimum": 1, "maximum": TIMES_LIMIT}},
    "required": ["item"]}
ALIAS_DESCRIPTIONS = {
    "take_decision": ("Take a decision as the player would (an alias of press): its own conditions, "
                      "then its political power cost, then the decision. A targeted decision needs a "
                      "target. Missions and refused decisions say why."),
    "click_gui_button": ("Press a button in a custom window or a focus inlay (an alias of press): "
                         "gui=<window or inlay>, button=<button>, row=<n> for a button in a list row."),
}


def compile_order(kind: str):
    def fn(args: dict, tag: str, index) -> list[str]:
        cat = catalog_for(index)
        item, target, row, times = resolve(cat, tag, kind, dict(args or {}))
        return [press_script(cat, item, tag, target, row, times)]
    return fn


_PROPS = PRESS_SCHEMA["properties"]
ALIAS_SCHEMAS = {
    "take_decision": {"type": "object", "properties": {
        "decision_id": {"type": "string", "description": "The decision id."},
        "target": _PROPS["target"], "times": _PROPS["times"]},
        "required": ["decision_id"]},
    "click_gui_button": {"type": "object", "properties": {
        "gui": {"type": "string", "description": "The window (scripted GUI) or inlay id."},
        "button": {"type": "string", "description": "The button id, e.g. my_button_click."},
        "row": _PROPS["row"], "times": _PROPS["times"]},
        "required": ["gui", "button"]},
}

hooks.order(ORDER, PRESS_DESCRIPTION, PRESS_SCHEMA)(compile_order(ORDER))
for _alias in ALIASES:
    hooks.order(_alias, ALIAS_DESCRIPTIONS[_alias], ALIAS_SCHEMAS[_alias])(compile_order(_alias))


#: ``LLMB|v5|act|tag=SOV|item=<id>[|target=EST]|ok=0|fail=<clause label>``: a press the guard stopped.
_ACT_FAIL = re.compile(r"LLMB\|v5\|act\|tag=(?P<tag>\w+)\|item=(?P<item>[^|]+)"
                       r"(?:\|target=(?P<target>[^|]+))?\|ok=0\|fail=(?P<fail>[\w.]+)")
#: Characters of a failed clause's script in the note (the screen's tooltip is about this long).
WHY_CHARS = 300


@hooks.news
def news(line: str, tag: str) -> str | None:
    """A press the game's guard stopped, with the clause that did not hold, as the decision's
    tooltip shows it to a person (#1214: V1-B's 29 Baltic ultimatums each came back as "political
    power, or the order's own condition" while the game had logged category.visible)."""
    if "|act|" not in line or "|ok=0|" not in line:
        return None
    m = _ACT_FAIL.search(line)
    if m is None or m["tag"].upper() != str(tag).upper():
        return None
    ident, fail, target = m["item"], m["fail"], m["target"]
    what = f"{ident}" + (f" on {target}" if target and not target.startswith("[") else "")
    script = ""
    cat = catalog_for()
    item = cat.item(m["tag"].upper(), ident) if cat is not None else None
    for clause in getattr(item, "guard", ()) or ():
        if clause.label == fail:
            script = clause.readable or clause.script
            break
    if script:
        script = " ".join(str(script).split())
        script = script if len(script) <= WHY_CHARS else script[:WHY_CHARS - 3] + "..."
        return f"the game refused {what}: its {fail} condition does not hold ({script})"
    return f"the game refused {what}: its {fail} condition does not hold"


def offer_text(tag: str, cat=None) -> str:
    """For the press tool's description: where the items are listed, and no names (#1296). A list
    made here would hold every decision the country has, also the ones its screen does not show
    (V1-B's models kept ordering those, and every order was refused)."""
    cat = cat if cat is not None else catalog_for()
    if cat is None or not tag:
        return ""
    try:
        rows = [it for it in cat.items(tag.upper()) if it.kind in PRESSABLE_KINDS]
    except Exception:  # noqa: BLE001 - a tag the playset does not know
        return ""
    if not rows:
        return ""
    return (" Name only what your screen shows: the surfaces view (you/surfaces.md) lists the "
            "decisions and buttons you can see, with their targets and, for a greyed one, what "
            "is missing. Anything not listed there is hidden from you and will be refused.")


#: Failed clause -> what a person would see.
_REFUSED_WORDS = {
    "category.allowed": "your country does not have this decision category",
    "category.visible": "your screen does not show this decision's category yet",
    "allowed": "your country does not have this one",
    "visible": "your screen does not show it",
    "available": "it is greyed out: a condition is not met",
    "cost": "you cannot pay its cost",
    "cooldown": "it is running or cooling down",
    "fire_only_once": "it can be taken only once and you have taken it",
}


def refusal_words(tag: str, ident: str, fail: str) -> str:
    """The failed clause in plain words, with its script from the catalog."""
    words = _REFUSED_WORDS.get(fail, f"its {fail} condition does not hold")
    cat = catalog_for()
    item = cat.item(tag.upper(), ident) if cat is not None else None
    for clause in getattr(item, "guard", ()) or ():
        if clause.label == fail:
            script = " ".join(str(clause.readable or clause.script).split())
            if len(script) > WHY_CHARS:
                script = script[:WHY_CHARS - 3] + "..."
            return f"{words} ({script})"
    return words


#: The end of game.log read for a refusal that was just logged.
_LOG_TAIL = 256 * 1024


def logged_refusal(game_log, tag: str, ident: str) -> tuple[str, str] | None:
    """``(clause label, game date as logged)`` of the newest refusal of ``ident`` in game.log."""
    try:
        with open(game_log, "rb") as handle:
            handle.seek(max(0, handle.seek(0, 2) - _LOG_TAIL))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if "|act|" not in line or f"|item={ident}|" not in line:
            continue
        m = _ACT_FAIL.search(line)
        if m is None:
            return None  # the newest line about it is not a refusal
        if m["tag"].upper() == tag.upper():
            stamp = re.search(r"\[(\d{4}\.\d+\.\d+)[.\d]*\]", line)
            return m["fail"], stamp.group(1) if stamp else ""
    return None