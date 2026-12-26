"""The world file (world_file.py) as a view of the baked player, kept current in the background.

``world`` without an id is the world file's INDEX.md (the date, how old the save is, alerts, what
changed since the model last looked, one line per file); ``id=<file>`` is that file
(``world/wars.md``, ``wars``, ``GER`` or ``Germany`` for a country page, ``<file>#2`` for its
second page); ``id=find:<words>`` lists the lines of every file that contain them.

The tree is built by one daemon thread per (country, person, save folder), started the first
time the view or the header asks for it. The thread rebuilds only when the newest save or
game.log changed since its last pass (a full build of a new save takes 40 to 80 s on a 65 MB
save; a log-only pass about 1.5 s), so a look never waits for a build: before the first build
finishes the view says so.

It shows what world_file.py shows: the country's own screens in full, and other countries as
the game shows them (public diplomacy, and their army, industry and politics through the
reader's intel bands). It adds nothing of its own to what a player could see.
"""

from __future__ import annotations

import copy
import os
import threading
import time
from pathlib import Path

from . import hooks

#: Seconds between two checks of the save folder and game.log.
POLL_SECONDS = 30.0
#: A look at one file is cut to this many characters (the file's own pages are 12,000).
VIEW_CHARS = 14000


def default_out_dir(tag: str, player: str) -> Path:
    """Where the tree is written: $HOI4_WORLD_FILE_DIR, else the user's cache folder. Never the
    game's folders (the save folder and the mod folder are the game's)."""
    if os.environ.get("HOI4_WORLD_FILE_DIR"):
        base = Path(os.environ["HOI4_WORLD_FILE_DIR"])
    elif os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        base = Path(os.environ["LOCALAPPDATA"]) / "hoi4-harness" / "world"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "hoi4-harness" / "world"
    return base / f"{tag.upper()}-vs-{(player or 'none').upper()}"


class Builder:
    """One world file and the thread that keeps it current.

    ``shared`` (how ``builder`` makes it in a game): a build takes the save as the chat already
    read it, the public world from the WorldWatch (``ctx.world``) and the own country from the
    OwnView's observer (``ctx.observer``), and never parses the save itself. While either is
    missing it waits for the next save. Without ``shared`` (a world file on its own) it reads
    through WorldFile.refresh as before."""

    def __init__(self, world, save_dir: Path, log_path: Path | None, poll_seconds: float = POLL_SECONDS,
                 shared: bool = False):
        self.world = world                      # world_file.WorldFile
        self.shared = shared
        #: The newest hooks.ViewContext the watch gave (shared builds read from it).
        self.ctx: hooks.ViewContext | None = None
        self._held = None
        self._ledger: tuple | None = None
        self.save_dir = Path(save_dir)
        self.log_path = Path(log_path) if log_path else None
        self.poll = poll_seconds
        self.error: str | None = None
        self.started_at: float | None = None
        self.built_at: float | None = None
        self._seen: tuple | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def key(self) -> tuple:
        """What a rebuild depends on: the newest save's name, time and size, and game.log's size.
        A save the game is still writing (``*_temp.hoi4``) is not one yet. A shared build depends
        on the save the watch read, not on whatever is newest on disk."""
        from .adapters.savegame import save_files

        if self.shared:
            ctx = self.ctx
            save = Path(ctx.save_path) if ctx is not None and ctx.save_path is not None else None
        else:
            try:
                listed = save_files(self.save_dir)
            except OSError:
                listed = []
            save = listed[0][0] if listed else None
        parts: list = []
        for path in (save, self.log_path):
            try:
                stat = path.stat() if path is not None else None
            except OSError:
                stat = None
            parts.append((str(path), stat.st_mtime, stat.st_size) if stat else None)
        return tuple(parts)

    def step(self) -> bool:
        """One pass: rebuild when the save or the log changed. True when it rebuilt."""
        if self.shared and not self._has_shared():
            return False                      # waits for the watch's next save; never parses
        key = self.key()
        if key == self._seen or key[0] is None:
            return False
        try:
            if self.shared:
                self.world.build(self._sources(self.ctx))
            else:
                self.world.refresh()
            self.error = self.world.error
        except Exception as exc:  # noqa: BLE001 - the builder must never take the chat down
            self.error = f"{type(exc).__name__}: {exc}"
        self._seen = key
        self.built_at = time.time()
        return True

    def _has_shared(self) -> bool:
        ctx = self.ctx
        observer = getattr(ctx, "observer", None) if ctx is not None else None
        return (ctx is not None and ctx.world is not None
                and getattr(observer, "world", None) is not None)

    def _observer(self, observer):
        """The OwnView's observer as it is now, unable to read a save: a look made through it
        (the world file's views) uses the picture already read. One copy per builder, so what it
        remembers between builds (events seen before) carries over."""
        held = self._held
        if held is None or held.__dict__.get("_source") is not observer:
            held = copy.copy(observer)
            held.__dict__["_source"] = observer
            held.refresh = lambda state, held=held: held.world
            self._held = held
        for name in ("world", "_key", "error", "me", "layer", "faction_changes"):
            if name in observer.__dict__:
                held.__dict__[name] = observer.__dict__[name]
        return held

    def _ledger_for(self, ctx, order: list[str]) -> dict:
        """The intel ledger of the save (world_file.read_ledger), from the text the watch read."""
        from . import world as W
        from . import world_full as F
        from .adapters import savegame as sg

        key = (getattr(ctx, "save_key", None) or str(ctx.save_path), tuple(order))
        if self._ledger is not None and self._ledger[0] == key:
            return self._ledger[1]
        block = sg.country_block(ctx.text().replace("\r\n", "\n"), self.world.me)
        items = F._items(F._dig(block, "intel", "intel")) if isinstance(block, dict) else []
        out: dict[str, object] = {}
        for number, entry in enumerate(items):
            if not isinstance(entry, dict) or not entry or not 1 <= number <= len(order):
                continue

            def share(k: str, entry=entry) -> float | None:
                try:
                    return float(entry[k]) / 100.0
                except (KeyError, TypeError, ValueError):
                    return None

            out[order[number - 1]] = W.Intel(civilian=share("civilian"), army=share("army"),
                                             navy=share("navy"), air=share("airforce"))
        self._ledger = (key, out)
        return out

    def _sources(self, ctx):
        """What WorldFile.read loads, from what the chat already read (no save parse)."""
        from . import world_file as WF
        from . import world_public as WP

        wf = self.world
        if wf._names is None:
            wf._names = WP.country_names(wf.game_dir, getattr(wf.index, "playset", None))
        src = WF.Sources(wf.me, wf.player, names=wf._names, index=wf.index)
        src.state = wf._live()
        src.layer = wf.layer
        observer = self._observer(ctx.observer)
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
        src.public = ctx.world
        order = list(getattr(getattr(observer.world, "full", None), "order", []) or [])
        try:
            src.ledger = self._ledger_for(ctx, order) if order else {}
        except Exception as exc:  # noqa: BLE001 - without a ledger others read unknown
            src.ledger = {}
            src.notes.append(f"intel ledger: {type(exc).__name__}: {exc}")
        return src

    def start(self) -> Builder:
        with self._lock:
            if self._thread is None:
                self.started_at = time.time()
                self._thread = threading.Thread(target=self._run, name="world-file", daemon=True)
                self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.step()
            except Exception as exc:  # noqa: BLE001 - a dead thread would leave the view "building"
                self.error = f"{type(exc).__name__}: {exc}"
            self._stop.wait(self.poll)

    @property
    def ready(self) -> bool:
        # Built in this process: a tree left on disk by an earlier run may be another game's.
        return self.world.last is not None


_BUILDERS: dict[tuple, Builder] = {}
_GUARD = threading.Lock()
#: Set to False (tests) to build only when ``Builder.step`` is called.
BACKGROUND = True


def builder(ctx: hooks.ViewContext) -> Builder | None:
    """The builder for this game, made (and its thread started) on first use; None before the
    game has written a save (the save folder is only known from one) and without the playset
    (a WorldWatch outside a real game: the tree needs the game's map and names)."""
    if ctx.save_path is None or not ctx.tag:
        return None
    playset = getattr(ctx.index, "playset", None)
    save_dir = Path(ctx.save_path).parent
    key = (ctx.tag.upper(), (ctx.player or "").upper(), str(save_dir))
    with _GUARD:
        found = _BUILDERS.get(key)
        if found is None:
            from .world_file import WorldFile

            if playset is None:
                return None
            log = save_dir.parent / "logs" / "game.log"
            game_dir = getattr(playset, "game_dir", None)
            world = WorldFile(default_out_dir(ctx.tag, ctx.player), ctx.tag, ctx.player or "",
                              save_dir=save_dir, log_path=log if log.exists() else None,
                              game_dir=game_dir, index=ctx.index)
            found = _BUILDERS[key] = Builder(world, save_dir, log if log.exists() else None,
                                             shared=True)
    if ctx.world is not None or getattr(ctx, "observer", None) is not None:
        found.ctx = ctx                       # the newest save the watch read, for the next build
    if BACKGROUND:
        found.start()
    return found


def _waiting(found: Builder | None, ctx: hooks.ViewContext) -> dict:
    if found is None and ctx.save_path is not None:
        return {"error": "the world file needs the game's files (the playset), which this session "
                         "does not have; the other views still work"}
    if found is None:
        return {"view": "world", "status": "waiting",
                "note": "no save has been read yet: the world file is built from the newest save "
                        "and game.log (the game autosaves monthly)"}
    since = f" {time.time() - found.started_at:.0f} s ago" if found.started_at else ""
    return {"view": "world", "status": "building",
            "note": f"the world file's first build started{since} and takes about a minute on a "
                    "full save; look again later, or use the other views meanwhile"
                    + (f" (last error: {found.error})" if found.error else "")}


@hooks.view("world", "the world file: no id = its INDEX (what changed since you last looked, "
                     "alerts, one line per file); id=<file> (e.g. world/wars.md, you/army.md, GER) "
                     "= that file, <file>#2 its next page; id=find:<words> = every line with them")
def world_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    found = builder(ctx)
    if found is None or not found.ready:
        return _waiting(found, ctx)
    world = found.world
    ident = (ident or "").strip()
    if ident.lower().startswith("find:"):
        return {**world.find(ident[5:]), "view": "world"}
    if not ident or ident.upper() in ("INDEX", "INDEX.MD"):
        text = world.text() or ""
        world.mark_read()        # the model has this index: "changed since you last looked" restarts
        out = {"view": "world", "id": "INDEX.md", "text": text[:VIEW_CHARS]}
    else:
        out = {**world.file(ident), "view": "world"}
        if "text" in out:
            out["text"] = out["text"][:VIEW_CHARS]
    if found.error:
        out["notes"] = found.error[:500]
    return out


@hooks.government
def world_line(ctx: hooks.ViewContext) -> list[str]:
    """One header line: the world file exists, how fresh it is, and how to open it."""
    found = builder(ctx)
    if found is None:
        return []
    last = found.world.last
    if last is None:
        # The header is written once per save and read for a month: say when the build started,
        # not that it is still running.
        return ["- the world file (view world, id=<file> to open one): its first build started "
                "with this save; the view says whether it is ready. It lists what changed and "
                "every country's page"]
    return [f"- the world file (view world, id=<file> to open one) is built to {last.date}: "
            f"{last.files} files; its INDEX lists what changed since you last looked"]
