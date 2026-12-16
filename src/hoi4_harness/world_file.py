"""The world file: everything a player can see, kept on disk as Markdown an LLM can read in parts.

The chat model of a baked-plan game (baked.py) gets the game three ways today: the live state
line, one long brief (``WorldWatch.text``), and up to 24 ``look`` views answered as JSON. That is
a picture it cannot search, with no record of what changed, and every look costs a model round.

This module writes the same information as a small tree of Markdown files (docs/world-file-design.md):

* ``INDEX.md``: read first, always in the prompt. The date and how old each source is, the
  top bar, alerts, what changed since the model last looked, one line per section file with its
  source, date and size, and one line per country that matters.
* ``you/*.md``: the country's own screens (top bar, politics, research, economy, army, fronts,
  navy and air, intelligence, projects, occupation, diplomacy).
* ``world/*.md``: what every player sees (wars, treaties, factions, tension, every country in one
  table, who holds whose land).
* ``countries/<TAG>.md``: one page per country, public facts first, then what the reader's
  intel shows of its army, industry and politics.
* ``events.md`` and ``changes.md``: the message feed from game.log, and a dated log of every
  fact that changed between two builds.

Nothing here reads the save by itself except the intel ledger (``read_ledger``): every other
number comes from the existing readers (world.py, world_full.py, world_public.py,
adapters/logtail.py), so a foreign army, factory count or stockpile is shown through the same
intel bands (intel.py) as everywhere else. Each file says where it came from (the live log or
the monthly save) and of what date.

``WorldFile`` keeps the tree current (``refresh``: cheap for the log, a reread when the game
writes a new save), writes each file atomically, and answers ``lookup(view, id)`` in the shape
``baked.ask_looking`` already uses, adding ``file``, ``find`` and ``changes`` to the views.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date as _date
from pathlib import Path

INDEX = "INDEX.md"
CHANGES = "changes.md"
EVENTS = "events.md"
STATE_FILE = ".state.json"
#: Rough size of a token in characters, for the size column of the index (dense tags and
#: numbers run nearer 3; prose nearer 4.5).
CHARS_PER_TOKEN = 4
#: One page of a file as ``lookup`` returns it (ask_looking cuts everything looked at to 40,000
#: characters, so three pages fit in a round).
PAGE_CHARS = 12000
#: The index is in every prompt: it is cut to this.
INDEX_CHARS = 9000
MAJORS = ("GER", "SOV", "ENG", "FRA", "ITA", "JAP", "USA")
#: Change entries kept in the state file, and shown in the index.
CHANGES_KEPT = 1500
INDEX_CHANGES = 24
#: More changes than this from one file in one build are cut in the log (the file has them all).
FOLD_OVER = 60
#: Lines one file may take of the index's change list.
INDEX_PER_FILE = 4
#: Log events that are the harness talking to itself, not the game.
_QUIET = ("info",)


# --- small helpers ------------------------------------------------------------------------------


def iso(value) -> str:
    """``1938.1.1.2`` or ``1938-01-01`` as ``1938-01-01``; empty when there is no date."""
    match = re.match(r"\s*(\d{4})[.-](\d{1,2})[.-](\d{1,2})", str(value or ""))
    return f"{int(match[1]):04d}-{int(match[2]):02d}-{int(match[3]):02d}" if match else ""


def days_between(earlier: str, later: str) -> int | None:
    try:
        return (_date.fromisoformat(later) - _date.fromisoformat(earlier)).days
    except (TypeError, ValueError):
        return None


def tokens(chars: int) -> int:
    return -(-chars // CHARS_PER_TOKEN)


def _scalar(value) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _s(value) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{round(value, 2):g}"
    return str(value)


def _empty(value) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _inline(value) -> str:
    """A dict or list on one line: ``key value; key value`` and ``a, b, c``."""
    if _scalar(value):
        return _s(value)
    if isinstance(value, dict):
        return "; ".join(f"{k} {_inline(v) if _scalar(v) else '(' + _inline(v) + ')'}"
                         for k, v in value.items() if not _empty(v))
    return ", ".join(_inline(v) if _scalar(v) else "(" + _inline(v) + ")" for v in value)


#: Keys a view repeats on every answer, and keys whose number is a state id.
_SKIP = ("view", "tag")
_STATE_KEYS = ("state", "from_state", "to_state")
#: A list entry longer than this is spread over several lines.
LINE_CHARS = 220


def render(value, indent: int = 0, cap: int = 40, name=None) -> list[str]:
    """A view's answer (the dicts ``world.query`` returns) as compact lines: one ``key: value``
    per scalar, one line per list entry, nesting by two spaces. Lists are cut at ``cap``;
    ``name`` turns a state id into the state's name."""
    pad = "  " * indent
    out: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _SKIP or _empty(item):
                continue
            if name is not None and key in _STATE_KEYS and isinstance(item, int):
                item = name(item)
            if _scalar(item):
                out.append(f"{pad}{key}: {_s(item)}")
            elif isinstance(item, list) and all(_scalar(x) for x in item):
                more = f" (+{len(item) - cap} more)" if len(item) > cap else ""
                out.append(f"{pad}{key}: " + ", ".join(_s(x) for x in item[:cap]) + more)
            elif isinstance(item, dict) and len(item) <= 12 and all(_scalar(x) for x in item.values()):
                out.append(f"{pad}{key}: {_inline(item)}")
            else:
                out.append(f"{pad}{key}:")
                out += render(item, indent + 1, cap, name)
    elif isinstance(value, list):
        for item in value[:cap]:
            if isinstance(item, dict) and name is not None:
                item = {k: name(v) if k in _STATE_KEYS and isinstance(v, int) else v
                        for k, v in item.items()}
            line = _inline(item)
            if len(line) <= LINE_CHARS or not isinstance(item, dict):
                out.append(f"{pad}- {line}")
                continue
            flat = {k: v for k, v in item.items() if _scalar(v)}
            out.append(f"{pad}- {_inline(flat)}")
            out += render({k: v for k, v in item.items() if not _scalar(v)}, indent + 1, cap, name)
        if len(value) > cap:
            out.append(f"{pad}(+{len(value) - cap} more)")
    else:
        out.append(pad + _s(value))
    return out


# --- what a build reads -------------------------------------------------------------------------


@dataclass
class Section:
    """One file of the tree. ``facts`` are what the change log watches: a label with ``True``
    is a thing that exists (reported as new or ended), a label with a value is a reading
    (reported as ``old -> new``; a number only once it moved by its tolerance in ``tol``)."""

    path: str
    title: str
    what: str
    source: str
    asof: str
    lines: list[str] = field(default_factory=list)
    facts: dict[str, object] = field(default_factory=dict)
    tol: dict[str, float] = field(default_factory=dict)
    #: False when the source was missing: the file says so and its old facts are kept.
    ok: bool = True

    def text(self) -> str:
        head = [f"# {self.title}", f"source: {self.source} | as of {self.asof or 'unknown'} | "
                f"file: {self.path}", ""]
        return "\n".join(head + self.lines).rstrip() + "\n"


@dataclass
class Sources:
    """Everything one build reads, already loaded: the live state from game.log, the country's
    own picture and the public world from the newest save, and the names."""

    me: str
    player: str
    state: object | None = None        # types.GameState (adapters/logtail.py)
    observer: object | None = None     # world.WorldObserver
    pic: object | None = None          # world.Picture, filtered to what ``me`` sees
    brief: list[str] = field(default_factory=list)
    save_events: list[str] = field(default_factory=list)
    public: object | None = None       # world_public.PublicWorld
    names: dict[str, str] = field(default_factory=dict)
    #: The intel ledger of the save, for every country (``read_ledger``).
    ledger: dict[str, object] = field(default_factory=dict)
    index: object | None = None
    layer: object | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def log_date(self) -> str:
        return iso(getattr(self.state, "date", "")) if self.state is not None else ""

    @property
    def save_date(self) -> str:
        if self.pic is not None and getattr(self.pic, "date", None):
            return iso(self.pic.date)
        return iso(getattr(self.public, "date", "")) if self.public is not None else ""

    @property
    def date(self) -> str:
        return max(self.log_date, self.save_date)

    @property
    def world(self):
        return getattr(self.pic, "world", None) if self.pic is not None else None

    def name(self, tag: str) -> str:
        if self.public is not None:
            from . import world_public as WP

            return WP.name(self.public, self.names, tag)
        return f"{self.names.get(tag, tag)} ({tag})"

    def short(self, tag: str) -> str:
        """A tag for dense lists; a civil-war side says whose it is: ``D07(SOV rebels)``."""
        country = self.public.countries.get(tag) if self.public is not None else None
        origin = getattr(country, "original_tag", "") if country else ""
        if not origin and self.world is not None:
            origin = (getattr(self.world, "dynamic", None) or {}).get(tag, "")
        return f"{tag}({origin} rebels)" if origin and origin != tag else tag

    def faction_of(self, tag: str) -> str:
        factions = self.public.factions if self.public is not None else []
        return next((name for name, _, members in factions if tag in members), "")

    def plain(self, tag: str) -> str:
        """The country's name without its tag: ``Germany``, ``Russia rebels``."""
        return self.name(tag).split(" (", 1)[0]

    def state_name(self, sid) -> str:
        from . import world as W

        try:
            return W._state_name(self.index, int(sid))
        except (TypeError, ValueError):
            return str(sid)

    def blank_state(self):
        from .types import GameState

        if self.state is not None:
            return self.state
        # No log line yet: the date is not known, so the observer takes the newest save as it is
        # (with the default date it would refuse every save written after 1936-01-01).
        return GameState(country=self.me, unknown_fields=["date"])

    def view(self, view: str, ident: str | None = None, limit: int = 60) -> dict | None:
        """One of the existing views (world.query, world_full.query), or None without a save."""
        if self.observer is None or self.pic is None:
            return None
        try:
            return self.observer.query(self.blank_state(), view, ident, limit)
        except Exception as exc:  # noqa: BLE001 - one view that fails costs its section only
            return {"error": f"{type(exc).__name__}: {exc}"}

    def foreign_view(self, view: str, tag: str, limit: int = 30) -> dict | None:
        if self.pic is None:
            return None
        from . import world as W

        try:
            return W.query(self.pic, view, tag, self.index, self.layer, limit)
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"}

    def intel(self, tag: str):
        """The reader's intel on ``tag``: the live ledger line when the mod logged one, else the
        save's ledger; None when neither has it (shown as unknown)."""
        from . import world as W

        live = (getattr(self.state, "intel", None) or {}).get(tag) if self.state is not None else None
        if live:
            return W.Intel(**{k: live.get(k) for k in ("civilian", "army", "navy", "air")})
        return self.ledger.get(tag)

    def alive(self) -> list[str]:
        """Every country on the map: it has an army or owns a state."""
        tags = set()
        if self.public is not None:
            tags |= {t for t in self.public.countries if self.public.alive(t)}
        if self.world is not None:
            tags |= {s.owner for s in self.world.states.values() if s.owner}
        return sorted(tags)

    def watched(self) -> list[str]:
        """The countries the index names: the person's, enemies, neighbours, faction partners,
        the majors."""
        out = [self.player]
        if self.state is not None:
            out += [w.against for w in getattr(self.state, "wars", []) if getattr(w, "against", None)]
        if self.world is not None:
            out += sorted(getattr(self.world, "enemies", ()) or ())
        if self.pic is not None:
            out += list(self.pic.foreign)
        alive = set(self.alive())
        out += [t for t in MAJORS if not alive or t in alive]
        return [t for t in dict.fromkeys(out) if t and t != self.me]


def read_ledger(path: Path, me: str, order: list[str]) -> dict[str, object]:
    """The intel ledger a player opens (``countries.<me>.intel.intel``: one entry per country in
    the save's country order, in percent), as ``world.Intel`` by tag."""
    from . import world as W
    from . import world_full as F
    from .adapters import savegame as sg

    block = sg.country_block(sg.read_text(Path(path)), me)
    items = F._items(F._dig(block, "intel", "intel")) if isinstance(block, dict) else []
    out: dict[str, object] = {}
    for number, entry in enumerate(items):
        if not isinstance(entry, dict) or not entry or not 1 <= number <= len(order):
            continue

        def share(key: str, entry=entry) -> float | None:
            try:
                return float(entry[key]) / 100.0
            except (KeyError, TypeError, ValueError):
                return None

        out[order[number - 1]] = W.Intel(civilian=share("civilian"), army=share("army"),
                                         navy=share("navy"), air=share("airforce"))
    return out


# --- the country's own screens ------------------------------------------------------------------


def _missing(path: str, title: str, what: str, source: str, why: str) -> Section:
    return Section(path, title, what, source, "", [why], ok=False)


NO_SAVE = ("No text save of this campaign has been read yet. The game autosaves on the first of "
           "each month; until then only the log sections exist.")
NO_LOG = ("No LLM Bridge line in game.log yet. The mod writes them daily or weekly once the game "
          "runs; until then only the save sections exist.")


def _view_section(c: Sources, path: str, title: str, what: str, views: list[tuple[str, str]],
                  cap: int = 40) -> tuple[Section, dict[str, dict]]:
    """A section that is one or more existing views, rendered; also returns the raw answers."""
    if c.pic is None:
        return _missing(path, title, what, "save", NO_SAVE), {}
    lines: list[str] = []
    got: dict[str, dict] = {}
    for view, heading in views:
        data = c.view(view) or {}
        got[view] = data
        if heading:
            lines += ["", f"## {heading}"]
        lines += render(data, cap=cap, name=c.state_name) or ["(nothing)"]
    return Section(path, title, what, "save", c.save_date, lines), got


def now_section(c: Sources) -> Section:
    what = "top bar, focus, research, resources, equipment gap, wars (the freshest numbers)"
    st = c.state
    if st is None:
        return _missing("you/now.md", f"Now: {c.name(c.me)}", what, "log", NO_LOG)
    from .observation.render import render_full

    lines, skipping = [], False
    for line in render_full(st, max_events=0).splitlines():
        if line.startswith("Since last turn"):
            skipping = True                      # the feed is events.md and changes.md
            continue
        if skipping and (line.startswith("  ") or not line.strip()):
            continue
        skipping = False
        lines.append(line)
    sec = Section("you/now.md", f"Now: {c.name(c.me)}", what, "log", c.log_date, lines)
    facts, tol = sec.facts, sec.tol
    if getattr(st, "national_focus", None):
        facts["national focus"] = st.national_focus
    for slot in getattr(st, "research", []) or []:
        if getattr(slot, "technology", None):
            facts[f"researching {slot.technology}"] = True
    for label, attr in (("civilian factories", "civilian_factories"),
                        ("military factories", "military_factories"), ("dockyards", "dockyards")):
        value = getattr(st, attr, None)
        if value is not None and st.known(attr):
            facts[label] = value
    for label, attr in (("stability %", "stability"), ("war support %", "war_support")):
        value = getattr(st, attr, None)
        if value is not None:
            facts[label], tol[label] = round(value * 100), 3
    manpower = getattr(st, "manpower", None)
    if manpower:
        facts["manpower"], tol["manpower"] = manpower, max(1000.0, manpower * 0.15)
    tension = getattr(getattr(st, "observed", None), "tension", None)
    if tension is not None:
        facts["world tension %"], tol["world tension %"] = round(tension * 100, 1), 2
    for war in getattr(st, "wars", []) or []:
        if getattr(war, "against", None):
            facts[f"at war with {c.name(war.against)}"] = True
    if getattr(st, "ideology", None):
        facts["ruling ideology"] = st.ideology
    return sec


def brief_section(c: Sources) -> Section:
    what = "the one-page summary: army, battles, supply, industry, laws, fronts, odds, pockets, AI intentions"
    if not c.brief:
        return _missing("you/brief.md", "Your country in one page", what, "save", NO_SAVE)
    return Section("you/brief.md", "Your country in one page", what, "save", c.save_date,
                   [line[2:] if line.startswith("  ") else line for line in c.brief])


def politics_section(c: Sources) -> Section:
    sec, got = _view_section(c, "you/politics.md", "Politics and government",
                             "ruling party, party support, leaders, elections, laws, advisors, spirits",
                             [("politics", "")])
    data = got.get("politics") or {}
    if data.get("ruling_party"):
        sec.facts["ruling party"] = data["ruling_party"]
    for key, word in (("laws", "law"), ("spirits", "national spirit")):
        for item in data.get(key) or []:
            sec.facts[f"{word} {item}"] = True
    for advisor in data.get("advisors") or []:
        who = advisor.get("name") or advisor.get("character") if isinstance(advisor, dict) else advisor
        if who:
            sec.facts[f"advisor {who}"] = True
    for party, share in (data.get("parties") or {}).items():
        if isinstance(share, (int, float)):
            label = f"support for {party} %"
            sec.facts[label], sec.tol[label] = share, 5
    return sec


def research_section(c: Sources) -> Section:
    sec, got = _view_section(c, "you/research.md", "Focus, research, doctrines, decisions",
                             "focus and progress, completed focuses, research slots, doctrines, timed "
                             "and targeted decisions", [("research", "")])
    data = got.get("research") or {}
    if data.get("focus_current"):
        sec.facts["focus in the save"] = data["focus_current"]
    if isinstance(data.get("focuses_completed"), int):
        sec.facts["focuses completed"] = data["focuses_completed"]
    if isinstance(data.get("idle_slots"), int):
        sec.facts["idle research slots"] = data["idle_slots"]
    for doctrine in data.get("doctrines") or []:
        if isinstance(doctrine, dict) and doctrine.get("doctrine"):
            sec.facts[f"{doctrine.get('folder', '')} doctrine"] = doctrine["doctrine"]
    for decision in data.get("timed_active") or []:
        if isinstance(decision, dict) and decision.get("decision"):
            sec.facts[f"timed decision {decision['decision']} ({decision.get('state', 'active')})"] = True
    return sec


def economy_section(c: Sources) -> Section:
    what = ("factories, production lines, stockpile, equipment in service and need, resources, "
            "fuel, convoys, trade, design companies, your designs")
    if c.pic is None:
        return _missing("you/economy.md", "Economy and production", what, "save+log", NO_SAVE)
    data = dict(c.view("economy") or {})
    routes = data.pop("trade_routes", None) or []
    lines = [f"factories (save): {_inline(c.pic.industry)}", "production lines (save, factories each):"]
    lines += [f"- {line.equipment} x{line.factories if line.factories is not None else '?'}"
              + ("" if line.kind == "military" else f" ({line.kind})")
              for line in sorted(c.pic.production, key=lambda x: -(x.factories or 0))] or ["- none"]
    lines += render(data)
    if routes:
        count: dict[tuple[str, str, str], int] = {}
        for route in routes:
            key = (route.get("direction", "?"), route.get("partner", "?"),
                   "sea" if route.get("sea") else "land")
            count[key] = count.get(key, 0) + 1
        lines.append("trade routes (direction partner by land or sea: routes): " + ", ".join(
            f"{d} {p} {how}: {n}" for (d, p, how), n in sorted(count.items(), key=lambda kv: -kv[1])[:30]))
    designs = [v for v in getattr(c.world, "variants", None) or [] if not v.obsolete and v.name]
    if designs:
        lines += ["", "## Your tank, ship and plane designs (not obsolete)"]
        lines += [f"- {v.name} ({v.type}): "
                  + ", ".join(f"{slot} {module}" for slot, module in v.modules.items())
                  + (f" | upgrades {_inline(v.upgrades)}" if v.upgrades else "") for v in designs[:40]]
        if len(designs) > 40:
            lines.append(f"(+{len(designs) - 40} more)")
    asof = c.save_date + (f" (resources and equipment need: log {iso(data.get('mod_read_on'))})"
                          if data.get("mod_read_on") else "")
    sec = Section("you/economy.md", "Economy and production", what, "save+log", asof, lines)
    for line in c.pic.production:
        sec.facts[f"production line {line.equipment}"] = True
    fuel = (data.get("fuel") or {}).get("stock")
    if isinstance(fuel, (int, float)):
        sec.facts["fuel stock"], sec.tol["fuel stock"] = fuel, max(1000.0, abs(fuel) * 0.2)
    if isinstance(data.get("convoys"), (int, float)):
        sec.facts["convoys"], sec.tol["convoys"] = data["convoys"], max(5.0, data["convoys"] * 0.15)
    return sec


def army_section(c: Sources) -> Section:
    what = "templates, divisions by state with what faces them, the worst-off divisions, commanders"
    if c.pic is None:
        return _missing("you/army.md", "Army", what, "save", NO_SAVE)
    from . import world as W

    pic = c.pic
    lines = [f"divisions: {len(pic.own)}", "", "## Templates"]
    lines += render(c.view("templates") or {}, cap=30)
    by_state: dict[object, list] = {}
    for division in pic.own:
        by_state.setdefault(division.state, []).append(division)
    foes: dict[object, list] = {}
    for divisions in pic.contact.values():
        for division in divisions:
            foes.setdefault(division.state, []).append(division)
    lines += ["", "## By state (own divisions | foreign divisions seen in the same state)"]
    lines += ["- " + W._group_line(c.index, state, divisions, foes.get(state))
              for state, divisions in sorted(by_state.items(), key=lambda kv: -len(kv[1]))]
    worst = c.view("divisions", limit=25) or {}
    lines += ["", "## Worst-off divisions (25 of the list; look view=divisions for all)"]
    for row in worst.get("divisions") or []:
        keep = {k: row.get(k) for k in ("template", "state", "org", "manpower", "supply",
                                        "equipment_fill", "in_battle", "encircled") if k in row}
        problems = ", ".join(row.get("problems") or [])
        lines.append(f"- {_inline(keep)}" + (f" | {problems}" if problems else ""))
    lines += ["", "## Commanders"]
    lines += render(c.view("commanders", limit=40) or {}, cap=40, name=c.state_name)
    sec = Section("you/army.md", "Army", what, "save", c.save_date, lines)
    sec.facts["divisions"], sec.tol["divisions"] = len(pic.own), max(3.0, len(pic.own) * 0.05)
    return sec


def fronts_section(c: Sources) -> Section:
    what = "fronts and how they moved, battles, attack odds by sector, pockets, border states, supply"
    if c.pic is None:
        return _missing("you/fronts.md", "Fronts, battles and supply", what, "save", NO_SAVE)
    lines = ["## Fronts"] + render(c.view("fronts") or {}, cap=20)
    battles = dict(c.view("battles", limit=30) or {})
    slim = []
    for battle in battles.get("battles") or []:
        row = {k: v for k, v in battle.items() if k not in ("id", "province", "duration_hours")}
        for side in ("attacker", "defender"):
            if isinstance(row.get(side), dict):
                row[side] = {k: v for k, v in row[side].items() if k != "units"}
        slim.append(row)
    battles["battles"] = slim
    lines += ["", "## Battles (look view=battles lists every division in each)"] + render(battles, cap=30)
    odds = c.view("odds", limit=40) or {}
    lines += ["", "## Attack odds (best approach per enemy-held state; look view=odds for every approach)"]
    if odds.get("note"):
        lines.append(f"note: {odds['note']}")
    for sector in odds.get("sectors") or []:
        approaches = sector.get("approaches") or []
        best = approaches[0] if approaches else {}
        ratio = best.get("effective_ratio") or best.get("effective_ratio_range")
        lines.append(f"- {sector.get('name')} ({sector.get('held_by')}): "
                     f"{best.get('own_divisions', 0)} own vs {best.get('enemy_divisions_seen', 0)} seen, "
                     f"{best.get('terrain', '?')}" + (f", ratio {_inline(ratio)}" if ratio else "")
                     + f" -> {best.get('verdict', '?')}"
                     + ("; every approach crosses a river" if sector.get("every_approach_crosses_a_river")
                        else ""))
    lines += ["", "## Pockets"] + (render(c.view("pockets") or {}, cap=20) or ["(none)"])
    by_holder: dict[str, list[str]] = {}
    for sid, (holder, terrain) in sorted(c.pic.borders.items()):
        by_holder.setdefault(holder, []).append(f"{c.state_name(sid)} [{terrain}]" if terrain
                                                else c.state_name(sid))
    lines += ["", "## Border states on the other side (holder: state [terrain])"]
    lines += [f"- {c.short(holder)}: " + ", ".join(states) for holder, states in sorted(by_holder.items())]
    supply = dict(c.view("supply", limit=15) or {})
    lines += ["", "## Supply"] + render(supply, cap=15, name=c.state_name)
    sec = Section("you/fronts.md", "Fronts, battles and supply", what, "save", c.save_date, lines)
    for holder in by_holder:
        sec.facts[f"land border with {c.name(holder)}"] = True
    seen = len(c.pic.battles or [])
    sec.facts["battles seen"], sec.tol["battles seen"] = seen, max(3.0, seen * 0.5)
    return sec


def navy_air_section(c: Sources) -> Section:
    sec, got = _view_section(c, "you/navy-air.md", "Navy and air force",
                             "fleets and task forces with missions, air wings with bases and missions",
                             [("navy", "Navy"), ("air", "Air force")], cap=30)
    for view, label in (("navy", "ships"), ("air", "planes")):
        value = (got.get(view) or {}).get(label)
        if isinstance(value, (int, float)):
            sec.facts[label], sec.tol[label] = value, max(3.0, value * 0.1)
    return sec


def intel_section(c: Sources) -> Section:
    what = "your agency, operatives, networks, and the intel ledger for every country"
    if c.pic is None:
        return _missing("you/intel.md", "Intelligence", what, "save+log", NO_SAVE)
    data = dict(c.view("intel") or {})
    data.pop("intel_levels_percent", None)
    lines = render(data, cap=30)
    lines += ["", "## Intel ledger (percent: civilian army navy air; below 5 nothing is shown, from "
              "70 the number is exact, navy from 80)"]
    live = set((getattr(c.state, "intel", None) or {}) if c.state is not None else ())
    for tag in c.alive():
        got = c.intel(tag)
        if tag == c.me or got is None:
            continue
        cells = " ".join(f"{round(v * 100):d}" if v is not None else "-"
                         for v in (got.civilian, got.army, got.navy, got.air))
        lines.append(f"- {c.short(tag)}: {cells}" + (" (log)" if tag in live else ""))
    asof = c.save_date + (f"; ledger lines marked (log): {c.log_date}" if live else "")
    return Section("you/intel.md", "Intelligence", what, "save+log", asof, lines)


def projects_section(c: Sources) -> Section:
    return _view_section(c, "you/projects.md", "Special projects and scientists",
                         "active and finished projects, facilities, scientists, breakthrough points",
                         [("projects", "")])[0]


def occupation_section(c: Sources) -> Section:
    what = "occupied states with resistance and compliance, your land held by others, victory points"
    if c.pic is None:
        return _missing("you/occupation.md", "Occupation", what, "save+log", NO_SAVE)
    data = dict(c.view("occupation", limit=200) or {})
    lines: list[str] = []
    for key in ("occupied_by_you_resisting", "foreign_states_you_hold", "your_states_held_by_others"):
        rows = data.pop(key, None) or []
        lines.append(f"{key}: {len(rows)}")
        calm: list[str] = []
        for row in rows:
            if not isinstance(row, dict):
                calm.append(str(row))
                continue
            label = c.state_name(row.get("state"))
            if (row.get("resistance") or 0) or (row.get("compliance") or 0) or row.get("active"):
                rest = {k: v for k, v in row.items() if k != "state"}
                lines.append(f"- {label}: {_inline(rest)}")
            else:
                calm.append(label + (f" ({row['owner']})" if row.get("owner") else ""))
        if calm:
            lines.append("- no resistance or compliance yet: " + ", ".join(calm[:80])
                         + (f" (+{len(calm) - 80} more)" if len(calm) > 80 else ""))
    lines += render(data, cap=30)
    return Section("you/occupation.md", "Occupation", what, "save+log", c.save_date, lines)


def diplomacy_section(c: Sources) -> Section:
    sec, got = _view_section(c, "you/diplomacy.md", "Your diplomacy and faction",
                             "your wars, treaties, opinions of you, war goals, your faction's goals "
                             "and rules",
                             [("diplomacy", "Diplomacy"), ("faction", "Faction")])
    data = got.get("diplomacy") or {}
    for other, kinds in (data.get("treaties") or {}).items():
        for kind in (kinds if isinstance(kinds, dict) else {}):
            sec.facts[f"{kind} with {c.name(other)}"] = True
    for goal in data.get("war_goals") or []:
        sec.facts[f"war goal {_inline(goal)}"] = True
    for member in (got.get("faction") or {}).get("members") or []:
        if member != c.me:
            sec.facts[f"faction partner {c.name(member)}"] = True
    return sec


# --- the world every player sees ----------------------------------------------------------------


def _war_pairs(c: Sources) -> dict[tuple[str, str], str]:
    pairs: dict[tuple[str, str], str] = {}
    if c.public is None:
        return pairs
    for (kind, first, second), start in c.public.relations.items():
        if kind == "war_relation" and c.public.alive(first) and c.public.alive(second):
            pairs[tuple(sorted((first, second)))] = iso(start)
    return pairs


def war_groups(pairs: dict[tuple[str, str], str]) -> list[tuple[str, list[str], list[str]]]:
    """Wars as two sides: each connected group of war relations, split into the two camps when
    it splits cleanly (``(since, side, other side)``); a three-way war comes back pair by pair."""
    graph: dict[str, set[str]] = {}
    for a, b in pairs:
        graph.setdefault(a, set()).add(b)
        graph.setdefault(b, set()).add(a)
    seen: set[str] = set()
    out = []
    for start in sorted(graph):
        if start in seen:
            continue
        side = {start: 0}
        queue, clean = [start], True
        while queue:
            node = queue.pop()
            for other in graph[node]:
                if other not in side:
                    side[other] = 1 - side[node]
                    queue.append(other)
                elif side[other] == side[node]:
                    clean = False
        seen |= set(side)
        members = [p for p in pairs if p[0] in side]
        since = min((pairs[p] for p in members if pairs[p]), default="")
        if clean:
            out.append((since, sorted(t for t, s in side.items() if s == 0),
                        sorted(t for t, s in side.items() if s == 1)))
        else:
            out += [(pairs[p], [p[0]], [p[1]]) for p in sorted(members)]
    return sorted(out, key=lambda war: (war[0], war[1]))


#: Log events that are news of the world, for the wars file.
_WORLD_EVENTS = ("war_declared", "war_joined", "war_ended", "capitulation", "annexed", "puppeted",
                 "joined_faction", "peace_conference_started", "peace_conference_ended",
                 "ruling_party_changed", "nuke_dropped", "justifying")


def wars_section(c: Sources) -> Section:
    what = "every war as two sides with its start date, every civil war, and war news newer than the save"
    if c.public is None:
        return _missing("world/wars.md", "Wars and civil wars", what, "save+log", NO_SAVE)
    pairs = _war_pairs(c)
    lines = ["## Wars (side vs side, since)"]
    for since, left, right in war_groups(pairs):
        lines.append(f"- {', '.join(c.short(t) for t in left)} vs {', '.join(c.short(t) for t in right)}"
                     + (f" (since {since})" if since else ""))
    if not pairs:
        lines.append("- none")
    lines += ["", "## Civil wars"]
    civil = []
    for tag, country in sorted(c.public.countries.items()):
        if (c.public.alive(tag) and country.original_tag and country.original_tag != tag
                and country.civil_war_target and c.public.at_war(tag, country.original_tag)):
            civil.append(f"- in {c.names.get(country.original_tag, country.original_tag)}: "
                         f"{c.name(country.civil_war_target)} against {c.name(tag)}")
    lines += civil or ["- none"]
    news = [e for e in _events(c) if e[0] > c.save_date and e[1] in _WORLD_EVENTS]
    if news:
        lines += ["", f"## Since the save (log, {c.save_date} to {c.log_date}): the lists above do "
                  "not have these yet"]
        lines += [f"- {day}: {_event_line(kind, text)}" for day, kind, _, text in news[-40:]]
    sec = Section("world/wars.md", "Wars and civil wars", what, "save+log",
                  c.save_date + (f" (news to {c.log_date})" if news else ""), lines)
    for a, b in pairs:
        sec.facts[f"war between {c.name(a)} and {c.name(b)}"] = True
    for line in civil:
        sec.facts["civil war " + line[2:]] = True
    return sec


def treaties_section(c: Sources) -> Section:
    what = "guarantees, non-aggression pacts, subjects, military access, docking, embargoes, volunteers"
    if c.public is None:
        return _missing("world/treaties.md", "Treaties and volunteers", what, "save", NO_SAVE)
    from . import world_public as WP

    world = c.public
    lines = ["Tags are named in world/countries.md. Read each line as: <country> <relation> <list>."]
    sec = Section("world/treaties.md", "Treaties and volunteers", what, "save", c.save_date, lines)
    for kind, words in WP.RELATIONS.items():
        if kind == "war_relation":
            continue
        by_first: dict[str, list[str]] = {}
        for (k, first, second), _ in sorted(world.relations.items()):
            if k == kind and world.alive(first) and world.alive(second):
                by_first.setdefault(first, []).append(second)
                sec.facts[f"{c.name(first)} {words} {c.name(second)}"] = True
        if by_first:
            lines += ["", f"## {words}"]
            lines += [f"- {c.short(first)}: " + ", ".join(c.short(t) for t in seconds)
                      for first, seconds in sorted(by_first.items())]
    lines += ["", "## Volunteers"]
    any_volunteers = False
    for tag, country in sorted(world.countries.items()):
        if world.alive(tag) and country.volunteers_sent:
            where = ", ".join(c.short(t) for t in sorted(country.volunteer_theatres)) or "abroad"
            lines.append(f"- {c.short(tag)}: {country.volunteers_sent} division(s) fighting for {where}")
            sec.facts[f"{c.name(tag)} has volunteers with {where}"] = True
            any_volunteers = True
    for sender, receiver in sorted(world.transfers):
        lines.append(f"- on the move: {c.short(sender)} -> {c.short(receiver)}")
        any_volunteers = True
    if not any_volunteers:
        lines.append("- none")
    return sec


def factions_section(c: Sources) -> Section:
    what = "every faction and its members; goals and rules of yours and the other player's"
    if c.public is None:
        return _missing("world/factions.md", "Factions", what, "save", NO_SAVE)
    lines = []
    sec = Section("world/factions.md", "Factions", what, "save", c.save_date, lines)
    for name, ideology, members in c.public.factions:
        lines.append(f"- {name} ({ideology}): " + ", ".join(c.name(m) for m in members))
        for member in members:
            sec.facts[f"{c.name(member)} in faction {name}"] = True
    if not c.public.factions:
        lines.append("- no faction exists")
    for tag in dict.fromkeys((c.me, c.player)):
        data = c.view("faction", tag) if tag == c.me else c.foreign_view("faction", tag)
        if data and data.get("faction", True) is not None and "error" not in data:
            lines += ["", f"## The faction of {c.name(tag)} in detail"] + render(data, cap=30)
    return sec


def tension_section(c: Sources) -> Section:
    what = "world tension percent and who raised it, newest last"
    if c.public is None and c.state is None:
        return _missing("world/tension.md", "World tension", what, "save+log", NO_SAVE)
    lines = []
    live = getattr(getattr(c.state, "observed", None), "tension", None) if c.state is not None else None
    if live is not None:
        lines.append(f"world tension now: {live * 100:.1f}% (log {c.log_date})")
    tension = list(c.public.tension) if c.public is not None else []
    if tension:
        lines.append(f"sum of the save's log: {sum(v for _, _, v in tension):.1f} (save {c.save_date})")
        lines += ["", "## Who raised it (save, newest last)"]
        lines += [f"- {c.short(tag)}: {label} (+{value:.1f})" for tag, label, value in tension[-40:]]
    return Section("world/tension.md", "World tension", what, "save+log",
                   " / ".join(d for d in (c.log_date and f"log {c.log_date}",
                                          c.save_date and f"save {c.save_date}") if d), lines)


def _shown_army(c: Sources, tag: str, true: int) -> str:
    """A foreign division count as the game shows it at the reader's army intel."""
    from . import intel as I

    foreign = (c.pic.foreign.get(tag) if c.pic is not None else None) or {}
    if foreign.get("divisions"):
        return str(foreign["divisions"])
    got = c.intel(tag)
    world_date = getattr(c.world, "date", None) or c.save_date
    return I.shown(true, getattr(got, "army", None), f"{tag}|army|{world_date}")


def _shown_factories(c: Sources, tag: str) -> str:
    from . import intel as I

    foreign = (c.pic.foreign.get(tag) if c.pic is not None else None) or {}
    factories = foreign.get("factories")
    if isinstance(factories, dict):
        return "/".join(str(factories.get(k, "?")) for k in ("civ", "mil", "dock"))
    if factories:
        return str(factories)
    if c.world is None:
        return "unknown"
    got = c.intel(tag)
    level = getattr(got, "civilian", None)
    true = c.world.factories(tag)
    shown = [I.shown(true[k], level, f"{tag}|{k}|{c.world.date}", "civilian") for k in ("civ", "mil", "dock")]
    return "unknown" if all(s == "unknown" for s in shown) else "/".join(shown)


def _facts_about(c: Sources) -> dict[str, dict]:
    """Per country, the public things the table and the pages share."""
    world = c.public
    out: dict[str, dict] = {}
    pairs = _war_pairs(c)
    for tag in c.alive():
        country = world.countries.get(tag) if world is not None else None
        faction = next((name for name, _, members in (world.factions if world else []) if tag in members), "")
        overlord = next((first for (kind, first, second) in (world.relations if world else {})
                         if kind == "puppet" and second == tag), "")
        wars = sorted({b if a == tag else a for a, b in pairs if tag in (a, b)})
        owned = controlled = 0
        if c.world is not None:
            for state in c.world.states.values():
                owned += state.owner == tag
                controlled += (state.controller or state.owner) == tag
        out[tag] = {"country": country, "faction": faction, "overlord": overlord, "wars": wars,
                    "owned": owned, "controlled": controlled,
                    "divisions": getattr(country, "divisions", 0) if country else 0}
    return out


def countries_section(c: Sources, about: dict[str, dict]) -> Section:
    what = "every country in one table: ideology, faction, wars, army and factories as your intel shows them"
    if c.public is None:
        return _missing("world/countries.md", "Every country", what, "save", NO_SAVE)
    lines = ["One line per country on the map. Columns: tag name | ruling ideology | faction | "
             "subject of | at war with | divisions | factories civ/mil/dock | states owned "
             "(controlled, when different) | current focus.",
             "Divisions and factories of others are what your intel shows: a range, or unknown "
             "(you/intel.md has the ledger). Yours are exact. Page: countries/<TAG>.md.", ""]
    sec = Section("world/countries.md", "Every country", what, "save", c.save_date, lines)
    watched = set(c.watched())
    for tag, info in about.items():
        country = info["country"]
        ideology = getattr(country, "ruling_party", "") or "?"
        if tag == c.me and c.pic is not None:
            divisions = str(len(c.pic.own))
            factories = "/".join(str(c.pic.industry.get(k, "?")) for k in ("civ", "mil", "dock"))
        else:
            divisions, factories = _shown_army(c, tag, info["divisions"]), _shown_factories(c, tag)
        states = str(info["owned"]) + (f" ({info['controlled']})"
                                       if info["controlled"] != info["owned"] else "")
        lines.append(" | ".join([
            f"{tag} {c.plain(tag)}"
            + (" (YOU)" if tag == c.me else " (the person)" if tag == c.player else ""),
            ideology, info["faction"] or "-", info["overlord"] or "-",
            ", ".join(info["wars"]) or "-", divisions, factories, states,
            getattr(country, "focus", "") or "-"]))
        sec.facts[f"{c.name(tag)} exists"] = True
        if ideology != "?":
            sec.facts[f"ruling ideology of {c.name(tag)}"] = ideology
        if c.world is not None:
            sec.facts[f"states owned by {c.name(tag)}"] = info["owned"]
        if info["overlord"]:
            sec.facts[f"{c.name(tag)} is a subject of {c.name(info['overlord'])}"] = True
        if tag in watched and getattr(country, "focus", ""):
            sec.facts[f"focus of {c.name(tag)}"] = country.focus
    return sec


def map_section(c: Sources, about: dict[str, dict]) -> Section:
    what = "states held by someone other than their owner (occupation, fronts), by owner and holder"
    if c.world is None:
        return _missing("world/map.md", "Who holds whose land", what, "save", NO_SAVE)
    held: dict[tuple[str, str], list[str]] = {}
    for sid, state in sorted(c.world.states.items()):
        if state.owner and state.controller and state.controller != state.owner:
            held.setdefault((state.owner, state.controller), []).append(c.state_name(sid))
    lines = ["Each country's page lists the states it owns. A state changes owner in a peace; "
             "until then the map shows who controls it.", "",
             "## States controlled by another country (owner <- holder: states)"]
    sec = Section("world/map.md", "Who holds whose land", what, "save", c.save_date, lines)
    for (owner, holder), states in sorted(held.items()):
        lines.append(f"- {c.short(owner)} <- {c.short(holder)} ({len(states)}): " + ", ".join(states[:40])
                     + (f" (+{len(states) - 40} more)" if len(states) > 40 else ""))
        label = f"states of {c.name(owner)} held by {c.name(holder)}"
        sec.facts[label], sec.tol[label] = len(states), 1
    if not held:
        lines.append("- none")
    fronts = len({p for p in c.world.controllers})
    lines += ["", f"provinces held by someone other than their state's owner: {fronts}"]
    return sec


def country_page(c: Sources, tag: str, info: dict, public_facts: list[str]) -> Section:
    country = info["country"]
    title = c.name(tag) + (" (YOU)" if tag == c.me else " (the other player, a person)"
                           if tag == c.player else "")
    lines: list[str] = []
    sec = Section(f"countries/{tag}.md", title, "", "save+log" if c.state is not None else "save",
                  c.save_date, lines)
    ideology = getattr(country, "ruling_party", "") or "?"
    lines.append(f"ruling ideology: {ideology} | faction: {info['faction'] or 'none'}"
                 + (f" | subject of {c.name(info['overlord'])}" if info["overlord"] else ""))
    lines.append("at war with: " + (", ".join(c.name(t) for t in info["wars"]) or "nobody"))
    if tag == c.me:
        lines.append("This is your country: the you/ files have it in full.")
    else:
        got = c.intel(tag)
        from . import intel as I

        if got is None:
            lines.append("your intel: no reading, so its army, industry and politics are unknown")
        else:
            lines.append("your intel: " + ", ".join(
                f"{kind} {round(value * 100)}% ({I.band(value, key)})" if value is not None
                else f"{kind} unknown"
                for kind, key, value in (("civilian", "civilian", got.civilian), ("army", "army", got.army),
                                         ("navy", "navy", got.navy), ("air", "air", got.air))))
        lines.append(f"divisions: {_shown_army(c, tag, info['divisions'])} | factories civ/mil/dock: "
                     f"{_shown_factories(c, tag)}")
        detailed = (c.pic is not None and tag in c.pic.foreign)
        if detailed:
            seen = c.foreign_view("country", tag, limit=20) or {}
            for key in ("templates", "production"):
                if seen.get(key) and seen[key] != "unknown":
                    lines.append(f"{key}: {_inline(seen[key])}")
            contact = seen.get("in_contact") or []
            if contact:
                lines += [f"divisions in contact with you ({len(c.pic.contact.get(tag, []))}):"]
                keys = ("template", "state", "terrain", "org", "strength")
                lines += ["- " + _inline({k: d.get(k) for k in keys if k in d}) for d in contact]
            for view, heading in (("politics", "Politics"), ("economy", "Stockpile"), ("navy", "Navy"),
                                  ("air", "Air force"), ("diplomacy", "Diplomacy")):
                data = dict(c.foreign_view(view, tag, limit=25) or {})
                for drop in ("tag", "known", "ruling_party"):
                    data.pop(drop, None)
                if isinstance(data.get("treaties"), dict):
                    data["treaties"] = {
                        other: kinds for other, kinds in data["treaties"].items()
                        if not isinstance(kinds, dict) or set(kinds) - _TRADE}
                body = render(data, cap=25, name=c.state_name)
                if body:
                    lines += ["", f"## {heading} (as your intel shows it)"] + body
        else:
            lines.append("not read in detail: the save reader parses your country, the other player, "
                         "your enemies, neighbours and faction partners (16 countries). Its navy, air "
                         "force, laws and stockpile are not in this file.")
    if country is not None and (country.focus or country.completed):
        lines += ["", "## National focus (anyone can open a country's focus tree)"]
        if country.focus:
            lines.append(f"working on: {country.focus}")
        if country.completed:
            lines.append(f"completed {len(country.completed)}; the latest, oldest first: "
                         + ", ".join(country.completed[-12:]))
    if public_facts:
        lines += ["", "## Public facts"] + [f"- {fact}" for fact in public_facts[:60]]
    if c.world is not None:
        owned = [(sid, s) for sid, s in sorted(c.world.states.items()) if s.owner == tag]
        lost = [c.state_name(sid) + f" (held by {s.controller})" for sid, s in owned
                if s.controller and s.controller != tag]
        taken = [c.state_name(sid) + f" (owner {s.owner})" for sid, s in sorted(c.world.states.items())
                 if s.controller == tag and s.owner != tag]
        lines += ["", f"## Map: owns {len(owned)} states"]
        counts: dict[str, int] = {}
        for sid, _ in owned:
            counts[c.state_name(sid)] = counts.get(c.state_name(sid), 0) + 1
        shown = [name if n == 1 else f"{name} x{n}" for name, n in counts.items()]
        lines.append(", ".join(shown[:150]) + (f" (+{len(shown) - 150} more)" if len(shown) > 150 else ""))
        if lost:
            lines.append(f"of these, held by others ({len(lost)}): " + ", ".join(lost[:60]))
        if taken:
            lines.append(f"holds of others' land ({len(taken)}): " + ", ".join(taken[:60]))
    stance = ("AT WAR WITH YOU" if c.me in info["wars"] else
              "in your faction" if info["faction"] and info["faction"] == c.faction_of(c.me) else "")
    army = "" if tag == c.me else f"divisions {_shown_army(c, tag, info['divisions'])}"
    sec.what = "; ".join(x for x in (ideology, info["faction"] or "no faction", stance, army) if x)
    return sec


#: Relations every pair of trading countries has: not news on a country's page.
_TRADE = {"market_access", "trade", "trade_equipment"}


# --- the feed -----------------------------------------------------------------------------------

_LISTED = ("state_control", "core_state_lost")


def _events(c: Sources) -> list[tuple[str, str, str, str]]:
    """The log's events as ``(date, kind, severity, text)``, oldest first, with a run of the same
    thing on one day (146 states changing hands in a peace) folded into one entry."""
    if c.state is None:
        return []
    groups: dict[tuple[str, str, str], list[str]] = {}
    severity: dict[tuple[str, str, str], str] = {}
    for event in getattr(c.state, "events", []) or []:
        if getattr(event, "severity", "info") in _QUIET:
            continue
        day, kind, text = iso(event.date), event.kind, " ".join(str(event.text).split())
        label = kind.replace("_", " ")
        if text.lower().startswith(label + ": "):
            text = text[len(label) + 2:]
        head = ""
        if kind in _LISTED and ": " in text:
            head, text = text.split(": ", 1)
        key = (day, kind, text)
        groups.setdefault(key, []).append(head)
        severity[key] = event.severity
    out = []
    for key, heads in groups.items():
        day, kind, text = key
        named = [h for h in heads if h]
        if named:
            text = (f"{text} ({len(named)} state{'s' if len(named) != 1 else ''}: "
                    + ", ".join(named[:4]) + (f", +{len(named) - 4} more" if len(named) > 4 else "") + ")")
        elif len(heads) > 1:
            text += f" (x{len(heads)})"
        out.append((day, kind, severity[key], text))
    return sorted(out, key=lambda e: e[0])


def events_section(c: Sources) -> Section:
    what = "the message feed: states changing hands, wars, annexations, focuses, research, construction"
    if c.state is None and not c.save_events:
        return _missing(EVENTS, "Events", what, "log+save", NO_LOG)
    lines: list[str] = []
    if c.save_events:
        lines += [f"## Event windows, from the save of {c.save_date} (the game's AI answered them)"]
        lines += [line.strip() for line in c.save_events] + [""]
    events = _events(c)
    lines.append(f"## Message feed from the log, newest first (to {c.log_date})")
    last = None
    for day, kind, sev, text in reversed(events[-150:]):
        if day != last:
            lines.append(f"{day}:")
            last = day
        lines.append(f"- {'! ' if sev == 'critical' else ''}{_event_line(kind, text)}")
    if len(events) > 150:
        lines.append(f"({len(events) - 150} older entries are not shown)")
    if not events:
        lines.append("(nothing yet)")
    return Section(EVENTS, "Events", what, "log+save", c.log_date or c.save_date, lines)


# --- alerts -------------------------------------------------------------------------------------

_BRIEF_ALERTS = ("Army condition:", "YOUR divisions cut off", "Economy check", "Supply:")


def alerts(c: Sources) -> list[str]:
    """What the game's alert strip would show, from what the readers already know."""
    out: list[str] = []
    st = c.state
    age = days_between(c.save_date, c.log_date) if c.save_date and c.log_date else None
    live_wars = ({w.against for w in getattr(st, "wars", []) or [] if getattr(w, "against", None)}
                 if st else set())
    if st is not None and c.world is not None and age:
        for tag in sorted(set(getattr(c.world, "enemies", ()) or ()) - live_wars):
            out.append(f"the save ({c.save_date}) still shows a war with {c.name(tag)}; the log "
                       f"({c.log_date}) does not: every save section about it is out of date")
        for tag in sorted(live_wars - set(getattr(c.world, "enemies", ()) or ())):
            out.append(f"NEW WAR with {c.name(tag)} since the save: the save sections do not show "
                       "its front yet")
    if st is not None:
        gone = [e for e in getattr(st, "events", []) or []
                if e.kind in ("annexed", "capitulation") and iso(e.date) > c.save_date]
        for event in gone[-4:]:
            out.append(f"{iso(event.date)} (log): {event.text}")
        if st.known("national_focus") and not getattr(st, "national_focus", None):
            out.append("no national focus selected")
        surrender = getattr(st, "surrender_progress", None)
        if surrender and surrender > 0.05:
            out.append(f"your surrender progress is {surrender:.0%}")
        gaps = []
        for name, row in (getattr(getattr(st, "observed", None), "equipment", None) or {}).items():
            need, held = row.get("need") or 0, row.get("army") or 0
            if need > 0 and held < need * 0.9:
                gaps.append((need - held, f"{name} {held:,.0f} of {need:,.0f}"))
        if gaps:
            out.append("equipment short in the field: "
                       + ", ".join(t for _, t in sorted(gaps, reverse=True)[:4]))
    research = c.view("research") or {}
    if research.get("idle_slots"):
        out.append(f"{research['idle_slots']} research slot(s) idle")
    for line in c.brief:
        text = line.strip()
        if text.startswith(_BRIEF_ALERTS) and text not in out:
            out.append(text if len(text) < 420 else text[:417] + "...")
    if age is not None and age > 35:
        out.append(f"the save is {age} days old: the game may be saving less often than monthly")
    return out


# --- every section ------------------------------------------------------------------------------


def sections(c: Sources) -> list[Section]:
    """Every file of the tree but the index and the change log. A section that fails says so in
    its file and never costs the others."""
    built: list[Section] = []

    def add(builder, *args):
        try:
            built.append(builder(c, *args))
        except Exception as exc:  # noqa: BLE001 - one section must never cost the file
            name = getattr(builder, "__name__", "section")
            built.append(Section(f"errors/{name}.md", f"{name} failed", "could not be built", "build",
                                 "", [f"{type(exc).__name__}: {exc}"], ok=False))

    for builder in (now_section, brief_section, politics_section, research_section, economy_section,
                    army_section, fronts_section, navy_air_section, intel_section, projects_section,
                    occupation_section, diplomacy_section, wars_section, treaties_section,
                    factions_section, tension_section):
        add(builder)
    try:
        about = _facts_about(c)
    except Exception as exc:  # noqa: BLE001
        about = {}
        c.notes.append(f"countries: {type(exc).__name__}: {exc}")
    add(countries_section, about)
    add(map_section, about)
    add(events_section)
    if c.public is not None:
        from . import world_public as WP

        try:
            known = WP.facts(c.public, c.names)
        except Exception:  # noqa: BLE001
            known = []
        for tag, info in about.items():
            mine = [f for f in known if f"({tag})" in f or f"({tag}," in f]
            add(country_page, tag, info, mine)
    return built


# --- changes ------------------------------------------------------------------------------------


def diff_facts(before: dict, after: dict, tol: dict[str, float]) -> tuple[list[str], dict]:
    """What changed between two sets of facts, and the facts to remember.

    A number inside its tolerance is not reported and the OLD value is remembered, so a slow
    drift is reported once it adds up."""
    out: list[str] = []
    kept = dict(after)
    for label, value in after.items():
        if label not in before:
            out.append(f"new: {label}" if value is True else f"{label}: {_s(value)} (new)")
            continue
        old = before[label]
        if value is True or old == value:
            continue
        if isinstance(value, (int, float)) and isinstance(old, (int, float)) and not isinstance(old, bool):
            if abs(value - old) < tol.get(label, 0):
                kept[label] = old
                continue
        out.append(f"{label}: {_s(old)} -> {_s(value)}")
    out += [f"ended: {label}" for label, value in before.items() if label not in after and value is True]
    return out, kept


def _weight(entry: dict) -> int:
    """How early a change belongs in the index: wars and governments before factories."""
    path, text = entry["path"], entry["text"]
    if text.startswith("! "):
        return 0
    if entry.get("kind") in _WORLD_EVENTS or path in ("world/wars.md", "you/diplomacy.md",
                                                       "you/politics.md"):
        return 1
    if path.startswith("you/") or path == EVENTS:
        return 2
    return 3


def _event_line(kind: str, text: str) -> str:
    """An event as one line: its text, with the kind in front when the text alone says too little."""
    return text if len(text.split()) > 2 else f"{kind.replace('_', ' ')}: {text}"


# --- the tree on disk ---------------------------------------------------------------------------


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


def write_atomic(path: Path, text: str, attempts: int = 5) -> bool:
    """Write ``text`` so a reader sees the old file or the new one, never half of it. Returns
    False (and writes nothing) when the file already holds exactly this."""
    path = Path(path)
    data = text.encode("utf-8")
    try:
        if path.read_bytes() == data:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    for attempt in range(attempts):
        try:
            os.replace(tmp, path)
            return True
        except PermissionError:               # Windows: a reader has the old file open
            if attempt == attempts - 1:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05 * (attempt + 1))
    return True


@dataclass
class Report:
    """What one build did."""

    generation: int = 0
    date: str = ""
    files: int = 0
    written: int = 0
    chars: int = 0
    index_chars: int = 0
    changes: int = 0
    seconds: dict[str, float] = field(default_factory=dict)

    @property
    def tokens(self) -> int:
        return tokens(self.chars)

    def line(self) -> str:
        took = ", ".join(f"{k} {v:.1f}s" for k, v in self.seconds.items())
        return (f"build {self.generation} ({self.date}): {self.files} files, {self.written} rewritten, "
                f"{self.chars:,} chars (~{self.tokens:,} tokens), index {self.index_chars:,} chars "
                f"(~{tokens(self.index_chars):,} tokens), {self.changes} changes; {took}")


class WorldFile:
    """The tree in ``out_dir`` for country ``me`` playing against ``player`` (a person).

    ``refresh()`` reads what is new (the log every time, the save when the game wrote one) and
    rewrites the files that changed. ``text()`` is the index for the prompt, ``lookup`` answers
    the model's looks, ``mark_read()`` moves the "since you last looked" line."""

    def __init__(self, out_dir: Path, me: str, player: str, *, save_dir: Path | None = None,
                 log_path: Path | None = None, game_dir: Path | None = None, index=None, layer=None,
                 run_dir: Path | None = None, fallback=None, reader: str = "llm"):
        self.out = Path(out_dir)
        self.me, self.player = me.upper(), player.upper()
        self.save_dir = Path(save_dir) if save_dir else None
        self.log_path = Path(log_path) if log_path else None
        self.game_dir = Path(game_dir) if game_dir else None
        self.index, self._layer = index, layer
        self.run_dir = run_dir
        #: The existing ``lookup(view, id)`` (WorldWatch.query): every view this class has no file for.
        self.fallback = fallback
        self.reader = reader
        self.error: str | None = None
        self.last: Report | None = None
        self._adapter = None
        self._observer = None
        self._names: dict[str, str] | None = None
        self._save_key: tuple | None = None
        self._public = None
        self._ledger: dict = {}
        self._texts: dict[str, str] = {}
        self._last: tuple | None = None
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._state = self._load_state()

    # -- reading ---------------------------------------------------------------------------

    def _load_state(self) -> dict:
        try:
            data = json.loads((self.out / STATE_FILE).read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("me") == self.me:
                return data
        except (OSError, ValueError):
            pass
        return self._fresh_state()

    def _rewound(self, src: Sources) -> bool:
        """The log or the save is dated before what the last build read from the same source."""
        state = self._state
        return any(now and state.get(key) and now < state[key]
                   for now, key in ((src.log_date, "log_date"), (src.save_date, "save_date")))

    def _fresh_state(self) -> dict:
        return {"me": self.me, "generation": 0, "serial": 0, "facts": {}, "changes": [],
                "events": [], "cursors": {}, "hashes": {}}

    @property
    def layer(self):
        if self._layer is None and self.index is not None and getattr(self.index, "playset", None):
            from .mapdata import MapLayer

            try:
                self._layer = MapLayer.load(self.index.playset)
            except Exception:  # noqa: BLE001 - without map files the picture has no borders
                self._layer = False
        return self._layer or None

    def _live(self):
        if self.log_path is None:
            return None
        if self._adapter is None:
            from .adapters.logtail import LogTailAdapter

            self._adapter = LogTailAdapter(self.log_path, country=self.me)
        try:
            return self._adapter.read_state()
        except (OSError, RuntimeError):
            return None

    def read(self, seconds: dict[str, float] | None = None) -> Sources:
        """Load what a build needs: the log from where the last read stopped, and the newest
        save when it is one this object has not read."""
        seconds = seconds if seconds is not None else {}
        started = time.time()
        if self._names is None:
            from . import world_public as WP

            self._names = WP.country_names(self.game_dir)
        src = Sources(self.me, self.player, names=self._names, index=self.index)
        src.state = self._live()
        seconds["log"] = time.time() - started
        if self.save_dir is None:
            return src
        from . import world as W
        from . import world_public as WP

        started = time.time()
        src.layer = self.layer
        if self._observer is None:
            self._observer = W.WorldObserver(self.me, self.save_dir, index=self.index, layer=src.layer,
                                             others=(self.player,), run_dir=self.run_dir)
        observer = self._observer
        blank = src.blank_state()
        try:
            src.pic = observer.picture(blank)
            if src.pic is not None:
                src.observer = observer
                src.brief = observer.brief_lines(blank)
                src.save_events = observer.event_lines(blank)
        except Exception as exc:  # noqa: BLE001 - the public half and the log stand on their own
            src.notes.append(f"own picture: {type(exc).__name__}: {exc}")
        if observer.error:
            src.notes.append(f"save: {observer.error}")
        seconds["own save"] = time.time() - started
        started = time.time()
        # The public half is read from the save the observer accepted, and only in the version
        # it read: the game overwrites autosave.hoi4 in place, and the observer refuses a save
        # dated more than world.LOG_LAG_DAYS after the last log line, so the file on disk can be
        # newer than the picture.
        world = observer.world
        path = getattr(world, "path", None)
        held = getattr(observer, "_key", None)
        if path is not None:
            try:
                stat = Path(path).stat()
                key = (str(path), stat.st_mtime, stat.st_size)
                if key != self._save_key and (held is None or held[1] == stat.st_mtime):
                    self._public = WP.read(Path(path))
                    order = list(getattr(getattr(world, "full", None), "order", []) or [])
                    try:
                        self._ledger = read_ledger(Path(path), self.me, order) if order else {}
                    except Exception as exc:  # noqa: BLE001 - without a ledger others read unknown
                        self._ledger = {}
                        src.notes.append(f"intel ledger: {type(exc).__name__}: {exc}")
                    self._save_key = key
            except Exception as exc:  # noqa: BLE001
                src.notes.append(f"public world: {type(exc).__name__}: {exc}")
        src.public, src.ledger = self._public, self._ledger
        seconds["public save"] = time.time() - started
        return src

    # -- building --------------------------------------------------------------------------

    def refresh(self) -> Report:
        """Read, build, write. Safe to call from one thread at a time (``start`` does)."""
        seconds: dict[str, float] = {}
        src = self.read(seconds)
        return self.build(src, seconds)

    def build(self, src: Sources, seconds: dict[str, float] | None = None) -> Report:
        seconds = seconds if seconds is not None else {}
        started = time.time()
        built = sections(src)
        seconds["render"] = time.time() - started
        started = time.time()
        with self._lock:
            if self._rewound(src):
                # Time went backwards: another campaign of the same pair (the tree is kept per
                # country and person) or a reload of an earlier save. Its facts and change log
                # are not this game's: start again rather than diff against them.
                self._state = self._fresh_state()
            state = self._state
            first = state["generation"] == 0
            texts = {sec.path: sec.text() for sec in built}
            hashes = {path: _hash(text) for path, text in texts.items()}
            previous = state.get("hashes") or {}
            idle = not first and hashes == {k: v for k, v in previous.items() if k != CHANGES}
            entries: list[dict] = []
            written = 0
            if not idle:
                state["generation"] += 1
                entries = self._changes(src, built, first)
            texts[CHANGES] = self._changes_text(src)
            hashes[CHANGES] = _hash(texts[CHANGES])
            for path, text in texts.items():
                # A file whose text is what the last build wrote is left alone, so a file's
                # modification time is the last time its content changed.
                if hashes[path] != previous.get(path) or not (self.out / path).exists():
                    written += write_atomic(self.out / path, text)
            folder = self.out / "countries"
            for old in folder.glob("*.md") if folder.is_dir() else []:
                if f"countries/{old.name}" not in texts:
                    old.unlink(missing_ok=True)
            state["hashes"] = hashes
            state["date"] = src.date
            # Each source's own date, so a rewind is told from a log that has no line yet.
            state["log_date"] = src.log_date or state.get("log_date", "")
            state["save_date"] = src.save_date or state.get("save_date", "")
            self._last = (src, built)
            self._texts = texts
            # The index last: it only ever names files that are complete on disk.
            written += self._write_index()
            if written:
                write_atomic(self.out / STATE_FILE, json.dumps(state, ensure_ascii=False))
            generation = state["generation"]
        seconds["write"] = time.time() - started
        chars = sum(len(text) for text in self._texts.values())
        self.last = Report(generation, src.date, len(self._texts), written, chars,
                           len(self._texts[INDEX]), len(entries),
                           {k: round(v, 2) for k, v in seconds.items()})
        self.error = "; ".join(src.notes) or None
        return self.last

    def _write_index(self) -> int:
        src, built = self._last
        text = self._index(src, built, self._texts, self._state["hashes"])
        self._texts[INDEX] = text
        return int(write_atomic(self.out / INDEX, text))

    def _changes(self, src: Sources, built: list[Section], first: bool) -> list[dict]:
        """Diff every section's facts against the last build and log the events that are new."""
        state = self._state
        found: list[tuple[str, str, str, str, str]] = []       # day, source, path, kind, text
        for sec in built:
            if not sec.ok:
                continue                    # its source is missing: keep what was known
            before = state["facts"].get(sec.path)
            if before is None:
                state["facts"][sec.path] = dict(sec.facts)      # the first reading is the baseline
                continue
            changed, kept = diff_facts(before, sec.facts, sec.tol)
            state["facts"][sec.path] = kept
            day = src.log_date if sec.source == "log" else src.save_date or src.date
            source = "log" if sec.source == "log" else "save"
            if len(changed) > FOLD_OVER:
                changed = changed[:FOLD_OVER] + [f"(+{len(changed) - FOLD_OVER} more changes in {sec.path})"]
            found += [(day, source, sec.path, "fact", text) for text in changed]
        seen = set(state["events"])
        for day, kind, sev, text in _events(src):
            key = f"{day}|{kind}|{text}"
            if key in seen:
                continue
            seen.add(key)
            state["events"].append(key)
            if not first:
                found.append((day, "log", EVENTS, kind, ("! " if sev == "critical" else "")
                              + _event_line(kind, text)))
        entries = []
        for day, source, path, kind, text in sorted(found, key=lambda f: f[0]):
            state["serial"] += 1
            entries.append({"n": state["serial"], "build": state["generation"], "date": day,
                            "src": source, "path": path, "kind": kind, "text": text})
        state["events"] = state["events"][-5000:]
        state["changes"] = (state["changes"] + entries)[-CHANGES_KEPT:]
        return entries

    def _changes_text(self, src: Sources) -> str:
        lines = ["# Changes", f"source: build (facts compared between builds; events from the log) | "
                 f"as of {src.date or 'unknown'} | file: {CHANGES}", "",
                 "Newest first. Each line: [source] file: what changed. 'new' and 'ended' are things "
                 "that began or stopped existing; 'a -> b' is a reading that moved. A save fact is "
                 "dated by its save, so it can be up to a month late; a log fact is dated by its day.", ""]
        last = None
        for entry in reversed(self._state["changes"]):
            head = f"## {entry['date'] or 'undated'} (build {entry['build']})"
            if head != last:
                lines.append(head)
                last = head
            lines.append(f"- [{entry['src']}] {entry['path']}: {entry['text']}")
        if not self._state["changes"]:
            lines.append("(nothing has changed since the first build)")
        return "\n".join(lines) + "\n"

    def _index(self, src: Sources, built: list[Section], texts: dict[str, str],
               hashes: dict[str, str]) -> str:
        state = self._state
        cursor = state["cursors"].get(self.reader) or {}
        me, player = src.name(self.me), src.name(self.player)
        age = days_between(src.save_date, src.log_date) if src.save_date and src.log_date else None
        lines = [f"# World file: you play {me}; a person plays {player}",
                 f"build {state['generation']} | game date {src.date or 'unknown'}"]
        fresh = []
        if src.log_date:
            fresh.append(f"LOG sections are live to {src.log_date} (game.log, the mod writes daily or "
                         "weekly)")
        else:
            fresh.append("no live log lines yet")
        if src.save_date:
            fresh.append(f"SAVE sections are the autosave of {src.save_date}"
                         + (f", {age} days old" if age is not None and age >= 0 else "")
                         + (f", {-age} days newer than the last log line" if age is not None and age < 0
                            else "")
                         + " (the game saves on the 1st of each month)")
        else:
            fresh.append("no save read yet")
        lines.append("Freshness: " + "; ".join(fresh) + ". Where they disagree, the newer of the two is "
                     "right. Foreign armies, factories and stockpiles are what your intel shows (ranges or "
                     "unknown), never the true numbers.")
        now = next((s for s in built if s.path == "you/now.md"), None)
        if now is not None and now.ok:
            lines += ["", f"## Now (log {src.log_date})"] + [ln for ln in now.lines[1:8] if ln.strip()]
        found = alerts(src)
        if found or src.notes:
            lines += ["", "## Alerts"] + [f"- {a}" for a in found[:12]]
            lines += [f"- (reader problem) {note}" for note in src.notes[:4]]
        since = cursor.get("n", 0)
        new = [e for e in state["changes"] if e["n"] > since]
        lines += ["", "## Changed since you last looked"
                  + (f" (build {cursor['build']}, game date {cursor.get('date') or '?'})" if cursor else "")]
        if not cursor and not new:
            lines.append("- first look: nothing to compare with yet")
        elif not new:
            lines.append("- nothing")
        else:
            ranked, taken = [], {}
            for entry in sorted(new, key=lambda e: (_weight(e), -e["n"])):
                room = INDEX_PER_FILE * (3 if entry["path"] == EVENTS else 1)
                if taken.get(entry["path"], 0) < room and len(ranked) < INDEX_CHANGES:
                    taken[entry["path"]] = taken.get(entry["path"], 0) + 1
                    ranked.append(entry)
            for entry in sorted(ranked, key=lambda e: -e["n"]):
                text = entry["text"] if len(entry["text"]) < 260 else entry["text"][:257] + "..."
                where = "" if entry["path"] == EVENTS else f" ({entry['path']})"
                lines.append(f"- {entry['date']} [{entry['src']}] {text}{where}")
            if len(new) > len(ranked):
                lines.append(f"- (+{len(new) - len(ranked)} more in {CHANGES})")
        seen_hashes = cursor.get("hashes") or {}
        lines += ["", "## Files (open one with look view=file id=<path>; * = changed since you last looked)",
                  "path | what is in it | source, as of | ~tokens"]
        for sec in built:
            if sec.path.startswith("countries/"):
                continue
            mark = "*" if seen_hashes and seen_hashes.get(sec.path) != hashes.get(sec.path) else ""
            lines.append(f"{sec.path}{mark} | {sec.what} | {sec.source} {sec.asof or 'not yet'} | "
                         f"{tokens(len(texts[sec.path])):,}")
        lines.append(f"{CHANGES} | every change between builds, newest first | build | "
                     f"{tokens(len(texts[CHANGES])):,}")
        pages = [s for s in built if s.path.startswith("countries/")]
        if pages:
            total = sum(len(texts[s.path]) for s in pages)
            lines += ["", f"## Countries ({len(pages)} pages, countries/<TAG>.md, ~{tokens(total):,} tokens "
                      "in all; every country is one line in world/countries.md)"]
            by_tag = {s.path[len("countries/"):-3]: s for s in pages}
            watched = [t for t in src.watched() if t in by_tag]
            for tag in watched[:24]:
                sec = by_tag[tag]
                mark = "*" if seen_hashes and seen_hashes.get(sec.path) != hashes.get(sec.path) else ""
                note = " (the person)" if tag == self.player else ""
                lines.append(f"- {tag}{mark} {src.plain(tag)}{note}: {sec.what}")
            rest = [t for t in by_tag if t not in watched[:24] and t != self.me]
            if rest:
                lines.append("- others: " + " ".join(rest))
        lines += ["", "## How to look",
                  'Answer {"look": [{"view": "file", "id": "you/economy.md"}]} to open a file (a long '
                  'file comes in pages: id "you/army.md#2"); {"view": "file", "id": "GER"} opens a '
                  'country page; {"view": "find", "id": "Sudetenland"} searches every file for a word '
                  'and returns the lines; {"view": "changes"} is the change log. The older views '
                  "(divisions, odds, state id=..., public id=TAG, ...) still answer from the save."]
        text = "\n".join(lines) + "\n"
        if len(text) > INDEX_CHARS:
            text = text[:INDEX_CHARS].rsplit("\n", 1)[0] + f"\n(index cut at {INDEX_CHARS:,} characters)\n"
        return text

    # -- reading it back -------------------------------------------------------------------

    def text(self) -> str | None:
        """The index, for the prompt; None before the first build."""
        with self._lock:
            return self._texts.get(INDEX) or self._disk(INDEX)

    def _disk(self, path: str) -> str | None:
        try:
            return (self.out / path).read_text(encoding="utf-8")
        except OSError:
            return None

    def mark_read(self) -> None:
        """The model has been given the index: "changed since you last looked" starts again from
        here, and the index is rewritten to say so. Call it after the model call that carried it."""
        with self._lock:
            state = self._state
            state["cursors"][self.reader] = {"n": state["serial"], "build": state["generation"],
                                             "date": state.get("date", ""),
                                             "hashes": dict(state.get("hashes") or {})}
            if self._last is not None:
                self._write_index()
            if self.out.is_dir():
                write_atomic(self.out / STATE_FILE, json.dumps(state, ensure_ascii=False))

    def paths(self) -> list[str]:
        with self._lock:
            if self._texts:
                return sorted(self._texts)
        return sorted(str(p.relative_to(self.out)).replace("\\", "/") for p in self.out.rglob("*.md"))

    def _resolve(self, ident: str) -> str | None:
        paths = self.paths()
        want = ident.strip().replace("\\", "/")
        low = want.lower()
        for candidate in (want, want + ".md", f"countries/{want.upper()}.md"):
            if candidate in paths:
                return candidate
        for path in paths:
            if path.lower().rsplit("/", 1)[-1] in (low, low + ".md"):
                return path
        for tag, name in (self._names or {}).items():
            if name.lower() == low and f"countries/{tag}.md" in paths:
                return f"countries/{tag}.md"
        return None

    def file(self, ident: str | None) -> dict:
        ident, _, page = (ident or INDEX).partition("#")
        path = self._resolve(ident)
        if path is None:
            return {"error": f"no file {ident!r}", "files": [p for p in self.paths()
                                                           if not p.startswith("countries/")]}
        with self._lock:
            text = self._texts.get(path) or self._disk(path) or ""
        pages = paginate(text)
        try:
            number = max(1, min(len(pages), int(page or 1)))
        except ValueError:
            number = 1
        out = {"view": "file", "id": path, "text": pages[number - 1]}
        if len(pages) > 1:
            out["page"] = f"{number} of {len(pages)}"
            if number < len(pages):
                out["next"] = f"{path}#{number + 1}"
        return out

    def find(self, needle: str | None, limit: int = 40) -> dict:
        needle = (needle or "").strip().lower()
        if len(needle) < 2:
            return {"error": "find needs id=<a word or phrase of two letters or more>"}
        hits, total = [], 0
        for path in self.paths():
            if path == CHANGES:
                continue
            with self._lock:
                text = self._texts.get(path) or self._disk(path) or ""
            for number, line in enumerate(text.splitlines(), 1):
                if needle in line.lower():
                    total += 1
                    if len(hits) < limit:
                        hits.append(f"{path}:{number}: {line.strip()[:300]}")
        return {"view": "find", "id": needle, "matches": total, "lines": hits}

    def lookup(self, view: str, ident: str | None) -> dict:
        """``lookup(view, id)`` as ``baked.ask_looking`` calls it."""
        view = (view or "").lower()
        if view in ("file", "section", "page"):
            return self.file(ident)
        if view == "index":
            return self.file(INDEX)
        if view == "changes":
            return self.file(CHANGES + (f"#{ident}" if ident and str(ident).isdigit() else ""))
        if view == "events":
            return self.file(EVENTS)
        if view == "find":
            return self.find(ident)
        if self.fallback is not None:
            return self.fallback(view, ident)
        return {"error": f"unknown view {view!r}: file, find, changes, events, index"}

    # -- keeping it current ----------------------------------------------------------------

    def start(self, poll_seconds: float = 20.0) -> WorldFile:
        threading.Thread(target=self._run, args=(poll_seconds,), name="world-file", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _run(self, poll_seconds: float) -> None:
        while not self._stop.is_set():
            try:
                self.refresh()
            except Exception as exc:  # noqa: BLE001 - the builder must never take the chat down
                self.error = f"{type(exc).__name__}: {exc}"
            self._stop.wait(poll_seconds)


def paginate(text: str, size: int = PAGE_CHARS) -> list[str]:
    """``text`` cut into pages of at most ``size`` characters, at line ends."""
    pages, page, used = [], [], 0
    for line in text.splitlines():
        if used + len(line) + 1 > size and page:
            pages.append("\n".join(page))
            page, used = [], 0
        page.append(line[:size])
        used += len(line) + 1
    if page or not pages:
        pages.append("\n".join(page))
    return pages


# --- command line -------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    """``python -m hoi4_harness.world_file --tag SOV --player GER --out runs/x/world``"""
    import argparse

    parser = argparse.ArgumentParser(description="Write the world file for an LLM country.")
    parser.add_argument("--tag", required=True, help="the LLM's country")
    parser.add_argument("--player", required=True, help="the person's country")
    parser.add_argument("--out", required=True, help="folder to write the files into")
    parser.add_argument("--save-dir", help="the game's save folder (default: the user folder's)")
    parser.add_argument("--log", help="game.log (default: the user folder's)")
    parser.add_argument("--game-dir", help="the game's install folder, for names and the map")
    parser.add_argument("--watch", type=float, default=0, help="keep it current, polling every N seconds")
    args = parser.parse_args(argv)
    from . import paths

    user = paths.find_game_dir()
    save_dir = Path(args.save_dir) if args.save_dir else (user / "save games" if user else None)
    log_path = Path(args.log) if args.log else (user / "logs" / "game.log" if user else None)
    index = None
    started = time.time()
    if args.game_dir:
        from .config import HarnessConfig

        index = HarnessConfig(game_dir=Path(args.game_dir), country=args.tag.upper()).build_index()
    world = WorldFile(Path(args.out), args.tag, args.player, save_dir=save_dir, log_path=log_path,
                      game_dir=Path(args.game_dir) if args.game_dir else None, index=index)
    print(f"playset index: {time.time() - started:.1f}s", flush=True)
    print(world.refresh().line(), flush=True)
    if world.error:
        print(f"notes: {world.error}", flush=True)
    while args.watch:
        try:
            time.sleep(args.watch)
            report = world.refresh()
            if report.written:
                print(report.line(), flush=True)
        except KeyboardInterrupt:
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
