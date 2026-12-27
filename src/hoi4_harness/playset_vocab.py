"""What a playset defines that the bridge mod's generated files name: country tags, ideologies and
strategic regions (#1099).

The mod's generators were written against vanilla and name vanilla's countries (YUG, RAJ, ...),
ideologies (democratic, communism, fascism, neutrality) and strategic regions. A conversion mod
such as KaiserreduX defines other ones, and every line naming a missing one is a script error
(5,256 of them in KaiserreduX's error.log, P0). :func:`of` reads the three lists from a resolved
playset (base game plus enabled mods, ``replace_path`` respected by ``Playset.layered``), and
:func:`check` lists what a generated mod folder names that the playset lacks, so the next
conversion mod fails here and not in the game.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

#: Vanilla 1.20's ideologies (common/ideologies/00_ideologies.txt), the ones the generators name.
VANILLA_IDEOLOGIES = ("democratic", "communism", "fascism", "neutrality")

_TAG_LINE = re.compile(r"^\s*([A-Z][A-Z0-9]{2})\s*=", re.M)
_COMMENT = re.compile(r"#[^\n]*")
_KEY = re.compile(r"([A-Za-z_][\w]*)\s*=\s*\{")


@dataclass(frozen=True)
class Vocab:
    """The country tags, ideologies and strategic regions (all, and the sea ones) of a playset."""

    tags: frozenset[str]
    ideologies: tuple[str, ...]
    regions: frozenset[str]
    sea: frozenset[str]
    #: The faction goals and rules (common/factions/goals, common/factions/rules).
    faction_ids: frozenset[str] = frozenset()

    @property
    def is_vanilla_like(self) -> bool:
        return set(VANILLA_IDEOLOGIES) <= set(self.ideologies)


def _depth_keys(text: str, depth: int) -> list[str]:
    """Keys opening a block at brace depth ``depth`` (0 = top level), in order."""
    text = _COMMENT.sub("", text)
    out, level, i = [], 0, 0
    while i < len(text):
        c = text[i]
        if c == "{":
            level += 1
        elif c == "}":
            level -= 1
        elif level == depth:
            m = _KEY.match(text, i)
            if m:
                out.append(m.group(1))
                i = m.end()
                level += 1
                continue
        i += 1
    return out


def tags(playset) -> frozenset[str]:
    """The country tags ``common/country_tags`` defines (dynamic tags excluded, as the game does)."""
    found: set[str] = set()
    for path in playset.layered("common/country_tags"):
        text = _COMMENT.sub("", path.read_text(encoding="utf-8-sig", errors="replace"))
        found.update(t for t in _TAG_LINE.findall(text))
    return frozenset(found)


def ideologies(playset) -> tuple[str, ...]:
    """The ideologies ``common/ideologies`` defines, in file order (the keys inside ``ideologies``)."""
    out: list[str] = []
    for path in playset.layered("common/ideologies"):
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        for key in _depth_keys(text, 1):
            if key not in out:
                out.append(key)
    return tuple(out)


def faction_ids(playset) -> frozenset[str]:
    """The faction goal and rule ids the playset defines (rule groups excluded)."""
    out: set[str] = set()
    for folder in ("common/factions/goals", "common/factions/rules"):
        for path in playset.layered(folder):
            if path.parent.name == "groups":
                continue
            out.update(_depth_keys(path.read_text(encoding="utf-8-sig", errors="replace"), 0))
    return frozenset(out)


def of(playset) -> Vocab:
    from .steering import regions

    every, sea = regions(playset)
    return Vocab(tags(playset), ideologies(playset), frozenset(every), frozenset(sea),
                 faction_ids(playset))


def names_only(playset) -> Vocab:
    """The tags and ideologies of a playset (no regions: cheaper, for a generator's filter)."""
    return Vocab(tags(playset), ideologies(playset), frozenset(), frozenset())


def foreign(text: str, vocab: Vocab) -> list[str]:
    """The vanilla country tags (modgen.DEFAULT_TAGS) and ideologies a piece of script names that
    ``vocab`` lacks: a generator leaves such an item out of a conversion mod's files (#1099)."""
    from .modgen import DEFAULT_TAGS

    vanilla = set(DEFAULT_TAGS) | set(VANILLA_IDEOLOGIES)
    script = _QUOTED.sub('""', _COMMENT.sub("", text))
    return sorted({w for w in _WORD.findall(script) if w in vanilla
                   and w not in vocab.tags and w not in vocab.ideologies})


# --- the offline check ----------------------------------------------------------------------------

#: ai_strategy types whose ``id`` is a strategic region (the ones the generators write).
REGION_TYPES = ("strategic_air_importance", "naval_dominance", "naval_avoid_region",
                "naval_convoy_raid_region", "strike_force_home_base", "coast_defense",
                "naval_invasion_support_priority")
_REGION_ID = re.compile(r"type\s*=\s*(" + "|".join(REGION_TYPES) + r")\s+id\s*=\s*\"?(\d+)")
_REGION_TRIGGER = re.compile(r"\b(?:has_enemy_naval_control|has_naval_control|strategic_region)"
                             r"\s*=\s*(\d+)\b")
_WORD = re.compile(r"\b[A-Za-z][\w]*\b")
_FACTION_ID = re.compile(r"\b(?:has_faction_goal|add_faction_goal|has_completed_faction_goal|"
                         r"has_active_rule)\s*=\s*(\w+)")
_QUOTED = re.compile(r'"[^"\n]*"')


@dataclass(frozen=True)
class Problem:
    file: str
    kind: str           # tag, ideology, region, or faction goal or rule
    name: str
    count: int

    def __str__(self) -> str:
        return f"{self.file}: {self.kind} {self.name} ({self.count}x), not in the playset"


def check(mod_dir: Path, vocab: Vocab, vanilla: Vocab) -> list[Problem]:
    """Every country tag, ideology or strategic region a ``.txt`` file under ``mod_dir`` names
    that ``vocab`` lacks. A name counts as named when it is one of ``vanilla``'s (or of
    ``vocab``'s own) of that kind: a three-letter word that no playset defines is not a tag, and
    a word inside a quoted string (a log line) is not script. Sorted by file and kind."""
    known_tags = vanilla.tags | vocab.tags
    known_ideologies = set(vanilla.ideologies) | set(vocab.ideologies)
    found: dict[tuple[str, str, str], int] = {}
    root = Path(mod_dir)
    for path in sorted(root.rglob("*.txt")):
        rel = path.relative_to(root).as_posix()
        text = _QUOTED.sub('""', _COMMENT.sub("", path.read_text(encoding="utf-8-sig",
                                                                  errors="replace")))
        for word in _WORD.findall(text):
            if word in known_tags and word not in vocab.tags:
                key = (rel, "tag", word)
            elif word in known_ideologies and word not in vocab.ideologies:
                key = (rel, "ideology", word)
            else:
                continue
            found[key] = found.get(key, 0) + 1
        for rid in [m.group(2) for m in _REGION_ID.finditer(text)] + _REGION_TRIGGER.findall(text):
            if rid not in vocab.regions:
                key = (rel, "region", rid)
                found[key] = found.get(key, 0) + 1
        for fid in _FACTION_ID.findall(text) if vocab.faction_ids else ():
            if fid not in vocab.faction_ids:
                key = (rel, "faction goal or rule", fid)
                found[key] = found.get(key, 0) + 1
    return [Problem(f, k, n, c) for (f, k, n), c in sorted(found.items())]
