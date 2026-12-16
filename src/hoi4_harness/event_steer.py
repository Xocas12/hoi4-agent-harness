"""Events as a player meets them: every event the country can get, its options and what each does,
a line in game.log the moment one fires and which option was taken, and the option the model chose.

No effect answers an event window and the console's route is a click. The game's AI answers each
window by the options' ``ai_chance`` weights, so the mod overrides the game's event files with
copies where:

* every option of a country or news event logs ``LLMB|v5|event|id=<event>|opt=<n>|tag=<TAG>`` when
  it is taken by a country that has the flag ``llmb_event_watch`` (set weekly by the plan), so the
  AI player hears of the event within the moment, as a player sees the window;
* every option of an event the plan answers gets two ``ai_chance`` modifiers: weight plus
  100000 with the flag ``llmb_ev_<event>_o<n>``, and weight times 0 with the event's flag
  ``llmb_ev_<event>`` and not its own: the plan sets both flags, and the AI then takes the option
  the model picked. Without the flags (any other country, or an event the plan leaves open)
  every weight is the game's own.

A plan answers in advance (the mod is read at launch); a revised answer applies from the next
launch. An option whose own ``trigger`` fails cannot be taken, and the game's AI then picks among
the rest by their weights times 0, which is the first one it can take.
"""

from __future__ import annotations

import bisect
import contextlib
import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

KINDS = ("country_event", "news_event")
WATCH_FLAG = "llmb_event_watch"
FLAG_PREFIX = "llmb_ev_"
WIN = 100000
HEADER = "# PATCHED by hoi4-harness (event_steer.py): event lines and the plan's event answers."

_SAFE = re.compile(r"[^A-Za-z0-9_]")
_COMMENT = re.compile(r"#[^\n]*")


@dataclass
class Option:
    n: int
    name: str | None
    #: The option's script, comments out, whitespace collapsed (effects, trigger, ai_chance).
    script: str


@dataclass
class Event:
    id: str
    kind: str
    file: str
    title: str | None
    desc: str | None
    hidden: bool
    triggered_only: bool
    #: The event's ``trigger`` block (when it can fire on its own) and ``mean_time_to_happen``.
    trigger: str
    options: list[Option] = field(default_factory=list)


# Strings honour \" as the game's parser does (savegame._QUOTED): 31 vanilla files use it.
_LEX = re.compile(r'#[^\n]*|"(?:\\.|[^"\\])*"|[{}]')


class _Doc:
    """One script file's brace structure, found in a single regex pass (comments and strings
    skipped), so blocks and values are looked up by depth instead of scanned character by
    character: the game's 127 event files took 45 s with focus_steer's scanner."""

    def __init__(self, text: str, strict: bool = True):
        """``strict``: unbalanced braces raise (a file we write back must be understood whole);
        otherwise, as the game reads, a stray ``}`` is skipped and an unclosed block ends at the
        end of the file (vanilla common/ideas/SOV.txt has one ``{`` too many)."""
        self.text = text
        self.close: dict[int, int] = {}
        self.depth_at: dict[int, int] = {}          # open brace -> depth inside it
        self.marks: list[int] = []                   # every brace position, in order
        self.after: list[int] = []                   # depth just after that brace
        self.comments: list[tuple[int, int]] = []
        stack: list[int] = []
        for m in _LEX.finditer(text):
            tok = m.group()
            if tok == "{":
                stack.append(m.start())
                self.depth_at[m.start()] = len(stack)
            elif tok == "}":
                if not stack:
                    if strict:
                        raise ValueError("unbalanced braces")
                    continue
                self.close[stack.pop()] = m.start()
            else:
                if tok[0] == "#":
                    self.comments.append((m.start(), m.end()))
                continue
            self.marks.append(m.start())
            self.after.append(len(stack))
        if stack and strict:
            raise ValueError("unbalanced braces")
        for left in stack:
            self.close[left] = len(text)
        self._comment_starts = [a for a, _ in self.comments]

    def depth(self, pos: int) -> int:
        i = bisect.bisect_right(self.marks, pos - 1) - 1
        return self.after[i] if i >= 0 else 0

    def in_comment(self, pos: int) -> bool:
        i = bisect.bisect_right(self._comment_starts, pos) - 1
        return i >= 0 and self.comments[i][0] <= pos < self.comments[i][1]

    def blocks(self, start: int, end: int, key: str) -> list[tuple[int, int]]:
        """``key = { ... }`` directly inside ``[start, end)``: (open brace, close brace)."""
        want = self.depth(start)
        pattern = re.compile(rf"(?<![A-Za-z0-9_.\-:@]){re.escape(key)}\s*=\s*\{{")
        out = []
        for m in pattern.finditer(self.text, start, end):
            brace = m.end() - 1
            if (self.depth_at.get(brace) == want + 1 and not self.in_comment(m.start())):
                out.append((brace, self.close[brace]))
        return out

    def value(self, start: int, end: int, key: str) -> str | None:
        want = self.depth(start)
        pattern = re.compile(rf'(?<![A-Za-z0-9_]){re.escape(key)}\s*=\s*"?([@A-Za-z0-9_.\-]+)')
        for m in pattern.finditer(self.text, start, end):
            if self.depth(m.start()) == want and not self.in_comment(m.start()):
                return m.group(1)
        return None


def flag(event_id: str) -> str:
    return FLAG_PREFIX + _SAFE.sub("_", event_id)


def option_flag(event_id: str, n: int) -> str:
    return f"{flag(event_id)}_o{n}"


def _flat(text: str, limit: int = 1500) -> str:
    text = " ".join(_COMMENT.sub("", text).split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " ..."


def _inner(doc: _Doc, start: int, end: int, key: str) -> str:
    found = doc.blocks(start, end, key)
    return doc.text[found[0][0] + 1:found[0][1]] if found else ""


def files(index) -> list[Path]:
    """The source event files: the game's, with every mod's overrides but the bridge's.

    The bridge mod holds our own patched copies, and ``Playset.layered`` keeps only the last file
    of a path, so with the bridge in the playset it hands back the patched copy and hides the
    original: the layers are walked here without the bridge (review 12-16: every other compile
    lost every event file). The bridge's own ``llm_bridge_*`` events are its machinery."""
    playset = index.playset
    if hasattr(playset, "game_dir") and hasattr(playset, "mods"):
        from .identifiers import _is_bridge, _walk

        found: dict[str, Path] = {}
        layers = [(playset.game_dir, [])] + [(m.path, m.replace_paths) for m in playset.mods
                                             if not _is_bridge(m)]
        for root, replace in layers:
            if any(r == "events" or "events".startswith(r + "/") for r in replace):
                found.clear()
            for key, path in _walk(root, "events", "*.txt"):
                found[key] = path
        paths = [found[k] for k in sorted(found)]
    else:
        paths = list(playset.layered("events"))
    by_name: dict[str, Path] = {}
    for path in paths:
        if (path.suffix.lower() == ".txt" and not path.name.startswith("llm_bridge")
                and owner(path) is None):
            by_name[path.name] = path
    return list(by_name.values())


#: path -> ((mtime, size), text, events): a compile reads 127 files of 9 MB, and a chat revision
#: compiles again; unchanged files are not read or scanned twice.
_CACHE: dict[str, tuple[tuple, str, list]] = {}


def _read(path: Path) -> tuple[str, list[Event]]:
    stat = path.stat()
    key = (stat.st_mtime_ns, stat.st_size)
    hit = _CACHE.get(str(path))
    if hit and hit[0] == key:
        return hit[1], hit[2]
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    events = scan(text, path.name)
    _CACHE[str(path)] = (key, text, events)
    return text, events


def _events(doc: _Doc):
    """``(kind, open brace, close brace, id)`` for each top-level event of the file."""
    for kind in KINDS:
        for open_at, close_at in doc.blocks(0, len(doc.text), kind):
            ident = doc.value(open_at + 1, close_at, "id")
            if ident:
                yield kind, open_at, close_at, ident


def scan(text: str, name: str = "") -> list[Event]:
    out = []
    doc = _Doc(text)
    for kind, a, b, ident in _events(doc):
        opts = []
        for n, (oa, ob) in enumerate(doc.blocks(a + 1, b, "option"), start=1):
            opts.append(Option(n, doc.value(oa + 1, ob, "name"), _flat(text[oa + 1:ob])))
        trigger = _inner(doc, a + 1, b, "trigger")
        mtth = _inner(doc, a + 1, b, "mean_time_to_happen")
        out.append(Event(
            id=ident, kind=kind, file=name,
            title=doc.value(a + 1, b, "title"), desc=doc.value(a + 1, b, "desc"),
            hidden=doc.value(a + 1, b, "hidden") == "yes",
            triggered_only=doc.value(a + 1, b, "is_triggered_only") == "yes",
            trigger=_flat(trigger, 600) + (f" | mean_time_to_happen: {_flat(mtth, 200)}"
                                           if mtth else ""),
            options=opts))
    return out


def catalog(index) -> dict[str, Event]:
    """Every country and news event of the playset, by id."""
    out: dict[str, Event] = {}
    for path in files(index):
        try:
            for event in _read(path)[1]:
                out[event.id] = event
        except (OSError, ValueError):
            continue
    return out


def patch(text: str, answered) -> tuple[str, int]:
    """``text`` with each option logging when the watching country takes it, and the options of
    the events in ``answered`` (event id -> the AI countries answering it) weighted by each such
    country's flags. The modifiers name the country (``tag = X``): an answer a plan drops stops
    applying even though its flags stay in the save (review 12-16). Returns the text and the
    number of options patched."""
    inserts: list[tuple[int, str]] = []
    count = 0
    doc = _Doc(text)
    for _kind, a, b, ident in _events(doc):
        for n, (oa, ob) in enumerate(doc.blocks(a + 1, b, "option"), start=1):
            count += 1
            inserts.append((oa + 1, f' if = {{ limit = {{ has_country_flag = {WATCH_FLAG} }} '
                                    f'log = "LLMB|v5|event|id={ident}|opt={n}|tag=[ROOT.GetTag]" }}'))
            if ident not in answered:
                continue
            mods = "".join(
                f" modifier = {{ add = {WIN} tag = {t} has_country_flag = {option_flag(ident, n)} }}"
                f" modifier = {{ factor = 0 tag = {t} has_country_flag = {flag(ident)}"
                f" NOT = {{ has_country_flag = {option_flag(ident, n)} }} }}"
                for t in sorted(answered[ident]))
            chance = doc.blocks(oa + 1, ob, "ai_chance")
            if chance:
                # Every block: GOE_RAJ.46 has two per option, and which one the game reads is
                # not known; a block it ignores is harmless.
                inserts += [(close, mods + " ") for _open, close in chance]
            else:
                inserts.append((ob, f" ai_chance = {{ factor = 1{mods} }} "))
    parts, last = [], 0
    for at, piece in sorted(inserts, key=lambda item: item[0]):
        parts += [text[last:at], piece]
        last = at
    return "".join(parts) + text[last:], count


def header(tags) -> str:
    """The first line of a patched file: the AI countries whose answers are in it."""
    return f"{HEADER} tags={','.join(sorted(tags)) or '-'}\n"


def owner(path: Path) -> str | None:
    """``""`` for a patched event file of ours (one copy serves every AI country: the answers are
    keyed on each country's own flags), None for any other file."""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            first = handle.readline()
    except OSError:
        return None
    return "" if first.startswith(HEADER) else None


def mod_files(index, answered, refused: list[str], tags=()) -> dict[str, str]:
    """The patched event files: every event file of the playset, the options of the events in
    ``answered`` (event id -> the AI countries answering it) weighted by those countries' flags."""
    if index is None or not hasattr(index, "playset"):
        return {}
    out = {}
    for path in files(index):
        try:
            text, events = _read(path)
            mine = {e.id: answered[e.id] for e in events if e.id in answered}
            patched, count = patch(text, mine)
        except (OSError, ValueError) as exc:
            refused.append(f"events: {path.name} could not be patched ({exc}); its events are "
                           "answered by the game's AI and not reported")
            continue
        if count:
            out[f"events/{path.name}"] = header(tags) + patched
    return out


ANSWERS_FILE = "llmb_event_answers.json"


class BookError(Exception):
    """The answers book exists but cannot be read: writing over it would erase other countries'
    answers, so the install stops and says so."""


@contextlib.contextmanager
def _locked(mod_dir: Path, wait: float = 120.0, stale: float = 300.0):
    """An inter-process lock on the mod's event files: every AI helper is its own process
    (play_session.start_helpers), so a thread lock is not enough (review 12-16). A lock file
    older than ``stale`` seconds is a crashed holder's and is broken."""
    mod_dir.mkdir(parents=True, exist_ok=True)
    lock = mod_dir / ".llmb_events.lock"
    deadline = time.monotonic() + wait
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > stale:
                    lock.unlink()
                    continue
            except OSError:
                continue
            if time.monotonic() > deadline:
                raise TimeoutError(f"{lock} is held by another process") from None
            time.sleep(0.2)
    try:
        yield
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def _write(path: Path, data: bytes) -> None:
    """Whole or not at all: the game must never read a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".llmb-tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _book(path: Path) -> dict[str, dict[str, int]]:
    try:
        data = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise BookError(f"{path.name} could not be read ({exc})") from exc
    try:
        book = json.loads(data)
    except ValueError as exc:
        raise BookError(f"{path.name} is not valid JSON ({exc})") from exc
    if not isinstance(book, dict) or not all(isinstance(v, dict) for v in book.values()):
        raise BookError(f"{path.name} is not a book of answers")
    return book


def install(mod_dir: Path, index, tag: str, answers: dict[str, int], refused: list[str]) -> list[Path]:
    """Write the patched event files for every AI country's answers: ``tag``'s new ones and those
    the other countries' plans left in ``ANSWERS_FILE``. Files of ours no longer produced go; a
    file whose bytes are unchanged is not rewritten; every write is atomic, under a lock that
    holds across processes."""
    mod_dir = Path(mod_dir)
    with _locked(mod_dir):
        book_path = mod_dir / ANSWERS_FILE
        book = _book(book_path)
        book[tag.upper()] = {k: int(v) for k, v in answers.items()}
        answered: dict[str, set[str]] = {}
        for who, chosen in book.items():
            for event in chosen:
                answered.setdefault(event, set()).add(who)
        texts = mod_files(index, answered, refused, tags=book.keys())
        if not texts:
            return []
        event_dir = mod_dir / "events"
        for old in sorted(event_dir.glob("*.txt")) if event_dir.exists() else []:
            if owner(old) == "" and f"events/{old.name}" not in texts:
                old.unlink(missing_ok=True)
        written = []
        for rel, text in texts.items():
            path = mod_dir / rel
            if path.exists() and owner(path) is None:
                refused.append(f"events: {path.name} in the mod is not ours, so it was left alone")
                continue
            data = text.encode("utf-8")
            try:
                if path.exists() and path.read_bytes() == data:
                    continue
            except OSError:
                pass
            _write(path, data)
            written.append(path)
        _write(book_path, json.dumps(book, indent=1, sort_keys=True).encode("utf-8"))
        return written


def uninstall(mod_dir: Path, tag: str | None = None) -> list[Path]:
    """Take ``tag``'s answers out of the book (every country's, without a tag). The patched files
    go when no country is left; otherwise they stay until the next install rewrites them without
    ``tag``'s events. Its answers stop at once either way: the modifiers name the country."""
    mod_dir = Path(mod_dir)
    if not mod_dir.exists():
        return []
    with _locked(mod_dir):
        book_path = mod_dir / ANSWERS_FILE
        try:
            book = _book(book_path)
        except BookError:
            if tag:      # the other countries' answers are in there: never write over them
                raise
            book = {}    # removing everything: the book goes too
        if tag:
            book.pop(tag.upper(), None)
        if tag and book:
            _write(book_path, json.dumps(book, indent=1, sort_keys=True).encode("utf-8"))
            return []
        gone = [p for p in sorted((mod_dir / "events").glob("*.txt")) if owner(p) == ""]
        if book_path.exists():
            gone.append(book_path)
        for path in gone:
            path.unlink(missing_ok=True)
        return gone


def answer_script(event_id: str, chosen: int, options: int) -> list[str]:
    """The effect lines that make the AI take option ``chosen`` of ``event_id``."""
    lines = [f"clr_country_flag = {option_flag(event_id, n)}"
             for n in range(1, options + 1) if n != chosen]
    return lines + [f"set_country_flag = {flag(event_id)}",
                    f"set_country_flag = {option_flag(event_id, chosen)}"]


def resolve(event: Event, choice) -> int | None:
    """An option number from the model's choice: a number from 1, or the option's name."""
    if isinstance(choice, bool):
        return None
    if isinstance(choice, int) or (isinstance(choice, str) and choice.strip().isdigit()):
        n = int(choice)
        return n if 1 <= n <= len(event.options) else None
    for option in event.options:
        if option.name and isinstance(choice, str) and option.name == choice.strip():
            return option.n
    return None


# --- what the player reads --------------------------------------------------------------


def describe(event: Event, loc: dict[str, str]) -> dict:
    def say(key):
        return _clean(loc.get(key, "")) if key else ""

    return {
        "id": event.id, "title": say(event.title) or event.title, "text": say(event.desc)[:800],
        "kind": event.kind, "hidden": event.hidden,
        "fires": "only when another script triggers it" if event.triggered_only
        else f"on its own when: {event.trigger or '(always)'}",
        "options": [{"option": o.n, "name": say(o.name) or o.name, "script": o.script}
                    for o in event.options],
    }


def _clean(text: str) -> str:
    text = re.sub(r"§.", "", text.replace("§!", ""))
    text = re.sub(r"\[[^\]]*\]|\$[^$]*\$", "...", text).replace("\\n", " ")
    return " ".join(text.split())


class Events:
    """The event screens for one country: ``view`` answers the ``event`` look, ``line`` turns a
    game.log event line into news."""

    def __init__(self, index, tag: str):
        self.index, self.tag = index, tag.upper()
        self._catalog: dict[str, Event] | None = None
        self._loc: dict[str, str] = {}

    @property
    def catalog(self) -> dict[str, Event]:
        if self._catalog is None:
            self._catalog = catalog(self.index) if self.index is not None else {}
        return self._catalog

    def _texts(self, events) -> dict[str, str]:
        keys = {k for e in events for k in [e.title, e.desc, *(o.name for o in e.options)] if k}
        missing = keys - set(self._loc)
        if missing and self.index is not None:
            from .pathchoice import _localisation

            found = _localisation(self.index, missing)
            self._loc.update({k: found.get(k, "") for k in missing})
        return self._loc

    def about(self, tag: str) -> list[Event]:
        """Events written for ``tag``: its tag in the event's trigger or options."""
        word = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(tag.upper())}(?![A-Za-z0-9_])")
        return [e for e in self.catalog.values()
                if word.search(e.trigger) or any(word.search(o.script) for o in e.options)]

    def view(self, ident: str | None) -> dict:
        if ident and ident in self.catalog:
            event = self.catalog[ident]
            return {"view": "event", **describe(event, self._texts([event]))}
        if ident and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2}", ident) and ident.upper() == ident:
            found = self.about(ident)
        else:
            words = (ident or self.tag).lower()
            found = [e for e in self.catalog.values() if words in e.id.lower()]
            if not found and ident:
                loc = self._texts(self.catalog.values())
                found = [e for e in self.catalog.values()
                         if words in _clean(loc.get(e.title or "", "")).lower()]
            if not ident:
                found = self.about(self.tag)
        loc = self._texts(found)
        listed = [f"{e.id}: {_clean(loc.get(e.title or '', '')) or e.title}"
                  + (" (hidden)" if e.hidden else "") + f" ({len(e.options)} options)"
                  for e in sorted(found, key=lambda e: e.id)]
        return {"view": "event", "id": ident, "count": len(listed), "events": listed[:400],
                "how": "open one with its id for its text and every option's script"}

    def line(self, event_id: str, n: int, tag: str) -> str:
        event = self.catalog.get(event_id)
        if event is None:
            return f"event {event_id}: {tag} took option {n}"
        loc = self._texts([event])
        title = _clean(loc.get(event.title or "", "")) or event_id
        option = next((o for o in event.options if o.n == n), None)
        name = _clean(loc.get(option.name or "", "")) if option else ""
        who = "you" if tag == self.tag else tag
        return (f"event '{title}' ({event_id}): {who} took option {n}"
                + (f" '{name}'" if name else ""))
