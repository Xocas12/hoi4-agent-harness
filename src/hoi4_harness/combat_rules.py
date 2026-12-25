"""The land-combat numbers an attack is judged by, read from the playset rather than remembered.

Where an attack goes matters as much as how many divisions go in. Attacking into a forest, across
a river, against a fort or with too many divisions from one side each cut the attacker's strength,
and the cuts add up. The game keeps every one of those numbers in plain files:

* ``common/defines/*.lua``, section ``NMilitary``: ``RIVER_CROSSING_PENALTY`` (small river),
  ``RIVER_CROSSING_PENALTY_LARGE``, ``RIVER_SMALL_STOP_INDEX`` / ``RIVER_LARGE_STOP_INDEX`` (which
  ``rivers.bmp`` palette indices are small and large rivers), ``BASE_FORT_PENALTY`` (per fort
  level), ``COMBAT_STACKING_START`` / ``_EXTRA`` / ``_PENALTY`` and ``ENCIRCLED_PENALTY``;
* ``common/terrain/*.txt``, ``categories``: per terrain the attacker's ``units = { attack }``,
  the base ``combat_width`` and the ``combat_support_width`` each extra direction adds.

A mod changes them: Red Dusk sets the stacking start to 8 and the per-direction extra to 4
(vanilla 5 and 3), widens most terrains and adds new ones (``forest_hills``). So they are read
from the playset with the game's own layering: a mod's ``00_defines.lua`` replaces the game's,
``NDefines.NMilitary.X = v`` lines in any defines file override the table, and a mod's terrain
file replaces the game's one of the same name.

The arithmetic (``attack_multiplier``) follows the game's: the penalties are added together and
applied to the attacker's attack. The idea, and the stacking rule's shape, come from
Clausewitz-MCP (github.com/smerss/Clausewitz-MCP, MIT, ``calling/doctrine.py``), which reads the
same constants for the Linux 1.19.2 build.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

#: Vanilla 1.20 values, used for anything the playset's files do not set.
DEFAULTS = {
    "RIVER_CROSSING_PENALTY": -0.3,
    "RIVER_CROSSING_PENALTY_LARGE": -0.6,
    "RIVER_SMALL_STOP_INDEX": 6,
    "RIVER_LARGE_STOP_INDEX": 11,
    "BASE_FORT_PENALTY": -0.15,
    "COMBAT_STACKING_START": 5,
    "COMBAT_STACKING_EXTRA": 3,
    "COMBAT_STACKING_PENALTY": -0.02,
    "ENCIRCLED_PENALTY": -0.3,
    "DIG_IN_FACTOR": 0.02,
    "ENEMY_AIR_SUPERIORITY_IMPACT": -0.35,
}

#: Vanilla 1.20 corps commander skills (``common/unit_leader``): offence / defence per level.
DEFAULT_SKILL_STEP = 0.025

#: The width of the standard division the power estimate is scaled to (frontodds.py).
STANDARD_WIDTH = 20.0

#: The lowest the multiplier goes: the game never takes an attack below nothing.
FLOOR = 0.05

_NUMBER = r"(-?\d+(?:\.\d+)?)"
_OVERRIDE = re.compile(r"NDefines\.NMilitary\.(\w+)\s*=\s*" + _NUMBER)
_ASSIGN = re.compile(r"^\s*(\w+)\s*=\s*" + _NUMBER, re.M)
_SECTION = re.compile(r"^(N\w+)\s*=\s*\{", re.M)


@dataclass(frozen=True)
class TerrainRule:
    attack: float = 0.0          # the attacker's attack modifier on this terrain
    width: int = 70              # base combat width
    support_width: int = 35      # width each extra attack direction adds


@dataclass
class CombatRules:
    terrain: dict[str, TerrainRule] = field(default_factory=dict)
    values: dict[str, float] = field(default_factory=lambda: dict(DEFAULTS))
    #: Combat width per sub-unit (``common/units`` ``sub_units``); templates.sub_unit_width covers
    #: anything not listed.
    unit_width: dict[str, float] = field(default_factory=dict)
    #: A corps commander's attack skill level -> offence bonus, defence skill -> defence bonus.
    leader_offence: dict[int, float] = field(default_factory=dict)
    leader_defence: dict[int, float] = field(default_factory=dict)
    #: The files the numbers came from, for the record.
    sources: list[str] = field(default_factory=list)

    def __getitem__(self, name: str) -> float:
        return self.values.get(name, DEFAULTS[name])

    # --- the rules ------------------------------------------------------------------------------

    def terrain_rule(self, name: str) -> TerrainRule:
        return self.terrain.get(name) or self.terrain.get("plains") or TerrainRule()

    def stack_limit(self, directions: int) -> int:
        """How many divisions can attack one province before every one past it costs the whole
        attack ``COMBAT_STACKING_PENALTY``. Each extra direction raises the limit."""
        return int(self["COMBAT_STACKING_START"] + self["COMBAT_STACKING_EXTRA"] * max(0, directions - 1))

    def width_limit(self, terrain: str, directions: int) -> int:
        t = self.terrain_rule(terrain)
        return t.width + t.support_width * max(0, directions - 1)

    def template_width(self, battalions: dict[str, int]) -> float:
        """A template's combat width from its battalions (support companies take none)."""
        from .templates import sub_unit_width

        return float(sum(self.unit_width.get(k, sub_unit_width(k)) * n for k, n in battalions.items()))

    def offence(self, level: int | None) -> float:
        """The offence bonus of a general's attack skill (0 without a general)."""
        if not level:
            return 0.0
        return self.leader_offence.get(int(level), DEFAULT_SKILL_STEP * int(level))

    def defence(self, level: int | None) -> float:
        if not level:
            return 0.0
        return self.leader_defence.get(int(level), DEFAULT_SKILL_STEP * int(level))

    def river_penalty(self, river: int) -> float:
        """0 none, 1 small, 2 large (rivers.py)."""
        return {1: self["RIVER_CROSSING_PENALTY"], 2: self["RIVER_CROSSING_PENALTY_LARGE"]}.get(river, 0.0)

    def attack_multiplier(self, terrain: str, by_direction: dict[int, tuple[int, int]],
                          fort: int = 0) -> tuple[float, list[str]]:
        """The attacker's strength multiplier against one province, and the reasons.

        ``by_direction`` is ``{source province: (divisions, river 0/1/2)}``: the river penalty
        falls on the divisions that cross it, so it is weighted by the divisions on each side.
        Terrain, fort and stacking apply to the whole attack."""
        reasons: list[str] = []
        t = self.terrain_rule(terrain)
        mult = 1.0 + t.attack
        if t.attack:
            reasons.append(f"{terrain or 'plains'} {t.attack:+.0%}")
        total = sum(n for n, _ in by_direction.values())
        if total:
            river = sum(n * self.river_penalty(r) for n, r in by_direction.values()) / total
            if river:
                crossing = sum(n for n, r in by_direction.values() if r)
                kinds = sorted({("small", "large")[r - 1] for _, r in by_direction.values() if r})
                mult += river
                reasons.append(f"{'/'.join(kinds)} river for {crossing} of {total} {river:+.0%}")
        if fort:
            mult += self["BASE_FORT_PENALTY"] * fort
            reasons.append(f"fort {fort} {self['BASE_FORT_PENALTY'] * fort:+.0%}")
        limit = self.stack_limit(len(by_direction))
        if total > limit:
            cut = self["COMBAT_STACKING_PENALTY"] * (total - limit)
            mult += cut
            reasons.append(f"stacking {total} > {limit} {cut:+.0%}")
        return max(mult, FLOOR), reasons

    # --- reading --------------------------------------------------------------------------------

    @classmethod
    def from_playset(cls, playset) -> CombatRules:
        rules = cls()
        for path in playset.layered("common/defines", "*.lua"):
            text = _read(path)
            found = read_defines(text)
            if found:
                rules.values.update(found)
                rules.sources.append(str(path))
        for path in playset.layered("common/terrain", "*.txt"):
            found = read_terrain(_read(path))
            if found:
                rules.terrain.update(found)
                rules.sources.append(str(path))
        for path in playset.layered("common/units", "*.txt"):
            rules.unit_width.update(read_unit_widths(_read(path)))
        for path in playset.layered("common/unit_leader", "*.txt"):
            text = _read(path)
            if "leader_attack_skills" in text:
                rules.leader_offence.update(read_skills(text, "leader_attack_skills", "offence"))
            if "leader_defense_skills" in text:
                rules.leader_defence.update(read_skills(text, "leader_defense_skills", "defence"))
        return rules


def _read(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def _strip_lua_comments(text: str) -> str:
    return re.sub(r"--[^\n]*", "", text)


def read_defines(text: str) -> dict[str, float]:
    """The ``NMilitary`` values a defines file sets: from the table (``NMilitary = { X = v, }``) and
    from override lines (``NDefines.NMilitary.X = v``), the latter winning. Only the names in
    DEFAULTS are kept."""
    text = _strip_lua_comments(text)
    out: dict[str, float] = {}
    sections = list(_SECTION.finditer(text))
    for i, m in enumerate(sections):
        if m.group(1) != "NMilitary":
            continue
        end = sections[i + 1].start() if i + 1 < len(sections) else len(text)
        for name, value in _ASSIGN.findall(text[m.end():end]):
            if name in DEFAULTS:
                out[name] = float(value)
    for name, value in _OVERRIDE.findall(text):
        if name in DEFAULTS:
            out[name] = float(value)
    return out


def read_terrain(text: str) -> dict[str, TerrainRule]:
    """Land terrains of a terrain file's ``categories`` block: the ones with a combat width."""
    from .adapters.savegame import parse_clausewitz

    cats = parse_clausewitz(text).get("categories")
    if isinstance(cats, list):
        cats = cats[-1]
    if not isinstance(cats, dict):
        return {}
    out: dict[str, TerrainRule] = {}
    for name, block in cats.items():
        if isinstance(block, list):
            block = block[-1]
        if not isinstance(block, dict) or _yes(block.get("is_water")) or _yes(block.get("naval_terrain")):
            continue
        width = _num(block.get("combat_width"))
        if width is None:
            continue
        units = block.get("units")
        if isinstance(units, list):
            units = units[-1]
        attack = _num(units.get("attack")) if isinstance(units, dict) else None
        support = _num(block.get("combat_support_width"))
        out[name] = TerrainRule(attack or 0.0, int(width), int(support if support is not None else width / 2))
    return out


def read_skills(text: str, table: str, key: str, kind: str = "corps_commander") -> dict[int, float]:
    """``leader_attack_skills = { 1 = { type = corps_commander modifier = { offence = 0.025 } } }``:
    the bonus per level for one leader type (the table repeats each level for navy, corps
    commander and field marshal)."""
    from .adapters.savegame import parse_clausewitz

    block = parse_clausewitz(text).get(table)
    if isinstance(block, list):
        block = block[-1]
    out: dict[int, float] = {}
    if not isinstance(block, dict):
        return out
    for level, entries in block.items():
        if not str(level).isdigit():
            continue
        for e in entries if isinstance(entries, list) else [entries]:
            if isinstance(e, dict) and e.get("type") == kind and isinstance(e.get("modifier"), dict):
                value = _num(e["modifier"].get(key))
                if value is not None:
                    out[int(level)] = value
    return out


_SUB_UNIT = re.compile(r"^\t(\w+)\s*=\s*\{", re.M)
_WIDTH = re.compile(r"^\t\tcombat_width\s*=\s*" + _NUMBER, re.M)


def read_unit_widths(text: str) -> dict[str, float]:
    """``sub_units = { infantry = { combat_width = 2 ... } }``: width per sub-unit. Read by layout
    (one tab for a sub-unit, two for its keys, as every units file is written): the files are
    large and only this one key is wanted."""
    if "sub_units" not in text:
        return {}
    text = re.sub(r"#[^\n]*", "", text)
    out: dict[str, float] = {}
    heads = list(_SUB_UNIT.finditer(text))
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        w = _WIDTH.search(text, m.end(), end)
        if w is not None:
            out[m.group(1)] = float(w.group(1))
    return out


def _yes(value) -> bool:
    return value == "yes" or value is True


def _num(value) -> float | None:
    if isinstance(value, list):
        value = value[-1]
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
