"""Country names and colours as the session's playset shows them.

Until this module the chat panel, the chat window and play-ai's country list named countries
from the base game only (setup_model.load_countries). In KaiserreduX on 12-27 the panel called
Russia "Reichskommissariat Nordamerika": the base game's name for the tag RUS, which the mod
gives to Russia. Names here come from the playset: the mods in load order, replace_path honoured
(world_public.country_names), the base game's names dropped for a tag a mod points at another
country (world_public.redefined_tags), and each country named in its starting ideology's form
when the playset has one (``FRA_syndicalist`` "Commune of France"). A tag with no name of the
playset's own is shown as the tag, never as the base game's name for something else.

Reading a total conversion's localisation takes tens of seconds (KaiserreduX: about 35 s, 180k
keys), so the names are cached on disk (``country_names_cache.json`` in the harness home) by the
playset's folders and their dates, and the panel reads them off its UI thread.

The names the game shows right now (a country that changed ideology, a cosmetic tag) come from
the responders, which read the save: ``country_names.json`` beside the chat file (CountryNames).
"""

from __future__ import annotations

import colorsys
import json
import os
import re
from pathlib import Path

CACHE_NAME = "country_names_cache.json"
#: The names the responders read from the save, beside the chat file.
LIVE_NAME = "country_names.json"
_PARTY = re.compile(r"\bruling_party\s*=\s*([A-Za-z_][A-Za-z0-9_]*)")
_HISTORY_TAG = re.compile(r"^([A-Z][A-Z0-9]{2})\b")


def playset_of(game_dir: Path | None, mod_dirs=()):
    """An identifiers.Playset for the install and the mod folders (load order), or None without
    an install. A mod folder that cannot be read is left out."""
    if game_dir is None:
        return None
    from .identifiers import Mod, Playset

    mods = []
    for folder in mod_dirs or ():
        try:
            mods.append(Mod.load(Path(folder)))
        except (OSError, ValueError):
            continue
    try:
        return Playset(game_dir=Path(game_dir), mods=mods)
    except (OSError, ValueError):
        return None


def session_playset(session_dir: Path | None, game_dir: Path | None = None):
    """The playset a play-ai session's game loads: the mods its ``session.json`` recorded, read
    from its user folder; None when there is no session file."""
    if session_dir is None:
        return None
    try:
        session = json.loads((Path(session_dir) / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(session, dict):
        return None
    if game_dir is None:
        from .setup_model import find_install

        game_dir = find_install()
    entries, user = session.get("mods") or [], session.get("user_dir")
    folders = []
    if entries and user:
        from .playset_files import mod_folders_of

        folders = [f for f in mod_folders_of(Path(user), [str(e) for e in entries]) if f.is_dir()]
    return playset_of(game_dir, folders)


def user_playset(game_dir: Path | None, user_dir: Path | None):
    """The playset a user folder's launcher enables now (dlc_load.json)."""
    folders = []
    if user_dir is not None:
        from .playset_files import enabled_mod_dirs

        try:
            folders = [f for f in enabled_mod_dirs(Path(user_dir))[1] if f.is_dir()]
        except Exception:  # noqa: BLE001 - an unreadable playset: the game's own files
            folders = []
    return playset_of(game_dir, folders)


def mod_name(playset) -> str | None:
    """The content mods' names in load order ("KaiserreduX + ..."), or None for vanilla."""
    if playset is None or not getattr(playset, "mods", None):
        return None
    name = playset.name
    return None if name == "vanilla" else name


def _key(playset) -> str:
    parts = [str(playset.game_dir)]
    for mod in playset.mods:
        path = Path(mod.path)
        try:
            stamp = int(path.stat().st_mtime)
        except OSError:
            stamp = 0
        parts.append(f"{path}@{stamp}")
    return "|".join(parts)


def start_parties(playset) -> dict[str, str]:
    """``{tag: ruling party}`` from the playset's ``history/countries`` (the start date's)."""
    out: dict[str, str] = {}
    for path in playset.layered("history/countries"):
        tag = _HISTORY_TAG.match(path.name)
        if not tag:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        party = _PARTY.search(re.sub(r"#[^\n]*", "", text))
        if party:
            out[tag[1]] = party[1]
    return out


def compute(playset) -> dict[str, str]:
    """``{tag: name}`` for every tag the playset defines that has a name of its own: the start
    ideology's form first, then the plain name."""
    from . import world_public as wp

    names = wp.country_names(playset.game_dir, playset if playset.mods else None)
    tags = wp._tag_files(playset.layered("common/country_tags"))
    parties = start_parties(playset)
    out: dict[str, str] = {}
    for tag in tags:
        party = parties.get(tag)
        found = (wp._loc(names, f"{tag}_{party}") if party else None) or wp._loc(names, tag)
        if found:
            out[tag] = found
    return out


def names(playset, cache_dir: Path | None = None, cached_only: bool = False) -> dict[str, str] | None:
    """``{tag: name}`` for the playset, from the cache when it is there and current.
    ``cached_only``: None instead of reading the files (a window that must not wait)."""
    if playset is None:
        return {}
    cache = Path(cache_dir) / CACHE_NAME if cache_dir else None
    key = _key(playset)
    stored = {}
    if cache is not None:
        try:
            stored = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stored = {}
        row = stored.get(key) if isinstance(stored, dict) else None
        if isinstance(row, dict):
            return {str(k): str(v) for k, v in row.items()}
    if cached_only:
        return None
    out = compute(playset)
    if cache is not None:
        stored = stored if isinstance(stored, dict) else {}
        stored.pop(key, None)
        stored[key] = out
        stored = dict(list(stored.items())[-4:])          # a few playsets, not every one ever
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_name(cache.name + ".tmp")
            tmp.write_text(json.dumps(stored), encoding="utf-8")
            os.replace(tmp, cache)
        except OSError:
            pass
    return out


_COLOUR = re.compile(r"^\s*([A-Z0-9]{3})\s*=\s*\{[^}]*?\bcolor\s*=\s*(rgb|hsv)\s*\{\s*"
                     r"([\d.]+)\s+([\d.]+)\s+([\d.]+)", re.I | re.M | re.S)


def colours_of_text(text: str) -> dict[str, str]:
    """``{tag: "#rrggbb"}`` from one colors file's text (the first entry of a tag counts)."""
    text = re.sub(r"#[^\n]*", "", text)
    out: dict[str, str] = {}
    for tag, kind, a, b, c in _COLOUR.findall(text):
        x, y, z = float(a), float(b), float(c)
        if kind.lower() == "hsv":
            r, g, bl = colorsys.hsv_to_rgb(min(x, 1.0), min(y, 1.0), min(z, 1.0))
            x, y, z = r * 255, g * 255, bl * 255
        r, g, bl = (max(0, min(255, round(v))) for v in (x, y, z))
        out.setdefault(tag.upper(), f"#{r:02x}{g:02x}{bl:02x}")
    return out


def colours(playset) -> dict[str, str]:
    """Each country's map colour from the playset's ``common/countries`` colour files, later
    files over earlier ones (KaiserreduX: colors.txt and kx_colors.txt)."""
    if playset is None:
        return {}
    out: dict[str, str] = {}
    for path in playset.layered("common/countries"):
        if "color" not in path.name.lower():
            continue
        try:
            out.update(colours_of_text(path.read_text(encoding="utf-8-sig", errors="replace")))
        except OSError:
            continue
    return out


def label(name: str | None, tag: str) -> str:
    """``Russia (RUS)``, or the tag alone when there is no name."""
    tag = str(tag).upper()
    return f"{name} ({tag})" if name and name != tag else tag


def from_index(index) -> tuple[dict[str, str], str | None]:
    """``({tag: name}, mod name)`` for a harness index (its playset), for the prompts."""
    playset = getattr(index, "playset", None)
    if playset is None:
        return {}, None
    from .home import home_dir

    try:
        return names(playset, home_dir()), mod_name(playset)
    except Exception:  # noqa: BLE001 - a name is a courtesy; the tag stands
        return {}, mod_name(playset)


class CountryNames:
    """``country_names.json`` beside the chat file: ``{tag: name}`` as the game shows each
    country now (world_public.display_name: cosmetic tag, ruling ideology), written by the
    responders on each save they read, read by the panel. Read again only when it changed."""

    def __init__(self, path: Path | None = None):
        if path is None:
            from .chat import default_path

            path = default_path().parent / LIVE_NAME
        self.path = Path(path)
        self._stamp = None
        self._names: dict[str, str] = {}

    def write(self, rows: dict[str, str]) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(dict(sorted(rows.items())), indent=0), encoding="utf-8")
        os.replace(tmp, self.path)

    def all(self) -> dict[str, str]:
        try:
            stat = self.path.stat()
        except OSError:
            self._stamp, self._names = None, {}
            return {}
        stamp = (stat.st_mtime_ns, stat.st_size)
        if stamp != self._stamp:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return self._names
            self._stamp = stamp
            self._names = {str(k).upper(): str(v) for k, v in data.items()} \
                if isinstance(data, dict) else {}
        return self._names
