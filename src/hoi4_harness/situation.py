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
* events written for the country that can fire on their own (event files).

The world (wars, factions, neighbours) is the start save's, which the plan prompt carries beside
this; the focus tree is focus_tree's. Each line says where it came from, and what is inferred is
marked so. Nothing here touches the game.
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
    from .baked import START_DATES

    try:
        return history(index, tag.upper(), START_DATES.get(str(start or "1936"),
                                                           START_DATES["1936"]))["completed"]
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
    from .event_steer import Events

    own = re.compile(rf"(?<![A-Za-z0-9_])(?:original_)?tag\s*=\s*{re.escape(tag)}(?![A-Za-z0-9_])")
    try:
        events = [e for e in Events(index, tag).catalog.values()
                  if not e.triggered_only and not e.hidden and own.search(e.trigger or "")]
    except Exception:  # noqa: BLE001 - no events: the section says so
        return []
    out = []
    for event in sorted(events, key=lambda e: e.id)[:EVENTS_SHOWN]:
        title = _say(loc, event.title, 120) or event.id
        text = _say(loc, event.desc, 200)
        out.append(f"{event.id} '{title}'" + (f": {text}" if text else ""))
    return out


def situation_text(index, tag: str, start: str | None = "1936", world_read: bool = False) -> str:
    """The situation section for ``tag`` at the ``start`` bookmark ('' when nothing could be
    read). ``world_read``: the start save's world is in the prompt beside it."""
    from .baked import START_DATES

    if index is None or not hasattr(index, "playset"):
        return ""
    tag = tag.upper()
    when = START_DATES.get(str(start or "1936"), START_DATES["1936"])
    loc = _loc(index)
    lines = [f"Situation of {tag} at the start (no brief was given: read from the game's files as "
             "the start screens show them; '(inferred)' marks what the harness worked out rather "
             "than read)."]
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
        from .identifiers import _as_list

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
    events = _events(index, tag, loc)
    if events:
        lines.append(f"Events written for {tag} that can fire on their own (inferred from their "
                     "triggers; when they fire depends on them, open the event view for one): "
                     + "; ".join(events))
    lines.append("The world (wars, factions, neighbours): "
                 + ("the start save's world, below." if world_read else
                    "no start save was read, so only what the files above say."))
    return "\n".join(lines) if len(lines) > 2 else ""
