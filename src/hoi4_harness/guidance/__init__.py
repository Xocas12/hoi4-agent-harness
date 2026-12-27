"""Guidance packs: how much the harness tells the model about playing HOI4.

The mechanics half of the system prompt (what the tools are, how turns work) is
fixed -- without it nothing functions. The *strategy* half is swappable, and that
is the whole point: how much coaching a model needs, or should be allowed, is an
experimental variable, not a constant.

Built-in packs:

    none           say nothing about how to play
    unconstrained  play to win by any in-game means, ahistorical welcome
    minimal        three mechanics facts, no strategy
    doctrine       opinionated general advice (default)
    historical     stay close to what the country actually did
    coach          a prescriptive checklist, for weaker or smaller models
    world-conquest the unattended campaign: the game's AI executes, the model steers
    rival          rival mode: the game's AI runs a country a person is not playing
    sovereign      the model owns the country, the game's AI runs only the armies it is
                   handed (``--control sovereign``, #161): combine it, ``sovereign+strategy``
    strategy       a short index of the play guide (reference, not a role): combine it
                   with another, ``rival+strategy``

Packs combine with ``+``, in order. Any path to a text file works too, so a project
can ship its own doctrine:

    hoi4-harness play --guidance ./my-doctrine.md

The play guide behind ``strategy`` is four files, ``levels/<level>.md`` (#1032). The prompt holds
only the index; ``read_guide`` (and ``look view=guide`` in play-ai) answers from the levels. Two
marks are resolved when a level is read:

* ``{{35%|fact_id}}`` is a number checked against the install: the reader sees ``35%``, and
  tests compare it with its row in docs/meta-verification-1.20.2.md.
* ``[[dlc Name]]`` ... ``[[/dlc]]`` is advice about a system that DLC adds. It is left out when
  the game does not have the DLC, and labelled when the run does not know.
* ``[[only vanilla modded]]`` ... ``[[/only]]`` is text for those kinds of playset (``scope.py``);
  the other packs may use it too.
* ``[[files common/units]]`` under a section's title names the folders the section describes. In a
  total conversion it is left out when the mod changes one of them.

All of the guide's numbers, opinions and country openings are vanilla 1.20.2.1's. A total conversion
gets none of them, only how the engine works; a smaller mod gets them with a note of what it changes.

The index and the levels are also the Claude Code skill ``.claude/skills/hoi4-strategy``,
generated from the same files (``skill_files``) so the two cannot drift.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .scope import VANILLA, Scope

BUILTIN_DIR = Path(__file__).parent
BUILTIN = ("none", "unconstrained", "minimal", "doctrine", "historical", "coach", "world-conquest", "rival",
           "strategy", "sovereign")
LEVELS = ("basic", "intermediate", "advanced", "expert")
DEFAULT_LEVEL = "intermediate"
LEVELS_DIR = BUILTIN_DIR / "levels"
VANILLA_MARK = "(vanilla 1.20.2.1 only)"
SKILL_PATH = Path(".claude") / "skills" / "hoi4-strategy" / "SKILL.md"
_SKILL_DESCRIPTION = (
    "How Hearts of Iron IV works and what plays well in vanilla 1.20.2.1, in four levels (basic, "
    "intermediate, advanced, expert): battles, supply, production, laws, doctrine and mastery, "
    "division design, navy, air, intelligence, factions, ending wars, with numbers checked against "
    "the game files, and how to read a mod. The numbers and opinions hold in vanilla only: in a mod, "
    "read the mod's own files. Reference, not orders. Use before steering or playing a HOI4 country "
    "with the harness (rival, campaign, mailbox player), or when judging a HOI4 strategy."
)
SKILL_FRONTMATTER = (
    f"---\nname: hoi4-strategy\ndescription: {_SKILL_DESCRIPTION}\n---\n\n"
    "<!-- GENERATED from src/hoi4_harness/guidance (strategy.md and levels/) by "
    "hoi4_harness.guidance.skill_files. Edit those files, then run: "
    "python -m hoi4_harness.guidance --write-skill -->\n"
)

_NUMBER = re.compile(r"\{\{([^{}|]+)\|([\w.]+)\}\}")
_DLC = re.compile(r"^\[\[dlc ([^\]]+)\]\]\n(.*?)^\[\[/dlc\]\]\n?", re.M | re.S)
_ONLY = re.compile(r"^\[\[only ([\w ]+)\]\]\n(.*?)^\[\[/only\]\]\n?", re.M | re.S)
_FILES = re.compile(r"^\[\[files ([^\]]+)\]\]\n", re.M)


@dataclass(frozen=True)
class Section:
    level: str
    title: str
    body: str

    @property
    def vanilla(self) -> bool:
        """It holds vanilla numbers, which a mod may have changed."""
        return VANILLA_MARK in self.title


def level_source(level: str) -> str:
    """A level file as written, marks included."""
    if level not in LEVELS:
        raise ValueError(f"no level {level!r}: {', '.join(LEVELS)}")
    return (LEVELS_DIR / f"{level}.md").read_text(encoding="utf-8")


def marked_numbers(level: str | None = None) -> list[tuple[str, str]]:
    """``(shown, fact id)`` of every number marked as verified, in file order."""
    return [m for name in ([level] if level else LEVELS) for m in _NUMBER.findall(level_source(name))]


def _split(text: str) -> tuple[str, list[tuple[str, str]]]:
    """What stands before the first section, and ``(title, body)`` of each section."""
    parts = re.split(r"(?m)^## (.+)\n", text)
    return parts[0], list(zip(parts[1::2], parts[2::2], strict=True))


def _withheld(title: str, body: str, scope: Scope) -> list[str] | None:
    """Why a section does not hold in ``scope``: the folders the mods change under it (empty for a
    section of vanilla numbers or opinions), or None when it holds."""
    if scope.kind != "conversion":
        return None
    if VANILLA_MARK in title:
        return []
    named = _FILES.search(body)
    return [f for f in (named[1].split() if named else []) if scope.touches(f)] or None


def _only(text: str, scope: Scope) -> str:
    return _ONLY.sub(lambda m: m[2] if scope.kind in m[1].split() else "", text)


def left_out(scope: Scope) -> dict[str, list[str]]:
    """The engine sections a total conversion's own files replace, with the folders it changes."""
    return {title.strip(): why for level in LEVELS for title, body in _split(level_source(level))[1]
            if (why := _withheld(title, body, scope))}


def level_text(level: str, dlcs: Iterable[str] | None = None, scope: Scope = VANILLA) -> str:
    """A level as the model reads it. ``dlcs`` is the active set, None when it is not known."""
    active = None if dlcs is None else set(dlcs)

    def gate(match: re.Match) -> str:
        name, body = match[1], match[2]
        if active is None:
            return f"(The next part needs the {name} DLC; this run does not know whether it is on.)\n\n{body}"
        return body if name in active else ""

    # DLC blocks may wrap whole sections, so they go first
    head, parts = _split(_only(_DLC.sub(gate, level_source(level)), scope))
    kept = [f"## {title}\n{body}" for title, body in parts if _withheld(title, body, scope) is None]
    text = _NUMBER.sub(r"\1", _FILES.sub("", head + "".join(kept)))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def sections(level: str, dlcs: Iterable[str] | None = None, scope: Scope = VANILLA) -> list[Section]:
    return [Section(level, title.strip(), body.strip())
            for title, body in _split(level_text(level, dlcs, scope) + "\n")[1]]


def scope_note(scope: Scope) -> str:
    """One paragraph on how far the guide holds in this playset."""
    mods = ", ".join(scope.mods)
    if scope.kind == "conversion":
        text = (f"This game is not vanilla: {mods} replaces the base game's countries, focus trees and "
                "history. A country with a familiar tag or name is another country here, with another "
                "tree. The guide's vanilla numbers, opinions and country openings are left out. What "
                "is left is how the engine works. For this game's own content, read its files through "
                "your tools and the brief, and do not fill gaps from memory of vanilla.")
        gone = left_out(scope)
        if gone:
            text += (" Also left out, because the mod changes the files they describe: "
                     + "; ".join(f"{title} ({', '.join(why)})" for title, why in gone.items()) + ".")
        return text
    if scope.kind == "modded":
        areas = scope.areas
        shown = ", ".join(areas[:14]) + (f" and {len(areas) - 14} more" if len(areas) > 14 else "")
        return (f"The guide's numbers, opinions and country openings are vanilla 1.20.2.1's, and this game "
                f"adds {mods}, which changes: {shown or 'no folder that affects play'}. In those areas the "
                "playset's files win over anything the guide says.")
    return ("Every number, opinion and country opening in it is for vanilla 1.20.2.1 only. A mod changes "
            "them, each mod differently.")


def full_guide(dlcs: Iterable[str] | None = None, scope: Scope = VANILLA) -> str:
    """All four levels in one text, for a reader that gets one call and no tools (the briefing)."""
    return "\n\n".join([scope_note(scope), *(level_text(level, dlcs, scope) for level in LEVELS)])


def read_guide(level: str | None = None, section: str | None = None, dlcs: Iterable[str] | None = None,
               default: str = DEFAULT_LEVEL, scope: Scope = VANILLA) -> dict:
    """The answer of ``read_guide`` and ``look view=guide``: a level's list of sections, or the
    sections of any level (or of ``level``) whose title holds ``section``."""
    if level is not None and level not in LEVELS:
        return {"error": f"no level {level!r}: {', '.join(LEVELS)}"}
    wanted = (section or "").strip().lower()
    note = {} if scope.kind == "vanilla" else {"note": scope_note(scope)}
    if not wanted:
        name = level or (default if default in LEVELS else DEFAULT_LEVEL)
        return {"level": name, "sections": [s.title for s in sections(name, dlcs, scope)],
                "read": "ask again with section=<a title or part of one>", **note}
    pool = [s for name in ([level] if level else LEVELS) for s in sections(name, dlcs, scope)]
    found = [s for s in pool if wanted == s.title.lower()] or [s for s in pool if wanted in s.title.lower()]
    if not found:
        return {"error": f"no section holds {section!r}", "sections": [f"{s.level}: {s.title}" for s in pool],
                **note}
    out: dict = {"sections": [{"level": s.level, "title": s.title, "text": s.body} for s in found[:3]],
                 **note}
    if len(found) > 3:
        out["more"] = [f"{s.level}: {s.title}" for s in found[3:]]
    return out


_HOW_TOOL = (
    "Open it with `read_guide`: a level alone lists its sections, and a section title (or part of one) "
    "gives the text. With no level you get `{default}`. The levels build on each other, so skip what you "
    "know.")
_HOW_FILES = ("The levels are files beside this one: " + ", ".join(f"{n}.md" for n in LEVELS)
              + ". In a harness run, `read_guide` gives the same text.")


def _index(how: str, dlcs: Iterable[str] | None = None, scope: Scope = VANILLA) -> str:
    rows, starred = [], False
    for level in LEVELS:
        listed = sections(level, dlcs, scope)
        starred = starred or any(s.vanilla for s in listed)
        titles = [s.title.replace(f" {VANILLA_MARK}", "*") for s in listed]
        if titles:
            rows.append(f"- **{level}**: {'; '.join(titles)}.")
    if starred:
        rows.append(f"\n(* {VANILLA_MARK.strip('()')})")
    return (_only(_read(BUILTIN_DIR / "strategy.md") + "\n", scope).strip().replace("{{HOW}}", how)
            .replace("{{SCOPE}}", scope_note(scope)).replace("{{INDEX}}", "\n".join(rows)))


def available() -> list[str]:
    return sorted(p.stem for p in BUILTIN_DIR.glob("*.md"))


def load(name_or_path: str | Path | None, level: str = DEFAULT_LEVEL,
         dlcs: Iterable[str] | None = None, scope: Scope = VANILLA) -> str:
    """Return guidance text. ``None`` or empty means no guidance at all; ``a+b`` is both.
    ``level`` (the default level) and ``dlcs`` shape the ``strategy`` pack's index only; ``scope``
    keeps vanilla's facts out of a mod in every built-in pack."""
    if isinstance(name_or_path, str) and "+" in name_or_path and not Path(name_or_path).exists():
        return "\n\n".join(text for part in name_or_path.split("+")
                           if (text := load(part.strip(), level, dlcs, scope)))
    if name_or_path in (None, "", "none"):
        if name_or_path == "none":
            return _read(BUILTIN_DIR / "none.md")
        return ""

    candidate = Path(name_or_path)
    if candidate.exists():
        return _read(candidate)

    builtin = BUILTIN_DIR / f"{name_or_path}.md"
    if name_or_path == "strategy":
        return _index(_HOW_TOOL.format(default=level if level in LEVELS else DEFAULT_LEVEL), dlcs, scope)
    if builtin.exists():
        return _only(_read(builtin) + "\n", scope).strip()

    raise FileNotFoundError(
        f"No guidance pack {name_or_path!r}. Built-ins: {', '.join(available())}; "
        "or pass a path to a text file."
    )


def skill_text() -> str:
    """The Claude Code skill's SKILL.md: the index behind the skill's frontmatter."""
    return SKILL_FRONTMATTER + "\n" + _index(_HOW_FILES) + "\n"


def _skill_level(level: str) -> str:
    """A level file of the skill: read on its own, so it says itself where it holds."""
    head, _, rest = level_text(level).partition("\n")
    return f"{head}\n\n{scope_note(VANILLA)}\n{rest}\n"


def skill_files() -> dict[str, str]:
    """Every file of the skill by name: SKILL.md and the four levels, read when they are needed."""
    return {"SKILL.md": skill_text(), **{f"{n}.md": _skill_level(n) for n in LEVELS}}


def write_skill(root: Path) -> Path:
    target = Path(root) / SKILL_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    for name, text in skill_files().items():
        (target.parent / name).write_text(text, encoding="utf-8", newline="\n")
    return target


def _read(path: Path) -> str:
    lines = [
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if not line.strip().startswith("<!--")
    ]
    return "\n".join(lines).strip()
