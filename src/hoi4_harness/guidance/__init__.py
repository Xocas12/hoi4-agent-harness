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

The index and the levels are also the Claude Code skill ``.claude/skills/hoi4-strategy``,
generated from the same files (``skill_files``) so the two cannot drift.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

BUILTIN_DIR = Path(__file__).parent
BUILTIN = ("none", "unconstrained", "minimal", "doctrine", "historical", "coach", "world-conquest", "rival",
           "strategy", "sovereign")
LEVELS = ("basic", "intermediate", "advanced", "expert")
DEFAULT_LEVEL = "intermediate"
LEVELS_DIR = BUILTIN_DIR / "levels"
VANILLA_MARK = "(vanilla 1.20)"
SKILL_PATH = Path(".claude") / "skills" / "hoi4-strategy" / "SKILL.md"
_SKILL_DESCRIPTION = (
    "How Hearts of Iron IV works and what plays well in 1.20, in four levels (basic, intermediate, "
    "advanced, expert): battles, supply, production, laws, doctrine and mastery, division design, "
    "navy, air, intelligence, factions, ending wars, with numbers checked against the game files, "
    "and how to read a mod. Reference, not orders. Use before steering or playing a HOI4 country "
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


def level_text(level: str, dlcs: Iterable[str] | None = None) -> str:
    """A level as the model reads it. ``dlcs`` is the active set, None when it is not known."""
    active = None if dlcs is None else set(dlcs)

    def gate(match: re.Match) -> str:
        name, body = match[1], match[2]
        if active is None:
            return f"(The next part needs the {name} DLC; this run does not know whether it is on.)\n\n{body}"
        return body if name in active else ""

    text = _NUMBER.sub(r"\1", _DLC.sub(gate, level_source(level)))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def sections(level: str, dlcs: Iterable[str] | None = None) -> list[Section]:
    parts = re.split(r"(?m)^## (.+)$", level_text(level, dlcs))
    return [Section(level, title.strip(), body.strip()) for title, body in zip(parts[1::2], parts[2::2],
                                                                            strict=True)]


def full_guide(dlcs: Iterable[str] | None = None) -> str:
    """All four levels in one text, for a reader that gets one call and no tools (the briefing)."""
    return "\n\n".join(level_text(level, dlcs) for level in LEVELS)


def read_guide(level: str | None = None, section: str | None = None, dlcs: Iterable[str] | None = None,
               default: str = DEFAULT_LEVEL, modded: bool = False) -> dict:
    """The answer of ``read_guide`` and ``look view=guide``: a level's list of sections, or the
    sections of any level (or of ``level``) whose title holds ``section``."""
    if level is not None and level not in LEVELS:
        return {"error": f"no level {level!r}: {', '.join(LEVELS)}"}
    wanted = (section or "").strip().lower()
    if not wanted:
        name = level or (default if default in LEVELS else DEFAULT_LEVEL)
        return {"level": name, "sections": [s.title for s in sections(name, dlcs)],
                "read": "ask again with section=<a title or part of one>"}
    pool = [s for name in ([level] if level else LEVELS) for s in sections(name, dlcs)]
    found = [s for s in pool if wanted == s.title.lower()] or [s for s in pool if wanted in s.title.lower()]
    if not found:
        return {"error": f"no section holds {section!r}", "sections": [f"{s.level}: {s.title}" for s in pool]}
    out: dict = {"sections": [{"level": s.level, "title": s.title, "text": s.body} for s in found[:3]]}
    if len(found) > 3:
        out["more"] = [f"{s.level}: {s.title}" for s in found[3:]]
    if modded and any(s.vanilla for s in found[:3]):
        out["note"] = "the numbers are vanilla 1.20's and this playset is a mod: check them in the game"
    return out


_HOW_TOOL = (
    "Open it with `read_guide`: a level alone lists its sections, and a section title (or part of one) "
    "gives the text. With no level you get `{default}`. The levels build on each other, so skip what you "
    "know.")
_HOW_FILES = ("The levels are files beside this one: " + ", ".join(f"{n}.md" for n in LEVELS)
              + ". In a harness run, `read_guide` gives the same text.")


def _index(how: str, dlcs: Iterable[str] | None = None) -> str:
    rows = []
    for level in LEVELS:
        titles = [s.title.replace(f" {VANILLA_MARK}", "*") for s in sections(level, dlcs)]
        rows.append(f"- **{level}**: {'; '.join(titles)}.")
    rows.append("\n(* vanilla 1.20 numbers)")
    return (_read(BUILTIN_DIR / "strategy.md").replace("{{HOW}}", how)
            .replace("{{INDEX}}", "\n".join(rows)))


def available() -> list[str]:
    return sorted(p.stem for p in BUILTIN_DIR.glob("*.md"))


def load(name_or_path: str | Path | None, level: str = DEFAULT_LEVEL,
         dlcs: Iterable[str] | None = None) -> str:
    """Return guidance text. ``None`` or empty means no guidance at all; ``a+b`` is both.
    ``level`` (the default level) and ``dlcs`` shape the ``strategy`` pack's index only."""
    if isinstance(name_or_path, str) and "+" in name_or_path and not Path(name_or_path).exists():
        return "\n\n".join(text for part in name_or_path.split("+")
                           if (text := load(part.strip(), level, dlcs)))
    if name_or_path in (None, "", "none"):
        if name_or_path == "none":
            return _read(BUILTIN_DIR / "none.md")
        return ""

    candidate = Path(name_or_path)
    if candidate.exists():
        return _read(candidate)

    builtin = BUILTIN_DIR / f"{name_or_path}.md"
    if name_or_path == "strategy":
        return _index(_HOW_TOOL.format(default=level if level in LEVELS else DEFAULT_LEVEL), dlcs)
    if builtin.exists():
        return _read(builtin)

    raise FileNotFoundError(
        f"No guidance pack {name_or_path!r}. Built-ins: {', '.join(available())}; "
        "or pass a path to a text file."
    )


def skill_text() -> str:
    """The Claude Code skill's SKILL.md: the index behind the skill's frontmatter."""
    return SKILL_FRONTMATTER + "\n" + _index(_HOW_FILES) + "\n"


def skill_files() -> dict[str, str]:
    """Every file of the skill by name: SKILL.md and the four levels, read when they are needed."""
    return {"SKILL.md": skill_text(), **{f"{n}.md": level_text(n) + "\n" for n in LEVELS}}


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
