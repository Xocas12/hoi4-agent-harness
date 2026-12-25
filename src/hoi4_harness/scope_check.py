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

    def __str__(self) -> str:
        return (f"line {self.line}: {self.kind} {self.name} in {self.scope} scope "
                f"(supported: {', '.join(self.supported)})")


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


def _opens(key: str, stack: list) -> tuple[bool, str | None, list]:
    """Whether ``key = { ... }`` changes the scope, and to what (None: unknown) with the stack."""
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


def check(text: str, root: str = "COUNTRY", context: str = "effect",
          table: dict[str, dict[str, list[str]]] | None = None, *,
          definitions: bool = False) -> list[Finding]:
    """Every trigger or effect in ``text`` used in a scope its documentation does not support.
    ``root``: ROOT's scope (a scripted effect run from ``on_weekly_<TAG>`` is the country);
    ``context``: whether the top level holds effects or triggers; ``definitions``: the text is a
    file of scripted effects or triggers (``name = { body }`` each), and the bodies are walked."""
    table = table if table is not None else load_snapshot()
    found: list[Finding] = []

    def walk(entries, stack: list, ctx: str) -> None:
        scope = stack[-1]
        for key, value, line in entries:
            if key is None:
                if isinstance(value, list):
                    walk(value, stack, ctx)
                continue
            supported = table.get(ctx, {}).get(key)
            if supported and scope is not None and scope not in supported:
                found.append(Finding(line, ctx, key, scope, tuple(supported)))
            if not isinstance(value, list):
                continue
            if key in _WEIGHTED:
                # each weight's block holds effects in the same scope
                for _w, block, _l in value:
                    if isinstance(block, list):
                        walk(block, stack, ctx)
                continue
            changes, _new, inner = _opens(key, stack)
            if changes:
                m = _ITERATOR.match(key)
                body = "trigger" if (m and m.group(1) in ("any", "all")) else ctx
                walk(value, inner, body)
            elif key in _KEEP:
                walk(value, stack, _KEEP[key] or ctx)
            # anything else (a parameter block, a scripted effect, FROM, var:x): not followed

    tree = _tree(text)
    if definitions:
        for _key, value, _line in tree:
            if isinstance(value, list):
                walk(value, [root], context)
    else:
        walk(tree, [root], context)
    return found


def check_scripted_effects(text: str, root: str = "COUNTRY") -> list[Finding]:
    """A ``common/scripted_effects`` file whose effects run in ``root``'s scope."""
    return check(text, root, "effect", definitions=True)
