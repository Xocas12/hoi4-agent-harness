"""Per-country playbooks (step 2 of the plan): the opening a casual player follows, for the
campaign's country, in the system prompt; and its switch date for the economy check.

``guidance/playbooks/<TAG>.md`` holds a short front matter (``switch_to_military: YYYY-MM-DD``)
and the plan: economy, templates, production, research, the sequence of wars and what to watch.
They are vanilla 1.20 openings at the level a casual player keeps in their head, written to be
checked against the brief, not obeyed against it.
"""

from __future__ import annotations

import re
from pathlib import Path

DIR = Path(__file__).parent / "guidance" / "playbooks"
FRONT = re.compile(r"^---\n(.*?)\n---\n", re.S)


def load(tag: str | None) -> tuple[str, dict[str, str]]:
    """(text without the front matter, front matter) for ``tag``; ("", {}) when there is none."""
    if not tag:
        return "", {}
    path = DIR / f"{tag.upper()}.md"
    if not path.exists():
        return "", {}
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    meta: dict[str, str] = {}
    found = FRONT.match(text)
    if found:
        for line in found.group(1).splitlines():
            key, _, value = line.partition(":")
            if key.strip():
                meta[key.strip()] = value.strip()
        text = text[found.end():]
    return text.strip(), meta


def section(tag: str | None, playset: str | None = None) -> str:
    """The playbook as a system-prompt section, or "" (no playbook, or a mod: the openings are
    vanilla's and a total conversion's country of the same tag is another country)."""
    if playset and playset != "vanilla":
        return ""
    text, _meta = load(tag)
    if not text:
        return ""
    return (text + "\n\nThe playbook is a casual player's opening, not an order: when the brief "
            "shows the situation has moved (an early war, a lost front, a different ally), adapt "
            "it and say so in a note.")


def switch_date(tag: str | None) -> str | None:
    return load(tag)[1].get("switch_to_military") or None


def available() -> list[str]:
    return sorted(p.stem for p in DIR.glob("*.md"))
