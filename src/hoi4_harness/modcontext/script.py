"""An order-preserving reader for Clausewitz script, for conditions.

``adapters.savegame.parse_clausewitz`` returns a dict: fine for ids, but it merges
repeated keys and drops the comparison operator, and a decision's ``available``
block has to survive both -- it is read back as text for the player, and written
into a console effect as a guard. So this keeps every entry, in file order, as a
``(key, operator, value)`` tuple whose value is a string or a list of entries.
A bare value inside a block (``{ GER ITA }``) has the key ``None``.

It reads what the game reads and nothing more: comments are cut, a quoted string
is one token, ``@variables`` and ``[...]`` inline maths are left as written.
"""

from __future__ import annotations

import re

Node = tuple  # (key | None, operator, str | list[Node])

_TOKEN = re.compile(r'"[^"\n]*"?|#[^\n]*|[{}]|<=|>=|!=|[=<>]|[^\s{}=<>"#]+')
_OPERATORS = {"=", "<", ">", "<=", ">=", "!="}
_PLAIN = re.compile(r"^[\w.\-:@\[\]/$|]+$")


def parse(text: str) -> list[Node]:
    root: list[Node] = []
    stack = [root]
    current = root
    key: str | None = None
    op = ""
    for token in _TOKEN.findall(text):
        head = token[0]
        if head == "#":
            continue
        if token == "{":
            block: list[Node] = []
            if key is not None:
                current.append((key, op or "=", block))
                key, op = None, ""
            else:
                current.append((None, "", block))
            stack.append(block)
            current = block
        elif token == "}":
            if key is not None:
                current.append((None, "", key))
                key, op = None, ""
            if len(stack) > 1:
                stack.pop()
                current = stack[-1]
        elif token in _OPERATORS:
            if key is not None:
                op = token
        else:
            value = token[1:-1] if head == '"' and token.endswith('"') and len(token) > 1 else token
            if key is not None and op:
                current.append((key, op, value))
                key, op = None, ""
            else:
                if key is not None:
                    current.append((None, "", key))
                key = value
    if key is not None:
        current.append((None, "", key))
    return root


def entries(nodes, key: str) -> list[Node]:
    return [n for n in nodes if n[0] == key]


def get(nodes, key: str, default=None):
    """The first value of ``key`` (a string, or a list of entries for a block)."""
    for n in nodes:
        if n[0] == key:
            return n[2]
    return default


def text(nodes, key: str, default: str | None = None) -> str | None:
    value = get(nodes, key)
    return value if isinstance(value, str) else default


def block(nodes, key: str) -> list[Node] | None:
    value = get(nodes, key)
    return value if isinstance(value, list) else None


def blocks(nodes, key: str) -> list[list[Node]]:
    return [n[2] for n in nodes if n[0] == key and isinstance(n[2], list)]


def bare(nodes) -> list[str]:
    """The bare values of a block (``{ GER ITA }`` gives ``['GER', 'ITA']``)."""
    return [n[2] for n in nodes if n[0] is None and isinstance(n[2], str)]


def number(raw) -> float | None:
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError):
        return None


#: What the screen may charge differently from the cost in the definition.
COST_MODIFIER_NOTE = ("cost modifiers (the base cost is charged; the screen may charge more or "
                      "less where the country has a cost modifier: {names})")


# --- writing -----------------------------------------------------------------


def _atom(value: str) -> str:
    return value if _PLAIN.match(value) else f'"{value}"'


def inline(nodes) -> str:
    """The entries as one line of script, as the console takes it."""
    parts = []
    for key, op, value in nodes:
        if isinstance(value, list):
            body = f"{{ {inline(value)} }}" if value else "{ }"
            parts.append(body if key is None else f"{key} {op} {body}")
        else:
            parts.append(_atom(value) if key is None else f"{key} {op} {_atom(value)}")
    return " ".join(parts)


def mentions(nodes, words: set[str]) -> bool:
    """Whether any key or value, at any depth, is one of ``words``."""
    for key, _op, value in nodes:
        if key in words:
            return True
        if isinstance(value, list):
            if mentions(value, words):
                return True
        elif value in words:
            return True
    return False


# --- reading it as a player would -------------------------------------------

_SCOPE_WORDS = {"NOT": "not", "OR": "or", "AND": "and"}
_SKIP = ("tooltip", "custom_tooltip")
#: Blocks whose entries must all hold (like the top level).
_ALL = ("AND", "hidden_trigger", "custom_trigger_tooltip", "limit")
_CHAIN = ("if", "else_if", "ELSE_IF", "else", "ELSE")


def _items(nodes: list, depth: int) -> list[str]:
    """Each entry of a block read as a person would, an ``if``/``else_if``/``else`` chain kept as
    one item: ``if = { limit = { tag = SPR } NOT = { has_idea = X } }`` is "if tag SPR: not
    has_idea X", not the two conditions "tag SPR, not has_idea X" (rehearsal 8, #427)."""
    out: list[str] = []
    chain: list[str] = []
    for node in nodes:
        key = node[0]
        if key in _SKIP:
            continue
        if key in _CHAIN and isinstance(node[2], list):
            if key == "if" and chain:
                out.append("(" + "; ".join(chain) + ")")
                chain = []
            limit = next((v for k, _o, v in node[2] if k == "limit" and isinstance(v, list)), [])
            rest = [n for n in node[2] if n[0] != "limit" and n[0] not in _SKIP]
            then = _all(rest, depth + 1) or "nothing"
            if key in ("else", "ELSE"):
                chain.append(f"else: {then}")
            else:
                word = "if" if key == "if" else "else if"
                chain.append(f"{word} {_all(limit, depth + 1) or 'always'}: {then}")
            continue
        if chain:
            out.append("(" + "; ".join(chain) + ")")
            chain = []
        out.append(_readable_node(node, depth))
    if chain:
        out.append("(" + "; ".join(chain) + ")")
    return out


def _all(nodes: list, depth: int) -> str:
    """Entries that must all hold: a bare comma list at the top, ``(a and b)`` inside another
    clause, so an AND inside an OR never reads as a list of separate needs."""
    inner = _items(nodes, depth)
    if len(inner) <= 1 or depth == 0:
        return ", ".join(inner)
    return "(" + " and ".join(inner) + ")"


def _readable_node(node: Node, depth: int) -> str:
    key, op, value = node
    if key is None:
        return value if isinstance(value, str) else "(...)"
    if isinstance(value, list):
        if key in ("OR", "NOR", "NOT", "NAND"):
            inner = _items(value, depth + 1)
            if key == "NOT" and len(inner) == 1:
                return "not " + inner[0]
            if key in ("NOT", "NOR"):
                # NOT = { a b } holds when none of them does (it is NOR, not "not all")
                return "none of (" + ", ".join(inner) + ")"
            if key == "NAND":
                return "not all of (" + ", ".join(inner) + ")"
            return "(" + " or ".join(inner) + ")"
        if key in _ALL or key in _CHAIN:
            return _all(value, depth) if key in _ALL else ", ".join(_items([node], depth))
        if key == "count_triggers":
            amount = next((v for k, _o, v in value if k == "amount"), "?")
            inner = _items([n for n in value if n[0] != "amount"], depth + 1)
            return f"at least {amount} of (" + ", ".join(inner) + ")"
        if depth >= 3:
            return f"{key}{{...}}"
        inner = ", ".join(_items(value, depth + 1))
        return f"{key}{{{inner}}}"
    if op == "=" and value == "yes":
        return key
    if op == "=" and value == "no":
        return f"not {key}"
    return f"{key} {value}" if op == "=" else f"{key} {op} {value}"


def readable(nodes, limit: int = 6, width: int = 160) -> str:
    """A condition block as a short sentence: ``tag GER, not has_war, (a or b)``.

    The top-level entries all must hold (commas); ``OR``, ``NOT`` (none of), ``AND`` inside
    either, ``count_triggers`` and ``if``/``else`` chains keep their structure. Only the first
    ``limit`` entries are written out and the rest counted, so a forty-line ``available``
    becomes a line a person can take in."""
    nodes = [n for n in nodes if n[0] not in _SKIP]
    shown = _items(nodes[:limit], 0)
    text_ = ", ".join(shown)
    if len(nodes) > limit:
        text_ += f", +{len(nodes) - limit} more"
    if len(text_) > width:
        text_ = text_[: width - 3].rstrip(", ") + "..."
    return text_


def dlc_truth(nodes, dlcs) -> bool | None:
    """Whether ``has_dlc`` tests alone decide a condition block, for the active set ``dlcs``
    (a collection of DLC names, or None when it is not known).

    True or False when they decide it, None when anything else could (a tag, a flag, a
    state of the game) or when ``dlcs`` is None. Every other trigger counts as unknown, so
    ``OR = { tag = X has_dlc = "D" }`` is never False just because D is off, and
    ``AND = { tag = X has_dlc = "D" }`` is False when D is off whatever the tag is. ``NOT``
    with several entries is a NOR, as in the game. """
    if dlcs is None:
        return None
    return _dlc_and(nodes, dlcs)


def _dlc_and(nodes, dlcs) -> bool | None:
    verdicts = [_dlc_node(n, dlcs) for n in nodes]
    if any(v is False for v in verdicts):
        return False
    if all(v is True for v in verdicts):
        return True            # an empty block holds
    return None


def _dlc_or(nodes, dlcs) -> bool | None:
    verdicts = [_dlc_node(n, dlcs) for n in nodes]
    if any(v is True for v in verdicts):
        return True
    return False if verdicts and all(v is False for v in verdicts) else None


def _dlc_node(node: Node, dlcs) -> bool | None:
    key, _op, value = node
    if key == "has_dlc" and isinstance(value, str):
        return value in dlcs
    if not isinstance(value, list):
        return None
    if key in ("AND", "hidden_trigger"):
        return _dlc_and(value, dlcs)
    if key == "OR":
        return _dlc_or(value, dlcs)
    if key == "NOT":
        inner = _dlc_or(value, dlcs)
        return None if inner is None else not inner
    return None


def tag_truth(nodes, tag: str, dlcs=None) -> bool | None:
    """Whether a condition block holds for country ``tag``, going by the tag
    tests alone: True or False when they decide it, None when anything else
    could. Used to tell which decisions a country can ever have.

    With ``dlcs`` (the active DLC names) a ``has_dlc`` test that is False for them
    rules the block out; one that holds says nothing about the country, so it is
    skipped rather than counted as a tag match."""
    if dlcs is not None and _dlc_and(nodes, dlcs) is False:
        return False
    verdicts = [_node_truth(n, tag, dlcs) for n in nodes
                if dlcs is None or _dlc_node(n, dlcs) is not True]
    if any(v is False for v in verdicts):
        return False
    if verdicts and all(v is True for v in verdicts):
        return True
    return None


def _node_truth(node: Node, tag: str, dlcs=None) -> bool | None:
    key, _op, value = node
    if dlcs is not None:
        by_dlc = _dlc_node(node, dlcs)
        if by_dlc is not None:
            return False if by_dlc is False else None   # a DLC that is on says nothing of the tag
    if key in ("tag", "original_tag") and isinstance(value, str) and re.fullmatch(r"[A-Z][A-Z0-9]{2}", value):
        return value == tag
    if key == "always" and isinstance(value, str):
        return value == "yes"
    if not isinstance(value, list):
        return None
    if key in ("AND", "hidden_trigger"):
        return tag_truth(value, tag, dlcs)
    if key == "OR":
        verdicts = [_node_truth(n, tag, dlcs) for n in value]
        if any(v is True for v in verdicts):
            return True
        return False if verdicts and all(v is False for v in verdicts) else None
    if key == "NOT":
        inner = tag_truth(value, tag, dlcs)
        return None if inner is None else not inner
    return None


def dlc_names(nodes) -> list[str]:
    """The DLC names a condition block tests with ``has_dlc``, in order, without repeats."""
    found: list[str] = []

    def walk(items) -> None:
        for key, _op, value in items:
            if key == "has_dlc" and isinstance(value, str):
                if value not in found:
                    found.append(value)
            elif isinstance(value, list):
                walk(value)

    walk(nodes)
    return found


def holds(nodes, tag: str, dlcs) -> bool | None:
    """Whether a block of conditions holds for country ``tag`` with ``dlcs`` active, going by
    tag tests, ``has_dlc`` and ``always`` alone: True or False when they decide it, None when
    another trigger could. An empty block holds. (``tag_truth`` answers a different question:
    whether the *tag* alone rules a country out.) ``NOT`` with several entries is a NOR."""
    verdicts = [_holds_node(n, tag, dlcs) for n in nodes]
    if any(v is False for v in verdicts):
        return False
    return True if all(v is True for v in verdicts) else None


def _holds_node(node: Node, tag: str, dlcs) -> bool | None:
    key, _op, value = node
    if key in ("tag", "original_tag") and isinstance(value, str) and re.fullmatch(r"[A-Z][A-Z0-9]{2}", value):
        return value == tag
    if key == "has_dlc" and isinstance(value, str):
        return None if dlcs is None else value in dlcs
    if key == "always" and isinstance(value, str):
        return value == "yes"
    if not isinstance(value, list):
        return None
    if key in ("AND", "hidden_trigger"):
        return holds(value, tag, dlcs)
    if key == "OR":
        verdicts = [_holds_node(n, tag, dlcs) for n in value]
        if any(v is True for v in verdicts):
            return True
        return False if verdicts and all(v is False for v in verdicts) else None
    if key == "NOT":
        verdicts = [_holds_node(n, tag, dlcs) for n in value]
        if any(v is True for v in verdicts):
            return False
        return True if all(v is False for v in verdicts) else None
    return None
