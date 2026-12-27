"""The countries of this process's game, where a text or a ranking used to name vanilla's (#1161).

* :func:`majors`: the countries ranked first. Vanilla: the caller's own list. With mods: those the
  latest save marks ``major=yes`` (the game's own rule), and before a save the bookmark's countries
  that are not ``minor = yes``.
* :func:`lexicon`: which country a word in chat means in a total conversion ("russia" is RUS in
  KaiserreduX). Vanilla and a mod that adds to it: None, and chat_facts keeps its own table.

Nothing here knows a mod's name. The words are the playset's own country names (each ideology's
form, its adjective), for countries on the map. An everyday word the playset has no name for
("soviets", "brits") goes where the same country's other words go. A word that fits several
countries keeps all of them: :func:`several` says so to the model instead of one being picked.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import playset_text

CACHE_NAME = "country_words_cache.json"
#: Words of chat_facts.NAMES that are a person, not a country.
_PERSONS = frozenset({"stalin", "mussolini"})
_OWNER = re.compile(r"\bowner\s*=\s*([A-Z][A-Z0-9]{2})\b")
#: How many countries :func:`several` names for one word.
LISTED = 8


@dataclass
class Lexicon:
    """What the words of chat mean: ``names`` tag -> its words, ``words`` word -> its tags."""

    words: dict[str, tuple[str, ...]] = field(default_factory=dict)
    groups: dict[str, tuple[str, ...]] = field(default_factory=dict)
    tags: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        self.names: dict[str, tuple[str, ...]] = {}
        for word, tags in self.words.items():
            for tag in tags:
                self.names[tag] = (*self.names.get(tag, ()), word)


class _Seen:
    """What this process knows of one playset's countries."""

    def __init__(self, fitter) -> None:
        self.fitter = fitter
        self.book: tuple[str, ...] | None = None
        self.majors: tuple[str, ...] = ()
        self.alive: set[str] = set()
        self.shown: dict[str, list[str]] = {}
        self.data: dict | None = None
        self.lexicon: Lexicon | None = None


_seen = _Seen(None)


def _now() -> _Seen:
    global _seen
    fitter = playset_text.current()
    if _seen.fitter is not fitter:
        _seen = _Seen(fitter)
    return _seen


# --- the majors -----------------------------------------------------------------------------------


def _bookmark_majors(playset) -> tuple[str, ...]:
    from types import SimpleNamespace

    from .situation import start_bookmark

    try:
        book = start_bookmark(SimpleNamespace(playset=playset))[1] or {}
    except Exception:  # noqa: BLE001 - no bookmark read: the caller's list stands
        return ()
    return tuple(tag for tag, body in book.items() if re.fullmatch(r"[A-Z][A-Z0-9]{2}", tag)
                 and isinstance(body, dict) and str(body.get("minor") or "no") != "yes")


def majors(vanilla: tuple[str, ...], live: bool = True) -> tuple[str, ...]:
    """The major countries, first ones first. ``vanilla``: the caller's list, returned as it is in
    vanilla and when the playset names none. ``live`` False: the start's, for what an install
    writes and a session must number the same."""
    seen = _now()
    if seen.fitter.scope.kind == "vanilla":
        return vanilla
    if seen.book is None:
        seen.book = _bookmark_majors(seen.fitter.playset)
    if live and seen.majors:
        first = [t for t in (*vanilla, *seen.book) if t in seen.majors]
        return tuple(dict.fromkeys((*first, *seen.majors)))
    return seen.book or vanilla


def saw(world, names: dict[str, str] | None = None) -> None:
    """A save was read (world_public.PublicWorld): its majors, its countries, their names now."""
    seen = _now()
    if world is None or seen.fitter.scope.kind == "vanilla":
        return
    seen.majors = tuple(t for t, c in world.countries.items() if getattr(c, "major", False))
    if not seen.fitter.conversion:
        return
    from .world_public import _loc

    seen.alive |= set(world.owners.values())
    seen.shown = {}
    for tag in seen.alive & set(world.countries):
        c = world.countries[tag]
        base = c.original_tag or tag
        keys = [f"{base}_{c.ruling_party}", *((f"{c.cosmetic_tag}_{c.ruling_party}", c.cosmetic_tag)
                                              if c.cosmetic_tag else ())]
        seen.shown[tag] = [n for k in keys for end in ("", "_ADJ", "_DEF")
                           if (n := _loc(names or {}, k + end))]
    seen.lexicon = None


# --- the words ------------------------------------------------------------------------------------


def _clean(name: str) -> str:
    return re.sub(r"^the\s+", "", " ".join(name.split()).lower())


def compute(playset) -> dict:
    """What the playset's files say of its countries' names: ``forms`` tag -> ideology ("" for
    none, "~" for a cosmetic name that is an everyday word) -> names; ``parties``: who rules at
    the start; ``owners``: the countries that own a state then."""
    from . import playset_vocab
    from . import world_public as wp
    from .chat_facts import NAMES
    from .playset_names import start_parties

    loc = wp.country_names(playset.game_dir, playset)
    everyday = {w for words in NAMES.values() for w in words} - _PERSONS
    tags = playset_vocab.tags(playset)
    forms: dict[str, dict[str, list[str]]] = {t: {} for t in tags}
    ideologies = playset_vocab.ideologies(playset)
    for tag, mine in forms.items():
        for party in ("", *ideologies):
            key = f"{tag}_{party}" if party else tag
            found = {_clean(n) for end in ("", "_ADJ", "_DEF") if (n := wp._loc(loc, key + end))}
            if found:
                mine[party] = sorted(found)
    for key, text in loc.items():
        if key[3:4] == "_" and key[:3] in forms and _clean(text) in everyday:
            held = forms[key[:3]].setdefault("~", [])
            if _clean(text) not in held:
                held.append(_clean(text))
    owners = set()
    for path in playset.layered("history/states"):
        try:
            owner = _OWNER.search(path.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            continue
        if owner:
            owners.add(owner[1])
    return {"forms": {t: f for t, f in sorted(forms.items()) if f}, "owners": sorted(owners),
            "parties": start_parties(playset)}


def data(playset, cache_dir: Path | None = None) -> dict:
    """:func:`compute`, kept on disk: reading a conversion's texts takes tens of seconds."""
    from .playset_names import _key

    cache = Path(cache_dir) / CACHE_NAME if cache_dir else None
    key, stored = _key(playset), {}
    if cache is not None:
        try:
            stored = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        stored = stored if isinstance(stored, dict) else {}
        if isinstance(stored.get(key), dict):
            return stored[key]
    out = compute(playset)
    if cache is not None:
        stored = dict([*((k, v) for k, v in stored.items() if k != key), (key, out)][-4:])
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_name(f"{cache.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(stored), encoding="utf-8")
            os.replace(tmp, cache)
        except OSError:
            pass
    return out


def build(found: dict, alive=(), shown: dict[str, list[str]] | None = None) -> Lexicon:
    """The words of the countries on the map: at the start, and in the saves read since."""
    from .chat_facts import GROUPS, NAMES

    forms, parties = found["forms"], found["parties"]
    known = sorted(set(found["owners"]) | set(alive))
    own: dict[str, list[str]] = {}       # the names a country goes by now
    other: dict[str, list[str]] = {}     # those another government would give it
    cosmetic: dict[str, list[str]] = {}

    def add(table: dict[str, list[str]], words, tag: str) -> None:
        for word in words:
            if len(word) > 3 and tag not in table.setdefault(word, []):
                table[word].append(tag)

    for tag in known:
        mine = forms.get(tag, {})
        now = [_clean(n) for n in (shown or {}).get(tag, ())]
        add(own, [*mine.get("", ()), *(now or mine.get(parties.get(tag), ()))], tag)
        add(other, [n for party, names in mine.items() if party != "~" for n in names], tag)
        add(cosmetic, mine.get("~", ()), tag)

    def within(word: str) -> list[str]:
        """The countries whose name now has the word in it: "Kingdom of Spain"."""
        hit = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)")
        return [t for name, tags in own.items() if hit.search(name) for t in tags]

    def everyday(word: str, words: list[str]) -> list[str]:
        beside = [w for w in words if w != word]
        for tags in (own.get(word, []), [t for w in beside for t in own.get(w, ())],
                     within(word), [t for w in beside for t in within(w)]):
            if tags:
                return tags
        # no country goes by it now: every one that could, never a pick among them
        return [t for table in (other, cosmetic) for w in words for t in table.get(w, ())]

    out = {w: tuple(tags) for table in (other, own) for w, tags in table.items()}
    first: dict[str, tuple[str, ...]] = {}
    for vanilla, all_words in NAMES.items():
        words = [w for w in all_words if w not in _PERSONS]
        for word in words:
            tags = tuple(dict.fromkeys(everyday(word, words)))
            out.pop(word, None)
            if tags:
                out[word] = tags
                first.setdefault(vanilla, tags)
    groups = {name: tags for name, members in GROUPS.items()
              if (tags := tuple(dict.fromkeys(t for m in members for t in first.get(m, ()))))}
    groups = {name: tags for name, tags in groups.items() if name not in out}
    return Lexicon(out, groups, frozenset(known))


def lexicon() -> Lexicon | None:
    """The words of this process's conversion; None where chat_facts' own table holds."""
    seen = _now()
    if not seen.fitter.conversion:
        return None
    if seen.lexicon is None:
        if seen.data is None:
            from .home import home_dir

            try:
                seen.data = data(seen.fitter.playset, home_dir())
            except Exception:  # noqa: BLE001 - names cannot be read: tags only, never vanilla's names
                seen.data = {"forms": {}, "owners": [], "parties": {}}
        seen.lexicon = build(seen.data, seen.alive, seen.shown)
    return seen.lexicon


def several(text: str) -> str:
    """A line for each word of ``text`` that names more than one country of this conversion."""
    words = lexicon()
    if words is None:
        return ""
    from .chat_facts import mentions

    out = []
    for word in dict.fromkeys(w.lower() for w, _tags in mentions(text or "")):
        tags = words.words.get(word, ())
        if len(tags) > 1:
            more = f" and {len(tags) - LISTED} more" if len(tags) > LISTED else ""
            out.append(f'"{word}" can mean {len(tags)} countries here: {", ".join(tags[:LISTED])}{more}.')
    return "\n".join(out)
