"""Triggers and effects used in a scope the game's documentation does not list for them (#427).

The game loads a trigger in the wrong scope with an error and evaluates it as false at run time:
rehearsal 8's surface probe wrote ``195 = { exists = yes }`` (``exists`` is a country trigger,
195 a state) 32 times at load ("Invalid scope type for trigger exists") and ``is_capital`` (a
state trigger) inside a country loop, 4,314 errors in one session. ``mod_docs`` proves each
keyword exists; this proves each one is used where it can be.

Each ``## <name>`` entry of the install's ``documentation/triggers_documentation.md`` and
``effects_documentation.md`` carries ``* Supported Scopes: COUNTRY, STATE`` (or ``any``). The
snapshot in ``data/hoi4_scopes.json`` keeps those lists so the check runs where HOI4 is not
installed; a test compares it with the install when there is one.

The walk tracks the scope through what changes it and that a generated script uses: a country
tag, a state id, ``ROOT``/``THIS``/``PREV`` (a stack), ``OWNER``/``CONTROLLER``/``owner``/
``controller``/``capital_scope``/``CAPITAL``, and the ``any_``/``every_``/``random_``/``all_``
iterators whose name ends in ``_country`` or ``_state``. Anything else that opens a block (``FROM``,
``var:x``, an iterator over characters, a scripted effect, the parameters of ``check_variable``)
makes the scope unknown inside it, and nothing is reported there: the check only reports what it
can prove.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

SNAPSHOT = Path(__file__).resolve().parent / "data" / "hoi4_scopes.json"
_SOURCES = {"trigger": "documentation/triggers_documentation.md",
            "effect": "documentation/effects_documentation.md"}

_TOKEN = re.compile(r'"[^"\n]*"?|#[^\n]*|[{}]|<=|>=|!=|[=<>]|[^\s{}=<>"#]+')
_OPERATORS = {"=", "<", ">", "<=", ">=", "!="}
_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")
_ITERATOR = re.compile(r"^(any|every|random|all)_(\w+)$")

#: Blocks that keep the scope; the value says what their body holds (None: as outside).
_KEEP = {"if": None, "else_if": None, "else": None, "ELSE": None, "ELSE_IF": None,
         "AND": "trigger", "OR": "trigger", "NOT": "trigger", "NOR": "trigger", "NAND": "trigger",
         "and": "trigger", "or": "trigger", "not": "trigger",
         "limit": "trigger", "hidden_trigger": "trigger", "custom_trigger_tooltip": "trigger",
         "count_triggers": "trigger", "hidden_effect": "effect", "custom_effect_tooltip": "effect",
         "for_loop_effect": "effect", "while_loop_effect": "effect", "random": "effect"}
#: Blocks whose keys are weights (``random_list = { 50 = { ... } }``), not state ids.
_WEIGHTED = {"random_list"}
#: Scope-changing words and the scope they open.
_TO = {"OWNER": "COUNTRY", "owner": "COUNTRY", "CONTROLLER": "COUNTRY", "controller": "COUNTRY",
       "capital_scope": "STATE", "CAPITAL": "STATE", "overlord": "COUNTRY",
       "faction_leader": "COUNTRY"}


def doc_scopes(game_dir: Path) -> dict[str, dict[str, list[str]]]:
    """``{"trigger": {name: [scopes]}, "effect": {...}}`` from the install's documentation; an
    entry whose scopes are ``any`` or empty is left out (it fits every scope)."""
    out: dict[str, dict[str, list[str]]] = {}
    for kind, rel in _SOURCES.items():
        table: dict[str, list[str]] = {}
        path = Path(game_dir) / rel
        if path.exists():
            name = None
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"^## (\w+)\s*$", line)
                if m:
                    name = m.group(1)
                    continue
                m = re.match(r"^\* Supported Scopes:\s*(.*)$", line)
                if m and name:
                    scopes = [s.strip() for s in m.group(1).split(",") if s.strip()]
                    if scopes and "any" not in scopes and name not in table:
                        table[name] = sorted(scopes)
                    name = None
        out[kind] = dict(sorted(table.items()))
    return out


def load_snapshot(path: Path = SNAPSHOT) -> dict[str, dict[str, list[str]]]:
    return json.loads(path.read_text(encoding="utf-8"))


def write_snapshot(game_dir: Path, path: Path = SNAPSHOT) -> dict:
    table = doc_scopes(game_dir)
    path.write_text(json.dumps(table, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    return table


@dataclass(frozen=True)
class Finding:
    line: int
    kind: str          # trigger | effect
    name: str
    scope: str
    supported: tuple[str, ...]
    #: Set when ``name`` is a scripted trigger or effect of the playset (``check(...,
    #: scripted=)``): the first keyword inside it that cannot run in ``scope``. ``supported`` is
    #: then the scopes its body runs clean in.
    via: str = ""
    #: The scripted trigger or effect is wrong in every scope (the mod's own error, also when
    #: the mod calls it), not in the scope this script calls it in.
    mod_own: bool = False

    def __str__(self) -> str:
        where = f" (through {self.via})" if self.via else ""
        if self.mod_own:
            return (f"line {self.line}: {self.kind} {self.name} in {self.scope} scope{where}: "
                    "wrong in every scope, the mod's own")
        return (f"line {self.line}: {self.kind} {self.name} in {self.scope} scope{where} "
                f"(supported: {', '.join(self.supported) or 'none'})")


def _tree(text: str) -> list:
    """Entries ``(key, value, line)``, value a string or a list of entries; bare values are
    skipped (they change no scope and are no keyword)."""
    root: list = []
    stack = [root]
    key = None
    key_line = 0
    op = False
    line, upto = 1, 0
    for m in _TOKEN.finditer(text):
        token = m.group(0)
        if token[0] == "#":
            continue
        if token == "{":
            block: list = []
            stack[-1].append((key if op else None, block, key_line))
            key, op = None, False
            stack.append(block)
        elif token == "}":
            key, op = None, False
            if len(stack) > 1:
                stack.pop()
        elif token in _OPERATORS:
            op = key is not None
        elif key is not None and op:
            stack[-1].append((key, token, key_line))
            key, op = None, False
        else:
            key, op = token, False
            line += text.count("\n", upto, m.start())
            upto = m.start()
            key_line = line
    return root


def _opens(key: str, stack: list, named: dict[str, str] | None = None) -> tuple[bool, str | None, list]:
    """Whether ``key = { ... }`` changes the scope, and to what (None: unknown) with the stack.
    ``named``: scopes a file type fixes for a word (``FROM`` in a project's ai_will_do)."""
    if named and key in named:
        return True, named[key], stack + [named[key]]
    if key in _KEEP:
        return False, None, stack         # NOT and AND look like country tags
    if key.isdigit():
        return True, "STATE", stack + ["STATE"]
    if _TAG.match(key):
        return True, "COUNTRY", stack + ["COUNTRY"]
    if key == "ROOT":
        return True, stack[0], stack + [stack[0]]
    if key == "THIS":
        return True, stack[-1], stack + [stack[-1]]
    if re.fullmatch(r"PREV(\.PREV)*", key):
        back = key.count("PREV")
        scope = stack[-1 - back] if len(stack) > back else None
        return True, scope, stack + [scope]
    if key in _TO:
        return True, _TO[key], stack + [_TO[key]]
    m = _ITERATOR.match(key)
    if m:
        noun = m.group(2)
        scope = ("COUNTRY" if noun.endswith("country") or noun.endswith("country_with_original_tag")
                 else "STATE" if noun.endswith("state") else None)
        return True, scope, stack + [scope]
    return False, None, stack


# --- the playset's scripted triggers and effects (mod scopes) -----------------------------------

#: Scopes a scripted trigger or effect's body is tried in first to tell the caller's error (the
#: body runs clean somewhere else) from the mod's own (it runs clean nowhere); every other scope
#: the documentation names is tried after them.
TRY_SCOPES = ("COUNTRY", "STATE", "CHARACTER")
#: How deep calls are followed (scripted effects calling scripted effects).
MAX_DEPTH = 12


def scripted_definitions(files: Iterable[tuple[str, str]]) -> dict[str, dict[str, list]]:
    """``{"trigger": {name: body}, "effect": {name: body}}`` from ``(kind, text)`` pairs, kind
    ``trigger`` (common/scripted_triggers) or ``effect`` (common/scripted_effects); a later
    definition wins, as the game loads them."""
    out: dict[str, dict[str, list]] = {"trigger": {}, "effect": {}}
    for kind, text in files:
        for key, value, _line in _tree(text):
            if key and isinstance(value, list):
                out[kind][key] = value
    return out


def playset_scripted(playset) -> dict[str, dict[str, list]]:
    """The scripted triggers and effects a playset loads (install then mods, overrides
    applied); read only."""
    files: list[tuple[str, str]] = []
    for kind, folder in (("trigger", "common/scripted_triggers"), ("effect", "common/scripted_effects")):
        for path in playset.layered(folder):
            try:
                files.append((kind, Path(path).read_text(encoding="utf-8-sig", errors="replace")))
            except OSError:
                continue
    return scripted_definitions(files)


_MEMOS: list[tuple[object, object, dict]] = []


def _memo_for(scripted, table) -> dict:
    """A memo of scripted bodies' findings shared by every ``check`` on the same definitions and
    table (the atlas checks thousands of presses against one playset)."""
    if not scripted:
        return {}
    for owner, tab, memo in _MEMOS:
        if owner is scripted and tab is table:
            return memo
    _MEMOS[:] = _MEMOS[-3:]
    memo: dict = {}
    _MEMOS.append((scripted, table, memo))
    return memo


def _try_scopes(table) -> tuple[str, ...]:
    """Every scope a keyword of the table supports, country, state and character first."""
    seen = {s for kind in table.values() for scopes in kind.values() for s in scopes}
    return tuple(dict.fromkeys([*TRY_SCOPES, *sorted(seen)]))


def check(text: str, root: str = "COUNTRY", context: str = "effect",
          table: dict[str, dict[str, list[str]]] | None = None, *,
          definitions: bool = False, scripted: dict[str, dict[str, list]] | None = None) -> list[Finding]:
    """Every trigger or effect in ``text`` used in a scope its documentation does not support.
    ``root``: ROOT's scope (a scripted effect run from ``on_weekly_<TAG>`` is the country);
    ``context``: whether the top level holds effects or triggers; ``definitions``: the text is a
    file of scripted effects or triggers (``name = { body }`` each), and the bodies are walked.

    ``scripted`` (``playset_scripted``): a call to one of the playset's scripted triggers or
    effects is followed into its body, in the scope of the call (ROOT and PREV kept, as the game
    does). A keyword in it that cannot run there is reported once, at the call, with ``via``
    naming it; ``supported`` lists the scopes the body runs clean in, and ``mod_own`` is set when
    there are none (the mod's own error, whoever calls it)."""
    table = table if table is not None else load_snapshot()
    scripted = scripted or {}
    found: list[Finding] = []
    memo = _memo_for(scripted, table)
    active: set[str] = set()
    cuts = [0]
    tries = _try_scopes(table)

    def body_of(key: str, ctx: str) -> tuple[str, list] | None:
        for kind in (ctx, "effect" if ctx == "trigger" else "trigger"):
            body = scripted.get(kind, {}).get(key)
            if body is not None:
                return kind, body
        return None

    def inside(key: str, kind: str, body: list, stack: list) -> list[Finding]:
        """Findings inside a scripted body walked in ``stack``."""
        memo_key = (key, kind, tuple(stack))
        if memo_key in memo:
            return memo[memo_key]
        if key in active or len(active) >= MAX_DEPTH:
            cuts[0] += 1        # a cycle or the depth limit: this walk is partial
            return []
        before = cuts[0]
        active.add(key)
        sink: list[Finding] = []
        try:
            walk(body, list(stack), kind, sink)
        finally:
            active.discard(key)
        if cuts[0] == before:   # a walk cut short below is never kept: it depends on the order
            memo[memo_key] = sink
        return sink

    def call(key: str, value, line: int, stack: list, ctx: str, sink: list) -> None:
        scope = stack[-1]
        if scope is None or not (value in ("yes", "no") or isinstance(value, list)):
            return
        hit = body_of(key, ctx)
        if hit is None:
            return
        kind, body = hit
        inner = inside(key, kind, body, stack)
        if not inner:
            return
        first = inner[0]
        clean = tuple(s for s in tries
                      if not inside(key, kind, body, [stack[0], s] if len(stack) > 1 else [s]))
        via = f"{first.kind} {first.name} in {first.scope} scope"
        if first.via:
            via = f"{first.name} > {first.via}"
        sink.append(Finding(line, kind, key, scope, clean, via=via, mod_own=not clean))

    def walk(entries, stack: list, ctx: str, sink: list) -> None:
        scope = stack[-1]
        for key, value, line in entries:
            if key is None:
                if isinstance(value, list):
                    walk(value, stack, ctx, sink)
                continue
            supported = table.get(ctx, {}).get(key)
            if supported and scope is not None and scope not in supported:
                sink.append(Finding(line, ctx, key, scope, tuple(supported)))
            elif supported is None and scripted:
                call(key, value, line, stack, ctx, sink)
            if not isinstance(value, list):
                continue
            if key in _WEIGHTED:
                # each weight's block holds effects in the same scope
                for _w, block, _l in value:
                    if isinstance(block, list):
                        walk(block, stack, ctx, sink)
                continue
            changes, _new, inner = _opens(key, stack)
            if changes:
                m = _ITERATOR.match(key)
                body = "trigger" if (m and m.group(1) in ("any", "all")) else ctx
                walk(value, inner, body, sink)
            elif key in _KEEP:
                walk(value, stack, _KEEP[key] or ctx, sink)
            # anything else (a parameter block, a scripted effect, FROM, var:x): not followed
            # here (a scripted one is followed by ``call`` when ``scripted`` is given)

    tree = _tree(text)
    if definitions:
        for _key, value, _line in tree:
            if isinstance(value, list):
                walk(value, [root], context, found)
    else:
        walk(tree, [root], context, found)
    return found


def check_scripted_effects(text: str, root: str = "COUNTRY") -> list[Finding]:
    """A ``common/scripted_effects`` file whose effects run in ``root``'s scope."""
    return check(text, root, "effect", definitions=True)


# --- special project files (#547) ---------------------------------------------------------------

#: The scope the game calls "Special Project" (error.log: "Invalid Scope, supported: Country,
#: provided: Special Project"). No trigger of the snapshot lists it, so any trigger with a
#: scope list is reported in it.
SPECIAL_PROJECT = "SPECIAL_PROJECT"
#: A project's ai_will_do as 1.20 runs it: ROOT is the country (every ai_will_do of the install's
#: project files says ``ROOT = { tag = GER }``, ``ROOT = { is_major = no }``...), FROM the project
#: (rehearsals 8 and 9: ``FROM = { has_country_flag = ... }`` was "Invalid Scope ... provided:
#: Special Project" 161 and 68 times), and THIS unknown. projects/documentation.md's "FROM =
#: country" is wrong there.
AI_WILL_DO_ROOT, AI_WILL_DO_NAMED = "COUNTRY", {"FROM": SPECIAL_PROJECT}
#: The keys of a prototype reward's ``option = { }`` (common/special_projects/prototype_rewards/
#: documentation.md, 1.20: token, default, narrative, iteration_output). Anything else is
#: "Unexpected token" at load (rehearsals 8 and 9: ai_chance, 144 times).
OPTION_KEYS = ("default", "iteration_output", "narrative", "token")
#: A weight block's own keys (base, factor, add) and its modifiers, which hold triggers.
_WEIGHT_KEYS = {"base", "factor", "add"}


def option_keys_from_docs(game_dir: Path) -> tuple[str, ...]:
    """The keys the install's prototype reward documentation gives an ``option = { }``."""
    path = Path(game_dir) / "common/special_projects/prototype_rewards/documentation.md"
    text = path.read_text(encoding="utf-8", errors="replace")
    keys: set[str] = set()

    def collect(entries) -> None:
        for key, value, _line in entries:
            if key == "option" and isinstance(value, list):
                keys.update(k for k, _v, _l in value if k)
            elif isinstance(value, list):
                collect(value)

    collect(_tree(text.replace("[...]", "").replace("...", "")))
    return tuple(sorted(keys))


def _weight_walk(entries, stack: list, named: dict[str, str], table, found: list[Finding]) -> None:
    """A weight block (``ai_will_do``): its modifiers' triggers in the block's scope."""
    for key, value, _line in entries:
        if key == "modifier" and isinstance(value, list):
            inner = [e for e in value if e[0] not in _WEIGHT_KEYS]
            found += _walk_triggers(inner, stack, named, table)


def _walk_triggers(entries, stack: list, named: dict[str, str], table) -> list[Finding]:
    found: list[Finding] = []

    def walk(entries, stack: list) -> None:
        scope = stack[-1]
        for key, value, line in entries:
            if key is None:
                continue
            supported = table.get("trigger", {}).get(key)
            if supported and scope is not None and scope not in supported:
                found.append(Finding(line, "trigger", key, scope, tuple(supported)))
            if not isinstance(value, list):
                continue
            changes, _new, inner = _opens(key, stack, named)
            if changes:
                walk(value, inner)
            elif key in _KEEP:
                walk(value, stack)

    walk(entries, stack)
    return found


def check_special_projects(text: str, table: dict[str, dict[str, list[str]]] | None = None) -> list[Finding]:
    """A ``common/special_projects/projects`` file: every trigger of a project's ai_will_do used in
    a scope its documentation does not list, with ROOT the country and FROM the project
    (``AI_WILL_DO_*``), and every key of a prototype reward option that is not an option key
    (``OPTION_KEYS``; kind "key", scope "option")."""
    table = table if table is not None else load_snapshot()
    found: list[Finding] = []
    tree = _tree(text)
    for _ident, body, _line in tree:
        if not isinstance(body, list):
            continue
        for key, value, _l in body:
            if key == "ai_will_do" and isinstance(value, list):
                _weight_walk(value, [AI_WILL_DO_ROOT, None], AI_WILL_DO_NAMED, table, found)
            elif key == "unique_prototype_rewards" and isinstance(value, list):
                for _r, reward, _rl in value:
                    if isinstance(reward, list):
                        found += _reward_walk(reward, table)
        if any(k in ("option", "weight", "threshold") for k, _v, _l in body):
            found += _reward_walk(body, table)          # a generic reward file's reward
    found += check_option_keys(text)
    return sorted(found, key=lambda f: f.line)


#: A prototype reward's ``weight``: ROOT (and THIS) the project, FROM the country
#: (prototype_rewards/documentation.md; 1.20's generic_nuclear_prototype_rewards.txt weighs
#: ``FROM = { NOT = { has_government = fascism } }``). An option's ``country_effects``: the country,
#: FROM the project (the same file: ``FROM = { add_project_progress_ratio = ... }``) (#554).
REWARD_WEIGHT_ROOT, REWARD_WEIGHT_NAMED = SPECIAL_PROJECT, {"FROM": "COUNTRY"}
COUNTRY_EFFECTS_ROOT, COUNTRY_EFFECTS_NAMED = "COUNTRY", {"FROM": SPECIAL_PROJECT}


def _reward_walk(body, table) -> list[Finding]:
    """One reward's weight triggers and its options' country_effects, in their scopes."""
    found: list[Finding] = []
    for key, value, _l in body:
        if key == "weight" and isinstance(value, list):
            _weight_walk(value, [REWARD_WEIGHT_ROOT], REWARD_WEIGHT_NAMED, table, found)
        elif key == "option" and isinstance(value, list):
            for ok, ov, _ol in value:
                if ok == "iteration_output" and isinstance(ov, list):
                    for ck, cv, _cl in ov:
                        if ck == "country_effects" and isinstance(cv, list):
                            found += _walk_effects(cv, [COUNTRY_EFFECTS_ROOT], COUNTRY_EFFECTS_NAMED,
                                                   table)
    return found


def _walk_effects(entries, stack: list, named: dict[str, str], table) -> list[Finding]:
    """Effects (and the triggers of their limits) in ``stack``'s scope, ``named`` fixing words."""
    found: list[Finding] = []

    def walk(entries, stack: list, ctx: str) -> None:
        scope = stack[-1]
        for key, value, line in entries:
            if key is None:
                continue
            supported = table.get(ctx, {}).get(key)
            if supported and scope is not None and scope not in supported:
                found.append(Finding(line, ctx, key, scope, tuple(supported)))
            if not isinstance(value, list):
                continue
            if key in _WEIGHTED:
                for _w, block, _l in value:
                    if isinstance(block, list):
                        walk(block, stack, ctx)
                continue
            changes, _new, inner = _opens(key, stack, named)
            if changes:
                walk(value, inner, ctx)
            elif key in _KEEP:
                walk(value, stack, _KEEP[key] or ctx)

    walk(entries, stack, "effect")
    return found


def check_option_keys(text: str) -> list[Finding]:
    """Every key of an ``option = { }`` (a prototype reward's) that is not in ``OPTION_KEYS``."""
    found: list[Finding] = []

    def walk(entries) -> None:
        for key, value, _line in entries:
            if not isinstance(value, list):
                continue
            if key == "option":
                for k, _v, ln in value:
                    if k and k not in OPTION_KEYS:
                        found.append(Finding(ln, "key", k, "option", OPTION_KEYS))
            walk(value)

    walk(_tree(text))
    return found
