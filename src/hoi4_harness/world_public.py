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
"""

from __future__ import annotations

import re
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

_TOKEN = re.compile(rb'"[^"]*"|[{}=]|[^\s{}="]+')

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


class SaveUnreadable(Exception):
    pass


@dataclass
class Country:
    tag: str
    original_tag: str = ""
    ruling_party: str = ""
    civil_war_target: str = ""
    divisions: int = 0
    volunteers_sent: int = 0
    volunteer_theatres: set[str] = field(default_factory=set)
    focus: str = ""
    completed: list[str] = field(default_factory=list)
    #: Spirits and laws (the save's ``ideas``), timed ones' days left, dynamic modifiers' values.
    ideas: list[str] = field(default_factory=list)
    timed: dict[str, int] = field(default_factory=dict)
    dynamic: dict[str, list[float]] = field(default_factory=dict)


@dataclass
class PublicWorld:
    date: str = ""
    countries: dict[str, Country] = field(default_factory=dict)
    #: (kind, first, second) -> start date
    relations: dict[tuple[str, str, str], str] = field(default_factory=dict)
    factions: list[tuple[str, str, list[str]]] = field(default_factory=list)
    transfers: set[tuple[str, str]] = field(default_factory=set)
    tension: list[tuple[str, str, float]] = field(default_factory=list)
    #: state id -> owner tag, and controller tag where the save gives one (occupied states).
    owners: dict[int, str] = field(default_factory=dict)
    controllers: dict[int, str] = field(default_factory=dict)

    def alive(self, tag: str) -> bool:
        """A country exists while it owns land; a save without states falls back on divisions."""
        if self.owners:
            return tag in self.owners.values()
        country = self.countries.get(tag)
        return bool(country and country.divisions)


def _raw(path: Path) -> bytes:
    data = Path(path).read_bytes()
    if data[:2] == b"PK":
        with zipfile.ZipFile(Path(path)) as archive:
            inner = [n for n in archive.namelist() if n != "meta"] or archive.namelist()
            data = archive.read(inner[0])
    if data.startswith(b"HOI4bin"):
        raise SaveUnreadable("the save is binary: set save_as_binary=no in the game's settings")
    if not data.startswith(b"HOI4txt"):
        raise SaveUnreadable("not a HOI4 save")
    return data


def _text(value: bytes) -> str:
    return value.strip(b'"').decode("utf-8", "replace")


def _collects(path: list[str]) -> bool:
    """Whether the block at ``path`` is one whose fields are gathered and kept on closing."""
    depth = len(path)
    return ((depth == 6 and path[0] == "countries" and path[3] == "active_relations"
             and path[5] in RELATIONS)
            or (depth == 3 and path[0] == "countries" and path[2] == "volunteers_transfer")
            or (depth == 1 and path[0] == "faction")
            or (depth == 2 and path[0] == "threat" and path[1] == "threat"))


class _Reader:
    def __init__(self) -> None:
        self.world = PublicWorld()
        self.block: dict = {}
        self._timed: str | None = None
        self._dynamic: str | None = None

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
        if _collects(path):
            self.block = {}

    def value(self, path: list[str], key: str | None, value: bytes) -> None:
        depth = len(path)
        if depth == 0:
            if key == "date":
                self.world.date = _text(value)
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
        if path[0] == "faction" and depth == 2 and path[1] == "members" and key is None:
            self.block.setdefault("members", []).append(_text(value))
            return
        if path[0] != "countries" or depth < 2:
            return
        tag = path[1]
        if depth == 2 and key in ("original_tag", "civil_war_target"):
            setattr(self.country(tag), key, _text(value))
        elif depth == 3 and path[2] == "politics" and key == "ruling_party":
            self.country(tag).ruling_party = _text(value)
        elif depth == 3 and path[2] == "focus" and key == "current":
            self.country(tag).focus = _text(value)
        elif depth == 3 and path[2] == "focus" and key == "completed":
            self.country(tag).completed.append(_text(value))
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
        if not _collects(path):
            return
        block, self.block, world = self.block, {}, self.world
        if path[0] == "countries" and len(path) == 6:
            if block.get("first") and block.get("second"):
                world.relations[(path[5], block["first"], block["second"])] = \
                    block.get("start_date", "")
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
            world.tension.append((block["tag"], block["label"].strip(), amount))


def parse(data: bytes) -> PublicWorld:
    """The public world in the text of a save."""
    reader = _Reader()
    path: list[str] = []
    pending: str | None = None
    for match in _TOKEN.finditer(data):
        token = match.group()
        if token == b"=":
            continue
        if token == b"{":
            path.append(pending if pending is not None else "")
            pending = None
            reader.opened(path)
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


def read(path: Path) -> PublicWorld:
    return parse(_raw(path))


# --- names --------------------------------------------------------------------------------

_LOC = re.compile(r'^\s*([A-Z][A-Z0-9]{2}):\d*\s*"([^"]*)"')


def country_names(game_dir: Path | None) -> dict[str, str]:
    """Tag -> English name from the game's localisation ({} when it cannot be read)."""
    names: dict[str, str] = {}
    if game_dir is None:
        return names
    for path in sorted((Path(game_dir) / "localisation" / "english").glob("countr*_l_english.yml")):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            if m := _LOC.match(line):
                names.setdefault(m[1], m[2])
    return names


def name(world: PublicWorld, names: dict[str, str], tag: str) -> str:
    """``Germany (GER)``; a civil-war side reads ``Estonia rebels (D05, fascism)`` while the old
    government stands, and ``Estonia (D05, fascism; ...)`` once it won and the old tag is gone:
    live 12-16 the model read "Estonia rebels" in the Axis as a faction inside a war, while those
    rebels had won and held all of Estonia."""
    country = world.countries.get(tag)
    if country and country.original_tag and country.original_tag != tag:
        base = names.get(country.original_tag, country.original_tag)
        side = f", {country.ruling_party}" if country.ruling_party else ""
        if world.owners and not world.alive(country.original_tag) and world.alive(tag):
            return (f"{base} ({tag}{side}; the side that won {base}'s civil war, now its "
                    f"government; the old {country.original_tag} is gone)")
        return f"{base} rebels ({tag}{side})"
    return f"{names.get(tag, tag)} ({tag})"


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


def start_map(game_dir: Path | None) -> tuple[dict[int, str], dict[int, str]]:
    """``(state id -> owner in the game's 1936 history, state id -> English name)`` from the
    game files ({} each when they cannot be read)."""
    if game_dir is None:
        return {}, {}
    key = str(game_dir)
    if key in _MAP_CACHE:
        return _MAP_CACHE[key]
    owners: dict[int, str] = {}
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
            since = f" (since {'.'.join(start.split('.')[:3])})" if kind == "war_relation" else ""
            lines.append(f"{n(first)} {RELATIONS[kind]} {n(second)}{since}")
    for tag, country in sorted(world.countries.items()):
        if not world.alive(tag):
            continue
        if country.original_tag and country.original_tag != tag and country.civil_war_target:
            lines.append(f"civil war in {names.get(country.original_tag, country.original_tag)}: "
                         f"{n(country.civil_war_target)} against {n(tag)}")
        if country.volunteers_sent:
            where = ", ".join(n(t) for t in sorted(country.volunteer_theatres)) or "abroad"
            lines.append(f"{n(tag)} has {country.volunteers_sent} volunteer division(s) "
                         f"fighting for {where}")
    for sender, receiver in sorted(world.transfers):
        lines.append(f"volunteers on the move: {n(sender)} -> {n(receiver)}")
    for faction, ideology, members in world.factions:
        lines.append(f"faction {faction} ({ideology}): " + ", ".join(n(m) for m in members))
    lines += _map_facts(world, names, start_owners or {})
    return lines


#: What a player reads first in the diplomacy screens; access rights last (there are hundreds).
_WEIGHTS = (" at war with ", "civil war in ", "faction ", " has as a subject ", " guarantees ",
            "volunteer", " has a non-aggression pact with ", " embargoes ")


def _weight(fact: str) -> int:
    return next((i for i, mark in enumerate(_WEIGHTS) if mark in fact), len(_WEIGHTS))


def brief(world: PublicWorld, names: dict[str, str], other: str,
          start: dict[int, str] | None = None, labels: dict[int, str] | None = None) -> str:
    """The public world for the LLM player; ``other`` is the person's country, shown first."""
    all_facts = facts(world, names, start)
    other_name = name(world, names, other.upper())
    theirs = [f for f in all_facts if other_name in f]
    mapped = set(_map_facts(world, names, start or {}))      # the map section says these in full
    rest = sorted((f for f in all_facts if other_name not in f and f not in mapped), key=_weight)
    lines = [f"The whole world on {'.'.join(world.date.split('.')[:3])}, as any player sees it on "
             "the map and in the diplomacy screens:"]
    if theirs:
        lines.append(f"About {other_name}, the other player:")
        lines += [f"- {f}" for f in theirs]
        lines += _focus_lines(world.countries.get(other.upper(), Country(other)), other_name)
    lines.append("Elsewhere:")
    lines += [f"- {f}" for f in rest[:MAX_FACTS]]
    land = territory(world, names, start or {}, labels or {})
    if land:
        lines.append("The map (who holds what, as on the political map; 1936 owners from the game's "
                     "history):")
        lines += [f"- {f}" for f in land[:MAX_MAP]]
        if len(land) > MAX_MAP:
            lines.append(f"- ... {len(land) - MAX_MAP} more: open public with id=TAG")
    if world.tension:
        lines.append("World tension, newest last: " + "; ".join(
            f"{name(world, names, t)}: {label} (+{v:.1f})" for t, label, v in world.tension[-15:]))
    return "\n".join(lines)


def _focus_lines(country: Country, who: str, recent: int = 12, you: bool = False) -> list[str]:
    is_, has = ("are", "have") if you else ("is", "has")
    lines = []
    if country.focus:
        lines.append(f"- {who} {is_} working on the national focus {country.focus}")
    if country.completed:
        lines.append(f"- {who} {has} completed {len(country.completed)} focuses; the latest, oldest "
                     "first: " + ", ".join(country.completed[-recent:]))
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
                     "what each does now):")
        lines += spirits.lines(holding(country))
    elif politics.get("spirits"):
        lines.append("- national spirits: " + ", ".join(politics["spirits"]))
    lines += _focus_lines(country, "you", you=True)
    for tag, other in sorted(world.countries.items()):
        if other.original_tag == me and tag != me and world.alive(tag):
            lines.append(f"- CIVIL WAR: {name(world, names, tag)} broke away from you "
                         f"({other.divisions} divisions); the two of you are at war")
        elif (tag == me and other.original_tag and other.original_tag != me
              and world.alive(other.civil_war_target)):
            lines.append(f"- CIVIL WAR: you are the side that broke away from "
                         f"{name(world, names, other.civil_war_target)}")
    wars = sorted({b if a == me else a for (kind, a, b) in world.relations
                   if kind == "war_relation" and me in (a, b)})
    if wars:
        lines.append("- at war with: " + ", ".join(name(world, names, t) for t in wars))
    return "\n".join(lines)


def changes(before: list[str], after: list[str]) -> list[str]:
    old, new = set(before), set(after)
    return ([f"new: {f}" for f in after if f not in old]
            + [f"ended: {f}" for f in before if f not in new])


def newest_save(save_dir: Path) -> Path | None:
    try:
        saves = [p for p in Path(save_dir).glob("*.hoi4") if p.is_file()]
        return max(saves, key=lambda p: p.stat().st_mtime, default=None)
    except OSError:
        return None


class WorldWatch:
    """Rereads the newest save in a thread whenever the game writes one.

    ``text`` is the world for the model (None until a save has been read); ``news()`` returns
    once what changed between two saves. ``own`` (optional) gives the country's own picture
    from ``world.py`` for a save path, to put in front of the public part."""

    def __init__(self, save_dir: Path, game_dir: Path | None, other: str, own=None,
                 poll_seconds: float = 20.0, own_query=None, me: str | None = None,
                 focus_view=None, spirits=None, index=None):
        self.save_dir, self.other, self.own = Path(save_dir), other.upper(), own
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
        self.names = country_names(game_dir)
        #: 1936 state owners and state names, to read the map against.
        self.start_owners, self.labels = start_map(game_dir)
        self.poll = poll_seconds
        self.text: str | None = None
        self.error: str | None = None
        self._facts: list[str] | None = None
        self._land: list[str] = []
        self._news: list[str] = []
        self._seen: tuple | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()

    def start(self) -> WorldWatch:
        threading.Thread(target=self._run, name="world-watch", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def query(self, view: str, ident: str | None) -> dict:
        """One screen: ``public`` from this module, any other view from ``own_query``."""
        if (view or "").lower() == "public":
            with self._lock:
                known = list(self._facts or []) + list(self._land)
            if not known:
                return {"error": "no save has been read yet (the game autosaves monthly)"}
            if ident:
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
            return self.focus_view(ident, completed, current)
        from . import hooks
        hooks.load()
        plugin = hooks.VIEWS.get((view or "").lower())
        if plugin is not None:
            try:
                return plugin.fn(self._context(), ident)
            except Exception as exc:  # noqa: BLE001 - a broken screen is an error, not a crash
                return {"error": f"view {view} failed: {type(exc).__name__}: {exc}"}
        if self.own_query is None:
            return {"error": f"view {view} is not available here"}
        return self.own_query(view, ident)

    def _context(self):
        from . import hooks
        with self._lock:
            path, world = self._path, self._world
        return hooks.ViewContext(self.index, self.me or "", self.other, path, world)

    def news(self) -> list[str]:
        with self._lock:
            out, self._news = self._news, []
        return out

    def check(self, settle_seconds: float = 5.0) -> bool:
        """Read the newest save if it is new and the game has finished writing it."""
        path = newest_save(self.save_dir)
        if path is None:
            return False
        try:
            stat = path.stat()
        except OSError:
            return False
        mark = (str(path), stat.st_mtime, stat.st_size)
        if mark == self._seen or time.time() - stat.st_mtime < settle_seconds:
            return False
        self._seen = mark
        try:
            world = read(path)
        except (SaveUnreadable, OSError, ValueError, zipfile.BadZipFile) as exc:
            self.error = f"{path.name}: {exc}"
            return False
        now = facts(world, self.names, self.start_owners)
        text = brief(world, self.names, self.other, self.start_owners, self.labels)
        if self.own is not None:
            try:
                own = self.own(path)
            except Exception as exc:  # noqa: BLE001 - the public part stands on its own
                own = f"(your own country's picture could not be read: {type(exc).__name__})"
            if own:
                text = own + "\n\n" + text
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
            ctx = hooks.ViewContext(self.index, self.me, self.other, path, world)
            for fn in hooks.GOVERNMENT:
                try:
                    head += "".join(f"\n{line}" for line in fn(ctx))
                except Exception:  # noqa: BLE001 - one plugin must not cost the header
                    continue
            text = head + "\n\n" + text
        with self._lock:
            if self._facts is not None:
                self._news += changes(self._facts, now)
            self._facts, self.text, self.error = now, text, None
            self._path, self._world = path, world
            self._land = territory(world, self.names, self.start_owners, self.labels)
            if self.me and self.me in world.countries:
                self._completed = list(world.countries[self.me].completed)
                self._current = world.countries[self.me].focus or None
            self._holdings = {tag: holding(c) for tag, c in world.countries.items()
                              if c.ideas or c.dynamic}
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.check()
            except Exception as exc:  # noqa: BLE001 - the watch must never take the chat down
                self.error = f"{type(exc).__name__}: {exc}"
            self._stop.wait(self.poll)
