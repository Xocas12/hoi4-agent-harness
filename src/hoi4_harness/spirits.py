"""National spirits as a player reads them: name, effects, days left, for any country.

The save lists each country's ideas (spirits and laws), its timed ideas with the days left, and its
dynamic modifiers (the spirits whose numbers move, like the Five-Year Plans) with their current
values. The game files give each idea's name, description and effects, and each dynamic modifier's
lines (``key = variable``) in the order the save's values come in. A player hovers any of these,
their own or on another country's diplomacy screen; ``Spirits`` gives the same.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import gencache
from .effect_words import NUMBERS_NOTE, words_for
from .event_steer import _Doc, _flat
from .loctext import strip_codes

#: Blocks of an idea that hold its effects (``allowed``/``visible``/``available`` only say who
#: may have it, ``on_add``/``on_remove`` run once).
EFFECT_BLOCKS = ("modifier", "targeted_modifier", "research_bonus", "equipment_bonus", "rule")
#: Lines of a dynamic modifier that are not modifiers (the save has no value for them).
NOT_MODIFIERS = ("icon", "attacker_modifier", "custom_modifier_tooltip", "valid_relation_trigger")
_LINE = re.compile(r"(?m)^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(-?[A-Za-z0-9_.@\-]+)")


@dataclass
class Idea:
    id: str
    category: str
    law: bool
    effects: str
    #: Dynamic modifiers: the effect keys in definition order (the save's values line up).
    keys: tuple[str, ...] = ()


#: The last catalogue read: (which files, as of when) -> ideas. The files are the game's and
#: the mods'; reading them took 3.5 s of every tree build, log-only ones included (#637).
_IDEAS_HELD: tuple | None = None


def _signature(paths) -> tuple:
    """Which versions of these files: path, modification time and size of each."""
    out = []
    for path in paths:
        try:
            stat = path.stat()
            out.append((str(path), stat.st_mtime_ns, stat.st_size))
        except OSError:
            out.append((str(path), None, None))
    return tuple(out)


def _ideas(index) -> dict[str, Idea]:
    """Every idea and dynamic modifier of the playset, read once per version of its files."""
    global _IDEAS_HELD
    ideas = list(index.playset.layered("common/ideas"))
    modifiers = list(index.playset.layered("common/dynamic_modifiers"))
    key = (_signature(ideas), _signature(modifiers))
    held = _IDEAS_HELD
    if held is None or held[0] != key:
        held = _IDEAS_HELD = (key, _read_ideas(ideas, modifiers))
    return dict(held[1])


def _cut(path) -> tuple[str, _Doc]:
    """A file's text and its brace structure; a file that cannot be read or cut is skipped."""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        return text, _Doc(text, strict=False)
    except (OSError, ValueError) as exc:
        raise gencache.Skip(str(path)) from exc


def _file_ideas(path) -> list[Idea]:
    """One ideas file's spirits and laws, in the file's order."""
    text, doc = _cut(path)
    found = []
    for a, b in doc.blocks(0, len(text), "ideas"):
        for category, ca, cb in _children(doc, a, b):
            law = doc.value(ca + 1, cb, "law") == "yes"
            for ident, ia, ib in _children(doc, ca, cb):
                parts = []
                for key in EFFECT_BLOCKS:
                    for x, y in doc.blocks(ia + 1, ib, key):
                        body = _flat(text[x + 1:y], 900)
                        if body:
                            parts.append(f"{key}: {body}")
                found.append(Idea(ident, category, law, " | ".join(parts)))
    return found


def _file_modifiers(path) -> list[Idea]:
    """One dynamic modifier file's entries, in the file's order."""
    text, doc = _cut(path)
    found = []
    for ident, a, b in _children(doc, -1, len(text)):
        lines = _top_lines(text[a + 1:b])
        lines = [(k, v) for k, v in lines if k not in NOT_MODIFIERS]
        keys = tuple(k for k, _v in lines)
        shown = " ".join(f"{k} = {v}" for k, v in lines)
        found.append(Idea(ident, "dynamic", False, "modifier: " + shown, keys))
    return found


def _read_ideas(ideas, modifiers) -> dict[str, Idea]:
    """The catalogue of these files; a later file of an id wins, a modifier over an idea. Each
    file's part is kept in the generated-files cache (#1005): reading the game's 7,389 took
    about 1.5 s of every responder's first read of a save."""
    out: dict[str, Idea] = {}
    for kind, paths, read in (("spirit_ideas", ideas, _file_ideas),
                              ("spirit_modifiers", modifiers, _file_modifiers)):
        for found in gencache.of_files(kind, paths, read):
            for idea in found:
                out[idea.id] = idea
    return out


def _top_lines(body: str) -> list[tuple[str, str]]:
    """``key = value`` lines directly in a block (not inside ``enable = { ... }`` and the like)."""
    out, depth = [], 0
    for raw in body.splitlines():
        line = raw.split("#", 1)[0]
        if depth == 0:
            m = _LINE.match(line)
            if m and "{" not in line:
                out.append((m.group(1), m.group(2)))
        depth += line.count("{") - line.count("}")
    return out


def _children(doc: _Doc, start: int, end: int):
    """``(key, open, close)`` for every ``key = { ... }`` directly inside ``(start, end)``."""
    pattern = re.compile(r"([A-Za-z0-9_.\-]+)\s*=\s*\{")
    want = doc.depth(start + 1) if start >= 0 else 0
    for m in pattern.finditer(doc.text, start + 1, end):
        brace = m.end() - 1
        if doc.depth_at.get(brace) == want + 1 and not doc.in_comment(m.start()):
            yield m.group(1), brace, doc.close[brace]


@dataclass
class Holding:
    """What a country has, from the save."""
    ideas: list[str]
    timed: dict[str, int]
    #: dynamic modifier id -> its current values, in the definition's order.
    dynamic: dict[str, list[float]]


class Spirits:
    """The spirit screens: ``lines`` for a country's government header, ``view`` for the look."""

    def __init__(self, index):
        self.index = index
        self._ideas: dict[str, Idea] | None = None
        self._loc: dict[str, str] = {}

    @property
    def ideas(self) -> dict[str, Idea]:
        if self._ideas is None:
            self._ideas = _ideas(self.index) if self.index is not None else {}
        return self._ideas

    def _names(self, ids) -> dict[str, str]:
        keys = {k for i in ids for k in (i, f"{i}_desc")}
        missing = keys - set(self._loc)
        if missing and self.index is not None:
            from .pathchoice import _localisation

            found = _localisation(self.index, missing)
            self._loc.update({k: found.get(k, "") for k in missing})
        return self._loc

    def _one(self, ident: str, holding: Holding | None = None, full: bool = False) -> dict:
        idea = self.ideas.get(ident)
        loc = self._names([ident])
        out = {"id": ident, "name": _clean(loc.get(ident, "")) or ident}
        if idea is not None:
            # Advisors, designers and concerns are ideas too: the kind says which.
            out["kind"] = ("law" if idea.law else "spirit"
                           if idea.category in ("country", "dynamic", "hidden_ideas")
                           else idea.category)
            words = words_for(self.index)
            out["effects"] = (words.of_idea(idea.effects, full=full)
                              or "(no effects of its own: see its description)")
            if holding is not None and ident in holding.dynamic and idea.keys:
                values = holding.dynamic[ident]
                if len(values) == len(idea.keys):
                    out["effects"] = "now: " + ", ".join(
                        words.modifier(k, f"{v:g}")
                        for k, v in zip(idea.keys, values, strict=True) if v)
        if holding is not None and ident in holding.timed:
            out["days_left"] = holding.timed[ident]
        if full:
            desc = _clean(loc.get(f"{ident}_desc", ""))
            if desc:
                out["description"] = desc[:800]
        return out

    def of(self, holding: Holding, full: bool = False) -> dict:
        """A country's spirits and laws, with what each does now."""
        spirits, laws = [], []
        for ident in [*holding.ideas, *holding.dynamic]:
            one = self._one(ident, holding, full)
            (laws if one.get("kind") == "law" else spirits).append(one)
        return {"spirits": spirits, "laws": laws}

    def lines(self, holding: Holding) -> list[str]:
        """The government header's lines: every spirit by name with its effects and days left."""
        got = self.of(holding)
        out = []
        for s in got["spirits"]:
            days = f", {s['days_left']} days left" if "days_left" in s else ""
            kind = "" if s.get("kind", "spirit") == "spirit" else f"{s['kind']}: "
            out.append(f"  - {kind}{s['name']} ({s['id']}{days}): {s.get('effects', '?')}")
        if got["laws"]:
            out.append("- laws: " + ", ".join(f"{law['name']} ({law['id']})" for law in got["laws"]))
        return out

    def summary(self, holding: Holding) -> dict:
        """A country's spirits and laws by name, with the days left on timed ones; no effects."""
        names = self._names([*holding.ideas, *holding.dynamic])
        spirits, laws = [], []
        for ident in [*holding.ideas, *holding.dynamic]:
            idea = self.ideas.get(ident)
            label = _clean(names.get(ident, "")) or ident
            days = holding.timed.get(ident)
            entry = f"{label} ({ident}" + (f", {days} days left" if days is not None else "") + ")"
            (laws if idea is not None and idea.law else spirits).append(entry)
        return {"spirits": spirits, "laws": laws}

    def view(self, ident: str | None, holdings: dict[str, Holding], me: str) -> dict:
        """``spirits``: no id, your own by name with the days left; id=TAG for that country's
        spirits and laws with what each does; id=idea id for one idea."""
        if not ident and me.upper() in holdings:
            return {"view": "spirits", "country": me.upper(), **self.summary(holdings[me.upper()]),
                    "how": "open spirits with id=<idea id> for what one does, or id=TAG for a "
                           "country's spirits with their effects"}
        tag = (ident or me).upper()
        if tag in holdings:
            return {"view": "spirits", "country": tag, **self.of(holdings[tag], full=True),
                    "numbers": NUMBERS_NOTE}
        if ident and ident in self.ideas:
            return {"view": "spirits", **self._one(ident, full=True), "numbers": NUMBERS_NOTE}
        return {"error": f"no country {ident!r} in the last save and no idea of that id"}


def _clean(text: str) -> str:
    text = strip_codes(text)
    text = re.sub(r"\[[^\]]*\]|\$[^$]*\$", "...", text).replace("\\n", " ")
    return " ".join(text.split())
