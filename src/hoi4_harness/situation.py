"""What the model knows about its country before a game: a brief, or a situation read from the files.

A person may give a brief (``play-ai --brief``, ``baked --brief``): plain text or markdown about the
country and the mod situation. It is kept in the country's run folder as ``brief.md``; the model
reads it before it sets its goals and keeps it in its standing context.

Without one, ``situation_text`` builds a compact section from what a human sees at the start, all
read from the playset's files so a mod's country reads the same way as vanilla's:

* the bookmark's text for the country (the country-select screen) and its featured focuses;
* the ruling party, the parties' popularity and the ideology descriptions (history file,
  common/ideologies, localisation);
* the country leader and the national spirits it starts with, with their descriptions;
* events written for the country that can fire on their own (event files);
* for a mod (#575): the mods loaded and the bookmark's own name and description, the start date
  taken from the playset's default bookmark when the playset has none on the asked date, the
  intro events fired at game start (``on_startup`` and the history file), the country's name
  under its ruling ideology, its decision categories, scripted GUIs and balance of power bars,
  and the game rules the mods add.

Every read is guarded (one that fails leaves the rest) and the section is cut to
``SITUATION_MAX`` characters. The world (wars, factions, neighbours) is the start save's,
which the plan prompt carries beside this; the focus tree is focus_tree's. Each line says
where it came from, and what is inferred is marked so. Nothing here touches the game.
"""

from __future__ import annotations

import re
from pathlib import Path

#: ``<run_dir>/brief.md``: the person's brief for this country.
BRIEF_FILE = "brief.md"
#: A brief is kept whole up to this many characters, then cut.
BRIEF_MAX = 20000
#: Each description is cut to this many characters.
DESC_CHARS = 600
#: Events listed at most.
EVENTS_SHOWN = 12
#: Intro events (fired at game start) listed at most.
INTRO_SHOWN = 10
#: Decision categories and scripted GUIs listed at most.
CATEGORIES_SHOWN = 10
GUIS_SHOWN = 6
#: Game rules named at most.
RULES_SHOWN = 8
#: The whole section is cut to this many characters (each line keeps its label).
SITUATION_MAX = 14000


def read_brief(run_dir: Path | None) -> str | None:
    """The brief kept in ``run_dir`` (None without one)."""
    if run_dir is None:
        return None
    path = Path(run_dir) / BRIEF_FILE
    try:
        text = path.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return None
    return text[:BRIEF_MAX] or None


def keep_brief(run_dir: Path, source: str) -> str:
    """Copy the brief at ``source`` (a path; ``@path`` works too) into ``run_dir``; its text."""
    path = Path(source[1:] if source.startswith("@") else source)
    text = path.read_text(encoding="utf-8-sig")
    Path(run_dir).mkdir(parents=True, exist_ok=True)
    (Path(run_dir) / BRIEF_FILE).write_text(text, encoding="utf-8")
    return text


def brief_block(text: str | None) -> str:
    """The brief as the prompts show it ('' without one)."""
    if not text or not text.strip():
        return ""
    return ("A brief about your country and the game's setup, written before the game by the "
            "person who set it up:\n" + text.strip()[:BRIEF_MAX])


# --- reading the files ------------------------------------------------------------------------


def _loc(index) -> dict[str, str]:
    from .pathchoice import _all_localisation

    try:
        return _all_localisation(index)
    except Exception:  # noqa: BLE001 - no localisation: the ids stand
        return {}


def _say(loc: dict[str, str], key, limit: int = DESC_CHARS) -> str:
    from .event_steer import _clean

    text = _clean(loc.get(str(key), "")) if key else ""
    if len(text) > limit:
        text = text[:limit - 4].rsplit(" ", 1)[0] + " ..."
    return text


def _parse(path: Path) -> dict:
    from .adapters.savegame import parse_clausewitz
    from .identifiers import _uncommented

    try:
        parsed = parse_clausewitz(_uncommented(path))
    except Exception:  # noqa: BLE001 - one unreadable file must not hide the rest
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _date_key(text) -> tuple[int, int, int] | None:
    parts = str(text).strip('"').split(".")
    try:
        return int(parts[0]), int(parts[1]), int(parts[2])
    except (IndexError, ValueError):
        return None


def bookmark_entry(index, tag: str, start: tuple[int, int, int]) -> tuple[dict | None, int]:
    """``(entry, versions)``: the bookmark's block for ``tag`` on the ``start`` date, and how many
    versions of it the files have (DLC variants). With the DLC set known the version whose
    ``required_dlc`` is met wins; otherwise the first."""
    from .identifiers import _as_list

    found: list[dict] = []
    for path in index.playset.layered("common/bookmarks"):
        for books in _as_list(_parse(path).get("bookmarks")):
            if not isinstance(books, dict):
                continue
            for book in _as_list(books.get("bookmark")):
                if not isinstance(book, dict) or _date_key(book.get("date")) != start:
                    continue
                found += [e for e in _as_list(book.get(tag)) if isinstance(e, dict)]
    if not found:
        return None, 0
    dlcs = getattr(index.playset, "dlcs", None)
    if dlcs is not None:
        have = {str(d).strip('"').lower() for d in dlcs}
        for entry in found:
            need = [str(d).strip('"').lower() for d in _as_list(entry.get("required_dlc"))
                    for d in (d if isinstance(d, list) else [d]) if isinstance(d, str)]
            if all(n in have for n in need):
                return entry, len(found)
    return found[0], len(found)


def bookmarks(index) -> list[dict]:
    """Every bookmark of the playset (common/bookmarks), in file order."""
    from .identifiers import _as_list

    out: list[dict] = []
    for path in index.playset.layered("common/bookmarks"):
        for books in _as_list(_parse(path).get("bookmarks")):
            if isinstance(books, dict):
                out += [b for b in _as_list(books.get("bookmark")) if isinstance(b, dict)]
    return out


def start_bookmark(index, start: str | None = "1936") -> tuple[tuple[int, int, int], dict | None, str]:
    """``(date, bookmark, note)`` for the ``start`` the run was given. ``start`` is a key of
    ``baked.START_DATES`` or a year. When the playset has no bookmark on that date (a total
    conversion starting in 1962 or 2275), the playset's own default bookmark (``default = yes``,
    else the earliest) stands for the start, and ``note`` says so; otherwise ``note`` is ''."""
    from .baked import START_DATES

    key = str(start or "1936")
    when = START_DATES.get(key, START_DATES["1936"])
    try:
        books = [(d, b) for b in bookmarks(index) if (d := _date_key(b.get("date"))) is not None]
    except Exception:  # noqa: BLE001 - no bookmarks read: the asked date stands
        books = []
    asked = _date_text(when)
    if key not in START_DATES and re.fullmatch(r"\d{3,4}", key):
        in_year = sorted((d, n) for n, (d, _b) in enumerate(books) if d[0] == int(key))
        when, asked = (in_year[0][0], _date_text(in_year[0][0])) if in_year else (None, f"in {key}")
    on_date = [b for d, b in books if d == when]
    if when is not None and (on_date or not books):
        return when, (on_date[0] if on_date else None), ""
    if not books:
        return START_DATES["1936"], None, f"inferred: the playset has no bookmark {asked}, so 1936.1.1 stands"
    default = [(d, b) for d, b in books if str(b.get("default") or "").strip('"') == "yes"]
    date, book = default[0] if default else min(books, key=lambda db: db[0])
    how = "the bookmark marked default" if default else "the earliest bookmark"
    on = asked if asked.startswith("in ") else f"on {asked}"
    return date, book, (f"inferred: the playset has no bookmark {on}, so the start "
                        f"is {how}, {_date_text(date)}")


def _date_text(date: tuple[int, int, int]) -> str:
    return f"{date[0]}.{date[1]}.{date[2]}"


def history(index, tag: str, start: tuple[int, int, int]) -> dict:
    """The history file's start: ``ruling``, ``popularities``, ``ideas``, ``characters`` and the
    focuses already ``completed``, with the dated blocks up to ``start`` applied in order."""
    from .identifiers import _as_list

    out: dict = {"ruling": None, "popularities": {}, "ideas": [], "characters": [], "completed": [],
                 "promoted": []}
    paths = [p for p in index.playset.layered("history/countries")
             if p.name.upper().startswith(tag.upper() + " ") or p.stem.upper() == tag.upper()]
    if not paths:
        return out
    parsed = _parse(paths[-1])

    def apply(block: dict) -> None:
        for politics in _as_list(block.get("set_politics")):
            if isinstance(politics, dict) and politics.get("ruling_party"):
                out["ruling"] = str(politics["ruling_party"]).strip('"')
        for pops in _as_list(block.get("set_popularities")):
            if isinstance(pops, dict):
                out["popularities"] = {k: v for k, v in pops.items() if k != "_items"}
        for ideas in _as_list(block.get("add_ideas")):
            items = (ideas.get("_items", []) + [k for k in ideas if k != "_items"]
                     if isinstance(ideas, dict) else [ideas])
            out["ideas"] += [str(i) for i in items if isinstance(i, str)
                             and str(i) not in out["ideas"]]
        for ideas in _as_list(block.get("remove_ideas")):
            items = ideas.get("_items", []) if isinstance(ideas, dict) else [ideas]
            out["ideas"] = [i for i in out["ideas"] if i not in items]
        out["characters"] += [str(c) for c in _as_list(block.get("recruit_character"))
                              if isinstance(c, str)]
        out["promoted"] += [str(c) for c in _as_list(block.get("promote_character"))
                            if isinstance(c, str)]
        out["completed"] += [str(f) for f in _as_list(block.get("complete_national_focus"))
                             if isinstance(f, str) and str(f) not in out["completed"]]

    apply(parsed)
    dated = sorted((((key, n), block) for k, value in parsed.items()
                    if (key := _date_key(k)) is not None and key <= start
                    for n, block in enumerate(_as_list(value)) if isinstance(block, dict)),
                   key=lambda item: item[0])     # never the blocks: "1936.1.1" and "1936.01.01"
    for _key, block in dated:
        apply(block)
    return out


def start_completed(index, tag: str, start: str | None = "1936") -> list[str]:
    """The focuses the history file completes by the ``start`` bookmark (1939: 27 for GER)."""
    try:
        return history(index, tag.upper(), start_bookmark(index, start)[0])["completed"]
    except Exception:  # noqa: BLE001 - none known
        return []


def ideologies(index) -> dict[str, str]:
    """``sub-ideology -> ideology`` from common/ideologies."""
    from .identifiers import _as_list

    out: dict[str, str] = {}
    for path in index.playset.layered("common/ideologies"):
        for block in _as_list(_parse(path).get("ideologies")):
            if not isinstance(block, dict):
                continue
            for ideology, body in block.items():
                types = body.get("types") if isinstance(body, dict) else None
                if isinstance(types, dict):
                    out.update({sub: ideology for sub in types if sub != "_items"})
    return out


def leader(index, characters: list[str], ruling: str | None, subs: dict[str, str],
           promoted: list[str] = ()) -> dict | None:
    """Who leads ``ruling`` at the start: a promoted character first, else the first recruited
    one (in the history file's order, as the game takes them) with a country-leader role of
    that ideology. ``{"id", "name", "ideology", "desc_key"}``."""
    from .identifiers import _as_list

    wanted = set(characters) | set(promoted)
    roles: dict[str, list[dict]] = {}
    for path in index.playset.layered("common/characters"):
        for block in _as_list(_parse(path).get("characters")):
            if not isinstance(block, dict):
                continue
            for cid, body in block.items():
                if cid not in wanted or not isinstance(body, dict):
                    continue
                roles[cid] = [{"id": cid, "name": str(body.get("name") or cid).strip('"'),
                               "ideology": str(role.get("ideology") or ""),
                               "desc_key": str(role.get("desc") or "").strip('"')}
                              for role in _as_list(body.get("country_leader"))
                              if isinstance(role, dict)]
    for cid in [*promoted, *characters]:
        for role in roles.get(cid, []):
            if ruling and subs.get(role["ideology"]) == ruling:
                return role
    return None


def _events(index, tag: str, loc: dict[str, str]) -> list[str]:
    from .event_steer import catalog_for

    own = re.compile(rf"(?<![A-Za-z0-9_])(?:original_)?tag\s*=\s*{re.escape(tag)}(?![A-Za-z0-9_])")
    try:
        events = [e for e in catalog_for(index).values()
                  if not e.triggered_only and not e.hidden and own.search(e.trigger or "")]
    except Exception:  # noqa: BLE001 - no events: the section says so
        return []
    out = []
    for event in sorted(events, key=lambda e: e.id)[:EVENTS_SHOWN]:
        title = _say(loc, event.title, 120) or event.id
        text = _say(loc, event.desc, 200)
        out.append(f"{event.id} '{title}'" + (f": {text}" if text else ""))
    return out


# --- what a mod adds (#575) ----------------------------------------------------------------------

#: Effect scopes over countries: their ``limit`` picks which countries the block reaches.
_COUNTRY_SCOPES = {"every_country", "random_country", "every_other_country", "random_other_country",
                   "all_country", "any_country"}
#: Blocks whose ``limit`` is a condition on the scope they are in.
_CONDITIONS = {"if", "else_if", "ELSE_IF"}
#: Blocks that run under the opposite of an earlier condition.
_ELSE = {"else", "ELSE"}
#: Scopes that leave the country (states, characters, units): events there are not the tag's.
_OTHER_SCOPES = re.compile(r"^(?:\d+|every_\w+|random_\w+|all_\w+|any_\w+|capital_scope|owner|controller)$")


def _script(path: Path) -> list:
    from .modcontext import script as S

    try:
        return S.parse(path.read_text(encoding="utf-8-sig", errors="replace"))
    except Exception:  # noqa: BLE001 - one unreadable file must not hide the rest
        return []


def _names_tag(nodes, tag: str) -> bool:
    """A tag test outside any NOT names ``tag``."""
    for key, _op, value in nodes:
        if key in ("tag", "original_tag") and value == tag:
            return True
        # only logic blocks: a tag test inside a scope trigger (any_neighbor_country) is about
        # another country
        if key in ("OR", "AND", "hidden_trigger") and isinstance(value, list) and _names_tag(value, tag):
            return True
    return False


def _reach(limit, tag: str, dlcs) -> str:
    """``out`` (the limit rules ``tag`` out), ``named`` (a tag test names it), ``all`` (no
    condition) or ``cond`` (a condition the files cannot settle)."""
    from .modcontext import script as S

    if not limit:
        return "all"
    verdict = S.tag_truth(limit, tag, dlcs)
    if verdict is False:
        return "out"
    if _names_tag(limit, tag):
        return "named"
    return "all" if verdict is True else "cond"


def _event_id(value) -> str | None:
    from .modcontext import script as S

    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return S.text(value, "id")
    return None


def _delay(value) -> float:
    """The days an event call waits (``days``, ``hours``), 0 when it fires at once."""
    from .modcontext import script as S

    if not isinstance(value, list):
        return 0.0
    return (S.number(S.text(value, "days")) or 0.0) + (S.number(S.text(value, "hours")) or 0.0) / 24


def _fired(nodes, tag: str, tags: set[str], dlcs, effects: dict, out: list, named: bool = False,
           cond: bool = False, depth: int = 0, seen: frozenset = frozenset(), away: bool = False) -> None:
    """Collect ``(kind, id, named, conditional, delay)`` for the events ``nodes`` fire that reach
    ``tag``: a news event always (every country sees it), a country event when the scope it runs
    in can be ``tag`` (``away``: another country's scope, or one ruled out) and either a tag scope
    or tag test names it or nothing conditions it. Scripted effects are followed a few levels
    down."""
    from .modcontext import script as S

    if depth > 6:
        return
    chain: list[str] = []           # the verdicts of the if / else_if chain before an else
    for key, _op, value in nodes:
        if key in ("news_event", "country_event"):
            ident = _event_id(value)
            if ident and (key == "news_event" or (not away and (named or not cond))):
                out.append((key, ident, named, cond, _delay(value)))
            continue
        if key == "events" and isinstance(value, list):     # an on_action's own event list
            if not away:
                out += [("country_event", e, named, cond, 0.0) for e in S.bare(value) if not cond or named]
            continue
        if isinstance(value, str):
            if value == "yes" and key in effects and key not in seen and depth < 4:
                _fired(effects[key], tag, tags, dlcs, effects, out, named, cond, depth + 1, seen | {key},
                       away)
            continue
        if not isinstance(value, list) or key is None:
            continue
        if key not in _CONDITIONS and key not in _ELSE:
            chain = []
        if key in tags:                                     # GER = { ... }
            _fired(value, tag, tags, dlcs, effects, out, named or key == tag, cond, depth + 1, seen,
                   key != tag)
            continue
        if key in ("random_list", "random"):                # a chance
            inner = [n for _k, _o, v in value if isinstance(v, list) for n in v] \
                if key == "random_list" else value
            _fired(inner, tag, tags, dlcs, effects, out, named, True, depth + 1, seen, away)
            continue
        if key in _COUNTRY_SCOPES or key in _CONDITIONS:
            reach = _reach(S.block(value, "limit"), tag, dlcs)
            if key == "if":
                chain = []
            if key in _CONDITIONS:
                chain.append(reach)
            inner = [n for n in value if n[0] != "limit"]
            picks_one = key.startswith("random_")           # one random country, maybe this one
            _fired(inner, tag, tags, dlcs, effects, out, named or reach == "named",
                   cond or reach == "cond" or picks_one, depth + 1, seen,
                   # a country scope picks countries anew; a condition stays where it is
                   reach == "out" or (away and key in _CONDITIONS))
            continue
        if key in _ELSE:
            # runs when every branch before it failed: certain for this country when each was
            # ruled out, impossible when one named it, a condition otherwise
            if chain and all(r == "out" for r in chain):
                _fired(value, tag, tags, dlcs, effects, out, named, cond, depth + 1, seen, away)
            else:
                _fired(value, tag, tags, dlcs, effects, out, named, True, depth + 1, seen,
                       away or any(r in ("named", "all") for r in chain))
            chain = []
            continue
        if _OTHER_SCOPES.match(key):
            _fired(value, tag, tags, dlcs, effects, out, named, True, depth + 1, seen, True)
            continue
        _fired(value, tag, tags, dlcs, effects, out, named, cond, depth + 1, seen, away)


def intro_events(index, tag: str, start: tuple[int, int, int]) -> list[tuple[str, str, str]]:
    """``(kind, id, where)`` for the events fired at game start that reach ``tag``: the
    ``on_startup`` actions of common/on_actions and the event calls in the country's history file
    (up to ``start``). The order is the files'; each id once."""
    from .modcontext import script as S

    tags = set(getattr(index, "tags", None) or ())
    dlcs = getattr(index.playset, "dlcs", None)
    try:
        effects = index.mod_context().scripted_effects()
    except Exception:  # noqa: BLE001 - scripted effects unread: calls to them are not followed
        effects = {}
    found: list[tuple[str, str, bool, bool, float, str]] = []
    for path in index.playset.layered("common/on_actions"):
        for block in S.blocks(_script(path), "on_actions"):
            for startup in S.blocks(block, "on_startup"):
                hits: list = []
                _fired(startup, tag, tags, dlcs, effects, hits)
                found += [(*h, "on_startup") for h in hits]
    paths = [p for p in index.playset.layered("history/countries")
             if p.name.upper().startswith(tag + " ") or p.stem.upper() == tag]
    if paths:
        nodes = _script(paths[-1])
        hits = []
        _fired([n for n in nodes if _date_key(n[0] or "") is None], tag, tags, dlcs, effects, hits, True)
        for key, _op, value in nodes:
            if (when := _date_key(key or "")) is not None and when <= start and isinstance(value, list):
                _fired(value, tag, tags, dlcs, effects, hits, True)
        found += [(*h, "history file") for h in hits]
    out, seen = [], set()
    for kind, ident, named, cond, delay, where in found:
        if ident in seen:
            continue
        seen.add(ident)
        later = (f", after {round(delay * 24)} hours" if 0 < delay < 1 else
                 f", after {round(delay)} day" + ("s" if round(delay) != 1 else "") if delay else "")
        how = (where + (", names the country" if named and kind == "country_event" else "")
               + later + (", under a condition" if cond else ""))
        out.append(((delay > 30, kind == "news_event", cond, delay), (kind, ident, how)))
    # what fires in the first month first: the country's own, then the news everyone sees, certain
    # before conditional; story beats scheduled for later (an election in 900 days) after them
    return [event for _key, event in sorted(out, key=lambda e: e[0])]


def _intro_lines(index, tag: str, start, loc: dict[str, str]) -> list[str]:
    from .event_steer import catalog_for

    events = intro_events(index, tag, start)
    if not events:
        return []
    catalog = catalog_for(index)
    shown = []
    for kind, ident, where in events:
        event = catalog.get(ident)
        title = _say(loc, event.title, 120) if event is not None and not event.hidden else ""
        if not title:           # hidden, or no title on any screen: plumbing, not story
            continue
        text = _say(loc, event.desc, 260)
        label = "news" if kind == "news_event" else "event"
        shown.append(f"{ident} ({label}, {where}) '{title}'" + (f": {text}" if text else ""))
    if not shown:
        return []
    more = f" (and {len(shown) - INTRO_SHOWN} more)" if len(shown) > INTRO_SHOWN else ""
    shown = shown[:INTRO_SHOWN]
    return ["Events fired at the game's start that reach this country (on_startup in "
            "common/on_actions and the history file; inferred from their scopes and tag tests)"
            + more + ": " + "; ".join(shown)]


def _mods_lines(index, book: dict | None, loc: dict[str, str]) -> list[str]:
    from .identifiers import _is_bridge

    mods = [m for m in index.playset.mods if not _is_bridge(m)]
    lines = ["Mods loaded, in load order (descriptor.mod): " + (
        "; ".join(m.name + (f" {m.version}" if m.version else "") for m in mods)
        if mods else "none, the base game")]
    if book is not None:
        name = _say(loc, str(book.get("name") or "").strip('"'), 120)
        desc = _say(loc, str(book.get("desc") or "").strip('"'), 700)
        if name or desc:
            lines.append("Bookmark (the start-date screen): " + (name or "?")
                         + (f": {desc}" if desc else ""))
    return lines


def _name_lines(index, tag: str, ruling: str | None, loc: dict[str, str]) -> list[str]:
    keys = ([f"{tag}_{ruling}", f"{tag}_{ruling}_DEF"] if ruling else []) + [tag, f"{tag}_DEF"]
    name = _say(loc, keys[0], 120) if ruling else ""
    if name:
        full = _say(loc, keys[1], 160)
        return [f"Country name under its ruling ideology (localisation {keys[0]}): {name}"
                + (f" ({full})" if full and full != name else "")]
    plain = _say(loc, tag, 120)
    return [f"Country name (localisation {tag}): {plain}"] if plain else []


def _category_lines(index, tag: str, loc: dict[str, str]) -> list[str]:
    ctx = index.mod_context()
    decisions = ctx.decision_for(tag)
    order: list[str] = []
    own: set[str] = set()
    for decision in decisions:
        if decision.category not in order:
            order.append(decision.category)
        if decision.category.startswith(tag + "_") or ctx.named_for(decision, tag):
            own.add(decision.category)
    if not order:
        return []
    picked = [c for c in order if c in own][:CATEGORIES_SHOWN]
    if len(picked) < 4:
        picked += [c for c in order if c not in own][:6 - len(picked)]
    shown = []
    for cid in picked:
        name = _say(loc, cid, 80)
        desc = _say(loc, cid + "_desc", 180)
        flag = "" if cid in own else ", open to many countries"
        shown.append(f"{name or cid} [{cid}{flag}]" + (f": {desc}" if desc else ""))
    rest = len(order) - len(picked)
    return [f"Decision categories {tag} can see (common/decisions; inferred from their tag tests, "
            f"the country's own first; {len(own)} of {len(order)} are written for it"
            + (f", {rest} more not listed" if rest > 0 else "") + "): " + "; ".join(shown)]


def _gui_lines(index, tag: str, loc: dict[str, str]) -> list[str]:
    from .modcontext import script as S

    ctx = index.mod_context()
    own = [g for g in ctx.guis_for(tag)
           if g.id.upper().startswith(tag + "_") or S.tag_truth(g.visible, tag, ctx.dlcs) is True]
    if not own:
        return []
    shown = []
    for gui in own[:GUIS_SHOWN]:
        name = _say(loc, gui.id, 80) or (_say(loc, gui.category, 80) if gui.category else "")
        shown.append(gui.id + (f" ({name})" if name else "")
                     + (f", drawn in the decision category {gui.category}" if gui.category else ""))
    more = f" (and {len(own) - GUIS_SHOWN} more)" if len(own) > GUIS_SHOWN else ""
    return [f"Custom windows written for {tag} (common/scripted_guis; inferred from their tag tests)"
            + more + ": " + "; ".join(shown)]


def _bop_lines(index, tag: str, start, loc: dict[str, str]) -> list[str]:
    ctx = index.mod_context()
    bars = ctx.balances()
    if not bars:
        return []
    paths = [p for p in index.playset.layered("history/countries")
             if p.name.upper().startswith(tag + " ") or p.stem.upper() == tag]
    text = paths[-1].read_text(encoding="utf-8-sig", errors="replace") if paths else ""
    named = set(re.findall(r"set_power_balance\s*=\s*\{[^}]*?\bid\s*=\s*\"?(\w+)", text))
    ids = [b for b in bars if b in named or b.upper().startswith(tag + "_")]
    shown = []
    for bar_id in ids[:4]:
        bar = bars[bar_id]
        if ctx.balance_needs(bar_id):
            continue
        sides = [_say(loc, s, 60) or s for s in (bar.left_side, bar.right_side) if s]
        shown.append(f"{_say(loc, bar_id, 80) or bar_id} [{bar_id}]"
                     + (f": {' against '.join(sides)}" if sides else ""))
    if not shown:
        return []
    return [f"Balance of power bars for {tag} (common/bop; the history file sets them or they carry "
            "its tag): " + "; ".join(shown)]


def _rule_lines(index, loc: dict[str, str]) -> list[str]:
    from .identifiers import Playset
    from .modcontext import script as S

    if not index.playset.mods:
        return []

    def rules(playset) -> dict[str, list]:
        found: dict[str, list] = {}
        for path in playset.layered("common/game_rules"):
            for key, _op, body in _script(path):
                if key and isinstance(body, list) and S.get(body, "option") is not None:
                    found[key] = body
        return found

    base = set(rules(Playset(index.playset.game_dir)))
    added = {k: v for k, v in rules(index.playset).items() if k not in base}
    if not added:
        return []
    names = [_say(loc, S.text(body, "name") or key, 70) or key for key, body in added.items()]
    more = f", and {len(names) - RULES_SHOWN} more" if len(names) > RULES_SHOWN else ""
    return [f"Game rules the mods add (common/game_rules; set on the game-rules screen, the settings "
            f"chosen are not read), {len(names)} in all: " + "; ".join(names[:RULES_SHOWN]) + more]


def _guarded(read, *args) -> list[str]:
    """``read(*args)``, or nothing when it fails: one unreadable part never hides the rest."""
    try:
        return [line for line in read(*args) if line]
    except Exception:  # noqa: BLE001
        return []


def _fit(lines: list[str], limit: int) -> list[str]:
    """Cut the longest lines (never the first or the last) until the whole fits ``limit``."""
    lines = list(lines)
    while len("\n".join(lines)) > limit and len(lines) > 2:
        longest = max(range(1, len(lines) - 1), key=lambda i: len(lines[i]))
        over = len("\n".join(lines)) - limit
        keep = max(160, len(lines[longest]) - over - 4)
        if keep >= len(lines[longest]) - 4:
            break
        lines[longest] = lines[longest][:keep].rsplit(" ", 1)[0] + " ..."
    while len("\n".join(lines)) > limit and len(lines) > 2:
        lines.pop(-2)                   # still too long: the last listed parts go, the frame stays
    return lines


def situation_text(index, tag: str, start: str | None = "1936", world_read: bool = False) -> str:
    """The situation section for ``tag`` at the ``start`` bookmark ('' when nothing could be
    read). ``world_read``: the start save's world is in the prompt beside it."""
    from .identifiers import _as_list

    if index is None or not hasattr(index, "playset"):
        return ""
    tag = tag.upper()
    try:
        when, book, start_note = start_bookmark(index, start)
    except Exception:  # noqa: BLE001
        from .baked import START_DATES

        when, book, start_note = START_DATES.get(str(start or "1936"), START_DATES["1936"]), None, ""
    loc = _loc(index)
    lines = [f"Situation of {tag} at the start (no brief was given: read from the game's files as "
             "the start screens show them; '(inferred)' marks what the harness worked out rather "
             "than read)."]
    if start_note:
        lines.append(f"Start date {_date_text(when)} ({start_note}).")
    lines += _guarded(_mods_lines, index, book, loc)
    frame = len(lines)              # the lines above say nothing about this country
    try:
        entry, versions = bookmark_entry(index, tag, when)
    except Exception:  # noqa: BLE001
        entry, versions = None, 0
    if entry is not None:
        inferred = f" (inferred: one of {versions} versions of this entry, picked by DLC)" \
            if versions > 1 else ""
        text = _say(loc, str(entry.get("history") or "").strip('"'), 1500)
        if text:
            lines.append(f"Bookmark text (the country-select screen){inferred}: {text}")
        featured = [str(f) for block in _as_list(entry.get("focuses")) if isinstance(block, dict)
                    for f in block.get("_items", []) + [k for k in block if k != "_items"]]
        if featured:
            lines.append("Focuses the bookmark features: " + "; ".join(
                f"{f} ({_say(loc, f, 80) or f})" + (f": {d}" if (d := _say(loc, f + '_desc', 300)) else "")
                for f in featured))
    try:
        hist = history(index, tag, when)
        subs = ideologies(index)
    except Exception:  # noqa: BLE001
        hist = {"ruling": None, "popularities": {}, "ideas": [], "characters": [], "completed": [],
                "promoted": []}
        subs = {}
    ruling = hist["ruling"]
    lines += _guarded(_name_lines, index, tag, ruling, loc)
    if ruling or hist["popularities"]:
        parties = []
        pops = sorted(hist["popularities"].items(), key=lambda kv: -float(kv[1] or 0)
                      if str(kv[1]).replace(".", "", 1).isdigit() else 0)
        for ideology, share in pops:
            party = _say(loc, f"{tag}_{ideology}_party", 80)
            long = _say(loc, f"{tag}_{ideology}_party_long", 120)
            parties.append(f"{_say(loc, ideology, 40) or ideology} {share}%"
                           + (f" ({party}" + (f", {long}" if long and long != party else "") + ")"
                              if party else "")
                           + (" ruling" if ideology == ruling else ""))
        lines.append("Parties at the start (history file): " + "; ".join(parties))
        for ideology in [ruling, *[i for i, _s in pops if i != ruling][:1]]:
            desc = _say(loc, f"{ideology}_ideology_desc") or _say(loc, f"{ideology}_desc")
            if ideology and desc:
                lines.append(f"Ideology {_say(loc, ideology, 40) or ideology}: {desc}")
    try:
        lead = leader(index, hist["characters"], ruling, subs, hist["promoted"])
    except Exception:  # noqa: BLE001
        lead = None
    if lead is not None:
        sub = lead["ideology"]
        desc = (_say(loc, lead["desc_key"]) or _say(loc, lead["id"] + "_desc"))
        lines.append("Country leader (inferred: the first leader of the ruling party the history "
                     "file recruits or promotes): "
                     f"{_say(loc, lead['name'], 80) or lead['id']}, {_say(loc, sub, 40) or sub}"
                     + (f" ({_say(loc, sub + '_desc', 300)})" if _say(loc, sub + "_desc") else "")
                     + (f". {desc}" if desc else ""))
    if hist["ideas"]:
        spirits = []
        for idea in hist["ideas"]:
            name = _say(loc, idea, 80)
            if not name:        # no name in the localisation: not on any screen
                continue
            desc = _say(loc, idea + "_desc", 250)
            spirits.append(f"{name} [{idea}]" + (f": {desc}" if desc else ""))
        if spirits:
            lines.append("National spirits, laws and advisors the history file adds (a later law "
                         "replaces an earlier one of its group): "
                         + "; ".join(spirits))
    if hist["completed"]:
        lines.append(f"Focuses already completed at this start (history file): {len(hist['completed'])}, "
                     "marked Done in the focus tree")
    lines += _guarded(_intro_lines, index, tag, when, loc)
    events = _guarded(_events, index, tag, loc)
    if events:
        lines.append(f"Events written for {tag} that can fire on their own (inferred from their "
                     "triggers; when they fire depends on them, open the event view for one): "
                     + "; ".join(events))
    if len(lines) == frame:         # nothing about the country could be read (an unknown tag)
        return ""
    lines += _guarded(_category_lines, index, tag, loc)
    lines += _guarded(_gui_lines, index, tag, loc)
    lines += _guarded(_bop_lines, index, tag, when, loc)
    lines += _guarded(_rule_lines, index, loc)
    lines.append("The world (wars, factions, neighbours): "
                 + ("the start save's world, below." if world_read else
                    "no start save was read, so only what the files above say."))
    return "\n".join(_fit(lines, SITUATION_MAX))
