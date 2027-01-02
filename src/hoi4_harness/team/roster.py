"""Who runs which area of a country (docs/team-play.md, "Roles").

The areas are the control profile's domains (control_profile.DOMAINS): there is no second split.
A member owns whole domains, and a domain has exactly one owner at a time, so "who may order this"
has one answer. A domain nobody was given is the head's (a country a model plays) or the person's
(a country a person plays).
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .. import control_profile as CP

HEAD = "head"
PERSON = "person"
#: What the harness itself is called in the journal (a default ruling, a cancelled order).
HARNESS = "harness"

#: The standard setup (``--team standard``, ``--delegate standard``): who it is made of is in
#: data/team_standard.json and nowhere else.
PRESET = "standard"
PRESET_FILE = Path(__file__).resolve().parents[1] / "data" / "team_standard.json"

#: The specialists by name: member -> (its areas, what it is called in a prompt and to the person).
STANDARD: dict[str, tuple[tuple[str, ...], str]] = {
    "army": (("fronts", "micro", "templates", "doctrines"), "chief of the army"),
    "air": (("air", "raids"), "chief of the air force"),
    "navy": (("navy",), "chief of the navy"),
    "intelligence": (("intelligence",), "head of intelligence"),
    "politics": (("politics", "diplomacy", "events", "focus"), "head of politics and diplomacy"),
    "economy": (("production", "construction", "research", "trade", "projects"),
                "head of the economy"),
}
#: Areas that stay with the head and are never handed to a specialist: the country's own course and
#: the clock.
HEAD_ONLY = ("strategy", "timing")
#: Who speaks for the country while the head is down, first one that is up. The deputy gets the
#: head's urgent alerts; it does not get the head's areas (docs/team-play.md, "When a part fails").
DEPUTIES = ("army", "politics", "economy", "navy", "air", "intelligence")

_NAME = re.compile(r"^[a-z][a-z0-9_]{1,19}$")
_RESERVED = (HEAD, PERSON, HARNESS, "global", "all", "none", "full", PRESET, "rule", "desk", "urgent")


@dataclass(frozen=True)
class Member:
    name: str
    areas: tuple[str, ...]
    title: str = ""
    #: ``plan`` or ``chat``: the base model it runs on unless --role-model says otherwise ("": what
    #: role_models.py has for its name).
    model: str = ""
    #: The time one turn may take (None: lane.DEADLINE_S).
    deadline_s: float | None = None
    #: One more thing its prompt says about its job.
    note: str = ""

    def words(self) -> str:
        return self.title or f"head of {', '.join(self.areas)}"


@dataclass
class Roster:
    """The members of one country's team and the seat it is played from (``llm``: a model's
    country; ``person``: a person's, who delegated some areas)."""

    members: dict[str, Member] = field(default_factory=dict)
    seat: str = "llm"
    #: :data:`PRESET` when it is the standard setup, "" for one named on the command line.
    preset: str = ""

    @property
    def rest(self) -> str:
        """Who owns a domain no member was given."""
        return PERSON if self.seat == PERSON else HEAD

    def owners(self) -> dict[str, str]:
        """domain -> its owner at the start."""
        out = {name: self.rest for name in CP.DOMAINS}
        for member in self.members.values():
            for area in member.areas:
                out[area] = member.name
        return out

    def member(self, name: str) -> Member | None:
        if name == HEAD:
            mine = tuple(d for d, who in self.owners().items() if who == HEAD)
            return Member(HEAD, mine, "head of the country" if self.seat != PERSON
                          else "chief of staff")
        return self.members.get(name)

    def names(self) -> list[str]:
        return list(self.members)

    def text(self) -> str:
        return ",".join(m.name if STANDARD.get(m.name, ((),))[0] == m.areas
                        else f"{m.name}={'+'.join(m.areas)}" for m in self.members.values())

    def spec(self) -> str:
        """What names this roster on a responder's command line. :meth:`text` says only who has
        which area, which is what the notes on disk compare; the preset's models and deadlines
        come with its name."""
        return self.preset or self.text()

    def words(self) -> str:
        """One line per member, for the prompts and the start-up lines."""
        return "\n".join(f"- {m.name} ({m.words()}): {', '.join(m.areas)}"
                         for m in self.members.values())


def from_data(data: dict, seat: str = "llm", preset: str = "") -> Roster:
    """A roster from its written form (data/team_standard.json): ``members``, and under ``head`` (a
    model's country) or ``person`` the areas nobody was given. Every area stands there exactly
    once. ValueError names what is wrong."""
    rest = PERSON if seat == PERSON else HEAD
    owner: dict[str, str] = {}

    def claim(who: str, areas) -> tuple[str, ...]:
        for area in areas:
            if area not in CP.DOMAINS:
                raise ValueError(f"{who}: {area!r} is not an area ({', '.join(CP.DOMAINS)})")
            if area in owner:
                raise ValueError(f"{area} is given to both {owner[area]} and {who}")
            if area in HEAD_ONLY and who != rest:
                raise ValueError(f"{who}: {area} stays with the {rest}")
            owner[area] = who
        return tuple(areas)

    members: dict[str, Member] = {}
    for row in data["members"]:
        name = str(row["name"])
        if name in _RESERVED or not _NAME.match(name):
            raise ValueError(f"{name!r} cannot be a team member's name")
        if name in members:
            raise ValueError(f"{name} is named twice")
        if not row["areas"]:
            raise ValueError(f"{name}: no area given")
        if row.get("model", "") not in ("", "plan", "chat"):
            raise ValueError(f"{name}: model is plan or chat, not {row['model']!r}")
        members[name] = Member(name, claim(name, row["areas"]), row.get("title", ""),
                               row.get("model", ""), row.get("deadline_s"), row.get("note", ""))
    claim(rest, data[rest])
    if none := [a for a in CP.DOMAINS if a not in owner]:
        raise ValueError(f"nobody is given {', '.join(none)}")
    return Roster(members, seat, preset)


@functools.lru_cache(maxsize=1)
def _preset_data() -> dict:
    return json.loads(PRESET_FILE.read_text(encoding="utf-8"))


def standard(seat: str = "llm") -> Roster:
    """The standard setup for a model's country, or the standard helpers of a person's."""
    return from_data(_preset_data()["delegate" if seat == PERSON else "team"], seat, PRESET)


def parse(spec: str | None, seat: str = "llm") -> Roster | None:
    """``--team`` / ``--delegate``: ``standard`` (:func:`standard`), ``full`` (every specialist), or
    a comma list of members,
    each a standard name (``air``) or ``name=area+area`` (``war=fronts+micro+air+navy``). A standard
    name takes its standard areas less the ones another entry names itself. None: no team.

    ValueError names what is wrong: an unknown area, one area given twice, a reserved name."""
    text = str(spec or "").strip().lower()
    if text in ("", "none", "off", "no"):
        return None
    if text == PRESET:
        return standard(seat)
    if text == "full":
        text = ",".join(STANDARD)
    entries: list[tuple[str, tuple[str, ...] | None]] = []
    for part in [p.strip() for p in text.split(",") if p.strip()]:
        name, sep, areas = part.partition("=")
        name = name.strip()
        if name == PRESET:
            raise ValueError(f"{PRESET} is a whole setup: it stands alone, without other members")
        if name in _RESERVED or not _NAME.match(name):
            raise ValueError(f"{name!r} cannot be a team member's name")
        if any(name == n for n, _ in entries):
            raise ValueError(f"{name} is named twice")
        if not sep:
            if name not in STANDARD:
                raise ValueError(f"{name!r} is not a standard member ({', '.join(STANDARD)}); "
                                 f"give its areas: {name}=air+navy")
            entries.append((name, None))
            continue
        given = tuple(dict.fromkeys(a.strip() for a in areas.split("+") if a.strip()))
        if not given:
            raise ValueError(f"{name}: no area given")
        for area in given:
            if area not in CP.DOMAINS:
                raise ValueError(f"{name}: {area!r} is not an area ({', '.join(CP.DOMAINS)})")
            if area in HEAD_ONLY:
                raise ValueError(f"{name}: {area} stays with the head"
                                 if seat != PERSON else f"{name}: {area} cannot be delegated")
        entries.append((name, given))
    taken: dict[str, str] = {}
    for name, given in entries:
        for area in given or ():
            if area in taken:
                raise ValueError(f"{area} is given to both {taken[area]} and {name}")
            taken[area] = name
    members = {}
    for name, given in entries:
        areas = given if given is not None else tuple(a for a in STANDARD[name][0] if a not in taken)
        if not areas:
            raise ValueError(f"{name}: every area of it was given to another member")
        members[name] = Member(name, areas, STANDARD[name][1] if name in STANDARD else "")
    return Roster(members, seat)


def deputy(roster: Roster, up: Iterable[str]) -> str | None:
    """Who takes the head's urgent alerts while the head is down."""
    up = set(up)
    if roster.preset:                        # its file names them in this order
        return next((n for n in roster.members if n in up), None)
    order = [n for n in DEPUTIES if n in roster.members]
    order += [n for n in roster.members if n not in order]
    return next((n for n in order if n in up), None)
