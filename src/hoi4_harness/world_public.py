"""What every player can see of the whole world, read from the game's newest text save.

``world.py`` reads one country's own picture (its army, its fronts, what its intel shows of its
neighbours). A person playing also sees the rest of the world on the map and in the diplomacy
screens: every war, faction, guarantee, pact, puppet, embargo, volunteer force, civil war and the
world-tension log. This module reads those public facts for every country, in one pass over the
save (about 20 s for a 60 MB save; ``WorldWatch`` runs it in a thread).

Paths were checked against a 1.20 autosave of 1937 (12-16): relations sit under
``countries/<A>/diplomacy/active_relations/<B>/<kind>={ first second start_date }``, volunteers
under ``countries/<A>/volunteers_sent`` (division ids) and ``theatres/theatre/volunteers_theatre``
(where they fight), divisions in transit under ``countries/<A>/volunteers_transfer``, the tension
log under ``threat/threat``, factions under top-level ``faction``.

Checked again on a 1.20.2 save of 1940.1.1 (12-16): ``countries/<T>/cosmetic_tag`` (the name the
game shows: FRA_FREE, SOV_left_opposition, LIVONIA), ``capital`` / ``original_capital`` (state
ids) and ``diplomacy/{capitulated, capitulated_date, last_surrender_date}`` (the flag stays after
the peace: France keeps it holding only French India), ``puppet={ autonomy_state }``,
``non_aggression_pact={ end_date }``, ``active_relations/<B>/truce_until``, war goals under
``diplomacy/wargoals/<type>={ wargoaldata_actor wargoaldata_recipient states expire }``,
expeditionary forces as divisions in the holder's ``units`` with ``expeditionary_owner``, and
each tension entry's ``date`` (the log is in save order, grouped by country, not by date).
"""

from __future__ import annotations

import functools
import os
import re
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import playset_countries
from .loctext import strip_codes

# A quoted string may carry an escaped quote (the engine reads ``\"`` inside quotes: the install's
# common/decisions/AFG.txt has ``"name = \"Sikh Division\" ..."``), so a player-typed name with a
# quote does not end the string early and swallow the fields after it (#722).
_TOKEN = re.compile(rb'"(?:[^"\\]|\\.)*"|[{}=]|[^\s{}="]+')

#: Relations kept, and how a line about each reads. Trade and market access are left out:
#: hundreds of them, and a player does not read them as news.
RELATIONS = {
    "war_relation": "at war with",
    "guarantee": "guarantees",
    "non_aggression_pact": "has a non-aggression pact with",
    "puppet": "has as a subject",
    "military_access": "has military access from",
    "docking_rights": "has docking rights from",
    "air_base_access": "has air base access from",
    "embargo": "embargoes",
}
MAX_FACTS = 120
MAX_MAP = 150
MAX_GOALS = 40
MAX_TENSION = 15


class SaveUnreadable(Exception):
    pass


@dataclass
class Country:
    tag: str
    original_tag: str = ""
    ruling_party: str = ""
    civil_war_target: str = ""
    #: The name the game shows comes from this before the tag (FRA_FREE: "Free France").
    cosmetic_tag: str = ""
    #: The game counts it a major power (``major=yes``).
    major: bool = False
    capital: int = 0
    original_capital: int = 0
    capitulated: bool = False
    capitulated_date: str = ""
    divisions: int = 0
    volunteers_sent: int = 0
    volunteer_theatres: set[str] = field(default_factory=set)
    focus: str = ""
    focus_progress: float | None = None
    completed: list[str] = field(default_factory=list)
    #: Spirits and laws (the save's ``ideas``), timed ones' days left, dynamic modifiers' values.
    ideas: list[str] = field(default_factory=list)
    timed: dict[str, int] = field(default_factory=dict)
    dynamic: dict[str, list[float]] = field(default_factory=dict)
    #: Country flags set: name -> (value, the date it was set) as the save writes them; what a
    #: focus's ``available`` reads (focus_bypass, #615).
    flags: dict[str, tuple[int, str]] = field(default_factory=dict)


@dataclass
class PublicWorld:
    date: str = ""
    countries: dict[str, Country] = field(default_factory=dict)
    #: (kind, first, second) -> start date
    relations: dict[tuple[str, str, str], str] = field(default_factory=dict)
    factions: list[tuple[str, str, list[str]]] = field(default_factory=list)
    transfers: set[tuple[str, str]] = field(default_factory=set)
    tension: list[tuple[str, str, float]] = field(default_factory=list)
    #: The same entries with their dates: (tag, label, threat, date).
    threat_log: list[tuple[str, str, float, str]] = field(default_factory=list)
    #: (overlord, subject) -> autonomy level ("puppet", "reichsprotectorate"...).
    autonomy: dict[tuple[str, str], str] = field(default_factory=dict)
    #: (first, second) -> the day a non-aggression pact runs out.
    pact_ends: dict[tuple[str, str], str] = field(default_factory=dict)
    #: (a, b) with a < b -> the day a truce after a peace ends (only those after the save's date).
    truces: dict[tuple[str, str], str] = field(default_factory=dict)
    #: (owner, holder) -> divisions the owner lent as expeditionary forces.
    expeditionaries: dict[tuple[str, str], int] = field(default_factory=dict)
    #: (actor, target, type, number of states, expire date) per war goal held.
    wargoals: list[tuple[str, str, str, int, str]] = field(default_factory=list)
    #: state id -> owner tag, and controller tag where the save gives one (occupied states).
    owners: dict[int, str] = field(default_factory=dict)
    controllers: dict[int, str] = field(default_factory=dict)
    #: (holder, target) -> the holder's opinion of the target as its diplomacy screen totals it
    #: (``countries/<holder>/diplomacy/active_relations/<target>/cached_sum``; world.opinions_of).
    opinions: dict[tuple[str, str], int] = field(default_factory=dict)
    #: (holder, target) -> the opinion modifiers behind that total, in save order:
    #: (modifier, value, date, permanent). ``date`` is the save's own: after the save's date it is
    #: when a timed modifier runs out (``months = 36`` from the day it was given, checked 12-25).
    opinion_modifiers: dict[tuple[str, str], list[tuple[str, float, str, bool]]] = field(
        default_factory=dict)
    #: strategic region id -> {"weather": [kinds], "temperature": float}, from ``weather/regions``.
    weather_regions: dict[int, dict] = field(default_factory=dict)
    #: province id -> (temperature, mud, snow cover), from ``weather/provinces``.
    ground: dict[int, tuple[float, bool, float]] = field(default_factory=dict)

    def alive(self, tag: str) -> bool:
        """A country exists while it owns land; a save without states falls back on divisions."""
        if self.owners:
            return tag in self.owners.values()
        country = self.countries.get(tag)
        return bool(country and country.divisions)

    def at_war(self, a: str, b: str) -> bool:
        return (("war_relation", a, b) in self.relations
                or ("war_relation", b, a) in self.relations)


def _raw(path: Path) -> bytes:
    from .adapters.savegame import SaveCutShort, cut_short, save_bytes

    try:
        data = save_bytes(Path(path))   # the read the other readers of this save share
    except SaveCutShort as exc:
        # #891: the first part of a save is not a world with fewer countries in it
        raise SaveUnreadable(f"the file is cut short: {exc.why}") from exc
    if data[:2] == b"PK":
        with zipfile.ZipFile(Path(path)) as archive:
            inner = [n for n in archive.namelist() if n != "meta"] or archive.namelist()
            data = archive.read(inner[0])
        why = cut_short(data)
        if why:
            raise SaveUnreadable(f"the file is cut short: {why}")
    if data.startswith(b"HOI4bin"):
        raise SaveUnreadable("the save is binary: set save_as_binary=no in the game's settings")
    if not data.startswith(b"HOI4txt"):
        raise SaveUnreadable("not a HOI4 save")
    return data


def _text(value: bytes) -> str:
    if value[:1] == b'"' and value[-1:] == b'"' and len(value) >= 2:
        return value[1:-1].replace(b'\\"', b'"').decode("utf-8", "replace")
    return value.strip(b'"').decode("utf-8", "replace")


def _collects(path: list[str]) -> bool:
    """Whether the block at ``path`` is one whose fields are gathered and kept on closing."""
    depth = len(path)
    return ((depth == 6 and path[0] == "countries" and path[3] == "active_relations"
             and path[5] in RELATIONS)
            or (depth == 3 and path[0] == "countries" and path[2] == "volunteers_transfer")
            or (depth == 5 and path[0] == "countries" and path[2] == "diplomacy"
                and path[3] == "wargoals")
            or (depth == 1 and path[0] == "faction")
            or (depth == 2 and path[0] == "threat" and path[1] == "threat"))


#: The weather a strategic region can have (``weather/regions/<id>/<kind>=yes``, read on 1.20
#: saves of 1940-12 and 1942-09; clear weather writes no key).
WEATHER_KINDS = ("rain_light", "rain_heavy", "snow", "blizzard", "sandstorm", "arctic_water")


def _relation_path(path: list[str]) -> bool:
    """``countries/<A>/diplomacy/active_relations/<B>``: A's relation with B."""
    return (len(path) >= 5 and path[0] == "countries" and path[2] == "diplomacy"
            and path[3] == "active_relations")


def _float(value: bytes) -> float | None:
    try:
        return float(_text(value))
    except ValueError:
        return None


class _Reader:
    def __init__(self) -> None:
        self.world = PublicWorld()
        self.block: dict = {}
        self._timed: str | None = None
        self._dynamic: str | None = None
        #: the opinion modifier or weather entry being read
        self._opinion: dict | None = None
        self._weather: dict | None = None

    def country(self, tag: str) -> Country:
        if tag not in self.world.countries:
            self.world.countries[tag] = Country(tag)
        return self.world.countries[tag]

    def opened(self, path: list[str]) -> None:
        if len(path) == 4 and path[0] == "countries":
            if path[2] == "units" and path[3] == "division":
                self.country(path[1]).divisions += 1
            elif path[2] == "volunteers_sent":
                self.country(path[1]).volunteers_sent += 1
        if len(path) == 6 and path[5] == "opinion" and _relation_path(path):
            self._opinion = {}
        elif len(path) == 3 and path[0] == "weather" and path[1] in ("regions", "provinces"):
            self._weather = {}
        if _collects(path):
            self.block = {}

    def _read_extra(self, path: list[str], key: str | None, value: bytes) -> bool:
        """Opinions and weather (parity 4e): True when the value was one of theirs."""
        depth = len(path)
        if path[0] == "weather":
            if depth == 3 and self._weather is not None and key is not None:
                self._weather[key] = _text(value)
            return True
        if depth == 6 and path[5] == "opinion" and self._opinion is not None and _relation_path(path):
            if key is not None:
                self._opinion[key] = _text(value)
            return True
        if depth == 5 and key == "cached_sum" and _relation_path(path):
            found = _float(value)
            if found is not None:
                self.world.opinions[(path[1], path[4])] = round(found)
            return True
        return False

    def _close_extra(self, path: list[str]) -> None:
        depth = len(path)
        if depth == 6 and path[5] == "opinion" and self._opinion is not None and _relation_path(path):
            got, self._opinion = self._opinion, None
            try:
                amount = float(got.get("value", "0"))
            except ValueError:
                amount = 0.0
            if got.get("modifier"):
                self.world.opinion_modifiers.setdefault((path[1], path[4]), []).append(
                    (got["modifier"], amount, got.get("date", ""), got.get("do_not_expire") == "yes"))
        elif depth == 3 and path[0] == "weather" and self._weather is not None:
            got, self._weather = self._weather, None
            try:
                temperature = round(float(got.get("temperature", "0")), 1)
            except ValueError:
                temperature = 0.0
            if path[1] == "regions":
                try:
                    region = int(got.get("region") or path[2])
                except ValueError:
                    return
                if region <= 0:            # the save's sentinel entry "0"={ region=0 ... }
                    return
                self.world.weather_regions[region] = {
                    "weather": [k for k in WEATHER_KINDS if got.get(k) == "yes"],
                    "temperature": temperature}
            else:
                try:
                    province = int(got.get("province") or path[2])
                    snow = float(got.get("snow", "0"))
                except ValueError:
                    return
                if province <= 0:
                    return
                self.world.ground[province] = (temperature, got.get("mud") == "yes", round(snow, 1))

    def value(self, path: list[str], key: str | None, value: bytes) -> None:
        depth = len(path)
        if depth == 0:
            if key == "date":
                self.world.date = _text(value)
            return
        if self._read_extra(path, key, value):
            return
        if depth == 2 and path[0] == "states" and key in ("owner", "controller"):
            try:
                state = int(path[1])
            except ValueError:
                return
            (self.world.owners if key == "owner" else self.world.controllers)[state] = _text(value)
            return
        if _collects(path):
            if key is not None:
                self.block[key] = _text(value)
            return
        if (depth == 6 and path[3] == "wargoals" and path[5] == "states" and key is None
                and path[0] == "countries"):
            self.block["n_states"] = self.block.get("n_states", 0) + 1
            return
        if path[0] == "faction" and depth == 2 and path[1] == "members" and key is None:
            self.block.setdefault("members", []).append(_text(value))
            return
        if path[0] != "countries" or depth < 2:
            return
        tag = path[1]
        if depth == 2 and key in ("original_tag", "civil_war_target", "cosmetic_tag"):
            setattr(self.country(tag), key, _text(value))
        elif depth == 2 and key == "major":
            self.country(tag).major = _text(value) == "yes"
        elif depth == 2 and key in ("capital", "original_capital"):
            try:
                setattr(self.country(tag), key, int(_text(value)))
            except ValueError:
                pass
        elif depth == 3 and path[2] == "diplomacy" and key == "capitulated":
            self.country(tag).capitulated = _text(value) == "yes"
        elif depth == 3 and path[2] == "diplomacy" and key == "capitulated_date":
            self.country(tag).capitulated_date = _text(value)
        elif depth == 5 and path[3] == "active_relations" and key == "truce_until":
            until = _text(value)
            if _date_key(until) > _date_key(self.world.date):
                pair = tuple(sorted((tag, path[4])))
                self.world.truces[pair] = until            # type: ignore[index]
        elif depth == 4 and path[2] == "units" and key == "expeditionary_owner":
            pair = (_text(value), tag)
            self.world.expeditionaries[pair] = self.world.expeditionaries.get(pair, 0) + 1
        elif depth == 3 and path[2] == "politics" and key == "ruling_party":
            self.country(tag).ruling_party = _text(value)
        elif depth == 3 and path[2] == "focus" and key == "current":
            self.country(tag).focus = _text(value)
        elif depth == 3 and path[2] == "focus" and key == "progress":
            try:
                self.country(tag).focus_progress = float(_text(value))
            except ValueError:
                pass
        elif depth == 3 and path[2] == "focus" and key == "completed":
            self.country(tag).completed.append(_text(value))
        elif depth == 4 and path[2] == "flags" and key in ("value", "date"):
            got = self.country(tag).flags.get(path[3], (1, ""))
            if key == "date":
                got = (got[0], _text(value))
            else:
                try:
                    got = (int(float(_text(value))), got[1])
                except ValueError:
                    pass
            self.country(tag).flags[path[3]] = got
        # The spirits sit in the country's politics block (countries/SOV/politics/ideas).
        elif depth == 4 and path[2] == "politics" and path[3] == "ideas" and key is None:
            self.country(tag).ideas.append(_text(value))
        elif depth == 4 and path[2] == "politics" and path[3] == "timed_idea" and key == "idea":
            self._timed = _text(value)
        elif (depth == 4 and path[2] == "politics" and path[3] == "timed_idea" and key == "days"
              and self._timed):
            self.country(tag).timed[self._timed] = int(float(_text(value)))
        elif depth == 4 and path[2] == "dynamic_modifier" and key == "modifier":
            self._dynamic = _text(value)
            self.country(tag).dynamic[self._dynamic] = []
        elif (depth == 5 and path[2] == "dynamic_modifier" and path[4] == "value" and key is None
              and self._dynamic):
            try:
                self.country(tag).dynamic[self._dynamic].append(float(_text(value)))
            except ValueError:
                pass
        elif depth == 4 and path[2] == "theatres" and key == "volunteers_theatre":
            self.country(tag).volunteer_theatres.add(_text(value))

    def closed(self, path: list[str]) -> None:
        if self._opinion is not None or self._weather is not None:
            self._close_extra(path)
        if not _collects(path):
            return
        block, self.block, world = self.block, {}, self.world
        if path[0] == "countries" and len(path) == 6:
            if block.get("first") and block.get("second"):
                pair = (block["first"], block["second"])
                world.relations[(path[5], *pair)] = block.get("start_date", "")
                if path[5] == "puppet" and block.get("autonomy_state"):
                    world.autonomy[pair] = block["autonomy_state"].replace("autonomy_", "")
                if path[5] == "non_aggression_pact" and block.get("end_date"):
                    world.pact_ends[pair] = block["end_date"]
        elif path[0] == "countries" and len(path) == 5:
            actor = block.get("wargoaldata_actor") or path[1]
            if block.get("wargoaldata_recipient"):
                world.wargoals.append((actor, block["wargoaldata_recipient"],
                                       block.get("type") or path[4], block.get("n_states", 0),
                                       block.get("expire", "")))
        elif path[0] == "countries":
            if block.get("from") and block.get("to"):
                world.transfers.add((block["from"], block["to"]))
        elif path[0] == "faction":
            name = block.get("name") or block.get("template") or "faction"
            name = name.replace("faction_template_", "").replace("_", " ")
            if block.get("members"):
                world.factions.append((name, block.get("ideology", ""), list(block["members"])))
        elif path[0] == "threat" and block.get("tag") and block.get("label", "").strip():
            try:
                amount = float(block.get("threat", 0))
            except ValueError:
                amount = 0.0
            # the save writes the label's colour codes as control bytes (loctext)
            label = " ".join(strip_codes(block["label"]).split())
            world.tension.append((block["tag"], label, amount))
            world.threat_log.append((block["tag"], label, amount,
                                     block.get("date", "")))


def _date_key(text: str) -> tuple[int, ...]:
    """``1940.1.3.12`` -> (1940, 1, 3, 12); () when there is no date."""
    try:
        return tuple(int(x) for x in text.split(".") if x)
    except ValueError:
        return ()


def _day(text: str) -> str:
    return ".".join(text.split(".")[:3])


def _shallow(depth: int) -> bytes:
    """A balanced block at most ``depth`` deep, strings inside it included, as a pattern."""
    run = rb'[^{}"]*(?:"[^"\\]*(?:\\.[^"\\]*)*"[^{}"]*)*'
    pattern = rb'\{' + run + rb'\}'
    for _ in range(depth - 1):
        pattern = rb'\{' + run + rb'(?:' + pattern + run + rb')*\}'
    return pattern


#: Braces and strings only, a block up to four deep in one match: how a block nothing reads
#: is stepped over (the strings as _TOKEN reads them, so a brace inside one is not counted).
_SKIP = re.compile(_shallow(4) + rb'|"(?:[^"\\]|\\.)*"|[{}]')

#: The blocks under ``countries/<tag>`` that _Reader reads anything inside of.
_COUNTRY_PARTS = frozenset({"diplomacy", "volunteers_transfer", "units", "volunteers_sent",
                            "politics", "focus", "flags", "dynamic_modifier", "theatres"})


def _inside_read(path: list[str]) -> bool:
    """Whether _Reader reads anything inside the block just opened at ``path`` (#637).

    The parse is a token walk of the whole save, about 75 MB by 1941, and most of it (the
    map's provinces, every division's insides, the AI's plans) is never looked at. A block
    this says no to is stepped over by its braces alone: its own opened/closed still run, its
    insides make no calls. It must say yes to every path _Reader.opened, value or closed acts
    on below it; test_637_public_parse_skip compares the result with the full walk."""
    depth = len(path)
    top = path[0]
    if depth == 1:
        return top in ("countries", "states", "faction", "threat", "weather")
    if top == "states":
        return depth == 2                              # states/<id>: owner, controller
    if top == "weather":
        return depth <= 3 and path[1] in ("regions", "provinces")
    if top == "threat":
        return depth == 2 and path[1] == "threat"
    if top == "faction":
        return depth == 2 and path[1] == "members"
    # countries
    if depth == 2:
        return True
    part = path[2]
    if depth == 3:
        return part in _COUNTRY_PARTS
    if depth == 4:
        if part == "diplomacy":
            return path[3] in ("active_relations", "wargoals")
        if part == "politics":
            return path[3] in ("ideas", "timed_idea")
        return part in ("units", "flags", "dynamic_modifier", "theatres")
    if depth == 5:
        if part == "diplomacy":
            return True                                # a relation, a war goal
        return part == "dynamic_modifier" and path[4] == "value"
    if depth == 6 and part == "diplomacy":
        if path[3] == "active_relations":
            return path[5] in RELATIONS or path[5] == "opinion"
        return path[3] == "wargoals" and path[5] == "states"
    return False


def _block_end(data: bytes, start: int) -> int | None:
    """The offset just past the brace that closes the block opened before ``start``; None when
    the text ends inside it."""
    depth = 1
    for match in _SKIP.finditer(data, start):
        token = match.group()
        if token == b"{":
            depth += 1
        elif token == b"}":
            depth -= 1
            if not depth:
                return match.end()
    return None


#: What stands between two braces: a key with its ``=`` (within the 8 bytes parse looks ahead),
#: a value, or a lone ``=``. Only for a save with no backslash in it (saveindex).
_ENTRY = re.compile(rb'("[^"]*"|[^\s{}="]+)(\s{0,7}=)?|=')


def _walk(data: bytes, index) -> PublicWorld:
    """parse(skip=True) by the save's brace index (#637): the same calls to _Reader, in the
    same order, but a block is known by its braces before any of it is read. Its children are
    stepped to one by one, a child nothing reads is passed over without a scan, and only the
    text between the children (the block's own keys and values) is cut into tokens."""
    reader = _Reader()
    opened, value, closed = reader.opened, reader.value, reader.closed
    raw, mate, count = index.raw, index.mate, index.count
    entries = _ENTRY.findall
    names: dict[bytes, str] = {}  # a key's text, decoded once: a save has few different keys
    path: list[str] = []
    pending: str | None = None
    stack: list[int] = []         # the closing brace of each block being read, outermost first
    stop = count                  # the number of the brace that closes the block being read
    at, k = 0, 0                  # where its unread text starts, and the next brace in it
    while True:
        brace = int(raw[k]) if k < count else len(data)
        for token, key in entries(data, at, brace):
            if key:
                pending = names.get(token)
                if pending is None:
                    pending = names[token] = _text(token)
            elif token:
                value(path, pending, token)
                pending = None
        if k >= stop:                                 # the block's own closing brace
            if not stack:
                return reader.world
            closed(path)
            path.pop()
            pending = None
            stop = stack.pop()
            at, k = brace + 1, k + 1
            continue
        path.append(pending if pending is not None else "")
        pending = None
        opened(path)
        close = int(mate[k])
        if _inside_read(path):
            stack.append(stop)
            stop = close
            at, k = brace + 1, k + 1
        else:
            closed(path)
            path.pop()
            at, k = int(raw[close]) + 1, close + 1


def parse(data: bytes, *, skip: bool = True) -> PublicWorld:
    """The public world in the text of a save. ``skip`` steps over the blocks nothing reads
    (_inside_read); ``skip=False`` is the full token walk, kept to check the skip against.

    #637: with the save's brace index the walk is _walk; without one (no numpy, a text the
    index cannot be sure of) every token is matched and a skipped block's braces are counted,
    as before."""
    from .adapters import saveindex

    index = saveindex.of_bytes(data) if skip else None
    if index is not None:
        return _walk(data, index)
    reader = _Reader()
    path: list[str] = []
    pending: str | None = None
    pos = 0
    while pos is not None:
        resume, pos = pos, None
        for match in _TOKEN.finditer(data, resume):
            token = match.group()
            if token == b"=":
                continue
            if token == b"{":
                path.append(pending if pending is not None else "")
                pending = None
                reader.opened(path)
                if skip and not _inside_read(path):
                    pos = _block_end(data, match.end())
                    if pos is not None:            # else the save ends inside it: nothing more
                        reader.closed(path)
                        path.pop()
                    break
            elif token == b"}":
                if path:
                    reader.closed(path)
                    path.pop()
                pending = None
            elif data[match.end():match.end() + 8].lstrip()[:1] == b"=":
                pending = _text(token)
            else:
                reader.value(path, pending, token)
                pending = None
    return reader.world


#: Set by WorldWatch.check around its read: the bytes then ride along as ``world._bytes``, and
#: the watch takes them off and shares them with the plugin views (other readers keep nothing).
_KEEP_BYTES = threading.local()


def read(path: Path) -> PublicWorld:
    """The public world of the save at ``path``."""
    data = _raw(path)
    world = parse(data)
    if getattr(_KEEP_BYTES, "on", False):
        world.__dict__["_bytes"] = data
    return world


# --- names --------------------------------------------------------------------------------

_LOC = re.compile(r'^\s*([A-Za-z][A-Za-z0-9_]*):\d*\s*"([^"]*)"')
_REF = re.compile(r"\$([A-Za-z0-9_]+)\$")


#: A localisation key that names a country: ``GER``, ``GER_DEF``, ``GER_ADJ``, ``GER_fascism``,
#: ``FRA_FREE_democratic``, ``NCR_democratic_DEF`` (display_name reads these).
_COUNTRY_KEY = re.compile(r"^[A-Z][A-Z0-9]{2}(?:_[A-Z][A-Z0-9]*)*(?:_[a-z][a-z0-9_]*?)?(?:_DEF|_ADJ)?$")
_PLAYSET_LOC: dict[str, tuple[dict[str, str], dict[int, str]]] = {}


def _playset_key(playset) -> str:
    return "|".join([str(playset.game_dir)] + [str(m.path) for m in getattr(playset, "mods", ())])


def _playset_loc(playset) -> tuple[dict[str, str], dict[int, str]]:
    """``(country keys -> English text, state id -> English name)`` over the playset's English
    localisation as the game loads it (mods override the base game, ``replace_path`` honoured,
    every file and subfolder: a total conversion names its countries wherever it likes, #656)."""
    key = _playset_key(playset)
    if key in _PLAYSET_LOC:
        return _PLAYSET_LOC[key]
    names: dict[str, str] = {}
    states: dict[int, str] = {}
    from_mods: set[str] = set()
    base = os.path.normcase(os.path.abspath(playset.game_dir))
    files = [path for path in playset.layered("localisation", "*.yml")
             if "english" in path.as_posix().lower()]
    # a key defined twice keeps the last layer's text unless the earlier one sits in replace/
    files.sort(key=lambda path: "replace" in path.parent.parts)
    for path in files:
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        modded = not os.path.normcase(os.path.abspath(path)).startswith(base + os.sep)
        for line in text.splitlines():
            m = _LOC.match(line)
            if not m:
                continue
            if m[1].startswith("STATE_"):
                if (s := _STATE_LOC.match(line)) is not None:
                    states[int(s[1])] = s[2]
            elif _COUNTRY_KEY.match(m[1]):
                names[m[1]] = m[2]
                if modded:
                    from_mods.add(m[1])
                else:
                    from_mods.discard(m[1])
    # A tag a mod points at another country than the base game's keeps none of the base game's
    # names: KaiserreduX's RUS is Russia, the base game's RUS "Reichskommissariat Nordamerika"
    # (live 12-27, the chat panel). Its own names (RUS_totalist ...) stay; with none, the tag.
    _drop_base_names(names, from_mods, redefined_tags(playset))
    _PLAYSET_LOC[key] = names, states
    return names, states


def _drop_base_names(names: dict[str, str], from_mods: set[str], redefined) -> None:
    """Take out of ``names`` every key of a tag in ``redefined`` (the tag itself, or the tag
    and ``_`` and more) that no mod file gave. One pass over the names (#1093): asking each tag
    for its keys in turn was 255 tags times 180,000 names on KaiserreduX, about 10 s of every
    process that reads the names (play-ai and each country's helper)."""
    tags = set(redefined)
    if not tags:
        return
    sizes = {len(tag) for tag in tags}
    for name_key in [k for k in names if k not in from_mods and any(
            k[:n] in tags and (len(k) == n or k[n] == "_") for n in sizes)]:
        del names[name_key]


_TAG_FILE = re.compile(r'^\s*([A-Z][A-Z0-9]{2})\s*=\s*"?([^"#\n]+?)"?\s*(?:#.*)?$', re.M)


def _tag_files(paths) -> dict[str, str]:
    out: dict[str, str] = {}
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for tag, target in _TAG_FILE.findall(text):
            if tag != "TAG":
                out[tag] = target.strip().replace("\\", "/").lower()
    return out


def redefined_tags(playset) -> set[str]:
    """Tags the playset's mods point at another country file than the base game does
    (``common/country_tags``, replace_path honoured): the same three letters, another country."""
    if not getattr(playset, "mods", None):
        return set()
    from .identifiers import Playset

    vanilla = _tag_files(Playset(game_dir=playset.game_dir).layered("common/country_tags"))
    modded = _tag_files(playset.layered("common/country_tags"))
    return {tag for tag, target in modded.items() if tag in vanilla and vanilla[tag] != target}


def country_names(game_dir: Path | None, playset=None) -> dict[str, str]:
    """Tag -> English name from the game's localisation ({} when it cannot be read). The
    ideology forms (``SOV_communism``) and cosmetic names (``FRA_FREE_democratic``) are kept
    too: the game shows those (display_name). With ``playset`` (an identifiers.Playset that has
    mods), the mods' names are read too: a total conversion's countries (#656)."""
    names: dict[str, str] = {}
    if playset is not None and getattr(playset, "mods", None):
        return dict(_playset_loc(playset)[0])
    if game_dir is None:
        return names
    for path in sorted((Path(game_dir) / "localisation" / "english").glob("countries*_l_english.yml")):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if m := _LOC.match(line):
                names.setdefault(m[1], m[2])
    return names


def _loc(names: dict[str, str], key: str) -> str | None:
    text = names.get(key)
    for _ in range(3):
        if text is None or "$" not in text:
            break
        text = _REF.sub(lambda m: names.get(m[1], m[0]), text)
    if not text or "$" in text or "[" in text:
        return None
    return strip_codes(text).strip() or None


def display_name(world: PublicWorld, names: dict[str, str], tag: str) -> str:
    """The name the game shows: the cosmetic tag's, then the tag's, each in the ruling
    ideology's form first (``SOV_left_opposition_communism`` "Union of Soviet Republics",
    ``MAN_fascism`` "Qing China"); a civil-war tag without its own takes its original tag's."""
    country = world.countries.get(tag)
    party = country.ruling_party if country else ""
    keys = []
    if country and country.cosmetic_tag:
        keys += [f"{country.cosmetic_tag}_{party}", country.cosmetic_tag]
    base = (country.original_tag if country and country.original_tag
            and country.original_tag != tag and tag not in names else tag)
    keys += [f"{base}_{party}", base]
    for key in keys:
        if key.endswith("_"):
            continue
        if found := _loc(names, key):
            return found
    return names.get(base, base)


def name(world: PublicWorld, names: dict[str, str], tag: str) -> str:
    """``German Reich (GER)``; a civil-war side reads ``Vapsid Estonia rebels (D05, fascism)``
    only while it is at war with the government it broke from, ``... (D05, fascism; the side
    that won ...)`` once that old tag is gone, and ``... (D08, fascism; broke away from FRA in a
    civil war that has ended)`` otherwise: live 12-16 the model read "Estonia rebels" in the Axis
    as a faction inside a war, while those rebels had won and held all of Estonia, and read three
    subjects of Germany as rebels in wars that had ended."""
    country = world.countries.get(tag)
    shown = display_name(world, names, tag)
    if country and country.original_tag and country.original_tag != tag:
        original = country.original_tag
        side = f", {country.ruling_party}" if country.ruling_party else ""
        if world.owners and not world.alive(original) and world.alive(tag):
            base = names.get(original, original)
            return f"{shown} ({tag}{side}; won {base}'s civil war, the old {original} is gone)"
        if world.at_war(tag, original):
            return f"{shown} rebels ({tag}{side})"
        return f"{shown} ({tag}{side}; broke from {original}, that civil war is over)"
    return f"{shown} ({tag})"


# --- the map ------------------------------------------------------------------------------

_STATE_ID = re.compile(r"\bid\s*=\s*(\d+)")
_STATE_LOC = re.compile(r'^\s*STATE_(\d+):\d*\s*"([^"]*)"')
_MAP_CACHE: dict[str, tuple[dict[int, str], dict[int, str]]] = {}


def _owner_in_history(text: str) -> str | None:
    """The ``owner =`` directly inside a state file's ``history`` block (not in a dated block)."""
    start = re.search(r"\bhistory\s*=\s*\{", text)
    if not start:
        return None
    depth, i = 1, start.end()
    for m in re.compile(r"#[^\n]*|[{}]|\bowner\s*=\s*([A-Z][A-Z0-9]{2})\b").finditer(text, i):
        token = m.group()
        if token.startswith("#"):
            continue
        if token == "{":
            depth += 1
        elif token == "}":
            depth -= 1
            if depth == 0:
                return None
        elif depth == 1:
            return m.group(1)
    return None


def start_map(game_dir: Path | None, playset=None) -> tuple[dict[int, str], dict[int, str]]:
    """``(state id -> owner in the game's 1936 history, state id -> English name)`` from the
    game files ({} each when they cannot be read). With ``playset`` (with mods), the mods'
    state history and names, as the game loads them (a total conversion's own map, #656)."""
    if playset is not None and getattr(playset, "mods", None):
        key = "playset:" + _playset_key(playset)
        if key in _MAP_CACHE:
            return _MAP_CACHE[key]
        owners: dict[int, str] = {}
        for path in playset.layered("history/states"):
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            state, owner = _STATE_ID.search(text), _owner_in_history(text)
            if state and owner:
                owners[int(state.group(1))] = owner
        _MAP_CACHE[key] = owners, dict(_playset_loc(playset)[1])
        return _MAP_CACHE[key]
    if game_dir is None:
        return {}, {}
    key = str(game_dir)
    if key in _MAP_CACHE:
        return _MAP_CACHE[key]
    owners = {}
    for path in sorted((Path(game_dir) / "history" / "states").glob("*.txt")):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        state, owner = _STATE_ID.search(text), _owner_in_history(text)
        if state and owner:
            owners[int(state.group(1))] = owner
    labels: dict[int, str] = {}
    for path in sorted((Path(game_dir) / "localisation" / "english").glob("state_names*_l_english.yml")):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if m := _STATE_LOC.match(line):
                labels.setdefault(int(m[1]), m[2])
    _MAP_CACHE[key] = owners, labels
    return owners, labels


def _states(ids: list[int], labels: dict[int, str], most: int = 8) -> str:
    shown = [f"{labels.get(i, 'state')} ({i})" for i in sorted(ids)[:most]]
    more = f" and {len(ids) - most} more" if len(ids) > most else ""
    return ", ".join(shown) + more


def territory(world: PublicWorld, names: dict[str, str], start: dict[int, str],
              labels: dict[int, str]) -> list[str]:
    """The political map as any player sees it: countries gone since 1936 and who holds their
    land, land that changed hands, and land occupied in war (controller is not the owner)."""
    if not world.owners:
        return []

    def n(tag: str) -> str:
        return name(world, names, tag)

    moved: dict[tuple[str, str], list[int]] = {}
    for state, owner in world.owners.items():
        first = start.get(state)
        if first and owner != first:
            moved.setdefault((first, owner), []).append(state)
    lines = []
    for first in sorted(set(start.values())):
        if world.alive(first):
            continue
        holders = {owner: ids for (was, owner), ids in moved.items() if was == first}
        if not holders:
            continue
        lines.append(f"{n(first)} no longer exists; its 1936 land is held by "
                     + "; ".join(f"{n(owner)}: {len(ids)} state(s): {_states(ids, labels)}"
                                 for owner, ids in sorted(holders.items(), key=lambda kv: -len(kv[1]))))
    for (first, owner), ids in sorted(moved.items(), key=lambda kv: (kv[0][1], -len(kv[1]))):
        if world.alive(first):
            lines.append(f"{n(owner)} owns {len(ids)} state(s) that were {n(first)}'s in 1936: "
                         f"{_states(ids, labels)}")
    occupied: dict[tuple[str, str], list[int]] = {}
    for state, controller in world.controllers.items():
        owner = world.owners.get(state)
        if owner and controller and controller != owner:
            occupied.setdefault((controller, owner), []).append(state)
    for (controller, owner), ids in sorted(occupied.items(), key=lambda kv: -len(kv[1])):
        lines.append(f"{n(controller)} occupies {len(ids)} state(s) owned by {n(owner)}: "
                     f"{_states(ids, labels)}")
    return lines


def _map_facts(world: PublicWorld, names: dict[str, str], start: dict[int, str]) -> list[str]:
    """Short map lines that change only when the map does (they feed the news)."""
    if not world.owners or not start:
        return []
    out = []
    holders: dict[str, set[str]] = {}
    for state, owner in world.owners.items():
        first = start.get(state)
        if first and owner != first:
            holders.setdefault(first, set()).add(owner)
    for first in sorted(set(start.values())):
        if not world.alive(first) and first in holders:
            out.append(f"{name(world, names, first)} no longer exists")
        for owner in sorted(holders.get(first, ())):
            out.append(f"{name(world, names, owner)} holds land that was "
                       f"{name(world, names, first)}'s in 1936")
    return out


# --- what the model reads -----------------------------------------------------------------

def facts(world: PublicWorld, names: dict[str, str], start_owners: dict[int, str] | None = None) -> list[str]:
    """One line per public fact, worded the same from save to save so two saves can be compared."""
    def n(tag: str) -> str:
        return name(world, names, tag)

    lines: list[str] = []
    for (kind, first, second), start in sorted(world.relations.items()):
        if world.alive(first) and world.alive(second):
            extra = ""
            if kind == "war_relation":
                extra = f" (since {_day(start)})"
            elif kind == "puppet" and (first, second) in world.autonomy:
                extra = f" ({world.autonomy[(first, second)]})"
            elif kind == "non_aggression_pact" and (first, second) in world.pact_ends:
                extra = f" (until {_day(world.pact_ends[(first, second)])})"
            lines.append(f"{n(first)} {RELATIONS[kind]} {n(second)}{extra}")
    # A peace leaves a truce between the loser and every winner: one line per country and date.
    truces = [(a, b, until) for (a, b), until in sorted(world.truces.items())
              if world.alive(a) and world.alive(b)]
    count: dict[str, int] = {}
    for a, b, _ in truces:
        count[a], count[b] = count.get(a, 0) + 1, count.get(b, 0) + 1
    grouped: dict[tuple[str, str], list[str]] = {}
    for a, b, until in truces:
        hub, other = (a, b) if (count[a], b) >= (count[b], a) else (b, a)
        grouped.setdefault((hub, _day(until)), []).append(other)
    for (hub, until), others in sorted(grouped.items()):
        lines.append(f"{n(hub)} has a truce until {until} with " + ", ".join(n(o) for o in others))
    for tag, country in sorted(world.countries.items()):
        if not world.alive(tag):
            continue
        if country.capitulated:
            lines.append(f"{n(tag)} capitulated on {_day(country.capitulated_date) or 'a past date'}")
        if (country.original_tag and country.original_tag != tag and country.civil_war_target
                and world.at_war(tag, country.original_tag)):
            lines.append(f"civil war in {display_name(world, names, country.original_tag)}: "
                         f"{n(country.civil_war_target)} against {n(tag)}")
        if country.volunteers_sent:
            where = ", ".join(n(t) for t in sorted(country.volunteer_theatres)) or "abroad"
            lines.append(f"{n(tag)} has {country.volunteers_sent} volunteer division(s) "
                         f"fighting for {where}")
    for (owner, holder), count in sorted(world.expeditionaries.items()):
        if world.alive(owner) and world.alive(holder):
            lines.append(f"{n(owner)} has lent {count} division(s) as expeditionary forces to "
                         f"{n(holder)}")
    for sender, receiver in sorted(world.transfers):
        lines.append(f"volunteers on the move: {n(sender)} -> {n(receiver)}")
    for faction, ideology, members in world.factions:
        # The game keeps the leader first in ``members`` (faction_detail reads it the same way).
        lines.append(f"faction {faction} ({ideology}), led by {n(members[0])}: "
                     + ", ".join(n(m) for m in members))
    goals = [g for g in sorted(world.wargoals) if world.alive(g[0]) and world.alive(g[1])]
    for actor, target, kind, states, expire in goals[:MAX_GOALS]:
        bits = [kind.replace("_", " ")] + ([f"{states} state(s)"] if states else []) \
            + ([f"expires {_day(expire)}"] if expire else [])
        lines.append(f"{n(actor)} holds a war goal on {n(target)} ({', '.join(bits)})")
    if len(goals) > MAX_GOALS:
        lines.append(f"... {len(goals) - MAX_GOALS} more war goals: open claims with id=TAG")
    lines += _map_facts(world, names, start_owners or {})
    return lines


def capitulations(world: PublicWorld, names: dict[str, str],
                  labels: dict[int, str] | None = None) -> list[str]:
    """Each capitulated country that still exists: when, what it holds, where its capital went.
    The flag stays after the peace (France holding only French India in 1940)."""
    labels = labels or {}
    out = []
    for tag, country in sorted(world.countries.items()):
        if not (country.capitulated and world.alive(tag)):
            continue
        line = f"{name(world, names, tag)} capitulated on {_day(country.capitulated_date) or '?'}"
        held = [s for s, owner in world.owners.items() if owner == tag]
        if held:
            line += f"; holds {len(held)} state(s): {_states(held, labels, 5)}"
        if country.capital:
            line += f"; capital {labels.get(country.capital, 'state')} ({country.capital})"
            if country.original_capital and country.original_capital != country.capital:
                line += (f", was {labels.get(country.original_capital, 'state')} "
                         f"({country.original_capital})")
        if any(world.at_war(tag, other) for other in world.countries):
            line += "; still at war"
        out.append(line)
    return out


#: What a player reads first in the diplomacy screens; access rights last (there are hundreds).
_WEIGHTS = (" at war with ", "civil war in ", " capitulated on ", "faction ", " has as a subject ",
            " holds a war goal on ", " guarantees ", "volunteer", "expeditionary",
            " has a non-aggression pact with ", " has a truce until ", " embargoes ")


def _weight(fact: str) -> int:
    return next((i for i, mark in enumerate(_WEIGHTS) if mark in fact), len(_WEIGHTS))


def governments(world: PublicWorld, keep: set[str] | None = None) -> str:
    """One line: the ruling ideology of every country with an army or a tie to ``keep``, as the
    ideology map mode shows it."""
    keep = keep or set()
    tied = {t for (_, a, b) in world.relations for t in (a, b) if keep & {a, b}}
    by_party: dict[str, list[str]] = {}
    for tag, country in sorted(world.countries.items()):
        if country.ruling_party and world.alive(tag) and (country.divisions or tag in tied
                                                         or tag in keep):
            by_party.setdefault(country.ruling_party, []).append(tag)
    if not by_party:
        return ""
    return "Governments by ruling ideology (tags): " + "; ".join(
        f"{party}: {', '.join(tags)}"
        for party, tags in sorted(by_party.items(), key=lambda kv: (-len(kv[1]), kv[0])))


def tension_lines(world: PublicWorld, names: dict[str, str], other: str = "") -> list[str]:
    """The world-tension log newest first with dates and the total, and the other player's own
    entries in full: the save keeps the log grouped by country, so its tail is not the news."""
    log = world.threat_log or [(t, label, v, "") for t, label, v in world.tension]
    if not log:
        return []
    newest = sorted(log, key=lambda e: _date_key(e[3]), reverse=True)

    def entry(e: tuple[str, str, float, str], who: bool = True) -> str:
        when = f" {_day(e[3])}" if e[3] else ""
        return (f"{name(world, names, e[0])}: " if who else "") + f"{e[1]}{when} ({e[2]:+.1f})"

    total = world_tension(world)
    lines = [f"World tension {total:.0f}% (the log's {len(log)} entries summed); newest first: "
             + "; ".join(entry(e) for e in newest[:MAX_TENSION])]
    theirs = [e for e in newest if e[0] == other.upper()]
    if other and theirs:
        lines.append(f"Tension raised by {name(world, names, other.upper())}, newest first: "
                     + "; ".join(entry(e, who=False) for e in theirs))
    return lines


def brief_sections(world: PublicWorld, names: dict[str, str], other: str,
                   start: dict[int, str] | None = None, labels: dict[int, str] | None = None,
                   me: str | None = None) -> dict[str, str]:
    """``brief`` in its parts, in the order ``brief`` joins them: ``header``, ``other_player``,
    ``capitulated``, ``elsewhere``, ``governments``, ``map`` and ``tension`` (empty parts are
    "")."""
    all_facts = facts(world, names, start)
    other_name = name(world, names, other.upper())
    # Every later line about a capitulated country says so (France guaranteeing Romania).
    marked = {name(world, names, t): name(world, names, t)[:-1] + ", capitulated)"
              for t, c in world.countries.items()
              if c.capitulated and world.alive(t) and name(world, names, t).endswith(")")}

    def mark(fact: str) -> str:
        for plain, flagged in marked.items():
            fact = fact.replace(plain, flagged)
        return fact

    theirs = [f for f in all_facts if other_name in f]
    mapped = set(_map_facts(world, names, start or {}))      # the map section says these in full
    rest = sorted((f for f in all_facts if other_name not in f and f not in mapped
                   and " capitulated on " not in f), key=_weight)
    parts: dict[str, list[str]] = {k: [] for k in SECTIONS}
    parts["header"] = [f"The whole world on {_day(world.date)}, as any player sees it on "
                       "the map and in the diplomacy screens:"]
    if theirs:
        parts["other_player"].append(f"About {other_name}, the other player:")
        parts["other_player"] += [f"- {mark(f)}" for f in theirs]
        parts["other_player"] += _focus_lines(world.countries.get(other.upper(), Country(other)),
                                              other_name, intel=_ledger_row(me, other, world))
    fallen = capitulations(world, names, labels)
    if fallen:
        parts["capitulated"].append("Capitulated (the flag stays after the peace):")
        parts["capitulated"] += [f"- {f}" for f in fallen]
    parts["elsewhere"].append("Elsewhere:")
    parts["elsewhere"] += [f"- {mark(f)}" for f in rest[:MAX_FACTS]]
    if len(rest) > MAX_FACTS:
        parts["elsewhere"].append(f"- ... {len(rest) - MAX_FACTS} more: open public with id=TAG")
    if gov := governments(world, {t for t in (other.upper(), (me or "").upper()) if t}):
        parts["governments"].append(gov)
    land = territory(world, names, start or {}, labels or {})
    if land:
        parts["map"].append("The map (who holds what, as on the political map; 1936 owners from "
                            "the game's history):")
        parts["map"] += [f"- {f}" for f in land[:MAX_MAP]]
        if len(land) > MAX_MAP:
            parts["map"].append(f"- ... {len(land) - MAX_MAP} more: open public with id=TAG")
    parts["tension"] = tension_lines(world, names, other)
    return {k: "\n".join(v) for k, v in parts.items()}


#: The parts of ``brief``, in order.
SECTIONS = ("header", "other_player", "capitulated", "elsewhere", "governments", "map", "tension")


def brief(world: PublicWorld, names: dict[str, str], other: str,
          start: dict[int, str] | None = None, labels: dict[int, str] | None = None,
          me: str | None = None) -> str:
    """The public world for the LLM player; ``other`` is the person's country, shown first."""
    parts = brief_sections(world, names, other, start, labels, me)
    return "\n".join(parts[k] for k in SECTIONS if parts[k])


#: The public screen without an id stays under this (the whole world was 20k+ characters).
PUBLIC_SUMMARY_CHARS = 6000
#: The majors whose wars, factions and treaties the summary lists.
MAJORS = ("GER", "SOV", "ENG", "FRA", "ITA", "JAP", "USA")
#: Fact kinds counted in the summary, by the words the fact uses.
_KINDS = (("wars", " at war with "), ("civil wars", "civil war in "),
          ("capitulations", " capitulated on "), ("factions", "faction "),
          ("subjects", " has as a subject "), ("war goals", " holds a war goal on "),
          ("guarantees", " guarantees "), ("non-aggression pacts", " has a non-aggression pact with "),
          ("truces", " has a truce until "), ("volunteers", "volunteer"),
          ("expeditionary forces", "expeditionary"), ("embargoes", " embargoes "),
          ("military access", " has military access from "), ("docking rights", " has docking rights from "),
          ("air base access", " has air base access from "))


def public_summary(world: PublicWorld, names: dict[str, str], known: list[str],
                   majors: tuple[str, ...] | None = None, limit: int = PUBLIC_SUMMARY_CHARS) -> dict:
    """The ``public`` screen without an id: how many facts of each kind, then the wars, factions
    and treaties of the majors, under ``limit`` characters. ``id=TAG`` gives one country in full."""
    majors = playset_countries.majors(MAJORS) if majors is None else majors
    counts: dict[str, int] = {}
    for fact in known:
        kind = next((k for k, mark in _KINDS if mark in fact), "map and other")
        counts[kind] = counts.get(kind, 0) + 1
    shown = {t: name(world, names, t) for t in majors if world.alive(t) or t in world.countries}
    lines: list[str] = []
    used = 0
    left_out = 0
    for kind in ("wars", "factions", "subjects", "guarantees", "non-aggression pacts", "war goals"):
        mark = dict(_KINDS)[kind]
        for fact in known:
            if mark in fact and any(n in fact for n in shown.values()):
                if used + len(fact) + 3 > limit - 600:
                    left_out += 1
                    continue
                lines.append(fact)
                used += len(fact) + 3
    out = {"view": "public", "id": None, "date": _day(world.date),
           "counts": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
           "majors": lines,
           "how": "open public with id=TAG for every fact about one country"}
    if left_out:
        out["more"] = f"{left_out} more facts about the majors: open public with id=TAG"
    return out


def _ledger_row(me: str | None, tag: str, world: PublicWorld | None = None):
    """``me``'s intel on ``tag`` from the save ledger the last save read published (fog.publish);
    None (everything gated reads ???) without one."""
    from . import fog

    got = fog.published(me) if me else None
    return got[0].get(tag.upper()) if got else None


def _focus_lines(country: Country, who: str, recent: int = 12, you: bool = False,
                 intel=None) -> list[str]:
    """The focus lines; another country's only as far as civilian intel shows them: taken
    focuses from 50%, the current one from 70% (CIVILIAN_INTEL_NEEDED_TO_SHOW_FOCUS_TREE /
    _CURRENT_FOCUS, 00_defines.lua:4048-4049; fog audit F3)."""
    from . import fog

    is_, has = ("are", "have") if you else ("is", "has")
    lines = []
    if country.focus:
        if you or fog.allowed("current_focus", intel):
            lines.append(f"- {who} {is_} working on the national focus {country.focus}")
        else:
            lines.append(f"- {who} {is_} working on a national focus: ??? (civilian intel under 70%)")
    if country.completed:
        if you or fog.allowed("focus_tree", intel):
            lines.append(f"- {who} {has} completed {len(country.completed)} focuses; the latest, oldest "
                         "first: " + ", ".join(country.completed[-recent:]))
        else:
            lines.append(f"- {who}'s completed focuses: ??? (civilian intel under 50%)")
    return lines


def holding(country: Country):
    from .spirits import Holding

    return Holding(list(country.ideas), dict(country.timed), dict(country.dynamic))


def government(world: PublicWorld, names: dict[str, str], me: str, politics: dict | None,
               spirits=None) -> str:
    """The AI country's own government, first in what it reads: live 12-16 the model went on
    calling itself Stalin's USSR after a Trotskyist coup and a civil war it had not looked at."""
    me = me.upper()
    country = world.countries.get(me, Country(me))
    who = name(world, names, me)
    lines = [f"Your country, {who}, as the game shows it on {'.'.join(world.date.split('.')[:3])} "
             "(this, not history, is what you play):"]
    politics = politics if isinstance(politics, dict) and "error" not in politics else {}
    party = politics.get("ruling_party") or country.ruling_party
    if party:
        leader = (politics.get("leaders") or {}).get(party)
        share = (politics.get("parties") or {}).get(party)
        lines.append(f"- ruling party {party}" + (f" ({share:g}% support)" if share is not None else "")
                     + (f", led by {leader}" if leader else ""))
    if spirits is not None and (country.ideas or country.dynamic):
        lines.append("- national spirits, advisors and designers (name (id, days left if timed): "
                     "what each does now; ... = more on the spirits look by id; numbers as the "
                     "game stores them, 0.1 for +10%):")
        lines += spirits.lines(holding(country))
    elif politics.get("spirits"):
        lines.append("- national spirits: " + ", ".join(politics["spirits"]))
    lines += _focus_lines(country, "you", you=True)
    for tag, other in sorted(world.countries.items()):
        if other.original_tag == me and tag != me and world.alive(tag) and world.at_war(tag, me):
            from . import fog

            # Its size as the ledger shows it (fog audit row 11): the breakaway is another country.
            size = fog.show("divisions", other.divisions, tag, _ledger_row(me, tag),
                            fog.seed_date(me, world.date))
            lines.append(f"- CIVIL WAR: {name(world, names, tag)} broke away from you "
                         f"(divisions {size} by your intel); the two of you are at war")
        elif (tag == me and other.original_tag and other.original_tag != me
              and world.alive(other.civil_war_target) and world.at_war(me, other.civil_war_target)):
            lines.append(f"- CIVIL WAR: you are the side that broke away from "
                         f"{name(world, names, other.civil_war_target)}")
    if country.capitulated:
        lines.append(f"- you capitulated on {_day(country.capitulated_date) or '?'}")
    wars = sorted({b if a == me else a for (kind, a, b) in world.relations
                   if kind == "war_relation" and me in (a, b)})
    if wars:
        lines.append("- at war with: " + ", ".join(name(world, names, t) for t in wars))
    return "\n".join(lines)


#: Tag -> the name the game shows, from the newest save read (world.country_label uses it, so
#: the own picture and the public world call a country the same: live 12-16 one said "Estonia
#: split-off (D05)" and the other "Vapsid Estonia (D05)").
SHOWN: dict[str, str] = {}


def shown_names(world: PublicWorld, names: dict[str, str]) -> dict[str, str]:
    """Tag -> the name every fact uses for it (``name``), to tell a rename from a change."""
    return {tag: name(world, names, tag) for tag in world.countries}


def changes(before: list[str], after: list[str], renamed: dict[str, str] | None = None) -> list[str]:
    """What is new and what ended between two saves' facts. ``renamed`` maps a country's old
    name in the facts to its new one (a new government, a civil war that ended): its facts are
    compared under the new name, so a rename is one line, not every relation "ended" and "new"."""
    renamed = {a: b for a, b in (renamed or {}).items() if a != b}
    shown = list(before)
    if renamed:
        pattern = re.compile("|".join(re.escape(k) for k in sorted(renamed, key=len, reverse=True)))
        shown = [pattern.sub(lambda m: renamed[m[0]], f) for f in before]
    old, new = set(shown), set(after)
    return ([f"now called: {a} is shown as {b}" for a, b in sorted(renamed.items())]
            + [f"new: {f}" for f in after if f not in old]
            + [f"ended: {f}" for f, norm in zip(before, shown, strict=True) if norm not in new])


#: A save that fails to read is tried this many times, then left until it changes (a 70 MB
#: save takes ~30 s to parse, on the PC the person plays on).
MAX_TRIES = 3
#: The part of a pass that is its wait for the process's heavy turn (heavy.py, #1553).
HEAVY_PART = "heavy turn"


#: #1572: between two polls the watch's thread looks this often at the folder's newest save, and
#: a save whose stamp it has seen for ``QUICK_STILL_S`` and which ends the way a save does is
#: read without waiting out the settle time. (The game writes ``<name>_temp.hoi4`` and renames
#: it, and the order routes have read saves by the stamp alone, twice half a second apart,
#: since #1455: 354 reads in the war run of 01-02, none of a save that was not whole.)
QUICK_LOOK_S = 1.0
QUICK_STILL_S = 0.9                     # two looks one QUICK_LOOK_S apart, whatever the timer rounds
_SAVE_END = re.compile(rb'(?:\A|\n)checksum="[0-9A-Fa-f]+"\Z')


def _ends_whole(path: Path) -> bool:
    """Whether the file at ``path`` ends the way a finished text save does: with its last
    block's ``}`` or with the ``checksum="..."`` line (prodcmd.whole's rule for the end)."""
    from .shared_read import open_shared

    try:
        with open_shared(path) as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - 256))
            tail = handle.read(256).rstrip()
    except OSError:
        return False
    return tail.endswith(b"}") or _SAVE_END.search(tail) is not None


def newest_save(save_dir: Path, game_date: str | None = None) -> Path | None:
    """The save the own-country half reads too (world.newest_save): finished saves only (no
    ``_temp``), text saves, and within the game's date when it is known, so a save left by another
    campaign is not read as this one's."""
    from .world import newest_save as pick

    try:
        return pick(Path(save_dir), game_date)
    except OSError:
        return None


def _game_date(state) -> str | None:
    """The live date when the reader knows it (world.WorldObserver.refresh's rule)."""
    if state is None:
        return None
    date = getattr(state, "date", None)
    known = getattr(state, "known", lambda _: True)
    return date if date and not (date == "1936-01-01" and not known("date")) else None


_CONTEXT_CLASS: list = []


def _context_class():
    """A hooks.ViewContext whose ``text()`` is the watch's one decoded copy of the save
    (hooks.save_text read and decoded the whole file again for every plugin that asked)."""
    if _CONTEXT_CLASS:
        return _CONTEXT_CLASS[0]
    from . import hooks

    class SharedContext(hooks.ViewContext):
        def text(self) -> str:
            if self._text is None:
                loader = getattr(self, "loader", None)
                self._text = loader() if loader is not None else super().text()
            return self._text

    _CONTEXT_CLASS.append(SharedContext)
    return SharedContext


#: Views a look never takes from the cache: the world file follows game.log, ``changes`` and
#: ``map`` are built from live data each time (baked.GameSight), ``everything`` is kept as text.
UNCACHED = frozenset({"world", "changes", "map", "everything"})
#: Views built from the save alone (the save's focuses, spirits, relations; the game's events):
#: kept for the whole save. Every other view also reads live data (world.WorldObserver.query lays
#: view_extras and the economy's top bar from the live GameState over the screen, builds the
#: picture with intel_from(live state), and claims lists the war goals game.log says are being
#: justified), so it is kept per save AND live tick: a new telemetry day renders it again.
SAVE_ONLY = frozenset({"public", "spirits", "focus", "event"})
#: What the watch thread renders after each new save, in this order, one at a time.
PREWARM = (("focus", None), ("spirits", None), ("public", None), ("event", None),
           ("economy", None), ("fronts", None))


#: Held while a watch decodes its save's bytes (WorldWatch.save_text).
_DECODING = threading.Lock()


class WorldWatch:
    """Rereads the newest save in a thread whenever the game writes one.

    ``text`` is the world for the model (None until a save has been read); ``news()`` returns
    once what changed between two saves. ``own`` (optional) gives the country's own picture
    from ``world.py`` for a save path, to put in front of the public part.

    Each new save is read from disk once: the same bytes are parsed for the public world and
    decoded once for the plugin views (ViewContext.text). Rendered views are kept per save
    (view_cache.ViewCache), so a second look at a screen costs nothing; after a new save the
    watch thread renders the usual screens (PREWARM) before anyone asks."""

    def __init__(self, save_dir: Path, game_dir: Path | None, other: str, own=None,
                 poll_seconds: float = 20.0, own_query=None, me: str | None = None,
                 focus_view=None, spirits=None, index=None, state=None, observer=None):
        from .view_cache import ViewCache

        self.save_dir, self.other, self.own = Path(save_dir), other.upper(), own
        #: ``() -> GameState`` (baked.OwnView._state): its date picks this campaign's saves.
        self.state = state
        #: ``() -> world.WorldObserver | None``: the own-country reader that already read the
        #: save (baked.OwnView), handed to the plugin views so none reads the save again.
        self.observer = observer
        #: the playset index, for the plugin views (hooks.VIEWS).
        self.index = index
        self._path: Path | None = None
        self._world = None
        self.me = me.upper() if me else None
        self.own_query = own_query
        #: ``(ident, completed focuses, current focus) -> dict``, the focus screen (focus_info.view).
        self.focus_view = focus_view
        self._completed: list[str] = []
        self._current: str | None = None
        #: spirits.Spirits: names and effects of every country's spirits (the ``spirits`` view).
        self.spirits = spirits
        self._holdings: dict = {}
        playset = getattr(index, "playset", None)
        self.names = country_names(game_dir, playset)
        #: 1936 state owners and state names (the playset's map, #656), to read the map against.
        self.start_owners, self.labels = start_map(game_dir, playset)
        self.poll = poll_seconds
        self.text: str | None = None
        #: The parts of ``text``: government, own, and brief_sections' parts.
        self.sections: dict[str, str] = {}
        self.error: str | None = None
        self._facts: list[str] | None = None
        self._land: list[str] = []
        self._news: list[str] = []
        self._seen: tuple | None = None
        #: tag -> name in the last facts (changes: a rename is not every relation ending).
        self._shown: dict[str, str] = {}
        self._tries: dict[tuple, int] = {}
        #: the last good text, to put a read error in front of.
        self._good: str | None = None
        #: (save key, raw bytes) of the save read, and its text once a plugin asked for it.
        self._data: tuple | None = None
        self._decoded: tuple | None = None
        self.cache = ViewCache()
        #: Views rendered by the watch thread after the last save, and seconds it took.
        self.prewarmed: list[str] = []
        self.prewarm_seconds: float | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        #: ``fn(path)`` called after each new save is read, in the reading thread (baked.GameSight
        #: hangs the world tree's on_new_save here: the tree is built from this read, no parse).
        self.listeners: list = []
        #: #1642: says whether a save is still being compared with the one before (GameSight),
        #: and the (mark, bytes) of the pass whose letting go waits for that.
        self.comparing = None
        self._owed: tuple | None = None
        self.listener_error: str | None = None
        #: (save date, seconds) of the last finished pass: the reads and every listener.
        self.last_pass: tuple[str, float] | None = None
        #: ``(path, mtime, size)`` of the save a pass or prewarm is busy with, None when idle
        #: (#637: the world tree reads a newer save itself meanwhile, never this one twice).
        self.reading: tuple | None = None
        #: Whether the watch thread is polling the save folder (start): while it does, a new
        #: save is its to read, and a look answers from the picture held (#949).
        self.polling = False
        #: save_turn.Turn of the session, or None (#1173). With one, the watch's thread reads a
        #: new save in this process's turn among the session's responders: it waits here, in
        #: its own thread, and what it holds serves every look meanwhile. ``check`` called by
        #: anything else (the first read, a one-off reader) takes no turn.
        self.turn = None
        #: save_turn.Taken of the last new save the watch thread asked the turn for; None when
        #: the asking itself broke, and before the first.
        self.last_turn = None
        #: The turn the last finished pass was read in, set with ``last_parts``: what the save
        #: line says of that pass. None for a pass that took none (the first read, a watch
        #: with nobody to take turns with). Not ``last_turn``: by the time the line is written
        #: the watch may have asked for the next save's turn.
        self.pass_turn = None
        self._turn_now = None                   # the turn of the poll under way, for its pass
        self._gave = None                       # the turn given back last (once each, #1572)
        #: #1572: the save turn goes on as soon as both parses are done, not at the end of the
        #: pass. Set where nobody plays (cli._save_turn); with a person the turn is the whole
        #: pass's, as it has been since #1173.
        self.give_early = False
        #: ``(mark, when)``: the newest save's stamp and when the watch first saw it (#1572).
        self._stood: tuple | None = None
        #: Seconds of the parts of the last finished pass, in their order (#1173): the public
        #: parse, the sections, the own picture, the header, publishing it, the listeners.
        self.last_parts: dict[str, float] = {}

    def start(self) -> WorldWatch:
        threading.Thread(target=self._run, name="world-watch", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()

    # -- what the save says, for the live overlay and the tiers --------------------------------

    @property
    def save_key(self) -> tuple | None:
        """``(path, mtime, size)`` of the save the text and the views come from."""
        return self._seen

    @property
    def world(self) -> PublicWorld | None:
        return self._world

    def controllers(self) -> dict[int, str]:
        """State id -> controller in the save read (the owner where the save gives none)."""
        with self._lock:
            world = self._world
        if world is None:
            return {}
        return {**world.owners, **world.controllers}

    def owners(self) -> dict[int, str]:
        with self._lock:
            world = self._world
        return dict(world.owners) if world is not None else {}

    def save_date(self) -> str | None:
        """The save's date as ISO ``1941-05-01``, or None before a save was read."""
        with self._lock:
            world = self._world
        if world is None or not world.date:
            return None
        parts = _date_key(world.date)[:3]
        return f"{parts[0]:04d}-{parts[1]:02d}-{parts[2]:02d}" if len(parts) == 3 else None

    def save_stamp(self) -> str | None:
        """The save's own date with its hour ("1941.5.1.1"), for the live reader's seed: a flip
        later on the save's own day is after the save. None before a save was read."""
        with self._lock:
            world = self._world
        return world.date if world is not None and world.date else None

    def save_text(self, data: tuple | None = None) -> str:
        """The save read, as text (decoded once per save, as hooks.save_text decodes it).
        ``data`` is the ``(key, bytes)`` a context was made with (_make_context): its text is
        that save's whatever this watch has read since."""
        with self._lock:
            data, decoded = data or self._data, self._decoded
        if data is None or data[1] is None:
            with self._lock:
                path = self._path
            from .hooks import save_text
            return save_text(path) if path is not None else ""
        if decoded is not None and decoded[0] == data[0]:
            return decoded[1]
        with _DECODING:                      # two looks at once: one decode, one text object
            with self._lock:
                decoded = self._decoded
            if decoded is not None and decoded[0] == data[0]:
                return decoded[1]
            from . import readings
            from .adapters import savegame

            text = savegame.as_written(data[1])
            readings.text_is(data[0], text)          # what the save worker read of it (#1591)
            with self._lock:
                if self._data is not None and self._data[0] == data[0]:
                    self._decoded = (data[0], text)
        return text

    # -- the screens ---------------------------------------------------------------------------

    def focus_state(self) -> tuple[list[str], str | None] | None:
        """``(completed focuses, current focus)`` of the watched country, from the newest save;
        None before a save has been read (#546: ``([], None)`` read as "nothing completed")."""
        with self._lock:
            if self._seen is None:
                return None
            from .adapters.savegame import save_date
            from .decisions import FocusPicture

            world = getattr(self, "_world", None)
            own = world.countries.get(self.me) if world is not None else None
            dated = getattr(world, "date", None)
            return FocusPicture(list(self._completed), self._current,
                                getattr(own, "focus_progress", None),
                                save_date(dated) if dated else None)

    def query(self, view: str, ident: str | None) -> dict:
        """One screen, from the cache when it was rendered for this save already."""
        name_ = (view or "").lower()
        key = self._seen
        if name_ in UNCACHED or key is None:
            return self._query(view, ident)
        slot = self._slot(name_, ident)
        hit = self.cache.get(key, name_, slot)
        if hit is not None:
            return hit
        out = self._query(view, ident)
        if self._seen == key:                   # a newer save came in meanwhile: not this one's
            self.cache.put(key, name_, slot, out)
        return out

    def live_stamp(self) -> tuple | None:
        """The live tick the live-dependent views were rendered at: the live state's date and
        telemetry tick count. None without a live reader (then the save alone decides)."""
        if self.state is None:
            return None
        try:
            state = self.state()
        except Exception:  # noqa: BLE001 - no live state: the save alone decides
            return None
        return (getattr(state, "date", None), getattr(state, "telemetry_ticks", None))

    def _slot(self, view: str, ident: str | None):
        """The cache slot: ``ident`` for a view from the save alone, ``(ident, live tick)`` for
        one with live parts, so those parts are as new as the last telemetry tick."""
        ident = ident or None
        stamp = None if view in SAVE_ONLY else self.live_stamp()
        return ident if stamp is None else (ident, stamp)

    def _query(self, view: str, ident: str | None) -> dict:
        """One screen: ``public`` from this module, any other view from ``own_query``."""
        if (view or "").lower() == "public":
            with self._lock:
                known = list(self._facts or []) + list(self._land)
                world = self._world
            if not known:
                why = f": {self.error}" if self.error else " (the game autosaves monthly)"
                return {"error": f"no save has been read yet{why}"}
            if not ident:
                return public_summary(world or PublicWorld(), self.names, known)
            tag = ident.upper()
            known = [f for f in known if f"({tag})" in f or f"({tag}," in f]
            return {"view": "public", "id": ident, "facts": known}
        if (view or "").lower() == "spirits" and self.spirits is not None:
            with self._lock:
                holdings = dict(self._holdings)
            if not holdings:
                return {"error": "no save has been read yet (the game autosaves monthly)"}
            return self.spirits.view(ident, holdings, self.me or "")
        if (view or "").lower() == "focus" and self.focus_view is not None:
            with self._lock:
                completed, current = list(self._completed), self._current
            from . import focus_bypass

            world = self._world
            return focus_bypass.mark_view(
                self.focus_view(ident, completed, current),
                focus_bypass.bypassed(self.index, self.me, focus_bypass.from_public(world, self.me))
                if self.me else set())
        from . import hooks
        hooks.load()
        key = (view or "").lower()
        plugin = hooks.VIEWS.get(hooks.VIEW_ALIASES.get(key, key))
        if plugin is not None:
            try:
                return plugin.fn(self._context(), ident)
            except Exception as exc:  # noqa: BLE001 - a broken screen is an error, not a crash
                return {"error": f"view {view} failed: {type(exc).__name__}: {exc}"}
        if self.own_query is None:
            return {"error": f"view {view} is not available here"}
        return self.own_query(view, ident)

    def _older(self, path: Path, mark: tuple, parsed=None) -> bool:
        """#1517: whether the save ``mark`` names is of an earlier game date than the one this
        watch published or the own reader holds, the game's date not having gone back before it
        (a reload). W1's watch published the start save of 07-04 after the builds held 07-07. Such
        a save is not read again (its tries are used up) and the error says why."""
        from .world import iso_day, older_than_held, save_day

        try:
            date = _game_date(self.state() if self.state is not None else None)
        except Exception:  # noqa: BLE001 - as in check
            date = None
        observer = self._observer()
        for held in (getattr(observer, "world", None), self.world):
            if parsed is not None:
                day, held_day = iso_day(getattr(parsed, "date", None)), iso_day(getattr(held, "date", None))
                older = bool(day and held_day and day < held_day
                             and not (date and iso_day(date) and iso_day(date) < held_day))
            else:
                older = older_than_held(path, held, date)
            if older:
                self._tries[mark] = MAX_TRIES
                with self._lock:
                    day = iso_day(getattr(parsed, "date", None)) if parsed is not None else save_day(path)
                    self.error = (f"{path.name}: the save of {day} is older than the save of "
                                  f"{iso_day(held.date)} already held; not published")
                return True
        return False

    def _observer(self):
        if self.observer is None:
            return None
        try:
            return self.observer()
        except Exception:  # noqa: BLE001 - without it the plugins wait for the next save
            return None

    def _make_context(self, path, world):
        ctx = _context_class()(self.index, self.me or "", self.other, path, world)
        ctx.observer = self._observer()
        # The text and the key that names it are taken together (#905): the readers keep a
        # save's facts under ``save_key`` (hooks.save_stamp), so it must be the key of the bytes
        # ``text()`` decodes, not of whatever the game has written to the file since.
        with self._lock:
            data = self._data
        ctx.loader = functools.partial(self.save_text, data) if data is not None else self.save_text
        ctx.save_key = data[0] if data is not None else None
        return ctx

    def _context(self):
        with self._lock:
            path, world = self._path, self._world
        return self._make_context(path, world)

    def context(self):
        """A plugin context (hooks.ViewContext) over the save this watch holds, for a reader
        outside the watch that would otherwise read the file again (the production ledger,
        #973). Its text and the key that names it (``save_key``) are taken together and stay
        that save's whatever the watch reads next; ``save_key`` is None before a save was
        read."""
        return self._context()

    def news(self) -> list[str]:
        with self._lock:
            out, self._news = self._news, []
        return out

    def prewarm(self, views=PREWARM) -> list[str]:
        """Render the usual screens for the save just read, one after another in this thread
        (never a second parser beside it). Stops when a newer save appears. A look that comes
        meanwhile renders on its own and does not wait. One heavy job with its turn (#1553),
        handed on between two screens when another job waits."""
        from . import heavy

        key = self._seen
        done: list[str] = []
        started = time.time()
        self.reading = key
        with heavy.turn(f"{self.me or 'the watch'}'s usual screens"):
            for view, ident in views:
                if self._stop.is_set() or self._seen != key or self._newer_than(key):
                    break
                if self.cache.has(key, view, self._slot(view, ident)):
                    continue
                try:
                    self.query(view, ident)
                except Exception:  # noqa: BLE001 - a screen that fails is rendered when asked
                    continue
                done.append(view)
                heavy.pause()
        self.reading = None
        self.prewarmed, self.prewarm_seconds = done, time.time() - started
        return done

    def _newer_than(self, key) -> bool:
        """Whether the newest save on disk is no longer the one ``key`` names."""
        if key is None:
            return True
        try:
            path = newest_save(self.save_dir, None)
            if path is None:
                return False
            stat = path.stat()
        except OSError:
            return False
        return (str(path), stat.st_mtime, stat.st_size) != key and stat.st_mtime > key[1]

    def check(self, settle_seconds: float = 5.0, *, read: bool = True) -> bool:
        """Read the newest save if it is new and the game has finished writing it. With
        ``read`` False a save that is there to read is left for the next call (the watch's
        thread, in a poll that asked for no save turn: ``_take_turn``)."""
        try:
            date = _game_date(self.state() if self.state is not None else None)
        except Exception:  # noqa: BLE001 - without a live date every finished save is a candidate
            date = None
        path = newest_save(self.save_dir, date)
        if path is None:
            self._drop_if_foreign(date)
            from .adapters.savegame import save_files

            try:
                files = save_files(self.save_dir)
            except OSError:
                files = []
            if files:
                why = (f"no save of this campaign to read: the newest, {files[0][0].name}, is "
                       "binary (set save_as_binary=no) or from another date")
                if self._good is None:
                    # Nothing of this game read yet: the text stays None (the model works from
                    # the log alone) rather than a note that reads as a save being there (#355).
                    self.error = why
                else:
                    self._failed(why)
            return False
        try:
            stat = path.stat()
        except OSError:
            return False
        mark = (str(path), stat.st_mtime, stat.st_size)
        if (mark == self._seen or self._tries.get(mark, 0) >= MAX_TRIES
                or not self._settled(mark, settle_seconds)):
            return False
        if not read:
            return False                        # #1173: there to read only now; the next poll asks
        try:
            return self._pass(path, mark, settle_seconds)
        finally:
            self.reading = None

    def _due(self, settle_seconds: float = 5.0) -> tuple | None:
        """``(path, mark)`` of the save ``check`` would read now, else None. It reads nothing
        and changes nothing: the watch's thread asks it before it waits for its turn (#1173)."""
        try:
            date = _game_date(self.state() if self.state is not None else None)
        except Exception:  # noqa: BLE001 - as in check
            date = None
        path = newest_save(self.save_dir, date)
        if path is None:
            return None
        try:
            stat = path.stat()
        except OSError:
            return None
        mark = (str(path), stat.st_mtime, stat.st_size)
        if (mark == self._seen or self._tries.get(mark, 0) >= MAX_TRIES
                or not self._settled(mark, settle_seconds)):
            return None
        return path, mark

    def _settled(self, mark: tuple, settle_seconds: float) -> bool:
        """Whether the game has finished the save ``mark`` names: its last write is
        ``settle_seconds`` old, or (#1572) the watch has seen this very stamp for
        ``QUICK_STILL_S`` and the file ends the way a save does."""
        if settle_seconds <= 0 or time.time() - mark[1] >= settle_seconds:
            return True
        stood, now = self._stood, time.monotonic()
        if stood is None or stood[0] != mark:
            self._stood = (mark, now)
            return False
        return now - stood[1] >= QUICK_STILL_S and _ends_whole(Path(mark[0]))

    def _landed(self) -> bool:
        """Between two polls (#1572): whether a save is there that the next poll would read.
        A look at the folder and no more: nothing is read, no turn is asked for. While the
        folder's newest file is the save read last, that is one listing of the folder."""
        from .adapters.savegame import save_files

        try:
            files = save_files(self.save_dir)
            seen = self._seen
            if not files or (seen is not None and (str(files[0][0]), files[0][1]) == seen[:2]):
                return False
            return self._due() is not None
        except Exception:  # noqa: BLE001 - the poll after the usual wait finds out
            return False

    def _idle(self) -> None:
        """The wait between two polls: ``poll`` seconds, ended as soon as a save has landed
        (looked for every ``QUICK_LOOK_S``). Until #1572 a save waited up to 20 s here and 5 s
        more to be taken for finished, a third of what a country's sections were behind."""
        end = time.monotonic() + self.poll
        while not self._stop.is_set():
            left = end - time.monotonic()
            if left <= 0 or self._stop.wait(min(QUICK_LOOK_S, left)) or self._landed():
                return

    def _superseding(self, mark: tuple, settle_seconds: float) -> tuple | None:
        """``(path, mark)`` of a finished save written after ``mark``, else None."""
        try:
            date = _game_date(self.state() if self.state is not None else None)
        except Exception:  # noqa: BLE001 - as in check
            date = None
        path = newest_save(self.save_dir, date)
        if path is None:
            return None
        try:
            stat = path.stat()
        except OSError:
            return None
        newer = (str(path), stat.st_mtime, stat.st_size)
        if (newer == mark or stat.st_mtime < mark[1] or self._tries.get(newer, 0) >= MAX_TRIES
                or not self._settled(newer, settle_seconds)):
            return None
        return path, newer

    def _pass(self, path: Path, mark: tuple, settle_seconds: float,
              superseded: bool = False, began: float | None = None,
              took: dict[str, float] | None = None) -> bool:
        """Read the save ``mark`` names and publish it (check).

        The pass is one of the process's heavy jobs and takes its turn among them (heavy.py,
        #1553). Between two of its parts the turn goes to whoever waits for it, and so it does
        while the save worker's child parses. What it waited is in the parts as 'heavy turn'."""
        from . import heavy

        began = began or time.time()
        took = {} if took is None else took
        with heavy.turn(f"{self.me or 'the watch'}'s save pass") as turn:
            waited = getattr(turn, "waited", 0.0)
            if waited >= heavy.COUNTED_S:
                took[HEAVY_PART] = took.get(HEAVY_PART, 0.0) + waited
            return self._pass_in_turn(path, mark, settle_seconds, superseded, began, took)

    def _pass_in_turn(self, path: Path, mark: tuple, settle_seconds: float, superseded: bool,
                      began: float, took: dict[str, float]) -> bool:
        """``_pass`` with the heavy turn taken."""
        from . import heavy

        if self._older(path, mark):
            return False
        self.reading = mark
        at = [time.perf_counter()]

        def lap(name: str) -> None:
            # #1173: what each part of the pass took, for the responder's save line
            now_ = time.perf_counter()
            took[name] = took.get(name, 0.0) + now_ - at[0]
            at[0] = now_
            # #1553: a part is done and no lock is held: the turn goes to whoever waits for it
            waited = heavy.pause()
            if waited >= heavy.COUNTED_S:
                took[HEAVY_PART] = took.get(HEAVY_PART, 0.0) + waited
            if waited:
                at[0] = time.perf_counter()

        try:
            from . import save_worker

            # #930: parsed by the process's save worker when it has one (the bytes ride along
            # the same way); whatever it cannot do, an unreadable save included, is read here.
            # #1591: with what the own half will be asked for, so that it can be read meanwhile.
            world = save_worker.public(path, getattr(self._observer(), "wanted_now", None))
            if world is None:
                _KEEP_BYTES.on = True
                try:
                    world = read(path)
                finally:
                    _KEEP_BYTES.on = False
        except (SaveUnreadable, OSError, ValueError, zipfile.BadZipFile) as exc:
            self._tries[mark] = self._tries.get(mark, 0) + 1
            self._failed(f"{path.name}: {exc}")
            return False
        # A save written during that parse: this one is not built (#637). The own half would be
        # read from the newer one anyway (the observer takes the newest), and the two halves of
        # one tree would differ. Once a pass: saves that keep coming must not starve it.
        # #1591: with the session's one parse the own half is on its way already, of this very
        # save. Nothing would differ, and a new start would throw half a read away: it is built,
        # and the next pass takes the newer one.
        shared = world.__dict__.pop("_shared", None)
        if shared is not None and shared != mark:
            # the file was replaced while this pass waited for its turn: what was read is the
            # newer save, and the pass is of that one
            self.reading = mark = shared
        newer = None if superseded or shared is not None else self._superseding(mark, settle_seconds)
        if newer is not None:
            lap("a save not built")
            return self._pass(*newer, settle_seconds, superseded=True, began=began, took=took)
        if self._older(path, mark, world):
            return False                        # the file was older than its head said
        lap("public")
        from . import world as W

        with W.pass_of(mark if shared is not None else None, getattr(world, "date", None)):
            return self._publish_pass(path, mark, world, began, took, lap)

    def _publish_pass(self, path: Path, mark: tuple, world, began: float, took: dict[str, float],
                      lap) -> bool:
        """What follows the public parse in a pass (_pass_in_turn)."""
        # Read once: the public parse and the plugins' text share these bytes.
        data = world.__dict__.pop("_bytes", None)
        now = facts(world, self.names, self.start_owners)
        shown = shown_names(world, self.names)
        # Only real names: with no localisation display_name is the bare tag, and keeping that
        # made world.country_label say "GER (GER)" (and leaked between tests via this global).
        SHOWN.update({t: n for t in world.countries if (n := display_name(world, self.names, t)) != t})
        parts = brief_sections(world, self.names, self.other, self.start_owners, self.labels,
                               me=self.me)
        text = "\n".join(parts[k] for k in SECTIONS if parts[k])
        lap("sections")
        own = ""
        if self.own is not None:
            try:
                own = self.own(path)
            except Exception as exc:  # noqa: BLE001 - the public part stands on its own
                own = f"(your own country's picture could not be read: {type(exc).__name__})"
            if own:
                text = own + "\n\n" + text
        # #1572: both parses are done. What is left of the pass computes in this process's
        # interpreter, one core whatever the others do, so where nobody plays the session's
        # save turn goes on now: the next country's parse starts here, not after this one's
        # header, tree and screens
        if self.give_early:
            self._give_turn(self._turn_now)
        lap("own")
        head = ""
        if self.me:
            politics = None
            if self.own_query is not None:
                try:
                    politics = self.own_query("politics", None)
                except Exception:  # noqa: BLE001 - the header stands without the politics screen
                    politics = None
            try:
                head = government(world, self.names, self.me, politics, self.spirits)
            except Exception:  # noqa: BLE001 - the spirits' names are a help, not the header
                head = government(world, self.names, self.me, politics)
            from . import hooks
            hooks.load()
            with self._lock:
                self._data = (mark, data)    # the plugins' context reads this save's text
            ctx = self._make_context(path, world)
            for fn in hooks.GOVERNMENT:
                try:
                    head += "".join(f"\n{line}" for line in fn(ctx))
                except Exception:  # noqa: BLE001 - one plugin must not cost the header
                    continue
            text = head + "\n\n" + text
        sections = {"government": head, "own": own or "", **parts}
        lap("header")
        with self._lock:
            if self._facts is not None:
                renamed = {self._shown[t]: shown[t] for t in shown.keys() & self._shown.keys()}
                self._news += changes(self._facts, now, renamed)
            self._facts, self.text, self.error, self._good = now, text, None, text
            self.sections = sections
            self._shown = shown
            self._seen, self._tries = mark, {}
            self._path, self._world = path, world
            self._data = (mark, data)
            if self._decoded is not None and self._decoded[0] != mark:
                self._decoded = None
            self._land = territory(world, self.names, self.start_owners, self.labels)
            if self.me and self.me in world.countries:
                self._completed = list(world.countries[self.me].completed)
                self._current = world.countries[self.me].focus or None
            self._holdings = {tag: holding(c) for tag, c in world.countries.items()
                              if c.ideas or c.dynamic}
        # The old save's screens served every look until now; from here they are this save's,
        # and the readers let go of what they kept of the saves before it (#905).
        self.cache.clear_except(mark)
        from . import hooks as _hooks

        _hooks.settle(mark)
        lap("publish")
        for listener in list(self.listeners):
            try:
                listener(path)
            except Exception as exc:  # noqa: BLE001 - a listener must never cost the read
                self.listener_error = f"{type(exc).__name__}: {exc}"
        # #1642: the tree's alert worker may still be comparing this save with the one before
        self._owed = (mark, data)
        if self.comparing is None or not self.comparing():
            self.let_go_owed()
        lap("listeners")
        # before last_pass: whoever sees the new pass finds its parts, and the turn it was read in
        self.pass_turn = self._turn_now
        self.last_parts = {name: round(seconds, 2) for name, seconds in took.items()}
        self.last_pass = (str(world.date or "?"), time.time() - began)
        return True

    def let_go_owed(self) -> None:
        """What the last pass left to be let go (``_let_go``), once: at its end, or when the
        alert worker has compared its save (#1642). Not while a newer save is being read: that
        pass lets go of both at its own end."""
        with self._lock:
            owed, self._owed = self._owed, None
            if owed is None or self._data is None or self._data[0] != owed[0]:
                return
        self._let_go(*owed)

    def _let_go(self, mark: tuple, data) -> None:
        """After the listeners of a pass (#1418). The world tree has built from this save and
        compared it with the one before, which nothing reads again. What the process still
        holds of that one goes now, not a save later: the facts the readers kept of it for the
        comparison, the index of its bytes, and what is kept under its texts."""
        try:
            from . import hooks
            from .adapters import savegame as sg
            from .adapters import saveindex

            hooks.settle(mark)
            saveindex.settle(data)
            with self._lock:
                decoded = self._decoded
            newest = sg.held_text()      # the own reader's text: it may be a save ahead
            ahead = newest[1] if newest is not None else None
            # #1591: and the same save's text as the tree reads it, where a catch-up read was first
            written = saveindex.sibling(ahead, crlf=False) if ahead is not None else None
            hooks.settle_texts(decoded[1] if decoded is not None else None, ahead, written)
        except Exception:  # noqa: BLE001 - nothing of the pass depends on it
            pass

    def _drop_if_foreign(self, date: str | None) -> bool:
        """Forget the save read before when it no longer fits this campaign (world.fits): read
        while the date was unknown, it may be another campaign's (rehearsal 12-18). Until a save
        of this game is read, the model works from the log alone: no text, no screens."""
        from . import world as W

        with self._lock:
            world, seen = self._world, self._seen
        if world is None or W.fits(getattr(world, "date", None), seen[1] if seen else None, date,
                                   W.CAMPAIGN):
            return False
        with self._lock:
            self._world = self._path = self._data = self._decoded = self._seen = None
            self.text, self._good, self.sections, self._facts = None, None, {}, None
            self._land, self._news, self._holdings = [], [], {}
            self._completed, self._current = [], None
        self.cache.clear_except(None)
        return True

    def _failed(self, error: str) -> None:
        """Say in the text that the newest save was not read, above the last one that was."""
        with self._lock:
            self.error = error
            note = f"(The newest save could not be read: {error}."
            self.text = (note + " What follows is from the last save that was read.)\n\n" + self._good
                         if self._good else note + ")")

    def _run(self) -> None:
        self.polling = True
        try:
            while not self._stop.is_set():
                self._poll()
                self._idle()
        finally:
            self.polling = False

    def _poll(self) -> None:
        """One poll of the watch's thread: the save turn, the newest save if it is new, the
        usual screens, and the turn given back whatever the pass did."""
        taken = None
        try:
            read, taken = self._take_turn()
            self._turn_now = taken
            # stopped while it waited for its turn: a closing responder reads no save
            if not self._stop.is_set():
                if not read:
                    self.check(read=False)      # what a poll does where no save is there to read
                elif self.check():
                    self.prewarm()
        except Exception as exc:  # noqa: BLE001 - the watch must never take the chat down
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self._turn_now = None
            self._give_turn(taken)

    def _take_turn(self) -> tuple:
        """#1173: before the watch's thread reads a new save, its turn among the session's
        responders (save_turn.Turn), waited for here: this thread holds nothing meanwhile, so
        the tick, the chat and the looks go on with the picture held. Which save is read is
        decided after the wait (check): the newest one then.

        ``(read, taken)``: whether this poll may read a save, and the turn it took (None:
        none was asked for, or the asking broke). Where the responders take turns, a save is
        read only by a poll that asked for the turn. ``_due`` here and ``check`` after it each
        look at the folder, and a save becomes one to read between two looks: the game
        finished it five seconds ago by the second and not yet by the first. Every save
        crosses that line once, so now and then one did between these two, and it was read
        beside the others' with no turn asked for, under the turn of the save before it in
        the log. Such a save now waits for the next poll, which asks."""
        turn = self.turn
        if turn is None:
            return True, None                   # nobody to take turns with: read as it always was
        if self._due() is None:
            return False, None
        try:
            taken = turn.take(self._stop)
        except Exception:  # noqa: BLE001 - a courtesy: without it the save is read as before
            self.last_turn = None
            return True, None
        self.last_turn = taken
        return True, taken

    def _give_turn(self, taken) -> None:
        if taken is None or self.turn is None or taken is self._gave:
            return
        self._gave = taken                      # #1572: given back after the parses, and once
        try:
            self.turn.give(taken)
        except Exception:  # noqa: BLE001 - a holder too long is not waited for (HOLD_S)
            pass


# --- parity 4e: opinions with their reasons, the tension rules, the weather ---------------------------
#
# Read-only views over the public world (the ``opinions``, ``tension`` and ``weather`` views and
# their world-tree pages, world_extras_view.py). What each shows is what the person playing sees:
# the diplomacy screen's opinion tooltip between them and one other country (never between two
# others), the action tooltips' tension thresholds, and the weather map mode.


def world_tension(world: PublicWorld) -> float:
    """World tension in percent: the save's log summed, 0..100 (the game shows tension between 0
    and 100 %; the log's sum can run past either end). tension_lines and the tension view."""
    log = world.threat_log or [(t, label, v, "") for t, label, v in world.tension]
    return min(max(sum(e[2] for e in log), 0.0), 100.0)


def _modifiers(world: PublicWorld, holder: str, target: str, label=None) -> list[dict]:
    out = []
    for modifier, value, when, permanent in world.opinion_modifiers.get((holder, target), []):
        row: dict = {"modifier": label(modifier) if label else modifier, "value": round(value, 1)}
        if permanent:
            row["permanent"] = True
        elif when and _date_key(when) > _date_key(world.date):
            row["expires"] = _day(when)
        out.append(row)
    return out


def opinion_rows(world: PublicWorld, me: str, other: str, label=None) -> dict:
    """``other``'s opinion of ``me`` and ``me``'s of ``other``, each with its modifiers."""
    row: dict = {}
    if (other, me) in world.opinions:
        row["their_opinion_of_you"] = world.opinions[(other, me)]
    why = _modifiers(world, other, me, label)
    if why:
        row["why_theirs"] = why
    if (me, other) in world.opinions:
        row["your_opinion_of_them"] = world.opinions[(me, other)]
    why = _modifiers(world, me, other, label)
    if why:
        row["why_yours"] = why
    return row


def opinions_view(world: PublicWorld, me: str, ident: str | None, label=None, limit: int = 40) -> dict:
    """Opinions between ``me`` and others, with the modifiers behind them (D5). ``ident``: one
    country. Never two other countries' opinions of each other: no screen shows those."""
    me = me.upper()
    if ident:
        other = ident.upper()
        if other == me:
            return {"error": "id is another country's tag: your own opinion of yourself is not a thing"}
        if other not in world.countries and not any(other in pair for pair in world.opinions):
            return {"error": f"no country {ident!r} in the last save"}
        return {"view": "opinions", "country": other, **(opinion_rows(world, me, other, label)
                                                         or {"note": "no opinion either way in the save"})}
    others = {b for a, b in world.opinions if a == me} | {a for a, b in world.opinions if b == me}
    others |= {b for a, b in world.opinion_modifiers if a == me}
    others |= {a for a, b in world.opinion_modifiers if b == me}
    others.discard(me)

    def weight(tag: str) -> tuple:
        mods = (len(world.opinion_modifiers.get((tag, me), []))
                + len(world.opinion_modifiers.get((me, tag), [])))
        return (-mods, -abs(world.opinions.get((tag, me), 0)), tag)

    # Countries with a reason first (a modifier either way), then the strongest feelings.
    chosen = [t for t in sorted(others, key=weight) if world.alive(t) or not world.owners][:limit]
    rows = {t: opinion_rows(world, me, t, label) for t in chosen}
    rows = {t: r for t, r in rows.items() if r.get("why_theirs") or r.get("why_yours")
            or abs(r.get("their_opinion_of_you", 0)) >= 25 or abs(r.get("your_opinion_of_them", 0)) >= 25}
    return {"view": "opinions", "country": me, "countries": rows,
            "note": "their_opinion_of_you and your_opinion_of_them are the totals the diplomacy screen "
                    "shows; why_* are the opinion modifiers the save holds (the total also has parts "
                    "the save does not list, such as ideology and being at war). Countries with no "
                    "modifier either way and less than 25 either way are left out; id=TAG shows one."}


#: The tension a country's ideology needs for an action (``common/ideologies`` modifiers; read on
#: the 1.20 install 12-25: democratic guarantee_tension = 0.25, join_faction_tension = 0.80 ...).
TENSION_ACTIONS = {"generate_wargoal_tension": "justify a war goal",
                   "join_faction_tension": "join a faction",
                   "lend_lease_tension": "send lend-lease",
                   "send_volunteers_tension": "send volunteers",
                   "guarantee_tension": "guarantee independence"}
_TENSION_LINE = re.compile(r"\b(" + "|".join(TENSION_ACTIONS) + r")\s*=\s*(-?[0-9.]+)")


def ideology_tension(index) -> dict[str, dict[str, float]]:
    """ideology -> action modifier -> the world tension (0..1) its ideology needs, from every
    ``modifiers`` block of ``common/ideologies`` (a ``hidden_modifier`` in it counts too: the game
    applies it). An ideology without a line needs none."""
    from .event_steer import _Doc
    from .spirits import _children

    out: dict[str, dict[str, float]] = {}
    if index is None:
        return out
    try:
        paths = index.playset.layered("common/ideologies")
    except (AttributeError, OSError):
        return out
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            doc = _Doc(text, strict=False)
        except (OSError, ValueError):
            continue
        for a, b in doc.blocks(0, len(text), "ideologies"):
            for ideology, ia, ib in _children(doc, a, b):
                found: dict[str, float] = {}
                for x, y in doc.blocks(ia + 1, ib, "modifiers"):
                    body = re.sub(r"#[^\n]*", "", text[x + 1:y])
                    for key, value in _TENSION_LINE.findall(body):
                        found[key] = found.get(key, 0.0) + float(value)
                out[ideology] = found
    return out


def idea_tension(index, ideas: list[str]) -> dict[str, list[tuple[str, float]]]:
    """action modifier -> [(idea, amount)] for the ``*_tension`` lines of ``ideas``' effects."""
    from .spirits import _ideas

    out: dict[str, list[tuple[str, float]]] = {}
    if index is None or not ideas:
        return out
    try:
        known = _ideas(index)
    except (AttributeError, OSError):
        return out
    for token in ideas:
        idea = known.get(token)
        for key, value in _TENSION_LINE.findall(idea.effects if idea else ""):
            out.setdefault(key, []).append((token, float(value)))
    return out


def tension_view(world: PublicWorld, me: str, by_ideology: dict[str, dict[str, float]],
                 own_ideas: dict[str, list[tuple[str, float]]] | None = None,
                 ident: str | None = None) -> dict:
    """World tension against what each ideology needs for each action (D10). Your own line adds
    your spirits' and laws' ``*_tension`` modifiers (``own_ideas``, idea_tension)."""
    now = world_tension(world)
    me = me.upper()
    mine = world.countries.get(me)
    ruling = mine.ruling_party if mine else ""
    table = {ideology: {TENSION_ACTIONS[k]: f"{round(max(v, 0.0) * 100)}%" for k, v in sorted(found.items())}
             for ideology, found in sorted(by_ideology.items())}
    out: dict = {"view": "tension", "world_tension_percent": round(now, 1)}
    if ident:
        key = ident.lower()
        if key not in by_ideology:
            return {"error": f"no ideology {ident!r} in common/ideologies (ideologies: "
                             + ", ".join(sorted(by_ideology)) + ")"}
        out["ideology"], out["needs"] = key, table[key] or "no tension needed for any of these actions"
        return out
    own: dict = {}
    base = by_ideology.get(ruling, {})
    for key, action in TENSION_ACTIONS.items():
        extra = (own_ideas or {}).get(key, [])
        need = max(base.get(key, 0.0) + sum(v for _t, v in extra), 0.0)
        row = {"needs": f"{round(need * 100)}%", "open_now": now >= need * 100 - 1e-9}
        if extra:
            row["from_spirits_and_laws"] = {t: f"{v * 100:+.0f}%" for t, v in extra}
        own[action] = row
    out["you"] = {"ruling_ideology": ruling or "unknown", "actions": own}
    out["by_ideology"] = table
    out["note"] = ("World tension is the save's log summed (world/tension.md). An ideology needs at "
                   "least its percent before its countries may take the action; an ideology with no "
                   "line needs none. Your own line adds your spirits' and laws' modifiers; focus and "
                   "leader effects are not added, and the game waives some of these in its own "
                   "cases (a country already at war with the target, for one), as its tooltip says.")
    return out


#: Weather kinds as the weather map mode names them.
WEATHER_NAMES = {"rain_light": "light rain", "rain_heavy": "heavy rain", "snow": "snow",
                 "blizzard": "blizzard", "sandstorm": "sandstorm", "arctic_water": "arctic water"}


def weather_view(world: PublicWorld, regions: dict | None, ident: str | None, limit: int = 60) -> dict:
    """The weather map mode (W12): each strategic region's weather and temperature, and how many
    of its provinces lie under mud or snow. ``regions``: id -> regions.Region (named, with its
    provinces), or None. ``ident``: a region id or name, or ``p<province>``."""
    if not world.weather_regions and not world.ground:
        return {"error": "the last save has no weather block"}
    regions = regions or {}

    def name(rid: int) -> str:
        found = regions.get(rid)
        return (getattr(found, "name", "") or f"region {rid}") if found else f"region {rid}"

    def ground(rid: int) -> dict:
        found = regions.get(rid)
        provinces = getattr(found, "provinces", []) if found else []
        mud = sum(1 for p in provinces if world.ground.get(p, (0, False, 0))[1])
        snow = sum(1 for p in provinces if world.ground.get(p, (0, False, 0))[2] > 0)
        return {k: v for k, v in (("provinces_in_mud", mud), ("provinces_under_snow", snow)) if v}

    def row(rid: int) -> dict:
        got = world.weather_regions.get(rid, {})
        return {"region": rid, "name": name(rid),
                "weather": [WEATHER_NAMES[k] for k in got.get("weather", [])] or ["clear"],
                "temperature_c": got.get("temperature"), **ground(rid)}

    if ident:
        text = ident.strip().lower()
        if text.startswith("p") and text[1:].isdigit():
            province = int(text[1:])
            if province not in world.ground:
                return {"error": f"no province {province} in the save's weather"}
            temperature, mud, snow = world.ground[province]
            rid = next((r for r, reg in regions.items() if province in getattr(reg, "provinces", [])), None)
            out = {"view": "weather", "province": province, "temperature_c": temperature,
                   "mud": mud, "snow_cover": snow}
            if rid is not None:
                out["region"] = row(rid)
            return out
        rid = int(text) if text.isdigit() else next(
            (r for r in regions if name(r).lower() == text), None)
        if rid is None:
            rid = next((r for r in regions if text in name(r).lower()), None)
        if rid is None or rid not in world.weather_regions:
            return {"error": f"no strategic region {ident!r} (a region id, a region name or p<province>)"}
        return {"view": "weather", **row(rid)}
    bad = [rid for rid in sorted(world.weather_regions) if world.weather_regions[rid].get("weather")
           or ground(rid)]
    counts: dict[str, int] = {}
    for rid in world.weather_regions:
        for kind in world.weather_regions[rid].get("weather", []) or ["clear"]:
            label = WEATHER_NAMES.get(kind, kind)
            counts[label] = counts.get(label, 0) + 1
    return {"view": "weather", "date": world.date, "regions_by_weather": counts,
            "provinces_in_mud": sum(1 for g in world.ground.values() if g[1]),
            "provinces_under_snow": sum(1 for g in world.ground.values() if g[2] > 0),
            "regions_not_clear": [row(r) for r in bad[:limit]],
            **({"more": len(bad) - limit} if len(bad) > limit else {}),
            "note": "weather as the weather map mode shows it on the save's date; id=<region id or "
                    "name> for one region, id=p<province> for one province's temperature, mud and snow"}
