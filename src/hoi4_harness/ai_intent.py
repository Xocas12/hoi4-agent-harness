"""What the game's AI intends: the ``ai_strategy`` entries in a country's ``ai`` block (#234).

Under game_ai the game's AI decides; the model only weights it. Live 11-29 Germany's AI declared
war on the USSR and the model learned of it afterwards, though the save had carried the AI's
plans all along: 150+ ``ai_strategy={ type=N id=I value=V }`` entries in Germany's ``ai`` block,
with ``id`` a country's index in the save's country list (1-based) and ``type`` a number the
save never names.

Fair play: only the player's OWN country's ``ai`` block is read into the brief, the game's AI
that the model steers under game_ai. Another country's plans are what no human player sees
without debug mode, so ``WorldObserver.intent_lines`` reads ``self.me`` and nothing else, and no
tool lets the model ask for another tag. (The calibration plants weights on a remote country; run
it in a throwaway game, not a campaign.)

The names come from a calibration (``calibration_lines`` / ``calibrate``): a remote country gets
one strategy of each kind through the console, each with its own weight, the game saves, and the
weights read back give number -> name. The table is kept per game version in
``data/ai_strategy_types.json``; without one for the running version the brief says nothing
rather than guess.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

TYPES_FILE = Path(__file__).parent / "data" / "ai_strategy_types.json"

#: The strategies the calibration plants, each with its own weight (CALIBRATION_BASE + n).
CALIBRATED = (
    "alliance", "antagonize", "befriend", "conquer", "consider_weak", "contain", "declare_war",
    "dont_join_wars_with", "ignore", "ignore_claim", "influence", "prepare_for_war", "protect",
    "send_lend_lease_desire", "send_volunteers_desire", "support", "invade",
)
CALIBRATION_BASE = 3100
CALIBRATION_HOST = "TIB"         # far from every war, so the planted weights change nothing
CALIBRATION_TARGET = "BHU"

#: Plans that lead to a war, and the ones that keep the peace, for the brief.
WAR_PLANS = ("declare_war", "prepare_for_war", "conquer", "invade", "antagonize", "contain")
PEACE_PLANS = ("protect", "befriend", "alliance", "support", "ignore", "consider_weak")

_ENTRY = re.compile(r"ai_strategy=\{\s*type=(\d+)\s+id=(\d+)\s+value=(-?\d+)\s*\}")


@dataclass(frozen=True)
class Plan:
    kind: str           # the strategy name, or "type N" when the table does not know it
    target: str         # a country tag
    value: int


def ai_block(text: str, tag: str) -> str:
    """The ``ai={ ... }`` block of ``tag``'s country block, or "" when there is none."""
    start = text.find("\ncountries={")
    if start < 0:
        return ""
    head = re.compile(rf"\n\t{re.escape(tag.upper())}=\{{\n").search(text, start)
    if not head:
        return ""
    end = text.find("\n\t}\n", head.end())
    block = "\n" + text[head.end():end if end > 0 else len(text)]   # ai={ may be the first line
    at = block.find("\n\t\tai={")
    if at < 0:
        return ""
    close = block.find("\n\t\t}\n", at)
    return block[at:close if close > 0 else len(block)]


def entries(text: str, tag: str) -> list[tuple[int, int, int]]:
    """``(type, country index, value)`` for every country-targeted strategy of ``tag``."""
    return [(int(t), int(i), int(v)) for t, i, v in _ENTRY.findall(ai_block(text, tag))]


_VERSION = re.compile(r'version="[^"]*?v(\d+\.\d+)')


def save_version(text: str) -> str | None:
    """The game's major.minor version from a save's header (``version="... v1.20.1.0 ..."``)."""
    found = _VERSION.search(text[:4000])
    return found.group(1) if found else None


def load_types(version: str, path: Path = TYPES_FILE) -> dict[int, str]:
    try:
        table = json.loads(path.read_text(encoding="utf-8")).get(version) or {}
    except (OSError, ValueError):
        return {}
    return {int(k): v for k, v in table.items()}


def plans(text: str, tag: str, order: list[str], types: dict[int, str]) -> list[Plan]:
    """``tag``'s plans toward other countries, named where the table knows the type."""
    out = []
    for kind, index, value in entries(text, tag):
        if not 1 <= index <= len(order):
            continue
        out.append(Plan(types.get(kind, f"type {kind}"), order[index - 1], value))
    return out


def brief_lines(found: list[Plan], at_war: set[str] = frozenset(), n: int = 6) -> list[str]:
    """The AI's strongest named plans; war plans toward countries not yet at war come first."""
    named = [p for p in found if not p.kind.startswith("type ") and p.value > 0]
    if not named:
        return []
    war = sorted((p for p in named if p.kind in WAR_PLANS and p.target not in at_war),
                 key=lambda p: -p.value)
    rest = sorted((p for p in named if p not in war), key=lambda p: -p.value)
    shown = (war + rest)[:n]
    out = ["The game's AI is weighing (its plans in the save; weights, higher = more likely):"]
    out += [f"  {p.kind} {p.target} {p.value}" + ("  <- not at war yet" if p in war else "")
            for p in shown]
    if war:
        out.append("  A war plan you do not want: set_ai_directive avoid_war <TAG> weighs it down.")
    return out


# --- calibration ------------------------------------------------------------------------------


def calibration_lines(host: str = CALIBRATION_HOST, target: str = CALIBRATION_TARGET) -> list[str]:
    """The console lines that plant one strategy of each kind, each with its own weight."""
    return [f'eval_effect {host} = {{ add_ai_strategy = {{ type = {kind} id = "{target}" '
            f"value = {CALIBRATION_BASE + n} }} }}"
            for n, kind in enumerate(CALIBRATED, 1)]


def calibrate(text: str, host: str = CALIBRATION_HOST, target: str = CALIBRATION_TARGET,
              order: list[str] | None = None) -> dict[int, str]:
    """number -> name from a save taken after ``calibration_lines`` ran. Only entries aimed at
    ``target`` with a planted weight count (the host's own plans have other weights)."""
    by_value = {CALIBRATION_BASE + n: kind for n, kind in enumerate(CALIBRATED, 1)}
    index = (order.index(target) + 1) if order and target in order else None
    out: dict[int, str] = {}
    for kind, ident, value in entries(text, host):
        name = by_value.get(value)
        if name and (index is None or ident == index):
            out[kind] = name
    return out


def save_types(version: str, table: dict[int, str], path: Path = TYPES_FILE) -> None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[version] = {str(k): v for k, v in sorted(table.items())}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
