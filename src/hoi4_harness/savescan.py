"""Small, fast reads of one block of a text save, for the plugin views.

A 1939 save is 70 MB. The views here need a handful of blocks from it (one country's politics,
its ``nukes``, the ``faction_system``, the ``game_rules``), so instead of parsing everything the
save is searched by its layout, which is how the game writes it (checked on a 1.20 autosave of
1939, 12-16):

* top-level blocks open at column 0: ``faction_system={``;
* countries sit one tab deep in ``countries={ ... }``, which ends where the first top-level
  ``faction={`` starts; their order is the country index the per-country arrays use
  (``faction_system.countries`` index 1 is the first country, GER in a vanilla game);
* a country's own blocks are two tabs deep: ``\\t\\tpolitics={``, ``\\t\\tnukes={``.

Only the block found is brace-matched and parsed. The last save read is kept, so the views a
model opens in one round of looking share one read of the file.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import gencache, hooks
from .adapters import savegame as sg
from .loctext import file_keys, strip_codes

_COUNTRY = re.compile(r"\n\t([A-Za-z0-9_]{3})=\{")
_COUNTRY_BODY = re.compile(r"\t([A-Za-z0-9_]{3})=\{")        # _COUNTRY from the line's tab on


class SaveScan:
    def __init__(self, text: str):
        # The game writes CRLF on Windows; the readers here (and world_full.Characters) match
        # line ends with ``$`` and ``\n``.
        self.text = sg.unix_text(text) if "\r\n" in text[:200] else text
        self._spans: dict[str, tuple[int, int]] | None = None
        self._order: list[str] = []
        self._chars = None
        self._parsed: dict[tuple, object] = {}

    # --- countries ------------------------------------------------------------------------

    def _index(self) -> None:
        if self._spans is not None:
            return
        self._spans = {}
        text = self.text
        start = text.find("\ncountries={")
        if start < 0:
            return
        end = text.find("\nfaction={", start)
        if end < 0:
            end = sg.matching_brace(text, start + len("\ncountries="))
        lines = sg.line_matches(text, _COUNTRY_BODY, "\t", start, end, lead=1)      # #637
        if lines is not None:
            found = [(m.start() - 1, m.group(1)) for m in lines]
        else:
            found = [(m.start(), m.group(1)) for m in _COUNTRY.finditer(text, start, end)]
        for i, (begin, tag) in enumerate(found):
            stop = found[i + 1][0] if i + 1 < len(found) else end
            self._spans.setdefault(tag, (begin, stop))
            self._order.append(tag)

    def order(self) -> list[str]:
        """Tags in the save's order: the country with index ``n`` is ``order()[n - 1]``."""
        self._index()
        return list(self._order)

    def tag_of(self, index) -> str | None:
        try:
            n = int(index)
        except (TypeError, ValueError):
            return None
        order = self.order()
        return order[n - 1] if 1 <= n <= len(order) else None

    def has_country(self, tag: str) -> bool:
        self._index()
        return tag in (self._spans or {})

    def country(self, tag: str, key: str) -> dict | None:
        """``countries.<tag>.<key>`` parsed, or None."""
        cache = ("country", tag, key)
        if cache in self._parsed:
            return self._parsed[cache]
        self._index()
        span = (self._spans or {}).get(tag)
        out = None
        if span:
            needle = f"\n\t\t{key}="
            at = self.text.find(needle, span[0], span[1])
            if at >= 0:
                brace = at + len(needle)
                if self.text.startswith("{", brace):
                    end = sg.matching_brace(self.text, brace)
                    out = sg.parse_clausewitz(self.text[brace + 1:end - 1])
        self._parsed[cache] = out
        return out

    def country_value(self, tag: str, key: str) -> str | None:
        """A plain ``\\t\\tkey=value`` of a country (``stability=0.7``)."""
        self._index()
        span = (self._spans or {}).get(tag)
        if not span:
            return None
        m = re.compile(rf"\n\t\t{re.escape(key)}=\"?([^\s\"{{]+)").search(self.text, span[0], span[1])
        return m.group(1) if m else None

    # --- top level ------------------------------------------------------------------------

    def tops(self, key: str) -> list[dict]:
        """Every top-level ``key={ ... }`` parsed (``faction`` appears once per faction)."""
        cache = ("top", key)
        if cache in self._parsed:
            return self._parsed[cache]
        out = []
        for _line, brace in sg._root_blocks(self.text, key):
            end = sg.matching_brace(self.text, brace)
            block = sg.parse_clausewitz(self.text[brace + 1:end - 1])
            out.append(block)
        self._parsed[cache] = out
        return out

    def top(self, key: str) -> dict | None:
        found = self.tops(key)
        return found[0] if found else None

    def characters(self):
        if self._chars is None:
            from .world_full import Characters

            self._chars = Characters(self.text)
        return self._chars


#: save (hooks.save_stamp) -> its scan, for hooks.SAVES_KEPT saves. A scan holds its save's
#: text: the one before the current save goes when the watch has read that (hooks.settle).
_SCANS: dict[tuple, SaveScan] = hooks.per_save({})


def of(ctx) -> SaveScan:
    """The scan of the context's save, reused for as long as the context's text is that save."""
    path = getattr(ctx, "save_path", None)
    if path is None:
        return SaveScan(ctx.text())
    # the save the context's text is, not the file's stat (#905)
    key = hooks.save_stamp(ctx) or (str(path), None, None)
    scan = _SCANS.get(key)
    if scan is None:
        scan = SaveScan(ctx.text())
        hooks.make_room(_SCANS, key)
        _SCANS[key] = scan
    return scan


# --- helpers the views share ------------------------------------------------------------------


def items(value) -> list:
    """A ``{ a b c }`` list, a ``{ {..} {..} }`` list, or a repeated key, as a list."""
    if isinstance(value, dict):
        return list(value["_items"]) if "_items" in value else ([value] if value else [])
    return sg._as_list(value)


def num(value, default: float = 0.0) -> float:
    found = sg._number(value)
    return default if found is None else found


def ident(value) -> str:
    return sg._ident(value)


_LOC_CACHE: dict[int, tuple[object, dict[str, str]]] = {}


def _all_loc(index) -> dict[str, str]:
    """Every English key of the playset (a later or ``replace/`` file wins, as in the game).
    One pass over the files, each file's lines from the generated-files cache
    (``loctext.file_keys``, #1005); a file that cannot be read has none."""
    found: dict[str, str] = {}
    try:
        paths = [p for p in index.playset.layered("localisation", "*.yml")
                 if "english" in p.as_posix().lower()]
    except (AttributeError, OSError):
        return found
    paths.sort(key=lambda p: "replace" in p.parent.parts)
    for path in paths:
        replacing = "replace" in path.parent.parts
        try:
            lines = file_keys(path)
        except OSError:
            continue
        for key, value in lines:
            if replacing or key not in found:
                found[key] = value
    gencache.flush()
    return found


def loc(index, keys) -> dict[str, str]:
    """English text for ``keys`` (missing ones map to ''); one level of ``$OTHER_KEY$`` is
    followed, as the game does for a trait that borrows another's name."""
    keys = {k for k in keys if k}
    if index is None or not keys:
        return {}
    held = _LOC_CACHE.get(id(index))
    if held is None or held[0] is not index:
        held = (index, _all_loc(index))
        _LOC_CACHE[id(index)] = held
    table = held[1]
    out = {}
    for key in keys:
        text = table.get(key, "")
        m = re.match(r"^\$([A-Za-z0-9_.]+)\$$", text)
        out[key] = table.get(m.group(1), "") if m else text
    return out


def clean(text: str) -> str:
    """Localisation markup out: colour codes, ``[Scope.GetName]``, ``$VAR$``, ``@TAG`` flags."""
    text = strip_codes(text)
    text = re.sub(r"\[[^\]]*\]|\$[^$]*\$", "...", text).replace("\\n", " ")
    text = re.sub(r"@[A-Z0-9]{3}\s*", "", text)
    return " ".join(text.split())


def name_of(index, key: str, fallback: str | None = None) -> str:
    text = clean(loc(index, [key]).get(key, "")) if index is not None else ""
    return text or (fallback if fallback is not None else key)


_GAME_CACHE: dict[tuple[int, str], tuple[object, object]] = {}


def cached(index, name: str, build):
    """``build(index)`` once per playset (game files do not change during a run)."""
    key = (id(index), name)
    held = _GAME_CACHE.get(key)
    if held is None or held[0] is not index:
        held = (index, build(index))
        _GAME_CACHE[key] = held
    return held[1]


def files(index, folder: str) -> list[Path]:
    if index is None:
        return []
    try:
        return [p for p in index.playset.layered(folder) if not p.name.startswith("_")]
    except (AttributeError, OSError):
        return []


def read(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


_HIDDEN = re.compile(r"\b(?:hidden_effect|hidden_trigger|hidden_modifier)\s*=\s*\{")
_COMMENT = re.compile(r"#[^\n]*")


def visible(script: str) -> str:
    """``script`` without its ``hidden_effect``/``hidden_trigger``/``hidden_modifier`` blocks:
    the game leaves them off the tooltip, so a player never reads them."""
    script = _COMMENT.sub("", script)
    out, at = [], 0
    for m in _HIDDEN.finditer(script):
        if m.start() < at:
            continue
        depth, i = 1, m.end()
        while i < len(script) and depth:
            depth += {"{": 1, "}": -1}.get(script[i], 0)
            i += 1
        out.append(script[at:m.start()])
        at = i
    out.append(script[at:])
    return "".join(out)


def inner(doc, start: int, end: int, key: str, limit: int = 400) -> str:
    """Every ``key = { ... }`` directly inside the block ``(start, end)`` of an event_steer._Doc,
    flattened to one line, hidden blocks left out (``visible``)."""
    from .event_steer import _flat

    return " ".join(_flat(visible(doc.text[x + 1:y]), limit) for x, y in doc.blocks(start + 1, end, key))
