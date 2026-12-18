"""The mod's world-diplomacy lines (mod/llm_bridge/common/scripted_effects/llm_bridge_world.txt).

One line per change in the world's diplomacy, as a player would hear of it::

    [15:09:19][1942.02.14.01]: LLMB|v5|diplo|k=faction_join|tag=HUN|other=GER|on=1

``k`` is one of :data:`KINDS`; ``tag`` the actor (the joiner, the guarantor, the country with the
access, the lend-leaser, a peace conference's winner, the country whose divisions are cut off);
``other`` the counterpart (the faction leader, the guaranteed, the country giving access, the
receiver, the loser), empty for ``encircled``; ``on`` 1 when the relation starts, 0 when it ends
(``faction_leave`` is always 0, ``faction_join`` and ``faction_create`` always 1).

This module only reads the lines; what the harness does with them is elsewhere.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: Every kind the format allows. ``supply_low`` is reserved: 1.20 has no supply trigger, so the
#: mod never prints it (see the header of llm_bridge_world.txt).
KINDS = ("guarantee", "nap", "access", "lendlease", "faction_join", "faction_create",
         "faction_leave", "peace", "supply_low", "encircled")

#: Kinds where ``other`` may be empty.
NO_OTHER = ("supply_low", "encircled")

LINE = re.compile(
    r"(?:\[[^\]]*\]\[(?P<date>\d{3,4}\.\d{1,2}\.\d{1,2})(?:\.\d{1,2})?\]: )?"
    r"LLMB\|v5\|diplo\|k=(?P<k>[a-z_]+)\|tag=(?P<tag>[A-Z][A-Z0-9]{2})"
    r"\|other=(?P<other>[A-Z][A-Z0-9]{2})?\|on=(?P<on>[01])\s*$")


@dataclass(frozen=True)
class DiploLine:
    kind: str
    tag: str
    other: str          # "" for encircled / supply_low
    on: bool
    date: str = ""      # the engine's prefix date, "1942.02.14", when the line carries one


def parse(line: str) -> DiploLine | None:
    """One game.log line, or None when it is not a well-formed diplo line (an unexpanded
    ``[?...`` token, an unknown kind, an empty ``other`` where one is required)."""
    m = LINE.search(line)
    if not m or m.group("k") not in KINDS:
        return None
    other = m.group("other") or ""
    if not other and m.group("k") not in NO_OTHER:
        return None
    return DiploLine(m.group("k"), m.group("tag"), other, m.group("on") == "1", m.group("date") or "")
