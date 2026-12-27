"""Check the LLM Bridge mod against a real install and a real log (#1, #2).

Every script token in the mod was written from memory, and Paradox script fails
silently: an unknown ``on_action`` never fires, an unknown ``ai_strategy`` type
is ignored, a variable that does not expand prints literally. Only the game can
say which tokens are real -- but most of the checking does not need the game
*running*, only its files and one log from a session with the mod enabled.

Two checks, each a report rather than a verdict:

* **tokens** -- against the install: every ``on_action`` the mod hooks must be
  defined somewhere in ``common/on_actions`` or listed in its ``_documentation.md``
  (the authority: the engine fires a documented on_action that no vanilla
  file happens to define, e.g. ``on_recall_volunteers``; those are reported
  apart); every ``ai_strategy`` type the mod raises should appear in the
  game's own ``common/ai_strategy`` files; every
  trigger the telemetry reads should appear in the install's documentation.
  A token the install never uses is *suspect*, not proven wrong -- the report
  says which. It also lists the install's own on_actions whose names look like
  focus, research or construction completion: the candidates #2 needs.
* **log** -- against a ``game.log``: which telemetry fields expanded to real
  values and which printed a literal token, whether the engine's date prefix is
  there, which event codes arrived. That is the acceptance line of #1.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .adapters.logtail import COUNTERS, EVENT_CODES, FIELDS, PREFIX, engine_date, parse_date, parse_line
from .mod_docs import PROBED_ON_ACTIONS

MOD_DIR = Path(__file__).resolve().parents[2] / "mod" / "llm_bridge"

#: Trigger tokens the telemetry reads, as written in llm_bridge_telemetry.txt.
TELEMETRY_TRIGGERS = ("political_power", "stability", "war_support", "num_of_civilian_factories",
                      "num_of_military_factories", "num_of_naval_factories", "manpower",
                      "num_divisions", "num_researched_technologies",
                      "total_constructed_civilian_factory", "total_constructed_military_factory",
                      "total_constructed_dockyard", "total_constructed_infrastructure",
                      # schema v4's war lines
                      "has_war", "every_enemy_country", "is_neighbor_of", "surrender_progress",
                      # #818: the top bar's nuclear bombs
                      "num_of_nukes")

#: Words that make an on_action a candidate for #2's completion events.
COMPLETION_HINTS = ("focus", "research", "tech", "construct", "building")


def _strip(text: str) -> str:
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def _on_action_names(text: str) -> set[str]:
    """Names defined inside ``on_actions = { ... }`` blocks, at their first level."""
    names: set[str] = set()
    body = _strip(text)
    for match in re.finditer(r"\bon_actions\s*=\s*\{", body):
        depth, i = 1, match.end()
        token = re.compile(r"(\w+)\s*=\s*\{|\{|\}")
        while depth and i < len(body):
            m = token.search(body, i)
            if not m:
                break
            if m.group(0) == "}":
                depth -= 1
            else:
                if depth == 1 and m.group(1):
                    names.add(m.group(1))
                depth += 1
            i = m.end()
    return names


def _strategy_types(text: str) -> set[str]:
    return set(re.findall(r"\btype\s*=\s*(\w+)", _strip(text)))


@dataclass
class TokenReport:
    on_actions_missing: list[str] = field(default_factory=list)
    on_actions_found: list[str] = field(default_factory=list)
    #: Hooked on_actions no vanilla file defines but common/on_actions/_documentation.md lists.
    on_actions_documented: list[str] = field(default_factory=list)
    #: Hooked on_actions in neither, hooked as a probe (mod_docs.PROBED_ON_ACTIONS): not an error.
    on_actions_probed: list[str] = field(default_factory=list)
    strategy_types_unseen: list[str] = field(default_factory=list)
    strategy_types_seen: list[str] = field(default_factory=list)
    triggers_unseen: list[str] = field(default_factory=list)
    documentation_found: bool = False
    completion_candidates: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.on_actions_missing

    def render(self) -> str:
        lines = ["tokens, against the install:"]
        lines.append(f"  on_actions defined:   {', '.join(self.on_actions_found) or '-'}")
        if self.on_actions_documented:
            lines.append(f"  on_actions documented only (no vanilla file defines them): "
                         f"{', '.join(self.on_actions_documented)}")
        if self.on_actions_probed:
            lines.append(f"  on_actions probed (engine strings, undocumented): "
                         f"{', '.join(self.on_actions_probed)}")
        if self.on_actions_missing:
            lines.append(f"  on_actions MISSING:   {', '.join(self.on_actions_missing)}"
                         "  <- these never fire")
        lines.append(f"  ai_strategy types the game uses too: {', '.join(self.strategy_types_seen) or '-'}")
        if self.strategy_types_unseen:
            lines.append(f"  ai_strategy types the game never uses: {', '.join(self.strategy_types_unseen)}"
                         "  <- suspect: an unknown type is ignored silently")
        if not self.documentation_found:
            lines.append("  triggers: no documentation/ folder in the install; not checked")
        elif self.triggers_unseen:
            lines.append(f"  triggers not in the install's documentation: {', '.join(self.triggers_unseen)}"
                         "  <- suspect")
        else:
            lines.append("  triggers: every one the telemetry reads is documented")
        lines.append("  completion on_actions for #2 (focus/research/construction candidates): "
                     + (", ".join(self.completion_candidates) or "none found"))
        return "\n".join(lines)


def check_tokens(game_dir: Path, mod_dir: Path = MOD_DIR) -> TokenReport:
    report = TokenReport()
    game_dir, mod_dir = Path(game_dir), Path(mod_dir)

    defined: set[str] = set()
    for path in sorted((game_dir / "common" / "on_actions").glob("*.txt")):
        defined |= _on_action_names(path.read_text(encoding="utf-8-sig", errors="replace"))
    used: set[str] = set()
    for path in sorted((mod_dir / "common" / "on_actions").glob("*.txt")):
        used |= _on_action_names(path.read_text(encoding="utf-8", errors="replace"))
    documented: set[str] = set()
    doc = game_dir / "common" / "on_actions" / "_documentation.md"
    if doc.is_file():
        documented = set(re.findall(r"`(on_[A-Za-z0-9_]+)`",
                                    doc.read_text(encoding="utf-8-sig", errors="replace")))
    report.on_actions_found = sorted(used & defined)
    report.on_actions_documented = sorted((used - defined) & documented)
    report.on_actions_probed = sorted((used - defined - documented) & set(PROBED_ON_ACTIONS))
    report.on_actions_missing = sorted(used - defined - documented - set(PROBED_ON_ACTIONS))
    report.completion_candidates = sorted(
        name for name in defined if any(hint in name for hint in COMPLETION_HINTS)
    )

    seen: set[str] = set()
    for folder in ("ai_strategy", "ai_strategy_plans"):
        for path in sorted((game_dir / "common" / folder).glob("*.txt")):
            seen |= _strategy_types(path.read_text(encoding="utf-8-sig", errors="replace"))
    mod_types: set[str] = set()
    for path in sorted((mod_dir / "common" / "ai_strategy").glob("*.txt")):
        mod_types |= _strategy_types(path.read_text(encoding="utf-8", errors="replace"))
    report.strategy_types_seen = sorted(mod_types & seen)
    report.strategy_types_unseen = sorted(mod_types - seen)

    docs = game_dir / "documentation"
    if docs.is_dir():
        report.documentation_found = True
        corpus = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                           for p in sorted(docs.rglob("*")) if p.is_file())
        report.triggers_unseen = [t for t in TELEMETRY_TRIGGERS
                                  if not re.search(rf"\b{re.escape(t)}\b", corpus)]
    return report


@dataclass
class LogReport:
    lines: int = 0
    expanded: dict[str, str] = field(default_factory=dict)
    literal: dict[str, str] = field(default_factory=dict)
    engine_dated: int = 0
    mod_date_shapes: set[str] = field(default_factory=set)
    events: dict[str, int] = field(default_factory=dict)
    schema_error: str | None = None
    #: Tags on state/army lines, in order of first appearance, and how many of
    #: those lines had no tag at all.
    tags: list[str] = field(default_factory=list)
    blank_tags: int = 0
    player: str | None = None
    #: Schema v4 ``war`` lines: how many, and the enemies named.
    war_lines: int = 0
    war_enemies: list[str] = field(default_factory=list)

    @property
    def tag_problems(self) -> list[str]:
        """Telemetry labelled with the wrong country, which the numbers hide.

        A state line looks fine whichever country it describes; only the tag
        says whose numbers they are. An on_daily that runs once per country, with
        the effect in the wrong scope, prints every country's line under the
        player's name -- or, as seen on 1.19.5.0, the player's numbers once per
        country under that country's tag.
        """
        problems = []
        if self.blank_tags:
            problems.append(f"{self.blank_tags} state/army line(s) carry a blank tag"
                            " -- the scope function printed nothing")
        if self.player:
            wrong = [t for t in self.tags if t != self.player.upper()]
            if wrong:
                problems.append(f"state lines tagged {', '.join(wrong)}, expected the player "
                                f"{self.player.upper()} -- on_daily scope bug?")
        elif len(self.tags) > 1:
            problems.append(f"tag varies across state lines: {', '.join(self.tags)}"
                            " -- on_daily scope bug?")
        return problems

    @property
    def ok(self) -> bool:
        return (self.lines > 0 and not self.literal and self.schema_error is None
                and not self.tag_problems)

    def render(self) -> str:
        if self.schema_error:
            return f"log: {self.schema_error}"
        if not self.lines:
            return ("log: no LLMB telemetry lines. Is the mod enabled? The 'Emit telemetry now' "
                    "decision forces one.")
        lines = [f"log: {self.lines} telemetry line(s)"]
        lines.append("  expanded:  " + (", ".join(f"{k}={v}" for k, v in sorted(self.expanded.items()))
                                        or "none"))
        if self.literal:
            lines.append("  LITERAL:   " + ", ".join(f"{k}={v}" for k, v in sorted(self.literal.items()))
                         + "  <- the token did not expand; the field reads as unknown")
        lines.append(f"  engine date prefix on {self.engine_dated}/{self.lines} line(s)"
                     + ("" if self.engine_dated else "  <- dates come from the mod's field alone"))
        if self.tags:
            lines.append("  tag on state/army lines: " + ", ".join(self.tags))
        for problem in self.tag_problems:
            lines.append(f"  TAG:       {problem}")
        if self.war_lines:
            lines.append(f"  war lines: {self.war_lines}, enemies {', '.join(self.war_enemies)}")
        if self.mod_date_shapes:
            lines.append("  mod date field shapes: " + ", ".join(sorted(self.mod_date_shapes)))
        if self.events:
            named = [f"{EVENT_CODES.get(code, (f'code {code}',))[0]} x{n}"
                     for code, n in sorted(self.events.items())]
            lines.append("  events: " + ", ".join(named))
        return "\n".join(lines)


def check_log(log_path: Path, player: str | None = None) -> LogReport:
    report = LogReport(player=player or None)
    for raw in Path(log_path).read_text(encoding="utf-8", errors="replace").splitlines():
        if PREFIX not in raw:
            continue
        try:
            parsed = parse_line(raw)
        except ValueError as exc:
            report.schema_error = str(exc)
            return report
        if not parsed:
            continue
        kind, fields = parsed
        report.lines += 1
        if engine_date(raw):
            report.engine_dated += 1
        if kind == "war":
            # PREV.GetTag inside every_enemy_country is the player; a blank or
            # literal one is the thing a live run has to catch.
            report.war_lines += 1
            enemy = fields.get("enemy", "").strip().upper()
            if enemy and enemy not in report.war_enemies:
                report.war_enemies.append(enemy)
            for key, convert in (("divs", int), ("border", int), ("surr", float)):
                if key in fields:
                    try:
                        convert(fields[key])
                    except ValueError:
                        report.literal[f"war.{key}"] = fields[key]
        if kind in {"state", "army", "war"}:
            tag = fields.get("tag", "").strip().upper()
            if not tag:
                report.blank_tags += 1
            elif tag not in report.tags:
                report.tags.append(tag)
        if kind in {"state", "boot"}:
            date_field = fields.get("date") or fields.get("start")
            if date_field:
                report.mod_date_shapes.add("parsed" if parse_date(date_field) else f"unparsed: {date_field}")
            converters = {**{k: c for k, (_, c) in FIELDS.items()}, **{k: int for k in COUNTERS}}
            for key, convert in converters.items():
                if key not in fields:
                    continue
                try:
                    convert(fields[key])
                except ValueError:
                    report.literal[key] = fields[key]
                else:
                    report.expanded[key] = fields[key]
        elif kind == "evt":
            code = fields.get("kind", "?")
            report.events[code] = report.events.get(code, 0) + 1
    # A field that expanded on any line is real; a literal elsewhere was an
    # early tick, not a broken token.
    for key in list(report.literal):
        if key in report.expanded:
            del report.literal[key]
    return report
