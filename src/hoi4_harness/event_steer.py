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
launch. While the game runs an answer goes live instead (parity 2c, docs/events.md): the same
copies carry steer_patch's variable gate on every option's ``ai_chance`` (:func:`compose`; an
option without one gets ``ai_chance = { factor = 1 <gate> }``, the game's default, #451), the
harness posts ``steer_patch.want`` on the option rows (:func:`live_orders`), taking an option
clears them (:func:`live_patch`), and the alerts list the windows open and the events announced
(:func:`alert_lines`). An option whose own ``trigger`` fails cannot be taken, and the game's AI
then picks among the rest by their weights times 0, which is the first one it can take.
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

from .loctext import strip_codes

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
    #: The same, not cut at 1500 characters (the live answer reads its trigger and chains).
    full: str = ""

    @property
    def whole(self) -> str:
        return self.full or self.script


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


#: ``_Doc(text, strict=EDGES)``: the end-of-file imbalances the game is seen to read (#914).
EDGES = "edges"


class _Doc:
    """One script file's brace structure, found in a single regex pass (comments and strings
    skipped), so blocks and values are looked up by depth instead of scanned character by
    character: the game's 127 event files took 45 s with focus_steer's scanner."""

    def __init__(self, text: str, strict: bool | str = True):
        """``strict``: unbalanced braces raise (a file we write back must be understood whole);
        False: as the game reads, a stray ``}`` is skipped and an unclosed block ends at the
        end of the file (vanilla common/ideas/SOV.txt has one ``{`` too many). :data:`EDGES`:
        only the two cases where that reading is not a guess (#914), raising on any other: a
        stray ``}`` with nothing after it but more of them and comments (vanilla
        TSR_lingguang_incident_joint_branch.txt), and one top-level block left open at the end
        of the file (vanilla navy_submarine_doctrines.txt), which the game closes there."""
        self.text = text
        self.close: dict[int, int] = {}
        self.depth_at: dict[int, int] = {}          # open brace -> depth inside it
        self.marks: list[int] = []                   # every brace position, in order
        self.after: list[int] = []                   # depth just after that brace
        self.comments: list[tuple[int, int]] = []
        stack: list[int] = []
        edges = strict == EDGES
        for m in _LEX.finditer(text):
            tok = m.group()
            if tok == "{":
                stack.append(m.start())
                self.depth_at[m.start()] = len(stack)
            elif tok == "}":
                if not stack:
                    if edges and _COMMENT.sub("", text[m.end():]).strip(" \t\r\n}\ufeff") == "":
                        continue                     # a stray } at the very end: skipped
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
        if stack and strict and not (edges and len(stack) == 1):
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
    events = _events_of(path, text)
    _CACHE[str(path)] = (key, text, events)
    return text, events


def _events_of(path: Path, text: str | None = None) -> list[Event]:
    """:func:`scan` of the file at ``path``, from the disk cache when the file is unchanged
    (#823: every start scanned every event file of the playset)."""
    from . import gencache

    def run():
        body = text if text is not None else path.read_text(encoding="utf-8-sig", errors="replace")
        return scan(body, path.name)

    return gencache.of_file("event_scan", path, run, path.name)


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
            body = _flat(text[oa + 1:ob], 10 ** 9)
            short = body if len(body) <= 1500 else body[:1500].rsplit(" ", 1)[0] + " ..."
            opts.append(Option(n, doc.value(oa + 1, ob, "name"), short, body))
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
            for event in _events_of(path):
                out[event.id] = event
        except (OSError, ValueError):
            continue
    from . import gencache

    gencache.flush()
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


def live_patch(text: str, rows: dict[str, int]) -> tuple[str, int]:
    """``text`` (event_steer's patched copy) with what live answers need (parity 2c):

    * every event a player sees (not ``hidden``) logs :data:`OPEN_LOG` in its ``immediate``
      (one is added when the event has none) for a watching country: the window is open from that
      line until the option line, as a player sees it pending;
    * every option of an event with a gated option (``rows``: steer_patch's ``"<event>#<n>" ->
      row``) clears each gated option's variable when it is taken, so a live answer is spent when
      the window it answered closes and the next firing is the game's own again.

    Returns the text and the number of events given an open line."""
    doc = _Doc(text)
    inserts: list[tuple[int, str]] = []
    count = 0
    for _kind, a, b, ident in _events(doc):
        options = doc.blocks(a + 1, b, "option")
        gated = [rows[f"{ident}#{n}"] for n in range(1, len(options) + 1) if f"{ident}#{n}" in rows]
        if gated:
            # hidden_effect: the person's own windows come from the same copies, and an option's
            # tooltip lists its effects; nothing of ours may show there.
            clears = (" hidden_effect = {"
                      + "".join(f" clear_variable = {VARIABLE_PREFIX}{r}" for r in gated) + " }")
            inserts += [(oa + 1, clears) for oa, _ob in options]
        if doc.value(a + 1, b, "hidden") == "yes":
            continue
        line = (f' if = {{ limit = {{ has_country_flag = {WATCH_FLAG} }} '
                f'log = "{OPEN_LOG.format(id=ident)}" }}')
        immediate = doc.blocks(a + 1, b, "immediate")
        if immediate:
            inserts.append((immediate[0][0] + 1, line))
        else:
            inserts.append((b, f" immediate = {{{line} }} "))
        count += 1
    parts, last = [], 0
    for at, piece in sorted(inserts, key=lambda item: item[0]):
        parts += [text[last:at], piece]
        last = at
    return "".join(parts) + text[last:], count


#: The variable steer_patch gates an event option on (steer_patch.variable("event", row)).
VARIABLE_PREFIX = "llmb_w_event_"
#: The line an event logs when it opens for a watching country (``immediate``).
OPEN_LOG = "LLMB|v5|evopen|id={id}|tag=[ROOT.GetTag]"


def gate_rows(index, refused: list[str] | None = None) -> dict[str, dict[str, int]]:
    """steer_patch's steerable event rows by copy path: ``{"events/x.txt": {"<event>#<n>": row}}``.
    Empty (and a note in ``refused``) when the playset's catalog cannot be built: the copies are
    then written without gates and live answers are refused."""
    try:
        from . import steer_patch

        out: dict[str, dict[str, int]] = {}
        for item in steer_patch.items(index, "event"):
            if item.steerable:
                out.setdefault(item.file, {})[item.id] = item.row
        return out
    except Exception as exc:  # noqa: BLE001 - the event lines and plan answers must still go in
        if refused is not None:
            refused.append(f"events: the option weights could not be numbered ({type(exc).__name__}: "
                           f"{exc}); event answers work only through the plan, not live")
        return {}


def compose(text: str, answered, rows: dict[str, int]) -> tuple[str, int]:
    """One copy of an event file for both patchers (docs/steer-patch.md: two whole-file copies of
    one path cannot both load): event_steer's option lines and plan answers (:func:`patch`), the
    live lines (:func:`live_patch`), then steer_patch's gate on every steerable option in ``rows``
    (``steer_patch.patch_text``, which finds the options by id). Returns the text and the number of
    options event_steer patched."""
    patched, count = patch(text, answered)
    if rows:
        from . import steer_patch

        patched, _ = live_patch(patched, rows)
        patched, _ = steer_patch.patch_text("event", patched, rows)
    else:
        patched, _ = live_patch(patched, {})
    return patched, count


def _compose_cached(path: Path, answered, rows: dict[str, int]) -> tuple[str, int]:
    """:func:`compose` of the file at ``path`` through the disk cache (#823): a file nobody
    answers composes alike for every country and every start, so only the files whose answers
    changed are composed again."""
    from . import gencache

    return gencache.of_file("event_compose", path, lambda: compose(_read(path)[0], answered, rows),
                            {k: sorted(v) for k, v in answered.items()}, rows)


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
    rows = gate_rows(index, refused)
    for path in files(index):
        try:
            events = _events_of(path)
            mine = {e.id: answered[e.id] for e in events if e.id in answered}
            patched, count = _compose_cached(path, mine, rows.get(f"events/{path.name}", {}))
        except (OSError, ValueError) as exc:
            refused.append(f"events: {path.name} could not be patched ({exc}); its events are "
                           "answered by the game's AI and not reported")
            continue
        if count:
            out[f"events/{path.name}"] = header(tags) + patched
    from . import gencache

    gencache.flush()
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


@dataclass
class Prepared:
    """The event files composed outside every lock (:func:`prepare`), from a copy of the answers
    book; :func:`install` uses them when the book is still that copy."""
    book: dict
    texts: dict[str, str]
    refused: list[str]


def _answered(book: dict) -> dict[str, set[str]]:
    answered: dict[str, set[str]] = {}
    for who, chosen in book.items():
        for event in chosen:
            answered.setdefault(event, set()).add(who)
    return answered


def _with(book: dict, tag: str, answers: dict[str, int]) -> dict:
    book = dict(book)
    book[tag.upper()] = {k: int(v) for k, v in answers.items()}
    return book


def prepare(mod_dir: Path, index, tag: str, answers: dict[str, int]) -> Prepared | None:
    """Compose the event files for ``install`` without holding a lock. Composing every event
    file of the playset is pure Python and took 36 s offline and over 8 minutes inside a busy
    responder (12-27 rig run), so done under the mod's shared install lock it held every other
    country's live install (a restarted responder) that long. None when the book cannot be read
    (install then reads it under its lock and says why)."""
    try:
        book = _with(_book(Path(mod_dir) / ANSWERS_FILE), tag, answers)
    except BookError:
        return None
    refused: list[str] = []
    return Prepared(book, mod_files(index, _answered(book), refused, tags=book.keys()), refused)


def install(mod_dir: Path, index, tag: str, answers: dict[str, int], refused: list[str],
            prepared: Prepared | None = None) -> list[Path]:
    """Write the patched event files for every AI country's answers: ``tag``'s new ones and those
    the other countries' plans left in ``ANSWERS_FILE``. Files of ours no longer produced go; a
    file whose bytes are unchanged is not rewritten; every write is atomic, under a lock that
    holds across processes. ``prepared`` (:func:`prepare`) is used when the book under the lock
    is the one it was composed from; else the files are composed again here."""
    mod_dir = Path(mod_dir)
    with _locked(mod_dir):
        book_path = mod_dir / ANSWERS_FILE
        book = _with(_book(book_path), tag, answers)
        if prepared is not None and prepared.book == book:
            texts = prepared.texts
            refused.extend(prepared.refused)
        else:
            texts = mod_files(index, _answered(book), refused, tags=book.keys())
        if not texts:
            return []
        event_dir = mod_dir / "events"
        for old in sorted(event_dir.glob("*.txt")) if event_dir.exists() else []:
            if owner(old) == "" and f"events/{old.name}" not in texts:
                old.unlink(missing_ok=True)
        written = []
        for rel, text in texts.items():
            path = mod_dir / rel
            if path.exists() and owner(path) is None and not _steer_copy(path):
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


def _steer_copy(path: Path) -> bool:
    """steer_patch wrote ``path`` (its event copy for the countries' tables): ours composes the
    same gates (:func:`compose`), so it takes the path over instead of leaving the gates without
    the option lines."""
    try:
        from . import steer_patch

        return steer_patch.owned(path)
    except Exception:  # noqa: BLE001
        return False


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


def describe(event: Event, loc: dict[str, str], words=None, *, met: bool = True) -> dict:
    """An event as a player reads it (#1314): its title, its text once its window has opened
    (``met``), and each option's name and what it does in the option's tooltip words, without
    hidden_effect and the AI's ai_chance. Without ``met``, what a tooltip that announces the
    event shows: its title and options."""
    def say(key):
        return _clean(loc.get(key, "")) if key else ""

    out = {"id": event.id, "title": say(event.title) or event.title}
    if met:
        out["text"] = say(event.desc)[:800]
    out.update({
        "kind": event.kind,
        "fires": "only when another script triggers it" if event.triggered_only
        else f"on its own when: {event.trigger or '(always)'}",
        "options": [_option(o, say, words) for o in event.options],
    })
    return out


def _option(option: Option, say, words) -> dict:
    out = {"option": option.n, "name": say(option.name) or option.name,
           "effects": (words.of_script(option.whole, full=True) if words is not None else "")
           or "(no effect shown)"}
    trigger = _option_trigger(option)
    if trigger:
        # a window shows an option only while its trigger holds: the answer must be one of those
        out["only_if"] = trigger
    return out


def _option_trigger(option: Option) -> str:
    from .modcontext import script as P

    try:
        nodes = P.parse(option.whole)
    except Exception:  # noqa: BLE001 - unreadable: no condition shown
        return ""
    block = next((v for k, _o, v in nodes if k == "trigger" and isinstance(v, list)), None)
    return P.readable(block, limit=6, width=200) if block else ""


def _clean(text: str) -> str:
    text = strip_codes(text)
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

    @staticmethod
    def _tags_required(event: Event) -> set[str]:
        """The tags the event's own trigger requires (``tag = X``, ``original_tag = X``)."""
        return set(_TAG_TEST.findall(event.trigger or ""))

    def met(self, ident: str) -> bool:
        """The event's window opened for this country, it answered it, or a tooltip of an option
        it took announced it (game.log, :class:`Windows`)."""
        w = _WINDOWS.get(self.tag)
        if w is None:
            return False
        return ident in w.open or ident in w.expected or any(e == ident for _d, e, _n in w.taken)

    def seen(self, event: Event) -> bool:
        """Whether a person in this seat can meet the event (#1314). Never a hidden one (it
        shows no window), nor one whose own trigger requires another country's tag (``tag = ITA``:
        only Italy gets it). Kept: news events, events whose window opened or that a tooltip
        announced, the country's own, and events another script sends (no tag test of their
        own: they may come to anyone, as an answer to this country's request does)."""
        if event.hidden:
            return False
        if self.met(event.id) or event.kind == "news_event":
            return True
        required = self._tags_required(event)
        return not required or self.tag in required

    def view(self, ident: str | None, known: str | None = None) -> dict:
        """The ``event`` look. ``known``: the caller knows how this country meets the event,
        ``"met"`` (it fired for the country) or ``"announced"`` (a tooltip of the country's own
        focus or option names it), which the game.log window may not have recorded."""
        words = None
        if ident and ident in self.catalog:
            event = self.catalog[ident]
            if event.hidden or (known is None and not self.seen(event)):
                return {"error": f"{ident} is not an event {self.tag} can meet: "
                                 + ("a hidden event shows no window" if event.hidden
                                    else "it is written for other countries")}
            from .effect_words import NUMBERS_NOTE, words_for

            words = words_for(self.index)
            return {"view": "event", **describe(event, self._texts([event]), words,
                                                met=known == "met" or self.met(event.id)),
                    "numbers": NUMBERS_NOTE}
        if ident and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2}", ident) and ident.upper() == ident:
            if ident.upper() != self.tag:
                return {"error": "another country's events are on none of your screens"}
            found = self.about(ident)
        else:
            words_ = (ident or self.tag).lower()
            found = [e for e in self.catalog.values() if words_ in e.id.lower()]
            if not found and ident:
                loc = self._texts(self.catalog.values())
                found = [e for e in self.catalog.values()
                         if words_ in _clean(loc.get(e.title or "", "")).lower()]
            if not ident:
                found = self.about(self.tag)
        found = [e for e in found if self.seen(e)]
        loc = self._texts(found)
        listed = [f"{e.id}: {_clean(loc.get(e.title or '', '')) or e.title}"
                  + f" ({len(e.options)} options)"
                  for e in sorted(found, key=lambda e: e.id)]
        return {"view": "event", "id": ident, "count": len(listed), "events": listed[:400],
                "how": "open one with its id for its options and what each does"}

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


# --- live answers (parity 2c): answer_events through steer_patch's want op ------------------------
#
# The model answers an event that is open in its window or expected: the harness posts
# ``steer_patch.want`` on the event's option rows (``only`` on the chosen option, ``forbid`` on
# the others where that cannot block the choice, ``clear`` on the rest), and the copy clears
# every option's variable when the country takes one (:func:`live_patch`), so the answer is spent
# with the window. The gates only multiply ``ai_chance``: an option whose ``trigger`` fails stays
# unclickable, as for a player, and nothing goes through the console.

#: The model's words for "let the game's AI answer it" (every option's want cleared).
CLEAR_WORDS = ("0", "clear", "ai", "game", "default")

_OPEN = re.compile(r"LLMB\|v\d+\|evopen\|id=(?P<id>[^|\s]+)\|tag=(?P<tag>[A-Z0-9]{3})")
_TAKEN = re.compile(r"LLMB\|v\d+\|event\|id=(?P<id>[^|]+)\|opt=(?P<n>\d+)\|tag=(?P<tag>[A-Z0-9]{3})")
_LOG_DATE = re.compile(r"\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})")
#: ``country_event = X`` / ``news_event = { id = X days = 3 ... }`` in an option's script.
_FIRE = re.compile(r"(?<![A-Za-z0-9_])(country_event|news_event)\s*=\s*"
                   r"(?:\{(?P<body>[^{}]*)\}|(?P<bare>[A-Za-z0-9_.\-]+))")


def _has_trigger(option: Option) -> bool:
    """The option has its own ``trigger`` (a condition a player sees as a greyed-out button)."""
    doc = _Doc(option.whole, strict=False)
    return bool(doc.blocks(0, len(option.whole), "trigger"))


def chains(option: Option) -> list[tuple[str, float, float]]:
    """``(event id, days, up to days)`` for each event the option fires on the country itself that
    its tooltip shows: a ``country_event`` or ``news_event`` at the option's own level or inside
    ``if``/``else``/``random_list`` only. One inside ``hidden_effect`` is not shown; one inside a
    scope block (``POL = { ... }``, ``FROM``, ``every_country``) fires for another country, whose
    window this country never sees and whose weights its answer cannot move (review of #441)."""
    script = option.whole
    doc = _Doc(script, strict=False)
    out = []
    for m in _FIRE.finditer(script):
        if doc.in_comment(m.start()) or not _own_level(doc, script, m.start()):
            continue
        if m.group("bare"):
            out.append((m.group("bare"), 0.0, 0.0))
            continue
        body = m.group("body") or ""
        ident = re.search(r"(?<![A-Za-z0-9_])id\s*=\s*([A-Za-z0-9_.\-]+)", body)
        if not ident:
            continue

        def num(key: str, body: str = body) -> float:
            found = re.search(rf"(?<![A-Za-z0-9_]){key}\s*=\s*(\d+(?:\.\d+)?)", body)
            return float(found.group(1)) if found else 0.0

        days = num("days") + num("hours") / 24 + num("months") * 30
        extra = num("random_days") + (num("random_hours") + num("random")) / 24
        out.append((ident.group(1), days, days + extra))
    return out


#: Blocks a fire may sit in and still be the option's own country's, shown in its tooltip.
_OWN_BLOCKS = frozenset({"if", "else", "else_if", "random_list", "random", "limit"})
_KEY_BEFORE = re.compile(r"([A-Za-z0-9_.\-:@]+)\s*=\s*$")


def _own_level(doc: _Doc, script: str, pos: int) -> bool:
    """Every block around ``pos`` is one of :data:`_OWN_BLOCKS` or a ``random_list`` weight."""
    for brace, close in doc.close.items():
        if brace < pos < close:
            key = _KEY_BEFORE.search(script, max(0, brace - 80), brace)
            name = key.group(1) if key else ""
            if name not in _OWN_BLOCKS and not name.replace(".", "").isdigit():
                return False
    return True


def ai_default(event: Event) -> str:
    """What the game's AI leans to without an answer, from each option's ``ai_chance`` base
    (``factor``/``base``); its modifiers depend on the moment and are not evaluated here. An
    option without ``ai_chance`` weighs the game's default, 1 (docs/steer-patch.md, #451)."""
    weights: list[float | None] = []
    conditional = written = False
    for option in event.options:
        doc = _Doc(option.whole, strict=False)
        found = doc.blocks(0, len(option.whole), "ai_chance")
        if not found:
            weights.append(1.0)
            continue
        a, b = found[0]
        base = doc.value(a + 1, b, "base") or doc.value(a + 1, b, "factor")
        conditional = conditional or "modifier" in option.whole[a:b]
        try:
            weights.append(float(base) if base is not None else 1.0)
            written = True
        except ValueError:
            weights.append(None)
    known = [(w, i + 1) for i, w in enumerate(weights) if w is not None]
    if not written or not known:
        return ("the game's AI: no weights written, so each option it can take weighs the default "
                "1 and it picks among them")
    if len(event.options) == 1:
        return "the game's AI: option 1 (the only one)"
    best = max(known)[1]
    shown = "/".join("-" if w is None else f"{w:g}" for w in weights)
    return (f"the game's AI leans to option {best} (base weights {shown}"
            + ("; its conditions can change that)" if conditional else ")"))


@dataclass
class Windows:
    """One country's event window as a player sees it, from game.log (per process): which events
    opened (:data:`OPEN_LOG`) and not yet answered, the options taken, the live answers standing,
    and the chained events the tooltips announced."""
    tag: str
    #: event id -> the game date it opened (no option taken yet).
    open: dict[str, str] = field(default_factory=dict)
    #: (date, event id, option) taken, newest last (at most 40).
    taken: list[tuple[str, str, int]] = field(default_factory=list)
    #: event id -> the option of a live answer standing (posted, the window not yet closed).
    answered: dict[str, int] = field(default_factory=dict)
    #: event id -> (from date, to date, the event and option that announced it).
    expected: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    events: Events | None = None
    date: str = ""

    def bind(self, index) -> Events | None:
        if self.events is None and index is not None:
            self.events = Events(index, self.tag)
        return self.events

    def feed(self, lines, index=None) -> None:
        """New game.log lines (any country's: only this tag's are kept)."""
        for line in lines:
            if "LLMB|" not in line:
                continue
            stamp = _LOG_DATE.search(line)
            if stamp:
                day = f"{int(stamp.group(1)):04d}-{int(stamp.group(2)):02d}-{int(stamp.group(3)):02d}"
                if self.date and day < _add_days(self.date, -1):
                    # an earlier save was loaded, or a new game: that timeline's windows are gone
                    self.open.clear()
                    self.answered.clear()
                    self.expected.clear()
                self.date = day
            if (m := _OPEN.search(line)) and m["tag"] == self.tag:
                self.open[m["id"]] = self.date
                self.expected.pop(m["id"], None)
            elif (m := _TAKEN.search(line)) and m["tag"] == self.tag:
                ident, n = m["id"], int(m["n"])
                self.open.pop(ident, None)
                self.answered.pop(ident, None)       # the copy cleared its variables (live_patch)
                self.expected.pop(ident, None)
                self.taken = (self.taken + [(self.date, ident, n)])[-40:]
                self._announce(ident, n, index)

    def _announce(self, ident: str, n: int, index) -> None:
        events = self.bind(index)
        event = events.catalog.get(ident) if events is not None else None
        option = next((o for o in event.options if o.n == n), None) if event else None
        if option is None or event.hidden or not self.date:
            # a hidden event's option has no button, so its chains were never announced
            return
        for target, low, high in chains(option):
            found = events.catalog.get(target)
            if found is None or found.hidden:
                continue
            self.expected[target] = (_add_days(self.date, low), _add_days(self.date, high),
                                     f"{ident} option {n}")


def _add_days(day: str, days: float) -> str:
    from .game_calendar import from_number, ymd_number

    try:
        y, m, d = (int(x) for x in day.split("-"))
        return from_number(ymd_number(y, m, d) + round(days))
    except (ValueError, OverflowError):
        return day


_WINDOWS: dict[str, Windows] = {}
_TAG_TEST = re.compile(r"(?<![A-Za-z0-9_])(?:original_)?tag\s*=\s*([A-Z][A-Z0-9]{2})(?![A-Za-z0-9_])")


def windows(tag: str) -> Windows:
    """The per-process window of ``tag`` (fed by world_file.WorldFile.on_log_lines)."""
    tag = str(tag).upper()
    found = _WINDOWS.get(tag)
    if found is None:
        found = _WINDOWS[tag] = Windows(tag)
    return found


class LiveRefused(ValueError):
    """An event answer that cannot go live: the message says why, for the model."""


def _gated(item) -> bool:
    """The installed mod's copy of ``item``'s file gates its row (steer_patch's or ours)."""
    from . import steer_patch

    mod_dir = steer_patch._BOUND.get("installed")
    if not mod_dir:
        return False
    path = Path(str(mod_dir)) / item.file
    try:
        stat = path.stat()
    except OSError:
        return False
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    held = _GATED.get(key)
    if held is None:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        # Only our composed copy: steer_patch's own event copy has the gates but not the clears
        # (live_patch), so an answer there would never be spent.
        held = frozenset(int(r) for r in re.findall(r"check_variable = \{ llmb_w_event_(\d+) = 1 \}", text)
                         ) if text.startswith(HEADER) else frozenset()
        if len(_GATED) > 256:
            _GATED.clear()
        _GATED[key] = held
    return item.row in held


_GATED: dict[tuple, frozenset] = {}


def plan_wants(index, event: Event, choice) -> tuple[list[tuple[object, str]], str]:
    """``([(steer_patch.Item, step)], note)`` answering ``event`` with ``choice`` live, or
    LiveRefused. Every steerable option of the event gets a step, so an earlier answer is
    overwritten whole: the chosen option ``only``; the others ``forbid`` when the chosen option
    has no ``trigger`` (it can always be clicked, so forbidding the rest cannot leave the window
    without a choice), else ``clear`` (if its condition fails the game's AI picks among the rest
    by its own weights, as it would for a player who cannot click it). A choice in
    :data:`CLEAR_WORDS` clears every option: the game's AI answers."""
    from . import steer_patch

    if event.hidden:
        raise LiveRefused(f"{event.id} is a hidden event: it shows no window, so there is nothing "
                          "to answer")
    items = [steer_patch.lookup(index, "event", f"{event.id}#{o.n}") for o in event.options]
    steerable = [i for i in items if i is not None and i.steerable]
    if not steerable:
        why = next((i.why for i in items if i is not None and i.why), "its file was not read")
        raise LiveRefused(f"{event.id}: none of its options can be weighed live ({why}), so the "
                          "game's AI answers it")
    missing = [i for i in steerable if not _gated(i)]
    if missing:
        raise LiveRefused(f"{event.id}: the event weights in this game's mod do not answer to live "
                          "orders (the copy of " + missing[0].file + " has no gate); the plan "
                          "carries the answer from the next launch")
    if str(choice).strip().lower() in CLEAR_WORDS:
        return [(i, "clear") for i in steerable], "the game's AI answers it"
    n = resolve(event, choice)
    if n is None:
        raise LiveRefused(f"{event.id} has no option {choice!r} (it has {len(event.options)}, "
                          "numbered from 1)")
    chosen = items[n - 1]
    option = event.options[n - 1]
    others = [i for i in steerable if i is not chosen]
    if chosen is not None and chosen.steerable:
        if _has_trigger(option):
            return ([(chosen, "only")] + [(i, "clear") for i in others],
                    f"option {n} has a condition: while it fails the button is greyed out and the "
                    "game's AI picks among the rest by its own weights")
        return [(chosen, "only")] + [(i, "forbid") for i in others], ""
    # The chosen option has no row: since #451 an option without ai_chance gets one (the game's
    # default, docs/steer-patch.md), so this is a single-value ai_chance or an unread file.
    # Forbidding the others could leave every option at 0 and the AI on the first one it can take
    # (review of #441), so nothing is posted.
    why = chosen.why if chosen is not None and chosen.why else "it has no row in the weight table"
    raise LiveRefused(f"{event.id} option {n} cannot be weighed live ({why}), so it cannot be "
                      "answered live; the plan carries it from the next launch")


def live_orders(order: dict, index, tag: str) -> tuple[list[dict], list[str]]:
    """An ``answer_events`` order as ``steer_patch.want`` posts: ``([{"name": "answer_events",
    "arguments": {"kind", "row", "step"}}], notes)``, or LiveRefused naming the first event that
    cannot be answered live (nothing is posted for any of them then)."""
    from . import steer_patch

    if not steer_patch.bound():
        raise LiveRefused("the event weights (steer_patch) are not installed in this game's mod, so "
                          "event answers cannot go live")
    chosen = (order.get("arguments") or {}).get("events")
    if not isinstance(chosen, dict) or not chosen:
        raise LiveRefused('answer_events takes {"events": {"event id": option number or name}}')
    known = catalog_for(index)
    posts, notes = [], []
    for ident, choice in chosen.items():
        event = known.get(str(ident))
        if event is None:
            raise LiveRefused(f"there is no country or news event {ident!r}")
        wants, note = plan_wants(index, event, choice)
        for item, step in wants:
            posts.append({"name": "answer_events",
                          "arguments": steer_patch.want_args(index, "event", item.id, step)})
        if note:
            notes.append(f"{event.id}: {note}")
    return posts, notes


_CATALOGS: dict[int, tuple[object, dict[str, Event]]] = {}


def catalog_for(index) -> dict[str, Event]:
    """:func:`catalog`, once per index."""
    held = _CATALOGS.get(id(index))
    if held is not None and held[0] is index:
        return held[1]
    found = catalog(index) if index is not None and hasattr(index, "playset") else {}
    _CATALOGS[id(index)] = (index, found)
    return found


def record_answer(tag: str, order: dict, index) -> None:
    """A live answer went in: the alerts show it until its window closes."""
    w = windows(tag)
    for ident, choice in ((order.get("arguments") or {}).get("events") or {}).items():
        event = catalog_for(index).get(str(ident))
        if event is None:
            continue
        if str(choice).strip().lower() in CLEAR_WORDS:
            w.answered.pop(event.id, None)
        elif (n := resolve(event, choice)) is not None:
            w.answered[event.id] = n


# --- the alert strip -------------------------------------------------------------------------------


def _options_text(event: Event, loc: dict[str, str]) -> str:
    parts = []
    for o in event.options:
        name = _clean(loc.get(o.name or "", "")) if o.name else ""
        parts.append(f"{o.n} '{name[:60]}'" if name else str(o.n))
    return ", ".join(parts)


#: Days past an announced event's last date before the alerts stop expecting it.
EXPECTED_GRACE_DAYS = 7


def alert_lines(c, limit: int = 4) -> list[str]:
    """The alert strip's event lines for world_file.alerts: the windows open now (as a player sees
    them pending) and the events the tooltips of the options taken announced (scheduled in the
    save as ``delayed_event`` or due from the log), each with its options, the game's AI default
    and the standing live answer. Hidden events never appear; an event scheduled by something a
    player could not read is not listed (fog: save_events.brief_lines)."""
    tag = str(getattr(c, "me", "") or "").upper()
    if not tag:
        return []
    w = windows(tag)
    events = w.bind(getattr(c, "index", None))
    if events is None or not events.catalog:
        return []
    out: list[str] = []
    shown = [(day, ident) for ident, day in w.open.items()
             if ident in events.catalog and not events.catalog[ident].hidden]
    for day, ident in sorted(shown, reverse=True)[:limit]:
        event = events.catalog[ident]
        loc = events._texts([event])
        title = _clean(loc.get(event.title or "", "")) or ident
        answer = w.answered.get(ident)
        out.append(f"event window open since {day}: '{title}' ({ident}): options "
                   f"{_options_text(event, loc)}; {ai_default(event)}; "
                   + (f"your live answer: option {answer}" if answer
                      else "answer it with answer_events"))
    # Expired: an announced event that has not come days after its last date (its trigger
    # failed, or the line was missed) is dropped, so it cannot crowd out the real ones.
    stale = _add_days(w.date, -EXPECTED_GRACE_DAYS) if w.date else ""
    for ident in [k for k, v in w.expected.items() if stale and v[1] < stale]:
        w.expected.pop(ident, None)
    due = dict(w.expected)
    # The save dates only what this country's own option tooltips announced (fog: a scheduled
    # event queued by a focus, a decision or a hidden effect is never listed).
    save_days = _scheduled(c, tag) if due else {}
    for ident, days in save_days.items():
        if ident in due:
            day = _add_days(getattr(c, "save_date", "") or w.date, days)
            due[ident] = (day, day, due[ident][2])
    upcoming = sorted((v[0], k, v) for k, v in due.items()
                      if k in events.catalog and not events.catalog[k].hidden and k not in w.open)
    for _day, ident, (low, high, source) in upcoming[:limit]:
        event = events.catalog[ident]
        loc = events._texts([event])
        title = _clean(loc.get(event.title or "", "")) or ident
        when = low if low == high else f"{low} to {high}"
        answer = w.answered.get(ident)
        out.append(f"event expected {when} (announced by {source}): '{title}' ({ident}): options "
                   f"{_options_text(event, loc)}; {ai_default(event)}; "
                   + (f"your live answer: option {answer}" if answer
                      else "you can answer it ahead with answer_events"))
    return out


def _scheduled(c, tag: str) -> dict[str, int]:
    """``event id -> days left`` of the country's ``delayed_event`` blocks in the newest save."""
    observer = getattr(c, "observer", None)
    world = getattr(observer, "world", None) if observer is not None else None
    path = getattr(world, "path", None) if world is not None else None
    if path is None:
        return {}
    try:
        from . import save_events
        from .world import _save_text

        return dict(save_events.delayed(_save_text(path), tag))
    except Exception:  # noqa: BLE001 - the log's announcement stands without the save
        return {}
